#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""思否（SegmentFault）CDP 发布器（9333 登录态，阶段 B 统一薄封装委托）。

两条路径：
  * 新稿：`https://segmentfault.com/write`（或 `--draft-id` 对应草稿页）
  * 修被拒稿：`--edit-url https://segmentfault.com/a/<id>/edit`（直接改原稿，
    满足思否「有被拒绝文章等待编辑，通过之后才能继续撰写」的硬约束）

选择器 2026-12-25 在 9333 有头窗口现场复核：`#title`、`.CodeMirror`、
`input[name=log]`（编辑备注）、可见的「提交」按钮；提交后跳
`https://segmentfault.com/a/<id>`，页面出现「正在发表中」= 已提交待审，
出现「发表未成功」= 审核驳回，二者都不算 published（红线 #18）。
找不到元素一律报错，不许静默成功。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cdp_core import CDP                 # noqa: E402
import platform_style as PS              # noqa: E402
import publish_slot as SLOT              # noqa: E402

PORT = 9333
WRITE_URL = "https://segmentfault.com/write"
DRAFT_URL = "https://segmentfault.com/write?draftId=%s"
EDIT_NOTE = "重写正文：补充可复现的排查路径、正反例与回归检查"


def _fill_title(c, title):
    js = """((t)=>{
      const el=document.querySelector('#title, input[name=title], .article-title input');
      if(!el) return 'NO_TITLE_INPUT';
      el.focus();
      const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
      s.call(el,t);
      el.dispatchEvent(new Event('input',{bubbles:true}));
      el.dispatchEvent(new Event('change',{bubbles:true}));
      return el.value===t ? 'OK' : 'TITLE_MISMATCH';
    })(__TITLE_JSON__)""".replace("__TITLE_JSON__", json.dumps(title, ensure_ascii=False))
    return c.eval(js)


def _fill_body(c, body):
    js = """((b)=>{
      const cm=document.querySelector('.CodeMirror');
      if(cm && cm.CodeMirror){cm.CodeMirror.setValue(b);return 'CODEMIRROR';}
      const ta=document.querySelector('textarea[name=body], textarea#body, .editor textarea');
      if(!ta) return 'NO_BODY_INPUT';
      const s=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
      s.call(ta,b);
      ta.dispatchEvent(new Event('input',{bubbles:true}));
      return 'TEXTAREA';
    })(__BODY_JSON__)""".replace("__BODY_JSON__", json.dumps(body, ensure_ascii=False))
    return c.eval(js)


def _fill_log(c, note):
    js = """((t)=>{const el=document.querySelector('input[name=log]');
      if(!el) return 'NO_LOG';
      const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
      s.call(el,t); el.dispatchEvent(new Event('input',{bubbles:true}));
      return el.value;})(__LOG_JSON__)""".replace(
        "__LOG_JSON__", json.dumps(note, ensure_ascii=False))
    return c.eval(js)


def submit_result(c):
    return c.eval("""(() => JSON.stringify({
      url:location.href,
      title:document.title,
      text:(document.body.innerText||'').slice(0,300),
      pending:(document.body.innerText||'').includes('正在发表中'),
      rejected:(document.body.innerText||'').includes('发表未成功')
    }))()""")


def main():
    # ⛔ 第二道闸（单一源 publish_slot.RETIRED_PLATFORMS）：2026-12-28 用户明确
    # 「思否已经停了，不要再发了」。绕过 publish_one / longtail_publish 直接敲
    # 本脚本也一律拒绝建稿与提交；恢复须用户明确解除并改单一源。
    rs = SLOT.retired_reason("segmentfault")
    if rs:
        raise SystemExit("⛔ 思否（segmentfault）已永久停发（%s）⇒ 不建稿、不提交"
                         % rs)
    import json
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--draft-id", default="")
    ap.add_argument("--edit-url", default="", help="被拒文章编辑页 /a/<id>/edit")
    ap.add_argument("--edit-note", default=EDIT_NOTE)
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()

    raw = open(args.file, encoding="utf-8").read()
    lines = raw.splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("<!--")):
        lines.pop(0)
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else ""
    body = PS.normalize_markdown("segmentfault", raw)
    if not title or not body:
        print("ERROR: 缺标题或正文", flush=True)
        return 1
    print("title:", title, "md:", len(body), flush=True)

    url = args.edit_url or (DRAFT_URL % args.draft_id if args.draft_id else WRITE_URL)
    c = CDP(PORT)
    c.connect_target(c.new_target(url)["id"])
    for _ in range(25):
        time.sleep(1)
        ready = c.eval("!!(document.querySelector('#title, input[name=title]') "
                       "&& (document.querySelector('.CodeMirror') || document.querySelector('textarea[name=body]')))")
        if ready:
            break
    else:
        print("ERROR: 写作页编辑器未就绪（检查 9333 登录态）", flush=True)
        return 1
    time.sleep(2)
    print("TITLE:", _fill_title(c, title), flush=True)
    print("BODY:", _fill_body(c, body), flush=True)
    if args.edit_url:
        print("LOG:", _fill_log(c, args.edit_note), flush=True)
    time.sleep(2)
    print("READBACK:", c.eval("""JSON.stringify({
      title: (document.querySelector('#title, input[name=title]')||{}).value||'',
      bodyLen: ((document.querySelector('.CodeMirror')||{}).CodeMirror||{}).getValue
               ? document.querySelector('.CodeMirror').CodeMirror.getValue().length : 0
    })"""), flush=True)
    if not args.publish:
        print("未给 --publish：只填稿不提交", flush=True)
        return 0
    clicked = c.eval("""(() => {const b=[...document.querySelectorAll('button')]
      .filter(e=>(e.innerText||'').trim()==='提交' && (e.offsetWidth||e.offsetHeight))[0];
      if(!b) return 'NO_SUBMIT_BTN'; b.click(); return 'CLICKED';})()""")
    print("SUBMIT:", clicked, flush=True)
    if clicked != "CLICKED":
        return 1
    time.sleep(5)
    r = json.loads(submit_result(c))
    print("RESULT:", json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r.get("pending") else 1


if __name__ == "__main__":
    sys.exit(main())
