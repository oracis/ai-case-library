#!/usr/bin/env python3
"""
case_to_docx.py — 案例库 md → 出版社级 docx（审校稿 / 合集书定稿）

改编自 alchaincyf/huashu-md-html 的 scripts/md_to_docx.py（MIT License），
按本仓库红线加了四层案例库特有的处理：

1. **emoji 小节提升**：本库草稿小节是「🌟 故事背景」这类 emoji 独立行
   （不是 md 标题），直接转会被埋进正文。这里把「emoji 开头的短独立行」
   提升为 ## 标题，才能吃到章内节标题版式（17pt 黑体）。
2. **参考资料裁剪**：「🔗 参考资料」一节默认整段裁掉（红线：来源只放
   注释，正文不出现显式来源行）；--keep-refs 可保留。
3. **红线闸**：转换前过 meta_scrub.scan() + 自家域名检查，命中即拒绝
   （退出码 2），--force 才放行且大声警告。
4. **--book --by-model**：按案例库 `models` 字段（变现模式）自动分部，
   每部一张分隔页，目录按「部 → 案例」两级组织。

用法
----
# 单篇（审校稿，大 32 开）
python -X utf8 scripts/case_to_docx.py drafts/bilibili/headshotpro.md -o out.docx

# 合集书（按变现模式自动分部 + 封面 + 目录 + 页眉页码）
python -X utf8 scripts/case_to_docx.py drafts/bilibili/*.md --book --by-model \\
    --title "海外软件生意案例集" --author "oracis" -o book.docx

依赖：python-docx + Pillow（python -m pip install python-docx Pillow）
"""

import argparse
import os
import re
import sys
from pathlib import Path

try:
    from PIL import Image as PILImage
except ImportError:
    print("缺少依赖：python -m pip install Pillow", file=sys.stderr)
    sys.exit(1)

try:
    from docx import Document
    from docx.shared import Pt, Inches, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
except ImportError:
    print("缺少依赖：python -m pip install python-docx", file=sys.stderr)
    sys.exit(1)

_SCRIPTS = Path(__file__).resolve().parent  # bootstrap-allow: 独立工具需兼容被复制到任意目录运行
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

REPO_ROOT = _SCRIPTS.parent

# ============================================================
# 颜色 & 字体（沿用上游出版社预设）
# ============================================================
C_ORANGE = RGBColor = None  # 占位，真正赋值在 docx 导入成功后


def _init_colors():
    global C_ORANGE, C_TEAL, C_INK, C_MUTED, C_ROSE, RGBColor
    from docx.shared import RGBColor as _RGB
    RGBColor = _RGB
    C_ORANGE = _RGB(0xC2, 0x41, 0x0C)
    C_TEAL = _RGB(0x0E, 0x7C, 0x66)
    C_INK = _RGB(0x1A, 0x1A, 0x1A)
    C_MUTED = _RGB(0x6B, 0x6B, 0x6B)
    C_ROSE = _RGB(0xBE, 0x12, 0x3C)


_init_colors()

FONT_CN_BODY = "思源宋体 CN"
FONT_CN_HEAD = "思源黑体 CN"
FONT_MONO = "JetBrains Mono"
FONT_EN = "Georgia"

# 本库自家域名（红线：正文禁自家域名）
OWN_DOMAINS = ("ydtgo.top", "case.ydtgo.top", "ai-case-library")


# ============================================================
# 底层 OOXML 工具（沿用上游）
# ============================================================
def set_run_font(run, size_pt=11, bold=False, italic=False, color=None,
                 font_cn=FONT_CN_BODY, font_en=None):
    from docx.shared import Pt
    run.font.name = font_en or font_cn
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.italic = italic
    if color:
        run.font.color.rgb = color
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), font_cn)
    if font_en:
        rFonts.set(qn("w:ascii"), font_en)
        rFonts.set(qn("w:hAnsi"), font_en)


def add_page_break(doc):
    p = doc.add_paragraph()
    p.add_run().add_break(WD_BREAK.PAGE)


def add_horizontal_line(doc, color_hex="D6D0C4"):
    p = doc.add_paragraph()
    pPr = p._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), color_hex)
    pBdr.append(bottom)
    pPr.append(pBdr)


# ============================================================
# 内联文本解析（沿用上游）
# ============================================================
INLINE_PATTERN = re.compile(
    r"(\*\*([^*]+)\*\*)"
    r"|(\*([^*\n]+)\*)"
    r"|(`([^`]+)`)"
    r"|(\[([^\]]+)\]\(([^)]+)\))"
)


def add_inline_runs(paragraph, text, base_size=11):
    from docx.shared import Pt
    pos = 0
    for m in INLINE_PATTERN.finditer(text):
        if m.start() > pos:
            r = paragraph.add_run(text[pos:m.start()])
            set_run_font(r, size_pt=base_size)
        if m.group(2):  # bold
            r = paragraph.add_run(m.group(2))
            set_run_font(r, size_pt=base_size, bold=True)
        elif m.group(4):  # italic
            r = paragraph.add_run(m.group(4))
            set_run_font(r, size_pt=base_size, italic=True, color=C_MUTED)
        elif m.group(6):  # inline code
            r = paragraph.add_run(m.group(6))
            set_run_font(r, size_pt=base_size - 0.5, font_cn=FONT_MONO,
                         font_en=FONT_MONO, color=C_ORANGE)
        elif m.group(7):  # link
            r = paragraph.add_run(m.group(8))
            set_run_font(r, size_pt=base_size, color=C_ORANGE)
            r.underline = True
        pos = m.end()
    if pos < len(text):
        r = paragraph.add_run(text[pos:])
        set_run_font(r, size_pt=base_size)


# ============================================================
# Markdown 块解析（沿用上游）
# ============================================================
def parse_blocks(md_text, image_refs):
    md_text = re.sub(r"^\[[^\]]+\]:\s*\S+.*$", "", md_text, flags=re.MULTILINE)

    blocks = []
    lines = md_text.split("\n")
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        if stripped == "---":
            blocks.append({"kind": "hr"})
            i += 1
            continue

        m = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if m:
            blocks.append({"kind": "heading", "level": len(m.group(1)),
                           "text": m.group(2).strip()})
            i += 1
            continue

        if stripped.startswith("```"):
            lang = stripped[3:].strip() or "text"
            code_lines = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            i += 1
            blocks.append({"kind": "code", "lang": lang, "lines": code_lines})
            continue

        m_img = re.match(r"^>\s*!\[([^\]]+)\]\[([^\]]+)\]\s*$", stripped)
        if m_img:
            blocks.append({"kind": "image", "alt": m_img.group(1),
                           "ref": m_img.group(2), "via": "ref"})
            i += 1
            continue

        m_img2 = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$", stripped)
        if m_img2:
            blocks.append({"kind": "image", "alt": m_img2.group(1),
                           "path": m_img2.group(2), "via": "inline"})
            i += 1
            continue

        if stripped.startswith(">"):
            quote_lines = []
            while i < n and (lines[i].strip().startswith(">") or
                             lines[i].strip() == ""):
                if lines[i].strip().startswith(">"):
                    quote_lines.append(re.sub(r"^>\s?", "", lines[i]))
                else:
                    quote_lines.append("")
                i += 1
            while quote_lines and not quote_lines[-1].strip():
                quote_lines.pop()
            blocks.append({"kind": "quote", "lines": quote_lines})
            continue

        if "|" in line and i + 1 < n and re.match(
                r"^\s*\|?\s*[-:]+", lines[i + 1].strip()):
            table_lines = [line]
            i += 2
            while i < n and "|" in lines[i] and lines[i].strip():
                table_lines.append(lines[i])
                i += 1
            blocks.append({"kind": "table", "rows": table_lines})
            continue

        if re.match(r"^\s*-\s+", line):
            items = []
            while i < n and re.match(r"^\s*-\s+", lines[i]):
                items.append(re.sub(r"^\s*-\s+", "", lines[i]))
                i += 1
            blocks.append({"kind": "ul", "items": items})
            continue

        if re.match(r"^\s*\d+\.\s+", line):
            items = []
            while i < n and re.match(r"^\s*\d+\.\s+", lines[i]):
                items.append(re.sub(r"^\s*\d+\.\s+", "", lines[i]))
                i += 1
            blocks.append({"kind": "ol", "items": items})
            continue

        para_lines = [line]
        i += 1
        while i < n and lines[i].strip() and not re.match(
                r"^(#{1,6}\s|```|>|\|.*\||\s*-\s+|\s*\d+\.\s+|---\s*$|!\[)",
                lines[i].strip()):
            para_lines.append(lines[i])
            i += 1
        blocks.append({"kind": "p",
                       "text": " ".join(l.strip() for l in para_lines)})

    return blocks


def extract_image_refs(md_text):
    refs = {}
    for m in re.finditer(
            r'^\[([^\]]+)\]:\s*(\S+)(?:\s+"([^"]+)")?',
            md_text, re.MULTILINE):
        refs[m.group(1)] = m.group(2)
    return refs


# ============================================================
# 案例库特有：emoji 小节提升 / 参考资料裁剪
# ============================================================
EMOJI_RE = re.compile(
    "[\\U0001F300-\\U0001FAFF\\U00002600-\\U000027BF\\U0001F000-\\U0001F0FF"
    "\\U0001F100-\\U0001F1FF\\U0001F200-\\U0001F2FF\\u2B00-\\u2BFF\\uFE0F]"
)

REFS_HEADING_RE = re.compile(
    r"^[^\S\n]*" + EMOJI_RE.pattern + r"{0,3}\s*参\s*考\s*资\s*料.*$",
    re.MULTILINE,
)


def promote_emoji_sections(text):
    """「🌟 故事背景」这类 emoji 短独立行 → ## 标题。"""
    out = []
    for line in text.split("\n"):
        s = line.strip()
        # 独立成行、以 emoji 开头、足够短（是标题不是句子）、没有 md 标记
        if (s and EMOJI_RE.match(s) and len(s) <= 40
                and not s.startswith(("#", ">", "-", "|", "!", "```"))
                and not re.match(r"^\d+\.\s", s)
                and s.count(" ") <= 12):
            title = EMOJI_RE.sub("", s).strip()
            if title:
                out.append(f"## {title}")
                continue
        out.append(line)
    return "\n".join(out)


def strip_references(text):
    """裁掉「🔗 参考资料」到文末（红线：正文不出现显式来源行）。"""
    m = REFS_HEADING_RE.search(text)
    if m:
        text = text[:m.start()].rstrip() + "\n"
    return text


# ============================================================
# 红线闸
# ============================================================
def redline_check(md_text, source_name):
    """转换前红线检查。返回 (ok, [问题列表])。"""
    problems = []

    try:
        import meta_scrub
        for hit in meta_scrub.scan(md_text):
            problems.append(f"meta_scrub: {hit}")
    except Exception as e:  # meta_scrub 不可用时退化为只查域名
        print(f"  ⚠ meta_scrub 不可用（{e}），只查自家域名", file=sys.stderr)

    for domain in OWN_DOMAINS:
        if domain in md_text:
            problems.append(f"自家域名出现在正文：{domain}")

    return (not problems), problems


# ============================================================
# docx 渲染（沿用上游出版社预设）
# ============================================================
def add_heading(doc, level, text, chapter_label=None):
    from docx.shared import Pt
    if level == 1:
        if chapter_label:
            p = doc.add_paragraph()
            r = p.add_run(chapter_label)
            set_run_font(r, size_pt=11, color=C_MUTED, font_cn=FONT_CN_HEAD)
            p.paragraph_format.space_after = Pt(2)

        p = doc.add_paragraph()
        clean = re.sub(r"^(第\s*\d+\s*章|附录|后记)\s*", "", text)
        clean = re.sub(r"^\d{2}\s+", "", clean)
        r = p.add_run(clean if clean else text)
        set_run_font(r, size_pt=24, bold=True, color=C_INK, font_cn=FONT_CN_HEAD)
        p.paragraph_format.space_after = Pt(14)
        pPr = p._p.get_or_add_pPr()
        pBdr = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "single")
        bottom.set(qn("w:sz"), "12")
        bottom.set(qn("w:space"), "8")
        bottom.set(qn("w:color"), "C2410C")
        pBdr.append(bottom)
        pPr.append(pBdr)

    elif level == 2:
        p = doc.add_paragraph()
        r = p.add_run(text)
        set_run_font(r, size_pt=17, bold=True, color=C_INK,
                     font_cn=FONT_CN_HEAD)
        p.paragraph_format.space_before = Pt(20)
        p.paragraph_format.space_after = Pt(8)

    elif level == 3:
        p = doc.add_paragraph()
        r = p.add_run(text)
        set_run_font(r, size_pt=13.5, bold=True, color=C_ORANGE,
                     font_cn=FONT_CN_HEAD)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(4)

    else:
        p = doc.add_paragraph()
        r = p.add_run(text)
        set_run_font(r, size_pt=12, bold=True, color=C_INK,
                     font_cn=FONT_CN_HEAD)
        p.paragraph_format.space_before = Pt(8)


def add_paragraph(doc, text):
    p = doc.add_paragraph()
    add_inline_runs(p, text, base_size=11)
    p.paragraph_format.line_spacing = 1.6
    p.paragraph_format.space_after = Pt(6)


def add_italic_subtitle(doc, text):
    p = doc.add_paragraph()
    r = p.add_run(text)
    set_run_font(r, size_pt=11, italic=True, color=C_MUTED,
                 font_cn=FONT_CN_HEAD, font_en="Georgia")
    p.paragraph_format.space_after = Pt(14)


def add_image(doc, image_path, alt_text, max_width_inches=5.8):
    if not image_path or not Path(image_path).exists():
        p = doc.add_paragraph()
        r = p.add_run(f"[未找到图片：{image_path}]")
        set_run_font(r, size_pt=9, italic=True, color=C_ROSE)
        return

    try:
        with PILImage.open(image_path) as img:
            iw, ih = img.size
    except Exception:
        iw, ih = 1400, 900

    width_inches = min(max_width_inches, iw / 150)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run()
    r.add_picture(str(image_path), width=Inches(width_inches))

    if alt_text:
        p_cap = doc.add_paragraph()
        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r_cap = p_cap.add_run(alt_text)
        set_run_font(r_cap, size_pt=9, italic=True, color=C_MUTED,
                     font_cn=FONT_CN_HEAD)
        p_cap.paragraph_format.space_after = Pt(14)


def add_code_block(doc, code_lines):
    p = doc.add_paragraph()
    pPr = p._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), "F5F5F0")
    pPr.append(shd)
    pBdr = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), "16")
    left.set(qn("w:space"), "10")
    left.set(qn("w:color"), "C2410C")
    pBdr.append(left)
    pPr.append(pBdr)

    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.line_spacing = 1.4

    r = p.add_run("\n".join(code_lines))
    set_run_font(r, size_pt=9.5, color=C_INK, font_cn=FONT_MONO,
                 font_en=FONT_MONO)


def add_quote_block(doc, lines):
    first_text = "\n".join(lines)
    if "⚠️" in first_text[:10] or "**⚠️" in first_text:
        border, fill = "BE123C", "FFE4E6"
    elif "💡" in first_text[:10] or "**💡" in first_text:
        border, fill = "D97706", "FEF3C7"
    elif "✅" in first_text[:10] or "**✅" in first_text:
        border, fill = "0E7C66", "CCFBF1"
    else:
        border, fill = "C2410C", "FFF7ED"

    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        p = doc.add_paragraph()
        pPr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), fill)
        pPr.append(shd)
        pBdr = OxmlElement("w:pBdr")
        left = OxmlElement("w:left")
        left.set(qn("w:val"), "single")
        left.set(qn("w:sz"), "20")
        left.set(qn("w:space"), "10")
        left.set(qn("w:color"), border)
        pBdr.append(left)
        pPr.append(pBdr)

        if idx == 0:
            p.paragraph_format.space_before = Pt(8)
        if idx == len(lines) - 1:
            p.paragraph_format.space_after = Pt(8)
        p.paragraph_format.line_spacing = 1.5
        add_inline_runs(p, line, base_size=10.5)


def add_table_block(doc, table_lines):
    rows = []
    for line in table_lines:
        line = line.strip().strip("|")
        cells = [c.strip() for c in line.split("|")]
        rows.append(cells)
    if not rows:
        return

    n_cols = len(rows[0])
    table = doc.add_table(rows=len(rows), cols=n_cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    tbl = table._element
    tblPr = tbl.find(qn("w:tblPr"))
    if tblPr is None:
        tblPr = OxmlElement("w:tblPr")
        tbl.insert(0, tblPr)
    tblBorders = OxmlElement("w:tblBorders")
    for border_name in ("top", "left", "bottom", "right",
                        "insideH", "insideV"):
        b = OxmlElement(f"w:{border_name}")
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), "4")
        b.set(qn("w:color"), "D6D0C4")
        tblBorders.append(b)
    existing = tblPr.find(qn("w:tblBorders"))
    if existing is not None:
        tblPr.remove(existing)
    tblPr.append(tblBorders)

    for row_idx, row_cells in enumerate(rows):
        for col_idx, cell_text in enumerate(row_cells):
            if col_idx >= n_cols:
                continue
            cell = table.rows[row_idx].cells[col_idx]
            cell.text = ""
            p = cell.paragraphs[0]
            cell_text = cell_text.replace("<br>", "\n").replace("\\|", "|")
            for j, segment in enumerate(cell_text.split("\n")):
                if j > 0:
                    p.add_run("\n")
                add_inline_runs(p, segment, base_size=10)
                if row_idx == 0:
                    for r in p.runs:
                        r.bold = True
                        r.font.color.rgb = C_INK
            if row_idx == 0:
                tcPr = cell._tc.get_or_add_tcPr()
                shd = OxmlElement("w:shd")
                shd.set(qn("w:val"), "clear")
                shd.set(qn("w:fill"), "F5F5F0")
                tcPr.append(shd)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER


def add_list_block(doc, items, ordered=False):
    for i, item in enumerate(items, 1):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.line_spacing = 1.5
        p.paragraph_format.space_after = Pt(3)
        prefix = f"{i}. " if ordered else "• "
        r = p.add_run(prefix)
        set_run_font(r, size_pt=11, color=C_ORANGE, bold=True)
        add_inline_runs(p, item, base_size=11)


def render_block(doc, block, image_resolver, chapter_label=None,
                 is_first_h1=False):
    kind = block["kind"]
    if kind == "heading":
        level = block["level"]
        label = chapter_label if (level == 1 and is_first_h1) else None
        add_heading(doc, level, block["text"], chapter_label=label)
    elif kind == "p":
        if re.match(r"^\*[^*]+\*$", block["text"]):
            add_italic_subtitle(doc, block["text"].strip("*"))
        else:
            add_paragraph(doc, block["text"])
    elif kind == "code":
        add_code_block(doc, block["lines"])
    elif kind == "image":
        path = image_resolver(block)
        add_image(doc, path, block["alt"])
    elif kind == "quote":
        add_quote_block(doc, block["lines"])
    elif kind == "table":
        add_table_block(doc, block["rows"])
    elif kind == "ul":
        add_list_block(doc, block["items"], ordered=False)
    elif kind == "ol":
        add_list_block(doc, block["items"], ordered=True)
    elif kind == "hr":
        add_horizontal_line(doc)


# ============================================================
# 封面 / 目录 / 部分隔页
# ============================================================
def add_cover(doc, title, subtitle, author, extra_info=None):
    for _ in range(4):
        doc.add_paragraph()

    if extra_info:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(extra_info)
        set_run_font(r, size_pt=10, color=C_MUTED, font_cn=FONT_CN_HEAD)
        p.paragraph_format.space_after = Pt(12)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(title)
    set_run_font(r, size_pt=40, bold=True, color=C_INK,
                 font_cn=FONT_CN_HEAD, font_en="Georgia")
    p.paragraph_format.space_after = Pt(20)

    if subtitle:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(subtitle)
        set_run_font(r, size_pt=14, color=C_MUTED, font_cn=FONT_CN_HEAD)
        p.paragraph_format.space_after = Pt(60)

    if author:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run("作  者")
        set_run_font(r, size_pt=10, color=C_MUTED, font_cn=FONT_CN_HEAD)
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(author)
        set_run_font(r, size_pt=18, bold=True, color=C_INK,
                     font_cn=FONT_CN_HEAD)

    add_page_break(doc)


def add_toc(doc, toc_items):
    """toc_items: list of (level, label, title)；level 1=部 2=案例"""
    p = doc.add_paragraph()
    r = p.add_run("目  录")
    set_run_font(r, size_pt=20, bold=True, color=C_INK, font_cn=FONT_CN_HEAD)
    p.paragraph_format.space_after = Pt(20)

    for level, label, title in toc_items:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.5 if level == 1 else 1.4)
        p.paragraph_format.line_spacing = 1.7
        p.paragraph_format.space_after = Pt(0)
        if label:
            r1 = p.add_run(label + "  ")
            set_run_font(r1, size_pt=10 if level == 1 else 9, color=C_MUTED,
                         font_cn=FONT_CN_HEAD)
        r2 = p.add_run(title)
        if level == 1:
            r2.bold = True
        set_run_font(r2, size_pt=13 if level == 1 else 11.5, color=C_INK)

    add_page_break(doc)


def add_part_divider(doc, part_label, part_title):
    """部（按变现模式）分隔页"""
    for _ in range(6):
        doc.add_paragraph()

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(part_label)
    set_run_font(r, size_pt=12, color=C_ORANGE, font_cn=FONT_CN_HEAD)
    p.paragraph_format.space_after = Pt(10)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(part_title)
    set_run_font(r, size_pt=28, bold=True, color=C_INK, font_cn=FONT_CN_HEAD)

    add_horizontal_line(doc, "C2410C")
    add_page_break(doc)


# ============================================================
# 页面设置（沿用上游）
# ============================================================
def setup_page(doc, page_size="book"):
    section = doc.sections[0]
    if page_size == "book":
        section.page_width = Cm(17.6)
        section.page_height = Cm(24.0)
        section.top_margin = Cm(2.2)
        section.bottom_margin = Cm(2.2)
        section.left_margin = Cm(2.0)
        section.right_margin = Cm(2.0)
    else:
        section.page_width = Cm(21.0)
        section.page_height = Cm(29.7)
        section.top_margin = Cm(2.5)
        section.bottom_margin = Cm(2.5)
        section.left_margin = Cm(2.5)
        section.right_margin = Cm(2.5)

    style = doc.styles["Normal"]
    style.font.name = FONT_CN_BODY
    style.font.size = Pt(11)
    rPr = style.element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), FONT_CN_BODY)
    rFonts.set(qn("w:ascii"), FONT_EN)
    rFonts.set(qn("w:hAnsi"), FONT_EN)


def add_header_footer(doc, header_text=""):
    section = doc.sections[0]

    if header_text:
        header = section.header
        p = header.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r = p.add_run(header_text)
        set_run_font(r, size_pt=9, italic=True, color=C_MUTED,
                     font_cn=FONT_CN_HEAD)

    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run()
    fldChar = OxmlElement("w:fldChar")
    fldChar.set(qn("w:fldCharType"), "begin")
    r._r.append(fldChar)
    instrText = OxmlElement("w:instrText")
    instrText.text = "PAGE"
    r._r.append(instrText)
    fldChar2 = OxmlElement("w:fldChar")
    fldChar2.set(qn("w:fldCharType"), "end")
    r._r.append(fldChar2)
    set_run_font(r, size_pt=9, color=C_MUTED, font_cn=FONT_CN_HEAD)


# ============================================================
# 案例库元数据：草稿名 → 案例
# ============================================================
def load_case_lookup():
    """返回 {case_id: case_dict}，读不到返回空表。"""
    try:
        import case_store
        return {c["id"]: c for c in case_store.load_cases()}
    except Exception as e:
        print(f"  ⚠ case_store 不可用（{e}），按 md 原文转换", file=sys.stderr)
        return {}


def case_chapter_title(md_path, lookup):
    """书模式章标题：优先案例库 name，回退 md 首个 H1。"""
    case = lookup.get(md_path.stem)
    if case and case.get("name"):
        return str(case["name"])
    text = md_path.read_text(encoding="utf-8")
    m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return m.group(1).strip() if m else md_path.stem


def case_model(md_path, lookup):
    case = lookup.get(md_path.stem)
    if case:
        models = case.get("models") or []
        if models:
            return str(models[0])
        return "未标注模式"
    return "未标注模式"


# ============================================================
# 主流程
# ============================================================
def preprocess_md(md_text, keep_refs=False):
    """通用预处理：参考资料裁剪（先裁，防止 emoji 提升改写标题行）
    + emoji 小节提升。"""
    text = md_text
    if not keep_refs:
        text = strip_references(text)
    text = promote_emoji_sections(text)
    return text


def render_one_md(doc, md_path, lookup, images_dir=None, chapter_label=None,
                  chapter_title_override=None, keep_refs=False,
                  is_last=False, book_mode=False):
    md_text = md_path.read_text(encoding="utf-8")
    md_text = preprocess_md(md_text, keep_refs=keep_refs)

    # 书模式：H1 统一改成案例库名（标题=产品说明口径）
    if chapter_title_override:
        md_text = re.sub(r"^#\s+.+$", f"# {chapter_title_override}",
                         md_text, count=1, flags=re.MULTILINE)
        # 若原文没有 H1，在开头补
        if not re.search(r"^#\s+", md_text, re.MULTILINE):
            md_text = f"# {chapter_title_override}\n\n" + md_text

    image_refs = extract_image_refs(md_text)
    blocks = parse_blocks(md_text, image_refs)

    def make_resolver(md_p, refs):
        md_dir = md_p.parent

        def resolve(block):
            if block.get("via") == "inline":
                p = block["path"]
                cand = Path(p)
                if not cand.is_absolute():
                    cand = md_dir / p
                if not cand.exists() and images_dir:
                    cand = Path(images_dir) / Path(p).name
                return str(cand) if cand.exists() else None
            else:
                ref = block.get("ref", "")
                path_str = refs.get(ref)
                if path_str:
                    cand = Path(path_str)
                    if not cand.is_absolute():
                        cand = md_dir / path_str
                    if not cand.exists() and images_dir:
                        cand = Path(images_dir) / Path(path_str).name
                    return str(cand) if cand.exists() else None
                return None
        return resolve

    resolver = make_resolver(md_path, image_refs)

    n_imgs = sum(1 for b in blocks if b["kind"] == "image")
    n_secs = sum(1 for b in blocks if b["kind"] == "heading"
                 and b["level"] == 2)
    text_chars = sum(len(b.get("text", "")) for b in blocks
                     if b["kind"] == "p")
    print(f"  ✓ {md_path.name}  ~{text_chars} 字 · {n_secs} 小节 · "
          f"{n_imgs} 图")

    is_first_h1 = True
    for b in blocks:
        render_block(doc, b, resolver, chapter_label=chapter_label,
                     is_first_h1=is_first_h1)
        if b["kind"] == "heading" and b["level"] == 1:
            is_first_h1 = False

    if book_mode and not is_last:
        add_page_break(doc)


def build_book(md_files, output, lookup, images_dir=None, title=None,
               subtitle=None, author=None, extra_info=None, by_model=False,
               keep_refs=False, page_size="book"):
    # 分组：by_model 时按模式分部，否则全部一个隐式部
    groups = []  # [(part_label, part_title, [(md, chapter_title), ...])]
    if by_model:
        buckets = {}
        order = []
        for md in md_files:
            model = case_model(md, lookup)
            if model not in buckets:
                buckets[model] = []
                order.append(model)
            buckets[model].append(md)
        for i, model in enumerate(order, 1):
            mds = buckets[model]
            groups.append((f"第 {i} 部", model,
                           [(m, case_chapter_title(m, lookup)) for m in mds]))
    else:
        groups.append(("案例", "",
                       [(m, case_chapter_title(m, lookup)) for m in md_files]))

    doc = Document()
    setup_page(doc, page_size=page_size)
    add_header_footer(doc, header_text=title or "")

    if title:
        add_cover(doc, title, subtitle, author, extra_info)

    # 两级目录：部 → 案例
    toc_items = []
    case_no = 0
    for part_label, part_title, items in groups:
        if by_model:
            toc_items.append((1, part_label, part_title))
        for _, ctitle in items:
            case_no += 1
            toc_items.append((2, f"{case_no:02d}", ctitle))
    if toc_items:
        add_toc(doc, toc_items)

    total = sum(len(items) for _, _, items in groups)
    done = 0
    for part_label, part_title, items in groups:
        if by_model and part_title:
            add_part_divider(doc, part_label, part_title)
        for md, ctitle in items:
            done += 1
            label = f"案例 {done:02d} / {total:02d}"
            render_one_md(doc, md, lookup, images_dir=images_dir,
                          chapter_label=label,
                          chapter_title_override=ctitle if title else None,
                          keep_refs=keep_refs, is_last=(done == total),
                          book_mode=bool(title))

    doc.save(output)
    size_mb = Path(output).stat().st_size / 1024 / 1024
    print(f"\n✨ 完成 · {output}  ({size_mb:.1f} MB)")


def main():
    ap = argparse.ArgumentParser(
        description="案例库 md → 出版社级 docx（审校稿 / 合集书）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("md_files", nargs="+", help="一个或多个案例草稿 md")
    ap.add_argument("-o", "--output", help="输出 docx 路径")
    ap.add_argument("--images-dir", help="图片所在目录")
    ap.add_argument("--book", action="store_true",
                    help="书模式：封面+目录+页眉页脚+章节分页")
    ap.add_argument("--by-model", action="store_true",
                    help="书模式下按案例库 models（变现模式）自动分部")
    ap.add_argument("--title", help="书名（书模式建议填）")
    ap.add_argument("--subtitle", help="副标题")
    ap.add_argument("--author", help="作者")
    ap.add_argument("--extra-info", help="封面顶部小字")
    ap.add_argument("--page-size", choices=["book", "a4"], default="book",
                    help="页面规格：book=大 32 开 / a4=A4")
    ap.add_argument("--keep-refs", action="store_true",
                    help="保留「参考资料」一节（默认裁掉，红线）")
    ap.add_argument("--force", action="store_true",
                    help="红线闸命中后仍强行转换（默认拒绝）")
    args = ap.parse_args()

    md_files = [Path(f) for f in args.md_files]
    missing = [str(m) for m in md_files if not m.exists()]
    if missing:
        print(f"❌ 找不到：{', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    lookup = load_case_lookup()

    # 红线闸：逐篇检查
    print("\n=== 红线检查 ===")
    blocked = []
    for md in md_files:
        text = md.read_text(encoding="utf-8")
        ok, problems = redline_check(text, md.name)
        if not ok:
            blocked.append((md.name, problems))
    if blocked:
        for name, probs in blocked:
            for p_ in probs:
                print(f"  ⛔ {name}: {p_}")
        if not args.force:
            print(f"\n❌ {len(blocked)} 篇红线未过，已拒绝转换"
                  f"（确认要转就加 --force）", file=sys.stderr)
            sys.exit(2)
        print("\n⚠ --force 已放行，以上红线问题原样带入 docx！")

    output = args.output
    if not output:
        if len(md_files) == 1:
            output = str(md_files[0].with_suffix(".docx"))
        else:
            output = "case-book.docx"

    if args.book and not args.title:
        print("\n=== 构建 docx（书模式未给 --title，无封面）===\n")
    else:
        print(f"\n=== 构建 docx ===\n")

    if args.book:
        build_book(
            md_files, output, lookup,
            images_dir=args.images_dir,
            title=args.title, subtitle=args.subtitle, author=args.author,
            extra_info=args.extra_info, by_model=args.by_model,
            keep_refs=args.keep_refs, page_size=args.page_size,
        )
    else:
        doc = Document()
        setup_page(doc, page_size=args.page_size)
        render_one_md(doc, md_files[0], lookup, images_dir=args.images_dir,
                      keep_refs=args.keep_refs, is_last=True, book_mode=False)
        doc.save(output)
        size_mb = Path(output).stat().st_size / 1024 / 1024
        print(f"\n✨ 完成 · {output}  ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
