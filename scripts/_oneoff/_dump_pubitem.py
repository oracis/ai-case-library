import sys, os, json
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
os.environ["no_proxy"]="127.0.0.1,localhost"; os.environ["CHROME_HEADED"]="1"
import wechat_publish as wp
wp._autostart_chrome_if_needed(port=9222)
import wechat_sync as ws
cdp=wp.CDP(9222); ht,tok=wp._connect_mp(cdp)
url=("https://mp.weixin.qq.com/cgi-bin/appmsgpublish?sub=list&search_field=null&begin=0&count=%d&token=%s&lang=zh_CN&f=json&ajax=1"%(ws.PAGE,tok))
d=wp._list_from_home(cdp,ht,url)
pp=d.get('publish_page'); pp=json.loads(pp) if isinstance(pp,str) else pp
it=(pp.get('publish_list') or [{}])[0]
print('item keys:',list(it.keys()))
print(json.dumps(it,ensure_ascii=False)[:1200])
