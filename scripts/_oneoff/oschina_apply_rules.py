"""按 OSCHINA 发稿规范原地重编辑文章：补结构化正文 + 原创来源 + 博客分类。

用法：
  python -X utf8 scripts/_oneoff/oschina_apply_rules.py \
      --aid 19852185 --file drafts/newbatch/oschina/ext-ep-021-veloren.md \
      --category 技术架构 [--publish]

默认只写入并回读、不提交；--publish 才点「确定并发布」。
"""
import argparse
import json
import sys
import time

sys.path.insert(0, "D:/ai-case-library/scripts")
from juejin_publish import _CDP  # noqa: E402
import platform_style as PS  # noqa: E402
from _oneoff.oschina_fix_body import md2html  # noqa: E402

PORT = 9333
EDIT = "https://my.oschina.net/u/9772446/blog/ai-write/edit/%s"


def wait_editor(c, timeout=25):
    """等待 Markdown textarea 或 tiptap 富文本编辑器就绪，返回类型。"""
    for _ in range(timeout):
        kind = c.eval("""(()=>{
          const ta=[...document.querySelectorAll('textarea')].find(x=>x.value.length>100);
          if(ta) return 'markdown';
          if(document.querySelector('.tiptap')) return 'tiptap';
          return '';
        })()""")
        if kind:
            return kind
        time.sleep(1)
    return ""


def apply_title(c, title):
    """用 native setter 写标题（Vue/AntD 双向绑定，直赋 value 不会进表单）。"""
    return c.eval("""((t)=>{
      const e=document.querySelector('input[placeholder*=标题], .title-input');
      if(!e) return 'NO_TITLE';
      const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
      s.call(e,t);
      e.dispatchEvent(new Event('input',{bubbles:true}));
      e.dispatchEvent(new Event('change',{bubbles:true}));
      return e.value===t ? 'OK' : 'TITLE_MISMATCH';
    })(__TITLE_JSON__)""".replace("__TITLE_JSON__", json.dumps(title, ensure_ascii=False)))


def apply_body(c, kind, body):
    if kind == "markdown":
        js = """(function(txt){
          const set=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
          const ta=[...document.querySelectorAll('textarea')].find(x=>x.value.length>100)
                    || document.querySelector('textarea');
          if(!ta) return 'NO_TEXTAREA';
          set.call(ta,txt);
          ta.dispatchEvent(new Event('input',{bubbles:true}));
          ta.dispatchEvent(new Event('change',{bubbles:true}));
          return 'SET_MD';
        })(%s)""" % json.dumps(body, ensure_ascii=False)
    else:
        # ProseMirror 会拦截 execCommand('selectAll')，需用选区 + 真实 Ctrl+A/Backspace 清空
        c.eval("""(()=>{
          const e=document.querySelector('.tiptap');
          if(!e) return;
          e.focus();
          const s=window.getSelection();
          const r=document.createRange();
          r.selectNodeContents(e);
          s.removeAllRanges();
          s.addRange(r);
        })()""")
        for k, key, code, vk, mod in (("keyDown", "a", "KeyA", 65, 2),
                                       ("keyUp", "a", "KeyA", 65, 2),
                                       ("keyDown", "Backspace", "Backspace", 8, 0),
                                       ("keyUp", "Backspace", "Backspace", 8, 0)):
            c.send("Input.dispatchKeyEvent", {"type": k, "key": key, "code": code,
                                              "modifiers": mod, "windowsVirtualKeyCode": vk})
        time.sleep(1)
        left = c.eval("(document.querySelector('.tiptap')?.innerText||'').trim().length")
        if left:
            return "CLEAR_FAILED:" + str(left)
        h = md2html(body)
        js = """(function(h){
          const el=document.querySelector('.tiptap');
          if(!el) return 'NO_TIPTAP';
          el.focus();
          const dt=new DataTransfer();
          dt.setData('text/html',h);
          dt.setData('text/plain','');
          el.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}));
          return 'PASTED_HTML';
        })(%s)""" % json.dumps(h, ensure_ascii=False)
    return c.eval(js)


def readback_body(c, kind):
    if kind == "tiptap":
        js = """(()=>{
          const e=document.querySelector('.tiptap');
          const t=e?.innerText||'';
          return JSON.stringify({
            title:document.querySelector('input[placeholder*=标题]')?.value,
            len:t.length,
            h2:e.querySelectorAll('h2').length,
            fences:0,
            pre:e.querySelectorAll('pre').length,
            head:t.slice(0,120)
          });
        })()"""
    else:
        js = """(()=>{
          const ta=[...document.querySelectorAll('textarea')].find(x=>x.value.length>100)
                    || document.querySelector('textarea');
          const t=ta?.value||'';
          return JSON.stringify({
            title:document.querySelector('input[placeholder*=标题]')?.value,
            len:t.length,
            h2:(t.match(/^##\\s/gm)||[]).length,
            fences:(t.match(/```/g)||[]).length/2,
            pre:0,
            head:t.slice(0,120)
          });
        })()"""
    return json.loads(c.eval(js))


def fill_publish_form(c, category):
    c.eval('document.querySelector(".publish-btn")?.click()')
    time.sleep(2)
    # 文章来源：原创（value=1）
    r = c.eval("""(()=>{
      const p=document.querySelector('.ant-popover');
      if(!p) return 'NO_POPOVER';
      const radio=[...p.querySelectorAll('input[type=radio]')].find(x=>x.value==='1');
      if(!radio) return 'NO_RADIO';
      radio.click();
      return 'ORIGINAL_CLICKED';
    })()""")
    # 博客分类：已有同名 tag 则跳过，否则新建
    has = c.eval("""(function(name){
      const p=document.querySelector('.ant-popover');
      return !!(p && (p.querySelector('.catalog-tags')?.innerText||'').includes(name));
    })(%s)""" % json.dumps(category, ensure_ascii=False))
    cat = "EXISTS"
    cat2 = "SKIPPED"
    if not has:
        cat = c.eval("""(()=>{
          const p=document.querySelector('.ant-popover');
          const nt=[...p.querySelectorAll('.new-tag')].find(x=>x.textContent.includes('新建分类'));
          if(!nt) return 'NO_NEW_TAG';
          nt.click(); return 'CLICKED_NEW';
        })()""")
        time.sleep(1)
        cat2 = c.eval("""(function(name){
          const inp=document.querySelector('.ant-popover .catalog-input');
          if(!inp) return 'NO_INPUT';
          const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
          set.call(inp,name);
          inp.dispatchEvent(new Event('input',{bubbles:true}));
          inp.focus();
          return 'TYPED:'+name;
        })(%s)""" % json.dumps(category, ensure_ascii=False))
        time.sleep(1)
        # Vue 监听真实 Enter 键盘事件才把输入转成分类 tag
        for typ in ("keyDown", "keyUp"):
            c.send("Input.dispatchKeyEvent", {"type": typ, "key": "Enter", "code": "Enter",
                                              "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
        time.sleep(1)
    form = c.eval("""(()=>{
      const p=document.querySelector('.ant-popover');
      return JSON.stringify({text:(p?.innerText||'').slice(0,600),
        radios:[...p.querySelectorAll('input[type=radio]')].map(x=>({v:x.value,checked:x.checked})),
        catalog:(p?.querySelector('.catalog-tags')?.innerText||'').trim()});
    })()""")
    return r, cat, cat2, form


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--category", default="技术架构")
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()

    raw = open(args.file, encoding="utf-8").read()
    title, body = PS.split_title_body(raw)
    body = PS.normalize_markdown("oschina", raw)
    print("source:", args.file, "title:", title, "md_len:", len(body),
          "h2:", body.count("## "), "fences:", body.count("```") // 2, flush=True)

    c = _CDP(PORT)
    c.open(EDIT % args.aid)
    kind = wait_editor(c)
    print("editor:", kind, flush=True)
    if not kind:
        print("ERROR: editor not ready", flush=True)
        c.close()
        return 1
    if title:
        print("TITLE:", apply_title(c, title), flush=True)
    print("APPLY:", apply_body(c, kind, body), flush=True)
    time.sleep(4)
    print("READBACK:", json.dumps(readback_body(c, kind), ensure_ascii=False), flush=True)

    r, cat, cat2, form = fill_publish_form(c, args.category)
    print("FORM:", r, cat, cat2, form, flush=True)
    if args.publish:
        print("CONFIRM:", c.eval("""(()=>{
          const b=[...document.querySelectorAll('.ant-popover button')]
                   .find(x=>(x.textContent||'').replace(/\\s/g,'').includes('确定并发布'));
          if(!b) return 'NO_BTN';
          b.click(); return 'CLICKED';
        })()"""), flush=True)
        for i in range(20):
            time.sleep(1)
            st = c.eval("""JSON.stringify({url:location.href,
              failed:(document.body.innerText||'').includes('未通过'),
              review:(document.body.innerText||'').includes('人工复审'),
              len:(document.querySelector('.tiptap')?.innerText||'').length})""")
            if i % 4 == 0 or "edit" not in json.loads(st)["url"]:
                print("poll", i, st, flush=True)
            if "edit" not in json.loads(st)["url"]:
                break
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
