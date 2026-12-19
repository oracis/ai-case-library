#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云驳回稿改稿重提：在**原文章编辑页** write-new/<articleId> 换正文/标题再「确认发布」。

背景（2026-12-19）：腾讯云创作中心两篇被驳回（hostStatus=3，原因「内容包含广告/引流信息」）：
  · genius-ai  2815819
  · sandra-ai  2815326
改稿已在 drafts/newbatch/tencentcloud/{genius-ai,sandra-ai}.md（纯工程拆解，过三闸）。

实测（2026-12-19 21:39，9228 只读探测 2815819）：
  · write-new/<articleId> 对驳回稿同样回填旧标题 + 旧正文（.cm-content 2624 字），
    按钮是「去发布」「存草稿」⇒ 原地改稿重提，不必新建草稿再删旧稿。

流程（一次会话内完成，抽屉是临时表单不能中途 reload）：
  1) 打开 EDITOR%article，回读旧标题/旧正文 → 备份 tmp/tc_rejected_backup_20261219/
  2) 防呆：旧标题必须等于 --expect-old-title 之一（防开错文章）
  3) .cm-content 全选 + insertText(`<!--markdown-->\n` + 新正文)，长度校验（不许追加/截断）
  4) 标题不同才改（原生 setter + input）
  5) 「去发布」→ 抽屉四要素：原创 / 标签（已有则不动，没有才真实键盘点候选）
     / 摘要（新正文首段覆盖旧营销摘要）/ 封面（空才 inject_cover，须 landed|staged）
  6) --confirm 才点「确认发布」；提交后读 articleList 状态 + 匿名公开页

用法：
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected_20261219.py --case genius-ai          # dry（只看旧稿）
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected_20261219.py --case genius-ai --go     # 改稿不提交
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected_20261219.py --case genius-ai --go --confirm
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
           "ALL_PROXY", "all_proxy"):
    os.environ.pop(_k, None)

import yun_draft_cdp as Y   # noqa: E402
import yun_finalize as F    # noqa: E402
from csdn_publish import split_md  # noqa: E402

EDITOR = "https://cloud.tencent.com/developer/article/write-new/%s"
PUBLIC = "https://cloud.tencent.com/developer/article/%s"
SEL_TITLE = "textarea.cdc-article-editor__title-input"

JOBS = {
    "genius-ai": {
        "article": "2815819",
        "file": "drafts/newbatch/tencentcloud/genius-ai.md",
        "cover": "out/toutiao/genius-ai/cover.png",
        "old_titles": ["给美发店做一体化后台：预约排班、支付通道与短信触达的工程拆解"],
    },
    "sandra-ai": {
        "article": "2815326",
        "file": "drafts/newbatch/tencentcloud/sandra-ai.md",
        "cover": "out/toutiao/sandra-ai/cover.png",
        "old_titles": ["Sandra AI：给车行做AI语音前台的工程拆解"],
    },
}

LIST_JS = """(async function(){
  const r = await fetch('/developer/api/creator/articleList',{method:'POST',
    credentials:'include',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({hostStatus:0,sortType:'create',page:1,pageSize:100})});
  const j = await r.json();
  const it = (j.list||[]).filter(function(a){return String(a.articleId)===%s;})[0];
  if(!it) return JSON.stringify({found:false});
  return JSON.stringify({found:true,id:it.articleId,hs:it.hostStatus,st:it.status,
    title:it.title,reason:((it.rejectInfo||{}).reason||''),
    summary:(it.summary||'').slice(0,60)});
})()"""


def log(*a):
    print(*a, flush=True)


def api_state(cdp, article):
    try:
        v = cdp.eval(LIST_JS % json.dumps(str(article)))
        return json.loads(v) if isinstance(v, str) and v.startswith("{") else {}
    except Exception as e:                                     # noqa: BLE001
        return {"err": str(e)[:80]}


def public_state(article):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(PUBLIC % article, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
    try:
        r = op.open(req, timeout=25)
        h = r.read().decode("utf-8", "ignore")
        return {"http": r.status, "len": len(h), "has_md": "<!--markdown-->" not in h}
    except urllib.error.HTTPError as e:
        return {"http": e.code}
    except Exception as e:                                     # noqa: BLE001
        return {"http": "ERR", "msg": str(e)[:60]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True, choices=list(JOBS))
    ap.add_argument("--go", action="store_true", help="真的把正文/标题写进编辑器")
    ap.add_argument("--confirm", action="store_true", help="点「确认发布」提交重审")
    ap.add_argument("--article", default="", help="覆盖默认 articleId（调试用）")
    a = ap.parse_args()
    job = JOBS[a.case]
    article = a.article or job["article"]
    fpath = os.path.join(ROOT, job["file"])
    cover = os.path.join(ROOT, job["cover"])
    raw = open(fpath, encoding="utf-8").read()
    title, body = split_md(raw)
    if not title or not body.strip():
        raise SystemExit("✗ 稿件标题或正文为空：%s" % fpath)
    body_wire = "<!--markdown-->\n" + body
    log("== %s | article=%s | 新标题=%s（%d 字）| 新正文 %d 字 / wire %d"
        % (a.case, article, title, len(title), len(body), len(body_wire)))
    log("   封面: %s 存在=%s" % (job["cover"], os.path.isfile(cover)))

    proc, cdp = Y._connect()
    log("9228:", "复用常驻" if proc is None else "本次新起")
    cdp.open(EDITOR % article)
    time.sleep(9)
    Y._wait_for(cdp, "!!document.querySelector(%s)" % json.dumps(SEL_TITLE),
                timeout=60)

    url_now = cdp.eval("location.href") or ""
    old_title = cdp.eval(
        "(function(){var e=document.querySelector(%s);return e?e.value:'';})()"
        % json.dumps(SEL_TITLE)) or ""
    old_body = cdp.eval(
        "(document.querySelector('.cm-content')||{innerText:''}).innerText") or ""
    log("编辑页 URL:", url_now[:110])
    log("旧标题: %r | 旧正文长度: %d" % (old_title[:50], len(old_body)))
    if not old_title or len(old_body) < 50:
        raise SystemExit("✗ 编辑页没回填旧内容（进错入口，别在这里写正文）")
    if job["old_titles"] and old_title.strip() not in job["old_titles"]:
        raise SystemExit("✗ 旧标题与预期不符，停止（防开错文章）：%r" % old_title[:60])

    bdir = os.path.join(ROOT, "tmp", "tc_rejected_backup_20261219")
    os.makedirs(bdir, exist_ok=True)
    bak = os.path.join(bdir, "%s_%s.json" % (a.case, article))
    with open(bak, "w", encoding="utf-8") as f:
        json.dump({"article": article, "title": old_title, "body": old_body,
                   "url": url_now, "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                  f, ensure_ascii=False, indent=1)
    log("✓ 旧稿备份:", os.path.relpath(bak, ROOT))

    if not a.go:
        log("（dry）加 --go 才替换。")
        return 0

    # ---- 1) 换正文 ----
    r = cdp.eval("""
(function(){
  var e = document.querySelector('.cm-content');
  if (!e) return JSON.stringify({err:'no cm-content'});
  e.focus();
  document.execCommand('selectAll', false, null);
  document.execCommand('insertText', false, %s);
  var t = e.innerText || '';
  return JSON.stringify({len:t.length, head:t.slice(0,80), tail:t.slice(-80)});
})()""" % json.dumps(body_wire))
    got = json.loads(r) if isinstance(r, str) and r.startswith("{") else {}
    log("正文替换: len=%s head=%r" % (got.get("len"), (got.get("head") or "")[:50]))
    head12 = body.strip().split("\n")[0][:12]
    if head12 not in (got.get("head") or ""):
        raise SystemExit("✗ 编辑器正文没换成新稿，停止（未提交）")
    if body.strip()[-40:] not in ((got.get("tail") or "") + (got.get("head") or "")):
        raise SystemExit("✗ 正文结尾不是新稿（疑似只插入一部分），停止")
    nlen = got.get("len") or 0
    base = max(len(body), len(body_wire))
    if nlen > base * 1.15 or nlen < base * 0.85:
        raise SystemExit("✗ 编辑器长度 %d 与预期 %d 不符（疑似追加/截断），停止"
                         % (nlen, base))
    log("长度校验: 编辑器 %d ≈ 预期 %d（旧稿 %d，未被追加）" % (nlen, base, len(old_body)))

    # ---- 2) 换标题 ----
    if old_title.strip() != title.strip():
        log("标题注入:", Y._fill_text(cdp, SEL_TITLE, title))
    else:
        log("标题一致，不动")

    # ---- 3) 打开抽屉 ----
    if not F._open_publish_drawer(cdp):
        raise SystemExit("✗ 发布抽屉没打开")
    time.sleep(1.5)
    drawer = cdp.eval("""(function(){
      var d = document.querySelector('.editor-publish-drawer');
      if (!d) return JSON.stringify({open:false});
      var formers = document.querySelectorAll('.t-radio__former');
      var tags = [];
      document.querySelectorAll('.cdc-tags-input__tag, .cdc-tag').forEach(function(t){
        var s=(t.innerText||'').trim(); if(s) tags.push(s.slice(0,12)); });
      var ti = document.querySelector('.cdc-tags-input__input');
      var abs = document.querySelector('textarea.editor-publish-drawer__textarea-main');
      var cv = document.querySelector('.editor-publish-drawer__img-cover');
      return JSON.stringify({open:true, has_origin:formers.length>0,
        origin:formers.length?!!formers[0].checked:null, tags:tags,
        tag_input_value: ti?ti.value:null,
        abs_len: abs?(abs.value||'').length:null,
        abs_head: abs?(abs.value||'').slice(0,40):null,
        cover: cv?(cv.className.indexOf('is-empty')>=0?'empty':'set'):'no-slot'});
    })()""")
    st = json.loads(drawer) if isinstance(drawer, str) and drawer.startswith("{") else {}
    log("发布抽屉:", json.dumps(st, ensure_ascii=False))
    if not st.get("open"):
        raise SystemExit("✗ 发布抽屉没打开(2)")

    # 原创
    if st.get("origin") is not True:
        r = cdp.eval("""(function(){var r=document.querySelectorAll('.t-radio__former');
            if(!r.length) return null; r[0].click(); return !!r[0].checked;})()""")
        st["origin"] = r
    # 标签：已有则不动，没有才真实键盘点候选
    if not st.get("tags") and not st.get("tag_input_value"):
        tag = "架构设计"
        p = F._pos_of(cdp, "document.querySelectorAll('.cdc-tags-input__input')[0]")
        if not isinstance(p, dict):
            raise SystemExit("✗ 找不到标签输入框")
        F._click_real(cdp, p)
        time.sleep(1)
        for ch in tag:
            cdp.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
            time.sleep(0.12)
        time.sleep(3)
        opt_js = """
          [].filter.call(document.querySelectorAll('li,div[class*=option],span,div'),
            function(e){ return e.offsetParent !== null
              && (e.textContent||'').trim() === %s
              && e.children.length === 0; })[0]""" % json.dumps(tag)
        opt = None
        for _ in range(15):
            opt = F._pos_of(cdp, opt_js)
            if isinstance(opt, dict):
                break
            time.sleep(0.4)
        if not isinstance(opt, dict):
            raise SystemExit("✗ 标签候选没出现")
        F._click_real(cdp, opt)
        time.sleep(2)
        zone = str(cdp.eval("(document.querySelector('.cdc-tags-input')||{}).innerText||'") or "")
        log("标签回读:", zone.strip()[:40])
        if tag not in zone:
            raise SystemExit("✗ 标签点了没选中")
        st["tags"] = [tag]

    # 摘要：旧摘要若与新首段不同则覆盖为新正文首段
    abstract = F.first_paragraph(body)
    old_abs_head = st.get("abs_head") or ""
    if abstract[:12] not in old_abs_head and old_abs_head not in abstract:
        n = cdp.eval("""
        (function(){var t=document.querySelector('.editor-publish-drawer__textarea-main');
          if(!t) return -1;
          var s=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
          s.call(t,%s); t.dispatchEvent(new Event('input',{bubbles:true}));
          return t.value.length;})()""" % json.dumps(abstract))
        log("摘要覆盖: len=%s（新首段）" % n)
    else:
        log("摘要已是新首段，不动:", old_abs_head[:30])

    # 封面：空才注
    cover_state = st.get("cover")
    if cover_state != "set":
        if not os.path.isfile(cover):
            raise SystemExit("✗ 封面文件不存在：%s" % cover)
        cst, cinfo = F.inject_cover(cdp, cover)
        cover_state = str(cst)
        log("封面注入:", cst, "|", str(cinfo)[:100])
        time.sleep(3)

    ok_fields = (st.get("origin") is True and bool(st.get("tags"))
                 and cover_state in ("set", "landed", "staged"))
    log("抽屉四要素:", "齐全" if ok_fields else "不全",
        "| 原创=%s 标签=%s 封面=%s 摘要=%s字"
        % (st.get("origin"), st.get("tags"), cover_state, len(abstract)))
    if not ok_fields:
        raise SystemExit("✗ 字段不全，停（不提交）")

    if not a.confirm:
        log("\n（未提交）抽屉已备好；加 --confirm 才点「确认发布」。")
        return 0

    # ---- 4) 确认发布 ----
    F._hook_publish(cdp)
    p2 = F._pos_of(cdp, """
      [].filter.call(document.querySelectorAll('button,[role=button],a,span,div'),
        function(e){ return e.offsetParent !== null
          && (e.textContent||'').trim() === '确认发布'; })[0]""")
    if not isinstance(p2, dict):
        raise SystemExit("✗ 没找到「确认发布」")
    F._click_real(cdp, p2)
    time.sleep(12)
    log("提交后 URL:", (cdp.eval("location.href") or "")[:130])

    # ---- 5) 回读 ----
    time.sleep(3)
    log("articleList 状态:", json.dumps(api_state(cdp, article), ensure_ascii=False))
    log("匿名公开页:", json.dumps(public_state(article), ensure_ascii=False))
    log("新正文首句已写入比例 judge:", "人工看 summary 是否为新首段")
    return 0


if __name__ == "__main__":
    sys.exit(main())
