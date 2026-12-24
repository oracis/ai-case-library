"""通过 CDP 给开源中国富文本编辑器（tiptap/ProseMirror）粘贴结构化正文。

用法：
  python -X utf8 scripts/_oneoff/oschina_fix_body.py --url <edit_url> --file <md>
  python -X utf8 scripts/_oneoff/oschina_fix_body.py ... --publish

默认只粘贴并回读，不点发布；--publish 才提交。
"""
import argparse
import html
import json
import re
import sys
import time

sys.path.insert(0, "D:/ai-case-library/scripts")
from juejin_publish import _CDP  # noqa: E402
import platform_style as PS  # noqa: E402

PORT = 9333


def esc_inline(s):
    """转义并把行内 `code` / **bold** 转成 HTML 标签，避免富文本里出现裸 Markdown 标记。"""
    out = []
    for part in re.split(r"(`[^`]+`)", s):
        if len(part) > 2 and part.startswith("`") and part.endswith("`"):
            out.append("<code>%s</code>" % html.escape(part[1:-1]))
        else:
            for chunk in re.split(r"(\*\*[^*]+\*\*)", part):
                if len(chunk) > 4 and chunk.startswith("**") and chunk.endswith("**"):
                    out.append("<strong>%s</strong>" % html.escape(chunk[2:-2]))
                else:
                    out.append(html.escape(chunk))
    return "".join(out)


def md2html(md):
    out, in_ul, in_fence, buf = [], False, False, []
    fence = "```"
    for line in md.splitlines():
        if line.startswith(fence):
            if in_fence:
                out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
                buf, in_fence = [], False
            else:
                in_fence = True
            continue
        if in_fence:
            buf.append(line)
            continue
        if line.startswith("## "):
            if in_ul:
                out.append("</ul>")
                in_ul = False
            out.append("<h2>" + esc_inline(line[3:].strip()) + "</h2>")
        elif re.match(r"^\s*[-*]\s+", line):
            if not in_ul:
                out.append("<ul>")
                in_ul = True
            out.append("<li>" + esc_inline(re.sub(r"^\s*[-*]\s+", "", line)) + "</li>")
        elif not line.strip():
            if in_ul:
                out.append("</ul>")
                in_ul = False
        else:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            out.append("<p>" + esc_inline(line.strip()) + "</p>")
    if in_ul:
        out.append("</ul>")
    if in_fence:
        out.append("<pre><code>" + html.escape("\n".join(buf)) + "</code></pre>")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()
    raw = open(args.file, encoding="utf-8").read()
    title = [l[2:].strip() for l in raw.splitlines() if l.startswith("# ")][0]
    body = PS.normalize_markdown("oschina", raw)
    h = md2html(body)
    print("title:", title, "md:", len(body), "html:", len(h),
          "h2:", h.count("<h2>"), "p:", h.count("<p>"), flush=True)

    c = _CDP(PORT)
    c.open(args.url)
    for _ in range(20):
        time.sleep(1)
        if c.eval('document.querySelector(".tiptap")?.value!==undefined || document.querySelector(".tiptap")'):
            break
    time.sleep(3)

    # 先清空已有内容并设标题
    set_js = """(function(t,h){
      const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set;
      const ti=document.querySelector("input[placeholder*=标题]");
      if(ti){set.call(ti,t);ti.dispatchEvent(new Event("input",{bubbles:true}));}
      const el=document.querySelector(".tiptap");
      if(!el) return "NO_TIPTAP";
      el.focus();
      document.execCommand("selectAll",false,null);
      document.execCommand("delete",false,null);
      const dt=new DataTransfer();
      dt.setData("text/html",h);
      dt.setData("text/plain","");
      const ev=new ClipboardEvent("paste",{clipboardData:dt,bubbles:true,cancelable:true});
      el.dispatchEvent(ev);
      return "PASTED";
    })(%s,%s)""" % (json.dumps(title, ensure_ascii=False), json.dumps(h, ensure_ascii=False))
    print("PASTE:", c.eval(set_js), flush=True)
    time.sleep(2)
    rb = c.eval("""JSON.stringify({
      title:document.querySelector("input[placeholder*=标题]")?.value,
      len:(document.querySelector(".tiptap")?.innerText||"").length,
      h2:document.querySelectorAll(".tiptap h2").length,
      p:document.querySelectorAll(".tiptap p").length,
      hasSketchUp:(document.querySelector(".tiptap")?.innerText||"").includes("SketchUp"),
      rawStars:((document.querySelector(".tiptap")?.innerText||"").match(/\\*\\*/g)||[]).length,
      rawBacktick:((document.querySelector(".tiptap")?.innerText||"").match(/`/g)||[]).length,
      head:(document.querySelector(".tiptap")?.innerText||"").slice(0,180)
    })""")
    print("READBACK:", rb, flush=True)
    if args.publish:
        print("PUB:", c.eval('document.querySelector(".publish-btn")?.click()||"NO_BTN"'), flush=True)
        for i in range(8):
            time.sleep(1)
            btns = c.eval('JSON.stringify([...document.querySelectorAll("button")].map(b=>(b.textContent||"").trim()).filter(Boolean).slice(0,30))')
            if "确定并发布" in btns:
                print("MODAL at", i, flush=True)
                break
        print("CONFIRM:", c.eval("""(()=>{const b=[...document.querySelectorAll("button")].find(x=>(x.textContent||"").trim()==="确定并发布");if(!b)return "NO_BTN";b.click();return "CLICKED"})()"""), flush=True)
        for i in range(15):
            time.sleep(1)
            u = c.eval("location.href")
            if i % 3 == 0 or "edit" not in u:
                print("poll", i, u, flush=True)
            if "edit" not in u:
                break
    c.close()


if __name__ == "__main__":
    main()
