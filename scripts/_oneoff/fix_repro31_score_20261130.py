#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复 31 条历史版的两份 HTML：四维分母 /16 -> /20（2026-11-30）。

背景：官网公开页是 5 分制 4 维（满分 20），母版 `make_repro31.py:268` 写死 `/16`，
历史产物 `out/repro31/` 里已有「Stan 18/16」「Nitra 17/16」。用户 11-30 裁定把
原 31 条版一起修。

**只改分母，不动历史快照**：255 条案例池 / 31 条四维全绿 / 2026-10-22 数据截止
都是当时的真实快照，不能按当前库（602 条 / 43 条）重写。本脚本逐字替换
`四维 N/16` -> `四维 N/20`（共 31 处），其余字节保持原样。

默认干跑。`--apply` 时：
  1. 备份两份 HTML + PDF 到 tmp/fix_repro31_<stamp>/；
  2. 原位写两份 HTML（UTF-8，字节级替换，不动换行）；
  3. 用 CDP 从修后的 HTML 重新打印 PDF（A4 纵向，与原 PDF MediaBox 一致）；
  4. 回读校验。

用法::
    python scripts/_oneoff/fix_repro31_score_20261130.py
    python scripts/_oneoff/fix_repro31_score_20261130.py --apply
    python scripts/_oneoff/fix_repro31_score_20261130.py --apply --no-pdf
"""
import argparse
import base64
import datetime
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

OUT_DIR = os.path.join(ROOT, "out", "repro31")
TMP_ROOT = os.path.join(ROOT, "tmp")
HTMLS = ["31个可复制的AI产品.html", "repro31.html"]
PDF = "31个可复制的AI产品.pdf"
EXPECT_OLD = 31          # 每份 HTML 应有 31 处 /16
KEEP_LITERALS = ["255", "<b>31</b>", "2026-10-22"]   # 历史快照数字不得变

PAT_OLD = re.compile(r"四维 (\d+)/16")


def plan():
    """只读返回 [(path, old_text, new_text, n)] 与错误列表。"""
    todo, errs = [], []
    for name in HTMLS:
        p = os.path.join(OUT_DIR, name)
        if not os.path.isfile(p):
            errs.append("缺文件: " + p)
            continue
        b = open(p, "rb").read()
        s = b.decode("utf-8")
        n = len(PAT_OLD.findall(s))
        if n != EXPECT_OLD:
            errs.append("%s: /16 出现 %d 处 != 预期 %d（可能已修或已变化）"
                        % (name, n, EXPECT_OLD))
        new = PAT_OLD.sub(r"四维 \1/20", s)
        for lit in KEEP_LITERALS:
            if lit not in s or lit not in new:
                errs.append("%s: 历史快照字面 %r 缺失" % (name, lit))
        if s != new:
            todo.append((p, s, new, n))
    return todo, errs


def backup(stamp):
    d = os.path.join(TMP_ROOT, "fix_repro31_" + stamp)
    os.makedirs(d, exist_ok=True)
    for name in HTMLS + [PDF]:
        src = os.path.join(OUT_DIR, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(d, name))
    return d


def write_html(todo):
    # UTF-8 解码后替换再编码：只动分母字面，不动换行/其余字节（bytes 正则不支持中文）
    for p, _old, new, n in todo:
        nb = new.encode("utf-8")
        if PAT_OLD.findall(nb.decode("utf-8")):
            raise SystemExit("✗ %s 写后仍有 /16" % p)
        with open(p, "wb") as f:
            f.write(nb)
        print("  wrote %s (%d 处分母)" % (os.path.basename(p), n))


def pdf_from_html(cdp_port=9222):
    """用 CDP 从修后的主 HTML 重新打印 PDF（A4 纵向）。"""
    from cdp_core import CDP

    src = os.path.join(OUT_DIR, HTMLS[0])
    dst = os.path.join(OUT_DIR, PDF)
    url = "file:///" + src.replace("\\", "/")
    cdp = CDP(cdp_port)
    t = cdp.new_target(url)
    try:
        if not cdp.connect_target(t["id"]):
            raise RuntimeError("连不上新建的 PDF target")
        # 等 file:// 页面加载完（本地文件，1 秒内足够）
        for _ in range(20):
            r = cdp.send("Runtime.evaluate", {
                "expression": "document.readyState", "returnByValue": True,
            })
            if r.get("result", {}).get("result", {}).get("value") == "complete":
                break
            import time
            time.sleep(0.25)
        r = cdp.send("Page.printToPDF", {
            "printBackground": True,
            "paperWidth": 8.27,      # A4 210mm in inches
            "paperHeight": 11.69,    # A4 297mm
            "marginTop": 0.4,
            "marginBottom": 0.4,
            "marginLeft": 0.4,
            "marginRight": 0.4,
            "preferCSSPageSize": False,
        })
        if "error" in r or "data" not in r.get("result", {}):
            raise RuntimeError("Page.printToPDF 失败: %s" % r.get("error") or r)
        data = base64.b64decode(r["result"]["data"])
        with open(dst, "wb") as f:
            f.write(data)
        print("  wrote %s (%d bytes)" % (PDF, len(data)))
    finally:
        try:
            cdp.send_browser("Target.closeTarget", {"targetId": t["id"]})
        except Exception:
            pass


def verify():
    errs = []
    for name in HTMLS:
        s = open(os.path.join(OUT_DIR, name), encoding="utf-8").read()
        if "/16" in s:
            errs.append("%s 仍有 /16" % name)
        if len(re.findall(r"四维 \d+/20", s)) != EXPECT_OLD:
            errs.append("%s /20 数量不足" % name)
        for lit in KEEP_LITERALS:
            if lit not in s:
                errs.append("%s 历史字面 %r 丢失" % (name, lit))
    if not os.path.isfile(os.path.join(OUT_DIR, PDF)):
        errs.append("PDF 缺失")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-pdf", action="store_true", help="只改 HTML，不重建 PDF")
    ap.add_argument("--port", type=int, default=9222)
    args = ap.parse_args()

    todo, errs = plan()
    print("计划：%d 份 HTML，每份 %d 处 /16 -> /20" % (len(todo), EXPECT_OLD))
    for p, _o, _n, n in todo:
        print("  %s: %d 处" % (os.path.basename(p), n))
    if errs:
        print("\n✗ 判据不满足：")
        for e in errs:
            print("  -", e)
        raise SystemExit(1)
    if not args.apply:
        print("\n干跑：判据齐备，确认后加 --apply。")
        return

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = backup(stamp)
    print("\n备份 ->", d)
    write_html(todo)
    if not args.no_pdf:
        pdf_from_html(args.port)
    errs = verify()
    if errs:
        print("\n✗ 回读失败：")
        for e in errs:
            print("  -", e)
        raise SystemExit(1)
    print("\n✓ 回读通过：两份 HTML 各 31 处 /20，历史快照数字未动，PDF 已重建")


if __name__ == "__main__":
    main()
