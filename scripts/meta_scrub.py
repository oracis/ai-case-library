#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「快照 / 不是现值 / 支付网关直读 / verification」元叙述的**单一判据源 + 改写源**。

2026-12-13 用户红线：
  · 「数字是带时点的快照，不是现值 —— 这句话，不要出现在任何文章里」；
  · 「到 YYYY-MM-DD 的快照时点，支付网关直读数据为……是快照而不是现值」及类似句；
  · 「已经发布的就不管了」；
  · 「以后新生成文稿和正式发布的时候，判断一下，不要这个。做个闸。碰见就修改掉」。

据此本模块提供两个纯函数：
  · `scan(text)`      → 命中列表（判据，供闸/验收/日志用）；
  · `scrub(text)`     → 确定性改写后的文本 + 命中数（**碰见就改掉**，不拒绝发布）。

🧩 单一源：生成侧（gen_thick.assemble 后）与发布侧（publish_one 落盘前）都调这里，
   不各写一套正则。用途不同但判据同源——改规则只改这一个文件。

原则：只删/改**元叙述措辞**，保留全部数字、事实、判断与列表结构；不碰 HTML 注释
（来源放注释是允许的，沿用 MEMORY #30）。
"""
import re

# (正则, 替换)。顺序敏感：整段/整句在前，短语在后；含数字的用反向引用原样带回。
RULES = [
    # ── 整段/整句（纯元叙述，删掉）──
    (r"数据时点：以下数字为\s*\d{4}[-年]\d{1,2}[-月]\d{1,2}[日]?\s*支付网关快照，是快照不是现值。[ \t]*", ""),
    (r"数据是\s*\d{4}[-年]\d{1,2}[-月]\d{1,2}[日]?\s*的快照，不是现值。[ \t]*", ""),
    (r"这是快照，不是现值。[ \t]*", ""),
    (r"这是快照不是现值[，。][ \t]*", ""),
    (r"所有收入数据来自[^。：\n]{0,160}?(?:是快照而不是现值|是快照不是现值)[：:][ \t]*", ""),
    (r"上面这些数字都是\s*\d{4}-\d{2}-\d{2}\s*的快照，不是当前实时值，收入是快照不是现值。[ \t]*", ""),
    (r"文中数字来自支付网关直读快照，时点\s*\d{4}-\d{2}-\d{2}，快照不是现值。[ \t]*", ""),
    # ── 模板 closing 变体（保留「回源核对」的实用建议）──
    (r"([^\n。；]{1,40}?)的数字是带时点的快照，不是现值；要引用最好回源核一遍。",
     r"\1的数字以公开记录为准；要引用最好回源核一遍。"),
    (r"这些都是带时点的快照，不是现值；要引用最好回源核一遍。",
     r"这些数字以公开记录为准；要引用最好回源核一遍。"),
    (r"([^\n。；]{1,40}?)的数字是快照，引用带时点。",
     r"\1的数字以公开记录为准，引用前建议核对。"),
    (r"以上是公开形态能支撑的架构分析；数字是带时点的快照，不是现值。",
     r"以上是公开形态能支撑的架构分析。"),
    (r"公开数字是带时点的快照：([\d,]+)\s*个付费订阅来自\s*(\d{4}-\d{2}-\d{2})\s*同步的那次快照，是当时值不是现值。",
     r"公开数字：\1 个付费订阅来自 \2 同步的记录。"),
    # ── 句中短语（去掉元叙述，保留数字/判断）──
    (r"(?:核验方式|verification)\s*[:：]?\s*verification\s*=\s*\w+", ""),
    (r"[，,]?\s*核验方式\s*verification\s*=\s*\w+", ""),
    (r"数据快照时点为\s*\d{4}-\d{2}-\d{2}", ""),
    # 整对括号包住来源说明时连左括号一起吃（允许内层 (API key) 嵌套），否则留下「（。」
    (r"[（(]\s*TrustMRR\s*从支付网关\s*API\s*直读"
     r"(?:[^。；\n()]|（[^。；\n）]*）|\([^。；\n)]*\)){0,60}[）)]\s*", ""),
    (r"TrustMRR\s*从支付网关\s*API\s*直读[^。；\n）)]{0,40}", ""),
    # 删「…的支付网关 API 直读快照（…）」时连前置「的」一起吃，否则留下「TrustMRR 的，」
    (r"\s*(?:的|来自)\s*支付网关\s*API\s*直读快照（[^）]{0,30}）[^，。；\n]{0,30}", ""),
    (r"是当时值不是现值", ""),
    (r"这是快照，不是当前值[，。]?", ""),
    (r"数字都是带时点的快照", "数字以公开记录为准"),
    (r"[，,]?\s*记住那句老话：快照不是现值[^。]*。", "。"),
    (r"到\s*\d{4}-\d{2}-\d{2}\s*的快照时点[，,]?", ""),
    (r"到快照时点，", ""),
    (r"（verification\s*=\s*\w+）", ""),
    (r"\(verification\s*=\s*\w+\)", ""),
    (r"verification\s*=\s*\w+", ""),
    (r"支付网关\s*API\s*直读的", ""),
    (r"支付网关直读的", ""),
    (r"来自支付网关\s*API\s*直读(?:的)?", "来自公开记录"),
    (r"来自支付网关直读(?:的)?", "来自公开记录"),
    (r"支付网关\s*(?:API\s*)?直读[^，。；\n]{0,12}(?:数据|数字|收入)[^，。；\n]{0,12}(?:为|是)[:：]?", ""),
    (r"，是快照而不是现值", ""),
    (r"，是快照不是现值", ""),
    (r"；快照不是现值", ""),
    (r"，快照不是现值", ""),
    (r"是快照不是现值", ""),
    (r"数字是带时点的快照，不是现值", "数字以公开记录为准"),
    # ── 末批：存量草稿里散落的来源句形态 ──
    (r"数字是抓取日的快照，会随时间变动，不是现值。", ""),
    (r"到快照时点累计收入", "累计收入"),
    (r"（\d{4}-\d{2}-\d{2}\s*快照[，,]\s*支付网关\s*API\s*直读）", ""),
    (r"「支付网关直读收入」的产品库", "「公开收入」的产品库"),
    (r"([^\n。；]{1,40}?)的(团队数|数字|收入|金额|规模)是快照，引用带时点。",
     r"\1的\2以公开记录为准，引用前建议核对。"),
    (r"（截至\s*\d{4}-\d{2}-\d{2}\s*的快照[，,]\s*从\s*\w+\s*支付记录直读）", ""),
    (r"这些是快照，不是现值[；。]", ""),
    (r"这些是快照不是现值[；。]", ""),
    (r"从开始到快照时点的累加", "从开始到记录时点的累加"),
    (r"\s*(?:的|来自)\s*支付网关\s*API\s*直读快照[^，。；\n]{0,40}", ""),
    (r"所有金额均为\s*\d{4}-\d{2}-\d{2}\s*支付网关直读快照。", ""),
    (r"数字都是快照，引用前回源核一遍。", "数字以公开记录为准，引用前回源核一遍。"),
    (r"到\s*\d{4}-\d{2}-\d{2}\s*快照时点[，,]?", ""),
    (r"（[^）]{0,10}(?:TrustMRR|Stripe|Polar)?[^）]{0,10}从?支付网关\s*(?:API\s*)?直读[^）]{0,30}）", ""),
    (r"（支付网关\s*(?:API\s*)?直读[^）]{0,30}）", ""),
    (r"支付网关\s*(?:API\s*)?直读", "公开记录"),
]

# 兜底从句切除：这些分句本身就是来源断言，整段删掉不影响事实/数字。
# 用非贪婪匹配到分句结尾标点，句首/句中都吃。
TAIL_CLAUSES = [
    r"[^。；\n]{0,40}?(?:这些数字|上面这些数字|所有金额|收入数字|数字)[^。；\n]{0,20}?"
    r"(?:来自|均为|为)[^。；\n]{0,40}?(?:支付网关|支付记录)\s*(?:API\s*)?直读[^。；\n]{0,30}",
    # 前缀只允许「完整日期」形式的数字，不允许跨指标数字/货币符号，
    # 避免把「$25,707 是快照，不是承诺」整句吞掉丢数字；日期从句仍按原口径整删
    r"(?:(?:\d{4}-\d{1,2}-\d{1,2})|(?!\d|[$¥€£])[^。；\n]){0,60}?"
    r"(?:是快照|不是现值|快照直读值)[^。；\n]{0,40}",
    r"[^。；\n]{0,60}?到\s*\d{4}-\d{2}-\d{2}\s*的快照时点[^。；\n]{0,40}",
    r"[^。；\n]{0,40}?(?:支付网关|支付记录)\s*(?:API\s*)?直读快照[^。；\n]{0,40}",
    r"[^。；\n]{0,40}?数据是\s*\d{4}-\d{2}-\d{2}\s*的支付网关快照[^。；\n]{0,30}",
]
TAIL_RE = [re.compile(p) for p in TAIL_CLAUSES]

# HTML 里整段元叙述 <p> 整段删（注意不碰 <!-- --> 注释）
HTML_BLOCK_RULES = [
    (r"<p[^>]*>[^<]{0,300}?(?:快照时点|是快照不是现值|是快照而不是现值)[^<]{0,300}?</p>", ""),
]

# 判据（判"要不要改"）：涵盖了上面所有替换形式的共同信号。
# 与 gen_thick.HARD_RED 相比多覆盖存量变体；两者最终都收敛到本模块的 scrub。
SCAN_PAT = re.compile(
    r"(?:到\s*\d{4}-\d{2}-\d{2}\s*的?快照时点|数据快照时点|不是现值|是快照|快照不是|"
    r"verification\s*=|支付网关\s*(?:API\s*)?直读|带时点的快照|"
    r"支付记录\s*(?:API\s*)?直读|快照直读值)", re.I)


# ── 删除后留下的连号标点（2026-12-19 用户点名「双句号病句」单独修）──
# 根因：RULES / TAIL_CLAUSES 是「整句/整从句删除」，被删文本两侧的标点会贴到一起，
# 产出「第一个坑是时点。。收入每天都在动」「来自公开记录，。」这类读不通的病句
# （2026-12-19 全库 scrub 预览命中 12 处）。这里统一收口成一个标点。
# 只收 全角句读 {。，；：}，**不碰** ？！……、ASCII 标点、代码/表格分隔符。
_PUNCT_RUN = re.compile(r"[。，；：](?:[ \t]*[。，；：])+")
# 删掉句末从句后残留的句尾孤立连接符（如「本文不预测现值和未来走势，」）
_TAIL_JUNK = re.compile(r"[，,、；;\-—]+\s*$")
# 收口时保留哪一个：句末 > 分号 > 冒号 > 逗号（保留语义更强的那个）。
_PUNCT_PRIORITY = "。；：，"


def _collapse_punct(text):
    """把删除后贴在一起的连号标点收成一个（保留优先级最高的那个）。"""
    def pick(m):
        run = m.group(0)
        for ch in _PUNCT_PRIORITY:
            if ch in run:
                return ch
        return run[0]
    return _PUNCT_RUN.sub(pick, text)


def _without_comments(text):
    """把 HTML 注释占位，避免注释里的来源句被当正文改（来源放注释是允许的）。"""
    holds = []

    def hold(m):
        holds.append(m.group(0))
        return "\x00%d\x00" % (len(holds) - 1)

    return re.sub(r"<!--.*?-->", hold, text or "", flags=re.S), holds


def _restore(text, holds):
    for i, h in enumerate(holds):
        text = text.replace("\x00%d\x00" % i, h)
    return text


def mask_code(text, html=False):
    """检测侧单一源：把围栏/行内代码（html=True 含 <code>）换成占位符，只留可扫描文案。"""
    return protect_code(text or "", html=html)[0]


def scan(text, html=False):
    """返回命中证据串列表（去重、保序）。空列表 = 干净；跳过注释与代码。"""
    clean, _ = _without_comments(text)
    clean = mask_code(clean, html=html)
    out = []
    for m in SCAN_PAT.finditer(clean):
        if m.group(0) not in out:
            out.append(m.group(0))
    return out


def scrub(text, is_html=False):
    """确定性改写：返回 (clean_text, hit_count)。碰见就改掉，不拒绝。

    注释里的来源句保留（先占位后还原）。命中数按 scan() 的口径计。
    """
    hits = len(scan(text))
    if not hits:
        return text, 0
    work, holds = _without_comments(text)
    # 代码保护单一源：围栏/行内代码（及 HTML <code>）内的注释与字符串不是文案，
    # 不参与红线改写；保护在注释占位之后、还原在注释还原之前，两个 sentinel 互不冲突。
    work, code_holds = protect_code(work, html=is_html)
    before = work.split("\n")
    if is_html:
        # 整段 <p> 只在「不含指标数字」时才删；含数字的段落交给后续 RULES
        # 定向删元叙述短语，避免整段带走 MRR / 收入等事实数字（2026-12-23）。
        for pat, rep in HTML_BLOCK_RULES:
            def _keep_metric_p(m, _pat=pat, _rep=rep):
                block = m.group(0)
                return block if _METRIC_NUM.search(block) else re.sub(_pat, _rep, block)
            work = re.sub(pat, _keep_metric_p, work)
    for pat, rep in RULES:
        work = re.sub(pat, rep, work)
    # 兜底：逐行切掉仍带红线词的从句（保留同一句里的数字/判断）。
    lines = work.split("\n")
    for i, line in enumerate(lines):
        if not SCAN_PAT.search(line):
            continue
        new_line = line
        for rx in TAIL_RE:
            cand = rx.sub("", new_line)
            if _METRIC_NUM.findall(cand) == _METRIC_NUM.findall(new_line):
                new_line = cand
                continue
            # 兜底从句跨过「6 千个订阅」等数字+单位时，不许整段吞；
            # 只删其中「带红线词且不含指标数字」的子从句（保数字 + 红线归零）。
            def _drop_red_clauses(m, _rx=rx):
                kept = []
                for part in re.split(r"(?<=[，,；;])", m.group(0)):
                    if SCAN_PAT.search(part) and not _METRIC_NUM.search(part):
                        continue
                    kept.append(part)
                return "".join(kept)
            cand2 = rx.sub(_drop_red_clauses, new_line)
            if _METRIC_NUM.findall(cand2) == _METRIC_NUM.findall(new_line):
                new_line = cand2
        new_line = re.sub(r"[，,]\s*[，,]", "，", new_line)
        new_line = re.sub(r"^[，,；;]\s*", "", new_line)
        lines[i] = new_line
    # 连号标点收口：**只动被本模块改过的行**（行数不变时按行比对，行数变了就全量收口），
    # 不去碰原文里本来就有的写法。
    if len(lines) == len(before):
        for i, line in enumerate(lines):
            if line != before[i]:
                lines[i] = _TAIL_JUNK.sub("", _collapse_punct(line))
    else:
        lines = [_TAIL_JUNK.sub("", _collapse_punct(x)) for x in lines]
    work = "\n".join(lines)
    return _restore(restore_code(work, code_holds), holds), hits


# ── 2026-12-23 批量 scrub 排除范围（红线 #13 读函数不许写盘 / #35 已发布的不管）──
# 事故：把 publish_one.run_gates 当只读探测扫候选闸时，_scrub_pack_before_publish
# 顺手改写了 5 份已发布 out/articles/*.html，留下「（。」破损。以下单一源守门。
import json  # noqa: E402
import os    # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FORBIDDEN_DIRS = ("data", "docs", ".selftest_backup", ".git", "tmp")
_ALLOWED_ROOTS = ("drafts", "out")
# 指标数字（不含日期/CSS）：删除元叙述不许动这些数字。
# 2026-12-23 扩展口径：原仅金额/户/个订阅/%，现补倍数 x/倍、活跃订阅/用户/付费用户、
# 其它币种与简写 K/M/B，以及人/家/款/档/次等业务计数单位、中文量级「千」与裸容量 GB/MB/TB。
_METRIC_NUM = re.compile(
    r"(?:[$¥€£]\s*\d[\d,\.]*(?:\s*(?:[KMB]|GB|MB|TB))?"
    r"|\d[\d,\.]*\s*(?:美元|万|亿|千|元|MRR|ARR|户|个?活跃订阅|个?订阅|个?付费用户"
    r"|位?用户|人|家|款|档|次|倍|x|X|GB|MB|TB|K|M|B|USD|CNY|RMB|EUR|%)"
    r"|(?<!\d)\d{1,3}(?:,\d{3})+(?!\d))")

# 金额检测单一源（2026-12-23 第 3 档）：只认「钱」，不把「262 个活跃订阅」
# 「100 万用户」「5 万个招聘页」「5GB」等规模/容量误判成标题带金额。
# 收入词/月入等语境由各检测脚本按需叠加，不进本判据。
_MONEY_UNIT = r"(?:美元|美金|美刀|块钱|元(?!素|数据)|人民币|USD|CNY|RMB|EUR|GBP)"
_MONEY_SCALE = r"(?:[KMB]|万|亿|千)"
MONEY_DETECT = re.compile(
    r"(?:"
    r"\\?[$¥€£￥]\s*\d[\d,\.]*(?:\s*" + _MONEY_SCALE + r")?(?![A-Za-z])"
    r"|\d[\d,\.]*\s*(?:" + _MONEY_SCALE + r"\s*)?" + _MONEY_UNIT + r"(?![A-Za-z])"
    r"|\b(?:USD|CNY|RMB|EUR|GBP)\s*\d[\d,\.]*(?:\s*" + _MONEY_SCALE + r")?\b"
    r"|\d[\d,\.]*\s*(?:" + _MONEY_SCALE + r"\s*)?(?:MRR|ARR)\b"
    r"|\b(?:MRR|ARR)\s*(?:\\?[$¥€£￥]\s*)?\d[\d,\.]*(?:\s*" + _MONEY_SCALE + r")?\b"
    r"|(?:百万|千万|十万|亿)\s*(?:年薪|美元|美金|元)"
    r"|(?:几|数|十几|几十|上百|上千)\s*[百万千亿]?\s*(?:美元|美金|元|刀)"
    r")", re.I)
_DANGLING_BRACKET = re.compile(r"[（(]\s*[。，；：]")
_PUNCT_RUN_CHECK = re.compile(r"[。，；：][ \t]*[。，；：]")
# 删掉「支付网关 API 直读快照」等名词短语后残留的助词/介词+标点，如「来自 TrustMRR 的，方式是…」；
# 「的，」只限英文/数字品牌名后（如 `TrustMRR 的，`），避免误伤「数字是真的，但…」这类正常中文。
_DANGLING_PARTICLE = re.compile(r"(?:[A-Za-z][\w.\-]*\s*的|来自|由|通过|从|为)\s*[，,；;。]")


def _published_case_ids():
    """已发布 case 真值：data/ledger.db（只读）+ data/*_published.json。"""
    ids = set()
    db = os.path.join(ROOT, "data", "ledger.db")
    if os.path.isfile(db):
        import sqlite3
        uri = "file:%s?mode=ro" % db.replace("\\", "/")
        try:
            con = sqlite3.connect(uri, uri=True)
        except sqlite3.OperationalError:
            con = sqlite3.connect(db)
        try:
            for (cid,) in con.execute(
                    "select distinct case_id from platform_posts where state='published'"):
                if cid:
                    ids.add(str(cid))
        except sqlite3.DatabaseError:
            pass
        finally:
            con.close()
    data = os.path.join(ROOT, "data")
    if os.path.isdir(data):
        for fn in os.listdir(data):
            if not fn.endswith("_published.json"):
                continue
            try:
                d = json.load(open(os.path.join(data, fn), encoding="utf-8"))
            except Exception:
                continue
            if isinstance(d, dict):
                ids.update(str(k) for k in d.keys())
            elif isinstance(d, list):
                for x in d:
                    if isinstance(x, dict) and x.get("id"):
                        ids.add(str(x["id"]))
    return ids


def _committed_out_artifacts():
    """git 已入库的 out/ 产物集合（保守保护，**不是**已发布真值）。

    已发布真值只有 `_published_case_ids()`（ledger.db + *_published.json）。
    本集合仅用于「宁可跳过、不写盘」的保守保护：包含反向样本区等
    已入库但从未发布的产物（如 2026-10-26 `3640f3b` 批量入库的
    ai-cover-music-video / dope-data / fit-it-on / flowy），
    不能据此补 published 台账。
    """
    try:
        import subprocess
        s = subprocess.check_output(
            ["git", "ls-files", "out/"], cwd=ROOT, stderr=subprocess.DEVNULL)
        return set(x.replace("\\", "/") for x in s.decode("utf-8", "replace").splitlines() if x)
    except Exception:
        return set()


# 平台变体后缀：drafts/deep/<case>-bili2.md 等改写稿按真实 case 查已发布真值。
# 仅当剥壳后的名字确实存在于 cases.json 才剥，避免误伤以这些词结尾的真实 case_id。
_PLATFORM_VARIANT = re.compile(
    r"-(bili2|bilibili2|bili|bilibili|b2|xhs|xiaohongshu|zhihu|toutiao|csdn"
    r"|cnblogs|aliyun|tencentcloud|wechat)$")
_KNOWN_CASE_IDS = None


def _known_case_ids():
    """cases.json 中的真实 case_id 集合（进程内缓存，只读）。"""
    global _KNOWN_CASE_IDS
    if _KNOWN_CASE_IDS is None:
        p = os.path.join(ROOT, "data", "cases.json")
        try:
            d = json.load(open(p, encoding="utf-8"))
            if isinstance(d, list):
                _KNOWN_CASE_IDS = set(
                    str(x.get("id")) for x in d if isinstance(x, dict) and x.get("id"))
            elif isinstance(d, dict):
                _KNOWN_CASE_IDS = set(str(k) for k in d.keys())
            else:
                _KNOWN_CASE_IDS = set()
        except Exception:
            _KNOWN_CASE_IDS = set()
    return _KNOWN_CASE_IDS


def _strip_platform_variant(name):
    """剥掉已知平台变体后缀；剥后不在 cases.json 则保留原名。"""
    m = _PLATFORM_VARIANT.search(name)
    if not m:
        return name
    base = name[:m.start()]
    return base if base in _known_case_ids() else name


def case_of_path(path):
    """从产物路径推断真实 case_id；推不出返回空串。

    对 `drafts/deep/<case>-bili2.md` 这类平台变体稿，先剥平台后缀再返回真实
    case_id，让 `_published_case_ids()` 能按台账真值命中（红线 #35）。
    """
    try:
        rel = os.path.relpath(os.path.abspath(path), ROOT).replace("\\", "/")
    except ValueError:
        return ""
    parts = rel.split("/")
    stem = os.path.splitext(parts[-1])[0]
    if parts[0] == "out" and len(parts) >= 3:
        if parts[1] == "articles":
            s = stem[:-6] if stem.endswith("-cover") else stem
            return _strip_platform_variant(s)
        return _strip_platform_variant(parts[2])
    if parts[0] == "drafts" and len(parts) >= 2:
        return _strip_platform_variant(stem)
    return ""


def scrub_target_allowed(path, case=None, pending=False, published_ids=None):
    """判断某文件是否允许 scrub 写盘，返回 (ok, reason)。

    规则（2026-12-23 用户确认，12-23 修正措辞）：
      1. 白名单目录：仓库内只允许 drafts/ 与「本次待发 pack」的 out/；
         data/、docs/、.selftest_backup/、.git/、tmp/ 一律禁写；
      2. 已发布真值优先于路径：case 已在 ledger.db / *_published.json 中 published ⇒ 硬跳过；
      3. out/ 产物区默认只读，仅显式 pending=True 且既未发布、也未 git 入库才放行；
         已 git 入库产物（含未发布样本）按保守原则跳过，此判据**不代表已发布**；
      4. 仓库外路径（单测临时目录）仅受第 2 条约束。
    """
    ap = os.path.abspath(path)
    cid = str(case or "") or case_of_path(ap)
    if cid:
        pub = _published_case_ids() if published_ids is None else published_ids
        if cid in pub:
            return False, "case %s 已发布，按红线 #35 不管" % cid
    try:
        rel = os.path.relpath(ap, ROOT).replace("\\", "/")
        in_root = os.path.commonpath([ROOT, ap]) == ROOT
    except ValueError:
        in_root = False
        rel = ""
    if not in_root:
        return True, ""
    parts = rel.split("/")
    head = parts[0]
    if head in _FORBIDDEN_DIRS:
        return False, "禁写目录 %s/" % head
    if head not in _ALLOWED_ROOTS:
        return False, "仅允许 drafts/ 或本次待发 out/，不是 %s/" % head
    if head == "out":
        if not pending:
            return False, "out/ 产物区默认只读（本次待发需显式 pending）"
        if rel in _committed_out_artifacts():
            return False, "out/ 已入库产物保守跳过（非已发布真值）"
    return True, ""


# ── 2026-12-23 通用短文本改写破损守卫（标题/摘要/裁剪/占位共用单一源）──
# 短文本改写（截断、剥占位、剔金额、裁摘要）同样会留下孤立标点/残句助词；
# 与正文 scrub 共用同一套「新增破损」判据，只是裁剪类允许数字丢失。
_TAIL_JUNK_CHECK = re.compile(r"[，,、：:；;·\-—]+$")
_ASCII_DANGLING_TAIL = re.compile(
    r"(?i)\s+(?:to|into|and|with|for|of|the|a|an|in|on|by|at|from|or|as|that|is|are|your|our)$")
_DAMAGE_CHECKS = (
    (_DANGLING_BRACKET, "出现孤立左括号（如「（。」）"),
    (_PUNCT_RUN_CHECK, "新增连号标点"),
    (_DANGLING_PARTICLE, "出现残句助词（如「的，」「来自，」）"),
    (_TAIL_JUNK_CHECK, "出现句尾孤立连接符"),
    (_ASCII_DANGLING_TAIL, "出现英文悬空虚词"),
)


def damage_signals(text):
    """只读体检：返回文本自身带有的破损形态标签（不做前后对比）。"""
    t = text or ""
    return [label for pat, label in _DAMAGE_CHECKS if pat.search(t)]


def text_edit_safe(old, new, *, allow_number_loss=False):
    """任意文本改写后破损守卫：只拦「本次新增」的破损，原文自带不误伤。

    返回 (ok, reason)。`allow_number_loss=True` 用于主动裁剪/去金额类
    （丢数字是预期行为）；正文 scrub 保持 False，锁死指标数字不丢。
    """
    if not allow_number_loss and _METRIC_NUM.findall(old) != _METRIC_NUM.findall(new):
        return False, "指标数字丢失"
    for pat, label in _DAMAGE_CHECKS:
        if len(pat.findall(new)) > len(pat.findall(old)):
            return False, label
    return True, ""


def safe_text_edit(old, edit, *, allow_number_loss=False):
    """执行 edit(old) 并过 text_edit_safe；破损即回退原文。返回 (new, reason)。"""
    new = edit(old)
    if new == old:
        return old, ""
    ok, reason = text_edit_safe(old, new, allow_number_loss=allow_number_loss)
    return (new, "") if ok else (old, reason)


def safe_clip_text(old, cand, *, punctuation="，,、；;：:",
                   trailing="，,、；;：: 的地得—-–"):
    """裁剪结果过破损守卫；破损就逐步退到上一个分句/干净前缀（标题/摘要共用）。

    只拦「本次裁剪新增」的破损，原文自带不误伤；裁剪允许丢数字。
    """
    t = cand
    for _ in range(64):
        if not t or text_edit_safe(old, t, allow_number_loss=True)[0]:
            return t
        pos = max(t.rfind(x) for x in punctuation)
        nxt = (t[:pos].rstrip(trailing) if pos >= 8
               else t[:-1].rstrip(trailing)).rstrip("（(")
        if nxt == t:
            return ""
        t = nxt
    return ""


def scrub_result_safe(old, new):
    """写盘前破损守卫：指标数字不丢、不新增孤立左括号/连号标点/残句助词等。返回 (ok, reason)。"""
    return text_edit_safe(old, new)


def scrub_file(path, case=None, pending=False, apply=True, published_ids=None):
    """统一写盘入口：范围守门 + 确定性改写 + 破损守卫。返回 (new_text_or_None, hits, reason)。"""
    ok, reason = scrub_target_allowed(
        path, case=case, pending=pending, published_ids=published_ids)
    if not ok:
        return None, 0, reason
    try:
        old = open(path, encoding="utf-8").read()
    except OSError as e:
        return None, 0, "读失败: %s" % e
    new, hits = scrub(old, is_html=path.lower().endswith((".html", ".htm")))
    if new == old:
        return old, 0, ""
    safe, reason = scrub_result_safe(old, new)
    if not safe:
        return None, 0, reason
    if apply:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(new)
    return new, hits, ""


# ---------------------------------------------------------------- 去金额 token（单一源）
# 标题/封面去金额共用：只清金额 token，不碰业务计数（262 个活跃订阅、45 户、1.70x）。
# 2026-12-23 修：① 补中文量级（亿美元/万美金）、简写+币种（10K 美元）、币种代码前置（USD 500）；
# ② 简写 K/M/B 后加 (?![A-Za-z])，防把 `$5,014 MRR` 的 M 当百万一起吃成「RR」。
_MONEY_TOKEN_RULES = (
    (r"[¥€£$]\s*\d[\d,.]*(?:\s*(?:[KkMmB](?![A-Za-z])|万亿|万|亿))?", ""),
    (r"\d[\d,.]*\s*(?:万亿美元|万亿美金|亿美元|亿美金|亿元|万美元|万美金|万欧元|万元"
     r"|美金|美元|英镑|欧元|欧|人民币|元)(?![A-Za-z0-9])", ""),
    (r"\d[\d,.]*\s*[KkMmB]\s*(?:美元|美金|USD|CNY|RMB|EUR)(?![A-Za-z])", ""),
    (r"(?:USD|CNY|RMB|EUR)\s*\d[\d,.]*(?:\s*[KkMmB])?(?![A-Za-z])", ""),
    (r"(?<![A-Za-z0-9])\d[\d,.]*\s*(?:MRR|ARR)(?![A-Za-z])", ""),
)
_MONEY_TOKEN_RE = tuple((re.compile(p), q) for p, q in _MONEY_TOKEN_RULES)


def strip_money_tokens(s, html=False):
    """清掉标题/封面里的金额 token（单一源，保留非金额业务数字与产品品牌名，跳过代码）。"""
    if not s:
        return s
    body, keep = protect_code(s, html=html)
    for pat, rep in _MONEY_TOKEN_RE:
        body = pat.sub(rep, body)
    return restore_code(body, keep)


# ---------------------------------------------------------------- 金额改写（$N → N 美元）单一源
# 2026-12-23 修：区间金额（`$1.3-1.5M` / `$280-300K` / `$99–199`）旧正则只转前半段，
# 后半段的 `$` 与简写单位被吞成「1.3 美元-1.5M」病句。区间作为一次整体匹配，
# 单值分支原样保留；单位后 (?![A-Za-z0-9]) 防把 `$5,014 MRR` 的 M 当百万吃成「RR」。
# group(1) 仍是左端数字，兼容 katex_money_fix.scan_file() / publish_one._gate_katex。
MONEY_REWRITE_RE = re.compile(
    r"\\?\$(?=\d)"
    r"(\d[\d,]*(?:\.\d+)?)\s*(?:([万亿])|([KMB]))?"
    r"(?:\s*([-~–—])\s*\\?\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:([万亿])|([KMB]))?)?"
    r"(?![A-Za-z0-9])")

# 代码保护单一源：围栏/行内代码里的 `$1`（SQL 占位符）、`$HOME` 不是钱，不参与金额改写。
FENCE_RE = re.compile(r"```.*?```", re.S)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
CODE_SENTINEL = "\x00CODE%d\x00"


# 只保护 <code>：本项目 <pre> 有两种用法——公众号 teardown 的代码块内容全在 <code> 里，
# 而小红书 out/xhs/index.html 用裸 <pre> 包裹普通正文排版；若一并保护会漏洗正文红线。
_HTML_CODE_RE = re.compile(r"<code\b[^>]*>.*?</code>", re.S | re.I)


def protect_code(text, html=False):
    """把围栏/行内代码（html=True 时含 <code>）换成占位符，返回 (保护后文本, 原文列表)。"""
    keep = []

    def stash(m):
        keep.append(m.group(0))
        return CODE_SENTINEL % (len(keep) - 1)

    if html:
        text = _HTML_CODE_RE.sub(stash, text)
    text = FENCE_RE.sub(stash, text)
    text = INLINE_CODE_RE.sub(stash, text)
    return text, keep


def restore_code(text, keep):
    """按 protect_code 的占位符顺序还原代码原文。"""
    for i, s in enumerate(keep):
        text = text.replace(CODE_SENTINEL % i, s)
    return text


def money_rewrite_rep(m):
    """把 `$N` / `$A-B[KMB]` 整体改写成「N 美元」/「A-B[KMB] 美元」。"""
    num, cn, en, sep, num2, cn2, en2 = m.groups()
    if sep is None:
        if cn:
            return "%s %s美元" % (num, cn)
        if en:
            return "%s%s 美元" % (num, en)
        return "%s 美元" % num
    left_unit = cn or en or ""
    right_unit = cn2 or en2 or ""
    # 两端同量级时单位只写一次贴右端；不同量级时左端也显式保留
    if left_unit and (not right_unit or left_unit != right_unit):
        left = "%s %s" % (num, cn) if cn else num + en
    else:
        left = num
    if cn2:
        right = "%s %s美元" % (num2, cn2)
    elif en2:
        right = "%s%s 美元" % (num2, en2)
    else:
        right = "%s 美元" % num2
    return "%s%s%s" % (left, sep, right)


def money_rewrite(text):
    """`$N` → `N 美元`（含区间金额），跳过围栏/行内代码。返回 (新文本, 替换次数)。"""
    body, keep = protect_code(text)
    n = sum(1 for _ in MONEY_REWRITE_RE.finditer(body))
    body = MONEY_REWRITE_RE.sub(money_rewrite_rep, body)
    return restore_code(body, keep), n


if __name__ == "__main__":
    # CLI：对 drafts/ 未发布草稿批量改（--apply 才写盘）。out/ 产物区不动。
    import argparse
    import difflib
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="落地写盘（默认只 dry-run）")
    a = ap.parse_args()
    drafts = os.path.join(ROOT, "drafts")
    pub = _published_case_ids()
    changed = []
    skipped = []
    for dp, dns, fns in os.walk(drafts):
        for fn in fns:
            if not fn.endswith((".md", ".html", ".json")):
                continue
            fp = os.path.join(dp, fn)
            new, hits, reason = scrub_file(
                fp, pending=False, apply=a.apply, published_ids=pub)
            if new is None:
                if reason:
                    skipped.append((os.path.relpath(fp, ROOT), reason))
                continue
            old = open(fp, encoding="utf-8").read()
            if new != old:
                changed.append((os.path.relpath(fp, ROOT), old, new))
    print("drafts/ 命中文件:", len(changed), "跳过:", len(skipped),
          "(out/ 产物区不在批量清理范围)")
    for rel, old, new in changed:
        print("\n###", rel)
        for line in list(difflib.unified_diff(old.split("\n"), new.split("\n"), lineterm=""))[:10]:
            print("   ", line[:170])
    print("\n" + ("已落地写盘: %d 个文件" % len(changed) if a.apply else "[dry-run] 未写盘"))
