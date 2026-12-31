#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""读 CSDN 文章列表（草稿箱 / 已发布 / 回收站），走页面自身请求。

为什么不用接口：`browser_api()` 的 GET 签名试过三版全 mismatch
（`article/list?status=draft` → `HMAC signature does not match`），POST 才稳。
这里的做法是让页面自己去请求 —— 打开创作中心 → 点对应 tab → 从注入的
fetch/XHR hook 里读回响应，等于「照抓包读」，不碰签名。

用法：
    python -X utf8 scripts/csdn_list_drafts.py            # 草稿箱
    python -X utf8 scripts/csdn_list_drafts.py --status all_v3
    python -X utf8 scripts/csdn_list_drafts.py --json      # 机器可读

2026-11-04 实测：draft 三条、coverImage 全空那次就是靠它看出来的。
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import chrome_cdp_launch as L          # noqa: E402
import csdn_publish as C               # noqa: E402
import wechat_publish as wp            # noqa: E402

# CSDN 登录态在 chrome-csdn-profile，按 login_guard 注册表配 9226；
# 9224 是 B站二号（chrome-bili2-profile），拿它开 CSDN profile 会顶掉登录态。
PORT = int(os.environ.get("CDP_CSDN_PORT") or 9226)
# 其余端口各有专属 profile（见 login_guard 注册表），用 CSDN profile 去占会顶登录态
FOREIGN_PORTS = (9222, 9223, 9224, 9228, 9333)
URL = "https://mp.csdn.net/mp_blog/manage/article?spm=1010.2135.3001.4476"


def port_in_use(port):
    """只读判断 127.0.0.1:port 是否有监听者；不 connect、不占端口。"""
    s = socket.socket()
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        s.close()

HOOK = r"""(function(){
  if (window.__net_hooked) return;
  window.__net_hooked = 1; window.__net = [];
  var of = window.fetch;
  window.fetch = function(){
    var u = (arguments[0] && arguments[0].url) || arguments[0] || '';
    var p = of.apply(this, arguments);
    try { p.then(function(r){ r.clone().text().then(function(t){ window.__net.push({u:String(u), t:t}); }).catch(function(){}); }).catch(function(){}); } catch(e){}
    return p;
  };
  var oo = XMLHttpRequest.prototype.open, os_ = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(m,u){ this.__u = u; return oo.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function(){
    var self = this;
    this.addEventListener('load', function(){ window.__net.push({u:String(self.__u||''), t:self.responseText}); });
    return os_.apply(this, arguments);
  };
})();"""

TAB_NAMES = {"draft": "草稿箱", "all_v3": "全部", "deleted": "回收站",
             "publish": "已发布", "audit": "审核中"}
# 各 tab 实际发出的列表接口 status 查询值（2026-12-20 实测：已发布 tab 发的是
# `all_v2` 而不是 `publish`，旧 PICK_JS 按 status=<tab key> 匹配会静默读成 0 条）。
Q_STATUS = {"draft": "draft", "all_v3": "all_v3", "deleted": "deleted",
            "publish": "all_v2", "audit": "audit"}

# 2026-12-31：点击目标必须是 span.nav-link[role=tab]，而不是外层 li.nav-item ——
# 事件绑定在 span 上，li 中心点会点空（复用常驻 tab 后稳定复现）。
SCROLL_JS = r"""(function(want){
  var els = document.querySelectorAll('span.nav-link[role=tab]');
  for (var i=0;i<els.length;i++){
    var t=(els[i].innerText||'').trim();
    if (t.indexOf(want)===0 && t.length < 20 && els[i].getBoundingClientRect().height>0){
      els[i].scrollIntoView({block:'center'});
      return 'OK';
    }
  }
  return 'NOT_FOUND';
})"""

# 用 span 自身的 DOM click 触发 tab 切换：比坐标点击更稳（不依赖视口/遮挡），
# 实测 2026-12-31 span.click() 能稳定发出 status=draft 列表请求。
TAB_CLICK_JS = r"""(function(want){
  var els = document.querySelectorAll('span.nav-link[role=tab]');
  for (var i=0;i<els.length;i++){
    var t=(els[i].innerText||'').trim();
    if (t.indexOf(want)===0 && t.length < 20 && els[i].getBoundingClientRect().height>0){
      els[i].click();
      return 'OK';
    }
  }
  return 'NOT_FOUND';
})"""

PICK_JS = r"""(function(st){
  var out = [];
  (window.__net||[]).forEach(function(x){
    if ((x.u||'').indexOf('status=' + st) < 0) return;
    try {
      var d = JSON.parse(x.t).data || {};
      (d.list||[]).forEach(function(it){
        out.push({id: String(it.articleId), status: String(it.status),
                  title: it.title, cover: (it.coverImage||[])[0] || '',
                  views: it.viewCount});
      });
    } catch(e){}
  });
  return JSON.stringify(out);
})"""


def list_status(status="draft", timeout=45):
    """返回 [{id,status,title,cover,views}]；没抓到就返回 []。

    2026-12-31：优先复用常驻的 9226 CDP 浏览器
    （`python scripts/_launch_cdp.py --port 9226 --name csdn --headed`，
    profile 同为 chrome-csdn-profile），不再每次 remove_lock + 冷启 + terminate。
    CDP 探测不通时先看端口是否有主：被占用就明确拒绝（绝不 remove_lock 抢端口、
    顶掉常驻登录态）；只有确认端口空闲才自起一个临时 Chrome 并在结束时关闭。
    """
    if PORT in FOREIGN_PORTS:
        raise SystemExit("✗ CDP_CSDN_PORT=%d 是其它站点专属端口（CSDN 用 9226），"
                         "拒绝用 chrome-csdn-profile 抢占" % PORT)
    L.clear_proxy()
    proc = None
    if not L.wait_cdp(None, timeout=6, port=PORT):
        if port_in_use(PORT):
            raise SystemExit(
                "✗ 端口 %d 已被占用但不是 CDP；拒绝 remove_lock / 冷启抢端口。\n"
                "  先释放该端口，或起常驻：python scripts/_launch_cdp.py "
                "--port 9226 --name csdn --headed" % PORT)
        L.remove_lock(C.LOGIN_PROFILE)
        chrome, _ = L.pick_chrome()
        args = L.build_args(chrome, C.LOGIN_PROFILE, port=PORT, headless=False)
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        if not L.wait_cdp(proc, timeout=timeout, port=PORT):
            raise SystemExit("✗ Chrome CDP 没起来（端口 %d）" % PORT)
        time.sleep(2)
    cdp = wp.CDP(PORT)
    # new_target 已按同 URL 精确复用；保留该 tab 供下一次读取，不新建不关闭。
    tid = cdp.new_target(URL)["id"]
    try:
        cdp.connect_target(tid)
        cdp.send("Page.enable", {})
        cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": HOOK})
        # 用 Page.reload 而不是 eval("location.reload()")：后者让导航先销毁执行上下文，
        # Runtime.evaluate 回 -32000（Cannot find context），eval 重试会把同一页反复
        # 刷新 4 次后仍报错 —— 2026-12-20 复核 CSDN 封面时踩到。
        cdp.send("Page.reload", {"ignoreCache": False})
        time.sleep(22)
        want = json.dumps(TAB_NAMES.get(status, "草稿箱"))
        cdp.eval("(%s)(%s)" % (SCROLL_JS, want))
        time.sleep(0.5)
        if str(cdp.eval("(%s)(%s)" % (TAB_CLICK_JS, want))) == "NOT_FOUND":
            return []
        q = json.dumps(Q_STATUS.get(status, status))
        rows = []
        # 固定 sleep 9 在复用 tab 时偶尔早于接口返回，轮询到命中或超时。
        for _ in range(15):
            time.sleep(1)
            rows = json.loads(str(cdp.eval("(%s)(%s)" % (PICK_JS, q))) or "[]")
            if rows:
                break
        return rows
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:                               # noqa: BLE001  结束临时 Chrome 失败不阻断清理
                pass


def main():
    ap = argparse.ArgumentParser(description="读 CSDN 文章列表（走页面请求）")
    ap.add_argument("--status", default="draft",
                    choices=sorted(TAB_NAMES), help="draft/all_v3/deleted/publish/audit")
    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
    a = ap.parse_args()
    rows = list_status(a.status)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    print("%-10s %-4s %-46s %-7s %s" % ("ID", "ST", "标题", "阅读", "封面"))
    for it in rows:
        print("%-10s %-4s %-46s %-7s %s" % (it["id"], it["status"], (it["title"] or "")[:46],
                                            it.get("views") or "-", it["cover"][:52] or "✗ 无"))
    print("\n共 %d 条（status=%s）" % (len(rows), a.status))
    return 0


if __name__ == "__main__":
    sys.exit(main())
