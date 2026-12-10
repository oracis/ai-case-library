# -*- coding: utf-8 -*-
"""修复 CHANGELOG #327 追加小节里被 shell 反引号命令替换吞掉的命令名。"""
import sys

sys.path.insert(0, "D:/ai-case-library/scripts")
from atomicio import write_text

p = "D:/ai-case-library/docs/CHANGELOG.md"
s = open(p, encoding="utf-8", newline="").read()
BT = chr(96)  # 反引号

fixes = [
    ("走  已发布编辑通道", "走 " + BT + "/graphic/publish?from=edit" + BT + " 已发布编辑通道"),
    ("按 #514 实战  接口层不拦", "按 #514 实战 " + BT + "edit/opus" + BT + " 接口层不拦"),
    ("中文摘要走  官方通道", "中文摘要走 " + BT + "wechat_set_digest" + BT + " 官方通道"),
    ("8 个新  改稿脚本入库", "8 个新 " + BT + "_oneoff" + BT + " 改稿脚本入库"),
]
for old, new in fixes:
    n = s.count(old)
    print("fix", repr(old), "命中", n)
    assert n == 1, old
    s = s.replace(old, new)
write_text(p, s, newline="")
print("done")
