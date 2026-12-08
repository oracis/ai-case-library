import sys, json, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9222)
# 连到已发表记录页（用现有公众号页，导航到发表记录）
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'mp.weixin.qq.com' in t.get('url', '')]
if not tabs:
    print('无公众号页'); sys.exit()
tid = tabs[0]['id']
c.connect_target(tid)
# 从发表记录列表里找 easymix 文章链接。微信后台发表记录页 appmsg_publish_list
js = r'''(()=>{
  var out=[];
  var as=[...document.querySelectorAll('a[href]')];
  for(var a of as){var t=(a.innerText||'').trim(); if(t.indexOf('法国录音棚')>=0||t.indexOf('混音做成了订阅')>=0){out.push({t:t.slice(0,60),h:a.href});}}
  return JSON.stringify(out);
})()'''
r = c.eval(js)
try:
    print('当前页命中:', r['result']['result']['value'])
except Exception:
    print('RAW:', str(r)[:300])
