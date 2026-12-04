import os, sys, time, json, urllib.request
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

URL = "https://mp.weixin.qq.com/s/Nu2K0uYU9c0XIFUOeKNoVg"
cdp = wp.CDP(9222)
tid = cdp.new_target(URL)["id"]
cdp.connect_target(tid)
try:
    # 等渲染
    body = ""
    for _ in range(12):
        time.sleep(2)
        body = cdp.eval("""(function(){
          var e=document.querySelector('#js_content')||document.querySelector('.rich_media_content');
          return e?(e.innerText||''):'';
        })()""", refresh_context=True) or ""
        if len(body) > 200:
            break
    title = cdp.eval("""(function(){var e=document.querySelector('#activity-name');return e?(e.innerText||'').trim():''})()""", refresh_context=True) or ""
    print("TITLE:", title, flush=True)
    print("BODY_LEN:", len(body), flush=True)
    print("=== 污染串（读者态）===", flush=True)
    for w in ["跳转至", "暂无修改建议", "公众号名片", "正文不能有违反", "清除引用格式", "12px", "最近使用颜色", "裁剪"]:
        print("  [%s]: %s" % (w, w in body), flush=True)
    print("=== 正文主体 ===", flush=True)
    for w in ["低价档做入口", "能不能搬回国内", "我的判断", "63.4"]:
        print("  [%s]: %s" % (w, w in body), flush=True)
    print("开头:", repr(body[:100]), flush=True)
    print("结尾:", repr(body[-100:]), flush=True)
    open(ROOT + "/tmp/pm_new_public_1204.txt", "w", encoding="utf-8").write(body)
finally:
    try: cdp.close_target(tid)
    except: pass
    print("DONE", flush=True)
