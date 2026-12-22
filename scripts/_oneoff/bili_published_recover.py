"""改 B站【已发表】图文封面（稳定名复用）。

复用 bili_edit_published 的 build_edit_arg + edit_opus：
  upcover 上传新封面 → 从 article/view 构建 arg → 只替换 article.cover
  → edit/opus 提交 → 回读 article/view 确认封面 URL 变了。

正文/标题/其它字段全原样回传，不改动。
用法:
  python -X utf8 scripts/_oneoff/bili_published_recover.py <aid> <cover.png> --port 9223 [--dry]
"""
import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import bili_draft_api as ba
import bili_edit_published as bep
import wechat_publish as wp


def cover_url_sha(url):
    """从 B站封面 URL 末段取文件 sha（去掉扩展名/查询串）。"""
    return str(url or "").split("?")[0].split("/")[-1].split(".")[0]


def cover_first_url(cover):
    """从 article.cover 列表取第一张图的 URL（空/非 dict 安全返回空串）。"""
    if cover and isinstance(cover[0], dict):
        return cover[0].get("url") or ""
    return ""


def cover_swapped(old_cover, new_url, live_cover):
    """封面回读判据：线上 sha 命中新图且不同于旧图，才算已换。"""
    sha_new = cover_url_sha(new_url)
    sha_old = cover_url_sha(cover_first_url(old_cover))
    sha_live = cover_url_sha(cover_first_url(live_cover))
    return bool(sha_new) and sha_live == sha_new and sha_live != sha_old


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("aid")
    ap.add_argument("cover")
    ap.add_argument("--port", type=int, default=9223)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    if not os.path.isfile(a.cover):
        raise SystemExit("封面不存在: %s" % a.cover)
    if os.path.getsize(a.cover) > 5 * 1024 * 1024:
        raise SystemExit("封面超 5MB: %d" % os.path.getsize(a.cover))

    cdp = wp.CDP(a.port)
    ba._member_tab(cdp)
    view = bep.article_view(cdp, a.aid)
    art = (view.get("opus") or {}).get("article") or {}
    old_cover = art.get("cover") or []
    print("aid=%s editable=%s edit_times=%s" % (
        a.aid, view.get("editable"), view.get("edit_times")))
    print("旧封面: %s" % json.dumps(old_cover, ensure_ascii=False)[:200])

    if a.dry:
        print("[dry] 不上传、不提交")
        return

    new_url = ba.upload_cover(cdp, a.cover)
    print("新封面上传: %s" % new_url)
    try:
        mid = ba.my_mid(cdp)
    except Exception:  # noqa: BLE001
        mid = 0
    arg = bep.build_edit_arg(view, mid=mid)
    arg["opus_req"]["opus"]["article"]["cover"] = [{"url": new_url}]
    print("提交 edit/opus ...")
    r = bep.edit_opus(cdp, arg)
    print("resp: %s" % json.dumps(r, ensure_ascii=False)[:300])
    if r.get("code") != 0:
        raise SystemExit("edit/opus 失败")

    # 回读确认（封面 URL 的 sha 变化）
    v2 = bep.article_view(cdp, a.aid)
    c2 = ((v2.get("opus") or {}).get("article") or {}).get("cover") or []
    print("回读新封面: %s" % json.dumps(c2, ensure_ascii=False)[:200])
    sha_new = cover_url_sha(new_url)
    sha_old = cover_url_sha(cover_first_url(old_cover))
    sha_live = cover_url_sha(cover_first_url(c2))
    if cover_swapped(old_cover, new_url, c2):
        print("✅ 封面已换（sha 命中新图，且不同于旧图）")
    else:
        print("⚠ 封面回读未命中预期：live=%s new=%s old=%s（可能进审核，稍后复核）"
              % (sha_live, sha_new, sha_old))


if __name__ == "__main__":
    main()
