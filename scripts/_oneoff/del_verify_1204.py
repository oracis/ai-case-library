import os, sys, json, traceback
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp
import wechat_sync as ws

try:
    cdp = wp.CDP(9222)
    _tid, tok = wp._connect_mp(cdp)
    print("TOKEN_OK:", tok, flush=True)
    pub, ok = ws.fetch_published_remote(cdp, tok)
    print("PUB_OK:", ok, "N:", len(pub), flush=True)
    hit = None
    for art in pub:
        t = art.get("title") or ""
        if "品牌开始问" in t:
            hit = art
            break
    if hit:
        print("STILL_PRESENT:", json.dumps({
            "appmsg_id": hit.get("appmsg_id"),
            "title": hit.get("title"),
            "content_url": hit.get("content_url"),
        }, ensure_ascii=False), flush=True)
    else:
        print("GONE_CONFIRMED: 已发表列表已无『品牌开始问』", flush=True)
    print("DONE", flush=True)
except Exception as e:
    print("EXC:", type(e).__name__, str(e), flush=True)
    traceback.print_exc()
