import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

URL = "https://mp.weixin.qq.com/s/Xfz39M6I-Tcs-d8wFxT0G"
cdp = wp.CDP(9222)
tid = cdp.new_target(URL)["id"]
cdp.connect_target(tid)
try:
    time.sleep(6)
    # 正文节点：微信文章页 #js_content
    body = cdp.eval("""(function(){
      var e=document.querySelector('#js_content')||document.querySelector('.rich_media_content');
      return e?(e.innerText||''):'';
    })()""", refresh_context=True) or ""
    title = cdp.eval("""(function(){var e=document.querySelector('#activity-name');return e?(e.innerText||'').trim():''})()""", refresh_context=True) or ""
    print("TITLE:", title, flush=True)
    print("BODY_LEN:", len(body), flush=True)
    for w in ["跳转至", "暂无修改建议", "公众号名片", "查无实据", "别把没有来源的数字当案例"]:
        print("含" + w + ":", w in body, flush=True)
    print("开头:", body[:120], flush=True)
    print("结尾:", body[-120:], flush=True)
finally:
    try: cdp.close_target(tid)
    except: pass
    print("DONE", flush=True)
