#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一入口样板：`ROOT` / `SCRIPTS` / `DATA` 三个路径常量 + sys.path 引导。

为什么要有它（2026-12-14，P1-1）
--------------------------------
`scripts/` 下 200+ 个脚本各自重写同一段入口样板：

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(ROOT, "scripts"))

写法一多就分叉出三种口径（`__file__` 上跳两层 / 先 `HERE` 再 `dirname` /
`Path(__file__).resolve().parents[1]`），还有人图省事写死 `D:/ai-case-library`、
`/c/...` 这类字面量 —— Git Bash 的 `/c/` 进 Windows Python 就是「不存在的路径」，
`isfile` 静默 False、脚本照打成功（项目记忆第 ① 条踩过）。

新脚本一律改成：

    from _bootstrap import DATA, ROOT, SCRIPTS

存量脚本**不做全局机械替换**（几百行的纯样板 diff 没法审），按
`docs/CODE_STYLE.md` 的「改到就顺带修」分批替换。新脚本漏用会被
`scripts/check_bootstrap.py` 闸拦下（`.githooks/pre-commit` 第 7 道）。

导出
----
- `SCRIPTS`：本文件所在目录（`<ROOT>/scripts`），绝对路径；
- `ROOT`：仓库根目录（`SCRIPTS` 的上一级），绝对路径；
- `DATA`：`<ROOT>/data`，绝对路径。

用法
----
    # scripts/ 下的新脚本：`python scripts/xxx.py` 时 sys.path[0] 已经是 scripts/
    from _bootstrap import DATA, ROOT, SCRIPTS

    CASES = os.path.join(DATA, "cases.json")

导入本模块会把 `SCRIPTS`、`ROOT` 放进 `sys.path`（幂等，`SCRIPTS` 在前）——
等价于旧样板里的 `sys.path.insert(0, os.path.join(ROOT, "scripts"))`，所以
`from _bootstrap import ...` 之后直接 `import atomicio` 即可；把 `ROOT` 也放进去
是为了 `python -m unittest scripts.test_xxx` 从仓库根跑时能 `import scripts.xxx`。

⚠ 别在本模块里 import 仓库内任何脚本（保持 stdlib 零依赖）：它是所有脚本导入
的第一个本地模块，在这里引依赖会形成环。
"""
import os
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
DATA = os.path.join(ROOT, "data")

# 幂等引导：先 ROOT 再 SCRIPTS，各插到最前 ⇒ 最终 SCRIPTS 在 sys.path[0]
# （与旧样板 `sys.path.insert(0, ...scripts)` 的优先级一致），ROOT 紧随其后。
# 已经在 sys.path 里就不动，反复 import / reload 不会把路径堆成几十份。
for _p in (ROOT, SCRIPTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
del _p
