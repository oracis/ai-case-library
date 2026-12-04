import os,sys
ROOT="D:/ai-case-library"; sys.path.insert(0,ROOT+"/scripts")
os.environ["NO_PROXY"]="*"; os.environ["no_proxy"]="*"
import wechat_publish as wp, fifo_content_gate as FCG
cdp=wp.CDP(9222)
_tid,tok=wp._connect_mp(cdp)
body=wp.read_draft_body(cdp,tok,"100000259",expect_title="品牌开始问",timeout=45)
v=FCG.guard("wechat","promptmonitor-io","品牌开始问「AI 回答里提不提我」，于是有了这门生意",text=body,text_src="platform:appmsg_edit")
print("GATE_OK:",v["ok"],flush=True)
print("detail:",str(v)[:400],flush=True)
