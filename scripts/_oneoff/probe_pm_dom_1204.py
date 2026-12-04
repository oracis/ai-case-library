import os, sys, json, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs = json.loads(op.open("http://127.0.0.1:9222/json/list", timeout=3).read())
art = [t for t in tabs if t.get("type")=="page" and "Xfz39M6I" in t.get("url","")]
if not art:
    print("NO_ARTICLE_TAB", flush=True); raise SystemExit(2)
cdp = wp.CDP(9222); cdp.connect_target(art[0]["id"])
info = cdp.eval("""(function(){
  var jc=document.querySelector('#js_content');
  var je=document.querySelector('#js_editor');
  var act=document.querySelector('#activity-name');
  var q=function(s){return document.querySelector(s)?1:0};
  return JSON.stringify({
    url: location.href,
    has_js_content: !!jc,
    js_content_editable: jc?(jc.getAttribute('contenteditable')||''):null,
    js_content_innerLen: jc?(jc.innerHTML||'').length:0,
    js_content_headHTML: jc?(jc.innerHTML||'').slice(0,600):'',
    has_js_editor: !!je,
    has_save_btn: q('#js_save') || (document.body.innerText.indexOf('保存为草稿')>=0?1:0),
    has_publish_btn: (document.body.innerText.indexOf('发表')>=0?1:0),
    has_modify_tip: (document.body.innerText.indexOf('当前为开放转载文章')>=0?1:0),
    bodyClass: document.body.className||'',
    activity_name: act?(act.innerText||'').trim():''
  });
})()""", refresh_context=True)
print(info, flush=True)
print("DONE", flush=True)
