// ===== 城池战争 - 前端主逻辑 =====

let socket = null;
let myPlayerId = null;
let myRoomId = null;
let myCities = 100;
let selectedAction = null;  // 当前选中的行动
let actionSubmitted = false; // 是否已提交
let _lastRenderedRound = 0;  // 上次渲染的回合号，用于判断是否需要保持行动状态
let duelTargetId = null;    // 约战目标
let amSpectator = false;    // 是否是观战者
let authToken = localStorage.getItem('auth_token') || '';
let isOnlineMode = false;
let loggedInDisplayName = '';

// PWA：注册 Service Worker（添加到主屏幕、全屏运行）
if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
        navigator.serviceWorker.register('/sw.js').catch(() => {});
    });
}

// iframe 伪装入口（ht.是.gay）：把当前路径同步给壳页，壳页 replaceState 后刷新可经 404 兜底原样回到本页
if (window.self !== window.top) {
    try { window.parent.postMessage({ type: 'cw_nav', path: location.pathname + location.search }, '*'); } catch (e) {}
}

// 密码显示/隐藏切换
function togglePw(inputId, btn) {
    const input = document.getElementById(inputId);
    if (input.type === 'password') {
        input.type = 'text';
        btn.classList.add('showing');
    } else {
        input.type = 'password';
        btn.classList.remove('showing');
    }
}

function authHeaders() {
    return authToken ? { 'Authorization': 'Bearer ' + authToken } : {};
}

document.addEventListener('DOMContentLoaded', () => {
    const page = document.body.dataset.page;
    if (page === 'home') initHome();
    else if (page === 'lobby') initLobby();
    else if (page === 'game') initGame();
});

// ===== 房间身份传递（避免 URL 携带 pid/token）=====
// 跳转前写入 sessionStorage，目标页读取；跨标签页/重启浏览器由 localStorage 的 last_game 兜底
function saveRoomEntry(roomId, pid) {
    try {
        sessionStorage.setItem('cw_entry_' + roomId, JSON.stringify({
            pid: pid, t: Date.now()
        }));
    } catch (e) {}
}

function loadRoomEntry(roomId) {
    try {
        const raw = sessionStorage.getItem('cw_entry_' + roomId);
        if (raw) {
            // 提示一次：这是复用同名原座位的重进（防幽灵号机制）
            if (sessionStorage.getItem('cw_reclaimed') === '1') {
                sessionStorage.removeItem('cw_reclaimed');
                toast('已恢复你在此房间原来的座位', 'success');
            }
            return JSON.parse(raw);
        }
    } catch (e) {}
    // 兜底：回到上次对局（多房间记录；无时间上限，座位有效性由服务端校验）
    const last = loadLastGame(roomId);
    return last && last.pid ? { pid: last.pid } : null;
}

// ===== 多房间对局恢复记录（localStorage 持久，关浏览器/重启后可回到任意对局）=====
function saveLastGame(roomId, pid) {
    try {
        const all = JSON.parse(localStorage.getItem('citywar_last_games') || '{}');
        all[roomId] = { pid: pid, t: Date.now() };
        localStorage.setItem('citywar_last_games', JSON.stringify(all));
        // 旧字段同步写入，兼容旧缓存页面
        localStorage.setItem('citywar_last_game', JSON.stringify({ room: roomId, pid: pid, t: Date.now() }));
    } catch (e) {}
}

function loadLastGame(roomId) {
    // roomId 为空 = 返回最近的一条；带 roomId = 精确取该房间
    try {
        const all = JSON.parse(localStorage.getItem('citywar_last_games') || '{}');
        if (roomId) {
            return all[roomId] ? Object.assign({ room: roomId }, all[roomId]) : null;
        }
        let best = null;
        for (const rid in all) {
            const v = all[rid];
            if (v && v.pid && (!best || (v.t || 0) > best.t)) best = Object.assign({ room: rid }, v);
        }
        if (best) return best;
    } catch (e) {}
    // 兼容旧的单房间格式
    try { return JSON.parse(localStorage.getItem('citywar_last_game') || 'null'); } catch (e) { return null; }
}

// ===== Toast =====
function toast(msg, type = 'info') {
    const el = document.getElementById('toast');
    if (!el) return;
    el.textContent = msg;
    el.className = 'toast ' + type;
    requestAnimationFrame(() => el.classList.add('show'));
    setTimeout(() => el.classList.remove('show'), 2500);
}

// ===== 内置确认弹窗 =====
function showConfirm(message) {
    return new Promise(resolve => {
        const modal = document.getElementById('confirmModal');
        const msgEl = document.getElementById('confirmMessage');
        const okBtn = document.getElementById('confirmOk');
        const cancelBtn = document.getElementById('confirmCancel');
        if (!modal) { resolve(confirm(message)); return; }
        msgEl.textContent = message;
        modal.style.display = '';
        const cleanup = (val) => {
            modal.style.display = 'none';
            okBtn.removeEventListener('click', onOk);
            cancelBtn.removeEventListener('click', onCancel);
            resolve(val);
        };
        const onOk = () => cleanup(true);
        const onCancel = () => cleanup(false);
        okBtn.addEventListener('click', onOk);
        cancelBtn.addEventListener('click', onCancel);
    });
}

// ===== 首页 =====
function initHome() {
    // 检测是否在线模式
    fetch('/api/auth/online_mode').then(r => r.json()).then(data => {
        isOnlineMode = data.online;
        if (isOnlineMode) {
            // 在线模式：检查登录
            checkExistingLogin();
        } else {
            // 本地模式：跳过登录，直接进入游戏
            showGameSection();
        }
    }).catch(() => {
        // 检测失败，默认按本地模式处理
        showGameSection();
    });

    // 登录/注册切换
    document.getElementById('showRegister').addEventListener('click', e => {
        e.preventDefault();
        document.getElementById('auth-login').style.display = 'none';
        document.getElementById('auth-register').style.display = 'block';
    });
    document.getElementById('showLogin').addEventListener('click', e => {
        e.preventDefault();
        document.getElementById('auth-register').style.display = 'none';
        document.getElementById('auth-login').style.display = 'block';
    });

    // 登录
    document.getElementById('loginBtn').addEventListener('click', doLogin);
    document.getElementById('loginPassword').addEventListener('keypress', e => { if (e.key === 'Enter') doLogin(); });

    // 注册
    document.getElementById('registerBtn').addEventListener('click', doRegister);
    document.getElementById('regPassword').addEventListener('keypress', e => { if (e.key === 'Enter') doRegister(); });

    // 退出登录
    document.getElementById('logoutBtn').addEventListener('click', doLogout);

    // 游客模式
    document.getElementById('guestBtn').addEventListener('click', doGuestLogin);
    document.getElementById('guestName').addEventListener('keypress', e => { if (e.key === 'Enter') doGuestLogin(); });

    // 游戏进入
    const enterBtn = document.getElementById('enterBtn');
    const playerNameInput = document.getElementById('playerName');

    // OAuth 回调错误处理
    const urlParams = new URLSearchParams(window.location.search);
    const oauthError = urlParams.get('oauth_error');
    if (oauthError) {
        window.history.replaceState({}, '', '/');
        const errorMsgs = {
            'not_configured': '该登录方式暂未配置',
            'unsupported': '不支持的登录方式',
            'invalid_request': '请求无效，请重试',
            'no_token': '获取授权失败',
            'token_failed': '授权令牌获取失败',
            'api_failed': '获取用户信息失败',
            'no_id': '无法获取用户ID',
        };
        toast(errorMsgs[oauthError] || '第三方登录失败，请重试', 'error');
    }
    // OAuth 绑定结果（绑定流程没有 token cookie，仅靠 linked / link_error 参数区分）
    const linkedProvider = urlParams.get('linked');
    const linkError = urlParams.get('link_error');
    if (linkedProvider) {
        toast('已绑定 ' + linkedProvider + ' 账号', 'success');
        window.history.replaceState({}, '', '/');
    } else if (linkError) {
        toast(linkError === 'already_bound' ? '该第三方账号已绑定到其他账号' : '账号绑定失败，请重试', 'error');
        window.history.replaceState({}, '', '/');
    }
    // OAuth 回调成功：从 cookie 读取 auth_token
    const cookieToken = document.cookie.split('; ').find(r => r.startsWith('auth_token='))?.split('=')[1];
    if (window.name === 'cw_oauth') {
        // OAuth 弹窗场景（iframe 伪装页打开）：无论成败都回传结果并自动关窗，避免停留在 HF 首页
        if (cookieToken) {
            authToken = cookieToken;
            localStorage.setItem('auth_token', authToken);
            document.cookie = 'auth_token=; path=/; max-age=0'; // 清除 cookie
        }
        if (linkedProvider || linkError) {
            // 绑定流程：回传绑定结果（与 token 回传并存，绑定成功/失败均无 token cookie）
            try { window.opener.postMessage({ type: 'cw_oauth_link', provider: linkedProvider || '', ok: !!linkedProvider }, 'https://zz632-city-war.hf.space'); } catch (e) {}
        }
        try { window.opener.postMessage({ type: 'cw_oauth_token', token: cookieToken || '' }, 'https://zz632-city-war.hf.space'); } catch (e) {}
        setTimeout(() => window.close(), 800);
    } else if (cookieToken) {
        // 直接访问（非弹窗）：存 token 后校验登录态
        authToken = cookieToken;
        localStorage.setItem('auth_token', authToken);
        document.cookie = 'auth_token=; path=/; max-age=0'; // 清除 cookie
        // 验证 token
        checkExistingLogin();
    }
    const roomCodeInput = document.getElementById('roomCode');

    // 从房间页跳回（无身份）时自动预填房间号，走加入流程
    const presetRoom = urlParams.get('room');
    if (presetRoom) {
        roomCodeInput.value = presetRoom;
        window.history.replaceState({}, '', '/');
    }

    enterBtn.addEventListener('click', () => {
        const name = isOnlineMode ? loggedInDisplayName : playerNameInput.value.trim();
        if (!name) {
            toast('请输入你的名字', 'error');
            playerNameInput.focus();
            return;
        }
        const code = roomCodeInput.value.trim();
        if (code) {
            joinRoom(name, code);
        } else {
            showVersionModal(name);
        }
    });

    roomCodeInput.addEventListener('keypress', e => { if (e.key === 'Enter') enterBtn.click(); });
    playerNameInput.addEventListener('keypress', e => { if (e.key === 'Enter') enterBtn.click(); });
}

function showAuthSection() {
    document.getElementById('auth-section').style.display = 'block';
    document.getElementById('game-section').style.display = 'none';
}

function showGameSection() {
    document.getElementById('auth-section').style.display = 'none';
    document.getElementById('game-section').style.display = 'block';
    if (isOnlineMode || loggedInDisplayName) {
        // 在线模式或已登录：隐藏名字输入，显示登录信息
        document.getElementById('local-name-field').style.display = 'none';
        document.getElementById('logged-in-info').style.display = 'flex';
        document.getElementById('logged-in-name').textContent = loggedInDisplayName || '游客';
    } else {
        // 本地游客模式：显示名字输入
        document.getElementById('local-name-field').style.display = 'block';
        document.getElementById('logged-in-info').style.display = 'none';
    }
    checkRejoinLastGame();
}

// ===== 回到上次对局（服务重启/关浏览器后恢复）=====
async function checkRejoinLastGame() {
    const btn = document.getElementById('rejoinGameBtn');
    const text = document.getElementById('rejoinGameText');
    if (!btn || !text) return;
    btn.style.display = 'none';
    let last = loadLastGame(null);
    // 无时间上限：座位有效性由服务端校验（房间不存在或玩家已移除则不显示按钮）
    if (!last || !last.room || !last.pid) return;
    try {
        const res = await fetch('/api/room/' + last.room + '/status');
        if (!res.ok) return;
        const data = await res.json();
        const players = data.room && data.room.players ? data.room.players : {};
        if (!players[last.pid]) return;
        const gs = data.room.game_state;
        const inGame = gs && gs.phase && gs.phase !== 'waiting' && gs.phase !== 'finished';
        const myName = (players[last.pid] && players[last.pid].name) || '';
        text.textContent = inGame ? ('回到对局：' + (myName ? myName + ' · ' : '') + '房间 ' + last.room)
                                  : ('回到大厅：房间 ' + last.room);
        btn.style.display = 'flex';
        btn.onclick = () => {
            const base = inGame ? '/game/' : '/lobby/';
            saveRoomEntry(last.room, last.pid);
            window.location.href = base + last.room;
        };
    } catch (e) {}
}

async function checkExistingLogin() {
    if (!authToken) {
        showAuthSection();
        return;
    }
    try {
        const res = await fetch('/api/auth/check', { headers: authHeaders() });
        const data = await res.json();
        if (data.success) {
            loggedInDisplayName = data.display_name;
            showGameSection();
        } else {
            authToken = '';
            localStorage.removeItem('auth_token');
            showAuthSection();
        }
    } catch (e) {
        showAuthSection();
    }
}

async function doLogin() {
    const username = document.getElementById('loginUsername').value.trim();
    const password = document.getElementById('loginPassword').value;
    if (!username || !password) { toast('请输入用户名和密码', 'error'); return; }

    try {
        const res = await fetch('/api/auth/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password })
        });
        const data = await res.json();
        if (data.success) {
            authToken = data.token;
            loggedInDisplayName = data.display_name;
            localStorage.setItem('auth_token', authToken);
            showGameSection();
        } else {
            toast(data.message || '登录失败', 'error');
        }
    } catch (e) {
        toast('网络错误', 'error');
    }
}

function openMoreLoginModal() {
    document.getElementById('moreLoginModal').style.display = 'flex';
}

function closeMoreLoginModal() {
    document.getElementById('moreLoginModal').style.display = 'none';
}

async function doRegister() {
    const username = document.getElementById('regUsername').value.trim();
    const display_name = document.getElementById('regDisplayName').value.trim();
    const password = document.getElementById('regPassword').value;
    const passwordConfirm = document.getElementById('regPasswordConfirm').value;
    if (!username || !password) { toast('请填写用户名和密码', 'error'); return; }
    if (password !== passwordConfirm) { toast('两次输入的密码不一致', 'error'); return; }

    try {
        const body = { username, display_name, password };
        const res = await fetch('/api/auth/register', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        const data = await res.json();
        if (data.success) {
            authToken = data.token;
            loggedInDisplayName = data.display_name;
            localStorage.setItem('auth_token', authToken);
            showGameSection();
        } else {
            toast(data.message || '注册失败', 'error');
        }
    } catch (e) {
        toast('网络错误', 'error');
    }
}

async function doGuestLogin() {
    const display_name = document.getElementById('guestName').value.trim();
    if (!display_name) { toast('请输入昵称', 'error'); return; }

    try {
        const res = await fetch('/api/auth/guest', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ display_name })
        });
        const data = await res.json();
        if (data.success) {
            authToken = data.token;
            loggedInDisplayName = data.display_name;
            localStorage.setItem('auth_token', authToken);
            closeMoreLoginModal();
            showGameSection();
        } else {
            toast(data.message || '登录失败', 'error');
        }
    } catch (e) {
        toast('网络错误', 'error');
    }
}

function doLogout() {
    // 通知服务器销毁会话（含持久化会话），之后再清本地
    if (authToken) {
        fetch('/api/auth/logout', { method: 'POST', headers: authHeaders() }).catch(() => {});
    }
    authToken = '';
    loggedInDisplayName = '';
    localStorage.removeItem('auth_token');
    showAuthSection();
}

// ===== OAuth 登录 =====

function oauthLogin(provider) {
    const url = '/api/auth/oauth/' + provider + '?redirect=/';
    if (window.self !== window.top) {
        // iframe 伪装页（ht.是.gay 入口）内：GitHub/Google 等登录页禁止嵌套，
        // 改为独立弹窗完成授权，token 由弹窗 postMessage 回传
        window.open(url, 'cw_oauth', 'width=520,height=680');
        return;
    }
    // 直接跳转，后端会返回错误或重定向
    window.location.href = url;
}

// iframe 伪装页场景：接收 OAuth 弹窗回传的登录 token
window.addEventListener('message', (ev) => {
    if (ev.origin !== 'https://zz632-city-war.hf.space') return;
    if (ev.data && ev.data.type === 'cw_oauth_link') {
        // 绑定结果：派发自定义事件供设置页刷新绑定列表
        window._cwLinkResultAt = Date.now();
        window.dispatchEvent(new CustomEvent('cw_oauth_link', {
            detail: { provider: ev.data.provider || '', ok: !!ev.data.ok }
        }));
        return;
    }
    if (ev.data && ev.data.type === 'cw_oauth_token') {
        if (ev.data.token) {
            authToken = ev.data.token;
            localStorage.setItem('auth_token', authToken);
            location.reload();
        } else if (!(window._cwLinkResultAt && Date.now() - window._cwLinkResultAt < 3000)) {
            // 绑定流程会同时回传空 token 消息，紧跟在绑定结果后时不提示失败
            toast('第三方登录未完成，请重试', 'error');
        }
    }
});

// ===== 房间操作 =====

// 创建房间：选择游戏版本（地图模式 / 经典模式）
function showVersionModal(name) {
    if (document.getElementById('version-modal')) return;
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.id = 'version-modal';
    overlay.innerHTML = `
        <div class="modal-card">
            <div class="modal-header">
                <h3>选择游戏版本</h3>
                <button class="modal-close" onclick="document.getElementById('version-modal').remove()">×</button>
            </div>
            <div class="version-option" id="ver-new">
                <div class="vo-head">
                    <span class="vo-name">新版 · 世界地图</span>
                    <span class="badge badge-gold">推荐</span>
                </div>
                <div class="vo-desc">真实时大乱斗：选地保密 / 殖民 / 建造 / 征兵 / 陆战海战 / 视野迷雾 / 投票暂停 / 外交私聊群聊</div>
            </div>
            <div class="version-option" id="ver-old">
                <div class="vo-head"><span class="vo-name">旧版 · 经典模式</span></div>
                <div class="vo-desc">当前完整的城池战争玩法</div>
            </div>
        </div>`;
    document.body.appendChild(overlay);
    overlay.addEventListener('click', e => { if (e.target === overlay) overlay.remove(); });
    document.getElementById('ver-new').addEventListener('click', () => {
        overlay.remove();
        createRoom(name, 'map_mode');
    });
    document.getElementById('ver-old').addEventListener('click', () => {
        overlay.remove();
        createRoom(name, 'classic');
    });
}

async function createRoom(name, mode) {
    try {
        const res = await fetch('/api/rooms', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...authHeaders() },
            body: JSON.stringify({ player_name: name, mode: mode || 'classic' })
        });
        const data = await res.json();
        if (data.success) {
            myPlayerId = data.player.id;
            myRoomId = data.room.id;
            saveRoomEntry(myRoomId, myPlayerId);
            if ((mode || 'classic') === 'map_mode') {
                // 地图模式：房间页即地图（选地大厅）
                window.location.href = '/mgame/' + myRoomId;
            } else {
                window.location.href = '/lobby/' + myRoomId;
            }
        } else {
            toast(data.message || '创建失败', 'error');
        }
    } catch (e) {
        toast('网络错误', 'error');
    }
}

async function joinRoom(name, code) {
    // 先检查房间是否需要密码
    try {
        const checkRes = await fetch('/api/room/' + code + '/check', { headers: authHeaders() });
        const checkData = await checkRes.json();
        if (!checkData.success) {
            toast(checkData.message || '房间不存在', 'error');
            return;
        }
        if (checkData.has_password) {
            const pw = prompt('该房间设有密码，请输入密码：');
            if (pw === null) return; // 用户取消
            return _doJoinRoom(name, code, pw);
        }
    } catch (e) {}
    _doJoinRoom(name, code, '');
}

async function _doJoinRoom(name, code, password) {
    try {
        const res = await fetch('/api/rooms/' + code + '/join', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...authHeaders() },
            body: JSON.stringify({ player_name: name, password: password })
        });
        const data = await res.json();
        if (data.success) {
            myPlayerId = data.player.id;
            myRoomId = code;
            saveRoomEntry(myRoomId, myPlayerId);
            if (data.reclaimed) {
                // 复用了同名原座位（误关页面后重进的场景）
                try { sessionStorage.setItem('cw_reclaimed', '1'); } catch (e) {}
            }
            const roomType = (data.room && data.room.room_type) || 'classic';
            if (roomType === 'map_mode') {
                // 地图模式：房间页即地图（选地大厅）
                window.location.href = '/mgame/' + myRoomId;
            } else if (data.is_spectator) {
                window.location.href = '/game/' + myRoomId;
            } else {
                window.location.href = '/lobby/' + myRoomId;
            }
        } else if (data.need_password) {
            const pw = prompt('密码错误，请重新输入：');
            if (pw === null) return;
            _doJoinRoom(name, code, pw);
        } else {
            toast(data.message || '加入失败', 'error');
        }
    } catch (e) {
        toast('网络错误', 'error');
    }
}

// ===== 通用聊天 =====
function setupChat() {
    const chatInput = document.getElementById('chatInput');
    const chatSend = document.getElementById('chatSend');
    if (chatSend) chatSend.addEventListener('click', sendChat);
    if (chatInput) chatInput.addEventListener('keypress', e => { if (e.key === 'Enter') sendChat(); });
}

function sendChat() {
    const input = document.getElementById('chatInput');
    if (!input || !input.value.trim() || !socket) return;
    socket.emit('chat_message', {
        room_id: myRoomId,
        player_id: myPlayerId,
        message: input.value.trim()
    });
    input.value = '';
}

function appendChat(data) {
    // 存活玩家看不到观战者消息
    if (!amSpectator && data.is_spectator) return;

    const box = document.getElementById('chatMessages');
    if (!box) return;
    const div = document.createElement('div');
    div.className = 'chat-msg';
    if (data.is_spectator) div.style.opacity = '0.5';
    div.innerHTML = '<span class="chat-msg-name">' + esc(data.player_name) + '</span> <span class="chat-msg-text">' + esc(data.message) + '</span>';
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
}

// ===== 大厅页 =====
function initLobby() {
    const roomId = document.getElementById('lobbyRoomId')?.dataset.roomid;
    const entry = roomId ? loadRoomEntry(roomId) : null;
    if (!entry || !entry.pid) {
        // 无身份（直接打开链接/新标签页）：回首页预填房间号走加入流程
        window.location.href = '/?room=' + encodeURIComponent(roomId || '');
        return;
    }
    myPlayerId = entry.pid;
    myRoomId = roomId;

    if (!roomId) return;

    socket = io();

    socket.on('connect', () => {
        socket.emit('lobby_join', { room_id: roomId, player_id: myPlayerId });
    });

    socket.on('lobby_update', data => {
        renderLobbyPlayers(data.players || []);
        updateLobbyButtons(data.players || []);
        // 保存玩家列表供房间设置使用
        socket._lobbyPlayers = data.players || {};
        // 同步房间设置状态
        if (!window._roomSettings) window._roomSettings = {};
        if (data.allow_join_after_start !== undefined) {
            window._roomSettings.allow_join_after_start = data.allow_join_after_start;
            const toggle = document.getElementById('allowJoinToggle');
            if (toggle) toggle.checked = data.allow_join_after_start;
        }
        if (data.has_password !== undefined) window._roomSettings.has_password = data.has_password;
        if (data.max_players !== undefined) {
            window._roomSettings.max_players = data.max_players;
            const maxInput = document.getElementById('roomMaxPlayersInput');
            if (maxInput) maxInput.value = data.max_players;
        }
        // 主题色选择高亮同步
        if (window._roomSettings.room_type === 'map_mode') {
            setupThemePicker();
            const me = getSelfPlayer();
            if (me && me.theme_color) {
                const wrap = document.getElementById('themeSwatches');
                if (wrap) wrap.querySelectorAll('.swatch').forEach(s => {
                    s.style.boxShadow = s.dataset.color === me.theme_color ? '0 0 0 3px #f60' : '0 0 0 1px #ccc';
                });
            }
        }
    });

    socket.on('game_started', data => {
        saveRoomEntry(roomId, myPlayerId);
        if (data.room_type === 'map_mode') {
            window.location.href = '/mgame/' + roomId;
        } else {
            window.location.href = '/game/' + roomId;
        }
    });

    socket.on('error_msg', data => {
        toast(data.message, 'error');
        // 恢复开始按钮状态
        const startBtn = document.getElementById('startBtn');
        if (startBtn) { startBtn.disabled = false; startBtn.innerHTML = '<svg viewBox="0 0 24 24"><polygon points="5 3 19 12 5 21 5 3"/></svg><span>开始游戏</span>'; }
    });

    socket.on('ai_api_error', data => showAiApiError(data));

    socket.on('chat_message', data => appendChat(data));

    // 催促通知（房主收到）
    socket.on('urge_received', data => {
        toast(data.player_name + ' 催促你开始游戏！', 'info');
    });

    // 开始按钮
    const startBtn = document.getElementById('startBtn');
    if (startBtn) startBtn.addEventListener('click', () => {
        startBtn.disabled = true;
        startBtn.textContent = '开始中...';
        socket.emit('start_game', { room_id: roomId, player_id: myPlayerId });
    });

    // 催促按钮
    const urgeBtn = document.getElementById('urgeBtn');
    if (urgeBtn) urgeBtn.addEventListener('click', () => {
        socket.emit('urge_start', { room_id: roomId, player_id: myPlayerId });
        toast('已催促房主', 'info');
    });

    // 加入观战按钮
    const spectateBtn = document.getElementById('spectateBtn');
    if (spectateBtn) spectateBtn.addEventListener('click', () => {
        socket.emit('spectate_join', { room_id: roomId, player_id: myPlayerId });
    });

    // 退出观战按钮
    const unspectateBtn = document.getElementById('unspectateBtn');
    if (unspectateBtn) unspectateBtn.addEventListener('click', () => {
        socket.emit('unspectate_join', { room_id: roomId, player_id: myPlayerId });
    });

    // 添加人机按钮
    const addAiBtn = document.getElementById('addAiBtn');
    if (addAiBtn) addAiBtn.addEventListener('click', () => {
        // 登录模式优先后端取配置，但也带上localStorage config作fallback
        const aiConfig = JSON.parse(localStorage.getItem('citywar_ai_config') || '{}');
        socket.emit('add_ai_bot', { room_id: roomId, player_id: myPlayerId, config: aiConfig });
    });

    // 房间设置按钮
    const roomSettingsBtn = document.getElementById('roomSettingsBtn');
    if (roomSettingsBtn) roomSettingsBtn.addEventListener('click', () => openRoomSettings());

    // 被踢通知
    socket.on('kicked', data => {
        toast(data.message || '你已被踢出房间', 'error');
        setTimeout(() => { window.location.href = '/'; }, 1500);
    });
    socket.on('player_kicked', data => {
        toast(data.kicked_name + ' 已被踢出房间', 'info');
    });
    socket.on('host_transferred', data => {
        toast('房主已转让给 ' + data.new_host_name, 'info');
    });

    // 聊天
    setupChat();

    // 初始拉取
    fetchLobbyState(roomId);
}

async function fetchLobbyState(roomId) {
    try {
        const res = await fetch('/api/room/' + roomId + '/status', { headers: authHeaders() });
        const data = await res.json();
        if (data.success) {
            renderLobbyPlayers(data.room.players || []);
            updateLobbyButtons(data.room.players || []);
            // 保存房间设置状态
            window._roomSettings = {
                allow_join_after_start: data.room.allow_join_after_start,
                has_password: data.room.has_password,
                max_players: data.room.max_players,
                room_type: data.room.room_type || 'classic',
            };
            if (window._roomSettings.room_type === 'map_mode') setupThemePicker();
            const toggle = document.getElementById('allowJoinToggle');
            if (toggle && data.room.allow_join_after_start !== undefined) {
                toggle.checked = data.room.allow_join_after_start;
            }
        }
    } catch (e) {}
}

// 从最新玩家列表里取自己的信息
function getSelfPlayer() {
    const arr = socket && socket._lobbyPlayers ? Object.values(socket._lobbyPlayers) : [];
    return arr.find(p => p.id === myPlayerId) || null;
}

// 地图模式：大厅主题色选择
const THEME_COLORS = ['#c0392b', '#2980b9', '#27ae60', '#f39c12', '#8e44ad',
    '#16a085', '#d35400', '#2c3e50', '#e91e63', '#00bcd4',
    '#7cb342', '#795548', '#f06292', '#5c6bc0', '#ffb300', '#26a69a'];

function setupThemePicker() {
    const card = document.getElementById('themeCard');
    const wrap = document.getElementById('themeSwatches');
    if (!card || !wrap) return;
    card.style.display = '';
    if (wrap.childElementCount) return;
    const rid = myRoomId || (document.getElementById('lobbyRoomId')?.dataset.roomid ?? '');
    const me = getSelfPlayer();
    THEME_COLORS.forEach(c => {
        const b = document.createElement('button');
        b.className = 'swatch';
        b.dataset.color = c;
        b.style.cssText = 'width:28px;height:28px;border-radius:50%;border:2px solid #fff;box-shadow:0 0 0 1px #ccc;cursor:pointer;background:' + c;
        if (me && me.theme_color === c) b.style.boxShadow = '0 0 0 3px #f60';
        b.addEventListener('click', () => {
            socket.emit('mm_set_color', { room_id: rid, player_id: myPlayerId, color: c });
            wrap.querySelectorAll('.swatch').forEach(s => s.style.boxShadow = '0 0 0 1px #ccc');
            b.style.boxShadow = '0 0 0 3px #f60';
        });
        wrap.appendChild(b);
    });
}

function renderLobbyPlayers(players) {
    const list = document.getElementById('playerList');
    const specList = document.getElementById('spectatorList');
    if (!list) return;
    list.innerHTML = '';
    if (specList) specList.innerHTML = '';

    const arr = Array.isArray(players) ? players : Object.values(players);
    const regularPlayers = arr.filter(p => !p.is_spectator);
    const spectators = arr.filter(p => p.is_spectator);

    // 渲染玩家列表
    regularPlayers.forEach(p => {
        const li = document.createElement('li');
        li.className = 'player-item' + (p.id === myPlayerId ? ' self' : '');

        const nameTags = [];
        if (p.id === myPlayerId) nameTags.push('<span class="badge badge-blue" style="font-size:10px">我</span>');
        if (p.is_host) nameTags.push('<span class="badge badge-gold" style="font-size:10px">房主</span>');
        if (p.is_ai) nameTags.push('<span class="badge" style="font-size:10px;background:rgba(139,92,246,0.15);color:#8b5cf6">AI</span>');

        let statusBadge = '';
        if (p.is_ready) {
            statusBadge = '<span class="badge badge-green">已准备</span>';
        } else {
            statusBadge = '<span class="badge badge-gray">等待中</span>';
        }

        li.innerHTML = `
            <span class="player-name">
                <span class="player-dot"${p.theme_color ? ' style="background:' + p.theme_color + '"' : ''}></span>
                ${esc(p.name)}
                ${nameTags.join(' ')}
            </span>
            ${statusBadge}
        `;
        list.appendChild(li);
    });

    if (regularPlayers.length === 0) {
        const li = document.createElement('li');
        li.className = 'player-item';
        li.innerHTML = '<span style="color:var(--text-dim)">等待玩家加入...</span>';
        list.appendChild(li);
    }

    // 渲染观战者列表
    if (specList) {
        spectators.forEach(p => {
            const li = document.createElement('li');
            li.className = 'player-item' + (p.id === myPlayerId ? ' self' : '');

            const nameTags = [];
            if (p.id === myPlayerId) nameTags.push('<span class="badge badge-blue" style="font-size:10px">我</span>');

            li.innerHTML = `
                <span class="player-name">
                    <span class="player-dot"></span>
                    ${esc(p.name)}
                    ${nameTags.join(' ')}
                </span>
                <span class="badge badge-blue">观战</span>
            `;
            specList.appendChild(li);
        });

        if (spectators.length === 0) {
            const li = document.createElement('li');
            li.className = 'player-item';
            li.innerHTML = '<span style="color:var(--text-dim)">暂无观战者</span>';
            specList.appendChild(li);
        }
    }
}

function updateLobbyButtons(players) {
    const startBtn = document.getElementById('startBtn');
    const urgeBtn = document.getElementById('urgeBtn');
    const spectateBtn = document.getElementById('spectateBtn');
    const unspectateBtn = document.getElementById('unspectateBtn');
    if (!startBtn || !urgeBtn) return;

    const arr = Array.isArray(players) ? players : Object.values(players);
    const me = arr.find(p => p.id === myPlayerId);
    if (!me) return;

    if (me.is_host) {
        startBtn.style.display = '';
        urgeBtn.style.display = 'none';
    } else {
        startBtn.style.display = 'none';
        urgeBtn.style.display = '';
    }

    // 加入观战按钮：非观战者、非房主可点击加入观战
    if (spectateBtn) {
        spectateBtn.style.display = (!me.is_spectator && !me.is_host) ? '' : 'none';
    }

    // 退出观战按钮：观战者可点击退出观战
    if (unspectateBtn) {
        unspectateBtn.style.display = me.is_spectator ? '' : 'none';
    }

    // 添加人机按钮
    const addAiBtn = document.getElementById('addAiBtn');
    if (addAiBtn) {
        const aiCount = arr.filter(p => p.is_ai).length;
        addAiBtn.style.display = aiCount < 4 ? '' : 'none';
    }

    // 房间设置按钮：仅房主可见
    const roomSettingsBtn = document.getElementById('roomSettingsBtn');
    if (roomSettingsBtn) {
        roomSettingsBtn.style.display = me.is_host ? '' : 'none';
    }
}

// ===== 房间设置弹窗 =====
function openRoomSettings() {
    const modal = document.getElementById('roomSettingsModal');
    if (!modal) return;
    modal.style.display = '';

    // 同步当前状态
    const toggle = document.getElementById('allowJoinToggle');
    if (toggle && window._roomSettings) {
        toggle.checked = window._roomSettings.allow_join_after_start;
    }
    const pwInput = document.getElementById('roomPasswordInput');
    if (pwInput) pwInput.value = '';
    const maxInput = document.getElementById('roomMaxPlayersInput');
    if (maxInput && window._roomSettings) maxInput.value = window._roomSettings.max_players;

    // 填充转让房主和踢人下拉
    const arr = Object.values(socket._lobbyPlayers || {});
    const nonSelfNonAi = arr.filter(p => p.id !== myPlayerId && !p.is_ai && !p.is_spectator);
    const nonSelfNonAiAll = arr.filter(p => p.id !== myPlayerId && !p.is_ai);

    const transferSel = document.getElementById('transferHostSelect');
    if (transferSel) {
        transferSel.innerHTML = '<option value="">-- 选择玩家 --</option>';
        nonSelfNonAi.forEach(p => {
            transferSel.innerHTML += `<option value="${p.id}">${esc(p.name)}</option>`;
        });
    }
    const kickSel = document.getElementById('kickPlayerSelect');
    if (kickSel) {
        kickSel.innerHTML = '<option value="">-- 选择玩家 --</option>';
        nonSelfNonAiAll.forEach(p => {
            kickSel.innerHTML += `<option value="${p.id}">${esc(p.name)}</option>`;
        });
    }

    // 绑定事件（只绑一次）
    if (!window._roomSettingsBound) {
        window._roomSettingsBound = true;

        const toggleEl = document.getElementById('allowJoinToggle');
        if (toggleEl) toggleEl.addEventListener('change', () => {
            socket.emit('room_settings', { room_id: myRoomId, player_id: myPlayerId, allow_join_after_start: toggleEl.checked });
        });

        document.getElementById('savePasswordBtn')?.addEventListener('click', () => {
            const pw = document.getElementById('roomPasswordInput').value.trim();
            socket.emit('room_settings', { room_id: myRoomId, player_id: myPlayerId, password: pw });
            toast(pw ? '密码已设置' : '密码已移除', 'info');
        });

        document.getElementById('saveMaxPlayersBtn')?.addEventListener('click', () => {
            const max = parseInt(document.getElementById('roomMaxPlayersInput').value) || 8;
            socket.emit('room_settings', { room_id: myRoomId, player_id: myPlayerId, max_players: max });
        });

        document.getElementById('transferHostBtn')?.addEventListener('click', async () => {
            const targetId = document.getElementById('transferHostSelect').value;
            if (!targetId) { toast('请选择玩家', 'error'); return; }
            if (!(await showConfirm('确定转让房主？'))) return;
            socket.emit('transfer_host', { room_id: myRoomId, player_id: myPlayerId, target_id: targetId });
            closeRoomSettings();
        });

        document.getElementById('kickPlayerBtn')?.addEventListener('click', async () => {
            const targetId = document.getElementById('kickPlayerSelect').value;
            if (!targetId) { toast('请选择玩家', 'error'); return; }
            const name = document.getElementById('kickPlayerSelect').selectedOptions[0]?.text || '';
            if (!(await showConfirm('确定踢出 ' + name + '？'))) return;
            socket.emit('kick_player', { room_id: myRoomId, player_id: myPlayerId, target_id: targetId });
            closeRoomSettings();
        });
    }
}

function closeRoomSettings() {
    const modal = document.getElementById('roomSettingsModal');
    if (modal) modal.style.display = 'none';
}

// ===== 游戏页 =====
function initGame() {
    const roomId = document.getElementById('gameRoomId')?.dataset.roomid;
    const entry = roomId ? loadRoomEntry(roomId) : null;
    if (!entry || !entry.pid) {
        // 无身份（直接打开链接/新标签页）：回首页预填房间号走加入流程
        window.location.href = '/?room=' + encodeURIComponent(roomId || '');
        return;
    }
    myPlayerId = entry.pid;
    myRoomId = roomId;

    if (!roomId) return;

    // 顶栏房间号
    const topRoomEl = document.getElementById('topRoomId');
    if (topRoomEl) topRoomEl.textContent = roomId;

    // 帮助弹窗
    const helpModal = document.getElementById('helpModal');
    const helpBtn = document.getElementById('helpBtn');
    if (helpBtn && helpModal) {
        helpBtn.addEventListener('click', () => {
            helpModal.style.display = (helpModal.style.display === 'block') ? 'none' : 'block';
        });
        document.getElementById('helpModalClose')?.addEventListener('click', () => {
            helpModal.style.display = 'none';
        });
        helpModal.addEventListener('click', e => {
            if (e.target === helpModal) helpModal.style.display = 'none';
        });
    }

    socket = io();

    // 记录当前对局，服务重启/关浏览器后可从首页回到对局（多房间记录）
    saveLastGame(roomId, myPlayerId);

    socket.on('connect', () => {
        socket.emit('game_join', { room_id: roomId, player_id: myPlayerId });
    });

    socket.on('game_state', data => renderGameState(data));

    socket.on('round_result', data => renderRoundResult(data));

    socket.on('next_round', data => {
        renderGameState(data);
        if (!amSpectator) {
            showActionPanel();
        }
        const continueBtn = document.getElementById('continueBtn');
        if (continueBtn) {
            continueBtn.disabled = false;
            continueBtn.innerHTML = '继续行动';
        }
        toast('第 ' + data.round + ' 回合开始', 'info');
    });

    socket.on('chat_message', data => appendChat(data));

    socket.on('error_msg', data => {
        // 连续操作超过5次用普通提示而非错误
        if (data.message && data.message.includes('连续操作超过5次')) {
            toast(data.message, 'info');
        } else {
            toast(data.message, 'error');
        }
    });

    socket.on('ai_api_error', data => showAiApiError(data));

    socket.on('back_to_lobby', data => {
        // 游戏结束，所有人回到大厅
        saveRoomEntry(myRoomId, myPlayerId);
        window.location.href = '/lobby/' + myRoomId;
    });

    socket.on('skill_used', data => {
        toast(data.message, 'success');
        // 记录到上帝视角历史
        const round = parseInt(document.getElementById('statRound')?.textContent || '1');
        _godViewHistory.push({ round: round, type: 'action', text: data.message });
        // 更新玩家状态
        if (data.players) {
            renderGameState({ players: data.players, round: round });
        }
    });

    // 其他人使用技能卡时，只更新玩家公开状态，保留自己的技能卡
    socket.on('players_update', data => {
        if (data.players) {
            updatePlayerPublicState(data.players);
        }
    });

    socket.on('player_action_ready', data => {
        // 记录到上帝视角历史
        if (data.action_detail) {
            const round = parseInt(document.getElementById('statRound')?.textContent || '1');
            const detail = data.action_detail;
            const actionNames = { 'attack': '攻城', 'defend': '守城', 'jungle': '打野', 'duel': '约战', 'repair': '修城', 'alliance': '结盟', 'dissolve_alliance': '解盟', 'skip': '跳过' };
            let text = data.player_name + ' 提交行动 [' + (actionNames[detail.type] || detail.type) + (detail.extra ? '·二般人' : '') + ']';
            if (detail.target_name) text += ' | 目标：' + detail.target_name;
            if (detail.bet) text += ' | 赌注：' + detail.bet + ' 城池';
            _godViewHistory.push({ round: round, type: 'action', text: text });
            if (amSpectator) {
                renderGodView(window._lastPlayers || []);
            }
        }

        if (data.player_id === myPlayerId) {
            const detail = data.action_detail || {};
            onActionAccepted(data.action_type || selectedAction);
            if (detail.extra) {
                toast('二般人：第二行动已提交', 'success');
            } else if (_myStatusEffects && _myStatusEffects.extra_action > 0) {
                toast('二般人生效：本轮还可再提交一次行动（攻城/守城/打野/修城/跳过）', 'info');
                showHint('二般人生效：请再选择一次行动');
                actionSubmitted = false; // 允许继续提交第二行动
            }
        } else {
            toast(data.player_name + ' 已提交行动', 'info');
        }
    });

     socket.on('game_ended', data => {
         const name = data.winner ? data.winner.name : '无人';
         toast('游戏结束！' + name + ' 获胜！', 'success');

         // 隐藏所有操作面板
         const panels = ['actionPanel', 'duelPanel', 'auctionPanel', 'skillCardArea', 'spectatorArea', 'godViewPanel'];
         panels.forEach(id => {
             const el = document.getElementById(id);
             if (el) el.style.display = 'none';
         });
         // 隐藏行动面板标题
         const apTitle = document.getElementById('actionPanelTitle');
         if (apTitle) apTitle.style.display = 'none';

         // 确保会议面板显示
         const mp = document.getElementById('meetingPanel');
         if (mp) mp.style.display = 'block';

         // 将继续按钮改为退出游戏按钮
         const continueBtn = document.getElementById('continueBtn');
         if (continueBtn) {
             continueBtn.style.display = 'block';
             continueBtn.disabled = false;
             continueBtn.textContent = '退出游戏';
             continueBtn.onclick = () => {
                 socket.emit('leave_game', { room_id: myRoomId, player_id: myPlayerId });
             };
         }
     });

    // 结盟请求通知（卡片式）
    socket.on('alliance_request', data => {
        if (data.to_player_id === myPlayerId) {
            showAllianceCard(data.from_player_id, data.from_player_name);
        }
    });

    // 约战事件
    socket.on('duel_request', data => showDuelRequest(data));

    socket.on('duel_started', data => showDuelPanel(data));

    socket.on('duel_shot_result', data => onDuelShotResult(data));

    socket.on('duel_next_turn', data => onDuelNextTurn(data));

    socket.on('duel_ended', data => onDuelEnded(data));

    // 濒死抉择（不死图腾）：仅濒死玩家收到
    socket.on('death_choice', data => {
        if (data.player_id !== myPlayerId) return;
        showDeathChoicePanel(data);
    });

    // 濒死抉择结果：全员可见
    socket.on('death_resolved', data => {
        hideDeathChoicePanel();
        const msgs = data.messages || (data.message ? [data.message] : []);
        msgs.forEach(m => toast(m, 'info'));
        _godViewHistory.push({ round: parseInt(document.getElementById('statRound')?.textContent || '1'), type: 'death', text: '[濒死] ' + msgs.join('；') });
        if (data.players) {
            const round = parseInt(document.getElementById('statRound')?.textContent || '1');
            renderGameState({ players: data.players, round: round });
            // 恢复面板：存活者回到会议小结，阵亡者进入上帝视角
            const me = Object.values(data.players).find(p => p.id === myPlayerId);
            if (me) {
                if (me.is_alive && !me.is_spectator) {
                    const mp = document.getElementById('meetingPanel');
                    if (mp) mp.style.display = 'block';
                } else {
                    ['actionPanel', 'meetingPanel', 'duelPanel', 'auctionPanel'].forEach(id => {
                        const el = document.getElementById(id);
                        if (el) el.style.display = 'none';
                    });
                    const apTitle = document.getElementById('actionPanelTitle');
                    if (apTitle) apTitle.style.display = 'none';
                }
            }
        }
    });

    socket.on('duel_rejected', data => {
        // 显示拒绝提示
        const rejectedMsg = (data.rejecter_name || '?') + ' 拒绝了约战，贡奉了 ' + (data.tribute || 0) + ' 城池给 ' + (data.other_name || '?');
        toast(rejectedMsg, 'info');
        // 隐藏约战面板
        const dp = document.getElementById('duelPanel');
        if (dp) dp.style.display = 'none';
        // 记录到上帝视角
        const round = parseInt(document.getElementById('statRound')?.textContent || '1');
        _godViewHistory.push({ round: round, type: 'duel', text: '[约战拒绝] ' + rejectedMsg });
    });

    // 拍卖事件
    socket.on('auction_started', data => showAuctionPanel(data));

    socket.on('auction_updated', data => {
        const bidEl = document.getElementById('auctionCurrentBid');
        const bidderEl = document.getElementById('auctionHighestBidder');
        if (bidEl) bidEl.textContent = data.current_bid;
        if (bidderEl) bidderEl.textContent = data.highest_bidder_name ? '最高出价：' + data.highest_bidder_name : '';
        // 更新输入框最小值
        const inp = document.getElementById('auctionBidInput');
        if (inp) inp.min = data.current_bid + 10;
    });

    socket.on('auction_ended', data => {
        if (data.passed) {
            toast('拍卖结束，无人出价', 'info');
        } else {
            toast('拍卖结束！' + data.winner_name + ' 以 ' + data.bid + ' 城池拍得【' + (data.skill_card?.name || '技能卡') + '】', 'success');
        }
        hideAuctionPanel();
        // 清理倒计时
        if (window._auctionTimer) { clearInterval(window._auctionTimer); window._auctionTimer = null; }
        // 更新玩家状态
        if (data.players) {
            const round = parseInt(document.getElementById('statRound')?.textContent || '1');
            renderGameState({ players: data.players, round: round });
        }
    });

    // 操作按钮 - 点击只选中，不立刻提交
    document.querySelectorAll('.act-btn[data-action]').forEach(btn => {
        btn.addEventListener('click', () => {
            const action = btn.dataset.action;
            selectAction(action);
        });
    });

    // 继续行动按钮
    const continueBtn = document.getElementById('continueBtn');
    if (continueBtn) continueBtn.addEventListener('click', () => {
        socket.emit('ready_next_round', { room_id: myRoomId, player_id: myPlayerId });
        continueBtn.disabled = true;
        continueBtn.textContent = '等待其他玩家...';
    });

    // 聊天
    setupChat();
}

function selectAction(action) {
    selectedAction = action;
    actionSubmitted = false;

    // 隐藏提示
    const hint = document.getElementById('actionHint');
    if (hint) { hint.style.display = 'none'; }

    // 重置玩家卡片选择
    document.querySelectorAll('.p-card').forEach(c => {
        c.classList.remove('selected');
        c.onclick = null;
    });

    // 根据行动类型处理
    if (action === 'attack') {
        showHint('请点击一名玩家作为攻城目标');
        enableTargetSelection(action);
    } else if (action === 'duel') {
        showHint('请点击一名玩家发起约战');
        enableTargetSelection(action);
    } else if (action === 'jungle') {
        submitAction('jungle');
    } else if (action === 'defend') {
        submitAction('defend');
    } else if (action === 'repair') {
        submitAction('repair');
    } else if (action === 'alliance') {
        // 前端预校验
        const aliveCards = document.querySelectorAll('.p-card:not(.dead):not(.self)');
        const aliveCount = aliveCards.length + 1; // +1 for self
        if (aliveCount <= 2) {
            toast('场上仅剩2名玩家，无法结盟', 'error');
            return;
        }
        showHint('请点击一名玩家发起结盟');
        enableTargetSelection(action);
    } else if (action === 'dissolve_alliance') {
        submitAction('dissolve_alliance');
    } else if (action === 'skip') {
        submitAction('skip');
    }
}

function enableTargetSelection(action) {
    document.querySelectorAll('.p-card').forEach(card => {
        if (!card.classList.contains('self') && !card.classList.contains('dead')) {
            card.onclick = () => {
                document.querySelectorAll('.p-card').forEach(c => c.classList.remove('selected'));
                card.classList.add('selected');
                if (action === 'duel') {
                    duelTargetId = card.dataset.pid;
                    showDuelBetPanel();
                } else if (action === 'skill') {
                    // 技能卡使用目标
                    const targetId = card.dataset.pid;
                    if (window._pendingSkillCard) {
                        submitSkill(window._pendingSkillCard, targetId);
                    }
                } else {
                    submitAction(action, card.dataset.pid);
                }
            };
        }
    });
}

function showDuelBetPanel() {
    // 用输入框代替按钮
    const hint = document.getElementById('actionHint');
    if (!hint) return;

    // 计算最大赌注
    const targetCard = document.querySelector(`.p-card[data-pid="${duelTargetId}"]`);
    const targetCities = targetCard ? parseInt(targetCard.querySelector('.p-card-cities').textContent) : 100;
    const maxBet = Math.floor(Math.min(myCities, targetCities) * 0.6);

    hint.innerHTML = `
        <div style="text-align:center">
            <div style="margin-bottom:8px">输入约战赌注（最多 ${maxBet} 城池）</div>
            <div style="display:flex;gap:6px;justify-content:center;align-items:center">
                <input type="number" id="duelBetInput" class="field-input" style="width:100px;text-align:center;padding:6px" min="1" max="${maxBet}" value="20">
                <button class="btn btn-danger" style="padding:6px 16px;font-size:13px" onclick="submitDuelFromInput()">确认约战</button>
            </div>
        </div>
    `;
    hint.style.display = 'block';

    // 回车提交
    setTimeout(() => {
        const inp = document.getElementById('duelBetInput');
        if (inp) inp.addEventListener('keypress', e => { if (e.key === 'Enter') submitDuelFromInput(); });
    }, 50);
}

// ===== 结盟通知卡片 =====
function showAllianceCard(fromPlayerId, fromPlayerName) {
    // 移除已有的卡片
    const old = document.getElementById('allianceCard');
    if (old) old.remove();

    // 如果自己已结盟，不显示请求
    const myData = (window._lastPlayers || []).find(p => p.id === myPlayerId);
    if (myData && myData.alliance_with) return;

    const card = document.createElement('div');
    card.id = 'allianceCard';
    card.className = 'alliance-notify-card';
    card.innerHTML = `
        <div class="alliance-notify-title">${esc(fromPlayerName)} 请求与你结盟</div>
        <div class="alliance-notify-btns">
            <button class="btn btn-primary alliance-accept-btn" style="padding:5px 14px;font-size:12px" data-from-id="${esc(fromPlayerId)}">同意</button>
            <button class="btn btn-outline alliance-reject-btn" style="padding:5px 14px;font-size:12px">拒绝</button>
        </div>
    `;
    // 绑定事件（避免 onclick 内联注入）
    card.querySelector('.alliance-accept-btn').addEventListener('click', () => {
        acceptAlliance(fromPlayerId);
    });
    card.querySelector('.alliance-reject-btn').addEventListener('click', () => {
        dismissAllianceCard();
    });
    // 插入到操作面板之前
    const ap = document.getElementById('actionPanel');
    if (ap && ap.parentNode) {
        ap.parentNode.insertBefore(card, ap);
    }
}

function acceptAlliance(fromPlayerId) {
    submitAction('alliance', fromPlayerId);
    dismissAllianceCard();
}

function dismissAllianceCard() {
    const card = document.getElementById('allianceCard');
    if (card) card.remove();
}

// 动态控制结盟/解盟按钮
function updateAllianceButton(myData, allPlayers) {
    const allianceBtn = document.querySelector('.act-btn[data-action="alliance"]') ||
                        document.querySelector('.act-btn[data-action="dissolve_alliance"]');
    if (!allianceBtn) return;

    const hasAlliance = myData && myData.alliance_with;
    if (hasAlliance) {
        // 已结盟 → 显示解盟按钮
        const partner = allPlayers.find(p => p.id === myData.alliance_with);
        allianceBtn.dataset.action = 'dissolve_alliance';
        allianceBtn.innerHTML = `
            <svg viewBox="0 0 24 24"><path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 7a4 4 0 108 0 4 4 0 00-8 0zm12 14v-2a4 4 0 00-3-3.87"/><line x1="1" y1="1" x2="23" y2="23" stroke="currentColor" stroke-width="2"/></svg>
            解盟` + (partner ? '（' + esc(partner.name) + '）' : '');
    } else {
        // 未结盟 → 显示结盟按钮
        allianceBtn.dataset.action = 'alliance';
        allianceBtn.innerHTML = `
            <svg viewBox="0 0 24 24"><path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 7a4 4 0 108 0 4 4 0 00-8 0zm12 14v-2a4 4 0 00-3-3.87"/></svg>
            结盟`;
    }
}

function submitDuelFromInput() {
    const inp = document.getElementById('duelBetInput');
    if (!inp) return;
    const bet = parseInt(inp.value);
    if (!bet || bet <= 0) {
        toast('请输入有效的赌注', 'error');
        return;
    }
    if (!duelTargetId) return;
    submitAction('duel', duelTargetId, bet);
    duelTargetId = null;
}

function showHint(text) {
    const hint = document.getElementById('actionHint');
    if (hint) {
        hint.textContent = text;
        hint.style.display = 'block';
    }
}

function submitAction(action, targetId, bet) {
    const data = { room_id: myRoomId, player_id: myPlayerId, action_type: action };
    if (targetId) data.target_id = targetId;
    if (bet) data.bet = bet;

    socket.emit('submit_action', data);
}

// 后端确认行动有效后的处理
function onActionAccepted(action) {
    actionSubmitted = true;
    selectedAction = action;

    // 高亮选中按钮
    document.querySelectorAll('.act-btn[data-action]').forEach(b => b.classList.remove('active'));
    const btn = document.querySelector(`.act-btn[data-action="${action}"]`);
    if (btn) btn.classList.add('active');

    // 显示已提交状态
    const actionNames = {
        'attack': '攻城', 'defend': '守城', 'jungle': '打野',
        'duel': '约战', 'repair': '修城', 'alliance': '结盟',
        'dissolve_alliance': '解盟', 'skip': '跳过'
    };
    showHint('已选择：' + (actionNames[action] || action) + '（可点击其他操作更改）');

    // 重置玩家卡片点击
    document.querySelectorAll('.p-card').forEach(c => {
        c.classList.remove('selected');
        c.onclick = null;
    });

    toast('行动已提交', 'success');
}

function renderGameState(data) {
    const roundEl = document.getElementById('statRound');
    const citiesEl = document.getElementById('statCities');
    const cardsEl = document.getElementById('statCards');
    const phaseEl = document.getElementById('statPhase');

    const currentRound = data.round || 1;
    const isNewRound = currentRound !== _lastRenderedRound;
    _lastRenderedRound = currentRound;

    if (roundEl) roundEl.textContent = currentRound;
    if (phaseEl) phaseEl.textContent = _phaseLabel(data.phase);

    // 计算并显示倍率
    const multBox = document.getElementById('statMultBox');
    const multEl = document.getElementById('statMult');
    if (multBox && multEl) {
        if (currentRound >= 24) {
            multEl.textContent = '×8';
            multBox.style.display = '';
        } else if (currentRound >= 16) {
            multEl.textContent = '×4';
            multBox.style.display = '';
        } else if (currentRound >= 8) {
            multEl.textContent = '×2';
            multBox.style.display = '';
        } else {
            multBox.style.display = 'none';
        }
    }

    // 判断自己是否是观战者
    let myData = null;
    let mySkills = [];
    const spectators = [];

    const grid = document.getElementById('playerGrid');
    if (!grid || !data.players) return;
    grid.innerHTML = '';
    const arr = Array.isArray(data.players) ? data.players : Object.values(data.players);
    window._lastPlayers = arr;
    arr.forEach(p => {
        if (p.id === myPlayerId) {
            myData = p;
            myCities = p.cities;
            mySkills = p.skills || [];
            if (citiesEl) citiesEl.textContent = p.cities;
            if (cardsEl) cardsEl.textContent = p.skills_count || 0;
        }
        // 观战者不显示在玩家网格中
        if (p.is_spectator) {
            spectators.push(p);
            return;
        }
        const div = document.createElement('div');
        div.className = 'p-card' + (p.id === myPlayerId ? ' self' : '') + (!p.is_alive ? ' dead' : '');
        div.dataset.pid = p.id;
        const aiBadge = p.is_ai ? ' <span class="badge" style="font-size:10px;background:rgba(139,92,246,0.15);color:#8b5cf6">AI</span>' : '';
        div.innerHTML = `
            <div class="p-card-name">${esc(p.name)} ${p.id === myPlayerId ? '<span class="badge badge-blue">我</span>' : ''}${aiBadge}</div>
            <div class="p-card-cities">${p.cities}<small>城</small></div>
        `;
        grid.appendChild(div);
    });

    // 更新观战席
    const specArea = document.getElementById('spectatorArea');
    const specList = document.getElementById('spectatorList');
    if (specArea && specList) {
        if (spectators.length > 0) {
            specArea.style.display = 'block';
            specList.innerHTML = spectators.map(p => {
                const tag = p.id === myPlayerId ? ' <span class="badge badge-blue" style="font-size:10px">我</span>' : '';
                return '<span style="margin-right:10px">' + esc(p.name) + tag + '</span>';
            }).join('');
            const specRoomId = document.getElementById('specRoomId');
            if (specRoomId) specRoomId.textContent = myRoomId;
        } else {
            specArea.style.display = 'none';
        }
    }

    // 更新技能卡区域与自己的增益状态栏
    updateSkillCards(mySkills);
    if (myData && myData.status_effects) updateMyStatusEffects(myData.status_effects);

    // 后期操作
    const lateActions = document.getElementById('lateActions');
    if (lateActions) lateActions.style.display = (data.round >= 3) ? 'block' : 'none';

    // 更新结盟/解盟按钮
    updateAllianceButton(myData, arr);

    // 观战者隐藏操作面板，显示上帝视角
    const isSpectator = myData && (myData.is_spectator || !myData.is_alive);
    amSpectator = !!isSpectator;
    const actionPanel = document.getElementById('actionPanel');
    if (actionPanel) {
        if (amSpectator) {
            actionPanel.style.display = 'none';
        } else {
            actionPanel.style.display = 'block';
        }
    }

    // 上帝视角面板
    renderGodView(arr);

    if (amSpectator) {
        updateSpectatorSkillCards(arr);
    } else {
        // 保存当前行动状态，防止同一回合内的状态更新（如技能卡使用）重置已提交的行动
        const savedSubmitted = actionSubmitted;
        const savedAction = selectedAction;
        showActionPanel();
        // 同一回合内，如果玩家已提交行动，恢复提交状态
        if (!isNewRound && savedSubmitted) {
            actionSubmitted = savedSubmitted;
            selectedAction = savedAction;
            if (savedAction) {
                document.querySelectorAll('.act-btn[data-action]').forEach(b => b.classList.remove('active'));
                const btn = document.querySelector(`.act-btn[data-action="${savedAction}"]`);
                if (btn) btn.classList.add('active');
            }
        }
    }
}

function updatePlayerPublicState(players) {
    const grid = document.getElementById('playerGrid');
    if (!grid) return;
    const arr = Array.isArray(players) ? players : Object.values(players);
    arr.forEach(p => {
        const card = grid.querySelector(`.p-card[data-pid="${p.id}"]`);
        if (card) {
            // 更新城池数
            const citiesEl = card.querySelector('.p-card-cities');
            if (citiesEl) citiesEl.innerHTML = p.cities + '<small>城</small>';
            // 更新死亡状态
            if (!p.is_alive) card.classList.add('dead');
            else card.classList.remove('dead');
        }
        // 更新自己的城池数和技能卡数量
        if (p.id === myPlayerId) {
            const citiesEl = document.getElementById('statCities');
            if (citiesEl) citiesEl.textContent = p.cities;
            myCities = p.cities;
            const cardsEl = document.getElementById('statCards');
            if (cardsEl && p.skills_count !== undefined) cardsEl.textContent = p.skills_count;
            if (p.status_effects) updateMyStatusEffects(p.status_effects);
        }
    });
}

// ===== 增益状态栏（自己的 status_effects） =====
let _myStatusEffects = {};

const BUFF_LABELS = {
    next_attack_multiplier: v => '猛攻：下次攻城×' + v,
    lifesteal_percent: v => '吸血：攻击吸取' + Math.round(v * 100) + '%总血量',
    permanent_damage_bonus: v => '伤害永久+' + v,
    permanent_attack_bonus: v => '攻击加成+' + Math.round(v * 100) + '%',
    damage_reduction: v => '减伤' + Math.round(v * 100) + '%',
    permanent_reduction: v => '永久减伤' + Math.round(v * 100) + '%',
    flat_damage_reduction: v => '定值减伤' + v,
    reflect: v => '被攻反弹' + v,
    immune: () => '伤害免疫',
    invulnerable: () => '无懈可击（抵消有害技能）',
    untargetable: () => '不可被选中',
    ignore_defend: () => '攻城无视守城',
    stun: v => '眩晕' + v + '轮',
    skip_turn: () => '下轮跳过',
    force_attack: () => '强制攻城',
    recurring: v => '屯田：每轮+' + (v.amount || 0) + '（剩' + (v.rounds || 0) + '轮）',
    recurring_heal: v => '每轮回血+' + v,
    delay_troops: v => '撒豆成兵（剩' + (v.rounds || 0) + '轮）',
    income_multiplier: v => '收益×' + v,
    double_gain: () => '收益×2',
    extra_action: v => '二般人：还可行动' + v + '次',
    no_alliance: v => '禁止联盟' + v + '轮',
    reverse_no_attack: () => '逆转：3轮内不能互攻',
    immortal_totem: v => '图腾守护：减伤' + Math.round((v.post_save_reduction || 0) * 100) + '%（剩' + (v.post_save_rounds || 0) + '轮）'
};

function updateMyStatusEffects(effects) {
    if (!effects || typeof effects !== 'object') return;
    _myStatusEffects = effects;
    renderBuffBar();
}

function renderBuffBar() {
    const bar = document.getElementById('buffBar');
    const list = document.getElementById('buffList');
    if (!bar || !list) return;
    if (typeof amSpectator !== 'undefined' && amSpectator) {
        bar.style.display = 'none';
        return;
    }

    const entries = Object.entries(_myStatusEffects || {}).filter(([k]) => BUFF_LABELS[k]);
    if (!entries.length) {
        bar.style.display = 'none';
        return;
    }
    bar.style.display = 'block';
    list.innerHTML = '';
    entries.forEach(([k, v]) => {
        try {
            const label = BUFF_LABELS[k](v);
            const chip = document.createElement('span');
            chip.className = 'skill-card-type type-defense';
            chip.style.cssText = 'font-size:11px;padding:3px 8px;border-radius:10px;display:inline-block';
            chip.textContent = label;
            list.appendChild(chip);
        } catch (e) { /* 忽略异常值 */ }
    });
}


function updateSkillCards(skills) {
    const area = document.getElementById('skillCardArea');
    const container = document.getElementById('skillCards');
    if (!area || !container) return;

    // 保存技能列表供后续使用
    area._skills = skills || [];

    if (skills && skills.length > 0) {
        area.style.display = 'block';
        container.innerHTML = '';
        const typeLabels = { attack: '攻击', defense: '防御', resource: '资源', special: '特殊' };
        skills.forEach((card, idx) => {
            const t = card.type || 'special';
            const div = document.createElement('div');
            div.className = 'skill-card type-' + t;
            div.innerHTML = `
                <div class="skill-card-header">
                    <span class="skill-card-name">${esc(card.name || '技能卡')}</span>
                    <span class="skill-card-type type-${t}">${typeLabels[t] || t}</span>
                </div>
                <div class="skill-card-desc">${esc(card.description || '')}</div>
                <div class="skill-card-actions">
                    <button class="btn btn-primary" onclick="useSkillCard(${idx})">使用</button>
                    <button class="btn btn-secondary" onclick="cancelSkillCard()">取消</button>
                </div>
            `;
            container.appendChild(div);
        });
    } else {
        area.style.display = 'none';
    }
}

// 观战者上帝视角：显示所有存活玩家的技能卡
function updateSpectatorSkillCards(players) {
    const area = document.getElementById('skillCardArea');
    const container = document.getElementById('skillCards');
    if (!area || !container) return;

    const alivePlayers = players.filter(p => p.is_alive && !p.is_spectator && p.skills && p.skills.length > 0);
    if (alivePlayers.length > 0) {
        area.style.display = 'block';
        container.innerHTML = '';
        const typeLabels = { attack: '攻击', defense: '防御', resource: '资源', special: '特殊' };
        alivePlayers.forEach(p => {
            const header = document.createElement('div');
            header.style.cssText = 'font-size:12px;color:var(--orange);margin-bottom:4px;font-weight:600';
            header.textContent = p.name + ' 的技能卡';
            container.appendChild(header);
            p.skills.forEach(card => {
                const t = card.type || 'special';
                const div = document.createElement('div');
                div.className = 'skill-card type-' + t;
                div.innerHTML = `
                    <div class="skill-card-header">
                        <span class="skill-card-name">${esc(card.name || '技能卡')}</span>
                        <span class="skill-card-type type-${t}">${typeLabels[t] || t}</span>
                    </div>
                    <div class="skill-card-desc">${esc(card.description || '')}</div>
                `;
                container.appendChild(div);
            });
        });
    } else {
        area.style.display = 'none';
    }
}

// ===== 上帝视角面板 =====
let _godViewExpanded = false;
let _godViewHistory = []; // { round, type, text }

function renderGodView(players) {
    const panel = document.getElementById('godViewPanel');
    const content = document.getElementById('godViewContent');
    if (!panel || !content) return;

    if (!amSpectator) {
        panel.style.display = 'none';
        return;
    }

    panel.style.display = 'block';
    const round = parseInt(document.getElementById('statRound')?.textContent || '1');
    const actionNames = { 'attack': '攻城', 'defend': '守城', 'jungle': '打野', 'duel': '约战', 'repair': '修城', 'alliance': '结盟', 'dissolve_alliance': '解盟' };
    const typeIcons = {
        'action': '&#9654;', 'system': '&#9881;', 'city': '&#9650;',
        'event': '&#9888;', 'duel': '&#9876;', 'duel_system': '&#9733;',
        'skill': '&#9733;', 'alliance': '&#9829;', 'dissolve_alliance': '&#9829;'
    };
    const typeColors = {
        'action': '#94a3b8', 'system': '#60a5fa', 'city': '#f59e0b',
        'event': '#f87171', 'duel': '#a78bfa', 'duel_system': '#c084fc',
        'skill': '#facc15', 'alliance': '#4ade80', 'dissolve_alliance': '#fb923c'
    };

    // 记录当前回合操作到历史（避免重复）
    const alivePlayers = players.filter(p => p.is_alive && !p.is_spectator);
    alivePlayers.forEach(p => {
        if (p.action) {
            let detail = actionNames[p.action.type] || p.action.type || '?';
            if (p.action.target_id) {
                const target = players.find(tp => tp.id === p.action.target_id);
                if (target) detail += ' → ' + target.name;
            }
            if (p.action.bet) detail += '，赌注 ' + p.action.bet + ' 城池';
            const text = p.name + ' 提交行动：' + detail;
            if (!_godViewHistory.some(h => h.round === round && h.text === text)) {
                _godViewHistory.push({ round: round, type: 'action', text: text });
            }
        }
    });

    // 约战系统信息
    if (window._godDuelInfo) {
        const di = window._godDuelInfo;
        const text = '约战系统 | 弹仓 ' + di.chambers + ' 孔 | 实弹在第 ' + (di.bullet_pos + 1) + ' 发 | 已开 ' + di.fired + ' 发 | 剩余 ' + (di.chambers - di.fired) + ' 发 | 轮到 ' + (di.current_turn_name || '?');
        if (!_godViewHistory.some(h => h.round === round && h.type === 'duel_system' && h.text === text)) {
            _godViewHistory.push({ round: round, type: 'duel_system', text: text });
        }
    }

    // ---- 渲染：当前玩家概览 ----
    let overviewHtml = '<div class="god-overview">';
    alivePlayers.forEach(p => {
        const skillList = (p.skills && p.skills.length > 0)
            ? p.skills.map(s => '<span class="god-skill-tag">' + esc(s.name) + '</span>').join('')
            : '<span style="opacity:.4">无</span>';
        let actionStr = '等待中';
        if (p.action) {
            actionStr = actionNames[p.action.type] || p.action.type;
            if (p.action.target_id) {
                const t = players.find(tp => tp.id === p.action.target_id);
                if (t) actionStr += ' → ' + t.name;
            }
            if (p.action.bet) actionStr += '（' + p.action.bet + '城）';
        }
        const allyName = p.alliance_with ? (players.find(ap => ap.id === p.alliance_with)?.name || '?') : '';
        overviewHtml += `<div class="god-player-row">
            <span class="god-pname">${esc(p.name)}</span>
            <span class="god-pcities">${p.cities}城</span>
            <span class="god-paction">${actionStr}</span>
            ${allyName ? '<span class="god-pally">结盟 ' + esc(allyName) + '</span>' : ''}
            <div class="god-pskills">${skillList}</div>
        </div>`;
    });
    overviewHtml += '</div>';

    // 约战实时信息（含弹仓可视化）
    if (window._godDuelInfo) {
        const di = window._godDuelInfo;
        // 弹仓可视化
        let chambersHtml = '<div class="god-duel-chambers">';
        for (let i = 0; i < di.chambers; i++) {
            let cls = 'god-chamber';
            let label = (i + 1);
            if (i < di.fired) {
                cls += i === di.bullet_pos ? ' hit' : ' fired';
                label = i === di.bullet_pos ? 'X' : '-';
            } else if (i === di.bullet_pos) {
                cls += ' bullet';  // 上帝视角能看到子弹
                label = '!';
            }
            chambersHtml += `<span class="${cls}">${label}</span>`;
        }
        chambersHtml += '</div>';
        overviewHtml += `<div class="god-duel-live">
            <div style="color:#a855f7;font-weight:600;margin-bottom:4px">&#9876; 约战进行中 | 轮到：${esc(di.current_turn_name || '?')}</div>
            <div style="margin-bottom:4px">实弹位置：第 ${di.bullet_pos + 1} 发 | 已开 ${di.fired} 发 | 剩余 ${di.chambers - di.fired} 发</div>
            ${chambersHtml}
        </div>`;
    }

    // ---- 渲染：日志区域 ----
    const latestCount = 5;
    const historyItems = _godViewHistory.slice().reverse();
    const showItems = _godViewExpanded ? historyItems : historyItems.slice(0, latestCount);
    const hasMore = historyItems.length > latestCount;

    let logHtml = '<div class="god-log">';
    if (showItems.length > 0) {
        showItems.forEach(h => {
            const icon = typeIcons[h.type] || '&#8226;';
            const color = typeColors[h.type] || '#7a8baa';
            logHtml += `<div class="god-log-entry">
                <span class="god-log-round">R${h.round}</span>
                <span class="god-log-icon" style="color:${color}">${icon}</span>
                <span class="god-log-text" style="color:${color}">${esc(h.text)}</span>
            </div>`;
        });
        if (hasMore && !_godViewExpanded) {
            logHtml += `<div class="god-log-more">... 还有 ${historyItems.length - latestCount} 条日志</div>`;
        }
    } else {
        logHtml += '<div class="god-log-empty">暂无日志</div>';
    }
    logHtml += '</div>';

    // 展开/收起按钮
    let toggleHtml = '';
    if (hasMore || _godViewExpanded) {
        toggleHtml = `<button class="god-view-toggle" onclick="toggleGodView()">${_godViewExpanded ? '&#9650; 收起日志' : '&#9660; 展开全部日志（' + historyItems.length + '条）'}</button>`;
    }

    content.innerHTML = overviewHtml + logHtml + toggleHtml;
}

function toggleGodView() {
    _godViewExpanded = !_godViewExpanded;
    renderGodView(window._lastPlayers || []);
}

// 技能卡需要目标的类型和卡牌ID
const SKILL_NEEDS_TARGET = ['attack', 'special'];
const SKILL_NO_TARGET_IDS = [
    'first_aid',                      // 原有
    'plus_damage', 'fierce_attack',   // 攻击类自身buff
    'lifesteal', 'damage_boost',      // 攻击类自身buff
    'arrow_rain',                     // 攻击类AOE
    'double_action', 'upgrade',       // 特殊类自身buff
];

function useSkillCard(idx) {
    const area = document.getElementById('skillCardArea');
    if (!area) return;
    const mySkills = area._skills || [];
    if (idx < 0 || idx >= mySkills.length) return;

    const card = mySkills[idx];
    const t = card.type || 'special';
    const skillId = card.skill_type || '';

    // 升级卡：先选择要升级的目标技能卡
    if (skillId === 'upgrade') {
        const others = mySkills.filter((s, j) => j !== idx);
        if (!others.length) {
            toast('没有可升级的技能卡', 'error');
            return;
        }
        showUpgradeTargetSelection(card, others);
        return;
    }

    // 判断是否需要选择目标
    const needsTarget = SKILL_NEEDS_TARGET.includes(t) && !SKILL_NO_TARGET_IDS.includes(skillId);

    if (needsTarget) {
        // 需要选择目标
        window._pendingSkillIdx = idx;
        window._pendingSkillCard = card;
        showHint('请点击一名玩家作为技能卡目标');
        enableTargetSelection('skill');
    } else {
        // 无需目标，直接使用
        submitSkill(card, null);
    }
}

function cancelSkillCard() {
    window._pendingSkillIdx = null;
    window._pendingSkillCard = null;
    window._upgradeOptions = null;
    // 清除选中状态
    document.querySelectorAll('.p-card').forEach(c => {
        c.classList.remove('selected');
        c.onclick = null;
    });
    const hint = document.getElementById('actionHint');
    if (hint) hint.style.display = 'none';
    toast('已取消使用技能卡', 'info');
}

// 升级卡：选择要升级的目标技能卡
function showUpgradeTargetSelection(upgradeCard, others) {
    const hint = document.getElementById('actionHint');
    if (!hint) return;
    window._pendingSkillCard = upgradeCard;
    window._upgradeOptions = others;
    const btns = others.map((s, i) =>
        `<button class="btn btn-secondary" style="padding:6px 12px;font-size:13px;margin:3px" onclick="submitUpgradeTarget(${i})">${esc(s.name || '技能卡')}${s.upgraded ? '（可再升级）' : ''}</button>`
    ).join('');
    hint.innerHTML = `
        <div style="text-align:center">
            <div style="margin-bottom:8px">升级卡：选择一张技能卡，效果数值×2</div>
            <div>${btns}</div>
            <div style="margin-top:6px"><button class="btn" style="padding:6px 12px;font-size:13px" onclick="cancelSkillCard()">取消</button></div>
        </div>
    `;
    hint.style.display = 'block';
}

function submitUpgradeTarget(i) {
    const others = window._upgradeOptions || [];
    const target = others[i];
    const card = window._pendingSkillCard;
    window._upgradeOptions = null;
    if (!target || !card) return;
    submitSkill(card, null, target.skill_type || target.id);
}

function submitSkill(card, targetId, upgradeTarget) {
    if (!socket) return;
    const data = {
        room_id: myRoomId,
        player_id: myPlayerId,
        skill_id: card.skill_type || card.id
    };
    if (targetId) data.target_id = targetId;
    if (upgradeTarget) data.upgrade_target = upgradeTarget;
    socket.emit('use_skill', data);
    window._pendingSkillIdx = null;
    window._pendingSkillCard = null;
    window._upgradeOptions = null;
    const hint = document.getElementById('actionHint');
    if (hint) hint.style.display = 'none';
}

function showActionPanel() {
    const ap = document.getElementById('actionPanel');
    const mp = document.getElementById('meetingPanel');
    const dp = document.getElementById('duelPanel');
    const aup = document.getElementById('auctionPanel');
    if (ap) ap.style.display = 'block';
    if (mp) mp.style.display = 'none';
    if (dp) dp.style.display = 'none';
    if (aup) aup.style.display = 'none';
    // 清除结盟通知卡片
    dismissAllianceCard();
    // 重置操作状态
    selectedAction = null;
    actionSubmitted = false;
    duelTargetId = null;
    window._duelInitiator = null;
    window._duelTarget = null;
    document.querySelectorAll('.act-btn[data-action]').forEach(b => b.classList.remove('active'));
    const hint = document.getElementById('actionHint');
    if (hint) hint.style.display = 'none';
    document.querySelectorAll('.p-card').forEach(c => {
        c.classList.remove('selected');
        c.onclick = null;
    });
    // 重置继续按钮
    const continueBtn = document.getElementById('continueBtn');
    if (continueBtn) {
        continueBtn.style.display = 'block';
        continueBtn.disabled = false;
        continueBtn.textContent = '继续行动';
    }
}

function showMeetingPanel(data) {
    const ap = document.getElementById('actionPanel');
    const mp = document.getElementById('meetingPanel');
    const dp = document.getElementById('duelPanel');
    const aup = document.getElementById('auctionPanel');
    if (ap) ap.style.display = 'none';
    if (dp) dp.style.display = 'none';
    if (aup) aup.style.display = 'none';
    if (mp) {
        mp.style.display = 'block';
        const msgBox = document.getElementById('meetingMessages');
        if (msgBox) {
            // 结构化显示：每人城池变化 + 行动 + 技能卡流出
            let html = '';
            const players = data.players || {};
            const cityChanges = data.city_changes || {};
            const actions = data.actions || {};
            const arr = Array.isArray(players) ? players : Object.values(players);
            const actionLabels = { 'attack': '攻城', 'defend': '守城', 'jungle': '打野', 'duel': '约战', 'repair': '修城', 'alliance': '结盟', 'dissolve_alliance': '解盟', 'skip': '跳过' };

            arr.forEach(p => {
                const change = cityChanges[p.id] || 0;
                let changeStr = '';
                if (change > 0) changeStr = '<span style="color:var(--green)">+' + change + '</span>';
                else if (change < 0) changeStr = '<span style="color:var(--red)">' + change + '</span>';
                else changeStr = '<span style="color:var(--text-dim)">+0</span>';

                const deadMark = !p.is_alive ? ' <span style="color:var(--red)">(阵亡)</span>' : '';
                const selfMark = p.id === myPlayerId ? ' <span class="badge badge-blue" style="font-size:10px">我</span>' : '';

                // 显示该玩家的行动
                const act = actions[p.id];
                let actionStr = '';
                if (act) {
                    if (act.type === 'jungle') {
                        actionStr = '<span style="color:var(--gold);font-size:12px">打野 → ' + (act.result === 'win' ? '成功' : '失败') + '</span>';
                    } else if (act.type === 'attack') {
                        const target = arr.find(ap2 => ap2.id === act.target);
                        actionStr = '<span style="color:var(--red);font-size:12px">攻城→' + (target ? esc(target.name) : '?') + '</span>';
                    } else if (act.type === 'defend') {
                        actionStr = '<span style="color:var(--primary);font-size:12px">守城</span>';
                    } else if (act.type === 'repair') {
                        actionStr = '<span style="color:var(--orange);font-size:12px">修城</span>';
                    } else if (act.type === 'duel') {
                        const target = arr.find(ap2 => ap2.id === act.target);
                        actionStr = '<span style="color:#a855f7;font-size:12px">约战 ' + (target ? esc(target.name) : '?') + ' (' + (act.bet || '?') + '城)</span>';
                    } else if (act.type === 'alliance') {
                        const partner = arr.find(ap2 => ap2.id === act.partner);
                        actionStr = '<span style="color:var(--green);font-size:12px">结盟 ' + (partner ? esc(partner.name) : '?') + '</span>';
                    } else if (act.type === 'dissolve_alliance') {
                        const partner = arr.find(ap2 => ap2.id === act.partner);
                        actionStr = '<span style="color:var(--orange);font-size:12px">解盟 ' + (partner ? esc(partner.name) : '?') + '</span>';
                    }
                }

                html += `<div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid var(--border)">
                    <span>${esc(p.name)}${selfMark}${deadMark} ${actionStr}</span>
                    <span>${p.cities}城 ${changeStr}</span>
                </div>`;
            });

            // 技能卡流出
            const cardsDrawn = data.skill_cards_drawn || (data.skill_cards ? data.skill_cards.length : 0);
            if (cardsDrawn > 0) {
                html += `<div style="text-align:center;padding:8px 0;color:var(--gold);font-size:13px">本轮技能卡流出 ${cardsDrawn} 张</div>`;
            }

            // 死亡/游戏结束消息
            const msgs = data.messages || [];
            msgs.forEach(m => {
                html += `<div style="text-align:center;padding:4px 0;color:var(--red);font-size:13px">${esc(m)}</div>`;
            });

            if (!html) html = '<div style="text-align:center;color:var(--text-dim)">无事发生</div>';
            msgBox.innerHTML = html;
        }
    }
    // 重置继续按钮 - 观战者/死亡玩家不显示
    const continueBtn = document.getElementById('continueBtn');
    if (continueBtn) {
        const myPlayer = (data.players || {})[myPlayerId];
        const isSpectator = (myPlayer && (myPlayer.is_spectator || !myPlayer.is_alive));
        if (isSpectator) {
            continueBtn.style.display = 'none';
        } else {
            continueBtn.style.display = 'block';
            continueBtn.disabled = false;
            continueBtn.textContent = '继续行动';
        }
    }
}

function renderRoundResult(data) {
    // 更新玩家状态
    let mySkills = [];
    let myData = null;
    const spectators = [];
    const allPlayers = Array.isArray(data.players) ? data.players : Object.values(data.players || {});
    window._lastPlayers = allPlayers;
    if (data.players) {
        const grid = document.getElementById('playerGrid');
        if (grid && data.players) {
            grid.innerHTML = '';
            allPlayers.forEach(p => {
                if (p.id === myPlayerId) {
                    myData = p;
                    myCities = p.cities;
                    const citiesEl = document.getElementById('statCities');
                    if (citiesEl) citiesEl.textContent = p.cities;
                    const cardsEl = document.getElementById('statCards');
                    if (cardsEl) cardsEl.textContent = p.skills_count || 0;
                    mySkills = p.skills || [];
                }
                if (p.is_spectator) {
                    spectators.push(p);
                    return;
                }
                const div = document.createElement('div');
                div.className = 'p-card' + (p.id === myPlayerId ? ' self' : '') + (!p.is_alive ? ' dead' : '');
                div.dataset.pid = p.id;

                // 上帝视角：显示玩家行动和技能
                let godViewHtml = '';
                if (amSpectator && p.id !== myPlayerId) {
                    if (p.action) {
            const actionNames = { 'attack': '攻城', 'defend': '守城', 'jungle': '打野', 'duel': '约战', 'repair': '修城', 'alliance': '结盟', 'dissolve_alliance': '解盟', 'skip': '跳过' };
                        godViewHtml += `<div style="font-size:11px;color:var(--orange);margin-top:4px">行动：${actionNames[p.action.type] || p.action.type || '?'}</div>`;
                    }
                    if (p.skills && p.skills.length > 0) {
                        godViewHtml += `<div style="font-size:11px;color:var(--gold);margin-top:2px">技能：${p.skills.map(s => esc(s.name)).join('、')}</div>`;
                    }
                }

                const aiBadge = p.is_ai ? ' <span class="badge" style="font-size:10px;background:rgba(139,92,246,0.15);color:#8b5cf6">AI</span>' : '';
                div.innerHTML = `
                    <div class="p-card-name">${esc(p.name)} ${p.id === myPlayerId ? '<span class="badge badge-blue">我</span>' : ''}${aiBadge}</div>
                    <div class="p-card-cities">${p.cities}<small>城</small></div>
                    ${godViewHtml}
                `;
                grid.appendChild(div);
            });
        }
    }

    // 更新观战席
    const specArea = document.getElementById('spectatorArea');
    const specList = document.getElementById('spectatorList');
    if (specArea && specList) {
        if (spectators.length > 0) {
            specArea.style.display = 'block';
            specList.innerHTML = spectators.map(p => {
                const tag = p.id === myPlayerId ? ' <span class="badge badge-blue" style="font-size:10px">我</span>' : '';
                return '<span style="margin-right:10px">' + esc(p.name) + tag + '</span>';
            }).join('');
            // 显示房间号
            const specRoomId = document.getElementById('specRoomId');
            if (specRoomId) specRoomId.textContent = myRoomId;
        } else {
            specArea.style.display = 'none';
        }
    }

    // 更新观战者标志
    const isSpectator = myData && (myData.is_spectator || !myData.is_alive);
    amSpectator = !!isSpectator;

    // 观战者隐藏操作面板，显示所有人技能卡
    if (amSpectator) {
        const ap = document.getElementById('actionPanel');
        if (ap) ap.style.display = 'none';
        updateSpectatorSkillCards(allPlayers);
    } else {
        updateSkillCards(mySkills);
        updateAllianceButton(myData, allPlayers);
    }

    // 刷新上帝视角
    renderGodView(allPlayers);

    // 将回合小结消息记入上帝视角历史
    (data.messages || []).forEach(m => {
        _godViewHistory.push({ round: data.round, type: 'event', text: m });
    });
    // 城池变化记入历史
    const cityChanges = data.city_changes || {};
    Object.keys(cityChanges).forEach(pid => {
        const change = cityChanges[pid];
        if (change !== 0) {
            const p = allPlayers.find(ap => ap.id === pid);
            if (p) {
                const sign = change > 0 ? '+' : '';
                _godViewHistory.push({ round: data.round, type: 'city', text: p.name + ' 城池变化 ' + sign + change + ' → ' + (p.cities) + '城' });
            }
        }
    });
    // 回合行动细节记入历史（系统随机数等）
    const actions = data.actions || {};
    Object.keys(actions).forEach(pid => {
        const a = actions[pid];
        const p = allPlayers.find(ap => ap.id === pid);
        if (!p) return;
        let text = '';
        if (a.type === 'jungle') {
            text = p.name + ' [打野] 结果：' + (a.result === 'skill_card' ? '获得技能卡' : '获得' + (a.gain || 10) + '城池');
        } else if (a.type === 'attack') {
            const target = allPlayers.find(ap => ap.id === a.target);
            text = p.name + ' [攻城] 目标：' + (target ? target.name : '?') + ' | 伤害：' + (a.damage || 0) + ' | 城池转移：' + (a.damage || 0) + '城';
        } else if (a.type === 'defend') {
            text = p.name + ' [守城] 等待反击 | 若被攻击则反弹伤害';
        } else if (a.type === 'repair') {
            text = p.name + ' [修城] 下轮受伤 x2 | 本轮不获得城池';
        } else if (a.type === 'duel') {
            const target = allPlayers.find(ap => ap.id === a.target);
            text = p.name + ' [约战] 目标：' + (target ? target.name : '?') + ' | 赌注：' + (a.bet || '?') + ' 城池 | 进入俄罗斯轮盘';
        } else if (a.type === 'alliance') {
            const partner = allPlayers.find(ap => ap.id === a.partner);
            text = p.name + ' [结盟] 对象：' + (partner ? partner.name : '?');
        } else if (a.type === 'dissolve_alliance') {
            const partner = allPlayers.find(ap => ap.id === a.partner);
            text = p.name + ' [解盟] 与 ' + (partner ? partner.name : '?') + ' 解除同盟';
        }
        if (text) {
            _godViewHistory.push({ round: data.round, type: 'system', text: text });
        }
    });
    // 技能卡流出记入历史
    (data.skill_cards || []).forEach(sc => {
        const p = allPlayers.find(ap => ap.id === sc.player_id);
        if (p) {
            _godViewHistory.push({ round: data.round, type: 'skill', text: p.name + ' [打野成功] 获得技能卡【' + (sc.card?.name || '?') + '】| 效果：' + (sc.card?.description || '?') });
        }
    });

    // 切换到会议面板（濒死抉择面板显示中时优先抉择，抉择结束后再恢复）
    const dcp = document.getElementById('deathChoicePanel');
    if (!dcp || dcp.style.display === 'none') {
        showMeetingPanel({
            players: data.players || {},
            city_changes: data.city_changes || {},
            skill_cards: data.skill_cards || [],
            skill_cards_drawn: (data.skill_cards || []).length,
            messages: data.messages || [],
            actions: data.actions || {}
        });
    }

    // 在聊天区域记录简要信息
    const box = document.getElementById('chatMessages');
    if (box) {
        const div = document.createElement('div');
        div.className = 'chat-msg';
        div.style.background = 'rgba(59,130,246,0.1)';
        div.style.borderRadius = '6px';
        div.style.padding = '8px';
        div.style.marginBottom = '8px';
        const cardsDrawn = (data.skill_cards || []).length;
        let chatText = '<strong>第' + data.round + '回合小结</strong>';
        // 显示行动摘要
        const chatActions = data.actions || {};
        const chatPlayers = Array.isArray(data.players) ? data.players : Object.values(data.players || {});
        const chatActionLabels = { 'attack': '攻城', 'defend': '守城', 'jungle': '打野', 'duel': '约战', 'repair': '修城', 'alliance': '结盟', 'dissolve_alliance': '解盟', 'skip': '跳过' };
        const actionLines = [];
        Object.keys(chatActions).forEach(pid => {
            const a = chatActions[pid];
            const p = chatPlayers.find(ap2 => ap2.id === pid);
            if (!p) return;
            let line = esc(p.name) + ' [' + (chatActionLabels[a.type] || a.type) + ']';
            if (a.type === 'attack' && a.target) {
                const t = chatPlayers.find(ap2 => ap2.id === a.target);
                if (t) line += ' → ' + esc(t.name);
            } else if (a.type === 'duel' && a.target) {
                const t = chatPlayers.find(ap2 => ap2.id === a.target);
                if (t) line += ' vs ' + esc(t.name);
            } else if (a.type === 'alliance' && a.partner) {
                const t = chatPlayers.find(ap2 => ap2.id === a.partner);
                if (t) line += ' + ' + esc(t.name);
            } else if (a.type === 'jungle') {
                line += ' → ' + (a.result === 'win' ? '成功' : '失败');
            }
            actionLines.push(line);
        });
        if (actionLines.length > 0) {
            chatText += '<br>' + actionLines.map(l => '<span class="chat-msg-text" style="color:var(--text-dim)">' + l + '</span>').join('<br>');
        }
        if (cardsDrawn > 0) chatText += '<br>技能卡流出 ' + cardsDrawn + ' 张';
        const msgs = (data.messages && data.messages.length > 0) ? data.messages : [];
        if (msgs.length > 0) chatText += '<br>' + msgs.map(m => '<span class="chat-msg-text">' + esc(m) + '</span>').join('<br>');
        div.innerHTML = chatText;
        box.appendChild(div);
        box.scrollTop = box.scrollHeight;
    }
}

// ===== 约战相关 =====

// ===== 拍卖会 =====
function showAuctionPanel(data) {
    const ap = document.getElementById('actionPanel');
    const mp = document.getElementById('meetingPanel');
    const aup = document.getElementById('auctionPanel');
    if (ap) ap.style.display = 'none';
    if (mp) mp.style.display = 'none';
    if (aup) aup.style.display = 'block';

    const phaseEl = document.getElementById('statPhase');
    if (phaseEl) phaseEl.textContent = '拍卖';

    const nameEl = document.getElementById('auctionSkillName');
    const descEl = document.getElementById('auctionSkillDesc');
    const bidEl = document.getElementById('auctionCurrentBid');
    const bidderEl = document.getElementById('auctionHighestBidder');
    const inp = document.getElementById('auctionBidInput');
    const bidArea = document.getElementById('auctionBidArea');

    if (nameEl) nameEl.textContent = data.skill_card?.name || '技能卡';
    if (descEl) descEl.textContent = data.skill_card?.description || '';
    if (bidEl) bidEl.textContent = data.starting_price;
    if (bidderEl) bidderEl.textContent = '';
    if (inp) {
        inp.min = data.starting_price;
        inp.value = data.starting_price;
        inp.max = myCities;
    }
    // 观战者不能出价，隐藏出价区
    if (bidArea) {
        // 清除上一轮拍卖的跳过状态
        const passMsg = document.getElementById('auctionPassMsg');
        if (passMsg) passMsg.remove();
        const bidBtn = document.getElementById('auctionBidBtn');
        const passBtn = document.getElementById('auctionPassBtn');
        if (inp) inp.style.display = '';
        if (bidBtn) bidBtn.style.display = '';
        if (passBtn) passBtn.style.display = '';

        if (amSpectator) {
            bidArea.style.display = 'none';
        } else {
            bidArea.style.display = 'flex';
        }
    }

    // 倒计时
    let remaining = data.time_limit || 30;
    const countdownEl = document.getElementById('auctionCountdown');
    if (countdownEl) countdownEl.textContent = remaining + 's';
    if (window._auctionTimer) clearInterval(window._auctionTimer);
    window._auctionTimer = setInterval(() => {
        remaining--;
        if (countdownEl) countdownEl.textContent = remaining + 's';
        if (remaining <= 0) {
            clearInterval(window._auctionTimer);
            window._auctionTimer = null;
        }
    }, 1000);
}

function submitAuctionBid() {
    const inp = document.getElementById('auctionBidInput');
    if (!inp) return;
    const bid = parseInt(inp.value);
    if (!bid || bid <= 0) {
        toast('请输入有效出价', 'error');
        return;
    }
    socket.emit('auction_bid', { room_id: myRoomId, player_id: myPlayerId, bid: bid });
}

function onAuctionPass() {
    socket.emit('auction_pass', { room_id: myRoomId, player_id: myPlayerId });
    // 禁用出价区，但不销毁内部 DOM
    const area = document.getElementById('auctionBidArea');
    if (area) {
        const passMsg = document.getElementById('auctionPassMsg') || document.createElement('span');
        passMsg.id = 'auctionPassMsg';
        passMsg.style.cssText = 'color:var(--text-dim);font-size:13px';
        passMsg.textContent = '已跳过，等待拍卖结束...';
        if (!document.getElementById('auctionPassMsg')) area.appendChild(passMsg);
        // 隐藏出价输入
        const inp = document.getElementById('auctionBidInput');
        const bidBtn = document.getElementById('auctionBidBtn');
        const passBtn = document.getElementById('auctionPassBtn');
        if (inp) inp.style.display = 'none';
        if (bidBtn) bidBtn.style.display = 'none';
        if (passBtn) passBtn.style.display = 'none';
    }
}

function hideAuctionPanel() {
    const aup = document.getElementById('auctionPanel');
    if (aup) aup.style.display = 'none';
}

// ===== 濒死抉择（不死图腾） =====
function showDeathChoicePanel(data) {
    const panel = document.getElementById('deathChoicePanel');
    const info = document.getElementById('deathChoiceInfo');
    const timerEl = document.getElementById('deathChoiceTimer');
    if (!panel) return;

    if (info) {
        info.innerHTML = `
            <div style="margin-bottom:6px">你的城池已降至 <strong style="color:var(--red)">${data.cities}</strong>，濒临死亡！</div>
            <div>是否使用<strong style="color:var(--gold)">不死图腾</strong>？</div>
            <div style="font-size:13px;margin-top:4px">使用后恢复大量城池；若仍不足则阵亡；放弃则直接阵亡进入上帝视角</div>
        `;
    }

    // 隐藏其他面板
    ['actionPanel', 'meetingPanel', 'duelPanel', 'auctionPanel'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.style.display = 'none';
    });
    panel.style.display = 'block';

    // 倒计时
    if (window._deathChoiceTimer) { clearInterval(window._deathChoiceTimer); window._deathChoiceTimer = null; }
    let left = data.timeout || 15;
    if (timerEl) timerEl.textContent = left + ' 秒后自动放弃';
    window._deathChoiceTimer = setInterval(() => {
        left--;
        if (left <= 0) {
            clearInterval(window._deathChoiceTimer);
            window._deathChoiceTimer = null;
        }
        if (timerEl) timerEl.textContent = left > 0 ? left + ' 秒后自动放弃' : '已超时，视为放弃';
    }, 1000);
}

function hideDeathChoicePanel() {
    const panel = document.getElementById('deathChoicePanel');
    if (panel) panel.style.display = 'none';
    if (window._deathChoiceTimer) { clearInterval(window._deathChoiceTimer); window._deathChoiceTimer = null; }
}

function submitDeathChoice(use) {
    if (window._deathChoiceTimer) { clearInterval(window._deathChoiceTimer); window._deathChoiceTimer = null; }
    hideDeathChoicePanel();
    socket.emit('death_choice', { room_id: myRoomId, player_id: myPlayerId, use: !!use });
}

function showDuelRequest(data) {
    // 被约战方收到约战请求，显示接受/拒绝
    const ap = document.getElementById('actionPanel');
    const mp = document.getElementById('meetingPanel');
    const dp = document.getElementById('duelPanel');
    const aup = document.getElementById('auctionPanel');
    if (ap) ap.style.display = 'none';
    if (mp) mp.style.display = 'none';
    if (aup) aup.style.display = 'none';
    if (dp) dp.style.display = 'block';

    const phaseEl = document.getElementById('statPhase');
    if (phaseEl) phaseEl.textContent = '约战';

    window._duelInitiator = data.initiator;
    window._duelTarget = data.target;

    const tribute = Math.floor(data.bet * 0.5);
    const isTarget = myPlayerId === data.target;

    const info = document.getElementById('duelInfo');
    if (info) {
        info.innerHTML = `
            <div style="text-align:center;font-size:15px;margin-bottom:8px">
                <strong style="color:var(--red)">${esc(data.initiator_name)}</strong>
                向
                <strong style="color:var(--orange)">${esc(data.target_name)}</strong>
                发起约战
            </div>
            <div style="text-align:center;font-size:14px;color:var(--gold)">
                赌注：${data.bet} 城池
            </div>
        `;
    }

    // 清空弹仓区
    const chambersEl = document.getElementById('duelChambers');
    if (chambersEl) chambersEl.innerHTML = '';
    const shotsInput = document.getElementById('duelShotsInput');
    if (shotsInput) shotsInput.value = 1;

    const turnInfo = document.getElementById('duelTurnInfo');
    const buttons = document.getElementById('duelButtons');
    const waitInfo = document.getElementById('duelWaitInfo');
    if (buttons) buttons.style.display = 'none';

    if (isTarget) {
        // 被约战方：显示接受/拒绝按钮
        if (turnInfo) turnInfo.innerHTML = '<span style="color:var(--orange)">你被约战了！</span>';
        if (waitInfo) {
            waitInfo.style.display = 'block';
            waitInfo.innerHTML = `
                <div style="margin-bottom:10px;text-align:center;font-size:13px;color:var(--text-dim)">
                    拒绝需贡奉 ${tribute} 城池给对方
                </div>
                <div style="display:flex;gap:8px;justify-content:center">
                    <button class="btn btn-danger" style="padding:8px 20px;font-size:14px" onclick="acceptDuel()">接受约战</button>
                    <button class="btn btn-outline" style="padding:8px 20px;font-size:14px;color:var(--red);border-color:var(--red)" onclick="rejectDuel()">拒绝（贡奉${tribute}城池）</button>
                </div>
            `;
        }
    } else {
        // 发起方或其他玩家：等待
        if (turnInfo) turnInfo.innerHTML = '';
        if (waitInfo) {
            waitInfo.style.display = 'block';
            waitInfo.innerHTML = isTarget ? '' : '<div>等待对方回应约战...</div>';
        }
    }
}

function acceptDuel() {
    if (!socket) return;
    socket.emit('duel_accept', { room_id: myRoomId, player_id: myPlayerId });
    toast('已接受约战', 'info');
}

function showDuelPanel(data) {
    const ap = document.getElementById('actionPanel');
    const mp = document.getElementById('meetingPanel');
    const dp = document.getElementById('duelPanel');
    const aup = document.getElementById('auctionPanel');
    if (ap) ap.style.display = 'none';
    if (mp) mp.style.display = 'none';
    if (aup) aup.style.display = 'none';
    if (dp) dp.style.display = 'block';

    // 更新阶段显示
    const phaseEl = document.getElementById('statPhase');
    if (phaseEl) phaseEl.textContent = '约战';

    // 保存约战参与者 ID
    window._duelInitiator = data.initiator;
    window._duelTarget = data.target;

    // 保存约战系统信息供上帝视角使用
    window._godDuelInfo = {
        chambers: data.chambers,
        bullet_pos: data.bullet_pos,
        fired: 0,
        current_turn_name: data.initiator_name
    };

    // 是否为约战参与者
    const isParticipant = (myPlayerId === data.initiator || myPlayerId === data.target);

    // 显示约战信息
    const info = document.getElementById('duelInfo');
    if (info) {
        info.innerHTML = `
            <div style="text-align:center;font-size:15px;margin-bottom:8px">
                <strong style="color:var(--red)">${esc(data.initiator_name)}</strong>
                向
                <strong style="color:var(--orange)">${esc(data.target_name)}</strong>
                发起约战
            </div>
            <div style="text-align:center;font-size:14px;color:var(--gold)">
                赌注：${data.bet} 城池
            </div>
        `;
    }

    // 绘制弹仓
    renderChambers(data.chambers, 0);

    // 重置输入框
    const shotsInput = document.getElementById('duelShotsInput');
    if (shotsInput) {
        shotsInput.value = 1;
        shotsInput.max = data.chambers;
        // 回车提交
        shotsInput.onkeypress = e => { if (e.key === 'Enter') shootDuelFromInput(); };
    }

    // 非参与者始终显示等待，参与者根据回合显示
    if (!isParticipant) {
        showDuelWait();
    } else if (myPlayerId === data.target) {
        // 被约战方：显示拒绝按钮和等待信息
        showDuelTargetWait(data);
    } else {
        updateDuelTurn(data.current_turn);
    }
}

function renderChambers(total, fired, hitPos) {
    const container = document.getElementById('duelChambers');
    if (!container) return;
    container.innerHTML = '';
    for (let i = 0; i < total; i++) {
        const dot = document.createElement('div');
        dot.className = 'chamber-dot';
        if (i < fired) {
            dot.classList.add(i === hitPos ? 'hit' : 'fired');
            dot.textContent = i === hitPos ? 'X' : '-';
        } else if (i === fired) {
            dot.classList.add('current');
            dot.textContent = '?';
        } else {
            dot.textContent = (i + 1);
        }
        container.appendChild(dot);
    }
}

function updateDuelTurn(currentTurn) {
    const turnInfo = document.getElementById('duelTurnInfo');
    const buttons = document.getElementById('duelButtons');
    const waitInfo = document.getElementById('duelWaitInfo');
    if (!turnInfo) return;

    const isParticipant = (myPlayerId === window._duelInitiator || myPlayerId === window._duelTarget);
    const isMyTurn = currentTurn === myPlayerId;

    if (isMyTurn) {
        turnInfo.innerHTML = '<span style="color:var(--orange)">轮到你了！</span>';
        if (buttons) buttons.style.display = 'flex';
        if (waitInfo) waitInfo.style.display = 'none';
    } else if (isParticipant) {
        turnInfo.innerHTML = '等待对手开枪...';
        if (buttons) buttons.style.display = 'none';
        if (waitInfo) waitInfo.style.display = 'none';
    } else {
        // 非参与者始终等待
        showDuelWait();
    }
}

function showDuelWait() {
    const turnInfo = document.getElementById('duelTurnInfo');
    const buttons = document.getElementById('duelButtons');
    const waitInfo = document.getElementById('duelWaitInfo');
    if (turnInfo) turnInfo.innerHTML = '';
    if (buttons) buttons.style.display = 'none';
    if (waitInfo) waitInfo.style.display = 'block';
}

// 被约战方在轮盘赌中等待
function showDuelTargetWait(data) {
    const turnInfo = document.getElementById('duelTurnInfo');
    const buttons = document.getElementById('duelButtons');
    const waitInfo = document.getElementById('duelWaitInfo');
    if (turnInfo) turnInfo.innerHTML = '';
    if (buttons) buttons.style.display = 'none';
    if (waitInfo) {
        waitInfo.style.display = 'block';
        waitInfo.innerHTML = '<div style="margin-bottom:10px">约战进行中，请等待...</div>';
    }
}

function rejectDuel() {
    if (!socket) return;
    socket.emit('duel_reject', { room_id: myRoomId, player_id: myPlayerId });
    toast('已拒绝约战', 'info');
    // 隐藏约战面板
    const dp = document.getElementById('duelPanel');
    if (dp) dp.style.display = 'none';
}

function shootDuelFromInput() {
    const inp = document.getElementById('duelShotsInput');
    if (!inp) return;
    const shots = parseInt(inp.value);
    if (!shots || shots < 1) {
        toast('请输入有效的枪数', 'error');
        return;
    }
    shootDuel(shots);
}

function shootDuel(shots) {
    if (!socket) return;
    socket.emit('duel_shot', {
        room_id: myRoomId,
        player_id: myPlayerId,
        shots: shots
    });
    // 禁用按钮等待结果
    const btns = document.getElementById('duelButtons');
    if (btns) btns.style.display = 'none';
    const turnInfo = document.getElementById('duelTurnInfo');
    if (turnInfo) turnInfo.innerHTML = '开枪中...';
}

function onDuelShotResult(data) {
    // 更新弹仓显示
    renderChambers(data.total, data.fired, data.hit ? data.fired - 1 : -1);

    // 更新上帝视角约战信息
    if (window._godDuelInfo) {
        window._godDuelInfo.fired = data.fired;
    }

    // 记录到上帝视角日志
    const round = parseInt(document.getElementById('statRound')?.textContent || '1');
    if (data.hit) {
        _godViewHistory.push({ round: round, type: 'duel', text: '[约战] ' + esc(data.player_name) + ' 第 ' + data.fired + ' 发开枪 → 击中！实弹确认在第 ' + data.fired + ' 发' });
    } else {
        _godViewHistory.push({ round: round, type: 'duel', text: '[约战] ' + esc(data.player_name) + ' 开枪 ' + data.shots + ' 发（第 ' + (data.fired - data.shots + 1) + '-' + data.fired + ' 发）→ 空弹 | 剩余 ' + (data.total - data.fired) + ' 发' });
    }

    if (data.hit) {
        const turnInfo = document.getElementById('duelTurnInfo');
        if (turnInfo) {
            turnInfo.innerHTML = '<span style="color:var(--red);font-size:16px">' +
                esc(data.player_name) + ' 被击中！</span>';
        }
        const buttons = document.getElementById('duelButtons');
        if (buttons) buttons.style.display = 'none';
    }

    // 刷新上帝视角
    if (amSpectator) {
        renderGodView(window._lastPlayers || []);
    }
}

function onDuelNextTurn(data) {
    // 更新弹仓
    renderChambers(data.total || 6, data.fired, -1);

    // 更新回合
    updateDuelTurn(data.current_turn);

    // 更新上帝视角约战信息
    if (window._godDuelInfo) {
        window._godDuelInfo.fired = data.fired;
        window._godDuelInfo.current_turn_name = data.current_turn_name || '';
    }

    // 记录换手日志
    const round = parseInt(document.getElementById('statRound')?.textContent || '1');
    _godViewHistory.push({ round: round, type: 'duel', text: '[约战] 换手 → 轮到 ' + esc(data.current_turn_name || '?') + ' | 已开 ' + data.fired + '/' + (data.total || 6) + ' 发 | 实弹在第 ' + ((window._godDuelInfo?.bullet_pos || 0) + 1) + ' 发' });

    // 更新输入框的 max
    const inp = document.getElementById('duelShotsInput');
    if (inp && data.remaining) {
        inp.max = data.remaining;
        if (parseInt(inp.value) > data.remaining) inp.value = data.remaining;
    }

    // 刷新上帝视角
    if (amSpectator) {
        renderGodView(window._lastPlayers || []);
        renderGodView(window._lastPlayers || []);
    }
}

function onDuelEnded(data) {
    const dp = document.getElementById('duelPanel');
    if (dp) dp.style.display = 'none';
    const waitInfo = document.getElementById('duelWaitInfo');
    if (waitInfo) waitInfo.style.display = 'none';

    // 清理约战状态
    window._duelInitiator = null;
    window._duelTarget = null;
    window._godDuelInfo = null;

    // 更新玩家状态
    let mySkills = [];
    if (data.players) {
        window._lastPlayers = Array.isArray(data.players) ? data.players : Object.values(data.players);
        const grid = document.getElementById('playerGrid');
        if (grid) {
            grid.innerHTML = '';
            const arr = Array.isArray(data.players) ? data.players : Object.values(data.players);
            arr.forEach(p => {
                if (p.id === myPlayerId) {
                    myCities = p.cities;
                    const citiesEl = document.getElementById('statCities');
                    if (citiesEl) citiesEl.textContent = p.cities;
                    const cardsEl = document.getElementById('statCards');
                    if (cardsEl) cardsEl.textContent = p.skills_count || 0;
                    mySkills = p.skills || [];
                }
                const div = document.createElement('div');
                div.className = 'p-card' + (p.id === myPlayerId ? ' self' : '') + (!p.is_alive ? ' dead' : '');
                div.dataset.pid = p.id;
                const aiBadge = p.is_ai ? ' <span class="badge" style="font-size:10px;background:rgba(139,92,246,0.15);color:#8b5cf6">AI</span>' : '';
                div.innerHTML = `
                    <div class="p-card-name">${esc(p.name)} ${p.id === myPlayerId ? '<span class="badge badge-blue">我</span>' : ''}${aiBadge}</div>
                    <div class="p-card-cities">${p.cities}<small>城</small></div>
                `;
                grid.appendChild(div);
            });
        }
    }

    // 更新技能卡
    updateSkillCards(mySkills);

    // 在聊天区域通知约战结果
    const box = document.getElementById('chatMessages');
    if (box) {
        const div = document.createElement('div');
        div.className = 'chat-msg';
        div.style.background = 'rgba(239,68,68,0.1)';
        div.style.borderRadius = '6px';
        div.style.padding = '8px';
        div.style.marginBottom = '8px';
        div.innerHTML = '<strong style="color:var(--red)">约战结束</strong><br>' +
            '<span class="chat-msg-text">' + esc(data.loser_name) + ' 落败，' +
            esc(data.winner_name) + ' 赢得 ' + data.bet + ' 城池</span>';
        box.appendChild(div);
        box.scrollTop = box.scrollHeight;
    }

    toast(data.winner_name + ' 赢得约战！', 'info');

    // 记录到上帝视角历史
    const duelRound = parseInt(document.getElementById('statRound')?.textContent || '1');
     _godViewHistory.push({ round: duelRound, type: 'duel', text: '[约战结束] ' + data.loser_name + ' 被击中落败 | ' + data.winner_name + ' 赢得 ' + data.bet + ' 城池' });

    // 刷新上帝视角
    if (amSpectator) {
        renderGodView(window._lastPlayers || []);
    }

    // 约战结束后由后端发送 round_result 触发小结显示，不在这里调用 showMeetingPanel
}

function _phaseLabel(phase) {
    const map = {
        'waiting': '等待', 'action': '行动', 'meeting': '会议',
        'auction': '拍卖', 'duel': '约战', 'finished': '结束'
    };
    return map[phase] || phase || '行动';
}

// ===== 工具 =====
function esc(s) {
    const d = document.createElement('div');
    d.textContent = s || '';
    return d.innerHTML;
}

// ===== AI API 错误弹窗 =====
function showAiApiError(data) {
    // 防止频繁弹窗，3秒内只弹一次
    if (showAiApiError._last && Date.now() - showAiApiError._last < 3000) return;
    showAiApiError._last = Date.now();

    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(1,0,0,0.5);z-index:10000;display:flex;align-items:center;justify-content:center';
    const box = document.createElement('div');
    box.style.cssText = 'background:var(--card-bg,#fff);color:var(--text,#222);border-radius:12px;padding:20px;max-width:480px;width:90%;max-height:80vh;overflow-y:auto;box-shadow:0 8px 32px rgba(0,0,0,0.3)';
    box.innerHTML =
        '<div style="font-weight:600;font-size:15px;margin-bottom:8px;color:#e74c3c">AI API 错误</div>' +
        '<div style="font-size:13px;margin-bottom:6px;opacity:0.7">' + esc(data.ai_name || '') + '</div>' +
        '<div style="font-size:13px;margin-bottom:12px;padding:8px;background:rgba(231,76,60,0.1);border-radius:6px;word-break:break-all">' + esc(data.error || '未知错误') + '</div>' +
        (data.raw_content ? '<div style="font-size:12px;margin-bottom:10px"><div style="opacity:0.6;margin-bottom:4px">LLM返回内容：</div><pre style="white-space:pre-wrap;word-break:break-all;padding:8px;background:rgba(0,0,0,0.06);border-radius:6px;margin:0;font-size:11px">' + esc(data.raw_content) + '</pre></div>' : '') +
        (data.raw_response ? '<div style="font-size:12px;margin-bottom:12px"><div style="opacity:0.6;margin-bottom:4px">API完整响应：</div><pre style="white-space:pre-wrap;word-break:break-all;padding:8px;background:rgba(0,0,0,0.06);border-radius:6px;margin:0;font-size:11px">' + esc(data.raw_response) + '</pre></div>' : '') +
        '<button style="width:100%;padding:8px;border:none;border-radius:8px;background:var(--accent,#007AFF);color:#fff;font-size:14px;cursor:pointer" onclick="this.closest(\'div[style*=fixed]\').remove()">知道了</button>';
    overlay.appendChild(box);
    overlay.addEventListener('click', e => { if (e.target === overlay) overlay.remove(); });
    document.body.appendChild(overlay);
}
