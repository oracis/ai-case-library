# -*- coding: utf-8 -*-
"""只读：阿里云「我的文章」列表是否含 3dplotter 标题（判定是否真发表）。"""
import os,sys,json,time
ROOT=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0,os.path.join(ROOT,'scripts'))
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
import yun_draft_cdp as Y
TITLE="把 3D 打印机变成专业绘图仪"
MY="https://developer.aliyun.com/my#/article"
LIST_JS=r"""(function(){
var rows=[].slice.call(document.querySelectorAll('tr,[class*=item],[class*=card],li')).map(function(e){return (e.innerText||'').trim().slice(0,120)}).filter(function(t){return t.length>4});
var links=[].slice.call(document.querySelectorAll('a[href*="/article/"]')).map(function(a){return a.href+' | '+(a.innerText||'').trim().slice(0,80)});
return JSON.stringify({url:location.href,rows:rows,links:links});})()"""
def main():
    proc,cdp=Y._connect()
    print("9228 %s"%("新起" if proc else "复用"))
    cdp.open(MY); time.sleep(12)
    d=json.loads(cdp.eval(LIST_JS))
    rows=d.get('rows') or []; links=d.get('links') or []
    print("列表 url=%s rows=%d links=%d"%(d.get('url'),len(rows),len(links)))
    hit_rows=[r for r in rows if TITLE in r]
    hit_links=[l for l in links if TITLE in l or '3D 打印机' in l]
    print("标题命中 rows=%d links=%d"%(len(hit_rows),len(hit_links)))
    for r in hit_rows[:5]: print("  ROW",r[:150])
    for l in hit_links[:5]: print("  LINK",l[:150])
    # 也查草稿箱是否还有
    return 0 if (hit_rows or hit_links) else 1
if __name__=='__main__': sys.exit(main())
