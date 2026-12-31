#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小红书发布链路（试点版）。

公众号长文搬不动小红书（那边是 图文卡片 + <=1000 字正文），这里把
cases.json 的结构化字段改写成两种产物：

  1) note.md / note.json —— 笔记文案（标题<=20字、正文<=1000字、话题标签）
  2) 5 张 3:4 卡片图（1080x1440）—— 封面 / 是什么·怎么赚钱 / 为什么成立 /
     方法论 / 三张评分

卡片图复用 wechat_publish.py 的 CDP 渲染方案（data URL 打开 HTML ->
Page.captureScreenshot），字号超长自动缩，零第三方依赖。

用法：
  python scripts/xhs_publish.py build --all            # 全量生成（起临时无头 Chrome 渲染）
  python scripts/xhs_publish.py build --case voklit    # 单条
  python scripts/xhs_publish.py preview                # 生成 out/xhs/index.html 本地预览
  python scripts/xhs_publish.py publish --case voklit --dry
      # 走 9222 Chrome（要先人工登录小红书创作平台）预填笔记；--dry 只填不发
      # 不加 --yes 时填完点「存草稿」；--yes 才点「发布」
      # ⚠ 发布选择器按 2026-09 网页版创作平台写，属实验性，变了就人工补

风控注意（2026-09 定稿）：
  - 批量发帖易限流，建议人工节奏每天 <=2 条；
  - 收入表述保留原文口径（MRR 就写 MRR，成交就写成交），不夸大、不写「躺赚」类词。
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ui_wait as W  # noqa: E402  条件等待：页面/组件就绪即继续（原固定 sleep）
import wechat_publish as wp  # noqa: E402  复用 CDP / 色板 / 案例加载
import link_hygiene as _lh  # noqa: E402  外链卫生硬闸（2026-11-02）
import platform_shape_guard as PSG  # noqa: E402  形态红线单一源（2026-12-26）
import lead_templates        # noqa: E402  四型开头钩子模板库
from multiplatform import queue as Q  # noqa: E402  待发队列排序口径（最新在前）
import db  # noqa: E402  SQLite 统一台账：xhs 发布记录写 platform_posts (platform='xhs')

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out", "xhs")
CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe"

TITLE_MAX = PSG.XHS_TITLE_MAX   # 小红书标题硬上限（形态红线单一源）
BODY_MAX = PSG.XHS_BODY_MAX     # 小红书正文硬上限（形态红线单一源）
CARD_W, CARD_H = 1080, 1440   # 3:4
BUILD_PORT = 9333       # 临时无头 Chrome（只渲染卡片，不碰登录态）
# ⚠ 端口必须与 profile 配对：**9222 是公众号的 ChromeCDP**，
# 小红书的登录态在 `chrome-debug-profile` ⇒ 用 9223。
# 抢同一个端口会连上别人的浏览器，症状是「被重定向到登录页」。
# ⚠ 草稿也是绑 profile 的本地数据：同一个账号在ChromeCDP 里草稿箱是 0 条，
# 在 chrome-debug-profile 里才是 36 条（2026-10-02 实测）。
PUB_PORT = int(os.environ.get("CDP_XHS_PORT", 9223))

# ---- 文案：话题标签 --------------------------------------------------------

BASE_TAGS = ["出海创业", "独立开发", "商业拆解", "一人公司"]

TAGS_BY_CATEGORY = {
    "AI 工具": ["AI工具", "AI创业"],
    "开发者工具": ["开发者工具", "API"],
    "营销工具": ["营销自动化", "增长黑客"],
    "垂直行业 SaaS": ["SaaS"],
    "企业服务": ["B端产品", "SaaS"],
    "交易市场": ["交易平台"],
    "创作者经济": ["创作者经济"],
    "电商": ["跨境电商"],
    "客户服务": ["SaaS"],
    "组合策略": ["创业思路"],
    "未分类": [],
}


def load_cases():
    return wp.load_cases()


def find_case(cid):
    for c in load_cases():
        if c.get("id") == cid:
            return c
    raise SystemExit("case not found: %s" % cid)


def find_case_fuzzy(q):
    """认名字/标题片段，不用背 id。「bustem」「网页小组件」「Pieter」都行。"""
    cs = load_cases()
    for c in cs:                                   # 精确 id 优先
        if c.get("id") == q:
            return c
    low = q.lower()
    hit = [c for c in cs
           if low in (c.get("id") or "").lower()
           or low in (c.get("name") or "").lower()
           or low in (c.get("title") or "" if isinstance(c.get("title"), str) else "").lower()]
    if not hit:
        # 游戏厅案例不在 cases.json（游戏仓独立账本，2026-11-18 接入）：
        # `--case ext-ep-001-super-mario-bros` / `ep-001-super-mario-bros`
        # 都能认，找不到再报错。
        g = load_game_case(q)
        if g:
            return g
        raise SystemExit("没匹配到案例：%s" % q)
    if len(hit) > 1:
        raise SystemExit("「%s」匹配到多个案例，请写全一点：\n  %s"
                         % (q, "\n  ".join("%s —— %s" % (c["id"], c.get("name", ""))
                                           for c in hit)))
    return hit[0]


# ---- 游戏厅案例（游戏仓直读，2026-11-18）-----------------------------------
# 档期轮到游戏而小红书无现成产物时，从游戏仓补稿（用户定「没有轮空」）：
#   正文 = content/<slug>/platform/xhs.md（platform_drafts 已做平台差异：
#   短标题 / 删导流行 / 去期号 / 话题行收尾，标题≤20 字正文≤1000 字）；
#   配图 = content/<slug>/xhs-N.png（截图管线没做的期次如实报缺，不假装能发）。
# ⛔ 不在这里做 AI 改写：小红书稿的内容裁定权在游戏仓 platform_drafts。

GAME_ROOT = os.environ.get("GAMES_ROOT", r"D:/open-source-games")
XHS_TITLE_MAX = 20
XHS_BODY_MAX = 1000


def load_game_case(q):
    """认游戏仓案例：`ext-ep-NNN-slug` / `ep-NNN-slug` 都行；不存在返回 None。"""
    q = str(q or "").strip()
    slug = q[4:] if q.startswith("ext-") else q
    if not slug or slug.startswith("..") or "/" in slug or "\\" in slug:
        return None
    d = os.path.join(GAME_ROOT, "content", slug)
    md = os.path.join(d, "platform", "xhs.md")
    if not os.path.isfile(md):
        return None
    lines = open(md, encoding="utf-8").read().split("\n")
    title = lines[0].lstrip("#").strip() if lines else ""
    body = "\n".join(lines[1:]).strip()
    if not title or not body:
        return None
    imgs = sorted(f for f in os.listdir(d)
                  if re.match(r"^xhs-\d+\.png$", f))
    # 第一张卡嵌该期游戏专属画面（红线 #38）；纯色占位图不许进卡片
    cover = ""
    for fn in ("cover.png", "xhs-1.png"):
        q = os.path.join(d, fn)
        if os.path.isfile(q) and not PSG.image_is_flat(q):
            cover = q
            break
    return {
        "id": "ext-" + slug,
        "name": title,
        "game": True,
        "title": title,
        "body": body,
        "game_images": imgs,
        "game_cover": cover,
    }


def build_game_case(c, port=BUILD_PORT, used=None):
    """游戏稿与 AI case 走同一套 5 卡 2160x2880 渲染管线（2026-12-26 统一）。

    旧版直接复制游戏仓 `xhs-N.png`（1–3 张、1024x1536/1080x1440 混用），
    与 AI case 的 5 张卡片风格/尺寸/流程全不一致，还放过 7 KB 纯深蓝底图
    （ext-ep-019-vvvvvv 用户截图「只有背景色」）。现在文案仍由游戏仓
    platform/xhs.md 裁定，但配图统一由 `render_case_pngs()` 生成，
    封面卡嵌该期游戏专属真画面，栏目按游戏语义适配（非生意拆解）。
    """
    cid = c["id"]
    d = os.path.join(OUT, cid)
    os.makedirs(d, exist_ok=True)
    title = (c.get("title") or "").strip()
    body = (c.get("body") or "").strip()
    if len(title) > XHS_TITLE_MAX:
        title = title[:XHS_TITLE_MAX]
    if len(body) > XHS_BODY_MAX:
        body = body[:XHS_BODY_MAX - 1].rstrip() + "…"
    note = {"id": cid, "title": title, "body": body, "game": True}
    note["_cards_text"] = cards_text(c)
    hits = xhs_compliance(note)
    note.pop("_cards_text", None)
    if hits:
        print("  [合规警告] %s 命中 %d 条：" % (cid, len(hits)))
        for cat, w, frag in hits[:8]:
            print("    - [%s] %s← %s" % (cat, w, frag.replace("\n", " ")))
        print("    ⚠ 游戏仓 platform_drafts 已删导流行仍命中 ⇒ 人工看一眼再发。")
    ensure_chrome(port)
    imgs = render_case_pngs(port, c, d, 5)
    if len(imgs) < 5:
        raise SystemExit("游戏稿 %s 卡片渲染不完整（%d/5），不写 note.json" %
                         (cid, len(imgs)))
    note["images"] = imgs
    if used is not None:
        used.add(title)
    with open(os.path.join(d, "note.md"), "w", encoding="utf-8") as f:
        f.write(title + "\n\n" + body + "\n")
    with open(os.path.join(d, "note.json"), "w", encoding="utf-8") as f:
        json.dump(note, f, ensure_ascii=False, indent=2)
    print("  ✓ %s《%s》正文 %d 字 · %d 张统一卡片（游戏栏目）"
          % (cid, title, len(body), len(imgs)))
    return note


# ---- 纯函数：文案改写 ------------------------------------------------------

def esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(
        ">", "&gt;").replace('"', "&quot;")


def compact_amount(m):
    """$128,000 -> $128K；$1.6K/$842 原样。"""
    m = m.replace(" ", "")
    g = re.match(r"^\$([\d,]+(?:\.\d+)?)([KM]?)$", m)
    if not g:
        return m
    num, suf = g.group(1), g.group(2)
    if suf:
        return "$" + num + suf
    try:
        v = int(num.replace(",", ""))
    except ValueError:
        return m
    # 别用 %g：1358 会出「$1.358K」这种三位小数，卡片上很难看（2026-09-25）。
    # K 级：≥10K 取整，否则 1 位小数；M 级：≥100M 取整，否则 2 位。
    if v >= 1000000:
        m = v / 1000000.0
        return ("$%.0fM" % m) if m >= 100 else ("$%.2fM" % m)
    if v >= 1000:
        k = v / 1000.0
        return ("$%.0fK" % k) if k >= 10 else ("$%.1fK" % k)
    return "$%d" % v


def first_amount(headline):
    m = re.search(r"\$\s?[\d,]+(?:\.\d+)?\s?[KM]?(?![\dA-Za-z])",
                  headline or "")
    return compact_amount(m.group(0)) if m else ""


def short_desc(c):
    """给标题/正文用的一句话业务描述：one_liner 可用就用它，否则按品类兜底。"""
    d = (c.get("one_liner") or "").strip()
    if (not d) or d.startswith("（待补充") or "定位未明" in d or "定位未获取" in d:
        cat = (c.get("category") or "").strip()
        d = ("%s小生意" % cat) if cat and cat != "未分类" else "海外小生意"
    d = re.sub(r"（[^）]*）", "", d).strip(" ，,。")
    d = re.sub(r"(服务|工具|产品)$", "", d) or d
    return d


def _hard_clip(s, n):
    """无省略号截断：优先在句读处断，切不出就在词边界硬切。"""
    s = re.sub(r"\s+", " ", (s or "").strip())
    if len(s) <= n:
        return s
    cut = s[:n]
    best = -1
    for p in (cut.rfind(x) for x in "。！？；.!?;，, "):
        if p >= n * 0.6 and p > best:
            best = p
    return cut[:best + 1].rstrip() if best >= 0 else cut.rstrip()


def _short_name(name):
    """长英文名在 20 字标题里挤不下时用的精简写法。

    2026-11-02：`Roster for Slack` 占 16 字，只剩 3 字给描述，压缩出来是
    「为 S」这种半截词。把「for …」尾巴和常见域名后缀去掉再拼一次，
    `Roster for Slack → Roster`、`Chatsell.co → Chatsell`。
    """
    s = re.sub(r"\s+for\s+.*$", "", name or "", flags=re.I).strip()
    s = re.sub(r"\.(co|ai|io|run|so|app|com|dev|xyz|sh|fm)$", "", s, flags=re.I).strip()
    return s or (name or "")


OVERRIDES_PATH = os.path.join(ROOT, "data", "xhs_title_overrides.json")
_OVERRIDES_CACHE = None




# 正文/卡片覆盖表（2026-10-01 新增）。
# 为什么需要：标题覆盖只能改标题，但 2026-10-01 voklit 被判**文本违规+图片违规**
# （笔记已不可见），根因是正文与卡片在讲「怎么卖虚拟号码 / 短信 / OTP」——
# 小红书对「通信资源」类目明确禁售，且**红线是语义级不是关键词级**，
# 替换个别词救不回来，只能整段改写意图。数据侧不该动 cases.json（四平台共用）。
NOTE_OVERRIDES_PATH = os.path.join(ROOT, "data", "xhs_note_overrides.json")
_NOTE_OVERRIDES_CACHE = None


def _title_overrides():
    """标题覆盖表（xhs_ai_titles.py 产出）；文件缺失/损坏时当空表。"""
    global _OVERRIDES_CACHE
    if _OVERRIDES_CACHE is None:
        try:
            _OVERRIDES_CACHE = json.load(open(OVERRIDES_PATH, encoding="utf-8"))
        except Exception:                                  # noqa: BLE001
            _OVERRIDES_CACHE = {}
    return _OVERRIDES_CACHE


def _note_overrides():
    """正文/卡片覆盖表；文件缺失/损坏时当空表。"""
    global _NOTE_OVERRIDES_CACHE
    if _NOTE_OVERRIDES_CACHE is None:
        try:
            _NOTE_OVERRIDES_CACHE = json.load(open(NOTE_OVERRIDES_PATH, encoding="utf-8"))
        except Exception:                                  # noqa: BLE001
            _NOTE_OVERRIDES_CACHE = {}
    return _NOTE_OVERRIDES_CACHE


def note_override(cid):
    """取某案例的小红书覆盖项（title/body/tags/cards），没有则 None。"""
    return _note_overrides().get(cid or "")


def _core_desc(desc, budget):
    """从业务描述里提出「能进标题的核心短语」。

    2026-11-02：一批 desc 是「为 Slack 团队提供持续排班」「Demopolish 帮助软件
    和 SaaS 创始人 60 秒内制作专业演示视频」这种长壳句，硬切只会切出
    「为WooComm」「Demopolis」半截词。先把「为…提供 / 帮助 / 让」这层壳剥掉，
    留下真正的卖点短语，再截断。
    """
    s = re.sub(r"（[^）]*）", "", desc or "").strip(" ，,。")
    m = re.search(r"(?:提供|帮助|帮|让|用于|用来|专注)(.+)$", s)
    if m:
        t = m.group(1).strip(" ，,。")
        if len(t) >= 4:
            return _hard_clip(t, budget)
    head = re.split(r"[，,；;]", s)[0].strip(" ，,。")
    if 4 <= len(head):
        return _hard_clip(head, budget)
    return ""


def _title_desc(desc, budget):
    """把一句话业务描述压到 budget 字内：取主干 → 去引号补充 → 硬切。

    之前 one_liner 一超预算就整体退到「海外小生意」，36 条标题全是同一个
    兜底词。实际各案例的 one_liner 都有现成主干（冒号/破折号前那段），
    压一压几乎都能进标题。
    """
    s = re.sub(r"（[^）]*）", "", desc or "").strip(" ，,。")
    if len(s) > budget:
        for sep in ("——", "—", "：", "；", "。", "，", ","):
            parts = s.split(sep)
            head = parts[0].strip(" ，,。")
            if len(parts) > 1 and 4 <= len(head) <= budget:
                s = head
                break
    if len(s) > budget:
        s2 = re.sub(r"「[^」]*」", "", s).strip(" ，,。")
        if len(s2) >= 4:
            s = s2
    if len(s) > budget:
        # 长壳句（「为 X 提供 Y」）先提核心，别再硬切出半截英文词
        core = _core_desc(s, budget)
        if core:
            return core
    return _hard_clip(s, budget)


MONTH_LEDGER_RE = re.compile(r"月(收|入)\s*\$([\d.,]+)([KM]?)")


def correct_title_metric(title, c):
    """标题里写着「月收 $X」，但那个数字其实是**年化（ARR）**时，改写成「年收」。

    踩过的坑（2026-09-27）：`xhs_title_overrides.json` 是照「月收 $X」批量改写
    的，于 sierra / genius-ai / nitra / viktor 这类**只有 arr 字段**的案例上，
    把年化收入直接贴了「月收」标签 —— 数字没错、量词错，口径整整差 12 倍
    （「月收 $200M」实际是年收 $200M）。chatbase 同型：MRR $863K、ARR $10M，
    标题里的 $10M 也是年化。

    只换量词不动数字；标题数字跟 mrr / last_30d_revenue 撞上了也别改（那种
    情况数字本来就是月度）。返回修正后的标题。
    """
    m = (c or {}).get("metrics") or {}
    arr = m.get("arr")
    if not isinstance(arr, (int, float)) or not title:
        return title
    _unit = {"": 1.0, "K": 1e3, "M": 1e6}

    def _repl(mm):
        try:
            v = float(mm.group(2).replace(",", "")) * _unit[mm.group(3).upper()]
        except (ValueError, KeyError):
            return mm.group(0)
        # 数字跟月度口径对得上 → 量词没错，别动
        for k in ("mrr", "last_30d_revenue"):
            x = m.get(k)
            if isinstance(x, (int, float)) and abs(v - x) <= max(1.0, abs(x) * 0.02):
                return mm.group(0)
        if abs(v - arr) > max(1.0, abs(arr) * 0.02):
            return mm.group(0)
        return "年%s$%s%s" % (mm.group(1), mm.group(2), mm.group(3))

    return MONTH_LEDGER_RE.sub(_repl, title)


def _raw_make_xhs_title(c, used=None):
    """<=20 字、不带省略号的标题。

    优先级：data/xhs_title_overrides.json（AI/人工覆盖）→ 规则生成
    （desc 先压缩主干再进标题；压缩后仍放不下才依次退到产品名、通用尾缀），
    绝不出现「…」。`used` 是批量生成时已用标题集合，撞车就依次退到下一候选。
    """
    ov = _title_overrides().get(c.get("id") or "")
    if ov:
        # 2026-11-02：覆盖表里可能还带「月收$X：」前缀（xhs_ai_titles 旧拼接口径）。
        # 标题红线禁金额，出口 strip_title_money 一定会把它剥掉——但**长度检查
        # 发生在剥之前**，于是一条 27 字条目被整个判废、退回规则路径，再被硬切成
        # 「DemoPolish：软件和SaaS创始」「Verse：Verse 以单次提示构建自」这种半截。
        # 先按出口口径剥一遍再判长度，存的和发出来的才是同一个东西。
        import make_article as _ma
        _ov = _ma.strip_title_money(ov)
        if 4 <= len(_ov) <= TITLE_MAX:
            return _ov
    # 2026-10-14：红线（标题禁金额/收入指标）——不再用「月收$X」/「X成交」前缀。
    # 金额是正文该讲的事，标题只放「产品名：描述」或通用尾缀。
    amt = None
    desc = short_desc(c)
    # 2026-11-02 修「标题退化成裸应用名」：`short_desc` 常是 one_liner 原文，
    # 以「MRR $351，」这类指标开头。而标题红线禁金额 —— 不先洗掉，`_title_desc`
    # 只会切出 "MRR"，拼成《Roster for Slack：MRR》，随后 strip_title_money
    # 把它剥掉、顺带清掉尾冒号 ⇒ 草稿里只剩《Roster for Slack》。
    # 10-25 那批 10 条草稿全是这个成因，规则本身没丢，是脏 desc 把规则挤掉了。
    import make_article as _ma
    desc = _ma.strip_title_money(desc)
    name = (c.get("name") or c.get("id") or "").strip()
    generic = ["海外小生意", "一人公司生意", "海外小项目"]
    lead = ("%s成交" % amt) if (amt and "成交" in h) else (
        ("月收%s" % amt) if amt else "")
    cands = []
    if lead:
        budget = TITLE_MAX - len(lead) - 1
        cands.append("%s：%s" % (lead, _title_desc(desc, budget)))
        if name:
            cands.append("%s：%s" % (lead, name))
        cands += ["%s：%s" % (lead, g) for g in generic]
    if name:
        # ⚠ 2026-10-15 修「12 条标题全是『海外小生意』」：这里原来塞的是
        #   **裸 desc**，没过 _title_desc 压缩 ⇒ 只要 desc 超预算整条候选
        #   就被判废，直接掉进 generic「海外小生意」。实测 quotedeck 的
        #   desc 只有 11 字、拼起来 21 字、超预算 1 字也被拒。
        #   金额前缀那条走了压缩、这条没走，是纯 bug。
        # 2026-11-02：压缩结果为空就别产出「名字：」这种空描述候选（那会被
        #   下游剥成裸名），直接退到通用尾缀。
        _budget = TITLE_MAX - len(name) - 1
        _short = _short_name(name)
        if _budget < 6 and _short and _short != name:
            # 长名（>13 字）挤不出描述 ⇒ 精简名 + **完整短尾缀**。
            # 别用 _title_desc 硬切：预算 3 字时切出来是「为 S」「Demopolis」
            # 这种半截词，读者看不懂，还不如「一人公司」这种完整短语。
            for _g in ("一人公司", "这门生意", "海外小生意"):
                cands.append("%s：%s" % (_short, _g))
        _d = _title_desc(desc, _budget)
        if _d.strip():
            cands.append("%s：%s" % (name, _d))
        cands += ["%s：%s" % (name, g) for g in generic]
    cands.append("拆解一个海外小生意")
    for t in cands:
        t = t.strip()
        if 4 <= len(t) <= TITLE_MAX and (not used or t not in used):
            return t
    # 兜底：截 desc 而不是加省略号
    pre = ("%s：" % lead) if lead else (("%s：" % name) if name else "")
    budget = TITLE_MAX - len(pre)
    if budget >= 6:
        return pre + _hard_clip(desc, budget)
    return "拆解一个海外小生意"


def make_xhs_title(c, used=None):
    """对外入口：规则/覆写生成完，再走一遍口径兜底。

    correct_title_metric 会把把 ARR 值误标成「月收」的标题改成「年收」，
    这样哪怕 overrides 还是旧写法，发出来的标题也不会错。
    2026-10-14：再加一道 strip_title_money 兜底，拦住 one_liner 里漏进标题的金额。
    """
    import make_article as _ma
    return _ma.strip_title_money(
        correct_title_metric(_raw_make_xhs_title(c, used), c))


def _clip(s, n):
    """正文用：带省略号的软截断（先在句读处断）。

    2026-11-03：断在逗号/顿号上=留了半句话（chessigma 实发
    「2025 年 3 月上线（比想象中新），」——读者读到一半没了）。
    句读处断完若尾字是逗号/顿号，升成句号，保证截出来的是完整句。
    """
    s = re.sub(r"\s+", " ", (s or "").strip())
    if len(s) <= n:
        return s
    cut = s[:n]
    for p in sorted(cut.rfind(x) for x in "。！？；.!?;，, "):
        if p >= n * 0.6:
            return re.sub(r"[，,、]$", "。", cut[:p + 1])
    return cut.rstrip() + "…"


def build_tags(c):
    cat = (c.get("category") or "").strip()
    tags = list(BASE_TAGS) + TAGS_BY_CATEGORY.get(cat, [])
    out, seen = [], set()
    for t in tags:
        if t and t not in seen:
            seen.add(t)
            out.append("#" + t)
    return out


def build_body(c):
    # 2026-10-01：正文覆盖优先。禁售类目（通信资源等）光改标题没用，
    # 违规判定看的是整段意图，必须能整体替换正文。
    ov = note_override(c.get("id") or "")
    if ov and ov.get("body"):
        return ov["body"]
    h = (c.get("metrics") or {}).get("headline") or ""
    # 小红书种草口径（薛红笙路数）：第一屏就要有钩子——
    # 反差 / 具体数字 / 一句话痛点，别上来就"拆一个案例"这种叙述腔。
    # 2026-10-23：钩子池升级为四型模板库（冲突/悬念/利益/场景，按案例特征
    # 选型），原 4 条全部保留；见 scripts/lead_templates.py。
    hook = lead_templates.xhs_hook(c)
    why = [x.strip() for x in (c.get("why_it_works") or []) if x.strip()]
    pb = [x.strip() for x in (c.get("playbook") or []) if x.strip()]
    name = c.get("name_en") or c.get("name") or c.get("id")

    def assemble(n_why, how_n, what_n, why_n=52):
        parts = [
            hook,
            "",
            "📌 %s：%s" % (name, short_desc(c)),
            _clip(c.get("what_it_does"), what_n),
            "",
            "💰 它怎么赚钱",
            _clip(c.get("how_it_makes_money"), how_n),
            "",
            "🔍 为什么能成立",
        ]
        # why 段预算（2026-11-03）：固定 52 字是把完整论点拦腰砍断的元凶
        # （chessigma「只要 0.06% 转化就能覆盖」被切成「只要 0.」）。正文
        # 上限 1000 字、实际普遍只用 600 字 ⇒ 放宽到 100，并纳入退让梯度
        # ——超预算时先砍条数、再砍单条预算，而不是先砍成半句。
        parts += ["· " + _clip(x, why_n) for x in why[:n_why]]
        if pb:
            parts += ["", "🧠 最值得抄的一点", _clip(pb[0], 60)]
        # headline 自带「（RevenueCat API 验证）」这类括号后缀，先剥掉再拼
        # 统一的核验话术，避免「（…验证）（数据经第三方…核验）」双重括号。
        cal = _clip(re.sub(r"（[^）]*）", "", h).strip(), 56)
        if cal:
            # 2026-09-28 审核实测：「来源：TrustMRR 公开挂牌页」被判站外导流
            # （处置书第 1/3 条：展示其他平台信息、含义不明可能引导到站外）。
            # 只说「第三方核验」，不出现站点名和「页/网址」字样。
            parts += ["", "📊 口径照实说：" + cal + "（数据经第三方收入平台核验）"]
        # 结尾要互动（评论区是小红书推荐权重的一部分）；
        # 且**不能带站外导流**——小红书对"引流公众号/站外"判得比微信严，
        # 早期版本那句"完整拆解在公众号…"必须删掉。
        parts += ["", "你觉得这门生意值不值得抄？评论区聊聊👇"]
        return "\n".join(parts)

    tail = "\n" + " ".join(build_tags(c))
    # 逐级收紧字段预算，直到塞进 1000 字。末位是 why 单条预算：
    # 先砍条数（3→2），最后才回到旧 52 字硬约束。
    text = None
    for n_why, how_n, what_n, why_n in ((3, 150, 120, 100),
                                        (2, 110, 90, 72),
                                        (2, 80, 70, 52)):
        text = assemble(n_why, how_n, what_n, why_n)
        if len(text) + len(tail) <= BODY_MAX:
            return text + tail
    return (text or "") + tail


def cover_headline(headline, budget=24):
    """封面数字行：按「/」整段拼装，放不下完整段就丢弃（不出半截文案）。"""
    segs = [s.strip() for s in re.split(r"（", headline or "")[0].split("/")]
    out = ""
    for s in segs:
        if not s:
            continue
        cand = (out + " / " + s) if out else s
        if len(cand) <= budget:
            out = cand
    return out


def _warn_override_title(cid, title):
    """覆盖表标题超限：照实构建，只提示，不拦（2026-12-04 用户口径）。

    覆盖表的 `title` 是**原样返回**的，绕过了 `_raw_make_xhs_title()` 里那道
    `4 <= len <= 20` 守卫 —— 两张覆盖表里 speel-co 都是 21 字，走的就是这条
    没守卫的路（补扫标题体检时抓到）。

    用户明确：**不许因为长度停下构建**。产物要能完整重建、能跟线上对账，
    长度问题在构建时打一行提醒、在 `--scan-titles` 体检里照实报出来即可，
    改不改文案由人定（已发布稿本来就只让小改，红线 #9）。
    """
    if len(title) <= XHS_TITLE_MAX:
        return
    print("  [!] 覆盖表标题 %d 字 > 小红书上限 %d 字：%s\n"
          "      ⇒ 照实构建；发之前改文案（data/xhs_note_overrides.json 或 "
          "data/xhs_title_overrides.json），case=%s"
          % (len(title), XHS_TITLE_MAX, title, cid))


def build_note(c, used=None):
    # 2026-10-01：覆盖表优先级最高（title/body/tags 都可覆盖）。
    # 为什么不改 cases.json —— 那是四平台共用源，改了要重建全部 37 条公众号
    # HTML 并重跑 refresh；违规只是小红书单平台的问题。
    cid = c.get("id") or ""
    ov = note_override(cid) or {}
    title = ov.get("title") or make_xhs_title(c, used)
    if ov.get("title"):
        _warn_override_title(cid, title)
    return {
        "title": title,
        "body": ov.get("body") or build_body(c),
        "tags": ov.get("tags") or build_tags(c),
    }


# ---- 合规预检（2026-10-01）------------------------------------------------
# 为什么加：voklit 被判「文本违规 + 图片违规」、笔记已不可见，处置书四条判定
# 全中。**根因是发布前没有任何小红书合规检查** —— 头条有 risk_words()，小红书
# 以前没有。
# ⚠ 红线是**语义级**不是关键词级：这里只能拦「明确踩线」的写法，拦不住
# 「面向 XX 群体提供服务」这种无联系方式却暗示导流的表达。真正的兜底是
# 人读一遍 note.json，别只看脚本通过。
XHS_BANNED = {
    "通信资源": ("虚拟号码", "虚拟号", "物联卡", "SIM卡", "接码", "中间号",
                 "外呼", "短信通道", "VoIP", "OTP验证", "接验证码", "2FA接码"),
    "引流导流": ("加微信", "加微", "微信号", "QQ群", "加群", "私信我", "联系我",
                 "戳我", "主页链接", "公众号搜", "扫码"),
    "灰产工具": ("破解", "刷量", "批量注册", "代实名", "租号", "账号交易",
                 "免实名", "绕过风控", "脚本批量"),
}


def xhs_compliance(note):
    """对 build_note() 的产物做合规预检，返回 [(类别, 命中词, 片段)]。

    只看**最终产物**（标题+正文+卡片），因为覆盖表可能已把违规措辞换掉。
    """
    blob = (note.get("title") or "") + "\n" + (note.get("body") or "")
    blob += "\n" + (note.get("_cards_text") or "")
    hits = []
    for cat, words in XHS_BANNED.items():
        for w in words:
            i = blob.find(w)
            if i >= 0:
                hits.append((cat, w, blob[max(0, i - 12):i + len(w) + 12]))
    return hits


def cards_text(c):
    """把卡片上会印出来的文字抽成纯文本，供合规预检扫。

    ⚠ 别漏了封面那行 one_liner —— 它来自 cases.json 的 `one_liner`，
    覆盖表若只改 what/money 而漏 headline，封面仍会印违规措辞。
    """
    if c.get("game"):
        f = _game_card_fields(c)
        parts = [f["name"], "OPEN SOURCE GAME · 游戏厅", f["hook"],
                 f["what"], f["free"]] + list(f["why"]) + [f["how"]]
        return "\n".join(str(x) for x in parts if x)
    ov = note_override(c.get("id") or "") or {}
    cards = ov.get("cards") or {}
    parts = [
        c.get("name") or "",
        cards.get("headline") or c.get("one_liner") or "",
        cards.get("what") or c.get("what_it_does") or "",
        cards.get("money") or c.get("how_it_makes_money") or "",
    ]
    parts += list(cards.get("why") or c.get("why_it_works") or [])
    pb = cards.get("playbook")
    parts += [pb] if isinstance(pb, str) else list(pb or c.get("playbook") or [])
    return "\n".join(str(x) for x in parts if x)


# ---- 卡片 HTML -------------------------------------------------------------
# 自适应原理：.fit 容器在 flex 列里被压缩（overflow:hidden + min-height:0），
# 内容真高 scrollHeight > 视口高 clientHeight 时逐轮缩小容器字号；
# 容器内的文字一律用 1em 相对字号，缩容器=缩全部。固定元素（标题条/评分块）
# 不参与压缩。


def _bullets(items):
    return "".join(
        '<div class="row"><div class="dot"></div>'
        '<div class="rt">%s</div></div>' % esc(x) for x in items)


def _bar(label, v, mx):
    pct = max(0, min(100, 100.0 * (v or 0) / mx))
    return ('<div class="brow"><div class="bl">%s</div>'
            '<div class="btrack"><div class="bfill" style="width:%.0f%%">'
            '</div><div class="bv">%s</div></div></div>'
            % (esc(label), pct,
               esc("%s/%s" % (v if v is not None else "—", mx))))


def card_html(c, page, total):
    """第 page(1-based) 张卡片，3:4 全 HTML 文档。

    2026-12-26 统一：游戏稿与 AI case 共用同一套 5 卡 2160x2880 渲染管线、
    同一浅米色视觉与品牌头，仅卡片栏目按游戏语义适配（不走「怎么赚钱 /
    三张评分」那套生意拆解栏目）。
    """
    if c.get("game"):
        return _game_card_html(c, page, total)
    # 2026-09-30：原来这里用的是 `sum(ord(x)) % N` 旧哈希，和头条/公众号
    # 修好的 `_cover_theme` 不是一套算法 → **同一案例在小红书和别的平台
    # 撞色**（用户截图里 mort 和 quran-unlock 都是绿的）。统一走
    # `_cover_theme`，四个平台从此同色。
    # （`key` 参数目前只作语义标记，各平台实际共用同一套 COVER_THEMES。）
    _base, _band, ac = wp._cover_theme(c.get("id", ""), "xhs")
    name = c.get("name") or c.get("id") or ""
    # 2026-10-02：**直接用公共实现 wp.cover_desc()**，不自己写一份。
    # 理由是「口径单一真理」：封面文案（项目名 + 不含金额的一句话介绍）
    # 在各平台必须一致，各自实现必然漂移 —— 已经踩过
    # 「小红书和别的平台撞色」那个坑（各写各的 `_cover_theme` 哈希）。
    # ⚠ 不能 import toutiao_publish 拿 tt_cover_desc：那边已 import 本模块，
    #   反向依赖会成循环引用。wechat_publish 才是正确的公共位置。
    one = wp.cover_desc(c)
    headline = (c.get("metrics") or {}).get("headline") or ""
    # 2026-09-28：账号昵称仍是小红书默认 id，印「万物解释者」（公众号名）
    # 属「展示其他平台信息」，与站外导流同款风险。水印只留无账号名/平台名的
    # slogan —— 品牌感保留，不指向任何外部平台。
    brand = "拆解海外"
    page_no = "%02d / %02d" % (page, total)

    # 2026-10-01：卡片文案覆盖（图片违规的根因在卡片，不只在正文）。
    # 违规判定看整段意图，所以 cards 要能整体替换 what/money/why/playbook；
    # ⚠ 只改正文不覆盖卡片，等于把同样的违规文案重新印一遍发出去。
    ov = note_override(c.get("id") or "") or {}
    cards = ov.get("cards") or {}
    # 2026-10-01：封面页版式文案也要能覆盖。
    # 为什么：kick 是**硬编码在模板里**的「CASE STUDY · 海外小生意」，
    # cards 覆盖表按字段取（headline/what/money/why/playbook）碰不到它 ——
    # 结果是开源工具项目的卡片上印着「海外小生意」。
    # 同样地，「数据来自公开披露」对非营收类内容也是错的（这里是实测，不是披露）。
    # 取值回退到原默认值，既有 39 条渲染结果逐字节不变。
    c_kicker = cards.get("kicker") or "CASE STUDY · 海外小生意"
    c_numsub = cards.get("numsub") or "数据来自公开披露 · 口径见末页"
    c_swipe = cards.get("swipe") or "👉 右滑看完整拆解"
    c_brand = cards.get("brand") or brand
    # c_one 已删（2026-10-02）：封面页改为在渲染处按「空则不显示」现场取
    # cards.get("headline") or one，留一个只用不读的变量是死代码。
    c_what = cards.get("what") or c.get("what_it_does") or "—"
    c_money = cards.get("money") or c.get("how_it_makes_money") or "—"
    c_why = cards.get("why") or c.get("why_it_works") or []
    c_pb = cards.get("playbook")
    c_pb = [c_pb] if isinstance(c_pb, str) else (c_pb or c.get("playbook") or [])

    head = (
        '<div class="hd"><div class="brand"><span class="sq"></span>%s</div>'
        '<div class="pg">%s</div></div>' % (esc(c_brand), esc(page_no)))

    if page == 1:      # 封面
        # 2026-10-02：**金额块整体从封面移除**。
        # 原版无条件渲染 numbox，装的是 metrics.headline —— 那是抓取当天的
        # 快照金额，会随站点自己变，印在封面上等于印一个会过期的数字。
        # 中间一版还留着「有才显示」的回退（cover_num / cover_headline /
        # headline），实测那三条路都会把金额重新塞回封面，等于没改 ——
        # 口径要一致就彻底断掉来源，只保留 cards 显式给的 cover_num。
        # numbox 为空时连边框底色一起不渲染，否则留一个空灰块。
        _num = (cards.get("cover_num") or "").strip()
        _numbox = ('<div class="numbox"><div class="num fit">%s</div>'
                   '<div class="numsub">%s</div></div>'
                   % (esc(_num), esc(c_numsub))) if _num else ""
        # 同理：简要介绍为空时不渲染这一行（用户「没简介就不显示」）。
        _one = (cards.get("headline") or one).strip()
        _oneblock = '<div class="one fit">%s</div>' % esc(_one) if _one else ""
        # 正文块包一层 .body（flex:1 + 垂直居中）—— 去掉 numbox 后
        # 内容不再被 margin-top:auto 顶到上方，视觉重心回到中间。
        body = (
            '<div class="body">'
            '<div class="kicker" style="color:%s">%s</div>'
            '<div class="name fit">%s</div>'
            "%s"
            "</div>"
            "%s"
            '<div class="swipe">%s</div>'
            % (ac, esc(c_kicker),
               esc(cards.get("name") or name),
               _oneblock, _numbox, esc(c_swipe)))
    elif page == 2:    # 是什么 · 怎么赚钱
        body = (
            '<div class="h2" style="color:%s">它是什么</div>'
            '<div class="blk fit"><div class="para">%s</div></div>'
            '<div class="h2" style="color:%s">它怎么赚钱</div>'
            '<div class="blk fit"><div class="para">%s</div></div>'
            % (ac, esc(c_what), ac, esc(c_money)))
    elif page == 3:    # 为什么成立
        body = ('<div class="h2" style="color:%s">它为什么能成立</div>'
                '<div class="blk fit grow"><div class="inner">%s</div></div>'
                % (ac, _bullets(c_why)))
    elif page == 4:    # 方法论
        body = ('<div class="h2" style="color:%s">能抄走的方法论</div>'
                '<div class="blk fit grow"><div class="inner">%s</div></div>'
                % (ac, _bullets(c_pb)))
    else:              # 三张评分
        rep = c.get("replicability") or {}
        sf = c.get("solo_fit") or {}
        cf = c.get("china_fit") or {}
        rows = "".join([
            _bar("技术", rep.get("tech"), 6),
            _bar("获客", rep.get("distribution"), 6),
            _bar("资金", rep.get("capital"), 6),
            _bar("时机", rep.get("timing"), 6)])
        blocker = cf.get("blocker")
        sv = ("%.1f" % sf["score"]) if sf.get("score") is not None else "—"
        cv = ("%.1f" % cf["score"]) if cf.get("score") is not None else "—"
        body = (
            '<div class="h2" style="color:%s">三张评分</div>'
            '<div class="h3">可复制性（1–6）</div>'
            '<div class="blk fit bars">%s</div>'
            '<div class="scards"><div class="scard">'
            '<div class="sv" style="color:%s">%s</div>'
            '<div class="sl">一人上手分 · 第%s名</div></div>'
            '<div class="scard"><div class="sv">%s</div>'
            '<div class="sl">中国适配分 · 第%s名%s</div></div></div>'
            % (ac, rows, ac, esc(sv), esc(str(sf.get("rank") or "—")),
               esc(cv), esc(str(cf.get("rank") or "—")),
               (" · 阻碍：" + esc(str(blocker))) if blocker else ""))
    tail = ""
    if page == total:
        # 2026-09-28 审核实测：旧版「完整拆解 → 公众号「万物解释者」」被判
        # 站外导流（处置书第 1 条），直接限制推荐+搜索。末页只留数据日期
        # 与站内互动引导，任何「公众号/站外平台」字样不许上卡片。
        tail = ('<div class="foot">数据核验截至 %s · 关注看更多海外小生意拆解</div>'
                % esc((c.get("verified_at") or c.get("updated_at") or "")[:10]))

    return _card_shell(c, head, body, tail, ac)


def _card_shell(c, head, body, tail, ac):
    """AI case 与游戏稿共用的卡片外壳（视觉/尺寸/品牌/自适应样式单一源）。"""
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        "html,body{margin:0;padding:0;}"
        "*{box-sizing:border-box;}"
        "body{width:%(W)dpx;height:%(H)dpx;background:#f6f3ee;"
        "font-family:'PingFang SC','Microsoft YaHei','Noto Sans CJK SC',sans-serif;"
        "color:#26221c;overflow:hidden;}"
        ".wrap{width:100%%;height:100%%;padding:52px 60px 44px;}"
        ".card{position:relative;width:100%%;height:100%%;background:#fffdf9;"
        "border-radius:32px;border:1px solid #e8e1d5;padding:46px 48px 40px;"
        "overflow:hidden;display:flex;flex-direction:column;}"
        ".hd{display:flex;justify-content:space-between;align-items:center;"
        "margin-bottom:30px;flex:0 0 auto;}"
        ".brand{font-size:24px;font-weight:700;color:#8a8072;"
        "display:flex;align-items:center;letter-spacing:2px;}"
        ".sq{display:inline-block;width:18px;height:18px;border-radius:5px;"
        "margin-right:14px;background:%(AC)s;}"
        ".pg{font-size:22px;color:#b3a88f;}"
        ".kicker{font-size:26px;font-weight:800;letter-spacing:6px;flex:0 0 auto;}"
        ".name{font-size:84px;font-weight:900;line-height:1.15;margin-top:26px;}"
        ".one{font-size:40px;font-weight:600;line-height:1.5;color:#5c554a;"
        "margin-top:20px;}"
        # 2026-10-02：numbox 移除后，第一张卡片只剩 kicker/name/one/swipe
        # 四个块，全是 flex:0 0 auto —— 内容会全挤在顶部 1/3，下方留大片空白
        # （postiz / coral 实测）。⚠ 关键是**不能靠 numbox 的
        # `margin-top:auto` 撑开**，那东西已经没了。
        # 正解：正文块（kicker+name+one）自己`flex:1 1 auto` + 内部垂直居中，
        # 这样有没有金额块都能视觉居中。
        ".body{flex:1 1 auto;min-height:0;display:flex;"
        "flex-direction:column;justify-content:center;}"
        ".numbox{margin-top:auto;background:#f6f3ee;border-radius:24px;"
        "padding:34px 34px;flex:0 0 auto;}"
        ".num{font-size:44px;font-weight:800;line-height:1.4;}"
        ".numsub{font-size:22px;color:#8a8072;margin-top:12px;}"
        ".swipe{margin-top:24px;font-size:26px;color:#8a8072;flex:0 0 auto;}"
        ".h2{font-size:44px;font-weight:900;margin-bottom:26px;flex:0 0 auto;}"
        ".h3{font-size:27px;font-weight:700;color:#8a8072;margin:2px 0 16px;"
        "flex:0 0 auto;}"
        ".blk{flex:1 1 0;min-height:0;overflow:hidden;font-size:30px;}"
        ".blk .inner{display:flow-root;}"
        ".blk.bars{flex:0 1 auto;min-height:0;font-size:28px;}"
        ".para{font-size:1em;line-height:1.75;color:#3d382f;}"
        ".row{display:flex;margin-bottom:0.9em;}"
        ".dot{flex:0 0 14px;height:14px;border-radius:50%%;background:%(AC)s;"
        "margin-top:0.6em;margin-right:24px;}"
        ".rt{font-size:1em;line-height:1.65;color:#3d382f;}"
        ".brow{display:flex;align-items:center;margin-bottom:20px;}"
        ".bl{flex:0 0 96px;font-size:1em;font-weight:700;}"
        ".btrack{flex:1;height:20px;border-radius:10px;background:#efe9dd;"
        "margin:0 20px;overflow:hidden;}"
        ".bfill{height:100%%;border-radius:10px;background:%(AC)s;}"
        ".bv{flex:0 0 76px;font-size:0.9em;color:#8a8072;text-align:right;}"
        ".scards{display:flex;gap:22px;margin-top:34px;flex:0 0 auto;}"
        ".scard{flex:1;background:#f6f3ee;border-radius:22px;padding:28px;}"
        ".sv{font-size:60px;font-weight:900;line-height:1.1;}"
        ".sl{font-size:22px;color:#8a8072;margin-top:10px;line-height:1.4;}"
        ".shot{width:100%%;max-height:340px;object-fit:cover;border-radius:22px;"
        "margin-top:24px;flex:0 0 auto;border:1px solid #e8e1d5;}"
        ".foot{margin-top:auto;font-size:22px;color:#8a8072;line-height:1.5;"
        "border-top:1px solid #e8e1d5;padding-top:22px;flex:0 0 auto;}"
        ".fit{overflow:hidden;min-height:0;}"
        "</style></head><body><div class=\"wrap\"><div class=\"card\">"
        "%(HEAD)s%(BODY)s%(TAIL)s</div></div></body></html>"
        % {"W": CARD_W, "H": CARD_H, "AC": ac,
           "HEAD": head, "BODY": body, "TAIL": tail})


# ---- Chrome / 渲染 ---------------------------------------------------------

def _port_up(port):
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        op.open("http://127.0.0.1:%d/json/version" % port, timeout=2).read()
        return True
    except Exception:
        return False


def ensure_chrome(port=BUILD_PORT):
    """起一个一次性无头 Chrome 专门渲染卡片（临时 profile，不碰 9222 登录态）。"""
    if _port_up(port):
        return None
    profile = os.path.join(OUT, ".chrome-profile")
    os.makedirs(profile, exist_ok=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--remote-debugging-port=%d" % port,
         "--user-data-dir=" + profile, "--no-first-run",
         "--no-default-browser-check", "--disable-gpu", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        time.sleep(0.5)
        if _port_up(port):
            return proc
    raise SystemExit("Chrome 调试端口起不来: %d" % port)


def _clip_sent(s, limit):
    """按标点边界确定性裁剪原文，不切半截数字/虚词（不编新内容）。"""
    s = (s or "").strip()
    if len(s) <= limit:
        return s
    cut = s[:limit]
    marks = list(re.finditer(r"[。！？!?；;，,、：:]", cut))
    if marks and marks[-1].start() >= limit * 0.45:
        return cut[:marks[-1].end()]
    return re.sub(r"[0-9于的和与在是为了把从向让以之]+$", "", cut)


def _game_card_fields(c):
    """按游戏仓 `## 小节` 确定性拆出 5 卡栏目（不编数字、不调 LLM）。"""
    body = (c.get("body") or "").strip()
    sections = {}
    cur = "_lead"
    for line in body.split("\n"):
        if re.match(r"^#[ \t]+", line) and not line.startswith("##"):
            continue                           # 剥主标题
        m = re.match(r"^##[ \t]+(.*)$", line)
        if m:
            cur = m.group(1).strip()
            sections.setdefault(cur, [])
        else:
            sections.setdefault(cur, []).append(line)

    def clean(raw):
        s = re.sub(r"^\s*>\s?", "", raw or "", flags=re.M)
        return re.sub(r"\*\*|\*|`", "", s).strip()

    def section(*keys):
        for k in keys:
            for name, lines in sections.items():
                if k in name:
                    return clean("\n".join(lines))
        return ""

    if not any(k != "_lead" for k in sections):
        # 无 `## 小节` 的短笔记回退：按空行段落/bullets 分配，避免各卡重复同一段
        paras = [clean(p) for p in re.split(r"\n\s*\n", body) if p.strip()]
        bullets = [re.sub(r"^\s*[-*·•]\s*", "", ln).strip()
                   for ln in body.split("\n") if re.match(r"^\s*[-*·•]", ln)]
        hook_src = paras[0] if paras else ""
        hook = _clip_sent(re.split(r"[。！？!?\n]", hook_src, maxsplit=1)[0], 46)
        what = _clip_sent(paras[1] if len(paras) > 1 else hook_src, 140)
        free_src = next((p for p in paras[1:]
                         if any(k in p for k in ("免费", "开源", "下载", "源码"))),
                        paras[2] if len(paras) > 2 else what)
        free = _clip_sent(free_src, 140)
        why = (bullets[:4] or [_clip_sent(p, 62) for p in paras[3:]]
               or [_clip_sent(what, 62)])[:4]
        how = _clip_sent(paras[-1] if len(paras) > 2 else "", 140)
        return {"name": c.get("name") or c.get("id") or "",
                "hook": hook, "what": what, "free": free,
                "why": why, "how": how}

    lead = clean("\n".join(sections.get("_lead", [])))
    lead_paras = [p.strip() for p in re.split(r"\n\s*\n", lead) if p.strip()]
    hook_src = next((p for p in lead_paras if "栏目" not in p),
                    lead_paras[0] if lead_paras else "")
    hook = _clip_sent(re.split(r"[。！？!?\n]", hook_src, maxsplit=1)[0], 46)

    def first_para(text, limit=140):
        p = re.split(r"\n\s*\n", text)[0] if text else ""
        return _clip_sent(p.replace("\n", " "), limit)

    what = first_para(section("它是什么") or
                      (lead_paras[-1] if lead_paras else ""))
    free_raw = section("免费到什么程度", "免费") or what
    free_lines = [re.sub(r"^\s*[-*·•]\s*", "", ln).strip()
                  for ln in free_raw.split("\n")
                  if re.match(r"^\s*[-*·•]", ln)]
    free = _clip_sent(free_lines[0] if free_lines else
                      first_para(free_raw, 100), 140)
    why_raw = section("值得抄", "为什么", "实现", "玩法") or what
    why_bullets, why_paras = [], []
    for ln in why_raw.split("\n"):
        if re.match(r"^\s*[-*·•]", ln):
            why_bullets.append(_clip_sent(re.sub(r"^\s*[-*·•]\s*", "", ln), 62))
        elif ln.strip():
            why_paras.append(ln.strip())
    why = (why_bullets or [_clip_sent(p, 62) for p in why_paras] or
           [_clip_sent(what, 62)])[:4]
    how = first_para(section("怎么上手", "上手", "构建", "仓库长什么样",
                             "怎么玩") or why_raw, 140)
    return {"name": c.get("name") or c.get("id") or "",
            "hook": hook, "what": what, "free": free,
            "why": why, "how": how}


def _game_cover_data_uri(c):
    """第一张卡嵌该期游戏专属画面（红线 #38：不许通用几何占位图）。"""
    p = c.get("game_cover") or ""
    if not p or not os.path.isfile(p):
        return ""
    import base64 as _b64
    raw = open(p, "rb").read()
    if len(raw) > 900 * 1024:                  # 卡片 HTML 走 data: URL，先缩再嵌
        import tempfile
        from _oneoff.scale_preview import scale
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tp = tf.name
        try:
            scale(p, tp, 720)
            raw = open(tp, "rb").read()
        finally:
            os.remove(tp)
    if len(raw) > 1200 * 1024:
        return ""
    mime = "image/jpeg" if p.lower().endswith(".jpg") else "image/png"
    return "data:%s;base64," % mime + _b64.b64encode(raw).decode("ascii")


def _game_card_html(c, page, total):
    """游戏稿卡片：与 AI case 同一外壳/尺寸/视觉，栏目改为游戏语义。"""
    _base, _band, ac = wp._cover_theme(c.get("id", ""), "xhs")
    f = _game_card_fields(c)
    page_no = "%02d / %02d" % (page, total)
    head = ('<div class="hd"><div class="brand"><span class="sq"></span>拆解海外'
            '</div><div class="pg">%s</div></div>' % esc(page_no))
    kicker = "OPEN SOURCE GAME · 游戏厅"
    if page == 1:
        shot = _game_cover_data_uri(c)
        img = ('<img class="shot" src="%s">' % shot) if shot else ""
        body = (
            '<div class="body"><div class="kicker" style="color:%s">%s</div>'
            '<div class="name fit">%s</div>'
            '<div class="one fit">%s</div>%s</div>'
            '<div class="swipe">👉 右滑看完整拆解</div>'
            % (ac, esc(kicker), esc(f["name"]), esc(f["hook"]), img))
    elif page == 2:
        body = (
            '<div class="h2" style="color:%s">它是什么</div>'
            '<div class="blk fit"><div class="para">%s</div></div>'
            '<div class="h2" style="color:%s">免费到什么程度</div>'
            '<div class="blk fit"><div class="para">%s</div></div>'
            % (ac, esc(f["what"]), ac, esc(f["free"])))
    elif page == 3:
        body = ('<div class="h2" style="color:%s">为什么值得玩</div>'
                '<div class="blk fit grow"><div class="inner">%s</div></div>'
                % (ac, _bullets(f["why"])))
    elif page == 4:
        how = f["how"] or "看源码、跑本地构建，按项目文档上手。"
        body = ('<div class="h2" style="color:%s">怎么上手</div>'
                '<div class="blk fit grow"><div class="inner">'
                '<div class="para">%s</div></div></div>' % (ac, esc(how)))
    else:
        body = (
            '<div class="h2" style="color:%s">这期速览</div>'
            '<div class="blk fit grow"><div class="inner">%s</div></div>'
            % (ac, _bullets([f["hook"], f["what"][:120], f["free"][:120]])))
    tail = ('<div class="foot">关注看更多开源游戏拆解</div>'
            if page == total else "")
    return _card_shell(c, head, body, tail, ac)


GROW_JS = (
    "(function(){var chg=0;"
    "[].slice.call(document.querySelectorAll('.blk.grow')).forEach(function(e){"
    "var inner=e.querySelector('.inner');if(!inner)return;"
    "var guard=0;"
    "while(inner.offsetHeight*1.12<e.clientHeight&&guard<8){"
    "var fs=parseFloat(getComputedStyle(e).fontSize);"
    "e.style.fontSize=fs*1.1+'px';guard++;chg++;}"
    "while(inner.offsetHeight>e.clientHeight+1&&guard<14){"
    "var fs=parseFloat(getComputedStyle(e).fontSize);"
    "var nf=Math.max(24,fs*0.94);"
    "if(nf>=fs-0.01)break;"
    "e.style.fontSize=nf+'px';guard++;chg++;}});"
    "return JSON.stringify({n:chg});})()")

AUTOFIT_JS = (
    "(function(){var chg=0;"
    "[].slice.call(document.querySelectorAll('.fit')).forEach(function(e){"
    "var guard=0;"
    "while((e.scrollHeight>e.clientHeight+1||e.scrollWidth>e.clientWidth+1)"
    "&&guard<14){var fs=parseFloat(getComputedStyle(e).fontSize);"
    "var nf=Math.max(15,fs*0.94);"
    "if(nf>=fs-0.01)break;"
    "e.style.fontSize=nf+'px';guard++;chg++;}});"
    "return JSON.stringify({n:chg});})()")


def case_page_html(c, cards=5):
    """一条案例的全部卡片拼进一个页面（每张占一个 1080x1440 slot）。

    一次 new_target/连接/收敛，5 次 clip 截图 —— 比每卡开一个 tab 快一个
    数量级（单 tab 路线实测 5 卡要 1m46s，大头在连接与上下文收集）。
    """
    docs = [card_html(c, p, cards) for p in range(1, cards + 1)]
    css = docs[0].split("<style>")[1].split("</style>")[0]
    slots = "".join(
        '<div class="slot">%s</div>'
        % d.split("<body>")[1].split("</body>")[0] for d in docs)
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>'
        + css +
        "body{width:%(W)dpx;height:%(H)dpx;}"
        ".slot{width:%(W)dpx;height:%(Hh)dpx;position:relative;overflow:hidden;}"
        "</style></head><body>%(SLOT)s</body></html>"
        % {"W": CARD_W, "H": CARD_H * cards, "Hh": CARD_H, "SLOT": slots})


def render_case_pngs(port, c, out_dir, cards=5):
    """渲染一条案例的全部卡片 PNG，返回成功文件名列表。"""
    html = case_page_html(c, cards)
    data_url = "data:text/html;charset=utf-8;base64," + base64.b64encode(
        html.encode("utf-8")).decode("ascii")
    tid = None
    sub = None
    browser = None          # 🚨 必须先初始化：wp.CDP(port) 抛异常时 finally
                            #    里 `browser is not None` 会 UnboundLocalError，
                            #    把真正的连接错误吞掉（2026-12-19 实测）
    done = []
    try:
        browser = wp.CDP(port)
        tid = browser.new_target(data_url)["id"]
        sub = wp.CDP(port)
        sub.connect_target(tid)
        # 关键：把视口钉死成画布尺寸。headless 默认视口 ~764x485，
        # Page.captureScreenshot 的 clip 不会按 clip 尺寸重排布局，
        # 不 override 的话卡片会按小视口塌陷（实测 2026-09-25）。
        # dsf 固定 1，放大倍数交给 clip.scale（两个会叠乘）。
        sub.send("Emulation.setDeviceMetricsOverride",
                 {"width": CARD_W, "height": CARD_H, "deviceScaleFactor": 1,
                  "mobile": False})
        time.sleep(1.0)
        # 收敛循环全部放进一次 JS 同步执行（样式改动后读 getComputedStyle
        # 会强制同步重排，纯 JS 内循环即可收敛）。每轮 eval 都带
        # refresh_context 会触发 wp 的上下文收集（实测单卡要 30 秒+），
        # 这里只在第一次拿上下文，后续复用。
        sub.eval(GROW_JS, refresh_context=True)
        sub.eval(AUTOFIT_JS)
        for p in range(1, cards + 1):
            r = sub.send("Page.captureScreenshot", {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {"x": 0, "y": (p - 1) * CARD_H, "width": CARD_W,
                         "height": CARD_H, "scale": 2}})
            data = (r.get("result") or {}).get("data", "")
            if not data:
                print("  [warn] %s 卡片 %d 截图失败" % (c["id"], p))
                continue
            fn = "card-%d.png" % p
            with open(os.path.join(out_dir, fn), "wb") as f:
                f.write(base64.b64decode(data))
            done.append(fn)
        return done
    finally:
        if tid and browser is not None:
            try:
                browser.close_target(tid)
            except Exception:
                pass
        for conn in (sub, browser):
            if conn is not None and getattr(conn, "bws", None) is not None:
                try:
                    conn.bws.close()
                except Exception:
                    pass


def build_case(port, c, cards=5, used=None):
    if c.get("game"):
        return build_game_case(c, port, used)  # 游戏稿：文案游戏仓直读，卡片同管线
    cid = c["id"]
    d = os.path.join(OUT, cid)
    os.makedirs(d, exist_ok=True)
    note = build_note(c, used)
    if used is not None:
        used.add(note["title"])
    # 合规预检（2026-10-01）。卡片文字也要进检查范围 —— voklit 就是
    # 「正文改干净了但卡片还印着违规措辞」这一路栽的。
    note["_cards_text"] = cards_text(c)
    hits = xhs_compliance(note)
    note.pop("_cards_text", None)
    if hits:
        print("  [合规警告] %s 命中 %d 条：" % (cid, len(hits)))
        for cat, w, frag in hits[:8]:
            print("    - [%s] %s← %s" % (cat, w, frag.replace("\n", " ")))
        print("    ⚠ 小红书对通信资源/引流/灰产是**禁售类目**，改措辞救不回来。")
        print("    ⚠ 处置：换平台（公众号/B站可发），或整体改写意图。")
    note["images"] = render_case_pngs(port, c, d, cards)
    with open(os.path.join(d, "note.md"), "w", encoding="utf-8") as f:
        f.write(note["title"] + "\n\n" + note["body"] + "\n")
    with open(os.path.join(d, "note.json"), "w", encoding="utf-8") as f:
        json.dump(note, f, ensure_ascii=False, indent=2)
    return note


# ---- preview ---------------------------------------------------------------

def cmd_preview(_args):
    cases = load_cases()
    rows = []
    for c in cases:
        d = os.path.join(OUT, c["id"])
        nj = os.path.join(d, "note.json")
        if not os.path.isfile(nj):
            continue
        note = json.load(open(nj, encoding="utf-8"))
        imgs = "".join(
            '<figure><img loading="lazy" src="%s/%s">'
            '<figcaption>%s · %02d/%02d</figcaption></figure>'
            % (c["id"], fn, esc(c["name"]), i + 1, len(note["images"]))
            for i, fn in enumerate(note["images"]))
        rows.append(
            '<section><h2>%s <small>%s</small></h2>'
            '<div class="meta">标题（%d 字）：%s</div>'
            '<pre>%s</pre><div class="row">%s</div></section>'
            % (esc(c["name"]), esc(c["id"]), len(note["title"]),
               esc(note["title"]), esc(note["body"]), imgs))
    html = (
        '<!doctype html><html lang="zh"><head><meta charset="utf-8">'
        "<title>小红书笔记预览 · 拆解海外</title><style>"
        "body{font-family:'PingFang SC','Microsoft YaHei',sans-serif;"
        "background:#f2efe9;margin:0;padding:32px;color:#26221c;}"
        "h1{font-size:26px;}h2{font-size:20px;margin:0 0 12px;}"
        "section{background:#fffdf9;border-radius:16px;padding:24px;"
        "margin-bottom:28px;border:1px solid #e8e1d5;}"
        "small{color:#8a8072;font-weight:400;}"
        ".meta{font-size:14px;color:#5c554a;margin-bottom:8px;}"
        "pre{white-space:pre-wrap;font:14px/1.7 inherit;background:#f6f3ee;"
        "padding:16px;border-radius:12px;max-width:640px;}"
        ".row{display:flex;gap:16px;flex-wrap:wrap;}"
        "figure{margin:12px 0 0;}"
        "img{width:216px;border-radius:12px;border:1px solid #e8e1d5;"
        "display:block;}"
        "figcaption{font-size:12px;color:#8a8072;margin-top:4px;}"
        "</style></head><body><h1>小红书笔记预览（%d 条）</h1>%s</body></html>"
        % (len(rows), "".join(rows)))
    path = os.path.join(OUT, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print("preview ->", path)


# ---- publish（实验性）-------------------------------------------------------

PUB_URL = "https://creator.xiaohongshu.com/publish/publish?source=official"
DRAFT_URL = "https://creator.xiaohongshu.com/publish/publish?target=draft"
# 发布后回读用：已发布笔记列表（草稿发完不在草稿箱了，只能来这儿找）
NOTE_MANAGER_URL = "https://creator.xiaohongshu.com/new/note-manager"

# 2026-09-25 实测 DOM（小红书 creator 网页版，图文流程）：
#   默认停在「上传视频」tab，必须先切到「上传图文」才会出现编辑表单；
#   表单 = 标题 input.d-text[placeholder*="标题"] + 正文 .tiptap.ProseMirror
#   图文的 file input 在 .img-list 里（别抓到视频区的那个）。
# 注意：这三个字符串会被插进 JS，里面的引号必须用单引号，
# 否则和外层双引号撞车 → querySelector 抛错 → eval 返回 None（2026-09-25 实测）。
SEL_TITLE = "input.d-text[placeholder*='标题']"
SEL_BODY = ".tiptap.ProseMirror[contenteditable='true']"
SEL_FILE = '.img-list input[type=file]'
SEL_FILE_ANY = 'input[type=file]'   # 图文页刚切开时还没有 .img-list
SEL_IMG = '.img-list img'


def _js_original(state=True):
    """勾/取消「原创声明」。返回当前是否勾选、是否点了一下。"""
    return """(function(){
  var want = %s;
  var box = document.querySelector('.original-wrapper');
  if (!box) return JSON.stringify({ok:false, why:'no_original_block'});
  var sw = box.querySelector('.d-switch');
  var cb = box.querySelector('input[type=checkbox]');
  var on = !!(sw && sw.classList.contains('d-checked')) ||
           (sw && /checked/.test(String(sw.className))) ||
           !!(cb && cb.checked);
  if (on === want) return JSON.stringify({ok:true, on:on, clicked:false});
  (sw || cb).click();
  return JSON.stringify({ok:true, on:on, clicked:true});
})()""" % ("true" if state else "false")


def _js_original_agree():
    """原创声明须知弹窗：勾「我已阅读并同意」，并回报确认按钮是否可点。"""
    return """(function(){
  var wrap = [].slice.call(document.querySelectorAll('.d-checkbox'))
    .filter(function(e){
      return (e.innerText||'').indexOf('我已阅读并同意') >= 0; })[0];
  if (!wrap) return JSON.stringify({ok:false, why:'no_dialog'});
  var box = wrap.querySelector('input[type=checkbox]');
  if (box && !box.checked) { wrap.click(); }
  return JSON.stringify({ok:true, checked: !!(box && box.checked)});
})()"""


def _js_original_confirm():
    """点须知弹窗里的「声明原创」（勾了同意才会 enabled）。"""
    return """(function(){
  var btn = [].slice.call(document.querySelectorAll('button'))
    .filter(function(b){ return (b.innerText||'').trim() === '声明原创'; })[0];
  if (!btn) return JSON.stringify({ok:false, why:'no_btn'});
  if (btn.classList.contains('disabled') || btn.disabled) {
    return JSON.stringify({ok:false, why:'disabled'});
  }
  btn.click();
  return JSON.stringify({ok:true, clicked:true});
})()"""


def _js_trim_tail_jing():
    """删掉正文末尾多余的裸 #（自动加话题失败时会在正文留下尾巴）。"""
    return """(function(){
  var ed = document.querySelector('.tiptap.ProseMirror[contenteditable="true"]');
  if (!ed) return JSON.stringify({ok:false, why:'no_editor'});
  var t = ed.innerText || '';
  if (!/[#＃]\\s*$/.test(t)) return JSON.stringify({ok:true, trimmed:0});
  ed.focus();
  var n = 0;
  // 退格把尾巴清干净（ProseMirror 认真实键盘事件）
  while (n < 30 && /[#＃]\\s*$/.test(ed.innerText || '')) {
    document.execCommand('delete');
    n++;
  }
  return JSON.stringify({ok:true, trimmed:n, tail:(ed.innerText||'').slice(-20)});
})()"""


def _js_switch_photo_tab():
    """点「上传图文」tab；已经图文就什么都不做。"""
    # 进了编辑器视图后 .creator-tab 会整个消失，所以先看有没有编辑区。
    return """(function(){
  if ((document.querySelector('.edit-container') ||
       document.querySelector('.tiptap')) &&
      location.href.indexOf('target=image') >= 0) {
    return JSON.stringify({ok:true, active:true, editor:true, url:location.href});
  }
  var act = document.querySelector('.creator-tab.active');
  if (act && (act.innerText||'').trim() === '上传图文') {
    return JSON.stringify({ok:true, active:true, url:location.href});
  }
  var el = [].slice.call(document.querySelectorAll('.creator-tab'))
    .filter(function(e){ return (e.innerText||'').trim() === '上传图文'; })[0];
  if (!el) return JSON.stringify({ok:false, why:'no_tab'});
  el.click();
  return JSON.stringify({ok:true, active:false, url:location.href});
})()"""


def _js_fill_title(title):
    """标题：input 走原生 value setter + input 事件（Vue 能收到）。"""
    return ("""(function(){
  var ti = document.querySelector("%s");
  if (!ti) return JSON.stringify({ok:false, why:'no_title_el'});
  var s = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype, 'value');
  s.set.call(ti, %s);
  ti.dispatchEvent(new Event('input', {bubbles:true}));
  return JSON.stringify({ok:true, len:ti.value.length});
})()""" % (SEL_TITLE, json.dumps(title, ensure_ascii=False)))


def _js_fill_body(body):
    """正文：tiptap/ProseMirror 不吃原生 value setter，按段 insertText。"""
    lines = [l for l in body.split("\n")]
    return ("""(function(){
  var ed = document.querySelector("%s");
  if (!ed) return JSON.stringify({ok:false, why:'no_editor'});
  ed.focus();
  var lines = %s, ok = 0;
  for (var i = 0; i < lines.length; i++) {
    try {
      document.execCommand('insertText', false,
        lines[i] + (i < lines.length - 1 ? '\\n' : ''));
      ok++;
    } catch (e) {}
  }
  ed.dispatchEvent(new Event('input', {bubbles:true}));
  return JSON.stringify({ok:true, lines:lines.length, inserted:ok,
                         len:(ed.innerText||'').length});
})()""" % (SEL_BODY, json.dumps(lines, ensure_ascii=False)))


def _js_open_topic():
    """点编辑区「话题」按钮，打开话题选择浮层。"""
    return """(function(){
  var btns = [].slice.call(
    document.querySelectorAll('.contentBtn, .edit-btn'));
  var b = btns.filter(function(e){
    return (e.innerText||'').trim() === '话题'; })[0];
  if (!b) return JSON.stringify({ok:false, why:'no_topic_btn'});
  b.click();
  return JSON.stringify({ok:true});
})()"""


def _js_topic_type(tag):
    """在话题浮层输入框里敲 #标签（焦点已在浮层里时应直接生效）。"""
    return ("""(function(){
  var sel = document.querySelector('.d-select-input-filter input, .d-select-input-filter textarea');
  if (!sel) return JSON.stringify({ok:false, why:'no_topic_input'});
  sel.focus();
  try { document.execCommand('insertText', false, %s); } catch (e) {}
  sel.dispatchEvent(new Event('input', {bubbles:true}));
  return JSON.stringify({ok:true, len:(sel.value||'').length});
})()""" % json.dumps("#" + tag.lstrip("#"), ensure_ascii=False))


def _js_topic_pick():
    """回车后选第一个候选话题，然后关掉浮层。"""
    return """(function(){
  var item = document.querySelector('.d-select-item, .d-select-option, '
    + 'li[class*=d-select]');
  if (item) { item.click(); return JSON.stringify({ok:true, picked:true}); }
  return JSON.stringify({ok:false, why:'no_candidate'});
})()"""


def _wait(sub, js, want, tries=30, gap=1.0, label=""):
    for _ in range(tries):
        try:
            r = sub.eval(js)
            if want(r):
                return r
        except Exception:
            pass
        time.sleep(gap)
    return None


HOME_URL = "https://creator.xiaohongshu.com/new/home"

# 创作者中心首页的暂存提示（2026-09-26 实测版式）：
# 侧边栏改版后顶部「草稿箱(N)」没了，首页会显示「草稿箱中有未发布的作品」。
_JS_DRAFT_SIGNAL = (
    "(function(){var t=document.body.innerText||'';"
    "var m=t.match(/草稿箱\\((\\d+)\\)/);"
    "return {hint:t.indexOf('草稿箱中有未发布的作品')>=0,"
    "n:m?parseInt(m[1],10):-1};})()"
)


def _draft_signal(sub):
    """返回 {'hint':bool,'n':int}；eval 有时给对象有时给 JSON 字符串，都兜住。"""
    try:
        v = sub.eval(_JS_DRAFT_SIGNAL, refresh_context=True)
    except Exception:
        return None
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return None
    return None


def _save_draft(sub, note):
    """把当前编辑内容存成草稿。

    实测（2026-09-26）：小红书图文发布页**没有「存草稿」按钮**，底部只有
    红色「发布」；唯一办法是**离开编辑页**，小红书会自动把当前内容暂存到
    本地草稿箱（顶部「草稿箱(N)」计数 +1 即暂存成功）。

    所以这里主动 navigate 到创作中心首页，再回读计数验证。
    返回 (是否成功, 计数)。
    """
    before = _draft_signal(sub) or {}
    try:
        sub.send("Page.navigate", {"url": HOME_URL})
    except Exception as e:
        print("[warn] 导航离开失败：%s" % e)
        return False, before
    # 原固定 sleep(1.2)×10：等 URL 真的离开发布页即继续（最坏上限仍 12s）
    left = W.wait_until(
        lambda: "publish/publish" not in str(sub.eval("location.href") or ""),
        12.0, gap=0.25)[0]
    # 导航换了 JS context，这里每次都要带 refresh_context（否则拿的是
    # 已销毁的旧 context，会一直重试）。自动暂存有几秒延迟，轮询几轮。
    # ⚠ 判据必须是**计数增长**（2026-10-21 修）：此前只看「n>0 或有 hint」，
    #    而本号草稿箱常态 40+ 条 ⇒ 恒真 —— 图没传上/暂存没触发也记成功，
    #    mark_drafted 一写，这条就永远不再发了。docstring 里「计数 +1 即
    #    暂存成功」才是设计判据，代码却退化成了全局信号。
    bn = before.get("n") if isinstance(before.get("n"), int) else None

    def _saved_now():
        s = _draft_signal(sub)
        if not s:
            return ""
        n = s.get("n") if isinstance(s.get("n"), int) else None
        if (n is not None and bn is not None and n > bn) or \
                (s.get("hint") and not before.get("hint")):
            return s
        return ""
    # 原固定 sleep(1.5)×8：计数真增长/提示出现即返回（最坏上限仍 12s）
    s, _w = W.wait_value(_saved_now, 12.0, gap=0.35)
    if s:
        n = s.get("n") if isinstance(s.get("n"), int) else None
        print("  ✅ 已存草稿（草稿箱计数 %s → %s）" % (bn, n))
        return True, s
    print("[warn] 离开编辑页后没确认到草稿箱计数增长%s，请去草稿箱核对：《%s》"
          % ("" if left else "（页面没真的离开）", note["title"]))
    return False, before


def cmd_publish(args):
    # 没写 --case 就走「发最近的没发过的」：默认 1 条（--near 3 = 3 条）
    if not getattr(args, "case", None):
        return _publish_batch(args)
    c = find_case_fuzzy(args.case)
    d = os.path.join(OUT, c["id"])
    nj = os.path.join(d, "note.json")
    # 没生成过卡片就现造一张（2026-10-21 修）：此处此前是 raise
    # SystemExit —— 紧跟其后的 build_case 成了死代码，与 docstring
    # 「缺卡片的案例会在发之前现造」相反，--case 指定未 build 案例直接崩。
    if not os.path.isfile(nj):
        build_case(BUILD_PORT, c)
    note = json.load(open(nj, encoding="utf-8"))
    # 发布前硬闸（2026-11-02）：正文/标题里不许出现自家站点导流或索引站口气。
    # 头条 11-02 22:26 起因「包含营销推广类信息」被禁言 30 天；小红书对站外引流的处置更狠
    # （限推荐 + 搜索降权），所以宁可发不出去，也不能带出去。
    _lh.assert_clean(json.dumps(note, ensure_ascii=False), "小红书稿 %s" % c["id"])
    # 🚨 平台形态硬闸（2026-12-26 事故固化）：正文 ≤1000 字（禁套 2000+ 厚稿扩写）、
    #   卡片非纯色且同篇尺寸一致（禁通用截图覆盖专门卡片）。
    bad = PSG.guard_xhs_pack(note, d)
    if bad:
        raise SystemExit("⛔ 小红书形态闸 %s：%s" % (bad["rule"], bad["detail"]))
    if not _port_up(PUB_PORT):
        raise SystemExit(
            "没找到 %d 调试 Chrome。先起：\n"
            '  "C:/Program Files/Google/Chrome/Application/chrome.exe" '
            "--remote-debugging-port=9222 "
            '--user-data-dir="C:\\Users\\DELL\\chrome-debug-profile" '
            "--no-first-run --no-default-browser-check --remote-allow-origins=* "
            "\n然后人工登录 creator.xiaohongshu.com 一次。" % PUB_PORT)
    cdp = wp.CDP(PUB_PORT)
    # 上一轮被 kill/超时打断时留下的编辑器页还在后台跑自动保存定时器，
    # 会不断把空白笔记存成「暂无笔记标题」。开跑先收尸（2026-11-02）。
    reap_editors()

    # ---- 远端草稿箱查重（2026-11-02）----
    # 幂等从此是「本地台账 OR 远端草稿箱」两条腿。命中就停：让调用方去发
    # 那条现成的（send-draft），而不是在 40+ 条的箱子里再叠一条同标题的。
    if not getattr(args, "force_dup", False):
        dups = remote_dup_titles()
        if dups is not None:
            want = norm_title(note.get("title") or "")
            if want and want in dups:
                raise SystemExit(
                    "草稿箱里已有同标题草稿《%s》，不重复新建。\n"
                    "  · 直接发那条：python scripts/xhs_publish.py send-draft --case %s\n"
                    "  · 确实要再存一份：加 --force-dup" % (note.get("title"), c["id"]))

    # 2026-11-03 修「未连接页面 target」（当天 upvoty/chessigma 各断一次）：
    # /json 里还有 iframe/service_worker 等无 webSocketDebuggerUrl 的 target，
    # 只按 URL 匹配会抓到；且 connect_target 失败只返回 False，原来没接
    # 返回值，炸点被推迟到第一次 eval。现在：限定 type=page、连接失败就
    # 关掉僵尸页重开新页，再失败才报错。
    sub = wp.CDP(PUB_PORT)
    pages = [t for t in cdp.list_targets()
             if t.get("type") == "page"
             and "creator.xiaohongshu.com" in (t.get("url") or "")]
    tid = pages[0]["id"] if pages else None
    if tid and sub.connect_target(tid):
        print("复用已开的 creator 页")
    else:
        if tid:
            try:
                cdp.close_target(tid)          # 僵尸/死页先关
            except Exception:                  # noqa: BLE001
                pass
        tid = cdp.new_target(PUB_URL)["id"]
        # 原固定 sleep(4)：connect_target 自己会重试等 target 可连（≤5s），
        # 连上后条件等待页面加载到 creator 域（最坏仍记 4s，就绪即继续）
        if not sub.connect_target(tid):
            raise SystemExit("[err] 新开 creator 页也连不上，去浏览器看一眼")
        W.wait_js(sub, "(document.readyState==='complete' && "
                       "(location.href||'').indexOf('creator.xiaohongshu.com')>=0)",
                  4.0, gap=0.2)
    # 收尾必须关掉自己这个编辑器页（--keep 除外）。编辑器活着 = 自动保存定时器
    # 活着；而发布成功后页面会回到**空白新建态**，那条空白就成了草稿箱里新冒出来
    # 的「暂无笔记标题」（2026-11-02 复盘）。atexit 能盖住 SystemExit 退出路径。
    if not getattr(args, "keep", False):
        import atexit
        atexit.register(lambda: cdp.close_target(tid))
    # 2026-10-28 修：headless 不传 --window-size 时视口只有 784x449，底部
    # 「发布」按钮按 viewport 比例坐标点击会落空（实测连炸两次 rc=2：
    # 点击无反应、30s 不跳 success，草稿仍留在 IndexedDB）。与 _draft_cdp
    # 同款：把视口钉到 1440x900，比例坐标才落回真实按钮（有头模式
    # 1918x908 实测一次点中）。必须在导航前设，布局按宽视口渲染。
    try:
        sub.send("Emulation.setDeviceMetricsOverride",
                 {"width": 1440, "height": 900, "deviceScaleFactor": 1,
                  "mobile": False})
    except Exception as e:                                # noqa: BLE001
        print("[warn] setDeviceMetricsOverride 失败：%s" % str(e)[:80])
    url = sub.eval("location.href")
    if "publish" not in url:
        sub.send("Page.navigate", {"url": PUB_URL})
        # 原固定 sleep(4)：等导航到发布页就绪（最坏仍 4s）
        W.wait_js(sub, "(document.readyState==='complete' && "
                       "(location.href||'').indexOf('publish')>=0)",
                  4.0, gap=0.2)
        url = sub.eval("location.href")
    if "login" in url or "passport" in url:
        raise SystemExit("该 Chrome 还没登录小红书，请先人工登录后再跑 publish。")

    # 默认重新导航到发布页：编辑区的图/字都只是本地状态，留着只会越叠越多。
    # 想接着上一次的编辑继续，加 --keep。
    if not getattr(args, "keep", False):
        sub.send("Page.navigate", {"url": PUB_URL})
        # 原固定 sleep(6)：等导航到发布页 DOM 就绪即继续（最坏仍 6s）
        W.wait_js(sub, "(document.readyState==='complete' && "
                       "(location.href||'').indexOf('publish')>=0)",
                  6.0, gap=0.2)
    _T0 = time.time()
    print("  [%.0fs] 页面已就绪" % (time.time() - _T0))

    # ---- 1) 切到「上传图文」tab（默认停在视频 tab，没有编辑表单）----
    # 页面是异步挂载的：navigate 完直接找 tab 会偶发失败，
    # 这里先等 .creator-tab 出现再切，并允许点完再复查几轮。
    # 轮询粒度 1.0s → 0.3s（总预算 25s 不变：84×0.3≈25.2s）
    if _wait(sub, "document.querySelectorAll('.creator-tab').length",
             lambda v: int(v or 0) > 0, tries=84, gap=0.3) is None:
        raise SystemExit(
            "[err] 发布页 25 秒都没渲染出 tab，检查网络或登录态。")
    r = {}
    # 原固定 sleep(2)×6：tab 可点即切（总预算 12s 不变）
    _end = time.time() + 12.0
    while True:
        try:
            r = json.loads(sub.eval(_js_switch_photo_tab(), refresh_context=True))
        except Exception:                             # noqa: BLE001
            r = {}
        if r.get("ok") or time.time() >= _end:
            break
        time.sleep(0.25)
    if not r.get("ok"):
        raise SystemExit("[err] 找不到「上传图文」tab：%s" % r)
    # 切 tab 后 DOM 是异步替换的；注意 .img-list 是「传了图之后」才出现的，
    # 所以这里只能等裸的 input[type=file]（2026-09-25 实测）。
    # 轮询粒度 1.0s → 0.3s（总预算 20s 不变：66×0.3≈19.8s）
    if _wait(sub, "document.querySelectorAll('%s').length" % SEL_FILE_ANY,
             lambda v: int(v or 0) > 0, tries=66, gap=0.3) is None:
        raise SystemExit(
            "[err] 切到图文 tab 后 20 秒仍没有 file input，页面结构可能又变了。")

    # ---- 2) 逐张传图（图文的 file input 在 .img-list 下）----
    for fn in note["images"]:
        p = os.path.abspath(os.path.join(d, fn))
        q = sub.send("DOM.getDocument", {"depth": 0})
        root = (q.get("result") or {}).get("root", {}).get("nodeId")
        n = sub.send("DOM.querySelector",
                     {"nodeId": root, "selector": SEL_FILE})
        nid = (n.get("result") or {}).get("nodeId")
        if not nid:      # 还没传过图 → 用裸 input
            n = sub.send("DOM.querySelector",
                         {"nodeId": root, "selector": SEL_FILE_ANY})
            nid = (n.get("result") or {}).get("nodeId")
        if not nid:
            print("[warn] 没找到图文 file input，跳过 %s（请手动传）" % fn)
            continue
        before = int(sub.eval("document.querySelectorAll('%s').length" % SEL_IMG)
                     or 0)
        sub.send("DOM.setFileInputFiles", {"nodeId": nid, "files": [p]})
        got = _wait(
            sub, "document.querySelectorAll('%s').length" % SEL_IMG,
            lambda v, b=before: (int(v or 0) > b), tries=150, gap=0.3)
        if got is None:
            print("[warn] %s 上传没被识别（列表没增加），可能要手动传" % fn)
        else:
            print("  图片已加：%s（第 %s/%s 张）"
                  % (fn, int(got or 0), len(note["images"])))

    # ---- 3) 等编辑表单出现 ----
    if _wait(sub, "!!document.querySelector('.edit-container')",
             lambda v: v and v != "false", tries=100, gap=0.3) is None:
        raise SystemExit(
            "[err] 等了 30 秒编辑表单还没出来。图传完没？去浏览器里看一眼。")

    # ---- 4) 标题 / 正文 ----
    r = json.loads(sub.eval(_js_fill_title(note["title"])))
    if not r.get("ok"):
        print("[warn] 标题没填上：%s。请到浏览器里手动填。" % r)
    r = json.loads(sub.eval(_js_fill_body(note["body"])))
    if not r.get("ok"):
        print("[warn] 正文没填上：%s。请到浏览器里手动填。" % r)
    else:
        print("  正文已填：%s 行，编辑器内 %s 字" % (r.get("inserted"),
                                                    r.get("len")))

    # ---- 5) 话题（默认尝试自动加，失败只提示，不阻断）----
    # 话题保持默认关闭：话题浮层的候选选择器目前对不上，硬试会在正文末尾
    # 留下孤立 #（实测出现过「#SaaS#」）。正文末尾本来就带同名 #标签，够了。
    tags = note.get("tags") or []
    if tags and getattr(args, "tags", False):
        sub.eval(_js_open_topic())
        time.sleep(1.5)
        for tag in tags:
            if "#" not in tag:
                tag = "#" + tag.lstrip("#")
            r = json.loads(sub.eval(_js_topic_type(tag.lstrip("#"))))
            if not r.get("ok"):
                print("[warn] 话题框没打开，%s 请手加（正文里已带同名 #）" % tag)
                break
            time.sleep(1.2)
            # 发真实回车（ProseMirror 只认 keydown，合成 KeyboardEvent 不稳）
            for typ, extra in (("keyDown", {"text": "\r", "nativeVirtualKeyCode": 13}),
                               ("keyUp", {})):
                sub.send("Input.dispatchKeyEvent",
                         dict({"type": typ, "key": "Enter", "code": "Enter",
                               "windowsVirtualKeyCode": 13}, **extra))
            time.sleep(1.2)
            p = json.loads(sub.eval(_js_topic_pick()))
            if not p.get("ok"):
                print("[warn] %s 没有候选，跳过" % tag)
            time.sleep(0.8)
        try:
            sub.send("Input.dispatchKeyEvent",
                     {"type": "keyDown", "key": "Escape",
                      "code": "Escape", "windowsVirtualKeyCode": 27})
            sub.send("Input.dispatchKeyEvent", {"type": "keyUp",
                                                "key": "Escape",
                                                "code": "Escape",
                                                "windowsVirtualKeyCode": 27})
        except Exception:
            pass

    # ---- 5.5) 清尾巴 + 勾选「原创声明」（默认开，--no-original 才不勾）----
    sub.eval(_js_trim_tail_jing(), refresh_context=True)
    _wait(sub, "document.querySelectorAll('.original-wrapper').length",
          lambda v: int(v or 0) > 0, tries=15, gap=1.0)
    want = not getattr(args, "no_original", False)
    o = {}
    for _ in range(5):
        o = json.loads(sub.eval(_js_original(want)))
        if o.get("on") is want:
            break
        # 勾开会弹出《原创声明须知》：要勾同意再点「声明原创」才算数
        a = json.loads(sub.eval(_js_original_agree(), refresh_context=True))
        if a.get("ok"):
            time.sleep(1.0)
            c2 = json.loads(sub.eval(_js_original_confirm()))
            if c2.get("ok"):
                print("  原创声明：已签署须知")
            else:
                print("[warn] 原创须知没确认：%s" % c2)
        time.sleep(1.5)
    if o.get("on") is want:
        print("  原创声明：%s%s" % ("已勾选" if want else "未勾选（按参数要求）",
                                    "" if not o.get("clicked") else "（本次点开的）"))
    else:
        print("[warn] 「原创声明」没勾上：%s —— 请在浏览器里手动处理。" % o)

    # ---- 6) 提交 ----
    if args.dry:
        print("DRY：标题/正文/图片/话题都已就位，未点任何按钮。"
              "请到浏览器里检查（标签页已给你留在最前）。")
        return
    if not args.yes:
        # 页面没有「存草稿」按钮：离开编辑页小红书会自动暂存（2026-09-26 实测）。
        ok, _ = _save_draft(sub, note)
        if not ok:
            # ⚠ 没确认到就不许记账（2026-10-21 修）：此前 mark_drafted
            #    无条件执行，这条从此永远进不了待发队列，草稿箱缺稿只能
            #    靠人工对账发现。宁可退非零让人重试/核对。
            print("[warn] 没确认到草稿。可手动关掉发布页暂存，或加 --yes 直接发。")
            raise SystemExit(2)
        mark_drafted(c["id"])
        print("已存为草稿，去创作中心「草稿箱」里审核后再发"
              "（草稿是浏览器本地的，换设备/清缓存就没了）。")
        return
    # 真发布：底部红色「发布」按钮查不到常规 DOM（探针 2026-09-26：
    # 全元素搜文本「发布」只有左上角导航按钮），按 viewport 比例坐标
    # 真实点击（截图实测 556/1080, 644/676），点击后跳 /publish/success。
    sub.eval("""(function(){
      [].slice.call(document.querySelectorAll('*')).forEach(function(e){
        if (e.scrollHeight > e.clientHeight + 50 &&
            /auto|scroll/.test(getComputedStyle(e).overflowY)) {
          e.scrollTop = e.scrollHeight;
        }
      });
      return 'ok';
    })()""")
    time.sleep(1)
    iw = int(sub.eval("window.innerWidth") or 1080)
    ih = int(sub.eval("window.innerHeight") or 676)
    x = round(iw * 556.0 / 1080.0)
    y = round(ih * 644.0 / 676.0)
    print("点击底部「发布」：(%d, %d)" % (x, y))
    sub.send("Input.dispatchMouseEvent",
             {"type": "mouseMoved", "x": x, "y": y})
    time.sleep(0.2)
    sub.send("Input.dispatchMouseEvent",
             {"type": "mousePressed", "x": x, "y": y, "button": "left",
              "clickCount": 1})
    time.sleep(0.12)
    sub.send("Input.dispatchMouseEvent",
             {"type": "mouseReleased", "x": x, "y": y, "button": "left",
              "clickCount": 1})
    # 原固定 sleep(1.5)×20：改条件轮询（跳 success 即返回，最坏上限仍 30s）
    def _jumped_success():
        try:
            return "success" in str(sub.eval("location.href") or "")
        except Exception:                             # noqa: BLE001
            return False
    ok_succ, _w = W.wait_until(_jumped_success, 30.0, gap=0.3)
    if ok_succ:
        print("✅ 发布成功（页面已跳 /publish/success）")
        mark_published(c["id"])
        return
    print("[warn] 点击后 30 秒没跳 success 页，请回浏览器确认是否成稿。")
    print("       视口诊断：inner=%sx%s 点击点=(%d,%d) —— 若宽 <1000 说明视口覆盖没生效"
          % (sub.eval("window.innerWidth"), sub.eval("window.innerHeight"), x, y))
    # ⚠ 未确认成功不许静默通过（2026-10-21 修）：此前退码 0，runner 的
    #    --yes 路径会照记 published（比 draft_saved 更糟 —— 幂等永久跳过）。
    #    可能是发布按钮点空/风控拦截/跳转没完成，一律标失败让人核对。
    raise SystemExit(2)


def _publish_batch(args):
    """「发最近的 n 条没发过的」：默认 1 条；--all 全发；--case 已在 cmd_publish 分流。

    默认只存草稿，--yes 才真发。缺卡片的案例会在发之前现造（build_case）。
    """
    if args.all:
        todo = [c for c in pending_cases(need_cards=True)]
    else:
        todo = pending_cases(need_cards=False)[: max(1, args.near)]
    # ⚠ --skip 必须真生效（2026-10-21 修）：此前参数被解析却没人读，
    #    `publish --near 3 --skip voklit` 照发 voklit —— 与头条的 skip
    #    实现不同步，纯静默无效。
    if getattr(args, "skip", None):
        skip = {s.strip() for s in args.skip.split(",") if s.strip()}
        todo = [c for c in todo if c["id"] not in skip]
    if not todo:
        print("没有待发的案例了（库里 %d 条都已进过小红书）。" % len(load_cases()))
        return
    print("待发 %d 条，按库里最新在最前：" % len(todo))
    for c in todo:
        has = os.path.isfile(os.path.join(OUT, c["id"], "note.json"))
        print("  · %-24s %s" % (c["id"], "（现造卡片）" if not has else ""))
    fail = []
    for i, c in enumerate(todo, 1):
        print("\n[%d/%d] %s —— %s" % (i, len(todo), c["id"], c.get("name", "")))
        # keep 必须 False：沿用当前编辑页会往已有列表里**再叠 5 张图**。
        # 每条都重新导航，图/字才是干净的（2026-09-26 实测）。
        a = argparse.Namespace(
            case=c["id"], dry=args.dry, yes=args.yes, tags=args.tags,
            no_original=args.no_original, keep=False, skip=args.skip,
        )
        try:
            cmd_publish(a)
        except SystemExit as e:
            print("[err] 跳过：%s" % e)
            fail.append(c["id"])
        except Exception as e:               # 单条炸了不连坐，继续下一条
            print("[err] 异常：%s：%s" % (type(e).__name__, e))
            fail.append(c["id"])
    print("\n完成：%d 条，失败 %d 条" % (len(todo) - len(fail), len(fail)))
    if fail:
        print("失败清单（重跑即可，会跳过已成的）：%s" % ", ".join(fail))


JS_CLICK_CHAIN = """
function jclick(el){
  var chain=[el];
  for(var p=el.parentElement; p && chain.length<5; p=p.parentElement) chain.push(p);
  chain.forEach(function(x){
    x.dispatchEvent(new MouseEvent('mousedown',{bubbles:true}));
    x.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));
    x.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
    if(x.click) x.click();
  });
}
"""

JS_CARDS = "(function(){%s\n" % JS_CLICK_CHAIN + """
  var cards=[].slice.call(document.querySelectorAll('*')).filter(function(x){
    var t=(x.innerText||'');
    return t.indexOf('保存于')>=0 && t.indexOf('编辑')>=0 && t.indexOf('删除')>=0;
  });
  cards = cards.filter(function(c){
    return !cards.some(function(o){ return o!==c && c.contains(o); });
  });
  return JSON.stringify(cards.map(function(c){
    var lines=(c.innerText||'').trim().split('\\n').map(function(s){return s.trim();})
                 .filter(Boolean);
    var saved='';
    for(var i=0;i<lines.length;i++){
      var m=lines[i].match(/保存于\\s*([0-9:\\-\\s]+)/);
      if(m){ saved=lines[i].replace(/保存于/,'').trim(); break; }
    }
    return {title:(lines[0]||'').replace(/^保存于\\s*/,''), saved:saved,
            raw:lines.slice(0,3).join(' | ')};
  }));
})()"""


#: 右上角「草稿箱(43)」入口。**页面刚 navigate 完，元素存在但 width 可能
#: 还是 0**（Vue 还没布局完）—— 这时候去 jclick 是点了个寂寞，抽屉不开。
#: 所以等的不只是"文本出现"，而是"入口真的有尺寸"。
JS_DRAFT_ENTRY_W = """(function(){
  var es=[].slice.call(document.querySelectorAll('*')).filter(function(x){
    return /^草稿箱\\(\\d+\\)$/.test((x.innerText||'').trim()); });
  if(!es.length) return 0;
  return Math.round(es[es.length-1].getBoundingClientRect().width);})()"""


def _wait_draft_entry(sub, timeout=30):
    """等草稿箱入口渲染出尺寸。返回等了多少秒（None = 超时）。

    轮询粒度 2s → 0.4s（总预算 30s 不变，入口一渲染出尺寸就返回）。
    """
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if int(_js(sub, JS_DRAFT_ENTRY_W) or 0) > 0:
                return round(time.time() - t0, 2)
        except (TypeError, ValueError, RuntimeError):
            pass
        time.sleep(0.4)
    return None


def _draft_cdp(fresh=True, url=None):
    """连上 9223 里已登录的小红书创作中心。

    ⚠ **默认新开标签页**。复用一个开久了的 publish 页会「CDP 连得上、点了
      没反应」—— 修图脚本 `xhs_draft_fix_images` 卡过半小时才靠新 tab 解掉；
      2026-10-20 `send-draft` 抽屉死活点不开（jclick 和真实鼠标都没用）也是
      同一个原因。旧 tab 里 Vue 的抽屉/编辑器 DOM 已经进入点不动的状态。
    ⚠ 2026-11-02 改口：**默认开草稿箱列表页 `?target=draft`，不再开
      `?source=official`**。旧注释说 draft URL 会把抽屉卡在半开，实测（
      `xhs_retitle_drafts` 一直这么用、连续 5 轮读 48 条都正常）已经不成立；
      而开 `?source=official` 等于**每次读草稿箱都进一次创作编辑器**，小红书
      会当场挂一条空白笔记并自动保存 —— 这就是草稿箱里没完没了冒出
      「暂无笔记标题」的真正来源。抽屉万一不开，fetch_drafts 自己会重试，
      再不行用 `url=PUB_URL` 显式退回旧行为。
    """
    cdp = wp.CDP(PUB_PORT)
    tid = None
    if not fresh:
        for t in cdp.list_targets():
            if t.get("type") == "page" and "creator.xiaohongshu.com" in (
                    t.get("url") or ""):
                tid = t["id"]
                break
    if not tid:
        tid = cdp.new_target(url or DRAFT_URL)["id"]
    sub = wp.CDP(PUB_PORT)
    sub.connect_target(tid)
    sub._own_tid = tid if fresh else None
    # 2026-10-21：headless Chrome 不传 --window-size 时视口只有 784x449，
    # 而小红书发布页左侧有侧边栏，「草稿箱(N)」入口被推到 x≈965（宽布局下
    # x≈1260）—— **点击坐标落在视口外**，真实鼠标点的是空气，抽屉死活不开
    # （症状：入口能找到、'clicked' 照常返回、抽屉纹丝不动；fetch_drafts 的
    # DRAWER_UP 判据永远不亮，连炸三次「打不开草稿箱抽屉」）。
    # 加宽视口后入口落入视口内，实测一次就开。1440x900 也覆盖编辑器内控件。
    try:
        sub.send("Emulation.setDeviceMetricsOverride",
                 {"width": 1440, "height": 900, "deviceScaleFactor": 1,
                  "mobile": False})
    except Exception as e:
        print("[warn] setDeviceMetricsOverride 失败：%s: %s"
              % (type(e).__name__, e))
    # 原固定 sleep(6)：改条件等待页面加载到 creator 域（最坏仍 6s）
    W.wait_js(sub, "(document.readyState==='complete' && "
                   "(location.href||'').indexOf('creator.xiaohongshu.com')>=0)",
              6.0, gap=0.25)
    sub.eval("1", refresh_context=True)
    waited = _wait_draft_entry(sub)
    if waited is None:
        print("[warn] 等 30 秒草稿箱入口还没渲染出尺寸，后面的点击可能落空。")
    return sub


def close_own_tab(sub):
    """关掉 `_draft_cdp(fresh=True)` 自己开的那个标签页（别让 tab 堆积）。"""
    tid = getattr(sub, "_own_tid", None)
    if not tid:
        return
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        op.open("http://127.0.0.1:%d/json/close/%s" % (PUB_PORT, tid),
                timeout=3).read()
    except Exception:
        pass


def _js(sub, expr):
    r = sub.eval(expr, refresh_context=True)
    if isinstance(r, str):
        try:
            r = json.loads(r)
        except (ValueError, TypeError):
            pass
    return r


def reap_editors(keep=None, quiet=False):
    """关掉残留的「发布笔记」编辑器页，返回关掉的条数。

    2026-11-02 复盘：草稿箱里三番五次冒出「暂无笔记标题」，而代码里**没有
    任何一处主动新建草稿**。真凶是编辑器页自己 —— 一进
    `publish?source=official`，小红书就当场挂一条空白笔记并触发自动保存
    （草稿存在**浏览器本地**，见草稿箱顶部那条蓝字提示）。而 `cmd_publish`
    从来没关过自己的 tab：连着跑十来次之后，浏览器里挂着 8 个编辑器页，
    8 个自动保存定时器在后台不停续期 ⇒ 空白那条反复被"新建/刷新"，连已有
    草稿的 `保存于` 也被一直往后刷（Chessigma 21:25 → 21:30，把「存入最久」
    这个选稿判据一起搅烂）。

    ⇒ 规矩：**开跑前先扫一遍残留**，**收尾必须关自己的 tab**。
    只关编辑器页，草稿箱列表页（`?target=draft`）不算，留着不影响。
    """
    if keep is None:
        keep = set()
    elif isinstance(keep, str):
        keep = {keep}
    n = 0
    try:
        cdp = wp.CDP(PUB_PORT)
        for t in cdp.list_targets() or []:
            if t.get("type") not in (None, "page"):
                continue
            if t.get("id") in keep:
                continue
            u = t.get("url") or ""
            # 2026-12-26 扩到全部编辑页：/publish/publish?target=draft 也会挂
            # 自动保存定时器，把已清掉的同标题草稿复活（ai-prank-call 实操踩到）。
            if not PSG.is_xhs_editor_url(u):
                continue
            cdp.close_target(t["id"])
            n += 1
    except Exception as e:                      # noqa: BLE001
        if not quiet:
            print("[warn] 清理残留编辑器页失败：%s" % str(e)[:80])
    if n and not quiet:
        print("已关掉 %d 个残留的发布编辑页（它们一直在后台自动保存草稿）" % n)
    return n


def fetch_drafts(sub=None):
    """拉草稿箱里的图文草稿，最近在前：[{title, saved, raw}]。

    传 sub 就用现成的连接（比如你已经开好新标签页，避开了卡死的旧 tab）。
    """
    if sub is None:
        sub = _draft_cdp()

    def js(e):
        return _js(sub, e)

    HAS_CARDS = ("[].slice.call(document.querySelectorAll('*'))"
                 ".filter(function(x){"
                 "return (x.innerText||'').indexOf('保存于')>=0;}).length")
    DRAWER_UP = ("(function(){return (document.body.innerText||'')"
                 ".indexOf('图文笔记(')>=0 ? 1 : 0;})()")
    #: 抽屉入口的坐标。**必须真实鼠标点** —— 合成事件（jclick）在这个
    #: Vue 抽屉上点了没反应（2026-10-20 实测：'clicked' 照常返回，抽屉纹丝不动）。
    #: 抽屉**内部**的按钮（图文笔记 tab、卡片「编辑」）jclick 是有效的。
    DRAWER_BOX = """(function(){
      var es=[].slice.call(document.querySelectorAll('*')).filter(function(x){
        return /^草稿箱\\(\\d+\\)$/.test((x.innerText||'').trim()) &&
               x.getBoundingClientRect().width>0; });
      if(!es.length) return null;
      var e=es[es.length-1], r=e.getBoundingClientRect();
      return JSON.stringify({x:Math.round(r.x+r.width/2),
                             y:Math.round(r.y+r.height/2)});})()"""
    CLICK_TAB = "(function(){%s\n" % JS_CLICK_CHAIN + """
      var es=[].slice.call(document.querySelectorAll('*')).filter(function(x){
        return /图文笔记\\(\\d+\\)/.test((x.innerText||'').trim()) &&
               (x.innerText||'').trim().length<12 &&
               x.getBoundingClientRect().width>0; });
      if(!es.length) return 'notfound';
      jclick(es[es.length-1]);
      return 'clicked';
    })()"""

    # 抽屉：真实鼠标点，给 3 次机会（入口要等它渲染出尺寸才点得动，
    # 见 `_wait_draft_entry`；抽屉还有展开动画）。
    opened = False
    for attempt in range(3):
        if js(DRAWER_UP):
            opened = True
            break
        box = js(DRAWER_BOX)
        if not box:
            print("[warn] 抽屉入口没找到（第 %d 次），等 3 秒重来" % (attempt + 1))
            # 原固定 sleep(3)：等入口渲染出坐标即进入下一轮（最坏仍 3s）
            W.wait_until(lambda: js(DRAWER_BOX), 3.0, gap=0.3)
            continue
        _real_click(sub, box)
        # 原固定 sleep(4)：抽屉展开即继续（最坏仍 4s）
        opened, _w = W.wait_until(lambda: js(DRAWER_UP), 4.0, gap=0.3)
    if not opened:
        raise SystemExit("打不开草稿箱抽屉（真实鼠标点了 3 次都没开）")

    # 「图文笔记」tab：抽屉打开后**可能默认就在这页**（那就没有 tab 可点），
    # 也可能还在动画里。判据是"卡片出来了没有"，不是"点没点到 tab"。
    for _ in range(4):
        if js(HAS_CARDS):
            break
        js(CLICK_TAB)
        # 原固定 sleep(2.5)：卡片渲染出来即继续（最坏仍 2.5s）
        W.wait_until(lambda: js(HAS_CARDS), 2.5, gap=0.25)
    else:
        raise SystemExit("草稿箱里卡片一直没出来（图文笔记 tab 点了也没用）")
    return js(JS_CARDS) or []


def norm_title(t):
    """标题归一：去空白/标点/话题井号，越大越好对。"""
    t = re.sub(r"[\s\u3000]+", "", t or "")
    t = re.sub(r"[#＃]", "", t)
    t = re.sub(r"(话题|收藏|点赞)\s*$", "", t)   # 结尾残留的话题标签词
    t = re.sub(r"[，,。.；;：:！!？?（）()「」“”\"'’‘·、\-—_/\\|]", "", t)
    return t.lower()


#: 远端草稿箱标题缓存。批量发 N 条时不必每条都开一次抽屉（一次 30~60s）。
_DUP_CACHE = {"at": 0.0, "set": None}


def remote_dup_titles(max_age=300):
    """远端草稿箱的标题集合（`norm_title` 归一化）。失败返回 None。

    为什么要这一步（2026-11-02）：
      `publish` 原来的幂等**只看本地台账** `data/xhs_drafts.json`，而台账是
      「确认存上了才写」。于是任何「上次没走到记账」的重跑都会再建一条同标题
      草稿 —— 11-01 Codédex（13:19 / 16:14 两条）、10-28 PromptMon、10-26
      AI Prank Call 的重复全是这么来的。用户的追问是「为什么不比对草稿箱」，
      答案就是：之前确实没比，只信本地账。
      返回 None 表示**没查成**（Chrome 没起 / 抽屉打不开），调用方应降级放行，
      不能因为查重失败就把发布整条卡死。
    """
    now = time.time()
    if _DUP_CACHE["set"] is not None and now - _DUP_CACHE["at"] < max_age:
        return _DUP_CACHE["set"]
    sub = None
    try:
        sub = _draft_cdp(fresh=True)
        cards = fetch_drafts(sub)
    except BaseException as e:                      # noqa: BLE001
        print("[warn] 草稿箱查重没跑成（%s），本次不做重复保护" % str(e)[:60])
        return None
    finally:
        if sub is not None:
            try:
                close_own_tab(sub)
            except Exception:                       # noqa: BLE001  关 tab 失败不阻断清理
                pass
    s = {norm_title(c.get("title") or "") for c in (cards or [])}
    s.discard("")
    _DUP_CACHE.update({"at": now, "set": s})
    return s


def match_drafts(drafts, cases=None):
    """草稿箱条目 ←→ 案例。返回 (已对上 case_id 的, 没对上的孤儿草稿)。

    小红书标题是改写过的，所以拿 out/xhs/<id>/note.json 里的 title 去比。
    """
    need = {}
    if cases is None:
        cases = load_cases()
    for c in cases:
        nj = os.path.join(OUT, c["id"], "note.json")
        if not os.path.isfile(nj):
            continue
        with open(nj, encoding="utf-8") as f:
            need[norm_title(json.load(f)["title"])] = c["id"]
    matched, orphans = [], []
    for d in drafts:
        key = norm_title(d.get("title"))
        cid = need.get(key)
        if cid is None:                       # 退一步：包含匹配
            for k, v in need.items():
                if k and len(k) >= 6 and (k in key or key in k):
                    cid = v
                    break
        (matched if cid else orphans).append(
            {"id": cid or "", "title": d.get("title", ""),
             "saved": d.get("saved", ""), "raw": d.get("raw", "")})
    return matched, orphans


# ------------------------------------------------------- 草稿箱 → 发布
#
# 2026-10-20 实测进度（_probe_xhs_send.py / _probe_xhs_bottom*.py）：
#   ✅ 开草稿箱抽屉、读全部卡片 —— fetch_drafts 一次调用就返回 43 条，
#      **不是分页**。B站 opus 才是分页（「共 5 页 / 48 个」，要点「下一页」）；
#      小红书抽屉是**一次性渲染全部条目**，只滚图片、不做卡片懒加载，
#      所以不用操作分页，一次 JS_CARDS 就拿全。
#   ✅ 点卡片「编辑」→ 打开编辑器 —— 三次不同草稿都成功
#   ⚠ 判定编辑器**必须**看标题输入框（SEL_TITLE 有值）。左侧导航常驻
#      「发布笔记」，用 `innerText 含「发布」` 判定会 100% 假阳性 ——
#      第一次探针就是这么被骗的，以为开了其实没开。
#   ✅ 图片体检：img.naturalWidth===0 即裂图。今天多篇草稿 10/15 张裂
#      （CDN 签名过期，实测那条 URL 直接 403），发裂图笔记是事故 ⇒ 默认拦下。
#   ✅ **发布按钮已定位**（2026-10-20 用户从 devtools 拍的真实 DOM）：
#        <button type="button" class="ce-btn bg-red" aria-busy="false"
#                aria-disabled="false">发布</button>
#      之前三套兜底全扑空的原因：编辑器里按「innerText 含『发布』」搜出来的
#      32 个元素**全是左侧导航**（「发布笔记」），真正的按钮是 `ce-btn bg-red`。
#      `aria-disabled="true"` 表示内容不合规/没填完，按钮是灰的 —— 这时候
#      **不许再落坐标兜底**，点了也是点空，还会误伤旁边的按钮。
#      ⚠ 整体链路（点完 → `?published=true` → 回读）仍未端到端跑过一次，
#        第一次用请 --dry 或开着浏览器盯一眼。


def pick_draft(drafts, title=None, keyword=None, title_index=None,
               max_orphans=None, write_report=False):
    """从草稿箱挑一条。返回 (draft|None, reason)。

    默认取**存入最久**的那条（与头条/B站统一口径：三平台都发草稿箱里
    存入最久的草稿；公众号例外，按编号顺序）。
    """
    if not drafts:
        return None, "草稿箱是空的"
    pool = drafts
    # 内容禁区（MEMORY #32 宗教 / #33 用户否决稿）：优先于 FIFO、剔重和
    # 显式 --title 点名 —— 用户口头否决 = 硬停，点名也不许发。判据与
    # 公众号 / B站共用 content_ban.is_banned（单一源）。case_of 用 match_drafts
    # 的认亲映射，认不出时只靠标题判。
    import content_ban as CB
    import fifo_dedupe as FD
    if title_index is None:
        title_index = FD.build_title_index()
    try:
        _matched, _ = match_drafts(pool)
    except Exception:                                        # noqa: BLE001
        _matched = []
    _cid_by_title = {norm_title(m.get("title")): m.get("id")
                     for m in _matched if m.get("id")}
    kept = []
    banned = []
    for d in pool:
        cid = _cid_by_title.get(norm_title(d.get("title"))) or ""
        if not cid:
            cid, _src = FD.resolve_orphan(d.get("title") or "", title_index)
        bad, why = CB.is_banned(cid, d.get("title") or "")
        (banned if bad else kept).append((d, why) if bad else d)
    if banned:
        print("[内容禁区] 剔除 %d 条（宗教/用户否决稿）：" % len(banned))
        for d, why in banned:
            print("   《%s》%s" % (d.get("title"), why))
    pool = kept
    if not pool:
        return None, ("草稿箱里 %d 条全是禁发稿（宗教/用户否决），不发布"
                      % len(banned))
    if keyword:
        hit = [d for d in pool if keyword in (d.get("raw") or "")]
        if not hit:
            return None, "草稿箱里没有标题含「%s」的" % keyword
        pool = hit
    if title:
        want = norm_title(title)
        for d in pool:
            if norm_title(d.get("title")) == want:
                return d, "标题精确匹配"
        for d in pool:
            if want and want in norm_title(d.get("title")):
                return d, "标题包含匹配"
        # 显式点名却挑不到：先看清是不是被内容禁区剔了 —— 用户点名也不许
        # 发禁发稿，提示必须说「禁发」而不是含糊的「标题对不上」。
        for d, why in banned:
            if want and (norm_title(title) == norm_title(d.get("title"))
                         or want in norm_title(d.get("title"))):
                return None, "该稿是禁发稿（%s），不许发布" % why
        return None, "草稿箱里标题对不上「%s」" % title
    # 🚨 2026-11-07：FIFO 只按「存入最久」挑稿、不按案例剔已发 ⇒ 把 9-30
    #   已发过的 divine-widgets 旧标题稿（《Divine：给站长卖网站挂件》）又发
    #   了一遍。线上标题 11-02 被改成《每日经文放上锁屏…》，按标题比对同样
    #   认不出来 ⇒ 必须走 `match_drafts` 认 case_id，再与两本账的并集比。
    #   认不出案例的孤儿草稿**保留**：否则箱里那批孤儿永远发不出去。
    #   显式 --title/--case 指定时不剔重（人工点名就是要发那一条）。
    ordered = sorted(pool, key=lambda d: d.get("saved") or "")
    pub = _published_case_ids_union()
    try:
        matched, _ = match_drafts(ordered)
    except Exception:                                        # noqa: BLE001
        matched = []
    cid_by_title = {norm_title(m.get("title")): m.get("id")
                    for m in matched if m.get("id")}
    skipped = []
    resolved = []
    fresh = []
    for d in ordered:
        cid = cid_by_title.get(norm_title(d.get("title"))) or ""
        if not cid:
            cid, src = FD.resolve_orphan(d.get("title") or "", title_index)
            if cid:
                resolved.append({"cid": cid, "title": d.get("title") or "",
                                 "source": src})
        if cid and cid in pub:
            skipped.append("%s(%s)" % (d.get("title"), cid))
            continue
        fresh.append(d)
    if resolved:
        print("[孤儿策略] 补认亲 %d 条（标题精确唯一命中）：%s"
              % (len(resolved), "、".join(
                  "%s《%s》" % (x["cid"], str(x["title"])[:30])
                  for x in resolved[:4])))
    if skipped:
        print("[FIFO] 跳过 %d 条已发表案例的旧稿：%s"
              % (len(skipped), "；".join(skipped[:3])))
    # 真孤儿按最久排序每轮最多自动放行 1 条，其余暂缓待人工裁定。
    kept, deferred, orphan_report = FD.partition_orphans(
        fresh,
        case_of=lambda d: (cid_by_title.get(norm_title(d.get("title")))
                           or FD.resolve_orphan(d.get("title") or "",
                                                title_index)[0]),
        title_of=lambda d: d.get("title") or "",
        id_of=lambda d: d.get("id") or "",
        index=title_index,
        max_orphans=(FD.MAX_ORPHANS_PER_RUN if max_orphans is None
                     else max_orphans),
        verbose=False)
    orphan_report["resolved"] = resolved
    if orphan_report["orphans"]:
        print("[孤儿策略] 真孤儿 %d 条，本轮最多自动放行 %d 条；"
              "暂缓 %d 条待人工裁定：%s"
              % (len(orphan_report["orphans"]), orphan_report["max_orphans"],
                 len(deferred),
                 "、".join(str(x["title"])[:30] for x in deferred[:4]) or "无"))
        if write_report:
            print("   [孤儿清单] 已落盘 %s"
                  % FD.write_orphan_report(dict(orphan_report, platform="xhs")))
    if kept:
        return kept[0], "取存入最久且案例未发表过的一条"
    return None, ("草稿箱里 %d 条全是已发表案例的旧稿 ⇒ 先 `--new` 新写"
                  % len(skipped))


def img_verdict(total, broken, fix=False):
    """图片体检结论。裂图默认拦下 —— 发出去就是事故。"""
    if broken == 0:
        return "ok", "图片 %d 张全部加载正常" % total
    if fix:
        return "fix", "%d/%d 张裂图（CDN 签名过期），将用本地卡片图重传" % (
            broken, total)
    return "abort", "%d/%d 张裂图（CDN 签名过期）" % (broken, total)


def url_published(url):
    """URL 判据：手动发布实测落在 `?published=true`，不是 /publish/success。

    旧代码只认 /publish/success —— 那是**新建发布**的落点，从草稿箱发
    不走那条路。两个都认。
    """
    u = url or ""
    return "published=true" in u or "/publish/success" in u


def evaluate_send(clicked, url_changed, readback_hit):
    """发布结果判定（纯函数）。

    **回读优先**：URL 判据只是旁证（SPA 时不时会弹回默认视图），
    note-manager 里真找得到才算数。
    """
    if not clicked:
        return {"status": "failed", "reason": "没点到发布按钮"}
    if readback_hit:
        return {"status": "published",
                "reason": "回读命中已发布列表" +
                          ("（URL 也已变）" if url_changed else
                           "（URL 没变，但回读为准）")}
    if url_changed:
        return {"status": "unverified",
                "reason": "URL 变了但回读没找到，需人工核对"}
    return {"status": "unverified", "reason": "点了但没拿到任何成功信号"}


#: 笔记图 = 编辑区缩略图 `img.preview` + 手机预览区 `img.preivew-image`
#: （小红书自己的拼写，少个 e）。**同一张图会出现两次**（左边缩略图 + 右边
#: 手机预览），所以按 src 去重。别再 `querySelectorAll('img')` 通吃 ——
#: 那会把头像（.d-topbar）、活动卡片封面（.activity-cover）全数进来，
#: 6 条草稿数出来一模一样的「15 张裂 10 张」，整齐得像常量，其实全是噪声。
JS_IMG_HEALTH = """(function(){
  var seen={}, t=0, b=0, bad=[];
  var ims=[].slice.call(
    document.querySelectorAll('img.preview, img.preivew-image'));
  ims.forEach(function(im){
    var rc=im.getBoundingClientRect();
    if(rc.width<20) return;
    var k=im.src||'';
    if(seen[k]) return;
    seen[k]=1;
    t++;
    if(im.naturalWidth===0){ b++; if(bad.length<3) bad.push(k.slice(0,60)); }
  });
  return JSON.stringify({total:t, broken:b, bad:bad});})()"""


def _wait_publish_ready(sub, timeout=30, gap=0.3):
    """等编辑器**真的就位**：`<xhs-publish-btn>` 组件渲染出来。

    `_open_draft_editor` 只看到标题输入框有值就返回了 —— 那会儿编辑器还是个
    空壳（实测：图片 0 张、发布组件压根不在 DOM 里），后面体检和找按钮全是
    在空气里比划。这个组件才是「内容加载完了、可以谈发布」的标志。

    轮询粒度 1.5s → 0.3s（总预算 timeout 不变：组件一出来就返回）。

    返回等了多少秒（None = 超时）。
    """
    t0 = time.time()
    while True:
        try:
            if publish_btn_state(sub).get("host"):
                return round(time.time() - t0, 2)
        except Exception:                             # noqa: BLE001
            pass
        if time.time() - t0 >= timeout:
            return None
        time.sleep(gap)


def _wait_imgs_settled(sub, stable=3, gap=1.2, tries=15):
    """等编辑器里的图片**数量稳定**再体检。返回 (张数, 是否稳定)。

    草稿一打开，图是**一张一张填进来**的（实测：先看到 1 张，3 秒后变 6 张）。
    不等就数会数出「1/1 张裂图」这种鬼数字 —— 2026-10-20 就是被它骗的：
    以为这条草稿只剩 1 张图，去删它删不动（列表还在长），白卡半天。
    """
    last, same = None, 0
    for _ in range(tries):
        n = len(_img_slots(sub))
        same = same + 1 if n == last else 0
        if same >= stable:
            return n, True
        last = n
        time.sleep(gap)
    return (last or 0), False


def _img_slots(sub):
    """编辑器里的图片槽位（`.img-container`）列表，删图要按坐标点。"""
    r = _js(sub, """(function(){
      return JSON.stringify([].slice.call(
        document.querySelectorAll('.img-container')).map(function(it){
          var r=it.getBoundingClientRect();
          var im=it.querySelector('img.preview');
          return {x:Math.round(r.x+r.width/2), y:Math.round(r.y+r.height/2),
                  nw: im ? im.naturalWidth : -1};
        }));})()""")
    return r if isinstance(r, list) else []


def _img_health(sub):
    """编辑器里的笔记图体检：返回 (total, broken, bad_srcs)。

    只数**笔记内容图**并按 src 去重。纯文字笔记 total 会是 0 —— 那是没数据，
    不是"图没问题"，所以调用方要自己说清楚。
    """
    r = _js(sub, JS_IMG_HEALTH)
    if isinstance(r, dict):
        return (int(r.get("total") or 0), int(r.get("broken") or 0),
                list(r.get("bad") or []))
    return 0, 0, []


#: 读编辑器**正文**的 JS。返回 JSON 字符串，交给 `_js()` 解析。
#:
#: ⚠ 为什么这里用**精确选择器**，不抄公众号「取最长 contenteditable」那套：
#:   公众号必须按 innerText 长度取最长，是因为它标题与正文的 class **都以**
#:   `ProseMirror` 开头、无法区分（见 `wechat_publish.pick_body_from_blocks`）。
#:   小红书不是这种情况——正文是 `.tiptap.ProseMirror[contenteditable='true']`，
#:   标题是 `input.d-text[placeholder*='标题']`，标签都不同。精确选择器更稳，
#:   为「统一」去改用长度猜反而会引入误判（笔记正文本来就可能比标题短）。
JS_READ_BODY = """(function(){
  var ed = document.querySelector(%s);
  if (!ed) return JSON.stringify({ok:false, why:'no_editor'});
  var t = ed.innerText || '';
  return JSON.stringify({ok:true, len:t.length, text:t});
})()""" % json.dumps(SEL_BODY)


def read_editor_body(sub):
    """读小红书编辑器里的**正文**（草稿箱里这一份的实际内容）。读不到返回 ""。

    为什么闸需要它
    --------------
    本地母版清干净了，不代表箱里这份也干净 —— 平台草稿是**建稿那一刻的副本**，
    之后本地怎么改都影响不到它。11-10 B站一号 `promptmonitor-io` 就是把带
    「我去核了一遍」内部核验注记的旧稿发了出去，原因正是闸只反查本地产物。

    返回 "" 的三种情况（调用方必须说清楚，别静默当「验过了」）：
      · 页面上找不到正文容器（编辑器空壳 / 改版）
      · 正文确实为空（空草稿）
      · eval 异常（tab 掉了）
    """
    try:
        r = _js(sub, JS_READ_BODY)
    except Exception:                                    # noqa: BLE001
        return ""
    if not isinstance(r, dict) or not r.get("ok"):
        return ""
    return (r.get("text") or "").strip()


def gate_draft(sub, d):
    """FIFO 形态闸：**正文以编辑器里这一份为准**，本地产物只在读不到时兜底。

    为什么顺序不能反
    ----------------
    本地母版是「以后要发的样子」，编辑器里是「**这次真要发的样子**」。
    闸必须验后者 —— 11-10 B站一号出的就是这个洞：本地清了注记，
    平台草稿还是建稿时的旧副本，闸只反查本地 ⇒ 脏稿照发。

    成本：编辑器在前面的 `_open_draft_editor` 已经开好了，这里只多一次 eval，
    不额外开页面、不额外等渲染。

    退化行为：读不到正文就**明说**并退回本地产物验（`checked` 会是本地产物或
    False），不许静默当「平台已验过」——同 PRD #90「孤儿不许假装验过」。
    """
    import fifo_content_gate as FCG
    try:
        _matched, _orphans = match_drafts([d])
        _cid = (_matched[0].get("id") or "") if _matched else ""
    except Exception:                                    # noqa: BLE001
        _cid = ""
    _body = read_editor_body(sub)
    if _body:
        print("平台正文：%d 字（编辑器现读，不是本地母版）" % len(_body))
    else:
        print("[warn] 编辑器正文读不到（正文容器失联 / 空稿）⇒ 退回本地产物验，"
              "**不代表平台侧已验过**。")
    return FCG.guard("xhs", _cid, d.get("title") or "",
                     text=_body or None, text_src="platform:editor")


def _open_draft_editor(sub, title, timeout=40):
    """点草稿卡片的「编辑」→ 等编辑器就绪。返回 (ok, 编辑器标题)。

    判据是标题输入框有值 —— 别再用「页面含『发布』」（左侧导航干扰）。
    """
    _js(sub, "(function(){%s\n" % JS_CLICK_CHAIN + """
      var cards=[].slice.call(document.querySelectorAll('*')).filter(function(x){
        var t=(x.innerText||'');
        return t.indexOf('保存于')>=0 && t.indexOf('编辑')>=0 && t.indexOf('删除')>=0;});
      cards=cards.filter(function(c){
        return !cards.some(function(o){ return o!==c && c.contains(o); });});
      for (var i=0;i<cards.length;i++){
        var c=cards[i];
        if ((c.innerText||'').indexOf(%s)<0) continue;
        var btns=[].slice.call(c.querySelectorAll('*')).filter(function(b){
          return (b.innerText||'').trim()==='编辑' && b.getBoundingClientRect().width>0;});
        if(!btns.length) return 'no-edit-btn';
        btns[btns.length-1].scrollIntoView({block:'center'});
        jclick(btns[btns.length-1]); return 'clicked';}
      return 'notfound';})()""" % json.dumps((title or "")[:20]))
    js_up = ("(function(){var e=document.querySelector(%s);"
             "return e&&(e.value||'').trim().length>0 ? (e.value||'').trim() : '';})()"
             % json.dumps(SEL_TITLE))

    def _title_probe():
        try:
            v = _js(sub, js_up)
        except Exception:                             # noqa: BLE001
            return ""
        return str(v) if v else ""
    # 原固定 sleep(1.5)×(timeout/1.5)：标题框有值即返回（最坏上限仍 timeout 秒）
    v, _w = W.wait_value(_title_probe, float(timeout), gap=0.3)
    if v:
        return True, v
    return False, ""


#: 发布按钮的宿主组件（2026-10-20 实测 DOM）：
#:   <xhs-publish-btn is-publish="true" is-save-draft="true" submit-text="发布"
#:     save-text="暂存离开" submit-disabled="false" submit-loading="false"
#:     save-disabled="false">
#:     #shadow-root (closed)
#:       <button type="button" class="ce-btn white">暂存离开</button>
#:       <button type="button" class="ce-btn bg-red" aria-busy="false"
#:               aria-disabled="false">发布</button>
#:
#: ⚠ **按钮在 closed shadow DOM 里** —— `element.shadowRoot` 是 null，
#:   `document.querySelectorAll` 永远搜不到（`ce-btn` 在整页 HTML 里出现 0 次）。
#:   这是之前三套兜底全扑空的真正原因，不是"页面改版"也不是"按钮不存在"。
#:   只有 CDP 协议层能穿透：`DOM.getDocument({pierce:true})` 看得到整棵树。
#: ⇒ 读**能不能点**看宿主属性（light DOM 就可读，`submit-disabled` /
#:   `submit-loading` 比 shadow 里的 aria-* 更权威）；
#:   **点**走 CDP：pierce 找 nodeId → `getContentQuads` 取坐标 → 真实鼠标事件。
SEL_PUBLISH_HOST = "xhs-publish-btn"
SEL_PUBLISH_BTN = "button.ce-btn.bg-red"

#: 自包含（内部带上 jclick），可直接喂给 `_js()`，也能单独用 node 跑测试。
#: 返回值：ok / busy / disabled / none / not-publish
JS_PUBLISH_BTN = "(function(){%s\n" % JS_CLICK_CHAIN + """
  var bs=[].slice.call(document.querySelectorAll('button.ce-btn.bg-red'))
          .filter(function(b){
            var rc=b.getBoundingClientRect();
            return rc.width>0 && rc.height>0;
          });
  if(!bs.length) return 'none';
  var b=null;
  bs.forEach(function(x){
    if(!b && (x.innerText||'').trim().indexOf('发布')>=0) b=x;});
  if(!b) return 'not-publish';
  if(b.getAttribute('aria-disabled')==='true') return 'disabled';
  if(b.getAttribute('aria-busy')==='true') return 'busy';
  b.scrollIntoView({block:'center'});
  jclick(b);
  return 'ok';})()"""


def publish_component_state(attrs):
    """看宿主组件的属性判断「发布」能不能点。返回 (状态, 人话)。

    状态：ok / disabled / busy / no-publish / unknown
    判据用**宿主属性**而不是 shadow 里的 aria-*：属性在 light DOM 就能读到，
    是组件自己往外暴露的事实，不用穿透 shadow。
    """
    if not attrs:
        return "unknown", "页面上没有 <%s>，发布按钮的宿主组件不在" % SEL_PUBLISH_HOST
    if str(attrs.get("is-publish") or "false").lower() != "true":
        return "no-publish", "组件没开 is-publish（%s），这条草稿不给发" % (
            attrs.get("is-publish") or "空")
    # 两个开关缺一个就**不敢点**：属性不全说明组件还没渲染完整（或改版了），
    # 这时候"没说禁用"不等于"可以点" —— 宁可停下来让人看一眼。
    for k in ("submit-disabled", "submit-loading"):
        if k not in attrs:
            return "unknown", "组件属性里没有 %s，状态不明，不敢点" % k
    if str(attrs.get("submit-loading")).lower() == "true":
        return "busy", "正在提交中（submit-loading=true），别重复点"
    if str(attrs.get("submit-disabled")).lower() == "true":
        return "disabled", ("发布按钮是禁用的（submit-disabled=true）—— "
                            "多半是标题/正文/图片有没过校验的项")
    return "ok", "可点（%s）" % (attrs.get("submit-text") or "发布")


def find_shadow_button(tree, host=SEL_PUBLISH_HOST, cls="bg-red"):
    """从 `DOM.getDocument(pierce=True)` 的树里找 shadow DOM 里的按钮。

    返回 nodeId（找不到返回 None）。**纯函数**，可直接单测 ——
    CDP 返回的树就是一堆嵌套 dict，不用真的连浏览器。
    """
    def in_btn(node):
        if (node.get("nodeName") or "").upper() != "BUTTON":
            return None
        blob = " ".join(str(a) for a in (node.get("attributes") or []))
        if cls in blob:
            return node.get("nodeId")
        return None

    def walk(node):
        hit = in_btn(node)
        if hit:
            return hit
        for c in node.get("children") or []:
            hit = walk(c)
            if hit:
                return hit
        return None

    def walk_shadow(node):
        """先找宿主，进了 shadow root 再找按钮（shadow 优先于 light DOM）。"""
        if (node.get("nodeName") or "").upper() == host.upper():
            for sr in node.get("shadowRoots") or []:
                hit = walk(sr)
                if hit:
                    return hit
        for c in node.get("children") or []:
            hit = walk_shadow(c)
            if hit:
                return hit
        return None

    return walk_shadow(tree or {})


def quad_center(quad):
    """CDP `getContentQuads` 的一个 quad（8 个数）→ 中心点 + 尺寸。

    quad 是四个角依次排开的 [x1,y1, x2,y2, x3,y3, x4,y4]，取包围盒中心。
    """
    if not quad or len(quad) < 8:
        return None
    xs = [quad[0], quad[2], quad[4], quad[6]]
    ys = [quad[1], quad[3], quad[5], quad[7]]
    return {"x": (min(xs) + max(xs)) / 2.0,
            "y": (min(ys) + max(ys)) / 2.0,
            "w": max(xs) - min(xs), "h": max(ys) - min(ys)}


def shadow_publish_btn(sub, cls="bg-red"):
    """穿透 closed shadow DOM 找发布按钮。返回 (nodeId, 中心点/None)。"""
    doc = sub.send("DOM.getDocument", {"depth": -1, "pierce": True})
    tree = (doc.get("result") or {}).get("root") or {}
    nid = find_shadow_button(tree, cls=cls)
    if not nid:
        return None, None
    try:
        sub.send("DOM.scrollIntoViewIfNeeded", {"nodeId": nid})
        time.sleep(0.4)
    except Exception:
        pass
    r = sub.send("DOM.getContentQuads", {"nodeId": nid})
    quads = (r.get("result") or {}).get("quads") or []
    return nid, (quad_center(quads[0]) if quads else None)


#: 只读体检：编辑器里现在有几个红按钮、各自能不能点。不给 JS_PUBLISH_BTN
#: 用（它要 jclick），单独一份，方便 --dry 时先探一眼再决定要不要真点。
JS_PUBLISH_BTN_STATE = """(function(){
  var c=document.querySelector('%s');
  if(!c) return JSON.stringify({host:null});
  var o={host:{}, shadow: c.shadowRoot ? 'open' : 'closed',
         rect:(function(){var r=c.getBoundingClientRect();
               return {x:Math.round(r.x), y:Math.round(r.y),
                       w:Math.round(r.width), h:Math.round(r.height)};})()};
  [].slice.call(c.attributes).forEach(function(a){ o.host[a.name]=a.value; });
  return JSON.stringify(o);})()""" % SEL_PUBLISH_HOST


def publish_btn_state(sub):
    """发布按钮宿主组件的当前状态（只读，不点）。返回 dict。

    看宿主属性就够了 —— 按钮本体在 closed shadow DOM 里，JS 读不到，但组件
    把「能不能点」明明白白写在 `submit-disabled` / `submit-loading` 上了。
    """
    r = _js(sub, JS_PUBLISH_BTN_STATE)
    return r if isinstance(r, dict) else {}


def _click_shadow_btn(sub, coord):
    """按坐标真实点击（CDP Input）。shadow DOM 里的按钮只能这么点。"""
    x, y = coord["x"], coord["y"]
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        p = {"type": typ, "x": x, "y": y, "button": "left", "clickCount": 1}
        if typ == "mousePressed":
            p["buttons"] = 1
        sub.send("Input.dispatchMouseEvent", p)
        time.sleep(0.15)


def _click_publish(sub):
    """点编辑器里的「发布」。返回 (策略名, 是否点到)。

    策略 0（2026-10-20 实测可用）：按钮在 `<xhs-publish-btn>` 的 **closed
    shadow DOM** 里，JS 摸不到，只能走 CDP —— 先看宿主属性判能不能点，
    再 `DOM.getDocument(pierce)` 拿 nodeId → `getContentQuads` 取坐标 →
    真实鼠标事件。
    只有这条路彻底不通（页面改版、组件没了）才退到 1/2/3 的老兜底。

    ⚠ `disabled` / `no-publish` 直接返回 clicked=False —— 按钮灰着说明内容
      没过校验，这时**不许**再拿坐标去戳，戳到的可能是旁边的「暂存离开」。
    """
    # 0) 宿主组件 + 穿透 closed shadow DOM（唯一实测有效的路）
    st = publish_btn_state(sub)
    host = st.get("host") or {}
    verdict, why = publish_component_state(host)
    print("  发布按钮：%s（%s）" % (verdict, why))
    if verdict == "ok":
        nid, coord = shadow_publish_btn(sub)
        if nid and coord:
            _click_shadow_btn(sub, coord)
            return "shadow-publish-btn@(%d,%d)" % (coord["x"], coord["y"]), True
        print("[warn] 组件说能点，但 pierce 进去没拿到按钮坐标，退到老兜底。")
    elif verdict in ("disabled", "no-publish"):
        return "btn-%s" % verdict, False
    elif verdict == "busy":
        return "btn-busy(已在提交中)", True
    # 1) DOM：文本精确「发布」，排除左侧导航（x<300 一律是菜单）
    r = _js(sub, "(function(){%s\n" % JS_CLICK_CHAIN + """
      var hit=null;
      [].slice.call(document.querySelectorAll('*')).forEach(function(e){
        if (hit) return;
        var t=(e.innerText||'').trim();
        var rc=e.getBoundingClientRect();
        if (rc.width<=0||rc.height<=0) return;
        if (rc.x < 300) return;                 // 左侧导航区
        if (t==='发布' || t==='发布笔记' && rc.x>300){
          if (!e.querySelector('*')) hit=e;
          else if ((e.innerText||'').trim().length<=4) hit=e;
        }});
      if(!hit) return 'none';
      hit.scrollIntoView({block:'center'});
      jclick(hit);
      return 'ok';})()""")
    if r == "ok":
        return "dom-text", True
    # 2) class 含 publish 且可点
    r = _js(sub, "(function(){%s\n" % JS_CLICK_CHAIN + """
      var hit=null;
      [].slice.call(document.querySelectorAll('[class*=publish],[class*=submit]'))
        .forEach(function(e){
          if (hit) return;
          var t=(e.innerText||'').trim();
          var rc=e.getBoundingClientRect();
          if (rc.width<=0||rc.x<300) return;
          if (t.indexOf('发布')>=0 && t.length<=8) hit=e;});
      if(!hit) return 'none';
      hit.scrollIntoView({block:'center'});
      jclick(hit);
      return 'ok';})()""")
    if r == "ok":
        return "dom-class", True
    # 3) 坐标兜底（新建发布页实测比例；草稿编辑器未验证）
    iw = int(sub.eval("window.innerWidth") or 1080)
    ih = int(sub.eval("window.innerHeight") or 676)
    x = round(iw * 556.0 / 1080.0)
    y = round(ih * 644.0 / 676.0)
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        sub.send("Input.dispatchMouseEvent",
                 {"type": typ, "x": x, "y": y, "button": "left", "clickCount": 1})
        time.sleep(0.15)
    return "coord(%d,%d)" % (x, y), True


def _readback_published(sub, title, timeout=40):
    """去笔记管理页回读：已发布列表里找不找得到这条标题。"""
    sub.send("Page.navigate", {"url": NOTE_MANAGER_URL})
    key = norm_title(title)[:12]
    if not key:
        return False

    def _hit():
        try:
            href = str(sub.eval("location.href") or "")
            if "note-manager" not in href:
                return False
            txt = sub.eval("document.body.innerText",
                           refresh_context=True) or ""
        except Exception:                             # noqa: BLE001
            return False
        return key in norm_title(txt)
    # 原固定 sleep(2)×(timeout/2)：改条件轮询（命中即返回，最坏上限仍 timeout 秒）
    ok, _w = W.wait_until(_hit, float(timeout), gap=0.4)
    return bool(ok)


def cmd_send_draft(args):
    """从草稿箱挑一条正式发布（默认取存入最久的那条）。"""
    if not _port_up(PUB_PORT):
        raise SystemExit("没找到 %d 调试 Chrome，先起浏览器。" % PUB_PORT)
    sub = _draft_cdp()
    close_tab = getattr(args, "keep_tab", False) is False
    try:
        return _send_draft_on(sub, args)
    finally:
        if close_tab:
            close_own_tab(sub)


def _send_draft_on(sub, args):
    drafts = fetch_drafts(sub)
    d, why = pick_draft(drafts, title=getattr(args, "title", None),
                        keyword=getattr(args, "case", None),
                        write_report=not getattr(args, "dry", False))
    if d is None:
        raise SystemExit("[err] %s" % why)
    print("目标草稿：%s | %s（%s）" % (d.get("saved"), d.get("title"), why))

    ok, got = _open_draft_editor(sub, d.get("title"))
    if not ok:
        raise SystemExit("[err] 编辑器没打开（%s），去浏览器看一眼" % d.get("title"))
    print("编辑器已开：%s" % got)
    ready = _wait_publish_ready(sub)
    if ready is None:
        raise SystemExit(
            "[err] 等 30 秒 <%s> 还没渲染出来 —— 编辑器是个空壳，内容没加载完。"
            "后面的图片体检和找发布按钮都不作数，去浏览器看一眼。" % SEL_PUBLISH_HOST)
    print("编辑器就位（发布组件 %d 秒后出现）" % ready)

    n, settled = _wait_imgs_settled(sub)
    if not settled:
        print("[warn] 图片数量一直没稳定（最后数到 %d 张），体检可能不准 —— "
              "草稿的图是一张张填进来的，去浏览器核对再决定。" % n)
    total, broken, bad = _img_health(sub)
    verdict, msg = img_verdict(total, broken, fix=getattr(args, "fix_images", False))
    print("图片体检：%s" % msg)
    if total == 0:
        print("[warn] 一张笔记图都没数到 —— 要么这条本来就是纯文字笔记，"
              "要么页面改版了（选择器 `img.preview` 失联）。体检**不可信**，"
              "去浏览器看一眼再决定。")
    if bad:
        print("  裂图样例：%s" % bad[0])
    if verdict == "abort":
        if getattr(args, "force", False):
            print("[force] 已知 ORB 跨域拦截会让编辑器里图显示为裂图（图片本体在"
                  "服务端、走 fileId，发布不受影响，见 2026-10-20 排障）。按 "
                  "--force 跳过图片体检直接发。")
        else:
            raise SystemExit("[err] 有裂图，发裂图笔记是事故。加 --fix-images "
                             "用本地卡片图重传，或去浏览器手动换图。")
    if verdict == "fix":
        if getattr(args, "force", False):
            print("[force] --fix-images 尚未实现，按 --force 跳过图片体检直接发。")
        else:
            print("[warn] 裂图修复**未实现**（今天 PROSP 是手工删裂图+重传的），"
                  "请先去浏览器手动处理。")
            raise SystemExit(2)

    # 🚨 PRD #124：FIFO 发布前过内容形态闸（判据复用 publish_guard，不另立）。
    #    `_send_draft_on` 是小红书唯一的发布动作，publish_one 的 FIFO 分支
    #    直接 subprocess 调它 ⇒ run_gates() 十一闸一条都不跑。11-10 B站一号
    #    就是把带「我去核了一遍」内部核验注记的旧稿发了出去。
    #    ⛔ 命中即停：不点发布、不记账、不自动跳到草稿箱下一条。
    import fifo_content_gate as FCG
    _verdict = gate_draft(sub, d)
    FCG.report(_verdict, "xhs", d.get("title") or "")

    if getattr(args, "dry", False):
        print("DRY：编辑器已就位、图片正常，未点发布。")
        st = publish_btn_state(sub)
        host = st.get("host")
        if not host:
            print("  ⚠ 页面上没有 <%s> —— 发布按钮的宿主组件不在，"
                  "去 devtools 确认是不是改版了。" % SEL_PUBLISH_HOST)
        else:
            v, why = publish_component_state(host)
            rect = st.get("rect") or {}
            print("  <%s>：%s（%s）| shadow=%s | 位置 %sx%s @(%s,%s)"
                  % (SEL_PUBLISH_HOST, v, why, st.get("shadow"),
                     rect.get("w"), rect.get("h"),
                     rect.get("x"), rect.get("y")))
            print("  属性：%s" % json.dumps(host, ensure_ascii=False))
            if v == "ok":
                nid, coord = shadow_publish_btn(sub)
                print("  穿透 shadow DOM：按钮 %s，坐标 %s"
                      % ("找到了" if nid else "没找到",
                         "(%.0f,%.0f)" % (coord["x"], coord["y"])
                         if coord else "—"))
        return

    if not _verdict["ok"]:                     # PRD #124：干跑只报告，真发硬拦
        raise SystemExit("[err] " + FCG.block_reason(
            _verdict, "xhs", d.get("title") or ""))
    strategy, clicked = _click_publish(sub)
    print("点发布（策略=%s）" % strategy)
    if not clicked and (strategy.startswith("btn-disabled")
                        or strategy.startswith("btn-no-publish")):
        raise SystemExit(
            "[err] 发布按钮点不了（%s）—— 多半是标题/正文/图片有没过校验的项，"
            "或这条草稿不给发。去浏览器看红色提示，别盲点。" % strategy)
    # 原固定 sleep(1.5)×20：改条件轮询（URL 落到已发布态即继续，最坏上限仍 30s）
    url_changed, _w = W.wait_until(
        lambda: url_published(str(sub.eval("location.href") or "")),
        30.0, gap=0.3)
    hit = _readback_published(sub, d.get("title"))
    r = evaluate_send(clicked, url_changed, hit)
    print("判定：%s —— %s" % (r["status"], r["reason"]))
    if r["status"] == "published":
        # match_drafts 返回 (matched, orphans)；对不上就是空列表，
        # 宁可不记账也不错记（错记会让已发过的案例被重复发布）。
        matched, _orphans = match_drafts([d])
        cid = (matched[0].get("id") or "") if matched else ""
        if cid:
            mark_published(cid)
            print("已记账：%s" % cid)
        else:
            print("[warn] 没对上案例 id，未记账（去 data/xhs_published.json 手动补）")
    else:
        print("[warn] 没确认发布成功，**没记账**。去浏览器核对。")


def cmd_drafts(args):
    """把草稿箱里真实的稿子拉回来对账，重建「已发记录」。"""
    drafts = fetch_drafts()
    if not drafts:
        print("草稿箱里没读到任何草稿。")
        return
    for i, d in enumerate(drafts, 1):
        d["seq"] = i
    print("草稿箱里 %d 条（最近在前）：" % len(drafts))
    for d in drafts:
        print("  %2d. %-26s %s" % (d["seq"], d["saved"], d["title"]))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(drafts, f, ensure_ascii=False, indent=2)
        print("\n原始清单已写：%s" % args.json)
    matched, orphans = match_drafts(drafts)
    print("\n对上案例 %d 条，孤儿草稿（认不出案例）%d 条"
          % (len(matched), len(orphans)))
    if orphans:
        for d in orphans:
            print("  ? %s %s" % (d["saved"], d["title"]))
    # 同一个案例可能有多份草稿，drafts 已是最近在前，这里只留最新那份
    latest, dup = {}, []
    for d in matched:
        if not d["id"]:
            continue
        if d["id"] in latest:
            dup.append(d)
        else:
            latest[d["id"]] = d
    if dup:
        print("\n重复草稿（同一案例多份，保留时间最新的那份）：")
        for d in dup:
            print("  旧 · %s  %s  → %s" % (d["saved"], d["title"], d["id"]))
        print("  想清掉就把上面几条的时间填进 out/xhs/del_dup_drafts.py 的 TARGETS，"
              "跑 python out/xhs/del_dup_drafts.py --go")
    if args.write:
        for cid in latest:
            _mark(_draft_file(), cid)
        print("\n已把 %d 个案例写进 data/xhs_drafts.json（待发队列会跳过它们）"
              % len(latest))
    else:
        print("（dry-run。加 --write 把对上的 %d 条写进已发记录）" % len(matched))


# ---- 草稿箱删除（2026-09-28 加：替换全部旧水印草稿用） ----
# 卡片结构（2026-09-28 探针实测）：
#   .draft-info > .draft-info-desc(.draft-title-text + .draft-time)
#              > .draft-actions > .btn(svg+span「编辑」) + .btn(svg+span「删除」)
# DOM 顺序最新在前，btns[0] 即最新一条。

# 草稿箱删除按钮是 Vue 组件，合成 jclick 无效（2026-09-28 实测返回 null 且
# 无效果）——只能定位坐标后走 CDP Input.dispatchMouseEvent 真实点击。
# ⚠️ 定位时必须过滤可见性（width/height>0）**且**落在视口内：页面上有隐藏
# 副本（display:none），不滤会拿到布局坐标 x=2566（视口外），真实鼠标点了
# 个寂寞（2026-09-28 踩坑）。
_JS_PURGE_CONFIRM_COORD = """(function(){
  var cands=[].slice.call(document.querySelectorAll(
        'button, [class*=btn], [class*=confirm] *, [class*=modal] *, [class*=pop] *'))
    .filter(function(e){
      var t=(e.innerText||'').trim();
      var r=e.getBoundingClientRect();
      return (t==='确定'||t==='确认'||t==='删除') && r.width>0 && r.height>0 &&
             r.width<400 && e.children.length<4; });
  if(!cands.length) return null;
  var r=cands[cands.length-1].getBoundingClientRect();
  return JSON.stringify({x:Math.round(r.left+r.width/2),
                         y:Math.round(r.top+r.height/2)});
})()"""


def _real_click(sub, coord):
    """坐标真实点击（moved → pressed → released）。"""
    xx, yy = int(coord["x"]), int(coord["y"])
    sub.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": xx, "y": yy})
    time.sleep(0.18)
    sub.send("Input.dispatchMouseEvent",
             {"type": "mousePressed", "x": xx, "y": yy,
              "button": "left", "clickCount": 1})
    time.sleep(0.12)
    sub.send("Input.dispatchMouseEvent",
             {"type": "mouseReleased", "x": xx, "y": yy,
              "button": "left", "clickCount": 1})


_JS_PURGE_FIND = """(function(WANT){
  // 找一张草稿卡片（.draft-item），取它的「删除」按钮；WANT 为空取最新一张
  var items=[].slice.call(document.querySelectorAll('.draft-item'));
  if(!items.length) return null;
  for(var i=0;i<items.length;i++){
    var tt=items[i].querySelector('.draft-title-text');
    var t=(tt&&tt.innerText||'').trim();
    if(WANT && t.indexOf(WANT)<0) continue;
    var bs=[].slice.call(items[i].querySelectorAll('.draft-actions .btn'))
      .filter(function(b){
        if((b.innerText||'').trim().indexOf('删除')<0) return false;
        var r=b.getBoundingClientRect();
        return r.width>0 && r.height>0;   // 只滤隐藏副本，不要求已在视口
      });
    if(bs.length){
      // 先把整张卡滚进视口，再把删除按钮滚到正中——深位草稿的按钮原本在视口外
      items[i].scrollIntoView({block:'center'});
      bs[0].scrollIntoView({block:'center'});
      return JSON.stringify({title:t, n:1});
    }
  }
  return null;
})(%s)"""

_JS_PURGE_FIND_COORD = """(function(WANT){
  var items=[].slice.call(document.querySelectorAll('.draft-item'));
  if(!items.length) return null;
  for(var i=0;i<items.length;i++){
    var tt=items[i].querySelector('.draft-title-text');
    var t=(tt&&tt.innerText||'').trim();
    if(WANT && t.indexOf(WANT)<0) continue;
    var bs=[].slice.call(items[i].querySelectorAll('.draft-actions .btn'))
      .filter(function(b){
        if((b.innerText||'').trim().indexOf('删除')<0) return false;
        var r=b.getBoundingClientRect();
        return r.width>0 && r.height>0 && r.left>=0 &&
               r.left<window.innerWidth && r.top>=0 && r.top<window.innerHeight;
      });
    if(bs.length){
      var r=bs[0].getBoundingClientRect();
      return JSON.stringify({title:t,
        x:Math.round(r.left+r.width/2), y:Math.round(r.top+r.height/2)});
    }
  }
  return null;
})(%s)"""


def _WIN_H(sub):
    try:
        return int(sub.eval("window.innerHeight") or 0)
    except Exception:
        return 1035


def _purge_one(sub, want=None):
    """删掉一张草稿。want 是标题片段时删第一张命中的，否则删最新一张。"""
    w = json.dumps(want or "", ensure_ascii=False)
    coord = None
    for _ in range(4):        # 深处的卡片按钮在视口外，滚动后要再量
        found = _js(sub, _JS_PURGE_FIND % w)
        if not found:
            return "nobtn"
        time.sleep(0.9)
        coord = _js(sub, _JS_PURGE_FIND_COORD % w)
        if isinstance(coord, dict) and coord.get("x") and coord.get("y") \
                and 0 <= coord["y"] < _WIN_H(sub):
            break
        coord = None
    if not isinstance(coord, dict) or not coord.get("x"):
        return "nobtn"
    _real_click(sub, coord)
    time.sleep(1.4)
    cc = _js(sub, _JS_PURGE_CONFIRM_COORD)
    if isinstance(cc, dict) and cc.get("x"):
        _real_click(sub, cc)          # 有确认框就点掉
    time.sleep(2.2)
    left = _js(sub, JS_CARDS) or []
    return "ok" if isinstance(left, list) else "stuck"


def cmd_purge(args):
    """删小红书草稿箱里的草稿。默认 dry-run 只列清单；--all 全删。"""
    sub = _draft_cdp()
    cards = fetch_drafts(sub)
    if not cards:
        print("草稿箱已空，没东西可删。")
        return
    print("草稿箱共 %d 条（最新在前）：" % len(cards))
    for i, d in enumerate(cards, 1):
        print("  %2d. %-26s %s" % (i, d["saved"], d["title"]))
    if args.dry or not args.all:
        print("\n（dry-run。确认清单没问题就加 --all 真删）")
        return
    limit = args.limit if args.limit > 0 else len(cards)
    want = getattr(args, "match", None) or None
    if want:
        cards = [c for c in cards if want in c["title"]]
        if not cards:
            print("\n标题含「%s」的草稿一条都没有，不删。" % want)
            return
        limit = min(limit, len(cards))
    print("\n开始删除，最多 %d 条%s…"
          % (limit, ("（标题含「%s」）" % want) if want else ""))
    n = fail = 0
    dropped = []
    while n < limit:
        before = fetch_drafts(sub)
        if not before:
            break
        head = before[0] if not want else next(
            (c for c in before if want in c["title"]), None)
        if head is None:
            break
        r = _purge_one(sub, want)
        after = fetch_drafts(sub)
        if r == "ok" and len(after) < len(before):
            n += 1
            print("  [%d] 已删：%s" % (n, head["title"]))
            cid = _card_to_cid(head.get("title"))
            if cid and _unmark(_draft_file(), cid):
                dropped.append(cid)
                print("      本地状态已回退：%s 重新变成「未发」" % cid)
        else:
            fail += 1
            print("  [warn] 没删掉（%s）：%s" % (r, head["title"]))
            if fail >= 3:
                print("连续 3 条失败，停下。可能弹了新样式的确认框，去浏览器看一眼。")
                break
    print("\n完成：删了 %d 条，草稿箱剩 %d 条。"
          % (n, len(fetch_drafts(sub) or [])))
    if dropped:
        print("状态回退 %d 条（可重新 publish）：%s"
              % (len(dropped), "、".join(dropped)))


def cmd_reap(args):
    """关残留编辑器页 + 体检空壳草稿。

    为什么要有这条命令（2026-11-02）：草稿箱里反复冒出「暂无笔记标题」，
    根因是**编辑器页自己**在自动保存空白笔记，而 publish 从不关 tab。
    跑完 publish / send-draft 之后顺手 `reap` 一下，能立刻看出有没有漏。
    """
    n = reap_editors()
    if not n and not args.purge:
        print("没有残留的编辑页。")
    print("\n体检草稿箱…")
    sub = _draft_cdp()
    cards = fetch_drafts(sub) or []
    badge = _js(sub, """(function(){
      var es=[].slice.call(document.querySelectorAll('*')).filter(function(x){
        return /^图文笔记\\(\\d+\\)$/.test((x.innerText||'').trim()); });
      return es.length ? (es[es.length-1].innerText||'').trim() : '?';})()""")
    empt = [d for d in cards if not (d.get("title") or "").strip()
            or "暂无笔记标题" in (d.get("title") or "")]
    print("徽标 %s · 卡片 %d 条 · 无标题 %d 条" % (badge, len(cards), len(empt)))
    for d in empt:
        print("  · %s | %s" % (d.get("saved"), d.get("title")))
    if not empt:
        print("没有空壳草稿。")
        close_own_tab(sub)
        return
    if not args.purge:
        print("\n（只看不动。加 --purge 真删）")
        return
    cmd_purge(argparse.Namespace(dry=False, all=True, limit=0,
                                 match="暂无笔记标题"))


def cmd_queue(args):
    """看看接下来会发哪几条（不连浏览器、不花钱）。"""
    todo = pending_cases(need_cards=not args.fresh)
    n = max(1, args.near)
    if not todo:
        print("待发队列是空的。")
        return
    print("待发 %d 条（最新的在最上），当前取前 %d 条：\n" % (len(todo), n))
    for c in todo[:n]:
        has = os.path.isfile(os.path.join(OUT, c["id"], "note.json"))
        print("  %-24s %-28s %s" % (c["id"], c.get("name", ""),
                                    "" if has else "（没卡片，会现造）"))
    print("\n要发就跑：python scripts/xhs_publish.py publish --near %d" % n)


def _pub_file():
    return os.path.join(ROOT, "data", "xhs_published.json")


def _published_ids():
    """优先从 SQLite ledger 读 xhs 平台 published 记录；db 无数据时回退 JSON。

    返回格式与原 `xhs_published.json` 兼容：id 列表。
    """
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, "xhs", state="published")
        if posts:
            return [p["case_id"] for p in posts]
    except Exception:
        pass
    finally:
        db.close_conn()

    # fallback：从 JSON 读（迁移期兼容旧数据）
    p = _pub_file()
    if not os.path.isfile(p):
        return []
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:
        return []
    if isinstance(d, dict):
        return list(d.keys())
    return [x.get("id") for x in d if isinstance(x, dict) and x.get("id")]


def _published_case_ids_union():
    """已发表案例 id 的**并集**（SQLite + JSON 快照），供 FIFO 剔重。

    🚨 `_published_ids()` 是「db 有数据就只认 db」的迁移期读口：本机 db 只有
       8 条 xhs published、JSON 快照却有 32 条 ⇒ 拿它做剔重会漏掉 24 个已发
       案例。FIFO 判重必须取并集（与 B站二号「两本账并集算配额」同口径）。

    📌 11-07 起其余 FIFO 入口统一走 `fifo_dedupe.published_case_ids()`；
       本函数保留是因为 6 项既有单测按它 mock，且实测与共用读口**逐条一致**
       （`test_fifo_dedupe.TestXhsSameCaliber` 锁死，真库 33 条）。别改口径。
    """
    ids = set(x for x in (_published_ids() or []) if x)
    p = _pub_file()
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            rows = (list(d.keys()) if isinstance(d, dict)
                    else [e.get("id") for e in d if isinstance(e, dict)])
            ids |= set(x for x in rows if x)
        except Exception:                                    # noqa: BLE001
            pass
    return ids


def mark_published(cid):
    """记账：xhs published。优先写 SQLite，双写 JSON 快照（供旧脚本只读兼容）。

    🚨 2026-11-07：FIFO 挑出同案例旧稿重复发布时，这里对**已 published** 的
       记录照样 `upsert_post` ⇒ 把 9-30 的 `published_at` 洗成当天（拿 now
       覆盖历史快照日）。幂等记录整条跳过，与 JSON 层 `_mark` 同语义。

    🚨 2026-11-09（PRD #107）：小红书发布接口不返回 noteId，所以这里
       `remote_id` 先留空 —— **不许猜、不许拿标题凑**。发布后跑
       `python -X utf8 scripts/xhs_backfill_remote_ids.py --yes`
       按平台 `user/posted?tab=0` 全量列表做三方逐字配对回填（缺省干跑）；
       `url` 在公开页被风控时一律留空不编。⛔ 别用
       `xhs_sync_ledger.py --apply` 回填：它会整本重建镜像、丢 `title_old`
       等扩展字段并回写全库 SQLite。
    """
    conn = db.get_conn()
    try:
        old = db.get_post(conn, cid, "xhs")
        if (old or {}).get("state") == "published":
            _mark(_pub_file(), cid)
            return
        db.upsert_post(conn, cid, "xhs", {
            "state": "published",
            "remote_id": "",
            "url": "",
            "title": "",
            "draft_id": "",
            "attempt": 0,
            "published_at": time.strftime("%Y-%m-%d %H:%M"),
            "updated_at": time.strftime("%Y-%m-%d %H:%M"),
            "note": "",
        })
    finally:
        db.close_conn()
    _mark(_pub_file(), cid)  # 双写 JSON 快照


def _draft_file():
    return os.path.join(ROOT, "data", "xhs_drafts.json")


def mark_drafted(cid):
    """记账：xhs draft（进过草稿箱也算「发过了」，避免重复生成草稿）。
    优先写 SQLite，双写 JSON 快照（供旧脚本只读兼容）。"""
    conn = db.get_conn()
    try:
        db.upsert_post(conn, cid, "xhs", {
            "state": "draft",
            "remote_id": "",
            "url": "",
            "title": "",
            "draft_id": "",
            "attempt": 0,
            "published_at": time.strftime("%Y-%m-%d %H:%M"),
            "updated_at": time.strftime("%Y-%m-%d %H:%M"),
            "note": "",
        })
    finally:
        db.close_conn()
    _mark(_draft_file(), cid)  # 双写 JSON 快照


def _unmark(p, cid):
    """把 cid 从「已发过」名单里去掉。返回是否真的改动了。

    为什么需要（2026-09-30 补）：`mark_drafted` 是**只增不减**的 —— 删掉远端
    草稿后本地还记着「发过了」，而 `_drafted_ids` 正是 publish 的幂等判据，
    于是这条永远不会再被发出去。实测：purge 删掉 MORT 的小红书草稿后，
    `publish_multi run mort --platforms xhs` 直接说「没有待发的」。

    两层都要动（2026-11-03 修回）：
    - SQLite `platform_posts`：真值，purge 后必须删掉，否则 db 侧仍算「发过」
    - JSON 快照：仍被 `xhs_delete` / 手工排查读取，保持同步
    测试会传临时路径进来，那种情况下不碰真库（`p` 不是两个真台账之一就跳过）。
    """
    # --- SQLite ledger 层删除（仅对真台账生效） ---
    if p in (_pub_file(), _draft_file()):
        state = "published" if p == _pub_file() else "draft"
        conn = db.get_conn()
        try:
            conn.execute(
                "DELETE FROM platform_posts WHERE case_id=? AND platform='xhs' AND state=?",
                (cid, state))
            conn.commit()
        except Exception as e:                         # noqa: BLE001
            sys.stderr.write("⚠ xhs 删 db 记录失败(%s)：%s\n" % (cid, e))
        finally:
            db.close_conn()

    # --- JSON 快照层删除 ---
    entries, nl, was_dict = _load_ledger(p)
    rest = [e for e in entries if e["id"] != cid]
    if len(rest) == len(entries):
        return False
    _write_ledger(p, rest, nl, was_dict)
    return True


def _card_to_cid(title):
    """草稿卡片标题 → 本地 case id。

    小红书草稿标题格式是「<传播力钩子>：<产品名/一句话定位>」（如
    「月收$84：AI」），和产品名是两回事，所以只能靠 out/xhs/*/note.json
    的标题反查。查不到就返回 None —— 宁可不改状态文件，也不要错删别人的
    记录（那会让已发过的案例被重复发布）。
    """
    t = (title or "").strip()
    if not t:
        return None
    base = os.path.join(ROOT, "out", "xhs")
    if not os.path.isdir(base):
        return None
    norm = lambda s: re.sub(r"\s+", "", s or "")
    for d in sorted(os.listdir(base)):
        f = os.path.join(base, d, "note.json")
        if not os.path.isfile(f):
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                j = json.load(fh)
        except Exception:
            continue
        ti = norm(j.get("title"))
        if ti and (ti == norm(t) or ti in norm(t) or norm(t) in ti):
            return d
    return None


def _load_ledger(p):
    """读台账 → (条目 list, 行尾符, 原形态)。

    ⚠ 行尾按原文件走（本仓库 LF/CRLF 并存），写错行尾 = git 里
       多一份全文件 diff。
    ⚠ **原形态必须带出来**：老台账可能是 dict（{"id": {...}}），
       写回时要保持 dict，不能顺手归一成 list —— 那会让下游按
       dict 读的代码（`_drafted_ids`/`_published_ids` 都兼容两种）
       之外的东西失效，也等于擅自改用户数据文件。
    """
    raw = b""
    if os.path.isfile(p):
        with open(p, "rb") as f:
            raw = f.read()
    lf = raw.count(b"\n") - raw.count(b"\r\n")
    crlf = raw.count(b"\r\n")
    nl = "\r\n" if crlf > lf else "\n"
    try:
        d = json.loads(raw.decode("utf-8")) if raw.strip() else []
    except Exception:                                     # noqa: BLE001
        d = []
    was_dict = isinstance(d, dict)
    if was_dict:
        d = [{"id": k, "at": v} for k, v in d.items()]
    if not isinstance(d, list):
        d = []
    now = time.strftime("%Y-%m-%d %H:%M")
    norm = []
    for e in d:
        if isinstance(e, dict) and e.get("id"):
            item = {"id": e["id"], "at": e.get("at") or now}
            # 扩展字段（note_id / title / note …）必须原样带过去：
            # 对账脚本 `xhs_sync_ledger.py` 会把它们写进台账，这里归一化时
            # 丢掉的话，下一次 `mark_published` 就把对账信息全抹了
            # （2026-10-18 加，别为了「结构干净」又删掉）
            for k, v in e.items():
                if k not in item and v is not None:
                    item[k] = v
            norm.append(item)
        elif isinstance(e, str) and e:                    # 纯 id 老格式
            norm.append({"id": e, "at": now})
    return norm, nl, was_dict


def _write_ledger(p, entries, nl, was_dict=False):
    """⚠ `newline=""` 必须显式给：Windows 文本模式会把 \n 翻成 \r\n，
    行尾控制权就没了。
    ⚠ 2026-10-20 补末尾换行保留：`json.dumps` 的产物不带末尾 \\n，而
       `xhs_published.json` 历来以换行结尾（判据同
       `ledger._write_file`）。不判就平白丢一个换行，git diff 里
       显示 "No newline at end of file"。
    """
    obj = ({e["id"]: e.get("at") for e in entries} if was_dict else entries)
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    tail = ""
    if os.path.isfile(p):
        with open(p, "rb") as f:
            if f.read().endswith(b"\n"):
                tail = nl
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", nl) + tail)


def _mark(p, cid):
    """把案例追加进台账（草稿 / 已发布共用）。

    ⚠⚠ 2026-10-15 修「台账历史被毁」：旧实现只取 id 列表、丢掉每条原有的
       `at`，追加一条就把**整本台账的发布时间**全部重写成当前时间
       （实测：追 1 条新案例，几十条老记录全变成当天时间）
       ⇒ `data/xhs_drafts.json` 的 `at` 完全不可信，只能拿 id 集合当幂等
       判据。现改为保留旧条目原值，只给新条目打时间戳。
       与头条 `toutiao_publish._mark` 同构（那边 10-14 已修，有回归测试）。
    """
    entries, nl, was_dict = _load_ledger(p)
    if any(e["id"] == cid for e in entries):              # 幂等：原样返回不重写
        return
    entries.append({"id": cid, "at": time.strftime("%Y-%m-%d %H:%M")})
    _write_ledger(p, entries, nl, was_dict)


def _drafted_ids():
    """优先从 SQLite ledger 读 xhs 平台 draft 记录；db 无数据时回退 JSON。

    返回格式与原 `xhs_drafts.json` 兼容：id 列表。
    """
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, "xhs", state="draft")
        if posts:
            return [p["case_id"] for p in posts]
    except Exception:
        pass
    finally:
        db.close_conn()

    # fallback：从 JSON 读（迁移期兼容旧数据）
    p = _draft_file()
    if not os.path.isfile(p):
        return []
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:
        return []
    if isinstance(d, dict):
        return list(d.keys())
    return [x.get("id") for x in d if isinstance(x, dict) and x.get("id")]


def pending_cases(need_cards=True):
    """待发队列：还没进过小红书的案例，库里最新的排最前。

    need_cards=True 时只算已 build 过（有 note.json）的；
    False 则连没生成卡片的也算，交给出发前自动 build。

    ⚠ 排序口径见 `multiplatform/queue.py`（2026-10-21 修）：此前是
    `todo[::-1]`，而 `cases.json` 本来就是新的在前 —— 取反之后实际发的是
    **最旧的那批**，与注释和 `queue` 打印全都相反。
    """
    skip = set(_published_ids()) | set(_drafted_ids())
    built = set()
    if os.path.isdir(OUT):
        for d in os.listdir(OUT):
            if os.path.isfile(os.path.join(OUT, d, "note.json")):
                built.add(d)
    todo = [c for c in load_cases() if c["id"] not in skip]
    if need_cards:
        todo = [c for c in todo if c["id"] in built]
    return Q.newest_first(todo)


# ---- build -----------------------------------------------------------------

def cmd_build(args):
    cases = load_cases()
    if args.case:
        # fuzzy 版带游戏仓兜底（2026-11-18）：ext-ep-* 认游戏稿
        todo = [find_case_fuzzy(args.case)]
    else:
        todo = list(cases)
    # 2026-12-26 统一后游戏稿也走 5 卡渲染 ⇒ 两类都要起渲染 Chrome
    proc = ensure_chrome(BUILD_PORT)
    used = set()
    try:
        for i, c in enumerate(todo, 1):
            note = build_case(BUILD_PORT, c, used=used)
            print("[%d/%d] %-22s 标题《%s》 正文 %d 字 · %d 张卡片"
                  % (i, len(todo), c["id"], note["title"],
                     len(note["body"]), len(note["images"])))
    finally:
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
    cmd_preview(args)


def main():
    ap = argparse.ArgumentParser(description="小红书笔记生成/发布")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--case")
    b.add_argument("--all", action="store_true")
    b.set_defaults(fn=cmd_build)
    p = sub.add_parser("preview")
    p.set_defaults(fn=cmd_preview)
    dd = sub.add_parser("drafts",
                        help="把草稿箱里真实的稿子拉回来对账（重建已发记录）")
    dd.add_argument("--json", help="额外把原始清单写到这个路径")
    dd.add_argument("--write", action="store_true",
                    help="把对上案例的写进 data/xhs_drafts.json")
    dd.set_defaults(fn=cmd_drafts)
    pg = sub.add_parser("purge",
                        help="删草稿箱里的草稿（默认 dry-run 列清单，--all 真删）")
    pg.add_argument("--all", action="store_true", help="真删：从最新开始删到空")
    pg.add_argument("--limit", type=int, default=0,
                    help="最多删几条（0=不限，配 --all 先删几条试试）")
    pg.add_argument("--match", help="只删标题含这段的（比如清理空壳草稿）")
    pg.add_argument("--dry", action="store_true")
    pg.set_defaults(fn=cmd_purge)
    rp = sub.add_parser("reap",
                        help="关掉残留的发布编辑页并体检空壳草稿（不带 --purge 只报不动）")
    rp.add_argument("--purge", action="store_true",
                    help="顺手把「暂无笔记标题」且正文/图片都空的草稿删掉")
    rp.add_argument("--dry", action="store_true")
    rp.set_defaults(fn=cmd_reap)
    qq = sub.add_parser("queue", help="看看接下来会发哪几条（不动浏览器）")
    qq.add_argument("--near", type=int, default=5, help="预览条数，默认 5")
    qq.add_argument("--fresh", action="store_true",
                    help="把还没生成卡片的案例也算进来")
    qq.set_defaults(fn=cmd_queue)
    q = sub.add_parser("publish",
                       help="不带参数 = 发最近 1 条没发过的（--near 3 = 3 条）")
    q.add_argument("--case", help="案例 id，也认名字/标题片段（不用背 id）")
    q.add_argument("--near", type=int, default=1,
                   help="发最近几条没发过的，默认 1")
    q.add_argument("--all", action="store_true",
                   help="publish --all：把其余全部依次存成草稿")
    q.add_argument("--skip", help="额外跳过的 id，逗号分隔")
    q.add_argument("--dry", action="store_true")
    q.add_argument("--yes", action="store_true",
                   help="真发布（默认只存草稿）")
    q.add_argument("--tags", action="store_true",
                   help="尝试走话题浮层加标签（默认关闭：候选选择器对不上，"
                        "硬试会在正文末尾留下孤立 #）")
    q.add_argument("--no-original", action="store_true",
                   help="不勾选「原创声明」（默认会勾上）")
    q.add_argument("--keep", action="store_true",
                   help="沿用当前编辑页状态（默认重新导航，避免图/字叠加）")
    q.add_argument("--force-dup", dest="force_dup", action="store_true",
                   help="跳过「远端草稿箱已有同标题就不建」的保护，强制再存一份")
    q.set_defaults(fn=cmd_publish)
    sd = sub.add_parser(
        "send-draft",
        help="从草稿箱挑一条**正式发布**（默认取存入最久的一条）")
    sd.add_argument("--case", help="草稿标题里的关键词（也认案例 id/名字片段）")
    sd.add_argument("--title", help="草稿标题（精确/包含匹配）")
    sd.add_argument("--fix-images", action="store_true",
                    help="有裂图时用本地卡片图重传（⚠ 未实现，当前只提示）")
    sd.add_argument("--force", action="store_true",
                    help="跳过图片体检直接发。⚠ 仅限已知安全的场景：2026-10-20 "
                         "已实锤小红书草稿图「裂」是 ORB 跨域拦截的**显示假象**"
                         "（图片本体在服务端、走 fileId，发布不受影响）。不要拿它"
                         "去盖真裂图。发完用 drafts/笔记管理核对一下。")
    sd.add_argument("--dry", action="store_true",
                   help="只开到编辑器并体检图片，不点发布")
    sd.add_argument("--keep-tab", action="store_true",
                    help="跑完别关标签页（默认关掉自己开的那个，避免 tab 堆积）")
    sd.set_defaults(fn=cmd_send_draft)
    args = ap.parse_args()
    # ⚠ 走 CDP 的子命令共用这一个自动启动入口（清代理 → 删 LOCK →
    # 带 --no-sandbox 起 Chrome for Testing → 轮询端口）。
    # 不做这步的话，`drafts` / `publish` / `purge` 在 Chrome 没起时
    # 只会报一句「连不上 9222」然后让人自己去开浏览器（实测踩过）。
    # 纯离线子命令（build/queue/preview）不需要浏览器。
    if getattr(args, "cmd", "") not in ("build", "queue", "preview"):
        try:
            # ⚠ 小红书的登录态在 `chrome-debug-profile`，**不是**公众号那个
            # ChromeCDP（那里草稿箱是 0 条）。拿错 profile 的症状：
            # CDP 连得上、页面能开，但草稿箱空/被重定向到登录页。
            import chrome_cdp_launch as _L
            import wechat_publish as _wp
            _wp._autostart_chrome_if_needed(
                PUB_PORT, profile=_L.PLAT_PROFILE)
        except SystemExit:
            raise
        except Exception as e:
            print("[warn] autostart 失败: %s" % e)
    args.fn(args)


if __name__ == "__main__":
    main()
