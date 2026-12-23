#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公众号「纯函数层」：标题清洗、正文组装、封面文案/主题、判定纯逻辑。

2026-12-14 从 wechat_publish.py 原样搬出（P1-3 平台脚本分层）。
此前它们埋在 5400 行的 wechat_publish.py 里，单测只能整只脚本一起 import，
测不动。搬出后：
  · 本模块是 `wechat_publish.py` 的**纯函数层**：不碰 CDP、不写盘、不写台账、
    不联网、不 print；只读文件仅限 `extract_article` 的入参路径与
    `load_all_case_ids` 读 `data/cases.json`（只读）。可直接离线单测。
  · `wechat_publish.py` 顶部用 `from wechat_text import (...)` [re-export]，
    调用方（`import wechat_publish as wp`）照旧 `wp.xxx`，零改动。
  · 少数依赖 wechat_publish 可变全局（`_COVER_TAG` / `_COVER_KICKER` /
    `_ALL_IDS_CACHE` / `_manual_title`）的入口在原文件留**薄包装**，
    把全局值作参数传进来 —— 本模块内**不读**任何调用方模块级全局，保证纯。
  · 如需改标题规则/样式白名单/封面文案/判定口径，改这里；调用方通过
    wechat_publish 的 re-export 自动获得。

与 `cdp_core.py`（2026-11-20 拆出的 CDP 基座）同一条约定：先搬、行为不变，
再谈重构。
"""
import json
import os
import re
import time

from _bootstrap import DATA  # noqa: E402  统一入口样板（P1-1）


# ======================================================================
# 基础工具 / 标题清洗
# ======================================================================
def strip_tags(s):
    return re.sub(r"<[^>]+>", "", s or "")


def make_wechat_title(c, manual_title=None):
    """从 cases.json 生成适合公众号的简洁标题（≤64 字，优先 ≤30 字）。

    规则：手改过的优先；否则名字 + one_liner 最简。
    例：Insect Bite ID → "Insect Bite ID：用 AI 识别虫咬类型"

    ⚠⚠ 2026-10-14：红线（标题禁金额/收入指标）——
    不再在标题追「，月收 $X」/「，累计 $X」。金额数字是正文该讲的事，
    放进标题既违反红线、也容易被平台判营销感过重。标题只放「产品名：一句话描述」。
    （头条标题以本函数为候选，故一并受益。）

    `manual_title`：可调用的手工标题查询（`cid -> str|None`）。原文件把
    `wechat_publish._manual_title` 注入进来，保 `wp._manual_title` 的
    monkeypatch 语义（`_oneoff/swap_wx_divine_to_nethack_1203.py` 在用）。
    """
    import make_article as _ma
    manual = manual_title(c.get("id")) if callable(manual_title) else None
    if manual:
        return _ma.strip_title_money(manual)
    name = (c.get("name") or "").strip()
    one = _ma.strip_title_money((c.get("one_liner") or "").strip())

    def _ok(t):
        return t and len(t) <= 64

    if name and one:
        t = "%s：%s" % (name, one)
        if _ok(t):
            return _ma.strip_title_money(t)
    if name:
        return _ma.strip_title_money(name[:64])
    return _ma.strip_title_money((c.get("id") or "untitled")[:64])


# ---- 微信编辑器（ProseMirror）样式白名单 ------------------------------
# 公众号新版编辑器会净化粘贴进来的 HTML：class / id 基本无效，<style>/<link>
# 必丢，渐变 / 阴影 / flex / 定位 / 伪元素等一律被吃。唯一能活下来的是
# 「内联 style 里的这几十个属性」。所以正文不是「写得越漂亮越好」，而是
# 必须主动降级到白名单内，否则保存后就是一坨无样式文字。
WX_STYLE_KEEP = (
    "color", "font-size", "font-weight", "font-style", "font-family",
    "line-height", "text-align", "text-indent", "text-decoration",
    "letter-spacing", "white-space", "word-break",
    "background", "background-color",
    "padding", "padding-top", "padding-right", "padding-bottom",
    "padding-left",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "border", "border-top", "border-right", "border-bottom", "border-left",
    "border-radius", "border-color", "border-width", "border-style",
    "border-top-left-radius", "border-top-right-radius",
    "border-bottom-left-radius", "border-bottom-right-radius",
    "opacity", "vertical-align",
    # ↓ 这一组以前被 WX_STYLE_DROP 拉黑，理由是「微信一定会吃」——**那是猜的**。
    #   2026-09-21 在真实编辑器里逐条实测（tmp/probe_wxstyle*.py）：
    #   送进去 → 保存草稿 → 重载读回，编辑器解析结果与服务端存储结果完全一致，
    #   display:flex / justify-content / float / inline-block / width / clear
    #   全部原样保留。所以「标签左、数值右」的两端对齐、定宽栏、卡片圆角都能用，
    #   不必再拿「······」凑位。唯一真会被剔除的是**里面没有文字的空 span**
    #   （整块连属性一起消失，塞零宽字符也救不回）→ 进度条那类空盒子方案不可行。
    "display", "float", "clear",
    "justify-content", "align-items", "align-self",
    "flex-direction", "flex-wrap",
    "width", "height", "max-width", "min-width",
)

# 一定会丢 / 一定会出问题的属性，显式拉黑（即使上面白名单里出现过）。
# 定位类（position/top/overflow）与装饰类（transform/渐变/阴影/动画）实测确实留不住，
# 且它们留一半反而会错位，继续拉黑。
WX_STYLE_DROP = (
    "position", "top", "left", "right", "bottom", "z-index",
    "transform", "transition", "animation",
    "box-shadow", "background-image", "background-size", "background-position",
    "gap", "grid", "grid-template", "overflow", "flex", "flex-grow", "flex-shrink",
    "max-height", "min-height", "filter", "list-style", "content",
)

# 少数属性只放行确定的取值，避免误用（比如 display:none 把内容藏了）。
WX_STYLE_VALUE_OK = {
    "display": ("flex", "inline-block", "inline-flex", "block", "inline"),
    "float": ("left", "right", "none"),
    "justify-content": ("space-between", "space-around", "space-evenly",
                        "center", "flex-start", "flex-end"),
    "align-items": ("center", "flex-start", "flex-end", "baseline", "stretch"),
}


def sanitize_style(style):
    """把一段 CSS 声明收敛到微信认的白名单属性。"""
    if not style:
        return ""
    out = []
    for decl in (style or "").split(";"):
        if ":" not in decl:
            continue
        prop, _, val = decl.partition(":")
        prop, val = prop.strip().lower(), val.strip()
        if not prop or not val:
            continue
        if prop.startswith("-"):          # -webkit- / -moz- 前缀
            continue
        if prop in WX_STYLE_DROP:
            continue
        if prop not in WX_STYLE_KEEP:
            continue
        if "gradient" in val or "url(" in val:   # 渐变 / 外链图 必丢
            continue
        # !important 没必要（正文就我们一份样式），留着反而可能被编辑器拦下整条声明
        val = re.sub(r"\s*!\s*important\s*$", "", val, flags=re.I).strip()
        if not val:
            continue
        ok_vals = WX_STYLE_VALUE_OK.get(prop)
        if ok_vals is not None:
            head = val.lower().replace("!important", "").split()
            if not head or head[0] not in ok_vals:
                continue
        out.append("%s:%s" % (prop, val))
    return ";".join(out)


def pm_safe_body(html):
    """把文章 HTML 降级成「微信编辑器认得住」的稿子。

    与浏览器预览版的区别：预览版可以随便用 section/div + 渐变 + flex，
    公众号稿必须：容器 unwrap（div/section 会被整块吞）、样式收敛到内联
    白名单、去掉 h1（标题单独填在标题区）。

    关键：不是把 style 全删（那会变成一坨没样式的字），而是把 style
    「过滤」到只剩微信支持的那几个属性，这样颜色和字号能活下来。
    """
    if not html:
        return ""
    # script / style / link 必丢，直接砍掉内容
    html = re.sub(r"<(script|style|link)[^>]*>.*?</\1>", "", html,
                  flags=re.S | re.I)
    html = re.sub(r"<(script|style|link)[^>]*/?>", "", html, flags=re.I)
    # 注释（含 build 时的标题/摘要建议注释）不进正文
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    # Markdown 残留的 **加粗** / *斜体* → 语义标签
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html, flags=re.S)
    html = re.sub(r"(?<![\*\w])\*(?!\*)([^\*\n]+?)\*(?![\*\w])",
                  r"<em>\1</em>", html)
    # h1：标题区已单独填，正文里不再重复（同时避免变成正文首行长标题）
    html = re.sub(r"<h1[^>]*>.*?</h1>", "", html, flags=re.S | re.I)
    # div / section 会被 ProseMirror 整块吞掉 → unwrap（只去标签，留内容）
    html = re.sub(r"</?(div|section|article|main|header|footer)\b[^>]*>",
                  "", html, flags=re.I)
    # 表格微信不认，塌成段落
    html = re.sub(r"</?(table|thead|tbody|tr|colgroup)\b[^>]*>",
                  "", html, flags=re.I)
    # <col> 是自闭合标签，上面那条（要求成对或独占的写法）漏掉它 ⇒ 会以裸标签
    # 留在正文里被编辑器原样显示。2026-10-22 实测：4 列表格塌完仍剩 4 个 <col>。
    html = re.sub(r"<col\b[^>]*/?>", "", html, flags=re.I)
    html = re.sub(r"<t[dh]\b[^>]*>", "<span>", html, flags=re.I)
    html = re.sub(r"</t[dh]>", "</span> ", html, flags=re.I)
    # class / id / data-* 微信不认，全清
    html = re.sub(r'\s+(class|id|data-[a-z-]+|on[a-z]+)="[^"]*"', "", html,
                  flags=re.I)
    # 核心：style 属性收敛到白名单（保留颜色/字号，丢掉 flex/渐变/定位）
    def _style_repl(m):
        new = sanitize_style(m.group(1))
        return ' style="%s"' % new if new else ""
    html = re.sub(r'\sstyle="([^"]*)"', _style_repl, html, flags=re.I)
    # 空样式属性 / 多余空白
    html = re.sub(r'\sstyle=""', "", html)
    html = re.sub(r"\n\s*\n+", "\n", html)
    return html.strip()


# ==========================================================================
# 封面主题 / 封面文案：项目名 + 一句话介绍（**不含金额**）
# ==========================================================================
# 封面主题：(底色, 右侧色块, 强调色)。三色都刻意**避开近黑区**。
# 旧版用线性渐变 #0f2b1c -> #0d1117，两端亮度都在 0~40，整图只跨约 20 个色阶，
# 显示端只要把暗部提一档，量化台阶就变成肉眼可见的斜向色带（2026-09-21 实测）。
COVER_THEMES = [
    ("#10362c", "#1d5f4a", "#5fe3a6"),     # 松绿
    ("#221b3d", "#3b2c66", "#b79bff"),     # 紫罗兰
    ("#0f2c40", "#1c4f6e", "#6cc7f0"),     # 深海蓝
    ("#3a2418", "#5e3a22", "#f0a860"),     # 暖棕
    ("#2f2a12", "#554b1e", "#e8d46b"),     # 橄榄金
    ("#33182a", "#5a2745", "#ff9ecb"),     # 洋红
    ("#0d2b45", "#164a6b", "#7fd4ff"),     # 天青
    ("#2b1f0d", "#5a421a", "#ffc861"),     # 琥珀
    ("#1d1035", "#3a1f6e", "#a8e0ff"),     # 靛蓝
    ("#0f3330", "#1d5f5c", "#5fe3d0"),     # 青玉
]

# 同一个 batch 里挨着发的新案例很容易撞色 —— 旧的 `sum(ord) % N` 哈希太弱，
# 实测 mort（m=109×4+…）与 quran-unlock（q=113…）字符数差异刚好抵消，两条
# 都落到索引 0，封面一模一样（2026-09-30 用户在头条后台发现）。
#
# 修法不是「换个更强的哈希」—— 那只能把概率压低，不能归零。真正的坑是
# **分配必须与调用范围无关**：`covers`（全量 39 条）和 `cover --case mort`
# （单条）如果各自从空状态开始探测，同一条案例两次跑会拿到不同颜色，
# 已发布的封面就会跟着变色。所以这里不记录「谁占了哪个槽」，而是把
# 整个 cases.json 的 id 顺序当作已占用的全集：探测时跳过**任何其他案例**
# 已经用掉的槽位，只跟自己比。这样单条跑和全量跑结果必然一致。
def load_all_case_ids(path=None):
    """库里全部案例 id（封面分配时当作「别人已占用的槽位」）。只读。"""
    if path is None:
        path = os.path.join(DATA, "cases.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        rows = data if isinstance(data, list) else list(data.values())
        return [str(r.get("id", "")) for r in rows
                if isinstance(r, dict) and r.get("id")]
    except Exception:                                    # noqa: BLE001
        return []


def cover_theme_for(cid, ids, themes=None):
    """给 case id 分配一个封面主题（纯函数：ids/themes 全部由调用方传入）。

    两条性质，缺一不可：

    1. **稳定** —— 结果只由 id 决定。全量跑和单条跑一致，改库也不会让
       已发布的封面变色。所以不能用「本次运行已占用了哪些槽」这种进程内
       状态，必须每次从 cases.json 全量重算。
    2. **相邻不同色** —— 39 条案例只有 10 套主题，全局互不撞色做不到
       （必然重复）。真正影响观感的是**挨着发的那两条别撞**（用户在
       头条草稿箱一眼就看出来了），所以按 cases.json 顺序做分配，
       每条避开**左右邻居的最终落点**（不是哈希起点 —— 邻居会顺移，
       拿起点当约束等于没约束，实测这样还剩 6 对相邻撞色）。

    撞色只留在不相邻的案例之间，隔若干条就看不到，不影响阅读。
    """
    themes = COVER_THEMES if themes is None else themes
    cid = str(cid)
    n = len(themes)
    ids = list(ids or [])
    h = [sum((j + 1) * ord(ch) for j, ch in enumerate(s)) % n for s in ids]
    try:
        pos = ids.index(cid)
    except ValueError:
        pos = -1

    def pick(i, avoid):
        """第 i 条在避开 avoid 的前提下取槽位（顺移，不重复）。"""
        for step in range(n):
            cand = (h[i] + step) % n
            if cand not in avoid:
                return cand
        return h[i] % n

    # 从头分配到 pos+1（多算一条后邻，它的落点才能被 pos 避开）
    end = min(pos + 2, len(ids))
    land = [None] * end
    for i in range(end):
        avoid = set()
        if i > 0:
            avoid.add(land[i - 1])
        if i + 1 < len(ids):
            # 后邻的落点由「它避开我」决定 —— 用它的哈希起点做预判，
            # 再加一条硬约束：它绝不会落在我这一条上（见下面对称处理）
            avoid.add(h[i + 1])
        land[i] = pick(i, avoid)
    # 修正：若 pos 与 pos+1 落点相同，后邻让位
    if pos + 1 < len(ids) and land[pos] == land[pos + 1]:
        for step in range(n):
            cand = (h[pos + 1] + step) % n
            if cand != land[pos]:
                land[pos + 1] = cand
                break
    return themes[land[pos]]


# 2026-10-02 用户要求：封面不要出现金额。`metrics.headline` 是**抓取当天
# 的快照**，数字会随站点自己变（与 TrustMRR 实测对不上也常见），
# 印在封面上等于印一个会过期的数字。
#
# ⚠ 放在公号共享模块而不是 toutiao_publish 的原因：避免循环 import
#   （toutiao → xhs 已存在，xhs不能再 → toutiao）。
#   头条、B站（复用头条 cover.png）、小红书、公众号四平台共用这一份。

# 封面描述里要剔掉的金额片段。
# ⚠ 只剔「金额本身」，**尽量不动 surrounding 语义** —— 但正则有漏网，
#   所以真正的正解是数据层写 `cover_desc`（见 cover_desc() 的优先级）。
_MONEY_TOKEN = re.compile(
    r"(?:[$￥€£]\s?[\d,]+(?:\.\d+)?\s?[KkMmBb]?)"      # $2.4K / $199
    r"|(?:\d[\d,]*(?:\.\d+)?\s?[KkMmBb]?\s?(?:万|亿)?"   # 25 万 / 3.57M
    r"(?:美元|美金|人民币|元|欧元|英镑))"
    r"|(?:[$￥€£]\s?[\d,]+(?:\.\d+)?)"
)

# 描述里的营收修饰语，剔金额后常留下空洞短语（实测 outrank 变废句）
_REVENUE_PHRASE = re.compile(
    r"(?:月入|年收入|年入|营收|月营收|收入|售价|定价|ARR|MRR)"
    r"\s*(?:达到|高达|超过|近|约|突破|达|是)?\s*"
)

# ---- 子句级清洗（2026-10-18 重做）------------------------------------------
# 旧做法 `_MONEY_TOKEN.sub("", raw)` 只剔「金额本身」，把单位和区间留在原地，
# 结果撕出半截句。实测 19/255 条封面文案成了废句，例如：
#   「…并定时发布：–199/月，万、2.7 万用户。」
#   「…开发者服务，万、145 个订阅。」
# 金额/指标是**整段**信息，剔半截必然留残渣 ⇒ 改为按子句判断：
# 整句只承载金额或指标就**整句丢弃**，剩下的自然句拼回去；拼不出一句像样
# 的话就返回空串（封面只显示项目名），绝不把半截句印上去。
_CLAUSE_SPLIT = re.compile(r"[：:，,；;。！!？?\n]")

# 金额（含「19€」这种符号后置写法）
# ⚠ 字符类必须同时含**全角 ￥（U+FFE5）与半角 ¥（U+00A5）**：
# 2026-11-04 实测 10 条封面文案里 8 条用的是半角 ¥（「做到 2026 年¥1.01亿」
# 「涨 10 倍到 ¥6，720万」），旧式 `[$￥€£]` 只认全角，整句判不成金额子句
# ⇒ 金额原样印在封面上。封面口径本来就是「不显示金额」，这里一并修掉。
_MONEY_ANY = re.compile(
    r"[$￥¥€£]\s?\d[\d,.，]*"
    r"|\d[\d,.，]*\s*[€£¥]"
    r"|\d[\d,.]*\s*[万千万亿]?\s*(?:美元|美金|人民币|元|欧元|英镑|刀)"
    # 中文约数金额（「做到几百万美金」）：没有阿拉伯数字前缀，
    # 上面的式子全都看不见 —— pdf-ai 实测就漏在这。
    # ⚠ `[百万千亿]` 必须允许**两个**字：「几百万」是「几」+「百万」，
    # 单字符类只吃掉「百」，剩下「万美金」就匹配不上（实测漏掉 pdf-ai）。
    r"|(?:几|数|十几|几十|上百|上千)\s*[百万千亿]{0,2}\s*(?:美元|美金|人民币|元|刀)"
    r"|(?:MRR|ARR|月入|年入|营收|收入|流水|定价|售价|客单价|要价|挂牌)"
    r"\s*[:：]?\s*[$￥€£]?\s*\d[\d,.]*\s*[KkMmBb万亿]?",
    re.I)

# 规模数字（用户数/订阅数也算会过期的快照，同样不上封面）
_COUNT_ANY = re.compile(
    r"\d[\d,.]*\s*[万千万亿]?\+?\s*个?\s*[新名位]?\s*"
    r"(?:用户|订阅者|订阅|付费用户|付费开发者|粉丝|下载量?|客户|企业客户)")

# 比率类指标（毛利 82% / 留存 42% / 倍数 3.4x）
_RATIO_ANY = re.compile(
    r"(?:毛利|留存|倍数|增速|环比|同比|转化率|付费率|估值)"
    r"\s*[:：]?\s*[+\-]?\d[\d.,]*\s*[%％倍xX]?")

# 只剩残渣的子句（剔完金额后常见）
_RESIDUE = re.compile(
    r"^(?:从|自|约|近|达|共|累计|一次性|月|年|起|以上|的|和|与|万|千|[KkMmBb]"
    r"|[/／](?:月|年|次|天)|\d+)$")


def _is_metric_clause(cl):
    """这一小句是否只承载「金额 / 规模 / 比率」这类会过期的快照。"""
    return bool(_MONEY_ANY.search(cl) or _COUNT_ANY.search(cl)
                or _RATIO_ANY.search(cl))


def _desc_from_text(raw):
    """从一句话里拼出「只讲它是干什么的」的封面文案。拼不出就返回空串。"""
    kept = []
    for cl in _CLAUSE_SPLIT.split(raw or ""):
        cl = cl.strip(" 　·-—–_")
        if not cl or _is_metric_clause(cl):
            continue
        # 剔掉嵌在叙述里的指标短语（如「拿下 100 万+ 用户」），再判残渣
        cl = _COUNT_ANY.sub("", cl)
        cl = re.sub(r"(?:做到|冲到|达到|拿下|累计)\s*$", "", cl).strip()
        cl = cl.strip(" 　·-—–、，,；;：:")
        if len(re.sub(r"[^\w\u4e00-\u9fff]", "", cl)) < 3 or _RESIDUE.match(cl):
            continue
        kept.append(cl)
    out = _tidy_desc("，".join(kept))
    # 2026-12-23：子句级丢弃 + 拼接后过破损守卫，破损就退掉最后一个子句
    import meta_scrub as MS
    if MS.text_edit_safe(raw, out, allow_number_loss=True)[0]:
        return out
    while kept:
        kept.pop()
        out = _tidy_desc("，".join(kept))
        if MS.text_edit_safe(raw, out, allow_number_loss=True)[0]:
            return out
    return ""


def _tidy_desc(s):
    """把剥掉金额后的残句收拾干净：去空洞介词/标点、压空白；破损即回退原文。"""
    import meta_scrub as MS

    def _edit(t):
        t = _REVENUE_PHRASE.sub("", t)
        t = re.sub(r"[，,]\s*(?:[，,]\s*)+", "，", t)     # 连续逗号压成一个
        t = re.sub(r"^\s*(?:的|和|与|、|，|,|；|;|·|-|—)+\s*", "", t)
        t = re.sub(r"\s+(?:的|和|与)\s*$", "", t)
        t = re.sub(r"[，,、；;·]\s*$", "", t)              # 结尾悬标点
        return re.sub(r"\s{2,}", " ", t).strip()

    out, _reason = MS.safe_text_edit(s, _edit, allow_number_loss=True)
    return out


def _strip_name_prefix(text, name):
    """去掉开头重复的项目名。

    封面第一行已经是大字号项目名，第二行再念一遍纯属浪费 —— 实测 38 条
    兜底路径（what_it_does 首句）都是「Demopolish帮助软件和 SaaS 创始人…」
    这种写法。只在整词命中时剥（名字 ≥3 字符、后面紧跟非字母数字）。
    """
    t = (text or "").strip()
    nm = (name or "").strip()
    if not t or len(nm) < 3:
        return t
    m = re.match(r"^\s*%s(?![A-Za-z0-9])\s*[，,：:、·\-—]?\s*" % re.escape(nm),
                 t, re.I)
    if not m:
        return t
    rest = t[m.end():].strip()
    return rest if len(re.sub(r"[^\w\u4e00-\u9fff]", "", rest)) >= 3 else t


def cover_desc(c):
    """封面第二行：项目的一句话介绍。**不含任何金额**。

    取值优先级（高→低）：
      1. `cover_kv.desc` —— 显式覆盖（沿用既有 cover_kv 机制）
      2. `cover_desc`   —— **数据层手写的封面专用文案（推荐）**
      3. `one_liner`    —— 39/39 全有值
      4. `what_it_does` 首句 —— 新案例漏填 one_liner 时的兜底
      5. 空串           —— **都没有就不显示这一行**（用户原话：
                        「如果没简要介绍，就不显示」）

    ⚠ 不要回退到 `metrics.headline`：那正是要移除的金额来源。
    ⚠ 不要用 `how_it_makes_money`：那是营收模型，答非所问。
    ⚠⚠ **one_liner 里本身可能嵌金额**（实测 4/39：shipfast $199、
      visualizee-ai $150/月→$8.6K、outrank 月入 30 万、pieter-levels
      25 万美元）。⇒ **正解是数据层写 `cover_desc` / `cover_kv.desc`**。
    ⚠⚠ 2026-10-18 修正：兜底不再做「剔金额 token」这种半截操作（会撕出
      「，万、」「–199/月」这类废句，实测命中 19 条），改为**子句级**丢弃
      （见 `_desc_from_text`）。one_liner 拼不出像样的一句话时，**继续往
      下试 `what_it_does` 首句**，不拿残句交差；都拼不出就返回空串。
    """
    ck = c.get("cover_kv") or {}
    d = (ck.get("desc") or "").strip()
    if d:
        return d
    d = (c.get("cover_desc") or "").strip()
    if d:
        # 手写文案里也常把项目名写在句首（"PROSP帮销售团队…"），封面第一行
        # 已是大字号项目名 —— 这里同样剥掉。`cover_kv.desc` 保留完全手控，
        # 不再二次加工（要原样显示就走那条路）。
        return _strip_name_prefix(d, c.get("name")) or d
    cands = []
    if (c.get("one_liner") or "").strip():
        # 去掉括注（常有「（数据来自公开披露）」这类尾注）
        cands.append(re.sub(r"（[^）]*）", "", c["one_liner"]))
    w = (c.get("what_it_does") or "").strip()
    if w:
        cands.append(re.split(r"[。！？!?；;]", w, 1)[0])
    for raw in cands:
        t = _strip_name_prefix(_desc_from_text(raw), c.get("name"))
        if t:
            return t
    return ""


def _text_em_width(s):
    """估算一段文字占多少 em（字宽相对于字号）：CJK/全角按 1.0，拉丁按 0.56。"""
    em = 0.0
    for ch in s:
        o = ord(ch)
        if o > 0x2E7F or ch in "（）：，。、·—":      # CJK / 全角标点
            em += 1.0
        elif ch == " ":
            em += 0.28
        else:
            em += 0.56
    return em


def _fit_font_size(text, max_w, sizes):
    """从大到小挑第一个装得下的字号，避免出现省略号截断。"""
    em = max(0.1, _text_em_width(text))
    for f in sizes:
        if em * f <= max_w:
            return f
    return sizes[-1]


# 封面文字区的可用宽度（左 78px 起，右侧留 330px 给色块/标注）
_COVER_TEXT_W = 664


def cover_html(c, no, w=1080, h=460, tag=None, kicker=None, ids=None):
    """生成 1080x460 公众号封面图的完整 HTML 文档（2.35:1）。

    `no` 是**篇号**（历史编号，见 issue_registry），不是排序位置。
    `tag` / `kicker`：角标覆盖（None/空 = 默认「拆解海外 · 第 N 篇」/
    「CASE STUDY」）。原文件把可变全局 `_COVER_TAG` / `_COVER_KICKER` 作参数
    传进来（`wechat_cover_render.py` 会改它们）。
    `ids`：封面主题分配用的全库 id 顺序；None 时只读 `data/cases.json`。

    设计要点（每一条都是踩坑换来的）：
    1. 必须带 <!doctype html> + <meta charset="utf-8">：data URL 不声明编码时
       Chrome 按 Latin-1 解码，中文全变乱码（实测「用 AI」→「ç"¨ AI」）。
    2. **不用平滑渐变**，改成「硬停」渐变（色标重叠，无插值）＝两块纯色 + 一条硬边。
       纯色区域在 PNG 里是常量，压缩、缩放、色彩变换都不会产生色带。
    3. 画布按 1080x460 设计（微信最终就存这个尺寸），字号在这里定死，
       避免「大画布设计 + 被微信缩小」导致字号等效变小而发虚。
    4. 字号按实测字宽自适应，任意长度都不截断（截断比小字号更难看）。
    """
    # _cover_name 只给独立稿用：标题（64 字）常比封面上限长得多，硬塞会把字号
    # 压到看不见。case 流程没有这个键，走的还是 c["name"]。
    name = (c.get("_cover_name") or c.get("name") or c.get("id") or "").strip()
    # 2026-10-02：统一走cover_desc()，不再直接用 one_liner ——
    # one_liner 实测 4/39 内嵌金额（shipfast $199、outrank 月入 30 万…），
    # 且四平台口径必须一致（铁律：封面文案单一真理）。
    line = cover_desc(c)
    tag = tag or ("拆解海外 · 第 %d 篇" % no)
    if ids is None:
        ids = load_all_case_ids()
    base, band, ac = cover_theme_for(c.get("id", ""), ids)

    def esc(s):
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

    f_name = _fit_font_size(name, _COVER_TEXT_W, [68, 62, 56, 50, 46, 42, 38, 34, 30])
    f_line = _fit_font_size(line, _COVER_TEXT_W, [28, 25, 23, 21, 19, 17])
    # 空介绍不渲染这一行（与头条/B站/小红书一致）。不渲染比渲染空 div
    # 好：空 div 靠 margin-top:20px 撑出一道无意义的空隙。
    line_block = (
        '<div id="t-line" style="font-size:%dpx;font-weight:500;color:%s;'
        "line-height:1.45;margin-top:20px;overflow:hidden;"
        'text-overflow:ellipsis;white-space:nowrap;">%s</div>' % (f_line, ac, esc(line))
        if line else ""
    )

    # 左上角英文角标。默认 CASE STUDY（拆解栏目的既有视觉）；独立稿可用
    # --cover-kicker 改成 DATA REPORT 之类，免得「数据特辑」顶着 CASE STUDY。
    kicker = kicker or "CASE STUDY"

    body = (
        '<div style="position:relative;width:%dpx;height:%dpx;'
        "background:linear-gradient(100deg,%s 0%%,%s 63%%,%s 63%%,%s 100%%);"
        "font-family:'PingFang SC','Microsoft YaHei','Noto Sans CJK SC',sans-serif;"
        'box-sizing:border-box;overflow:hidden;">'
        # 左侧强调竖条
        '<div style="position:absolute;left:0;top:0;width:12px;height:100%%;'
        'background:%s;"></div>'
        # 右上装饰短线（硬边矩形，抗压缩）
        '<div style="position:absolute;right:56px;top:56px;width:150px;height:10px;'
        'background:%s;opacity:.55;"></div>'
        '<div style="position:absolute;right:56px;top:80px;width:96px;height:10px;'
        'background:%s;opacity:.32;"></div>'
        # 文字区
        '<div style="position:absolute;left:78px;top:104px;width:%dpx;">'
        '<div style="font-size:17px;font-weight:700;color:%s;'
        'letter-spacing:6px;">%s</div>'
        '<div id="t-name" style="font-size:%dpx;font-weight:800;color:#ffffff;'
        "line-height:1.1;margin-top:20px;overflow:hidden;"
        'text-overflow:ellipsis;white-space:nowrap;">%s</div>'
        "%s"
        "</div>"
        '<div style="position:absolute;right:56px;bottom:38px;font-size:17px;'
        'color:rgba(255,255,255,.72);letter-spacing:2px;">%s</div>'
        "</div>"
        % (w, h, base, band, band, band, ac, ac, ac,
           _COVER_TEXT_W, ac, esc(kicker), f_name, esc(name), line_block, tag)
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        "<style>html,body{margin:0;padding:0;}</style></head>"
        "<body>%s</body></html>" % body
    )


COVER_W, COVER_H = 1080, 460


# ---- 摘要首段兜底（AI 摘要层留在 wechat_publish：要联网/读 secrets）--------
def _first_para(body_text, min_len=20, limit=120):
    """正文首段兜底（剥 HTML 注释与 markdown 标记；取首个 ≥20 字的自然语言段）。"""
    t = re.sub(r"<!--.*?-->", "", body_text or "", flags=re.S)
    for p in t.splitlines():
        p = p.strip()
        if not p or p.startswith(("#", ">", "|", "-", "*", "```", "![", "<")):
            continue
        p = re.sub(r"\*\*|`|\[|\]\([^)]*\)", "", p).strip()
        if len(p) >= min_len:
            return p[:limit]
    return ""


# ======================================================================
# 文章抽取 / 正文组装
# ======================================================================
def extract_article(path):
    text = open(path, encoding="utf-8").read()
    title = summary = cover = None
    for c in re.findall(r"<!--(.*?)-->", text, re.S):
        if "主标题" in c or "标题" in c:
            m = re.search(r"主标题[:：]\s*(.+)", c)
            if m:
                title = m.group(1).strip()
            m = re.search(
                r"摘要[^：:]*[:：]?[ \t]*\n(.*?)(?=\n[ \t]*(封面图|原文链接|同步|={4,}|-->))",
                c)
            if m:
                summary = m.group(1).strip()
            m = re.search(r"封面图[:：]\s*(.+)", c)
            if m:
                cover = m.group(1).strip()
    if not title:
        m = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S)
        if m:
            title = strip_tags(m.group(1)).strip()
    m = re.search(r"<(div|section)[^>]*>(.*?)</\1>\s*(?:<!--|$)", text, re.S)
    body = m.group(2) if m else text
    return {
        "title": title, "summary": summary, "cover": cover,
        "body_html": body, "path": path,
        "body_len": len(body),
    }


def fix_markdown(html):
    """源稿里的 markdown 标记 → 公众号能显示的 HTML/中文标点。

    ⚠ 三处都不能松（2026-10-26）：
    1) 粗体/斜体的内容**不许含 `<`**。原先用 `.+?` + re.S，一旦源稿漏了收尾的
       `**`，正则就会跨过 `</p><p>` 一路吃到下一处 `**`，把半篇文章包进一个
       <strong> 里（实测：`<p>前文 **加粗</p><p>中间正文</p><p>另一处** 收尾`
       → 中间正文被吞进 <strong>）。收紧后不配对的标记**原样留着**，
       交给 test_wechat_publish 的残留检查去报，不会静默毁版式。
    2) 反引号原先完全没人处理，`solo_possible` 会带着反引号印在正文里
       （wpconvert 那篇已发布版就是这样）。统一转成「」，与库内标识符写法一致。
    3) 已有 259 篇源稿核对过：收紧正则后的转换结果与旧版**逐篇一致**（0 篇差异），
       所以这不是「改变既有行为」，只是把漏网的坏输入挡在外面。
    """
    html = re.sub(r"\*\*((?:(?!\*\*)[^<])+?)\*\*", r"<strong>\1</strong>", html, flags=re.S)
    html = re.sub(r"(?<![\*\w])\*(?!\*)([^\*\n<]+?)\*(?![\*\w])", r"<em>\1</em>", html)
    html = re.sub(r"[ \t]*`([^`\n]+)`[ \t]*", r"「\1」", html)
    return html


def _editor_ui_residue(html):
    """调发布前闸的同一判据（`publish_guard.editor_ui_residue`）。

    返回 `(evidence, err)`。err 非空表示**判据本身拿不到**。

    ⚠ 判据拿不到时不静默放行：正文注入是全流程唯一写入口，闭着眼写进去
    正是 2026-12-04 那次事故的形态（CHANGELOG #297）。宁可停，不许脏写。
    """
    try:
        import publish_guard as _G
        return _G.editor_ui_residue(html), None
    except Exception as e:                               # noqa: BLE001
        return None, "%s: %s" % (type(e).__name__, e)


# ======================================================================
# 判定纯函数
# ======================================================================
def _finish_status(cover_ok, declared):
    """收尾结论：封面与原创**都**到位才算 ok，否则 partial。

    2026-09-21 实测：这里曾无条件返回 ok，导致「封面没设上 / 原创声明失败」
    也被记成 draft —— 续完逻辑（build_todo 只挑 status=partial）于是永远碰不到
    它们，草稿箱里就一直躺着灰块和未声明的稿子（comp-ai/outrank/bustem/kibu
    四篇就这么漏了一轮）。判定抽成纯函数，便于回归测试。
    """
    return "ok" if (cover_ok and declared) else "partial"


def pick_body_from_blocks(blocks, expect_title=""):
    """从编辑页 `[contenteditable]` 列表里挑**正文**纯文本。

    2026-11-10 实测（appmsgid=100000530）编辑页有 3 个 contenteditable：
      · 第 1 个 `.ProseMirror`                  innerText 49 字  ← **标题**
      · 第 2 个 `.original_primary_tips_input`  空               ← 转载推荐语
      · 第 3 个 `.ProseMirror ProseMirror-focused` 993 字        ← **正文**
    ⛔ 不能按下标取（版本一变顺序就换）；也不能用固定 class 取 —— 标题和正文
    的 class 都以 `ProseMirror` 开头。按 `innerText` **长度取最大**最稳。
    ⛔ 但「最大」在**空稿**上会命中标题框 ⇒ 必须与 `expect_title` 比对：
    归一后相同就说明正文还没渲染/本来就是空的，返回 ""。
    """
    best = ""
    for b in blocks or []:
        t = (b or {}).get("text") or ""
        if len(t) > len(best):
            best = t
    if not best:
        return ""
    norm = lambda s: re.sub(r"\s+", "", s or "")          # noqa: E731
    if expect_title and norm(best) == norm(expect_title):
        return ""
    return best


def _del_api_url(tok):
    """删除接口 URL（2026-10-16 抓包实证，推翻了 9-25 的错误记忆）。"""
    return ("https://mp.weixin.qq.com/cgi-bin/operate_appmsg"
            "?sub=del&t=ajax-response&lang=zh_CN&f=json&ajax=1&token=%s" % tok)


def _del_api_body(aid, tok, fp):
    """删除接口表单体。fp 可空（实测服务端校验宽松，跨篇延用也过）。"""
    return ("AppMsgId=%s&fingerprint=%s&token=%s&lang=zh_CN&f=json&ajax=1"
            % (aid, fp or "", tok))


def evaluate_send(before_ids, after_items, draft_gone, want_title, norm=None):
    """判定「发表」有没有落库。**纯函数**，所有输入都可造假，便于回归。

    before_ids   发表前已发表列表里的 appmsg_id 集合
    after_items  发表后的条目 [{appmsg_id,title,publish_type}]
    draft_gone   草稿箱里那条草稿是否已消失
    want_title   期望标题（归一化后精确比对）
    norm         标题归一化函数（默认 wechat_sync.norm_title）

    返回 (status, new_id, reason)：
      ok          已发表列表出现新记录（标题对得上，或草稿已消失）
      unverified  有新记录但草稿还在 / 草稿没了但列表没读到
                  —— 两种都**不敢**记 published，交给人看
      pending     两边都还没有变化，继续等

    为什么两条证据都要看：只信「草稿消失」不够（列表接口被限流时会
    误判）；只信「有新记录」也不够（万一是别人刚发的一篇）。两条同时
    成立才落账 —— 和 wechat_sync 「远端是唯一真相源」是同一条纪律。
    """
    if norm is None:
        import wechat_sync as ws
        norm = ws.norm_title
    before = {str(x) for x in (before_ids or set())}
    new = [it for it in (after_items or [])
           if str(it.get("appmsg_id") or it.get("appmsgid") or "") not in before]
    want = norm(want_title or "")
    if new:
        hit = [it for it in new if want and norm(it.get("title") or "") == want]
        if hit:
            return ("ok", str(hit[0].get("appmsg_id") or ""),
                    "已发表列表出现新记录，标题一致")
        if draft_gone:
            return ("ok", str(new[0].get("appmsg_id") or ""),
                    "草稿已消失且出现新记录（标题未比上，以新记录为准）")
        return ("unverified", str(new[0].get("appmsg_id") or ""),
                "已发表列表有新记录，但草稿还在 —— 可能没发对，不敢记 published")
    if draft_gone:
        return ("unverified", "",
                "草稿消失了但已发表列表没读到新记录（列表可能被限流/截断）")
    return ("pending", "", "两边都还没有变化")


def _parse_when(s):
    """'2026-10-01 20:04' -> unix 秒。给 --skip-refreshed-after 用。"""
    return int(time.mktime(time.strptime(s.strip(), "%Y-%m-%d %H:%M")))


def _verdict_for(diag, cid):
    """从对账结果里取某条 case 的本质结论。返回 (verdict, detail)。

    verdict 四种（别把后两种混成前两种）：
      PUBLISHED  草稿箱无 + 已发表列表有同标题 ⇒ **你后台群发过**，
                 台账该标 published（有双侧证据，可回写）
      MISSING    两侧接口都读成功、且都没有 ⇒ 草稿真没了（死篇号），
                 只能重建（publish --case X），重试无用
      RATE_LIMIT 草稿还在箱里、只是编辑器打不开 ⇒ 限流或记录损坏，
                 等几分钟重试
      UNKNOWN    任一侧接口没读准 ⇒ **不下任何结论**（宁可重跑也不要误判）

    ⚠ 比 `wechat_sync.classify` 更严一档：classify 的 DRAFT_GONE_BUT_PUBLISHED
    只看「已发表有同标题」，不看草稿箱读没读成；这里要求**双侧都读成功**
    才敢判 PUBLISHED（草稿箱读失败时远端为空，不能当「草稿箱无」的证据）。
    """
    if not diag:
        return "UNKNOWN", "对账没跑成（异常），重跑本命令即可"
    diffs, meta = diag
    if not (meta.get("draft_ok") and meta.get("pub_ok")):
        side = "草稿箱" if not meta.get("draft_ok") else "已发表列表"
        return "UNKNOWN", ("%s没读到 ⇒ 无法区分「真没了」和「没读到」，"
                           "不下结论" % side)
    for lvl, code, c, detail in diffs:
        if c != cid:
            continue
        if code == "DRAFT_GONE_BUT_PUBLISHED":
            return "PUBLISHED", detail
        if code == "REMOTE_MISSING":
            return "MISSING", detail
    # 没有这条的 diff ⇒ classify 认为草稿还在箱里（编辑器打不开是另一回事）
    return "RATE_LIMIT", "草稿箱里还有这条 ⇒ 限流或记录级损坏，等几分钟重试"
