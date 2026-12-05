# -*- coding: utf-8 -*-
"""独立双回读：头条 Boothie 已发表列表命中 + 草稿箱移出。只读，不写盘。"""
import sys
import os
sys.path.insert(0, os.path.join(os.getcwd(), 'scripts'))
import wechat_publish as wp  # CDP
import toutiao_publish as tp

port = 9223
cdp = wp.CDP(port)
try:
    # 回读1：已发表列表（最多 3 页）按标题/gid 命中
    arts = tp.fetch_published_articles(cdp, max_page=3)
    print('已发表列表读到 %d 条' % len(arts))
    hit = [a for a in arts
           if 'boothie' in (a.get('title') or '').lower()
           or str(a.get('gid')) == '7696901580452348454']
    for a in hit:
        print('  命中: title=%r gid=%s' % (a.get('title'), a.get('gid')))
    print('回读1 已发表命中:', bool(hit))

    # 回读2：草稿箱 API 是否还有 Boothie
    raw = tp.fetch_draft_api_raw(cdp)
    if raw is None:
        print('草稿箱 API 读取失败（不作证据）')
    else:
        still = [x for x in raw if 'boothie' in str(x.get('title') or '').lower()
                 or str(x.get('gid')) == '7696901580452348454']
        print('草稿箱读到 %d 条, Boothie 残留 %d 条' % (len(raw), len(still)))
        print('回读2 草稿箱已移出:', not still)
finally:
    try:
        cdp.close()
    except Exception:
        pass
