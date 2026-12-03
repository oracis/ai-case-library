# -*- coding: utf-8 -*-
"""原位修复已发表 OpenRA 正文里混入的 AI case 页脚（不重发、gid 不变）。

打开 ?pgc_id= 编辑页 → 全选删正文 → insertHTML 插入修正后的 article.html body
→ 点「发布文章」→ 独立回读校验错误页脚消失、正文仍在。
"""
import os
import sys
import time
import json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"

import wechat_publish as wp
import chrome_cdp_launch as cl
import toutiao_publish as tt

GID = "7714950791240434211"
BODY_SEL = ".ProseMirror[contenteditable='true']"
URL = "https://mp.toutiao.com/profile_v4/graphic/publish?pgc_id=" + GID


def read_body_html():
    full = open(os.path.join(ROOT, "out", "toutiao", "ext-ep-012-openra", "article.html"),
                encoding="utf-8").read()
    body = full.split("\n", 1)[1] if full.startswith("<h1>") else full
    assert "拆解海外" not in body, "本地正文仍含错误页脚，中止"
    assert "关于本栏目" not in body, "本地正文仍含关于本栏目，中止"
    return body


def open_editor(cdp):
    tid = cdp.new_target(URL)["id"]
    box = wp.CDP(tt.CDP_PORT)
    box.connect_target(tid)
    tt._check_login(box)
    for _ in range(30):
        time.sleep(1.5)
        n = box.eval("(function(){var e=document.querySelector(%s);return e?e.innerText.length:0;})()"
                     % json.dumps(BODY_SEL))
        if n and int(n) > 0:
            return box, tid
    raise RuntimeError("编辑器 45s 内没加载出正文区")


def main():
    body_html = read_body_html()
    print("本地修正正文 %d 字符（无错误页脚）" % len(body_html), flush=True)
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=tt.CDP_PORT, profile=cl.PLAT_PROFILE)
    cdp = wp.CDP(tt.CDP_PORT)

    box, tid = open_editor(cdp)
    before = box.eval("(function(){var e=document.querySelector(%s);return e?e.innerText:'';})()"
                      % json.dumps(BODY_SEL)) or ""
    print("线上正文 %d 字，含错误页脚=%s" % (len(before), "拆解海外" in before), flush=True)
    if "拆解海外" not in before:
        print("线上已无错误页脚，无需修复", flush=True)
        cdp.close_target(tid)
        return 0

    # 全选删正文 → 插入修正 HTML
    box.eval("(function(){var e=document.querySelector(%s);e.focus();"
             "document.execCommand('selectAll');document.execCommand('delete');return 'ok';})()"
             % json.dumps(BODY_SEL))
    time.sleep(1)
    box.send("Runtime.evaluate", {
        "expression": "document.execCommand('insertHTML', false, %s)"
                      % json.dumps(body_html, ensure_ascii=False),
        "returnByValue": True})
    time.sleep(2)
    after = box.eval("(function(){var e=document.querySelector(%s);return e?e.innerText:'';})()"
                     % json.dumps(BODY_SEL)) or ""
    print("替换后正文 %d 字，含错误页脚=%s" % (len(after), "拆解海外" in after), flush=True)
    if "拆解海外" in after or len(after) < 1500:
        print("✗ 替换未生效，不点发布", flush=True)
        cdp.close_target(tid)
        return 2

    # 点发布（复用 retitle 成功那套：真鼠标点 + 二次确认）
    pos = tt._button_pos(box, "发布")
    print("发布按钮位置：%s" % pos, flush=True)
    if not pos:
        print("✗ 找不到发布按钮", flush=True)
        cdp.close_target(tid)
        return 2
    tt._click_pos(box, pos)
    time.sleep(6)
    for label in ("确定", "确认发布", "发布"):
        p2 = tt._button_pos(box, label)
        if p2:
            print("二次确认：%s" % label, flush=True)
            tt._click_pos(box, p2)
            time.sleep(4)
            break
    time.sleep(5)
    cdp.close_target(tid)

    # 独立回读：重开编辑页确认错误页脚消失
    box2, tid2 = open_editor(cdp)
    final = box2.eval("(function(){var e=document.querySelector(%s);return e?e.innerText:'';})()"
                      % json.dumps(BODY_SEL)) or ""
    print("回读正文 %d 字，含错误页脚=%s" % (len(final), "拆解海外" in final), flush=True)
    print("尾部：%s" % final[-100:].replace("\n", " | "), flush=True)
    cdp.close_target(tid2)
    ok = "拆解海外" not in final and "关于本栏目" not in final and len(final) > 1500
    print("FIX_OK=%s" % ok, flush=True)
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
