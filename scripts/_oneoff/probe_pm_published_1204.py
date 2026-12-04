import os, sys, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
import wechat_sync as ws

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
print("TOKEN_OK:", bool(tok), flush=True)
if not tok:
    raise SystemExit("no token")
pub, ok = ws.fetch_published_remote(cdp, tok)
print("PUB_OK:", ok, "N:", len(pub), flush=True)
for art in pub:
    t = art.get("title") or ""
    if "品牌开始问" in t or "promptmonitor" in t.lower() or "AI 回答里提" in t:
        print("HIT:", json.dumps({
            "appmsg_id": art.get("appmsg_id"),
            "title": t,
            "content_url": art.get("content_url"),
            "digest": art.get("digest"),
        }, ensure_ascii=False), flush=True)
print("DONE", flush=True)
