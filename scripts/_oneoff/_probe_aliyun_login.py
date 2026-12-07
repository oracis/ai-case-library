import sys, json
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9228)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'aliyun' in t.get('url', '')]
if not tabs:
    print('无阿里云页')
    raise SystemExit
c.connect_target(tabs[0]['id'])
js = """(()=>{
  var b = document.body ? document.body.innerText : "";
  return JSON.stringify({
    url: location.href.slice(0,150),
    title: document.title,
    len: b.length,
    head: b.slice(0,400),
    hasLoginForm: !!document.querySelector("#fm-login-id, input[type=password], .login-tabs"),
    hasQr: b.indexOf("扫码")>=0 || b.indexOf("验证码登录")>=0
  });
})()"""
r = c.eval(js)
try:
    print(json.dumps(json.loads(r['result']['result']['value']), ensure_ascii=False, indent=1))
except Exception:
    print('RAW:', str(r)[:400])
