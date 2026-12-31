#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两朵云草稿创建（走 9228 CDP，**不依赖 CSDN 同步助手扩展**）。

为什么有这个脚本（2026-10-30）：
  建稿原先只走 `sync_longtail.py` → CSDN 同步助手 MCP（ws://127.0.0.1:3721）。
  实测两个硬伤：
    ① 扩展 WS 会瞬时断开 ⇒ 整篇同步静默失败（3ak-track-field 就这么丢过）；
    ② 扩展里的阿里云登录态是**易失**的，会自己掉（要重新扫码），
       而同一时刻腾讯云/掘金/头条/B站都在线 ⇒ 平台特异性掉线。
  ⇒ 治本：建稿改走**常驻 CDP Chrome**（`chrome-yun-profile`，端口 9228）。
  该 profile 的登录态是**磁盘持久**的（阿里云/腾讯云账号 2026-10-30 实测
  都在线），且 `yun_finalize.py` 的收尾/发表早已验证这条通道可用。
  ⇒ 本脚本把「建草稿」也搬到 9228，扩展只留作历史路径。

各平台建稿机制（2026-10-30 实测）：
  阿里云  /article/new —— `#title` + 正文（见下）+ 点「存为草稿」
          → 平台 POST articleDraft/* 返回新 aid
  腾讯云  /article/write-new —— `.cdc-article-editor__title` + `#editor-container`
          → 点「存草稿」→ 平台 POST 草稿接口返回新 draftId

⚠⚠ 两个把本脚本坑了一整轮的 CDP 事实（照抄前先读）：
  ① **IIFE 必须以 `)()` 结尾**。写成 `(function(){...})` 时 V8 把它当**函数
     表达式**求值，返回函数对象本身（type=function, value={}），函数体**压根
     没执行**；而 `_CDP.eval` 只取 `result.value`，于是拿到 falsy 的 {}，
     表现为「元素明明存在却找不到」。所有 eval 的 JS 一律 `)()` 收尾。
  ② **阿里云正文的真身不是 `#article-editor`**。那是 `display:none` 的
     `mditor-hidden` **镜像**（focus() 失败、activeElement 停在 BODY）；
     真身是 `.mditor` 内的 `textarea.textarea`（split 模式的输入层）。
     往真身注入并派发 input 后，**镜像会自动同步**，应用层即拿到 markdown。

用法：
  python scripts/yun_draft_cdp.py --case plausible
  python scripts/yun_draft_cdp.py --case plausible --platforms aliyun
  python scripts/yun_draft_cdp.py --file drafts/wechat/x.md --case x
  python scripts/yun_draft_cdp.py --case plausible --dry      # 只建不记账

红线：本脚本**只建草稿，不发表**。发表仍走 yun_finalize 的 --publish 双门禁。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from cdp_core import close_tab  # noqa: E402  先关 tab 再关 WS 单一源

import chrome_cdp_launch as L                     # noqa: E402
from juejin_publish import _CDP                   # noqa: E402  stdlib CDP 客户端
from csdn_publish import md_to_html, split_md        # noqa: E402

PORT = 9228
PROFILE = os.path.expandvars(r"%USERPROFILE%\chrome-yun-profile")
LEDGER = os.path.join(ROOT, "data", "longtail_sync.json")

ALIYUN_NEW = "https://developer.aliyun.com/article/new"
TENCENT_NEW = "https://cloud.tencent.com/developer/article/write-new"
LIST_DRAFT_EP = ("/developer/api/articleDraft/listDraft"
                 "?pageSize=30&pageNum=1")   # 建稿前查重复用（12-02）

# 页面内埋点：把 fetch/XHR 的**请求体与响应体**都记下来，
# 这样建稿走的是哪个接口、返回了什么新 id，一次看清（不用猜）。
JS_HOOK = """
(function(){
  if (window.__calls) return 'already';
  window.__calls = [];
  function rec(o) { try { window.__calls.push(o); } catch (e) {} }
  var of = window.fetch;
  window.fetch = function(u, o) {
    var m = (o && o.method) || 'GET';
    var b = (o && o.body) ? String(o.body).slice(0, 1200) : null;
    var p = of.apply(this, arguments);
    if (m !== 'GET') {
      p.then(function(res) {
        return res.clone().text().then(function(t) {
          rec({k: 'fetch', url: String(u), method: m, body: b, resp: t.slice(0, 800)});
        });
      }).catch(function() {});
    }
    return p;
  };
  var oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(m, u) {
    this.__m = m; this.__u = u; return oo.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function(b) {
    var m = this.__m, u = this.__u;
    var body = b ? String(b).slice(0, 1200) : null;
    this.addEventListener('load', function() {
      var t = '';
      try { t = String(this.responseText || '').slice(0, 800); } catch (e) {}
      rec({k: 'xhr', url: String(u), method: m, body: body, resp: t});
    });
    return os.apply(this, arguments);
  };
  return 'hooked';
})()
"""

JS_CALLS = "JSON.stringify(window.__calls || [])"


def _connect():
    """9228 已起就直连；否则起带登录态 profile（默认无头）。返回 (proc|None, cdp)。"""
    import urllib.request
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        op.open("http://127.0.0.1:%d/json/version" % PORT, timeout=3).read()
        return None, _CDP(PORT)
    except Exception:
        pass
    headed = str(os.environ.get("CHROME_HEADED", "")).lower() in ("1", "true", "yes")
    L.clear_proxy()
    L.remove_lock(PROFILE)
    chrome, _ = L.pick_chrome()
    if not chrome:
        raise SystemExit("找不到 Chrome")
    extra = () if headed else ("--window-size=1440,900",)
    proc = subprocess.Popen(
        L.build_args(chrome, PROFILE, port=PORT, headless=not headed, extra=extra),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL)
    if not L.wait_cdp(proc, timeout=45, port=PORT):
        raise SystemExit("Chrome CDP 没起来")
    return proc, _CDP(PORT)


def _click_by_text(cdp, text, tags="button,[role=button]"):
    """按按钮文案真实鼠标点击。返回 True 表示点到了。

    ⚠ 阿里云底部固定栏 `.publish-fixed` 是 position:fixed（offsetParent=null），
      且它整条文本链（publish-fixed → wrapper → box → box-btn）都含
      「草稿箱存为草稿发布文章」这串文字 ⇒ 按「全文档找文字命中」会被祖先
      节点干扰。按标签 + 全等文案定位才稳。
    ⚠ tags 可放宽到含 div/span（腾讯云的「切换 MD 编辑器」就是 DIV），
      此时用**面积最小**的命中者，避免命中外层容器。
    ⚠ IIFE 必须 `)()` 收尾，否则函数体不执行（见模块 docstring ①）。
    """
    js = """
(function(){
  var want = %s;
  var bs = document.querySelectorAll(%s);
  var best = null;
  for (var i = 0; i < bs.length; i++) {
    var b = bs[i];
    if ((b.textContent || '').trim() !== want) continue;
    if (b.offsetParent === null) continue;
    var r = b.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    var area = r.width * r.height;
    if (!best || area < best.area) {
      best = {b: b, area: area, x: r.x + r.width / 2, y: r.y + r.height / 2};
    }
  }
  if (!best) return '';
  var hit = document.elementFromPoint(best.x, best.y);
  return JSON.stringify({
    x: best.x, y: best.y,
    covered: !(hit && (best.b === hit || best.b.contains(hit))),
    hit: hit ? (hit.tagName + '.' + (hit.className || '').toString().slice(0, 40))
             : 'null'
  });
})()""" % (json.dumps(text), json.dumps(tags))
    pos = cdp.eval(js)
    if not pos:
        print("    ⚠ 没找到「%s」按钮" % text)
        return False
    pos = json.loads(pos)
    if pos.get("covered"):
        # 被遮挡 ⇒ 真实鼠标会打在遮挡物上，改用原生 click 兜底
        print("    ⚠ 按钮被「%s」遮挡，改用原生 click()" % pos.get("hit"))
        cdp.eval("""
(function(){
  var bs = document.querySelectorAll('button,[role=button],div,span,a');
  var want = %s, best = null;
  for (var i = 0; i < bs.length; i++) {
    var b = bs[i];
    if ((b.textContent || '').trim() !== want) continue;
    if (b.offsetParent === null) continue;
    var r = b.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    var a = r.width * r.height;
    if (!best || a < best.a) best = {b: b, a: a};
  }
  if (!best) return 'not found';
  best.b.click();
  return 'clicked';
})()""" % json.dumps(text))
        time.sleep(1)
        return True
    for tp, buttons in (("mousePressed", 1), ("mouseReleased", 0)):
        cdp.send("Input.dispatchMouseEvent",
                 {"type": tp, "x": pos["x"], "y": pos["y"], "button": "left",
                  "clickCount": 1, "buttons": buttons})
        time.sleep(0.08)
    return True


def _wait_for(cdp, expr, timeout=40):
    """轮询等页面条件成立（返回 True/False）。

    ⚠ 预埋点在 reload 后**立刻**生效（脚本一执行就装上了），但那时阿里云
      的 SPA 还没渲染完 ⇒ 直接注入会得到「not found」。必须等编辑器就位。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if cdp.eval(expr):
                return True
        except Exception:                                       # noqa: BLE001
            pass
        time.sleep(1.5)
    return False


def _read_calls(cdp, only=None):
    """回读页面埋点里的出站调用。only 为 URL 关键词过滤。"""
    raw = cdp.eval(JS_CALLS)
    try:
        arr = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except Exception:
        return []
    if only:
        arr = [c for c in arr if only in (c.get("url") or "")]
    return arr


# 日志/埋点上报噪声：跟建稿无关，捞aid 时要滤掉
NOISE = ("log-global", "logstores", "xconsole", "arms-retcode", "cn-shanghai.log",
         "aliyun.com/r.png", "tracker", "g.alicdn", "alicdn.com", "beacon")


def _is_noise(url):
    u = (url or "").lower()
    return any(n in u for n in NOISE)


def _arm_hook(cdp):
    """**在任何页面脚本执行前**埋点（2026-10-30 关键修正）。

    ⚠ 事后替换 `window.fetch` 拦不到调用 —— 页面脚本在模块初始化时就把
      fetch 捕获进自己作用域了，事后改 window.fetch 对它无效（实测：
      点「存为草稿」后只捞到一堆日志上报，建稿接口一个没抓到）。
      ⇒ 用 Page.addScriptToEvaluateOnNewDocument 在脚本执行前埋，
        再 Page.reload 让埋点生效。
      ⚠ Page.reload 之前必须先 Page.enable，否则 reload 是空操作
        （实测：不 enable 时埋点未生效，因为页面压根没重载过）。
    """
    try:
        cdp.send("Page.enable")
        r1 = cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": JS_HOOK})
        print("    埋点注册: %s" % json.dumps(r1.get("result", {}), ensure_ascii=False)[:80])
        cdp.send("Page.reload", {"ignoreCache": False})
    except Exception as e:                                      # noqa: BLE001
        print("    ⚠ 预埋点失败(%s)，退回事后埋点" % str(e)[:60])
        cdp.eval(JS_HOOK)
        return
    ok = False
    for _ in range(12):
        time.sleep(1.5)
        try:
            if cdp.eval("typeof window.__calls !== 'undefined'") is True:
                ok = True
                break
        except Exception:                                       # noqa: BLE001
            continue
    print("    预埋点: %s" % ("生效" if ok else "未生效"))


def _read_toast(cdp):
    """读页面上的 toast / 校验提示（保存失败时平台会弹提示）。"""
    return cdp.eval("""
(function(){
  var out = [];
  var sels = ['.next-message','.next-notice','.next-notification','.next-toast',
              '[class*=message-notice]','.publish-message','[role=alert]',
              '.ant-message','.ant-notification'];
  for (var i = 0; i < sels.length; i++) {
    var ns = document.querySelectorAll(sels[i]);
    for (var j = 0; j < ns.length && j < 4; j++) {
      var e = ns[j];
      var t = (e.innerText || e.textContent || '').trim();
      if (t) out.push(t.slice(0, 60));
    }
  }
  return JSON.stringify(out.slice(0, 6));
})()""")


def _extract_id(blob, loose=False):
    """从请求/响应文本里抠出草稿 id。

    ⚠ 2026-10-30 踩过：宽松匹配 `"id":(\\d+)` 会把无关接口（如
      getTaskGroup 的 {"id":748}）当成草稿 id ⇒ **假成功**。
      默认只认 aid/draftId 这类**草稿语义**字段；loose=True 才放开 id。
    """
    for pat in (r'"aid"\s*:\s*(\d+)', r'"draftId"\s*:\s*"?(\d+)',
                r'\baid=(\d+)', r'\bdraftId=(\d+)'):
        m = re.search(pat, blob or "")
        if m:
            return m.group(1)
    if loose:
        m = re.search(r'"id"\s*:\s*(\d+)', blob or "")
        if m:
            return m.group(1)
    return ""


def _load_ledger():
    if not os.path.exists(LEDGER):
        return {}
    with open(LEDGER, encoding="utf-8") as f:
        return json.load(f) or {}


def _new_key(case):
    """<case>-<date>-<序号>，与 sync_longtail 同构，台账可互相读。"""
    ledger = _load_ledger()
    day = time.strftime("%Y-%m-%d")
    n = 1
    while "%s-%s-%d" % (case, day, n) in ledger:
        n += 1
    return "%s-%s-%d" % (case, day, n)


def _remember(key, entry):
    """写台账：保原文件格式 + 原子写。

    ⚠ 2026-10-30 MEMORY 铁律「写 data/*.json 保格式」：longtail_sync.json
    实测是 indent=1 + 末尾换行。用默认 indent=2 写会制造整文件格式噪音
    （2026-10-20 已在别处踩过，3156 行全红）。

    行尾**固定 LF**（2026-12-01 更正）：原注释是「用 detect_newline 跟随原文件」，
    但该文件当年之所以变成 CRLF，正是 `sync_longtail.py` 裸 `open(...,"w")` 在
    Windows 上写出来的 —— 这里再「跟随」等于把它固化。`.gitattributes` 全局
    `eol=lf`，跟随没有任何正当理由。
    """
    from atomicio import write_text     # noqa: PLC0415
    ledger = _load_ledger()
    ledger[key] = entry
    text = json.dumps(ledger, ensure_ascii=False, indent=1) + "\n"
    write_text(LEDGER, text, newline="\n")


def _remember_db(case, results, title=""):
    """同步写 SQLite `platform_posts`（state=draft）。

    🚨 2026-11-04 补：此前只写 `longtail_sync.json`，而
    `publish_one.py` 的 `remote` 闸只读 SQLite（`db.get_post`）——
    于是「刚建好草稿」和「从没建过草稿」在闸眼里一模一样，报
    `台账没有远端草稿 id`，照提示再跑一次 `--upload` 就会**建出第二份
    草稿**。两份草稿各自可能被发表，正是重复稿的来源。

    `upsert_post` 的状态只前进不回退（`_STATE_RANK`），所以 draft 不会
    盖掉已有的 published；已发过的稿子这里只补 draft_id，不改状态。
    """
    try:
        import db                                    # noqa: PLC0415
    except Exception as e:                           # noqa: BLE001
        print("  ⚠ SQLite 台账不可用（%s），只写 JSON" % repr(e)[:80])
        return
    conn = db.get_conn()
    try:
        for plat, info in results.items():
            if not info.get("ok") or not info.get("draftId"):
                continue
            db.upsert_post(conn, case, plat, {
                "draft_id": str(info["draftId"]),
                "state": "draft",
                "url": info.get("url") or "",
                "title": title,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
        conn.commit()
        print("✓ SQLite platform_posts ← %d 个平台（state=draft）"
              % len([r for r in results.values() if r.get("ok")]))
    finally:
        db.close_conn()


def _fill_text(cdp, selector, value):
    """往 input/textarea 填值（React 受控 ⇒ 必须用原生 setter + 事件）。"""
    return cdp.eval("""
(function(){
  var el = document.querySelector(%s);
  if (!el) return 'not found';
  var proto = el.tagName === 'TEXTAREA'
    ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
  var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, %s);
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return 'ok len=' + (el.value || '').length;
})()""" % (json.dumps(selector), json.dumps(value)))


# --------------------------------------------------------------------------
# 阿里云
# --------------------------------------------------------------------------
def create_aliyun(cdp, title, body_md, abstract=""):
    """阿里云建草稿。返回 (aid, 失败原因)。"""
    cdp.open(ALIYUN_NEW)
    time.sleep(3)
    _arm_hook(cdp)                      # 预埋点（含一次 reload）
    if not _wait_for(cdp, "!!document.querySelector('#title')"):
        return "", "等不到阿里云编辑器（#title 不出现）"
    import yun_finalize as F                             # noqa: PLC0415
    F._close_disclaimer(cdp)
    time.sleep(1)

    r = _fill_text(cdp, "#title", title)
    print("    标题注入: %s" % r)
    if r == "not found":
        return "", "没有 #title"

    # 正文：真身是 .mditor 内的 textarea.textarea（#article-editor 只是镜像）
    r = cdp.eval("""
(function(){
  var real = document.querySelector('.mditor textarea.textarea');
  if (!real) return 'no real textarea';
  var setter = Object.getOwnPropertyDescriptor(
    window.HTMLTextAreaElement.prototype, 'value').set;
  setter.call(real, %s);
  real.dispatchEvent(new Event('input', {bubbles: true}));
  return 'ok len=' + real.value.length;
})()""" % json.dumps(body_md))
    print("    正文注入（.mditor 真身）: %s" % r)
    if r == "no real textarea":
        return "", "找不到 .mditor textarea.textarea"
    time.sleep(2)
    # 镜像是否同步（应用层拿到 markdown 的证据）
    mirror = cdp.eval("""
(function(){
  var m = document.querySelector('#article-editor');
  var real = document.querySelector('.mditor textarea.textarea');
  return JSON.stringify({realLen: real ? real.value.length : -1,
                         mirrorLen: m ? m.value.length : -1});
})()""")
    print("    镜像回读: %s" % mirror)
    if abstract:
        print("    摘要注入: %s" % _fill_text(cdp, "#abstractContent", abstract))

    if not _click_by_text(cdp, "存为草稿"):
        return "", "没找到「存为草稿」按钮"
    print("    已点「存为草稿」，等平台落库…", flush=True)
    time.sleep(9)
    print("    URL: %s" % cdp.eval("location.href"))

    # 判据顺序：埋点捞 aid（最快）→ 草稿箱按标题回读（可靠）。
    # ⚠ 不要「抓不到就判失败」：2026-11-01 trustmrr 因此被判假失败，
    #   人工又补点了一次 ⇒ 草稿箱两条同名。补点前必须先回读一次。
    aid = ""
    for attempt in (1, 2):
        if attempt > 1:
            # 🚨 2026-12-05：补点是重复草稿的头号来源（当天 easymix / 3dplotter
            #   各出现一对同 md5 重复稿）。第一次「存为草稿」往往**已经成功**，
            #   只是异步落库晚于 9s 的埋点回读；盲目补点就建成第二条。
            #   补点前必须用 listDraft 接口多轮回读，确认草稿箱真的没有同标题稿，
            #   才允许补点。这里宁可少发一次、不可建出重复稿。
            print("    ⚠ 第一次点击暂无落库证据 ⇒ 补点前用草稿箱接口复核…", flush=True)
            confirmed = ""
            for rnd in range(1, 5):
                confirmed = _aliyun_find_draft(cdp, title)
                if confirmed:
                    print("    ✓ 复核第 %d 轮发现草稿已落库 aid=%s ⇒ 不补点"
                          % (rnd, confirmed), flush=True)
                    break
                print("    复核第 %d/%d 轮草稿箱无同标题，再等 6s…" % (rnd, 4),
                      flush=True)
                time.sleep(6)
            if confirmed:
                aid = confirmed
                break
            print("    ⚠ 4 轮复核确无草稿，补点一次", flush=True)
            _click_by_text(cdp, "存为草稿")
            time.sleep(9)
        aid = _harvest_id(cdp) or _aliyun_find_draft(cdp, title)
        if aid:
            break
    if aid:
        return aid, ""
    print("    验证码态: %s" % str(_captcha_present(cdp))[:200])
    print("    toast: %s" % str(_read_toast(cdp))[:200])
    return "", "两次点击后草稿箱仍未出现同标题草稿"


def _harvest_id(cdp):
    """从埋点里的写操作中捞新草稿 id。

    ⚠ 只看应用自己的 `/developer/api/` 调用 —— 页面还会并发打一堆阿里云
      控制台/日志/验证码接口，全打出来会淹掉真正的建稿调用。
    ⚠ 只认 URL 含 draft/article/save 的调用：message/task/captcha 这类
      接口的返回里也有 id，取错就是**假成功**（2026-10-30 踩过 getTaskGroup
      的 {"id":748}）。
    """
    cands = []
    for c in _read_calls(cdp):
        url = c.get("url") or ""
        if _is_noise(url) or "/developer/api/" not in url:
            continue
        low = url.lower()
        if not any(k in low for k in ("draft", "article", "save", "publish")):
            continue
        # ⚠ 列表接口的返回里也有 draftId（旧草稿的）⇒ 不能当建稿证据
        if "getuserarticledrafts" in low or "draftlist" in low:
            continue
        cands.append(c)
    aid = ""
    for c in cands:
        print("    → %s %s" % (c.get("method"), (c.get("url") or "")[:88]))
        if c.get("body"):
            print("      body: %s" % (c.get("body") or "")[:220])
        if c.get("resp"):
            print("      resp: %s" % (c.get("resp") or "")[:320])
        got = _extract_id((c.get("resp") or "") + " " + (c.get("body") or ""))
        if got:
            aid = got
    return aid


def _captcha_present(cdp):
    """检测阿里云风控验证码是否弹了（滑块/拼图）。

    2026-10-30 实测：9228 无头跑时，存草稿会触发
    `POST /developer/api/captcha2/encryptedSceneId` + `InitCaptchaV3`
    （CaptchaType=PUZZLE）⇒ 保存被风控拦下。日志里明写 BROWSER=HeadlessChrome
    ⇒ 无头指纹是首要触发点，有头模式可绕。
    """
    r = cdp.eval("""
(function(){
  var out = [];
  var ifr = document.querySelectorAll('iframe');
  for (var i = 0; i < ifr.length; i++) {
    var s = ifr[i].src || '';
    if (s.indexOf('captcha') >= 0) out.push('iframe:' + s.slice(0, 90));
  }
  var sels = ['[class*=captcha]','.aliyun-captcha','#captcha',
              '[id*=captcha]','[class*=verify]'];
  for (var k = 0; k < sels.length; k++) {
    var ns = document.querySelectorAll(sels[k]);
    for (var j = 0; j < ns.length && j < 3; j++) {
      var e = ns[j];
      if (e.offsetParent === null) continue;
      out.push(sels[k] + ':' + (e.className || '').toString().slice(0, 40));
    }
  }
  return JSON.stringify(out.slice(0, 6));
})()""")
    return r


def _aliyun_find_draft(cdp, title):
    """草稿箱里按标题找 aid（兜底路径）。

    先把「草稿箱」入口的真实形态 dump 出来 —— 实测它**不是 <a>**（href 查询
    为空），多半是 JS 跳转的 div/span ⇒ 取其 href 或直接点它看跳转。
    """
    info = cdp.eval("""
(function(){
  var all = document.querySelectorAll('*');
  for (var i = 0; i < all.length; i++) {
    var e = all[i];
    if (e.children.length) continue;
    if ((e.textContent || '').trim() !== '草稿箱') continue;
    var r = e.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    return JSON.stringify({tag: e.tagName, html: e.outerHTML.slice(0, 260),
      parent: e.parentElement ? e.parentElement.outerHTML.slice(0, 320) : null});
  }
  return 'not found';
})()""")
    print("    草稿箱入口: %s" % str(info)[:340])
    href = ""
    if isinstance(info, str) and '"html"' in info:
        try:
            d = json.loads(info)
            blob = "%s %s" % (d.get("html") or "", d.get("parent") or "")
            m = re.search(r'href="([^"]+)"', blob)
            if m:
                href = m.group(1)
        except Exception:                                       # noqa: BLE001
            pass
    if href:
        url = href if href.startswith("http") else "https://developer.aliyun.com" + href
        print("    打开草稿箱: %s" % url)
        cdp.open(url)
        time.sleep(8)
        for c in _read_calls(cdp):
            url2 = c.get("url") or ""
            if _is_noise(url2) or "draft" not in url2.lower():
                continue
            print("    → 列表接口 %s" % url2[:90])
            resp = c.get("resp") or ""
            if title in resp:
                aid = _extract_id(resp)
                if aid:
                    return aid
    # ⚠ 真实列表接口是 `articleDraft/listDraft`。早期写的是 draftList / draft/list
    #   / articleDraft/list —— 三个全 404，于是「建成功了却回读不到」= 假失败
    #   （2026-11-01 trustmrr 就这么被判失败，同时又手动点了一次 ⇒ 两条重复草稿）。
    for ep in ("/developer/api/articleDraft/listDraft?pageSize=30&pageNum=1",
               "/developer/api/articleDraft/draftList?pageSize=20&pageNum=1"):
        r = cdp.eval("""
fetch(%s, {credentials: "include"})
  .then(function(r){ return r.text().then(function(t){ return r.status + "|" + t; }); })
  .catch(function(e){ return "ERR|" + e; })""" % json.dumps(ep))
        print("    草稿箱回读 %s → %s" % (ep.split("?")[0], str(r)[:200]))
        if not (isinstance(r, str) and "|" in r):
            continue
        _, _, payload = r.partition("|")
        try:
            data = json.loads(payload).get("data") or []
        except Exception:                                       # noqa: BLE001
            data = []
        hit = [x for x in data if (x.get("title") or "").strip() == title.strip()]
        if not hit:
            continue
        # 同名多条时取 aid 最大（最新建的那条）；重复草稿另行人工清理
        aids = [int(x.get("aid") or 0) for x in hit]
        print("    草稿箱命中 %d 条同标题，取 aid=%d" % (len(aids), max(aids)))
        return str(max(aids))
    return ""


# --------------------------------------------------------------------------
# 腾讯云
# --------------------------------------------------------------------------
def _mc_nid(cdp, selector):
    """DOM.getDocument → DOM.querySelector 拿 nodeId（0 表示没找到）。"""
    doc = cdp.send("DOM.getDocument")
    root = doc["result"]["root"]["nodeId"]
    q = cdp.send("DOM.querySelector", {"nodeId": root, "selector": selector})
    return (q.get("result") or {}).get("nodeId") or 0


def _feed_md_file(cdp, md_path, wait=45):
    """把 .md 灌进腾讯云 CodeMirror：「拦截文件对话框 → 点导入MD → 喂文件」。

    返回 "ok" / 失败原因。

    🚨 2026-11-14 实测（探针 `scripts/_oneoff/probe_tc_import_md.py`）：
      工具栏那个 `input[type=file][accept=".md,.markdown"]` 虽然**页面加载就
      常驻**（display:none，父节点 `.cdc-article-editor__tool-list`），但真正
      能用的 onChange 是**点击「导入MD」时才挂到重建后的 input 上**的 ——
        · 不点击直接 `DOM.setFileInputFiles` ⇒ 正文 30 秒仍空（静默无效）
        · 不点击、页内构造 File 赋 `input.files` + 派发 change ⇒ 同样无效
        · **点一次**后该 input 被 React 重建（nodeId 变了），此时喂文件 2 秒载入
      所以「绕开点击」这条路是死的，只能点击。

    🚨 但点击会弹 **Windows 原生文件选择框**（原来是人工点取消；无人值守时
      整条命令卡住）。解法是 `Page.setInterceptFileChooserDialog` 把对话框拦在
      CDP 里：页面收不到系统框，onChange 照常触发 —— 与
      `yun_finalize.upload_image()` 对阿里云用的是同一姿势。
    """
    files = [md_path.replace("\\", "/")]
    cdp.send("Page.enable")
    cdp.send("DOM.enable")
    cdp.send("Page.setInterceptFileChooserDialog", {"enabled": True})
    try:
        if not _click_by_text(cdp, "导入MD",
                              tags="button,[role=button],div,span,a"):
            return "没找到「导入MD」按钮"
        print("    已点「导入MD」（对话框已被 CDP 拦截，不弹窗）", flush=True)
        time.sleep(2)                   # 等 React 重建 input 并挂上 onChange
        nid = _mc_nid(cdp, "input[type=file]")
        if not nid:
            return "点击后仍找不到 file input"
        cdp.send("DOM.setFileInputFiles", {"nodeId": nid, "files": files})
        print("    导入MD 文件: %s" % md_path)
    finally:
        try:
            cdp.send("Page.setInterceptFileChooserDialog", {"enabled": False})
        except Exception:                                   # noqa: BLE001  恢复文件选择拦截失败不阻断清理
            pass

    # 🚨 2026-12-26 竞态修复：原来「>20 字即返回 ok」会在 MD 分块载入到
    # 967/3767 字时就放行，随后点存草稿只落了残稿。改成读目标字数并按
    # 「≥90% 目标 或 连续 3 秒字数不变且 >1000」收敛，再放行点存草稿。
    try:
        target = len(open(md_path, encoding="utf-8").read())
    except OSError:
        target = 0

    def cm_len():
        try:
            return int(cdp.eval(
                "(function(){var e=document.querySelector('.cm-content');"
                "return e ? (e.innerText||'').length : 0;})()") or 0)
        except Exception:
            return 0

    def loaded():
        n = cm_len()
        if n > 20 and target and n >= target * 0.9:
            return True
        # 字数稳定（连续 3 次采样不变）且已超过正文起步量也视为载入完成
        return n > 1000 and _last_stable(n)

    stable = {"n": 0, "ticks": 0}

    def _last_stable(n):
        if n == stable["n"]:
            stable["ticks"] += 1
        else:
            stable["n"], stable["ticks"] = n, 1
        return stable["ticks"] >= 3

    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(1)
        if loaded():
            print("    正文载入收敛: %d 字（目标 %d）" % (cm_len(), target), flush=True)
            return "ok"
    # 一次性重试：input 可能又被重建，重新取一次再喂
    nid = _mc_nid(cdp, "input[type=file]")
    if nid:
        try:
            cdp.send("DOM.setFileInputFiles", {"nodeId": nid, "files": files})
        except Exception:                                   # noqa: BLE001
            pass
        deadline = time.time() + 15
        while time.time() < deadline:
            time.sleep(1)
            if loaded():
                return "ok"
    return "导入MD 后正文未载入（.cm-content 为空）"


def create_tencent(cdp, title, body_md, abstract=""):
    r"""腾讯云建草稿。返回 (draftId, 失败原因)。

    ⚠ 2026-11-01 编辑器改版：旧 ProseMirror（#cdc-rich-editor + 「切换 MD
    编辑器」）已下线，换成 CodeMirror（cm-content）。旧注入流程整体失效
    （#cdc-rich-editor 永不出现 ⇒ 原先报「等不到编辑器」假失败）。
    新流程（实测可用）：标题仍走 textarea.cdc-article-editor__title-input；
    正文走工具栏「导入MD」的文件入口 —— 点完按钮用 CDP DOM.setFileInputFiles
    喂清理后的 .md，CodeMirror 完整载入 markdown（含 \$ 正确显示为字面 $，
    不触发数学渲染）。

    🚨 那一下点击会弹系统文件选择框 —— 现由 `_feed_md_file()` 用
      `Page.setInterceptFileChooserDialog` 拦掉，全程无需人工点取消。
      别改成「不点击直接喂文件」，实测静默无效（见该函数注释）。
    """
    cdp.open(TENCENT_NEW)
    time.sleep(3)
    _arm_hook(cdp)                      # 预埋点（含一次 reload）
    if not _wait_for(cdp,
            "!!document.querySelector('textarea.cdc-article-editor__title-input')"):
        return "", "等不到腾讯云编辑器（标题输入框不出现）"

    # 标题：真身仍是 textarea.cdc-article-editor__title-input
    r = _fill_text(cdp, "textarea.cdc-article-editor__title-input", title)
    print("    标题注入: %s" % r)
    if r == "not found":
        return "", "找不到标题输入框"

    # 正文：写清理后的 .md（去水印行），经「导入MD」文件入口灌进 CodeMirror
    clean_lines = [ln for ln in body_md.split("\n")
                   if not ln.startswith("> 平台：")]
    clean_md = "\n".join(clean_lines)
    tmp_dir = os.path.join(ROOT, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_md = os.path.join(tmp_dir, "_tc_import_%d.md" % int(time.time()))
    with open(tmp_md, "w", encoding="utf-8") as f:
        f.write(clean_md)

    fed = _feed_md_file(cdp, tmp_md)
    if fed != "ok":
        return "", fed
    print("    正文载入: %s 字" % cdp.eval(
        "(document.querySelector('.cm-content')||{innerText:''}).innerText.length"))


    if not _click_by_text(cdp, "存草稿"):
        return "", "没找到「存草稿」按钮"
    print("    已点「存草稿」，等平台落库…", flush=True)
    time.sleep(10)
    print("    URL: %s" % cdp.eval("location.href"))

    did = _harvest_id(cdp)
    if not did:
        print("    未抓到建稿接口 ⇒ 走草稿箱回读兜底")
        did = _tencent_find_draft(cdp, title)
    return did, ("" if did else "未抓到建稿接口，草稿箱也没匹配到")

def _tencent_find_draft(cdp, title):
    """腾讯云草稿箱按标题找 draftId（兜底路径）。

    列表接口已知：`POST /developer/api/article/getUserArticleDrafts`
    body {page, pageSize, contentType:"rich"}。
    ⚠ 这个接口的返回里**也有 draftId**（旧草稿的），所以绝不能拿它当
      「建稿成功」的证据 —— 必须按标题匹配到我们刚建的那条。
    """
    r = cdp.eval("""
fetch("/developer/api/article/getUserArticleDrafts",
      {method: "POST", credentials: "include",
       headers: {"Content-Type": "application/json"},
       body: JSON.stringify({page: 1, pageSize: 30, contentType: "rich"})})
  .then(function(r){ return r.text(); })
  .catch(function(e){ return "ERR|" + e; })""")
    print("    草稿箱回读: %s" % str(r)[:160])
    if not isinstance(r, str):
        return ""
    try:
        data = json.loads(r)
    except Exception:                                           # noqa: BLE001
        return ""
    items = data.get("list") or data.get("data") or []
    if isinstance(items, dict):
        items = items.get("list") or []
    for it in items:
        if not isinstance(it, dict):
            continue
        t = it.get("title") or ""
        if t.strip() == title.strip():
            did = it.get("draftId") or it.get("articleId")
            print("    匹配到草稿: title=%s draftId=%s" % (t[:30], did))
            return str(did) if did else ""
    return ""


def _ali_reuse_existing(cdp, case, title):
    """建稿前查重（2026-12-02）：台账 + 平台草稿箱，命中返回 (aid, source)。

    create_aliyun 只在建完之后按标题回读 aid ⇒ 若「建过稿但记账失败」，
    台账空、平台有稿，再建就是第二份（11-01 trustmrr 同型）。
    这里在建之前查一次，返回 ("", "") 表示可以安全新建。
    ⚠ 复用已连的 cdp，不另起浏览器（避免与建稿流程抢 9228）。
    """
    # ① 台账
    try:
        import ali_draft_ensure as AE
        aid, src = AE.check_ledger(case)
        if aid:
            return aid, "台账(%s)" % src
    except Exception as e:                                  # noqa: BLE001
        print("    查重台账失败（继续查平台）: %s" % str(e)[:120])

    # ② 平台草稿箱：必须先打开阿里云页面拿到 target，否则 cdp.ws=None
    cdp.open(ALIYUN_NEW)
    time.sleep(3)
    href = str(cdp.eval("location.href") or "")
    if "account.aliyun.com" in href or "/login" in href:
        print("    ⚠ 阿里云登录态已掉（跳转登录页）⇒ 拒绝新建")
        return "BLOCKED", "LOGIN_REQUIRED"
    js = """
fetch(%s, {credentials:"include"})
  .then(function(r){ return r.text().then(function(t){ return r.status + "|" + t; }); })
  .catch(function(e){ return "ERR|" + e; })""" % json.dumps(LIST_DRAFT_EP)
    r = cdp.eval(js)
    if not isinstance(r, str) or "|" not in r or r.startswith("ERR|"):
        print("    ⚠ 平台草稿箱查重失败（%s）⇒ 拒绝盲目新建" % str(r)[:100])
        return "BLOCKED", "平台查重失败"
    status, _, payload = r.partition("|")
    if status != "200":
        print("    ⚠ 平台草稿箱 HTTP %s ⇒ 拒绝盲目新建" % status)
        return "BLOCKED", "HTTP_%s" % status
    try:
        data = (json.loads(payload).get("data") or [])
    except Exception:                                       # noqa: BLE001
        data = []
    if isinstance(data, dict):
        data = data.get("list") or data.get("records") or []
    hit = [x for x in data if isinstance(x, dict)
           and (x.get("title") or "").strip() == title.strip()]
    if not hit:
        return "", ""
    aids = [int(x.get("aid") or 0) for x in hit if x.get("aid")]
    return (str(max(aids)) if aids else ""), "平台草稿箱"


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(
        description="两朵云草稿创建（9228 CDP，不依赖 CSDN 扩展）")
    ap.add_argument("--case", help="案例 id（对应 drafts/wechat/<case>.md）")
    ap.add_argument("--file", help="或直接指定 markdown 文件")
    ap.add_argument("--platforms", nargs="+", default=["aliyun", "tencentcloud"])
    ap.add_argument("--abstract", default="", help="阿里云摘要（缺省取正文首段）")
    ap.add_argument("--cover", default="",
                    help="封面外链（http(s)）。给则在正文首行插入该图 —— "
                         "与 MCP 路线的「正文首图」口径一致（腾讯云适配器会"
                         "丢弃 cover 参数，封面只能走正文图）")
    ap.add_argument("--dry", action="store_true", help="只建不记账")
    ap.add_argument("--reuse-existing", action="store_true",
                    help="建稿前查重（台账+平台草稿箱），有同标题草稿就复用、不新建；"
                         "查不了平台（登录态掉/接口失败）则拒绝新建（12-02）")
    args = ap.parse_args()

    src = args.file or os.path.join(ROOT, "drafts", "wechat", "%s.md" % args.case)
    if not os.path.exists(src):
        raise SystemExit("草稿不存在: %s" % src)
    case = args.case or os.path.splitext(os.path.basename(src))[0]
    title, body = split_md(open(src, encoding="utf-8").read())
    body = "\n".join(ln for ln in body.split("\n") if not ln.startswith("> 平台："))
    if args.cover:
        body = "![](%s)\n\n%s" % (args.cover, body)
    print("案例 %s ｜ 标题: %s ｜ 正文 %d 字" % (case, title, len(body)))
    if not args.abstract:
        import yun_finalize as F                            # noqa: PLC0415
        args.abstract = F.first_paragraph(body)

    proc, cdp = _connect()
    print("9228 CDP: %s" % ("已连上（复用常驻实例）" if proc is None else "新起"))
    results = {}
    try:
        for plat in args.platforms:
            print("\n=== %s ===" % plat, flush=True)
            if plat == "aliyun":
                if args.reuse_existing:
                    old, src = _ali_reuse_existing(cdp, case, title)
                    if old == "BLOCKED":
                        results[plat] = {"ok": False, "err": "查重失败(%s)⇒拒绝新建" % src}
                        print("  ✗ 平台草稿箱查重失败 ⇒ 拒绝新建（防重复草稿）")
                        continue
                    if old:
                        print("  ✓ 复用已有草稿 aid=%s（%s），不新建" % (old, src))
                        url = "https://developer.aliyun.com/article/new?edit=%s#/" % old
                        results[plat] = {"ok": True, "draftId": old, "url": url,
                                         "reused": True}
                        continue
                aid, err = create_aliyun(cdp, title, body, args.abstract)
                if aid:
                    url = "https://developer.aliyun.com/article/new?edit=%s#/" % aid
                    results[plat] = {"ok": True, "draftId": aid, "url": url}
                else:
                    results[plat] = {"ok": False, "err": err or "未知失败"}
            elif plat in ("tencentcloud", "tencent"):
                did, err = create_tencent(cdp, title, body, args.abstract)
                if did:
                    url = ("https://cloud.tencent.com/developer/article/"
                           "write-new?draftId=%s" % did)
                    results[plat] = {"ok": True, "draftId": did, "url": url}
                else:
                    results[plat] = {"ok": False, "err": err or "未知失败"}
            else:
                print("  跳过未知平台 %s" % plat)
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.bws.close()
        except Exception:                                     # noqa: BLE001  关 WS 失败不阻断清理
            pass

    print("\n--- 结果 ---")
    for plat, info in results.items():
        print("  %-14s %s %s" % (plat, "✓" if info.get("ok") else "✗",
                                  info.get("draftId") or info.get("err")))
    if args.dry:
        print("（--dry：不落账）")
        return
    key = _new_key(case)
    _remember(key, {"case": case, "title": title, "platforms": results,
                    "via": "cdp-9228", "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
    print("✓ 台账: %s ← %s" % (os.path.relpath(LEDGER, ROOT), key))
    _remember_db(case, results, title)
    print("  收尾/发表沿用: python scripts/sync_longtail.py --finalize --case %s "
          "--al-draft <aid> --tc-draft <did>" % case)


if __name__ == "__main__":
    main()
