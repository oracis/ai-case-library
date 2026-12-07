"""只改 B站草稿标题，正文原样保留（不重建 opus 段落）。

用法：
  python tmp/_bili_retitle.py --port 9224 --dry          # 只看会改什么
  python tmp/_bili_retitle.py --port 9224 --go           # 真改

标题来源优先级：data/bili_title_overrides.json -> 本脚本内 TITLE_MAP。
只对「当前标题明显被截断（==30 字或 29/30 且末尾不完整）」的草稿动手。
"""
import sys, json, time, argparse, os

sys.path.insert(0, 'scripts')
import bili_draft_api as B
from cdp_core import CDP

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# 人工确认的完整标题（override 里没有的，从 h1 / meta / 人工补全取）
TITLE_MAP = {
    "ai-math-solver": "AI Math Solver+：AI数学解题工具，为师生、家长和数学爱好者提供即时解决方案",
    "chatsell-co": "Chatsell.co：为WooCommerce店铺提供自然语言客服",
    "ai-smart-decor": "AI Smart Decor：AI智能室内设计工具，让用户预览装修效果",
    "betting-tips": "Betting Tips：为足球、篮球、网球、美式足球和棒球提供赛前分析",
    "roster-for-slack": "Roster for Slack：为 Slack 团队提供持续的人员调度",
    "cod-dex": "Codédex：把学编程包装成「冒险旅程」的互动课程平台",
    "ai-voice-calls": "AI voice calls：50 多种语言的真人语音接打电话",
    "demopolish": "DemoPolish：把屏幕录制做成演示视频",
}


def load_overrides():
    p = os.path.join(ROOT, "data", "bili_title_overrides.json")
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {}


def needs_fix(old, new):
    """只有「真截断」才修：新是旧的延长（补全），或新是旧去掉半截尾字。"""
    if not old or not new or old == new:
        return False
    if new.startswith(old):                      # 补全：old 是 new 的前缀
        return True
    if old.startswith(new) and 0 < len(old) - len(new) <= 3:  # 去掉半截尾字
        return True
    return False


def is_truncated(t):
    """候选：长度贴边且结尾不像完整标点。"""
    if not t:
        return False
    n = len(t)
    if n < 28:
        return False
    if t[-1] in "。！？!?》」】)）":
        return False
    return n in (28, 29, 30, 31, 32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9224)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    if not (a.dry or a.go):
        ap.error("给 --dry 或 --go")

    c = CDP(a.port)
    tabs = [t for t in c.list_targets() if t.get('type') == 'page']
    bi = [t for t in tabs if 'bilibili.com' in t.get('url', '')]
    c.connect_target(bi[0]['id'] if bi else tabs[0]['id'])
    time.sleep(1)

    drafts = B.list_drafts(c, pn=1, ps=200)
    print("草稿总数:", len(drafts))
    ov = load_overrides()

    # aid -> title
    items = [(str(x.get("article_id")), (x.get("title") or "")) for x in drafts]

    # 用标题前缀反推 case（草稿标题以 case 名开头）
    def guess_case(t, aid):
        # ⚠ 不用台账 remote_id 认亲：B站 aid 会重分配，remote_id 可能指向别的 case
        #   （实测 379229 标题是 AI voice calls 但台账 remote_id 属 ai-math-solver）
        # 严格前缀匹配：按 TITLE_MAP / overrides 的 key 逐条试
        tl = t.lower()
        best = None
        best_len = 0
        for k in set(list(TITLE_MAP.keys()) + list(ov.keys())):
            # key 是连字符形式（ai-voice-calls），标题是空格形式（AI voice calls）
            forms = {k.lower(), k.lower().replace("-", " ")}
            for f in forms:
                if tl.startswith(f) and len(f) > best_len:
                    best, best_len = k, len(f)
        if best:
            return best
        # 兜底：取标题里「：」前的产品名，反查 cases
        import sqlite3
        name = t.split("：")[0].split(":")[0].strip().lower()
        if not name:
            return None
        try:
            cases = json.load(open(os.path.join(ROOT, "data", "cases.json"), encoding="utf-8"))
            arr = cases if isinstance(cases, list) else list(cases.values())
            for c_ in arr:
                nm = (c_.get("name") or "").strip().lower()
                if nm and (nm == name or name.startswith(nm) or nm.startswith(name)):
                    return c_.get("id")
        except Exception:
            pass
        return None

    todo = []
    for aid, t in items:
        if not is_truncated(t):
            continue
        cid = guess_case(t, aid)
        if not cid:
            continue
        new = ov.get(cid) or TITLE_MAP.get(cid) or ""
        if not new:
            continue
        if not needs_fix(t, new):
            continue
        todo.append((aid, cid, t, new))

    print("\n== 待修（截断 → 完整）==")
    for aid, cid, old, new in todo:
        print("aid=%s case=%s" % (aid, cid))
        print("  旧(%d): %s" % (len(old), old))
        print("  新(%d): %s" % (len(new), new))

    if a.dry:
        print("\n[dry] 共 %d 条待修，未写盘" % len(todo))
        return

    # 真改：view 拿全字段，只换 title，原样回传 opus
    ok = 0
    for aid, cid, old, new in todo:
        try:
            d = B.view_draft(c, aid)
            arg = {
                "type": d.get("type") or 4,
                "template_id": int(d.get("template_id") or 1),
                "category_id": (d.get("category") or {}).get("id") if isinstance(d.get("category"), dict) else B.CATEGORY_ID,
                "title": new,
                "private_pub": d.get("private_pub", 2),
                "reprint": d.get("reprint", 1),
                "original": d.get("original", 0),
                "list_id": 0,
                "comment_selected": 0,
                "up_closed_reply": 0,
                "timer_pub_time": 0,
                "only_fans_level": 0,
                "only_fans_dnd": 0,
                "summary": d.get("summary") or "",
                "article_id": aid,
            }
            opus = d.get("opus")
            if not isinstance(opus, dict):
                print("  ✗ %s opus 格式异常，跳过" % aid)
                continue
            # 只改 opus.title，正文 paragraphs 原样保留
            opus = dict(opus)
            opus["title"] = new
            arg["opus"] = opus
            imgs = d.get("image_urls")
            if imgs:
                arg["image_urls"] = imgs
            r = B.save_draft(c, arg)
            if r.get("code") == 0:
                ok += 1
                print("  ✓ %s → %s" % (aid, new))
            else:
                print("  ✗ %s code=%s msg=%s" % (aid, r.get("code"), r.get("message") or r.get("msg")))
            time.sleep(0.6)
        except Exception as e:
            print("  ✗ %s 异常: %s" % (aid, e))
    print("\n完成：成功 %d / 待修 %d" % (ok, len(todo)))


if __name__ == "__main__":
    main()
