#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云重复稿 2777761 删除后：db + manifest 台账降级 deleted。

- db: platform_posts id=8019 (case=gojiberryai, tencentcloud, remote=2777761)
      state published → deleted，note 追加删除说明（保留 remote_id/url/published_at
      作历史证据，不编造、不清除）。
- manifest: data/publish_manifest.json 的 gojiberryai.tencentcloud 块
      "state": "published" → "deleted"，error 字段追加说明（文本级精确替换，
      绝不 json.dump 整本重写 —— 见 #22）。

新稿 2807328 (case=gojiberryai-v2) 只记在 db、不在 manifest，保持不动。
"""
import json
import sqlite3
import sys

ROOT = __file__.rsplit("scripts", 1)[0].rstrip("\\/")
DB = ROOT + "/data/ledger.db"
MAN = ROOT + "/data/publish_manifest.json"
OLD = "2777761"
NOTE = (" [2026-12-14 重复稿删除] 与新稿 2807328(gojiberryai-v2) 标题逐字相同、"
        "同作者，判真重复；按 OpenTTD 先例保留新稿、删旧稿。平台侧 "
        "delete-content forever:0 进回收站，双回读：全部 53→52、已发布 49→48、"
        "旧稿从所有视图消失、新稿仍在已发布。state published→deleted，"
        "remote_id/url/published_at 保留作历史证据。")


def fix_db():
    c = sqlite3.connect(DB)
    row = list(c.execute(
        "select id,case_id,state,remote_id,note from platform_posts where id=8019"))
    assert len(row) == 1, row
    rid, case, state, remote, note = row[0]
    assert case == "gojiberryai" and remote == OLD, row[0]
    if state == "deleted":
        print("  [db] id=8019 已是 deleted，跳过")
        return
    assert state == "published", state
    c.execute("update platform_posts set state='deleted', note=? where id=8019",
              (str(note or "") + NOTE,))
    c.commit()
    after = list(c.execute("select state from platform_posts where id=8019"))[0][0]
    print("  [db] id=8019 published → %s" % after)
    c.close()


def fix_manifest():
    raw = open(MAN, encoding="utf-8").read()
    lines = raw.split("\n")
    # 定位 gojiberryai 块（不是 gojiberryai-v2）
    start = None
    for i, l in enumerate(lines):
        if '"gojiberryai": {' in l:
            start = i
            break
    assert start is not None, "找不到 gojiberryai 块"
    # 在该块范围内找 tencentcloud 的 "state": "published"
    end = next((j for j in range(start + 1, len(lines))
                if lines[j].strip() in ('},', '}') and j > start + 60), len(lines))
    # 更稳妥：在 start 之后 200 行内，找含 2777761 的块
    tcs = next(j for j in range(start, min(start + 200, len(lines)))
               if '"tencentcloud": {' in lines[j])
    st_i = next(j for j in range(tcs, tcs + 15)
                if '"state": "published"' in lines[j])
    assert lines[st_i].strip() == '"state": "published",', repr(lines[st_i])
    lines[st_i] = lines[st_i].replace('"published"', '"deleted"')
    # error 字段末尾追加（在值字符串闭合前插 note；error 原文以 。" 结尾）
    ei = next(j for j in range(tcs, tcs + 15) if '"error":' in lines[j])
    assert lines[ei].rstrip().endswith('",'), repr(lines[ei][-30:])
    lines[ei] = lines[ei].rstrip()[:-2] + NOTE + '",'
    out = "\n".join(lines)
    # 行尾风格保持：原文件是什么就是什么（用 newline="" 写，不引入 CRLF）
    with open(MAN, "w", encoding="utf-8", newline="") as f:
        f.write(out)
    print("  [manifest] gojiberryai.tencentcloud state → deleted, error 追加说明")
    # 合法性校验
    json.loads(open(MAN, encoding="utf-8").read())


if __name__ == "__main__":
    fix_db()
    fix_manifest()
    print("完成")
