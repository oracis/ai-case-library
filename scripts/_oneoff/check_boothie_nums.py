# -*- coding: utf-8 -*-
"""对比 Boothie 改写前后正文里的关键数字，确认 tt_compliance 未误伤数字。"""
import re
from collections import Counter

OLD = 'tmp/boothie_backup_20261205/article.html'
NEW = 'out/toutiao/boothie-ai-photo-editor/article.html'


def key_nums(path):
    s = open(path, encoding='utf-8').read()
    # 金额（含 $）、百分比、千分位整数、纯整数
    return Counter(re.findall(r'\$\s?[\d,]+(?:\.\d+)?|[\d,]+(?:\.\d+)?%|\b\d[\d,]*\b', s))


a, b = key_nums(OLD), key_nums(NEW)
print('=== 改写前 ===', dict(a))
print('=== 改写后 ===', dict(b))
lost = a - b
extra = b - a
print('=== 消失的数字 ===', dict(lost) if lost else '无')
print('=== 新增的数字 ===', dict(extra) if extra else '无')

# 关键指标单独断言
for token in ['$46,093', '1879', '1,879', '-9.1%', '$1,500,000', '3.02x', '501']:
    old_hit = token in open(OLD, encoding='utf-8').read()
    new_hit = token in open(NEW, encoding='utf-8').read()
    print(' ', token, 'old=', old_hit, 'new=', new_hit)
