#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两朵云草稿收尾（sync_longtail.py --finalize 的实现模块）。

腾讯云（UI 路线，今天实测）：
  write-new?draftId=<id> 直达编辑器 → 点「去发布」开抽屉（真实鼠标）
  → 点正文图缩略图设封面（synthetic click 即可）→ 点「一键提取」填摘要。
阿里云（API 直写路线，比 UI 稳）：
  putDraft 直接带 abstractContent + coverUrl（p_csrf = c_csrf cookie）。
  社区是发布时字段，草稿阶段平台不存（putDraft/draftDetail 均无该字段，
  发表 payload 才带 relationshipVOS:[{exId,...}]）——所以 finalize 阶段
  用真实鼠标在编辑器 UI 选中社区（页面态保持到发表），并记入台账
  data/yun_finalize.json 供发表步骤复用。

发表（--publish --i-said-publish 双门禁，缺一拒绝执行）：
  阿里云 UI 路线：编辑器选好社区 → 真实鼠标点「发布文章」→
  出现敏感信息确认框自动点「继续发布」→ 跳转 /article/<id> 即成功。

红线：不拿双门禁，谁也点不了「确认发布」。
"""
import base64
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from cdp_core import close_tab  # noqa: E402  先关 tab 再关 WS 单一源

import chrome_cdp_launch as L                     # noqa: E402
from juejin_publish import _CDP                   # noqa: E402
import ui_wait as W                               # noqa: E402

try:                                              # 人工闸提醒（置前+响铃），失败不影响发布
    import human_alert as HA                      # noqa: E402
except Exception:                                 # noqa: BLE001
    HA = None


def _human_front(cdp, times=1):
    """把 9228 窗口提到最前并响铃；任何异常都吞掉（提醒不该阻断发布）。"""
    if HA is None:
        return False
    try:
        return HA.alert(cdp, times)
    except Exception:                             # noqa: BLE001
        return False

# 「去发布」按钮定位表达式（finalize_tencent / _open_publish_drawer 共用；
# 轮询就绪条件也拿它当判据 —— 按钮出现=编辑器渲染完成，比固定 sleep 可靠）
_JS_GO_PUBLISH = """[].filter.call(document.querySelectorAll('button,[role=button],a,span,div'),
        function(e){ return e.offsetParent !== null
          && (e.textContent||'').trim() === '去发布'; })[0]"""

# 腾讯云编辑器草稿标题回填（= 草稿内容已就绪）：非空才算，空标题时按超时兜底
# 2026-11-01 编辑器改版后标题真身是 textarea.cdc-article-editor__title-input，
# 旧 #title 在 CodeMirror 页已不存在（2026-12-26 补双选择器兼容）。
_JS_TC_TITLE_LOADED = (
    "(function(){var t=document.querySelector('#title')||"
    "document.querySelector('textarea.cdc-article-editor__title-input');"
    "return !!(t && (t.value||'').length > 0);})()")

# 提交后的「已观察」判据：URL 不再带 draftId（跳回 write-new）或抓包钩子
# 已收到发布响应（window.__pub 非空）。只用于**提前结束等待**，不改后续判据。
_JS_TC_SUBMITTED = ("(location.href.indexOf('draftId=') < 0 || "
                    "((window.__pub||[]).length > 0))")

PORT = 9228
PROFILE = os.path.expandvars(r"%USERPROFILE%\chrome-yun-profile")
LEDGER = os.path.join(ROOT, "data", "yun_finalize.json")

# 发表链路把「封面到底设上了没有」写在这里，由 CLI 落进 `data/cover_readback.json`
# （`cover_verify.record()`）。为什么走全局而不是改返回值：这两个函数的返回
# 形态已被 publish_one / 手工调用依赖，加第三个返回值会静默改变解包行为。
# 🚨 只许在**真读到证据**时写 "ok"；读不到写 "unknown"，绝不许写 "ok"。
LAST_COVER = {"state": "", "evidence": ""}


def _set_cover(state, evidence=""):
    LAST_COVER["state"] = state
    LAST_COVER["evidence"] = str(evidence or "")[:300]


def _record_cover(case, platform, remote_id=None):
    """把 `LAST_COVER` 落进 `data/cover_readback.json`。

    `state` 为空 = 这条链路这次没判过封面（比如没走到封面那一步），
    **不记录**比记一条假的更安全 —— 空着会被闸判成 `unknown`。
    `remote_id` 就是这次发布的文章 id：回读证据必须钉在这篇文章上，
    否则同一 case 重发后旧文章的 `ok` 会让闸继续放行（2026-11-09 #119）。
    """
    st = LAST_COVER.get("state") or ""
    if not (case and st):
        return
    try:
        import cover_verify as CV
        CV.record(case, platform, st, LAST_COVER.get("evidence", ""),
                  source="yun_finalize", remote_id=remote_id)
        print("  封面台账：%s / %s ← %s（article %s）"
              % (case, platform, st, remote_id or "?"))
    except Exception as e:                             # noqa: BLE001
        # 台账写不进去不该让已经发出去的文章变成「发布失败」
        print("  ⚠ 封面回读结果没写进台账（不影响发表）：%s" % str(e)[:80])

# 社区候选优先级：--community 未给时按序取 UI 里第一个命中的**全等**选项
COMMUNITY_PREF = ["云原生", "人工智能"]


def ledger_get(case):
    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            return (json.load(f) or {}).get(case) or {}
    return {}


def _db_sync(case, rec):
    """两朵云记录同步进 SQLite platform_posts（tc_* → tencentcloud，al_* → aliyun）。

    JSON 快照仍是唯一完整格式（tc_draft/tc_article/tc_state_at 等自由字段），
    db 存归一后的五元组，供 publish_one 的 remote 闸 / publish_slot 查询。
    """
    try:
        import db                                       # noqa: PLC0415
    except Exception:                                  # noqa: BLE001
        return
    now = rec.get("updated") or time.strftime("%Y-%m-%d %H:%M:%S")
    conn = db.get_conn()
    try:
        for prefix, plat in (("tc", "tencentcloud"), ("al", "aliyun")):
            state = rec.get(prefix + "_state") or ""
            article = rec.get(prefix + "_article") or ""
            draft = rec.get(prefix + "_draft") or ""
            if not (state or article or draft):
                continue
            # 🚨 2026-11-25：状态**不许猜**。旧写法
            #   `new_state = state or ("published" if article else "draft")`
            #   在没有显式 state 时把「有 articleId」当成已发布，于是：
            #   ① 先乐观写成 published（`published_at` 为空，本身就是脏状态）；
            #   ② 紧接着 `yun_state.record_publish()` 按匿名页判出 auditing/rejected
            #      时撞上「已 published 不许降级」的硬闸，整行落库失败，
            #      台账停在 published、公开页却 404（11-25 easymix 实测）。
            #   正解：没显式 state 就以**行内既有 state** 为准，缺行才按 draft；
            #   真实状态一律交给 `record_publish` 的匿名页裁定。
            if state:
                new_state = state
            else:
                new_state = "draft"
                try:
                    _r = conn.execute(
                        "select state from platform_posts "
                        "where case_id=? and platform=?", (case, plat)).fetchone()
                    if _r and _r[0]:
                        new_state = _r[0]
                except sqlite3.Error:
                    pass
            # 🚨 2026-11-09 #115：`published_at` 只认**显式证据时间**
            #   `*_published_at`（由 yun_state 按匿名公开页写入）。
            #   旧写法 `... or rec[prefix_state_at] or now` 有三个坑：
            #   ① `now` = 本地时钟，不是平台证据（PRD #109 19:47 脏写事故）；
            #   ② `_state_at` 是分钟精度，写进秒级字段污染档期统计；
            #   ③ 建草稿也会顺手写一个 published_at ⇒ 假满档。
            pat = rec.get(prefix + "_published_at") or ""
            if not pat and new_state == "published":
                # 没有证据时间：沿用行里已有的（别用 now 顶），没有就留空
                try:
                    r = conn.execute(
                        "select coalesce(published_at,'') from platform_posts "
                        "where case_id=? and platform=?", (case, plat)).fetchone()
                    pat = (r[0] if r else "") or ""
                except sqlite3.Error:
                    pat = ""
            db.upsert_post(conn, case, plat, {
                "state": new_state,
                "remote_id": article,
                "url": "",
                "title": rec.get("title") or "",
                "draft_id": draft,
                "attempt": 0,
                "published_at": pat if new_state == "published" else None,
                "updated_at": rec.get(prefix + "_state_at") or now,
                "note": "",
            })
        conn.commit()
    except Exception:                                  # noqa: BLE001
        pass
    finally:
        db.close_conn()


def ledger_set(case, **kv):
    d = {}
    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            d = json.load(f) or {}
    rec = d.get(case) or {}
    rec.update(kv)
    rec["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d[case] = rec
    from atomicio import write_json                    # noqa: PLC0415
    # 行尾规范（红线 #11）：indent=2 + LF + 末尾换行。缺末尾换行会被
    # ledger_mirror_check 的格式守卫拒绝（12-25 实测），--apply 修不了镜像。
    write_json(LEDGER, d, newline="\n", trailing_newline=True)
    if not case.startswith("__community__"):           # 社区偏好记录不进 db
        _db_sync(case, rec)
    return rec

JS_CLICK_REAL = """
(function(){
  var b = %(finder)s;
  if (!b) return null;
  b.scrollIntoView({block: 'center'});
  var r = b.getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2};
})()
"""


def _pos_of(cdp, finder_js):
    """eval(JS_CLICK_REAL % {"finder": finder_js}) —— 返回坐标 dict 或非 dict。"""
    return cdp.eval(JS_CLICK_REAL % {"finder": finder_js})


def _close_disclaimer(cdp):
    """阿里云会话首次交互弹免责声明模态框，关掉。"""
    cdp.eval("""
(function(){
  var b = document.querySelector('.next-dialog-close');
  if (b && b.offsetParent !== null) b.click();
})()""")


def _click_real(cdp, pos):
    for tp, extra in (("mousePressed", {"buttons": 1}),
                      ("mouseReleased", {"buttons": 0})):
        p = {"type": tp, "x": pos["x"], "y": pos["y"], "button": "left",
             "clickCount": 1}
        p.update(extra)
        cdp.send("Input.dispatchMouseEvent", p)
        time.sleep(0.08)


def _headless_pid():
    """在线 9228 若是无头实例，返回它的主进程 PID；否则 None。

    🚨 为什么必须查：`_connect()` 原来「端口在线就直连」，把 `headed` 参数
    整个跳过了 —— 11-13 实测，9228 上残留一个 `--headless` 实例，两次阿里云
    发布分别空等 300s / 460s 等人工拖滑块，而窗口压根不存在（滑块在无头
    浏览器里画，人看不到也拖不到）。判据只能看进程命令行，CDP 侧拿不到
    headless 标志。
    """
    if os.name != "nt":
        return None
    ps = ("(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
          "Where-Object { $_.CommandLine -like '*chrome-yun-profile*' "
          "-and $_.CommandLine -like '*--headless*' "
          "-and $_.CommandLine -like '*remote-debugging-port=*' }).ProcessId")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=25).stdout
    except Exception:                                       # noqa: BLE001
        return None
    for tok in (out or "").split():
        if tok.isdigit():
            return int(tok)
    return None


def _port_up(port=PORT):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        op.open("http://127.0.0.1:%d/json/version" % port, timeout=3).read()
        return True
    except Exception:                                       # noqa: BLE001
        return False


def _connect(headed=False):
    """9228 已起就直连；否则起带登录态 profile。返回 (proc|None, cdp)。

    默认无头（--headless=new，2026-10-28 实测：登录态/draftDetail/社区
    下拉/fileChooser 传图全通，需 --window-size=1440,900 防小视口点偏）。
    headed=True 或环境 CHROME_HEADED=1 走有头（扫码登录、风控兜底）。

    🚨 要求 headed 时**不许**复用无头实例：会静默空等人工滑块（11-13 事故）。
    在线无头实例先关掉，再按 headed 重新拉起。
    """
    headed = headed or str(os.environ.get("CHROME_HEADED", "")).lower() \
        in ("1", "true", "yes")
    if _port_up():
        if not headed:
            return None, _CDP(PORT)
        pid = _headless_pid()
        if not pid:
            # 在线实例不是无头（可能是上一次 headed 残留）⇒ 可以直接用
            return None, _CDP(PORT)
        print("  ⚠ 9228 上是无头实例（pid=%s）⇒ 滑块窗口人看不到，先关掉再起有头"
              % pid)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True)
        for _ in range(30):
            if not _port_up():
                break
            time.sleep(0.5)
        else:
            raise SystemExit("✗ 无头实例关不掉（端口 9228 仍在线），"
                             "请手动关掉再跑")
    L.clear_proxy()
    L.remove_lock(PROFILE)
    chrome, _ = L.pick_chrome()
    if not chrome:
        raise SystemExit("找不到 Chrome")
    extra = () if headed else ("--window-size=1440,900",)
    proc = subprocess.Popen(
        L.build_args(chrome, PROFILE, port=PORT, headless=not headed,
                     extra=extra),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL)
    if not L.wait_cdp(proc, timeout=45, port=PORT):
        raise SystemExit("Chrome CDP 没起来")
    return proc, _CDP(PORT)


def finalize_tencent(cdp, draft_id):
    """封面（正文图选）+ 摘要（一键提取）。返回摘要文本。"""
    cdp.open("https://cloud.tencent.com/developer/article/write-new"
             "?draftId=%s" % draft_id)
    # 等「去发布」按钮渲染出来（= 编辑器就绪）；最多等 7s（原固定 sleep(7)）
    W.wait_js(cdp, "!!(" + _JS_GO_PUBLISH + ")", 7.0, gap=0.25)
    # 1) 开发布抽屉（去发布按钮：真实鼠标）
    pos = _pos_of(cdp, _JS_GO_PUBLISH)
    if not isinstance(pos, dict):
        raise SystemExit("腾讯云：没找到「去发布」按钮")
    _click_real(cdp, pos)
    # 等抽屉出现（原固定 sleep(5)；抽屉出来就往下走）
    W.wait_js(cdp, "!!document.querySelector('.editor-publish-drawer')",
              5.0, gap=0.2)
    # 2) 封面：点第一张正文图缩略图（synthetic click 实测一次成功）
    cover = cdp.eval("""
(function(){
  var it = document.querySelector('.img-box-bd-item');
  if (!it) return 'no-body-img';
  it.click();
  return 'ok';
})()""")
    # 等封面槽位由 empty → set（原固定 sleep(2)；轮询该状态，最多 2s）
    W.wait_js(cdp, """
(function(){
  var c = document.querySelector('.editor-publish-drawer__img-cover');
  return !!(c && c.className.indexOf('is-empt') < 0);
})()""", 2.0, gap=0.15)
    state = cdp.eval("""
(function(){
  var c = document.querySelector('.editor-publish-drawer__img-cover');
  return c ? (c.className.indexOf('is-empt') >= 0 ? 'empty' : 'set') : 'no-slot';
})()""")
    print("  腾讯云封面: %s（%s）" % (state, cover))
    # 3) 摘要：一键提取（真实鼠标）
    pos = _pos_of(cdp, """
      [].filter.call(document.querySelectorAll('button,a,span,div'),
        function(e){ return e.offsetParent !== null
          && (e.textContent||'').trim() === '一键提取'; })[0]""")
    abstract = ""
    if isinstance(pos, dict):
        _click_real(cdp, pos)
        # 原固定 6×sleep(3) 轮询：一提取出来就返回（上限仍 18s）
        abstract, _ = W.wait_value(
            lambda: str(cdp.eval(
                "(document.querySelector('.editor-publish-drawer__textarea-main')"
                "||{}).value || ''") or ""), 18.0, gap=0.4)
    print("  腾讯云摘要: %s" % (abstract[:40] + "…" if abstract else "(提取失败，人工补)"))
    return abstract


def select_community(cdp, draft_id, community=None):
    """阿里云编辑器 UI 真实鼠标选中「发布子社区」。

    community=None 时按 COMMUNITY_PREF 取第一个 UI 里全等命中的选项。
    返回选中的社区名；失败返回 ""（不硬失败，人工兜底）。
    """
    cdp.open("https://developer.aliyun.com/article/new?edit=%s" % draft_id)
    # 等编辑页渲染出社区下拉（原固定 sleep(7)）
    W.wait_js(cdp, """
(function(){
  var lab = [].filter.call(document.querySelectorAll('label'),
    function(l){ return /发布子社区/.test(l.textContent||''); })[0];
  if (!lab) return false;
  var item = lab.closest('.next-form-item');
  return !!(item && item.querySelector('.next-select, [class*=select]'));
})()""", 7.0, gap=0.25)
    _close_disclaimer(cdp)
    # 1) 点开下拉（真实鼠标）
    pos = _pos_of(cdp, """
      (function(){
        var lab = [].filter.call(document.querySelectorAll('label'),
          function(l){ return /发布子社区/.test(l.textContent||''); })[0];
        if (!lab) return null;
        var item = lab.closest('.next-form-item');
        if (!item) return null;
        return item.querySelector('.next-select, [class*=select]');
      })()""")
    if not isinstance(pos, dict):
        print("  阿里云社区: 没找到下拉（人工兜底）")
        return ""
    _click_real(cdp, pos)
    # 等下拉菜单渲染出可见选项（原固定 sleep(2)）
    W.wait_js(cdp, """
(function(){
  return [].filter.call(document.querySelectorAll('.next-menu-item'),
    function(e){ return e.offsetParent !== null; }).length > 0;
})()""", 2.0, gap=0.15)
    # 2) 选目标项（全等匹配）
    want = json.dumps(community or "")
    opt = cdp.eval("""
(function(){
  var want = %s;
  var items = [].filter.call(
    document.querySelectorAll('.next-menu-item'),
    function(e){ return e.offsetParent !== null; });
  var pick = null;
  if (want) {
    pick = items.filter(function(e){
      return (e.textContent||'').trim() === want; })[0];
  }
  if (!pick) {
    var pref = %s;
    for (var i = 0; i < pref.length && !pick; i++) {
      pick = items.filter(function(e){
        return (e.textContent||'').trim() === pref[i]; })[0];
    }
  }
  if (!pick) return {err: items.map(function(e){
    return e.textContent.trim(); }).slice(0, 25).join('|')};
  var r = pick.getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2,
          name: pick.textContent.trim()};
})()""" % (want, json.dumps(COMMUNITY_PREF)))
    if not isinstance(opt, dict) or "x" not in opt:
        print("  阿里云社区: 选项没命中（%s）" % str(opt)[:120])
        cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape",
                 "code": "Escape", "windowsVirtualKeyCode": 27})
        cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Escape",
                 "code": "Escape", "windowsVirtualKeyCode": 27})
        return ""
    _click_real(cdp, opt)
    # 等选中值写回下拉（原固定 sleep(1.5)；回读判据仍按原样校验 cur == name）
    name_wait = opt.get("name") or community or ""
    W.wait_until(lambda: name_wait in str(cdp.eval("""
(function(){
  var lab = [].filter.call(document.querySelectorAll('label'),
    function(l){ return /发布子社区/.test(l.textContent||''); })[0];
  var item = lab && lab.closest('.next-form-item');
  var sel = item && item.querySelector('.next-select, [class*=select]');
  return sel ? sel.textContent.trim() : '?';
})()""") or ""), 1.5, gap=0.15)
    # 3) 确认显示值
    cur = cdp.eval("""
(function(){
  var lab = [].filter.call(document.querySelectorAll('label'),
    function(l){ return /发布子社区/.test(l.textContent||''); })[0];
  var item = lab && lab.closest('.next-form-item');
  var sel = item && item.querySelector('.next-select, [class*=select]');
  return sel ? sel.textContent.trim() : '?';
})()""")
    name = opt.get("name", community or "?")
    ok = (cur == name)
    print("  阿里云社区: %s（%s）" % (name, "UI 已选中" if ok else "校验失败→%s" % cur))
    return name if ok else ""


def upload_image(cdp, cover):
    """阿里云「文章图片」UI 传图（fileChooser 拦截 + DOM.setFileInputFiles）。

    ⚠ 实测该列表**不随草稿持久化**（重载即空），发表 payload 的
    firstImg 取自它——所以 finalize（页面值守）和 publish（发表前）
    都要调它。返回上传后的 alicdn URL（失败返回 ""）。
    """
    cdp.send("Page.enable")
    cdp.send("DOM.enable")
    cdp.send("Page.setInterceptFileChooserDialog", {"enabled": True})
    backend = None
    try:
        # 🚨 优先直接给页面里的 `input[type=file]` 塞文件（2026-11-16）：
        #   「上传图片」按钮点了不弹 fileChooser 时（页面态变化 / 按钮被别的
        #   浮层挡住），点击这条路整条废掉，但 input 还在 DOM 里 ——
        #   `DOM.setFileInputFiles` 直接置文件同样会触发 change，是最稳的一条。
        try:
            doc = cdp.send("DOM.getDocument", {"depth": -1})
            root = ((doc or {}).get("result") or {}).get("root") or {}
            node = cdp.send("DOM.querySelector", {
                "nodeId": root.get("nodeId"),
                "selector": "input[type=file]"})
            nid = ((node or {}).get("result") or {}).get("nodeId")
            if nid:
                cdp.send("DOM.setFileInputFiles", {
                    "files": [os.path.abspath(cover)],
                    "nodeId": nid})
                backend = "direct-input"
                print("  阿里云传图: 直接写入 input[type=file]（跳过文件选择器）")
            else:
                print("  阿里云传图: 页面里没有 input[type=file]，回退点击路径")
        except Exception as e:                             # noqa: BLE001
            print("  阿里云传图: 直写 input 失败（%s），回退点击路径" % str(e)[:80])
        # 回退：点「上传图片」→ 拦 fileChooser（最多 3 次：先滚动到可见）
        for attempt in range(1, 4) if not backend else range(0):
            cdp.eval("""
(function(){var b=[].filter.call(document.querySelectorAll('button'),
  function(e){ return (e.textContent||'').trim() === '上传图片'; })[0];
  if(b) b.scrollIntoView({block:'center'}); return !!b;})()""")
            time.sleep(1)
            pos = _pos_of(cdp, """
              [].filter.call(document.querySelectorAll('button'),
                function(e){ return (e.textContent||'').trim() === '上传图片'; })[0]""")
            if not isinstance(pos, dict):
                print("  阿里云传图: 没找到「上传图片」按钮")
                return ""
            _click_real(cdp, pos)
            deadline = time.time() + 10
            while time.time() < deadline:
                try:
                    msg = json.loads(cdp.ws.recv_text())
                except Exception:
                    continue
                if msg.get("method") == "Page.fileChooserOpened":
                    backend = msg["params"].get("backendNodeId")
                    break
            if backend:
                break
            print("  阿里云传图: 第 %d 次没触发 fileChooser，2 秒后重试" % attempt)
            time.sleep(2)
        if not backend:
            print("  阿里云传图: fileChooser 未触发（3 次）")
            return ""
        if backend != "direct-input":
            cdp.send("DOM.setFileInputFiles",
                     {"files": [os.path.abspath(cover)], "backendNodeId": backend})
    finally:
        cdp.send("Page.setInterceptFileChooserDialog", {"enabled": False})
    # 等上传出列表项
    # 🚨 2026-11-16：原版只等 25 秒、只读 `.next-upload-list-item img` 的
    #   `src`，一旦列表项先出现而 `src` 还是空/blob 就返回 ""，于是
    #   「图其实已传到 ucc、只是没拿到地址」被记成「上传失败」
    #   （supertux 1783930 实测：日志是「列表项出现但没抓到 URL」，
    #   台账却写成了 upload_image 返回空 ⇒ cover_readback=empty）。
    #   现在改成轮询到 75 秒 + 多策略取址 + 每轮打印诊断，
    #   并且**只认 http(s) 地址**，blob:/data: 一律当「还没好」继续等。
    url = ""
    deadline = time.time() + 75
    seen = []
    while time.time() < deadline:
        # 轮询间隔 2s → 0.4s：总超时仍是 75s，回图后最多早 1.6s 发现
        time.sleep(0.4)
        try:
            probe = cdp.eval(r"""
(function(){
  var items = [].slice.call(document.querySelectorAll('.next-upload-list-item'));
  var rows = items.map(function(it){
    var img = it.querySelector('img');
    var bg = getComputedStyle(it).backgroundImage || '';
    var m = bg.match(/url\("?([^")]+)"?\)/);
    return {
      src: img ? (img.src || '') : '',
      dataSrc: img ? (img.getAttribute('data-src') || img.getAttribute('data-original') || '') : '',
      bg: m ? m[1] : '',
      html: (it.outerHTML || '').slice(0, 260)
    };
  });
  return JSON.stringify({n: items.length, rows: rows});
})()""")
        except Exception:
            continue
        try:
            info = json.loads(str(probe))
        except (ValueError, TypeError):
            continue
        rows = info.get("rows") or []
        if not rows:
            continue
        if not seen and rows:
            seen = rows
            print("  阿里云传图列表项（诊断）: %d 条 ｜ %s"
                  % (len(rows), str(rows[0].get("html") or "")[:200]))
        for r in rows:
            for k in ("src", "dataSrc", "bg"):
                v = str(r.get(k) or "")
                if v.startswith("http") and "/avatar/" not in v:
                    url = v
                    break
            if url:
                break
        if url:
            break
    print("  阿里云传图: %s" % (url or "(列表项出现但没抓到 URL)"))
    return url


def _judge_aliyun_cover(v):
    """把 draftDetail 复核里的 `coverUrl` 变成封面状态。

    `v` 是页内 `JSON.stringify({abstractLen, coverUrl, gmtModified})` 的字符串。
    🚨 解析失败写 `unknown`，**不写 empty** —— 「读不懂」和「读懂了是空的」
      是两件事，混起来就会把网络抖动记成「这个平台没封面」。
    """
    try:
        j = json.loads(str(v))
    except (ValueError, TypeError):
        _set_cover("unknown", "draftDetail 复核无法解析：%s" % str(v)[:120])
        return
    url = str((j or {}).get("coverUrl") or "")
    if url.startswith("http"):
        _set_cover("ok", "draftDetail.coverUrl=%s" % url)
    elif url:
        _set_cover("empty", "coverUrl 不是 http 地址（%s）⇒ 视为未落库" % url[:80])
    else:
        _set_cover("empty", "draftDetail.coverUrl 为空 ⇒ 草稿没有封面")


def finalize_aliyun(cdp, draft_id, abstract, cover_url, community=None):
    """API 直写：putDraft 带 abstractContent + coverUrl。

    cover_url 为空时保留服务器现值（不拿空串覆盖已存封面）。
    """
    draft_id = int(draft_id)
    cdp.open("https://developer.aliyun.com/article/new")
    # 等页面加载完成（原固定 sleep(6)）
    W.wait_js(cdp, "document.readyState === 'complete' && "
                   "location.href.indexOf('developer.aliyun.com') >= 0",
              6.0, gap=0.2, dwell=0.1)
    js = ("""
fetch("/developer/api/articleDraft/draftDetail?aid=%d", {credentials: "include"})
  .then(function(r){ return r.json(); })
  .then(function(j){
    var d = j.data;
    var cs = (document.cookie.match(/c_csrf=([^;]+)/) || ["",""])[1];
    var payload = {title: d.title,
      abstractContent: %s,
      content: d.content, contentRender: "", format: d.format,
      aid: d.aid, coverUrl: (%s) || d.coverUrl || "",
      productTags: [], freeTierVOS: []};
    return fetch("/developer/api/articleDraft/putDraft?p_csrf="
      + encodeURIComponent(cs),
      {method: "POST", credentials: "include",
       headers: {"Content-Type": "application/json"},
       body: JSON.stringify(payload)})
      .then(function(r){ return r.text(); });
  })""" % (draft_id, json.dumps(abstract), json.dumps(cover_url)))
    r = cdp.eval(js)
    print("  阿里云 putDraft → %s" % str(r)[:120])
    # 复核
    v = cdp.eval("""
fetch("/developer/api/articleDraft/draftDetail?aid=%d", {credentials: "include"})
  .then(function(r){ return r.json(); })
  .then(function(j){ var d = j.data;
    return JSON.stringify({abstractLen: (d.abstractContent||"").length,
      coverUrl: d.coverUrl, gmtModified: d.gmtModified}); })""" % draft_id)
    time.sleep(2)
    print("  阿里云复核: %s" % v)
    # 🚨 2026-11-05：这段复核打印一直没人读（典型的假绿形状）——
    #   `coverUrl` 就在这里，却从没有判据。现在把它变成台账里的状态。
    _judge_aliyun_cover(v)
    # 社区：UI 选中（页面态）+ 台账留档（发表步骤复用）
    name = select_community(cdp, draft_id, community)
    if name:
        ledger_set("__community__%s" % draft_id, community=name)
    # 文章图片：UI 传图（页面态，不随草稿持久化——重载/发表前要重传）
    if cover_url and cover_url.startswith("http"):
        # cover_url 是外链；本地图从 case 反查 out/ 目录
        local = _find_local_cover(cdp, draft_id)
        if local:
            u = upload_image(cdp, local)
            if u:
                ledger_set("__community__%s" % draft_id, uploaded_img=u)
    return r


def _find_local_cover(cdp, draft_id):
    """从台账反查 case 名，回本地封面文件（toutiao 优先，和 find_cover 同口径）。"""
    for case, rec in _ledger_all().items():
        if rec.get("al_draft") == str(draft_id):
            for p in (os.path.join(ROOT, "out", "toutiao", case, "cover.png"),
                      os.path.join(ROOT, "out", "agnes", "%s.png" % case)):
                if os.path.exists(p):
                    return p
    return ""


def _ledger_all():
    if os.path.exists(LEDGER):
        with open(LEDGER, encoding="utf-8") as f:
            return json.load(f) or {}
    return {}


def _cover_src(cdp):
    """发表抽屉里封面图当前的 `img.src`。

    ⚠ 判断封面状态**只能看 src**，不能看 class：`.editor-publish-drawer__img-cover`
      设好封面后**仍然是 `is-empty`**（11-03 实测），照 class 判断会把成功的当失败。
    """
    return str(cdp.eval(
        "(function(){var w=document.querySelector('.editor-publish-drawer__img-cover');"
        "var i=w&&w.querySelector('.img-cover-img img');"
        "return (i&&i.src)||'';})()") or "")


def cover_landed(cdp):
    """封面是否**真的落库**。返回 (bool, src)。

    `blob:` / `data:` 只是本地预览（文件选中了但还没传上去）；
    `https://developer.qcloudimg.com/...` 才是传进 COS 后的正式地址 ——
    这个地址印在文章上，是「封面真的存在」的唯一硬证据。
    """
    src = _cover_src(cdp)
    return (src.startswith("http") and not src.startswith("http://blob")), src


def inject_cover(cdp, cover_file, timeout=20):
    """把本地图片挂到封面区，返回 (state, info)。

    state 三态（**别再拿 `files.length` 或 `is-empty` 判断，两者都是假的**）：
      `landed` —— src 已是 `https://developer.qcloudimg.com/...`，真落库
      `staged` —— src 变成 `blob:` / 弹出裁剪框：文件已被接受，
                  **上传发生在「确认发布」那一刻**，提交前不可能看到正式地址
      `failed` —— 覆盖区毫无变化 / 找不到 input / 抛错

    🚨 为什么不能用 `DOM.setFileInputFiles`：对该隐藏 input 无论传 nodeId 还是
       objectId，调用都返回成功、**但不报错地什么都没做**（files.length 恒 0，
       封面区毫无变化）。这是 11-03「发布成功但封面静默丢失」的真凶。
       可用路径是页内构造 File 赋给 `input.files`（React 只认这个）。
    🚨 注入后 `input.files.length` 会读回 **0**（React 处理完清空了 input），
       但文件确实进去了 —— 判据只能是封面区 `img.src` 有没有变化。
    """
    if not (cover_file and os.path.isfile(cover_file)):
        return "failed", "封面文件不存在：%s" % cover_file
    before = _cover_src(cdp)
    with open(cover_file, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    name = os.path.basename(cover_file)
    mime = ("image/png" if name.lower().endswith(".png")
            else "image/jpeg" if name.lower().endswith((".jpg", ".jpeg"))
            else "image/png")
    r = cdp.eval("""
      (function(){
        try{
          var b64="%s", bin=atob(b64), n=bin.length, arr=new Uint8Array(n);
          for(var i=0;i<n;i++) arr[i]=bin.charCodeAt(i);
          var f=new File([arr], %s, {type:%s});
          var dt=new DataTransfer(); dt.items.add(f);
          var inp=document.querySelector('input.img-cover-input');
          if(!inp) return 'NO_INPUT';
          inp.files=dt.files;
          inp.dispatchEvent(new Event('input',{bubbles:true}));
          inp.dispatchEvent(new Event('change',{bubbles:true}));
          return 'DISPATCHED';
        }catch(e){ return 'ERR:'+e.message }
      })()""" % (b64, json.dumps(name), json.dumps(mime)))
    tip = str(r or "")
    if tip == "NO_INPUT":
        return "failed", "抽屉里找不到 input.img-cover-input"
    if tip.startswith("ERR"):
        return "failed", "注入抛错：%s" % tip[4:70]

    # 等封面区 img.src 变化（原每 1.5s 才读一次；总上限 timeout 不变）
    W.wait_until(lambda: (_cover_src(cdp) or "") not in ("", before),
                 timeout, gap=0.25)
    src = _cover_src(cdp)
    if not src or src == before:
        return "failed", "注入后封面区无变化（文件可能未被接受），src=%s" % (src or "(空)")
    if src.startswith("http"):
        return "landed", src
    if src.startswith("blob:") or cdp.eval(
            "!!document.querySelector('.cropper-container')"):
        return "staged", src
    return "failed", "封面区状态异常：%s" % src[:70]


def _hook_publish(cdp):
    """提交前挂抓包钩子：记下 article/publish 类接口的响应，用来取 articleId。

    ⚠ 为什么要抓：从草稿发布成功后 URL 只回到 `write-new`（**不带 id**），
      而「封面是否落库」必须到文章页 `og:image` 才能验 —— 没有 id 就无从复核。
    """
    cdp.eval("""(function(){
      if(window.__pub) return 'already';
      window.__pub=[];
      function grab(u, p){
        try{ p.then(function(r){ try{ r.clone().text().then(function(t){
          if(/article|publish|draft/i.test(u) && t && t.length < 200000)
            window.__pub.push({u:u, t:String(t).slice(0,4000)});
        }).catch(function(){}); }catch(e){} }); }catch(e){}
      }
      var of = window.fetch;
      window.fetch = function(){
        var u = String((arguments[0] && arguments[0].url) || arguments[0]);
        var p = of.apply(this, arguments); grab(u, p); return p;
      };
      var oo = XMLHttpRequest.prototype.open, os = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.open = function(m,u){ this.__u = String(u);
        return oo.apply(this, arguments); };
      XMLHttpRequest.prototype.send = function(){
        var x = this;
        this.addEventListener('load', function(){
          try{ if(/article|publish|draft/i.test(x.__u) && x.responseText
                 && x.responseText.length < 200000)
            window.__pub.push({u:x.__u, t:String(x.responseText).slice(0,4000)}); }catch(e){}
        });
        return os.apply(this, arguments);
      };
      return 'hooked';
    })()""")


def _published_article_id(cdp):
    """从 `_hook_publish` 抓到的响应里取 7 位 articleId；取不到返回空串。"""
    try:
        items = json.loads(str(cdp.eval("JSON.stringify(window.__pub||[])") or "[]"))
    except Exception:                                      # noqa: BLE001
        return ""
    for it in reversed(items):
        for m in re.finditer(r'"(articleId|article_id)"\s*:\s*"?(\d{6,9})',
                             str(it.get("t") or "")):
            return m.group(2)
    # 兜底：发布响应里可能只回一个裸 id（7 位 = articleId，6 位是 draftId，别混）
    for it in reversed(items):
        u = str(it.get("u") or "")
        if not re.search(r"publish|article/save|article/write", u):
            continue
        for m in re.finditer(r'"(?:id|aid)"\s*:\s*"?(\d{7})"?', str(it.get("t") or "")):
            return m.group(1)
    return ""


def _open_publish_drawer(cdp):
    """在已打开的编辑器页点「去发布」把抽屉叫出来。"""
    # 🚨 2026-12-26：幂等闸导航到创作中心再回草稿页后，新 tab 处于后台，
    #   Input.dispatchMouseEvent 打不到它 ⇒ 抽屉打不开、静默报「没找到去发布」；
    #   且 CodeMirror 首屏 hydration 时「去发布」按钮会先出现再短暂消失
    #   （实测 title 已回填后 1~10s 内按钮仍可能在重渲染），需轮询并重试。
    try:
        cdp.send("Page.bringToFront")
    except Exception:                                  # noqa: BLE001
        pass
    for _attempt in range(3):
        pos, _ = W.wait_value(lambda: _pos_of(cdp, _JS_GO_PUBLISH),
                              10.0, gap=0.3)
        if not isinstance(pos, dict):
            continue
        _click_real(cdp, pos)
        # 原固定 sleep(5)：抽屉出现即返回，最多仍等 5s
        ok, _ = W.wait_js(cdp, "!!document.querySelector('.editor-publish-drawer')",
                          5.0, gap=0.2)
        if ok:
            return True
    return False


def _tc_existing_article(cdp, title, pages=4):
    """提交前幂等检查：创作中心是否已存在同标题文章（任何状态）。

    🚨 为什么必须有（2026-11-22 重复发布事故，5 篇连号 2788935/37/39/41/42）：
      腾讯云允许同一 draftId 反复点「确认发布」，每次都生成**新文章**，平台
      无幂等。旧流程里 submit 后封面复核超时返回 False ⇒ 上层/人工以为失败
      重跑 ⇒ 同一草稿第 2、3、4、5 次提交。提交前先查线上同标题文章，命中
      就拒绝再提交（无论审核中/已驳回/已发布），逼迫走补账或清理路径。

    返回 (already, article_id, state, why)：
      already  = 是否命中同标题文章
      article_id = 命中的文章 id（取已有 id 最大的，最新的）
    """
    try:
        import tc_manage as TM
        cdp.open(TM.LIST_URL)
        # 等列表卡片渲染出来（原固定 sleep(8)；只认文章链接出现 —— 不拿
        # 「草稿箱/已发布」页签当就绪，否则数据没回来就早退，幂等闸会漏判）
        W.wait_js(cdp, "document.readyState === 'complete' && "
                       "!!document.querySelector('a[href*=\"/developer/article/\"]')",
                  8.0, gap=0.25)
        rows = TM.fetch_list(cdp, pages=pages)
    except Exception as e:                             # noqa: BLE001
        # 幂等检查失败不能反过来阻塞发表：宁可记 warn 继续，也不能把正常
        # 首次发表卡死。检查失败时用空结果，交回调用方。
        print("  ⚠ 幂等检查读创作中心失败（继续发表，但留意重复风险）：%s"
              % str(e)[:100])
        return False, "", "", ""
    norm = lambda s: re.sub(r"\s+", "", str(s or ""))
    hits = [r for r in rows if norm(r.get("title")) == norm(title)]
    if not hits:
        return False, "", "", ""
    # 同标题多篇本身就是重复事故 ⇒ 取 id 最大的那篇展示
    hit = max(hits, key=lambda r: int(r.get("id") or 0))
    return True, str(hit.get("id") or ""), str(hit.get("state") or ""), \
        str(hit.get("why") or "")[:120]


def _env_int(name, default):
    """读正整数环境变量（坏值退回 default，不抛异常）。"""
    try:
        raw = str(os.environ.get(name, "")).strip()
        return int(raw) if raw else int(default)
    except (TypeError, ValueError):
        return int(default)


def _tc_cover_wait(cover_wait=None):
    """腾讯云封面复核：0 = 异步（只短读一次卡片，不等 180s 审核）。

    `CASE_LIB_TC_COVER_WAIT` 设成正整数 ⇒ 退回旧的阻塞复核（等满该秒数，
    内部就是 `verify_cover_after_submit(timeout=N)`）。
    """
    if cover_wait is None:
        cover_wait = _env_int("CASE_LIB_TC_COVER_WAIT", 0)
    try:
        return max(0, int(cover_wait))
    except (TypeError, ValueError):
        return 0


def _quick_cover_card(cdp, article_id, timeout=5.0):
    """提交后**短读一次**创作中心卡片（≤timeout）：已发布 + 封面才 (True, url)。

    异步 settle 用：新文提交后卡片通常恒为「审核中」、没有缩略图，旧路径
    会在这里等满 180s。这里只读一次，读不到就返回 (False, 状态描述)，
    留给下一轮 `audit_pending_recheck` 推进 published 时再复核封面
    （`verify_tencent_cover`），或 `--fix-cover` 人工兜底。
    """
    try:
        cdp.open("https://cloud.tencent.com/developer/creator/article")
    except Exception as e:                                 # noqa: BLE001
        return False, "打开创作中心失败：%s" % str(e)[:80]
    box = {"v": ("", "")}

    def _ready():
        box["v"] = _card_of(cdp, article_id)
        return bool(box["v"][0] or box["v"][1])

    try:
        W.wait_until(_ready, timeout, gap=0.3)
    except Exception:                                      # noqa: BLE001
        pass
    cover, state = box["v"]
    if str(cover or "").startswith("http") and state == "已发布":
        return True, cover
    return False, "卡片状态=%s、封面=%s" % (state or "未知",
                                          "有" if cover else "无")


def publish_tencent(cdp, draft_id, abstract="", cover_file="", tags=("架构设计",),
                    require_cover=True, cover_wait=None):
    """腾讯云发表：一次会话内填完 4 个必填项再提交。返回 (ok, 说明)。

    🚨 为什么必须「一次填完」（2026-11-03 实测，白折腾近一小时）：
      抽屉是**临时表单**，任何 Page.navigate / 重开页面都会清空 ——
      回读会看到 `{abs:0, orig:false}`。当初为了「再确认一眼」反复重载，
      填了三轮都被清掉，最后误判成「腾讯云发布不可用」。

    缺任一项，点「确认发布」都是**静默失败**：只弹「文章已于 刚刚 保存到草稿」，
    URL 停在 write-new?draftId=xxx，不报错。四步分别是：
      1. 文章来源（.t-radio__former[0] = 原创）—— 必须回读 checked
      2. 标签（.cdc-tags-input__input[0]）—— 真实键盘输入后**点下拉候选**，
         只输入不点候选等于没选（回读 value 是空）
      3. 摘要（textarea.editor-publish-drawer__textarea-main）—— React 受控，
         用 value setter + input 事件；「一键提取」不稳
      4. 封面（input.img-cover-input）—— 走 `inject_cover()` 注入后必须判**文件是否
         真被接受**（`DOM.setFileInputFiles` 对该框无效且不报错，是「静默丢封面」
         真凶；`files.length`、`is-empty` 两个判据都是假的）
    专栏**不是**必填（这个号没有专栏，列表只有「创建专栏」）。

    成功判据：URL 从 write-new?draftId=xxx 变成 write-new（无 draftId）。
    封面判据（两段，缺一不可）：
      · 提交前：`inject_cover()` 必须是 landed/staged；failed 且 `require_cover=True`
        就直接 return False，不带着空封面提交（否则线上留一篇无图文章，事后补图
        还会让文章重回审核）；
      · 提交后：拿提交响应里的 articleId 回读创作中心卡片缩略图（CSS background-image），
        读不到即判定封面没落库并 return False（附 `--fix-cover` 补救命令）。
    """
    LAST_COVER.update(state="", evidence="")
    draft_url = ("https://cloud.tencent.com/developer/article/write-new"
                 "?draftId=%s" % draft_id)
    cdp.open(draft_url)
    # 等草稿标题回填（= 草稿已载入编辑器）；原固定 sleep(10)，上限不变
    W.wait_js(cdp, _JS_TC_TITLE_LOADED, 10.0, gap=0.25)

    # 🚨 幂等闸（2026-11-22 重复发布 5 篇事故）：读草稿标题 → 查创作中心是否
    # 已有同标题文章。命中就拒绝提交，避免同一 draftId 第 N 次点确认发布。
    title = ""
    try:
        title = str(cdp.eval(
            "(document.querySelector('#title')||"
            "document.querySelector('textarea.cdc-article-editor__title-input')"
            "||{}).value||''") or "")
    except Exception:                                  # noqa: BLE001
        pass
    if title:
        already, aid, state, why = _tc_existing_article(cdp, title)
        # _tc_existing_article 会导航去创作中心 ⇒ 必须回到草稿页再点「去发布」
        cdp.open(draft_url)
        W.wait_js(cdp, _JS_TC_TITLE_LOADED, 10.0, gap=0.25)
        if already:
            return False, ("⛔ 幂等闸：创作中心已有同标题文章 articleId=%s "
                           "（state=%s%s）⇒ 拒绝再次提交（本草稿已发过，"
                           "重跑会产生第 N 篇）。请走补账 `yun_state.py %s "
                           "'<标题>' --platform tencentcloud`，或先删旧稿再发。"
                           % (aid, state or "?", (" / " + why) if why else "",
                              aid))
    if not _open_publish_drawer(cdp):
        return False, "没找到「去发布」或发布抽屉没打开"

    # 1) 文章来源 = 原创
    if cdp.eval("""(function(){var r=document.querySelectorAll('.t-radio__former');
        if(!r.length) return false; r[0].click(); return r[0].checked;})()""") is not True:
        return False, "文章来源（原创）没选中"

    # 2) 标签：真实键盘 + 点候选
    for tag in list(tags)[:5]:
        p = _pos_of(cdp, "document.querySelectorAll('.cdc-tags-input__input')[0]")
        if not isinstance(p, dict):
            return False, "找不到标签输入框"
        opt_js = """
          [].filter.call(document.querySelectorAll('li,div[class*=option],span,div'),
            function(e){ return e.offsetParent !== null
              && (e.textContent||'').trim() === %s
              && e.children.length === 0; })[0]""" % json.dumps(tag)
        opt = None
        # 2026-12-26：后台 tab / 首次焦点未落稳时首轮不弹候选，重试一次
        # （清空输入框后重新触发真实键盘输入，不额外增加单轮等待上限）。
        for attempt in range(2):
            _click_real(cdp, p)
            W.wait_js(cdp, "(function(){var i=document.querySelectorAll("
                           "'.cdc-tags-input__input')[0];"
                           "return !!i && document.activeElement===i;})()",
                      1.0, gap=0.1)
            if attempt:
                cdp.eval("""
(function(){var i=document.querySelectorAll('.cdc-tags-input__input')[0];
  if(!i) return;
  var s=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
  s.call(i,''); i.dispatchEvent(new Event('input',{bubbles:true}));})()""")
            for ch in tag:
                cdp.send("Input.dispatchKeyEvent", {"type": "char", "text": ch})
                time.sleep(0.12)
            opt, _ = W.wait_value(lambda: _pos_of(cdp, opt_js), 6.0, gap=0.2)
            if isinstance(opt, dict):
                break
        if not isinstance(opt, dict):
            return False, "标签「%s」没有下拉候选" % tag
        _click_real(cdp, opt)
        # 原固定 sleep(2)：轮询到标签区挂上该标签即返回（上限仍 2s）
        W.wait_until(lambda: tag in str(cdp.eval(
            "(document.querySelector('.cdc-tags-input')"
            "||{}).innerText||''") or ""), 2.0, gap=0.15)
        # 回读：标签区必须真的挂上这个标签（只输入不点候选时这里是空的，
        # 而点「确认发布」只会静默存草稿 —— 11-03 就卡在这一步）
        zone = str(cdp.eval("(document.querySelector('.cdc-tags-input')"
                            "||{}).innerText||''"))
        if tag not in zone:
            return False, "标签「%s」点了但没选中" % tag

    # 3) 摘要
    if abstract:
        n = cdp.eval("""
        (function(){var t=document.querySelector('.editor-publish-drawer__textarea-main');
          if(!t) return -1;
          var s=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
          s.call(t,%s); t.dispatchEvent(new Event('input',{bubbles:true}));
          return t.value.length;})()""" % json.dumps(abstract))
        if not n or int(n) <= 0:
            return False, "摘要注入失败"

    # 4) 封面 —— 必须确认文件真的被接受（以前只打一行 warn 就提交，才会静默丢图）
    cover_state = ""
    if cover_file:
        if not os.path.isfile(cover_file):
            return False, "封面文件不存在：%s" % cover_file
        cover_state, cmsg = inject_cover(cdp, cover_file)
        if cover_state == "failed":
            # 宁可让调用方重跑，也不要在线上留一篇无封面的文章 ——
            # 事后补图会让已发布文章重回审核（11-03 实测 3 分钟）。
            if require_cover:
                return False, "封面没挂上，已拦下不提交：%s" % cmsg
            _set_cover("empty", "封面没挂上但 require_cover=False 继续提交：%s" % cmsg)
            print("  ⚠ 封面没挂上（%s），require_cover=False 继续提交" % cmsg)
        elif cover_state == "staged":
            print("  ✓ 封面文件已接受（裁剪框），正式地址由提交时上传产生")
        else:
            # `landed` = 抽屉里已经是 https://developer.qcloudimg.com/... 的正式地址，
            # 这是平台侧真有封面的一手证据，可以直接记 ok（不必等发表）。
            _set_cover("ok", "发表抽屉封面 img.src=%s" % cmsg)
            print("  ✓ 封面已在线上：%s" % cmsg[:80])
    else:
        _set_cover("empty", "本次发表没带封面（--cover 为空）")

    # 5) 提交（先挂网络钩子：提交响应里带 articleId，用来回读封面）
    _hook_publish(cdp)
    p2 = _pos_of(cdp, """
      [].filter.call(document.querySelectorAll('button'),
        function(e){ return e.offsetParent !== null
          && (e.textContent||'').trim() === '确认发布'; })[0]""")
    if not isinstance(p2, dict):
        return False, "没找到「确认发布」"
    _click_real(cdp, p2)
    # 原固定 sleep(16)：URL 跳回 write-new（不带 draftId）或发布响应被抓到
    # 即返回；确认发布失败/卡住时仍等满 16s，后续判据原样不动。
    W.wait_js(cdp, _JS_TC_SUBMITTED, 16.0, gap=0.25)
    url = str(cdp.eval("location.href") or "")
    if "draftId=" in url:
        return False, ("点了确认发布但 URL 仍带 draftId：%s —— ⛔ 可能已提交成功"
                       "（本次不复发命令）。重跑前先 `tc_manage.py status` "
                       "按标题确认线上有没有新文章，有则补账、勿重发。" % url[:90])

    # 6) 封面复核：只有线上 og:image 有地址才算真的落库
    # ⚠ articleId 必须**回传给调用方**（2026-11-04 修）：URL 变成 write-new 只证明
    #   「提交成功」，台账要的是 7 位文章 id。此前 CLI 用 `info.split()[0]` 取，
    #   拿到的是文章 URL ⇒ `tc_article` 恒空，列表复核时无 id 可对。
    aid = _published_article_id(cdp) or ""
    idline = ("\n    articleId=%s" % aid) if aid else ""
    if cover_state == "staged":
        if not aid:
            _set_cover("unknown",
                       "封面已随提交上传，但没抓到 articleId，未能线上复核")
            return True, ("%s%s\n    封面：已随提交上传，但没抓到 articleId，未能线上复核"
                          "（用 tc_manage.py status 或文章页 og:image 复查）"
                          % (url[:80], idline))
        # 2027-01-02 异步 settle：默认**不再**等 180s 审核转「已发布」。
        # 新文提交后创作中心卡片恒为「审核中」、没有缩略图 ⇒ 旧路径必等满
        # 180s 再走抽屉兜底（实测一次发布 199s，其中约 180s 就是这段空等）。
        # 现在：短读一次卡片（≤5s）；读到已发布+封面 → ok；否则记 unknown，
        # 立刻返回成功提交，封面复核并入下一轮 audit_pending_recheck 推进
        # published 时（verify_tencent_cover）或 `--fix-cover` 兜底。
        wait_s = _tc_cover_wait(cover_wait)
        if wait_s > 0:
            ok, info = verify_cover_after_submit(cdp, aid, timeout=wait_s)
            if ok:
                _set_cover("ok", "线上文章 %s 卡片缩略图 background-image=%s"
                           % (aid, info))
                return True, "%s%s\n    封面已落库：%s" % (
                    url[:70], idline, str(info)[:80])
            _set_cover("empty", "已发布 articleId=%s，线上卡片缩略图为空：%s"
                       % (aid, info))
            return False, ("已提交(articleId=%s)、但封面没落库（%s）。"
                           "⛔ 文章已生成，禁止重跑本命令（会产生第二篇）；"
                           "跑 `--fix-cover %s --cover <图>` 补封面即可。"
                           % (aid, info, aid))
        okq, infoq = _quick_cover_card(cdp, aid, timeout=5.0)
        if okq:
            _set_cover("ok", "线上文章 %s 卡片缩略图 background-image=%s"
                       % (aid, infoq))
            return True, "%s%s\n    封面已落库：%s" % (
                url[:70], idline, str(infoq)[:80])
        _set_cover("unknown",
                   "已提交 articleId=%s（%s）⇒ 封面待过审后复核（异步 settle，"
                   "不阻塞本次发布）" % (aid, infoq))
        return True, ("%s%s\n    封面：已随提交上传，%s ⇒ 不阻塞；过审后由"
                      "下一轮审核态复核补封面验证（或 `--fix-cover %s --cover <图>`）。"
                      "⛔ 已提交，禁止重跑（会产生第二篇）。"
                      % (url[:70], idline, infoq, aid))
    return True, url + idline


def update_cover(cdp, article_id, cover_file, verify=True):
    """给**已发布**文章补/换封面。返回 (ok, 说明)。

    走编辑页 `write-new/<articleId>`（不是 draftId，两者不可混用：
    articleId 7 位、draftId 6 位），点「去发布」→ 注图 → 落库校验 → 「确认发布」。

    ⚠ 已知副作用：改已发布文章会**重回「审核中」**，通常几分钟内二次过审
      （11-03 实测 3 分钟），期间列表卡片显示「正在审核中」、缩略图不显示。
    ⚠ 线上判据是卡片缩略图的 CSS `background-image`，不是 `og:image`（那是平台
      默认分享图标），也不是卡片里的 `<img>`（缩略图不是 img 标签）。
    """
    if not (cover_file and os.path.isfile(cover_file)):
        return False, "封面文件不存在：%s" % cover_file
    prev = ""
    cdp.open("https://cloud.tencent.com/developer/creator/article")
    # 等目标卡片渲染（原固定 sleep(10)；读到卡片即继续，上限不变）
    box = {"v": ("", "")}

    def _card_ready():
        box["v"] = _card_of(cdp, article_id)
        return bool(box["v"][0] or box["v"][1])

    W.wait_until(_card_ready, 10.0, gap=0.3)
    prev = box["v"][0]
    if prev:
        print("  改前线上封面：%s" % prev[:80])
    cdp.open("https://cloud.tencent.com/developer/article/write-new/%s" % article_id)
    # 等编辑器渲染出「去发布」（原固定 sleep(10)）
    W.wait_js(cdp, "!!(" + _JS_GO_PUBLISH + ")", 10.0, gap=0.3)
    if not _open_publish_drawer(cdp):
        return False, "没找到「去发布」或发布抽屉没打开"
    state, info = inject_cover(cdp, cover_file)
    if state == "failed":
        return False, "封面没挂上，已拦下不提交：%s" % info
    print("  ✓ 封面文件已接受（%s），提交后回读卡片缩略图复核" % state)
    p = _pos_of(cdp, """
      [].filter.call(document.querySelectorAll('button'),
        function(e){ return e.offsetParent !== null
          && (e.textContent||'').trim() === '确认发布'; })[0]""")
    if not isinstance(p, dict):
        return False, "没找到「确认发布」"
    _click_real(cdp, p)
    time.sleep(16)
    if not verify:
        return True, str(info)
    ok, got = verify_cover_online(cdp, article_id, baseline=prev)
    if not ok:
        return False, "已提交，但封面没换成功：%s" % got
    if prev:
        return True, "封面已更换：%s" % got
    return True, "封面已上线：%s" % got


CARD_JS = """(function(){
  var a=[].filter.call(document.querySelectorAll('a[href*="/developer/article/%s"]'),
    function(e){ return e.offsetParent!==null; })[0];
  if(!a) return JSON.stringify({cover:'', state:''});
  var b=a; for(var k=0;k<10 && b.parentElement;k++){ b=b.parentElement;
    if(/编辑|删除/.test(b.textContent||'')) break; }
  var out='';
  b.querySelectorAll('*').forEach(function(e){
    if(out) return;
    var bi=getComputedStyle(e).backgroundImage||'';
    var m=bi.match(/url\\("?([^")]+)"?\\)/);
    if(m && /qcloudimg|yehe/.test(m[1])) out=m[1];
  });
  var st=(b.innerText||'').match(/已发布|审核中|未通过/);
  return JSON.stringify({cover:out, state:st?st[0]:''});
})()"""

CARDSEL_COVER_JS = CARD_JS          # 兼容旧引用


def _card_of(cdp, article_id):
    """读创作中心某篇文章卡片上的 (封面缩略图 url, 状态)。"""
    try:
        d = json.loads(str(cdp.eval(CARD_JS % article_id) or "{}"))
    except Exception:                                      # noqa: BLE001
        return "", ""
    return str(d.get("cover") or ""), str(d.get("state") or "")


def verify_cover_online(cdp, article_id, baseline="", timeout=360):
    """回读**创作中心卡片缩略图**，确认封面真的挂在线上。返回 (ok, url|原因)。

    ⚠ 判据只能用卡片的 CSS `background-image`：
      · 文章页 `og:image` 是平台默认分享图标（`.../shareicons/cloud.png`），与封面无关；
      · 卡片缩略图**不是 `<img>`**，`querySelectorAll('img')` 恒为空。
    🚨 提交后卡片不会立刻换图（CDN/缓存 + 文章重回审核）：**必须轮询**，
       而且给了 `baseline` 时要等 URL **真的变了**才算成功 —— 11-03 就是提交后
       立刻读，读到旧图，把一次成功的换图误判成「没换成」。
    """
    deadline = time.time() + timeout
    last = ("", "")
    while time.time() < deadline:
        cdp.open("https://cloud.tencent.com/developer/creator/article")
        # 等目标卡片渲染（原固定 sleep(10)；读到卡片状态即继续）
        box = {"v": last}

        def _card_ready():
            box["v"] = _card_of(cdp, article_id)
            return bool(box["v"][0] or box["v"][1])

        W.wait_until(_card_ready, min(10.0, max(0.5, deadline - time.time())),
                     gap=0.3)
        last = box["v"]
        cover, state = last
        if cover.startswith("http") and state == "已发布":
            if not baseline or cover.split("?")[0] != baseline.split("?")[0]:
                return True, cover
        # 卡片还没换图：隔 5s 重开整页复查（原固定 sleep(15)；平台侧换图
        # 传播仍需时间，这里只是提高检测粒度，不改 timeout 总上限）
        remain = deadline - time.time()
        if remain <= 0:
            break
        time.sleep(min(5.0, remain))
    cover, state = last
    if not cover.startswith("http"):
        # 卡片一直读不到缩略图时兜底：开编辑页抽屉读 `img.src`（https 才算落库）
        ok2, msg2 = verify_cover_in_drawer(cdp, article_id, timeout=90)
        if ok2:
            return True, msg2
        return False, "卡片读不到缩略图（状态=%s），抽屉里也没有封面：%s" % (
            state or "未知", msg2)
    return False, "封面仍是改前那张（状态=%s），等了 %ds 没换" % (state or "未知", timeout)


def verify_cover_in_drawer(cdp, article_id, timeout=90):
    """备用判据：打开编辑页抽屉，读封面 `img.src`（`https://` 才算落库）。

    卡片读不到缩略图时用它兜底。注意抽屉会保持临时表单状态，读完别复用该页提交。
    """
    deadline = time.time() + timeout
    src = ""
    while time.time() < deadline:
        cdp.open("https://cloud.tencent.com/developer/article/write-new/%s" % article_id)
        # 等编辑器渲染出「去发布」（原固定 sleep(10)）
        W.wait_js(cdp, "!!(" + _JS_GO_PUBLISH + ")", 10.0, gap=0.3)
        if _open_publish_drawer(cdp):
            src = _cover_src(cdp)
            if src.startswith("http"):
                return True, "抽屉封面：%s" % src
        remain = deadline - time.time()
        if remain <= 0:
            break
        # 改前固定 sleep(15)：抽屉里没封面时提前复查，总超时仍 timeout
        time.sleep(min(5.0, remain))
    return False, "抽屉里也没有封面（src=%s）" % (src or "(空)")


def verify_cover_after_submit(cdp, article_id, timeout=180):
    """刚提交的新文章封面复核：先卡片快读，审核中立刻试抽屉，卡片轮询兜底。

    2026-12-19 真发实测（腾讯云 tool-site-teardown → articleId 2815352）：
    新文章提交后处于「审核中」，创作中心卡片 `_card_of` 返回
    ('', '审核中')（10 分钟后复查仍是），而 `verify_cover_online` 只在
    `state == '已发布'` 才认封面 ⇒ 必等满 180s 超时、再落到
    `verify_cover_in_drawer`（刚提交时抽屉里能读到正式 cover src 并成功）。
    本次 `publish_one` 真跑 199s 里约 180s 就是这段必然超时的空等。

    新顺序：① 卡片快读（≤5s）；已发布且带封面即返回；② 未到已发布 ⇒
    立刻走抽屉判据（预算 min(40s, 剩余)，与旧兜底同一 https 判据）；
    ③ 抽屉不过再用剩余预算走 `verify_cover_online`（原逻辑）。
    最坏总预算 ≈ 原 timeout + 兜底 90s（与旧实现同量级，不缩短上限）。
    """
    t0 = time.time()
    state = ""
    try:
        cdp.open("https://cloud.tencent.com/developer/creator/article")
        box = {"v": ("", "")}

        def _card_ready():
            box["v"] = _card_of(cdp, article_id)
            return bool(box["v"][0] or box["v"][1])

        W.wait_until(_card_ready, min(5.0, max(0.5, float(timeout))), gap=0.3)
        cover, state = box["v"]
        if str(cover or "").startswith("http") and state == "已发布":
            return True, cover
    except Exception:                                      # noqa: BLE001
        pass
    remain = float(timeout) - (time.time() - t0)
    if remain > 1:
        ok2, msg2 = verify_cover_in_drawer(
            cdp, article_id, timeout=min(40.0, remain))
        if ok2:
            return True, msg2
    remain = float(timeout) - (time.time() - t0)
    if remain > 1:
        return verify_cover_online(cdp, article_id, timeout=remain)
    return False, "封面复核超时（卡片 state=%s）" % (state or "未知")


def _aliyun_content_state(cdp):
    """读阿里云编辑页当前内容长度：{'title': n, 'body': n}。

    ⚠ 正文真身是 `.mditor textarea.textarea`（`#article-editor` 只是镜像）。
    """
    try:
        raw = cdp.eval("""
        (function(){
          var t = document.querySelector('#title');
          var real = document.querySelector('.mditor textarea.textarea');
          var mir = document.querySelector('#article-editor');
          return JSON.stringify({
            title: t ? (t.value||'').length : 0,
            body: real ? (real.value||'').length : (mir ? (mir.value||'').length : 0)
          });
        })()""")
        return json.loads(raw or "{}") or {"title": 0, "body": 0}
    except Exception:                                          # noqa: BLE001
        return {"title": 0, "body": 0}


def _aliyun_fill_content(cdp, body_md, title=""):
    """把本地稿重新注入阿里云编辑页（草稿没回填时的兜底）。

    正文写真身 textarea 并派发 input，让 mditor 镜像同步；
    标题写 #title 并派发 input。
    """
    ok = True
    if title:
        try:
            cdp.eval("""
            (function(){
              var t = document.querySelector('#title');
              if (!t) return 'no';
              var setter = Object.getOwnPropertyDescriptor(
                window.HTMLInputElement.prototype, 'value').set;
              setter.call(t, %s);
              t.dispatchEvent(new Event('input', {bubbles: true}));
              return 'ok';
            })()""" % json.dumps(title))
        except Exception:                                      # noqa: BLE001
            ok = False
    try:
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
        print("    正文注入: %s" % r)
        if r == "no real textarea":
            ok = False
    except Exception:                                          # noqa: BLE001
        ok = False
    # 原固定 sleep(2)：等真身 textarea 回读长度到位即继续（上限仍 2s）
    W.wait_until(
        lambda: len(str(cdp.eval(
            "(document.querySelector('.mditor textarea.textarea')||{}).value||''"
        ) or "")) == len(body_md), 2.0, gap=0.2)
    return ok


def _wait_captcha(cdp, captcha_wait=300, where=""):
    """等用户人工拖过阿里云滑块。返回 True=已通过（或本来就没有）。

    ⚠ 2026-11-03 定位到的**真根因**：滑块不是出现在「发布」那一步，
    而是**打开 `?edit=<aid>` 时就弹**——而且它**挡在草稿读取之前**：
    页面里 title/body 全空，hook 抓包也证实**根本没有发任何拉草稿的请求**
    ⇒ 阿里云要求先过验证才允许读草稿。
    所以正确顺序是：**开页面 → 过验证 → 草稿回填 → 再操作**。

    旧实现（弹滑块就 SystemExit 让用户重跑）是死循环：重跑会重新点
    「发布文章」，验证码刷新，用户上一次拖的成果作废（当天重跑 4 次全卡）。

    现在：原地轮询等待，拖过即自动继续；脚本不退出、不重复点发布。
    """
    _js_cap = r"""
(function(){
  var e = document.querySelector('.aliyunCaptcha-top');
  if (!e) return 'none';
  var r = e.getBoundingClientRect();
  var st = getComputedStyle(e);
  if (st.display === 'none' || st.visibility === 'hidden') return 'hidden';
  if (r.width < 5 || r.height < 5) return 'hidden';
  return 'visible';
})()"""
    deadline = time.time() + captcha_wait
    warned = False
    last_nag = 0.0
    while True:
        try:
            # ⚠ 2026-11-04 修：`.aliyunCaptcha-top` 是**常驻挂载**的容器，
            #   没有验证时也在 DOM 里（实测 getBoundingClientRect 0×0、
            #   display:flex、visibility:visible）。
            #   旧写法只判「元素存在」⇒ 永远认为滑块在挡路，原地空等到超时
            #   （实测 300s / 240s 两次全卡这里，用户看到的却是一个没有滑块
            #   的空白编辑器）。必须判**可见 + 有尺寸**。
            cap = cdp.eval(_js_cap) == "visible"
        except Exception:                                      # noqa: BLE001
            cap = False
        if not cap:
            if warned:
                print("  ✓ 滑块已通过")
            return True
        try:
            if re.search(r"/article/\d+", cdp.eval("location.href") or ""):
                return True
        except Exception:                                      # noqa: BLE001
            pass
        if not warned:
            # 置前 + 响铃：9228 常驻窗口可能被挡住，只打 stdout 等于没提醒
            _human_front(cdp, 2)
            print("  ⚠ 阿里云弹滑块验证码（.aliyunCaptcha-top）%s" % where,
                  flush=True)
            print("    👉 请切到 9228 浏览器窗口（chrome-yun-profile）人工拖一次滑块"
                  "（窗口已置前并响铃；脚本原地等、不退出、不重复点发布）",
                  flush=True)
            print("    最多等 %d 秒；拖过即自动继续。" % captcha_wait, flush=True)
            warned = True
            last_nag = time.time()
        elif time.time() - last_nag >= 30:
            last_nag = time.time()
            _human_front(cdp, 1)
            print("    …还在等滑块（9228 窗口，还剩约 %ds）"
                  % max(0, int(deadline - time.time())), flush=True)
        if time.time() > deadline:
            raise SystemExit(
                "阿里云发表：等滑块 %d 秒仍未通过（.aliyunCaptcha-top）。"
                "草稿内容已保存，重跑不会建新稿。" % captcha_wait)
        time.sleep(3)


def publish_aliyun(cdp, draft_id, community=None, cover_file="",
                   captcha_wait=300, body_md="", title="", abstract="",
                   force_body=False):
    """发表阿里云草稿。**只准由 --publish --i-said-publish 双门禁调用。**

    UI 路线（全新页面态，三项页面态字段一次配齐）：
    开草稿页 → **过滑块（人工）** → 草稿回填 → 选社区 → 传文章图片（firstImg）
    → 真实鼠标点「发布文章」→ 敏感信息确认框自动「继续发布」
    → 跳转 /article/<id> 即成功。

    captcha_wait：弹滑块时**在原地等用户人工拖**的秒数（默认 5 分钟）。
    body_md：草稿没回填时的兜底正文（本地稿原文）。
    """
    LAST_COVER.update(state="", evidence="")
    # 社区：显式参数 > 台账 > 首选
    name = community or ledger_get("__community__%s" % draft_id).get("community")
    draft_url = "https://developer.aliyun.com/article/new?edit=%s" % draft_id
    if name:
        name = select_community(cdp, draft_id, name)   # 内含 open 草稿页
    elif getattr(cdp, "ws", None) is None:
        # ⚠ 不选社区时也必须先把草稿页开出来：`_connect()` 只建了 browser 级
        #   WS，没 attach 任何 page ⇒ 直接 eval 会 `NoneType.send_text` 崩。
        #   （「不发布到技术圈」走首页 feed 是平台允许的，社区可以留空。）
        cdp.open(draft_url)
        # 等草稿页骨架出现（原固定 sleep(8)；标题/滑块/编辑器/免责声明任一
        # 出现即算就绪 —— 只看 readyState 会抢在 SPA 挂载前）
        W.wait_js(cdp, """(function(){
          if (document.readyState !== 'complete') return false;
          return !!(document.querySelector('#title')
            || document.querySelector('.aliyunCaptcha-top')
            || document.querySelector('.mditor')
            || document.querySelector('.next-dialog-close'));
        })()""", 8.0, gap=0.25)
        _close_disclaimer(cdp)
    # ⚠ 2026-11-03：滑块在**开页面时**就弹，且挡在草稿读取之前 ⇒
    #   必须先过验证，等草稿回填，再做后面的社区/传图/发布。
    # 先置前 + 轻响一声：9228 窗口常驻在后台，用户常常看不到滑块。
    _human_front(cdp, 1)
    _wait_captcha(cdp, captcha_wait, where="（开草稿页时）")
    # 草稿回填检查：过了验证仍空 ⇒ 说明草稿没读回来，用本地稿兜底注入
    # ⚠ 2026-11-04：回填是**异步**的。页面刚打开就查/注入，会在回填响应回来
    #   时被整体覆盖（实测注入 ok len=1905，3 秒后复读变成 0 字，随后还触发
    #   CDP WS 10054）。所以先等读数稳定（连续两次一致），再判断要不要注入。
    filled = _aliyun_content_state(cdp)
    # 原 8×sleep(1.5)=12s 的「读数稳定」检查：改为 0.3s 粒度轮询，至少观察
    # 1.1s（原首读 1.5s 的提前量）后两次读数一致即算稳定，总上限仍 12s。
    t_fill = time.time()
    while time.time() - t_fill < 12.0:
        time.sleep(0.3)
        nxt = _aliyun_content_state(cdp)
        if time.time() - t_fill >= 1.1 and nxt == filled:
            break
        filled = nxt
    print("  草稿回填：标题 %d 字 / 正文 %d 字"
          % (filled["title"], filled["body"]))
    # 🚨 2026-11-25：`force_body` = 「改稿重发」专用（原稿被平台驳回后需要换正文）。
    #   默认路径只在**草稿没回填**时注入，这样草稿箱里已有正文的文章会被原样重发
    #   —— 对被驳回的文章等于把旧稿再投一次。加这个开关时不改变默认行为。
    #   顺序仍是「先等回填稳定、再注入、再等稳定」，避免 11-04 那次
    #   「注入后被异步回填整体覆盖」的老坑。
    if force_body and body_md:
        print("  ⟳ 强制改用本地稿正文（改稿重发，原稿 %d 字 → 新稿 %d 字）"
              % (filled["body"], len(body_md)))
        for attempt in range(1, 4):
            _aliyun_fill_content(cdp, body_md, title=title)
            # 保持固定 3s：11-04 实测注入后 ~3s 异步回填可能整体覆盖，
            # 这段是「等它可能翻脸」的观察窗，不能提前退出
            time.sleep(3)
            first = _aliyun_content_state(cdp)
            time.sleep(1.5)
            filled = _aliyun_content_state(cdp)
            print("  注入后（第 %d 次）：标题 %d 字 / 正文 %d 字%s"
                  % (attempt, filled["title"], filled["body"],
                     "（读数稳定）" if first == filled else "（仍在变化，重试）"))
            if first == filled and filled["title"] > 0 and filled["body"] > 0:
                break
    elif filled["title"] == 0 and body_md:
        print("  ⚠ 草稿没回填 ⇒ 用本地稿重新注入")
        for attempt in range(1, 4):
            _aliyun_fill_content(cdp, body_md, title=title)
            # 同上：保留 3s 观察窗，防异步回填在注入后覆盖
            time.sleep(3)
            filled = _aliyun_content_state(cdp)
            print("  注入后（第 %d 次）：标题 %d 字 / 正文 %d 字"
                  % (attempt, filled["title"], filled["body"]))
            if filled["title"] > 0 and filled["body"] > 0:
                break
    # 🚨 空稿不许点发布：否则会发出去一篇无标题无正文的文章（2026-11-04 卡过）
    if filled["title"] == 0 or filled["body"] == 0:
        raise SystemExit(
            "阿里云发表：注入后标题 %d 字 / 正文 %d 字，空稿不能点「发布文章」。"
            "草稿 aid=%s 仍在，修好再跑（不会建新稿）。"
            % (filled["title"], filled["body"], draft_id))
    # 摘要（必填）：真身是 `textarea#abstractContent`（占位「请填写摘要」，0/300）。
    # ⚠ 2026-11-04：`.ai-summary-box` 只是「摘要 / AI生成摘要」标签盒子，**不是**
    #   输入框；照它找 input 会一无所获，于是摘要永远空着 ⇒ 点「发布文章」被
    #   客户端校验静默拦下（无弹窗、无请求、不跳转，只闪一个「消息」提示）。
    if abstract:
        # 🚨 2026-11-06 修：旧写法只在 `cur == 0` 时注入 ⇒ 草稿建稿时已写了
        #   一句兜底摘要（first_paragraph 抓到的栏目口号），显式传入的
        #   --abstract 就被**静默丢弃**，脚本只打印「摘要长度: N」，
        #   调用方看到一个长度就以为写进去了（2048 那篇实际发出去的是
        #   「「游戏厅」栏目，每期只讲一款游戏…」这句模板口号）。
        #   改成：按**内容**比对，不一致就覆盖；回读不一致直接停手。
        cur_text = cdp.eval(
            "(function(){var t=document.querySelector('#abstractContent');"
            "return t?t.value:'NO_FIELD';})()")
        if cur_text == "NO_FIELD":
            raise SystemExit("阿里云发表：找不到 #abstractContent 摘要字段")
        if cur_text != abstract:
            r = cdp.eval("""
            (function(){
              var t = document.querySelector('#abstractContent');
              if (!t) return 'no abstractContent';
              var setter = Object.getOwnPropertyDescriptor(
                window.HTMLTextAreaElement.prototype, 'value').set;
              setter.call(t, %s);
              t.dispatchEvent(new Event('input', {bubbles: true}));
              t.dispatchEvent(new Event('change', {bubbles: true}));
              return 'ok len=' + t.value.length;
            })()""" % json.dumps(abstract))
            print("  摘要覆盖: 原 %d 字 → %s" % (len(cur_text), r))
            # 原固定 sleep(1)：回读一致即继续（上限仍 1s）
            W.wait_until(lambda: str(cdp.eval(
                "(function(){var t=document.querySelector('#abstractContent');"
                "return t?t.value:'';})()") or "") == abstract, 1.0, gap=0.1)
        got_text = cdp.eval(
            "(function(){var t=document.querySelector('#abstractContent');"
            "return t?t.value:'';})()")
        print("  摘要长度: %s（期望 %d）"
              % (len(got_text or ""), len(abstract)))
        if got_text != abstract:
            raise SystemExit(
                "阿里云发表：摘要回读不一致（期望 %d 字，实际 %d 字），不点发布"
                % (len(abstract), len(got_text or "")))
    # 文章图片（firstImg，页面态必传）：显式路径 > 台账反查
    # 🚨 2026-11-05：这里的失败原来是**静默**的（`if u:` 没有 else），
    #   于是「本地有图、文章里没图」可以一路发出去而没人知道。
    local = cover_file or _find_local_cover(cdp, draft_id)
    if local and os.path.exists(local):
        u = upload_image(cdp, local)
        if u:
            ledger_set("__community__%s" % draft_id, uploaded_img=u)
            _set_cover("ok", "文章首图 firstImg=%s" % u)
        else:
            _set_cover("empty", "文章首图上传失败（upload_image 返回空）：%s" % local)
            print("  ⚠ 文章首图没传上：%s" % local)
    elif local:
        _set_cover("empty", "封面文件不存在，未传首图：%s" % local)
        print("  ⚠ 封面文件不存在: %s（跳过传图）" % local)
    else:
        _set_cover("empty", "既没给 --cover 也没在台账里反查到本地封面")
        print("  ⚠ 没有本地封面可传（该文发出的首图会是空的）")
    # 点「发布文章」（真实鼠标）
    pos = _pos_of(cdp, """
      [].filter.call(document.querySelectorAll('button'),
        function(e){ return (e.textContent||'').trim() === '发布文章'; })[0]""")
    if not isinstance(pos, dict):
        raise SystemExit("阿里云发表：没找到「发布文章」按钮")
    _click_real(cdp, pos)
    # 原固定 sleep(3)：确认框 / 跳转 / 二次滑块出现即继续（上限仍 3s）
    W.wait_js(cdp, """(function(){
      if (/\\/article\\/\\d+/.test(location.href)) return true;
      if (document.querySelector('.next-dialog button')) return true;
      var c = document.querySelector('.aliyunCaptcha-top');
      if (c) { var r = c.getBoundingClientRect();
        if (r.width >= 5 && r.height >= 5) return true; }
      return false;
    })()""", 3.0, gap=0.15)
    # 确认框。⚠ 实测文案是「确认 / 取消」（2026-11-01），老版本才是「继续发布」。
    #   必须限定在 .next-dialog 内找，否则会命中页面上别处的「确认」。
    for label in ("继续发布", "确认"):
        pos = _pos_of(cdp, """
      [].filter.call(document.querySelectorAll('.next-dialog button'),
        function(e){ return (e.textContent||'').trim() === %s; })[0]"""
                      % json.dumps(label))
        if isinstance(pos, dict):
            print("  发布确认框 → %s" % label)
            _click_real(cdp, pos)
            break
    # 发布后可能**又**弹一次滑块（风控二次校验）——同样原地等
    _wait_captcha(cdp, captcha_wait, where="（点发布后）")
    # 等跳转 /article/<id>（原 20×sleep(2)=40s 轮询 → 0.4s 粒度，上限仍 40s）
    hit = {"url": ""}

    def _jumped():
        try:
            u = str(cdp.eval("location.href") or "")
        except Exception:                                      # noqa: BLE001
            return False
        hit["url"] = u
        return bool(re.search(r"/article/(\d+)", u))

    W.wait_until(_jumped, 40.0, gap=0.4)
    m = re.search(r"/article/(\d+)", hit["url"])
    if m:
        aid = m.group(1)
        # 🚨 2026-11-07：**跳转 ≠ 已公开**。阿里云新文发布后先进入
        #   「内容审核中」：带登录态能看到全文与横幅，无登录态
        #   /article/<id> 直接 404（实测 gojiberryai → 1780408，公开页
        #   HTTP 404、登录态页头「内容审核中，请耐心等待」）。
        #   旧写法把跳转写成「✅ 已发表」并落 published/published_at
        #   ⇒ 台账假绿，公开页却打不开。按 PRD #70 口径：提交成功不算生效。
        try:
            page_txt = str(cdp.eval(
                "(document.body?document.body.innerText:'')") or "")
        except Exception:                                      # noqa: BLE001
            page_txt = ""
        if "内容审核中" in page_txt:
            print("  ⏳ 已提交，平台显示「内容审核中」⇒ 未公开、不算真发："
                  "https://developer.aliyun.com/article/%s" % aid)
            ledger_set("__community__%s" % draft_id, state="auditing",
                       article=aid, published=None, published_at=None)
        else:
            print("  ✅ 已发表: https://developer.aliyun.com/article/%s" % aid)
            ledger_set("__community__%s" % draft_id, published=aid,
                       published_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        return aid
    raise SystemExit("阿里云发表：40s 内未见跳转，去页面人工确认（可能卡审核/弹窗）")


def first_paragraph(body, limit=300):
    """正文首个非空段（剥 markdown 标记）作摘要兜底。

    ⚠ 跳过 `>` 引用段与 `---` 分隔线：公众号稿的导语常写成引用块，
      原样塞进阿里云摘要框会带出一个 `&gt;` 前缀（2026-11-01 实拍踩到）。

    🚨 2026-11-06 补：跳过**栏目标语 / 自述句**。游戏稿正文固定有一行
      「「游戏厅」栏目，每期只讲一款游戏：它是什么、怎么玩、它用的是什么技术。」
      —— 每期一字不差，抓它当摘要等于摘要跟这篇文章无关（2048 那篇就这么发出去的）。
      这类段落没有本篇任何专有信息，一律 continue，取下一段真正讲这个项目的。

      2026-11-06 晚：这句已从 106 份存量稿删掉（游戏仓 `strip_column_line.py`，
      PRD #75）—— 删后抽 ep-004/008/011 实测摘要仍是讲项目本身的段落。
      表里的「栏目」「每期只讲」**保留作防御**：平台草稿箱和外部来稿还可能有旧稿。

    🚨 2026-12-25 补：旧实现 `return p[:limit]` 按字数硬切，且照收残句。
      publbee 导语本身是「…按月」的断句，被原样塞进阿里云「简介」，
      读者看到一句被截断的话。现在只在句末标点收束，首段不完整就顺延
      拼下一段，超长也截到 limit 内最后一个句末标点，绝不交出残句。
    """
    import re
    BOILER = ("栏目", "每期只讲", "本文介绍", "先说清楚", "这里只有源码",
              "不用付费解锁", "以下是正文")
    SENT_END = "。！？.!?；;"

    def _end_pos(s):
        return max(s.rfind(c) for c in SENT_END)

    buf = ""
    joined = 0
    for para in body.split("\n"):
        p = para.strip()
        if not p or p.startswith("#") or p.startswith("!["):
            continue
        if p.startswith(">") or p.startswith("---"):
            continue
        if any(k in p for k in BOILER):
            continue
        p = re.sub(r"[*`\[\]]|\[([^\]]*)\]\([^)]*\)", r"\1", p).strip()
        buf = (buf + " " + p).strip() if buf else p
        joined += 1
        if _end_pos(buf) >= 0:
            head = buf[:limit]
            hpos = _end_pos(head)
            return head[:hpos + 1].strip() if hpos >= 0 else ""
        if joined >= 3 or len(buf) >= limit:
            return ""
    return ""


def sync_publish_mirrors(case, platform, row, ledger_path=None,
                         manifest_path=None):
    """把 db 里的发布态结果同步回两份 JSON 镜像（yun_finalize.json / manifest）。

    `ledger_mirror_check` 以 db 为真值比对 JSON，`publish_one` 发表后自动跑
    `_check_mirror_after_publish()`。`yun_state.record_publish()` 只写 db；
    不补这两份镜像，异步 settle 推进出来的状态会让下一次发布被判「镜像漂移」。
    只改单键、保持 indent=2 + LF + 末尾换行；失败返回 False 不抛。
    """
    if not case or platform not in ("tencentcloud", "aliyun"):
        return False
    row = row or {}
    state = row.get("state") or ""
    if not state:
        return False
    prefix = "tc_" if platform == "tencentcloud" else "al_"
    stamp = str(row.get("published_at") or row.get("updated_at") or "")[:16]
    try:
        import atomicio
        p = ledger_path or LEDGER
        with open(p, encoding="utf-8", newline="") as f:
            d = json.load(f) or {}
        entry = d.get(case) if isinstance(d.get(case), dict) else {}
        entry[prefix + "state"] = state
        entry[prefix + "article"] = str(row.get("remote_id") or "")
        entry[prefix + "draft"] = str(row.get("draft_id") or "")
        if not entry.get(prefix + "state_at") and stamp:
            entry[prefix + "state_at"] = stamp
        d[case] = entry
        atomicio.write_text(p, json.dumps(d, ensure_ascii=False, indent=2) + "\n",
                            newline="")
    except Exception as e:                                 # noqa: BLE001
        print("  ⚠ yun_finalize.json 镜像同步失败（%s）：%s"
              % (case, str(e)[:100]))
    try:
        # manifest 只为**已有 tencentcloud/aliyun 子对象**的 case 对齐（不新建）
        mp = manifest_path or os.path.join(ROOT, "data", "publish_manifest.json")
        with open(mp, encoding="utf-8") as f:
            pm = json.load(f) or {}
        ent = pm.get(case) if isinstance(pm.get(case), dict) else {}
        if isinstance(ent.get(platform), dict):
            from multiplatform.state import patch_manifest_one
            patch_manifest_one(case, platform, {
                "state": state,
                "remote_id": str(row.get("remote_id") or ""),
                "draft_id": str(row.get("draft_id") or ""),
            }, mp)
    except Exception as e:                                 # noqa: BLE001
        print("  ⚠ publish_manifest.json 镜像同步失败（%s）：%s"
              % (case, str(e)[:100]))
    return True


def _record_publish_state(case, draft_id, article_id, title,
                          platform="aliyun"):
    """发布后按**匿名公开页**三态落 `platform_posts`（唯一写入口 `yun_state`）。

    为什么必须在这里做：`publish_aliyun()` 只往 `data/yun_finalize.json` 的
    `__community__<draft>` 键里写结果（该前缀跳过 `_db_sync`），SQLite 真值不会
    动 ⇒ 发完台账还停在 draft，「今日已发几篇」全错（PRD #113）。
    腾讯云此前更糟：拿到 `articleId` 就直接写 `tc_state="published"` +
    `_db_sync` 用 `tc_state_at or now` 当 `published_at` ⇒ 提交成功即已发布，
    驳回/审核中永远发现不了（PRD #115）。

    ⚠ 台账写失败**不改变**「文章已发出」这一事实：只告警 + 给修复入口，
    绝不 raise（否则 publish_one 会把已上线的文章报成发布失败）。
    """
    if not title:
        print("  ⚠ 台账未落库：本地稿没解析出标题，无法做匿名页标题命中比对；"
              "文章 id=%s 请人工回读后补账" % article_id)
        return
    try:
        import yun_state as YS                                # noqa: PLC0415
        r = YS.record_publish(platform, case, draft_id, article_id, title)
        # db 落库后立刻补镜像（yun_finalize.json / manifest）：不然发表后
        # `_check_mirror_after_publish()` 会把本次发布判成台账漂移。
        try:
            sync_publish_mirrors(case, platform, r.get("after") or {})
        except Exception as _e:                              # noqa: BLE001
            print("  ⚠ 镜像同步异常（db 已写）：%s" % str(_e)[:100])
        print("  台账：%s → state=%s ｜ %s" % (case, r["state"], r["evidence"]))
        if r["state"] == "published":
            print("  台账：remote_id=%s、published_at=%s"
                  % (r["after"].get("remote_id"), r["after"].get("published_at")))
        else:
            print("  ⏳ 台账记 auditing、published_at 留空、url 留空（公开页此刻 404）；"
                  "过审后跑 python scripts/yun_state.py %s '%s' --platform %s 复核再补"
                  % (article_id, title, platform))
    except Exception as e:                                    # noqa: BLE001
        print("  ⚠ 台账没落库（文章已发出，不影响上线）：%s" % str(e)[:160])
        print("    修复：python scripts/yun_state.py %s '%s' --platform %s 看裁定，"
              "再按 PRD #113 单行补" % (article_id, title, platform))


def run(case=None, file=None, tc_draft=None, al_draft=None, abstract=None,
        cover_url="", community=None, headed=False):
    """入口：sync_longtail --finalize 调这里。"""
    src = file or os.path.join(ROOT, "drafts", "wechat", "%s.md" % case)
    body = ""
    if os.path.exists(src):
        from csdn_publish import split_md
        _, body = split_md(open(src, encoding="utf-8").read())
    # 摘要来源优先级：显式参数 > 台账留档 > 正文首段（防止短首段覆盖好摘要）
    abstract = (abstract or (ledger_get(case).get("abstract") if case else "")
                or first_paragraph(body))
    proc, cdp = _connect()
    try:
        if tc_draft:
            print("腾讯云 finalize draftId=%s" % tc_draft)
            finalize_tencent(cdp, tc_draft)
            if case:
                ledger_set(case, tc_draft=str(tc_draft))
        if al_draft:
            print("阿里云 finalize aid=%s" % al_draft)
            if not abstract:
                print("  ⚠ 没有摘要来源，跳过")
            else:
                finalize_aliyun(cdp, al_draft, abstract, cover_url, community)
            if case:
                ledger_set(case, al_draft=str(al_draft), cover_url=cover_url,
                           abstract=abstract[:100],
                           community=community or ledger_get(
                               "__community__%s" % al_draft).get("community", ""))
        print("\n⚠ 红线：「确认发布」永远留给人工（要发表见 --publish 双门禁）。")
    finally:
        try:
            try:
                close_tab(cdp)
            except Exception:                                  # noqa: BLE001  先关 tab 再关 WS；关 tab 失败不阻断 WS 关闭
                pass
            cdp.bws.close()
        except Exception:                                      # noqa: BLE001  关 WS 失败不阻断清理
            pass


if __name__ == "__main__":
    # 独立用法：python scripts/yun_finalize.py --tc-draft 337119
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--file")
    ap.add_argument("--tc-draft")
    ap.add_argument("--al-draft")
    ap.add_argument("--abstract", default="")
    ap.add_argument("--cover-url", default="")
    ap.add_argument("--community", default="",
                    help="阿里云发布子社区（缺省按 COMMUNITY_PREF 全等匹配）")
    ap.add_argument("--publish", action="store_true",
                    help="发表模式。必须同时给 --i-said-publish；"
                         "--tc-draft <id> 发腾讯云，--al-draft <id> 发阿里云")
    ap.add_argument("--headed", action="store_true",
                    help="有头模式（默认无头；扫码登录/风控兜底用，或 CHROME_HEADED=1）")
    ap.add_argument("--cover", default="",
                    help="发表时的本地图（文章图片/firstImg），缺省台账反查")
    ap.add_argument("--fix-cover", default="", metavar="ARTICLE_ID",
                    help="给已发布文章补/换封面（7 位 articleId），需同时给 --cover")
    ap.add_argument("--i-said-publish",
                    help="发表确认口令，值必须 = 用户原话 i-said-publish")
    ap.add_argument("--captcha-wait", type=int,
                    default=_env_int("CASE_LIB_CAPTCHA_WAIT", 300),
                    help="弹滑块时原地等用户人工拖的秒数（默认 300；"
                         "可用环境变量 CASE_LIB_CAPTCHA_WAIT 覆盖）")
    ap.add_argument("--force-body", action="store_true",
                    help="改稿重发：无视草稿回填，强制用 --file 正文覆盖编辑器内容"
                         "（阿里云被驳回文章的改稿重发专用，腾讯云不支持）")
    a = ap.parse_args()
    if a.fix_cover:
        # 输出示例：python scripts/yun_finalize.py --fix-cover 2774554 \
        #             --cover out/toutiao/cod-dex/cover.png
        if not a.cover:
            raise SystemExit("🚫 --fix-cover 需要同时给 --cover <本地图片>")
        proc, cdp = _connect()
        try:
            ok, info = update_cover(cdp, a.fix_cover, a.cover)
            print(("✓ " if ok else "✗ ") + str(info))
            if ok:
                ledger_set("__cover__%s" % a.fix_cover, cover_url=info.split()[0],
                           at=time.strftime("%Y-%m-%d %H:%M"))
            sys.exit(0 if ok else 1)
        finally:
            try:
                cdp.bws.close()
            except Exception:                              # noqa: BLE001  关 WS 失败不阻断清理
                pass
    if a.publish:
        if a.i_said_publish != "i-said-publish":
            raise SystemExit("🚫 拒绝发表：--publish 必须与 --i-said-publish "
                             "i-said-publish 成对（用户明确说「发布」才允许）")
        if a.tc_draft:
            # 腾讯云发表：此前只有 `publish_tencent()` 函数、没有 CLI，
            # 每轮发布都得临时拼一段 python 调它 —— 2026-11-03 补成正规入口，
            # 好让 publish_one.py 能一条命令驱动（含封面落库校验）。
            src = a.file or os.path.join(ROOT, "drafts", "wechat",
                                         "%s.md" % (a.case or ""))
            body = ""
            title = ""
            if os.path.isfile(src):
                from csdn_publish import split_md
                from ext_ep_title import title_for
                title, body = split_md(open(src, encoding="utf-8").read())
                title = title_for(a.case, title)
            abstract = a.abstract or first_paragraph(body)
            aid = ""          # 封面记录要钉文章 id；发表失败时它保持空
            proc, cdp = _connect()
            try:
                ok, info = publish_tencent(cdp, int(a.tc_draft), abstract=abstract,
                                           cover_file=a.cover or "")
            finally:
                try:
                    cdp.bws.close()
                except Exception:                              # noqa: BLE001  关 WS 失败不阻断清理
                    pass
            print(("✓ " if ok else "✗ ") + str(info))
            if ok and a.case:
                # 文章 id 从回传的 `articleId=<7位>` 取（2026-11-04 修：
                # 原来从首 token 取，拿到的是文章 URL，tc_article 恒空）。
                import re as _re
                m = _re.search(r"articleId=(\d+)", str(info or ""))
                aid = m.group(1) if m else ""
                # 🚨 2026-11-09 #116：**不再**直接写 tc_state="published"。
                #   旧写法等于「提交成功即已发布」，`_db_sync` 又拿
                #   `tc_state_at or now` 当 published_at ⇒ 驳回/审核中永远查不出
                #   （腾讯云创作中心确有「审核中 / 已驳回」卡片文案）。
                #   JSON 快照只记 id，状态与时间统一由 yun_state 按匿名公开页写。
                kv = {"tc_draft": str(a.tc_draft)}
                if aid:
                    kv["tc_article"] = aid
                ledger_set(a.case, **kv)
                if aid:
                    _record_publish_state(a.case, a.tc_draft, aid, title,
                                          platform="tencentcloud")
                else:
                    print("  ⚠ 没抓到 articleId ⇒ 不写 published（提交是否过审未知）；"
                          "跑 python scripts/tc_manage.py status 认领文章 id 后补账")
            _record_cover(a.case, "tencentcloud", remote_id=aid)
            sys.exit(0 if ok else 1)
        if not a.al_draft:
            raise SystemExit("🚫 拒绝发表：--publish 需要 --al-draft 或 --tc-draft")
        # ⚠ 2026-11-03：必须走有头。滑块验证码是阿里云的人机验证，
        #   无头窗口用户看不见 ⇒ 用户没法拖，脚本只能干等/超时。
        #   （原代码这里调 `_connect()` 丢了 headed 参数，默认无头，
        #   导致「用户说看不到滑块」——实为无头实例在跑。）
        proc, cdp = _connect(headed=a.headed)
        aid = None
        try:
            # 兜底正文：草稿没回填时用它重新注入
            body_md = ""
            title = ""
            src = a.file or os.path.join(ROOT, "drafts", "wechat",
                                         "%s.md" % (a.case or ""))
            if os.path.isfile(src):
                from csdn_publish import split_md
                # ⚠ 2026-11-04 修：`split_md()` 返回 (title, body)，**body 里
                #   已经把 `# 标题` 那一行摘掉了**。旧代码拿 body 再正则找
                #   `^# ` 必然找不到 ⇒ title 恒为 ""，注入后标题 0 字，被阿里云
                #   必填卡住（表现：点「发布文章」不跳转、20s×2 超时）。
                #   标题必须取 split_md 的第 0 项。
                from ext_ep_title import title_for
                title, body_md = split_md(open(src, encoding="utf-8").read())
                title = title_for(a.case, title)
            aid = publish_aliyun(cdp, int(a.al_draft), a.community or None,
                                 a.cover or "", captcha_wait=a.captcha_wait,
                                 body_md=body_md, title=title,
                                 force_body=bool(getattr(a, "force_body", False)),
                                 abstract=(a.abstract or first_paragraph(body_md)
                                           or ledger_get(a.case or "").get("abstract", "")))
        finally:
            try:
                cdp.bws.close()
            except Exception:                                  # noqa: BLE001  关 WS 失败不阻断清理
                pass
            # 放在 finally 里：publish_aliyun 失败时 raise SystemExit，
            # 「封面传没传上」这个事实仍然要落库（否则永远停在 unknown）。
            _record_cover(a.case, "aliyun", remote_id=locals().get("aid", ""))
        # 🚨 跳转只算「已提交」：三态由 yun_state 按匿名公开页裁定后落库
        #   （published 才写 published_at；auditing 留空、url 留空）。
        if aid and a.case:
            _record_publish_state(a.case, a.al_draft, aid, title)
    else:
        run(case=a.case, file=a.file, tc_draft=a.tc_draft, al_draft=a.al_draft,
            abstract=a.abstract or None, cover_url=a.cover_url,
            community=a.community or None)
