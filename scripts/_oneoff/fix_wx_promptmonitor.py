import os, sys, time
ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
os.environ["NO_PROXY"] = "*"; os.environ["no_proxy"] = "*"
import wechat_publish as wp

OLD = "别把没有来源的数字当案例（这次的 $85,000 成交说法就查无实据）——行业传闻最容易污染判断。"
NEW = "别把没有来源的数字当案例——行业传闻最容易污染判断。"
BACKUP = ROOT + "/tmp/wx_draft_backup_100000259_1204.html"

cdp = wp.CDP(9222)
_tid, tok = wp._connect_mp(cdp)
tid = wp._open_draft_editor(cdp, "100000259", tok, timeout=30, strict=True)
try:
    html = cdp.eval("(function(){var e=document.querySelector('#js_editor');return e?e.innerHTML:''})()", refresh_context=True) or ""
    print("原 HTML 长度:", len(html), flush=True)
    if OLD not in html:
        print("未找到目标句，中止（不改动）", flush=True)
        raise SystemExit(2)
    with open(BACKUP, "w", encoding="utf-8") as f:
        f.write(html)
    print("已备份原 HTML 到", BACKUP, flush=True)
    new_html = html.replace(OLD, NEW, 1)
    print("替换后长度:", len(new_html), flush=True)
    r = wp._set_body(cdp, new_html, min_len=500)
    print("写正文:", r, flush=True)
    time.sleep(2)
    cur = cdp.eval("(function(){var e=document.querySelector('#js_editor');return e?(e.innerText||''):''})()", refresh_context=True) or ""
    print("改后含查无实据:", "查无实据" in cur, flush=True)
    print("改后含新句:", "别把没有来源的数字当案例——" in cur, flush=True)
    if "查无实据" not in cur and "别把没有来源的数字当案例——" in cur:
        sv = wp._click_by_text(cdp, "保存为草稿")
        print("保存:", sv, flush=True)
        time.sleep(3)
        print("SAVED", flush=True)
    else:
        print("校验未过，不保存", flush=True)
finally:
    try: cdp.close_target(tid)
    except: pass
    print("DONE", flush=True)
