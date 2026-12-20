# -*- coding: utf-8 -*-
"""CSDN 3dplotter（172746981）原地更新：把带壳稿换回已剥壳的纯工程稿。

背景（#357 / #358 遗留）：12-19 发布时 `rewrite_csdn_3dplotter_20261219.py`
没剥掉 LLM 的 JSON 外壳，线上 172746981 的 markdowncontent 是
`{"thought": ..., "content": ...}`（3349 字，字面量 \\n\\n），正文里还能看到
`"thought"` / `"content":`。本地 `drafts/newbatch/csdn/3dplotter.md` 已在 #357
修正为 2485 字纯工程稿，线上未改。本脚本把本地稿原地写回同一篇。

口径：
- 用登录态编辑器页抓 `getArticle` 拿**当前**的 cover_images / cover_type / tags
  （saveArticle 不传 cover 参数可能清封面，必须原值带回）；
- `save_article(..., article_id=<aid>)` 字段名是 `id`（函数内部处理），
  传 articleId 会新建一篇；
- saveArticle 直连恒 401，必须 `via="browser"`（CDP 端口默认 9226）；
- 更新后再开一次编辑器页抓 getArticle 回读核对：markdowncontent == 本地正文、
  无外壳残留、封面 URL 未变、status=1（已发布）。

用法：
    python -X utf8 scripts/_oneoff/update_csdn_3dplotter_20261220.py          # dry
    python -X utf8 scripts/_oneoff/update_csdn_3dplotter_20261220.py --go     # 真写
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ.setdefault("NO_PROXY", "*")

import csdn_publish as C          # noqa: E402
import csdn_rules as R            # noqa: E402
from juejin_publish import _CDP, _WS  # noqa: E402

DEFAULT_AID = "172746981"
DEFAULT_MD = os.path.join(ROOT, "drafts", "newbatch", "csdn", "3dplotter.md")
DEFAULT_PORT = int(os.environ.get("CSDN_UPD_PORT") or 9226)
SHELL_MARKERS = ('"thought"', '"content":', "\\n\\n")

HOOK = r"""
(function(){
  if (window.__net) return;
  window.__net = [];
  var of = window.fetch;
  window.fetch = function(){
    var a=arguments, u=(typeof a[0]==='string')?a[0]:(a[0]&&a[0].url);
    var rec={url:String(u), method:((a[1]||{}).method||'GET').toUpperCase(), status:null, resp:null};
    window.__net.push(rec);
    return of.apply(this,a).then(function(r){ rec.status=r.status;
      try{ r.clone().text().then(function(t){ rec.resp=t; }).catch(function(){}); }catch(e){}
      return r; });
  };
  var oo=XMLHttpRequest.prototype.open, os_=XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open=function(m,u){ this.__r={url:String(u),method:String(m).toUpperCase(),status:null,resp:null}; window.__net.push(this.__r); return oo.apply(this,arguments); };
  XMLHttpRequest.prototype.send=function(){ var self=this;
    this.addEventListener('load',function(){ self.__r.status=self.status; try{ self.__r.resp=String(self.responseText||'');}catch(e){} });
    return os_.apply(this,arguments); };
})();
"""


def attach_blank(port):
    """在 9226 浏览器里开一个空白 target，装好网络 hook，返回 _CDP 句柄。"""
    cdp = _CDP(port)
    tid = cdp.send_browser("Target.createTarget", {"url": "about:blank"})["result"]["targetId"]
    ws = None
    for _ in range(20):
        for t in cdp._http("/json"):
            if t.get("id") == tid and t.get("webSocketDebuggerUrl"):
                ws = _WS(t["webSocketDebuggerUrl"])
                break
        if ws:
            break
        time.sleep(0.5)
    if not ws:
        raise SystemExit("✗ 空白 target 未就绪")
    cdp.ws = ws
    cdp._tid = tid
    cdp.send("Page.enable")
    cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": HOOK})
    return cdp


def fetch_remote(port, aid, timeout=45):
    """打开登录态编辑器页，抓 getArticle 响应并解析 data。"""
    cdp = attach_blank(port)
    try:
        url = "https://editor.csdn.net/md/?articleId=%s" % aid
        cdp.send("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        data = None
        while time.time() < deadline:
            time.sleep(2)
            try:
                net = json.loads(cdp.eval("JSON.stringify(window.__net||[])") or "[]")
            except Exception:              # noqa: BLE001
                continue
            for r in net:
                if "editor/getArticle" in (r.get("url") or "") and r.get("resp"):
                    try:
                        d = json.loads(r["resp"])
                    except ValueError:
                        continue
                    if isinstance(d, dict) and d.get("code") == 200 and d.get("data"):
                        data = d["data"]
                        break
            if data:
                break
        if not data:
            raise SystemExit("✗ %ds 内没抓到 getArticle 响应（编辑器页可能没登录）" % timeout)
        return data
    finally:
        try:
            cdp.send_browser("Target.closeTarget", {"targetId": cdp._tid})
        except Exception:                  # noqa: BLE001
            pass
        cdp.close()


def shell_hits(s):
    return [m for m in SHELL_MARKERS if m in (s or "")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", default=DEFAULT_AID)
    ap.add_argument("--md", default=DEFAULT_MD)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--go", action="store_true", help="真写（默认 dry-run）")
    a = ap.parse_args()

    C.CDP_PORT = a.port                       # browser_api 走哪条 CDP
    md = open(a.md, encoding="utf-8").read()
    md = R.clean(md)
    title, body = C.split_md(md)
    verdict = R.scan(title, body)
    if verdict["block"] and not a.go:
        for it in verdict["block"]:
            print("✗ 规范 %s 命中「%s」%d 处（样例「%s」）"
                  % (it["spec"], it["rule"], it["count"], it["sample"]))
        raise SystemExit("✗ 本地稿未过 csdn_rules 闸，拒绝更新")
    if verdict["block"]:
        raise SystemExit("✗ 本地稿未过 csdn_rules 闸（block=%d），拒绝更新" % len(verdict["block"]))
    print("本地稿：「%s」正文 %d 字，csdn_rules block=%d warn=%d"
          % (title[:50], len(body), len(verdict["block"]), len(verdict["warn"])))

    old = fetch_remote(a.port, a.aid)
    old_md = old.get("markdowncontent") or ""
    old_covers = list(old.get("cover_images") or [])
    old_ctype = old.get("cover_type")
    old_tags = old.get("tags") or "人工智能"
    old_hits = shell_hits(old_md)
    print("线上现状：title=%r" % old.get("title"))
    print("  markdowncontent %d 字 | 外壳残留=%s | content HTML %d 字 | status=%s"
          % (len(old_md), old_hits or "无", len(old.get("content") or ""), old.get("status")))
    print("  tags=%r cover_type=%r cover_images=%s"
          % (old_tags, old_ctype, json.dumps(old_covers, ensure_ascii=False)))
    if old_md.strip() == body.strip():
        print("✓ 线上正文已与本地稿一致，无需更新")
        return 0
    if not old_hits:
        print("⚠ 线上正文与本地稿不同但没检出已知外壳字样，仍按本地稿覆盖（请确认）")

    if not a.go:
        print("[dry] 将 saveArticle(id=%s, 正文 %d 字, 带回原封面) —— 加 --go 执行"
              % (a.aid, len(body)))
        return 0

    aid, url, t = C.save_article(
        title, body, pub=True, tags=old_tags, article_id=a.aid, via="browser",
        cover_images=old_covers or None, cover_type=old_ctype)
    print("✓ saveArticle 返回 id=%s title=%r url=%s" % (aid, t, url))

    print("… 等 20s 再独立回读")
    time.sleep(20)
    new = fetch_remote(a.port, a.aid)
    new_md = new.get("markdowncontent") or ""
    new_html = new.get("content") or ""
    new_covers = list(new.get("cover_images") or [])
    checks = {
        "title_same": (new.get("title") or "").strip() == title.strip(),
        "md_equal_local": new_md.strip() == body.strip(),
        "md_len": len(new_md),
        "no_shell_in_md": not shell_hits(new_md),
        "no_shell_in_html": not shell_hits(new_html),
        "html_len": len(new_html),
        "html_has_p": "<p>" in new_html,
        "cover_same": new_covers == old_covers,
        "cover_images": new_covers,
        "status": new.get("status"),
        "tags": new.get("tags"),
        "description_head": (new.get("description") or "")[:80],
    }
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    ok = (checks["title_same"] and checks["md_equal_local"] and checks["no_shell_in_md"]
          and checks["no_shell_in_html"] and checks["html_has_p"] and checks["cover_same"]
          and str(checks["status"]) == "1")
    print("结论：%s" % ("✅ 线上 172746981 已更新为纯工程稿" if ok else "❌ 回读核对未全过，别当成功"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
