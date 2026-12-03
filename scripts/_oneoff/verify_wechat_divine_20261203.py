# -*- coding: utf-8 -*-
"""独立只读双回读：公众号 Divine Widgets 已发表列表命中 + 公开页正文。"""
import os,sys,re,urllib.request
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0,os.path.join(ROOT,'scripts'))
for k in ("HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"): os.environ.pop(k,None)
import wechat_publish as wp, wechat_sync as ws
TITLE_KEY="Divine Widgets"; NEW_ID="2247485076"; KW=["Divine","圣经","锁屏"]
def main():
    wp._autostart_chrome_if_needed(port=9222)
    cdp=wp.CDP(9222); _tid,tok=wp._connect_mp(cdp)
    if not tok: raise SystemExit("✗ 拿不到 token")
    pubs,ok=ws.fetch_published_remote(cdp,tok)
    print("fetch_ok=%s total=%d"%(ok,len(pubs)))
    hits=[p for p in pubs if TITLE_KEY in (p.get('title') or '')]
    if not hits: raise SystemExit("✗ 已发表列表未命中")
    h=hits[0]; rid=str(h.get('appmsg_id') or h.get('appmsgid') or '')
    print("HIT title=%s appmsgid=%s"%(h.get('title'),rid))
    if NEW_ID not in rid:
        print("⚠ 真 id 与台账 2247485076 不一致（列表 id=%s）"%rid)
    url=h.get('content_url') or h.get('link') or h.get('url') or ''
    print("URL=%s"%url)
    if not url: raise SystemExit("✗ 无公开页 URL，第二路无法回读")
    req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
    html=urllib.request.urlopen(req,timeout=30).read().decode('utf-8','ignore')
    print("公开页 HTTP 200，%d 字节"%len(html))
    miss=[k for k in KW if k not in html]
    if miss: raise SystemExit("✗ 公开页关键词未命中：%s"%miss)
    print("✓ 关键词命中：%s"%KW)
    print("✓ 双回读通过")
    return 0
if __name__=='__main__': sys.exit(main())
