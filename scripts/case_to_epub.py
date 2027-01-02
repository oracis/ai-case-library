#!/usr/bin/env python3
"""
case_to_epub.py — 案例库 md → 标准 EPUB3（电子书版）

与 scripts/case_to_docx.py 同一路数（emoji 小节提升 / 参考资料裁剪 /
红线闸 / --by-model 按变现模式分部），区别只在打包层：

- 上游 huashu-md-html 的 md_to_epub.py 依赖 pandoc + ebooklib，本机都没有；
  这里改用 stdlib zipfile 手打 EPUB3 容器 + 自带 md→XHTML 渲染
  （复用 case_to_docx 的 parse_blocks），**零第三方依赖**。
- 产物是标准 EPUB3（mimetype 未压缩置首 + container.xml + OPF +
  nav.xhtml + toc.ncx），微信读书 / Apple Books / Calibre 均可打开。

用法
----
# 单篇 → 单章 EPUB
python -X utf8 scripts/case_to_epub.py drafts/bilibili/headshotpro.md \\
    --title "HeadshotPro" -o headshotpro.epub

# 合集书：按变现模式自动分部，部→案例两级目录，--pdf 一键双出 PDF 版
python -X utf8 scripts/case_to_epub.py drafts/bilibili/*.md --by-model \\
    --title "海外软件生意案例集" --author "oracis" \\
    --cover cover.jpg --pdf -o case-book.epub

依赖：无（仅 Python 标准库）
"""

import argparse
import datetime as _dt
import html as _html
import mimetypes
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent  # bootstrap-allow: 独立工具需兼容被复制到任意目录运行
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

# 单一源：预处理 / 红线闸 / 案例元数据 全部复用 case_to_docx
from case_to_docx import (  # noqa: E402
    OWN_DOMAINS,
    case_chapter_title,
    case_model,
    extract_image_refs,
    load_case_lookup,
    parse_blocks,
    preprocess_md,
    redline_check,
)

EPUB_CSS = """\
@charset "utf-8";

body {
    font-family: "Source Han Serif SC", "Noto Serif CJK SC",
                 "PingFang SC", "Songti SC", Georgia, serif;
    line-height: 1.8;
    color: #1a1a1a;
    margin: 0 4%;
    padding: 0;
    text-align: justify;
    text-justify: inter-ideograph;
    word-wrap: break-word;
}

h1, h2, h3, h4 {
    font-weight: bold;
    line-height: 1.4;
    color: #1a1a1a;
    page-break-after: avoid;
    page-break-inside: avoid;
}

h1 {
    font-size: 1.6em;
    margin: 2em 0 0.8em;
    padding-bottom: 0.3em;
    border-bottom: 2px solid #c2410c;
    page-break-before: always;
}

h2 {
    font-size: 1.3em;
    margin: 1.5em 0 0.6em;
    color: #c2410c;
}

h3 {
    font-size: 1.12em;
    margin: 1.2em 0 0.5em;
}

p { margin: 0.6em 0; text-indent: 0; }

a { color: #c2410c; text-decoration: none; }

ul, ol { margin: 0.8em 0; padding-left: 1.6em; }
li { margin: 0.3em 0; }

blockquote {
    margin: 1em 0;
    padding: 0.6em 1em;
    background: #f7f5f0;
    border-left: 3px solid #c2410c;
    color: #4a4a4a;
}

blockquote p { margin: 0.3em 0; }

code {
    font-family: "JetBrains Mono", Menlo, Consolas, monospace;
    font-size: 0.92em;
    background: #f3f0e9;
    padding: 0.1em 0.35em;
    border-radius: 2px;
}

pre {
    font-family: "JetBrains Mono", Menlo, Consolas, monospace;
    font-size: 0.88em;
    background: #f5f5f0;
    border-left: 3px solid #c2410c;
    padding: 0.8em 1em;
    margin: 1em 0;
    line-height: 1.55;
    white-space: pre-wrap;
    word-wrap: break-word;
    overflow-wrap: break-word;
    page-break-inside: avoid;
}

pre code { background: transparent; padding: 0; border-radius: 0; }

table {
    border-collapse: collapse;
    width: 100%;
    margin: 1em 0;
    font-size: 0.94em;
    page-break-inside: avoid;
}

th, td {
    border: 1px solid #d6d0c4;
    padding: 0.45em 0.7em;
    text-align: left;
    vertical-align: top;
}

th { background: #f5f0e6; font-weight: bold; color: #1a1a1a; }

img {
    max-width: 100%;
    height: auto;
    display: block;
    margin: 1em auto;
}

hr { border: 0; border-top: 1px solid #d6d0c4; margin: 2em 0; }

.part-page { text-align: center; margin: 6em 0; }
.part-label { color: #c2410c; font-size: 1em; letter-spacing: 0.2em; }
.part-title { font-size: 2em; font-weight: bold; margin-top: 0.8em; }
"""


# ============================================================
# 内联渲染（XHTML 安全：先转义再套标签）
# ============================================================
INLINE_PATTERN = re.compile(
    r"(\*\*([^*]+)\*\*)"
    r"|(\*([^*\n]+)\*)"
    r"|(`([^`]+)`)"
    r"|(\[([^\]]+)\]\(([^)]+)\))"
)


def _esc(s):
    return _html.escape(s, quote=True)


def render_inline(text):
    out = []
    pos = 0
    for m in INLINE_PATTERN.finditer(text):
        out.append(_esc(text[pos:m.start()]))
        if m.group(2):  # **bold**
            out.append(f"<strong>{_esc(m.group(2))}</strong>")
        elif m.group(4):  # *italic*
            out.append(f"<em>{_esc(m.group(4))}</em>")
        elif m.group(6):  # `code`
            out.append(f"<code>{_esc(m.group(6))}</code>")
        elif m.group(7):  # [text](url)
            out.append(f'<a href="{_esc(m.group(8))}">{_esc(m.group(7))}</a>')
        pos = m.end()
    out.append(_esc(text[pos:]))
    return "".join(out)


# ============================================================
# 块 → XHTML（复用 case_to_docx.parse_blocks 的结构化块）
# ============================================================
class ImagePool:
    """本地图片 → epub 内部路径登记表。"""

    def __init__(self):
        self.entries = {}  # resolved Path -> (epub_path, bytes, mime)

    def resolve_and_register(self, block, md_dir, images_dir):
        """返回 epub 内部相对路径（images/img-NNN.ext）或 None。"""
        path = None
        if block.get("via") == "inline":
            cand = Path(block["path"])
            if not cand.is_absolute():
                cand = md_dir / cand
            if not cand.exists() and images_dir:
                cand = Path(images_dir) / cand.name
            if cand.exists():
                path = cand
        else:  # 引用式
            ref = block.get("ref", "")
            # 引用定义已在 parse_blocks 前由 extract_image_refs 提供，
            # 这里只处理直接命中的情况
            cand = Path(ref)
            if not cand.is_absolute():
                cand = md_dir / cand
            if cand.exists():
                path = cand
        if path is None:
            return None
        path = path.resolve()
        if path in self.entries:
            return self.entries[path][0]
        n = len(self.entries) + 1
        ext = path.suffix.lower().lstrip(".") or "png"
        if ext == "jpg":
            ext = "jpeg"
        epub_path = f"images/img-{n:03d}.{ext}"
        mime = mimetypes.guess_type(path)[0] or f"image/{ext}"
        self.entries[path] = (epub_path, path.read_bytes(), mime)
        return epub_path


def blocks_to_xhtml(md_text, md_dir, pool, images_dir=None):
    """md 文本 → XHTML body 片段。图片登记进 pool。"""
    # 剥掉引用式图片定义行（解析器当脚注处理）
    md_text = re.sub(r"^\[[^\]]+\]:\s*\S+.*$", "", md_text, flags=re.MULTILINE)
    image_refs = extract_image_refs(md_text)
    blocks = parse_blocks(md_text, image_refs)
    out = []
    for b in blocks:
        kind = b["kind"]
        if kind == "heading":
            level = min(b["level"], 6)
            out.append(f"<h{level}>{render_inline(b['text'])}</h{level}>")
        elif kind == "p":
            out.append(f"<p>{render_inline(b['text'])}</p>")
        elif kind == "code":
            out.append(f"<pre><code>{_esc(chr(10).join(b['lines']))}</code></pre>")
        elif kind == "image":
            src = pool.resolve_and_register(b, md_dir, images_dir)
            if src:
                out.append(f'<p><img src="{src}" alt="{_esc(b.get("alt", ""))}" /></p>')
            else:
                out.append(f'<p><em>[图片缺失：{_esc(b.get("alt") or b.get("path") or b.get("ref", ""))}]</em></p>')
        elif kind == "quote":
            inner = "".join(
                f"<p>{render_inline(ln)}</p>" for ln in b["lines"] if ln.strip())
            out.append(f"<blockquote>{inner}</blockquote>")
        elif kind == "table":
            rows = []
            for line in b["rows"]:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                rows.append(cells)
            if not rows:
                continue
            n_cols = len(rows[0])
            head = "".join(f"<th>{render_inline(c)}</th>" for c in rows[0][:n_cols])
            body_rows = []
            for r in rows[1:]:
                tds = "".join(f"<td>{render_inline(c)}</td>" for c in r[:n_cols])
                body_rows.append(f"<tr>{tds}</tr>")
            out.append(
                "<table><thead><tr>" + head + "</tr></thead><tbody>"
                + "".join(body_rows) + "</tbody></table>")
        elif kind == "ul":
            lis = "".join(f"<li>{render_inline(i)}</li>" for i in b["items"])
            out.append(f"<ul>{lis}</ul>")
        elif kind == "ol":
            lis = "".join(f"<li>{render_inline(i)}</li>" for i in b["items"])
            out.append(f"<ol>{lis}</ol>")
        elif kind == "hr":
            out.append("<hr />")
    return "\n".join(out)


def xhtml_page(title, body_inner, lang="zh-CN"):
    safe_title = _esc(title)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}" lang="{lang}">\n'
        "<head>\n"
        f"<title>{safe_title}</title>\n"
        '<link rel="stylesheet" type="text/css" href="style/main.css" />\n'
        "</head>\n"
        f"<body>\n{body_inner}\n</body>\n</html>\n"
    )


# ============================================================
# EPUB3 容器（stdlib zipfile 手打）
# ============================================================
def write_epub(out_path, *, title, author, lang, description, pubdate,
               chapters, part_pages, images, css, cover, toc_nested):
    """chapters: [(file_name, xhtml_str)]; part_pages: [(file_name, xhtml_str)]
    images: [(epub_path, bytes, mime)]; cover: (epub_path, bytes, mime) | None
    toc_nested: [(part_label, part_title, [(ch_title, ch_file_name)])]
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    uid = f"urn:uuid:{uuid.uuid4()}"
    modified = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- manifest 条目 ----
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav" />',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml" />',
        '<item id="css" href="style/main.css" media-type="text/css" />',
    ]
    for fn, _x in part_pages + chapters:
        iid = fn.replace(".", "-").replace("/", "-")
        manifest.append(f'<item id="{iid}" href="{fn}" media-type="application/xhtml+xml" />')
    for epub_path, _b, mime in images:
        iid = epub_path.replace(".", "-").replace("/", "-")
        manifest.append(f'<item id="{iid}" href="{epub_path}" media-type="{mime}" />')
    if cover:
        c_path, _b, c_mime = cover
        manifest.append(f'<item id="cover-image" href="{c_path}" media-type="{c_mime}" properties="cover-image" />')

    # ---- spine 顺序：封面页(有) → 各部/各章 ----
    spine_ids = []
    if cover:
        spine_ids.append("cover-page")
    for fn, _x in part_pages + chapters:
        spine_ids.append(fn.replace(".", "-").replace("/", "-"))

    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{lang}">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">{uid}</dc:identifier>
    <dc:title>{_esc(title)}</dc:title>
    <dc:language>{lang}</dc:language>
    <dc:creator>{_esc(author)}</dc:creator>
    <dc:description>{_esc(description)}</dc:description>
    <dc:date>{pubdate}</dc:date>
    <meta property="dcterms:modified">{modified}</meta>
  </metadata>
  <manifest>
    {chr(10).join("    " + m for m in manifest)}
  </manifest>
  <spine toc="ncx">
    {chr(10).join("    " + f'<itemref idref="{i}" />' for i in spine_ids)}
  </spine>
</package>
"""

    container = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml" />
  </rootfiles>
</container>
"""

    with zipfile.ZipFile(out_path, "w") as zf:
        # mimetype 必须是第一条且不压缩
        zf.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip",
                    compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style/main.css", css, zipfile.ZIP_DEFLATED)
        for epub_path, b, _mime in images:
            zf.writestr("OEBPS/" + epub_path, b, zipfile.ZIP_DEFLATED)
        if cover:
            zf.writestr("OEBPS/" + cover[0], cover[1], zipfile.ZIP_DEFLATED)
            zf.writestr("OEBPS/cover-page.xhtml", xhtml_page(
                title, '<div class="cover-page">'
                       f'<img src="{cover[0]}" alt="cover" /></div>', lang),
                zipfile.ZIP_DEFLATED)
        for fn, x in part_pages:
            zf.writestr("OEBPS/" + fn, x, zipfile.ZIP_DEFLATED)
        for fn, x in chapters:
            zf.writestr("OEBPS/" + fn, x, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", build_nav(title, lang, toc_nested),
                    zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", build_ncx(uid, title, toc_nested),
                    zipfile.ZIP_DEFLATED)
    return out_path


def build_nav(title, lang, toc_nested):
    """EPUB3 导航页：有分部时部→案例两级嵌套，否则扁平。"""
    has_parts = any(lbl for lbl, _t, _e in toc_nested)
    if has_parts:
        lis = []
        for lbl, ptitle, entries in toc_nested:
            if lbl:
                inner_ol = "".join(
                    f'<li><a href="{fn}">{_esc(t)}</a></li>'
                    for t, fn in entries)
                lis.append(
                    f'<li><a href="{_part_fn(toc_nested, lbl, ptitle)}">'
                    f"{_esc(lbl)}{_esc(' · ' + ptitle if ptitle else '')}</a>"
                    f"<ol>{inner_ol}</ol></li>")
            else:
                lis.extend(f'<li><a href="{fn}">{_esc(t)}</a></li>'
                           for t, fn in entries)
        items = "".join(lis)
    else:
        items = "".join(
            f'<li><a href="{fn}">{_esc(t)}</a></li>'
            for _lbl, _pt, entries in toc_nested for t, fn in entries)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang}" lang="{lang}">\n'
        "<head><title>目录</title>"
        '<link rel="stylesheet" type="text/css" href="style/main.css" /></head>\n'
        f'<body><nav epub:type="toc" id="toc"><h1>{_esc(title)}</h1>\n'
        f"<ol>{items}</ol></nav></body>\n</html>\n"
    )


def _part_fn(toc_nested, lbl, ptitle):
    """从 toc_nested 反查部页文件名（part_pages 按 gi 顺序 part_XX.xhtml）。"""
    for i, (l2, _t2, _e2) in enumerate(toc_nested, 1):
        if l2 == lbl and (not ptitle or _t2 == ptitle):
            return f"part_{i:02d}.xhtml"
    return f"part_01.xhtml"


def build_ncx(uid, title, toc_nested):
    """EPUB2 兼容导航：部→案例两级 navPoint。"""
    points = []
    order = [0]

    def nav_point(pid, label, src, children_xml=""):
        order[0] += 1
        return (f'<navPoint id="{pid}" playOrder="{order[0]}">'
                f'<navLabel><text>{_esc(label)}</text></navLabel>'
                f'<content src="{src}" />{children_xml}</navPoint>')

    for gi, (lbl, ptitle, entries) in enumerate(toc_nested, 1):
        if lbl:
            children = "".join(
                nav_point(f"np-ch-{fn.replace('.', '-')}", t, fn)
                for t, fn in entries)
            points.append(nav_point(f"np-part-{gi:02d}",
                                    f"{lbl} · {ptitle}" if ptitle else lbl,
                                    f"part_{gi:02d}.xhtml", children))
        else:
            points.extend(
                nav_point(f"np-ch-{fn.replace('.', '-')}", t, fn)
                for t, fn in entries)

    return f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head>
    <meta name="dtb:uid" content="{uid}" />
    <meta name="dtb:depth" content="2" />
    <meta name="dtb:totalPageCount" content="0" />
    <meta name="dtb:maxPageNumber" content="0" />
  </head>
  <docTitle><text>{_esc(title)}</text></docTitle>
  <navMap>{"".join(points)}</navMap>
</ncx>
"""


# ============================================================
# PDF 双出（--pdf：EPUB 内容按 spine 顺序用 Edge/Chrome 无头打印）
# ============================================================
BROWSER_CANDIDATES = [
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
]


def find_browser():
    for p in BROWSER_CANDIDATES:
        if Path(p).exists():
            return p
    for name in ("msedge", "chrome", "chromium"):
        w = shutil.which(name)
        if w:
            return w
    return None


def export_pdf(flow, css, book_title, pdf_path, lang="zh-CN"):
    """flow: spine 顺序 [(kind, file_name, xhtml)]；kind ∈ part/chap。
    拼成单页 HTML（每部/每章强制换页）后用浏览器无头打印成 PDF。
    临时 HTML 与 PDF 同目录同名（.tmp.html），打完即删。"""
    browser = find_browser()
    if not browser:
        print("  ⚠ 未找到 Edge/Chrome，跳过 PDF 导出", file=sys.stderr)
        return None

    sections = []
    for kind, _fn, x in flow:
        body = x.split("<body>")[1].rsplit("</body>")[0]
        cls = "pdf-part" if kind == "part" else "pdf-chap"
        sections.append(f'<section class="{cls}">{body}</section>')
    html_doc = (
        '<!DOCTYPE html>\n<html lang="' + lang + '">'
        '<head><meta charset="utf-8">'
        f"<title>{_esc(book_title)}</title>"
        "<style>" + css +
        "section.pdf-part{page-break-before:always;}"
        "section.pdf-chap{page-break-before:always;}"
        "section.pdf-chap h1{page-break-before:auto;}"
        "section:first-child{page-break-before:auto;}"
        "@page{margin:18mm 16mm;}"
        "</style></head><body>"
        + "".join(sections) + "</body></html>")

    tmp_html = pdf_path.with_suffix(".tmp.html")
    tmp_html.write_text(html_doc, encoding="utf-8")
    try:
        cmd = [browser, "--headless", "--disable-gpu",
               "--no-pdf-header-footer",
               f"--print-to-pdf={pdf_path.resolve()}",
               tmp_html.resolve().as_uri()]
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=120)
        if not pdf_path.exists():
            tail = (proc.stderr or "")[-300:]
            print(f"  ⚠ PDF 未产出：{tail}", file=sys.stderr)
            return None
        return pdf_path
    finally:
        tmp_html.unlink(missing_ok=True)


# ============================================================
# 组书主流程
# ============================================================
def render_chapter(md_path, lookup, pool, images_dir=None, keep_refs=False,
                   title_override=None, lang="zh-CN"):
    """返回 (chapter_title, file_name, xhtml_str)。"""
    md_text = md_path.read_text(encoding="utf-8")
    md_text = preprocess_md(md_text, keep_refs=keep_refs)

    if title_override:
        if re.search(r"^#\s+", md_text, re.MULTILINE):
            md_text = re.sub(r"^#\s+.+$", f"# {title_override}",
                             md_text, count=1, flags=re.MULTILINE)
        else:
            md_text = f"# {title_override}\n\n" + md_text
        chapter_title = title_override
    else:
        m = re.search(r"^#\s+(.+)$", md_text, re.MULTILINE)
        chapter_title = m.group(1).strip() if m else md_path.stem

    md_dir = md_path.parent
    body = blocks_to_xhtml(md_text, md_dir, pool, images_dir)
    # 章页内不重复 H1（wrap 时统一加）
    body = re.sub(r"^<h1>[^<]*</h1>\s*", "", body, count=1)
    x = xhtml_page(chapter_title, f"<h1>{_esc(chapter_title)}</h1>\n{body}", lang)
    return chapter_title, x


def main():
    ap = argparse.ArgumentParser(
        description="案例库 md → 标准 EPUB3（零第三方依赖）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("md_files", nargs="+", help="一个或多个案例草稿 md")
    ap.add_argument("-o", "--output", help="输出 epub 路径（默认 <首个md>.epub）")
    ap.add_argument("--by-model", action="store_true",
                    help="按案例库 models（变现模式）自动分部")
    ap.add_argument("--title", help="书名（默认取首个 H1）")
    ap.add_argument("--author", default="oracis", help="作者（默认 oracis）")
    ap.add_argument("--cover", help="封面图（jpg/png）")
    ap.add_argument("--description", default="", help="元数据描述")
    ap.add_argument("--lang", default="zh-CN", help="语言代码（默认 zh-CN）")
    ap.add_argument("--images-dir", help="图片基准目录（默认 md 所在目录）")
    ap.add_argument("--keep-refs", action="store_true",
                    help="保留「参考资料」一节（默认裁掉，红线）")
    ap.add_argument("--force", action="store_true",
                    help="红线闸命中后仍强行转换（默认拒绝）")
    ap.add_argument("--pdf", action="store_true",
                    help="一键双出：同时用 Edge/Chrome 无头打印一份 PDF 版"
                         "（与 epub 同名 .pdf）")
    ap.add_argument("--pdf-output", help="PDF 输出路径（默认与 epub 同名）")
    args = ap.parse_args()

    md_files = [Path(f) for f in args.md_files]
    missing = [str(m) for m in md_files if not m.exists()]
    if missing:
        print(f"❌ 找不到：{', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    lookup = load_case_lookup()

    # ---- 红线闸（与 docx 同一口径）----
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
        print("\n⚠ --force 已放行，以上红线问题原样带入 epub！")

    # ---- 分组 ----
    if args.by_model:
        buckets, order = {}, []
        for md in md_files:
            model = case_model(md, lookup)
            if model not in buckets:
                buckets[model] = []
                order.append(model)
            buckets[model].append(md)
        groups = [(model, buckets[m]) for m in order]
    else:
        groups = [(None, md_files)]

    pool = ImagePool()
    chapters = []          # [(title, file_name, xhtml_str)]
    part_pages = []        # [(file_name, xhtml_str)]
    toc_nested = []        # [(part_label, part_title, [(title, file_name)])]
    flow = []              # spine 顺序（PDF 双出用）: (kind, file_name, xhtml)
    n = 0
    print("\n=== 渲染章节 ===")
    for gi, (model, mds) in enumerate(groups, 1):
        group_entries = []
        if model:
            part_fn = f"part_{gi:02d}.xhtml"
            part_x = xhtml_page(
                f"第 {gi} 部 · {model}",
                f'<div class="part-page"><p class="part-label">第 {gi} 部</p>'
                f'<p class="part-title">{_esc(model)}</p></div>',
                args.lang)
            part_pages.append((part_fn, part_x))
            flow.append(("part", part_fn, part_x))
        for md in mds:
            n += 1
            override = case_chapter_title(md, lookup) if args.title else None
            ctitle, x = render_chapter(md, lookup, pool,
                                       images_dir=args.images_dir,
                                       keep_refs=args.keep_refs,
                                       title_override=override,
                                       lang=args.lang)
            fn = f"chap_{n:02d}.xhtml"
            chapters.append((ctitle, fn, x))
            flow.append(("chap", fn, x))
            group_entries.append((ctitle, fn))
            print(f"  ✓ {md.name} → {fn}  {ctitle}")
        toc_nested.append((f"第 {gi} 部" if model else "", model or "",
                           group_entries))

    # ---- 封面 ----
    cover = None
    if args.cover:
        cpath = Path(args.cover).resolve()
        if cpath.exists():
            ext = cpath.suffix.lower().lstrip(".") or "png"
            if ext == "jpg":
                ext = "jpeg"
            cover = (f"images/cover.{ext}", cpath.read_bytes(),
                     mimetypes.guess_type(cpath)[0] or f"image/{ext}")
        else:
            print(f"  ⚠ 封面不存在，跳过：{cpath}", file=sys.stderr)

    images = [v for v in pool.entries.values()]

    book_title = args.title
    if not book_title:
        first_h1 = re.search(r"^#\s+(.+)$",
                             md_files[0].read_text(encoding="utf-8"),
                             re.MULTILINE)
        book_title = (case_chapter_title(md_files[0], lookup)
                      if lookup else (first_h1.group(1).strip() if first_h1
                                      else md_files[0].stem))

    output = (Path(args.output) if args.output
              else md_files[0].with_suffix(".epub"))
    pubdate = _dt.date.today().isoformat()

    write_epub(output, title=book_title, author=args.author, lang=args.lang,
               description=args.description, pubdate=pubdate,
               chapters=[(fn, x) for _t, fn, x in chapters],
               part_pages=part_pages, images=images, css=EPUB_CSS,
               cover=cover, toc_nested=toc_nested)

    size_kb = output.stat().st_size / 1024
    print(f"\n✨ epub 完成 · {output}  ({size_kb:.1f} KB · "
          f"{len(chapters)} 章 · {len(part_pages)} 部 · {len(images)} 图)")

    # ---- PDF 双出 ----
    if args.pdf:
        pdf_output = (Path(args.pdf_output) if args.pdf_output
                      else output.with_suffix(".pdf"))
        print(f"\n=== 导出 PDF ===")
        pdf_done = export_pdf(flow, EPUB_CSS, book_title, pdf_output,
                              lang=args.lang)
        if pdf_done:
            pdf_kb = pdf_done.stat().st_size / 1024
            print(f"✨ pdf 完成 · {pdf_done}  ({pdf_kb:.1f} KB)")


if __name__ == "__main__":
    main()
