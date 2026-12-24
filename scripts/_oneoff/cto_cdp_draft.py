"""通过 CDP 在 51CTO WuKong 编辑器建草稿并回读式样（默认不发布）。

用法：
  python -X utf8 scripts/_oneoff/cto_cdp_draft.py --file <md> [--publish]
"""
import argparse
import json
import re
import sys
import time

sys.path.insert(0, "D:/ai-case-library/scripts")
from juejin_publish import _CDP  # noqa: E402
import platform_style as PS  # noqa: E402
from _oneoff.oschina_fix_body import md2html  # noqa: E402

PORT = 9333
URL = "https://blog.51cto.com/blogger/publish?old=1"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()

    raw = open(args.file, encoding="utf-8").read()
    m = re.search(r"^#\s+(.+)$", raw, re.M)
    title = m.group(1).strip() if m else ""
    body = PS.normalize_markdown("51cto", raw)
    h = md2html(body)
    print("title:", title, "md:", len(body), "html:", len(h),
          "h2:", h.count("<h2>"), "pre:", h.count("<pre>"), flush=True)

    c = _CDP(PORT)
    c.open(URL)
    for _ in range(25):
        time.sleep(1)
        if c.eval('!!(document.querySelector("#title") && document.querySelector("#container"))'):
            break
    time.sleep(3)
    # 清空自动保存的旧草稿内容，保证幂等
    c.eval("""(()=>{const e=document.querySelector('#container');if(!e)return;e.focus();
      const s=window.getSelection(),r=document.createRange();r.selectNodeContents(e);
      s.removeAllRanges();s.addRange(r);})()""")
    for typ, key, code, vk, mod in (("keyDown", "a", "KeyA", 65, 2),
                                     ("keyUp", "a", "KeyA", 65, 2),
                                     ("keyDown", "Backspace", "Backspace", 8, 0),
                                     ("keyUp", "Backspace", "Backspace", 8, 0)):
        c.send("Input.dispatchKeyEvent", {"type": typ, "key": key, "code": code,
                                          "modifiers": mod, "windowsVirtualKeyCode": vk})
    time.sleep(1)

    # 标题必须走真实键盘输入：#title 的值由 Vue 双向绑定，
    # 用 JS value setter 不会更新 window.submitForm.title / $VM.title.titleValue，
    # 自动保存会把标题写回「无标题文章」（2026-12-24 实测踩坑）。
    c.eval('document.querySelector("#title").focus()')
    for typ, key, code, vk, mod in (("keyDown", "a", "KeyA", 65, 2),
                                     ("keyUp", "a", "KeyA", 65, 2),
                                     ("keyDown", "Backspace", "Backspace", 8, 0),
                                     ("keyUp", "Backspace", "Backspace", 8, 0)):
        c.send("Input.dispatchKeyEvent", {"type": typ, "key": key, "code": code,
                                          "modifiers": mod, "windowsVirtualKeyCode": vk})
    c.send("Input.insertText", {"text": title})
    c.eval('document.querySelector("#title").blur()')
    time.sleep(2)
    print("TITLE:", c.eval("""JSON.stringify({
      dom:document.querySelector('#title')?.value,
      form:window.submitForm?.title
    })"""), flush=True)

    print("FILL:", c.eval("""(function(t,h){
      const ti=document.querySelector('#title');
      if(!ti) return 'NO_TITLE';
      const el=document.querySelector('#container');
      if(!el) return 'NO_CONTAINER';
      el.focus();
      const dt=new DataTransfer();
      dt.setData('text/html',h);
      dt.setData('text/plain','');
      el.dispatchEvent(new ClipboardEvent('paste',{clipboardData:dt,bubbles:true,cancelable:true}));
      return 'PASTED';
    })(%s,%s)""" % (json.dumps(title, ensure_ascii=False), json.dumps(h, ensure_ascii=False))), flush=True)
    time.sleep(4)
    print("READBACK:", c.eval("""(()=>{
      const el=document.querySelector('#container');
      const t=el?el.innerText:'';
      return JSON.stringify({
        title:document.querySelector('#title')?.value,
        len:t.length,
        h2:el?el.querySelectorAll('h2').length:0,
        pre:el?el.querySelectorAll('pre').length:0,
        rawStars:(t.match(/\\*\\*/g)||[]).length,
        rawBacktick:(t.match(/`/g)||[]).length,
        head:t.slice(0,160)
      });
    })()"""), flush=True)
    print("DIAG:", c.eval("""(()=>{
      const el=document.querySelector('#container');
      const t=el?.innerText||'';
      const stars=[...t.matchAll(/\\*\\*/g)].map(m=>t.slice(Math.max(0,m.index-30),m.index+30));
      return JSON.stringify({pre:[...el.querySelectorAll('pre')].slice(0,3).map(p=>p.outerHTML.slice(0,140)),
        stars:stars.slice(0,4)});
    })()"""), flush=True)
    if args.publish:
        # 51CTO 发布是两步：先点「发布文章」弹基础信息 -> 点「确认」写入
        # submitForm 的 pid/tag/banner_type 并移除 baseinfo 类 -> 再点一次才真正
        # 发 /blogger/publish 请求（2026-12-24 实测）。
        print("OPEN_DIALOG:", c.eval("""(()=>{const b=[...document.querySelectorAll('button')]
          .find(x=>(x.textContent||'').trim()==='发布文章');if(!b)return 'NO_BTN';b.click();return 'CLICKED';})()"""), flush=True)
        for _ in range(10):
            time.sleep(1)
            if c.eval('!!document.querySelector("#oneLever")'):
                break
        c.eval("""(()=>{const it=[...document.querySelectorAll('#oneLever .select_item')]
          .find(x=>x.textContent.trim()==='开源');if(it)it.click();})()""")
        time.sleep(1)
        form = json.loads(c.eval("""(()=>JSON.stringify({
          title:window.submitForm?.title,
          cat:[...document.querySelectorAll('#oneLever .select_item_check')].map(x=>x.textContent.trim()),
          tags:[...document.querySelectorAll('.tage-list-arr span')].map(x=>x.textContent.trim())
        }))()"""))
        print("FORM:", form, flush=True)
        assert form["title"] == title, "标题未同步到 submitForm"
        assert form["cat"] == ["开源"], "一级分类未选中"
        assert form["tags"], "标签为空"
        print("CONFIRM_BASEINFO:", c.eval('document.querySelector("#submitForm").click() || "OK"'), flush=True)
        time.sleep(1)
        print("PUBLISH:", c.eval('document.querySelector("#submitForm").click() || "OK"'), flush=True)
        for i in range(10):
            time.sleep(1)
            r = c.eval("""JSON.stringify({url:location.href,
              tail:(document.body.innerText||'').slice(-200)})""")
            print("poll", i, r, flush=True)
            if r and "draft/" not in json.loads(r)["url"]:
                break
    c.close()


if __name__ == "__main__":
    main()
