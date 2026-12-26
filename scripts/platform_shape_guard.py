#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小红书 / B站二号「平台形态」守卫单一源（2026-12-26 用户要求固化失败原因）。

两次同一个坑的教训，全部变成可执行判据，而不是靠临场排查：

小红书（4 次事故）：
  1. 正文被误套「>=2000 厚稿」规则扩写到 2609 字，超过编辑器 1000 字上限，
     点发布无任何成功信号 ⇒ 短笔记形态，正文上限 1000 字，禁 LLM 厚稿扩写。
  2. 通用截图脚本 capture_official_shot.py --tall 覆盖了 card-1.png，
     5 张卡片里混入一张 1080x1440 深色官网图，与 2160x2880 浅米色模板不一致
     ⇒ 同 case 卡片尺寸必须一致，且图片必须来自专用生成器。
  3. ext-ep-019-vvvvvv 的 xhs-1.png 是 7 KB / 40 色纯深蓝底图（从纯色占位
     封面裁出），线上读者看到「只有背景色」⇒ 纯色/近纯色图片禁止发布。
  4. 残留 /publish/publish?target=draft 编辑页的自动保存定时器会复活同标题草稿
     ⇒ 收尸范围必须覆盖全部编辑页，不是只认 source=official。
  5. 已发布笔记不支持原地换图（编辑接口静默忽略图片变更），修图只能删旧重发。

B站二号（2 次事故）：
  1. publish_slot 选中 ext-ep-021-veloren，但游戏仓 content/ 与 topics.json
     没有这一期，bridge 直接报「没有这个选题」⇒ 游戏仓就绪入选/发前双预检，
     缺产物就不进候选池，绝不临场发现。
  2. 标题 31 字被游戏仓 content.py 的 30 字上限拒绝 ⇒ 案例库侧标题单一源
     先过 30 字闸，单一源与游戏仓 meta/topics/h1 同步。
  3. send-draft 后 aid 会重分配，必须用匿名空间 API 回读真 aid 回填台账，
     不许拿草稿 aid 记账。
"""
import json
import os
import sys

from _bootstrap import SCRIPTS  # noqa: E402  统一入口样板（引导 sys.path）

# 小红书短笔记形态（编辑器硬上限 1000 字；标题 <=20 字）
XHS_BODY_MIN = 200
XHS_BODY_MAX = 1000
XHS_TITLE_MAX = 20

# 游戏厅通用最严标题上限（游戏仓 publish/content.py: TITLE_LIMIT = 30）
GAME_TITLE_MAX = 30

# 纯色/近纯色配图判据：
#   实测 40x40 网格：纯深蓝底 7 KB / 40 色 / 亮度标准差 11.6；
#   专门浅米色文字卡 102 KB / 12 色 / 标准差 18.3；VVVVVV 真图 2.07 MB / 1417 色。
#   先按字节数拦掉高压缩纯色图，再用「少色 + 低对比」兜住放大后的纯色渐变图，
#   不会误杀浅底深字的专门卡片。
MIN_IMAGE_BYTES = 20000
MIN_COLORS_40 = 60
MAX_FLAT_STD = 15.0

# 其他平台的厚稿下限（红线 #34）
THIN_MIN = 2000

DEFAULT_GAMES_ROOT = r"D:/open-source-games"


def thickness_bounds(platform):
    """(下限, 上限)。小红书是短笔记特例，其余平台仍是 2000+ 厚稿。"""
    if platform == "xhs":
        return XHS_BODY_MIN, XHS_BODY_MAX
    return THIN_MIN, None


def guard_xhs_body(body, title=""):
    """小红书正文/标题形态闸：命中返回 block 字典，否则 None。"""
    n = len((body or "").strip())
    if n > XHS_BODY_MAX:
        return {
            "level": "block",
            "rule": "小红书正文超 1000 字上限",
            "detail": ("正文 %d 字 > %d 字（编辑器硬上限，点发布会静默无成功信号）；"
                       "小红书是短笔记形态，禁止套用 2000+ 厚稿规则或 "
                       "gen_thick.expand_with_llm，按 1000 字内裁剪后重发"
                       % (n, XHS_BODY_MAX)),
        }
    if n < XHS_BODY_MIN:
        return {
            "level": "block",
            "rule": "小红书正文过薄",
            "detail": "正文 %d 字 < %d 字下限，补内容（不要灌水）" % (n, XHS_BODY_MIN),
        }
    t = (title or "").strip()
    if t and len(t) > XHS_TITLE_MAX:
        return {
            "level": "block",
            "rule": "小红书标题超 20 字上限",
            "detail": "标题「%s」%d 字 > %d 字" % (t[:24], len(t), XHS_TITLE_MAX),
        }
    return None


_STATS_CACHE = {}


def _png_stats(path):
    """40x40 网格采样：返回 (颜色数, 亮度标准差, 宽, 高)。

    零依赖流式解码：只保留 prev 一行 + 采样 40 行，不把整张 2160x2880 图
    存成 rows 列表；同 (path, mtime, size) 进程内缓存，避免发布闸重复解码。
    """
    import struct
    import zlib
    sig = (path, os.path.getmtime(path), os.path.getsize(path))
    if sig in _STATS_CACHE:
        return _STATS_CACHE[sig]
    d = open(path, "rb").read()
    if d[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG：%s" % path)
    pos = 8
    idat = bytearray()
    w = h = bd = ct = None
    while pos < len(d):
        ln = struct.unpack(">I", d[pos:pos + 4])[0]
        tag = d[pos + 4:pos + 8]
        data = d[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            w, h, bd, ct, _cm, _fm, _im = struct.unpack(">IIBBBBB", data)
        elif tag == b"IDAT":
            idat += data
        elif tag == b"IEND":
            break
    if bd != 8 or ct not in (2, 6):
        raise ValueError("仅支持 8bit RGB/RGBA PNG：%s" % path)
    ch = 3 if ct == 2 else 4
    raw = zlib.decompress(bytes(idat))
    stride = w * ch
    p = 0
    prev = bytearray(stride)
    sample_ys = {min(h - 1, round(i * (h - 1) / 39)) for i in range(40)}
    step_x = max(1, w // 40)
    colors = set()
    lums = []
    for y in range(h):
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ft == 1:
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 255
        elif ft == 2:
            line = bytearray((a + b) & 255 for a, b in zip(line, prev))
        elif ft == 3:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:
            _pl, _ch = prev, ch
            for i in range(stride):
                a = line[i - _ch] if i >= _ch else 0
                b = _pl[i]
                c = _pl[i - _ch] if i >= _ch else 0
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        elif ft != 0:
            raise ValueError("未知 PNG 行滤镜 %d：%s" % (ft, path))
        if y in sample_ys:
            for x in range(0, w, step_x):
                px = tuple(line[x * ch:x * ch + 3])
                colors.add(px)
                lums.append((px[0] + px[1] + px[2]) / 3.0)
        prev = line
    mean = sum(lums) / len(lums)
    std = (sum((v - mean) ** 2 for v in lums) / len(lums)) ** 0.5
    out = (len(colors), std, w, h)
    if len(_STATS_CACHE) < 256:
        _STATS_CACHE[sig] = out
    return out


def image_is_flat(path):
    """纯色/近纯色占位图判据（不放宽为通用几何熵判据，避免误杀浅底文字卡）。"""
    try:
        if not os.path.isfile(path):
            return True
        size = os.path.getsize(path)
        if size < MIN_IMAGE_BYTES:
            return True
        colors, std, _w, _h = _png_stats(path)
        # 大字量浅底卡采样可能只有 7~15 色、std 11.5，但文件 >=100 KB
        # （文字笔画撑起信息量）；「只有背景色」的纯色/渐变图体积上不去，
        # 所以低对比兜底只在 <40 KB 时生效，避免误杀专门文字卡。
        return size < 40000 and colors < MIN_COLORS_40 and std < MAX_FLAT_STD
    except Exception:                                  # noqa: BLE001
        return True


def guard_xhs_images(out_dir, images):
    """小红书配图闸：非纯色 + 同 case 尺寸一致（防通用截图脚本混入）。"""
    files = []
    for name in images or []:
        p = name if os.path.isabs(str(name)) else os.path.join(out_dir, str(name))
        if not os.path.isfile(p):
            return {"level": "block", "rule": "小红书配图缺失",
                    "detail": "找不到图片 %s ⇒ 用专门生成器重生成，别发裸图" % p}
        if image_is_flat(p):
            return {
                "level": "block",
                "rule": "小红书纯色占位图",
                "detail": ("%s 疑似纯色/近纯色底图（<%d bytes 或少色低对比），"
                           "读者只会看到背景色 ⇒ 用 xhs_publish.render_case_pngs "
                           "或 make_xhs_game_card.py 从案例专属真封面重生成，"
                           "并确认源封面本身不是占位图" % (os.path.basename(p), MIN_IMAGE_BYTES)),
            }
        try:
            _c, _std, w, h = _png_stats(p)
        except Exception as e:                          # noqa: BLE001
            return {"level": "block", "rule": "小红书配图无法解码",
                    "detail": "%s：%s" % (os.path.basename(p), str(e)[:80])}
        files.append((os.path.basename(p), w, h))

    sizes = {(w, h) for _, w, h in files}
    if len(sizes) > 1:
        return {
            "level": "block",
            "rule": "小红书卡片尺寸混杂",
            "detail": ("同篇卡片尺寸不一致：%s ⇒ 多半被通用截图脚本（如 "
                       "capture_official_shot.py --tall）覆盖了其中一张，"
                       "整组用专门生成器重生成" % files),
        }
    return None


def guard_xhs_pack(note, out_dir):
    """`xhs_publish.cmd_publish` 与 `publish_one` 共用的单包入口。"""
    bad = guard_xhs_body(note.get("body") or "", note.get("title") or "")
    if bad:
        return bad
    return guard_xhs_images(out_dir, note.get("images") or [])


def is_xhs_editor_url(url):
    """是否小红书「会挂自动保存定时器」的编辑页（草稿箱列表/成功页不算）。"""
    u = str(url or "")
    if "creator.xiaohongshu.com" not in u:
        return False
    return ("/publish/publish" in u or "/publish/update" in u
            or "source=official" in u)


def guard_b2_game_ready(case, games_root=None):
    """B站二号游戏稿就绪闸：游戏仓选题 + 免费变体 + 标题单一源（<=30 字）。

    命中返回 block 字典，就绪返回 None。`publish_slot.pack_of` 与
    `publish_one._gate_preflight` 共用这一个判据。
    """
    cid = str(case or "")
    if not cid.startswith("ext-ep-"):
        return None                                   # AI case 不走游戏仓 bridge
    slug = cid[len("ext-"):]
    root = games_root or os.environ.get("GAMES_ROOT", DEFAULT_GAMES_ROOT)
    base = os.path.join(root, "content", slug)

    from ext_ep_title import title_for
    title = title_for(cid, "")
    if not title:
        return {"level": "block", "rule": "游戏标题单一源缺失",
                "detail": ("data/toutiao_titles.json 无 %s ⇒ 先在案例库定题过总闸，"
                           "再同步游戏仓，禁止从游戏仓 h1 反推" % cid)}
    if len(title) > GAME_TITLE_MAX:
        return {"level": "block", "rule": "游戏标题超 30 字",
                "detail": ("标题「%s」%d 字 > 游戏仓 TITLE_LIMIT %d；"
                           "收紧 data/toutiao_titles.json 并同步游戏仓 "
                           "meta/topics/h1" % (title, len(title), GAME_TITLE_MAX))}

    required = ("article-free.md", "meta.json")
    missing = [f for f in required if not os.path.isfile(os.path.join(base, f))]
    if missing:
        return {"level": "block", "rule": "游戏仓缺少该期产物",
                "detail": ("D:/open-source-games/content/%s/ 缺 %s ⇒ bridge 会报"
                           "「没有这个选题」；先从案例库过总闸厚稿同步建出全量产物与 "
                           "topics.json，禁止改选别的稿件绕过" % (slug, missing))}
    try:
        meta = json.load(open(os.path.join(base, "meta.json"), encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"level": "block", "rule": "游戏仓 meta.json 不可读",
                "detail": "%s：%s" % (slug, str(e)[:80])}
    if not str(meta.get("title_alt") or "").strip():
        return {"level": "block", "rule": "B站二号缺 title_alt",
                "detail": ("%s 的 meta.title_alt 为空 ⇒ 二号标题要逐期单独写，"
                           "否则同标题同正文会被判重复投稿" % slug)}
    tp = os.path.join(root, "content", "topics.json")
    try:
        topics = json.load(open(tp, encoding="utf-8"))
        items = topics if isinstance(topics, list) else (
            topics.get("topics") or topics.get("list") or [])
        slugs = {x.get("slug") for x in items if isinstance(x, dict)}
    except (OSError, ValueError) as e:
        return {"level": "block", "rule": "游戏仓 topics.json 不可读",
                "detail": "%s：%s" % (tp, str(e)[:80])}
    if slug not in slugs:
        return {"level": "block", "rule": "游戏仓 topics.json 缺该期",
                "detail": ("%s 未登记 topics.json ⇒ bridge 会报「没有这个选题」；"
                           "先补 topics 条目再发" % slug)}
    return None
