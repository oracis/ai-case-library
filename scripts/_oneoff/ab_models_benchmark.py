# -*- coding: utf-8 -*-
"""真实任务 A/B：现有主模型 vs 端砚新模型（只读，不写项目数据）。

三条生产链路同源提示词：
  1) gen_thick 按节扩写（SECTION_SYSTEM + section_prompt）→ JSON 合格率/字数/幽灵数字/套话/红线
  2) de_ai 去 AI 味（SYSTEM + user_prompt）→ 套话消减/数字保留/守卫通过率
  3) ai_verify 核验（SYSTEM_PROMPT + USER_TMPL）→ JSON 合法/字段完整/来源不编造/下游必填

结果落 tmp/_ab_results_1220.json（不进 git）。
"""
import json, os, re, sys, time, threading
import urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import ai_verify as A                       # noqa: E402
import gen_thick as GT                      # noqa: E402
import gen_platform_md as GM                # noqa: E402
import de_ai as DA                          # noqa: E402
import draft_case_text as DCT               # noqa: E402
import platform_tone as TONE                # noqa: E402
import meta_scrub as MS                     # noqa: E402

BASE, KEY = A.AI_BASE.rstrip("/"), A.AI_KEY
THINK_OFF = {"chat_template_kwargs": {"enable_thinking": False}}
MODELS = [
    ("Sage-A1.5", "现役主模型", True),
    ("Sage-A1.5-1124", "新快照（New）", True),
    ("Sage-S2.1-Flash", "新模型（New）", True),
    ("Atria-Dawn", "Hot", True),
    ("deepseek-v4.1-flash-1017", "新近可用", False),
    ("kimi-k3.1-pro", "新近可用", False),
    ("qwen3.8-27b", "新近可用", False),
]
RESULT_PATH = os.path.join(ROOT, "tmp", "_ab_results_1220.json")
PAGES_PATH = os.path.join(ROOT, "tmp", "_ab_pages_1220.json")

_lock = threading.Lock()
_results = {}


def log(msg):
    with _lock:
        print(msg, flush=True)


def raw_call(model, messages, temperature, max_tokens, retries=2):
    """直接敲生产同款请求（含 response_format + 关思考 extra），不走降级链。"""
    payload = {"model": model, "messages": messages, "temperature": temperature,
               "response_format": {"type": "json_object"}, "max_tokens": max_tokens}
    payload.update(THINK_OFF)                 # 生产里按模型名透传，这里统一关思考
    req = urllib.request.Request(
        BASE + "/chat/completions", data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json",
                 "User-Agent": A.UA, "Accept": "application/json"}, method="POST")
    t0 = time.time()
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.loads(r.read().decode("utf-8"))
            ch = (data.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            content = msg.get("content") or ""
            rc = msg.get("reasoning_content") or ""
            usage = data.get("usage") or {}
            return {"ok": True, "dt": round(time.time() - t0, 2),
                    "finish": ch.get("finish_reason"),
                    "content": content, "rc_len": len(rc),
                    "usage": {k: usage.get(k) for k in
                              ("prompt_tokens", "completion_tokens", "total_tokens")
                              if usage.get(k) is not None},
                    "truncated": ch.get("finish_reason") == "length"}
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:200]
            if e.code == 429 and attempt < retries:
                time.sleep(2 + attempt * 3)
                continue
            return {"ok": False, "dt": round(time.time() - t0, 2),
                    "error": "HTTP %s: %s" % (e.code, detail)}
        except Exception as e:
            if attempt < retries:
                time.sleep(1)
                continue
            return {"ok": False, "dt": round(time.time() - t0, 2),
                    "error": type(e).__name__ + ": " + str(e)[:160]}
    return {"ok": False, "error": "unreachable"}


# ---------------------------------------------------------------------------
# 任务定义
# ---------------------------------------------------------------------------
CASES = GM.load_cases()
SECTION_TASKS = [
    ("zescale-s1", "cnblogs", "zescale", 0),
    ("zescale-s2", "cnblogs", "zescale", 1),
    ("zescale-s3", "cnblogs", "zescale", 2),
    ("zescale-s4", "cnblogs", "zescale", 3),
    ("wispr-s1", "zhihu", "wispr-flow", 0),
    ("yogurt-s2", "wechat", "yogurt", 1),
]

PAGES = json.load(open(PAGES_PATH, encoding="utf-8"))


def score_section(rr, platform, case, idx):
    raw = rr.get("content") or ""
    obj = GT._json_obj(raw)
    body = GT._parse_section(raw)
    out = dict(rr)
    out.pop("content", None)
    out["json_ok"] = isinstance(obj, dict) and any(
        k in obj for k in ("body", "content", "text", "正文", "section"))
    out["parse_ok"] = bool(body)
    out["chars"] = GM.body_char_count("## h\n" + body) if body else 0
    out["ghosts"] = GT.check_numbers(body, case) if body else []
    out["deai_words"] = GT.needs_deai(body) if body else []
    out["red"] = MS.scan(body) if body else []
    out["body"] = body or ""
    return out


def make_deai_fixture():
    """用现役主模型真写出来的 4 节 zescale 正文当固定输入（同一输入喂所有模型）。"""
    p = os.path.join(ROOT, "tmp", "_ab_deai_fixture_1220.json")
    if os.path.exists(p):
        return json.load(open(p, encoding="utf-8"))
    bodies = []
    for tid, plat, cid, idx in SECTION_TASKS[:4]:
        prompt = GT.section_prompt(plat, CASES[cid],
                                   [h for h, _ in TONE.profile(plat)["sections"]], idx)
        rr = raw_call("Sage-A1.5", [{"role": "system", "content": GT.SECTION_SYSTEM},
                                    {"role": "user", "content": prompt}], 0.4, 1500)
        sc = score_section(rr, plat, CASES[cid], idx)
        bodies.append(sc["body"])
    if not all(bodies):
        raise RuntimeError("de_ai 固定输入生成失败：" + str([len(b) for b in bodies]))
    json.dump(bodies, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return bodies


def score_deai(rr, fixture, case):
    raw = rr.get("content") or ""
    out = dict(rr)
    out.pop("content", None)
    new = DA._parse(raw, len(fixture))
    out["parse_ok"] = bool(new)
    if not new:
        return out
    before = "\n".join(fixture)
    after = "\n".join(new)
    bn = DCT.extract_numbers(before)
    an = DCT.extract_numbers(after)
    allowed = set(DA.MS_allowed(case))
    ghosts = sorted(an - set(bn) - allowed)
    out["smell_before"] = DA.ai_smell(before)
    out["smell_after"] = DA.ai_smell(after)
    out["ghosts"] = ghosts
    out["retain_ratio"] = round(len(an) / float(len(bn)), 2) if bn else 1.0
    out["chars"] = GM.body_char_count(DA.assemble_for_count("cnblogs", new))
    tb = TONE.tone_issues("cnblogs", "t", DA.assemble_for_count("cnblogs", fixture))
    ta = TONE.tone_issues("cnblogs", "t", DA.assemble_for_count("cnblogs", new))
    out["tone_new"] = [x for x in ta if x not in tb]
    out["red"] = MS.scan(after)
    return out


def verify_input(cid):
    c = PAGES[cid]["cand"]
    brief = {k: c.get(k) for k in
             ("id", "name", "name_en", "origin", "one_liner", "category",
              "metrics", "models", "note", "blocking")}
    user = A.USER_TMPL % {
        "cand": json.dumps(brief, ensure_ascii=False, indent=1),
        "blockers": "（空）",
        "pages": "\n\n".join(PAGES[cid]["pages"])[:24000],
    }
    return c, [{"role": "system", "content": A.SYSTEM_PROMPT},
               {"role": "user", "content": user}]


def score_verify(rr, cid):
    raw = rr.get("content") or ""
    out = dict(rr)
    out.pop("content", None)
    try:
        ai = A.extract_json(raw)
    except Exception as e:
        ai = {}
        out["extract_error"] = str(e)[:120]
    out["json_ok"] = isinstance(ai, dict) and bool(ai)
    need = ("still_alive", "is_business", "solo_possible", "verification",
            "caliber", "caliber_consistent", "number", "sources", "corrections",
            "bonus", "confidence")
    out["missing_fields"] = [k for k in need if k not in ai]
    out["caliber"] = ai.get("caliber")
    out["verification"] = ai.get("verification")
    out["number"] = ai.get("number")
    out["confidence"] = ai.get("confidence")
    cand, _ = verify_input(cid)
    try:
        draft = A.map_ai_to_draft(cand, ai, publish_mode=False)
        out["draft_missing"] = [m["key"] for m in A.VR.evaluate(draft)["missing"]]
    except Exception as e:
        out["draft_missing"] = ["map_error:" + str(e)[:80]]
    urls = set(re.findall(r"来源URL:\s*(\S+)", "\n".join(PAGES[cid]["pages"])))
    srcs = ai.get("sources") if isinstance(ai.get("sources"), list) else []
    out["sources_n"] = len(srcs)
    out["fabricated_urls"] = [s.get("url") for s in srcs
                              if isinstance(s, dict) and s.get("url")
                              and not any(s["url"].rstrip("/") in u.rstrip("/")
                                          for u in urls)]
    text = " ".join(str(ai.get(k) or "") for k in
                    ("caliber_reason", "summary", "number")) + " " + \
           " ".join(str(x.get("truth") or "") for x in
                    (ai.get("corrections") or []) if isinstance(x, dict))
    out["red"] = MS.scan(text)
    return out


def job(model, task):
    kind, tid = task[0], task[1]
    if kind == "section":
        _, _tid, plat, cid, idx = task
        headings = [h for h, _ in TONE.profile(plat)["sections"]]
        msgs = [{"role": "system", "content": GT.SECTION_SYSTEM},
                {"role": "user", "content": GT.section_prompt(plat, CASES[cid], headings, idx)}]
        rr = raw_call(model, msgs, 0.4, 1500)
        return kind, tid, score_section(rr, plat, CASES[cid], idx)
    if kind == "deai":
        fixture = task[2]
        headings = [h for h, _ in TONE.profile("cnblogs")["sections"]]
        msgs = [{"role": "system", "content": DA.SYSTEM},
                {"role": "user", "content": DA.user_prompt("cnblogs", fixture, headings)}]
        rr = raw_call(model, msgs, 0.5, 9000)
        return kind, tid, score_deai(rr, fixture, CASES["zescale"])
    if kind == "verify":
        cid = task[2]
        _, msgs = verify_input(cid)
        rr = raw_call(model, msgs, 0.2, 16000)
        return kind, tid, score_verify(rr, cid)
    raise ValueError(kind)


def main():
    models = [m[0] for m in MODELS]
    primary = [m[0] for m in MODELS if m[2]]
    fixture = make_deai_fixture()
    log("de_ai 固定输入字数：" + str([GM.body_char_count("## h\n" + b) for b in fixture]))

    old = json.load(open(RESULT_PATH, encoding="utf-8")) if os.path.exists(RESULT_PATH) else {}
    _results.update(old.get("results", {}))
    tasks = []
    for m in models:
        done = _results.setdefault(m, {"section": {}, "deai": {}, "verify": {}})
        for t in SECTION_TASKS:
            if not done["section"].get(t[0], {}).get("ok"):
                tasks.append((m, ("section", t[0], t[1], t[2], t[3])))
        if m in primary:
            if not done["deai"].get("deai-zescale", {}).get("ok"):
                tasks.append((m, ("deai", "deai-zescale", fixture)))
            for cid in ("bepublish", "chargeflow-pro"):
                if not done["verify"].get("verify-" + cid, {}).get("ok"):
                    tasks.append((m, ("verify", "verify-" + cid, cid)))

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=7) as ex:
        futs = {ex.submit(job, m, t): (m, t) for m, t in tasks}
        for n, fu in enumerate(as_completed(futs), 1):
            m, t = futs[fu]
            kind, tid = t[0], t[1]
            try:
                _, _, sc = fu.result()
            except Exception as e:
                sc = {"ok": False, "error": "harness: " + type(e).__name__ + ":" + str(e)[:120]}
            _results[m][kind][tid] = sc
            log("[%d/%d] %-26s %-16s %s" %
                (n, len(tasks), m, tid,
                 "OK" if sc.get("ok") else "ERR " + str(sc.get("error", ""))[:60]))
    summary = {"at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "elapsed_s": round(time.time() - t0, 1),
               "models": MODELS, "results": _results}
    with open(RESULT_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    log("saved " + RESULT_PATH + " in " + str(summary["elapsed_s"]) + "s")


if __name__ == "__main__":
    main()
