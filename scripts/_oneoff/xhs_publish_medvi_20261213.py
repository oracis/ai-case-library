# -*- coding: utf-8 -*-
"""一次性补发：小红书 medvi（不在 cases.json，走覆盖表+注入 case 通道）。

一条命令内完成：注入覆盖项 → monkeypatch case → 官方 build_case 渲染竖卡
→ 官方 cmd_publish --yes 真发 → 只读回读。跑完恢复覆盖表。
"""
import os, sys, json, re, shutil, time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)

import argparse
import wechat_publish as wp
import chrome_cdp_launch as L
import xhs_publish as X

CASE = "medvi"
OV_PATH = os.path.join(ROOT, "data", "xhs_note_overrides.json")
BAK = os.path.join(ROOT, "tmp", "xhs_note_overrides.bak-20261213.json")
TITLE = "省掉的合规成本，最后都变成账单"

# ---- 1) 构造正文：从厚稿取核心段落，裁到 <=950 字符，段落边界收尾 ----
raw = open(os.path.join(ROOT, "out", "xhs", CASE, "note.md"), encoding="utf-8").read()
parts = re.split(r"\n## ", raw)
segs = []
for p in parts:
    p = re.sub(r"^#+\s*", "", p.strip(), flags=re.M)
    # 标题段去掉首行标题（标题单独填）
    if p.startswith(TITLE):
        p = p[len(TITLE):].strip()
    if p:
        segs.append(p)
body_acc, n = [], 0
for s in segs:
    add = len(s) + (2 if body_acc else 0)
    if n + add > 950:
        break
    body_acc.append(s); n += add
body = "\n\n".join(body_acc)
print("[prep] body chars=%d segs=%d" % (len(body), len(body_acc)), flush=True)
assert len(body) <= 1000, "body 超小红书上限"
assert "快照时点" not in body and "支付网关直读" not in body and "是快照而不是现值" not in body

TAGS = ["#出海创业", "#独立开发", "#商业拆解", "#一人公司", "#AI工具"]
CARDS = {
    "kicker": "案例拆解 · 极致轻公司",
    "name": "MEDVi",
    "headline": "2 人、零融资、两亿营收，一封 FDA 信揭了底",
    "what": "卖 GLP-1 减肥药（复方司美格鲁肽/替尔泊肽）。线上问卷→持证医生审核→合规药房配药→寄到家，现金订阅、不接保险。",
    "money": "会员费含问诊/处方/药品/随访。公司只做两件事：买流量、做品牌；医生、药房、配送全外包。",
    "why": [
        "把「营收」标成「月收入」，量级差 12 倍——这是最该记住的一处口径错",
        "医疗最重的执业资格、处方权、药品资质全留在合作方名下，2 个人只扛流量和品牌",
        "FDA 2026-02-20 警告信：把复方药暗示成获批产品、谎称自己是配药方",
        "外包省掉的是成本，没省掉的是责任——这是所有「轻公司」叙事不爱提的一节",
    ],
    "playbook": "极致轻公司能成立的前提是「责任可外包」。一旦碰医疗/金融/牌照类，责任留在自己头上，省下的成本迟早变成账单。",
    "cover_num": "",
    "numsub": "",
    "swipe": "👉 右滑看完整拆解",
}

# ---- 2) 写覆盖项（备份已存在）----
ov = json.load(open(OV_PATH, encoding="utf-8"))
ov_prev = ov.get(CASE)
ov[CASE] = {"title": TITLE, "body": body, "tags": TAGS, "cards": CARDS}
json.dump(ov, open(OV_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
X._NOTE_OVERRIDES_CACHE = None   # 强制重读

# ---- 3) 注入最小 case，让官方 find_case_fuzzy 认得 ----
fake = {"id": CASE, "name": "MEDVi", "name_en": "MEDVi",
        "one_liner": CARDS["headline"], "title": TITLE,
        "what_it_does": CARDS["what"], "how_it_makes_money": CARDS["money"],
        "why_it_works": CARDS["why"], "playbook": [CARDS["playbook"]],
        "replicability": {}, "solo_fit": {}, "china_fit": {}, "verification": "快照"}
_orig_load = X.load_cases
X.load_cases = lambda: [_orig_cs for _orig_cs in ([fake] + [c for c in _orig_load() if c.get("id") != CASE])]

try:
    # ---- 4) 官方 build_case 渲染竖卡 + 生成完整 note.json ----
    wp._autostart_chrome_if_needed(X.PUB_PORT, profile=L.PLAT_PROFILE)
    print("[build] 渲染竖卡 ...", flush=True)
    X.build_case(X.PUB_PORT, fake, cards=4)
    nj = os.path.join(ROOT, "out", "xhs", CASE, "note.json")
    nd = json.load(open(nj, encoding="utf-8"))
    print("[build] title=%s body=%d imgs=%s" % (nd["title"], len(nd["body"]), nd["images"]), flush=True)

    # ---- 5) 官方 cmd_publish --yes 真发 ----
    dry = os.environ.get("DRY") == "1"
    args = argparse.Namespace(case=CASE, all=False, near=1, skip=None, dry=dry,
                              yes=not dry, tags=False, no_original=False, keep=False,
                              force_dup=False)
    print("[publish] 开始真发 ...", flush=True)
    X.cmd_publish(args)
    print("[publish] cmd_publish 返回", flush=True)
finally:
    # ---- 6) 恢复覆盖表 ----
    ov2 = json.load(open(OV_PATH, encoding="utf-8"))
    if ov_prev is None:
        ov2.pop(CASE, None)
    else:
        ov2[CASE] = ov_prev
    json.dump(ov2, open(OV_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("[cleanup] 覆盖表已恢复", flush=True)
