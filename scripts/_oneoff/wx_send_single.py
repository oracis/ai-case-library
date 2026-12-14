# -*- coding: utf-8 -*-
"""单进程公众号发表：一个 CDP 客户端完成 token→send_one→落账，避开双客户端 _connect_mp 卡死。"""
import os, sys, time, json
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import wechat_publish as wp
import wechat_sync as ws
# 加速基线读取：默认 PAGE=10×MAX_PAGES=30 页，每页同步XHR约6s⇒慢到像卡死。
# 接口 cap=20（count=50 实测也只给20），PAGE=20 使分页完整且页数最少（87篇≈5页）。
ws.PAGE = 20

CID = "picoo"
AID = "100001518"

wp._autostart_chrome_if_needed(port=9222)
cdp = wp.CDP(9222)
print("CDP_READY", flush=True)
home_tid, tok = wp._connect_mp(cdp)
if not tok:
    raise SystemExit("NO_TOKEN")
print("TOKEN_OK elapsed_done", flush=True)

c = {cc["id"]: cc for cc in wp.load_cases()}.get(CID)
if not c:
    raise SystemExit("NO_CASE picoo")
print("CASE_OK title=%s" % wp.make_wechat_title(c)[:40], flush=True)

try:
    r = wp.send_one(cdp, c, AID, tok, home_tid=home_tid, notify=False, timeout=600)
except Exception as e:
    import traceback
    traceback.print_exc()
    raise SystemExit("SEND_ERR=%s" % str(e)[:120])
print("SEND_RESULT=%s" % json.dumps(r, ensure_ascii=False), flush=True)

# 按 cmd_send 的约定落账（仅 status=ok 记 published，其余不记）
published = wp.load_published()
rec = published.get(CID) or {}
if r.get("status") == "ok":
    rec["status"] = "published"
    rec["published_at"] = time.strftime("%Y-%m-%d %H:%M")
    rec["publish_type"] = "publish"
    rec["published_appmsgid"] = r.get("appmsgid", "")
    rec["sent_via"] = "send"
    rec["send_reason"] = r.get("reason", "")
    rec.setdefault("title", wp.make_wechat_title(c))
    wp._mark_done(CID, rec, published)
    try:
        import ledger as ld
        ld.mark("wechat", CID, ld.PUBLISHED, remote_id=AID,
                title=wp.make_wechat_title(c), evidence="send_readback",
                note="｜单进程send发表，新appmsgid=%s" % r.get("appmsgid"))
    except Exception as e:
        print("LEDGER_WARN=%s" % str(e)[:80], flush=True)
    print("LEDGER_DONE published appmsgid=%s" % r.get("appmsgid"), flush=True)
elif r.get("status") == "already_published":
    print("ALREADY_PUBLISHED new_id=%s" % r.get("appmsgid"), flush=True)
else:
    print("NOT_PUBLISHED status=%s reason=%s" % (r.get("status"), r.get("reason")), flush=True)
