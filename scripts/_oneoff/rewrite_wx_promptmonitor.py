import os, sys, time, re
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

SRC = ROOT + "/out/articles/promptmonitor-io.html"
OLD = "别把没有来源的数字当案例（这次的 $85,000 成交说法就查无实据）——行业传闻最容易污染判断。"
NEW = "别把没有来源的数字当案例——行业传闻最容易污染判断。"

# 1. 从本地干净产物构造正文 HTML：去注释、去 h1（标题是单独字段）、替换问题句
html = open(SRC, encoding="utf-8").read()
html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
html = html.replace(OLD, NEW, 1)
# 去掉 h1 标题节点（编辑器标题字段单独存在，正文里不该重复）
html = re.sub(r"<h1[^>]*>.*?</h1>", "", html, flags=re.S)
# section 外壳保留（内联样式），也可只取内部；保留 section 以维持字体样式
assert "查无实据" not in html, "问题句未替换"
assert "跳转至" not in html and "暂无修改建议" not in html, "源 HTML 含 UI 污染"
print("干净正文 HTML 长度:", len(html), flush=True)

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
tid = wp._open_draft_editor(cdp, "100000259", tok, timeout=30, strict=True)
try:
    # 2. 备份当前（被污染的）编辑器 HTML 作证据
    dirty = cdp.eval("(function(){var e=document.querySelector('#js_editor');return e?e.innerHTML:''})()", refresh_context=True) or ""
    open(ROOT + "/tmp/wx_draft_backup_100000259_POLLUTED_1204.html", "w", encoding="utf-8").write(dirty)
    print("已备份污染态 HTML:", len(dirty), flush=True)

    # 3. 用官方 API 整篇写回干净正文
    r = wp._set_body(cdp, html, min_len=500)
    print("写正文:", r, flush=True)
    time.sleep(2)

    # 4. 回读：用 read_draft_body 拿真正文（过滤 UI），验证干净
    body = wp.read_draft_body(cdp, tok, "100000259", expect_title="品牌开始问", timeout=45)
    print("回读正文长度:", len(body or ""), flush=True)
    print("含查无实据:", "查无实据" in (body or ""), flush=True)
    print("含跳转至:", "跳转至" in (body or ""), flush=True)
    print("含暂无修改建议:", "暂无修改建议" in (body or ""), flush=True)
    print("含公众号名片:", "公众号名片" in (body or ""), flush=True)
    print("含新句:", "别把没有来源的数字当案例——" in (body or ""), flush=True)
    print("正文开头:", (body or "")[:80], flush=True)

    # 5. 形态闸判定
    import fifo_content_gate as FCG
    v = FCG.guard("wechat", "promptmonitor-io", "品牌开始问「AI 回答里提不提我」，于是有了这门生意",
                  text=body, text_src="platform:appmsg_edit")
    print("GATE_OK:", v["ok"], "blocks:", len(v.get("blocks", [])), flush=True)

    # 6. 全部干净才保存
    clean = (body and "查无实据" not in body and "跳转至" not in body
             and "暂无修改建议" not in body and "公众号名片" not in body
             and "别把没有来源的数字当案例——" in body and v["ok"])
    if clean:
        sv = wp._click_by_text(cdp, "保存为草稿")
        print("保存:", sv, flush=True)
        time.sleep(3)
        print("SAVED_CLEAN", flush=True)
    else:
        print("校验未过，不保存", flush=True)
finally:
    try: cdp.close_target(tid)
    except: pass
    print("DONE", flush=True)
