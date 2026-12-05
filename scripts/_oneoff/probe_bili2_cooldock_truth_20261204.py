# -*- coding: utf-8 -*-
"""只读取真值：cooldock 在 B站二号的真实 aid / 标题 / 发布时间 / 正文字数。

补账要用平台真值，不许用 now() 冒充发布时间（红线：published_at 以平台为准）。

用法::

    python scripts/_launch_cdp.py --port 9224 --name bili2 \
      && python -X utf8 scripts/_oneoff/probe_bili2_cooldock_truth_20261204.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
          "all_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)

import wechat_publish as wp            # noqa: E402
import bili_draft_api as ba            # noqa: E402
import bili_edit_published as bep      # noqa: E402

AID = 54216166


def main():
    profile = os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile")
    wp.ensure_no_proxy_for_localhost()
    wp._autostart_chrome_if_needed(port=9224, profile=profile)
    cdp = wp.CDP(9224)
    ba._bili_tab(cdp)

    print("=== 列表项全字段（找 publish_time / ctime）===", flush=True)
    arts = ba.list_published_articles(cdp) or []
    for a in arts:
        if a.get("id") == AID:
            print(json.dumps(a, ensure_ascii=False, indent=1)[:1500], flush=True)
            break
    else:
        print("  列表里没找到 aid=%s" % AID, flush=True)

    print("\n=== article/view 关键字段 ===", flush=True)
    av = bep.article_view(cdp, AID)
    print("  keys: %s" % sorted(av.keys()), flush=True)
    for k in ("title", "publish_time", "ctime", "mtime", "pub_time",
              "edit_times", "dyn_id_str", "state", "words"):
        if k in av:
            print("  %-12s = %r" % (k, av.get(k)), flush=True)
    body = av.get("content") or ""
    print("  正文长度 = %d" % len(body), flush=True)

    print("\n=== 本地稿件标题（对照，确认接口是否截断）===", flush=True)
    p = os.path.join(HERE, "..", "drafts", "deep", "cooldock-bili2.md")
    p = os.path.normpath(p)
    with open(p, encoding="utf-8") as f:
        first = f.readline().strip()
    print("  md h1: %s（%d 字）" % (first.lstrip("# ").strip(),
                                  len(first.lstrip("# ").strip())), flush=True)
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
