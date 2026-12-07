import sys, json, time
sys.path.insert(0, 'scripts')
from cdp_core import CDP

NID = '6b16c5ac000000002903fd12'
c = CDP(9223)
# 开笔记详情页（登录态）
tid = c.new_target('https://creator.xiaohongshu.com/creator/note-manager')['id']
c.connect_target(tid)
time.sleep(5)
# 在笔记管理页找该笔记标题
js = r'''(()=>{
  var b=document.body?document.body.innerText:'';
  return JSON.stringify({url:location.href.slice(0,120),len:b.length,
    hasVid:b.indexOf('Vid.AI')>=0, has162:b.indexOf('162')>=0,
    head:b.slice(0,300)});
})()'''
r = c.eval(js)
try:
    print(json.dumps(json.loads(r['result']['result']['value']), ensure_ascii=False, indent=1))
except Exception:
    print('RAW:', str(r)[:400])
c.close_target(tid)
