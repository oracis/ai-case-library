# -*- coding: utf-8 -*-
"""核验链路细看：保存并打印每个模型的原始 JSON 关键字段（只读，不写项目数据）。"""
import json, os, sys
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ab_models_benchmark as AB                 # noqa: E402

MODELS = ["Sage-A1.5", "Sage-A1.5-1124", "Sage-S2.1-Flash",
          "deepseek-v4.1-flash-1017", "qwen3.8-27b"]
OUT = os.path.join(ROOT, "tmp", "_ab3_verify_1220.json")


def job(m, cid):
    _, msgs = AB.verify_input(cid)
    rr = AB.raw_call(m, msgs, 0.2, 16000)
    ai = AB.A.extract_json(rr.get("content") or "") if rr.get("ok") else {}
    return m, cid, rr, ai


def main():
    out = {}
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(job, m, cid): (m, cid)
                for m in MODELS for cid in ("bepublish", "chargeflow-pro")}
        for fu in as_completed(futs):
            m, cid, rr, ai = fu.result()
            out.setdefault(m, {})[cid] = {"dt": rr.get("dt"), "ok": rr.get("ok"),
                                          "error": rr.get("error"), "ai": ai}
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for m in MODELS:
        for cid in ("bepublish", "chargeflow-pro"):
            r = out[m][cid]
            a = r["ai"]
            print("=" * 18, m, cid, "dt", r["dt"], "=" * 18)
            print("  caliber:", a.get("caliber"), "| number:", a.get("number"),
                  "| verification:", a.get("verification"), "| conf:", a.get("confidence"))
            print("  理由:", str(a.get("caliber_reason"))[:260])
            print("  来源:", [(s.get("label"), s.get("kind")) for s in (a.get("sources") or [])][:3])
            print("  摘要:", str(a.get("summary"))[:100])


if __name__ == "__main__":
    main()
