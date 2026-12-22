# -*- coding: utf-8 -*-
"""CSDN 已发表文章原地改标题（稳定名复用；正文/封面/标签零 diff）。

口径（踩过的坑，别退回去）：
- 先打开登录态编辑器页抓 `editor/getArticle` 响应，拿线上的 title /
  markdowncontent / content / cover_images / cover_type / tags / status；
- 只替换 title，其余字段原样回传给 `saveArticle`（id 字段，不是 articleId，
  否则服务端会新建一篇；封面不传会被清掉）；
- saveArticle 直连恒 401，必须 `via="browser"`（CDP 端口默认 9224）；
- 提交后重新抓 getArticle + 公开页双回读，确认标题已改、正文/封面未变、
  status 仍为已发布（1）。

用法：
    python -X utf8 scripts/_oneoff/csdn_retitle.py --aid 172876214 --title "VVVVVV，没有跳跃键的跳跃游戏"
    python -X utf8 scripts/_oneoff/csdn_retitle.py --aid 172876214 --title "..." --go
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
from juejin_publish import _CDP, _WS  # noqa: E402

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
        raise SystemExit("x 空白 target 未就绪")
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
            raise SystemExit("x %ds 内没抓到 getArticle 响应（编辑器页可能没登录）" % timeout)
        return data
    finally:
        try:
            cdp.send_browser("Target.closeTarget", {"targetId": cdp._tid})
        except Exception:                  # noqa: BLE001
            pass
        cdp.close()


def replace_h1(old_md, old_html, title):
    """只换正文首行 `# ...` 与 HTML 首个 <h1>，其余正文零 diff。

    纯函数（供单测钉死），首行/<h1> 缺失即 SystemExit，绝不部分替换。
    """
    import html as _html
    import re as _re
    if not old_md.startswith("# "):
        raise SystemExit("x 线上 markdowncontent 首行不是 `# ` 标题，拒绝替换")
    first, sep, rest = old_md.partition("\n")
    new_md = "# " + title + sep + rest
    m = _re.search(r"(<h1[^>]*>)(.*?)(</h1>)", old_html, _re.S)
    if not m:
        raise SystemExit("x 线上 content 里找不到 <h1>，拒绝替换")
    new_html = old_html[:m.start(2)] + _html.escape(title) + old_html[m.end(2):]
    return new_md, new_html


def build_payload(aid, title, new_md, new_html, old):
    """saveArticle 回传体：id 字段（非 articleId）、封面/标签原样回传，绝不新建。"""
    payload = {
        "id": str(aid),
        "title": title,
        "markdowncontent": new_md,
        "content": new_html,
        "readType": "public",
        "pubStatus": "publish",
        "tags": old.get("tags") or "人工智能",
        "status": 0,
        "source": "pc_mdeditor",
        "type": "original",
    }
    covers = list(old.get("cover_images") or [])
    ctype = old.get("cover_type")
    if covers:
        payload["cover_images"] = covers
    if ctype is not None:
        payload["cover_type"] = ctype
    return payload


def readback_checks(old, new, title, new_md, new_html, old_covers):
    """独立回读判据：标题/正文/封面全一致 + 无旧期号 + status=1 才算改成功。"""
    checks = {
        "title_new": (new.get("title") or "").strip() == title,
        "md_same": (new.get("markdowncontent") or "") == new_md,
        "html_same": (new.get("content") or "") == new_html,
        "cover_same": list(new.get("cover_images") or []) == old_covers,
        "status": new.get("status"),
        "remote_title": new.get("title"),
        "remote_md_head": (new.get("markdowncontent") or "")[:40],
        "old_episode_left": "游戏厅第19期" in (new.get("markdowncontent") or ""),
    }
    ok = all(checks[k] for k in ("title_new", "md_same", "html_same", "cover_same")) \
        and not checks["old_episode_left"] and str(checks["status"]) == "1"
    return checks, ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aid", default="172876214")
    ap.add_argument("--title", default="")
    ap.add_argument("--port", type=int, default=9224)
    ap.add_argument("--go", action="store_true", help="真写（默认 dry-run）")
    ap.add_argument("--replace-h1", action="store_true",
                    help="同步把正文首行 `# ...` 与 HTML 首个 <h1> 换成 --title（其余正文零 diff）")
    a = ap.parse_args()
    title = a.title.strip()
    if not title:
        import ext_ep_title as E
        title = E.title_for("ext-ep-019-vvvvvv", "")
    C.CDP_PORT = a.port

    old = fetch_remote(a.port, a.aid)
    old_md = old.get("markdowncontent") or ""
    old_html = old.get("content") or ""
    old_covers = list(old.get("cover_images") or [])
    old_ctype = old.get("cover_type")
    old_tags = old.get("tags") or "人工智能"
    print("线上现状：title=%r" % old.get("title"))
    print("  markdowncontent %d 字 | content HTML %d 字 | status=%s"
          % (len(old_md), len(old_html), old.get("status")))
    print("  tags=%r cover_type=%r cover_images=%s"
          % (old_tags, old_ctype, json.dumps(old_covers, ensure_ascii=False)))
    new_md, new_html = old_md, old_html
    if a.replace_h1:
        import re as _re
        old_h1_md = old_md.partition("\n")[0][2:].strip()
        m = _re.search(r"(<h1[^>]*>)(.*?)(</h1>)", old_html, _re.S)
        new_md, new_html = replace_h1(old_md, old_html, title)
        print("  正文首行替换：md「%s」→「%s」；html h1「%s」→「%s」"
              % (old_h1_md, title, m.group(2) if m else "", title))

    if (old.get("title") or "").strip() == title and not a.replace_h1:
        print("✓ 线上标题已一致，无需更新")
        return 0
    if not a.go:
        print("[dry] 将 saveArticle(id=%s, title=%r, 正文%s/封面原样回传) —— 加 --go 执行"
              % (a.aid, title, "首行已换" if a.replace_h1 else "原样"))
        return 0

    payload = build_payload(a.aid, title, new_md, new_html, old)
    st, body = C.api("/blog-console-api/v3/mdeditor/saveArticle",
                     data=payload, via="browser")
    if not (isinstance(body, dict) and body.get("code") == 200):
        raise SystemExit("x saveArticle 未返回 code=200: HTTP %s %s"
                         % (st, json.dumps(body, ensure_ascii=False)[:300]))
    print("✓ saveArticle 返回 %s" % json.dumps(body.get("data") or {}, ensure_ascii=False)[:250])

    print("… 等 15s 再独立回读 getArticle")
    time.sleep(15)
    new = fetch_remote(a.port, a.aid)
    checks, ok = readback_checks(old, new, title, new_md, new_html, old_covers)
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    print("结论：%s" % ("✅ 线上标题与正文首行已改、其余正文/封面零 diff" if ok
                      else "❌ 回读未全过，别当成功"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
