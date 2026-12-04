# -*- coding: utf-8 -*-
"""公开页第二路回读：opus 页正文（article/view 之外的独立证据）。"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
          "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
import time

import wechat_publish as wp            # noqa: E402

URL = "https://www.bilibili.com/opus/1277769770045800465"


def main():
    profile = os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile")
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=9224, profile=profile)
    cdp = wp.CDP(9224)
    t = cdp.new_target(URL)              # 返回 {"id","targetId"}，不是裸字符串
    tid = t["id"] if isinstance(t, dict) else t
    if not cdp.connect_target(tid):
        raise SystemExit("连不上新标签页 %s" % tid)
    time.sleep(8)
    txt = cdp.eval("(function(){return (document.body.innerText||'')})()",
                   refresh_context=True) or ""
    print("URL:", cdp.eval("location.href", refresh_context=True))
    print("页面文本长度:", len(txt))
    for w in ("Cooldock", "程序坞", "数据时点", "订阅"):
        print("  %-10s %s" % (w, w in txt))
    print("--- 开头 200 字 ---")
    print(txt[:200].replace("\n", " | "))
    return 0


if __name__ == "__main__":
    sys.exit(main())
