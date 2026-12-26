#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发前内容质检闸：正文要不要发，先看它是不是一篇「能见人」的稿。

为什么单独一道闸（2026-12-14，CHANGELOG #329 收尾）
----------------------------------------------------
用户当天连问「为什么每次发布总有内容要改，不稳定」。复盘后确认发布动作
本身稳（建稿/扫码/回读全绿），不稳的是**发前把关**：同一天出了四类内容事故，
都是发完才被人眼发现、再返工：

  ① 注释被渲染  —— 公众号 OpenTTD 已发正文里，读者看见
                    「<!-- 调性体检：通过… -->」。根因不是生成器错了，而是
                    补稿脚本对含注释的产物做了 `html.escape`，把
                    `<!-- -->` 变成可见文本 `&lt;!-- … --&gt;`，绕过了
                    `wechat_publish.sanitize` 的剥注释逻辑（那道逻辑只认真注释）。
  ② 样式丢失    —— 同一篇稿几经改写后，公众号正文变成一坨没样式的裸字。
  ③ 分段无主次  —— 「上面分割太空、其他段落一整块、不分小段」。
  ④ 薄稿        —— B站一号 1171 字薄稿；HTML 稿直接数 body_char_count
                    把 CSS 属性算进字数（3471 虚高），真身只有 1306 字。

本闸把「发前必须看一眼」的四件事收敛成一个只读判据源，接进
`publish_one.GATES`，不过不许发。它不是要重写任何平台逻辑，只是在发布前
把上面四类已发生过的事故挡住。

判据分级（为什么不是一律 block）
--------------------------------
存量 307 篇 HTML 稿里，可见字数中位数仅 1033，268 篇带**写稿用的真注释**，
多篇老稿没有 inline style。若把「注释/样式/字数」全部硬拦，等于把整个发布链
停掉——那不是修问题，是掀桌子。所以：

  * block（确凿事故/确凿定义，不许发）：
      - visible_comment：内部标记被 escape 成可见文本（①的根因，零存量误伤）
      - thin：可见正文 < 字数下限（复用生成侧 GM.MIN_THICK_CHARS，单一源）
      - wechat_bare_style：公众号 HTML 稿通篇无 inline style（②；公众号靠
        inline style 排版，裸 HTML 发过去必然没样式）
  * warn（形态可疑，提示人工看，不拦发）：
      - no_section：HTML 稿无 h2 小标题（③；老稿形态多样，硬拦会误伤）
      - 非公众号平台的样式/分段缺失（markdown 稿本就不需要 style）

「读不到正文 = 拦」沿用 `publish_one` 2026-12-04 的统一口径：
没验过不许冒充验过。

用法（只读，不写任何文件、不碰浏览器）：

    python -X utf8 scripts/publish_preflight.py --platform wechat --case ext-ep-007-openttd
    python -X utf8 scripts/publish_preflight.py --file out/articles/xxx.html --platform wechat
    python -X utf8 scripts/publish_preflight.py --scan-all          # 全量体检 out/articles

退出码：0 = 无 block｜1 = 有 block（不许发）｜2 = 参数/环境错误
"""

import argparse
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import gen_platform_md as GM          # noqa: E402  字数口径单一源

# 只有这些平台的产物是 HTML（与 publish_slot.PACK 的 "html" 形态一致）；
# 样式/小标题判据只对 HTML 有意义，markdown 稿套用会误伤。
HTML_PLATFORMS = ("wechat", "bilibili2")

# 公众号靠 inline style 排版，裸 HTML 发过去必丢样式 ⇒ 硬拦。
# bilibili2 的 HTML 走 B站自己的渲染，样式缺失只 warn。
STYLE_BLOCK_PLATFORMS = ("wechat",)

# 内部标记被 escape 后的可见形态。覆盖 `html.escape` 的三种常见结果：
#   <!-- → &lt;!--             （html.escape 默认 quote=True）
#   <!-- → &amp;lt;!--         （双重 escape，OpenTTD 事故稿的实际形态）
#   <    → &#60;                （数字实体）
# 真注释 `<!-- -->` 不在此列——那是写稿用的，发布脚本会剥掉，放行。
VISIBLE_COMMENT_RE = re.compile(
    r"&lt;!--|&amp;lt;!--|&#60;!--|&#x3c;!--|&lt;!--\s*调性体检|--&gt;")


# ---------------------------------------------------------------- 判据

def _finding(level, rule, detail):
    return {"level": level, "rule": rule, "detail": detail}


def scan_visible_comment(text):
    """① 注释被当可见文本（12-14 事故根因）。命中一律 block。

    只看转义形态：真 HTML 注释 `<!-- … -->` 是写稿注释，发布脚本会剥，
    不算问题。被 `html.escape` 过的才会渲染给读者。
    """
    if not text:
        return []
    m = VISIBLE_COMMENT_RE.search(text)
    if not m:
        return []
    ctx = text[max(0, m.start() - 10):m.end() + 30].replace("\n", " ")
    return [_finding(
        "block", "注释被渲染",
        "正文出现被转义的内部标记「%s」（上下文：%s）⇒ 读者会看见注释文字。"
        "根因通常是补稿脚本对产物做了 html.escape，绕过了发布脚本的剥注释逻辑。"
        "发前先把产物里的 <!-- 注释 --> 真注释剥掉或还原，别 escape 后重发。"
        % (m.group(0), ctx[:60]))]


def _count_visible(text, is_html):
    """按产物形态选字数口径——单一源复用 gen_platform_md。"""
    return (GM.html_visible_char_count(text) if is_html
            else GM.body_char_count(text))


def scan_thin(text, is_html, platform=None, min_chars=None):
    """④ 薄稿。复用生成侧 GM.MIN_THICK_CHARS，与生成闸闭环。

    字数口径按形态分流：HTML 稿走 html_visible_char_count（剥标签属性），
    markdown 走 body_char_count。读不到正文返回 block（没验过≠验过）。
    """
    if not text or not text.strip():
        return [_finding("block", "薄稿闸未生效",
                         "正文读不到 ⇒ 厚度无法判定，不能当「够厚」放行")]
    import platform_shape_guard as PSG
    min_chars = min_chars or PSG.thickness_bounds(platform)[0]
    n = _count_visible(text, is_html)
    if n < min_chars:
        kind = "HTML 可见正文" if is_html else "markdown 正文"
        return [_finding(
            "block", "薄稿",
            "%s仅 %d 字 < %d 字下限 ⇒ 先扩写（gen_thick / --no-llm 纯离线会拒绝，"
            "别拿薄稿去发）" % (kind, n, min_chars))]
    return []


def _html_blocks(text):
    """抽出 HTML 里真正承载可见文字的块：p / h1-h6 / li / blockquote。"""
    return re.findall(r"<(p|h[1-6]|li|blockquote)\b[^>]*>(.*?)</\1\s*>",
                      text, flags=re.S | re.I)


def scan_style_and_sections(text, is_html, platform=None):
    """②③ 样式丢失 / 分段无主次。只对 HTML 稿判。

    * 公众号（STYLE_BLOCK_PLATFORMS）：通篇可见块无一个 inline style ⇒ block。
      公众号正文靠 inline style 排版，这是 12-14「样式又丢了」的事故形态。
    * 其余 HTML 平台：样式缺失 / 无 h2 小标题 ⇒ warn（老稿形态多样，不硬拦）。
    * markdown 稿：不判样式（md 本来就没有 inline style）。

    为避免「只有一个空 p」被当成有样式，"有样式"按**承载文字的块**算：
    至少一个非空可见块带 style 属性才算有排版。
    """
    if not is_html or not text:
        return []
    blocks = _html_blocks(text)
    text_blocks = [(tag, body) for tag, body in blocks
                   if re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", body))]
    if not text_blocks:
        return []                      # 空稿由薄稿闸拦，这里不重复
    styled = sum(1 for _tag, body in text_blocks
                 if re.match(r"\s*<\w+\b[^>]*\bstyle\s*=", body))
    # 段首块（p/h1）也可能把 style 写在自身标签上——text_blocks 的 body 已含
    # 内层标签；再单独看外层块标签本身带 style 的情况。
    outer_styled = any(
        re.search(r"<%s\b[^>]*\bstyle\s*=" % tag, text) for tag, _ in text_blocks)
    has_style = styled > 0 or outer_styled

    has_h2 = bool(re.search(r"<h2\b", text, flags=re.I))
    out = []
    if not has_style:
        lvl = "block" if platform in STYLE_BLOCK_PLATFORMS else "warn"
        out.append(_finding(
            lvl, "样式丢失",
            "HTML 稿 %d 个可见块无一带 inline style ⇒ 发出去会是一坨裸字"
            "（2026-12-14 公众号「样式丢了」事故）。"
            "用带样式的模板重建，别直接发裸 HTML。" % len(text_blocks)))
    if not has_h2:
        out.append(_finding(
            "warn", "分段无主次",
            "HTML 稿没有 <h2> 小标题 ⇒ 读者看到的是一整块，没有主次"
            "（2026-12-14 用户反馈）。补 2-3 个小标题再发更稳妥。"))
    return out


def scan(platform, text, is_html, min_chars=None):
    """四类内容判据一次跑完，返回 [finding, ...]。只读、无副作用。

    顺序即用户可见顺序：注释 → 样式/分段 → 厚度。
    """
    out = []
    out += scan_visible_comment(text)
    out += scan_style_and_sections(text, is_html, platform)
    out += scan_thin(text, is_html, platform, min_chars)
    return out


def check(platform, case, pack, is_html=None, min_chars=None):
    """从产物路径读正文再判。读不到 = block（没验过不许冒充验过）。

    目录产物按 article.html → note.md → note.json 找，与 publish_one._pack_body
    同一口径。返回 (findings, text, is_html)。
    """
    text = ""
    if is_html is None:
        is_html = bool(pack and str(pack).lower().endswith((".html", ".htm")))
    if not pack:
        return ([_finding("block", "发前质检未生效", "产物路径为空 ⇒ 无法质检")],
                "", is_html)
    paths = []
    if os.path.isdir(pack):
        for name in ("article.html", "note.md", "note.json"):
            p = os.path.join(pack, name)
            if os.path.isfile(p):
                paths.append(p)
    elif os.path.isfile(pack):
        paths.append(pack)
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if p.lower().endswith((".html", ".htm")):
            is_html = True
        if p.lower().endswith(".json"):
            # note.json 的 body 字段才是正文，整文件读会带 JSON 语法噪声。
            import json
            try:
                d = json.loads(text)
                text = "\n".join(str(d.get(k) or "") for k in
                                 ("title", "body", "desc", "content")) \
                    if isinstance(d, dict) else str(d)
            except (ValueError, TypeError):
                pass
        if text.strip():
            break
    if not text.strip():
        return ([_finding("block", "发前质检未生效",
                          "读不到正文（%s）⇒ 质检闸未生效，不能当「干净」"
                          % os.path.basename(str(pack)))], "", is_html)
    return scan(platform, text, is_html, min_chars), text, is_html


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="发前内容质检闸（只读）")
    ap.add_argument("--platform", default="wechat")
    ap.add_argument("--case")
    ap.add_argument("--file", help="产物路径；缺省按 --case 推 out/articles/<case>.html")
    ap.add_argument("--scan-all", action="store_true", help="全量体检 out/articles/*.html")
    ap.add_argument("--min-chars", type=int, default=None, help="覆盖字数下限（默认取生成侧常量）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.scan_all:
        files = sorted(glob.glob(os.path.join(ROOT, "out", "articles", "*.html")))
        total_block = 0
        per_rule = {}
        for p in files:
            fs, _t, _h = check(a.platform, os.path.basename(p), p,
                               min_chars=a.min_chars)
            for f in fs:
                per_rule[f["rule"]] = per_rule.get(f["rule"], 0) + 1
                if f["level"] == "block":
                    total_block += 1
        if a.json:
            import json
            print(json.dumps({"files": len(files), "blocks": total_block,
                              "per_rule": per_rule}, ensure_ascii=False, indent=2))
        else:
            print("体检 %d 篇 HTML 稿；block %d 条" % (len(files), total_block))
            for rule, n in sorted(per_rule.items()):
                print("  %-16s %d" % (rule, n))
        return 1 if total_block else 0

    pack = a.file
    if not pack and a.case:
        pack = os.path.join(ROOT, "out", "articles", a.case + ".html")
    fs, _t, _h = check(a.platform, a.case or "?", pack, min_chars=a.min_chars)
    blocks = [f for f in fs if f["level"] == "block"]
    if a.json:
        import json
        print(json.dumps({"platform": a.platform, "case": a.case,
                          "findings": fs}, ensure_ascii=False, indent=2))
    else:
        print("%s / %s" % (a.platform, a.case or "?"))
        for f in fs:
            print("  %s %-16s %s" % ("✗" if f["level"] == "block" else "⚠",
                                     f["rule"], f["detail"]))
        print("\nblock %d 条 ⇒ %s" % (len(blocks),
                                    "不许发" if blocks else "内容质检通过"))
    return 1 if blocks else 0


if __name__ == "__main__":
    sys.exit(main())
