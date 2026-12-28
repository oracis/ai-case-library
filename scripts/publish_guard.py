#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布前置守卫：幂等键 / 标题 / 内容形态 / 封面 的**单一判据源**。

为什么独立成模块（2026-11-04）
------------------------------
此前这四件事散在各处，且都只量了「本地有没有」而没量「远端会不会重复」：

* 去重：`publish_one` 九平台的 `GATES` 里没有任何一条查「这个 case 在本平台
  发过/建过草稿没有」；B站/小红书的 FIFO 分支更是直接 `send-draft`，连闸都不进。
  `publish_slot.decide()` 只管档期与日配额，不认 case 级幂等。
* 标题：`gen_platform_md.make_title()` 末尾 `return t[:100]` 硬切，而
  `audit_cover_title.py` 里的平台上限（头条 30 / 小红书 20 / 公众号 64 / B站 80）
  发布链根本不读。
* 内容形态：`csdn_rules.clean()` 只服务 CSDN，`gen_platform_md.py` 五个 builder
  仍在生成 `> 平台：X ｜ 状态：本地稿` 水印与罐头来源句，知乎/博客园/两朵云
  没有闸 ⇒ 直接带着「自曝批量」的痕迹发出去。
* 封面：`_gate_cover` 只查本地 PNG 在不在，不查发布命令有没有真的带封面参数；
  9 个平台里只有 4 个配了 cover 闸。
  → 2026-11-05 补第 ⑤ 道 `check_cover_remote()`：**平台侧**封面字段读出来是
  什么（判据源 `scripts/cover_verify.py`）。第 ④ 道管「本地有没有图」，
  第 ⑤ 道管「远端是不是真有」——那条 `⛔ 本地有 PNG ≠ 平台侧封面已设置`
  的旧注脚，到这里才有判据。

本模块**全部只读**：查 SQLite 用 `mode=ro`，不建表、不写台账、不碰浏览器。
`publish_one.py` 的四道新闸只是把它包成 `(ok, detail)`。

用法（体检，可直接跑）::

    python -X utf8 scripts/publish_guard.py --platform csdn --case chessigma
    python -X utf8 scripts/publish_guard.py --scan-titles
"""

import argparse
import hashlib
import html
import json
import os
import re
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DB_PATH = os.path.join(DATA, "ledger.db")
SYNC_PATH = os.path.join(DATA, "longtail_sync.json")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import meta_scrub as MS  # noqa: E402  金额识别单一源

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- 平台口径表

# 标题字数上限。前四个是既有实测口径（scripts/audit_cover_title.py）；
# 后五个是保守值，未实测到平台硬上限 —— 宁可早拦，不要把「没查过」写成「不限」。
TITLE_MAX = {
    "wechat": 64,
    "toutiao": 30,
    "xhs": 20,
    "bilibili": 80,
    # 二号口径同 B站（2026-11-06 加档期时补）：内部仍按 ≤30 字自我约束，
    # 但闸的上限跟平台一致，别让二号比一号多一道硬拦。
    "bilibili2": 80,
    "cnblogs": 100,
    "zhihu": 100,
    "csdn": 100,
    "tencentcloud": 100,
    "aliyun": 100,
    "oschina": 100,
    "segmentfault": 100,
    "51cto": 100,
}

# 标题禁破折号（2026-11-10 用户裁定）。中文破折号 / 连接号 / 双连字符一律拦：
# 破折号后面挂名词短语读着断，且 10-17 已因「——一」硬截残渣出过事故；
# 已发表文章标题微信只让改 3 个字 ⇒ 必须在建稿前挡住，事后改不动。
# 单个 ASCII `-` 放行（AI-native / v0 之类正当写法）。
TITLE_DASH = re.compile(r"——|—|–|－|--")

# 标题禁期号/栏目前缀（2026-12-22 用户截图「为什么有序号？在头条有序号？」）：
# 2026-10-31 已定「所有期去掉期号、去栏目前缀」，但游戏仓 ep-019 的 h1
# 「游戏厅第19期：VVVVVV」经 API 发布路径绕过标题表漏到线上，已发文章改标题
# 还要重进审核（阿里云甚至撞滑块）。把判据钉在发布总闸，任何入口都不许带期号。
TITLE_EPISODE = re.compile(r"第\s*\d+\s*期")

# 一段里 ≥2 个 `$` 会被 KaTeX 吃成公式（PLAYBOOK-platforms）
KATEX_PLATFORMS = ("csdn", "tencentcloud", "aliyun")

# 技术社区：标题禁金额、正文禁通篇商业叙述、禁机械模板（CSDN 有驳回单）
TECH_PLATFORMS = ("csdn", "cnblogs", "zhihu", "tencentcloud", "aliyun",
                  "oschina", "segmentfault", "51cto")

# 标题禁金额（2026-11-04 用户口径）：**所有平台的所有标题**都不出现金额，
# 不只是技术平台。理由有两条 —— ① 标题应该是「产品是什么、解决什么问题」的
# 说明，不是收入播报；② 金额是抓取时点的**快照**，不准确且会变，写进标题
# 必然过期（与封面第二行口径一致，封面早就不显示金额）。
# ⚠ 判据要分得清「金额」和「规模」：「100 万用户」「5 万个招聘页」
#   「576 人付费」是可核验的规模事实，不在禁列（粗正则曾把它们误判 26 条）。
TITLE_MONEY = MS.MONEY_DETECT   # 金额识别单一源（meta_scrub.MONEY_DETECT）

# 发布命令必须**显式**带 --cover 的平台。其余平台由各自脚本内部注入封面，
# 静态验不了，只能靠 VERIFY_HINT 的回读提示。
COVER_ARG_PLATFORMS = ("csdn", "tencentcloud", "aliyun")

# 数据时点（2026-11-05）：正文引了营收类数字就必须带「这是哪天的数」。
# `TIMEPOINT` 认三类写法 —— 生成器印的「数据时点」行、手写的「截至 2026-11-04」、
# 以及散稿里最常见的「2026-10-14 同步」。🚨 第一版只认前两种，把
# 「（TrustMRR 从支付网关直读，2026-10-14 同步）」全判成缺时点：
# 草稿 17 篇全误报、产物 261 篇里 202 篇是误报（真缺的只有 59 篇）。
# 一条天天误报的 warn 等于没有 warn。
TIMEPOINT = re.compile(
    r"数据时点|截至\s*20\d\d[-年]\d{1,2}"
    r"|20\d\d-\d\d-\d\d\s*(?:同步|抓取|核对|更新|核实)"
    r"|(?:抓取|同步|核对|核实|更新)(?:于|时间[:：]?)\s*20\d\d"
    r"|(?:时点|日期|截点|抓取日)\s*[:：]?\s*20\d\d")
MONEY_METRIC = re.compile(r"MRR|月经常性收入|年化收入|年经常性收入|\bARR\b")

# 所有平台都要求有封面资源（用户 2026-11-04：「封面有可能没设置」）
COVER_REQUIRED = ("wechat", "toutiao", "xhs", "bilibili", "bilibili2", "cnblogs",
                  "zhihu", "csdn", "tencentcloud", "aliyun",
                  "oschina", "segmentfault", "51cto")

# 「已发表」态：命中就不许再发
PUBLISHED_STATES = ("published", "auditing", "blocked", "审核中")
# 「远端已有草稿」态：命中就不许再建第二份
DRAFT_STATES = ("draft", "draft_saved", "pending", "building")

# 「草稿箱里已有一份，直接发出去」是正常流程的平台（其余平台都是「发=新建」）：
# 两朵云（PRD #113）+ 知乎（2026-11-19 用户裁定：终点=发表，积压 draft 是
# 待发表队列，遇到就该发表这一份而不是拦下；规则固定见 publish_one.TERMINAL）。
CLOUD_DRAFT_PLATFORMS = ("aliyun", "tencentcloud", "zhihu")

# 真账簿不在本仓的平台（2026-11-06）：B站二号由游戏仓
# `publish/bridge.py --platform bilibili2` 发布，记录在
# `<GAMES_ROOT>/data/publish_state.json`。判重要多读一路（见 `_games_dup`），
# 否则本仓两路台账对二号永远「无记录」。
GAMES_PLATFORMS = ("bilibili2",)

# ---------------------------------------------------------------- 标题词表

# 空壳/模板化标题（用户 2026-11-04 驳回「太笼统，没有给出必要合理的信息」；
# 词表来自 11-04 全仓 909 个产物标题的实扫，不是凭空列的）
TITLE_TEMPLATE = (
    r"技术拆解|深度拆解|深度解析|全解析|一文读懂|一文搞懂|一个海外独立产品的工程与增长|"
    r"一个海外小产品怎么赚钱|云原生视角下的独立产品增长|独立产品增长[:：]|"
    r"万字长文|保姆级|建议收藏|不看后悔|必看|必藏|震惊|重磅|揭秘|真相|"
    r"神器|颠覆|赋能|风口|赛道|复盘：一个|拆解：一个"
)

# AI 味套话（PLAYBOOK-content：智谱初稿 7/16 命中营销套话）
TITLE_FILLER = r"轻松|助您|速成|打造|一站式|赋能|抓手|闭环思维|底层逻辑|方法论全解"

# 硬切尾字：`t[:30]` 之类会把标题拦腰切断，留下半个词（11-02 实测
# 「…拿下 10」「…为师生、家」）。末尾是虚字/标点 = 强截断信号。
# 🚨 2026-11-04 校准：**裸数字只在「长度恰好等于上限」时算硬切证据**。
#    清掉 175 篇「Name：MRR $835，TrustMRR 实时核对」旁注后，标题普遍以
#    $835 的数字收尾，旧判据把 `\d` 一并算「半个词」⇒ 误报从 172 涨到 200。
#    短标题以金额数字收尾是正常文案，只有配合「恰好等于平台上限」才可疑。
_CUT_WORDS = (r"的|了|和|与|为|在|把|被|从|对|及|或|是|之|以|而|且|并|但|"
              r"就|都|也|还|将|让|给|这|其|一|个|[，,、：:；;「『（(]")
_CUT_TAIL = re.compile(r"(?:%s|\d)$" % _CUT_WORDS)          # block：含裸数字
_DANGLING_TAIL = re.compile(r"(?:%s)$" % _CUT_WORDS)        # warn：不含数字

# ---------------------------------------------------------------- 内容词表

# 管线水印 = 自曝批量（CSDN 一.3 的元凶）；只有 CSDN 的 rules.clean() 在剥
WATERMARK = re.compile(r"^>\s*平台[:：].{0,120}(本地稿|未推送|状态[:：])", re.M)
# 罐头来源句：对所有案例一视同仁，且可能是失实（抓到官网 ≠ 数字来自官方）。
# 🚨 2026-11-04 补：实扫 14 篇存量稿有 **4 种变体**，旧版只认 2 种，
#    「数据来源：产品官网公开信息、公开支付验证页。」整类漏网。
#    行首锚定是为了不误伤正文里的**行内**引用（csdn/shipfast 第 70 行
#    「…（数据来源：TrustMRR、Steal What Works）」是合法的一句出处）。
# 🚨 带时点、带具体出处的合法来源句**不算罐头**（掘金归档稿 6 篇吃过误报）：
#    「数据来源：产品公开定价页与应用商店公开信息（2026-10 快照）。」
#    ⇒ 只有当行里没有 20xx / 快照 / 同步 这类时点标记时才判罐头。
CANNED_SOURCE = re.compile(
    r"^\s*(?:数据来源|来源)[:：](?![^\n]*(?:20\d\d|快照|同步))"
    r"[^\n]{0,120}(?:官网|支付验证页|TrustMRR|公开访谈)[^\n]*$|"
    r"^\s*数据是实时核对过的[^\n]*$|数字带口径带修正|"
    r"TrustMRR\s*直连支付网关", re.M)
# 🚨 显式「出处：…官方官网（快照日）」行（2026-12-05 用户红线，MEMORY #30）：
#   用户明确「这句话以后任何稿件都不要出现」——它是审核判「营销导流」的高危
#   特征，当天 easymix / 3dplotter 两朵云被驳回的主因之一。与 CANNED_SOURCE 的
#   区别：那一支**特意放行**带时点的来源句（「数据来源：…（2026-10 快照）」合法），
#   而这一支专抓**行首「出处：」+ 官网/TrustMRR** 且带快照日的显式出处行。
#   只认行首独立成行的「出处：」，不碰正文行内引用（行内引用前面有别的字）。
#   scan_content 会先剥 HTML 注释再判 ⇒ 生成器已改用注释承载来源，不会被误伤。
EXPOSED_SOURCE = re.compile(
    r"^\s*出处[:：][^\n]{0,120}(?:官网|官方网站|TrustMRR|支付验证页|收入页)"
    r"[^\n]{0,60}(?:快照|同步|20\d\d)[^\n]*$", re.M)
# 每篇同一串栏目 = 批量低质（腾讯云有驳回单，知乎 2026-04 公告重点治理）
MECHANICAL_SECTIONS = (
    r"^##\s*[一二三四五六七八九十]+、\s*(它到底解决了什么|钱从哪来|为什么它能成|"
    r"能抄的做法|给想做类似产品的你)",
    r"^##\s*(这个产品是什么|商业模型怎么搭|工程上值得抄的点|为什么能跑起来|背景|"
    r"数据与口径|可复制的工程实践|总结)$",
)
# 知乎导流：正文里出现联系方式变体 / 营销 CTA（知乎社区规范第一章）
ZHIHU_CTA = re.compile(
    r"加我|私信我|扫码|二维码|加群|进群|公众号|vx\b|v信|点击.{0,6}(链接|官网)|"
    r"前往.{0,6}官网|领取资料|关注我|完整版.{0,6}(公众号|博客|站)", re.I)

# 内部核验注记（2026-11-10，PRD #124）：旧生成器把**内部核查说明**当成正文
# 开头的引用块印了出去 —— 「> 我去核了一遍：所给原文中不存在任何 TrustMRR
# 成交记录…」。读者不知道「所给原文」指什么，它又常与旁边的数字自相矛盾。
# 11-10 B站一号 FIFO 把 10-20 积压的 promptmonitor-io 旧稿发了出去，正文
# 就带着这段（out/articles/*.html 里的 <blockquote>）。与 #55「内部黑话」
# 同类，但措辞不同，JARGON 认不出来。
# 🚨 两条判据精度（都拿全仓语料回扫过，别凭空改）：
#    ① 必须先剥 HTML 注释：`<!-- 核对用来源（发布前逐个点开确认，别进正文） -->`
#       是生成器的固定尾巴，256/293 篇产物都有，但它**不渲染**。剥前误伤 256 篇，
#       剥后命中恰好 37 篇 md + 37 篇 html，drafts/newbatch 66 篇新稿 0 命中。
#    ② 不锚定 `> ` / `<blockquote>`：平台草稿把引用块转成纯文本后前缀会消失，
#       只认引用块形状会让「平台实际正文」漏网（B站 draft/view 返回纯文本）。
VERIFY_NOTE = re.compile(
    r"我去核了一遍|所给原文(?:中|里)?不存在|无任何来源|查无实据|核对用来源")


# -------------------------------------------------- 编辑器 UI 残留（2026-12-04）
# 🚨 事故（CHANGELOG #297）：公众号已发表文章正文被编辑器工具栏文案污染，
#   读者看到的第一屏是「正文不能有违反公众平台协议…请重新编辑」「继续保存
#   下一处」「当前为开放转载文章，不支持修改」「暂无修改建议」「转换为公众号
#   名片」。根因不是注入函数写错，而是**取正文时读了 `#js_editor` 整个容器**
#   的 innerHTML —— 容器里除了正文还挂着工具栏、提示层、面包屑，一起被当成
#   正文写回去了。
#
# 判据为什么不跟 strict 降级：这些串是编辑器自己的 UI 文案，**任何一篇正常
# 文章的正文都不可能包含**，与「内部核验注记」同一性质 ⇒ 九平台一律 block。
# 只 warn 的话，公众号（不在 TECH_PLATFORMS）这条正是会放行的那个平台。
EDITOR_UI_RESIDUE = re.compile(
    r"正文不能有违反公众平台协议"
    r"|暂无修改建议"
    r"|转换为公众号名片"
    r"|清除引用格式"
    r"|继续保存下一处"
    r"|当前为开放转载文章")

# 字号工具条（12px 14px 15px 16px…）只以纯文本形式出现在编辑器 UI 里。
# 要求**三个字号 token 相邻**（中间只允许空白与标签），避开正文里正常写
# 「字号 12px」以及 CSS `font-size:12px;line-height:1.6` 这类写法。
_FONT_TOOLBAR = re.compile(
    r"1[0-9]px(?:\s|</?[a-zA-Z][^<>]{0,40}>){0,3}"
    r"1[0-9]px(?:\s|</?[a-zA-Z][^<>]{0,40}>){0,3}1[0-9]px")


def editor_ui_residue(text):
    """正文里混进公众号编辑器 UI 文案时返回证据串，干净返回 None。

    单一判据源：`scan_content()`（发布前闸）与 `wechat_publish._set_body()`
    （写入前的最后一道）都调这里，不各写一套。
    """
    m = EDITOR_UI_RESIDUE.search(text or "")
    if m:
        return m.group(0)
    if _FONT_TOOLBAR.search(text or ""):
        return "字号工具条（连续 1Xpx）"
    return None


# ---------------------------------------------------------------- 工具

def norm_id(case):
    """与 `publish_slot._norm_id` 同规则：ext-ep-001-x → ep-001-x。

    不 import publish_slot，保持本模块可独立单测；一致性由
    `test_publish_guard.test_norm_matches_slot` 钉死。
    """
    cid = str(case or "").strip()
    return cid[4:] if cid.startswith("ext-") else cid


def _ro_conn(path=None):
    """只读连接；库不存在/打不开返回 None（不许为了「读」去建表）。"""
    p = path or os.environ.get("LEDGER_DB") or DB_PATH
    if not os.path.isfile(p):
        return None
    try:
        import pathlib
        uri = pathlib.Path(p).absolute().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    except (sqlite3.Error, ValueError):
        return None


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def title_of(pack):
    """从产物取标题：md 首行 `# `、html `<h1>`、产物目录里的 `meta.json`，
    以及 B站二版产物同目录 `note.json` 的 `title`（纯正文片段的兜底）。

    ⚠ HTML 实体要反转：`&amp;` 是 5 个字符但读者只看到 1 个 `&`，
    不反转会把「实际 61 字」误报成「65 字超上限」（判据要量人看到的东西）。
    """
    if not pack:
        return ""
    if os.path.isdir(pack):
        # 目录产物有两种标题源：头条/B站写 `meta.json`，小红书/B站二版写
        # `note.json`。只认 meta.json 时小红书整批返回 ""，`_gate_title`
        # 于是走「目录无静态标题 ⇒ 人工复核」的放行分支 —— 标题闸对小红书
        # 从来没生效过（2026-12-04 审计发现）。
        meta = _load_json(os.path.join(pack, "meta.json"), {}) or {}
        t = str(meta.get("title") or "") if isinstance(meta, dict) else ""
        if not t:
            note = _load_json(os.path.join(pack, "note.json"), {}) or {}
            if isinstance(note, dict):
                t = str(note.get("title") or "")
        return html.unescape(t).strip()
    try:
        with open(pack, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return ""
    m = re.search(r"^#\s+(.+)$", txt, re.M)
    if m:
        return html.unescape(m.group(1)).strip()
    m = re.search(r"<h1[^>]*>(.*?)</h1>", txt, re.S | re.I)
    if m:
        return html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    # B站二版产物 `out/bili/<cid>/article.html` 是**纯正文片段**，标题写在
    # 同目录 `note.json`（build_one 生成）。2026-11-15 二号 AI 通道复用这批
    # 产物，没有这一步 `title` 闸会硬报「取不到标题」。
    # 只认 note.json 且必须有 title，别把别的 json 当标题源。
    note = _load_json(os.path.join(os.path.dirname(pack), "note.json"), {}) or {}
    if isinstance(note, dict) and note.get("title"):
        return html.unescape(str(note["title"])).strip()
    return ""


def body_of(pack):
    if not pack or os.path.isdir(pack):
        return ""
    try:
        with open(pack, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


# ---------------------------------------------------------------- ① 幂等

def _games_dup(platform, case, path=None):
    """三号证据：**游戏仓台账**（B站二号的账簿在别的仓）。

    为什么单列一路（2026-11-06）：二号由 `open-source-games/publish/bridge.py
    --platform bilibili2` 发布，记录写在游戏仓 `data/publish_state.json`。
    本仓 SQLite 与 `longtail_sync.json` 都不记它 ⇒ 原来的 `dedupe` 对二号
    永远「无已发记录」，只能靠候选池先排除 + bridge 的 `blocks_republish`
    兜底 —— 闸在纸上，不在路上。

    返回 `(hit, note)`：`hit` 非空即拦；`note` 说明「查了没有」还是「没能查」，
    两者不许混成一句话。
    """
    if platform not in GAMES_PLATFORMS:
        return None, ""
    try:
        import games_state as GS
    except ImportError:                        # 独立跑本模块时 sys.path 可能没带
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import games_state as GS
    p = GS.state_path(path)
    rec = GS.find(platform, case, path=path)
    if rec:
        st = rec["state"]
        rid = rec["remote_id"] or rec["at"] or "无 id"
        if st == "published":
            return {"ok": False, "level": "games", "hits": [rec],
                    "detail": "游戏仓台账 %s 已是 published（%s）⇒ 再发就是第二篇"
                              % (platform, rid)}, ""
        if st == "drafted":
            # `drafted` 不拦（2026-11-06）：`bilibili_publish.py draft` 现在按
            # 归一标题查箱、命中就带 article_id **就地更新**，所以「箱里已有
            # 这一篇」正是要发的那一篇，重跑一遍不会多一条。拦它会把二号箱里
            # 8 条 10-31 陈旧稿永远锁死（档期选到就 block）。
            return None, ("游戏仓台账 %s 已有草稿（%s）⇒ 建稿会就地复用，"
                          "不会建第二份" % (platform, rid))
        return None, "游戏仓台账 state=%s（不算发过）" % (st or "空")
    if not os.path.isfile(p):
        return None, "游戏仓台账缺失（%s）⇒ 这一路没查到" % p
    return None, ""


def check_dupe(platform, case, db_path=None, sync_path=None, games_path=None,
               allow_existing_draft=False, data_dir=None):
    """只读判「这个 case 在这个平台发过 / 建过草稿没有」。

    三路证据，任一命中即拦：
    1. SQLite `platform_posts`（唯一键 (case_id, platform)）——真值。
    2. `longtail_sync.json` 的历史**批次**记录——兜底。它的键是
       `<case>-<日期>-<序号>` 而不是 (case, platform)，所以重复建稿会
       静默追加第二条，11-04 实测 43 条里有 12 组重复标题（chessigma
       在 tencentcloud 4 次、cod-dex 在 aliyun 2 次）。
    3. **游戏仓台账**（`games_state`）——只对 `GAMES_PLATFORMS`（B站二号），
       它的账簿不在本仓，前两路永远查不到（见 `_games_dup`）。
    4. **公众号独立稿台账** `data/wechat_standalone.json`（仅 wechat）——
       游戏厅系列的已发记录有一批只写在这本（例如 12-25 的 `ep-010` 扫码
       成功后补账只写 standalone，DB 与 wechat_published 都没有）。2026-12-28
       的 ep-010 重发就是这么来的，所以不读它不行：`publish_slot._rows_wechat`
       也同步读这本（与 `fifo_dedupe.published_case_ids('wechat')` 同日径）。

    返回 {ok, level, detail, hits}；ok=False 就是不许发。

    `allow_existing_draft`：两朵云（阿里云/腾讯云）的**正常**流程是「草稿箱里
    已经有一份，直接把它发出去」，而下面第 1 路见到 `draft_id` 非空就 ok=False
    （语义是「别再建第二份」）⇒ 这条正道被自己的判重闸拦死（PRD #113 实测）。
    只有**调用方显式给了远端草稿 id** 时才传 True：
      · 仅当台账 `state` 属于 DRAFT_STATES（draft 等）时放行，level='draft-reuse'；
      · `published / auditing / blocked` 仍然硬拦（那是真发过/真在审）；
      · `longtail_sync.json` 的建稿批次降级为提示（它就是「草稿已建」的证据，
        正是我们要复用的那一份），不再算拦截。
    ⛔ 默认 False，历史语义一字不变（其他平台/其他调用方不受影响）。
    """
    cid = norm_id(case)
    hits = []
    # 平台白名单在守卫内部收口：调用方误传 True 也开不了别的平台的口子。
    allow = bool(allow_existing_draft) and platform in CLOUD_DRAFT_PLATFORMS

    conn = _ro_conn(db_path)
    db_note = ""
    if conn is None:
        # 真值以台账为准（红线 #22），但「读不到账」不许直接当「发过」硬拦
        # （B站二号的真相在游戏仓，本地库缺失是正常形态）。折中：放行，
        # 但把 level 标成 db-unknown 并在 detail 里写明「判重不完整」——
        # 调用方（`publish_one._gate_dedupe`）据此在真发时收紧。
        db_note = ("台账打不开（%s）⇒ 判重只剩 longtail_sync/游戏仓兜底，"
                   "「查不到」不能当「没发过」"
                   % (db_path or os.environ.get("LEDGER_DB") or DB_PATH))
    else:
        try:
            rows = conn.execute(
                "SELECT case_id, state, remote_id, draft_id, title, updated_at "
                "FROM platform_posts WHERE platform=?", (platform,)).fetchall()
            for r in rows:
                if norm_id(r["case_id"]) != cid:
                    continue
                state = (r["state"] or "").strip()
                if allow and state in DRAFT_STATES:
                    return {"ok": True, "level": "draft-reuse", "hits": [dict(r)],
                            "detail": "台账 state=%s、已有远端草稿%s ⇒ 复用这一份"
                                      "（沿用 draft id 直接发，不新建）"
                                      % (state,
                                         " draftId=%s" % r["draft_id"]
                                         if r["draft_id"] else "")}
                if state in PUBLISHED_STATES or r["remote_id"]:
                    return {"ok": False, "level": "published", "hits": [dict(r)],
                            "detail": "台账已是 %s%s ⇒ 再发就是第二篇"
                                      % (state or "published",
                                         "（article %s）" % r["remote_id"] if r["remote_id"] else "")}
                if state in DRAFT_STATES or r["draft_id"]:
                    hits.append(dict(r))
                    return {"ok": False, "level": "draft", "hits": hits,
                            "detail": "远端已有草稿%s ⇒ 别再建第二份，直接发这一份"
                                      % (" draftId=%s" % r["draft_id"] if r["draft_id"] else "")}
        except sqlite3.Error as e:
            # 表结构没升级、库被锁、文件损坏都在这里。和「库缺失」同一口径：
            # 放行但要标 db-unknown，别让调用方以为判重是全的。
            db_note = ("查台账出错（%s: %s）⇒ 判重只剩 JSON/游戏仓兜底，"
                       "「查不到」不能当「没发过」" % (type(e).__name__, str(e)[:80]))
        finally:
            conn.close()

    # JSON 台账兜底：按 (case, platform) 聚合，不看批次键
    sync = _load_json(sync_path or SYNC_PATH, {}) or {}
    batches = []
    if isinstance(sync, dict):
        for key, row in sync.items():
            if not isinstance(row, dict):
                continue
            if norm_id(row.get("case") or "") != cid:
                continue
            plats = row.get("platforms")
            if isinstance(plats, dict) and platform in plats:
                batches.append((key, plats[platform]))
            elif isinstance(plats, list) and platform in plats:
                batches.append((key, None))
    if batches and not allow:
        return {"ok": False, "level": "json", "hits": batches,
                "detail": "longtail_sync.json 已有 %d 个建稿批次（%s）⇒ 先按标题查远端草稿箱，别再 --upload"
                          % (len(batches), ", ".join(str(k) for k, _ in batches[:2]))}

    # 4) 公众号独立稿台账 wechat_standalone.json（仅 wechat）：游戏厅系列的
    #    已发记录有一批只写在这本（12-25 ep-010 扫码成功后补账只写 standalone，
    #    DB 与 wechat_published 都没有）⇒ 不读它，`--new` 档期路径就会把
    #    已发稿当候选重发（2026-12-28 事故）。
    if platform == "wechat":
        sa = _load_json(os.path.join(data_dir or DATA,
                                     "wechat_standalone.json"), {}) or {}
        if isinstance(sa, dict):
            for k, v in sa.items():
                if not isinstance(v, dict):
                    continue
                if norm_id(k) != cid:
                    continue
                if str(v.get("status") or "").strip() not in PUBLISHED_STATES:
                    continue
                return {"ok": False, "level": "published",
                        "hits": [{"file": "wechat_standalone.json", "case_id": k,
                                  "published_appmsgid":
                                      v.get("published_appmsgid") or "",
                                  "published_at": v.get("published_at") or ""}],
                        "detail": "独立稿台账 wechat_standalone.json 已发表"
                                  "（appmsgid %s，%s）⇒ 再发就是第二篇"
                                  % (v.get("published_appmsgid") or "?",
                                     v.get("published_at") or "?")}

    hit, note = _games_dup(platform, case, games_path)
    if hit:
        return hit

    # note 非空时直接取代那句笼统的「无记录」：写得清楚点，别让人以为
    # 「游戏仓已有草稿」也算干净（2026-11-06 二号入档期后这条才有内容）。
    if db_note:
        # 放行，但**不许说成干净**：level 单独一档，detail 把「判重不完整」写清楚。
        return {"ok": True, "level": "db-unknown", "hits": [],
                "detail": "%s%s" % (db_note, ("；" + note) if note else "")}
    return {"ok": True, "level": "ok", "hits": [],
            "detail": note or "无已发/已有草稿记录"}


# ---------------------------------------------------------------- ② 标题

def scan_title(platform, title, pack=None, published=False):
    """返回 findings：[{level, rule, detail}]；`block` 非空就不许发。"""
    t = (title or "").strip()
    out = []
    if not t:
        return [{"level": "block", "rule": "取不到标题",
                 "detail": "产物里没有 `# ` / `<h1>` / meta.json.title"}]

    limit = TITLE_MAX.get(platform, 100)
    if len(t) > limit:
        out.append({"level": "warn" if published else "block",
                    "rule": "标题超平台上限",
                    "detail": "%d 字 > %s 上限 %d 字 ⇒ 平台会截断或被判标题党"
                              % (len(t), platform, limit)
                              + ("；已发布稿改标题要重进审核，只提示" if published else "")})
    if len(t) == limit and _CUT_TAIL.search(t):
        out.append({"level": "warn" if published else "block",
                    "rule": "疑似硬截断",
                    "detail": "长度恰好等于上限且尾字是「%s」⇒ 像是 `t[:%d]` 切出来的"
                              % (t[-1], limit)})
    elif _DANGLING_TAIL.search(t) and len(t) > 12:
        out.append({"level": "warn", "rule": "标题尾字可疑",
                    "detail": "以「%s」收尾，核一下是不是被切了半个词" % t[-1]})
    # 2026-12-23：破损形态单一源（meta_scrub.damage_signals）——截断/清洗后
    # 的「（。」「的，」「，。」与悬空连接符一律拦，已发布只提示（改标题重审）。
    import meta_scrub as MS
    _title_damage = MS.damage_signals(t)
    if _title_damage:
        out.append({"level": "warn" if published else "block",
                    "rule": "标题改写破损",
                    "detail": "命中 %s ⇒ 残句/孤立标点不得发布，先修标题"
                              % "、".join(_title_damage)})

    if TITLE_DASH.search(t):
        out.append({"level": "warn" if published else "block",
                    "rule": "标题含破折号",
                    "detail": "命中「%s」⇒ 标题不能用破折号，改成冒号/逗号或完整句子；"
                              "已发表文章只让改 3 个字，事后改不动"
                              % TITLE_DASH.search(t).group(0)})
    if TITLE_EPISODE.search(t):
        out.append({"level": "warn" if published else "block",
                    "rule": "标题带期号",
                    "detail": "命中「%s」⇒ 标题一律去掉期号与栏目前缀，写产品/游戏名 + 钩子；"
                              "已发布改标题要重进审核，必须在建稿前挡住"
                              % TITLE_EPISODE.search(t).group(0)})
    if re.search(TITLE_TEMPLATE, t):
        out.append({"level": "block", "rule": "空壳/机械模板标题",
                    "detail": "命中笼统模板（%s）⇒ 要给「做什么 + 可核验数字」，不是栏目名"
                              % (re.search(TITLE_TEMPLATE, t).group(0))})
    if re.search(TITLE_FILLER, t):
        out.append({"level": "warn", "rule": "AI 味套话",
                    "detail": "命中「%s」⇒ 换成具体动作" % re.search(TITLE_FILLER, t).group(0)})
    if re.search(r"TrustMRR\s*(实时)?核对|公开口径[:：]|（非订阅制|\(非订阅制", t):
        out.append({"level": "warn", "rule": "标题带口径旁注",
                    "detail": "「TrustMRR 实时核对 / 公开口径 /（非订阅制」是数据层旁注，"
                              "既撑爆字数上限又像机器拼的 ⇒ 用 _strip_meta() 清掉"})

    if TITLE_MONEY.search(MS.mask_code(t)):
        # 已发布产物（不可改）降为 warn：既提示口径漂移，又不让全仓体检
        # 因为历史稿一直红着（改已发表标题要走「修改已发布文章」，另说）。
        out.append({"level": "warn" if published else "block",
                    "rule": "标题带金额",
                    "detail": "标题只写产品说明：金额是抓取时点快照，不准确也会变；"
                              "改用产品形态/使用场景说话（已发布产物仅提示）"})
    if platform in KATEX_PLATFORMS and "$" in t:
        out.append({"level": "block", "rule": "标题含 `$`",
                    "detail": "KaTeX 平台会把两个 `$` 之间吃成公式 ⇒ 写「美元」"})

    # 标题与产物首行必须一致（PRD §6.1 #22：台账 title 漂过一次）
    if pack:
        real = title_of(pack)
        if real and real != t:
            out.append({"level": "block", "rule": "标题与产物首行不一致",
                        "detail": "闸拿到「%s」，产物首行是「%s」" % (t[:24], real[:24])})
    return out


# ---------------------------------------------------------------- ③ 内容形态

def scan_content(platform, text, pack=None):
    """返回 findings；技术平台把「自曝批量」判成 block，其余判 warn。"""
    s = text if text is not None else (body_of(pack) if pack else "")
    # 产物里的 `<!-- ... -->` 是给写稿人看的注释，不渲染给读者。先剥再判，
    # 否则「核对用来源（发布前逐个点开确认，别进正文）」这个固定尾巴会把
    # 256 篇正常产物误判成内部核验注记（见 VERIFY_NOTE 的语料实测）。
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    strict = platform in TECH_PLATFORMS
    lvl = "block" if strict else "warn"
    out = []

    if WATERMARK.search(s):
        out.append({"level": lvl, "rule": "管线水印",
                    "detail": "正文带 `> 平台：X ｜ 状态：本地稿` ⇒ 自曝批量（CSDN 一.3）"})
    if CANNED_SOURCE.search(s):
        out.append({"level": lvl, "rule": "罐头来源句",
                    "detail": "固定写「TrustMRR 直连支付网关/官网+公开访谈」＝对每条案例一视同仁，"
                              "且可能失实（抓到官网 ≠ 数字来自官方）"})
    # 显式出处行一律 block（2026-12-05 用户红线 #30，全平台）：不是按严格平台
    # 降级，因为「出处：…官方官网（快照日）」是审核判营销导流的高危特征，任何
    # 平台发出去都可能被驳回。来源信息放 HTML 注释，别进正文。
    ex = EXPOSED_SOURCE.search(s)
    if ex:
        out.append({"level": "block", "rule": "正文出处行",
                    "detail": "正文出现「%s」⇒ 用户明确禁止的显式出处句，审核判营销导流的"
                              "高危特征；来源信息只放 HTML 注释（勿进正文）。见 MEMORY #30"
                              % ex.group(0).strip()})
    mech = []
    for pat in MECHANICAL_SECTIONS:
        mech += re.findall(pat, s, re.M)
    if len(mech) >= 3:
        out.append({"level": lvl, "rule": "机械栏目骨架",
                    "detail": "%d 个固定小标题与别篇相同（%s）⇒ 换命题、各篇不同骨架"
                              % (len(mech), " / ".join(mech[:3]))})
    if platform == "zhihu" and ZHIHU_CTA.search(s):
        out.append({"level": "block", "rule": "知乎导流/联系方式",
                    "detail": "命中「%s」⇒ 知乎《社区规范》禁导流，删掉 CTA，只留必要来源"
                              % ZHIHU_CTA.search(s).group(0)})
    # 内部黑话：判据与清洗器同一个源（`scrub_jargon.JARGON`）。2026-11-05 之前
    # 只有 `test_make_article` 盯 corrections，于是 `metric_note` 里的「早期入库时」
    # 一路漏到了 168 处。这里对所有平台判 block —— 读者看到「候选资料 headline 字段」
    # 只会以为页面坏了。延迟 import：guard 要保持能被单独 import 的轻量。
    try:
        import scrub_jargon as _SJ
        m = _SJ.JARGON.search(s)
    except Exception:            # 少一个依赖不该让整个闸挂掉
        m = None
    if m:
        out.append({"level": "block", "rule": "内部黑话",
                    "detail": "命中「%s」⇒ 这是流水线自用词汇/字段名，读者看不懂；"
                              "跑 `scripts/scrub_jargon.py --check` 看清单" % m.group(0)})
    # 内部核验注记：与上面「内部黑话」同类，但措辞是核查说明而非字段/流水线词，
    # JARGON 认不出。九平台一律 block —— FIFO 发的社交平台（wechat/xhs/bilibili）
    # 不在 TECH_PLATFORMS，若按 strict 降级成 warn 就拦不住 11-10 那篇旧稿。
    mv = VERIFY_NOTE.search(s)
    if mv:
        out.append({"level": "block", "rule": "内部核验注记",
                    "detail": "正文带「%s」⇒ 这是写稿时的内部核查说明，读者看不懂且常与"
                              "正文数字自相矛盾；按 11-08 裁定「在旧稿上改稿再发，"
                              "不许另起新稿」，跑 `python scripts/fifo_content_gate.py "
                              "--scan-backlog` 看存量清单" % mv.group(0)})
    # 数据时点（2026-11-05，用户口径：「金额不准确，并且是动态的」）。
    # 只要正文引了 MRR / 年化收入，就必须说清「这是哪天的数、按什么口径」——
    # 否则读者会把抓取当天的快照当现值。只 warn 不 block：存量 261 篇产物都
    # 缺这一行，一上来就 block 等于把整个发布链停掉（那不是修问题，是掀桌子）。
    if (not TIMEPOINT.search(s)) and MONEY_METRIC.search(s):
        out.append({"level": "warn", "rule": "数据缺时点",
                    "detail": "正文引了 MRR/年化收入，但没有「数据时点」那行 ⇒ "
                              "金额是抓取日快照、会变，读者会当现值。新稿由 "
                              "`make_article.timepoint_row()` 自动带；手写长稿要人工补一句"
                              "（形如「以下数字为 2026-11-04 抓取时的快照」）"})
    # 编辑器 UI 残留（2026-12-04，CHANGELOG #297）：正文里出现编辑器工具栏/
    # 提示层文案 ⇒ 一定是「读了整容器 innerHTML 当正文」造成的。九平台一律
    # block，理由与「内部核验注记」相同：读者看到这些字只会以为页面坏了。
    ev = editor_ui_residue(s)
    if ev:
        out.append({"level": "block", "rule": "编辑器UI残留",
                    "detail": "命中「%s」⇒ 这是公众号编辑器的工具栏/提示文案，"
                              "被当成正文写了进去（根因通常是读 `#js_editor` "
                              "整个容器 innerHTML）。改正文只走 "
                              "`wechat_publish._set_body`（官方 API），"
                              "别读容器。见 CHANGELOG #297" % ev})
    return out


def strip_pipeline_marks(text):
    """确定性清洗：只删「一定不该出现的东西」，不改写内容、不编事实。

    供生成器调用；**不用于静默改写存量草稿**（那是「批量改文案」，须先确认）。
    """
    keep = []
    for ln in (text or "").split("\n"):
        if WATERMARK.match(ln.strip()):
            continue
        if CANNED_SOURCE.search(ln):
            continue
        keep.append(ln)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(keep)).strip()


# ---------------------------------------------------------------- ④ 封面

def cover_of(case):
    """封面资源单一查找链：头条产物 → 小红书首卡 → B站产物 → 公众号缓存。

    旧 `publish_one.cover_of()` 只查 `out/toutiao/<case>/cover.*`；实测
    `out/xhs/<case>/card-1.png` 才是头条题图（PLAYBOOK-content 45 行），
    漏掉它就会把「有封面」判成「没有」。
    """
    cands = (
        os.path.join(ROOT, "out", "toutiao", case, "cover.png"),
        os.path.join(ROOT, "out", "toutiao", case, "cover.jpg"),
        os.path.join(ROOT, "out", "xhs", case, "card-1.png"),
        os.path.join(ROOT, "out", "bili", case, "cover.png"),
        os.path.join(ROOT, "out", "articles", case + "-cover.png"),
    )
    for p in cands:
        if os.path.isfile(p):
            return p
    return ""


# 通用几何占位图指纹（2026-12-22 用户截图「游戏稿的封面错了，应该是游戏特有封面」）：
# 游戏仓 `_oneoff_build_ep019.py` 用标准库确定性画了 1200×675 深蓝+蓝带的
# 中性几何 PNG 当 cover.png，同步脚本原样拷到案例库，6 个平台发出去全是占位图。
# 旧闸只查「文件存在」，于是全绿放行。除已知 sha256 外，下方另有通用 IDAT
# 熵判据 `is_generic_placeholder_cover()` —— 换颜色/尺寸重画一张也拦得住，
# 不再靠人工记得把新指纹加进黑名单。
PLACEHOLDER_COVER_SHA256 = frozenset({
    "3946e8143ff1b46f90d7072845c9a8c97656b4c52a9116514280dd02e746f543",
    "92d7fa8b5e3b9ede9951bbdcf05b2812681f16de1960011bd5fc2974dee8c9ab",
    "dbea737a38def4e80afd701b7c5e5b66dde83dc00fc48b2c4c5dedfd1950fea5",
})


def _png_idat_stats(path):
    """只读 PNG 的 IDAT 压缩流统计（零依赖、不解码像素）。

    返回 (entropy, uniq_bytes, mid_entropy, ratio)；非 PNG / 读失败返回 None。
    纯色 / 分块 / 确定性条纹的几何占位图压缩流熵极低、字节种类少；真实专属
    封面含细节纹理，两项都明显更高。2026-12-22 全库 203 份封面实测：
    规则分离 22 份占位图（6 已知 + 16 新识别），181 份真封面零误杀。
    """
    import math
    import struct
    from collections import Counter
    try:
        with open(path, "rb") as f:
            d = f.read()
    except OSError:
        return None
    if len(d) < 33 or d[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat = 8, bytearray()
    w = h = None
    while pos + 12 <= len(d):
        ln = struct.unpack(">I", d[pos:pos + 4])[0]
        tag = d[pos + 4:pos + 8]
        data = d[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            w, h = struct.unpack(">II", data[:8])
        elif tag == b"IDAT":
            idat += data
        elif tag == b"IEND":
            break
    if not w or not h:
        return None
    b = bytes(idat)

    def _ent(x):
        c = Counter(x)
        n = len(x) or 1
        return -sum((v / n) * math.log2(v / n) for v in c.values())

    return (_ent(b), len(Counter(b)),
            _ent(b[len(b) // 2:len(b) // 2 + 4096]), len(b) / (w * h))


def is_generic_placeholder_cover(path):
    """通用几何占位图判据（不依赖 sha256 指纹，换尺寸/配色照样拦）。"""
    s = _png_idat_stats(path)
    if not s:
        return False
    ent, uniq, mid, ratio = s
    # A：极低熵纯几何图（深蓝+蓝带 3551/3565B：ent≈3.56~3.80, uniq≈123~153）
    if ent < 4.2 and uniq < 180:
        return True
    # B：600×360 纯色+单色带通用图（2511/2546B：ratio≈0.0114, uniq≈192, mid≈5.45）
    if ratio < 0.012 and uniq < 200 and mid < 5.6:
        return True
    # C：同模板低压缩比 + 高字节种类（2026-12-25 全库回归）：
    # 深紫/深蓝底 + 右上圆弧 + 居中案例名文字（3840×2160 / 2160×2880 / 4800×2700）
    # 与蓝顶斜纹（1200×675）模板封面：文字/斜纹把 ent 抬到 6.1~7.4、uniq 235~256，
    # 绕过 A/B，但 IDAT/像素比仍极低（0.00847~0.01798）；非命中区最低 0.01801。
    # 真案例专属画面（ImageGen，如 ext-ep-019-vvvvvv-cover.png ratio=1.5959）
    # 含细节纹理，ratio 明显更高，全库零误杀。
    if ratio < 0.018 and uniq >= 200:
        return True
    return False


def is_placeholder_cover(path):
    """封面是否为通用几何占位图（只读：已知 sha256 指纹 + 通用 IDAT 熵判据）。"""
    if not path or not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() in PLACEHOLDER_COVER_SHA256:
            return True
    return is_generic_placeholder_cover(path)


def check_cover(platform, case):
    """返回 {ok, path, detail}。

    ⚠ 只保证「本地有资源、不是通用占位图 + 命令会带封面参数」；**平台侧是否
    真的落库**仍需 `VERIFY_HINT` 的回读（腾讯云 `tc_manage.py status` / CSDN
    `csdn_list_drafts.py`）。别把本地有图写成「封面已设置」。
    """
    p = cover_of(case)
    if is_placeholder_cover(p):
        return {"ok": False, "path": p, "detail":
                "命中通用几何占位图（已知指纹或低熵几何特征）⇒ 必须换成该游戏/"
                "该案例的专属封面，禁止带占位图发布"}
    if platform not in COVER_REQUIRED:
        return {"ok": True, "path": p, "detail": "该平台不强制封面"}
    if not p:
        return {"ok": False, "path": "", "detail":
                "缺封面资源（查过 out/toutiao、out/xhs、out/bili、out/articles）"
                " ⇒ 腾讯云会静默失败，CSDN 会裸图发布"}
    extra = ""
    if platform in COVER_ARG_PLATFORMS:
        extra = "；发布命令必须带 --cover（随请求一次提交）"
    return {"ok": True, "path": os.path.relpath(p, ROOT), "detail":
            "本地封面存在%s；平台侧是否落库仍需回读" % extra}


# ---------------------------------------------------------------- ⑤ 封面回读

def check_cover_remote(platform, case):
    """⑤ 封面回读：**平台侧**到底有没有封面（判据源 `scripts/cover_verify.py`）。

    与 ④ `check_cover()` 的分工，别混：
      * ④ 静态 —— 本地有没有 PNG、发布命令会不会带 `--cover`
      * ⑤ 动态 —— 平台侧那个封面字段，读出来到底是 URL 还是空

    只有 `empty`（真读了、读出来是空的）才 block。
    `unknown` / `local` / `none` 一律 warn —— 「没查过」不等于「有问题」，
    但**必须说出来**；把没查过的算成通过，就是本仓库最常见的那类假绿。
    """
    try:
        import cover_verify as CV
    except Exception as e:                                 # noqa: BLE001
        # 模块挂了等于「这一道没跑」，warn 会被读者当成「小提示」翻过去。
        return [{"level": "block", "rule": "封面回读模块不可用",
                 "detail": "cover_verify import 失败（%s）⇒ 封面闸没生效，"
                           "不能当通过" % str(e)[:80]}]
    f = CV.finding(platform, case)
    return [] if f is None else [f]


# ---------------------------------------------------------------- 汇总 / CLI

def audit(platform, case, pack=None, db_path=None, sync_path=None):
    """四道体检一次跑完，返回 {gate: [finding,...]}。"""
    body = body_of(pack)
    title = title_of(pack)
    d = check_dupe(platform, case, db_path, sync_path)
    dupe = [] if d["ok"] else [{"level": "block", "rule": "重复发布/重复建稿",
                                "detail": d["detail"]}]
    c = check_cover(platform, case)
    cover = [] if c["ok"] else [{"level": "block", "rule": "缺封面", "detail": c["detail"]}]
    return {
        "dedupe": dupe,
        "title": scan_title(platform, title, pack),
        "template": scan_content(platform, body, pack),
        "cover": cover,
        "cover_remote": check_cover_remote(platform, case),
    }


def _published_pairs():
    """只读「哪些 (平台, case_id) 已发布」（三源合并）。

    给 `--scan-titles` 区分「已发布，改不动」。2026-12-04 前只认公众号：
    头条/小红书/B站 的已发稿没有降级通道，带破折号或超一个字的稿子会
    永远红着 —— 红灯挂久了就被当噪音忽略，等于闸失效。现在按平台查。

    与 `wechat_ai_titles.published_ids()` 同口径但**不 import 它**：
    `wechat_ai_titles` 反过来 import 本模块，反向依赖会成环。

    返回 `(集合, 是否至少读到一个源)`。三源全失败时不能悄悄返回空集 ——
    调用方要能说清「这轮是按『全未发布』在判」，否则读盘坏了没人知道。
    """
    pairs = set()
    loaded = 0
    d = os.path.join(ROOT, "data")
    try:
        with open(os.path.join(d, "publish_manifest.json"), encoding="utf-8") as f:
            mf = json.load(f)
        loaded += 1
        for cid, v in mf.items():
            if not isinstance(v, dict):
                continue
            for plat, pv in v.items():
                if isinstance(pv, dict) and pv.get("state") == "published":
                    pairs.add((plat, cid))
    except (OSError, ValueError):
        pass
    db = os.path.join(d, "ledger.db")
    if os.path.isfile(db):
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True)
            loaded += 1
            pairs |= {(p, c) for p, c in conn.execute(
                "SELECT platform, case_id FROM platform_posts WHERE state='published'")}
            conn.close()
        except sqlite3.Error:
            pass
    try:
        with open(os.path.join(d, "wechat_published.json"), encoding="utf-8") as f:
            wp = json.load(f)
        loaded += 1
        pairs |= {("wechat", k) for k, v in wp.items()
                  if isinstance(v, dict) and v.get("status") == "published"}
    except (OSError, ValueError):
        pass
    try:
        # 独立稿台账（旧「游戏厅」系列）也是公众号已发真值的一本：
        # 2026-12-28 ep-010 重发事故的根因之一。判已发必须三源同看。
        with open(os.path.join(d, "wechat_standalone.json"), encoding="utf-8") as f:
            ws = json.load(f)
        loaded += 1
        pairs |= {("wechat", k) for k, v in ws.items()
                  if isinstance(v, dict) and v.get("status") == "published"}
    except (OSError, ValueError):
        pass
    return pairs, loaded > 0


def _published_wechat():
    """公众号已发布集合的薄包装（保留旧调用点，逻辑统一走 `_published_pairs`）。"""
    pairs, ok = _published_pairs()
    return {c for p, c in pairs if p == "wechat"}, ok


_NOT_A_TITLE = re.compile(r"^(?:https?://|\S+\.\S+/)|pgc_id=")


def _published_titles():
    """读已发布行记下的线上标题（只读）：{platform: [(case_id, title)]}。

    产物里的 `<h1>` 会被重建流程改掉，跟线上真值不是一回事
    （2026-12-04 实测：`checkvibe` 产物写「CheckVibe：6 周 $3,400 收入」，
    线上是「扫描 vibe-coded 应用的安全漏洞——转换率翻三倍…」）。只扫产物，
    这批历史欠账就永远看不见 —— `platform_posts.title` 才是发布时的快照。
    """
    out = {}
    db = os.path.join(ROOT, "data", "ledger.db")
    if not os.path.isfile(db):
        return out
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True)
        for p, cid, t in conn.execute(
                "SELECT platform, case_id, title FROM platform_posts "
                "WHERE state='published' AND title<>''"):
            t = (t or "").strip()
            if not t or _NOT_A_TITLE.search(t):
                continue
            out.setdefault(p, []).append((cid, t))
        conn.close()
    except sqlite3.Error:
        pass
    return out


def _scan_all_titles():
    """只读全仓标题体检：产物 + 已发布台账，两路都扫。

    产物这一路判 block（未发布，必须改）；台账这一路一律判「已发布」，
    只提示不拦 —— 线上稿改标题要重进审核，微信更是改不了，只能留档。
    两路都扫才能避免「产物改得漂亮 ⇒ 体检全绿 ⇒ 历史欠账消失」的假干净。
    """
    import glob
    from collections import Counter
    pub, pub_ok = _published_pairs()
    if not pub_ok:
        print("⚠ 已发布集合三源全读不到 ⇒ 本轮按「全未发布」判（结论只会更严，"
              "但已发布稿可能被误报超限）")
    rows = []
    for plat in TITLE_MAX:
        # 小红书 / B站的标题写在 `note.json`，头条与 B站另有 `meta.json`。
        # 改前只 glob `*/meta.json`，两个平台的标题一个都没扫到（2026-12-04）。
        pats = {
            "wechat": ["out/articles/*.html"],
            "toutiao": ["out/toutiao/*/meta.json", "out/toutiao/*/note.json"],
            "xhs": ["out/xhs/*/note.json", "out/xhs/*/meta.json"],
            "bilibili": ["out/bili/*/note.json", "out/bili/*/meta.json"],
        }.get(plat, ["drafts/newbatch/%s/*.md" % plat])
        for pat in pats:
            for p in glob.glob(os.path.join(ROOT, pat)):
                # json 要交给「目录」形态的读取分支，否则会被当纯文本扫 `# `
                src = os.path.dirname(p) if p.endswith(".json") else p
                t = title_of(src)
                rel = os.path.relpath(p, ROOT)
                if t and (plat, rel, t) not in rows:
                    rows.append((plat, rel, t))
    bad, debts, seen = [], [], set()
    for plat, rel, t in rows:
        # 目录产物（meta.json / note.json）的 case_id 在**目录名**上。
        # 改前这里只认 .html，json 形态一律留空串 ⇒ 头条/小红书/B站
        # 一条都对不上已发布集合，降级写了也等于没写（2026-12-04 补）。
        if rel.endswith(".json"):
            cid = os.path.basename(os.path.dirname(rel))
        else:
            cid = os.path.splitext(os.path.basename(rel))[0]
        # 已发布、以及「带口径旁注的历史遗留产物」都只提示不判红：
        # 后者是 #52 按用户批准保留没动的 13 篇（台账有记录、改标题会让
        # 已发表列表认亲错位）。新稿不会带旁注（生成器 `_clean_title_hook()`
        # 已修），所以这条豁免不会漏过新问题。
        legacy = bool(re.search(r"TrustMRR\s*(实时)?核对|（非订阅制", t))
        published = bool(cid) and ((plat, cid) in pub)
        if plat == "wechat" and legacy:
            published = True
        seen.add((plat, cid, t))
        if published:
            # 已发布稿的欠账统一由台账那一路出（台账才是线上真值）：
            # 这里再报一次，会把同一句算两条，61 条里一半是重复。
            continue
        blk = [x for x in scan_title(plat, t, published=False)
               if x["level"] == "block"]
        if blk:
            bad.append((plat, rel, t, blk))

    for plat, items in _published_titles().items():
        if plat not in TITLE_MAX:
            continue
        for cid, t in items:
            # 「尾字可疑」是给待发稿的提醒，对已发出的标题没有行动价值。
            fs = [x for x in scan_title(plat, t, published=True)
                  if x["level"] in ("block", "warn")
                  and x["rule"] != "标题尾字可疑"]
            if fs:
                debts.append((plat, cid, t, fs))

    print("产物标题 %d 条 ⇒ block %d 条；已发布台账欠账 %d 条"
          % (len(rows), len(bad), len(debts)))
    for plat, rel, t, fs in bad[:40]:
        print("  [block][%s] %s (%d 字) %s" % (plat, rel, len(t), t[:60]))
        for x in fs:
            print("      └ %s：%s" % (x["rule"], x["detail"][:90]))
    if debts:
        cnt = Counter(f["rule"] for _, _, _, fs in debts for f in fs)
        print("  已发布欠账（线上已发，改不动，仅留档）："
              + " / ".join("%s %d" % kv for kv in cnt.most_common()))
        dash = [d for d in debts if any(f["rule"] == "标题含破折号" for f in d[3])]
        for plat, cid, t, _ in dash:
            print("    [破折号][%s] %s  %s" % (plat, cid, t))
        rest = [d for d in debts if not any(f["rule"] == "标题含破折号" for f in d[3])]
        for plat, cid, t, fs in rest[:6]:
            print("    [%s][%s] %s (%d 字) %s"
                  % (fs[0]["rule"], plat, cid, len(t), t[:48]))
        if len(rest) > 6:
            print("    …另 %d 条同类欠账（历史稿，未逐条列出）" % (len(rest) - 6))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="发布前置守卫（只读体检）")
    ap.add_argument("--platform", choices=sorted(TITLE_MAX))
    ap.add_argument("--case")
    ap.add_argument("--file", help="产物路径；缺省按平台目录推")
    ap.add_argument("--scan-titles", action="store_true", help="全仓标题体检")
    a = ap.parse_args(argv)
    if a.scan_titles:
        return _scan_all_titles()
    if not (a.platform and a.case):
        ap.error("要 --platform + --case，或 --scan-titles")
    if a.file:
        pack = a.file if os.path.isabs(a.file) else os.path.join(ROOT, a.file)
    else:
        pack = ""
    res = audit(a.platform, a.case, pack or None)
    print("%s / %s" % (a.platform, a.case))
    total = 0
    for gate, fs in res.items():
        print("  %-13s %s" % (gate, "✓" if not fs else "%d 条" % len(fs)))
        for f in fs:
            total += 1 if f["level"] == "block" else 0
            print("     %s %-18s %s" % ("✗" if f["level"] == "block" else "⚠",
                                       f["rule"], f["detail"]))
    print("\nblock %d 条 ⇒ %s" % (total, "不许发" if total else "可发（仍有 warn 要人工看）"))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
