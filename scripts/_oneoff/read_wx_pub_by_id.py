import os,sys,time
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
os.environ["NO_PROXY"]="*"; os.environ["no_proxy"]="*"
import wechat_publish as wp
cdp=wp.CDP(9222)
_tid,tok=wp._connect_mp(cdp)
# 用已发表的 appmsg_id 尝试打开编辑页
for aid in ["2247485078"]:
    url=("https://mp.weixin.qq.com/cgi-bin/appmsg?t=media/appmsg_edit"
         "&action=edit&reprint_confirm=0&type=77&appmsgid=%s&token=%s&lang=zh_CN"%(aid,tok))
    tid=cdp.new_target(url)["id"]; cdp.connect_target(tid)
    time.sleep(6)
    ready=cdp.eval("(function(){return !!document.querySelector('#js_editor')})()",refresh_context=True)
    print("aid",aid,"editor_ready:",ready,flush=True)
    body=cdp.eval("(function(){var e=document.querySelector('#js_editor');return e?(e.innerText||''):''})()",refresh_context=True) or ""
    print("body_len:",len(body),flush=True)
    for w in ["跳转至","暂无修改建议","公众号名片","查无实据","品牌开始问"]:
        print(" ",w,":",w in body,flush=True)
    print("  开头:",body[:100],flush=True)
    cdp.close_target(tid)
print("DONE",flush=True)
