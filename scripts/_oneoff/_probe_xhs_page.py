import sys, json
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9223)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'xiaohongshu.com' in t.get('url', '')]
print('小红书页数:', len(tabs))
if not tabs:
    sys.exit()
c.connect_target(tabs[0]['id'])
js = r'''(()=>{
  var b = document.body ? document.body.innerText : '';
  return JSON.stringify({
    url: location.href.slice(0,130),
    title: document.title,
    len: b.length,
    head: b.slice(0,600),
    hasLogin: (b.indexOf('登录')>=0 || b.indexOf('扫码')>=0),
    hasDraft: b.indexOf('草稿')>=0,
    tail: b.slice(-200)
  });
})()'''
r = c.eval(js)
try:
    d = json.loads(r['result']['result']['value'])
    print(json.dumps(d, ensure_ascii=False, indent=2))
except Exception:
    print('RAW:', str(r)[:500])
