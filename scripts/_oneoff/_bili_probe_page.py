import sys, json, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

port = 9224
c = CDP(port)
tabs = [t for t in c.list_targets() if t.get('type') == 'page']
bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
c.connect_target(bi[0]['id'] if bi else tabs[0]['id'])
time.sleep(2)
print('URL:', c.eval("location.href"))
print('body len:', c.eval("document.body ? document.body.innerText.length : -1"))
print('body head:', c.eval("document.body ? document.body.innerText.slice(0,300) : ''"))
print('iframes:', c.eval("document.querySelectorAll('iframe').length"))
js = """(()=>{
  const n = document.querySelectorAll('input,textarea,[contenteditable=true]');
  return JSON.stringify([...n].slice(0,15).map(el=>({
    tag: el.tagName, ce: el.getAttribute('contenteditable')||'',
    ph: el.getAttribute('placeholder')||'', ml: el.maxLength,
    cls: (el.className||'').toString().slice(0,50)
  })));
})()"""
print('editors:', c.eval(js))
