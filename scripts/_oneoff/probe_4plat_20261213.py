# -*- coding: utf-8 -*-
"""只读回读：xhs + bilibili 一号（共用 9223）本轮 case 是否已发。"""
import os, sys, time
for k in ("HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"):
    os.environ.pop(k, None)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import wechat_publish as wp
import chrome_cdp_launch as L
import xhs_publish as X

# 起 9223（chrome-debug-profile，xhs+bili1 共用登录态）
wp._autostart_chrome_if_needed(9223, profile=L.PLAT_PROFILE)
if not X._port_up(9223):
    raise SystemExit("[err] 9223 未在线")
print("9223 up")

cdp = wp.CDP(9223)

# ---- xhs 已发表列表（note-manager 页）----
TITLE_KEY = "省掉的合规成本"
tid = cdp.new_target(X.NOTE_MANAGER_URL)["id"]
sub = wp.CDP(9223)
sub.select_tab(tid) if hasattr(sub, "select_tab") else sub.connect_target(tid)
hit_xhs, sample = False, ""
for _ in range(20):
    time.sleep(2)
    try:
        txt = sub.eval("document.body.innerText", refresh_context=True) or ""
    except Exception:
        continue
    sample = txt[:300].replace("\n", " | ")
    if X.norm_title(TITLE_KEY) in X.norm_title(txt):
        hit_xhs = True
        break
print("XHS_PUBLISHED_HIT=%s  sample=%s" % (hit_xhs, sample[:160]))
try:
    import urllib.request
    urllib.request.urlopen("http://127.0.0.1:9223/json/close/%s" % tid, timeout=2)
except Exception:
    pass

# ---- xhs 草稿箱 ----
try:
    dr = X.fetch_drafts()
    dh = [d for d in dr if X.norm_title(TITLE_KEY) in X.norm_title(d.get("title",""))]
    print("XHS_DRAFTBOX_COUNT=%d  medvi_residue=%d" % (len(dr), len(dh)))
except Exception as e:
    print("XHS_DRAFTBOX_ERR=%s" % e)

# ---- bilibili 一号：线上已发表 + 草稿 ----
try:
    import bili_draft_api as ba
    import bilibili_publish as bp
    ba._bili_tab(cdp)
    arts = ba.list_published_articles(cdp) or []
    drafts = ba.list_drafts(cdp) or []
    BHIT = [a for a in arts if "lovable" in str(a.get("title","")).lower()
            or "一个人" in str(a.get("title",""))]
    DHIT = [d for d in drafts if "lovable" in str(d.get("title","")).lower()]
    print("BILI1_PUBLISHED_TOTAL=%d  lovable_hit=%d" % (len(arts), len(BHIT)))
    for a in BHIT[:2]: print("  BILI1_HIT", a.get("id"), a.get("title"))
    print("BILI1_DRAFTS_TOTAL=%d  lovable_draft=%d" % (len(drafts), len(DHIT)))
    for d in DHIT[:2]: print("  BILI1_DRAFT", d.get("article_id"), d.get("title"))
except Exception as e:
    print("BILI1_ERR=%s" % e)
