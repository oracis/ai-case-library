# -*- coding: utf-8 -*-
"""只读：头条作品管理页按标题关键词搜 backlinker-ai 是否已发布。"""
import sys, os, time, json
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
os.environ["no_proxy"]="127.0.0.1,localhost"; os.environ["CHROME_HEADED"]="1"
import wechat_publish as wp
import chrome_cdp_launch as cl
import toutiao_publish as tp
wp._autostart_chrome_if_needed(tp.CDP_PORT, profile=cl.PLAT_PROFILE)
cdp=wp.CDP(tp.CDP_PORT)

tid=None
for t in cdp.list_targets():
    if "/manage/content/all" in t.get("url",""):
        tid=t["id"]; break
if not tid:
    tid=cdp.new_target(tp.TT_WORKS)["id"]
cdp.connect_target(tid)
time.sleep(6)
cdp.send("Page.navigate",{"url":tp.TT_WORKS})
time.sleep(9)

# 聚焦搜索框（placeholder=搜索关键词）
focused = cdp.eval("""(function(){
  var i=[].slice.call(document.querySelectorAll('input'))
    .find(function(x){return (x.placeholder||'')==='搜索关键词';});
  if(!i) return 'no';
  i.focus(); i.select(); return 'ok';
})()""")
print("FOCUS:",focused)

# 用 insertText 直接插入中文（无需逐字 key 事件）
for ch in "外链":
    cdp.send("Input.insertText",{"text":ch})
    time.sleep(0.2)
time.sleep(1)
# 回车
cdp.send("Input.dispatchKeyEvent",{"type":"keyDown","key":"Enter","code":"Enter","windowsVirtualKeyCode":13,"nativeVirtualKeyCode":13})
cdp.send("Input.dispatchKeyEvent",{"type":"keyUp","key":"Enter","code":"Enter","windowsVirtualKeyCode":13,"nativeVirtualKeyCode":13})
time.sleep(7)

txt=cdp.eval("(document.body.innerText||'')") or ""
lines=[l.strip() for l in txt.split("\n") if l.strip()]
hits=[l for l in lines if "外链" in l or "Backlink" in l or "记者" in l or "编辑" in l]
print("HITS:",json.dumps(hits[:20],ensure_ascii=False))
print("已发布计数行:",[l for l in lines if "共 " in l and "条" in l][:3])
open(ROOT+"/out/tt_probe_backlinker.txt","w",encoding="utf-8").write(txt)
