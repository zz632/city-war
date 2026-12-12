#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
地图模式 · 港口地理标记生成脚本（一次性工具，产物提交进仓库）

给 game/mapmode/regions.json 的每块地补两个标记：
  sea: 1 = 临水（边界外侧贴着海/湖，可建港口出海）
  riv: 1 = 沿河（河流穿过地块，可建河港）

实现：
  1. 解析 static/map/map_world.bin（地块精版多边形，78°N 顶墨卡托原始坐标）
  2. 解析 static/map/map_water.bin（布局同 game.html loadData：湖泊段→粗湖泊段→河流段）
  3. 全部陆地环 XOR 光栅化成 2px/格 位图（XOR 天然支持孔洞环）；
     地块边界顶点向 8 个方向偏移采样，任一落点不在陆地位图 = 紧邻水域 → sea
  4. 河流折线画成细线位图，与「地块 id 位图(I 模式)」求交 → riv

用法：python3 tools/gen_port_geo.py
"""
import gzip
import json
import os
import struct
import time
from array import array

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_PARTS = [os.path.join(ROOT, 'static', 'map', 'map_world.bin.part%d' % i) for i in range(8)]
SRC_WATER = os.path.join(ROOT, 'static', 'map', 'map_water.bin')
OUT = os.path.join(ROOT, 'game', 'mapmode', 'regions.json')

SC = 2          # 光栅化比例：2 原始像素 = 1 格
OFFS = (3, 6)   # 边界顶点向外探针距离（原始像素）
DIRS8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1))


def parse_bin(raw):
    """按 game.html 相同布局解析：头 12B + JSON 元数据 + 4 对齐 + 各数组"""
    jl = struct.unpack_from('<I', raw, 8)[0]
    meta = json.loads(raw[12:12 + jl].decode('utf-8'))
    off = 12 + jl
    while off % 4:
        off += 1
    return meta, off


def gunzip_if(raw):
    if raw[:2] == b'\x1f\x8b':
        return gzip.decompress(raw)
    return raw


def rd(raw, off, typ, n):
    a = array(typ)
    nb = n * a.itemsize
    a.frombytes(raw[off:off + nb])
    return a, off + nb


def main():
    t0 = time.time()
    # ---- 地块几何（布局同 game.html loadData：BOX→FR→ROFF→C） ----
    raw = gunzip_if(b''.join(open(p, 'rb').read() for p in SRC_PARTS if os.path.exists(p)))
    meta, off = parse_bin(raw)
    nf = meta['nf']
    box, off = rd(raw, off, 'f', nf * 4)
    fr, off = rd(raw, off, 'i', nf + 1)
    roff, off = rd(raw, off, 'i', meta['nring'] + 1)
    coords, off = rd(raw, off, 'f', meta['npts'] * 2)
    coords = np.frombuffer(coords, dtype=np.float32)  # 转 numpy 便于切片/统计
    print('地块解析完成: nf=%d npts=%d (%.1fs)' % (nf, meta['npts'], time.time() - t0))

    # ---- 陆地位图（XOR 叠加所有环：孔洞环自动扣除） ----
    maxy = 0.0
    rings = []       # [(x0,y0,x1,y1, [(bx,by)...])]
    feat_pts = []    # feature_i 的边界采样顶点
    for i in range(nf):
        pts = []
        for r in range(fr[i], fr[i + 1]):
            s = roff[r] * 2
            t = roff[r + 1] * 2
            xs = coords[s:t:2]
            ys = coords[s + 1:t:2]
            rings.append((xs.min(), ys.min(), xs.max(), ys.max(),
                          list(zip(xs[::4].tolist(), ys[::4].tolist()))))
            pts.extend(zip(coords[s:t:8].tolist(), coords[s + 1:t:8].tolist()))
        feat_pts.append(pts)
    maxy = max(r[3] for r in rings)
    miny = min(r[1] for r in rings)
    Y0 = miny  # 位图 y 原点偏移（数据里有负 y，如格陵兰北端 -417）
    gw, gh = int(4096 / SC) + 1, int((maxy - miny) / SC) + 2
    land = np.zeros((gh, gw), dtype=np.uint8)
    for x0, y0, x1, y1, poly in rings:
        bw = int((x1 - x0) / SC) + 3
        bh = int((y1 - y0) / SC) + 3
        if bw < 2 or bh < 2:
            continue
        poly = [((x - x0) / SC, (y - y0) / SC) for x, y in poly]
        if len(poly) < 3:
            continue  # 亚像素小环，光栅化无意义（其顶点探针仍会判临水）
        tile = Image.new('L', (bw, bh), 0)
        ImageDraw.Draw(tile).polygon(poly, fill=1)
        tn = np.frombuffer(tile.tobytes(), dtype=np.uint8).reshape(bh, bw)
        gx0, gy0 = int(x0 / SC), int((y0 - Y0) / SC)
        w = min(bw, gw - gx0)
        h = min(bh, gh - gy0)
        if w > 0 and h > 0 and gy0 >= 0 and gx0 >= 0:
            land[gy0:gy0 + h, gx0:gx0 + w] ^= tn[:h, :w]
    # 形态学闭运算（膨胀→腐蚀）：抽样多边形的角切割在国家边界处留下缝隙，
    # 不补上会让内陆顶点探针误判落水（内蒙古/西伯利亚全变"临水"）
    _img = Image.fromarray(land, mode='L')
    _img = _img.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))
    land = np.array(_img)
    print('陆地位图完成 %dx%d 闭运算后陆地格 %d (%.1fs)' % (gw, gh, int(land.sum()), time.time() - t0))

    # ---- 水体数据（湖泊段 + 粗湖泊段都要跳过，河流段在最后） ----
    wraw = gunzip_if(open(SRC_WATER, 'rb').read())
    wm, woff = parse_bin(wraw)
    _, woff = rd(wraw, woff, 'f', wm['nl'] * 4)
    _, woff = rd(wraw, woff, 'i', wm['nl'] + 1)
    _, woff = rd(wraw, woff, 'i', wm['nring'] + 1)
    _, woff = rd(wraw, woff, 'f', wm['lpts'] * 2)
    nl2 = wm.get('nl2', 0)
    _, woff = rd(wraw, woff, 'f', nl2 * 4)
    _, woff = rd(wraw, woff, 'i', nl2 + 1)
    _, woff = rd(wraw, woff, 'i', wm['nring2'] + 1)
    _, woff = rd(wraw, woff, 'f', wm['lpts2'] * 2)
    nriv = wm['nriv']
    _, woff = rd(wraw, woff, 'f', nriv * 4)
    rf, woff = rd(wraw, woff, 'i', nriv + 1)
    rc, woff = rd(wraw, woff, 'f', wm['rivpts'] * 2)

    img_riv = Image.new('L', (gw, gh), 0)
    d_riv = ImageDraw.Draw(img_riv)
    for w in range(nriv):
        s = rf[w] * 2
        t = rf[w + 1] * 2
        d_riv.line([(rc[a] / SC, (rc[a + 1] - Y0) / SC) for a in range(s, t, 2)], fill=255, width=1)
    img_rid = Image.new('I', (gw, gh), 0)
    d_rid = ImageDraw.Draw(img_rid)
    for i in range(nf):
        for r in range(fr[i], fr[i + 1]):
            s = roff[r] * 2
            t = roff[r + 1] * 2
            pts = [(coords[a] / SC, (coords[a + 1] - Y0) / SC) for a in range(s, t, 2)]
            if len(pts) < 3:
                continue
            d_rid.polygon(pts, fill=i + 1)
    riv = np.frombuffer(img_riv.tobytes(), dtype=np.uint8).reshape(gh, gw)
    rid = np.frombuffer(img_rid.tobytes(), dtype=np.uint32).reshape(gh, gw)
    print('河流/地块位图完成: nriv=%d rivpts=%d (%.1fs)' % (nriv, wm['rivpts'], time.time() - t0))

    # ---- 临水判定：边界顶点 8 方向探针，任一落点不在陆地位图 → 临水 ----
    def in_land(px, py):
        gx, gy = int(px / SC), int((py - Y0) / SC)
        if gx < 0 or gy < 0 or gx >= gw or gy >= gh:
            return True  # 位图外当陆地（数据范围外的极端区不参与判定）
        return land[gy, gx] == 1

    sea_set = set()
    for i in range(nf):
        for (x, y) in feat_pts[i]:
            hit = False
            for d in OFFS:
                for ox, oy in DIRS8:
                    if not in_land(x + ox * d, y + oy * d):
                        hit = True
                        break
                if hit:
                    break
            if hit:
                sea_set.add(i)
                break
    print('临水判定完成: %d/%d 块临水 (%.1fs)' % (len(sea_set), nf, time.time() - t0))

    # ---- 沿河判定：河流格 ∩ 地块 id ----
    river_ids = np.unique(rid[riv > 0])
    river_ids = set(int(v) - 1 for v in river_ids if v > 0)
    print('沿河判定完成: %d 块沿河 (%.1fs)' % (len(river_ids), time.time() - t0))

    # ---- 合并进 regions.json ----
    with open(OUT, 'r', encoding='utf-8') as f:
        out = json.load(f)
    n_riv = 0
    for i_str, v in out.items():
        i = int(i_str)
        if i in river_ids:
            v['riv'] = 1
            n_riv += 1
        else:
            v.pop('riv', None)
        if i in sea_set:
            v['sea'] = 1
        else:
            v.pop('sea', None)
    n_sea = sum(1 for v in out.values() if v.get('sea'))

    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print('完成 (%.1fs): 临水 %d 块, 沿河 %d 块, 共 %d 块地' % (
        time.time() - t0, n_sea, n_riv, len(out)))

    # 抽查：已知地理（沿海应为 sea=1，内陆应两者皆无，大河沿岸应 riv=1）
    checks = ('山东·1', '山东·2', '山东·3', '蒙古·1', '蒙古·2', '埃及·1', '埃及·2',
              '哈萨克斯坦·1', '尼日尔·1', '乍得·1', '北京·1', '美国·1', '巴西·1')
    byn = {v['n']: (k, v) for k, v in out.items()}
    for name in checks:
        if name in byn:
            k, v = byn[name]
            print('  %-10s sea=%-2s riv=%-2s' % (name, v.get('sea', '-'), v.get('riv', '-')))


if __name__ == '__main__':
    main()
