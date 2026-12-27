# -*- coding: utf-8 -*-
"""
地图模式引擎（一期核心循环）：选地出生 → 殖民 → 征兵 → 建造 → 行军 → 陆战
规则依据：/Users/sha/Downloads/city-war/地图模式规则.md（2026-11-07 修订版）

实时结算：服务器每秒 tick 一次（收入/兵耗/建造/农场人口/行军/战斗）。
战斗公式已定稿：防御减伤型（堡垒减伤 + 研究院增攻），按比例慢速损耗。
参数集中在下方常量区，调整无需动逻辑。
"""
import random
import threading
import time

from . import data as mdata

# ================= 数值常量（全部来自规则文档） =================
START_MONEY_AREA = 5000          # 启动资金锚点面积
START_MONEY_BASE = 10000         # 锚点金额
START_MONEY_MIN = 500            # 保底
POP_PER_KM2 = 2                  # 初始/殖民附带人口
INCOME_DIVISOR = 600             # 收入 = 人口/600 元/秒
SPEED_LAND = 83                  # 行军 km/s
SPEED_SEA = 166                  # 海上行军 km/s（×2）
SEA_BATTLE_KM = 1000             # 海战触发距离
UPKEEP_SOLDIER = 1 / 300         # 兵耗 元/兵/秒
UPKEEP_SOLDIER_CAMP = 1 / 600    # 营地减半
MAX_RECRUIT_PCT = 0.2            # 单块地征兵上限 = 人口 × 20%
WAR_LOOT_PCT = 0.2               # 战利品 = 开战前对方军队 × 1/5
PEACE_SECONDS = 300              # 开局保护期：300 秒内禁止向他人有主地块出兵（反速攻）
MILITIA_PCT = 0.05               # 民兵：守军为 0 时守方等效兵力 = 人口 × 5%（杜绝兵不血刃）
WAR_LOOT_PCT = 0.5               # 战利品 = 开战前对方军队 × 1/2（平衡修复：原 1/5 使战争净亏，种田必胜）
WAR_POP_PLUNDER = 2              # 占领掠夺：占领地块时胜者按该地人口 ×2 元索取战争赔款（败方全局资金扣除）
SANCTION_PCT_CAP = 0.5           # 联合制裁：收入削减上限 50%（削减幅度 = 成员总出资 ÷ 目标每秒收入）
ECON_UNION_INCOME_BONUS = 0.15   # 经济同盟：每盟友 +15% 收入（真实经济共同体）
ECON_UNION_CAP = 0.6             # 经济同盟：加成封顶 +60%（防多国抱团滚雪球）

# 建筑（名称/各等级花费/建造秒数(已减半)/效果）
# 分类（前端 BLD 同步）：经济贸易 factory/club/casino/bazaar · 军事国防 fort/tower/camp/barracks/arsenal
#              民生科教 farm/lab/univ/hospital · 市政政治 administration · 基础设施 port/road
BUILDINGS = {
    'fort':     {'name': '堡垒',   'cost': [3000, 16000, 20000],        'time': [60, 90, 120],   'max': 3},
    'tower':    {'name': '瞭望塔', 'cost': [3000, 7000, 15000],         'time': [30, 60, 90],    'max': 3},
    'farm':     {'name': '农场',   'cost': [2000, 3000, 5000, 7500, 10000], 'time': [30, 60, 60, 90, 120], 'max': 5},
    'factory':  {'name': '工厂',   'cost': [3000, 7500, 20000],         'time': [60, 90, 120],   'max': 3},
    'port':     {'name': '港口',   'cost': [5000],                      'time': [0],             'max': 1},
    'camp':     {'name': '营地',   'cost': [7500],                      'time': [0],             'max': 1},
    'lab':      {'name': '研究院', 'cost': [20000, 30000, 50000],       'time': [90, 120, 150],  'max': 3},
    # 行政院（双树 S10）：解锁国策树；造价 = 原研究院一级；单级不可升级；每玩家全局限建 1 座（跨区域查重，build() 内实现）
    'administration': {'name': '行政院', 'cost': [20000], 'time': [90], 'max': 1},
    # ---- P3 新增 8 建筑（量级对齐现有建筑：人均加成口径同工厂，费用/工期同档） ----
    'club':     {'name': '夜总会', 'cost': [4000, 9000, 18000],         'time': [60, 90, 120],   'max': 3},
    'casino':   {'name': '赌场',   'cost': [8000, 16000, 30000],        'time': [90, 120, 150],  'max': 3},
    'bazaar':   {'name': '黑市',   'cost': [5000, 11000, 22000],        'time': [60, 90, 120],   'max': 3},
    'barracks': {'name': '兵营',   'cost': [6000, 12000, 22000],        'time': [90, 120, 150],  'max': 3},
    'arsenal':  {'name': '兵工厂', 'cost': [9000, 16000, 28000],        'time': [90, 120, 150],  'max': 3},
    'road':     {'name': '高速公路', 'cost': [4000, 9000],              'time': [60, 90],        'max': 2},
    'univ':     {'name': '大学',   'cost': [18000, 32000],              'time': [120, 160],      'max': 2},
    'hospital': {'name': '医院',   'cost': [4000, 8000, 14000],         'time': [60, 90, 120],   'max': 3},
}
FARM_POP_PER_MIN = [2000, 2500, 3500, 4000, 5000]            # 农场每分钟加人口
FACTORY_INCOME_BONUS = [0.1, 0.2, 0.4]                       # 工厂人均收入加成（元/人/分钟，加法）：人均 0.2/0.3/0.5 = ×2/×3/×5（平衡修复：原 ×10 过强）
FORT_DEF_BONUS = [0.5, 1.0, 2.0]                             # 堡垒防御加成
# ---- 研究院/大学（双树 S10 重定义：研究院只负责解锁科技树与研究速度，原殖民价/收入/战斗被动全部移除，
#      由科技树节点重新提供；大学改为放大研究速度等效等级，兜底全局科技加成保留） ----
COLONIZE_PRICE_BASE = 1.0                                    # 殖民价基础价 元/km²（原 L0 研究院价；降价改由科技树提供）
LAB_SPEED_MULT = [0.0, 1.0, 1.5, 2.0]                        # 研究速度倍率（按研究院等效等级 L0~L3：L0=未建不能研究，L1×1/L2×1.5/L3×2）

# ---- P3 新建筑效果常量（全部集中在 _region_income_per_sec / tick / 征兵 / 行军 / 战斗结算处接入，不旁路） ----
CLUB_INCOME_BONUS = [0.15, 0.3, 0.55]        # 夜总会人均收入加成（加法口径同工厂）：×2.5/×4/×6.5
CLUB_POP_SLOW = [0.15, 0.25, 0.35]           # 夜总会拖累该地人口增速（夜生活降低劳动参与率/生育率）
CASINO_INCOME_BONUS = [0.2, 0.4, 0.7]        # 赌场人均期望收入加成（全场最高）：×3/×5/×8
CASINO_SWING = (-0.7, 0.9)                   # 赌场每秒收入随机波动乘数区间（期望 +0.1＞0，盈亏逐秒波动）
CASINO_POP_SLOW = [0.2, 0.3, 0.4]            # 赌场拖累该地人口增速
BAZAAR_INCOME_BONUS = [0.12, 0.25, 0.45]     # 黑市人均收入加成：×2.2/×3.5/×5.5
BAZAAR_MILITIA_MULT = 0.5                    # 黑市：该地民兵生成比例 ×0.5（灰色经济，治安恶化）
BARRACKS_MILITIA_MULT = [1.4, 1.6, 1.8]      # 兵营：该地民兵比例 5%→7%/8%/9%（常备军训练民兵）
BARRACKS_RECRUIT_DISC = [0.15, 0.25, 0.35]   # 兵营：征兵成本折扣（1元/兵 → 0.85/0.75/0.65 元）
BARRACKS_POP_SLOW = [0.1, 0.15, 0.2]         # 兵营拖累该地人口增速（驻军占用劳动力）
ARSENAL_ATK_BONUS = [0.15, 0.3, 0.5]         # 兵工厂：该地驻军/由此出兵的攻击加成（接入战斗有效兵力）
ARSENAL_INCOME_MALUS = [0.05, 0.1, 0.15]     # 兵工厂：该地收入下降（军工挤占民用产能）
UNIV_INCOME_MALUS = [0.04, 0.08]             # 大学：该地收入下降（教育非生产性投入）
UNIV_SOLO_TECH_BONUS = [0.06, 0.12]          # 大学兜底：全域无研究院时提供的小幅全局科技（战斗）加成
HOSPITAL_POP_PER_MIN = [600, 1000, 1600]     # 医院：独立人口增长（医疗降低死亡率，不依赖农场）
HOSPITAL_MIL_SPEED = [1.5, 2.0, 3.0]         # 医院：民兵恢复速度倍率（战后耗尽的民兵更快回归）
HOSPITAL_INCOME_MALUS = [0.03, 0.06, 0.1]    # 医院：该地收入下降（公共医疗支出）
ROAD_MARCH_BONUS = [0.25, 0.5]               # 高速公路：从该地出发的军队行军速度 +25%/+50%
MILITIA_RECOVER_SECS = 120                   # 民兵参战后耗尽 → 120 秒线性恢复至满（医院按倍率加速）
MILITIA_AVAIL_FLOOR = 0.25                   # 恢复期民兵保底比例（防止耗尽期被零兵力瞬间攻陷）

# ================= 科技树 / 国策树（HoI4 风格双树，S10） =================
# 科技树（15 节点，3 分支）：需先建研究院解锁；研究 = 钱 + 时间，同一玩家同时只能研究一项；
#   实际时长 = 基础时长 ÷ 研究速度倍率（LAB_SPEED_MULT[研究院等效等级]，L1×1/L2×1.5/L3×2）。
#   费用/时长按现有建筑量级标定： roots 8000 元/120s，二环 12000~14000/150s，三环 18000/180s，顶点 24000~26000/200s。
# 国策树（12 节点，3 分支×4 线性）：需先建行政院解锁；同时只能推进一个国策，倒计时完成永久生效；
#   固定时长（无建筑速度修正，现实语义：官僚体系统筹国策推进），费用为政治/行政开支量级（比科技便宜）。
# fx 为效果键值（加法叠加，聚合见 _tree_fx），键 → 接入点：
#   income→_income_mult · colonize_price→_colonize_price · march→_speed_at
#   recruit_disc→recruit · factory→_region_income_per_sec(工厂加成乘算) · militia_add→_start_battle 民兵
#   pop_growth→_pop_growth_mult · atk→_combat_bonus · def→_resolve_battle_tick 守方减伤
#   ally_atk→_resolve_battle_tick 攻方（与盟友共同作战时） · war_cd_mult→declare_war 冷却
#   sanction_resist→_sanction_pct · dip_free_count→国策完成时累加树状态 dip_free（外交免冷却次数）
TECH_TREE = {
    # 💰 经济分支
    'tax_reform':   {'name': '税制改革',   'icon': '💰', 'br': 'eco', 'req': [],
                     'cost': 8000,  't': 120,
                     'fx': {'income': 0.10}, 'real': '现代税收体系：扩大税基、提升财政汲取能力'},
    'fiscal':       {'name': '财政体系',   'icon': '🏦', 'br': 'eco', 'req': ['tax_reform'],
                     'cost': 12000, 't': 150,
                     'fx': {'income': 0.15}, 'real': '预算与国库制度：财政管理规范化'},
    'central_bank': {'name': '中央银行',   'icon': '🏛', 'br': 'eco', 'req': ['fiscal'],
                     'cost': 18000, 't': 180,
                     'fx': {'income': 0.20}, 'real': '货币发行与宏观调控中枢'},
    'comcode':      {'name': '商业法典',   'icon': '📜', 'br': 'eco', 'req': ['fiscal'],
                     'cost': 14000, 't': 150,
                     'fx': {'recruit_disc': 0.20}, 'real': '统一商法降低招募与动员的交易成本'},
    'patent':       {'name': '专利制度',   'icon': '💡', 'br': 'eco', 'req': ['central_bank'],
                     'cost': 20000, 't': 180,
                     'fx': {'factory': 0.25}, 'real': '产权激励创新，放大工厂生产效率'},
    # ⚔️ 军事分支
    'army_reform':  {'name': '军制改革',   'icon': '⚔️', 'br': 'mil', 'req': [],
                     'cost': 8000,  't': 120,
                     'fx': {'atk': 0.08}, 'real': '近代军制：操典与编制标准化'},
    'logistics':    {'name': '后勤体系',   'icon': '🚚', 'br': 'mil', 'req': ['army_reform'],
                     'cost': 12000, 't': 150,
                     'fx': {'march': 0.20}, 'real': '补给线与运输动员体系'},
    'elite':        {'name': '精锐训练',   'icon': '🎯', 'br': 'mil', 'req': ['logistics'],
                     'cost': 18000, 't': 180,
                     'fx': {'atk': 0.15}, 'real': '职业化军官团与精兵训练'},
    'fortification': {'name': '工事学',    'icon': '🧱', 'br': 'mil', 'req': ['logistics'],
                     'cost': 14000, 't': 150,
                     'fx': {'militia_add': 0.03}, 'real': '国民工事训练：全民防务素养提升民兵战力'},
    'genstaff':     {'name': '总参谋部',   'icon': '🗺️', 'br': 'mil', 'req': ['elite', 'fortification'],
                     'cost': 24000, 't': 200,
                     'fx': {'atk': 0.20}, 'real': '统一参谋本部：诸军兵种联合作战指挥'},
    # 🧭 殖民分支
    'navigation':   {'name': '领航术',     'icon': '🧭', 'br': 'col', 'req': [],
                     'cost': 8000,  't': 120,
                     'fx': {'colonize_price': 0.15}, 'real': '远洋航海技术降低海外扩张成本'},
    'governor':     {'name': '殖民总督府', 'icon': '🎪', 'br': 'col', 'req': ['navigation'],
                     'cost': 14000, 't': 150,
                     'fx': {'colonize_price': 0.20}, 'real': '殖民地行政体系：统治成本摊薄'},
    'immigration':  {'name': '移民政策',   'icon': '🛳️', 'br': 'col', 'req': ['governor'],
                     'cost': 18000, 't': 180,
                     'fx': {'pop_growth': 0.25}, 'real': '鼓励移民垦殖，人口快速增长'},
    'overseas':     {'name': '海外领',     'icon': '🌍', 'br': 'col', 'req': ['governor'],
                     'cost': 18000, 't': 180,
                     'fx': {'colonize_price': 0.15}, 'real': '海外领地体系：殖民成本大幅下降'},
    'charter':      {'name': '帝国宪章',   'icon': '👑', 'br': 'col', 'req': ['immigration', 'overseas'],
                     'cost': 26000, 't': 200,
                     'fx': {'colonize_price': 0.10, 'income': 0.05}, 'real': '帝国法统整合本土与海外领：扩张与财政双赢'},
}
FOCUS_TREE = {
    # 🏛️ 政治分支（战时体制 → 国家认同）
    'war_economy':  {'name': '战时经济',   'icon': '🏭', 'br': 'pol', 'req': [],
                     'cost': 6000,  't': 180,
                     'fx': {'income': 0.15, 'pop_growth': -0.10}, 'real': '经济转入战时轨道：产出提升但民生受压'},
    'mobilization': {'name': '总动员',     'icon': '📢', 'br': 'pol', 'req': ['war_economy'],
                     'cost': 10000, 't': 240,
                     'fx': {'militia_add': 0.04}, 'real': '全国总动员令：民兵比例扩大'},
    'nat_hero':     {'name': '国家英雄',   'icon': '🏅', 'br': 'pol', 'req': ['mobilization'],
                     'cost': 14000, 't': 300,
                     'fx': {'atk': 0.05, 'def': 0.05}, 'real': '塑造战争英雄符号，全军士气攻防兼备'},
    'patriotism':   {'name': '爱国主义',   'icon': '🎖️', 'br': 'pol', 'req': ['nat_hero'],
                     'cost': 18000, 't': 360,
                     'fx': {'militia_add': 0.02, 'atk': 0.03}, 'real': '国家认同凝聚民兵并鼓舞攻击'},
    # 🚩 扩张分支（炮舰外交路线）
    'fleet_plan':   {'name': '舰队规划',   'icon': '⚓', 'br': 'exp', 'req': [],
                     'cost': 6000,  't': 180,
                     'fx': {'colonize_price': 0.20}, 'real': '海军造舰计划：殖民成本大幅下降'},
    'gunboat':      {'name': '枪炮外交',   'icon': '🔫', 'br': 'exp', 'req': ['fleet_plan'],
                     'cost': 10000, 't': 240,
                     'fx': {'war_cd_mult': -0.50}, 'real': '炮舰政策：以武力为后盾，宣战更无顾忌（宣战冷却减半）'},
    'blitz':        {'name': '闪电战',     'icon': '⚡', 'br': 'exp', 'req': ['gunboat'],
                     'cost': 14000, 't': 300,
                     'fx': {'march': 0.25}, 'real': '装甲集群突袭学说：行军速度大幅提升'},
    'imperialism':  {'name': '帝国主义',   'icon': '🗡️', 'br': 'exp', 'req': ['blitz'],
                     'cost': 18000, 't': 360,
                     'fx': {'colonize_price': 0.25}, 'real': '帝国扩张政策：殖民成本大幅下降'},
    # 🤝 外交分支（大国斡旋路线）
    'ally_spirit':  {'name': '联盟精神',   'icon': '🤝', 'br': 'dip', 'req': [],
                     'cost': 6000,  't': 180,
                     'fx': {'ally_atk': 0.10}, 'real': '盟军协同作战条令：与盟友并肩作战时攻击提升'},
    'gazette':      {'name': '万国公报',   'icon': '📰', 'br': 'dip', 'req': ['ally_spirit'],
                     'cost': 10000, 't': 240,
                     'fx': {'dip_free_count': 1}, 'real': '国际舆论平台：外交行动免冷却次数 +1'},
    'sanction_res': {'name': '制裁韧性',   'icon': '🛡️', 'br': 'dip', 'req': ['gazette'],
                     'cost': 14000, 't': 300,
                     'fx': {'sanction_resist': 0.50}, 'real': '反制裁经济韧性：受联合制裁时收入损失减半'},
    'great_power':  {'name': '大国地位',   'icon': '🌐', 'br': 'dip', 'req': ['sanction_res'],
                     'cost': 18000, 't': 360,
                     'fx': {'dip_free_count': 1}, 'real': '公认大国话语权：外交免冷却次数再 +1'},
}
# ---- 冷却机制（供国策修正；现实语义：国家行动的国际/行政节奏限制） ----
WAR_CD_SECS = 120                            # 宣战冷却（基础秒）；枪炮外交 ×0.5，接入 declare_war()
DIP_CD_SECS = 30                             # 外交提案冷却（基础秒）；免冷却次数 = 树状态 dip_free，接入 dip_propose()

SNAPSHOT_VER = 3                             # 快照版本号（v3：新增 trees / war_cd / dip_cd；v2 及更早无树字段 = 空树恢复）

# 战斗公式（P1/P2/P3 已定稿）：防御减伤型——守方堡垒减少每秒损失，
# 研究院提升输出；慢速损耗，均势约 60 秒分胜负
BATTLE_K = 0.015             # 每秒损耗速率：双方兵力损失 = 对方有效兵力 × K

TICK_SECONDS = 1.0

# 国际主题色池 32 色（高对比度；不含蓝/白/青系——海洋与无主地专用）
THEME_COLORS = [
    '#d32f2f',  # 红
    '#b71c1c',  # 深红
    '#e64a19',  # 橙红
    '#d84315',  # 赭红
    '#f57c00',  # 橙
    '#ef6c00',  # 亮橙
    '#ff6f00',  # 琥珀
    '#f9a825',  # 金
    '#fbc02d',  # 黄
    '#cddc39',  # 青柠
    '#afb42b',  # 黄绿
    '#9e9d24',  # 苔绿
    '#827717',  # 橄榄
    '#558b2f',  # 叶绿
    '#388e3c',  # 绿
    '#2e7d32',  # 松绿
    '#1b5e20',  # 深绿
    '#00896b',  # 青绿
    '#00695c',  # 深青
    '#7b1fa2',  # 紫
    '#9c27b0',  # 藕紫
    '#4a148c',  # 深紫
    '#c2185b',  # 品红
    '#ad1457',  # 绯红
    '#e91e63',  # 玫红
    '#d81b60',  # 桃红
    '#880e4f',  # 深玫
    '#795548',  # 棕
    '#5d4037',  # 深棕
    '#4e342e',  # 咖啡
    '#455a64',  # 深灰
    '#212121',  # 黑
]


def _fuzzy(v):
    """基础情报模糊化：千位以上取整到千，百位取整到十"""
    if v <= 0:
        return 0
    if v < 1000:
        return int(round(v, -1))
    return int(round(v, -3))


class MapPlayer:
    def __init__(self, pid, name, color):
        self.pid = pid
        self.name = name
        self.color = color
        self.money = 0.0
        self.alive = True
        self.picked = None    # 选地阶段已选地块 i（保密，广播只给本人）
        self.ready = False

    def to_public(self):
        return {'pid': self.pid, 'name': self.name, 'color': self.color,
                'money': int(self.money), 'alive': self.alive}


class MapGame:
    """一局地图模式对局（属于一个房间）"""

    def __init__(self, room_id, players):
        """players: {pid: {'name':..., 'color':...}}（非观战者）"""
        self.room_id = room_id
        self.phase = 'picking'  # picking → playing → finished
        self.elim_order = []    # 出局顺序（pid 列表，供终局结算）
        self.players = {pid: MapPlayer(pid, p['name'], p['color'])
                        for pid, p in players.items()}
        self.regions = {}       # i -> RegionState（仅被占/有驻军的地块）
        self.armies = []        # 行军中的军队
        self.battles = {}       # i -> battle dict
        self.pending_regions = set()  # tick 外的直接操作（殖民/出兵）待广播的地块
        self.next_army_id = 1
        self.lock = threading.RLock()
        self.winner = None
        self.started_at = None
        self._gen = 0           # 状态版本号（增量广播）
        self._watch_memo = {}   # pid -> (gen, 视野集合) 缓存
        self.paused = False     # 投票暂停（S5）
        self.pause_votes = set()
        self.sec = 0.0          # 对局已进行秒数（暂停时冻结），用于开局保护期
        # ---- 外交提案（规则 13） ----
        self.proposals = {}     # id -> 提案 dict（type: passage/trade/gift/alliance/nap/ceasefire/tribute）
        self.next_prop_id = 1
        self.passage = set()    # {(grantor, traveler)}：grantor 允许 traveler 借道其领土
        # ---- 条约（规则 14：宣战/同盟/互不侵犯/停战/岁币） ----
        self.wars = set()       # {(a,b) 有序对}：交战中
        self.allies = set()     # {(a,b) 有序对}：同盟（免借道+军情互享+不可互攻）
        self.naps = set()       # {(a,b) 有序对}：互不侵犯（不可互攻）
        self.tributes = {}      # id -> {'from','to','rate','left'}：岁币（每秒资金流）
        # ---- 条约 II（规则 15：通牒/租借/贷款/情报/调停——均为游戏内无法手动实现的真实机制） ----
        self.leases = {}        # region_i -> {'left','orig','lessee'}：租借（管辖权限时转移）
        self.loans = {}         # id -> {'lender','borrower','remain','per_tick','left'}
        self.next_loan_id = 1
        self.intel = {}         # id -> {'about','viewer','left'}：军情可见权
        # ---- 条约 III（规则 17：和平条款/共同防御/雇佣兵/联合制裁） ----
        self.defpacts = set()   # {(a,b) 有序对}：共同防御（一方被宣战时盟友自动参战）
        self.mercs = {}         # army_id -> {'orig','hirer','home','dst','troops','left','grace'}：雇佣兵（到期撤军）
        self.sanctions = {}     # id -> {'members':{pid:rate},'target','left'}：联合制裁（按秒出资烧钱）
        self.next_sanction_id = 1
        # ---- 条约 IV（规则 18：经济同盟/技术共享/非军事区/驻军权） ----
        self.econunions = set()  # {(a,b) 有序对}：经济同盟（成员收入 +15%/盟友）
        self.techshares = set()  # {(a,b) 有序对}：技术共享（战斗取双方最高研究院加成）
        self.dmz = {}            # region_i -> {'left','parties':(a,b)}：非军事区（限期内禁征兵/建堡垒/进驻）
        self.basing = {}         # region_i -> {'host','stantee'}：驻军权（客军永久驻扎，可撤销）
        # ---- 条约 V（规则 19：秘密条约/安全保证） ----
        self.guarantees = set()  # {(保证方, 被保证方)}：安全保证（被保证方遭宣战时保证方自动参战）
        self.secret_treaties = set()  # {(kind,(a,b))}：秘密缔约标记（不公开广播，仅双方可见）
        # ---- 条约 VI（规则 20：违约金条款） ----
        self.penalties = {}     # (kind,(a,b)) -> {pid: amt}：违约金（撕毁/背叛时自动赔付对方）
        # ---- 条约 VII（规则 21：军备限制/国际仲裁） ----
        self.armlimits = {}     # (a,b) 有序对 -> cap：军备限制（双方总兵力上限，自动拦截征兵）
        self.dip_log = []       # 引擎侧外交事件广播队列（随 mm_delta 推送）
        # ---- 科技树 / 国策树（S10）：pid(str) -> 树状态（倒计时用引擎时钟 self.sec，暂停自然冻结） ----
        self.tree = {}          # pid -> {'techs_done':[], 'tech_prog':{id,end_at,total}|None,
                                #        'focus_done':[], 'focus_prog':{...}|None, 'dip_free':int}
        # 行动冷却（对局秒 self.sec 为基准，暂停冻结）：枪炮外交/万国公报等国策的修正对象
        self.war_cd = {}        # pid -> 宣战冷却截止对局秒
        self.dip_cd = {}        # pid -> 外交提案冷却截止对局秒（免冷却次数存于 tree.dip_free）

    # ---------- 选地 ----------
    def pick(self, pid, region_i):
        """选地（允许重复：房主开局时统一判定冲突）"""
        with self.lock:
            if self.phase != 'picking':
                return False, '已过选地阶段'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            if not mdata.exists(region_i):
                return False, '地块不存在'
            p.picked = int(region_i)
            return True, ''

    def add_player(self, pid, name, color=''):
        """选地阶段加入玩家（进房间后 mm_join 时懒注册）"""
        with self.lock:
            if pid in self.players or self.phase != 'picking':
                return
            self.players[pid] = MapPlayer(pid, name, color)

    def remove_player(self, pid):
        """选地阶段移除玩家（转观战）"""
        with self.lock:
            if self.phase == 'picking':
                self.players.pop(pid, None)

    def set_color(self, pid, color):
        """选主题色（对局内同步；唯一性由房间层校验后调用）"""
        with self.lock:
            p = self.players.get(pid)
            if not p or self.phase != 'picking':
                return False, '无法设置颜色'
            p.color = color
            return True, ''

    def picks_view(self, pid=None):
        """选地保密视图（规则 2.1）：只返回本人选择 + 与本人相关的冲突地块，
        其他人的选择一律不泄露"""
        with self.lock:
            p = self.players.get(pid) if pid is not None else None
            my_pick = p.picked if p else None
            counts = {}
            for q in self.players.values():
                if q.picked is not None:
                    counts[q.picked] = counts.get(q.picked, 0) + 1
            conflicts = [i for i, c in counts.items() if c > 1 and i == my_pick] \
                if my_pick is not None else []
            return {'picks': {pid: my_pick} if pid is not None and my_pick is not None else {},
                    'colors': {q.pid: q.color for q in self.players.values()},
                    'names': {q.pid: q.name for q in self.players.values()},
                    'conflicts': conflicts}

    def try_start(self, active_pids):
        """房主点击开始：校验选地完整性。返回 (ok, result)
        失败时 result: {'error': msg} 或 {'conflicts': {i: [pid...]}}"""
        with self.lock:
            if self.phase != 'picking':
                return True, {}
            # 剔除已离开房间的玩家
            for pid in list(self.players.keys()):
                if pid not in active_pids:
                    del self.players[pid]
            alive = list(self.players.values())
            if len(alive) < 2:
                return False, {'error': '至少需要2名玩家'}
            missing = [p.name for p in alive if p.picked is None]
            if missing:
                return False, {'error': '还有玩家未选地：' + '、'.join(missing[:5])}
            counts = {}
            for p in alive:
                counts.setdefault(p.picked, []).append(p.pid)
            conflicts = {i: pids for i, pids in counts.items() if len(pids) > 1}
            if conflicts:
                return False, {'conflicts': conflicts}
            self._start_playing()
            return True, {}

    def _start_playing(self):
        """全部选完 → 初始化出生地与资源"""
        self.phase = 'playing'
        self.started_at = time.time()
        for p in self.players.values():
            meta = mdata.get(p.picked)
            area = meta['a']
            p.money = max(START_MONEY_MIN,
                          START_MONEY_BASE * (START_MONEY_AREA / max(area, 1)) ** 0.5)
            self.regions[p.picked] = {
                'owner': p.pid, 'pop': area * POP_PER_KM2, 'troops': 0,
                'garrison': p.pid, 'conquest': False, 'recruited': 0.0,
                'b': {},        # 建筑: type -> level (port/camp 为 1)
                'queue': [],    # 建造队列 [{type,lvl,left}]
                'public_mil': False,   # 军情默认雾（规则 8），按地开关
            }

    # ---------- 投票暂停（规则 10） ----------
    def vote_pause(self, pid):
        """投票暂停：存活玩家过半同意 → 全员暂停（tick 停止，操作冻结）"""
        with self.lock:
            if self.phase != 'playing':
                return False, '游戏未进行中'
            if self.paused:
                return False, '已处于暂停状态'
            if pid not in self.players:
                return False, '玩家不存在'
            total = sum(1 for p in self.players.values() if p.alive)
            self.pause_votes.add(pid)
            if len(self.pause_votes) > total // 2:
                self.paused = True
                self.pause_votes = set()
                return True, {'paused': True, 'msg': '投票通过，游戏已暂停'}
            return True, {'paused': False,
                          'msg': '暂停投票 %d/%d（需过半）' % (len(self.pause_votes), total)}

    def vote_resume(self, pid):
        """投票恢复：暂停中过半同意 → 继续"""
        with self.lock:
            if self.phase != 'playing' or not self.paused:
                return False, '游戏未处于暂停状态'
            if pid not in self.players:
                return False, '玩家不存在'
            total = sum(1 for p in self.players.values() if p.alive)
            self.pause_votes.add(pid)
            if len(self.pause_votes) > total // 2:
                self.paused = False
                self.pause_votes = set()
                return True, {'paused': False, 'msg': '投票通过，游戏继续'}
            return True, {'paused': True,
                          'msg': '恢复投票 %d/%d（需过半）' % (len(self.pause_votes), total)}

    # ---------- 内部工具 ----------
    def _can_sail(self, i):
        """该地块是否临水（海/湖/河岸，tools/gen_port_geo.py 预计算）：
        建港口与跨海直航的出发/登陆都必须临水，堵死内陆港口全球飞"""
        md = mdata.get(int(i)) or {}
        return bool(md.get('sea') or md.get('riv'))

    def _player_regions(self, pid):
        return [i for i, r in self.regions.items() if r['owner'] == pid]

    def _is_enemy_target(self, r, pid):
        """该地块是否属于敌方目标：有主且非本人，或无主但有他人驻军"""
        if r['owner'] is not None:
            return r['owner'] != pid
        return r['troops'] > 0 and r['garrison'] != pid

    def _peace_left(self):
        """开局保护期剩余秒数（0 = 已结束）"""
        return max(0, int(PEACE_SECONDS - self.sec)) if self.phase == 'playing' else 0

    def _lab_level(self, pid):
        """研究院等效等级（双树 S10：只用于研究速度倍率，不再提供殖民价/收入/战斗加成）：
        P3 大学放大——研究院所在地的大学使等级计算 +1/+2，封顶 3；
        无研究院的地块上的大学不参与放大（大学兜底全局科技加成见 _combat_bonus）"""
        lvl = 0
        for i in self._player_regions(pid):
            b = self.regions[i]['b']
            lab = b.get('lab', 0)
            if lab > 0:
                lvl = max(lvl, min(3, lab + b.get('univ', 0)))
        return lvl

    # ---------- 科技树 / 国策树（S10） ----------
    def _tstate(self, pid):
        """取（懒建）玩家树状态；旧快照恢复后首次访问时补建"""
        sp = str(pid)
        st = self.tree.get(sp)
        if st is None:
            st = {'techs_done': [], 'tech_prog': None,
                  'focus_done': [], 'focus_prog': None, 'dip_free': 0}
            self.tree[sp] = st
        return st

    def _tree_fx(self, pid):
        """玩家已完成科技+国策的效果加总（同类加法叠加；fx 键 → 接入点见常量区注释）"""
        st = self.tree.get(str(pid))
        fx = {}
        if not st:
            return fx
        for nid in st['techs_done'] + st['focus_done']:
            node = TECH_TREE.get(nid) or FOCUS_TREE.get(nid)
            if not node:
                continue
            for k, v in node['fx'].items():
                fx[k] = fx.get(k, 0.0) + v
        return fx

    def _fx(self, pid, key, default=0.0):
        return self._tree_fx(pid).get(key, default)

    def _has_admin(self, pid):
        """玩家是否已建成行政院（国策树解锁条件）"""
        for i in self._player_regions(pid):
            if self.regions[i]['b'].get('administration'):
                return True
        return False

    def _research_speed(self, pid):
        """研究速度倍率（研究院等效等级 → ×0/×1/×1.5/×2；×0 = 未建研究院不能研究）"""
        return LAB_SPEED_MULT[self._lab_level(pid)]

    def start_research(self, pid, tech_id):
        """开始研究一项科技：费用立扣，倒计时 = 基础时长 ÷ 研究速度倍率；同时只能研究一项"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            node = TECH_TREE.get(str(tech_id))
            if not node:
                return False, '未知科技'
            st = self._tstate(pid)
            if str(tech_id) in st['techs_done']:
                return False, '该科技已完成'
            missing = [TECH_TREE[r]['name'] for r in node['req'] if r not in st['techs_done']]
            if missing:
                return False, '需要前置科技：' + '、'.join(missing)
            if st['tech_prog']:
                return False, '已有研究进行中（同一时间只能研究一项）'
            spd = self._research_speed(pid)
            if spd <= 0:
                return False, '需要先建造研究院才能研究科技'
            if p.money < node['cost']:
                return False, '资金不足（需 %d 元）' % node['cost']
            p.money -= node['cost']
            dur = node['t'] / spd   # 研究速度倍率（研究院 L1×1/L2×1.5/L3×2）
            st['tech_prog'] = {'id': str(tech_id), 'end_at': self.sec + dur, 'total': dur}
            return True, ''

    def start_focus(self, pid, focus_id):
        """开始推进一项国策：需已建行政院；固定时长倒计时（无建筑速度修正）；同时只能推进一个"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            node = FOCUS_TREE.get(str(focus_id))
            if not node:
                return False, '未知国策'
            st = self._tstate(pid)
            if str(focus_id) in st['focus_done']:
                return False, '该国策已完成'
            missing = [FOCUS_TREE[r]['name'] for r in node['req'] if r not in st['focus_done']]
            if missing:
                return False, '需要前置国策：' + '、'.join(missing)
            if st['focus_prog']:
                return False, '已有国策推进中（同一时间只能推进一个）'
            if not self._has_admin(pid):
                return False, '需要先建造行政院才能推进国策'
            if p.money < node['cost']:
                return False, '资金不足（需 %d 元）' % node['cost']
            p.money -= node['cost']
            st['focus_prog'] = {'id': str(focus_id), 'end_at': self.sec + node['t'],
                                'total': node['t']}   # 固定时长，无速度修正
            return True, ''

    def _trees_view(self, pid):
        """本人科技/国策树状态（私密视图，观战者/无 pid 返回 None）"""
        if pid is None:
            return None
        st = self.tree.get(str(pid))
        if not st:
            return {'techs_done': [], 'tech_prog': None,
                    'focus_done': [], 'focus_prog': None, 'dip_free': 0}
        return {'techs_done': list(st['techs_done']),
                'tech_prog': dict(st['tech_prog']) if st['tech_prog'] else None,
                'focus_done': list(st['focus_done']),
                'focus_prog': dict(st['focus_prog']) if st['focus_prog'] else None,
                'dip_free': int(st.get('dip_free', 0))}

    def _colonize_rate(self, pid):
        """殖民单价 元/km²（原研究院被动移除后 = 基础价 × 科技折减，下限 0.05 防零价）"""
        return max(0.05, COLONIZE_PRICE_BASE * (1.0 - self._fx(pid, 'colonize_price')))

    def _colonize_price(self, pid, area):
        return area * self._colonize_rate(pid)

    def _income_mult(self, pid):
        """收入倍率（原研究院被动移除）= 1 + 科技/国策收入加成（加法叠加）"""
        return 1.0 + self._fx(pid, 'income')

    def _econ_mult(self, pid):
        """经济同盟收入倍率：每个在盟伙伴 +15%，总加成封顶 +60%（防多国抱团滚雪球）"""
        bonus = 0.0
        sp = str(pid)
        for pr in self.econunions:
            if sp in pr:
                other = pr[0] if pr[1] == sp else pr[1]
                op = self.players.get(other)
                if op and op.alive:
                    bonus += ECON_UNION_INCOME_BONUS
        return 1.0 + min(bonus, ECON_UNION_CAP)

    def _player_income_rate(self, pid):
        """pid 当前每秒基础收入（含工厂/商业娱乐/研究院/经济同盟，不含制裁削减），供制裁效果计算"""
        sp = str(pid)
        total = 0.0
        for r in self.regions.values():
            if str(r['owner']) != sp or r['pop'] <= 0:
                continue
            total += self._region_income_per_sec(r, pid)   # 赌场取期望值（不模拟每秒波动）
        return total

    def _region_income_per_sec(self, r, pid):
        """单地块每秒收入（P3 统一计算链：工厂与商业娱乐同口径加法 → 负面建筑折减 → 研究院/同盟倍率）。
        赌场每秒随机波动只在 tick 结算处叠加，此处一律取期望值"""
        b = r.get('b', {})
        # 专利制度（S10 科技）：工厂效果 +25%（乘算工厂人均加成）
        fac = FACTORY_INCOME_BONUS[b.get('factory', 0) - 1] * (1.0 + self._fx(pid, 'factory')) \
            if b.get('factory') else 0.0
        # 商业娱乐建筑（夜总会/赌场/黑市）人均收入加成，与工厂同口径加法叠加
        eco = 0.0
        if b.get('club'):
            eco += CLUB_INCOME_BONUS[b['club'] - 1]
        if b.get('casino'):
            eco += CASINO_INCOME_BONUS[b['casino'] - 1]
        if b.get('bazaar'):
            eco += BAZAAR_INCOME_BONUS[b['bazaar'] - 1]
        # 负面建筑（兵工厂/大学/医院）：挤占民用经济，该地收入按比例下降
        malus = 0.0
        if b.get('arsenal'):
            malus += ARSENAL_INCOME_MALUS[b['arsenal'] - 1]
        if b.get('univ'):
            malus += UNIV_INCOME_MALUS[b['univ'] - 1]
        if b.get('hospital'):
            malus += HOSPITAL_INCOME_MALUS[b['hospital'] - 1]
        return r['pop'] / INCOME_DIVISOR * ((0.1 + fac + eco) / 0.1) \
            * (1.0 - malus) * self._income_mult(pid) * self._econ_mult(pid)

    def _pop_growth_mult(self, r, pid=None):
        """该地人口增速修正（≥0）：夜总会/赌场/兵营拖累（夜生活、驻军占用劳动力），
        只作用于本地人口增长（农场），不影响医院带来的独立人口增长；
        科技/国策人口增速（移民政策 +25% / 战时经济 -10%）按所有者全局修正"""
        b = r.get('b', {})
        slow = 0.0
        if b.get('club'):
            slow += CLUB_POP_SLOW[b['club'] - 1]
        if b.get('casino'):
            slow += CASINO_POP_SLOW[b['casino'] - 1]
        if b.get('barracks'):
            slow += BARRACKS_POP_SLOW[b['barracks'] - 1]
        growth = 1.0 + (self._fx(pid, 'pop_growth') if pid is not None else 0.0)
        return max(0.0, (1.0 - slow) * growth)

    def _region_militia_mult(self, r):
        """该地民兵生成比例倍率（P3）：兵营扩编 ×1.4~1.8、黑市治安恶化 ×0.5，连乘叠加"""
        b = r.get('b', {})
        mult = 1.0
        if b.get('barracks'):
            mult *= BARRACKS_MILITIA_MULT[b['barracks'] - 1]
        if b.get('bazaar'):
            mult *= BAZAAR_MILITIA_MULT
        return mult

    def _militia_avail(self, r):
        """该地民兵可用比例（0~1）：民兵参战后耗尽，按 MILITIA_RECOVER_SECS 线性恢复，
        恢复期保底 MILITIA_AVAIL_FLOOR（守方始终有最低限度民兵，避免被零兵力瞬间攻陷）；
        旧快照无 mil_cool 字段按满员处理（快照兼容）"""
        cool = r.get('mil_cool', 0)
        if cool <= 0:
            return 1.0
        return max(MILITIA_AVAIL_FLOOR, 1.0 - cool / MILITIA_RECOVER_SECS)

    def _total_troops(self, pid):
        """总兵力 = 名下各地块驻军 + 在途/驻扎军队"""
        sp = str(pid)
        n = sum(r['troops'] for r in self.regions.values() if r['garrison'] == sp)
        n += sum(a['troops'] for a in self.armies if str(a['pid']) == sp)
        return int(n)

    def _armlimit_cap(self, pid):
        """pid 受约束的最小军备上限（与多国缔约取最严者；无条约返回 None）"""
        caps = [cap for pr, cap in self.armlimits.items() if str(pid) in pr]
        return min(caps) if caps else None

    def _own_atk_bonus(self, pid):
        """玩家自身攻击加成（双树 S10：原研究院战斗被动移除，攻击加成由科技/国策提供；
        大学兜底保留——全域无研究院时小幅全局科技加成）"""
        bonus = self._fx(pid, 'atk')
        if self._lab_level(pid) == 0:
            u = 0
            for i in self._player_regions(pid):
                u = max(u, self.regions[i]['b'].get('univ', 0))
            if u:
                bonus += UNIV_SOLO_TECH_BONUS[u - 1]
        return bonus

    def _combat_bonus(self, pid):
        """玩家攻击加成；技术共享条约下取双方最高攻击加成（科技援助语义不变，
        原取研究院加成改为取双树攻击加成）"""
        bonus = self._own_atk_bonus(pid)
        sp = str(pid)
        for pr in self.techshares:
            if sp in pr:
                other = pr[0] if pr[1] == sp else pr[1]
                op = self.players.get(other)
                if op and op.alive:
                    bonus = max(bonus, self._own_atk_bonus(other))
        return bonus

    def _fighting_with_ally(self, pid, enemy):
        """联盟精神判定：pid 是否有盟友正与 enemy 交战（同盟战争 = 与盟友并肩对同一敌人作战）"""
        sp = str(pid)
        for pr in self.allies:
            if sp not in pr:
                continue
            ally = pr[0] if pr[1] == sp else pr[1]
            if self._tpair(ally, enemy) in self.wars:
                return True
        return False

    # ---------- 殖民 ----------
    def colonize(self, pid, region_i):
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            region_i = int(region_i)
            r = self.regions.get(region_i)
            meta = mdata.get(region_i)
            if not meta:
                return False, '地块不存在'
            if r and r['owner'] is not None:
                return False, '该地块已被占领'
            if r and r['troops'] > 0 and r['garrison'] != pid:
                return False, '该无主地块有其他玩家驻军，无法殖民'
            # 范围：相邻或军队到达（有己方驻军）
            has_garrison = r and r['garrison'] == pid and r['troops'] > 0
            near = any(mdata.adjacent(own, region_i) for own in self._player_regions(pid))
            if not near and not has_garrison:
                return False, '只能殖民相邻或军队已到达的无人土地'
            price = self._colonize_price(pid, meta['a'])
            if p.money < price:
                return False, '资金不足（需 %d 元）' % int(price)
            p.money -= price
            if r:
                r['owner'] = pid
                r['conquest'] = False
            else:
                self.regions[region_i] = {
                    'owner': pid, 'pop': meta['a'] * POP_PER_KM2, 'troops': 0,
                    'garrison': pid, 'conquest': False, 'recruited': 0.0,
                    'b': {}, 'queue': [], 'public_mil': False,
                }
            self.pending_regions.add(region_i)
            return True, ''

    # ---------- 征兵 ----------
    def recruit(self, pid, region_i, count):
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            r = self.regions.get(int(region_i))
            if not r or r['owner'] != pid:
                return False, '不是你的地块'
            if r['conquest']:
                return False, '攻占得来的地块不能征兵'
            if int(region_i) in self.dmz:
                return False, '非军事区内禁止征兵'
            le = self.leases.get(int(region_i))
            if le and str(le['lessee']) == str(pid):
                return False, '租借的地块不能征兵（到期归还原主，保护原主人口）'
            cap = self._armlimit_cap(pid)
            if cap is not None and self._total_troops(pid) + count > cap:
                return False, '军备限制条约：总兵力上限 %d（当前 %d）' % (cap, self._total_troops(pid))
            count = int(count)
            if count <= 0:
                return False, '数量无效'
            cap = max(0, r['pop'] * MAX_RECRUIT_PCT - r['recruited'])
            if count > cap:
                return False, '超过征兵上限（该地人口的20%%，还可征 %d 人）' % int(cap)
            # 兵营（P3）：常备军训导体系降低征兵成本，1 元/兵 → 按等级折扣（0.85/0.75/0.65 元）
            # 商业法典（S10 科技）：征兵成本再 -20%（统一商法降低招募交易成本）
            disc = BARRACKS_RECRUIT_DISC[r['b'].get('barracks', 0) - 1] if r['b'].get('barracks') else 0.0
            disc += self._fx(pid, 'recruit_disc')
            cost = count * max(0.1, 1.0 - disc)
            if p.money < cost:
                return False, '资金不足（需 %d 元）' % int(cost)
            p.money -= cost
            r['pop'] -= count
            r['recruited'] += count
            r['troops'] += count
            return True, ''

    # ---------- 建造 / 升级 ----------
    def build(self, pid, region_i, btype):
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            spec = BUILDINGS.get(btype)
            if not spec:
                return False, '未知设施'
            r = self.regions.get(int(region_i))
            if not r or r['owner'] != pid:
                return False, '不是你的地块'
            cur = r['b'].get(btype, 0)
            if cur >= spec['max']:
                return False, '该设施已满级'
            if btype == 'fort' and int(region_i) in self.dmz:
                return False, '非军事区内禁止修建堡垒'
            # 行政院（S10）：每玩家全局限建 1 座（跨区域查重，含建造中队列），单级不可升级（max=1）
            if btype == 'administration':
                for ri2, rr2 in self.regions.items():
                    if rr2['owner'] == pid and (rr2['b'].get('administration')
                                                or any(q['type'] == 'administration' for q in rr2['queue'])):
                        return False, '行政院每国仅能建造一座'
            nxt = cur + 1
            cost = spec['cost'][nxt - 1]
            if p.money < cost:
                return False, '资金不足（需 %d 元）' % cost
            if btype == 'port' and not self._can_sail(int(region_i)):
                return False, '港口必须建在沿海或沿河的地块'
            if any(q['type'] == btype for q in r['queue']):
                return False, '该设施正在建造中'
            p.money -= cost
            r['queue'].append({'type': btype, 'lvl': nxt, 'left': spec['time'][cur]})
            return True, ''

    def demolish(self, pid, region_i, btype):
        """拆除（不返钱）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            r = self.regions.get(int(region_i))
            if not r or r['owner'] != pid:
                return False, '不是你的地块'
            if btype not in r['b']:
                return False, '该地没有此设施'
            del r['b'][btype]
            r['queue'] = [q for q in r['queue'] if q['type'] != btype]
            return True, ''

    # ---------- 解散军队（规则 4.3：不返还任何钱） ----------
    def disband(self, pid, region_i, count):
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            r = self.regions.get(int(region_i))
            if not r or r['garrison'] != pid:
                return False, '该地没有你的驻军'
            count = int(count)
            if count <= 0 or count > r['troops']:
                return False, '兵力数量无效'
            r['troops'] -= count
            self.pending_regions.add(int(region_i))
            return True, ''

    # ---------- 军情公开开关（规则 8：按地设置） ----------
    def set_mil(self, pid, region_i, public):
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            r = self.regions.get(int(region_i))
            if not r or r['owner'] != pid:
                return False, '不是你的地块'
            r['public_mil'] = bool(public)
            self.pending_regions.add(int(region_i))
            return True, ''

    # ---------- 调兵（按量拆分） ----------
    def send_troops(self, pid, from_i, to_i, count):
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            from_i, to_i = int(from_i), int(to_i)
            if from_i == to_i:
                return False, '出发地与目的地相同'
            r = self.regions.get(from_i)
            if not r or r['garrison'] != pid or r['troops'] <= 0:
                return False, '该地没有你的驻军'
            count = int(count)
            if count <= 0 or count > r['troops']:
                return False, '兵力数量无效'
            if not mdata.exists(to_i):
                return False, '目的地不存在'
            # 开局保护期：禁止攻击他人有主地块 / 有他人驻军的土地（打无主空地不受限）
            dst = self.regions.get(to_i)
            if dst and self._is_enemy_target(dst, pid):
                if self.sec < PEACE_SECONDS:
                    return False, '开局保护期（剩 %d 秒），禁止攻击玩家' % int(PEACE_SECONDS - self.sec)
                # 条约与宣战（规则 14）：攻击玩家领地必须已宣战；条约保护需先解除
                q = str(dst['owner']) if dst['owner'] is not None else str(dst['garrison'])
                pair = tuple(sorted((str(pid), q)))
                if pair in self.allies:
                    return False, '对方是你的同盟（盟友不可攻击；先在外交页解盟）'
                if pair in self.naps:
                    return False, '受互不侵犯条约保护（先在外交页撕毁条约）'
                if pair not in self.wars:
                    return False, '尚未对其宣战（外交页或地块面板先宣战）'
            # 寻路：先陆路 BFS（绕开无通行权的他人领地；盟友/宗主/获借道者可通行，
            # 规则 13.1/14/15）；不可达则跨海直航（出发地须有己方港口，公海任意通行）
            blocked = {i for i, rr in self.regions.items()
                       if rr['owner'] is not None and rr['owner'] != pid
                       and not self._can_pass(rr['owner'], pid)}
            path = mdata.find_path(from_i, to_i, blocked)
            if path:
                legs = [{'mode': 'land', 'km': mdata.segment_km(path[k], path[k + 1])}
                        for k in range(len(path) - 1)]
            else:
                if not r['b'].get('port'):
                    return False, '无陆路可达，且出发地未建港口（跨海需先建港口）'
                if not self._can_sail(from_i):
                    return False, '内陆港口无法出海（港口需建在沿海/沿河地块）'
                if not self._can_sail(to_i):
                    return False, '目的地不临水，无法跨海直航（只能登陆沿海/沿河地块）'
                path = [from_i, to_i]
                legs = [{'mode': 'sea', 'km': mdata.segment_km(from_i, to_i)}]
            r['troops'] -= count
            self.pending_regions.add(from_i)  # 兵力清零时归属显示需随增量更新
            dist = sum(l['km'] for l in legs)
            # P3 出发地建筑随军加成：
            #   高速公路 → 行军速度 +25%/+50%（接入 _speed_at，不动战斗公式）
            #   兵工厂   → 由此出兵的攻击加成（接入战斗有效兵力，快照旧军队无此字段按 0 处理）
            spd_mult = 1.0
            if r['b'].get('road'):
                spd_mult = 1.0 + ROAD_MARCH_BONUS[r['b']['road'] - 1]
            atk_b = ARSENAL_ATK_BONUS[r['b'].get('arsenal', 0) - 1] if r['b'].get('arsenal') else 0.0
            self.armies.append({
                'id': self.next_army_id, 'pid': pid, 'troops': count,
                'path': path, 'legs': legs, 'pos_km': 0.0, 'total_km': dist,
                'spd_mult': spd_mult, 'atk_b': atk_b,
            })
            self.next_army_id += 1
            return True, ''

    # ---------- 每秒 tick ----------
    def tick(self, dt):
        """推进一秒结算，返回本 tick 有变更的广播增量"""
        with self.lock:
            if self.phase != 'playing' and self.phase != 'finished':
                return None
            if self.phase == 'finished' or self.paused:
                return None  # 暂停时 tick 冻结
            self.sec += dt  # 对局计时（保护期用），暂停自然冻结
            dirty_regions = set()
            dirty_players = set()
            # 收拢 tick 外直接操作（殖民/出兵）标记的地块，随本秒增量广播
            if self.pending_regions:
                dirty_regions |= self.pending_regions
                self.pending_regions = set()

            # 1) 收入 + 农场人口 + 兵耗 + 建造进度
            for i, r in self.regions.items():
                owner = self.players.get(r['owner'])
                if not owner or not owner.alive:
                    continue
                # 收入：统一计算链（人口 × 人均[工厂+商业娱乐] × 负面折减 × 科技/国策收入倍率 × 经济同盟）
                income = self._region_income_per_sec(r, r['owner'])
                # 赌场（P3）：每秒收入随机波动（±，期望为正），只在结算此刻叠加
                if r['b'].get('casino'):
                    income *= 1.0 + random.uniform(CASINO_SWING[0], CASINO_SWING[1])
                owner.money += income * (1.0 - self._sanction_pct(r['owner'])) * dt
                # 农场：每分钟持续加人口（夜总会/赌场/兵营拖累该地增速，P3；移民政策/战时经济全局增速，S10）
                farm = r['b'].get('farm', 0)
                hosp = r['b'].get('hospital', 0)
                if farm:
                    r['pop'] += FARM_POP_PER_MIN[farm - 1] / 60.0 * self._pop_growth_mult(r, r['owner']) * dt
                    dirty_regions.add(i)
                # 医院（P3）：独立人口增长（医疗降低死亡率，不依赖农场，不受夜生活拖累）
                if hosp:
                    r['pop'] += HOSPITAL_POP_PER_MIN[hosp - 1] / 60.0 * dt
                    dirty_regions.add(i)
                # 民兵恢复（P3）：战后耗尽的民兵线性恢复，医院加速；旧快照无 mil_cool 字段按满员
                cool = r.get('mil_cool', 0)
                if cool > 0:
                    spd = HOSPITAL_MIL_SPEED[hosp - 1] if hosp else 1.0
                    r['mil_cool'] = max(0.0, cool - spd * dt)
                # 兵耗（营地减半）
                if r['troops'] > 0:
                    rate = UPKEEP_SOLDIER_CAMP if r['b'].get('camp') else UPKEEP_SOLDIER
                    owner.money -= r['troops'] * rate * dt
                    if owner.money < 0:
                        owner.money = 0  # 资金不透支（逃兵机制暂未实装）
                # 建造进度
                for q in r['queue']:
                    q['left'] -= dt
                    if q['left'] <= 0:
                        r['b'][q['type']] = q['lvl']
                        dirty_regions.add(i)
                if r['queue']:
                    r['queue'] = [q for q in r['queue'] if q['left'] > 0]
                    dirty_regions.add(i)
                dirty_players.add(r['owner'])

            # 1b) 岁币（规则 14.5）：每秒资金流，付不出则付余额下限
            for tid in list(self.tributes.keys()):
                t = self.tributes[tid]
                gp, tp = self.players.get(t['from']), self.players.get(t['to'])
                if (not gp or not gp.alive or not tp or not tp.alive):
                    del self.tributes[tid]
                    continue
                pay = min(t['rate'], max(gp.money, 0))
                gp.money -= pay
                tp.money += pay
                t['left'] -= dt
                dirty_players.add(t['from'])
                dirty_players.add(t['to'])
                if t['left'] <= 0:
                    del self.tributes[tid]

            # 1c) 最后通牒超时 → 自动宣战（规则 15.1）
            for prid in [k for k, pr in self.proposals.items() if pr['type'] == 'ultimatum']:
                pr = self.proposals[prid]
                if self.sec >= pr.get('deadline', 1e18):
                    del self.proposals[prid]
                    ok, res = self.declare_war(pr['from'], pr['to'])
                    if ok:
                        fn = self.players.get(pr['from'])
                        tn = self.players.get(pr['to'])
                        tag = '（背叛盟约）' if 'alliance' in res.get('broken', []) else ''
                        self.dip_log.append('⏰ %s 的最后通牒超时未接受，%s%s 向 %s 宣战！'
                                            % (fn.name if fn else '?', fn.name if fn else '?',
                                               tag, tn.name if tn else '?'))

            # 1d) 租借到期归还（规则 15.2）：管辖权与驻军一并回归原主
            for ri in list(self.leases.keys()):
                le = self.leases[ri]
                le['left'] -= dt
                r = self.regions.get(ri)
                if le['left'] <= 0:
                    del self.leases[ri]
                    if r is not None and r['owner'] == le['lessee']:
                        r['owner'] = le['orig']
                        r['garrison'] = le['orig']   # 未撤走的驻军由原主接收
                        r['conquest'] = False
                        self.pending_regions.add(ri)
                        fo = self.players.get(le['orig'])
                        self.dip_log.append('📅 租借期满：%s 归还 %s（含未撤走驻军）'
                                            % (mdata.get(ri).get('n', ri), fo.name if fo else '?'))

            # 1e) 贷款按秒扣还本息（规则 15.3），到期未清=债务违约
            for lid in list(self.loans.keys()):
                ln = self.loans[lid]
                lb, br = self.players.get(ln['lender']), self.players.get(ln['borrower'])
                if not lb or not lb.alive or not br or not br.alive:
                    del self.loans[lid]
                    continue
                ln['left'] -= dt
                pay = min(ln['per_tick'] * dt, max(br.money, 0))
                br.money -= pay
                lb.money += pay
                ln['remain'] -= pay
                dirty_players.add(ln['borrower'])
                dirty_players.add(ln['lender'])
                if ln['left'] <= 0:
                    del self.loans[lid]
                    if ln['remain'] > 1:
                        self.dip_log.append('💸 %s 债务违约：拖欠 %s %d 元'
                                            % (br.name, lb.name, int(ln['remain'])))
                        # 平衡修复：违约自动宣战（债权方武力追债），杜绝零成本白嫖
                        if self._tpair(ln['lender'], ln['borrower']) not in self.wars:
                            ok, res = self.declare_war(ln['lender'], ln['borrower'])
                            if ok:
                                tag = '（背叛盟约）' if 'alliance' in res.get('broken', []) else ''
                                self.dip_log.append('⚔ %s 自动向 %s 宣战追债%s'
                                                    % (lb.name, br.name, tag))

            # 1f) 情报可见权时效
            for iid in list(self.intel.keys()):
                it = self.intel[iid]
                it['left'] -= dt
                if it['left'] <= 0:
                    del self.intel[iid]

            # 1g) 雇佣兵期满撤军（规则 17.3）：军团归还原主
            for mid in list(self.mercs.keys()):
                mc = self.mercs[mid]
                fo = self.players.get(mc['orig'])
                ho = self.players.get(mc['hirer'])
                if not fo or not fo.alive:
                    # 原主出局：雇佣兵就地解散（归雇主）
                    del self.mercs[mid]
                    continue
                if not ho or not ho.alive:
                    mc['left'] = 0   # 雇主出局：立即撤军
                else:
                    mc['left'] -= dt
                if mc['left'] > 0:
                    continue
                self._merc_recall(mid, dt, dirty_players, '雇佣期满')

            # 1h) 联合制裁（规则 17.4）：成员按秒出资烧钱，目标收入被削减
            for sid in list(self.sanctions.keys()):
                s = self.sanctions[sid]
                tg = self.players.get(s['target'])
                s['left'] -= dt
                for m in list(s['members'].keys()):
                    mp = self.players.get(m)
                    cost = s['members'][m] * dt
                    if not mp or not mp.alive or mp.money < cost:
                        del s['members'][m]
                        if mp and mp.alive:
                            self.dip_log.append('🚫 %s 退出对 %s 的制裁（无力继续出资）'
                                                % (mp.name, tg.name if tg else '?'))
                        continue
                    mp.money -= cost   # 出资烧钱（维持制裁的成本）
                    dirty_players.add(m)
                if not s['members']:
                    del self.sanctions[sid]
                    self.dip_log.append('🚫 对 %s 的联合制裁瓦解' % (tg.name if tg else '?'))
                    dirty_players.add(s['target'])
                    continue
                if s['left'] <= 0:
                    del self.sanctions[sid]
                    self.dip_log.append('🚫 对 %s 的联合制裁到期结束' % (tg.name if tg else '?'))
                    dirty_players.add(s['target'])

            # 1i) 条约 IV：非军事区到期/失效；驻军权失效（地块易主/双方开战/一方出局）
            for ri in list(self.dmz.keys()):
                dz = self.dmz[ri]
                dz['left'] -= dt
                r = self.regions.get(ri)
                owner_ok = r is not None and r['owner'] in dz['parties']
                parties_ok = all(self.players.get(p) and self.players[p].alive
                                 for p in dz['parties'])
                if dz['left'] <= 0 or not owner_ok or not parties_ok:
                    del self.dmz[ri]
                    rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
                    if dz['left'] <= 0:
                        self.dip_log.append('🚧 非军事区解除：%s 恢复正常状态' % rn)
                    else:
                        self.dip_log.append('🚧 %s 的非军事区失效（地块易主或缔约方出局）' % rn)
            for ri in list(self.basing.keys()):
                b = self.basing[ri]
                r = self.regions.get(ri)
                host = self.players.get(b['host'])
                st = self.players.get(b['stantee'])
                if (r is None or r['owner'] != b['host'] or not host or not host.alive
                        or not st or not st.alive
                        or self._tpair(b['host'], b['stantee']) in self.wars):
                    del self.basing[ri]
                    gone = self._recall_parked_at(ri, b['stantee'])
                    rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
                    sn = st.name if st else '?'
                    self.dip_log.append('🎖 驻军权失效：%s 的驻军撤离 %s%s'
                                        % (sn, rn, '（无路可回，就地解散）' if gone else ''))

            # 2) 行军（海陆分段速度：陆 83km/s，海 166km/s）+ 行军兵耗（规则 4.2：无营地减半）
            arrived = []
            for a in self.armies:
                op = self.players.get(a['pid'])
                if op and op.alive and a['troops'] > 0:
                    op.money -= a['troops'] * UPKEEP_SOLDIER * dt
                    if op.money < 0:
                        op.money = 0
                    dirty_players.add(a['pid'])
                if a.get('parked'):
                    continue   # 驻军权：客军驻扎在授权方地块，原地待命
                remain = dt
                while remain > 1e-9 and a['pos_km'] < a['total_km']:
                    speed = self._speed_at(a)
                    adv = speed * remain
                    if a['pos_km'] + adv >= a['total_km']:
                        a['pos_km'] = a['total_km']
                        remain = 0
                    else:
                        a['pos_km'] += adv
                        remain = 0
                if a['pos_km'] >= a['total_km']:
                    arrived.append(a)
            if arrived:
                for a in arrived:
                    self.armies.remove(a)
                    self._army_arrive(a, dirty_regions)

            # 2.5) 海战检测：海上两支敌军距离 < 1000km 自动开战
            self._detect_sea_battles(dirty_regions)

            # 3) 战斗结算
            for i in list(self.battles.keys()):
                self._resolve_battle_tick(i, dt, dirty_players)
                dirty_regions.add(i)

            # 科技/国策在本 Tick 的经济、行军和战斗等效果消费点之后完成。
            # 因而 Tick 期间到期的节点从下一次 Tick 起统一生效，避免同一 Tick
            # 内不同子系统看到不同的已完成科技/国策集合。
            for sp, st in list(self.tree.items()):
                p = self.players.get(sp)
                if not p or not p.alive:
                    continue
                tp = st.get('tech_prog')
                if tp and self.sec >= tp['end_at']:
                    st['tech_prog'] = None
                    st['techs_done'].append(tp['id'])
                    dirty_players.add(sp)
                fp = st.get('focus_prog')
                if fp and self.sec >= fp['end_at']:
                    st['focus_prog'] = None
                    st['focus_done'].append(fp['id'])
                    node = FOCUS_TREE.get(fp['id'])
                    # 国策即时奖励只在完成转换时发放一次，并随快照持久化。
                    if node and node['fx'].get('dip_free_count'):
                        st['dip_free'] = st.get('dip_free', 0) + int(node['fx']['dip_free_count'])
                    dirty_players.add(sp)

            # 4) 出局与胜负
            for pid, p in list(self.players.items()):
                if p.alive and p.picked is not None and not any(
                        r['owner'] == pid for r in self.regions.values()) \
                        and not any(a['pid'] == pid for a in self.armies) \
                        and not any(pid in b.get('atk', {}) or b.get('def_pid') == pid
                                    for b in self.battles.values()):
                    p.alive = False
                    self.elim_order.append(pid)
                    dirty_players.add(pid)
                    self._cleanup_player(pid)
            alive = [p for p in self.players.values() if p.alive]
            if len(alive) <= 1 and self.phase == 'playing':
                self.phase = 'finished'
                self.winner = alive[0].pid if alive else None
                dirty_players = set(self.players.keys())

            self._gen += 1
            return {'dirty_regions': dirty_regions, 'dirty_players': dirty_players}

    def finish_summary(self):
        """终局结算：胜者 + 出局顺序 + 存活者最终地块数"""
        def _land(pid):
            return sum(1 for r in self.regions.values() if r['owner'] == pid)
        def _nm(pid):
            p = self.players.get(pid)
            return p.name if p else '?'
        return {
            'winner': self.winner,
            'elim': [{'pid': pid, 'name': _nm(pid), 'land': _land(pid)}
                     for pid in self.elim_order],
            'alive': [{'pid': p.pid, 'name': p.name, 'land': _land(p.pid)}
                      for p in self.players.values() if p.alive],
        }

    # ---------- MongoDB 快照（S7：断线重连/重启恢复） ----------
    def to_snapshot(self):
        with self.lock:
            return {
                'v': SNAPSHOT_VER,   # 快照版本号（v3 新增 trees/冷却字段；旧版本由 from_snapshot 兼容）
                'room_id': self.room_id,
                'phase': self.phase,
                'elim_order': list(self.elim_order),
                'players': {pid: {'name': p.name, 'color': p.color, 'money': p.money,
                                  'alive': p.alive, 'picked': p.picked, 'ready': p.ready}
                            for pid, p in self.players.items()},
                'regions': {str(i): dict(r) for i, r in self.regions.items()},
                'armies': [dict(a) for a in self.armies],
                'battles': {str(k): dict(b) for k, b in self.battles.items()},
                'pending_regions': [str(i) for i in self.pending_regions],
                'next_army_id': self.next_army_id,
                'winner': self.winner,
                'started_at': self.started_at,
                'gen': self._gen,
                'paused': self.paused,
                'pause_votes': list(self.pause_votes),
                'sec': self.sec,
                'proposals': [dict(p) for p in self.proposals.values()],
                'next_prop_id': self.next_prop_id,
                'passage': [list(k) for k in self.passage],
                'wars': [list(k) for k in self.wars],
                'allies': [list(k) for k in self.allies],
                'naps': [list(k) for k in self.naps],
                'tributes': {str(k): dict(v) for k, v in self.tributes.items()},
                'leases': {str(k): dict(v) for k, v in self.leases.items()},
                'loans': {str(k): dict(v) for k, v in self.loans.items()},
                'next_loan_id': self.next_loan_id,
                'intel': {str(k): dict(v) for k, v in self.intel.items()},
                'defpacts': [list(k) for k in self.defpacts],
                'mercs': {str(k): dict(v) for k, v in self.mercs.items()},
                'sanctions': {str(k): dict(v) for k, v in self.sanctions.items()},
                'next_sanction_id': self.next_sanction_id,
                'econunions': [list(k) for k in self.econunions],
                'techshares': [list(k) for k in self.techshares],
                'dmz': {str(k): dict(v) for k, v in self.dmz.items()},
                'basing': {str(k): dict(v) for k, v in self.basing.items()},
                'guarantees': [list(k) for k in self.guarantees],
                'secret_treaties': [[k, list(pr)] for (k, pr) in self.secret_treaties],
                'penalties': [{'kind': k, 'pair': list(pr), 'amts': {str(p): a for p, a in v.items()}}
                              for (k, pr), v in self.penalties.items()],
                'armlimits': [[list(k), v] for k, v in self.armlimits.items()],
                # ---- 双树 + 行动冷却（S10）：研究/国策进度按引擎时钟 sec 持久化，恢复后续走剩余时长 ----
                'trees': {str(sp): {'techs_done': list(st['techs_done']),
                                    'tech_prog': dict(st['tech_prog']) if st.get('tech_prog') else None,
                                    'focus_done': list(st['focus_done']),
                                    'focus_prog': dict(st['focus_prog']) if st.get('focus_prog') else None,
                                    'dip_free': int(st.get('dip_free', 0))}
                          for sp, st in self.tree.items()},
                'war_cd': {str(k): float(v) for k, v in self.war_cd.items()},
                'dip_cd': {str(k): float(v) for k, v in self.dip_cd.items()},
            }

    @classmethod
    def from_snapshot(cls, snap):
        g = cls(snap['room_id'], {})
        g.phase = snap['phase']
        g.elim_order = list(snap.get('elim_order', []))
        for pid, pd in snap.get('players', {}).items():
            p = MapPlayer(pid, pd['name'], pd.get('color', ''))
            p.money = pd.get('money', 0)
            p.alive = pd.get('alive', True)
            p.picked = pd.get('picked')
            p.ready = pd.get('ready', False)
            g.players[pid] = p
        g.regions = {int(i): dict(r) for i, r in snap.get('regions', {}).items()}
        g.armies = [dict(a) for a in snap.get('armies', [])]
        # 战场 key：数字 → int（地块战），其余保留字符串（海战）
        # 兼容旧格式（单攻方 atk_pid/atk_troops/atk_t0）→ 新多攻方 atk dict
        g.battles = {}
        for k, b in snap.get('battles', {}).items():
            key = int(k) if str(k).isdigit() else str(k)
            b = dict(b)
            if 'atk' not in b and 'atk_pid' in b:
                b['atk'] = {b['atk_pid']: {
                    'troops': b.get('atk_troops', 0), 't0': b.get('atk_t0', b.get('atk_troops', 0)),
                    'path': None, 'legs': None,   # 旧快照无返程路径：残兵无法返程，就地消失（可接受）
                }}
            if 'def_real' not in b:
                b['def_real'] = b.get('def_troops', 0)
            g.battles[key] = b
        g.pending_regions = set(int(i) for i in snap.get('pending_regions', []))
        g.next_army_id = snap.get('next_army_id', 1)
        g.winner = snap.get('winner')
        g.started_at = snap.get('started_at')
        g._gen = snap.get('gen', 0)
        g.paused = bool(snap.get('paused'))
        g.pause_votes = set(snap.get('pause_votes', []))
        g.sec = float(snap.get('sec', 0.0))
        g.proposals = {int(p['id']): p for p in snap.get('proposals', [])}
        g.next_prop_id = snap.get('next_prop_id', 1)
        g.passage = set((str(a), str(b)) for a, b in snap.get('passage', []))
        g.wars = set(tuple(sorted((str(a), str(b)))) for a, b in snap.get('wars', []))
        g.allies = set(tuple(sorted((str(a), str(b)))) for a, b in snap.get('allies', []))
        g.naps = set(tuple(sorted((str(a), str(b)))) for a, b in snap.get('naps', []))
        g.tributes = {int(k): v for k, v in snap.get('tributes', {}).items()}
        g.leases = {int(k): v for k, v in snap.get('leases', {}).items()}
        g.loans = {int(k): v for k, v in snap.get('loans', {}).items()}
        g.next_loan_id = snap.get('next_loan_id', 1)
        g.intel = {int(k): v for k, v in snap.get('intel', {}).items()}
        g.defpacts = set(tuple(sorted((str(a), str(b)))) for a, b in snap.get('defpacts', []))
        g.mercs = {int(k): v for k, v in snap.get('mercs', {}).items()}
        g.sanctions = {int(k): v for k, v in snap.get('sanctions', {}).items()}
        g.next_sanction_id = snap.get('next_sanction_id', 1)
        g.econunions = set(tuple(sorted((str(a), str(b)))) for a, b in snap.get('econunions', []))
        g.techshares = set(tuple(sorted((str(a), str(b)))) for a, b in snap.get('techshares', []))
        g.dmz = {int(k): v for k, v in snap.get('dmz', {}).items()}
        g.basing = {int(k): v for k, v in snap.get('basing', {}).items()}
        g.guarantees = set((str(a), str(b)) for a, b in snap.get('guarantees', []))
        g.secret_treaties = set((str(k), tuple(sorted((str(a), str(b)))))
                                for (k, ab) in snap.get('secret_treaties', [])
                                for a, b in [ab])
        g.penalties = {(str(e['kind']), tuple(sorted((str(e['pair'][0]), str(e['pair'][1]))))):
                       {str(p): float(a) for p, a in e['amts'].items()}
                       for e in snap.get('penalties', [])}
        g.armlimits = {tuple(sorted((str(a), str(b)))): int(cap)
                       for ab, cap in snap.get('armlimits', [])
                       for a, b in [ab]}
        # ---- 双树 + 行动冷却（S10）：旧快照无 v/trees 字段 → 全员空树（已完成科技/国策不追溯），不崩 ----
        g.tree = {str(sp): {'techs_done': list(st.get('techs_done', [])),
                            'tech_prog': dict(st['tech_prog']) if st.get('tech_prog') else None,
                            'focus_done': list(st.get('focus_done', [])),
                            'focus_prog': dict(st['focus_prog']) if st.get('focus_prog') else None,
                            'dip_free': int(st.get('dip_free', 0))}
                  for sp, st in snap.get('trees', {}).items()}
        g.war_cd = {str(k): float(v) for k, v in snap.get('war_cd', {}).items()}
        g.dip_cd = {str(k): float(v) for k, v in snap.get('dip_cd', {}).items()}
        return g

    # ---------- 行军 / 海战辅助 ----------
    def _speed_at(self, a):
        """军队当前位置的行军速度（按所在段 land/sea；P3：出发地高速公路全军加速；
        S10：后勤体系 +20% / 闪电战 +25% 全军行军速度修正）"""
        legs = a.get('legs') or []
        cum = 0.0
        march = 1.0 + self._fx(a['pid'], 'march')
        for leg in legs:
            cum += leg['km']
            if a['pos_km'] < cum:
                spd = SPEED_SEA if leg['mode'] == 'sea' else SPEED_LAND
                return spd * a.get('spd_mult', 1.0) * march   # 旧快照军队无 spd_mult 字段按 1 处理
        return SPEED_LAND * a.get('spd_mult', 1.0) * march

    def _on_sea(self, a):
        """军队当前是否在海段"""
        legs = a.get('legs') or []
        cum = 0.0
        for leg in legs:
            cum += leg['km']
            if a['pos_km'] < cum:
                return leg['mode'] == 'sea'
        return False

    def _army_lonlat(self, a):
        """军队当前位置（沿质心路径插值），用于海战距离判定"""
        path = a['path']
        d = a['pos_km']
        for k in range(len(path) - 1):
            ra, rb = mdata.get(path[k]), mdata.get(path[k + 1])
            if not ra or not rb:
                continue
            seg = mdata.haversine_km(ra['lon'], ra['lat'], rb['lon'], rb['lat'])
            if d <= seg or k == len(path) - 2:
                t = min(1.0, d / seg) if seg > 0 else 1.0
                return (ra['lon'] + (rb['lon'] - ra['lon']) * t,
                        ra['lat'] + (rb['lat'] - ra['lat']) * t)
            d -= seg
        r = mdata.get(path[-1]) if path else None
        return (r['lon'], r['lat']) if r else (0.0, 0.0)

    def _detect_sea_battles(self, dirty_regions):
        """海战（规则 7.2）：海上两支敌军距离 < 1000km 自动开战"""
        n = len(self.armies)
        for ai in range(n):
            a = self.armies[ai]
            if not self._on_sea(a):
                continue
            for bi in range(ai + 1, n):
                b = self.armies[bi]
                if b['pid'] == a['pid'] or not self._on_sea(b):
                    continue
                lon1, lat1 = self._army_lonlat(a)
                lon2, lat2 = self._army_lonlat(b)
                if mdata.haversine_km(lon1, lat1, lon2, lat2) >= SEA_BATTLE_KM:
                    continue
                # 双方锁定到战场，从行军列表移除
                key = 'sea%d_%d' % (min(a['id'], b['id']), max(a['id'], b['id']))
                self.armies.remove(a)
                self.armies.remove(b)
                self.battles[key] = {
                    'atk': {a['pid']: {
                        'troops': a['troops'], 't0': a['troops'],
                        'path': a['path'], 'legs': a['legs'], 'army': a,
                    }},
                    'def_pid': b['pid'], 'def_troops': b['troops'], 'def_t0': b['troops'],
                    'def_real': b['troops'],
                    'sea': True, 'lon': (lon1 + lon2) / 2, 'lat': (lat1 + lat2) / 2,
                    'def_army': b,
                }
                return  # 本 tick 只触发一场，避免索引错乱

    def _army_arrive(self, army, dirty_regions):
        """军队抵达目的地：
        - 非军事区（缔约双方军队）→ 原路调回
        - 驻军权地块（客军）→ 原地驻扎（不并入守军）
        - 无人且无驻军 → 驻扎
        - 己方地 → 并入驻军
        - 无主地有他人驻军 / 敌方占领地 → 开战"""
        i = army['path'][-1]
        dirty_regions.add(i)
        # 非军事区（规则 18.3）：缔约双方军队到达即被拒，原路调回
        dz = self.dmz.get(i)
        if dz and str(army['pid']) in dz['parties']:
            self._turn_back_army(army)
            self.armies.append(army)
            rn = mdata.get(i).get('n', i) if mdata.get(i) else i
            self.dip_log.append('🚧 %s 的军队被非军事区（%s）拒之门外，原路调回'
                                % (self.players[army['pid']].name, rn))
            return
        # 驻军权（规则 18.4）：客军到达授权方地块 → 原地驻扎（保留为独立军队，不参与防守）
        b = self.basing.get(i)
        if b and b['stantee'] == str(army['pid']) and b['host'] != str(army['pid']):
            r0 = self.regions.get(i)
            if r0 is not None and r0['owner'] == b['host'] \
                    and self._tpair(b['host'], b['stantee']) not in self.wars:
                army['parked'] = True
                self.armies.append(army)
                return
            # 授权已失效：原路调回
            del self.basing[i]
            self._turn_back_army(army)
            self.armies.append(army)
            self.dip_log.append('🎖 驻军权已失效，%s 的军队原路调回'
                                % self.players[army['pid']].name)
            return
        r = self.regions.get(i)
        if r is None:
            meta = mdata.get(i)
            r = self.regions[i] = {
                'owner': None, 'pop': meta['a'] * POP_PER_KM2, 'troops': 0,
                'garrison': army['pid'], 'conquest': False, 'recruited': 0.0,
                'b': {}, 'queue': [], 'public_mil': False,
            }
            r['troops'] += army['troops']
            return
        if r['owner'] is None:
            if r['troops'] > 0 and r['garrison'] != army['pid']:
                self._start_battle(i, army)   # 无主地相遇：与驻军开战
            else:
                r['garrison'] = army['pid']
                r['troops'] += army['troops']
            return
        if r['owner'] == army['pid']:
            r['troops'] += army['troops']
            return
        self._start_battle(i, army)

    def _start_battle(self, i, army):
        """开战：多进攻方结构（各自记账，杜绝第三方部队被吞）。
        守军为 0 时由民兵参战（等效兵力 = 人口 × MILITIA_PCT × 该地修正[兵营/黑市] × 恢复进度，
        纯民兵战无战利品；战后民兵耗尽进入恢复期）"""
        b = self.battles.get(i)
        if b:
            a = b['atk'].get(army['pid'])
            if a:
                a['troops'] += army['troops']
                a['t0'] += army['troops']
            else:
                b['atk'][army['pid']] = {
                    'troops': army['troops'], 't0': army['troops'],
                    'path': army['path'], 'legs': army['legs'],
                    'atk_b': army.get('atk_b', 0.0),   # 出兵地兵工厂随军加成（P3）
                }
            return
        r = self.regions[i]
        mil = 0
        if r['troops'] <= 0:
            # 民兵（P3）：人口 × 基础比例 × 该地修正（兵营扩编/黑市治安恶化） × 恢复进度（战后耗尽需恢复）
            # S10：守方玩家科技/国策民兵加成（工事学 +3% / 总动员 +4% / 爱国主义 +2%，加法叠加）
            garrison = r['garrison']
            ratio = (MILITIA_PCT + self._fx(garrison, 'militia_add')) \
                * self._region_militia_mult(r) * self._militia_avail(r)
            mil = int(r['pop'] * ratio)
            if mil > 0:
                r['mil_cool'] = MILITIA_RECOVER_SECS   # 民兵参战后耗尽，重新进入恢复期
        self.battles[i] = {
            'atk': {army['pid']: {
                'troops': army['troops'], 't0': army['troops'],
                'path': army['path'], 'legs': army['legs'],
                'atk_b': army.get('atk_b', 0.0),       # 出兵地兵工厂随军加成（P3）
            }},
            'def_pid': r['garrison'],
            'def_troops': r['troops'] + mil, 'def_t0': r['troops'] + mil,
            'def_real': r['troops'],   # 真实军队（民兵不产生战利品）
        }
        # 守军离开驻军状态，锁定在战斗中
        r['troops'] = 0

    def _resolve_battle_tick(self, i, dt, dirty_players=None):
        """按比例损耗（P1/P3 已定稿：防御减伤型）：
        每秒损失 = max(对方当前有效兵力, 开战前对方兵力) × K ÷ (1 + 己方防御加成)
        有效兵力 = 兵力 × (1 + 研究院战斗力加成 + 兵工厂攻击加成[P3])
        开战前兵力×K 作为线性下限：保证均势约 1/K ≈ 67 秒分胜负，避免指数衰减僵局
        多进攻方：守方火力按各攻方兵力占比分摊，攻方火力合并输出"""
        b = self.battles[i]
        dfn = self.players.get(b['def_pid'])
        r = self.regions.get(i, {})
        # 守方防御加成：堡垒（P1/P3）+ 玩家国策防御加成（S10：国家英雄防守 +5%）
        def_bonus = FORT_DEF_BONUS[r['b'].get('fort', 0) - 1] if r.get('b', {}).get('fort') else 0.0
        def_bonus += self._fx(b['def_pid'], 'def')
        # 兵工厂（P3）：守方驻军享战场所在地的攻击加成；攻方用出兵地随军携带的加成（旧快照军队无字段按 0）
        ars_lvl = r.get('b', {}).get('arsenal', 0)
        ars_b = ARSENAL_ATK_BONUS[ars_lvl - 1] if ars_lvl else 0.0
        atk_total = sum(a['troops'] for a in b['atk'].values())
        atk_t0_total = sum(a['t0'] for a in b['atk'].values())
        atk_pow = 0.0
        for pid, a in b['atk'].items():
            p = self.players.get(pid)
            # 联盟精神（S10 国策）：与盟友共同作战（盟友亦与守方交战）时自己攻击 +10%
            ally_b = self._fx(pid, 'ally_atk') if self._fighting_with_ally(pid, b['def_pid']) else 0.0
            atk_pow += a['troops'] * (1 + (self._combat_bonus(pid) if p else 0)
                                      + ally_b + a.get('atk_b', 0))
        def_pow = b['def_troops'] * (1 + (self._combat_bonus(b['def_pid']) if dfn else 0) + ars_b)
        b['def_troops'] = max(0.0, b['def_troops'] - max(atk_pow, atk_t0_total) * BATTLE_K / (1 + def_bonus) * dt)
        for a in b['atk'].values():
            if atk_total <= 0:
                break
            share = a['troops'] / atk_total   # 守方火力按兵力占比分摊
            a['troops'] = max(0.0, a['troops'] - max(def_pow, b['def_t0']) * BATTLE_K * share * dt)
        if b['def_troops'] <= 0 or atk_total <= 0:
            self._end_battle(i, b, dirty_players)

    def _retreat_army(self, pid, troops, path, legs):
        """残兵原路返程（多攻方混战未获占领者）；旧快照战场无路径时残兵就地消失"""
        if troops <= 0 or not path or not legs:
            return
        self.armies.append({
            'id': self.next_army_id, 'pid': pid, 'troops': troops,
            'path': list(reversed(path)), 'legs': [dict(l) for l in reversed(legs)],
            'pos_km': 0.0, 'total_km': sum(l['km'] for l in legs),
        })
        self.next_army_id += 1

    def _end_battle(self, i, b, dirty_players=None):
        del self.battles[i]
        atk_alive = {pid: a for pid, a in b['atk'].items() if a['troops'] > 0}
        # ---- 海战：无占地奖励，胜者残兵继续原航程 ----
        if b.get('sea'):
            if not atk_alive and b['def_troops'] <= 0:
                return  # 两败俱伤
            winner_atk = b['def_troops'] <= 0
            if winner_atk:
                wp = max(atk_alive, key=lambda p: atk_alive[p]['troops'])
                lp = b['def_pid']
                loot = (b.get('def_real') or b['def_t0']) * WAR_LOOT_PCT
                src = atk_alive[wp].get('army') or {}
            else:
                wp = b['def_pid']
                lp = max(b['atk'], key=lambda p: b['atk'][p]['t0'])
                loot = sum(a['t0'] for a in b['atk'].values()) * WAR_LOOT_PCT
                src = b.get('def_army') or {}
            w = self.players.get(wp)
            if w and lp:
                w.money += loot
                if dirty_players is not None:
                    dirty_players.add(wp)
                    dirty_players.add(lp)
            remain = atk_alive[wp]['troops'] if winner_atk else b['def_troops']
            if remain > 0 and src:
                nav = dict(src)
                nav['troops'] = remain
                self.armies.append(nav)   # 胜者残兵继续原航程
            return
        r = self.regions.get(i)
        if not r:
            return
        # ---- 地块战：守方归零 → 最强攻方占领；攻方全灭 → 守方守住 ----
        if b['def_troops'] <= 0 and atk_alive:
            winner = 'atk'
            winner_pid = max(atk_alive, key=lambda p: atk_alive[p]['troops'])
        elif not atk_alive and b['def_troops'] > 0:
            winner = 'def'
        elif not atk_alive and b['def_troops'] <= 0:
            winner = None
        else:
            return  # 双方均有存活：理论不出现（归零即结算），保险不处理
        # 战利品：开战前对方真实军队 × 1/5（民兵不计战利品）
        wp = lp = None
        loot = 0.0
        if winner == 'atk':
            wp, lp = winner_pid, b['def_pid']
            loot = (b.get('def_real') or 0) * WAR_LOOT_PCT
        elif winner == 'def':
            wp, lp = b['def_pid'], max(b['atk'], key=lambda p: b['atk'][p]['t0'])
            loot = sum(a['t0'] for a in b['atk'].values()) * WAR_LOOT_PCT
        if wp and lp:
            w = self.players.get(wp)
            if w:
                w.money += loot
                if dirty_players is not None:
                    dirty_players.add(wp)
                    dirty_players.add(lp)
        if winner == 'atk':
            if r['owner'] is None:
                # 无主地战斗胜利：只获驻军权，不占领
                r['garrison'] = wp
                r['troops'] = atk_alive[wp]['troops']
            else:
                # 进攻方继承地块（保留设施与人口），攻占得来不能征兵
                r['owner'] = wp
                r['garrison'] = wp
                r['troops'] = atk_alive[wp]['troops']
                r['conquest'] = True
                r['recruited'] = 0.0
                # 占领掠夺（平衡修复）：胜者按该地人口 ×2 元索取战争赔款，从败方全局资金扣除
                loser = self.players.get(b['def_pid'])
                if loser and loser.alive:
                    pl = min(r['pop'] * WAR_POP_PLUNDER, max(loser.money, 0))
                    if pl > 0:
                        loser.money -= pl
                        w2 = self.players.get(wp)
                        if w2:
                            w2.money += pl
                        if dirty_players is not None:
                            dirty_players.add(b['def_pid'])
            # 未获占领的其余攻方残兵原路返程
            for pid, a in atk_alive.items():
                if pid != wp:
                    self._retreat_army(pid, a['troops'], a.get('path'), a.get('legs'))
        elif winner == 'def':
            # 守方守住：地块归属不变；纯民兵防守时民兵战后耗尽（不变成正规军）
            r['troops'] = b['def_troops'] if b.get('def_real', 0) > 0 else 0
        else:
            # 两败俱伤
            r['troops'] = 0
            if r['owner'] is None:
                del self.regions[i]

    # ---------- 外交提案（规则 13：借道 / 交易 / 赠送） ----------
    # 联合出兵无需专门机制：多攻方战场天然支持（各自出兵同一目标即可）
    # 集资建设施 = 赠送资金 + 对方就地建造
    def _clean_side(self, side):
        """规范化提案一侧 payload：{'money','troops','src','dst','region'}"""
        side = side or {}

        def _ri(v):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None
        return {
            'money': int(side.get('money') or 0),
            'troops': int(side.get('troops') or 0),
            'src': _ri(side.get('src')),      # 军队来源地（出兵方驻军地）
            'dst': _ri(side.get('dst')),      # 军队送入地（接收方领土）
            'region': _ri(side.get('region')),  # 转让领土
        }

    @staticmethod
    def _clean_intel_payload(give, want, term):
        """Validate and normalize the fields that an intel proposal settles."""
        if give is None:
            give = {}
        if not isinstance(give, dict):
            raise ValueError('情报价格格式无效')
        if set(give) - {'money'}:
            raise ValueError('情报提案只能包含价格，不能附带其他出价条件')

        if want is None:
            want = {}
        if not isinstance(want, dict):
            raise ValueError('情报提案的要求字段格式无效')
        if want:
            raise ValueError('情报提案不能附带要求条件')

        def _integer(value, label, missing_as_zero=False):
            if value is None and missing_as_zero:
                return 0
            if isinstance(value, bool):
                raise ValueError('%s必须是整数' % label)
            if isinstance(value, int):
                return value
            if isinstance(value, float):
                if not value.is_integer():
                    raise ValueError('%s必须是整数' % label)
                return int(value)
            if isinstance(value, str) and value.strip():
                try:
                    return int(value)
                except (TypeError, ValueError, OverflowError):
                    pass
            raise ValueError('%s必须是整数' % label)

        price = _integer(give.get('money', 0), '情报价格', missing_as_zero=True)
        if price < 0:
            raise ValueError('情报价格不能为负数')
        duration = _integer(term, '情报时效')
        if duration <= 0 or duration > 86400:
            raise ValueError('情报时效需在 1~86400 秒')
        return {'money': price}, {}, duration

    @staticmethod
    def _money_only(side):
        """条约类 payload：只保留资金字段（作为违约金条款）"""
        side = side or {}
        try:
            money = int(side.get('money') or 0)
        except (TypeError, ValueError):
            money = 0
        return {'money': money, 'troops': 0, 'src': None, 'dst': None, 'region': None}

    def _check_side(self, side, giver, taker):
        """校验一侧 payload 当前是否可执行。返回错误消息或 None"""
        if side['money'] < 0 or side['troops'] < 0:
            return '数额不能为负'
        gp = self.players.get(giver)
        if side['money'] > 0:
            if not gp or not gp.alive:
                return '出价方不存在或已出局'
            if gp.money < side['money']:
                return '资金不足（需 %d 元）' % side['money']
        if side['troops'] > 0:
            r = self.regions.get(side['src'])
            if not r or r['garrison'] != giver or r['troops'] < side['troops']:
                return '部队来源地驻军不足'
            dst_r = self.regions.get(side['dst'])
            if not dst_r or dst_r['owner'] != taker:
                return '军队送入地必须是对方领土'
            if side['src'] in self.battles:
                return '部队来源地交战中'
            # 援助行军同样受借道规则约束
            blocked = {i for i, rr in self.regions.items()
                       if rr['owner'] is not None and rr['owner'] != giver
                       and not self._can_pass(rr['owner'], giver)}
            if not mdata.find_path(side['src'], side['dst'], blocked) \
                    and not self.regions.get(side['src'], {}).get('b', {}).get('port'):
                return '军队无陆路可达且来源地未建港口'
        if side['region'] is not None:
            r = self.regions.get(side['region'])
            if not r or r['owner'] != giver:
                return '转让地块必须属于出价方'
            if side['region'] in self.battles:
                return '该地块交战中，无法转让'
        return None

    def _exec_side(self, side, giver, taker, dirty):
        """执行一侧 payload（资金/军队/领土），调用前须 _check_side 通过"""
        gp, tp = self.players[giver], self.players[taker]
        if side['money'] > 0:
            gp.money -= side['money']
            tp.money += side['money']
        if side['region'] is not None:
            r = self.regions[side['region']]
            r['owner'] = taker
            r['garrison'] = taker   # 该地驻军（含部队）随之易主
            r['conquest'] = False   # 友好转让：可征兵
            r['recruited'] = 0.0
            dirty.add(side['region'])
        if side['troops'] > 0:
            # 军事援助：从 src 拆兵，自动行军至 dst（路线校验已在 _check_side）
            self.regions[side['src']]['troops'] -= side['troops']
            self.pending_regions.add(side['src'])
            blocked = {i for i, rr in self.regions.items()
                       if rr['owner'] is not None and rr['owner'] != giver
                       and not self._can_pass(rr['owner'], giver)}
            path = mdata.find_path(side['src'], side['dst'], blocked)
            if path:
                legs = [{'mode': 'land', 'km': mdata.segment_km(path[k], path[k + 1])}
                        for k in range(len(path) - 1)]
            else:
                path = [side['src'], side['dst']]
                legs = [{'mode': 'sea', 'km': mdata.segment_km(side['src'], side['dst'])}]
            self.armies.append({
                'id': self.next_army_id, 'pid': taker, 'troops': side['troops'],
                'path': path, 'legs': legs, 'pos_km': 0.0,
                'total_km': sum(l['km'] for l in legs),
            })
            self.next_army_id += 1

    def _turn_back_army(self, army):
        """军队原路调回：镜像已走路段（不改变归属，原地调头返程）"""
        legs, path, pos = army['legs'], army['path'], army['pos_km']
        if legs and pos >= army['total_km']:
            # 已抵达终点：整段原路调回
            army['path'] = list(reversed(path))
            army['legs'] = [dict(l) for l in reversed(legs)]
        else:
            cum = 0.0
            idx, prog = len(legs) - 1, legs[-1]['km'] if legs else 0.0
            for k, l in enumerate(legs):
                if cum + l['km'] > pos:
                    idx, prog = k, pos - cum
                    break
                cum += l['km']
            army['path'] = list(reversed(path[:idx + 1]))
            army['legs'] = [{'mode': legs[idx]['mode'], 'km': prog}] \
                + [{'mode': legs[k]['mode'], 'km': legs[k]['km']} for k in range(idx - 1, -1, -1)]
        army['pos_km'] = 0.0
        army['total_km'] = sum(l['km'] for l in army['legs'])

    def _merc_recall(self, mid, dt, dirty_players, reason):
        """雇佣兵撤军（期满/提前解约/雇主出局共用）：军团归还原主"""
        mc = self.mercs[mid]
        fo = self.players.get(mc['orig'])
        recalled = False
        # 仍在途的军团：原路调回
        for a in self.armies:
            if a['id'] == mid and a['pid'] == mc['hirer'] and a['pos_km'] < a['total_km']:
                self._merc_recall_in_transit(a, mc, dirty_players)
                recalled = True
                break
        if recalled:
            del self.mercs[mid]
            self.dip_log.append('🪖 %s：%s 的军团撤离返程' % (reason, fo.name))
            return
        # 已并入驻地：从雇主驻地抽回同等兵力（战损不足则撤现存）
        r = self.regions.get(mc['dst'])
        if r is not None and r['garrison'] == mc['hirer'] and r['troops'] > 0:
            n = min(r['troops'], mc['troops'])
            r['troops'] -= n
            self.pending_regions.add(mc['dst'])
            ok2, err2 = self._merc_recall_from_region(mc['dst'], mc['orig'], mc['home'], n)
            del self.mercs[mid]
            if ok2:
                self.dip_log.append('🪖 %s：%s 的军团（%d 兵）撤离 %s 返程'
                                    % (reason, fo.name, n, mdata.get(mc['dst']).get('n', mc['dst'])))
            else:
                self.dip_log.append('🪖 %s：%s 的军团就地解散（%s）' % (reason, fo.name, err2))
            return
        # 军团正处战场/驻军未归：宽限等待，超宽限期按失联解散
        mc['grace'] = mc.get('grace', 60.0) - dt
        if mc['grace'] <= 0:
            del self.mercs[mid]
            self.dip_log.append('🪖 %s：%s 的军团失联解散' % (reason, fo.name))

    def _merc_recall_in_transit(self, army, mc, dirty_players):
        """雇佣兵仍在途：原路调回原主 home（军团易主为原主）"""
        self._turn_back_army(army)
        army['pid'] = mc['orig']
        dirty_players.add(mc['orig'])

    def _recall_parked_at(self, ri, stantee):
        """驻军权失效：召回驻扎在 ri 的客军（撤回本国领地；无路可回则就地解散）。
        返回是否有军队被解散"""
        dissolved = False
        for a in list(self.armies):
            if a.get('parked') and a['path'][-1] == ri and str(a['pid']) == str(stantee):
                if self._parked_go_home(a):
                    dissolved = True
        return dissolved

    def _parked_go_home(self, army):
        """驻扎军队撤回本国任一领地（优先原出发地）。返回 True=已就地解散"""
        pid = army['pid']
        from_i = army['path'][-1]
        home = None
        if army['path'][0] != from_i \
                and self.regions.get(army['path'][0], {}).get('owner') == pid:
            home = army['path'][0]   # 原出发地仍是本国领土
        else:
            homes = self._player_regions(pid)
            if homes:
                home = min(homes, key=lambda i: mdata.segment_km(from_i, i))
        if home is None:
            self.armies.remove(army)
            return True
        blocked = {j for j, rr in self.regions.items()
                   if rr['owner'] is not None and rr['owner'] != pid
                   and not self._can_pass(rr['owner'], pid)}
        path = mdata.find_path(from_i, home, blocked)
        if path:
            legs = [{'mode': 'land', 'km': mdata.segment_km(path[k], path[k + 1])}
                    for k in range(len(path) - 1)]
        elif self.regions.get(from_i, {}).get('b', {}).get('port'):
            path = [from_i, home]
            legs = [{'mode': 'sea', 'km': mdata.segment_km(from_i, home)}]
        else:
            self.armies.remove(army)
            return True
        army['parked'] = False
        army['path'] = path
        army['legs'] = legs
        army['pos_km'] = 0.0
        army['total_km'] = sum(l['km'] for l in legs)
        return False

    def _merc_recall_from_region(self, ri, orig, home, troops):
        """雇佣兵已并入驻地：从 ri 抽 troops 兵按路返家 home。返回 (ok, err)"""
        blocked = {j for j, rr in self.regions.items()
                   if rr['owner'] is not None and rr['owner'] != orig
                   and not self._can_pass(rr['owner'], orig)}
        path = mdata.find_path(ri, home, blocked)
        if path:
            legs = [{'mode': 'land', 'km': mdata.segment_km(path[k], path[k + 1])}
                    for k in range(len(path) - 1)]
        elif self.regions.get(ri, {}).get('b', {}).get('port'):
            path = [ri, home]
            legs = [{'mode': 'sea', 'km': mdata.segment_km(ri, home)}]
        else:
            return False, '无路返家且驻地未建港口，军团就地解散'
        self.armies.append({
            'id': self.next_army_id, 'pid': orig, 'troops': troops,
            'path': path, 'legs': legs, 'pos_km': 0.0,
            'total_km': sum(l['km'] for l in legs),
        })
        self.next_army_id += 1
        return True, ''

    def _sanction_pct(self, pid):
        """联合制裁效果与成员总出资挂钩（平衡修复：原固定 15%/成员，1 元/秒即可白嫖削减）：
        目标收入削减% = 全体成员每秒总出资 ÷ 目标每秒收入，封顶 50%——烧钱比 1:1，伤敌一千自损八百。
        制裁韧性（S10 国策）：受制裁方收入损失 ×0.5（同样的出资买到减半效果）"""
        sp = str(pid)
        rate = 0.0
        for s in self.sanctions.values():
            if s['target'] == sp:
                rate += sum(s['members'].values())
        if rate <= 0:
            return 0.0
        pct = SANCTION_PCT_CAP
        income = self._player_income_rate(pid)
        if income > 0:
            pct = min(rate / income, SANCTION_PCT_CAP)
        return pct * (1.0 - self._fx(pid, 'sanction_resist'))

    def sanction_leave(self, pid, sid):
        """制裁成员单方退出（目标亦可被动等待瓦解）"""
        with self.lock:
            s = self.sanctions.get(int(sid))
            if not s or str(pid) not in s['members']:
                return False, '你不是该制裁的参与方'
            del s['members'][str(pid)]
            tg = self.players.get(s['target'])
            if not s['members']:
                del self.sanctions[int(sid)]
                self.dip_log.append('🚫 对 %s 的联合制裁瓦解' % (tg.name if tg else '?'))
            else:
                self.dip_log.append('🚫 %s 退出对 %s 的制裁' % (self.players[pid].name, tg.name if tg else '?'))
            return True, {'target': s['target']}

    def dip_propose(self, pid, to_pid, ptype, give, want, note='', term=0, target=None, secret=False):
        """发起外交提案。类型：
        passage=借道 trade=交易 gift=赠送 alliance=结盟 nap=互不侵犯
        ceasefire=停战/调停(交战方可附割地赔款条款) tribute=岁币 ultimatum=最后通牒
        lease=租借领土 loan=战争贷款 intel=情报交易
        defpact=共同防御 merc=雇佣兵 sanction=联合制裁(target=被制裁方)
        econunion=经济同盟 techshare=技术共享 dmz=非军事区 basing=驻军权
        guarantee=安全保证(from=被保证方请求, to=保证方)
        secret=True = 秘密缔约（仅条约类：不公开广播，仅双方可见）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '你不能发起提案'
            if str(pid) == str(to_pid):
                return False, '不能对自己提案'
            q = self.players.get(to_pid)
            if not q or not q.alive:
                return False, '对方不存在或已出局'
            # 外交提案冷却（S10 新机制，国策「万国公报/大国地位」的修正对象）：
            # 冷却期内可消耗树状态 dip_free（免冷却次数）强制发起；计入所有提案类型（现实语义：外交照会需走流程）
            until = self.dip_cd.get(str(pid), 0)
            use_free = False
            if self.sec < until:
                st = self._tstate(pid)
                if st['dip_free'] > 0:
                    use_free = True
                else:
                    return False, '外交行动冷却中（剩 %d 秒）' % int(until - self.sec)
            TYPES = ('passage', 'trade', 'gift', 'alliance', 'nap', 'ceasefire', 'tribute',
                     'ultimatum', 'lease', 'loan', 'intel', 'defpact', 'merc', 'sanction',
                     'econunion', 'techshare', 'dmz', 'basing', 'guarantee',
                     'armlimit', 'arbitrate')
            SECRETABLE = ('alliance', 'nap', 'defpact', 'econunion', 'techshare', 'guarantee',
                          'armlimit')
            if ptype not in TYPES:
                return False, '未知提案类型'
            if ptype == 'intel':
                try:
                    give, want, term = self._clean_intel_payload(give, want, term)
                except ValueError as exc:
                    return False, str(exc)
            else:
                give = self._clean_side(give)
                want = self._clean_side(want)
            pair = tuple(sorted((str(pid), str(to_pid))))
            if ptype in ('passage', 'alliance', 'nap', 'econunion', 'techshare', 'guarantee'):
                # give.money/want.money = 双方各自违约金（可选，撕毁/背叛时自动赔付对方）
                give = self._money_only(give)
                want = self._money_only(want)
                if give['money'] < 0 or want['money'] < 0:
                    return False, '违约金不能为负'
                if ptype in ('alliance', 'nap') and (pair in self.allies or pair in self.naps):
                    return False, '双方已有同盟或互不侵犯条约'
                if ptype in ('econunion', 'techshare'):
                    coll = self.econunions if ptype == 'econunion' else self.techshares
                    if pair in coll:
                        return False, '双方已有该条约'
                    if pair in self.wars:
                        return False, '交战双方不能缔结该条约'
                if ptype == 'guarantee':
                    # 安全保证（规则 19.2）：from=被保证方请求保护，to=保证方；单向防御义务
                    if pair in self.wars:
                        return False, '交战双方不能缔结安全保证'
                    for g in self.guarantees:
                        if set(g) == {str(pid), str(to_pid)}:
                            return False, '该安全保证已存在'
            elif ptype == 'ceasefire':
                # 停战/和平条约（规则 17.1）：from 与 to 交战时可附割地赔款条款（原子生效）；
                # from 为第三方 = 调停，不允许条款
                at_war_pair = pair in self.wars
                has_terms = (give['money'] or give['troops'] or give['region'] is not None
                             or want['money'] or want['troops'] or want['region'] is not None)
                if at_war_pair:
                    if has_terms:
                        err = self._check_side(give, pid, to_pid)
                        if err:
                            return False, '和平条款有误：%s' % err
                        err = self._check_side(want, to_pid, pid)
                        if err:
                            return False, '和平条款有误：%s' % err
                else:
                    if not any(str(to_pid) in pr for pr in self.wars):
                        return False, '对方未处于交战状态，无需停战'
                    if has_terms:
                        return False, '第三方调停不能附带条款'
                    give = want = self._clean_side({})
            elif ptype == 'defpact':
                # 共同防御（规则 17.2）：一方被宣战时另一方自动参战
                give = want = self._clean_side({})
                if pair in self.defpacts:
                    return False, '双方已有共同防御条约'
                if pair in self.wars:
                    return False, '交战双方不能缔结共同防御条约'
            elif ptype == 'merc':
                # 雇佣兵（规则 17.3）：give.troops/src/dst=出借军团部署，want.money=一次性雇佣费，term=雇佣时长
                if give['troops'] <= 0:
                    return False, '必须出借军队'
                if want['troops'] or want['region'] is not None:
                    return False, '雇佣费只能是资金'
                term = int(term or 0)
                if term <= 0 or term > 86400:
                    return False, '雇佣时长需在 1~86400 秒'
                err = self._check_side(give, pid, to_pid)
                if err:
                    return False, '出兵有误：%s' % err
                err = self._check_side(want, to_pid, pid)
                if err:
                    return False, '雇佣费有误：%s' % err
            elif ptype == 'sanction':
                # 联合制裁（规则 17.4）：give.money=发起方每秒出资，want.money=受邀方每秒出资，target=被制裁方
                if give['money'] <= 0 or want['money'] <= 0:
                    return False, '双方每秒出资都必须大于 0'
                if give['troops'] or give['region'] is not None \
                        or want['troops'] or want['region'] is not None:
                    return False, '制裁出资只能是资金'
                t = self.players.get(str(target))
                if not t or not t.alive or str(target) in (str(pid), str(to_pid)):
                    return False, '制裁目标无效'
                term = int(term or 0)
                if term <= 0 or term > 86400:
                    return False, '制裁时长需在 1~86400 秒'
            elif ptype == 'dmz':
                # 非军事区（规则 18.3）：give.region=地块（须为双方之一领土），term=持续秒数
                if give['region'] is None:
                    return False, '必须指定非军事区地块'
                r = self.regions.get(give['region'])
                if not r or r['owner'] not in (str(pid), str(to_pid)):
                    return False, '非军事区地块必须属于双方之一'
                if give['region'] in self.battles:
                    return False, '该地块交战中，无法设为非军事区'
                if give['region'] in self.dmz:
                    return False, '该地块已是非军事区'
                term = int(term or 0)
                if term <= 0 or term > 86400:
                    return False, '非军事区持续时长需在 1~86400 秒'
            elif ptype == 'basing':
                # 驻军权（规则 18.4）：give.region=授权方地块（无期限可撤销），want.money=可选一次性租金
                if give['region'] is None:
                    return False, '必须指定驻军地块'
                r = self.regions.get(give['region'])
                if not r or r['owner'] != str(pid):
                    return False, '驻军地块必须属于你（授权方）'
                if give['region'] in self.battles:
                    return False, '该地块交战中，无法授予驻军权'
                if give['region'] in self.basing:
                    return False, '该地块已有驻军权'
                if want['money'] < 0 or want['troops'] or want['region'] is not None:
                    return False, '租金只能是资金'
            elif ptype == 'armlimit':
                # 军备限制（规则 21.1）：want.troops=双方总兵力上限（自动拦截征兵，可撤销）
                if want['troops'] <= 0:
                    return False, '必须约定兵力上限'
                if give['money'] or give['troops'] or give['region'] is not None \
                        or want['money'] or want['region'] is not None:
                    return False, '军备上限只能是兵力数字'
                if pair in self.wars:
                    return False, '交战双方不能缔结军备限制'
                if pair in self.armlimits:
                    return False, '双方已有军备限制条约'
            elif ptype == 'arbitrate':
                # 国际仲裁（规则 21.2）：to=仲裁人（第三方），target=争议对方，give.region=争议地块
                if give['region'] is None:
                    return False, '必须指定争议地块'
                if give['money'] or give['troops'] or give['src'] is not None or give['dst'] is not None \
                        or want['money'] or want['troops'] or want['region'] is not None:
                    return False, '仲裁不能附带其他条件'
                t = self.players.get(str(target))
                if not t or not t.alive or str(target) in (str(pid), str(to_pid)):
                    return False, '争议对方无效（不能是双方或仲裁人）'
                r = self.regions.get(give['region'])
                if not r or r['owner'] not in (str(pid), str(target)):
                    return False, '争议地块必须属于发起方或对方'
                if give['region'] in self.battles:
                    return False, '该地块交战中，无法仲裁'
            elif ptype == 'tribute':
                if give['money'] <= 0:
                    return False, '岁币金额必须大于 0'
                term = int(term or 0)
                if term <= 0 or term > 86400:
                    return False, '岁币持续时长需在 1~86400 秒'
            elif ptype == 'ultimatum':
                # 最后通牒：要求对方付出（want 由 to 付给 from），超时自动宣战
                if not (want['money'] or want['troops'] or want['region'] is not None):
                    return False, '通牒必须包含要求（资金/军队/地块）'
                term = int(term or 0) or 60
                if term <= 0 or term > 3600:
                    return False, '通牒时限需在 1~3600 秒'
                err = self._check_side(want, to_pid, pid)
                if err:
                    return False, '要求有误：%s' % err
            elif ptype == 'lease':
                # 租借领土：give.region=出租地块（须为本人领土），give.money=一次性租金
                if give['region'] is None:
                    return False, '租借必须指定地块'
                r = self.regions.get(give['region'])
                if not r or r['owner'] != pid:
                    return False, '出租地块必须属于你'
                if give['region'] in self.battles:
                    return False, '该地块交战中，无法出租'
                if give['region'] in self.leases:
                    return False, '该地块已处于租借中'
                term = int(term or 0)
                if term <= 0 or term > 86400:
                    return False, '租期需在 1~86400 秒'
            elif ptype == 'loan':
                # 战争贷款：give.money=本金（立即支付），want.money=到期还款总额
                if give['money'] <= 0 or want['money'] <= 0:
                    return False, '本金与还款总额都必须大于 0'
                term = int(term or 0)
                if term <= 0 or term > 86400:
                    return False, '贷款期限需在 1~86400 秒'
            elif ptype == 'intel':
                # 情报交易：to 付款购买对 from 军情的 term 秒可见权
                pass
            else:
                if ptype == 'gift' and (want['money'] or want['troops']
                                        or want['region'] is not None):
                    return False, '赠送类型不能要求回报'
                if not (give['money'] or give['troops'] or give['region'] is not None
                        or want['money'] or want['troops'] or want['region'] is not None):
                    return False, '提案内容不能为空'
                err = self._check_side(give, pid, to_pid)
                if err:
                    return False, '出价有误：%s' % err
                err = self._check_side(want, to_pid, pid)
                if err:
                    return False, '要求有误：%s' % err
            prop = {'id': self.next_prop_id, 'type': ptype, 'from': str(pid), 'to': str(to_pid),
                    'give': give, 'want': want, 'note': str(note)[:100], 'ts': time.time(),
                    'term': int(term)}
            if ptype in SECRETABLE and secret:
                prop['secret'] = True
            if ptype in ('sanction', 'arbitrate'):
                prop['target'] = str(target)
            if ptype == 'ultimatum':
                prop['deadline'] = self.sec + prop['term']   # 游戏秒（暂停冻结，防暂停逃通牒）
            self.next_prop_id += 1
            self.proposals[prop['id']] = prop
            # 只在提案成功时消费免费次数。免费行动绕过当前冷却但不延长它；
            # 正常行动仍从成功时刻开始基础冷却。
            if use_free:
                self._tstate(pid)['dip_free'] -= 1
            else:
                self.dip_cd[str(pid)] = self.sec + DIP_CD_SECS
            return True, prop

    def dip_respond(self, pid, prop_id, accept):
        """应答提案：拒绝=删除；接受=借道授权 / 原子结算交易。
        结算前重新校验，任一条件已失效则整体失败（提案保留，可重试或拒绝）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            prop = self.proposals.get(int(prop_id))
            if not prop:
                return False, '提案不存在'
            if prop['to'] != str(pid):
                return False, '只有提案对象可以应答'
            if not accept:
                del self.proposals[prop['id']]
                return True, {'action': 'declined', 'prop': prop}
            if prop['type'] == 'passage':
                self.passage.add((prop['to'], prop['from']))  # to 授予 from 借道
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] in ('alliance', 'nap'):
                pair = tuple(sorted((prop['from'], prop['to'])))
                (self.allies if prop['type'] == 'alliance' else self.naps).add(pair)
                if prop.get('secret'):
                    self.secret_treaties.add((prop['type'], pair))
                if prop['give']['money'] > 0 or prop['want']['money'] > 0:
                    self.penalties[(prop['type'], pair)] = {
                        prop['from']: float(prop['give']['money']),
                        prop['to']: float(prop['want']['money'])}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] in ('econunion', 'techshare', 'guarantee'):
                pair = tuple(sorted((prop['from'], prop['to'])))
                if prop['type'] == 'econunion':
                    self.econunions.add(pair)
                elif prop['type'] == 'techshare':
                    self.techshares.add(pair)
                else:
                    # 安全保证：from=被保证方，to=保证方（方向性条约）
                    self.guarantees.add((prop['to'], prop['from']))
                if prop.get('secret'):
                    self.secret_treaties.add((prop['type'], pair))
                if prop['give']['money'] > 0 or prop['want']['money'] > 0:
                    self.penalties[(prop['type'], pair)] = {
                        prop['from']: float(prop['give']['money']),
                        prop['to']: float(prop['want']['money'])}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] == 'armlimit':
                pair = tuple(sorted((prop['from'], prop['to'])))
                self.armlimits[pair] = int(prop['want']['troops'])
                if prop.get('secret'):
                    self.secret_treaties.add((prop['type'], pair))
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] == 'arbitrate':
                # 仲裁人接受 = 受理（提案保留，等待裁决）；拒绝则删除提案
                r = self.regions.get(prop['give']['region'])
                if not r or r['owner'] not in (prop['from'], str(prop.get('target'))):
                    return False, '争议地块已被第三方占领，无法受理'
                prop['pending'] = True
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] == 'dmz':
                # 非军事区生效：现有驻军就地解散，限期内双方禁征兵/建堡垒/进驻
                ri = prop['give']['region']
                r = self.regions.get(ri)
                if not r or r['owner'] not in (prop['from'], prop['to']) or ri in self.battles:
                    return False, '条件已变化（地块易主或交战中）'
                self.dmz[ri] = {'left': float(prop['term']),
                                'parties': tuple(sorted((prop['from'], prop['to'])))}
                if r['troops'] > 0:
                    r['troops'] = 0
                    self.pending_regions.add(ri)
                    rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
                    self.dip_log.append('🚧 非军事区生效：%s 现有驻军就地解散' % rn)
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'region': ri}
            if prop['type'] == 'basing':
                # 驻军权生效：租金一次付清，客军此后可在授权方地块驻扎/出击
                ri = prop['give']['region']
                r = self.regions.get(ri)
                if not r or r['owner'] != prop['from'] or ri in self.battles:
                    return False, '条件已变化（地块易主或交战中）'
                if prop['want']['money'] > 0:
                    tp2 = self.players[prop['to']]
                    if tp2.money < prop['want']['money']:
                        return False, '应答方资金不足'
                    tp2.money -= prop['want']['money']
                    self.players[prop['from']].money += prop['want']['money']
                self.basing[ri] = {'host': prop['from'], 'stantee': prop['to']}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'region': ri}
            if prop['type'] == 'ceasefire':
                # 停战/和平条约（规则 17.1）：先验条款 → 结束战争 → 条款原子生效（割地赔款无法赖账）
                dirty = set()
                gv, wt = prop['give'], prop['want']
                has_terms = (gv['money'] or gv['troops'] or gv['region'] is not None
                             or wt['money'] or wt['troops'] or wt['region'] is not None)
                if has_terms:
                    err = self._check_side(gv, prop['from'], prop['to'])
                    if err:
                        return False, '出价方条件已变化：%s' % err
                    err = self._check_side(wt, prop['to'], prop['from'])
                    if err:
                        return False, '应答方条件已变化：%s' % err
                ended = 0
                if str(prop['to']) in {x for pr in self.wars for x in pr}:
                    for other in [o for pr in self.wars if str(prop['to']) in pr
                                  for o in pr if o != str(prop['to'])]:
                        pair = tuple(sorted((str(prop['to']), str(other))))
                        if pair in self.wars:
                            ended += self._ceasefire_end(prop['to'], other)
                            self.wars.discard(pair)
                            self.naps.add(pair)
                if has_terms:
                    self._exec_side(gv, prop['from'], prop['to'], dirty)
                    self._exec_side(wt, prop['to'], prop['from'], dirty)
                    self.pending_regions |= dirty
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'ended': ended}
            if prop['type'] == 'defpact':
                pair = tuple(sorted((prop['from'], prop['to'])))
                self.defpacts.add(pair)
                if prop.get('secret'):
                    self.secret_treaties.add((prop['type'], pair))
                if prop['give']['money'] > 0 or prop['want']['money'] > 0:
                    self.penalties[(prop['type'], pair)] = {
                        prop['from']: float(prop['give']['money']),
                        prop['to']: float(prop['want']['money'])}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] == 'merc':
                # 雇佣兵：雇佣费一次付清，军团以雇主名义行军作战；到期自动撤还原主
                err = self._check_side(prop['give'], prop['from'], prop['to'])
                if err:
                    return False, '出借方条件已变化：%s' % err
                err = self._check_side(prop['want'], prop['to'], prop['from'])
                if err:
                    return False, '应答方条件已变化：%s' % err
                dirty = set()
                if prop['want']['money'] > 0:
                    self._exec_side(prop['want'], prop['to'], prop['from'], dirty)
                aid = self.next_army_id
                self._exec_side(prop['give'], prop['from'], prop['to'], dirty)
                self.mercs[aid] = {'orig': prop['from'], 'hirer': prop['to'],
                                   'home': prop['give']['src'], 'dst': prop['give']['dst'],
                                   'troops': int(prop['give']['troops']),
                                   'left': float(prop['term']), 'grace': 60.0}
                self.pending_regions |= dirty
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'aid': aid}
            if prop['type'] == 'sanction':
                sid = self.next_sanction_id
                self.next_sanction_id += 1
                self.sanctions[sid] = {
                    'members': {prop['from']: float(prop['give']['money']),
                                prop['to']: float(prop['want']['money'])},
                    'target': prop['target'], 'left': float(prop['term'])}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'sid': sid}
            if prop['type'] == 'tribute':
                tid = self.next_prop_id
                self.next_prop_id += 1
                self.tributes[tid] = {'from': prop['from'], 'to': prop['to'],
                                      'rate': float(prop['give']['money']),
                                      'left': float(prop.get('term', 0))}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'tid': tid}
            if prop['type'] == 'ultimatum':
                # 最后通牒被接受：对方立即执行要求
                dirty = set()
                err = self._check_side(prop['want'], prop['to'], prop['from'])
                if err:
                    return False, '应答方条件已变化：%s' % err
                self._exec_side(prop['want'], prop['to'], prop['from'], dirty)
                del self.proposals[prop['id']]
                self.pending_regions |= dirty
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] == 'lease':
                # 租借领土：租金一次性支付，管辖权限时转移，到期自动归还
                err = self._check_side(self._clean_side({'money': prop['give']['money']}),
                                       prop['to'], prop['from'])
                if err:
                    return False, '应答方条件已变化：%s' % err
                ri = prop['give']['region']
                r = self.regions[ri]
                if r['owner'] != prop['from'] or ri in self.battles:
                    return False, '出租条件已变化（地块易主或交战中）'
                if prop['give']['money'] > 0:
                    self.players[prop['to']].money -= prop['give']['money']
                    self.players[prop['from']].money += prop['give']['money']
                r['owner'] = prop['to']
                r['garrison'] = prop['to']   # 驻军随管辖权易主
                r['conquest'] = False
                r['recruited'] = 0.0
                self.pending_regions.add(ri)
                self.leases[ri] = {'left': float(prop['term']), 'orig': prop['from'],
                                   'lessee': prop['to']}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            if prop['type'] == 'loan':
                # 战争贷款：本金立即转移，按秒扣还 want.money 总额，到期未清=违约
                gp, tp = self.players[prop['from']], self.players[prop['to']]
                if gp.money < prop['give']['money']:
                    return False, '出借方资金不足'
                gp.money -= prop['give']['money']
                tp.money += prop['give']['money']
                lid = self.next_loan_id
                self.next_loan_id += 1
                self.loans[lid] = {'lender': prop['from'], 'borrower': prop['to'],
                                   'remain': float(prop['want']['money']),
                                   'per_tick': float(prop['want']['money']) / prop['term'],
                                   'left': float(prop['term'])}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop, 'lid': lid}
            if prop['type'] == 'intel':
                # 情报交易：to 付款购买对 from 军情的 term 秒可见权（渗透堡垒）
                try:
                    give, want, duration = self._clean_intel_payload(
                        prop.get('give'), prop.get('want'), prop.get('term')
                    )
                except ValueError as exc:
                    return False, '情报提案数据无效：%s' % exc
                price = give['money']
                tp = self.players.get(prop.get('to'))
                fp = self.players.get(prop.get('from'))
                if not tp or not fp:
                    return False, '情报提案玩家状态无效'
                if tp.money < price:
                    return False, '买方资金不足'
                prop['give'] = give
                prop['want'] = want
                prop['term'] = duration
                if price > 0:
                    tp.money -= price
                    fp.money += price
                iid = self.next_prop_id
                self.next_prop_id += 1
                self.intel[iid] = {'about': prop['from'], 'viewer': prop['to'],
                                   'left': float(duration)}
                del self.proposals[prop['id']]
                return True, {'action': 'accepted', 'prop': prop}
            dirty = set()
            err = self._check_side(prop['give'], prop['from'], prop['to'])
            if err:
                return False, '出价方条件已变化：%s' % err
            err = self._check_side(prop['want'], prop['to'], prop['from'])
            if err:
                return False, '应答方条件已变化：%s' % err
            self._exec_side(prop['give'], prop['from'], prop['to'], dirty)
            self._exec_side(prop['want'], prop['to'], prop['from'], dirty)
            del self.proposals[prop['id']]
            self.pending_regions |= dirty
            return True, {'action': 'accepted', 'prop': prop}

    def dip_cancel(self, pid, prop_id):
        """发起方撤回提案"""
        with self.lock:
            prop = self.proposals.get(int(prop_id))
            if not prop or prop['from'] != str(pid):
                return False, '只有提案发起方可以撤回'
            del self.proposals[prop['id']]
            return True, prop

    def passage_revoke(self, pid, target):
        """单方撤销授予对方的借道许可（不影响已在途的军队）"""
        with self.lock:
            key = (str(pid), str(target))
            if key not in self.passage:
                return False, '你没有授予该玩家借道'
            self.passage.discard(key)
            return True, key

    # ---------- 驻军权（规则 18.4）：出击 / 撤离 / 撤销 ----------
    def base_march(self, pid, army_id, to_i):
        """客军出击：以驻扎地为起点向外行军（军队仍归客军所有）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            a = next((x for x in self.armies
                      if x['id'] == int(army_id) and str(x['pid']) == str(pid)), None)
            if not a or not a.get('parked'):
                return False, '没有你的驻扎军队'
            from_i = a['path'][-1]
            b = self.basing.get(from_i)
            if not b or b['stantee'] != str(pid):
                return False, '驻军权已失效'
            to_i = int(to_i)
            if to_i == from_i:
                return False, '目的地与驻地相同'
            if not mdata.exists(to_i):
                return False, '目的地不存在'
            dst = self.regions.get(to_i)
            if dst and self._is_enemy_target(dst, pid):
                if self.sec < PEACE_SECONDS:
                    return False, '开局保护期（剩 %d 秒），禁止攻击玩家' % int(PEACE_SECONDS - self.sec)
                q = str(dst['owner']) if dst['owner'] is not None else str(dst['garrison'])
                pair = self._tpair(pid, q)
                if pair in self.allies:
                    return False, '对方是你的同盟（盟友不可攻击）'
                if pair in self.naps:
                    return False, '受互不侵犯条约保护'
                if pair not in self.wars:
                    return False, '尚未对其宣战'
            blocked = {j for j, rr in self.regions.items()
                       if rr['owner'] is not None and rr['owner'] != pid
                       and not self._can_pass(rr['owner'], pid)}
            path = mdata.find_path(from_i, to_i, blocked)
            if path:
                legs = [{'mode': 'land', 'km': mdata.segment_km(path[k], path[k + 1])}
                        for k in range(len(path) - 1)]
            elif self.regions.get(from_i, {}).get('b', {}).get('port'):
                if not self._can_sail(from_i):
                    return False, '内陆港口无法出海（港口需建在沿海/沿河地块）'
                if not self._can_sail(to_i):
                    return False, '驻地不临水，无法跨海增援'
                path = [from_i, to_i]
                legs = [{'mode': 'sea', 'km': mdata.segment_km(from_i, to_i)}]
            else:
                return False, '无陆路可达，且驻地未建港口'
            a['parked'] = False
            a['path'] = path
            a['legs'] = legs
            a['pos_km'] = 0.0
            a['total_km'] = sum(l['km'] for l in legs)
            return True, {'region': from_i}

    def base_leave(self, pid, army_id, to_i=None):
        """客军撤离：离开驻扎地返回本国任一领地；无路可回则就地解散"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            if not p or not p.alive:
                return False, '玩家不存在'
            a = next((x for x in self.armies
                      if x['id'] == int(army_id) and str(x['pid']) == str(pid)), None)
            if not a or not a.get('parked'):
                return False, '没有你的驻扎军队'
            from_i = a['path'][-1]
            if to_i is not None:
                to_i = int(to_i)
                if to_i == from_i:
                    return False, '目的地与驻地相同'
                r = self.regions.get(to_i)
                if not r or r['owner'] != str(pid):
                    return False, '撤离目的地必须是你的领地'
                home = to_i
            else:
                home = None
                if a['path'][0] != from_i \
                        and self.regions.get(a['path'][0], {}).get('owner') == str(pid):
                    home = a['path'][0]
                else:
                    homes = self._player_regions(pid)
                    if homes:
                        home = min(homes, key=lambda i: mdata.segment_km(from_i, i))
                if home is None:
                    self.armies.remove(a)
                    self.dip_log.append('🎖 %s 的驻军无家可归，就地解散' % p.name)
                    return True, {'dissolved': True}
            blocked = {j for j, rr in self.regions.items()
                       if rr['owner'] is not None and rr['owner'] != pid
                       and not self._can_pass(rr['owner'], pid)}
            path = mdata.find_path(from_i, home, blocked)
            if path:
                legs = [{'mode': 'land', 'km': mdata.segment_km(path[k], path[k + 1])}
                        for k in range(len(path) - 1)]
            elif self.regions.get(from_i, {}).get('b', {}).get('port'):
                path = [from_i, home]
                legs = [{'mode': 'sea', 'km': mdata.segment_km(from_i, home)}]
            else:
                self.armies.remove(a)
                self.dip_log.append('🎖 %s 的驻军撤离受阻（无路可回且驻地无港口），就地解散' % p.name)
                return True, {'dissolved': True}
            a['parked'] = False
            a['path'] = path
            a['legs'] = legs
            a['pos_km'] = 0.0
            a['total_km'] = sum(l['km'] for l in legs)
            return True, {'dissolved': False}

    def basing_revoke(self, pid, region):
        """授权方撤销驻军权：客军立即撤离（无路可回则就地解散）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            ri = int(region)
            b = self.basing.get(ri)
            if not b or b['host'] != str(pid):
                return False, '你没有在该地授予驻军权'
            del self.basing[ri]
            gone = self._recall_parked_at(ri, b['stantee'])
            host = self.players.get(b['host'])
            st = self.players.get(b['stantee'])
            rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
            self.dip_log.append('🎖 %s 撤销了 %s 在 %s 的驻军权%s'
                                % (host.name if host else '?', st.name if st else '?', rn,
                                   '（客军就地解散）' if gone else '（客军撤离返程）'))
            return True, b

    def _cleanup_player(self, pid):
        """玩家退场清理外交关系、持续义务及已无效的科技/国策状态"""
        sp = str(pid)
        self.tree.pop(sp, None)
        self.passage = {(g, t) for (g, t) in self.passage if g != sp and t != sp}
        self.proposals = {k: v for k, v in self.proposals.items()
                          if v['from'] != sp and v['to'] != sp}
        self.wars = {pr for pr in self.wars if sp not in pr}
        self.allies = {pr for pr in self.allies if sp not in pr}
        self.naps = {pr for pr in self.naps if sp not in pr}
        self.defpacts = {pr for pr in self.defpacts if sp not in pr}
        self.tributes = {k: v for k, v in self.tributes.items()
                         if v['from'] != sp and v['to'] != sp}
        self.leases = {i: v for i, v in self.leases.items() if v.get('orig') != sp}
        self.loans = {k: v for k, v in self.loans.items()
                      if v['lender'] != sp and v['borrower'] != sp}
        self.intel = {k: v for k, v in self.intel.items()
                      if v['about'] != sp and v['viewer'] != sp}
        self.mercs = {k: v for k, v in self.mercs.items()
                      if v['orig'] != sp and v['hirer'] != sp}
        self.sanctions = {k: v for k, v in self.sanctions.items()
                          if v['target'] != sp}
        for s in self.sanctions.values():
            s['members'].pop(sp, None)
        self.econunions = {pr for pr in self.econunions if sp not in pr}
        self.techshares = {pr for pr in self.techshares if sp not in pr}
        self.dmz = {i: v for i, v in self.dmz.items() if sp not in v['parties']}
        self.basing = {i: v for i, v in self.basing.items()
                       if v['host'] != sp and v['stantee'] != sp}
        self.guarantees = {g for g in self.guarantees if sp not in g}
        self.secret_treaties = {(k, pr) for (k, pr) in self.secret_treaties if sp not in pr}
        self.penalties = {k: v for k, v in self.penalties.items() if sp not in k[1]}
        self.armlimits = {pr: cap for pr, cap in self.armlimits.items() if sp not in pr}
        # 仲裁案涉三方（发起方/仲裁人/争议对方），任一方出局即撤销
        self.proposals = {k: v for k, v in self.proposals.items()
                          if v['from'] != sp and v['to'] != sp
                          and not (v.get('type') == 'arbitrate' and str(v.get('target')) == sp)}

    def drain_dip_log(self):
        """取出引擎侧外交事件广播（events 层调 toast 推全房间）"""
        with self.lock:
            logs = self.dip_log
            self.dip_log = []
            return logs

    def dip_view(self, pid):
        """本人外交视图：与我相关的提案 + 借道关系 + 条约状态"""
        with self.lock:
            props = []
            for pr in self.proposals.values():
                if pr['from'] == str(pid) or pr['to'] == str(pid):
                    d = dict(pr)
                    d['dir'] = 'out' if pr['from'] == str(pid) else 'in'
                    f = self.players.get(pr['from'])
                    t = self.players.get(pr['to'])
                    d['from_name'] = f.name if f else '?'
                    d['to_name'] = t.name if t else '?'
                    props.append(d)
            props.sort(key=lambda x: x['id'])
            pin = sorted(g for (g, t) in self.passage if t == str(pid)
                         and g in self.players and self.players[g].alive)
            pout = sorted(t for (g, t) in self.passage if g == str(pid)
                          and t in self.players and self.players[t].alive)
            me = str(pid)

            def _named(pairs):
                return sorted((a, b) for (a, b) in pairs if a == me or b == me)
            trib = [{'id': k, 'dir': 'out' if t['from'] == me else 'in',
                     'other': t['to'] if t['from'] == me else t['from'],
                     'rate': int(t['rate']), 'left': int(t['left'])}
                    for k, t in self.tributes.items()
                    if t['from'] == me or t['to'] == me]
            trib.sort(key=lambda x: x['id'])
            my_leases = []
            for ri, le in self.leases.items():
                if le['orig'] == me or le['lessee'] == me:
                    my_leases.append({'region': ri, 'dir': 'out' if le['orig'] == me else 'in',
                                      'other': le['lessee'] if le['orig'] == me else le['orig'],
                                      'left': int(le['left'])})
            my_leases.sort(key=lambda x: x['region'])
            my_loans = [{'id': k, 'dir': 'out' if ln['lender'] == me else 'in',
                         'other': ln['borrower'] if ln['lender'] == me else ln['lender'],
                         'remain': int(ln['remain']), 'left': int(ln['left'])}
                        for k, ln in self.loans.items()
                        if ln['lender'] == me or ln['borrower'] == me]
            my_loans.sort(key=lambda x: x['id'])
            my_intel = [{'about': it['about'], 'left': int(it['left'])}
                        for it in self.intel.values() if it['viewer'] == me]
            my_sanctions = []
            for k, s in self.sanctions.items():
                if me in s['members'] or s['target'] == me:
                    my_sanctions.append({
                        'id': k,
                        'role': 'member' if me in s['members'] else 'target',
                        'target': s['target'],
                        'rate': int(s['members'].get(me, 0)),
                        'members': len(s['members']),
                        'pct': int(round(self._sanction_pct(s['target']) * 100)),
                        'left': int(s['left'])})
            my_sanctions.sort(key=lambda x: x['id'])
            my_mercs = []
            for aid, mc in self.mercs.items():
                if mc['orig'] == me or mc['hirer'] == me:
                    my_mercs.append({'aid': aid,
                                     'dir': 'out' if mc['orig'] == me else 'in',
                                     'troops': mc['troops'], 'left': int(mc['left'])})
            my_mercs.sort(key=lambda x: x['aid'])
            my_dmz = [{'region': ri, 'left': int(dz['left'])}
                      for ri, dz in self.dmz.items() if me in dz['parties']]
            my_dmz.sort(key=lambda x: x['region'])
            my_basing = []
            for ri, b in self.basing.items():
                if b['host'] == me or b['stantee'] == me:
                    my_basing.append({'region': ri,
                                      'dir': 'out' if b['host'] == me else 'in',
                                      'other': b['stantee'] if b['host'] == me else b['host']})
            my_basing.sort(key=lambda x: x['region'])
            my_parked = [{'army_id': a['id'], 'region': a['path'][-1], 'troops': int(a['troops'])}
                         for a in self.armies if a.get('parked') and str(a['pid']) == me]
            my_parked.sort(key=lambda x: x['army_id'])

            def _tlist(kind, coll):
                out = []
                for pr in coll:
                    if me in pr:
                        other = pr[0] if pr[1] == me else pr[1]
                        out.append({'pid': other,
                                    'secret': (kind, tuple(sorted(pr))) in self.secret_treaties})
                out.sort(key=lambda x: x['pid'])
                return out
            my_guar = []
            for g in self.guarantees:
                if me in g:
                    my_guar.append({'dir': 'out' if g[0] == me else 'in',
                                    'other': g[1] if g[0] == me else g[0],
                                    'secret': ('guarantee', tuple(sorted(g))) in self.secret_treaties})
            my_guar.sort(key=lambda x: x['other'])
            my_pens = []
            for (kind, pr), pen in self.penalties.items():
                if me in pr:
                    other = pr[0] if pr[1] == me else pr[1]
                    my_pens.append({'kind': kind, 'other': other,
                                    'mine': int(pen.get(me, 0)),
                                    'theirs': int(pen.get(other, 0))})
            my_pens.sort(key=lambda x: (x['kind'], x['other']))
            my_arml = []
            for pr, cap in self.armlimits.items():
                if me in pr:
                    other = pr[0] if pr[1] == me else pr[1]
                    my_arml.append({'other': other, 'cap': int(cap),
                                    'secret': ('armlimit', tuple(sorted(pr))) in self.secret_treaties})
            my_arml.sort(key=lambda x: x['other'])
            return {'proposals': props, 'passage_in': pin, 'passage_out': pout,
                    'wars': [b for (a, b) in _named(self.wars)],
                    'allies': _tlist('alliance', self.allies),
                    'naps': _tlist('nap', self.naps),
                    'defpacts': _tlist('defpact', self.defpacts),
                    'tributes': trib, 'leases': my_leases,
                    'loans': my_loans, 'intel': my_intel,
                    'sanctions': my_sanctions, 'mercs': my_mercs,
                    'econunions': _tlist('econunion', self.econunions),
                    'techshares': _tlist('techshare', self.techshares),
                    'dmz': my_dmz, 'basing': my_basing, 'parked': my_parked,
                    'guarantees': my_guar, 'penalties': my_pens,
                    'armlimits': my_arml}

    # ---------- 条约：宣战 / 停战 / 撕毁（规则 14） ----------
    @staticmethod
    def _tpair(a, b):
        return tuple(sorted((str(a), str(b))))

    def _can_pass(self, owner, pid):
        """pid 的军队能否借道 owner 的领地：借道许可 / 同盟"""
        op, p = str(owner), str(pid)
        if (op, p) in self.passage:
            return True
        if tuple(sorted((op, p))) in self.allies:
            return True
        return False

    def declare_war(self, pid, target):
        """宣战（现实外交：单边动作，无需对方同意）。
        对同盟/互不侵犯对象宣战 = 背叛：自动撕毁条约，结果里带回 broken 列表供广播"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            p = self.players.get(pid)
            q = self.players.get(target)
            if not p or not p.alive:
                return False, '你不能宣战'
            if str(pid) == str(target):
                return False, '不能对自己宣战'
            if not q or not q.alive:
                return False, '对方不存在或已出局'
            # 宣战冷却（S10 新机制，国策「枪炮外交」的修正对象）：基础 120 秒，×(1+war_cd_mult)
            # 注：通牒超时/债务违约的自动宣战同走本入口，同样受冷却约束并刷新冷却
            until = self.war_cd.get(str(pid), 0)
            if self.sec < until:
                return False, '宣战冷却中（剩 %d 秒）' % int(until - self.sec)
            pair = self._tpair(pid, target)
            broken = []
            auto_join = []
            if pair in self.allies:
                self.allies.discard(pair)
                broken.append('alliance')
            if pair in self.naps:
                self.naps.discard(pair)
                broken.append('nap')
            if pair in self.defpacts:
                self.defpacts.discard(pair)
                broken.append('defpact')
            if pair in self.econunions:
                self.econunions.discard(pair)
                broken.append('econunion')
            if pair in self.techshares:
                self.techshares.discard(pair)
                broken.append('techshare')
            for kind in broken:
                self.secret_treaties.discard((kind, pair))
                self._pay_penalty(kind, pair, pid)   # 背叛盟约：违约金自动执行
            if pair in self.armlimits:
                del self.armlimits[pair]   # 开战即军备限制失效
                broken.append('armlimit')
            # 对安全保证对象宣战 = 保证作废（保证方不再保护侵略自己的国家）
            for g in list(self.guarantees):
                if set(g) == {str(pid), str(target)}:
                    self.guarantees.discard(g)
                    self.secret_treaties.discard(('guarantee', pair))
            self.wars.add(pair)
            # 宣战成功 → 进入冷却（枪炮外交 ×0.5；自动宣战同样刷新，防通牒连发绕过）
            self.war_cd[str(pid)] = self.sec + WAR_CD_SECS * (1.0 + self._fx(pid, 'war_cd_mult'))
            # 安全保证（规则 19.2）：被保证方遭宣战 → 保证方自动对其宣战参战（防御性）
            for g in list(self.guarantees):
                if g[1] == str(target) and g[0] != str(pid) \
                        and self._tpair(pid, g[0]) not in self.wars:
                    self.wars.add(self._tpair(pid, g[0]))
                    auto_join.append(g[0])
                    gp = self.players.get(g[0])
                    self.dip_log.append('🛡 安全保证生效：%s 自动向 %s 宣战（保证 %s）'
                                        % (gp.name if gp else '?', p.name, q.name))
            # 驻军权（规则 18.4）：双方开战 → 驻军权作废，客军立即撤离
            for ri in list(self.basing.keys()):
                b = self.basing[ri]
                if self._tpair(b['host'], b['stantee']) == pair:
                    del self.basing[ri]
                    gone = self._recall_parked_at(ri, b['stantee'])
                    rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
                    st = self.players.get(b['stantee'])
                    self.dip_log.append('🎖 开战导致驻军权作废：%s 的驻军撤离 %s%s'
                                        % (st.name if st else '?', rn,
                                           '（就地解散）' if gone else ''))
            # 共同防御（规则 17.2）：被侵略方的共同防御盟友自动参战（防御性宣战不再连锁）
            for dp in list(self.defpacts):
                if str(target) in dp:
                    other = dp[0] if dp[1] == str(target) else dp[1]
                    if other != str(pid) and self._tpair(pid, other) not in self.wars:
                        self.wars.add(self._tpair(pid, other))
                        auto_join.append(other)
                        op = self.players.get(other)
                        self.dip_log.append('🛡 共同防御条约生效：%s 自动向 %s 宣战'
                                            % (op.name if op else '?', p.name))
            return True, {'broken': broken, 'target': str(target), 'auto_join': auto_join}

    def _ceasefire_end(self, a, b):
        """停火：结束 a、b 之间的所有战场（残兵各回各家）。返回结束的战场数"""
        a, b = str(a), str(b)
        ended = 0
        for key in list(self.battles.keys()):
            bt = self.battles[key]
            pids_in = {str(p) for p in bt.get('atk', {})} | {str(bt.get('def_pid'))}
            if not (a in pids_in and b in pids_in):
                continue
            if bt.get('sea'):
                # 海战：双方军队还原回行军列表（原航程继续）
                for entry in bt.get('atk', {}).values():
                    army = entry.get('army')
                    if army:
                        army['troops'] = entry['troops']
                        self.armies.append(army)
                da = bt.get('def_army')
                if da:
                    da['troops'] = bt.get('def_troops', 0)
                    self.armies.append(da)
            else:
                r = self.regions.get(key)
                if r is not None:
                    r['troops'] = bt.get('def_troops', 0) if bt.get('def_real', 0) > 0 else 0
                    r['garrison'] = bt.get('def_pid')
                    self.pending_regions.add(key)
                for pid2, entry in bt.get('atk', {}).items():
                    self._retreat_army(pid2, entry['troops'], entry.get('path'), entry.get('legs'))
            del self.battles[key]
            ended += 1
        return ended

    def treaty_revoke(self, pid, target, kind):
        """单方撕毁条约：kind = 'alliance'（解盟/背叛）| 'nap'（撕毁互不侵犯）| 'defpact'（解除共同防御）
        | 'econunion'（退出经济同盟）| 'techshare'（终止技术共享）| 'guarantee'（撤销/放弃安全保证）。
        撕毁互不侵犯不自动宣战（攻击仍需宣战，给对方反应时间——符合现实）"""
        with self.lock:
            if kind == 'guarantee':
                # 保证条约有方向：(保证方, 被保证方)，双方任一方均可废除
                key = next((g for g in self.guarantees
                            if str(pid) in g and str(target) in g), None)
                if not key:
                    return False, '双方没有该条约'
                self.guarantees.discard(key)
                self.secret_treaties.discard((kind, tuple(sorted(key))))
                self._pay_penalty(kind, tuple(sorted(key)), pid)
                return True, {'kind': kind, 'target': str(target)}
            pair = self._tpair(pid, target)
            if kind == 'armlimit':
                if pair not in self.armlimits:
                    return False, '双方没有该条约'
                del self.armlimits[pair]
                self.secret_treaties.discard((kind, pair))
                return True, {'kind': kind, 'target': str(target)}
            coll = {'alliance': self.allies, 'nap': self.naps, 'defpact': self.defpacts,
                    'econunion': self.econunions, 'techshare': self.techshares}.get(kind)
            if coll is None:
                return False, '未知条约类型'
            if pair not in coll:
                return False, '双方没有该条约'
            coll.discard(pair)
            self.secret_treaties.discard((kind, pair))
            self._pay_penalty(kind, pair, pid)
            return True, {'kind': kind, 'target': str(target)}

    def _pay_penalty(self, kind, pair, breaker):
        """违约金条款（规则 20）：breaker 撕毁/背叛条约时自动赔付对方（资金不足赔现有全部）。
        返回实际赔付额"""
        key = (kind, pair)
        pen = self.penalties.get(key)
        if not pen or str(breaker) not in pen:
            return 0.0
        other = pair[0] if pair[1] == str(breaker) else pair[1]
        bp = self.players.get(str(breaker))
        amt = min(pen[str(breaker)], max(bp.money, 0)) if bp else 0.0
        if amt > 0:
            bp.money -= amt
            op = self.players.get(other)
            if op:
                op.money += amt
            opn = self.players.get(other)
            self.dip_log.append('💔 %s 违约赔付 %s %d 元（%s 违约金条款自动执行）'
                                % (bp.name, opn.name if opn else '?', int(amt), kind))
        del self.penalties[key]
        return amt

    def tribute_stop(self, pid, tid):
        """停止岁币支付（付/收双方均可单方终止）"""
        with self.lock:
            t = self.tributes.get(int(tid))
            if not t or str(pid) not in (t['from'], t['to']):
                return False, '岁币不存在'
            del self.tributes[int(tid)]
            return True, t

    # ---------- 条约 VI（规则 20）：自动机制提前终止 ----------
    def loan_repay(self, pid, lid):
        """借款人提前一次性还清剩余本息（结束自动扣款）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            ln = self.loans.get(int(lid))
            if not ln or ln['borrower'] != str(pid):
                return False, '贷款不存在'
            p = self.players.get(pid)
            if p.money < ln['remain']:
                return False, '资金不足（需 %d 元）' % int(ln['remain'])
            lb = self.players.get(ln['lender'])
            p.money -= ln['remain']
            if lb:
                lb.money += ln['remain']
            del self.loans[int(lid)]
            self.dip_log.append('💰 %s 提前向 %s 还清贷款（%d 元）'
                                % (p.name, lb.name if lb else '?', int(ln['remain'])))
            return True, ln

    def loan_forgive(self, pid, lid):
        """贷款人免除剩余债务（结束自动扣款）"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            ln = self.loans.get(int(lid))
            if not ln or ln['lender'] != str(pid):
                return False, '贷款不存在'
            br = self.players.get(ln['borrower'])
            del self.loans[int(lid)]
            self.dip_log.append('💰 %s 免除了 %s 的剩余债务（%d 元）'
                                % (self.players[pid].name, br.name if br else '?', int(ln['remain'])))
            return True, ln

    def lease_end(self, pid, region):
        """租借提前终止（出租方/租用方任一方）：管辖权与未撤走驻军立即归还原主"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            ri = int(region)
            le = self.leases.get(ri)
            if not le or str(pid) not in (le['orig'], le['lessee']):
                return False, '租借不存在'
            del self.leases[ri]
            r = self.regions.get(ri)
            if r is not None and r['owner'] == le['lessee']:
                r['owner'] = le['orig']
                r['garrison'] = le['orig']
                r['conquest'] = False
                self.pending_regions.add(ri)
            fo = self.players.get(le['orig'])
            se = self.players.get(le['lessee'])
            rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
            self.dip_log.append('📅 %s 提前终止租借：%s 由 %s 归还 %s'
                                % (self.players[pid].name, rn,
                                   se.name if se else '?', fo.name if fo else '?'))
            return True, le

    def merc_end(self, pid, aid):
        """雇佣兵提前解约（原主/雇主任一方）：军团立即撤还原主"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            mc = self.mercs.get(int(aid))
            if not mc or str(pid) not in (mc['orig'], mc['hirer']):
                return False, '雇佣合同不存在'
            if mc['left'] <= 0:
                return False, '军团已在撤军中'
            mc['left'] = 0
            self._merc_recall(int(aid), 0.0, set(), '提前解约')
            return True, mc

    def arbitrate_verdict(self, pid, prop_id, winner):
        """国际仲裁裁决（规则 21.2）：仲裁人对争议地块作有约束力裁决，自动执行移交"""
        with self.lock:
            if self.phase != 'playing' or self.paused:
                return False, '游戏未开始或已暂停'
            prop = self.proposals.get(int(prop_id))
            if not prop or prop['type'] != 'arbitrate':
                return False, '仲裁案不存在'
            if prop['to'] != str(pid):
                return False, '只有受理的仲裁人可以裁决'
            tgt = str(prop.get('target'))
            if str(winner) not in (prop['from'], tgt):
                return False, '裁决对象只能是争议双方'
            ri = prop['give']['region']
            r = self.regions.get(ri)
            if not r or r['owner'] not in (prop['from'], tgt):
                return False, '争议地块已被第三方占领，无法裁决'
            if ri in self.battles:
                return False, '该地块交战中，无法裁决'
            loser = prop['from'] if str(winner) == tgt else tgt
            r['owner'] = str(winner)
            r['garrison'] = str(winner)
            r['conquest'] = False
            r['recruited'] = 0.0
            self.pending_regions.add(ri)
            del self.proposals[prop['id']]
            ar, tr, wr = (self.players.get(prop['from']), self.players.get(tgt),
                          self.players.get(str(winner)))
            rn = mdata.get(ri).get('n', ri) if mdata.get(ri) else ri
            self.dip_log.append('⚖ 仲裁裁决（仲裁人 %s）：%s 与 %s 的争议地块 %s 判归 %s'
                                % (self.players[pid].name, ar.name if ar else '?',
                                   tr.name if tr else '?', rn, wr.name if wr else '?'))
            return True, {'region': ri, 'winner': str(winner), 'loser': loser}

    # ---------- 视野迷雾（规则 8） ----------
    def _watch_radius(self, pid):
        """观察半径：默认 1 个地区，瞭望塔 L 级 → 半径 L+1"""
        r = 1
        for i in self._player_regions(pid):
            t = self.regions[i]['b'].get('tower', 0)
            if t:
                r = max(r, t + 1)
        return r

    def _watch_set(self, pid):
        """瞭望塔视野集合：从己方所有地块 BFS 跳数 ≤ 半径（按 gen 缓存）"""
        cached = self._watch_memo.get(pid)
        if cached and cached[0] == self._gen:
            return cached[1]
        regs = mdata.regions()
        radius = self._watch_radius(pid)
        seen = set(self._player_regions(pid))
        frontier = list(seen)
        for _ in range(radius):
            nxt = []
            for i in frontier:
                for nb in regs.get(i, {}).get('adj', []):
                    if nb not in seen:
                        seen.add(nb)
                        nxt.append(nb)
            frontier = nxt
        self._watch_memo[pid] = (self._gen, seen)
        return seen

    def _troops_visible(self, viewer, i, r, owner_x):
        """位于地块 i 的 owner_x 军队对 viewer 是否可见。
        规则：军情默认雾；瞭望塔半径内强制可见；堡垒区内守方军队强制隐藏（优先于瞭望塔）；
        地块主人可按地公开驻军情报（public_mil，只对驻军生效）"""
        if viewer is None or viewer == owner_x:
            return True
        # 情报渗透（规则 15.4）：购买的可见权优先于堡垒
        for it in self.intel.values():
            if it['about'] == str(owner_x) and it['viewer'] == str(viewer):
                return True
        rb = r.get('b', {})
        if rb.get('fort') and r.get('owner') == owner_x:
            return False
        if i in self._watch_set(viewer):
            return True
        # 同盟军情互享（规则 14）：盟军驻军强制可见（堡垒仍优先隐藏）
        if r.get('owner') == owner_x and owner_x is not None \
                and self._tpair(viewer, owner_x) in self.allies:
            return True
        if r.get('public_mil') and owner_x == r.get('owner'):
            return True
        return False

    def _army_region(self, a):
        """军队当前所在的区段起点地块"""
        legs = a.get('legs') or []
        cum = 0.0
        for k, leg in enumerate(legs):
            if a['pos_km'] < cum + leg['km']:
                return a['path'][k]
            cum += leg['km']
        return a['path'][-1] if a['path'] else None

    # ---------- 视图 ----------
    def my_state(self, pid):
        """发给玩家的个人完整视图（join / 每 10 秒兜底快照）"""
        with self.lock:
            p = self.players.get(pid)
            mine = {}
            for i, r in self.regions.items():
                if r['owner'] == pid or r['garrison'] == pid:
                    mine[i] = self._region_view(i, r)
            return {
                'phase': self.phase,
                'winner': self.winner,
                'paused': self.paused,
                'me': {'pid': pid,
                       'money': int(p.money) if p else 0,
                       'picked': p.picked if p else None},
                'peace_left': self._peace_left(),
                'colors': {q.pid: q.color for q in self.players.values()},
                'colonize_price': self._colonize_rate(pid),
                'mine': mine,
                'armies': self._armies_view(pid),
                'battles': self._battles_view(pid),
                # ---- 双树（S10）：树状态 + 解锁条件 + 引擎时钟（前端本地估算倒计时剩余） ----
                'sec': self.sec,
                'lab_lvl': self._lab_level(pid),
                'has_admin': self._has_admin(pid),
                'tree': self._trees_view(pid),
            }

    def world_snapshot(self, pid):
        """全量归属快照（客户端 join 时建立底图）：i -> [owner_pid, 驻军归属可见性]"""
        with self.lock:
            out = {}
            for i, r in self.regions.items():
                if r['owner'] is not None:
                    out[i] = [r['owner']]
                elif r['troops'] > 0:
                    out[i] = [None, r['garrison']]
            return out

    def region_info(self, region_i, pid):
        """地块悬停情报：选地阶段=选择者列表；游戏中=他人模糊情报/本人全量"""
        with self.lock:
            region_i = int(region_i)
            meta = mdata.get(region_i)
            if not meta:
                return None
            info = {'i': region_i, 'n': meta['n'], 'a': meta['a'], 'phase': self.phase}
            if self.phase == 'picking':
                # 选地保密：只告知是否本人已选此地
                p = self.players.get(pid)
                info['my_pick'] = bool(p and p.picked == region_i)
                return info
            r = self.regions.get(region_i)
            if r is None:
                info['owner'] = None
                return info
            info['owner'] = r['owner']
            if pid == r['owner'] or pid == r['garrison']:
                info.update(self._region_view(region_i, r))   # 本人地块：全量
            else:
                # 他人地块：人口可见（地图全明），军情默认雾（规则 8）
                info['pop_approx'] = _fuzzy(r['pop'])
                if r['troops'] > 0 and self._troops_visible(pid, region_i, r, r['owner']):
                    info['troops_approx'] = _fuzzy(r['troops'])
                else:
                    info['mil_fog'] = True
                info['b_cnt'] = sum(1 for v in r['b'].values() if v)
            return info

    def tick_delta(self, dirty, viewer_pid=None):
        """每秒增量广播（per-player 视野过滤，viewer_pid=None 为全图）：归属变更 + 玩家资金/存活 + 战场"""
        with self.lock:
            owners = {}
            for i in dirty['dirty_regions']:
                r = self.regions.get(i)
                if not r:
                    owners[i] = None
                elif r['owner'] is not None:
                    owners[i] = [r['owner']]
                elif r['troops'] > 0:
                    owners[i] = [None, r['garrison']]
                else:
                    owners[i] = None
            # 保护期内每秒必推（客户端倒计时需要）；其余情况无变更则跳过
            if not owners and self._peace_left() <= 0 and self.phase != 'finished' \
                    and not any(not p.alive for p in self.players.values()):
                return None
            return {
                'gen': self._gen,
                'owners': owners,
                'players': {pid: p.to_public() for pid, p in self.players.items()},
                'armies': self._armies_view(viewer_pid),
                'battles': self._battles_view(viewer_pid),
                'phase': self.phase,
                'paused': self.paused,
                'winner': self.winner,
                'peace_left': self._peace_left(),
                # 双树（S10）：引擎时钟 + 本人树状态（观战者为 None）；研究/国策完成经 dirty_players 随本帧广播
                'sec': self.sec,
                'my_tree': self._trees_view(viewer_pid),
            }

    def _armies_view(self, pid=None):
        """军队视图（视野迷雾）：本人的全可见；他人军队仅当其所在地区
        在观察视野内可见，堡垒区内强制隐藏；pid=None（观战者）全图可见"""
        out = []
        for a in self.armies:
            if pid is not None and a['pid'] != pid:
                i = self._army_region(a)
                r = self.regions.get(i, {})
                if not self._troops_visible(pid, i, r, a['pid']):
                    continue
            out.append({'id': a['id'], 'pid': a['pid'], 'troops': int(a['troops']),
                        'path': a['path'], 'legs': a.get('legs') or [],
                        'pos_km': int(a['pos_km']), 'total_km': int(a['total_km']),
                        'sea': self._on_sea(a),
                        'spd_mult': a.get('spd_mult', 1.0)})   # 高速公路全军加速（P3，前端速度显示用）
        return out

    def _battles_view(self, pid=None):
        """战场视图（视野迷雾）：涉及本人或位于视野内的陆战可见；
        他人海战一律不可见（公海无地块视野）；pid=None 全可见"""
        out = {}
        watch = self._watch_set(pid) if pid is not None else None
        for i, b in self.battles.items():
            if pid is None or pid in b.get('atk', {}) or pid == b.get('def_pid'):
                out[i] = self._battle_view(b)
            elif not b.get('sea'):
                try:
                    ii = int(i)
                except (TypeError, ValueError):
                    continue
                if ii in watch:
                    out[i] = self._battle_view(b)
        return out

    def _region_view(self, i, r):
        return {'owner': r['owner'], 'pop': int(r['pop']), 'troops': int(r['troops']),
                'garrison': r['garrison'], 'recruited': int(r['recruited']), 'b': dict(r['b']),
                'queue': [dict(q) for q in r['queue']], 'conquest': r['conquest'],
                'public_mil': r.get('public_mil', False)}

    def _battle_view(self, b):
        """主攻方字段兼容旧前端（atk_pid/atk_troops = 残兵最多者），另附 atk_all 全列"""
        atk = b.get('atk') or {}
        if atk:
            wp = max(atk, key=lambda p: atk[p]['troops'])
            atk_pid, atk_troops = wp, int(atk[wp]['troops'])
            atk_all = [{'pid': p, 'troops': int(a['troops'])} for p, a in atk.items()]
        else:
            atk_pid, atk_troops, atk_all = b.get('def_pid'), 0, []
        v = {'atk_pid': atk_pid, 'atk_troops': atk_troops,
             'def_pid': b.get('def_pid'), 'def_troops': int(b.get('def_troops', 0)),
             'atk_all': atk_all}
        if b.get('sea'):
            v['sea'] = True
            v['lon'] = b['lon']
            v['lat'] = b['lat']
        return v
