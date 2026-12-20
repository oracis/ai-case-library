#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云两篇驳回稿（genius-ai / sandra-ai）换封面：重出 16:9 中性工程封面。

背景（2026-12-20，用户「腾讯云那两篇先别删稿，换封面重试」）：
  · 两篇改稿后原地重提仍秒拒（原因「内容包含广告/引流信息」），封面还是旧的：
    - genius-ai  旧封面：项目名「Genius AI（原 GlossGenius）」+ 品牌介绍
    - sandra-ai  旧封面：公众号 2.35:1 模板（2160x920），带「CASE STUDY」
      和右下角「万物解释者」水印 —— 模板就不对，还带品牌水印
  · 新封面照改稿后的工程标题写中性文案：**不带品牌名、不带公众号专属文案、
    不带「万物解释者」水印、不带金额**；版式复用单一真理
    `toutiao_publish.tt_cover_html()`（项目名 + 一句话介绍，16:9，3840x2160），
    离线无头 Chrome 渲染（同 gen_case_covers_20261201.py 的手法）。

产物（与 resubmit_tc_rejected_20261219.py 的封面路径一致）：
  · out/toutiao/genius-ai/cover.png
  · out/toutiao/sandra-ai/cover.png
旧封面先备份到 tmp/tc_cover_old_20261220/。

用法：
    python scripts/_oneoff/regen_cover_tc_20261220.py          # 干跑（只打印）
    python scripts/_oneoff/regen_cover_tc_20261220.py --go     # 备份旧图 + 落盘
"""
import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import toutiao_publish as TT                                 # noqa: E402
import wechat_cover_render as WCR                            # noqa: E402

OUT_TT = os.path.join(ROOT, "out", "toutiao")
BACKUP = os.path.join(ROOT, "tmp", "tc_cover_old_20261220")

# 新封面文案：照改稿后的工程标题，中性、无品牌、无金额、无公众号文案。
#   genius-ai 标题《门店一体化后台的工程拆解：预约状态机、支付幂等与多租户》
#   sandra-ai 标题《车行 AI 语音前台的工程拆解：实时链路、DMS 适配与状态一致性》
COVERS = {
    "genius-ai": {
        "name": "门店一体化后台",
        "desc": "预约状态机 · 支付幂等 · 多租户",
        "title": "门店一体化后台的工程拆解：预约状态机、支付幂等与多租户",
    },
    "sandra-ai": {
        "name": "车行 AI 语音前台",
        "desc": "实时链路 · DMS 适配 · 状态一致性",
        "title": "车行 AI 语音前台的工程拆解：实时链路、DMS 适配与状态一致性",
    },
}

# 封面文案禁用词：品牌名 / 公众号专属文案 / 水印 / 金额符号
FORBIDDEN = ("Genius", "GlossGenius", "Sandra", "万物解释者", "CASE STUDY",
             "拆解海外", "第 1 篇", "第1篇", "$", "￥", "¥")


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(33)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("✗ 不是 PNG：%s" % path)
    return struct.unpack(">II", head[16:24])


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def cover_dict(cid):
    """传给 tt_cover_html 的最小 case 字典：id 决定主题色，name/desc 全手控。"""
    c = COVERS[cid]
    return {
        "id": cid,
        "name": c["name"],
        # cover_kv 优先级最高（wechat_text.cover_desc 第 1 档），原样显示不二次加工
        "cover_kv": {"name": c["name"], "desc": c["desc"]},
    }


def check_copy(cid):
    """干跑也能查：拼出来的封面 HTML 里不得出现禁用词（含主题色注释外的文本）。"""
    html = TT.tt_cover_html(cover_dict(cid))
    bad = [w for w in FORBIDDEN
           if w in COVERS[cid]["name"] or w in COVERS[cid]["desc"]]
    # HTML 层再查一遍（模板升级若塞回品牌行/水印，这里能抓到）
    bad += [w for w in FORBIDDEN if w in html]
    return html, sorted(set(bad))


def render(cid, out_path):
    html, _ = check_copy(cid)
    fd, html_path = tempfile.mkstemp(prefix="tc_cov_", suffix=".html")
    os.close(fd)
    with open(html_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    chrome = WCR.pick_chrome()
    cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           "--force-device-scale-factor=2",
           "--window-size=%d,%d" % (TT.TT_COVER_W, TT.TT_COVER_H),
           "--screenshot=" + out_path,
           "file:///" + html_path.replace("\\", "/").lstrip("/")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    try:
        os.remove(html_path)
    except OSError:
        pass
    if not os.path.isfile(out_path):
        raise SystemExit("✗ Chrome 没出图（%s）：%s\n%s"
                         % (cid, r.returncode, (r.stderr or "")[-400:]))
    return png_size(out_path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="腾讯云两篇换封面（16:9 中性工程封面）")
    ap.add_argument("--go", action="store_true", help="真写盘（默认干跑）")
    ap.add_argument("--only", choices=list(COVERS), help="只做这一条")
    a = ap.parse_args(argv)

    ids = [a.only] if a.only else list(COVERS)
    ok = True
    for cid in ids:
        html, bad = check_copy(cid)
        c = COVERS[cid]
        src = os.path.join(OUT_TT, cid, "cover.png")
        old_dim = "%dx%d" % png_size(src) if os.path.isfile(src) else "(无)"
        print("== %s | 封面名=%s（%d 字）| 介绍=%s（%d 字）"
              % (cid, c["name"], len(c["name"]), c["desc"], len(c["desc"])))
        print("   旧封面: %s  %s  md5=%s"
              % (os.path.relpath(src, ROOT), old_dim,
                 md5(src)[:12] if os.path.isfile(src) else "-"))
        if bad:
            print("   🚨 禁用词命中: %s" % bad)
            ok = False
            continue
        if not a.go:
            print("   html 长度=%d，禁用词 0（干跑不落盘）" % len(html))
            continue
        os.makedirs(os.path.dirname(src), exist_ok=True)
        os.makedirs(BACKUP, exist_ok=True)
        if os.path.isfile(src):
            bak = os.path.join(BACKUP, cid + "-cover.png")
            if not os.path.isfile(bak):       # 只备份第一次的旧图，重跑不覆盖备份
                shutil.copy2(src, bak)
                print("   旧封面备份 →", os.path.relpath(bak, ROOT))
        w, h = render(cid, src)
        good = (w >= 1600 and h >= 900 and abs(w / float(h) - 16 / 9.0) < 0.02)
        ok = ok and good
        print("   新封面: %dx%d  %s  md5=%s  %s"
              % (w, h, os.path.getsize(src), md5(src)[:12],
                 "OK" if good else "✗ 尺寸/比例不对"))
    print("结论：%s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
