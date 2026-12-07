import json, subprocess

cur = json.load(open('data/wechat_published.json', encoding='utf-8'))
head_raw = subprocess.run(['git', 'show', 'HEAD:data/wechat_published.json'],
                          capture_output=True, text=True, encoding='utf-8').stdout
head = json.loads(head_raw)

print('HEAD 键数:', len(head), '| 当前键数:', len(cur))
lost = set(head) - set(cur)
added = set(cur) - set(head)
print('丢失的键:', sorted(lost))
print('新增的键:', sorted(added))
changed = []
for k in set(head) & set(cur):
    if head[k] != cur[k]:
        # 找出哪些字段变了
        h, c = head[k], cur[k]
        diffs = {}
        for fk in set(h) | set(c):
            if h.get(fk) != c.get(fk):
                diffs[fk] = (h.get(fk), c.get(fk))
        changed.append((k, diffs))
print('内容变化的键数:', len(changed))
for k, diffs in sorted(changed):
    print('  ---', k)
    for fk, (a, b) in diffs.items():
        print('     ', fk, ':', repr(a)[:80], '=>', repr(b)[:80])
