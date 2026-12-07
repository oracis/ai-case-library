import sys, json
sys.path.insert(0, 'scripts')
from cdp_core import CDP

c = CDP(9222)
tabs = [t for t in c.list_targets() if t.get('type') == 'page' and 'mp.weixin.qq.com' in t.get('url', '')]
print('公众号页数:', len(tabs))
for t in tabs:
    print('\n--- TAB', t['id'][:16], t['url'][:90])
    try:
        c.connect_target(t['id'])
        js = r'''(()=>{
          var b = document.body ? document.body.innerText : '';
          var dl = [...document.querySelectorAll('.dialog_wrp')].filter(d=>d.offsetParent!==null).map(d => d.innerText.slice(0,300));
          var qr = [...document.querySelectorAll('iframe,canvas,img')].filter(e=>{
             var s=(e.src||''); return s.indexOf('qrcode')>=0||s.indexOf('scan')>=0||s.indexOf('login')>=0;
          }).length;
          return JSON.stringify({
            title: document.title, len: b.length,
            hasVerify: b.indexOf('微信验证')>=0,
            hasScan: (b.indexOf('扫码')>=0||b.indexOf('扫描')>=0),
            hasConfirm: b.indexOf('确认发表')>=0||b.indexOf('发表')>=0,
            dialogs: dl, qrLike: qr,
            tail: b.slice(-300)
          });
        })()'''
        r = c.eval(js)
        try:
            d = json.loads(r['result']['result']['value'])
            print(json.dumps(d, ensure_ascii=False, indent=1))
        except Exception:
            print('RAW:', str(r)[:500])
    except Exception as e:
        print('ERR:', e)
