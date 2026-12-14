# -*- coding: utf-8 -*-
"""只读：xhs 草稿箱 + bili 一号 已发表/草稿（共用 9223 chrome-debug-profile）。"""
import os, sys
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import wechat_publish as wp
import chrome_cdp_launch as L
import xhs_publish as X
wp._autostart_chrome_if_needed(9223, profile=L.PLAT_PROFILE)
if not X._port_up(9223):
    raise SystemExit("[err] 9223 未在线")
cdp = wp.CDP(9223)
print("9223 up", flush=True)

try:
    dr = X.fetch_drafts()
    dh = [d for d in dr if X.norm_title("省掉的合规成本") in X.norm_title(d.get("title", ""))]
    print("XHS_DRAFTBOX_COUNT=%d  medvi_residue=%d" % (len(dr), len(dh)), flush=True)
    for d in dh[:3]:
        print("  XHS_MEDVI_DRAFT", d.get("saved"), d.get("title"), flush=True)
except Exception as e:
    print("XHS_DRAFTBOX_ERR=%s" % e, flush=True)

try:
    import bili_draft_api as ba
    ba._bili_tab(cdp)
    arts = ba.list_published_articles(cdp) or []
    drafts = ba.list_drafts(cdp) or []
    bh = [a for a in arts if "lovable" in str(a.get("title", "")).lower()]
    dh2 = [d for d in drafts if "lovable" in str(d.get("title", "")).lower()]
    print("BILI1_PUB_TOTAL=%d lovable_hit=%d  DRAFT_TOTAL=%d lovable_draft=%d"
          % (len(arts), len(bh), len(drafts), len(dh2)), flush=True)
    for a in bh[:3]:
        print("  BILI1_PUB_HIT", a.get("id"), a.get("title"), flush=True)
    for d in dh2[:3]:
        print("  BILI1_DRAFT", d.get("article_id"), d.get("title"), flush=True)
except Exception as e:
    print("BILI1_ERR=%s" % e, flush=True)
