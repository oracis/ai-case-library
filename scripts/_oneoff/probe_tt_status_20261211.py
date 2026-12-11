# -*- coding: utf-8 -*-
"""只读：头条作品管理页逐个状态筛选，查 backlinker 标题是否在任意状态。"""
import sys, os, time, json
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
for k in ("http_proxy","https_proxy","HTTP_PROXY","HTTPS_PROXY","all_proxy","ALL_PROXY"): os.environ.pop(k,None)
os.environ["no_proxy"]="127.0.0.1,localhost"; os.environ["CHROME_HEADED"]="1"
import wechat_publish as wp, chrome_cdp_launch as cl, toutiao_publish as tp
wp._autostart_chrome_if_needed(tp.CDP_PORT, profile=cl.PLAT_PROFILE)
cdp=wp.CDP(tp.CDP_PORT)
tid=None
for t in cdp.list_targets():
    if "/manage/content/all" in t.get("url",""): tid=t["id"]; break
if not tid: tid=cdp.new_target(tp.TT_WORKS)["id"]
cdp.connect_target(tid)
time.sleep(5); cdp.send("Page.navigate",{"url":tp.TT_WORKS}); time.sleep(9)

# 清空搜索框，然后逐个状态标签点击
cdp.eval("""(function(){
  var i=[].slice.call(document.querySelectorAll('input')).find(function(x){return (x.placeholder||'')==='搜索关键词';});
  if(i){i.focus();i.select();}
})()""")
cdp.send("Input.dispatchKeyEvent",{"type":"keyDown","key":"Backspace","windowsVirtualKeyCode":8})
cdp.send("Input.dispatchKeyEvent",{"type":"keyUp","key":"Backspace","windowsVirtualKeyCode":8})
time.sleep(1)

for label in ["已发布","审核中","未通过","仅我可见"]:
    r=cdp.eval("""(function(l){
      var els=[].slice.call(document.querySelectorAll('span,div,a,li'))
        .filter(function(e){return (e.innerText||'').trim()===l && e.children.length===0;});
      if(!els.length) return 'no-tab';
      els[0].click(); return 'clicked';
    })("""+json.dumps(label))
    time.sleep(4)
    txt=cdp.eval("(document.body.innerText||'')") or ""
    cnt=[x for x in txt.split("\n") if "共 " in x and "条" in x]
    hit="Backlink" in txt or "外链" in txt
    print(label, "|", r, "|", cnt[:1], "| 含Backlink/外链:", hit)
    if hit:
        print("  lines:",[l.strip() for l in txt.split("\n") if "Backlink" in l or "外链" in l][:5])
