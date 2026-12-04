import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

cdp = wp.CDP(9222)
# 新开后台首页 tab（只读导航，不改内容）
tid = cdp.new_target("https://mp.weixin.qq.com/")["id"]
cdp.connect_target(tid)
for i in range(12):
    time.sleep(2)
    tok = wp._get_token(cdp)
    st = cdp.eval("""(function(){return JSON.stringify({
      url: location.href,
      title: document.title,
      hasLoginBtn: !!document.querySelector('#jumpUrl'),
      bodyHead: (document.body.innerText||'').slice(0,120)
    })})()""", refresh_context=True)
    print("try%d tok=%s st=%s" % (i, tok, st), flush=True)
    if tok and tok != "NO_TOKEN":
        break
print("DONE", flush=True)
