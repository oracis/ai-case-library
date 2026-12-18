#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发布链「固定空等预算」统计（2026-12-18 发布提速）。

对指定脚本的 HEAD 版本与工作区版本做 AST 统计：数列 `time.sleep(<literal>)`
的处数与秒数之和。这是**确定性上界口径**（不是实测 wall time）：每一项
都是脚本按「最慢一次」写死的最短空等，改成条件轮询后只有条件不成立时
才等满。改后剩下的数字多为：
  · 人工等待循环（滑块/扫码，`_wait_captcha` 每 3s 检查一次）
  · 有意保留的观察窗（注入后 3s 防异步回填覆盖、批间定速、退避重试）
  · 未被本次覆盖的小间隔（打完字 0.12s 等）

用法：python -X utf8 perf/publish/wait_budget.py
"""
import ast
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FILES = [
    "yun_finalize.py",      # 腾讯云/阿里云 收尾 + 发表
    "tc_manage.py",         # 腾讯云创作中心列表（幂等检查 / 删稿）
    "csdn_publish.py",      # CSDN 发布（浏览器内请求回退）
    "csdn_set_cover.py",    # CSDN 封面上传抽屉
    "bilibili_publish.py",  # B站 存草稿/UI 发布/封面
    # 第二轮（2026-12-18 深夜）：剩余三大块固定空等
    "toutiao_publish.py",   # 头条 API 发布 / 列表回读 / 正文注入
    "wechat_publish.py",    # 公众号独立稿存草稿（publish_one）/ 封面 / 原创和赞赏
    "xhs_publish.py",       # 小红书发布（cmd_publish）+ 草稿箱/抽屉/回读
]


def _stats(src):
    tree = ast.parse(src)
    rows = []

    class V(ast.NodeVisitor):
        def __init__(self):
            self.stack = []

        def visit_FunctionDef(self, n):
            self.stack.append(n.name)
            self.generic_visit(n)
            self.stack.pop()

        def visit_Call(self, n):
            f = n.func
            if (isinstance(f, ast.Attribute) and f.attr == "sleep"
                    and isinstance(f.value, ast.Name) and f.value.id == "time"
                    and n.args):
                try:
                    val = ast.literal_eval(n.args[0])
                except Exception:
                    val = None
                if isinstance(val, (int, float)):
                    rows.append(("/".join(self.stack[-2:]), float(val)))
            self.generic_visit(n)

    V().visit(tree)
    return rows


def main():
    out = {}
    for fn in FILES:
        old = subprocess.run(["git", "show", "HEAD:scripts/" + fn],
                             cwd=ROOT, capture_output=True, text=True).stdout
        with open(os.path.join(ROOT, "scripts", fn), encoding="utf-8") as f:
            new = f.read()
        o, n = _stats(old), _stats(new)
        out[fn] = {
            "before_calls": len(o),
            "before_literal_sec": round(sum(v for _, v in o), 2),
            "after_calls": len(n),
            "after_literal_sec": round(sum(v for _, v in n), 2),
            "after_detail": [{"fn": k, "sec": v} for k, v in n],
        }
        print("%-22s sleep 处数 %3d → %3d ｜ 固定秒数 %6.1fs → %6.1fs"
              % (fn, len(o), len(n), out[fn]["before_literal_sec"],
                 out[fn]["after_literal_sec"]))
    dst = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "wait_budget.json")
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("→ %s" % os.path.relpath(dst, ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
