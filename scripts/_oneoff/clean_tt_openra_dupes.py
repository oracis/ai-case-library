# -*- coding: utf-8 -*-
"""只读清单 → 删 3 条头条草稿（2 条旧 OpenRA + 1 条探针稿），删后逐条 API 核对。

用户 12-03 明确裁定：测试稿删除、重复稿删除（只留最新 gid=7714950791240434211）。
保留稿的正文后续用 cover --api 补封面。
"""
import os
import sys
import json
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
os.environ["CHROME_HEADED"] = "1"

import wechat_publish as wp
import chrome_cdp_launch as cl
import toutiao_publish as tt

# 要删的：2 条旧 OpenRA 重复 + 1 条探针稿；保留最新那条
DELETE = {
    "7714947051234116130": "OpenRA 旧重复(15分钟前)",
    "7714945612874023459": "OpenRA 旧重复(20分钟前)",
    "7714950728862777856": "__probe_tok0__ 测试稿",
}
KEEP = "7714950791240434211"  # 最新 OpenRA（正文已重建）


def main():
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=tt.CDP_PORT, profile=cl.PLAT_PROFILE)
    cdp, _ = tt._open(tt.TT_HOME, wait=5)

    before = tt.fetch_draft_api_raw(cdp) or []
    before_gids = {str(x.get("gid")) for x in before}
    print("删前草稿 %d 条" % len(before), flush=True)
    for gid, why in DELETE.items():
        print("  待删 %s ← %s（在箱=%s）" % (gid, why, gid in before_gids), flush=True)
    print("  保留 %s" % KEEP, flush=True)

    # 安全闸：目标必须都在箱里、保留稿也必须在箱里，否则中止
    missing = [g for g in DELETE if g not in before_gids]
    if missing:
        print("✗ 目标不在草稿箱，中止：%s" % missing, flush=True)
        return 1
    if KEEP not in before_gids:
        print("✗ 保留稿不在草稿箱，中止", flush=True)
        return 1

    # 逐条删 + 核对
    for gid, why in DELETE.items():
        st = tt.delete_draft_api(cdp, gid, draft_type=2)
        print("  删 %s：%s" % (why, st), flush=True)
        time.sleep(1)

    # 最终核对
    time.sleep(2)
    after = tt.fetch_draft_api_raw(cdp) or []
    after_gids = {str(x.get("gid")) for x in after}
    gone = [g for g in DELETE if g not in after_gids]
    still = [g for g in DELETE if g in after_gids]
    keep_ok = KEEP in after_gids
    print("删后草稿 %d 条" % len(after), flush=True)
    print("已消失 %d/%d，仍存在 %s" % (len(gone), len(DELETE), still), flush=True)
    print("保留稿仍在=%s" % keep_ok, flush=True)
    ok = not still and keep_ok and len(after) == len(before) - len(DELETE)
    print("CLEAN_OK=%s" % ok, flush=True)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
