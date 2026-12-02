# -*- coding: utf-8 -*-
"""独立只读回读：CSDN autocontent 公开页正文（浏览器内，绕过 curl 403）。"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from cdp_core import CDP          # noqa: E402

URL = "https://blog.csdn.net/sinat_32396037/article/details/171751368"
EXPECT = ["接口边界", "多格式", "迁移成本", "文档"]


def main():
    cdp = CDP(9224)
    tid = cdp.new_target(URL)["id"]
    cdp.connect_target(tid)
    import time
    time.sleep(5)
    text = cdp.eval("document.body.innerText", refresh_context=True) or ""
    print("公开页正文 %d 字" % len(text))
    miss = [w for w in EXPECT if w not in text]
    if miss:
        print("✗ 关键词未命中：%s" % miss)
        print("前 200 字：%r" % text[:200])
        return 2
    print("✓ 公开页正文关键词全命中：%s" % EXPECT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
