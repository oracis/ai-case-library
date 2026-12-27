#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 data/cases.json 生成各文本平台适配的草稿 markdown。

用法：
    python -X utf8 scripts/gen_platform_md.py --ids chessigma,cod-dex \
        --platforms zhihu,cnblogs,csdn,aliyun,tencentcloud
    python -X utf8 scripts/gen_platform_md.py --tone-report

落盘到 drafts/newbatch/<platform>/<slug>.md，只写缺的（除非 --overwrite）。

🚨 2026-12-13 两轮改写（用户：「生成器输出只有 600 字」→「没精力写稿，
   调用大模型自动扩充到厚稿，人工不参与」）：
  1. 初版加薄稿闸：纯数据驱动输出中位数 708 字、无一过 2000，薄稿拒绝落盘。
  2. 终版接 LLM：render 出薄稿后**默认自动调 gen_thick.expand_with_llm()**
     按平台调性扩写到 2000+ 字，再落盘。全程无人工。`--no-llm` 保留纯离线
     路径（薄稿照旧拒绝，供 CI/无需模型的场景用）。
     扩写复用 ai_verify.llm（免 key、多端点降级）+ draft_case_text 的数字守卫/
     措辞 scrub + 用户硬红线正则；扩写完仍过 guard_thickness 最终闸。

🚨 2026-11-04 两轮改写（用户：「AI 味太重 / 套机械模板」→「按每个平台调性编写文稿」）：
  1. 删掉 `> 平台：X ｜ 状态：本地稿` 管线水印与「官网 + TrustMRR 支付验证页」
     罐头来源句；删掉 `t[:100]` 硬切，改按标点裁。
  2. 五个 builder 换成**单一渲染器 + `platform_tone.TONE` 调性表**。此前五个平台
     共用 `_head()`（# 标题 / verdict / 公开口径）与同一批字段换栏目名，实测
     `tencentcloud/cod-dex.md` 与 `aliyun/cod-dex.md` 逐字相同（只差水印平台名）。
     现在每个平台的标题句式、开场、章节顺序、小标题、收尾、禁忌各自不同，
     事实字段一律取自 cases.json，不推断未公开的技术实现。
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import platform_tone as TONE        # noqa: E402  九平台调性单一源
import publish_guard as G          # noqa: E402  平台上限单一真理（与发布闸共用）
import meta_scrub as MS            # noqa: E402  去金额 token 单一源

# 🚨 2026-12-13 用户：「生成器输出只有 600 字。不让它再生成薄稿。」
#   生成器是纯数据驱动（不调 LLM），615 个 case 里 render 输出中位数 708 字、
#   无一过 2000 —— 过去这些薄稿被 `--overwrite` 直接写盘，还会把人工深度改写的
#   厚稿洗回模板（retone_drafts.py 头注专门警告过）。现在落盘前一律验厚度：
#   不足 MIN_THICK_CHARS 就**拒绝写盘**、报错退出。宁可不生成，也不出薄稿。
#   ⚠ 闸只放在落盘路径 main()，不进 render()：render 是纯函数，调性/指纹单测
#     直接用合成 CASE 调它，那些不是要发布的稿，不该被字数拦。
MIN_THICK_CHARS = 2000


def load_cases():
    import case_store as CS
    return CS.load_by_id()


def money(v):
    try:
        return "$%s" % format(int(round(float(v))), ",")
    except Exception:
        return str(v)


def metric_head(c):
    return (c.get("metrics") or {}).get("headline") or ""


# ---------------------------------------------------------------- 标题

def _plain_money(s):
    """`$18,380`→`18,380 美元`（正文里用；技术平台标题会再被 _no_money 清掉）。"""
    body, keep = MS.protect_code(s)
    body = re.sub(r"\$([0-9][0-9.]*)\s*[Mm]\b",
                  lambda m: "%g 万美元" % (float(m.group(1)) * 100), body)
    body = re.sub(r"\$([0-9][0-9.]*)\s*[Kk]\b",
                  lambda m: "%g 万美元" % (float(m.group(1)) / 10.0), body)
    body = re.sub(r"\$([0-9][0-9,]*(?:\.[0-9]+)?)", r"\1 美元", body)
    return MS.restore_code(body, keep)


def _no_money(s):
    """技术平台标题里不许留金额（CSDN 一.10 / 腾讯云驳回单 / 新 title 闸）。"""
    body, keep = MS.protect_code(s)
    body = MS.strip_money_tokens(body)
    body = re.sub(r"(?<!\w)MRR\s*\$?\d*|(?<!\w)ARR\s*\$?\d*", "", body)
    body = re.sub(r"近\s*30\s*天(?:已验证)?收入\s*", "", body)
    body = re.sub(r"\s{2,}", " ", body).strip(" ，,、：:；;")
    return MS.restore_code(body, keep)


def _strip_meta(s):
    """抹掉数据层旁注：`，TrustMRR 实时核对`、`公开口径：`、`（非订阅制…）`。"""
    s = re.sub(r"[，,]?\s*TrustMRR\s*(实时)?核对[^，,。]*$", "", s)
    s = re.sub(r"^\s*公开口径[:：]\s*", "", s)
    s = re.sub(r"[（(]\s*非订阅制[^）)]*[）)]", "", s)
    return s.strip(" ，,、：:；;")


def _cut(s, limit):
    """按标点截断，不留半个词组；不产生 `t[:N]` 那种悬空尾巴。"""
    s = s.strip()
    if len(s) <= limit:
        return s
    head = s[:limit]
    pos = max(head.rfind(x) for x in "，,、；;：:")
    if pos >= limit * 0.5:
        return head[:pos].rstrip("，,、；;：: 的")
    return head.rstrip("，,、；;：: 的")


def _hook(c, limit=26):
    """一句话的第一分句：丢书名号/加粗，保留「具体做什么」。

    ⚠ `「」` 要换成空格而不是删掉：`「免费版 Chess.com」拿下` 直接删会粘成
    `Chess.com拿下`。另外 `_cut` 可能停在枚举中间（`把登录、支付`），
    这时丢掉冒号后半截，只留完整的名词短语。
    """
    s = (c.get("one_liner") or c.get("what_it_does") or "").strip()
    s = re.split(r"[。！？]", s)[0]
    s = s.replace("「", "").replace("」", " ").replace("**", "")
    if not s:
        s = (c.get("industry") or c.get("category") or "").strip()
    h = _cut(_strip_meta(_plain_money(s)), limit).rstrip("，,、 的")
    m = re.search(r"[：:]", h)
    if m and len(h) - m.end() < 8 and m.start() >= 6:
        h = h[:m.start()]
    return re.sub(r"\s{2,}", " ", h).strip()


def _subs(c):
    m = c.get("metrics") or {}
    n = m.get("subscriptions")
    if isinstance(n, (int, float)) and n > 0:
        return "%d" % int(n)
    return ""


def _title_tpl(platform, c, hook):
    """每个平台的**标题句式**不同，不再是同一串模板换名字。

    ⛔ 产品名后缀不许再用「—— 名字」（2026-11-10 用户裁定标题禁破折号）。
    旧模板三个技术平台都是 `主标题 —— 产品名`，是 `publish_guard.TITLE_DASH`
    的直接来源：生成即被闸拦，`test_platform_tone` 里
    `test_generated_titles_pass_guard_and_tone` 因此红。现在统一改成
    句末括号署名 `（产品名）`——读得通、不带破折号、产品名也不丢。
    """
    name = c.get("name") or c.get("id")
    n = _subs(c)
    if platform == "zhihu":
        if n:
            return "%s：%s，为什么只有 %s 人付费？" % (name, hook, n)
        return "%s：%s，这件事能成立吗？" % (name, hook)
    if platform == "cnblogs":
        return "读 %s：%s 的形态与边界" % (name, hook)
    if platform == "csdn":
        return "%s：工程上要过哪几道关（%s）" % (hook, name)
    if platform == "tencentcloud":
        return "%s 的架构取舍：状态、幂等与成本（%s）" % (hook, name)
    if platform == "aliyun":
        return "%s：负载形状怎么反过来约束架构（%s）" % (hook, name)
    if platform == "oschina":
        return "工程问题 %s 的排查与回归（%s）" % (hook, name)
    if platform == "segmentfault":
        return "%s：排查路径与实现取舍（%s）" % (hook, name)
    if platform == "51cto":
        return "%s：结构设计与关键实现（%s）" % (hook, name)
    return "%s：%s" % (name, hook)


def make_title(c, money=True, platform=None):
    """按平台调性生成标题；`money` 保留兼容参数（技术平台一律不带金额）。

    🚨 旧实现 `return t[:100]` 是硬切（注释却写 ≤62），把标题拦腰切断。
    现在按标点裁，并套 `publish_guard.TITLE_MAX` 的平台上限。
    """
    hook = _no_money(_hook(c)) if platform in G.TECH_PLATFORMS else _hook(c)
    if not hook:
        hook = _no_money(_strip_meta(metric_head(c))) or (c.get("name") or c.get("id"))
    t = _title_tpl(platform, c, hook)
    if money and platform not in G.TECH_PLATFORMS:
        pf = _proof(c)
        if pf and pf not in t:
            cand = "%s，%s" % (t, pf)
            if len(cand) <= G.TITLE_MAX.get(platform, 62):
                t = cand
    return _cut(t, G.TITLE_MAX.get(platform, 62))


def _proof(c, limit=30):
    """非技术平台可带一个数字事实；优先增长曲线，其次当期收入、用户量。"""
    m = c.get("metrics") or {}
    for k in ("growth", "headline", "customers"):
        v = (m.get(k) or "").strip()
        if not re.search(r"[0-9]", v):
            continue
        v = re.split(r"[；;。]", v)[0].strip()
        if v:
            return _cut(_strip_meta(_plain_money(v)), limit).rstrip("，,、")
    return ""


def webfix(s):
    # CSDN 会把段落内两个 $ 当行内公式（博客园/知乎/两朵云不用转）
    return s.replace("$", "\\$")


# ---------------------------------------------------------------- 渲染

def _text(v, fallback=""):
    """字段可能是 str / list / None：统一成正文文本，不编内容。"""
    if isinstance(v, list):
        return "\n".join("- %s" % x for x in v if x)
    return (v or fallback or "").strip()


def build_ctx(c, platform):
    """把 cases.json 的事实字段映射成调性表里的占位符。"""
    name = c.get("name") or c.get("id")
    what = _text(c.get("what_it_does"), c.get("one_liner"))
    verdict = (c.get("verdict") or c.get("one_liner") or "").strip()
    m = c.get("metrics") or {}
    metric = _text(m.get("headline") or "未公开可核验的收入数字")
    return {
        "name": name,
        "verdict": _strip_meta(verdict),
        "what": what,
        "what_short": _cut(re.split(r"[。！？]", what)[0], 60),
        "money": _text(c.get("how_it_makes_money")),
        "metric": metric,
        "playbook": _text(c.get("playbook")),
        "why": _text(c.get("why_it_works"), verdict),
    }


def render(platform, c):
    """单一渲染器；平台差异全部来自 `TONE.profile(platform)`。"""
    p = TONE.profile(platform)
    ctx = build_ctx(c, platform)
    lines = ["# %s" % make_title(c, money=True, platform=platform), ""]
    lines += [p["opening"].format(**ctx), ""]
    for heading, key in p["sections"]:
        body = ctx.get(key) or ""
        lines += ["## %s" % heading, "", body, ""]
    lines += [p["closing"].format(**ctx), ""]
    txt = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
    if platform == "csdn":
        txt = webfix(txt)
    return txt


def body_char_count(md):
    """数 markdown 的正文字符数（剥标题行/HTML 注释/Markdown 标记）。

    render() 产的是 `# 标题 + ## 小标题 + 正文`，标题不算厚度；只有正文
    写够才是厚稿。单一口径，闸门与单测都调这里，不各写一套。
    """
    s = re.sub(r"<!--.*?-->", "", md or "", flags=re.S)          # HTML 注释
    s = re.sub(r"^\s*#{1,6}\s+.*$", "", s, flags=re.M)           # 标题行
    s = re.sub(r"^\s*>\s*平台[:：].*$", "", s, flags=re.M)       # 平台水印行
    s = re.sub(r"[*_`\[\]()#>-]", "", s)                         # Markdown 标记
    s = re.sub(r"\s+", "", s)                                    # 空白不凑数
    return len(s)


def html_visible_char_count(html):
    """数 **HTML 稿的可见正文**字数 —— 先剥标签/属性/script/style 再数。

    🚨 为什么不能直接用 `body_char_count` 数 HTML（2026-12-14 实撞）：
      `out/articles/ext-ep-008-mindustry.html` 直接喂 `body_char_count` 得
      **3471 字**，而真实可转段落只有 **1306 字** —— 多出的 2165 全来自
      `<p style="...">` 标签里的 CSS 属性（body_char_count 只剥 markdown
      标记、不剥 HTML 标签，整个 style="font-size:...;" 都被当正文字数）。
      结果是拿假厚稿去发，实际是薄稿。当日改用 LLM 扩写产物 + 转段落才补厚。

    判据：只看用户能看见的文字。剥 `<script>/<style>` 整块、剥所有标签
    （连同属性一起）、剥 HTML 注释、还原实体、去空白后计数。与
    `body_char_count` 的 markdown 口径分开，调用方按稿件形态选函数。

    ⚠ 不要用它数 markdown 稿（会漏掉 markdown 标记语义）；markdown 用
      `body_char_count`。这里只服务「手上是 HTML 字符串」的场景。
    """
    s = html or ""
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)                 # HTML 注释
    s = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", s,
               flags=re.S | re.I)                                # script/style 整块
    s = re.sub(r"<[^>]+>", "", s)                                # 标签连同属性
    s = re.sub(r"\s+", "", s)                                    # 空白不凑数
    return len(s)


def guard_thickness(platform, cid, txt, thin_only=False):
    """按平台形态上下限验正文，违规返回 block 字典，合规返回 None。

    落盘前的硬闸：返回非 None 时 main() 不写盘、计入失败、退出码非零。
    `thin_only=True` 只判下限，供「是否需要 LLM 扩写」调用——小红书超 1000 字
    时绝不能继续扩写（2026-12-26 事故：误套 2000+ 厚稿规则扩到 2609 字，
    超过编辑器上限导致点发布静默无成功信号）。
    """
    import platform_shape_guard as PSG
    lo, hi = PSG.thickness_bounds(platform)
    n = body_char_count(txt)
    if n < lo:
        return {"level": "block", "rule": "薄稿拒绝生成",
                "detail": ("%s/%s 生成正文仅 %d 字 < %d 字下限：不落盘。"
                           "默认会先经 gen_thick 调 LLM 扩写；若仍不足（或用了"
                           "--no-llm 纯离线），说明素材不足，换 case 或补素材。"
                           % (platform, cid, n, lo))}
    if not thin_only and hi is not None and n > hi:
        return {"level": "block", "rule": "小红书正文超 1000 字上限",
                "detail": ("%s/%s 正文 %d 字 > %d 字上限：小红书是短笔记形态，"
                           "禁止套用 2000+ 厚稿规则；按 1000 字内裁剪重写，"
                           "不要调用 gen_thick.expand_with_llm"
                           % (platform, cid, n, hi))}
    return None


# 调性体检注释的幂等复位正则：只整行匹配本类注释，不误伤正文里其他 HTML 注释
_TONE_NOTE_RE = re.compile(r"^[ \t]*<!--\s*调性体检：.*?-->[ \t]*\n?", re.M)


def tone_comment(platform, case, txt):
    """调性体检注释串——所有成稿路径的单一源。

    返回 gen_thick.tone_report() 给出的 HTML 注释串。同一篇稿需要在多处
    （标题旁 + 文末）各插一份时，只调这里一次、两处复用同一份，保证字面
    完全一致。注释不进正文、不影响厚度/红线闸。
    """
    import gen_thick
    _issues, comment = gen_thick.tone_report(platform, case, txt)
    return comment


def ensure_tone_comments(platform, case, txt):
    """落盘前统一附调性体检注释：标题旁 + 文末各一份（幂等、单一源）。

    与 gen_anti 成稿的注释惯例一致：写稿人打开成稿，标题上方第一眼看到体检
    结论，文末再留一份与各 drafts 路径对齐。实现上先剥离已有体检注释（含
    gen_thick 早期只在文末放的那一份），再按规范重排两处——跑几次结果都一样，
    故幂等；两处复用 tone_comment() 同一串，字面完全一致。
    markdown（`^# 标题`）与 HTML（`<h1`）两种标题都覆盖。
    """
    if not txt:
        return txt
    body = _TONE_NOTE_RE.sub("", txt)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    comment = tone_comment(platform, case, body)
    lines = body.split("\n")
    for i, line in enumerate(lines):
        if re.match(r"^#{1,6}\s", line) or "<h1" in line:
            lines.insert(i, comment)
            body = "\n".join(lines)
            break
    return body.rstrip() + "\n\n" + comment + "\n"


def ensure_tone_comment(platform, case, txt):
    """仅文末附一份调性体检注释（旧接口，保留兼容）。

    新的落盘路径一律用 ensure_tone_comments()（标题旁 + 文末）；这里保留
    给尚未迁移的调用方/单测，仍是幂等、单一源，行为与改动前一致。
    """
    if "<!-- 调性体检：" in (txt or ""):
        return txt
    comment = tone_comment(platform, case, txt)
    return txt.rstrip() + "\n\n" + comment + "\n"


def _make_builder(platform):
    def _b(c):
        return render(platform, c)
    _b.__name__ = "build_%s" % platform
    _b.__doc__ = "%s：%s" % (TONE.profile(platform)["label"],
                             TONE.profile(platform)["voice"])
    return _b


BUILDERS = {p: _make_builder(p) for p in TONE.TEXT_PLATFORMS}


def _generate_one(plat, cid, c, fp, no_llm):
    """生成一个 (case, platform) 成稿并落盘；返回 (计数, 日志行列表)。

    线程安全：只读全局模块表，写各自唯一的 fp；不共享可变状态。
    """
    res = {"made": 0, "expanded": 0, "failed_llm": 0, "blocked": 0}
    lines = []
    txt = render(plat, c)
    # ① 薄稿先经 LLM 按平台调性扩写（默认开；--no-llm 关）。
    #    扩写模块自带数字/红线/措辞守卫，扩完仍过下面的 guard_thickness 终闸。
    if guard_thickness(plat, cid, txt, thin_only=True) and not no_llm:
        import gen_thick
        txt2, info = gen_thick.expand_with_llm(plat, c, txt)
        if txt2:
            txt = txt2
            res["expanded"] = 1
            lines.append("  ↻ LLM 扩写: %s %s %s 字(第 %s 次尝试)"
                         % (plat, cid, info.get("chars"), info.get("attempt")))
        else:
            res["failed_llm"] = 1
            lines.append("  ✗ LLM 扩写失败: %s %s %s"
                         % (plat, cid, info.get("error")))
    # ② 最终厚度闸（扩写后或纯离线路径都要过）。
    bad = guard_thickness(plat, cid, txt)
    if bad:
        lines.append("✗ 拒绝生成: %s" % bad["detail"])
        res["blocked"] = 1
        return res, lines
    # ③ 落盘前统一附调性体检注释（幂等）：标题旁 + 文末各一份，
    #    两处复用同一串；LLM 路径原有文末那份会被复位后重排，不重复。
    txt = ensure_tone_comments(plat, c, txt)
    d = os.path.dirname(fp)
    os.makedirs(d, exist_ok=True)
    with open(fp, "w", encoding="utf-8", newline="") as f:
        f.write(txt)
    res["made"] = 1
    lines.append("生成: %s %s %s 字" % (plat, cid, body_char_count(txt)))
    return res, lines


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids")
    ap.add_argument("--platforms")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--no-llm", action="store_true",
                    help="纯离线：薄稿直接拒绝，不调大模型（CI/无模型场景用）")
    ap.add_argument("--tone-report", action="store_true", help="打印九平台调性表")
    ap.add_argument("--workers", type=int, default=0,
                    help="并行生成线程数（默认 0=读 CASE_LIB_GEN_WORKERS，缺省 5；1=串行）")
    a = ap.parse_args(argv)
    if a.tone_report:
        for k, v in TONE.TONE.items():
            print("%-14s %-12s %-4d %s" % (k, v["title_style"], v["limit"], v["voice"][:40]))
            print("    %s" % " / ".join(h for h, _ in v["sections"]))
        return 0
    if not (a.ids and a.platforms):
        ap.error("要 --ids + --platforms，或 --tone-report")
    cases = load_cases()
    ids = [x.strip() for x in a.ids.split(",") if x.strip()]
    plats = [x.strip() for x in a.platforms.split(",") if x.strip()]
    tasks = []
    for cid in ids:
        c = cases.get(cid)
        if not c:
            print("跳过未知 case:", cid)
            continue
        for plat in plats:
            if plat not in BUILDERS:
                print("未知平台:", plat)
                continue
            d = os.path.join(ROOT, "drafts", "newbatch", plat)
            fp = os.path.join(d, cid + ".md")
            if os.path.exists(fp) and not a.overwrite:
                print("已有跳过:", plat, cid)
                continue
            tasks.append((plat, cid, c, fp))

    workers_n = a.workers
    if not workers_n:
        try:
            workers_n = int(os.environ.get("CASE_LIB_GEN_WORKERS", "5"))
        except (TypeError, ValueError):
            workers_n = 5
    if workers_n < 1:
        workers_n = 1
    workers_n = min(workers_n, len(tasks)) if tasks else 1

    totals = {"made": 0, "expanded": 0, "failed_llm": 0, "blocked": 0}
    if workers_n <= 1 or len(tasks) <= 1:
        for plat, cid, c, fp in tasks:
            res, lines = _generate_one(plat, cid, c, fp, a.no_llm)
            for k in totals:
                totals[k] += res[k]
            for ln in lines:
                print(ln)
    else:
        import threading
        from concurrent.futures import ThreadPoolExecutor, as_completed
        plock = threading.Lock()

        def _job(t):
            res, lines = _generate_one(t[0], t[1], t[2], t[3], a.no_llm)
            with plock:
                for ln in lines:
                    print(ln)
            return res

        with ThreadPoolExecutor(max_workers=workers_n) as ex:
            futs = [ex.submit(_job, t) for t in tasks]
            for fu in as_completed(futs):
                try:
                    res = fu.result()
                except Exception as e:                       # noqa: BLE001
                    print("✗ 生成任务异常:", e)
                    totals["failed_llm"] += 1
                    continue
                for k in totals:
                    totals[k] += res[k]
    made, expanded, failed_llm, blocked = (
        totals["made"], totals["expanded"], totals["failed_llm"], totals["blocked"])
    print("完成，新增", made, "篇；LLM 扩写", expanded, "篇，失败", failed_llm,
          "篇；薄稿拒绝", blocked, "篇")
    # 有薄稿被拦或扩写失败就返回非零，让 CI/调用方看得见失败，不静默当成功。
    return 1 if (blocked or failed_llm) else 0


# 单测注入 argv 的入口（与 main 同一实现，不改行为）。
main_from = main


if __name__ == "__main__":
    sys.exit(main())
