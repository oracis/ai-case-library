# -*- coding: utf-8 -*-
"""腾讯云：接续当前已打开的发布抽屉，填好 4 项，留给用户手动点确认发布。

不重新 cdp.open（避免抽屉状态丢失）。连当前草稿页 → 确保抽屉开 →
填原创/标签/摘要/封面 → 不点确认 → 轮询到发表成功 → 落账。
"""
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import juejin_publish as J            # noqa: E402
import yun_finalize as Y              # noqa: E402
import ui_wait as W                   # noqa: E402
from csdn_publish import split_md     # noqa: E402

DRAFT = "366530"
CASE = "advanced-gsc-mcp"
COVER = os.path.join(ROOT, "out", "articles", "advanced-gsc-mcp-cover.png")
TAGS = ("架构设计",)
WAIT_SEC = 300


def connect_tab():
    tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9228/json/list",
                                            timeout=5))
    t = [x for x in tabs if x.get("type") == "page"
         and "write-new?draftId=%s" % DRAFT in x.get("url", "")][0]
    c = J._CDP.__new__(J._CDP)
    c.ws = J._WS(t["webSocketDebuggerUrl"])
    c._id = 0
    return c


def ev(cdp, js):
    return cdp.eval(js)


def real_click(cdp, finder_js):
    """用真实鼠标点（CDP eval 的 .click() 对部分控件无效）。"""
    pos = Y._pos_of(cdp, finder_js)
    if not isinstance(pos, dict):
        return False
    for typ in ("mousePressed", "mouseReleased"):
        cdp.send("Input.dispatchMouseEvent", {"type": typ,
                 "x": pos["x"], "y": pos["y"], "button": "left",
                 "clickCount": 1})
    return True


def main():
    print("=== 腾讯云：接续抽屉 + 手动确认 ===", flush=True)
    cdp = connect_tab()
    print("  已连草稿页", flush=True)
    Y.LAST_COVER.update(state="", evidence="")

    # 确保抽屉打开
    drawer = ev(cdp, "!!document.querySelector('.editor-publish-drawer')")
    if not drawer:
        if not real_click(cdp, Y._JS_GO_PUBLISH):
            print("  ✗ 找不到「去发布」", flush=True)
            return 2
        W.wait_js(cdp, "!!document.querySelector('.editor-publish-drawer')",
                  5.0, gap=0.2)
    print("  ✓ 发布抽屉已开", flush=True)

    title = str(ev(cdp, "(document.querySelector('textarea.cdc-article-editor__title-input')||{}).value||''") or "")
    print("  [准备] 标题:", title, flush=True)

    # 幂等闸
    already, aid, state, why = Y._tc_existing_article(cdp, title)
    if already:
        print("  ⛔ 幂等闸命中：已有文章 articleId=%s state=%s %s"
              % (aid, state, why), flush=True)
        return 3

    # 1) 原创：真实鼠标点第一个 radio
    if not real_click(cdp, "document.querySelectorAll('.t-radio__former')[0]"):
        print("  ✗ 原创radio找不到", flush=True)
        return 2
    time.sleep(0.5)
    checked = ev(cdp, "(document.querySelectorAll('.t-radio__former')[0]||{}).checked")
    if checked is not True:
        # 退回 eval click
        checked = ev(cdp, "(function(){var r=document.querySelectorAll('.t-radio__former')[0];if(r){r.click();return r.checked}return false})()")
    print("  ✓ 原创checked:", checked, flush=True)

    # 2) 标签：真实键盘 + 点候选
    for tag in TAGS:
        p = Y._pos_of(cdp, "document.querySelectorAll('.cdc-tags-input__input')[0]")
        if not isinstance(p, dict):
            print("  ✗ 标签输入框找不到", flush=True)
            return 2
        for typ in ("mousePressed", "mouseReleased"):
            cdp.send("Input.dispatchMouseEvent", {"type": typ,
                     "x": p["x"], "y": p["y"], "button": "left", "clickCount": 1})
        W.wait_js(cdp, "(function(){var i=document.querySelectorAll('.cdc-tags-input__input')[0];return !!i && document.activeElement===i;})()",
                  1.0, gap=0.1)
        for ch in tag:
            cdp.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
            time.sleep(0.12)
        opt_js = """
          [].filter.call(document.querySelectorAll('li,div[class*=option],span,div'),
            function(e){ return e.offsetParent !== null
              && (e.textContent||'').trim() === %s
              && e.children.length === 0; })[0]""" % json.dumps(tag)
        opt, _ = W.wait_value(lambda: Y._pos_of(cdp, opt_js), 6.0, gap=0.2)
        if not isinstance(opt, dict):
            print("  ✗ 标签「%s」没有下拉候选" % tag, flush=True)
            return 2
        for typ in ("mousePressed", "mouseReleased"):
            cdp.send("Input.dispatchMouseEvent", {"type": typ,
                     "x": opt["x"], "y": opt["y"], "button": "left", "clickCount": 1})
        W.wait_until(lambda: tag in str(ev(cdp, "(document.querySelector('.cdc-tags-input')||{}).innerText||''") or ""),
                     2.0, gap=0.15)
        zone = str(ev(cdp, "(document.querySelector('.cdc-tags-input')||{}).innerText||''"))
        if tag not in zone:
            print("  ✗ 标签「%s」没选中" % tag, flush=True)
            return 2
        print("  ✓ 标签「%s」已选" % tag, flush=True)

    # 3) 摘要
    src = os.path.join(ROOT, "drafts", "newbatch", "tencentcloud", "%s.md" % CASE)
    body = ""
    if os.path.isfile(src):
        _, body = split_md(open(src, encoding="utf-8").read())
    abstract = Y.first_paragraph(body)
    if abstract:
        n = ev(cdp, """
        (function(){var t=document.querySelector('.editor-publish-drawer__textarea-main');
          if(!t) return -1;
          var s=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
          s.call(t,%s); t.dispatchEvent(new Event('input',{bubbles:true}));
          return t.value.length;})()""" % json.dumps(abstract))
        print("  ✓ 摘要", n, "字", flush=True)

    # 4) 封面
    if not os.path.isfile(COVER):
        print("  ✗ 封面不存在", flush=True)
        return 2
    cover_state, cmsg = Y.inject_cover(cdp, COVER)
    print("  ✓ 封面:", cover_state, str(cmsg)[:50], flush=True)
    if cover_state == "failed":
        print("  ✗ 封面没挂上", flush=True)
        return 2

    Y._hook_publish(cdp)

    print("\n" + "=" * 60, flush=True)
    print("  >>> 4 项已填好。请在有头窗口手动点「确认发布」", flush=True)
    print("  >>> 若弹滑块请手动拖。脚本轮询最多 %ds。" % WAIT_SEC, flush=True)
    print("=" * 60 + "\n", flush=True)

    deadline = time.time() + WAIT_SEC
    article_id = ""
    published = False
    last_tick = 0
    while time.time() < deadline:
        try:
            url = str(ev(cdp, "location.href") or "")
        except Exception:
            time.sleep(2)
            continue
        article_id = Y._published_article_id(cdp) or article_id
        if "draftId=" not in url or article_id:
            published = True
            print("  ✓ 检测到发表! url=%s articleId=%s" % (url[:80], article_id), flush=True)
            break
        tick = int(deadline - time.time())
        if tick // 30 != last_tick // 30:
            print("  ...等待手动确认（剩 %ds）" % tick, flush=True)
            last_tick = tick
        time.sleep(3)

    if not published:
        print("  ⏱ 超时未检测到发表。请跑 tc_manage.py status 按标题确认，别盲目重发。", flush=True)
        return 4

    if article_id:
        cov_ok, cov_info = Y.verify_cover_after_submit(cdp, article_id, timeout=120)
        print("  封面复核:", "OK" if cov_ok else "未落库", str(cov_info)[:70], flush=True)
    kv = {"tc_draft": DRAFT}
    if article_id:
        kv["tc_article"] = article_id
    Y.ledger_set(CASE, **kv)
    if article_id:
        Y._record_publish_state(CASE, DRAFT, article_id, title, platform="tencentcloud")
    Y._record_cover(CASE, "tencentcloud", remote_id=article_id)
    print("  ✓ 台账已落 tc_draft=%s tc_article=%s" % (DRAFT, article_id), flush=True)
    return 0


if __name__ == "__main__":
    rc = main()
    print("EXIT=%s" % rc, flush=True)
    sys.exit(rc)
