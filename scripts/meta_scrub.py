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
    (r"TrustMRR\s*从支付网关\s*API\s*直读[^。；\n]{0,40}", ""),
    (r"支付网关\s*API\s*直读快照（[^）]{0,30}）[^，。；\n]{0,30}", ""),
    (r"是当时值不是现值", ""),
    (r"这是快照，不是当前值[，。]?", ""),
    (r"数字都是带时点的快照", "数字以公开记录为准"),
    (r"记住那句老话：快照不是现值[^。]*。", ""),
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
    (r"支付网关\s*API\s*直读快照[^，。；\n]{0,40}", ""),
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
    r"[^。；\n]{0,60}?(?:是快照|不是现值|快照直读值)[^。；\n]{0,40}",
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


def scan(text):
    """返回命中证据串列表（去重、保序）。空列表 = 干净。"""
    clean, _ = _without_comments(text)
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
    before = work.split("\n")
    if is_html:
        for pat, rep in HTML_BLOCK_RULES:
            work = re.sub(pat, rep, work)
    for pat, rep in RULES:
        work = re.sub(pat, rep, work)
    # 兜底：逐行切掉仍带红线词的从句（保留同一句里的数字/判断）。
    lines = work.split("\n")
    for i, line in enumerate(lines):
        if not SCAN_PAT.search(line):
            continue
        new_line = line
        for rx in TAIL_RE:
            new_line = rx.sub("", new_line)
        new_line = re.sub(r"[，,]\s*[，,]", "，", new_line)
        new_line = re.sub(r"^[，,；;]\s*", "", new_line)
        lines[i] = new_line
    # 连号标点收口：**只动被本模块改过的行**（行数不变时按行比对，行数变了就全量收口），
    # 不去碰原文里本来就有的写法。
    if len(lines) == len(before):
        for i, line in enumerate(lines):
            if line != before[i]:
                lines[i] = _collapse_punct(line)
    else:
        lines = [_collapse_punct(x) for x in lines]
    work = "\n".join(lines)
    return _restore(work, holds), hits


if __name__ == "__main__":
    # CLI：对 drafts/ 未发布草稿批量改（--apply 才写盘）。已发布 out/ 不动。
    import argparse
    import difflib
    import os
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="落地写盘（默认只 dry-run）")
    a = ap.parse_args()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    drafts = os.path.join(root, "drafts")
    changed = []
    for dp, dns, fns in os.walk(drafts):
        for fn in fns:
            if not fn.endswith((".md", ".html", ".json")):
                continue
            fp = os.path.join(dp, fn)
            try:
                old = open(fp, encoding="utf-8").read()
            except Exception:
                continue
            new, _h = scrub(old, is_html=fp.endswith(".html"))
            if new != old:
                changed.append((os.path.relpath(fp, root), old, new))
    print("drafts/ 命中文件:", len(changed), "(out/ 发布产物按用户要求不动)")
    for rel, old, new in changed:
        print("\n###", rel)
        for line in list(difflib.unified_diff(old.split("\n"), new.split("\n"), lineterm=""))[:10]:
            print("   ", line[:170])
        if a.apply:
            with open(os.path.join(root, rel), "w", encoding="utf-8", newline="") as f:
                f.write(new)
    print("\n" + ("已落地写盘: %d 个文件" % len(changed) if a.apply else "[dry-run] 未写盘"))
