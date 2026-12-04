import os, sys, time, re, json, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

SRC = ROOT + "/out/articles/promptmonitor-io.html"
OLD = "别把没有来源的数字当案例（这次的 $85,000 成交说法就查无实据）——行业传闻最容易污染判断。"
NEW = "别把没有来源的数字当案例——行业传闻最容易污染判断。"

# 干净正文 HTML
html = open(SRC, encoding="utf-8").read()
html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
html = html.replace(OLD, NEW, 1)
html = re.sub(r"<h1[^>]*>.*?</h1>", "", html, flags=re.S)
assert "查无实据" not in html and "跳转至" not in html

cdp = wp.CDP(9222)
# 复用已开的编辑器 tab
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
tabs = json.loads(op.open("http://127.0.0.1:9222/json/list", timeout=3).read())
edit = [t for t in tabs if "appmsg" in t.get("url", "") and "appmsg_edit" in t.get("url", "")]
if not edit:
    print("NO_EDITOR_TAB", flush=True); raise SystemExit(2)
tid = edit[0]["id"]
print("复用 tab:", tid, flush=True)
cdp.connect_target(tid)
time.sleep(1)

# 检查 contenteditable 节点
js_nodes = """(function(){
  var eds=document.querySelectorAll('[contenteditable="true"],[contenteditable=""]');
  var out=[];
  for(var i=0;i<eds.length;i++){
    var e=eds[i],t=(e.innerText||'');
    out.push({i:i,len:t.length,html_len:(e.innerHTML||'').length,
              id:(e.id||''),text:t.slice(0,100)});
  }
  return JSON.stringify(out);
})()"""
nodes = json.loads(cdp.eval(js_nodes, refresh_context=True) or "[]")
for n in nodes:
    print("NODE", json.dumps(n, ensure_ascii=False), flush=True)

# 用官方 API 整篇写回（作用于正文节点）
r = wp._set_body(cdp, html, min_len=500)
print("写正文:", r, flush=True)
time.sleep(2)

# 从编辑器真实正文节点回读（用 _set_body 同款 JS_PICK_PM 定位的正文节点）
body = cdp.eval("""(function(){
  var eds=document.querySelectorAll('[contenteditable="true"],[contenteditable=""]');
  // 取 innerText 最长且不含编辑器提示的那个
  var best='';
  for(var i=0;i<eds.length;i++){
    var t=eds[i].innerText||'';
    if(t.indexOf('违反公众平台协议')>=0) continue;
    if(t.length>best.length) best=t;
  }
  return best;
})()""", refresh_context=True) or ""
print("回读正文长度:", len(body), flush=True)
print("含查无实据:", "查无实据" in body, flush=True)
print("含跳转至:", "跳转至" in body, flush=True)
print("含暂无修改建议:", "暂无修改建议" in body, flush=True)
print("含公众号名片:", "公众号名片" in body, flush=True)
print("含新句:", "别把没有来源的数字当案例——" in body, flush=True)
print("开头:", body[:80], flush=True)

if body and "查无实据" not in body and "跳转至" not in body and "暂无修改建议" not in body and "公众号名片" not in body and "别把没有来源的数字当案例——" in body:
    sv = wp._click_by_text(cdp, "保存为草稿")
    print("保存:", sv, flush=True)
    time.sleep(3)
    print("SAVED_CLEAN", flush=True)
else:
    print("校验未过，不保存", flush=True)
print("DONE", flush=True)
