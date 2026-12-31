#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文本级精确改 publish_manifest.json 里 6 条 juejin state（最小 diff）。

背景：直接 json.dump 整本重写会把 5462 行全改（缩进/尾换行风格差异），
违反红线 #22「禁止从 db 重建整本 JSON 写回」——所以这里按 case 段落定位，
只替换那 6 个 juejin 块里的 `"state": "published"` 一行 + 插一条 note。

db 侧 6 行已在 2026-12-14 掘金误记修正一事中单行 UPDATE 改好
（CHANGELOG「掘金创作者中心列表全 0 诊断 + 6 篇误记台账修正」补记），本脚本只管 manifest。
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST = os.path.join(ROOT, "data", "publish_manifest.json")
STAMP = "2026-12-14"
REASON = (STAMP + " 复核：掘金创作者中心/已发布接口全 0、文章 id 详情 404，"
          "原 published 系『提交审核≠过审』误记（渠道 11-02 已永久停发）。")
DELETED = {"trustmrr", "chessigma", "cod-dex"}
REJECTED = {"ai-prank-call", "betting-tips", "upvoty"}
ALL = DELETED | REJECTED


def target_state(case):
    return "deleted" if case in DELETED else "rejected"


def tag(case):
    return ("文章详情 404 判下架" if case in DELETED
            else "无可核验发布证据判未过审")


def main():
    with open(MANIFEST, encoding="utf-8", newline="") as f:
        text = f.read()
    lines = text.split("\n")
    out = []
    i = 0
    done = set()
    while i < len(lines):
        line = lines[i]
        # 定位顶层 case 块：2 空格缩进 + "case": {   （juejin 块在其内，4 空格）
        # 直接在 juejin 块内改：找到 '"juejin": {' 后，扫描到同层 '}'。
        out.append(line)
        if line.strip() == '"juejin": {':
            # 收集整个 juejin 块原文
            block = [line]
            j = i + 1
            while j < len(lines) and lines[j].strip() != '},' and lines[j].strip() != '}':
                block.append(lines[j])
                j += 1
            if j < len(lines):
                block.append(lines[j])
            blob = "\n".join(block)
            # 从块里找 case：往上回溯最近的 2 空格 case 行（用已输出的 out）
            case = None
            for prev in reversed(out[:-1]):
                if prev.startswith('  "') and prev.rstrip().endswith(': {'):
                    case = prev.strip().split('"')[1]
                    break
            if case in ALL and '"state": "published"' in blob:
                tagtxt = "[%s] %s：%s" % (STAMP, tag(case), REASON)
                newblob = blob.replace('"state": "published"',
                                       '"state": "%s"' % target_state(case), 1)
                # note 插在 state 行之后，保持 6 空格缩进 + 逗号
                nl = newblob.split("\n")
                for k, ln in enumerate(nl):
                    if '"state": "%s"' % target_state(case) in ln:
                        indent = ln[:len(ln) - len(ln.lstrip())]
                        nl.insert(k + 1, indent + '"note": ' +
                                  json.dumps(tagtxt, ensure_ascii=False) + ',')
                        break
                newblob = "\n".join(nl)
                out.extend(newblob.split("\n")[1:])  # 首行已 append
                i = j + 1
                done.add(case)
                print("  [manifest] %-16s -> %s" % (case, target_state(case)))
                continue
        i += 1

    assert done == ALL, (done, ALL)
    # 保持原文件风格：末尾原样（备份末尾 '\n}\n'）。用 \n 连接，末尾补 \n
    new_text = "\n".join(out)
    if not new_text.endswith("\n"):
        new_text += "\n"
    with open(MANIFEST, "w", encoding="utf-8", newline="") as f:
        f.write(new_text)
    print("完成：%d 条精确替换。" % len(done))


if __name__ == "__main__":
    main()
