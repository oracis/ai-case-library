import sys, json
sys.path.insert(0, 'scripts')
import aliyun_probe as P

pages = P.list_pages()
hit = [p for p in pages if 'developer.aliyun.com/article/1802095' in (p.get('url') or '')]
if not hit:
    print('no aliyun tab'); sys.exit(1)
js = r'''
(function(){
  var t = document.body ? (document.body.innerText || '') : '';
  var imgs = [];
  var els = document.querySelectorAll('img');
  for (var i = 0; i < els.length; i++) {
    var s = els[i].src || '';
    if (s.indexOf('notfound') >= 0) imgs.push(s);
  }
  return JSON.stringify({url: location.href, auditing: t.indexOf('内容审核中') >= 0, notfoundImgs: imgs.length, head: t.slice(0, 500)});
})()
'''
ok, v = P.eval_in(hit[0]['id'], js)
print('OK' if ok else 'ERR', v)
