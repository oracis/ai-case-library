# -*- coding: utf-8 -*-
"""独立只读回读：小红书 GrowingUpVideo 已发表在笔记管理页按标题命中。"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import xhs_publish as xp             # noqa: E402

TITLE = "GrowingUpVideo：照片变电影"


def main():
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
              "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)
    import chrome_cdp_launch as _L
    import wechat_publish as _wp
    _wp._autostart_chrome_if_needed(xp.PUB_PORT, profile=_L.PLAT_PROFILE)
    sub = xp._draft_cdp()
    ok = xp._readback_published(sub, TITLE, timeout=40)
    print("笔记管理页按标题回读《%s》：%s" % (TITLE, "命中 ✓" if ok else "未命中 ✗"))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
