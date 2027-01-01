# -*- coding: utf-8 -*-
"""2026-12-05 用户裁定：补头条/B站发布镜像 + 清 B站 5 条残留草稿 ID。
只增删目标条目，其余原样；写盘 newline=''，不经过 detect。
"""
import json
import datetime

STAMP = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')


def load(path):
    with open(path, 'r', encoding='utf-8', newline='') as f:
        return json.load(f)


def save(path, data, indent):
    out = json.dumps(data, ensure_ascii=False, indent=indent)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(out)


# 1) 头条补 OpenRA 镜像（db id=8207 remote_id=7714950791240434211）
p = 'data/toutiao_published.json'
d = load(p)
assert not any(str(x.get('gid')) == '7714950791240434211' for x in d), 'OpenRA 镜像已存在，拒绝重复补'
d.append({
    'id': 'ext-ep-012-openra',
    'at': '2026-12-03 14:12',
    'gid': '7714950791240434211',
    'verified_at': STAMP,
    'evidence': 'health_backfill',
    'note': '｜12-05 P1对账补镜像: db platform_posts(ext-ep-012-openra/toutiao) 已 published、remote_id 一致，线上文章 id=7714950791240434211；JSON 镜像漏写，按用户裁定补登',
})
save(p, d, 2)
print('toutiao_published.json +1 OpenRA ->', len(d))

# 2) B站补 Genius AI 发布镜像（db id=4700 remote_id=54216067）
p = 'data/bili_published.json'
d = load(p)
assert not any(str(x.get('article_id')) == '54216067' for x in d), 'Genius AI 镜像已存在，拒绝重复补'
d.append({
    'id': 'genius-ai',
    'at': '2026-12-04 07:42',
    'article_id': '54216067',
    'title': 'Genius AI：给美发店做预约、收银、发短信的一体化后台',
    'verified_at': STAMP,
    'evidence': 'space-article-list',
    'note': '｜12-05 P1对账补镜像: db platform_posts(genius-ai/bilibili) 已 published、remote_id 同为此 id（12-04 真发那篇）；独立回读空间列表命中 id=54216067，JSON 镜像漏写，按用户裁定补登',
})
save(p, d, 2)
print('bili_published.json +1 Genius AI ->', len(d))

# 3) B站清 5 条发后残留草稿 ID（这 5 case 在 db 均 published；4 个已有发布镜像，genius-ai 上一步已补）
p = 'data/bili_drafts.json'
d = load(p)
TARGET_IDS = {'startclaw', 'coral', 'lancer-app', 'aeo-engine', 'genius-ai'}
TARGET_AIDS = {'342426', '342398', '342408', '342370', '342400'}
before = len(d)
kept = [x for x in d if not (x.get('id') in TARGET_IDS or str(x.get('article_id')) in TARGET_AIDS)]
removed = before - len(kept)
assert removed == 5, '预期清 5 条草稿，实际 %d 条，拒绝写盘' % removed
save(p, kept, 1)
print('bili_drafts.json -5 stale drafts ->', len(kept))

print('DONE')
