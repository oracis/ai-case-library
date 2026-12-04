import os, sys, time, json
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
print("TOKEN:", tok, flush=True)
body = wp.read_draft_body(cdp, tok, "100001441",
                          expect_title="品牌开始问",
                          timeout=60)
body = body or ""
print("BODY_LEN:", len(body), flush=True)
poll = ["跳转至", "暂无修改建议", "公众号名片", "正文不能有违反", "清除引用格式",
        "转换为公众号名片", "12px", "14px", "裁剪", "左对齐", "最近使用颜色"]
print("=== 污染串命中 ===", flush=True)
for w in poll:
    print("  [%s]: %s" % (w, w in body), flush=True)
print("=== 关键内容命中 ===", flush=True)
for w in ["低价档做入口", "能不能搬回国内", "一个人能不能做", "我的判断", "万物解释者"]:
    print("  [%s]: %s" % (w, w in body), flush=True)
print("开头:", repr(body[:120]), flush=True)
print("结尾:", repr(body[-120:]), flush=True)
print("DONE", flush=True)
