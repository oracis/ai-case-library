#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B站专栏发布链路（试点版）。

形态确认（2026-09-29）：B站「专栏」是图文长文载体——标题 + 富文本正文 + 封面，
和今日头条图文同构（不像小红书 9 图卡片）。所以：
  · 架构复用 xhs_publish.py 的 CDP（开 9222 调试 Chrome、真实鼠标点击、跳确认框）
  · 投稿逻辑复用 toutiao_publish.py（富文本长文 + 横版封面）

内容源：out/articles/<id>.html（公众号长文，纯文字无图）→ 清洗成 B站专栏富文本。
封面：复用 out/toutiao/<id>/cover.png（横版 16:9，已生成，不另造）。
合规：B站对站外导流零容忍（二维码 / 账号 / 第三方链接 / 公众号 CTA），比小红书更严，
      全部剥光；且发布后不可编辑、每天限 5 篇 → 只存草稿、人工终审。

用法：
  python scripts/bilibili_publish.py build --all            # 全量生成 B站版稿
  python scripts/bilibili_publish.py build --case prosp     # 单条
  python scripts/bilibili_publish.py probe                  # 连 9222 dump 投稿页 DOM，校准 SEL
  python scripts/bilibili_publish.py publish --case prosp [--dry]   # 存草稿（--dry 只探入口）
  python scripts/bilibili_publish.py publish --all          # 批量存草稿箱（草稿不限 5 篇/天）
  python scripts/bilibili_publish.py cover --case prosp     # 补封面（复用头条 cover.png）
  python scripts/bilibili_publish.py cover --all            # 批量补封面
  python scripts/bilibili_publish.py cover --all --api      # 同上，但走 upcover 图床 API（秒级，不开编辑器）
  python scripts/bilibili_publish.py cover-status           # 回读远端 37 条 banner_url 对账

SEL 已按 2026-09-29 实测填定（read-draft → 新的创作 → read-editor 编辑器）。
投稿页 DOM 随B站改版会漂，若 publish 连续失败先重跑 `probe` 校准。
封面上传链路见 cover_one()，2026-09-29 实测跑通。

🚩 **封面已全面 API 化（2026-10-16）**：`bili_draft_api.upload_cover()` 打
`member.bilibili.com/x/web/article/upcover` 上传图床拿 CDN URL，再喂
`draft/add` 的 `image_urls` —— **不用再开编辑器、不用传文件**。
`publish` 默认就带封面（`cover=True`），换已有草稿的图用
`cover --api --force`。UI 路线（`cover_one`，无 `--api`）保留作为 fallback。
"""

import argparse
import json
import os
import re
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp_core import close_tab  # noqa: E402  先关 tab 再关 WS 单一源
import wechat_publish as wp  # noqa: E402  复用 CDP / 案例加载
import bili_draft_api as bili_api  # noqa: E402  草稿箱接口层（读/写/删）
import link_hygiene as _lh  # noqa: E402  外链卫生硬闸（2026-11-02）
import db  # noqa: E402  SQLite 统一台账：bilibili 发布记录写 platform_posts (platform='bilibili')
import ui_wait as W  # noqa: E402  条件等待：页面/iframe/按钮就绪即继续

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out", "bili")
OUT_ART = os.path.join(ROOT, "out", "articles")
OUT_TT = os.path.join(ROOT, "out", "toutiao")
CASES = os.path.join(ROOT, "data", "cases.json")
# ⚠ 端口必须与 profile 配对：**9222 是公众号的 ChromeCDP**，
# B站的登录态在 `chrome-debug-profile` ⇒ 用 9223。
# 抢同一个端口会连上别人的浏览器，症状是「被重定向到登录页」。
PUB_PORT = int(os.environ.get("CDP_BILI_PORT", 9223))

# ---- 异步 settle（2027-01-02）-------------------------------------------
# 发布后**不再阻塞**等已发表列表刷新（原默认 420s）：点完发布+成功 toast 后
# 只短探一小段，命中就照旧记 published；没命中就按红线记 `auditing`
# （published_at 留空、不写 published、不写游戏仓 published），由下一轮
# `audit_pending_recheck.py --apply` 按标题在公开列表补回读推进。
# 退出码 8 = 「已提交待审核」：不是失败，更**不许重发**（publish_one 认得它）。
EXIT_AUDITING = 8
#: 发布后短探窗口（秒）。env BILI_ASYNC_PROBE_TIMEOUT 可覆盖；0 = 只探一次。
ASYNC_PROBE_TIMEOUT = 20


def async_probe_timeout():
    """发布后短探窗口（秒）：默认 ASYNC_PROBE_TIMEOUT，可用环境变量覆盖。"""
    try:
        raw = str(os.environ.get("BILI_ASYNC_PROBE_TIMEOUT", "")).strip()
        return max(0, int(raw)) if raw else ASYNC_PROBE_TIMEOUT
    except ValueError:
        return ASYNC_PROBE_TIMEOUT


#: 最近一次 `ui_publish_draft()` 的结局（给 `send_draft` / CLI 判退出码用）。
#: 为什么不改返回值：返回 (ok, why) 的二元组被单测与发布链路大量解包，
#: 加第三个元素会静默改变解包行为（同 yun_finalize.LAST_COVER 的取舍）。
#: status ∈ {"", "published", "auditing"}；"auditing" = 已提交、待下一轮回读。
LAST_UI_RESULT = {"status": "", "cid": "", "aid": "", "published_id": ""}

# ---- 标题去金额（2026-10-02）-------------------------------------------
# 封面已经统一成「项目名 + 一句话介绍」，标题再挂着「月收$xxx」就自相矛盾；
# 而且金额是抓取当天的快照，站点自己会变，印在标题里等于印一个会过期的数字。
BILI_TITLE_OVERRIDES = os.path.join(ROOT, "data", "bili_title_overrides.json")
# 判据要「有货币符号」或「明确营收语境」，不能只看数字 ——
# 「B2B 团队的 AI GTM」里的 B2、「盯 5 万个企业招聘页」里的 5 万都不是金额。
import meta_scrub as MS  # noqa: E402  金额识别单一源

TITLE_MONEY_RE = re.compile(
    MS.MONEY_DETECT.pattern
    + r"|(?:月收|年收|成交|流水|营收)"              # 营收语境词
    + r"|\d[\d.,]*\s*(?:万|亿)(?![个位条件件人台次份用户订阅粉条页])"  # 30万 / 1.5亿，排除规模量词
)


def _bili_title_overrides():
    """读 data/bili_title_overrides.json；缺失或坏JSON 一律退回空表。

    刻意不做「自动去金额」—— 剥掉金额后的残句读起来像机翻
    （「从的 AI 博客生成器，15 个月变成30 万的自动化 SEO 引擎」），
    所以标题是人工精修后落盘，这里只负责读。
    """
    try:
        with open(BILI_TITLE_OVERRIDES, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            return {}
        # 2026-12-23：人工精修表虽不做自动去金额，但带残句/孤立标点的条目
        # 不采用（回退正常取标题链路），避免「从的…」类机翻残句上台。
        import meta_scrub as MS
        return {k: v for k, v in d.items()
                if not isinstance(v, str) or not MS.damage_signals(v)}
    except (ValueError, OSError):
        return {}

# 专栏投稿入口（登录后确认；可能跳创作中心新版 URL）
BILI_ARTICLE = "https://member.bilibili.com/platform/upload/text"

# ---- 选择器（2026-09-29 实测：投稿页结构） -------------------------------
# 投稿入口 /platform/upload/text/new-article → 同域 read-draft iframe 显示
# 「创作指南」，点「新的创作」(.new-creation_button) 后进 read-editor iframe
# （同域、in-process，可从主文档 context 直接操作其 contentDocument）：
#   · 标题：<textarea class="title-input__inner">
#   · 正文：<div class="tiptap ProseMirror eva3-editor" contenteditable>
#            （Tiptap/ProseMirror，与头条同构 → execCommand('insertHTML') 灌入）
#   · 存草稿：按钮文本「保存为草稿」
# 封面/分区在发布设置里，草稿不强制；试点先不填，人工核对。
SEL = {
    "new_creation": ".new-creation_button",   # read-draft iframe 内「新的创作」
    "title": ".title-input__inner",           # read-editor iframe 内 标题 textarea
    "body": ".tiptap.ProseMirror.eva3-editor",  # read-editor iframe 内 正文编辑区
    # 存草稿按钮按文本点（无稳定 id），见 _click_by_text
    "draft_text": "保存为草稿",
    "publish_text": "发布",
    # 封面（2026-09-29 实测）：「发布设置」区「自定义封面」是**开关**，
    # 默认关；打开后才渲染 .select-cover .upload-button「添加封面」
    # （要求 ≥600x336 的 .jpg/.png，本地头条封面 3840x2160 直接够用）。
    # 点它会动态创建 hidden input[type=file]（父 .select-method，
    # accept=".jpg,.jpeg,.png"），赋值后弹裁剪框「选择封面的截取位置」。
    "cover_switch": ".publish-settings input.vui_switch-input",
    "cover_upload": ".select-cover .upload-button",
}

# 必须就位的选择器
REQUIRED_SEL = ("new_creation", "title", "body", "draft_text")

# ---- 合规：B站对站外导流零容忍 ------------------------------------------
# 只拦「导流 CTA 句式」；正文里对微信/公众号/私信等平台的**事实性提及**
# （如「预约流程必须接微信小程序」「公众号的发布接口不开放」）不算导流，
# 不拦 —— 2026-09-29 逐条核过 12 处报警全是前者。
RISK_PATTERNS = [
    "万物解释者", "拆解海外", "案例库", "完整核实记录", "每天筛",
    "加微信", "微信号", "加我", "扫码", "二维码",
    "关注公众号", "公众号：", "私信我", "后台私信", "联系我",
]

# 结尾导流段关键词（整段删除）
LEADOUT_KW = ["案例库", "社群", "每天筛", "完整核实记录", "核实记录", "我每天筛"]


# --------------------------------------------------------------------------
# 加载
# --------------------------------------------------------------------------
def load_cases():
    import case_store as CS
    return CS.load_cases()


def list_ids():
    """out/articles 下所有 <id>.html。"""
    if not os.path.isdir(OUT_ART):
        return []
    return sorted(re.sub(r"\.html$", "", f) for f in os.listdir(OUT_ART)
                 if f.endswith(".html"))


def _js(cdp, expr):
    r = cdp.eval(expr, refresh_context=True)
    if isinstance(r, str):
        try:
            r = json.loads(r)
        except (ValueError, TypeError):
            pass
    return r


# --------------------------------------------------------------------------
# 内容转换：公众号长文 → B站专栏富文本
# --------------------------------------------------------------------------
def load_article_html(cid, gate=False):
    """读 `out/articles/<cid>.html`。`gate=True` 时顺带跑外链卫生硬闸。

    闸只放在**发表/建稿**路径上（`publish` / `send-draft` / `draft`），
    预览和 build 不闸 —— 否则一篇历史稿命中就会打断整个批量循环。
    """
    p = os.path.join(OUT_ART, cid + ".html")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        html = f.read()
    if gate:
        _lh.assert_clean(html, "B站稿 %s" % cid)
    return html


def extract_title(html):
    """从 <h1> 取标题文本。"""
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S | re.I)
    if not m:
        return ""
    return re.sub(r"<[^>]+>", "", m.group(1)).strip()


def make_title(cid, html):
    """B站标题≤40 字（建议 ≤30）。

    ⚠ **2026-10-02 用户要求：标题也不许带金额**（封面已去金额，标题还带
    金额会自相矛盾）。优先级：
      1. `data/bili_title_overrides.json` —— 人工/AI 精修的无金额标题
      2. 头条 `out/toutiao/<id>/meta.json` —— **仅当它不含金额**才用
      3. 文章 h1（数据串，只能截断兜底）

    ⚠ 头条 meta.json 的标题是「月收$xxx：钩子」口径（37/39 条带金额），
    直接复用会把金额带进B站标题 —— 所以第2 级必须过金额正则。
    """
    # ⚠ 2026-12-07 修：原为 [:30] 硬截，导致一批草稿标题被砍在第 30 字
    #   （AI Math Solver+...为师生、家 / Chatsell.co...提供自然 等）。
    #   B站真实上限是 40（cmd_draft line ~2423 自己也按 40 判），
    #   publish_guard.TITLE_MAX['bilibili'] 也写 80。30 是过时的保守值。
    import meta_scrub as MS
    ov = _bili_title_overrides().get(cid or "")
    if ov:
        return MS.safe_clip_text(ov, ov[:40])

    mp = os.path.join(OUT_TT, cid, "meta.json")
    if os.path.isfile(mp):
        try:
            with open(mp, encoding="utf-8") as f:
                t = (json.load(f).get("title") or "").strip()
            # 只有不含金额的标题才允许复用
            if t and not TITLE_MONEY_RE.search(MS.mask_code(t)):
                return MS.safe_clip_text(t, t[:40])
        except (ValueError, OSError):
            pass
    t = extract_title(html)
    if not t:
        t = cid
    # 去掉会占字数的括号数据说明，优先保留核心名
    t = re.sub(r"[（(].*?[)）]", "", t).strip()
    if len(t) > 40:
        t = MS.safe_clip_text(t, t[:40])
    return t


def _heading_to_bold(body):
    """把 <h2>/<h3> 小标题转成加粗段落。

    为什么不用 h2（2026-09-29 实测，37 篇全量核对）：
      · B站编辑器**没有小标题功能**，工具栏无任何标题按钮；
      · 它的 CSS 把 h2 的浏览器默认样式清空
        （`.ProseMirror :where(p,h1..h6,…) { margin:0; padding:0;
        font-size:inherit; line-height:inherit }`）；
      · 唯一生效的 h2 规则是 `font-weight:500; margin-top:36px;
        font-size:18px` → 视觉上「18px 不加粗 + 上方空 36px + 下方 0」，
        正是用户说的「小标题没有样式，和下面内容隔了太多行」；
      · `style` 属性活不下来：insertHTML 时被 Tiptap 剥掉，灌完用 JS
        补上也会在存草稿时被序列化洗掉。
    加粗段落是 B站作者圈的实际做法：`strong` 能存活（存草稿重开后仍是
    `<strong>`），字号随正文 17px，间距由 B站统一的 24px 段落 margin 管。

    为什么要加 `▶ ` 前缀：正文里本来就有大量**句中** `**加粗**`
    （如「**实际情况**：该值是…」），它们和标题都是加粗段落，不加区分
    的话读者分不清哪个是章节。`▶` 是 B站作者圈约定的小标题标记
    （B站编辑器不支持多级标题，大家就用符号模拟层级）。
    已有序号的（`一、` `1.` `①`）保持原样 —— 序号本身就是区分。
    """
    def _one(m):
        inner = m.group(2).strip()
        if not inner:
            return ""
        if "<strong" in inner.lower():
            return "<p>%s</p>" % inner
        # 去掉内层标签后判断是否已有序号前缀
        plain = re.sub(r"<[^>]+>", "", inner).strip()
        if re.match(r"^[0-9①-⑩一二三四五六七八九十（(【]", plain):
            return "<p><strong>%s</strong></p>" % inner
        return "<p><strong>▶ %s</strong></p>" % inner

    body = re.sub(r"<h([23])[^>]*>(.*?)</h\1>", _one, body, flags=re.S | re.I)
    return body


def _display_width(s):
    """按「终端/等宽」口径算显示宽度：中日韩全角算 2，其余算 1。

    中文在 B站正文里是等宽的（17px 中文字体），所以按这个口径补齐空格
    能让「标签列」对齐。标签全是中文短词（实测 17 种，2–5 字），假设很稳。
    """
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in s)


# 匹配**连续一组** flex 伪表格行。必须是连续的：同一张表的行在源 HTML 里
# 是挨着的，中间不会有别的段落。
#
# ⚠ 2026-10-09 复核：这两个正则**原本是对的**，曾被误判为「跨标签吃结构 /
# 捕获组错位导致输出末尾多一个 `}`」。真实原因只是 return 语句里字面量多写了
# 一个 `}`（已修）。`.*?` 在 re.S 下虽是惰性匹配，但 `<p[^>]*>` 的 `[^>]*`
# 不会跨 `>`，而 flex 行内不含嵌套 `<p>`，所以第一个 `</p>` 就是本行的正确闭合。
# 保持原样，别再"加固"——加了 `(?!<p[ >])` 只会让正则更慢更难读，且掩盖真 bug。
_FLEX_BLOCK_RE = re.compile(
    r"(?:<p[^>]*display:\s*flex[^>]*justify-content:\s*space-between"
    r"[^>]*>.*?</p>\s*)+", re.S | re.I)
_FLEX_ROW_RE = re.compile(
    r"<p[^>]*display:\s*flex[^>]*justify-content:\s*space-between[^>]*>"
    r"(.*?)</p>", re.S | re.I)

# 真 <table> 的三段式：表 → 行 → 单元格（th/td 都要，表头靠它识别）
_TABLE_RE = re.compile(r"<table[^>]*>(.*?)</table>", re.S | re.I)
_TR_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t([hd])(?:\s[^>]*)?>(.*?)</t\1>", re.S | re.I)


def _kv_blockquote(kv):
    """把 [(标签, 值), ...] 拼成 B站能看的键值块。

    flex 伪表格与真 <table> **共用这一套**（2026-10-29 抽出来）：槽位、对齐、
    包块规则只此一处，改一处两条通道同时生效，不会再各写一份漂移。

    对齐用**表意空格 U+3000 补齐**：它在中文字体里恒为 1em，与一个中文字符
    完全等宽，是唯一不依赖字体宽度假设的填充物。半角空格会随字体浮动
    （实测 `造得出来 ｜ 3/5` 与 `够得着客户 ｜ 3/5` 竖线对不齐），全角空格
    宽度又 ≠ 2 个半角，都试过并淘汰，别往回退。

    ⚠ 补格下限必须是 0 而不是 1 —— 下限 1 会让「标签宽度已经等于槽位」的
    那一行（每组都至少有一行）凭空多出 1 格，｜ 就比别的行右移一点。
    """
    if not kv:
        return ""
    # 槽位 = 组内最长标签宽度（半角口径），封顶 12 防超长标签撑爆行宽
    slot = min(12, max(_display_width(k) for k, _ in kv))
    if len(kv) == 1:
        # 只有一行就别包块了（一个 blockquote 包单行没意义）
        k, v = kv[0]
        return "<p>%s ｜ <strong>%s</strong></p>" % (k, v) if v \
            else "<p>%s</p>" % k
    lines = []
    for k, v in kv:
        gap = max(0, slot - _display_width(k))
        # 奇隙也只用 U+3000（向上取整）：半角空格在比例字体下宽度浮动，
        # 含半角标签（ext-ep-024-xonotic-b2 的 DAEMON / DP / DATA 三行）
        # 会因此触发「标签列不用半角空格补齐」。向上取整最多多出半格，
        # 比退回半角补齐稳；偶隙仍是精确对齐。
        pad = "\u3000" * ((gap + 1) // 2)
        lines.append("<p>%s%s ｜ <strong>%s</strong></p>"
                     % (k, pad, v) if v else "<p>%s</p>" % k)
    return "<blockquote>" + "".join(lines) + "</blockquote>"


def _tables_to_kv_block(body):
    """真 `<table>` → 键值块（2026-10-29 补）。

    为什么需要这一步：B站**没有表格**——工具栏无表格按钮、`draft/add` 的
    `para_type` 枚举里没有表格类型、insertHTML 灌 `<table>` 会被整体降级成
    一个 `<p>`、单元格粘成一串（详见 `_flex_rows_to_kv_block` docstring）。
    公众号模板走 flex 伪装，所以 2026-09-30 的版本只认 flex；但**手写稿**
    （如 `out/articles/mcdpoints.html`）会直接写 `<table>`，不转就等于把一张
    真表格塞进 B站编辑器，线上表现比不排版还糟。

    表头行（整行都是 `<th>`）直接丢弃：键值块左列已经是标签，表头是冗余的。
    超过两列时把第 2 列之后的单元格用「·」并进值列，不丢信息。
    """

    def _one(m):
        kv = []
        for rw in _TR_RE.findall(m.group(1)):
            cells = _CELL_RE.findall(rw)
            if not cells:
                continue
            if all(tag.lower() == "h" for tag, _c in cells):
                continue                       # 表头行，键值块不需要
            vals = [re.sub(r"<[^>]+>", "", c).strip() for _tag, c in cells]
            k = vals[0]
            v = " · ".join(x for x in vals[1:] if x)
            if k or v:
                kv.append((k, v))
        return _kv_blockquote(kv)

    return _TABLE_RE.sub(_one, body)


def _flex_rows_to_kv_block(body):
    """把公众号的「flex 伪表格」转成 B站能看的键值块。

    **问题**（2026-09-30 实测，37/37 全中，每篇 11–16 行）：
      公众号模板里那些灰底圆角的「数据表格」其实不是 `<table>`，而是
      `<p style="display:flex;justify-content:space-between">` 里放两个
      `<span>`（标签 + 值）两端对齐。clean_body 剥 style 又剥裸 span 之后，
      标签和值直接粘成一团：
          `<p>官方口径$3,150 MRR</p>`  ← 用户看到的「表格样式全丢了」
      全角空格都没留一个，读起来像乱码。

    **为什么不能用真 <table>**（2026-10-09 复核，结论仍是「不能」）：
      · B站工具栏没有任何表格按钮（这次**连 class 一起扫**，
        `scripts/bili_table_probe.py`，零命中 —— 与头条不同，B站这条
        旧结论经复核**是对的**，不是「只扫可读属性」的漏判）；
      · `draft/add` 的 `para_type` 枚举只有 1/2/4/5/6/9
        （文本/图片/引用/有序/无序/标题），**结构上就没有表格类型**；
      · insertHTML 灌 `<table>` 会被整体降级成一个 `<p>`，单元格粘成一串。

    **方案**：连续一组伪表格行 → 一个 `<blockquote>`，每行 `<p>标签 ｜ 值</p>`。
      blockquote 的选择理由（实测三行样本的高度对比）：
        纯段落           135px，无视觉分组
        整组一个 blockquote  **135px**（一样高！）+ 22px 左缩进 → 整组成块 ✓
        每行单独 blockquote  159px，更高且碎
      单个 blockquote 的 margin-top 就是 24px（和 p 一样），**不会额外撑高**。
      ⚠ 别用「每行一个 blockquote」：连续多个会各自带 24px 边距，
      正是之前「每段分得太开」的成因。

    ⚠⚠ **对齐方式 2026-10-10 再换一次：分隔符 + 表意空格补槽**

    历史沿革（三个版本都踩过坑，别往回退）：
      ① 全角空格补齐—— ❌ 全角宽度 ≠ 2 个半角 ≠ 一个中文字宽，标签列参差。
      ② 半角空格补齐—— ❌ B站正文是**比例字体**，半角宽度约0.25–0.5em 且
         **随字体/字号浮动**，数值算对了渲染仍对不齐（用户截图即此现象：
         `造得出来 ｜ 3/5` / `够得着客户 ｜ 3/5` 竖线仍然错开）。
      ③ **表意空格 U+3000 补齐**—— ✅ U+3000 在中文字体里恒为 **1em**，
         与一个中文字符**完全等宽**，是唯一能保证竖线对齐的填充物。

    现在的形态：`标签` + 若干 U+3000 + `｜ ` + `值`
    因为中文字宽 == U+3000 宽 == 1em，所以「标签几个字 + 几个空格」直接
    决定竖线位置，**不依赖任何字体宽度假设**。
    ⚠ 换算必须整除：标签全是中文（dw 恒为偶数），`(slot - dw(k)) // 2`
      才是整数个 U+3000；若将来出现含半角字符的标签会导致除不尽，
      此时退回半角空格并至少补1 格（下界见下）。

    槽位宽度取组内最长标签（上限 12，避免超长标签把行撑太宽）。
    全库分布（实测 41篇 / 526 行）：标签 2–5 字占 98%
    （4字 338 / 5字 78 / 2字 71 / 3字 39），值 82% 是 `x/5` 定长评分。
    """

    def _one(m):
        rows = _FLEX_ROW_RE.findall(m.group(0))
        kv = []
        for rw in rows:
            sp = re.findall(r"<span[^>]*>(.*?)</span>", rw, re.S | re.I)
            if len(sp) < 2:
                continue
            k = re.sub(r"<[^>]+>", "", sp[0]).strip()
            v = re.sub(r"<[^>]+>", "", sp[-1]).strip()
            if k or v:
                kv.append((k, v))
        return _kv_blockquote(kv)

    return _FLEX_BLOCK_RE.sub(_one, body)


def clean_body(html):
    """清洗成 B站专栏富文本片段（直接 insertHTML 进编辑器）。

    · 取 <section> 内正文
    · 删 HTML 注释
    · 删结尾站外导流段——**逐段匹配**：关键词只允许出现在单个 <p>/<blockquote>
      内部。早期版本用 `<p>.*?关键词.*?</p>` + re.S，`.*?` 会从正文第一个 <p>
      一路吞到关键词所在段，1lookup 1808 字被吃剩 241 字（2026-09-29 实测）。
    · **x** → <strong>x</strong>
    · 去 style 属性（B站用自己的样式，微信灰字 style 会显脏）
    · 剥裸 <span>：公众号模板用 `<span>标签</span>` 做灰色小标签，
      style 被剥掉后 span 成了无意义包裹（Tiptap 会原样保留）。实测 37 篇
      共 1162 个，全是裸 span（有 class/style 的一个都没有），剥掉文字不变。
    · 保留 h2/p/blockquote/hr
    · **合并连续 blockquote**（2026-09-29 补）：公众号模板把「引用原话」和
      「核实过程」拆成相邻两个 blockquote。B站 Tiptap 给每个 blockquote
      上下大边距，连着两块看起来就是「每段分得太开」。实测 37 篇里 26 篇
      有连续 blockquote。合并成一块（中间换行）后视觉上是一段引文。
    · **h2 小标题降级成加粗段落**（2026-09-29 补，用户反馈「小标题没有样式，
      和下面内容隔了太多行」）。实测 B站编辑器**没有小标题功能**：
        - 工具栏里没有任何「标题」按钮（2026-09-29 全 DOM 扫描 title/
          aria-label 找「标题/heading」零命中）；
        - CSS 里 `.ProseMirror :where(p, h1..h6, blockquote…) { margin:0;
          padding:0; font-size:inherit; line-height:inherit }` 把 h2 的
          浏览器默认样式全清掉；
        - 唯一给 h2 设样式的规则是 `.ProseMirror h2[data-eva3-scoped]
          { font-weight:500; margin-top:36px; font-size:18px }` ——
          结果就是「18px 不加粗 + 上方 36px + 下方 0」，看起来既不像标题
          又把正文推得很远；
        - `insertHTML` 灌进去的 `style` 属性会被 Tiptap 剥掉（实测
          h2 的 style 被丢，文字被包进 `<span style="color:var(--Ga10)">`）；
          灌完再用 JS 加 style，**存草稿后也会被洗掉**（重开是干净的
          `<h2 data-eva3-scoped>`）。所以样式这条路走不通。
      → 只能用 B站作者圈的实际做法：`<p><strong>标题</strong></p>`。
      `strong` 能存活（实测存草稿重开后仍是 `<strong>`），字号跟着正文
      17px 走，段落间距由 B站统一的 24px margin 管，比 h2 的 36px/0 协调。
      `## 一、xxx` 这种带序号前缀会保留 —— 序号本来就该有。
    · **flex 伪表格 → 键值 blockquote**（2026-09-30 补，用户反馈「表格形式的
      数据样式都丢了」）。公众号的「数据表格」是 `<p style="display:flex;
      justify-content:space-between">` + 两个 `<span>`（标签/值）伪装出来的，
      不是真 `<table>`。剥 style + 剥裸 span 会把两者粘成一团
      （`官方口径$3,150 MRR`）。必须在**剥 style 之前**识别并转成
      「整组一个 blockquote + 每行 `标签　值`」，详见 `_flex_rows_to_kv_block`。
      ⚠ 顺序敏感：这一步必须在「去 style」和「剥裸 span」**之前**，
      否则识别特征（style 里的 flex、span 分列）已经被抹掉了。
    """
    m = re.search(r"<section[^>]*>(.*)</section>", html, re.S | re.I)
    body = m.group(1) if m else html
    # 标题单独填标题框，正文区不再留 <h1>（否则与标题框重复）
    body = re.sub(r"<h1[^>]*>.*?</h1>", "", body, flags=re.S | re.I)
    # 删注释
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)

    def _drop_if_leadout(match):
        seg = match.group(0)
        return "" if any(kw in seg for kw in LEADOUT_KW) else seg

    # 逐段删导流段（</p> 内不会嵌 p，单段匹配不会跨界）
    body = re.sub(r"<p[^>]*>.*?</p>", _drop_if_leadout, body, flags=re.S)
    body = re.sub(r"<blockquote[^>]*>.*?</blockquote>", _drop_if_leadout,
                  body, flags=re.S)
    # **加粗** → strong
    body = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", body)
    # flex 伪表格 → 键值 blockquote（**必须在去 style/剥 span 之前**，
    # 否则识别特征没了。37/37 全有这种表，详见函数 docstring）
    body = _flex_rows_to_kv_block(body)
    # 真 <table> → 键值块（2026-10-29 补：手写稿会直接写 table，公众号模板
    # 才用 flex 伪装。两条通道共用 _kv_blockquote，样式天然一致）
    body = _tables_to_kv_block(body)
    # h2/h3 小标题 → 加粗段落（B站没有标题功能，见 docstring）
    body = _heading_to_bold(body)
    # 去所有 style 属性
    # ⚠ 2026-10-09 复核：原来是 `r"\s+style=\"[^\"]*\""`，**没改回去**，
    # 它是对的。`clean_body` 不带 re.S 标志，`[^\"]*` 不跨行；且公众号模板
    # 渲染产物里 style 值不含 `"`。曾误判它「跨行吃掉 </p>」——真凶还是那个
    # `}`。`[^">]*` 在 style 值含 `>` 的极端情况下反而更糟（提前截断）。
    body = re.sub(r"\s+style=\"[^\"]*\"", "", body)
    # 剥裸 span（带属性的一律保留 —— 那些可能承载语义）
    body = re.sub(r"<span(?![^>]*\b(?:class|style|id)\s*=)[^>]*>(.*?)</span>",
                  r"\1", body, flags=re.S | re.I)
    # 去空段落/空引用块
    body = re.sub(r"<p[^>]*>\s*</p>", "", body)
    body = re.sub(r"<blockquote[^>]*>\s*</blockquote>", "", body)
    # 合并连续 blockquote：</blockquote>\s*<blockquote…> → 中间留 <br>
    body = re.sub(r"</blockquote>\s*<blockquote[^>]*>", "<br>", body,
                  flags=re.I)
    # **压掉标签间换行**（2026-09-30 补，用户反馈「每段分得太开」的真凶）。
    # B站 Tiptap 的 insertHTML 把 `>` 与下一个 `<` 之间的**空白文本节点**
    # 当成一个额外的空段落：`<p>A</p>\n<p>B</p>` 灌进去会变成 A、空段、B。
    # 实测 coral 灌入后全文高 5785px、39 个正常段之间夹了 20+ 个 58px 的
    # 空段（正常段只有 29px）；把标签间空白全压掉后同样的内容只剩
    # 2514px、段落间距回到 B站 统一的 24px。⚠ 只压标签**之间**的空白，
    # 段内文字之间的空白要留着（<p>a b</p> 中间那个空格是正文内容）。
    # ⚠ 2026-10-29 补：手写稿常见 `<br>\n2. 枚举…` 这种形态——换行夹在
    # `<br>` 和**文字**之间，`>\s+<` 抓不到（下一个字符不是 `<`），
    # mcdpoints 一条就是这么漏进来的。先单独把 `<br>` 后的空白压掉。
    body = re.sub(r"(<br\s*/?>)[ \t\r\n]+", r"\1", body)
    # 2026-12-26：ext-ep-021-veloren-b2 首次带 <pre><code> 代码块，裸 \n
    # 在 B站 Tiptap 的 insertHTML 里会撑出空段/丢缩进，且污染「clean_body
    # 无换行」不变量（test_all_37_articles_newline_free）。B站专栏没有代码块
    # 样式，逐行转成 <p><code>…</code></p>（内容已 HTML 转义，不再二次 esc）。
    def _pre_code_lines(m):
        lines = m.group(1).replace("\r", "").split("\n")
        return "".join("<p><code>%s</code></p>" % ln.strip()
                       for ln in lines if ln.strip())
    body = re.sub(r"<pre[^>]*>\s*<code[^>]*>(.*?)</code>\s*</pre>",
                  _pre_code_lines, body, flags=re.S | re.I)
    body = re.sub(r">[ \t\r\n]+<", "><", body)
    return body.strip()


def cover_path(cid):
    """横版封面复用头条已生成的 cover.png；超 5MB 时优先用压过的 -bili.jpg
    （bili_cover_shrink.py 的产物，2026-11-18：Agnes 4K 封面 5.8MB 直接
    upcover 会被 5MB 上限拒掉，草稿只好裸存）。"""
    small = os.path.join(OUT_TT, cid, "cover-bili.jpg")
    if os.path.isfile(small):
        return small
    p = os.path.join(OUT_TT, cid, "cover.png")
    return p if os.path.isfile(p) else None


def risk_check(text):
    return [w for w in RISK_PATTERNS if w in (text or "")]


# --------------------------------------------------------------------------
# build：生成 out/bili/<id>/{article.html, note.json}
# --------------------------------------------------------------------------
def build_one(cid):
    html = load_article_html(cid)
    if not html:
        print("  ✗ 找不到 out/articles/%s.html" % cid)
        return False
    os.makedirs(os.path.join(OUT, cid), exist_ok=True)
    title = make_title(cid, html)
    body = clean_body(html)
    cp = cover_path(cid)

    art = body  # 标题单独填标题框，正文区不含 <h1>
    with open(os.path.join(OUT, cid, "article.html"), "w", encoding="utf-8") as f:
        f.write(art)

    note = {
        "id": cid,
        "title": title,
        "body_len": len(re.sub(r"<[^>]+>", "", body)),
        "cover": os.path.basename(cp) if cp else None,
        "risk": risk_check(title + re.sub(r"<[^>]+>", "", body)),
    }
    with open(os.path.join(OUT, cid, "note.json"), "w", encoding="utf-8") as f:
        json.dump(note, f, ensure_ascii=False, indent=2)

    flag = ("  ⚠ 风险词:%s" % note["risk"]) if note["risk"] else ""
    print("  ✓ %s《%s》正文 %d 字 封面:%s%s"
          % (cid, title, note["body_len"], "有" if cp else "缺", flag))
    return True


def build_all():
    ids = list_ids()
    print("build 全部 %d 篇 → out/bili/" % len(ids))
    ok = 0
    for cid in ids:
        if build_one(cid):
            ok += 1
    print("完成 %d/%d" % (ok, len(ids)))


# --------------------------------------------------------------------------
# probe：连 9222 dump 投稿页 DOM，校准 SEL
# --------------------------------------------------------------------------
def probe():
    if None in SEL.values():
        print("（SEL 当前为占位，跑 probe 拿真实选择器后填 scripts/bilibili_publish.py）")
    cdp = wp.CDP(PUB_PORT)
    tid = None
    for t in cdp.list_targets():
        if t.get("type") == "page" and "bilibili.com" in (t.get("url") or ""):
            tid = t["id"]
            break
    if not tid:
        tid = cdp.new_target(BILI_ARTICLE)["id"]
        time.sleep(6)
    sub = wp.CDP(PUB_PORT)
    sub.connect_target(tid)
    sub.send("Page.navigate", {"url": BILI_ARTICLE})
    time.sleep(15)
    ctxs = sub.collect_contexts(timeout=15)
    print("=== contexts ===")
    for c in ctxs:
        print("  ctx %s %s name=%s"
              % (c["id"], "default" if c["isDefault"] else "iframe", c.get("name")))
    for c in ctxs:
        cid = c["id"]
        try:
            d = sub.eval("""(function(){
              function cls(e){ return (e.className||'').toString().slice(0,60); }
              return {
                edits: [].slice.call(document.querySelectorAll('[contenteditable]'))
                  .map(function(e){
                  return {cls:cls(e), tag:e.tagName};
                }).slice(0,8),
                inputs: [].slice.call(document.querySelectorAll('textarea,input'))
                  .map(function(e){
                  return {ph:(e.getAttribute('placeholder')||''), cls:cls(e)};
                }).slice(0,8),
                btns: [].slice.call(document.querySelectorAll('button')).map(function(e){
                  return (e.innerText||'').trim();
                }).filter(Boolean).slice(0,20)
              };
            })()""", context_id=cid)
        except Exception as ex:
            d = "eval err: %s" % ex
        print("--- ctx %s (%s) ---" % (cid, "default" if c["isDefault"] else "iframe"))
        print(json.dumps(d, ensure_ascii=False))


# --------------------------------------------------------------------------
# publish：填一稿进专栏投稿页并存草稿
# --------------------------------------------------------------------------
BILI_NEW_ARTICLE = BILI_ARTICLE.rstrip("/") + "/new-edit"

# 同域 iframe 文档获取 + 编辑器就绪探测（在主文档 context 执行）
_JS_FDOC = """(function(kw){
  var f=[].slice.call(document.querySelectorAll('iframe')).find(
    function(f){return (f.src||'').indexOf(kw)>=0;});
  if(!f) return 'no-iframe';
  var d=f.contentDocument;
  if(!d) return 'no-doc';
  return d.body ? 'ready' : 'empty';
})"""


def _need_sel():
    miss = [k for k in REQUIRED_SEL if not SEL.get(k)]
    if miss:
        raise SystemExit("SEL 缺: %s —— 先 `probe` 拿真实选择器填进脚本" % miss)


def _open_editor_tab(cdp):
    """找/开 B站 tab，导航到新建专栏页，返回 (sub, tid)。"""
    tid = None
    for t in cdp.list_targets():
        if t.get("type") == "page" and "member.bilibili.com" in (t.get("url") or ""):
            tid = t["id"]
            break
    if not tid:
        tid = cdp.new_target(BILI_NEW_ARTICLE)["id"]
    sub = wp.CDP(PUB_PORT)
    sub.connect_target(tid)
    if "new-edit" not in (sub.eval("location.href") or ""):
        sub.send("Page.navigate", {"url": BILI_NEW_ARTICLE})
        # 原固定 sleep(8)：等导航落定（新编辑器页 load 完）；iframe 就绪由
        # 调用方 _wait_iframe_ready 接着轮询
        W.wait_js(sub, "(function(){return document.readyState === 'complete' "
                       "&& (location.href||'').indexOf('new-edit') >= 0;})()",
                  8.0, gap=0.3)
    return sub, tid


def _key(cdp, key, code, vk, mods=0, text=None):
    """发一对 CDP 键盘事件（keyDown + keyUp）。

    为什么不用 execCommand：ProseMirror 只认**真实输入管线**上的beforeinput/
    keydown，execCommand('delete') 改的是 DOM，编辑器内部 state 不同步，
    下一次渲染会把内容恢复回去（2026-09-30 实测，见 publish_one 2b 注释）。
    mods 用 CDP 位掩码：1=Alt 2=Ctrl 4=Meta 8=Shift。
    """
    p = {"type": "keyDown", "key": key, "code": code,
         "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk,
         "modifiers": mods}
    if text:
        p["text"] = text
    cdp.send("Input.dispatchKeyEvent", p)
    cdp.send("Input.dispatchKeyEvent", dict(p, type="keyUp"))


def _wait_iframe_ready(sub, kw, probe_sel, timeout=25):
    """轮询等 <iframe src~kw> 里的文档渲染出 probe_sel。"""
    end = time.time() + timeout
    while time.time() < end:
        r = sub.eval(_JS_FDOC + "(" + json.dumps(kw) + ")")
        if r == "ready":
            # 再确认目标元素已渲染
            r2 = sub.eval("(function(kw,s){"
                          "var f=[].slice.call(document.querySelectorAll('iframe'))"
                          ".find(function(f){return (f.src||'').indexOf(kw)>=0;});"
                          "return f&&f.contentDocument?"
                          "!!f.contentDocument.querySelector(s):false;})("
                          + json.dumps(kw) + "," + json.dumps(probe_sel) + ")")
            if r2 is True or r2 == "true" or r2 is True:
                return True
        # 轮询粒度 1.5s → 0.35s：iframe 就绪即返回（上层 timeout 不变）
        time.sleep(0.35)
    return False


def _dry_api(cid):
    """`publish --dry` 的 API 路线版本：**只做本地校验，不发任何请求**。

    与 UI 路线 --dry 的语义不同（UI 版会开 tab 看选择器在不在），
    这里改成「正文能不能过闸门 + 会构造出几个段落」。
    """
    html = load_article_html(cid)
    if not html:
        print("  ✗ 找不到 out/articles/%s.html" % cid)
        return False
    title = make_title(cid, html)
    body = clean_body(html)
    plain = re.sub(r"<[^>]+>", "", body)
    risk = risk_check(title + plain)
    if risk:
        print("  ✗ 风险词未清干净：%s" % risk)
        return False
    arg = bili_api.build_arg(title, body)
    print("  [dry] 标题《%s》正文 %d 字 → 构造 %d 段，category_id=%d"
          % (title, len(plain),
             len(arg["opus"]["content"]["paragraphs"]), arg["category_id"]))
    print("  [dry] 未发请求（API 路线不发草稿箱列表，只读不写）")
    return len(plain) >= 200


def publish_one(cid, dry=False, replace=False, keep_tabs=False, use_api=True,
                cdp=None, cover=True, reuse_if_exists=False):
    """存一条草稿到 B站。

    `use_api=True`（**默认**）走 draft/add 接口，不开编辑器、秒级。
    `use_api=False` 走老 UI 路线（开 tab → 灌正文 → 点「保存为草稿」），
    保留它的唯一理由是**行内样式**（粗体/颜色/居中）——API 路线不构造
    word.style，会丢。

    `cover=True`（API 路线默认，2026-10-16）：发布时把
    out/toutiao/<id>/cover.png 经 upcover 图床上传写进 image_urls
    —— 新草稿发布即带封面，不再需要事后 `cover` 补。replace 且远端
    已有封面时不重传（换图用 `cover --api --force`）。
    """
    if use_api:
        if dry:
            return _dry_api(cid)
        return save_via_api(cid, replace=replace, cdp=cdp,
                            refresh_cover=cover,
                            reuse_if_exists=reuse_if_exists)

    _need_sel()
    html = load_article_html(cid, gate=not dry)
    if not html:
        print("  ✗ 找不到 out/articles/%s.html" % cid)
        return False
    title = make_title(cid, html)
    body = clean_body(html)
    cp = cover_path(cid)
    plain = re.sub(r"<[^>]+>", "", body)
    risk = risk_check(title + plain)
    if risk:
        print("  ✗ 风险词未清干净：%s —— 先修 clean_body/LEADOUT_KW" % risk)
        return False
    if len(plain) < 200:
        print("  ✗ 正文仅 %d 字（B站专栏建议 ≥300），跳过" % len(plain))
        return False

    cdp = wp.CDP(PUB_PORT)
    aid, old_mtime = None, 0
    # replace 模式**不要**先开新建入口 tab —— 它完全用不上（直接按
    # article_id 打开已有草稿），留着纯粹白占一个 page target。批量 37 条
    # 时这些废 tab 会累积到把页面 WebSocket 拖超时（2026-09-30 实测：
    # 第 2 条就TimeoutError: timed out，栈在 _open_editor_tab 的
    # Page.navigate）。
    sub, tid = (None, None) if replace else _open_editor_tab(cdp)

    try:
        if dry:
            if sub is None:
                _close_stale_bili_tabs(cdp)
                lid0 = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
                cdp.connect_target(lid0)
                time.sleep(5)
                sub, tid = cdp, lid0
            ok1 = _wait_iframe_ready(sub, "read-draft", SEL["new_creation"], 20)
            print("  [dry] 入口 iframe 就绪: %s" % ("✓" if ok1 else "✗"))
            print("  [dry] 标题=%s 正文=%s 存草稿文本=%r（未实际填写）"
                  % (SEL["title"], SEL["body"], SEL["draft_text"]))
            return ok1

        # 0) replace：直接按 article_id 打开已有草稿
        #    不用草稿箱点卡片 —— 草稿箱 DOM 只渲染首屏 10 条且滚动无效
        #    （2026-09-29 实测，37 条里第 11 条之后就找不到卡片了）。
        #    走 /platform/upload/text/new-edit?aid=<id> 最可靠，
        #    article_id 从官方草稿接口拿（见 _pick_draft）。
        if replace:
            _close_stale_bili_tabs(cdp)
            lid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
            cdp.connect_target(lid)
            time.sleep(5)
            aid, _drafts = _pick_draft(cdp, lid, title)
            cdp.close_target(lid)
            if not aid:
                print("  ✗ 草稿箱接口里没找到《%s》" % title)
                return False
            old_mtime = 0
            for d in _drafts:
                if d.get("article_id") == aid:
                    old_mtime = d.get("mtime") or 0
                    break
            tid2 = cdp.new_target(BILI_EDIT_URL % aid)["id"]
            cdp.connect_target(tid2)
            sub, tid = cdp, tid2
            time.sleep(4)

        # 1) 非 replace：B站 2026-09-30 改版后「新的创作」按钮点击失效
        #    （read-draft 始终全屏、read-editor 不出现），改为直接走 new-edit
        #    编辑器入口——_open_editor_tab 已 navigate 到 new-edit，read-editor
        #    iframe 直接出现，下方标题/正文/封面的填充逻辑完全复用。
        else:
            pass

        # 2) 等编辑器 iframe（read-editor）就绪
        if not _wait_iframe_ready(sub, "read-editor", SEL["title"], 30):
            print("  ✗ 编辑器 iframe 没就绪（title-input 没出现）")
            return False

        # 2b) replace 模式：先清空原有标题/正文，否则新内容会叠加在旧草稿上
        #
        # ⚠ 必须用**真实键盘事件**清空，不能用 execCommand('selectAll')+delete。
        #   2026-09-30 实测：execCommand 版本在DOM 上看着删干净了，但 ProseMirror
        #   内部 state 没同步 —— 下一步读children 时旧内容**自己回来了**，
        #   随后 insertHTML 插不进去（静默无效）。结果整篇正文被塞进编辑器
        #   遗留的 <blockquote class="eva3-blockquote"> 里，一整块引用样式，
        #   段落间距全乱（就是用户截图里「样式丢失、段落分得太开」的成因）。
        #   CDP Input.dispatchKeyEvent 的 Ctrl+A → Delete 走的是 ProseMirror
        #   真实输入管线，删完是干净的 `<p class="is-empty is-editor-empty">`。
        if replace:
            cleared = sub.eval(
                "(function(kw,ts,bs){"
                "var f=[].slice.call(document.querySelectorAll('iframe'))"
                ".find(function(f){return (f.src||'').indexOf(kw)>=0;});"
                "var d=f&&f.contentDocument?f.contentDocument:null;"
                "if(!d) return 'no-iframe';"
                "var t=d.querySelector(ts), b=d.querySelector(bs);"
                "if(t){t.focus();t.value='';"
                "t.dispatchEvent(new Event('input',{bubbles:true}));}"
                "if(b){b.focus(); return 'focused';}"
                "return 'no-body';})(" +
                json.dumps("read-editor") + "," + json.dumps(SEL["title"]) +
                "," + json.dumps(SEL["body"]) + ")", refresh_context=True)
            if cleared == "focused":
                _key(cdp, "a", "KeyA", 65, mods=2)      # Ctrl+A 全选正文
                time.sleep(0.4)
                _key(cdp, "Delete", "Delete", 46)      # Delete 删掉
                time.sleep(1.2)
            print("    清空旧内容: %s" % cleared)
            time.sleep(1.0)

        # 3) 填标题：聚焦 textarea → Input.insertText（真实键入，框架必收）
        focus_js = ("(function(kw,s){"
                    "var f=[].slice.call(document.querySelectorAll('iframe'))"
                    ".find(function(f){return (f.src||'').indexOf(kw)>=0;});"
                    "var el=f&&f.contentDocument?"
                    "f.contentDocument.querySelector(s):null;"
                    "if(!el) return 'none';"
                    "el.focus();"
                    "return 'focused';"
                    "})(" + json.dumps("read-editor") + "," +
                    json.dumps(SEL["title"]) + ")")
        if sub.eval(focus_js) != "focused":
            print("  ✗ 标题框聚焦失败")
            return False
        sub.send("Input.insertText", {"text": title})
        time.sleep(1)

        # 4) 灌正文：聚焦 ProseMirror → execCommand('insertHTML')（同头条范式）
        #
        #⚠ 灌完必须校验「顶层子节点数 + 纯文本长度」：静默无效的情况真实
        #   发生过（清空没生效时 insertHTML 直接被丢弃，编辑器字数还是旧的）。
        #   只看 return 的 len 不够 —— len 是灌完立刻读的，可能是旧内容。
        insert_js = ("(function(kw,s,html){"
                     "var f=[].slice.call(document.querySelectorAll('iframe'))"
                     ".find(function(f){return (f.src||'').indexOf(kw)>=0;});"
                     "var d=f.contentDocument;"
                     "var el=d.querySelector(s);"
                     "if(!el) return 'none';"
                     "el.focus();"
                     "d.execCommand('insertHTML', false, html);"
                     "return JSON.stringify({len:el.textContent.length,"
                     "kids:el.children.length});"
                     "})(" + json.dumps("read-editor") + "," +
                     json.dumps(SEL["body"]) + "," + json.dumps(body) + ")")
        r = sub.eval(insert_js)
        try:
            info = json.loads(r)
            blen, bkids = info.get("len", 0), info.get("kids", 0)
        except (ValueError, TypeError):
            print("  ✗ 正文灌入失败: %s" % str(r)[:80])
            return False
        # 灌完再等一拍让 ProseMirror 提交事务，然后复核
        time.sleep(2)
        r2 = sub.eval(_iframe_js(
            "var el=d.querySelector(%s);"
            "if(!el) return 'none';"
            "return JSON.stringify({len:el.textContent.length,"
            "kids:el.children.length});" % json.dumps(SEL["body"])))
        try:
            info2 = json.loads(r2)
            blen, bkids = info2.get("len", 0), info2.get("kids", 0)
        except (ValueError, TypeError):
            pass
        if bkids < 3 or blen < len(plain) * 0.9:
            print("  ✗ 正文疑似没灌进去（顶层块 %d，编辑器字数 %d，本地 %d）"
                  % (bkids, blen, len(plain)))
            return False
        time.sleep(1)

        # 5) 点「保存为草稿」
        save_js = ("(function(kw,txt){"
                   "var f=[].slice.call(document.querySelectorAll('iframe'))"
                   ".find(function(f){return (f.src||'').indexOf(kw)>=0;});"
                   "if(!f||!f.contentDocument) return 'no-iframe';"
                   "var btn=[].slice.call(f.contentDocument.querySelectorAll("
                   "'button, a, [role=button]')).find("
                   "function(b){return (b.innerText||'').trim()===txt;});"
                   "if(!btn) return 'none';"
                   "btn.click();"
                   "return 'clicked';})(" +
                   json.dumps("read-editor") + "," + json.dumps(SEL["draft_text"]) + ")")
        clicked = False
        end = time.time() + 10
        while time.time() < end:
            r = sub.eval(save_js)
            if r == "clicked":
                clicked = True
                break
            time.sleep(1.5)
        if not clicked:
            print("  ✗ 「保存为草稿」按钮没找到")
            return False
        time.sleep(4)  # 等保存请求发出/toast

        # 5b) **远端回读校验**（replace 模式）——「点了保存」不等于「存上了」。
        # 2026-09-30 实测踩到：旧版脚本只点按钮就报成功，实际远端草稿正文
        # 一个字没变（编辑器里还是 8 个 <h2>），而脚本已经写下"成功"。
        # 唯一可靠的判据是远端 draft 的 mtime 变化 + summary 前缀匹配。
        if replace and aid:
            got = _verify_saved(cdp, title, expect_head=plain[:40], old_mtime=old_mtime)
            if got == "ok":
                print("  ✓ 远端已回读确认：mtime 已更新、正文前缀匹配")
            else:
                print("  ⚠ 保存后回读不一致（%s）——草稿可能没真正更新，"
                      "请人工核对" % got)
                return False

        print("  ✓ 标题《%s》正文 %d 字（编辑器实测 %d 字 / %d 块）已存草稿%s"
              % (title, len(plain), blen, bkids,
                 "（封面未传，人工核对）" if not cp else ""))
        return True
    finally:
        # 单条跑完就清掉自己开的 B站 tab：批量时 tab 会累积，实测 20+ 个
        # 页面 target 会把页面 WebSocket 拖到 TimeoutError。非批量（人工
        # 核对）场景由 --keep-tabs 保留。
        if not keep_tabs:
            try:
                _close_stale_bili_tabs(cdp)
            except Exception:
                pass


def _local_done_ids():
    """本地幂等源：发布清单 + B站草稿账 + 已发表账。

    ⚠ 为什么直跑入口也要查（2026-10-21 修）：适配器层
    `has_state_file=False`，`data/publish_manifest.json` 是**唯一**
    幂等源，而脚本自己的入口以前不查它 —— `publish --all` 跑第二次
    就是全量重复草稿，正是 adapters/bilibili.py 注释里记录的
    「远端 38→101 条副本」事故的配方。runner 路径一向安全（batch
    恒传 `--only`），危险的是人手边这条直跑命令。

    两个本地账（bili_drafts.json / bili_published.json）都带远端
    article_id，是「草稿确实在箱里」的证据；清单的 draft_saved /
    published 是终态。任一命中即跳过 —— 宁可漏发也别重复发：
    真要强制重发用 `--only <id,...>`，要更新已有草稿用 `--replace`，
    远端真有重复了还有 `dedup` 收尾。
    """
    done = set()
    try:
        from multiplatform import state as S
        m = S.Manifest()
        for cid, plats in (m.data or {}).items():
            if isinstance(plats, dict) and \
                    (plats.get("bilibili") or {}).get("state") in S.DONE_STATES:
                done.add(cid)
    except Exception:                                  # noqa: BLE001
        pass
    # 从 SQLite ledger 读 bilibili 的 draft/published 记录
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, "bilibili")
        done |= {p["case_id"] for p in posts}
    except Exception:                                  # noqa: BLE001
        pass
    finally:
        db.close_conn()
    # 兼容旧 JSON（迁移期兜底）
    for fname in ("bili_drafts.json", "bili_published.json"):
        try:
            with open(os.path.join(os.path.dirname(
                    os.path.dirname(os.path.abspath(__file__))),
                    "data", fname), encoding="utf-8") as fh:
                rows = json.load(fh)
            done |= {r.get("id") for r in rows
                     if isinstance(r, dict) and r.get("id")}
        except (OSError, ValueError):
            pass
    return done


def publish_all(replace=False, retries=1, only=None, use_api=True):
    ids = list_ids()
    if only:
        # 断点续传：只跑白名单里的 id（批量中途 CDP 断连/机器休眠后补跑用）。
        # 给出的是**全部 id 的序号**，方便直接复用上轮日志里的 [23/37] 编号。
        want = set(only)
        ids = [c for c in ids if c in want]
        print("仅处理指定 %d 条" % len(ids))
    elif not replace:
        # ⚠ 无 --only 也无 --replace 时过滤本地已存的（2026-10-21 修）：
        #    「全量再发一遍」此前是静默的重复草稿，清理代价全平台最高
        #    （dedup 按标题删、不可逆、max_del=20 上限还会漏）。
        done = _local_done_ids()
        skip = [c for c in ids if c in done]
        if skip:
            print("跳过本地已存草稿 %d 条：%s%s"
                  % (len(skip), " ".join(skip[:8]),
                     " …" if len(skip) > 8 else ""))
            ids = [c for c in ids if c not in done]
        if not ids:
            print("全部 %d 条本地都记过草稿了，没有要发的。"
                  "（确需重发：publish --only <id,…>；更新已有草稿：--replace）"
                  % len(skip))
            return 0, []
    print("publish %d 篇 → B站草稿箱%s%s%s"
          % (len(ids), "（覆盖已有草稿）" if replace else "",
             "（每条重试 %d 次）" % retries if retries else "",
             "" if use_api else "（UI 路线，要样式时用）"))
    ok = 0
    failed = []
    # API 路线不碰 tab，连接可复用 —— 批量时省掉每条重建 CDP 的开销
    cdp = None
    if use_api:
        try:
            cdp = wp.CDP(PUB_PORT)
            bili_api._bili_tab(cdp)
        except Exception as e:                # noqa: BLE001
            print("  ! 建 CDP 失败（%s），逐条重试" % str(e)[:60])
            cdp = None
    for i, cid in enumerate(ids, 1):
        print("[%d/%d] %s" % (i, len(ids), cid))
        done = False
        for attempt in range(retries + 1):
            if attempt:
                # 重试前先彻底清一遍 tab：上次残留的 target 是超时主因
                try:
                    if use_api:
                        bili_api._bili_tab(cdp or wp.CDP(PUB_PORT))
                    else:
                        _close_stale_bili_tabs(wp.CDP(PUB_PORT))
                except Exception:                # noqa: BLE001
                    pass
                time.sleep(4)
                print("    ↻ 重试第 %d 次" % attempt)
            try:
                if publish_one(cid, replace=replace, use_api=use_api, cdp=cdp):
                    done = True
                    break
            except Exception as e:                # noqa: BLE001
                # CDP 超时 / 页面崩了都不该中断整轮
                print("    ! %s: %s" % (type(e).__name__, str(e)[:90]))
        if done:
            ok += 1
        else:
            failed.append(cid)
        time.sleep(3)
    print("完成 %d/%d" % (ok, len(ids)))
    if failed:
        # 用**空格**分隔（不是逗号）：`--only` 的参数是逗号分隔，失败清单
        # 要能直接复制回 --only 补跑，两种分隔符混用会解析出错。
        print("失败 %d 条：%s" % (len(failed), " ".join(failed)))
    # 部分失败也要 rc≠0，让调用方（publish_multi 的 batch）能感知。
    # ⚠ 但调用方**不能只用 rc 判定**：rc=1 只说明"至少挂了一条"，
    #   已经成功那些必须靠 parse_batch 从 stdout 逐条确认，否则会被重发。
    return ok, failed


# --------------------------------------------------------------------------
# cover：给已存草稿补封面（2026-09-29 实测跑通）
#
# 为什么不用 Page.fileChooserOpened：在这个**同域 read-editor iframe** 上点
# 「添加封面」，fileChooserOpened 事件收不到（实测 drain 12s 一个事件都没有），
# 但 hidden input[type=file] 确实被创建出来了。改用官方支持的 DataTransfer
# 页面内赋值 + dispatchEvent('change')，稳定触发 Vue 的 change 监听。
# --------------------------------------------------------------------------
BILI_DRAFT_LIST_PAGE = "https://member.bilibili.com/opus/management/drafts"
BILI_DRAFT_API = ("https://api.bilibili.com/x/dynamic/feed/article/draft/list"
                  "?pn=1&ps=200&keyword=")
# 删草稿：路径是 draft/**delete** 不是 draft/remove —— 猜 remove 会返回
# 空 {}（连 {code,msg} 都没有），一度以为没权限。真实路径是从草稿箱页面
# 加载的 DraftList-*.js bundle 里正则抓出来的（2026-09-30）。
# article_id 从 draft/list 的 drafts[].article_id 拿。
BILI_DRAFT_REMOVE_API = "https://api.bilibili.com/x/dynamic/feed/article/draft/delete"
BILI_EDIT_URL = "https://member.bilibili.com/platform/upload/text/new-edit?aid=%s"


def _iframe_js(body, kw="read-editor"):
    """在 src 含 kw 的同域 iframe 文档里执行 body，返回它的返回值。

    body 是**函数体**（可含 return），本函数负责包成 IIFE 并调用。
    ⚠ 两个坑都踩过：
      1. 别在 body 里再套一层 `(function(){...})()` 后不 return —— 内层调用
         结果被丢弃，外层返回 undefined（表现为 `FAIL:None`，极难查）。
      2. body 必须以 `return ...;` 或裸 return 收尾，让**外层** IIFE 的
         返回值等于你要的结果；写成 `var t=(function(){})(a)` 会让整个
         表达式退化成 undefined。
    """
    return ("(function(){var f=[].slice.call("
            "document.querySelectorAll('iframe')).find("
            "function(x){return (x.src||'').indexOf(%s)>=0;});"
            "if(!f||!f.contentDocument) return {err:'no-iframe'};"
            "var d=f.contentDocument;" % json.dumps(kw) + body + "})()")


def _close_stale_bili_tabs(cdp):
    """关掉遗留的 B站 tab —— 堆积 20 个会把页面 WebSocket 拖到超时。"""
    try:
        targets = cdp.list_targets()
    except Exception:
        return
    for t in targets:
        if t.get("type") == "page" and "member.bilibili.com" in (t.get("url") or ""):
            try:
                cdp.close_target(t["id"])
            except Exception:
                pass


def _data_url(path):
    import base64
    import mimetypes
    mt = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        return "data:%s;base64,%s" % (mt, base64.b64encode(f.read()).decode())


# 往 hidden input 塞文件（dataurl/name 由调用方拼在后面当参数）。
# 为什么不用 Page.fileChooserOpened：在这个**同域 iframe** 上点「添加封面」，
# 该事件实测收不到（drain 12s 零事件），但 input 确实被创建了。
# DataTransfer 是 Chrome 官方支持的写法：input.files = dt.files 合法。
# ⚠ `_JS_SET_FILES` 必须是**带括号的函数表达式**：`(function(...){...})`。
#   裸写 `function(...){...}` 落在语句位置会被当函数声明 → SyntaxError:
#   Function statements require a function name。
# ⚠ 两个坑都踩过：
#   1. `dispatchEvent('change')` 是**同步**的 —— Vue 的 change 处理函数会在
#      派发返回前就把 input 清空（`inp.value=''`）。所以 files 的长度/大小
#      必须在派发**之前**取，派发后再读 `files[0]` 会是 undefined
#      （报错 "Cannot read properties of undefined (reading 'size')"）。
#   2. `_JS_SET_FILES` 是匿名函数**表达式**，且调用点必须写成
#      `return <fn>(args)`，让外层 IIFE 的 return 等于它的返回值；
#      写成 `var t=<fn>(a)` 会让整个表达式退化成 undefined。
_JS_SET_FILES = """(function(dataurl, name){
    var inp=d.querySelector('input[type=file]');
    if(!inp) return 'no-file-input';
    var parts=dataurl.split(',');
    var mime=parts[0].replace(/^data:/,'').split(';')[0];
    var bin=atob(parts[1]);
    var arr=new Uint8Array(bin.length);
    for(var i=0;i<bin.length;i++) arr[i]=bin.charCodeAt(i);
    var file=new File([arr], name, {type:mime});
    var dt=new DataTransfer();
    dt.items.add(file);
    if(!dt.files.length) return 'dt-empty';
    inp.files=dt.files;
    if(!inp.files.length) return 'assign-empty';
    /* 必须在派发前取值：change 处理函数是同步的，会立刻清空 input */
    var n=inp.files.length, sz=inp.files[0].size;
    inp.dispatchEvent(new Event('change', {bubbles:true}));
    return 'ok:'+n+':'+sz;
  })"""


def _verify_saved(cdp, title, expect_head, old_mtime):
    """保存后回读远端草稿，确认真的存上了。返回 "ok" 或失败原因。

    为什么必须有这一步（2026-09-30 实测）：旧版publish_one 点完「保存为草稿」
    就 return True，结果远端草稿正文一个字没变，脚本却报成功 —— 一整轮
    批量 37 条全部"成功"但远端是旧版，这类假成功最难查。

    判据（两个都要）：
      1. mtime 必须比保存前更新（B站只给秒级时间戳，轮询要给足窗口）；
      2. summary 前缀要匹配本地正文开头 —— summary 是 B站自己截的前 250 字，
         刚好够当"正文开头指纹"。⚠ 别指望 summary 全文对账：B站硬上限
         250 字（coral 本地 847 字，远端 summary 只有 250）。
    """
    norm = lambda s: re.sub(r"\s+", "", s or "")
    want = norm(expect_head)[:20]
    lid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
    cdp.connect_target(lid)
    try:
        # 原固定 sleep(4)：等列表页加载到 bilibili 原点即可用页内 fetch
        W.wait_js(cdp, "(function(){return document.readyState === 'complete' "
                       "&& (location.href||'').indexOf('bilibili.com') >= 0;})()",
                  4.0, gap=0.25, dwell=0.1)
        end = time.time() + 30
        last = "no-draft"
        while time.time() < end:
            r = _fetch_drafts(cdp, lid)
            ds = (r.get("drafts") if isinstance(r, dict) else None) or []
            if not ds:
                last = "草稿接口返回空（%s）" % json.dumps(
                    r, ensure_ascii=False)[:80]
            hit = None
            for d in ds:
                if d.get("title") == title:
                    hit = d
                    break
            if not hit:
                last = "远端草稿列表里找不到该标题"
            elif (hit.get("mtime") or 0) <= (old_mtime or 0):
                last = "mtime 没变（仍为 %s）" % hit.get("mtime")
            else:
                got = norm(hit.get("summary") or "")[:20]
                if want and not got.startswith(want[:12]):
                    last = "summary 开头不匹配：远端 %r" % got[:20]
                else:
                    return "ok"
            # 轮询 mtime 更新（原 4s；缩短到 1.5s 早发现，总窗口仍 30s）
            time.sleep(1.5)
        return last
    finally:
        try:
            cdp.close_target(lid)
        except Exception:
            pass


def _fetch_drafts(cdp, tid):
    """在登录页上下文里调官方草稿接口，返回 drafts 列表。"""
    js = """(async () => {
      const r = await fetch(%s, {credentials: 'include'});
      const j = await r.json();
      if (j.code !== 0) return {err: j.code, msg: j.message};
      return {drafts: (j.data && j.data.drafts) || []};
    })()""" % json.dumps(BILI_DRAFT_API)
    return cdp.eval(js, refresh_context=True)


def _pick_draft(cdp, tid, title):
    """在草稿列表里找标题匹配的草稿，返回 article_id。

    标题是**当前**草稿的标题（publish 时填的精修版），不是本地 out/bili 的
    note.json —— note.json 可能与草稿箱里存的旧版不一致（改过文案没重存）。
    """
    r = _fetch_drafts(cdp, tid)
    if not isinstance(r, dict) or r.get("err") is not None:
        raise RuntimeError("草稿接口异常: %s" % json.dumps(r, ensure_ascii=False)[:200])
    drafts = r.get("drafts") or []
    if not title:
        return (drafts[0].get("article_id") if drafts else None), drafts
    norm = lambda s: re.sub(r"\s+", "", (s or "").lower())
    want = norm(title)
    for d in drafts:
        if norm(d.get("title")) == want:
            return d.get("article_id"), drafts
    # 退而求其次：前缀匹配（草稿箱截断/改版都可能动标题尾部）
    for d in drafts:
        t = norm(d.get("title"))
        if t and (t.startswith(want[:10]) or want.startswith(t[:10])):
            return d.get("article_id"), drafts
    return None, drafts


# --------------------------------------------------------------------------
# **API 存草稿**（2026-10-01 接通，取代开编辑器点按钮）
# --------------------------------------------------------------------------
#
# 为什么从 UI 换成 API：
#   UI 路线单条 ~70 秒（开 tab → 等 iframe → 清空 → 灌正文 → 点保存 →
#   回读），批量 37 条极易撞 CDP tab 累积超时；API 路线**不开编辑器、
#   不碰 tab**，秒级完成，且不丢封面（image_urls 从旧草稿原样带回）。
#
# ⚠ **代价：行内样式不保留**。API 路线只映射段落级（标题/引用/段落），
#   粗体/颜色/居中这些富文本格式在 word.style 里，本实现不构造。
#   要样式就用 --ui 走老路。
#
# 请求形状见 bili_draft_api 模块 docstring —— 2026-10-01 之前那版
# （form-urlencoded + csrf 在 body + {type,text} 节点）**全是错的**，
# 一律 -400。

def _api_tab(cdp):
    """接一个已登录的 B站 page；必要时新开草稿箱页。返回 target_id。"""
    return bili_api._bili_tab(cdp)


def save_via_api(cid, replace=False, cdp=None, title=None, body=None,
                 refresh_cover=False, force=False, submit=0,
                 reuse_if_exists=False):
    """用 draft/add 存一条草稿（新建或按标题覆盖）。返回 True/False。

    这是 `publish_one` 的默认路径。流程全程不开编辑器：
        1. clean_body → build_arg
        2. replace / reuse_if_exists 时先按标题找 article_id + 抄旧草稿的 image_urls
        3. draft/add（带 article_id 即更新）
        4. draft/view 回读校验 mtime 变了、正文非空

    ⚠ `reuse_if_exists=True`（2026-11-26）：同标题草稿存在就**就地更新**、
      没有才新建；与 `replace=True` 的区别是后者「找不到就报错」，前者
      「找不到就新建」。二号 `publish-ai` 每跑一次新建一条重复稿就是因为它
      默认 `replace=False` 完全跳过认亲 ⇒ 档期重跑/超时重试都在烧草稿箱和额度。

    `refresh_cover=True`（2026-10-16）：把 out/toutiao/<id>/cover.png 经
        upcover 图床上传，拿到的 CDN URL 写进 image_urls —— 草稿封面
        不再必须走 UI。`force=True` 连已有封面也重传；否则仅「本来
        没封面」才传（replace 保住旧封面）。
    `cdp` 可传入复用（批量时省连接）；不给就自己建。
    """
    html = load_article_html(cid, gate=True)
    if not html:
        print("  ✗ 找不到 out/articles/%s.html" % cid)
        return False
    title = title or make_title(cid, html)
    body = body if body is not None else clean_body(html)
    plain = re.sub(r"<[^>]+>", "", body)
    risk = risk_check(title + plain)
    if risk:
        print("  ✗ 风险词未清干净：%s —— 先修 clean_body/LEADOUT_KW" % risk)
        return False
    if len(plain) < 200:
        print("  ✗ 正文仅 %d 字（B站专栏建议 ≥300），跳过" % len(plain))
        return False

    own = cdp is None
    cdp = cdp or wp.CDP(PUB_PORT)
    tid = None
    try:
        tid = _api_tab(cdp)
        aid, old = None, {}
        if replace or reuse_if_exists:
            drafts = bili_api.list_drafts(cdp)
            norm = lambda s: re.sub(r"\s+", "", (s or "").lower())
            want = norm(title)
            for d in drafts:
                if norm(d.get("title")) == want:
                    aid = d.get("article_id")
                    break
            if aid is None:               # 前缀兜底，与 _pick_draft 同策略
                for d in drafts:
                    t = norm(d.get("title"))
                    if t and (t.startswith(want[:10]) or want.startswith(t[:10])):
                        aid = d.get("article_id")
                        break
            if not aid and replace:
                print("  ✗ 草稿箱接口里没找到《%s》（现有 %d 条，"
                      "不确定是否已改标题）" % (title, len(drafts)))
                return False
            # reuse_if_exists 找不到 => 放行新建（首次建稿就是这条路），
            # 但打日志让「为什么这次是新建」可追溯。
            if not aid and reuse_if_exists and not replace:
                print("  ⓘ 草稿箱无同标题《%s》⇒ 新建（reuse_if_exists）" % title)
            if aid:
                print("  → 复用同标题草稿 aid=%s（不新建重复稿）" % aid)
            # 抄旧草稿里不想丢的字段（封面/可见性），build_arg 会原样带回
            try:
                old = bili_api.view_draft(cdp, aid)
            except Exception as e:                # noqa: BLE001
                print("    ⚠ 读旧草稿详情失败（%s），按默认值写" % str(e)[:60])
                old = {}
            old_mtime = old.get("mtime") or 0
        else:
            old_mtime = 0

        image_urls = old.get("origin_image_urls") or old.get("image_urls")
        if refresh_cover and (force or not image_urls):
            # 2026-10-16：封面走 upcover 图床上传拿 CDN URL，不再开编辑器。
            cp = cover_path(cid)
            if not cp:
                print("  ✗ 没有封面源图 out/toutiao/%s/cover.png" % cid)
                return False
            try:
                cover_url = bili_api.upload_cover(cdp, cp)
            except Exception as e:                    # noqa: BLE001
                print("  ✗ 封面上传失败（%s）—— 按无封面存，"
                      "稍后 cover --api 补" % str(e)[:100])
                cover_url = None
            if cover_url:
                print("    封面上传: %s" % cover_url[:70])
                image_urls = [cover_url]
        arg = bili_api.build_arg(
            title, body, article_id=aid,
            image_urls=image_urls,
            private_pub=old.get("private_pub", 2),
            original=old.get("original", 0),
            reprint=old.get("reprint", 1),
            submit=submit)
        out = bili_api.save_draft(cdp, arg)
        if not isinstance(out, dict) or out.get("code") != 0:
            print("  ✗ draft/add 失败：%s"
                  % json.dumps(out, ensure_ascii=False)[:200])
            return False
        new_aid = (out.get("data") or {}).get("article_id") or aid

        # 回读校验：「点了保存」≠「存上了」。UI 路线栽过这个坑（2026-09-30）。
        time.sleep(1.5)
        after = bili_api.view_draft(cdp, new_aid)
        got = (after.get("content") or "")
        ok = bool(got.strip())
        if replace and old_mtime and after.get("mtime") == old_mtime:
            ok = False
        tag = "更新" if aid else "新建"
        if ok:
            print("  ✓ API %s草稿 aid=%s《%s》正文 %d 字 / %d 段"
                  % (tag, new_aid, title, len(got),
                     len(arg["opus"]["content"]["paragraphs"])))
            # 存完必须落账。2026-10-19 之前这一层根本没有：线上攒了 49 条
            # 草稿，本地一条记录都没有 ⇒ "这条存过没有"只能开浏览器去数，
            # 补登时发现漏了 7 条。ID 是接口刚亲口给的，没有不记的道理。
            _record_draft(cid, new_aid, title)
            if after.get("image_urls"):
                print("    封面: %s" % after["image_urls"][0][:70])
            else:
                print("    ⚠ 该草稿无封面（cover --api 可补：upcover "
                      "图床 + draft/add，不开编辑器）")
            return True
        print("  ✗ 回读校验失败：mtime=%s→%s，正文 %d 字"
              % (old_mtime, after.get("mtime"), len(got)))
        return False
    finally:
        if own and tid:
            try:
                cdp.close_target(tid)
            except Exception:                # noqa: BLE001  关 tab 失败不阻断清理
                pass


def _record_draft(cid, aid, title=""):
    """存草稿成功后写台账。**写失败不能连累主流程** —— 账本是用来发现问题的，
    不该变成发布的阻塞点；漏记了下次 `bili_draft_sync` 会从线上捞回来。
    """
    try:
        import ledger as ld
        if _plat() != "bilibili":
            # 🚨 ledger.PLATFORMS 只有一号专属的老台账（bili_published.json）。
            # 二号进程建草稿别写它，否则二号记录会混进一号账；二号真值在
            # platform_posts，由发表后的 _mark_manifest_published 写。
            return
        # 用 set_draft_id 而不是 mark(DRAFT)：后者会把已经发过的 case 拉回
        # 草稿态。这里要的是"多一个 ID"，不是"改判状态"。
        ld.set_draft_id("bilibili", cid, aid, title=title,
                        note="｜%s草稿 aid=%s（draft/add 回读校验通过）"
                             % ("更新" if title else "", aid))
    except Exception as e:                              # noqa: BLE001
        print("    ⚠ 台账写入失败（不影响已存的草稿）：%s" % str(e)[:80])


def _plat():
    """当前进程在操作**哪个账号的台账**：二号（9224）→ `bilibili2`，否则 `bilibili`。

    为什么按端口判而不是按 cid 后缀：`send-draft` 走 FIFO 时**不带 `--case`**，
    认亲之前手里没有 cid，只能靠「本进程连的是哪个浏览器」分账。端口由
    `CDP_BILI_PORT` 决定（`bridge` 与 `publish_one.BILI2_ENV` 都设成 9224）。

    ⚠ 混用的后果不是报错而是**写错账**：二号进程若按 `bilibili` 读，二号的
    已发记录一条都读不到（它们记在 `bilibili2` 下）⇒ FIFO 的「排除已发布」
    形同虚设；反之在一号进程里读 `bilibili2` 会把二号的稿当成一号发过。
    """
    return "bilibili2" if PUB_PORT == 9224 else "bilibili"


def _load_manifest():
    """读整本 manifest：JSON 为底座，db 里**本账号**的记录逐条覆盖其上。

    ⚠ 2026-11-05 修：「db 有数据就只返回 db」曾把返回值裁成 bilibili 单平台子集，
    _mark_manifest_published 拿它当整本快照写回 ⇒ publish_manifest.json 被剪掉
    toutiao/wechat/xhs/aliyun/zhihu 等全部非 B站记录（101→74，实测事故）。
    返回值必须是**完整** {cid: {platform: {...}}}——快照写回与 send-draft 的
    published 去重过滤都依赖整本。

    ⚠ 2026-11-06 晚：覆盖的平台从写死的 `bilibili` 改为 `_plat()`。二号进程
    必须读到 `bilibili2` 的记录，否则：① FIFO 的「排除已发布」读不到二号的账；
    ② `send_draft` 按标题反查 case 时在一号标题里空转（二号的标题记在
    `bilibili2.title`）。JSON 底座仍是整本，不会因为换平台键而缺块。
    """
    p = os.path.join(ROOT, "data", "publish_manifest.json")
    try:
        with open(p, encoding="utf-8") as f:
            result = json.load(f)
    except Exception:
        result = {}
    if not isinstance(result, dict):
        result = {}

    plat = _plat()
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, plat)
        for p_ in posts or []:
            cid = p_["case_id"]
            existing = (result.get(cid) or {}).get(plat) or {}
            # 🚨 2026-11-30 事故：这里原来**整条重建** entry（8 个键），
            #   db 里 `draft_id` 为空就写成 `""`，把 JSON 底座里的真草稿号
            #   覆盖掉；`_mark_manifest_published` 再整本写回 ⇒ 草稿号永久
            #   消失（wagiff-app 的 343836 就是这么没的）。现在以磁盘为底，
            #   只覆盖 db **确实有值**的字段，空值一律不落。
            entry = dict(existing)
            if p_.get("state"):
                entry["state"] = p_["state"]
            for k in ("remote_id", "url", "title", "draft_id", "note"):
                if p_.get(k):
                    entry[k] = p_[k]
            entry["attempt"] = p_.get("attempt") or 0
            # at 单调不减：db 的 updated_at 可能比磁盘上的真时点旧。
            _db_at = (p_.get("updated_at") or "").strip()
            _cur_at = (entry.get("at") or "").strip()
            entry["at"] = (_db_at if _db_at[:16] > _cur_at[:16]
                           else (_cur_at or _db_at))
            # 2026-11-12：published_at 是独立的远端真值时点，投影是整条重建，
            # 必须保住它，否则 _mark_manifest_published 整本写回时会把字段洗掉。
            # 只保留磁盘上已有的值，不从 db 批量补（不引入未核实的时点）。
            if existing.get("published_at"):
                entry["published_at"] = existing["published_at"]
            result.setdefault(cid, {})[plat] = entry
    except Exception:
        pass
    finally:
        db.close_conn()

    return result


def ledger_slot(cid):
    """产物 id → `(台账平台, 台账 case_id)`。

    `-b2` 是**二号产物 id 的后缀**（`bridge.ext_id` 定的，一号/二号不许落
    同一个文件），不是第二个 case。台账必须记成
    `('bilibili2', ext-ep-004-quake)` —— 记成 `('bilibili', ext-...-b2)`
    会让一号读成「今天发过了」，而二号自己的账还是空的。
    """
    base = str(cid or "")
    # 🚨 2026-11-15 开二号 AI 通道后，cid 不再是判账号的可靠依据：AI case
    # 不带 `-b2`，但它是 9224 账号发的，必须记进 bilibili2。改按进程端口
    # （= 实际操作的账号，见 `_plat`）分账；`-b2` 后缀仍要剥（游戏产物 id）。
    # 漏改的后果：二号发的 AI 稿被记进 platform_posts(platform='bilibili')，
    # 一号据此判重/算额度会读成「今天这篇发过了」，而二号自己的账仍是空的。
    plat = _plat()
    if plat == "bilibili2":
        return "bilibili2", (base[:-3] if base.endswith("-b2") else base)
    if base.endswith("-b2"):        # 兼容：一号进程误传二号产物 id
        return "bilibili2", base[:-3]
    return "bilibili", base


def _mark_manifest_published(cid, remote_id, title=""):
    """B站真发成功后写清单：state=published + remote_id（幂等真值）。

    写入 SQLite ledger（platform_posts, platform='bilibili'）为真值；
    同时双写 `publish_manifest.json` 快照，供仍直接读 JSON 的旧脚本
    （publish_one、bilibili 适配器 fallback 等）兼容。

    ⚠ 2026-11-30：格式口径收到 `multiplatform.state.save_manifest_obj`
       （indent=2 + sort_keys + 尾换行，与磁盘现状一致）。原来这里写死
       `indent=1`，与 11-26 之后的文件格式不符 ⇒ 每次 B 站发布都把 4900
       行文件整体重排。以后改格式只改那一个函数，别在这里另写一份。

    🚨 2026-11-06：`-b2` 是**二号产物 id 的后缀**（`bridge.ext_id` 定的），
    不是第二个 case。写账前必须剥掉后缀、把平台改成 `bilibili2` ——
    否则二号的发布记录会以 `ext-ep-004-quake-b2` 的身份写进
    `platform='bilibili'`（**一号的账**）：一号据此算日配额、做判重，会读成
    「今天这一篇已经发过了」；而二号自己的账仍是空的，`dedupe` 认不出来。
    收口放在这里而不是各调用点，是因为 `ui_publish_draft` 也会写一次。
    """
    platform, base = ledger_slot(cid)
    cid = base
    stamp = time.strftime("%Y-%m-%d %H:%M")   # 三本账同一个发布时点，别各取 now()
    conn = db.get_conn()
    try:
        db.upsert_post(conn, cid, platform, {
            "state": "published",
            "remote_id": remote_id,
            "url": "",
            "title": title or "",
            "draft_id": "",
            "attempt": 0,
            "published_at": stamp,
            "updated_at": stamp,
            "note": "草稿箱→发布（send-draft）",
        })
    finally:
        db.close_conn()

    # 双写 JSON 快照（原子替换，供旧脚本只读兼容）
    # 🚨 2026-11-30：改成**单条 patch**。原来 `_load_manifest()` 会带上本平台
    #   全部 db 记录再整本 dump ⇒ 发一篇把该平台几十条历史漂移一起写回。
    p = os.path.join(ROOT, "data", "publish_manifest.json")
    try:
        from multiplatform.state import patch_manifest_one
        fields = {
            "state": "published",
            "remote_id": remote_id,
            "at": stamp + " 草稿箱→发布（send-draft）",
            # 独立的远端发表时点（无说明文字），供 import_to_db 重建时使用。
            "published_at": stamp,
        }
        if title:
            fields["title"] = title
        patch_manifest_one(cid, platform, fields, p)
    except Exception as e:                         # noqa: BLE001
        sys.stderr.write("⚠ manifest JSON 快照写失败(%s)：%s\n" % (cid, e))
        print("    ⚠ 清单写入失败（不影响已发布的草稿）：%s" % str(e)[:80])

    # 🚨 二号的真账簿在**游戏仓**（2026-11-06）：FIFO 不经过 bridge，没人替
    #    它写 `data/publish_state.json`。少了这一笔，游戏仓
    #    `ledger.blocks_republish()` 看不见本次发布，手动
    #    `bridge publish --slug <同一期>` 就会重发；`games_state.published()`
    #    也少一路证据。收口在这里，因为本函数**只在「已发表列表按 aid
    #    回读命中」之后**才被调用 —— toast「提交成功」不算发布。
    # 🚨 2026-11-15 开二号 AI 通道后的收窄：游戏仓台账只收**游戏期**
    #   （`ext-ep-NNN-*`）。AI case 不是游戏仓期次，写进去会凭空多一条伪期次，
    #   `GS.entries('bilibili2')` / bridge 遍历 articles 时把它当游戏稿；
    #   而 `blocks_republish()` 要防的正是「同一期游戏重发」，对 AI case 无意义。
    #   本仓真值 `platform_posts(platform='bilibili2')` 上面已写好，不受影响。
    if platform == "bilibili2" and str(cid).startswith("ext-ep-"):
        try:
            import games_state as GS
            action, entry = GS.record_published(
                "bilibili2", cid, remote_id=remote_id, title=title,
                at=stamp,
                note="send-draft：已发表列表按 aid 回读命中（FIFO 补账）")
            print("    游戏仓台账补账：%s / aid=%s / %s"
                  % (action, entry.get("remote_id"), GS.state_path()))
        except Exception as e:                     # noqa: BLE001
            # 文章已真发出去了，补写失败不能把发布判成失败；但必须显眼，
            # 否则 blocks_republish 会一直漏判且不留痕迹。
            sys.stderr.write(
                "⚠ 游戏仓台账补写失败（本仓 db 已记 published，"
                "但 blocks_republish 会漏判）：%s\n" % e)
            print("    ⚠ 手动补账：python -X utf8 "
                  "scripts/bili2_ledger_backfill.py --go")
    elif platform == "bilibili2":
        print("    二号 AI case 不写游戏仓台账（本仓 db 已记 published）")


def _mark_manifest_auditing(cid, aid, title="", diag=""):
    """发布后短探未命中 ⇒ 记 `auditing`（已提交、待下一轮回读），**不阻塞**。

    红线（同两朵云 / 头条的 auditing 口径）：
      · 不写 `published_at`、不写 `url`、不写游戏仓 `published`；
      · 已 published 的行**绝不降级**（直接返回 False）；
      · 下一轮 `audit_pending_recheck.py --apply` 按标题在公开列表命中后才推进
        `published`（届时 remote_id 换成线上真 id、published_at 沿用本次提交时点）。

    `remote_id` / `draft_id` 先记草稿 aid：发布后 aid 会重分配，它只是
    「当时提交的是哪条草稿」的留证，判据不许按它认亲。
    """
    platform, base = ledger_slot(cid)
    cid = base
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    note = ("[%s 已提交待审] 草稿 %s 点发布并见成功提示，短探未在已发表列表命中"
            "（%s）⇒ 记 auditing（published_at 留空）；下一轮 audit_pending_recheck"
            " 按标题在公开列表补回读" % (stamp[:10], aid, str(diag or "未命中")[:120]))
    conn = db.get_conn()
    try:
        row = conn.execute(
            "select state,note from platform_posts where case_id=? and platform=?",
            (cid, platform)).fetchone()
        if row and (row["state"] or "") == "published":
            print("    ⚠ 台账已 published，不降级为 auditing（忽略本次提交记录）")
            return False
        old_note = (row["note"] if row else "") or ""
        if old_note and note not in old_note:
            note = old_note + "｜" + note
        db.upsert_post(conn, cid, platform, {
            "state": "auditing", "remote_id": str(aid), "url": "",
            "title": title or "", "draft_id": str(aid), "attempt": 0,
            "published_at": None, "updated_at": stamp, "note": note,
        })
    except Exception as e:                             # noqa: BLE001
        print("    ⚠ 记 auditing 失败（台账未写）：%s" % str(e)[:100])
        return False
    finally:
        db.close_conn()

    p = os.path.join(ROOT, "data", "publish_manifest.json")
    try:
        from multiplatform.state import patch_manifest_one
        fields = {"state": "auditing", "remote_id": str(aid),
                  "draft_id": str(aid),
                  "at": stamp + " 已提交待审（auditing）"}
        if title:
            fields["title"] = title
        patch_manifest_one(cid, platform, fields, p)
    except Exception as e:                             # noqa: BLE001
        sys.stderr.write("⚠ manifest JSON（auditing）写失败(%s)：%s\n" % (cid, e))
    return True


# --------------------------------------------------------------------------
# 编辑器 UI 真发布（2026-10-20 实测定案：这才是 B站唯一的发布通道）
# --------------------------------------------------------------------------
# 接口层没有发布端点（`build_arg` 注释），唯一入口是编辑器 iframe 底部那枚
# `vui_button--blue`「发布」按钮。它能不能点，判据全在页面上：
#
#   · class 带 `vui_button--disabled` / `btn.disabled === true` → 灰的
#   · 灰的**唯一常见原因**是「已达到当日投稿上限，只能保存草稿哦~」
#     —— 编辑器顶部一行橙字。
#     额度规则（2026-10-20 查证，B站官方专栏公告 cv17041071 + 等级规则）：
#       · lv0~lv3：**1 篇/天**；lv4 及以上：5 篇/天（公告只写 5 篇，是上限）
#       · 被审核退回的文章再投不占额度
#     **本账号是 lv0~lv3 档**（2026-10-20 实测：当天只发 1 篇即被拦），
#     所以对本账号有效的数字是 1，不是公告面上的 5。别把上限当本账号额度。
#
# ⚠ 2026-10-20 之前这里写着「headless 下恒 disabled（封面校验）」——**错的**。
#   实测：草稿封面设好了（`.selected-cover` 在 DOM 里、`origin_image_urls`
#   有值），按钮照样灰；真正的原因是当天额度用完了。抄就和封面都没关系。
JS_PUBLISH_STATE = _iframe_js("""
      var btn=[].slice.call(d.querySelectorAll('button,[role=button]'))
               .find(function(b){return (b.innerText||'').trim()==='发布';});
      var txt=d.body.innerText||'';
      var hint='';
      ['已达到当日投稿上限','当日投稿上限'].forEach(function(k){
        if(!hint && txt.indexOf(k)>=0) hint=k;});
      if(!btn) return JSON.stringify({found:false, quota:!!hint, hint:hint});
      var rc=btn.getBoundingClientRect();
      return JSON.stringify({
        found:true, quota:!!hint, hint:hint,
        disabled: btn.disabled===true,
        cls:String(btn.className),
        x:Math.round(rc.x), y:Math.round(rc.y),
        w:Math.round(rc.width), h:Math.round(rc.height)});
""")

JS_CLICK_PUBLISH = _iframe_js("""
      var b=[].slice.call(d.querySelectorAll('button,[role=button]'))
            .find(function(x){return (x.innerText||'').trim()==='发布';});
      if(!b) return 'no-btn';
      if(b.disabled) return 'disabled';
      b.scrollIntoView({block:'center'});
      b.click();
      return 'clicked';
""")

#: 发布后可能弹二次确认。只在弹窗**确实在说发布这件事**时才点「确定」——
#: 宁可漏点也不能乱点（旁边就有「删除」「清空」之类不可逆的按钮）。
JS_CONFIRM_DIALOG = _iframe_js("""
      var dlg=d.querySelector('.vui-dialog, .vui-modal, [class*=dialog]');
      if(!dlg) return 'no-dialog';
      var t=dlg.innerText||'';
      if(!/发布|投稿|专栏/.test(t)) return 'not-publish-dialog';
      var b=[].slice.call(dlg.querySelectorAll('button'))
             .find(function(x){return ['确定','确认','确认发布'].indexOf(
                                 (x.innerText||'').trim())>=0;});
      if(!b) return 'no-btn';
      b.click();
      return 'confirmed';
""")

JS_SUCCESS_HINT = _iframe_js("""
      var t=d.body.innerText||'';
      if(t.indexOf('提交成功')>=0) return 'toast:提交成功';
      if(t.indexOf('发布成功')>=0) return 'toast:发布成功';
      return '';
""")

QUOTA_HINT_RE = ("已达到当日投稿上限", "当日投稿上限")


def publish_btn_state(cdp):
    """读编辑器里「发布」按钮的当前状态。返回 dict（读不到返回 {}）。"""
    r = cdp.eval(JS_PUBLISH_STATE, refresh_context=True)
    if isinstance(r, str):
        try:
            r = json.loads(r)
        except ValueError:
            return {}
    return r if isinstance(r, dict) else {}


def publish_verdict(st):
    """纯函数：把 `publish_btn_state` 的结果翻成 (能不能点, 原因)。

    ⚠ **顺序是有讲究的**：先看投稿上限，再看 disabled。反过来写会得出
    「封面/正文校验没过」的错误结论 —— 这正是 2026-10-20 之前把额度问题
    误诊成「headless 封面校验」的原因。
    """
    if not st:
        return False, "读不到发布按钮状态（编辑器 iframe 可能没就位）"
    if not st.get("found"):
        if st.get("quota"):
            return False, "今日投稿上限已到（%s），按钮都没渲染出来" % st.get("hint")
        return False, "编辑器里没找到「发布」按钮（页面改版？去 devtools 核一眼）"
    if st.get("quota"):
        return False, ("今日投稿额度用完了（编辑器顶上的原话：「%s」）—— "
                       "别的都是白试，明天额度刷新再来"
                       % (st.get("hint") or QUOTA_HINT_RE[0]))
    if st.get("disabled"):
        return False, ("发布按钮是灰的（class=%s），页面上也没有投稿上限提示 "
                       "—— 多半是标题/正文/封面有没过校验的项，去浏览器看红色提示"
                       % st.get("cls"))
    return True, "可点（@%s,%s %sx%s）" % (st.get("x"), st.get("y"),
                                       st.get("w"), st.get("h"))


def _open_editor_tab(cdp, aid, tries=2):
    """开/重启 aid 的编辑器 tab 并等 iframe 就绪。返回 tab_id 或 None。"""
    tid = None
    for attempt in range(1, tries + 1):
        tid = cdp.new_target(BILI_EDIT_URL % aid)["id"]
        cdp.connect_target(tid)
        # 等编辑器页导航/加载完成（原固定 7s / 4s）；iframe 由 _wait_iframe_ready 轮询
        W.wait_js(cdp, "(function(){return document.readyState === 'complete' "
                       "&& (location.href||'').indexOf('bilibili.com') >= 0;})()",
                  7.0 if attempt == 1 else 4.0, gap=0.3)
        if _wait_iframe_ready(cdp, "read-editor", SEL["body"], 30):
            return tid
        print("    iframe 未就绪（第 %d 次），换 tab 重来" % attempt)
        try:
            cdp.close_target(tid)
        except Exception:                          # noqa: BLE001
            pass
        time.sleep(2)
    return None


def _ensure_cover_remote(cdp, cid, draft):
    """这条草稿远端有没有封面；没有就用 upcover + draft/add 补一张。

    封面不是发布的前置校验（实测有封面也照样可能因额度被拦），但发不设封面
    的文章属于自己给自己找麻烦，所以还是补一下。返回 True/False/null（未知）。
    """
    if _cover_of(draft):
        return True
    print("    远端无封面 → upcover 补一张")
    return save_via_api(cid, replace=True, cdp=cdp, refresh_cover=True)


def _match_case_draft(pool, cid, want_title):
    """纯函数：在草稿池里挑属于 cid 的那条。返回 (draft, 为什么挑它)。

    两级匹配：标题**精确等于**预期标题 → 标题里**含 case 名**。
    线上草稿标题可能被改过（如 divine-widgets），所以第二级不是多余的。
    """
    want = _norm_title(want_title)
    if want:
        for d in pool:
            if _norm_title(d.get("title")) == want:
                return d, "标题精确命中"
    key = _norm_title(cid)
    for d in pool:
        if key and key in _norm_title(d.get("title")):
            return d, "标题含 case 名"
    return None, ("草稿箱里没有属于 %s 的草稿（标题既不等于《%s》，也不含 "
                  "case 名）" % (cid, want_title or cid))


def case_title(cid, html):
    """「按 case 认亲」时用的期望标题。

    🚨 二号（`-b2`）**不许走 `make_title`**（2026-11-06 实测）：
    `make_title` 把标题硬截到 30 字，而二号的稿标题来自游戏仓
    `meta.title_alt`（写进 `-b2.html` 的 h1，B站上限 40）。
    33 字的「Cataclysm-DDA：数据驱动的末日生存 Roguelike」被截成
    「…末日生存 Rog」后与箱里草稿标题不等 ⇒ 精确匹配失败、第二级
    「含 case 名」也失败（标题里没有 `ext-ep-010-...-b2`）⇒
    `send-draft --case` 认不出这条草稿，它会**永远躺在箱里**，而档期每天
    还照选这一期（`dedupe` 认的是「已有草稿」）。实测 8 条里就这一条挂着。

    「建稿用哪个标题」与「认亲用哪个标题」必须是**同一个函数**说了算：
    建稿走 `cmd_draft --title`（bridge 传 `title_for()`，即 h1），
    所以认亲也只能读 h1。
    """
    if str(cid or "").endswith("-b2"):
        return extract_title(html) or ""
    return make_title(cid, html) if html else ""


def _pick_target_draft(pool, cid=None):
    """挑一条草稿：给了 cid 就挑它的，否则挑**存入最久**的（与小红书/头条同口径）。"""
    if not cid:
        return sorted(pool, key=lambda d: d.get("mtime") or 0)[0], "最久未发布草稿"
    html = load_article_html(cid)
    d, why = _match_case_draft(pool, cid, case_title(cid, html))
    return (d, "--case %s（%s）" % (cid, why)) if d else (None, why)


def filter_banned_drafts(pool, case_of=None):
    """内容禁区（MEMORY #32 宗教 / #33 用户否决稿）：挑稿前剔除。

    判据与公众号 FIFO 共用 `content_ban.is_banned`（单一源，不另写词表）。
    必须在 `_pick_target_draft` 之前调用 —— 被否决/宗教稿按 FIFO 会一直排
    在队首，只靠人记每次都会漏（12-06 公众号最久未发就是已否决的
    《Quran Unlock》）。case_of(draft) -> case id，认不出时只用标题判。
    返回 (kept, banned)，banned 元素为 (aid, title, 原因)。
    """
    import content_ban as CB
    kept, banned = [], []
    for d in pool or []:
        title = d.get("title") or ""
        cid = None
        if case_of:
            try:
                cid = case_of(d)
            except Exception:                          # noqa: BLE001
                cid = None
        bad, why = CB.is_banned(cid, title)
        if bad:
            banned.append((d.get("article_id"), title, why))
        else:
            kept.append(d)
    return kept, banned


def _draft_case_id(title, by_title, plat, cases, games_cache=None):
    """草稿标题 → case_id。**挑稿剔重与发布记账共用这一份认亲口径**。

    🚨 PRD #90：从前 `send_draft` 后半段自己反查一遍 case、前半段过滤却只按
       manifest 的 `remote_id` / `title`（建稿时的标题镜像，#83）⇒ 两处口径
       不同，挑稿时认不出「标题改过的已发案例」（二号箱内 8 条 11-06 全换过
       标题）。抽成一个函数后，挑稿阶段就能按 (case_id, platform) 剔重。

    by_title:  归一标题 → case_id，由本账号的 manifest 平台键构造
    cases:     `load_cases()` 结果，只在标题反查不到时按案例名兜底
    """
    nw = re.sub(r"\s+", "", title or "")
    if nw and nw in by_title:
        return by_title[nw]
    if plat == "bilibili2":
        cache = games_cache if games_cache is not None else {}
        if title not in cache:
            try:
                cache[title] = _cid_from_games(title) or ""
            except Exception:                       # noqa: BLE001
                cache[title] = ""
        if cache[title]:
            return cache[title]
    for c in cases or []:
        nm = re.sub(r"\s+", "", c.get("name") or "")
        if nm and (nm in nw or nw in nm):
            return c["id"]
    return ""


def probe_aid_state(cdp, aid):
    """判一个 `aid` 现在处在什么状态，返回 `(state, detail)`。

    2026-12-04 加。二号 cooldock 那次「草稿箱消失 + 已发表列表查不到」被判成
    「渠道侧静默扣稿」，其实稿子早发出去了。同型事故 12-02 mausbot 已经犯过
    一次（380628→54184033），当天又犯（380886→54216166），共同信号就两条：

      · `draft/view(aid)` 回 `47030 该草稿已失效`
      · `article/view(aid)` 回 `-404 啥都木有`

    **这两条不是失败**，是「草稿被发布动作消费掉」的正常表现 —— 真发出去的
    那篇拿到了**新 id**（aid 重分配），旧 id 两边自然都读不到。

    state 取值：`draft` 草稿还在 / `consumed` 已被发布消费 / `article` aid
    本身就是已发表 id / `unknown` 判据不足（别据此断言成功或失败）。
    """
    consumed = False
    try:
        dv = bili_api.view_draft(cdp, aid)
        if dv:
            body = dv.get("content") or ""
            return ("draft", "draft/view 正常，草稿仍在（正文 %d 字）" % len(body))
    except Exception as e:                                  # noqa: BLE001
        msg = str(e)
        consumed = ("47030" in msg) or ("已失效" in msg)

    art_msg = ""
    try:
        import bili_edit_published as bep
        av = bep.article_view(cdp, aid)
        if av and (av.get("title") or av.get("content")):
            return ("article", "article/view 正常（标题 %r）"
                    % (av.get("title") or "")[:24])
    except Exception as e:                                  # noqa: BLE001
        art_msg = str(e)[:90]

    if consumed:
        return ("consumed",
                "draft/view 回 47030 该草稿已失效 ⇒ 草稿已被发布消费")
    return ("unknown", "draft/view 与 article/view 都读不到（%s）" % art_msg)


def _verify_published_body(cdp, pid, title="", min_len=200):
    """`article/view` 核验一篇是否真是我们要的那篇（标题一致 + 正文非空）。

    只在「没有发布前快照、只能按标题认亲」时用：光凭标题会把历史同题旧文
    认成这次发的（假绿），再核一遍正文才敢记账。
    """
    try:
        import bili_edit_published as bep
        av = bep.article_view(cdp, pid)
    except Exception:                                       # noqa: BLE001
        return False
    if not av:
        return False
    if title and not _title_like(av.get("title"), title):
        return False
    return len(av.get("content") or "") >= min_len


def settle_published(cdp, aid, title="", before_ids=None, timeout=None,
                     allow_title_without_snapshot=False, quiet=False):
    """发布后回读：等已发表列表出现这一篇，返回 `(published_id, how, diag)`。

    认亲两路（沿用 2026-11-07 定的口径）：
      ① `id == aid` —— 没重分配；
      ② 标题精确命中 **且** 该 id 不在 `before_ids`（发布前快照）里 —— 重分配。

    `before_ids is None`（发布前快照没抓到）时默认**不做**标题认亲，宁可报
    待定也不假绿；只有 `allow_title_without_snapshot=True`（事后补救通道
    `settle` 子命令）才放行，并且必须再用 `_verify_published_body` 核正文。

    🚨 窗口从 40s 拉长（2026-12-04）：0–60s 每 4s、60–180s 每 10s、之后每
    30s，默认 420s（`BILI_SETTLE_TIMEOUT` 可覆盖）。二号实测列表延迟可达
    十几分钟，原来 40s 窗口必然把「已发」判成「没发出去」，然后人工复核时
    草稿又回 47030 ⇒ 二次误判成「静默扣稿」。等的时候把 aid 状态打出来，
    日志上一眼能看出是「在等列表」还是「真没发」。
    """
    if timeout is None:
        try:
            timeout = int(os.environ.get("BILI_SETTLE_TIMEOUT", "420"))
        except ValueError:
            timeout = 420

    t0 = time.time()
    probe = None
    last_n = -1
    while True:
        elapsed = time.time() - t0
        try:
            pub = bili_api.list_published_articles(cdp, max_page=5) or []
        except Exception as e:                              # noqa: BLE001
            pub = []
            if not quiet:
                print("    [settle] 拉已发表列表失败：%s" % str(e)[:90])

        for a in pub:
            pid = str(a.get("id"))
            if pid == str(aid):
                return (pid, "按草稿 aid 命中（等 %ds）" % elapsed, "aid 未重分配")
            if not title or not _title_like(a.get("title"), title):
                continue
            fresh = (before_ids is None) or (pid not in before_ids)
            if not fresh:
                continue
            if before_ids is None:
                if not allow_title_without_snapshot:
                    continue
                if not _verify_published_body(cdp, pid, title):
                    continue
            return (pid,
                    "按标题命中（aid 重分配 %s → %s，等 %ds）"
                    % (aid, pid, elapsed),
                    "草稿被发布消费，新 id 已重分配")

        # 只探一次，用来在日志里区分「草稿还在（可能没点成功）」与
        # 「草稿已被消费（已提交，纯等列表）」。
        if probe is None and elapsed >= 8:
            try:
                probe = probe_aid_state(cdp, aid)
                if not quiet:
                    print("    [settle] aid=%s 状态：%s — %s"
                          % (aid, probe[0], probe[1]))
            except Exception as e:                          # noqa: BLE001
                probe = ("unknown", "探测失败：%s" % str(e)[:70])

        if elapsed >= timeout:
            break
        if not quiet and len(pub) != last_n:
            print("    [settle] 已等 %ds / %ds，列表 %d 条，未命中"
                  % (elapsed, timeout, len(pub)))
            last_n = len(pub)
        time.sleep(4 if elapsed < 60 else (10 if elapsed < 180 else 30))

    diag = "等满 %ds 仍未在已发表列表命中" % timeout
    if probe:
        diag += "；aid 状态 %s（%s）" % (probe[0], probe[1])
        if probe[0] == "consumed":
            diag += " —— 草稿已被发布消费，**大概率已提交**，只是列表还没出"
    return None, "", diag


def ui_publish_draft(cdp=None, aid=None, cid=None, title="", dry=False,
                     keep_tab=False, async_settle=True):
    """**真发布**一条已有草稿（编辑器 UI 点「发布」）。返回 (ok, 说明)。

    这是 B站唯一的发布通道。全流程：
      1. 补封面（没有的话）
      2. 开编辑器 tab → 等 read-editor iframe
      3. `publish_btn_state` + `publish_verdict` 判能不能点
         （投稿上限 / 按钮灰 都在这里中止，**不假装成功**）
      4. 点发布 → 可能有二次确认 → 等「提交成功」toast
      5. **短探已发表列表**：命中就记账（清单 + ledger）返回 ok=True；
         没命中（审核/列表延迟）**不阻塞**：LAST_UI_RESULT.status 记为
         "auditing"，由 `send_draft` 记 auditing 台账、退出码 8 交下一轮
         `audit_pending_recheck` 按标题补回读（`async_settle=False` 退回
         旧的阻塞等满 420s，逃生口）。

    🚨 第 5 步不能只认建稿时的 aid（2026-11-07 实测踩过）：B站草稿一发表就
    会**重分配专栏 cvid**（草稿 aid=376917 → 已发表 id=53797678），只按 aid
    回读必然漏判 ⇒ 文章已经公开，脚本却报「失败」且不记账，第二天还可能重发。
    现在两路认亲：aid 原样命中，或「标题精确命中 + 列表里新出现的 id」。
    发布前先给已发表列表拍快照，是为了把「这次新发的」与「本来就有的同标题
    旧文」分开 —— 否则按标题匹配会伪造成功（假绿）。快照抓不到时退回只认
    aid，宁可报待定也不假绿。记账一律用**回读到的真实 id**，不是草稿 aid。

    ok=True 只在第 5 步命中时返回。返回 False 时说明里会写清卡在哪一步。
    """
    own = cdp is None
    cdp = cdp or wp.CDP(PUB_PORT)
    tid = None
    LAST_UI_RESULT.update(status="", cid=cid or "", aid=str(aid or ""),
                          published_id="")
    try:
        # 1) 远端草稿信息（封面判据用）
        _api_tab(cdp)
        drafts = bili_api.list_drafts(cdp) or []
        draft = next((d for d in drafts if str(d.get("article_id")) == str(aid)),
                     {})
        if cid and not dry:
            if not _ensure_cover_remote(cdp, cid, draft):
                return False, "封面没补上（不影响额度判断，但本次中止）"

        # 1b) 发布前的「已发表列表」快照：按标题认亲时用来分辨新增 vs 旧文。
        #     抓不到 ⇒ None（未知），第 5 步退回只认 aid，不假绿。
        try:
            before_ids = {str(a.get("id")) for a in
                          (bili_api.list_published_articles(cdp, max_page=3) or [])}
        except Exception:                                   # noqa: BLE001
            before_ids = None

        # 2) 开编辑器
        tid = _open_editor_tab(cdp, aid)
        if not tid:
            return False, "编辑器 iframe 两次都没就绪"
        # 原固定 sleep(2)：等发布按钮/额度提示渲染出来即继续（上限仍 2s）
        W.wait_until(
            lambda: (lambda s: bool(s.get("found") or s.get("quota")))(
                publish_btn_state(cdp)), 2.0, gap=0.2)

        # 3) 能不能点
        st = publish_btn_state(cdp)
        ok, why = publish_verdict(st)
        print("    发布按钮：%s" % why)
        if dry:
            return ok, "DRY：" + why
        if not ok:
            return False, why

        # 4) 点
        r = cdp.eval(JS_CLICK_PUBLISH, refresh_context=True)
        print("    点发布：%s" % r)
        if r != "clicked":
            return False, "发布按钮没点动（%s）" % r
        # 原固定 sleep(2.5)：等确认弹窗或成功提示出现（只读探测，不点按钮；
        # 真正的点击仍只在下面 JS_CONFIRM_DIALOG 调一次）
        W.wait_until(lambda: bool(cdp.eval(_iframe_js(
            "var t=d.body.innerText||'';"
            "return !!(d.querySelector('.vui-dialog, .vui-modal, [class*=dialog]'))"
            " || t.indexOf('提交成功')>=0 || t.indexOf('发布成功')>=0;"),
            refresh_context=True)), 2.5, gap=0.2)
        dlg = cdp.eval(JS_CONFIRM_DIALOG, refresh_context=True)
        if dlg == "confirmed":
            print("    二次确认已点")
        elif dlg != "no-dialog":
            print("    有弹窗但不是发布确认（%s），不动它" % dlg)

        hint = ""
        end = time.time() + 20
        while time.time() < end and not hint:
            hint = cdp.eval(JS_SUCCESS_HINT, refresh_context=True) or ""
            if hint:
                break
            # 轮询间隔 1.5s → 0.3s：成功提示一出现就抓（窗口仍 20s）
            time.sleep(0.3)
        if hint:
            print("    编辑器提示：%s" % hint)

        # 5) 回读：aid 原样命中，或「标题精确 + 列表里新出现的 id」命中。
        #    2027-01-02 异步 settle：默认只短探 `async_probe_timeout()` 秒
        #    （env BILI_ASYNC_PROBE_TIMEOUT，默认 20s），不再阻塞等满 420s ——
        #    二号列表延迟可达十几分钟，旧路径把「已发」拖成 7 分钟空等。
        #    短探没命中 ⇒ LAST_UI_RESULT.status="auditing"，由 send_draft 记
        #    `auditing`（不写 published_at / url / 游戏仓 published），
        #    下一轮 `audit_pending_recheck --apply` 按标题在公开列表补回读。
        #    `async_settle=False` 退回旧窗口（逃生口）。
        _api_tab(cdp)
        published_id, how, settle_diag = settle_published(
            cdp, aid, title=title, before_ids=before_ids,
            timeout=(async_probe_timeout() if async_settle else None))
        if not published_id:
            hint = ("bilibili_publish.py settle --aid %s" % aid)
            if title:
                hint += " --title %s" % json.dumps(title, ensure_ascii=False)
            if async_settle:
                LAST_UI_RESULT["status"] = "auditing"
                return False, ("待定：%s —— **不记账为 published、别原地重发**。"
                               "已提交待审的由下一轮 audit_pending_recheck 按标题"
                               "在公开列表补回读推进 auditing→published；"
                               "也可手工复核 `%s`（草稿已失效 + 旧 aid -404 就说明"
                               "已经提交发布，只是列表还没出）"
                               % (settle_diag, hint))
            return False, ("待定：%s —— **不记账、别原地重发**。"
                           "复核跑 `%s`（草稿已失效 + 旧 aid -404 就说明"
                           "已经提交发布，只是列表还没出）" % (settle_diag, hint))

        # ⚠ 记账用回读到的真实 id：草稿 aid 在发表后已作废（2026-11-07 实测）。
        LAST_UI_RESULT["status"] = "published"
        LAST_UI_RESULT["published_id"] = str(published_id)
        _mark_manifest_published(cid, published_id, title)
        # 🚨 本仓 `ledger` 的 PLATFORMS 只有 `bilibili`（一号专属的
        #    bili_published.json），压根没有 `bilibili2`。此前这里写死一号，
        #    二号发布会把 `ext-ep-xxx` 记进一号的账 ⇒ 一号判重误拦。
        #    二号的真账簿在游戏仓，已由 `_mark_manifest_published` 补写。
        if ledger_slot(cid)[0] == "bilibili":
            try:
                import ledger as ld
                ld.promote("bilibili", cid, published_id, title=title,
                           evidence="editor-ui-publish")
            except Exception as e:                 # noqa: BLE001
                print("    ⚠ ledger 层同步失败（清单已记 published）：%s"
                      % str(e)[:80])
        return True, "已发布并记账 %s（%s）" % (published_id, how)
    finally:
        if not keep_tab and tid:
            try:
                cdp.close_target(tid)
            except Exception:                      # noqa: BLE001  关 tab 失败不阻断清理
                pass
        if own:
            try:
                cdp.close()
            except Exception:                      # noqa: BLE001  关 WS 失败不阻断清理
                pass


def cmd_settle(args):
    """事后复核 + 补账：发布进程被 SIGTERM、或回读返回「待定」之后用。

    🚨 铁律：这种情况**绝不重发**。先确认稿子到底发没发 —— `draft/view` 回
    47030 已失效 + 旧 `article/view` 回 -404，等于「已提交发布」，只是已发表
    列表还没刷出来。等列表命中再记账才是正解（2026-12-02 mausbot /
    12-04 cooldock 两次都栽在「先判失败、再当丢稿」上）。
    """
    cdp = wp.CDP(PUB_PORT)
    try:
        _api_tab(cdp)
        aid = str(args.aid)
        title = args.title or ""
        if not title:
            print("  ⚠ 没给 --title：只能按 aid 认亲，一旦重分配就必然认不出")
        pid, how, diag = settle_published(
            cdp, aid, title=title, before_ids=None,
            allow_title_without_snapshot=True, timeout=args.timeout)
        if not pid:
            print("  ✗ 未命中：%s" % diag)
            print("  ⇒ 不记账、不重发；刚点过发布的，隔几分钟再跑一次本命令")
            return 3
        print("  ✓ 命中：aid=%s（%s）" % (pid, how))
        if args.dry:
            print("  [dry] 不记账")
            return 0
        cid = args.case
        if not cid and title:
            cid = _draft_case_id(title, {}, _plat(), load_cases(), {})
        if not cid:
            print("  ⚠ 反查不到 case（清单标题/案例名/游戏仓期次都没匹配上），"
                  "只报 id 不记账；加 --case 后重跑即可记账")
            return 4
        _mark_manifest_published(cid, pid, title)
        print("  ✓ 已记账 %s / %s → %s" % (cid, _plat(), pid))
        return 0
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.close()
        except Exception:                                   # noqa: BLE001  关 WS 失败不阻断清理
            pass


def send_draft(cdp=None, dry=False, cid=None):
    """从草稿箱挑**存入最久**的一条（与小红书/头条口径一致）**真发布**。

    2026-10-20 实测定案：`draft/add submit=1` 只是保存草稿，**不会发布**；
    真发只有一条路 —— 编辑器 UI 的「发布」按钮（`ui_publish_draft`）。
    这条路能不能走通取决于**当日投稿额度**（本账号 lv0~lv3 档 = 1 篇/天，
    2026-10-20 实测当天只发 1 篇即被拦；公告面的 5 篇是 lv4+ 的上限，别抄），
    额度用完按钮是灰的，此时本函数**明确报失败**，不会写进清单、也不会假装成功。

    返回 (ok, cid, aid, title)：ok=True 表示已在已发表列表回读命中。
    """
    own = cdp is None
    cdp = cdp or wp.CDP(PUB_PORT)
    # ⚠ 别在这里 `_close_stale_bili_tabs(cdp)`：那样会把 `_api_tab` 接下来要复用
    #   的 bilibili 页面 target 关掉，而 list_targets 可能有延迟还看得到它 ⇒
    #   连上一个正在关闭的 target，第一次 eval 就 WinError 10053
    #   （2026-10-20 实测）。UI 发布开的编辑器 tab 由 ui_publish_draft 自己收。
    try:
        _api_tab(cdp)
        drafts = bili_api.list_drafts(cdp)
        if not drafts:
            print("  ✗ 草稿箱是空的")
            return (False, None, None, None)
        # 过滤已在清单标 published 的（按 remote_id 或标题），避免重复发。
        # ⚠ 平台键必须跟本进程的账号走（见 `_plat`）：二号记录在 `bilibili2` 下。
        m = _load_manifest()
        plat = _plat()
        published_ids, published_titles = set(), set()
        for _c, d in m.items():
            b = d.get(plat) or {}
            if b.get("state") == "published":
                if b.get("remote_id"):
                    published_ids.add(str(b["remote_id"]))
                if b.get("title"):
                    published_titles.add(re.sub(r"\s+", "", b["title"]))
        pool = [d for d in drafts
                if str(d.get("article_id")) not in published_ids
                and re.sub(r"\s+", "", d.get("title") or "") not in published_titles]
        if not pool:
            print("  ✗ 草稿箱里没有未发布的草稿了（全 published）")
            return (False, None, None, None)
        # 🚨 PRD #90：FIFO 绕过 11 闸，上面那道只按 remote_id / title 剔重，
        #    而 manifest 的 title 是**建稿时的镜像** —— 标题改过就认不出，
        #    11-07 小红书 divine-widgets 就是这么重复发的。再按
        #    (case_id, platform) 剔一次，读口与公众号 / 小红书共用。
        import fifo_dedupe as FD
        by_title = {}
        for _c, d in m.items():
            t = re.sub(r"\s+", "", (d.get(plat) or {}).get("title") or "")
            if t:
                by_title.setdefault(t, _c)
        all_cases = load_cases()
        games_cache = {}
        extra = ()
        if plat == "bilibili2":
            # 二号的真账簿在游戏仓，本仓 db 里查不到（PRD #72 ②）
            try:
                import games_state as GS
                extra = [r.get("case") for r in GS.published("bilibili2")]
            except Exception:                       # noqa: BLE001
                extra = ()
        pub_cases = FD.published_case_ids(plat, extra=extra)
        title_index = FD.build_title_index()
        _case_of = lambda d: _draft_case_id(
            d.get("title") or "", by_title, plat, all_cases, games_cache)
        pool, _dup_cases = FD.filter_rows(
            pool, plat, _case_of, title_of=lambda d: d.get("title") or "",
            index=title_index, case_ids=pub_cases, label="B站FIFO")
        if not pool:
            print("  ✗ 草稿箱里 %d 条全是已发表案例的旧稿 ⇒ 先 `--new` 新写"
                  % len(_dup_cases))
            return (False, None, None, None)
        # 内容禁区（MEMORY #32 宗教 / #33 用户否决稿）：优先于 FIFO「发最久」。
        # 必须在挑最久之前剔，否则被否决稿排在队首每次都会撞上 / 误发；
        # 判据与公众号共用 content_ban.is_banned（单一源）。一号/二号公共路径，
        # case_of 用与上面剔重同一份认亲口径，认不出时只靠标题判。
        pool, banned = filter_banned_drafts(
            pool, lambda d: _draft_case_id(d.get("title") or "", by_title,
                                           plat, all_cases, games_cache))
        if banned:
            print("  ⛔ 内容禁区剔除 %d 条（宗教/用户否决稿）：" % len(banned))
            for _aid, _t, _why in banned:
                print("     aid=%s《%s》%s" % (_aid, _t, _why))
        if not pool:
            print("  ✗ 草稿箱里 %d 条全是禁发稿 ⇒ 不发布"
                  % len(banned))
            return (False, None, None, None)
        # 挑哪条：给了 cid 就挑**属于它**的那条，否则挑存入最久的。
        # ⚠ 早期版本不管 --case 取什么都发最久那条，cid 只用来反查 ——
        #   `send-draft --case foo` 实际发的是别人的草稿，还把账记到 foo 头上。
        pool.sort(key=lambda d: d.get("mtime") or 0)
        # 孤儿策略（2026-12-22）：补认亲已在 filter_rows 做；真孤儿每轮最多
        # 自动放行 1 条，其余暂缓待人工裁定。显式 --case 点名不受限额。
        if not cid:
            pool, orphan_deferred, orphan_report = FD.partition_orphans(
                pool, case_of=_case_of,
                title_of=lambda d: d.get("title") or "",
                id_of=lambda d: d.get("article_id"),
                index=title_index, verbose=False)
            if orphan_report["resolved"] or orphan_report["orphans"]:
                print("  [孤儿策略] 补认亲 %d ｜ 真孤儿 %d ｜ 暂缓 %d（每轮最多放行 %d）"
                      % (len(orphan_report["resolved"]),
                         len(orphan_report["orphans"]),
                         len(orphan_deferred), orphan_report["max_orphans"]))
                for _x in orphan_deferred:
                    print("     [孤儿暂缓] %s《%s》— 待人工裁定"
                          % (_x.get("id", ""), str(_x["title"])[:40]))
            if not dry and orphan_report["orphans"]:
                print("  [孤儿清单] 已落盘 %s"
                      % FD.write_orphan_report(dict(orphan_report, platform=plat)))
        oldest, why = _pick_target_draft(pool, cid)
        if not oldest:
            print("  ✗ %s" % why)
            return (False, None, None, None)
        aid = oldest.get("article_id")
        title = oldest.get("title") or ""
        print("  → %s：aid=%s《%s》mtime=%s（候选 %d 条）"
              % (why, aid, title, oldest.get("mtime"), len(pool)))
        if dry:
            # PRD #124：干跑也把形态闸结果打印出来（只按本地产物，不碰 CDP）。
            # 干跑本来就 return，这里只读报告、不拦，避免改变既有 dry 语义。
            import fifo_content_gate as FCG
            FCG.report(FCG.guard(plat, cid, title), plat, title)
            print("  [dry] 开到编辑器看发布按钮能不能点（不补封面、不点发布）")
            ok, why = ui_publish_draft(cdp=cdp, aid=aid, cid=None, title=title,
                                       dry=True)
            print("  → %s" % why)
            return (ok, None, aid, title)
        # 反查 cid：与挑稿剔重**同一口径**（先本账号清单标题、再游戏仓
        # 期次、最后案例名），别再各写一份导致两处认亲不一致。
        target = cid or _draft_case_id(title, by_title, plat, all_cases,
                                       games_cache)
        if not target:
            print("  ✗ 反查不到《%s》对应的 case（清单/案例名都匹配不上），"
                  "请用 --case 指定" % title)
            return (False, None, aid, title)
        # 🚨 PRD #124：FIFO 发布前过内容形态闸，验的是 **draft/view 读回的平台
        #    实际正文**（纯文本 content），不是本地产物 —— 本地干净、平台脏
        #    正是 #119 两朵云踩过的坑。11-10 一号把 10-20 积压的
        #    promptmonitor-io 旧稿发出去，正文开头带「我去核了一遍」内部核验
        #    注记，就是因为 publish_one 的 FIFO 分支整条绕过 run_gates()。
        #    ⛔ 闸只读：命中就停，不补封面、不改正文、不记账、不跳到下一条。
        import fifo_content_gate as FCG
        try:
            remote_body = (bili_api.view_draft(cdp, aid) or {}).get("content") or ""
        except Exception as e:                           # noqa: BLE001
            remote_body = ""
            print("  ⚠ [FIFO 形态闸] draft/view 读正文失败（%s），退回本地产物"
                  % str(e)[:80])
        verdict = FCG.guard(plat, target, title, text=remote_body or None)
        FCG.report(verdict, plat, title)
        if not verdict["ok"]:
            print("  ✗ %s" % FCG.block_reason(verdict, plat, title))
            return (False, None, aid, title)
        # 真发布：编辑器 UI 点「发布」→ 回读已发表列表
        ok, why = ui_publish_draft(cdp=cdp, aid=aid, cid=target, title=title)
        if ok:
            # why 里带的是**回读到的真实 cvid**（发布后 aid 会重分配），
            # 别只打印草稿 aid —— 否则日志看着像「发的是旧稿」。
            print("  ✓ 《%s》已发布（草稿 aid=%s）：%s" % (title, aid, why))
        elif LAST_UI_RESULT.get("status") == "auditing":
            # 异步 settle：短探未命中 ⇒ 记 auditing（不写 published_at / url /
            # 游戏仓 published），进程按「已提交待审」退出，不阻塞批次。
            _mark_manifest_auditing(target, aid, title, diag=why)
            print("  ⏳ 《%s》已提交待审核（记 auditing，published_at 留空）：%s"
                  % (title, why))
            print("     不阻塞：下一轮发布前 audit_pending_recheck --apply 按标题"
                  "在公开列表补回读；⛔ 别原地重发")
        else:
            print("  ✗ 《%s》没发出去：%s" % (title, why))
        return (ok, target, aid, title)
    finally:
        if own:
            try:
                try:
                    close_tab(cdp)
                except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                    pass
                cdp.close()
            except Exception:                      # noqa: BLE001  关 WS 失败不阻断清理
                pass


def _cid_from_games(title):
    """二号：按**游戏仓期次标题**反查产物 id（`ext-<slug>-b2`）；找不到返回 None。

    为什么需要这一路（2026-11-06 晚）：二号进 FIFO 后 `send-draft` **不带
    `--case`**，只能按标题反查。而二号的标题来自游戏仓 `meta.title_alt`
    （写进 `-b2.html` 的 h1），**本仓 manifest 与 `cases.json` 里都没有它**
    —— 游戏期不是 AI case。缺这一路就会在「反查不到 case，请用 --case 指定」
    这一步直接失败，FIFO 等于开不了。

    ⚠ 返回值**必须带 `-b2`**：`ledger_slot()` 靠这个后缀把账记到
    `platform='bilibili2'` 并剥回 `ext-<slug>`。漏了后缀，二号的发布会被记进
    **一号的账**（2026-11-06 当天实撞过一次）。
    """
    nw = re.sub(r"\s+", "", title or "")
    if not nw:
        return None
    try:
        import games_state as GS
        rows = GS.entries("bilibili2")
    except Exception:                                   # noqa: BLE001
        return None
    for r in rows:
        cid = "ext-%s-b2" % r["case"]
        for cand in _b2_title_candidates(r, cid):
            if re.sub(r"\s+", "", cand) == nw:
                return cid
    return None


def _b2_title_candidates(row, cid):
    """二号一条期次**可能用的所有标题写法**，认亲时逐个比。

    🚨 2026-11-06 实测：只比台账 `title` 会全军覆没。台账里存的是 2026-10-31
    建稿时的旧栏目写法「游戏厅：Quake」，而箱里那 8 条已被
    `bili2_draft_refresh.py` 换成 `meta.title_alt`（「Quake：读一份 1999 年
    开源的 3D 引擎源码」）⇒ 8 条一条都反查不到，`send-draft` 卡在
    「请用 --case 指定」。而 ep-001/ep-002 没刷新过、仍是栏目写法 ⇒ 只有它俩
    能命中，正好是「假绿」的样子（单测只喂台账标题时会全过）。

    顺序＝权威度：产物 h1（`-b2.html`，建稿与刷新都写它）→ meta.title_alt
    （母版真源）→ 台账 title（历史遗留，保留只为兼容没刷新过的箱）。
    """
    out = []
    html = load_article_html(cid)
    if html:
        out.append(case_title(cid, html))
    try:
        import games_state as GS
        p = os.path.join(GS.GAMES_ROOT, "content", row["case"], "meta.json")
        with open(p, encoding="utf-8") as f:
            out.append(str(json.load(f).get("title_alt") or ""))
    except Exception:                                   # noqa: BLE001
        pass
    out.append(row.get("title") or "")
    return [t for t in out if t]


def _find_draft_by_title(cdp, title):
    """按标题找**既有**草稿，用于「就地更新而不是新建」（2026-11-06）。

    为什么要有它：`draft` 以前无条件新建，而 send-draft 是按**标题**认亲的
    ⇒ 同标题两条时只发走最久那条，另一条永远留在箱里；二号箱里 8 条 10-31
    旧稿改好标题后，档期每跑一次就多一条重复稿，迟早被 FIFO 当成新稿再投。

    同标题多条时取 `article_id` **最大**的（后建的那份通常是最近一次写入）。
    读不到列表（CDP 抽风）时返回 None，退回「新建」老行为，不拦发布。
    """
    want = _norm_title(title)
    if not want:
        return None
    try:
        drafts = bili_api.list_drafts(cdp)
    except Exception:                              # noqa: BLE001
        return None
    hit = [d for d in (drafts or []) if _norm_title(d.get("title")) == want]
    if not hit:
        return None
    hit.sort(key=lambda d: int(d.get("article_id") or 0))
    return hit[-1]


def cmd_draft(args):
    """把**外部 markdown**（不走 cases.json 的独立稿）存成 B站专栏草稿。

    为什么加它（2026-10-30）：像 open-source-games 这种外部项目，选题稿在它
    自己仓库的 `content/` 下，本仓库 `cases.json` 里没有对应 case ⇒
    `publish --case` 认不到，喂不进去。这里给一条「只吃文件」的最小入口。

    只建草稿，不发布（发布仍走 `send-draft`，额度 1 篇/天）。
    成功时打印 `ARTICLE_ID=<aid>`，供上游脚本解析。

    ⚠ 刻意**不调 `_record_draft()`**：那份台账记的是本仓库 cases.json 的
      case，外部稿记进去只会让 `_load_manifest()` 的幂等判断失真。

    md → HTML 复用 `toutiao_publish` 的 `md_to_blocks` / `blocks_to_html`
    （已经是全库统一的那一套，别另造）；`build_arg` 只做段落级映射，
    行内粗体会丢，这对外部稿是够的。
    """
    md_path = args.file
    if not os.path.isfile(md_path):
        raise SystemExit("✗ Markdown 不存在：%s" % md_path)
    with open(md_path, encoding="utf-8") as f:
        md = f.read()
    import toutiao_publish as tt          # 局部 import：避免两个模块互相拉起
    md, dropped = tt.strip_source_links(md)
    title = (args.title or tt.md_title(md) or "").strip()
    if not title:
        raise SystemExit("✗ 拿不到标题：md 里没有「# 标题」，也没给 --title")
    if len(title) > 40:
        print("  [warn] 标题 %d 字 > B站上限 40，已截断" % len(title))
        title = title[:40]
    body = tt.blocks_to_html(tt.md_to_blocks(md), footer=False)
    plain = re.sub(r"<[^>]+>", "", body)
    print("B站专栏草稿：%s" % os.path.relpath(md_path, ROOT))
    print("  标题 = %s（%d 字）" % (title, len(title)))
    print("  正文 = %d 字" % len(plain))
    if dropped:
        print("  已剥离 %d 处源码外链：B站对站外导流零容忍" % dropped)
    risk = risk_check(title + plain)
    if risk:
        # ⚠ 只警告、不硬拦（2026-10-30）：外部稿的正文来自**数据原文**，
        #   实测命中过「小到可完整塞进一个二维码里」（某款游戏的简介），
        #   那根本不是本项目的导流文案。硬拦会让外部稿永远建不了草稿，
        #   而文案又不许编造 ⇒ 降级成提示，交人工终审判断。
        print("  [warn] 命中风险词：%s（外部稿多来自数据原文，发布前人工确认）"
              % risk)
    if len(plain) < 200:
        print("  ✗ 正文仅 %d 字（B站专栏建议 ≥300），跳过" % len(plain))
        return 1
    if args.dry:
        print("  [dry] 不开浏览器、不建草稿")
        print("  正文前 120 字：%s" % tt.strip_md(plain)[:120].replace("\n", " "))
        return 0
    cdp = wp.CDP(PUB_PORT)
    try:
        _api_tab(cdp)
        # --cover（2026-10-30）：建草稿时就传封面图上 B站图床，URL 塞进
        # image_urls —— `_cover_of()` 认 image_urls/origin_image_urls，
        # 发布时就不会再走 `save_via_api(refresh_cover=True)` 补封面那条路
        #（那条路有 risk_check 硬拦，外部稿数据原文可能误中，见 cmd_draft
        #  上面的 warn 注释）。
        image_urls = None
        # 同标题既有草稿 → **就地更新**，不新建（2026-11-06）
        # send-draft 是按标题认亲的，同标题两条时它只发走最久那条，另一条
        # 永远留在箱里；而档期每跑一次就新建一条 ⇒ 重复稿一天多一条，迟早
        # 被 FIFO 当成新稿再投一次。`--new` 是想强制另起一条时的逃生口。
        reuse = None if getattr(args, "new", False) else _find_draft_by_title(
            cdp, title)
        if reuse:
            aid = reuse.get("article_id")
            old = bili_api.view_draft(cdp, aid) or {}
            # 旧稿建稿时传过图床就沿用，别重复占图床
            image_urls = old.get("origin_image_urls") or old.get("image_urls")
            print("  → 复用同标题草稿 aid=%s（就地更新正文，不新建重复稿）" % aid)
        cov = getattr(args, "cover", None)
        if cov and not image_urls:
            if not os.path.isfile(cov):
                print("  [warn] 封面文件不存在，草稿将无封面：%s" % cov)
            else:
                curl = bili_api.upload_cover(cdp, cov)
                if curl:
                    image_urls = [curl]
                    print("  ✓ 封面已传图床：%s" % curl[:72])
                else:
                    print("  [warn] 封面上传失败，草稿将无封面（发布时会再补）")
        arg = bili_api.build_arg(title, body,
                                 article_id=(reuse or {}).get("article_id"),
                                 image_urls=image_urls)
        out = bili_api.save_draft(cdp, arg)
        if not isinstance(out, dict) or out.get("code") != 0:
            print("  ✗ draft/add 失败：%s"
                  % json.dumps(out, ensure_ascii=False)[:200])
            return 1
        aid = (out.get("data") or {}).get("article_id")
        if not aid:
            print("  ✗ draft/add 没回 article_id：%s"
                  % json.dumps(out, ensure_ascii=False)[:200])
            return 1
        # 回读校验：「点了保存」≠「存上了」（2026-09-30 UI 路线栽过这个坑）
        time.sleep(1.5)
        after = bili_api.view_draft(cdp, aid)
        got = (after.get("content") or "")
        if not got.strip():
            print("  ✗ 回读校验失败：草稿正文是空的（aid=%s）" % aid)
            return 1
        if reuse and _norm_title(after.get("title")) != _norm_title(title):
            print("  [warn] 回读标题不一致：《%s》（以重跑对账）"
                  % (after.get("title") or ""))
        paras = len(arg["opus"]["content"]["paragraphs"])
        print("  ✓ %s aid=%s《%s》正文 %d 字 / %d 段"
              % ("已更新草稿" if reuse else "已存草稿",
                 aid, title, len(got), paras))
        # 封面回读（2026-11-06）：草稿还在、`image_urls` 还读得到 —— 这是
        # **唯一**能把「平台侧封面到底设上了没有」落进台账的时刻。发表后
        # 草稿变成文章，草稿接口就查不到这一篇了（`cover_verify._probe_bilibili`
        # 只能现场扫草稿箱，箱里没有 ⇒ 永远 unknown）。
        # 调用方（`open-source-games/publish/bridge.py`）拿这两行写
        # `data/cover_readback.json`：有 URL 记 ok、读到了但空记 empty、
        # 两行都没有（回读失败/旧脚本）记 unknown。
        _cu = _cover_of(after)
        print("COVER_URL=%s" % _cu if _cu else "COVER_EMPTY=%s" % aid)
        print("ARTICLE_ID=%s" % aid)
        return 0
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.close()
        except Exception:                      # noqa: BLE001  关 WS 失败不阻断清理
            pass


def _cover_present(cdp, tid):
    """当前草稿是否已有自定义封面（DOM 层面）。

    两种形态（2026-09-29 实测）：
      · 没有 → .select-cover .upload-button「添加封面」
      · 已有 → .selected-cover（picture > img[src*=article.biliimg.com]）
                + 「删除」「重新上传」两个按钮
    """
    r = cdp.eval(_iframe_js(
        "return !!d.querySelector('.selected-cover, .selected-cover img');"),
        refresh_context=True)
    return r is True or r == "true"


def _cover_img_url(cdp, tid):
    """从 DOM 里读当前封面图的 CDN 地址（有封面才读得到）。"""
    return cdp.eval(_iframe_js(
        "var m=d.querySelector('.selected-cover img, .selected-cover source');"
        "return m ? (m.getAttribute('src') || m.getAttribute('srcset') || '')"
        " : '';"),
        refresh_context=True)


def _open_cover_switch(cdp, tid):
    """确保「自定义封面」开关是开的。返回 'toggled' / 'already' / 'FAIL:...'。"""
    body = """
      var items=[].slice.call(d.querySelectorAll('.publish-settings .form-item'));
      var it=items.find(function(x){
        return (x.querySelector('.form-item-label')||{}).textContent==='自定义封面';});
      if(!it) return 'FAIL:找不到自定义封面项';
      var sw=it.querySelector('input.vui_switch-input');
      if(!sw) return 'FAIL:封面开关元素缺失';
      if(sw.checked) return 'already';
      sw.click();
      return 'toggled';
    """
    end = time.time() + 10
    r = None
    while time.time() < end:
        r = cdp.eval(_iframe_js(body), refresh_context=True)
        if r in ("toggled", "already"):
            if r == "toggled":
                time.sleep(2.5)      # 等 .select-cover 渲染
            return r
        time.sleep(1.2)
    return r if isinstance(r, str) and r else "FAIL:%r" % (r,)


def _drop_existing_cover(cdp, tid):
    """删掉已选的旧封面，为「重新上传」腾地方。返回 True/False。

    已有封面时 `.selected-action` 里有两个按钮：删除、重新上传。
    先删再传最稳 —— 不删的话裁剪框预填的是旧图，容易叠图。
    删不掉不算硬失败：_upload_cover_file 会退到「重新上传」路径。
    """
    end = time.time() + 12
    while time.time() < end:
        r = cdp.eval(_iframe_js(
            "var bs=[].slice.call("
            "  d.querySelectorAll('.selected-action button, .selected-action a'))"
            "  .filter(function(x){return (x.innerText||'').trim()==='删除';});"
            "if(!bs[0]) return 'no-btn'; bs[0].click(); return 'clicked';"),
            refresh_context=True)
        if r == "clicked":
            # 可能有二次确认
            time.sleep(1.5)
            cdp.eval(_iframe_js(
                "var b=[].slice.call("
                "  d.querySelectorAll('.vui-dialog button, .vui-modal button'))"
                "  .find(function(x){return (x.innerText||'').trim()==='确定';});"
                "if(b) b.click(); return 'ok';"),
                refresh_context=True)
            e2 = time.time() + 12
            while time.time() < e2:
                if not _cover_present(cdp, tid):
                    return True
                time.sleep(1.0)
            return False
        if r == "no-btn":
            # 已经不在「有封面」状态（可能自己就没了）
            return True
        time.sleep(1.0)
    return False


def _upload_cover_file(cdp, tid, img_path):
    """点「添加封面」造出 hidden input，用 DataTransfer 赋值触发上传。

    返回 'uploaded'（已进入裁剪弹窗）/ 'FAIL:...'。
    """
    # 点上传按钮把 hidden input 造出来。
    # 两种形态都要认：没有封面时是「添加封面」(.upload-button)，
    # 已有封面时是「重新上传」（.selected-action 里的第二个 .selected-btn）。
    clicked = cdp.eval(_iframe_js(
        "var b=d.querySelector('.select-cover .upload-button');"
        "if(!b){"
        "  var bs=[].slice.call(d.querySelectorAll('.selected-action button'))"
        "           .filter(function(x){return (x.innerText||'').trim()==='重新上传';});"
        "  b=bs[0];"
        "}"
        "if(!b) return 'no-btn'; b.click(); return 'clicked';"),
        refresh_context=True)
    if clicked != "clicked":
        return "FAIL:上传按钮点不到(%s)" % clicked

    end = time.time() + 10
    while time.time() < end:
        n = cdp.eval(_iframe_js(
            "return d.querySelectorAll('input[type=file]').length;"),
            refresh_context=True)
        if n:
            break
        time.sleep(1.0)
    else:
        return "FAIL:文件输入框没出现"

    url = _data_url(img_path)
    # 注意：body 里是 `return (function(...){...})(a, b)` —— 返回值是**外层
    # IIFE 的 return**，不是逗号表达式（写成 `var t=(function(){})(a)` 会
    # 让整个表达式退化成 undefined，看起来像「赋值失败(None)」）。
    r = cdp.eval(
        _iframe_js("return %s(%s,%s);" % (
            _JS_SET_FILES, json.dumps(url),
            json.dumps(os.path.basename(img_path)))),
        refresh_context=True)
    if not (isinstance(r, str) and r.startswith("ok:")):
        return "FAIL:赋值失败(%s)" % str(r)[:80]

    # 等裁剪弹窗（.vui_image-crop / 「选择封面的截取位置」）
    end = time.time() + 40
    while time.time() < end:
        has = cdp.eval(_iframe_js(
            "return !!d.querySelector('.vui_image-crop, .image-dialog');"),
            refresh_context=True)
        if has is True or has == "true":
            return "uploaded"
        time.sleep(1.5)
    return "FAIL:裁剪弹窗没出现"


def _crop_confirm(cdp, tid, timeout=25):
    """点裁剪弹窗的「确定」，等 .selected-cover 出现。

    「确定」不是终点 —— 点完还要等 Vue 把裁剪结果提交成封面
    （.select-cover 消失、.selected-cover 出现才算成）。
    """
    end = time.time() + timeout
    while time.time() < end:
        r = cdp.eval(_iframe_js(
            "var b=[].slice.call(d.querySelectorAll('button,[role=button]'))"
            ".find(function(x){return (x.innerText||'').trim()==='确定';});"
            "if(!b) return 'none'; b.click(); return 'clicked';"),
            refresh_context=True)
        if r == "clicked":
            # 等 .selected-cover 落地
            e2 = time.time() + 20
            while time.time() < e2:
                if _cover_present(cdp, tid):
                    return True
                time.sleep(1.0)
            return False
        time.sleep(1.2)
    return False


def _save_draft(cdp, tid, timeout=20):
    """点「保存为草稿」。返回 True/False。"""
    end = time.time() + timeout
    while time.time() < end:
        r = cdp.eval(_iframe_js(
            "var b=[].slice.call(d.querySelectorAll('button,[role=button],a'))"
            ".find(function(x){return (x.innerText||'').trim()==='保存为草稿';});"
            "if(!b) return 'none'; b.click(); return 'clicked';"),
            refresh_context=True)
        if r == "clicked":
            time.sleep(5)
            return True
        time.sleep(1.2)
    return False


def _cover_of(draft):
    """从草稿接口记录里取封面 URL（2026-09-29 实测定论）。

    ⚠ **不是 `banner_url`** —— 草稿接口的 `banner_url` 恒为 `""`，
    哪怕封面已经设好也一样。真正的封面落在：
      · `origin_image_urls` — 原始尺寸（正式封面用这个）
      · `image_urls`        — 缩略尺寸
    两者同源，`origin_image_urls` 优先。`banner_url` 另有用途（动态分发封面），
    拿它当「有没有封面」的判据会永远误判成没有。
    """
    for key in ("origin_image_urls", "image_urls"):
        v = draft.get(key)
        if isinstance(v, list) and v:
            return v[0]
        if isinstance(v, str) and v:
            return v
    return ""


def _banner_of(cdp, tid, aid):
    """回读某条草稿的封面 URL（空 = 没封面）。名字沿用旧叫法，实际取 image_urls。"""
    r = _fetch_drafts(cdp, tid)
    if not isinstance(r, dict) or r.get("err") is not None:
        return None
    for d in r.get("drafts") or []:
        if d.get("article_id") == aid:
            return _cover_of(d) or ""
    return None


def cover_one(cid, dry=False, cdp=None, tab_id=None, keep_tab=False,
              force=False):
    """给单条草稿补封面。返回 True/False。

    force=True 时**即使远端已有封面也重新上传**（配色改了要换图时用）。
    旧实现里 force 只影响「批量时跳不跳过」，cover_one 本身永远走
    「封面已存在 → 跳过上传」，所以 `cover --case X --force` 是假的。
    """
    html = load_article_html(cid)
    if not html:
        print("  ✗ 找不到 out/articles/%s.html" % cid)
        return False
    cp = cover_path(cid)
    if not cp:
        print("  ✗ 没有封面源图 out/toutiao/%s/cover.png" % cid)
        return False
    title = make_title(cid, html)

    own = cdp is None
    if own:
        _close_stale_bili_tabs(wp.CDP(PUB_PORT))
    cdp = cdp or wp.CDP(PUB_PORT)

    tid = None
    try:
        # 1) 列表页拿 article_id
        tid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
        cdp.connect_target(tid)
        time.sleep(5)
        aid, drafts = _pick_draft(cdp, tid, title)
        if not aid:
            print("  ✗ 草稿箱里没找到《%s》（现有 %d 条）" % (title, len(drafts)))
            return False
        if not keep_tab and not own:
            cdp.close_target(tid)
        if dry:
            print("  [dry] aid=%d 封面源=%s（未上传）" % (aid, os.path.basename(cp)))
            return True

        # 2) 编辑器页开封面开关 → 上传 → 裁剪确定 → 存草稿
        tid2 = cdp.new_target(BILI_EDIT_URL % aid)["id"]
        cdp.connect_target(tid2)
        ready = False
        # B站编辑器偶发加载慢（实测 35 条里约 1 条 iframe 30s 没起来）。
        # 重试一次：换新 tab 重新导航，而不是干等。
        for attempt in (1, 2):
            time.sleep(7 if attempt == 1 else 4)
            if _wait_iframe_ready(cdp, "read-editor", SEL["body"], 30):
                ready = True
                break
            print("    iframe 未就绪（第 %d 次），重试" % attempt)
            try:
                cdp.close_target(tid2)
            except Exception:
                pass
            time.sleep(2)
            tid2 = cdp.new_target(BILI_EDIT_URL % aid)["id"]
            cdp.connect_target(tid2)
        if not ready:
            cdp.close_target(tid2)
            print("  ✗ 编辑器 iframe 两次都没就绪")
            return False
        sw = _open_cover_switch(cdp, tid2)
        if sw.startswith("FAIL"):
            print("  ✗ %s" % sw)
            return False
        if _cover_present(cdp, tid2) and not force:
            # 已经传过一次（上次崩在存草稿前）：直接存草稿即可
            print("    封面已存在，跳过上传")
        else:
            if force and _cover_present(cdp, tid2):
                # 已有封面时上传按钮是「重新上传」，_upload_cover_file 已认。
                # 但 B站裁剪框预填的是**旧图**，不点「删除」的话新图可能
                # 叠在旧图上；这里先尝试删掉旧封面，删不掉也不阻断
                # （_upload_cover_file 会走「重新上传」兜底路径）。
                print("    强制重设：先删旧封面")
                _drop_existing_cover(cdp, tid2)
            up = _upload_cover_file(cdp, tid2, cp)
            if up.startswith("FAIL"):
                print("  ✗ %s" % up)
                return False
            if not _crop_confirm(cdp, tid2):
                print("  ✗ 裁剪弹窗没点上「确定」/封面没落地")
                return False
        dom_url = _cover_img_url(cdp, tid2) or ""
        if not _save_draft(cdp, tid2):
            print("  ✗ 「保存为草稿」点不到")
            return False

        # 3) 双重复验：DOM 有图 + 官方接口封面字段非空
        #    光看 DOM 不算 —— 必须确认已随草稿存到服务端。
        #    ⚠ 判据用 image_urls/origin_image_urls，**不是 banner_url**
        #    （后者在草稿接口里恒空，见 _cover_of 的说明）。
        back = _banner_of(cdp, tid2, aid)
        cdp.close_target(tid2)
        if back:
            print("  ✓ 《%s》aid=%d 封面已设 %s" % (title, aid, back[:70]))
            return True
        if dom_url:
            print("  ⚠ aid=%d 页面有封面图（%s）但接口仍无封面，存草稿可能没提交"
                  % (aid, dom_url[:50]))
            return False
        print("  ✗ aid=%d 上传后既无 DOM 封面也无接口封面" % aid)
        return False
    finally:
        if tid and not keep_tab and own:
            cdp.close_target(tid)


def cover_via_api(only=None, force=False):
    """cover --api：不开编辑器，upcover 上传 + draft/add 换封面。

    与 UI 路线（cover_one）等价，但全程不走编辑器 iframe：
      1. 按标题在草稿箱找 article_id（复用 save_via_api 的 replace 匹配）
      2. upload_cover 传 out/toutiao/<id>/cover.png 拿 CDN URL
      3. draft/add 带 image_urls 更新（正文从 out/articles 原样重建）
    only=None 扫全部 list_ids()；远端已有封面的跳过（force 才重传）。
    """
    ids = ([x.strip() for x in (only or "").split(",") if x.strip()]
           or list_ids())
    print("cover(api) %d 篇 → B站草稿%s"
          % (len(ids), "（全部重设）" if force else "（只补没封面的）"))
    cdp = wp.CDP(PUB_PORT)
    _close_stale_bili_tabs(cdp)
    skip = set()
    if not force:
        try:
            tid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
            cdp.connect_target(tid)
            time.sleep(5)
            r = _fetch_drafts(cdp, tid)
            if isinstance(r, dict) and r.get("err") is None:
                for d in r.get("drafts") or []:
                    if _cover_of(d):
                        skip.add(re.sub(r"\s+", "",
                                        (d.get("title") or "").lower()))
            print("  远端已有封面 %d 条（将跳过）" % len(skip))
            cdp.close_target(tid)
        except Exception as e:                          # noqa: BLE001
            print("  ⚠ 读远端封面状态失败（%s），改为全量重设" % e)
    ok = 0
    failed = []
    for cid in ids:
        html = load_article_html(cid)
        t = make_title(cid, html) if html else ""
        if not force and re.sub(r"\s+", "", t.lower()) in skip:
            continue
        print("\n→ %s" % cid)
        if save_via_api(cid, replace=True, cdp=cdp,
                        refresh_cover=True, force=force):
            ok += 1
        else:
            failed.append(cid)
    print("\ncover(api) 完成：成功 %d / 失败 %d%s"
          % (ok, len(failed),
             ("（%s）" % "、".join(failed)) if failed else ""))
    return not failed


def cover_all(only_missing=True, cdp=None, force=False):
    """批量补封面。only_missing=True 时先回读远端，已设过的跳过。

    force=True 时**传下去给 cover_one**：连已有封面的也真重传（配色改了
    要换图）。否则 --force 只影响「跳不跳过」，不换图（那是旧行为，假的）。
    """
    ids = list_ids()
    print("cover 全部 %d 篇 → B站草稿%s" % (len(ids), "（只补没封面的）"
                                              if only_missing else "（全部重设）"))
    own = cdp is None
    if own:
        _close_stale_bili_tabs(wp.CDP(PUB_PORT))
    cdp = cdp or wp.CDP(PUB_PORT)

    skip = set()
    tid = None
    if only_missing:
        try:
            tid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
            cdp.connect_target(tid)
            time.sleep(5)
            r = _fetch_drafts(cdp, tid)
            if isinstance(r, dict) and r.get("err") is None:
                for d in r.get("drafts") or []:
                    if _cover_of(d):
                        skip.add(re.sub(r"\s+", "",
                                        (d.get("title") or "").lower()))
            print("  远端已有封面 %d 条（将跳过）" % len(skip))
            cdp.close_target(tid)
            tid = None
        except Exception as e:
            print("  ⚠ 读远端封面状态失败（%s），改为全量重设" % e)

    ok = 0
    failed = []
    todo = []
    for cid in ids:
        html = load_article_html(cid)
        t = make_title(cid, html) if html else ""
        if only_missing and re.sub(r"\s+", "", t.lower()) in skip:
            continue
        if not cover_path(cid):
            print("  – %s 跳过（无封面源图）" % cid)
            continue
        todo.append(cid)

    def _close_leftovers():
        """关掉本条开过的 tab —— 堆积 20 个 B站 page 会把 WS 拖到超时。"""
        try:
            cur = cdp.tid
        except Exception:
            cur = None
        for t in cdp.list_targets():
            if (t.get("type") == "page"
                    and "member.bilibili.com" in (t.get("url") or "")
                    and t.get("id") != cur):
                try:
                    cdp.close_target(t["id"])
                except Exception:
                    pass

    for i, cid in enumerate(todo, 1):
        print("[%d/%d] %s" % (i, len(todo), cid))
        good = False
        try:
            good = cover_one(cid, cdp=cdp, keep_tab=True, force=force)
        except Exception as e:
            print("  ✗ 异常: %s" % str(e)[:150])
        if good:
            ok += 1
        else:
            failed.append(cid)
        _close_leftovers()
        time.sleep(2)

    # 失败重试一轮：B站编辑器/网络偶发抽风（实测 35 条里约 1 条 iframe 超时）
    if failed:
        print("  ↻ 重试 %d 条失败项：%s" % (len(failed), "、".join(failed[:8])))
        retry = []
        for cid in failed:
            print("[重试] %s" % cid)
            good = False
            try:
                good = cover_one(cid, cdp=cdp, keep_tab=True, force=force)
            except Exception as e:
                print("  ✗ 异常: %s" % str(e)[:150])
            if good:
                ok += 1
            else:
                retry.append(cid)
            _close_leftovers()
            time.sleep(3)
        failed = retry

    print("完成 %d/%d" % (ok, len(todo)))
    if failed:
        print("仍失败 %d 条：%s" % (len(failed), "、".join(failed)))
    return ok, len(todo)


def _norm_title(s):
    return re.sub(r"\s+", "", (s or "").lower())


def _title_like(a, b, min_prefix=20):
    """两个标题是否指同一篇 —— 容忍列表接口把标题**截断**。

    2026-12-04 实测：`list_published_articles` 回的 `title` 只有前 30 字
    （`Cooldock 是一款让 Mac 程序坞支持深度个性化的桌`），而稿件真实标题
    是 35 字。原判据 `_norm_title(a) == _norm_title(b)` 精确比较 ⇒ **永远认
    不出**。今早 cooldock「8 页全查无命中」有两个原因叠加：列表延迟 + 这个
    截断。只有两边都来自同一接口（草稿箱 vs 列表）时长度才碰巧一致。

    `min_prefix` 是防误判下限：短的那侧至少 20 字才认前缀，避免「AI」这类
    极短标题把一堆文章都认下来。
    """
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
    return len(short) >= min_prefix and longer.startswith(short)


def find_duplicate_drafts(cdp, tid):
    """回读草稿箱，按标题分组，返回 {归一标题: [(article_id, 标题, raw), ...]}。

    只含重复的组。重复是怎么来的（2026-09-30 实测）：`publish --case X`
    单条重试、或 publish_all 中途被 SIGTERM 杀掉，都会在草稿箱里**再建
    一份** —— B站发布是「新建草稿」不是「更新」，所以重试必留重复。
    """
    r = _fetch_drafts(cdp, tid)
    if not isinstance(r, dict) or r.get("err") is not None:
        raise RuntimeError("草稿接口异常: %s"
                           % json.dumps(r, ensure_ascii=False)[:200])
    groups = {}
    for d in r.get("drafts") or []:
        groups.setdefault(_norm_title(d.get("title")), []).append(
            (d.get("article_id"), d.get("title") or "", d))
    return {k: v for k, v in groups.items() if len(v) > 1}


def _draft_remove(cdp, tid, article_id):
    """调官方接口删一条草稿，返回 {code, msg}。

    ⚠ CSRF：写操作必须带 `bili_jct`，否则 -111「CSRF 校验失败」
    （2026-09-30 实测）。它就在 cookie 里，但**不能**靠 fetch 的
    credentials 自动带 —— B站要求 csrf 字段出现在 body 里。
    """
    js = """(async () => {
      const m = document.cookie.match(/(?:^|;\\s*)bili_jct=([^;]+)/);
      const csrf = m ? m[1] : '';
      const r = await fetch(%s, {
        method: 'POST',
        credentials: 'include',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: 'article_id=' + %s + '&csrf=' + csrf
      });
      const j = await r.json();
      return JSON.stringify({code: j.code, msg: j.message});
    })()""" % (json.dumps(BILI_DRAFT_REMOVE_API), json.dumps(str(article_id)))
    out = cdp.eval(js, refresh_context=True)
    if isinstance(out, str):
        try:
            out = json.loads(out)
        except Exception:                                # noqa: BLE001
            pass
    return out


def dedup(keep=1, dry=False, max_del=20):
    """把草稿箱里同标题的重复草稿删到剩 keep 条。

    保留策略：**优先留有封面的**（`image_urls`/`origin_image_urls` 非空），
    同为有封面或同为无封面时留 `article_id` 大的（后建的那份通常是重试时
    带最新正文存的）。⚠ 绝不要看 `banner_url` —— 草稿接口里它恒为 `""`，
    拿它判会永远误报成「都没封面」。

    2026-09-30 起**默认真删**（用户授权：删重复不用问）。`dry=True` 仍可
    用来先看清单。
    """
    _close_stale_bili_tabs(wp.CDP(PUB_PORT))
    cdp = wp.CDP(PUB_PORT)
    tid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
    cdp.connect_target(tid)
    time.sleep(6)
    try:
        dups = find_duplicate_drafts(cdp, tid)
        if not dups:
            print("✓ 草稿箱无同标题重复")
            return 0
        extra = sum(len(v) - keep for v in dups.values())
        print("发现 %d 组重复、共 %d 条多余草稿：" % (len(dups), extra))
        plan = []
        for _norm, items in sorted(dups.items()):
            # 保留策略：**有封面的优先留**，其次留 aid 大的（后建的，通常是
            # 重试成功那次，正文/封面更全）。2026-09-30 实测踩过反面：按
            # aid 最小留，结果留下 16:44 那条空白草稿，删掉了 18:01 那条
            # 带封面的 —— 封面白设了。
            items = sorted(
                items,
                key=lambda x: (0 if _cover_of(x[2]) else 1, -x[0]))
            keep_ids = [x[0] for x in items[:keep]]
            drop_ids = [x[0] for x in items[keep:]]
            print("  《%s》×%d → 保留 %s，删除 %s"
                  % (items[0][1][:40], len(items), keep_ids, drop_ids))
            for aid in keep_ids:
                d = next(x[2] for x in items if x[0] == aid)
                print("      保留 aid=%d %s"
                      % (aid, "有封面" if _cover_of(d) else "无封面"))
            plan += drop_ids
        if dry:
            print("\n[dry] 将删除 %d 条：%s" % (len(plan), plan[:20]))
            print("      确认无误后去掉 --dry 执行真删")
            return 0
        done, failed = [], []
        for aid in plan[:max_del]:
            out = _draft_remove(cdp, tid, aid)
            ok = isinstance(out, dict) and out.get("code") == 0
            print("  %s aid=%s %s" % ("✓" if ok else "✗", aid,
                                      json.dumps(out, ensure_ascii=False)[:120]))
            (done if ok else failed).append(aid)
            time.sleep(1.2)
        print("\n删除完成 %d / 失败 %d" % (len(done), len(failed)))
        if failed:
            print("失败 aid: %s" % failed)
        return 0 if not failed else 2
    finally:
        cdp.close_target(tid)


def cover_status():
    """回读远端 37 条封面状态，标出哪些没封面。"""
    _close_stale_bili_tabs(wp.CDP(PUB_PORT))
    cdp = wp.CDP(PUB_PORT)
    tid = cdp.new_target(BILI_DRAFT_LIST_PAGE)["id"]
    cdp.connect_target(tid)
    time.sleep(5)
    try:
        r = _fetch_drafts(cdp, tid)
        if not isinstance(r, dict) or r.get("err") is not None:
            print("✗ 草稿接口异常: %s" % json.dumps(r, ensure_ascii=False)[:200])
            return
        drafts = r.get("drafts") or []
        rows = [(d, _cover_of(d)) for d in drafts]
        have = [(d, u) for d, u in rows if u]
        missing = [(d, u) for d, u in rows if not u]
        print("远端 %d 条：✓有封面 %d / ✗无封面 %d"
              % (len(drafts), len(have), len(missing)))
        for d, u in have:
            print("  ✓ aid=%d %s" % (d.get("article_id"),
                                     (d.get("title") or "")[:44]))
        for d, u in missing:
            print("  ✗ aid=%d %s" % (d.get("article_id"),
                                     (d.get("title") or "")[:44]))
    finally:
        cdp.close_target(tid)


# --------------------------------------------------------------------------
def exit_code_after_publish(ok, dry=False):
    """CLI 退出码：0=已发布且回读命中 / 8=已提交待审核（不阻塞）/ 1=失败。

    干跑不产生任何提交 ⇒ 永远 0（答案在打印里）；`--timeout` 之类的真失败
    仍是 1。退出码 8 与不阻塞配套：publish_one 认得它，不会把「已提交待审」
    打印成「失败先别重跑」再去误重发。
    """
    if ok or dry:
        return 0
    if LAST_UI_RESULT.get("status") == "auditing":
        return EXIT_AUDITING
    return 1


def main():
    ap = argparse.ArgumentParser(description="B站专栏发布")
    sub = ap.add_subparsers(dest="cmd")
    b = sub.add_parser("build")
    b.add_argument("--all", action="store_true")
    b.add_argument("--case", default=None)
    sub.add_parser("probe")
    p = sub.add_parser("publish")
    p.add_argument("--all", action="store_true")
    p.add_argument("--case", default=None)
    p.add_argument("--dry", action="store_true")
    p.add_argument("--replace", action="store_true",
                   help="按 article_id 打开已有草稿覆盖重存（改文案后用）")
    p.add_argument("--retries", type=int, default=1,
                   help="单条失败重试次数（默认 1；批量时 CDP 超时很常见）")
    p.add_argument("--keep-tabs", action="store_true",
                   help="跑完保留浏览器 tab（人工核对用，默认清掉）")
    p.add_argument("--ui", action="store_true",
                   help="**改走 UI 路线**（开编辑器点按钮，慢但保留行内样式："
                        "粗体/颜色/居中。默认走 draft/add 接口，秒级）")
    p.add_argument("--only", default=None,
                   help="只跑这些 case id（逗号分隔），断点续传用")
    c = sub.add_parser("cover")
    c.add_argument("--all", action="store_true")
    c.add_argument("--case", default=None)
    c.add_argument("--dry", action="store_true")
    c.add_argument("--force", action="store_true",
                   help="连远端已有封面的也重设（默认只补没封面的）")
    c.add_argument("--api", action="store_true",
                   help="走 upcover 图床 API 上传封面，不开编辑器"
                        "（2026-10-16；失败可回退 UI 路线）")
    sub.add_parser("cover-status")
    d = sub.add_parser("dedup", help="草稿箱同标题去重（默认直接删，只留清单）")
    d.add_argument("--delete", action="store_true",
                   help="兼容旧调用（现在默认就删，这个开关是冗余的）")
    d.add_argument("--dry", action="store_true",
                   help="只列清单不删。删草稿不可逆，确认清单时用")
    d.add_argument("--keep", type=int, default=1,
                   help="同标题保留几条（默认 1，即删到只剩一条）")
    d.add_argument("--max-del", type=int, default=20)
    st = sub.add_parser(
        "settle",
        help="事后复核一次发布到底成没成（SIGTERM / 「待定」后用，绝不重发）："
             "认 aid 或「重分配后的新 id + 标题」，命中即补账")
    st.add_argument("--aid", required=True, help="当时那条草稿的 article_id")
    st.add_argument("--title", default="", help="当时的标题（认重分配必需）")
    st.add_argument("--case", default=None, help="case id（不给则按标题反查）")
    st.add_argument("--port", type=int, default=None,
                    help="CDP 端口（二号固定 9224；不给则用 CDP_BILI_PORT，"
                         "缺省 9223=一号 —— 给错会把账记到另一个账号）")
    st.add_argument("--timeout", type=int, default=900,
                    help="等已发表列表刷新的上限秒数（默认 900）")
    st.add_argument("--dry", action="store_true", help="只复核不记账")
    s = sub.add_parser("send-draft",
                       help="从草稿箱挑存入最久的一条公开发布（默认最久；"
                            "--case 指定）。本账号额度 1 篇/天（lv0~lv3 档，"
                            "公告面的 5 篇是 lv4+ 上限）、发布后不可编辑")
    s.add_argument("--case", default=None,
                   help="指定 case id（覆盖自动选最久）")
    s.add_argument("--dry", action="store_true",
                   help="只开到编辑器看发布按钮能不能点（补不补封面、点不点发布"
                        "都不做）")
    dr = sub.add_parser(
        "draft",
        help="把**外部 markdown**（不走 cases.json）存成专栏草稿；成功打印 "
             "ARTICLE_ID=<aid>。给外部项目（如 open-source-games）用，"
             "2026-10-30 新增")
    dr.add_argument("--file", required=True, help="Markdown 路径")
    dr.add_argument("--title", default=None,
                    help="覆盖标题（缺省取 md 首个「# 」；超 40 字截断）")
    dr.add_argument("--cover", default=None,
                    help="封面图路径（PNG/JPG）；传了就建草稿时上传图床并"
                         "写进 image_urls，发布时不用再补封面。2026-10-30 新增")
    dr.add_argument("--dry", action="store_true",
                    help="只打印将要创建什么，不开浏览器")
    dr.add_argument("--new", action="store_true",
                    help="强制新建一条草稿（默认同标题既有草稿就地更新，"
                         "避免草稿箱里堆重复稿。2026-11-06 新增）")
    pa = sub.add_parser(
        "publish-ai",
        help="二号 AI 通道：用 out/bili/<case>/ 二版产物在**当前账号**建草稿并发表"
             "（2026-11-15 新增；两步都复用既有 publish_one/send_draft）")
    pa.add_argument("--case", required=True, help="AI case id")
    pa.add_argument("--dry", action="store_true", help="只探建草稿入口，不写不发布")
    pa.add_argument("--new", action="store_true",
                    help="强制新建一条草稿（默认同标题既有草稿就地更新，"
                         "避免档期重跑/超时重试堆重复稿、白烧额度）")
    args = ap.parse_args()

    # `settle` 是事后复核：最容易踩的坑是「端口给错 ⇒ 查的是另一个账号的列表」。
    # 2026-12-04 实测：不带端口跑 settle，PUB_PORT 落回 9223（一号），拿一号召回
    # 54 条去认二号的文章，必然认不出，还会把账记到 `bilibili`（一号）名下。
    # 所以允许显式 --port，并在记账平台键上留痕。
    if getattr(args, "port", None):
        global PUB_PORT
        PUB_PORT = int(args.port)
        os.environ["CDP_BILI_PORT"] = str(PUB_PORT)
        if PUB_PORT == 9224:
            os.environ.setdefault("CDP_PLAT_PROFILE",
                                  os.path.expandvars(
                                      r"%USERPROFILE%\chrome-bili2-profile"))
        print("[settle] 账号：%s（端口 %d）" % (_plat(), PUB_PORT))

    # 127.0.0.1 必须绕开系统代理，否则 websocket 连 Chrome 调试端口会被掐
    # （WinError 10053）。本脚本直接 import wechat_publish 复用 wp.CDP，从不走
    # wp.main()，所以这里要自己清一遍——否则后台跑批次时本地 CDP 连接全挂。
    for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
               "all_proxy", "ALL_PROXY", "ftp_proxy", "FTP_PROXY"):
        os.environ.pop(_k, None)
    _np = os.environ.get("no_proxy", "")
    if "127.0.0.1" not in _np:
        os.environ["no_proxy"] = ("127.0.0.1,localhost"
                                   + ("," + _np if _np else ""))

    # ⚠ 走 CDP 的子命令共用这一个自动启动入口（清代理 → 删 LOCK →
    # 带 --no-sandbox 起 Chrome for Testing → 轮询端口）。
    # 不做这步的话，Chrome 没起时只会报「连不上 9222」让人自己去开浏览器。
    # `build` 是纯离线（只拼 HTML），不需要浏览器。
    # ⚠ `draft --dry` 同理（2026-10-30）：只打印将要建什么，起 Chrome 既慢
    #    又和「dry 不开浏览器」的承诺不符。
    if args.cmd != "build" and not (args.cmd in ("draft", "publish-ai")
                                   and getattr(args, "dry", False)):
        try:
            # ⚠ B站的登录态在 `chrome-debug-profile`，**不是**公众号那个
            # ChromeCDP。拿错 profile 的症状：CDP 连得上、页面能开，
            # 但被重定向到登录页 ⇒ 看着像掉登录，实际是开错浏览器。
            import chrome_cdp_launch as _L
            wp._autostart_chrome_if_needed(PUB_PORT, profile=_L.PLAT_PROFILE)
        except SystemExit:
            raise
        except Exception as e:
            print("[warn] autostart 失败: %s" % e)

    if args.cmd == "build":
        if args.case:
            build_one(args.case)
        else:
            build_all()
    elif args.cmd == "probe":
        probe()
    elif args.cmd == "publish":
        use_api = not args.ui
        if args.case:
            # ⚠ 失败必须退非零（2026-10-21 修）：此前返回值被丢弃，
            #    单条存草稿失败也退 0，直跑脚本/上游只会把它当成功。
            #    批量分支（下面 else）早有 sys.exit(1)，单条同步口径。
            if not publish_one(args.case, dry=args.dry, replace=args.replace,
                               keep_tabs=args.keep_tabs, use_api=use_api):
                sys.exit(1)
        else:
            only = ([x.strip() for x in args.only.split(",") if x.strip()]
                    if args.only else None)
            _ok, failed = publish_all(replace=args.replace,
                                      retries=args.retries, only=only,
                                      use_api=use_api)
            if failed:
                sys.exit(1)
    elif args.cmd == "cover":
        if getattr(args, "api", False):
            cover_via_api(only=args.case, force=args.force)
        elif args.case:
            cover_one(args.case, dry=args.dry, force=args.force)
        else:
            cover_all(only_missing=not args.force, force=args.force)
    elif args.cmd == "cover-status":
        cover_status()
    elif args.cmd == "dedup":
        # 2026-09-30 用户授权：删重复不用再问，默认直接删。--dry 仍保留
        # 用来「先看清单再删」，--delete 变成兼容旧调用的冗余开关。
        dedup(keep=args.keep, dry=args.dry, max_del=args.max_del)
    elif args.cmd == "settle":
        # 事后复核：命中就记账，未命中退 3、反查不到 case 退 4（都不是「发送失败」）
        sys.exit(cmd_settle(args))
    elif args.cmd == "send-draft":
        ok, _c, aid, title = send_draft(
            dry=args.dry, cid=getattr(args, "case", None))
        # --dry 是「问今天能不能发」，不是一次尝试 —— 答案已经在打印里了，
        # 再退 1 会把「额度用完」和「脚本崩了」混成一回事。
        # 已提交待审退 8（不是失败、也不许重发），publish_one 认得这个码。
        rc_send = exit_code_after_publish(ok, dry=args.dry)
        if rc_send:
            sys.exit(rc_send)
    elif args.cmd == "draft":
        # 外部稿入口（2026-10-30）：只建草稿，不发。失败必须退非零，
        # 上游 bridge.py 靠它判断「草稿真的建了」。
        if cmd_draft(args):
            sys.exit(1)
    elif args.cmd == "publish-ai":
        # 二号 AI 通道（2026-11-15）：不新造发布器，串起两条既有通道 ——
        #   ① publish_one(cid)：draft/add 存草稿 + view_draft 回读校验 + 封面；
        #   ② send_draft(cid=...)：编辑器 UI 点发布 + 已发表列表回读 + 记账。
        # 账号由 CDP_BILI_PORT / CDP_PLAT_PROFILE 决定（9224 + bili2 profile），
        # publish_one.py 的 BILI2_ENV 会传进来；不在这里写死端口。
        if not publish_one(args.case, dry=args.dry,
                           reuse_if_exists=not args.new):
            sys.exit(1)
        if args.dry:
            print("  [dry] 只探了建草稿入口，未建草稿、未发布")
        else:
            ok, _c, _aid, _title = send_draft(cid=args.case)
            if not ok and LAST_UI_RESULT.get("status") == "auditing":
                print("  ⏳ 草稿已提交待审核（auditing，published_at 留空）⇒ "
                      "不阻塞、退出码 %d；下一轮 audit_pending_recheck 按标题"
                      "在公开列表补回读。**别原地重跑**（会再建一篇/撞幂等闸）。"
                      % EXIT_AUDITING)
                sys.exit(EXIT_AUDITING)
            if not ok:
                print("  ✗ 草稿已建但没回读到已发表记录：**别原地重跑**。")
                print("    先复核一次（草稿 47030 已失效 = 已提交，只是列表延迟）：")
                print("      python -X utf8 scripts/bilibili_publish.py settle "
                      "--aid %s --title %s%s"
                      % (_aid, json.dumps(_title or "", ensure_ascii=False),
                         (" --case %s" % args.case) if args.case else ""))
                sys.exit(1)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
