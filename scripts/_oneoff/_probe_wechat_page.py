import sys, json
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9222)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'mp.weixin.qq.com' in t.get('url', '')]
print('公众号页数:', len(tabs))
if not tabs:
    sys.exit()
c.connect_target(tabs[0]['id'])
js = r'''(()=>{
  var b = document.body ? document.body.innerText : '';
  var dl = [...document.querySelectorAll('.dialog_wrp')].map(d => d.innerText.slice(0,200));
  return JSON.stringify({
    url: location.href.slice(0,120),
    title: document.title,
    len: b.length,
    head: b.slice(0,500),
    hasVerify: b.indexOf('微信验证') >= 0,
    hasConfirm: b.indexOf('确认发表') >= 0,
    hasDialog: dl.length,
    dialogs: dl
  });
})()'''
r = c.eval(js)
try:
    val = r['result']['result']['value']
    d = json.loads(val)
    print(json.dumps(d, ensure_ascii=False, indent=2))
except Exception as e:
    print('EVAL RAW:', str(r)[:1000])
