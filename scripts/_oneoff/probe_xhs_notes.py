# -*- coding: utf-8 -*-
"""只读：小红书笔记管理页已发布列表是否含 fastwrite.io（不查草稿箱，轻量）。"""
import os,sys,time
HERE=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0,HERE)
import wechat_publish as wp, chrome_cdp_launch as cl, xhs_publish as X
def main():
    for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(X.PUB_PORT, profile=cl.PLAT_PROFILE)
    cdp=wp.CDP(X.PUB_PORT); tid=cdp.new_target(X.NOTE_MANAGER_URL)["id"]
    sub=wp.CDP(X.PUB_PORT); sub.connect_target(tid)
    hit=False; sample=""
    for _ in range(15):
        time.sleep(2)
        try: txt=sub.eval("document.body.innerText",refresh_context=True) or ""
        except Exception: continue
        sample=txt[:300].replace("\n"," | ")
        if X.norm_title("fastwrite") in X.norm_title(txt): hit=True; break
    print("NOTES_HIT_FASTWRITE=%s"%hit)
    print("SAMPLE=%s"%sample[:200])
    return 0
if __name__=="__main__": sys.exit(main())
