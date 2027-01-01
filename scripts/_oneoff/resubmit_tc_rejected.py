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

2026-12-20 修（用户「先别删稿，换封面重试」）：
  · 裸 `write-new/2815819` **不回填**（页面不打 editArticleDraft，标题空/正文空）——
    它的草稿 366149 还在（getUserArticleDrafts 里 articleId=2815819），
    必须带 `?draftId=366149` 打开才回填（2815326 同法 ?draftId=365844）。所以入口改成
    `EDITOR%article + ?draftId=<job.draft>`，并轮询等回填（最长 45s）再防呆。
  · 带 draftId 回填出来的标题是**改稿后的新标题**（草稿里已是新版），
    防呆 old_titles 因此同时接受 旧营销标题 与 新标题（titles_ok）。
  · 封面从「空才注」改成**强制替换**：旧图已在抽屉里是 set 态（12-19 踢回来的旧图），
    必须无条件 inject_cover 新图并要求 landed|staged，否则停（不提交）。
  · 回读 articleList 增加 `pic`（平台文章图 URL），--watch N 轮询看 hs/pic 是否变化。

流程（一次会话内完成，抽屉是临时表单不能中途 reload）：
  1) 打开 EDITOR%article?draftId=<draft>，轮询回填旧标题/旧正文 → 备份 tmp/tc_rejected_backup_20261219/
  2) 防呆：回填标题必须等于 titles_ok 之一（防开错文章）
  3) .cm-content 全选 + insertText(`<!--markdown-->\n` + 新正文)，长度校验（不许追加/截断）
  4) 标题不同才改（原生 setter + input）
  5) 「去发布」→ 抽屉四要素：原创 / 标签（已有则不动，没有才真实键盘点候选）
     / 摘要（新正文首段覆盖旧营销摘要）/ 封面（**强制替换**：无条件 inject_cover，须 landed|staged）
  6) --confirm 才点「确认发布」；提交后读 articleList 状态 + 匿名公开页

用法：
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected.py --case genius-ai          # dry（只看旧稿）
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected.py --case genius-ai --go     # 改稿不提交
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected.py --case genius-ai --go --confirm
  python -X utf8 scripts/_oneoff/resubmit_tc_rejected.py --case genius-ai --go --confirm --watch 180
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
        "draft": "366149",
        "file": "drafts/newbatch/tencentcloud/genius-ai.md",
        "cover": "out/toutiao/genius-ai/cover.png",
        "old_titles": ["给美发店做一体化后台：预约排班、支付通道与短信触达的工程拆解"],
        "new_title": "门店一体化后台的工程拆解：预约状态机、支付幂等与多租户",
    },
    "sandra-ai": {
        "article": "2815326",
        "draft": "365844",
        "file": "drafts/newbatch/tencentcloud/sandra-ai.md",
        "cover": "out/toutiao/sandra-ai/cover.png",
        "old_titles": ["Sandra AI：给车行做AI语音前台的工程拆解"],
        "new_title": "车行 AI 语音前台的工程拆解：实时链路、DMS 适配与状态一致性",
    },
    "ext-ep-019-vvvvvv": {
        "article": "2817776",
        "draft": "367410",
        "file": "D:/open-source-games/content/ep-019-vvvvvv/platform/tencentcloud.md",
        "cover": "D:/ai-case-library/out/toutiao/ext-ep-019-vvvvvv/cover.png",
        "old_titles": ["VVVVVV，没有跳跃键的跳跃游戏"],
        "new_title": "VVVVVV，没有跳跃键的跳跃游戏",
    },
    # 2026-12-22：2818056 驳回（内容包含广告/引流信息），用纯工程稿 + 无文字中性封面原地重提
    "downconvert-sketchup-files": {
        "article": "2818056",
        "draft": "367570",
        "file": "drafts/newbatch/tencentcloud/downconvert-sketchup-files.md",
        "cover": "out/toutiao/downconvert-sketchup-files/cover-tc-neutral.png",
        "old_titles": ["SketchUp 文件版本转换工具的格式兼容与保真问题"],
        "new_title": "三维模型文件的跨版本迁移：能力集差异与语义保真",
    },
    # 2026-12-31：2826708 驳回（内容包含广告/引流信息），去营收/估值/品牌与促销封面，改纯工程流水线稿原地重提
    "vid-ai": {
        "article": "2826708",
        "draft": "372917",
        "file": "drafts/newbatch/tencentcloud/vid-ai.md",
        "cover": "out/toutiao/vid-ai/cover-tc-neutral.png",
        "old_titles": ["Vid.AI：批量短视频生成工作流的工程边界与资源约束"],
        "new_title": "端到端短视频生成流水线的工程拆解：依赖编排、一致性约束与失败边界",
    },
    # 2027-01-01：2827500 驳回「部分内容格式有误」，去加粗列表/$ORIGIN/书名号，改工程问题式标题原地重提
    "ext-ep-025-openrct2": {
        "article": "2827500",
        "draft": "373450",
        "file": "drafts/newbatch/tencentcloud/ext-ep-025-openrct2.md",
        "cover": "out/toutiao/ext-ep-025-openrct2/cover.png",
        "old_titles": ["OpenRCT2，用 C++ 重实现过山车大亨 2"],
        "new_title": "OpenRCT2 构建分层与资源校验：核心库、CLI 与图形界面怎么拆",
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
    pic:(it.pic||''),summary:(it.summary||'').slice(0,60)});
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
    ap.add_argument("--watch", type=int, default=0,
                    help="提交后轮询 articleList 的秒数（看 hs/pic 是否变化，缺省只看一次）")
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
    log("== %s | article=%s draft=%s | 新标题=%s（%d 字）| 新正文 %d 字 / wire %d"
        % (a.case, article, job.get("draft", ""), title, len(title),
           len(body), len(body_wire)))
    log("   封面: %s 存在=%s" % (job["cover"], os.path.isfile(cover)))
    titles_ok = [t.strip() for t in (list(job["old_titles"]) + [job.get("new_title") or ""]) if t]

    proc, cdp = Y._connect()
    log("9228:", "复用常驻" if proc is None else "本次新起")
    # 2026-12-20：裸 write-new/<articleId> 对 2815819 不回填；带 ?draftId=<draft> 才回填。
    # 2815326 裸路径会自己跳到 ?draftId=365844；统一带 draftId 进。
    entry = (EDITOR % article) + ("?draftId=%s" % job["draft"] if job.get("draft") else "")
    log("入口:", entry)
    cdp.open(entry)
    time.sleep(9)
    Y._wait_for(cdp, "!!document.querySelector(%s)" % json.dumps(SEL_TITLE),
                timeout=60)

    # 轮询等回填（CodeMirror 虚拟滚动 + 草稿拉取有延迟；最长 45s 再断言）
    old_title = old_body = ""
    for i in range(15):
        url_now = cdp.eval("location.href") or ""
        old_title = cdp.eval(
            "(function(){var e=document.querySelector(%s);return e?e.value:'';})()"
            % json.dumps(SEL_TITLE)) or ""
        old_body = cdp.eval(
            "(document.querySelector('.cm-content')||{innerText:''}).innerText") or ""
        if old_title.strip() and len(old_body) >= 50:
            break
        time.sleep(3)
    log("编辑页 URL:", url_now[:110])
    log("旧标题: %r | 旧正文长度: %d" % (old_title[:50], len(old_body)))
    if not old_title.strip() or len(old_body) < 50:
        raise SystemExit("✗ 编辑页没回填旧内容（进错入口，别在这里写正文）")
    if titles_ok and old_title.strip() not in titles_ok:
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
    # 2026-12-20 实测：CodeMirror 是**虚拟滚动**（headless 视口 .cm-scroller clientH=147px），
    # `.cm-content` innerText 只有可视区 ~700 字，全文 2241 字读不全 ⇒ 旧判据
    # 「同帧 innerText 长度 ≈ 新稿长度」会把正常替换误判成截断。
    # 改判：① `.cm-scroller.scrollHeight`（CM 按全文映射的高度）替换前后应接近
    #（追加会≈翻倍）② 滚到顶读 head 命中新稿首行 ③ 滚到底读 tail 命中新稿结尾。
    sh_before = cdp.eval(
        "(function(){var s=document.querySelector('.cm-scroller');"
        "return s?s.scrollHeight:0;})()") or 0
    r = cdp.eval("""
(function(){
  var e = document.querySelector('.cm-content');
  if (!e) return JSON.stringify({err:'no cm-content'});
  e.focus();
  document.execCommand('selectAll', false, null);
  document.execCommand('insertText', false, %s);
  var s = document.querySelector('.cm-scroller');
  return JSON.stringify({scrollH: s?s.scrollHeight:0});
})()""" % json.dumps(body_wire))
    got = json.loads(r) if isinstance(r, str) and r.startswith("{") else {}
    if got.get("err"):
        raise SystemExit("✗ 正文替换失败：%s" % got.get("err"))
    time.sleep(1.0)
    sh_after = cdp.eval(
        "(function(){var s=document.querySelector('.cm-scroller');"
        "return s?s.scrollHeight:0;})()") or 0
    # 顶部文本
    cdp.eval("(function(){var s=document.querySelector('.cm-scroller');"
             "if(s){s.scrollTop=0;} return 1;})()")
    time.sleep(0.8)
    top_txt = cdp.eval("(document.querySelector('.cm-content')||{innerText:''}).innerText") or ""
    # 底部文本
    cdp.eval("(function(){var s=document.querySelector('.cm-scroller');"
             "if(s){s.scrollTop=s.scrollHeight;} return 1;})()")
    time.sleep(0.8)
    bot_txt = cdp.eval("(document.querySelector('.cm-content')||{innerText:''}).innerText") or ""
    head12 = body.strip().split("\n")[0][:12]
    log("正文替换: scrollH %s → %s | top_len=%d head=%r | bot_len=%d tail=%r"
        % (sh_before, sh_after, len(top_txt), top_txt[:36], len(bot_txt), bot_txt[-36:]))
    if head12 not in top_txt:
        raise SystemExit("✗ 编辑器正文(顶部)没换成新稿（%r 不在 top）停止（未提交）" % head12)
    if body.strip()[-40:] not in bot_txt:
        raise SystemExit("✗ 正文(底部)结尾不是新稿（疑似只插入一部分），停止")
    # 高度判据：替换 ≈ 不变；追加 ≈ 翻倍；截断 ≈ 变小很多
    if sh_before > 0 and not (sh_before * 0.65 <= sh_after <= sh_before * 1.35):
        raise SystemExit("✗ 编辑器高度 %s → %s（疑似追加/截断），停止（未提交）"
                         % (sh_before, sh_after))
    log("高度校验通过：替换后高度 %s 与替换前 %s 同量级（旧稿/新稿同为 %d 字正文，未被追加）"
        % (sh_after, sh_before, len(body)))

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
    # 标签：已有则不动，没有才真实键盘点候选。
    # 2026-12-22：搜索接口对「架构设计」返回「未找到…相关标签」，
    # 而默认下拉列表里有中性技术标签可选 ⇒ 目标词未命中时按白名单回退。
    FALLBACK_TAGS = ("存储技术", "容器技术", "NLP技术", "无线技术", "可穿戴技术")
    if not st.get("tags") and not st.get("tag_input_value"):
        p = F._pos_of(cdp, "document.querySelectorAll('.cdc-tags-input__input')[0]")
        if not isinstance(p, dict):
            raise SystemExit("✗ 找不到标签输入框")
        F._click_real(cdp, p)
        time.sleep(1)
        tag = None
        opt = None
        for candidate in ("架构设计",) + FALLBACK_TAGS:
            # 用原生 setter 清空，避免 Ctrl+A 事件未生效导致输入串累积
            cdp.eval("""(function(){var t=document.querySelectorAll('.cdc-tags-input__input')[0];
              var s=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
              s.call(t,''); t.dispatchEvent(new Event('input',{bubbles:true}));})()""")
            time.sleep(0.4)
            for ch in candidate:
                cdp.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
                time.sleep(0.12)
            time.sleep(2.0)
            opt_js = """
              [].filter.call(document.querySelectorAll('li,div[class*=option],span,div'),
                function(e){ return e.offsetParent !== null
                  && (e.textContent||'').trim() === %s
                  && e.children.length === 0; })[0]""" % json.dumps(candidate)
            opt = F._pos_of(cdp, opt_js)
            if isinstance(opt, dict):
                tag = candidate
                break
            log("标签候选未出现，换下一个:", candidate)
        if not isinstance(opt, dict):
            raise SystemExit("✗ 所有候选标签都没出现")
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

    # 封面：2026-12-20 起**强制替换**（原「空才注」）。抽屉里旧封面已是 set 态，
    # 12-19 驳回稿踢回来的就是这张旧图；换封面重试必须无条件 inject 新图。
    if not os.path.isfile(cover):
        raise SystemExit("✗ 封面文件不存在：%s" % cover)
    old_cover_src = F._cover_src(cdp) or ""
    log("封面(替换前): svg=%s | src=%s" % (st.get("cover"), old_cover_src[:90]))
    cst, cinfo = F.inject_cover(cdp, cover)
    cover_state = str(cst)
    log("封面注入:", cover_state, "|", str(cinfo)[:100])
    time.sleep(3)
    new_cover_src = F._cover_src(cdp) or ""
    if cover_state in ("landed", "staged") and new_cover_src == old_cover_src:
        cover_state = "failed"
        log("✗ 封面 src 注入后没变（替换未生效）:", new_cover_src[:90])
    log("封面(替换后): src=%s | 已换=%s"
        % (new_cover_src[:90], new_cover_src != old_cover_src))

    ok_fields = (st.get("origin") is True and bool(st.get("tags"))
                 and cover_state in ("landed", "staged"))
    log("抽屉四要素:", "齐全" if ok_fields else "不全",
        "| 原创=%s 标签=%s 封面=%s 摘要=%s字"
        % (st.get("origin"), st.get("tags"), cover_state, len(abstract)))
    if not ok_fields:
        raise SystemExit("✗ 字段不全，停（不提交）")

    if not a.confirm:
        log("\n（未提交）抽屉已备好；加 --confirm 才点「确认发布」。")
        return 0

    # 提交前基线（pic / hs），提交后用来判「封面图是否换了、状态是否离开驳回」
    before_state = api_state(cdp, article)
    log("提交前 articleList:", json.dumps(before_state, ensure_ascii=False))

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

    # ---- 5) 回读：articleList 状态 + pic（封面）是否变化；--watch 轮询 ----
    time.sleep(3)
    after = api_state(cdp, article)
    log("articleList 状态:", json.dumps(after, ensure_ascii=False))
    pic_old = str(before_state.get("pic") or "")
    pic_new = str(after.get("pic") or "")
    log("封面 pic: %s → %s | 已换=%s"
        % (pic_old[-40:], pic_new[-40:], bool(pic_new) and pic_new != pic_old))
    log("匿名公开页:", json.dumps(public_state(article), ensure_ascii=False))
    if a.watch > 0:
        deadline = time.time() + a.watch
        last = json.dumps(after, ensure_ascii=False, sort_keys=True)
        while time.time() < deadline:
            time.sleep(15)
            cur = api_state(cdp, article)
            sig = json.dumps(cur, ensure_ascii=False, sort_keys=True)
            if sig != last:
                log("  [%s] 状态变化: %s" % (time.strftime("%H:%M:%S"), sig))
                last = sig
            pic_now = str(cur.get("pic") or "")
            if pic_now and pic_now != pic_old and cur.get("hs") != 3:
                log("  ✓ 离开驳回且 pic 已换新：%s" % pic_now[-50:])
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
