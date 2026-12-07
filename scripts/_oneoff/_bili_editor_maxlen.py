import sys, json, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

port = 9224
aid = sys.argv[1] if len(sys.argv) > 1 else "379229"
c = CDP(port)
tabs = [t for t in c.list_targets() if t.get('type') == 'page']
bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
if bi:
    c.connect_target(bi[0]['id'])
else:
    c.connect_target(tabs[0]['id'])
    c.send("Page.navigate", {"url": "https://member.bilibili.com/platform/upload/text/new-edit?aid=%s" % aid})
    time.sleep(8)

print('URL:', c.eval("location.href"))
print('readyState:', c.eval("document.readyState"))

js = """(()=>{
  const all = [...document.querySelectorAll('input,textarea')];
  return JSON.stringify(all.map(el=>({
    tag: el.tagName,
    type: el.getAttribute('type')||'',
    name: el.getAttribute('name')||'',
    placeholder: el.getAttribute('placeholder')||'',
    maxLength: el.maxLength,
    cls: (el.className||'').slice(0,40),
    value: (el.value||'').slice(0,60),
    vlen: (el.value||'').length
  })));
})()"""
r = c.eval(js)
val = r if isinstance(r, str) else json.dumps(r)
try:
    arr = json.loads(val)
except Exception:
    print('RAW:', str(r)[:400]); raise SystemExit
print('input/textarea 总数:', len(arr))
for x in arr:
    print(json.dumps(x, ensure_ascii=False))
