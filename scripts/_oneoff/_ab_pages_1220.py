# -*- coding: utf-8 -*-
"""缓存 A/B 核验任务用的网页原文（只读，不写项目数据）。"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import ai_verify as A

out_path = os.path.join(ROOT, "tmp", "_ab_pages_1220.json")
out = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {}
cands = json.load(open(os.path.join(ROOT, "data", "inbox.json"), encoding="utf-8"))
for cid in ["bepublish", "chargeflow-pro"]:
    if cid in out:
        print(cid, "已缓存", [len(p) for p in out[cid]["pages"]], flush=True)
        continue
    c = [x for x in cands if x.get("id") == cid][0]
    t = time.time()
    pages, used = A.collect_pages(c, max_pages=5,
                                  log=lambda m: print("  " + m, flush=True))
    print(cid, "pages", len(pages), "chars", [len(p) for p in pages],
          "dt", round(time.time() - t, 1), flush=True)
    out[cid] = {"cand": c, "pages": pages, "used": used}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
print("saved", out_path)
