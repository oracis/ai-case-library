# -*- coding: utf-8 -*-
"""补充 A/B：① 带明显 AI 套话的固定输入测去 AI 味；② 补测 deepseek/qwen 的核验链路。"""
import json, os, sys
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ab_models_benchmark as AB                 # noqa: E402

OUT = os.path.join(ROOT, "tmp", "_ab2_results_1220.json")


def noisy_fixture():
    base = json.load(open(os.path.join(ROOT, "tmp", "_ab_deai_fixture_1220.json"),
                          encoding="utf-8"))
    out = []
    for i, b in enumerate(base):
        t = b
        if i % 2 == 0:
            t = t.replace("。", "。值得注意的是，这里的取舍并不复杂。", 1)
        else:
            t = t.replace("。", "。显而易见，这个判断有它的前提。", 1)
        t += "\n\n综上所述，这个案例的边界已经说清楚。从底层逻辑看，取舍本身比结论更重要。"
        out.append(t)
    return out


def job(model, kind, payload):
    if kind == "deai":
        fixture = payload
        headings = [h for h, _ in AB.TONE.profile("cnblogs")["sections"]]
        msgs = [{"role": "system", "content": AB.DA.SYSTEM},
                {"role": "user", "content": AB.DA.user_prompt("cnblogs", fixture, headings)}]
        rr = AB.raw_call(model, msgs, 0.5, 9000)
        return kind, AB.score_deai(rr, fixture, AB.CASES["zescale"])
    cid = payload
    _, msgs = AB.verify_input(cid)
    rr = AB.raw_call(model, msgs, 0.2, 16000)
    return kind, AB.score_verify(rr, cid)


def main():
    fixture = noisy_fixture()
    print("套话前：", AB.DA.ai_smell("\n".join(fixture)))
    models = ["Sage-A1.5", "Sage-A1.5-1124", "Sage-S2.1-Flash",
              "deepseek-v4.1-flash-1017", "qwen3.8-27b"]
    tasks = [(m, "deai", fixture) for m in models]
    for m in ("deepseek-v4.1-flash-1017", "qwen3.8-27b"):
        for cid in ("bepublish", "chargeflow-pro"):
            tasks.append((m, "verify", cid))
    res = {m: {"deai": None, "verify": {}} for m in models}
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(job, m, k, p): (m, k, p) for m, k, p in tasks}
        for fu in as_completed(futs):
            m, k, p = futs[fu]
            try:
                _, sc = fu.result()
            except Exception as e:
                sc = {"ok": False, "error": repr(e)[:150]}
            if k == "deai":
                res[m]["deai"] = sc
            else:
                res[m]["verify"][p] = sc
            print("%-26s %-7s %s" % (m, k, "OK" if sc.get("ok") else str(sc.get("error"))[:90]),
                  flush=True)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print("\n== 去 AI 味（同一份带套话输入） ==")
    print("模型                       成功  套话前→后             幽灵数 保留 字数 新增调性 耗时")
    for m in models:
        r = res[m]["deai"] or {}
        if not r.get("ok"):
            print("%-26s ERR %s" % (m, str(r.get("error"))[:70]))
            continue
        print("%-26s %5s %s→%s %5s %5s %5s %8s %6s" % (
            m, r.get("parse_ok"),
            ",".join(r.get("smell_before", [])), ",".join(r.get("smell_after", [])),
            len(r.get("ghosts", [])), r.get("retain_ratio"), r.get("chars"),
            len(r.get("tone_new", [])), r.get("dt")))
    print("\n== 核验（deepseek / qwen） ==")
    for m in ("deepseek-v4.1-flash-1017", "qwen3.8-27b"):
        for cid, r in res[m]["verify"].items():
            print("%-26s %-16s ok=%s json=%s caliber=%s number=%s conf=%s dt=%s" % (
                m, cid, r.get("ok"), r.get("json_ok"), r.get("caliber"),
                r.get("number"), r.get("confidence"), r.get("dt")))


if __name__ == "__main__":
    main()
