# -*- coding: utf-8 -*-
"""只读：复用 wechat_fifo.read_remote 核验已发表列表是否含 divine-widgets。"""
import os,sys,json
HERE=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0,HERE)
import wechat_publish as wp, wechat_fifo as WF
def main():
    for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
    wp.ensure_no_proxy_for_localhost()
    drafts,pubs,cdp,tok=WF.read_remote(wp.CDP_PORT)
    print("DRAFTS=%s PUBS=%s"%(len(drafts or []),len(pubs or [])))
    hits=[p for p in (pubs or []) if 'Divine' in str(p.get('title','')) or '圣经' in str(p.get('title','')) or '锁屏' in str(p.get('title',''))]
    print("DIVINE_OR_LOCKSCREEN_HITS=%s"%json.dumps(hits,ensure_ascii=False)[:800])
    return 0
if __name__=="__main__": sys.exit(main())
