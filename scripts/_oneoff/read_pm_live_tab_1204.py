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
t = art[0]
print("URL:", t["url"], flush=True)
print("TITLE_TAB:", t.get("title"), flush=True)

cdp = wp.CDP(9222)
cdp.connect_target(t["id"])
body = cdp.eval("""(function(){
  var e=document.querySelector('#js_content')||document.querySelector('.rich_media_content');
  return e?(e.innerText||''):'';
})()""", refresh_context=True) or ""
title = cdp.eval("""(function(){var e=document.querySelector('#activity-name');return e?(e.innerText||'').trim():''})()""", refresh_context=True) or ""
print("TITLE:", title, flush=True)
print("BODY_LEN:", len(body), flush=True)
for w in ["跳转至", "暂无修改建议", "公众号名片", "查无实据", "别把没有来源的数字当案例", "品牌开始问"]:
    print("含["+w+"]:", w in body, flush=True)
print("开头:", body[:160], flush=True)
print("结尾:", body[-160:], flush=True)
# 保存正文供比对
open(ROOT+"/tmp/pm_live_body_1204.txt","w",encoding="utf-8").write(body)
print("DONE", flush=True)
