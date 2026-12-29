#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""发布档期：每个平台「今天该发 AI case 还是游戏」。

规则（2026-11-02 用户定）
------------------------
1. 每个平台的内容组合是**两类各一篇**：一篇 AI case、一篇游戏（游戏厅栏目）。
2. 平台日配额只有 1 篇时 ⇒ **按天轮流**：今天发 AI case，隔天发游戏，再隔天 AI …
3. 日配额 ≥2 的平台，可以同一天把两类各发一篇（先补「最近没发过的那类」）。
   **只有两类稿，配额却是 3**（腾讯云）时，两类都发过之后没有「没发过的类」可补：
   第三篇按「上一篇的对面」接着交替（ai→game→ai），不写「补另一类」（2026-11-06 修）。
4. **两类必须交替（2026-11-05 用户定）**：连着两篇同类型（跨日或同日）都算破坏交替。
   轮到的类无稿时**不自动回退另一类**（会连发同类）——正是旧 fallback 让
   B站 11-04/11-05 连发两天 AI case。确要连发同类，显式 `--allow-same-kind` 越过。
5. **轮到无稿 ⇒ 从源补稿，不轮空（2026-11-05 用户定；游戏线 2026-11-18 用户定）**：
   AI 线无现成稿时输出 `need_draft=True`，从案例库挑**收录最久**（verified_at 最早）
   的 eligible case 补写草稿再发布——发的是轮到的类，与交替规则不冲突。四平台走
   `--gen`（gen_case_drafts，选稿 `pick_by_oldest`）；腾讯云只收技术向稿，走人工
   重写流程（参照 mort.md 口径），模板拼装会被驳「技术无关」。
   **游戏线同理（2026-11-18 用户定「没有轮空」）**：轮到游戏但平台产物缺（游戏仓
   源稿在、二版产物没做）⇒ 同样输出 `need_draft=True`，取编号最久的缺产物一期
   （game_all 升序 = 发布时间顺序），产物由 publish_one 按确定性补建命令（BUILD）
   现做——B站一号 build 出 `out/bili/<case>/`，小红书从游戏仓 `platform/xhs.md`
   + `xhs-N.png` 拼 `out/xhs/<case>/`（配图没做的期次如实报缺，不假装能发）。
   只有游戏期**全部发完**（缺产物清单也为空）才算源耗尽 —— 此时输出
   `need_new_draft=True`（2026-12-09 用户裁定：**不是停发理由**，须新写一篇
   再发，不许记阻塞轮空）。`--draft-gaps` / `ledger_health --draft-gaps` 汇总闸
   把「当日该发却无稿轮空、又没补稿重发」判红（rc≠0）；用户明确否决写
   `data/no_draft_waivers.json` 才豁免。`--allow-same-kind` 是显式改发另一类
   的合法出口，不算轮空。

为什么要有这个文件
------------------
在此之前「发哪篇」的判断散落在各处：`send-draft` 只看「存入最久」，
`publish` 只看「本地有没有草稿」，没人管「这个平台上一轮发的是哪一类」。
结果就是 11-02 一天之内头条连发 11 篇游戏厅，AI case 一篇没发；
而其他 8 个平台清一色只有 AI case。规则不落到代码里，下次还会重演。

判据一律**只读各平台台账**，不新增平行台账（避免又一份会漂移的清单）。
唯一例外是 `data/publish_kind_log.json`：头条的游戏厅稿走 `ext-ep-*`，
从来不进 `toutiao_published.json`，只能由这里补记。

用法
----
    python scripts/publish_slot.py                    # 十平台总览（B站一号+二号）
    python scripts/publish_slot.py --platform xhs     # 单平台
    python scripts/publish_slot.py --json             # 给别的脚本吃
    python scripts/publish_slot.py --draft-gaps       # 汇总闸：无稿轮空缺口的 rc
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import db  # noqa: E402  SQLite 统一台账：读端切到 platform_posts 表

# 平台顺序 = 输出顺序，按「主力 → 长尾」排
PLATFORMS = [
    ("wechat", "公众号"),
    ("toutiao", "头条"),
    ("xhs", "小红书"),
    ("bilibili", "B站"),
    ("bilibili2", "B站二"),
    ("cnblogs", "博客园"),
    ("zhihu", "知乎"),
    ("csdn", "CSDN"),
    ("tencentcloud", "腾讯云"),
    ("aliyun", "阿里云"),
    # 阶段 B（2026-12-25）：长尾三平台并入主排期，见 LONGTAIL_EXPANSION_PLAN §3。
    ("oschina", "开源中国"),
    ("segmentfault", "思否"),
    ("51cto", "51CTO"),
]

# 自动排期暂缓（2026-12-26 用户明确「开源中国从自动排期暂缓」）：
# 账号 `AIai87186508` 连续 4 篇不同内容均命中「疑似违规或敏感信息」机审驳回，
# 判定账号级风控、人工复审进行中。此处只从**自动排期**摘除，
# 不删平台登记、不挡手动 `--platform oschina`（过审后仍可单点补发）。
PAUSED_PLATFORMS = frozenset({"oschina"})

# 永久停发（2026-12-28 用户明确「思否已经停了，不要再发了，把这条记住」）：
# 比 PAUSED 硬一整级——自动排期永不选，显式 `--platform segmentfault`、
# 长尾薄封装 longtail_publish、CDP 脚本、sync_longtail 一律拒绝，不留绕过口。
# 恢复须改这里（单一源），不要在各脚本里各自判断。
RETIRED_PLATFORMS = {
    "segmentfault": "2026-12-28 用户明确：思否已停，不再发布",
}


def retired_reason(platform):
    """已永久停发就返回停发说明，否则 None。"""
    return RETIRED_PLATFORMS.get(platform)


def scheduled_platforms(platforms=None):
    """自动排期平台清单；显式指定 platforms 时按其返回（含暂缓平台，供手动查询/补发）。"""
    if platforms:
        want = set(platforms)
        return [(k, cn) for k, cn in PLATFORMS if k in want]
    return [(k, cn) for k, cn in PLATFORMS
            if k not in PAUSED_PLATFORMS and k not in RETIRED_PLATFORMS]


# 单日发布上限。带「实测」的来自被平台挡过的真实报错，其余是保守值。
DAILY_QUOTA = {
    "wechat": 1,        # 订阅号一天 1 次群发
    "toutiao": 3,       # 2026-11-02 禁言后自设护栏（TT_DAILY_MAX 同值）
    "xhs": 1,           # 保守：真上限未测出，按「一天一篇」走
    "bilibili": 1,      # 实测「已达到当日投稿上限」
    # 同一平台的第二个账号：**额度按账号各算各的**（B站 lv0~lv3 每天 1 篇
    # 是按号算的），别以为一号发过了二号就不能发。
    "bilibili2": 1,
    "cnblogs": 2,       # 社区积分每日 3 次发布，留 1 次余量
    "zhihu": 1,         # 保守
    "csdn": 2,          # 实测 400300011「今天发表文章数量已达到限制的2篇」
    "tencentcloud": 3,  # 社区积分细则 901380：每日 3 次
    "aliyun": 1,        # 保守
    # 阶段 B：三家新号/风控敏感，先按每平台 1 篇保守限速
    "oschina": 1,
    "segmentfault": 1,
    "51cto": 1,
}

KIND_LABEL = {"ai": "AI case", "game": "游戏"}


# ---------------------------------------------------------------- 基础工具

def _load(name):
    p = os.path.join(DATA, name)
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:                                   # noqa: BLE001
        return None


def today(day=None):
    return day or time.strftime("%Y-%m-%d")


GAME_PREFIX = "ext-ep-"


def _norm_id(cid):
    """游戏期 id 的两种写法归一：产物侧 `ext-ep-001-x`，台账侧 `ep-001-x`。

    2026-10-30 博客园/知乎两处台账记的是**不带** `ext-` 的写法（post_id 已
    published），而 `game_all()` 只产出 `ext-` 前缀。不归一 ⇒ 已发过的期被
    判成「没发过」，下一轮原样再发一遍（11-03 实测：博客园已发 ep-001，
    仍被选成今日候选，差点重发）。
    """
    cid = str(cid or "").strip()
    if cid.startswith("ext-"):
        # 只剥 "ext-"，保留 "ep-"：ext-ep-001-x → ep-001-x
        return cid[4:]
    return cid


def kind_of(case_id, _extra=None):
    """一篇稿属于哪一类：`game` 还是 `ai`。

    判据：**游戏厅系列**，两种写法都算 —— 产物侧 `ext-ep-NNN-*`、台账侧
    `ep-NNN-*`（见 `_norm_id`）。别拿 cases.json 的 category 猜：那里没有
    「游戏」这个分类，而 `chessigma`（国际象棋）恰恰是正经 AI case，
    按关键词猜会误判。
    """
    cid = str(case_id or "").strip()
    if cid.startswith(GAME_PREFIX):
        return "game"
    if cid.startswith("ep-") and cid[3:6].isdigit() and cid[6:7] == "-":
        return "game"
    extra = _extra if _extra is not None else _kind_log()
    for item in extra.get("game_ids") or []:
        if cid == item:
            return "game"
    return "ai"


def _kind_log():
    d = _load("publish_kind_log.json") or {}
    if not isinstance(d, dict):
        return {}
    return d


# ---------------------------------------------------------------- 台账读取
# 每个 reader 都返回 [(时间字符串, case_id)]，按时间升序。
# 口径：只收**真的发出去了**的记录，草稿不算（草稿不是「发过这一类」）。

def _rows_wechat():
    """公众号已发记录 = DB published ∪ wechat_published.json ∪ wechat_standalone.json。

    ⚠ 三源并集，不能「DB 有就 return」（2026-12-28 事故）：12-25 的
      `ep-010` 扫码成功后补账只写了独立稿台账 `wechat_standalone.json`，
      DB 的 `platform_posts` 与 `wechat_published.json` 都没有它 ⇒ 旧写法
      「DB 有记录就早退」看不见这本账，把已发的 `ep-010` 又列成档期候选
      重发了一篇（同题两篇在线）。已发判据必须与 FIFO 的
      `fifo_dedupe.published_case_ids('wechat')` 同日径：三源并集，只收
      status=published（draft/deleted 不算「发过这一类」）。
    """
    out = []
    conn = db.get_conn()
    try:
        for p in (db.get_posts_by_platform(conn, "wechat", state="published") or []):
            at = p.get("published_at") or p.get("updated_at") or ""
            if at:
                out.append((str(at), p["case_id"]))
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        db.close_conn()
    # JSON 两本：订阅号常规台账 + 旧「游戏厅」独立稿台账（都只收 published）
    for name in ("wechat_published.json", "wechat_standalone.json"):
        d = _load(name) or {}
        for cid, v in d.items():
            if not isinstance(v, dict):
                continue
            if str(v.get("status") or "").strip() != "published":
                continue
            at = v.get("verified_at") or v.get("published_at") or ""
            if at:
                out.append((str(at), cid))
    return out


_PLATFORM_FILE_MAP = {
    "toutiao": "toutiao_published.json",
    "xhs": "xhs_published.json",
    "bilibili": "bili_published.json",
}


def _rows_list(platform, keys=("at", "published_at"), id_keys=("case_id", "id")):
    """通用 list 型台账：优先从 SQLite ledger 读 platform 对应的 published 记录。"""
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, platform, state="published")
        if posts:
            out = []
            for p in posts:
                at = ""
                for k in keys:
                    if p.get(k):
                        at = str(p[k])
                        break
                if not at:
                    # 2026-11-05 修：published_at（真实发表时点）优先于 updated_at
                    # （补账/同步时刻）—— 否则补账记录全被算成「今天发的」，误触日配额。
                    at = p.get("published_at") or p.get("updated_at") or ""
                cid = p["case_id"]
                if at and cid:
                    out.append((at, cid))
            return out
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        db.close_conn()
    # fallback：从 JSON 读（迁移期兼容旧数据）
    fname = _PLATFORM_FILE_MAP.get(platform, platform + "_published.json")
    d = _load(fname) or []
    if isinstance(d, dict):
        d = list(d.values())
    out = []
    for it in d:
        if not isinstance(it, dict):
            continue
        at = ""
        for k in keys:
            if it.get(k):
                at = str(it[k])
                break
        cid = ""
        for k in id_keys:
            if it.get(k):
                cid = str(it[k])
                break
        if at and cid:
            out.append((at, cid))
    return out


def _rows_dict(platform, status_ok=("published",), ts_keys=("ts", "published_ts", "published_at")):
    """cnblogs / zhihu / csdn 那种 {case_id: {...}} 结构。优先从 SQLite ledger 读。"""
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, platform)
        if posts:
            out = []
            for p in posts:
                if status_ok and (p.get("state") or "") not in status_ok:
                    continue
                at = ""
                for k in ts_keys:
                    if p.get(k):
                        at = str(p[k])
                        break
                if not at:
                    # 2026-11-05 修：published_at（真实发表时点）优先于 updated_at
                    # （补账/同步时刻）—— 否则补账记录全被算成「今天发的」，误触日配额。
                    at = p.get("published_at") or p.get("updated_at") or ""
                if at:
                    out.append((at, p["case_id"]))
            return out
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        db.close_conn()
    # fallback：从 JSON 读（迁移期兼容旧数据）
    fname_map = {
        "cnblogs": "cnblogs_drafts.json",
        "zhihu": "zhihu_drafts.json",
        "csdn": "csdn_drafts.json",
    }
    fname = fname_map.get(platform, platform + "_drafts.json")
    d = _load(fname) or {}
    out = []
    for cid, v in d.items():
        if not isinstance(v, dict):
            continue
        if status_ok and (v.get("status") or "") not in status_ok:
            continue
        at = ""
        for k in ts_keys:
            if v.get(k):
                at = str(v[k])
                break
        if at:
            out.append((at, cid))
    return out


def _rows_csdn():
    # csdn_drafts 里 blocked_by_quota 也算「试过但没发出去」，不收
    return _rows_dict("csdn", status_ok=("published",))


def _rows_yun(which):
    """两朵云：优先从 SQLite ledger 读 platform='tencentcloud'/'aliyun' state='published'。"""
    platform = "tencentcloud" if which == "tencentcloud" else "aliyun"
    conn = db.get_conn()
    try:
        posts = db.get_posts_by_platform(conn, platform)
        if posts:
            out = []
            for p in posts:
                if p.get("case_id", "").startswith("__community__"):
                    continue
                if which == "tencentcloud":
                    sent = p.get("state") == "published" or bool(p.get("remote_id"))
                    cand = (p.get("published_at"), p.get("updated_at"))
                else:
                    sent = bool(p.get("published_at") or p.get("remote_id"))
                    cand = (p.get("published_at"), p.get("updated_at"))
                if not sent:
                    continue
                at = next((str(x) for x in cand if x), "")
                out.append((at, p["case_id"]))
            return out
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        db.close_conn()
    # fallback：从 JSON 读（迁移期兼容旧数据）
    d = _load("yun_finalize.json") or {}
    out = []
    for cid, v in d.items():
        if not isinstance(v, dict) or cid.startswith("__community__"):
            continue
        if which == "tencentcloud":
            sent = v.get("tc_state") == "published" or bool(v.get("tc_article"))
            cand = (v.get("tc_published_at"), v.get("tc_state_at"), v.get("updated"))
        else:
            sent = bool(v.get("al_published_at") or v.get("al_article"))
            cand = (v.get("al_published_at"), v.get("al_state_at"), v.get("updated"))
        if not sent:
            continue
        at = next((str(x) for x in cand if x), "")
        out.append((at, cid))
    return out


def _rows_games_bili2():
    """B站二号：**两本账取并集** —— 游戏仓（bridge 写的）+ 本仓 db（send-draft 写的）。

    2026-11-06 补第二本账：二号此前只走 `bridge publish`，记录落在游戏仓
    `data/publish_state.json`，读口也只有 `games_state` 一个。一旦让二号走
    FIFO（`publish_one` 直接 `bilibili_publish.py send-draft`、不经过 bridge），
    发完只写本仓 `platform_posts(platform='bilibili2')`，**游戏仓那本不会多一条**
    ⇒ 档期读不到今天的记录 ⇒ 日配额算成 0、`dedupe` 判「没发过」，重跑就是第二篇。
    两本账各管一段（bridge 写游戏仓、send-draft 写本仓），判据必须取并集；
    `records()` 会按「日期 + 归一 case」去重，同一篇不会算两条。

    读法统一到 `games_state`（2026-11-06）：`publish_one` 的 `dedupe` 闸也在读
    同一个模块，口径不许各写一份。仍归一成产物侧写法 `ext-<slug>`
    （`_norm_id` 会再剥掉 `ext-`）。
    """
    rows = []
    # ① 游戏仓（bridge 路径）
    try:
        import games_state as GS
    except ImportError:
        GS = None
    if GS is not None:
        rows += [(r["at"], "ext-" + r["case"])
                 for r in GS.published("bilibili2") if r["at"]]
    else:
        # 兜底：模块缺失时退回旧读法（宁可能跑，不许静默返回「今天没发过」）——
        # ⚠ 这分支只该在部署残缺时出现，正常路径走上面。
        p = os.path.join(GAMES_ROOT, "data", "publish_state.json")
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:                               # noqa: BLE001
            d = {}
        for slug, art in (d.get("articles") or {}).items():
            r = ((art or {}).get("platforms") or {}).get("bilibili2") or {}
            if r.get("state") != "published":
                continue
            at = str(r.get("published_at") or r.get("verified_at")
                     or r.get("attempted_at") or "")
            if at:
                rows.append((at, "ext-" + slug))
    # ② 本仓 db（FIFO 路径 / send-draft 直发）
    conn = db.get_conn()
    try:
        for p_ in db.get_posts_by_platform(conn, "bilibili2", state="published") or []:
            at = p_.get("published_at") or p_.get("updated_at") or ""
            if at and p_.get("case_id"):
                rows.append((str(at), p_["case_id"]))
    except Exception:                                   # noqa: BLE001
        pass
    finally:
        db.close_conn()
    return rows


READERS = {
    "wechat": _rows_wechat,
    "toutiao": lambda: _rows_list("toutiao"),
    "xhs": lambda: _rows_list("xhs"),
    "bilibili": lambda: _rows_list("bilibili"),
    "bilibili2": lambda: _rows_games_bili2(),
    "cnblogs": lambda: _rows_dict("cnblogs"),
    "zhihu": lambda: _rows_dict("zhihu"),
    "csdn": _rows_csdn,
    "tencentcloud": lambda: _rows_yun("tencentcloud"),
    "aliyun": lambda: _rows_yun("aliyun"),
    "oschina": lambda: _rows_list("oschina"),
    "segmentfault": lambda: _rows_list("segmentfault"),
    "51cto": lambda: _rows_list("51cto"),
}


def records(platform):
    """该平台全部「真发出去了」的记录，升序。

    合并两处来源：平台台账 + `publish_kind_log.json` 的补记
    （头条 ext-ep-* 不进 toutiao_published.json，只能靠补记）。
    """
    rows = []
    try:
        rows = list(READERS[platform]())
    except Exception:                                   # noqa: BLE001
        rows = []
    extra = (_kind_log().get("records") or {}).get(platform) or []
    for it in extra:
        if isinstance(it, dict) and it.get("at") and it.get("case_id"):
            rows.append((str(it["at"]), str(it["case_id"])))
    rows.sort()
    # 同一篇在同一天被记了多条：台账的 `at` + 补账时刻（verified_at）、
    # 台账 + kind_log 补记，都会各算一条。不去重则 `today_count` 虚高 ——
    # 2026-11-06 B站一号就被记成「今日 2 篇」（ep-001 的 13:41 与 13:45）。
    # quota=1 时结论不变，但 quota=2 的平台（博客园/CSDN）会因此少发一篇。
    uniq = {}
    for at, cid in rows:
        uniq.setdefault((at[:10], _norm_id(cid)), (at, cid))
    return sorted(uniq.values())


# ---------------------------------------------------------------- 候选池

# 各平台「稿子长在哪」。判「这一篇能不能发出去」看的是产物在不在，
# 不是「库里有没有这个 case」—— 2026-11-02 之前就是没做这层判断，
# 才会把 11 篇连头条都没做二版的稿子当成「9 个平台都能发」。
PACK = {
    "toutiao": ("out/toutiao", "dir"),
    "bilibili": ("out/bili", "dir"),
    "xhs": ("out/xhs", "dir"),
    "wechat": ("out/articles", "html"),
    "cnblogs": ("drafts/newbatch/cnblogs", "md"),
    "zhihu": ("drafts/newbatch/zhihu", "md"),
    "csdn": ("drafts/newbatch/csdn", "md"),
    "tencentcloud": ("drafts/newbatch/tencentcloud", "md"),
    "aliyun": ("drafts/newbatch/aliyun", "md"),
    "oschina": ("drafts/newbatch/oschina", "md"),
    "segmentfault": ("drafts/newbatch/segmentfault", "md"),
    "51cto": ("drafts/newbatch/51cto", "md"),
}


# 游戏仓：一期游戏稿落 10 份 `content/<slug>/platform/<平台>.md`（2026-11-02 建、
# 11-03 补齐 110 份）。跨仓路径只此一处，`GAMES_ROOT` 可覆盖（换机/CI）。
GAMES_ROOT = os.environ.get("GAMES_ROOT", r"D:/open-source-games")

# 哪些平台的发布脚本是「喂一个 md 文件」（`--file`）。只有这些平台，游戏仓的
# platform/<平台>.md 才算可直接发的产物。
# ⚠ 头条/小红书/B站**不算**：它们 `--case` 打开的是 out/<平台>/<case>/ 那套
# 二版产物（标题模板 + 配图），游戏仓的 md 不能顶替 —— 记进来会让档期以为
# 「有稿」然后发布时打空。
MD_FILE_PLATFORMS = ("csdn", "cnblogs", "zhihu", "tencentcloud", "aliyun",
                     "oschina", "segmentfault", "51cto")


def game_pack(platform, case_id):
    """游戏仓里这一期该平台的平台稿；不存在返回 None。"""
    if platform not in MD_FILE_PLATFORMS:
        return None
    cid = str(case_id or "")
    if not cid.startswith("ext-"):
        return None                                   # AI case 不走这条路
    p = os.path.join(GAMES_ROOT, "content", cid[len("ext-"):],
                     "platform", "%s.md" % platform)
    return p if os.path.isfile(p) else None


def pack_of(platform, case_id):
    """该平台这一篇的产物路径（不存在返回 None）。发布与判档期共用这一个判据。"""
    if platform == "bilibili2":
        cid = str(case_id or "")
        if not cid.startswith("ext-"):
            # AI case（2026-11-15 开通道）：二号没有自己的 AI 产物生成线，
            # 复用一号 `publish --case` **真正发出去的正文源**
            # `out/articles/<cid>.html`（save_via_api → load_article_html）。
            # ⚠ 别指 `out/bili/<cid>/article.html`：那只是 build_one 的二版
            #   片段，不是建草稿读的文件，指过去闸就检查了另一份正文。
            # 两号发的是**不同 case**（ai_pool 排除一号已发）⇒ 不同稿不同标题。
            p = os.path.join(ROOT, "out", "articles", cid + ".html")
            return p if os.path.isfile(p) else None
        # 游戏稿产物是**单文件** `out/articles/<cid>-b2.html`：`-b2` 后缀是防止
        # 两号共用同一个 ext-<slug>.html（谁后摆位谁覆盖，一号会突然发出二号的
        # 免费版，见 bridge.ext_id 注释）。不是目录、也不吃游戏仓 platform/*.md。
        p = os.path.join(ROOT, "out", "articles", cid + "-b2.html")
        if not os.path.isfile(p):
            return None
        # 🚨 2026-12-26 事故：本仓有 ext-ep-021-veloren-b2.html，但游戏仓
        # content/ 与 topics.json 都没有 021 ⇒ 排期选中后 bridge 报「没有这个选题」。
        # 游戏仓就绪是二号游戏稿的必要条件，缺就不算 ready（不进候选池）。
        from platform_shape_guard import guard_b2_game_ready
        return None if guard_b2_game_ready(cid) else p
    spec = PACK.get(platform)
    if spec:
        rel, style = spec
        base = os.path.join(ROOT, rel)
        if style == "dir":
            p = os.path.join(base, case_id)
            if os.path.isdir(p):
                return p
        else:
            p = os.path.join(base, case_id + (".html" if style == "html" else ".md"))
            if os.path.isfile(p):
                return p
    return game_pack(platform, case_id)


def pack_exists(platform, case_id):
    return pack_of(platform, case_id) is not None


def game_all():
    """游戏厅全集：ext-ep-NNN-*，按编号升序（= 发布时间顺序）。"""
    titles = _load("toutiao_titles.json") or {}
    ids = [k for k in titles if str(k).startswith("ext-ep-")]
    if not ids:                                   # 兜底：扫 out/articles
        adir = os.path.join(ROOT, "out", "articles")
        try:
            ids = [f[:-5] for f in os.listdir(adir)
                   if f.startswith("ext-ep-") and f.endswith(".html")
                   and "-b2" not in f]
        except OSError:
            ids = []
    return sorted(ids)


def game_pool(platform, ready_only=True):
    """该平台「还没发过且稿子已就绪」的游戏稿。"""
    # 用归一口径比：台账里可能是 ep-001-x，产物侧是 ext-ep-001-x。
    # 不按 kind_of 过滤 —— 它认得出两种写法，但 sent 里同时混着 AI case，
    # 归一后直接求差更省事（AI case id 不会与 ep-NNN- 撞）。
    sent = {_norm_id(cid) for _, cid in records(platform)}
    ids = [k for k in game_all() if _norm_id(k) not in sent]
    if ready_only:
        ids = [k for k in ids if pack_exists(platform, k)]
    return ids


def game_missing_pack(platform):
    """还没发、但草稿包也没做的游戏稿数量（= 要补的活）。"""
    sent = {_norm_id(cid) for _, cid in records(platform)}
    return [k for k in game_all()
            if _norm_id(k) not in sent and not pack_exists(platform, k)]


# 平台级「题材黑名单」：某些题材在某个平台是**监管/平台硬红线**，不是文案写法
# 能绕的，选稿层就要挡住，根本不进候选池。
#   2026-11-25 立。触发这一幕的是当天 08:15 群发 `betting-tips`（标题「…每日专家
#   投注建议」）后账号收到「公众平台安全助手」通知「账号存在安全风险已被限制使用，
#   需登录 MP 后台用管理员微信验证人脸」。
#   ⚠ 事后核查：违规记录空表、通知中心无处罚、风险操作记录为空、文章公开页正常
#     ⇒ 这是**账号安全类**限制（登录环境/自动化行为），**不是内容处罚**；别把这条
#     黑名单当成「已经证明博彩内容导致封号」的证据。
#   黑名单照旧保留，理由是**平台政策本身**：微信禁止赌博/博彩/预测市场类内容，
#   就算没触发处罚也不值得拿一个只有 9 个粉丝的号去试。
#   同一 case 在技术向平台（CSDN/掘金/博客园）按「海外产品变现模式拆解」口径
#   通常无碍 —— 所以这是**分平台**名单，不是全平台封杀。
# 键＝平台，值＝{case_id: 拒发理由}。
TOPIC_BLOCK = {
    "wechat": {
        "betting-tips": "博彩投注（每日专家投注建议）——微信禁止赌博类内容",
        "jarvis-bet": "AI 体育博彩分析——微信禁止赌博类内容",
        "bettrbot": "自动化黑杰克（赌场游戏）策略——微信禁止赌博类内容",
        "alphascope": "预测市场研究平台——境内预测市场涉赌，微信不予放行",
    },
    "tencentcloud": {
        # 2026-12-06：2803518/2803538/2803547 三版（含去获客化改写）均被
        # 「内容包含广告/引流信息」秒拒，驳回横幅引用句固定指向抵押贷款开头
        # ⇒ 平台把「抵押贷款」主题判金融引流。用户裁定：不发这篇，换稿。
        "harperai": "抵押贷款主题——腾讯云判「广告/引流」连拒 3 次，换稿不发",
        # 2026-12-08：easymix 五次（2792910/2793275/2794842/2794871/2805762）、
        # stan 三次（2805751/2805755/2805764）均判「广告/引流」。改首句、去品牌名、
        # 彻底重写成纯工程稿全部无效 ⇒ 触发点未解（疑似账号/题材级风控）。
        # 用户 21:45 裁定「改太多次还是不通过就不改了」⇒ 永久从候选池剔除。
        "easymix": "腾讯云判「广告/引流」连拒 5 次（含纯工程重写）——用户裁定永久不发",
        "stan": "腾讯云判「广告/引流」连拒 3 次（含纯工程重写）——用户裁定永久不发",
    },
}


def topic_block(platform, case_id):
    """该平台是否禁止这个 case（返回理由，空串＝可以发）。

    两层判据叠加：
      ① 平台级黑名单 `TOPIC_BLOCK`（分平台，如微信博彩、腾讯云 harperai）；
      ② 用户全平台硬禁令（#32 宗教 / #33 口头否决）—— 走 content_ban
         单一源，任何平台、任何路径都不许发。这一层与平台无关，但放在这里
         是因为 `publish_one` 的 `--new`/显式 `--case` 路径只过这道闸；FIFO
         各入口另在选稿处调 content_ban，两处判据同一源。
    """
    why = (TOPIC_BLOCK.get(platform) or {}).get(str(case_id or ""), "")
    if why:
        return why
    try:
        import content_ban as CB
        bad, cb_why = CB.is_banned(case=case_id)
        if bad:
            return cb_why
    except Exception:                                  # noqa: BLE001
        pass
    return ""


def ai_pool(platform, ready_only=True):
    """该平台还没发过的 AI case，按 cases.json 顺序。"""
    sent = {cid for _, cid in records(platform)}
    if platform == "bilibili2":
        # 🚨 两个 B站账号是**独立投稿位**：同一篇 AI case 一号已发、二号再发
        # 就是跨平台同稿（判搬运）。二号候选池要同时排除一号的已发记录。
        # 游戏稿不受影响：ext-ep-* 与 AI case id 不撞，且 game_pool 另算。
        sent |= {cid for _, cid in records("bilibili")}
    cases = _load("cases.json") or []
    # 题材黑名单在**入池处**就剔除（而不是发的时候再拦）：档期、池量、
    # 「无稿补写」挑 oldest 都跟着池走，晚一步拦会出现「以为有稿、发时打空」。
    ids = [c.get("id") for c in cases
           if c.get("id") and c.get("id") not in sent
           and not topic_block(platform, c.get("id"))]
    if ready_only:
        ids = [k for k in ids if pack_exists(platform, k)]
    return ids


# ---------------------------------------------------------------- 决策

# 平台级冻结期（`{平台: 解冻日}`，解冻日当天之前一律不发、不论配额）。
# 头条：**2026-11-02 22:26 起禁言 30 天**（用户 11-11 15:52 订正起始日＝11-02，
# 不存在「11-11 起第二轮」）。旧记载「7 天 / 11-09 到期 / 11-10 解冻」是误读，
# 本地闸曾在 11-10 自动放行过，但账号从 11-02 起一直没解禁。
# 结束日按「起始日 + 天数」同口径推算：11-02 + 30 = 12-02 为最后一天
# ⇒ 本地闸设 12-03（宁可晚一天，与 toutiao_publish.BAN_UNTIL 同值）。
# ⚠ 12-02 是推算值、非通知原文；通知若写明解禁日，改两处常量即可。
# 根因订正见 PRD #141：#133 的「写端点整体不可写」就是这轮禁言，不是独立故障。
# 16:02 用户授权后，仓库内当前生效文案已统一为「11-02 起 30 天」口径。
# 冻结期内连建草稿都不做——写接口同样记账，且禁言期内重复写只会加重处罚。
FROZEN = {
    "toutiao": "2026-12-03",
}


def frozen_until(platform, day=None):
    """还在冻结期就返回解冻日，否则 None。"""
    until = (FROZEN.get(platform) or "").strip()
    return until if until and today(day) < until else None


# 只走单一类型的平台：**不参与「两类交替」**。
#   2026-11-06 加二号时这里曾是 {"bilibili2": "game"}：当时二号只有游戏仓
#   bridge 通道，AI case 没有二号产物 ⇒ 让它交替就会每天轮到空 AI 池、永远
#   blocked，等于一个永远轮不到的发布位。
#   2026-11-15 用户要求「给二号建 AI 通道，像其他平台一样轮流发」：二号 AI
#   稿复用 `out/bili/<cid>/` 二版产物（只发一号没发过的 case，见 ai_pool 的
#   跨账号排除），由 `bilibili_publish.py publish-ai` 在 9224 账号下建草稿 +
#   发表，故解除限制，二号回到通用「两类交替」逻辑。
#   ⚠ 空表保留机制别删：将来若再有「只有一类通道」的平台可直接登记。
ONLY_KINDS = {}


def decide(platform, day=None, allow_same_kind=False):
    """返回今天这个平台该发什么。

    kind: "ai" / "game" / None（今天不该发）
    """
    day = today(day)
    rows = records(platform)
    todays = [r for r in rows if r[0].startswith(day)]
    quota = DAILY_QUOTA.get(platform, 1)
    last = rows[-1] if rows else None
    out = {
        "platform": platform,
        "day": day,
        "quota": quota,
        "today_count": len(todays),
        "today_kinds": sorted({kind_of(cid) for _, cid in todays}),
        "last": {"at": last[0], "case_id": last[1], "kind": kind_of(last[1])} if last else None,
    }

    # 永久停发优先于一切：不计数、不选稿、不看配额
    rs = retired_reason(platform)
    if rs:
        out.update(kind=None, retired=rs, reason="已永久停发：%s" % rs)
        return out

    # 冻结优先于配额：冻结期内不计数、不选稿，直接判「不发」
    fz = frozen_until(platform, day)
    if fz:
        out.update(kind=None, frozen=fz,
                   reason="禁言冻结中，到 %s 才动（11-02 起禁言 30 天）" % fz)
        return out

    if len(todays) >= quota:
        out.update(kind=None, reason="今日已发 %d 篇，达到上限 %d" % (len(todays), quota))
        return out

    if todays:
        # 配额还有剩：优先补今天没发过的那一类
        kinds = set(out["today_kinds"])
        remain = quota - len(todays)
        kinds_s = "、".join(KIND_LABEL[k] for k in sorted(kinds))
        if kinds == {"ai", "game"}:
            # 全库只有两类稿。两类都发过之后（腾讯云配额 3），剩下的配额里
            # **不存在「没发过的类」** —— 第三篇必然同类连发。旧逻辑固定
            # want="game" 且 reason 写「补另一类」：既把原因说反（实际是再发
            # 游戏），也没有按序列交替（上一篇是游戏时就成了连发两篇游戏）。
            # 现在按「上一篇的对面」接着交替（ai→game→ai），理由如实写。
            # 2026-11-06 用户指出。
            prev = kind_of(todays[-1][1])
            want = "game" if prev == "ai" else "ai"
            why = ("今日已发 %s（配额还剩 %d），两类都发过 ⇒ 没有「没发过的类」可补，"
                   "按交替接上一篇（%s）再发 %s" % (
                       kinds_s, remain, KIND_LABEL[prev], KIND_LABEL[want]))
        else:
            want = "game" if "ai" in kinds else "ai"
            why = "今日已发 %s，配额还剩 %d ⇒ 补另一类" % (kinds_s, remain)
    elif last:
        want = "game" if kind_of(last[1]) == "ai" else "ai"
        why = "上次（%s）发的是 %s ⇒ 轮到 %s" % (
            last[0][:10], KIND_LABEL[kind_of(last[1])], KIND_LABEL[want])
    else:
        want, why = "ai", "该平台没有任何发布记录 ⇒ 从 AI case 起步"

    # 单一类型平台：直接定死，不跟昨日/今日的类别走（见 ONLY_KINDS 注释）
    forced = ONLY_KINDS.get(platform)
    if forced:
        why = "该平台只走「%s」单一通道 ⇒ 固定发这一类，不做两类交替" % (
            KIND_LABEL[forced])
        want = forced

    if want == "game":
        pool = game_pool(platform)
        missing = game_missing_pack(platform)
    else:
        pool = ai_pool(platform)
        missing = []

    # 轮到的那一类没稿，分两种（2026-11-05 用户定；游戏线 2026-11-18 用户定）：
    # ① 轮到 AI 且 AI 池空 ⇒ 不轮空、也不回退游戏（破坏交替），输出 need_draft=True，
    #   由 publish_one --gen 从案例库补写「收录最久」的 eligible case（腾讯云走
    #   技术向人工重写，见 gen_case_drafts 模块 docstring 的⛔说明）。
    # ② 轮到游戏且游戏池空 ⇒ **分两种**（2026-11-18 用户定「没有轮空」）：
    #   a. 还有没发过、只是缺平台产物的期次（game_missing_pack 非空）⇒ need_draft=True
    #      从源补产物再发，不轮空、不回退；
    #   b. 游戏期全部发完（缺产物清单也空）⇒ 才算真无稿：须新写一篇（need_new_draft，
    #      2026-12-09 裁定，不轮空）；连发同类要显式 allow_same_kind=True
    #      （实测教训：B站 11-04 AI → 11-05 fallback 又发 AI）。
    if not pool and want == "ai":
        out["need_draft"] = True
        out.update(kind="ai", reason=why + "；「AI case」无现成稿 ⇒ 按「无稿补写」规则"
                                      "从源生成收录最久的一篇（publish_one --gen）")
        return out
    if not pool and want == "game":
        _missing = game_missing_pack(platform)
        if _missing:
            out["need_draft"] = True
            out.update(kind="game",
                       reason=why + "；「游戏」无现成平台产物 ⇒ 按「无稿补写」规则"
                                    "从游戏仓源补产物（缺 %d 篇，取编号最久的一期）"
                                    % len(_missing),
                       candidates=_missing[:5], pool_size=len(_missing),
                       missing_pack=len(_missing))
            return out
        # 游戏期全部发过：源稿耗尽。2026-12-09 用户裁定——这**不是**停发理由，
        # 而是「新写一篇」的触发信号（红线 #6「无稿补稿再发」）。旧版在这里
        # 静默 blocked + kind=None，publish_one 见 kind=None 就打印「今天不发」
        # 收工——B站二号 12-09 就是这么轮空的（用户追问「为什么无稿还是不发」）。
        # 现在显式 need_new_draft=True：调用方必须补新稿再发，或拿用户明确否决。
        alt = "ai" if want == "game" else "game"
        alt_pool = ai_pool(platform) if alt == "ai" else game_pool(platform)
        if alt_pool and allow_same_kind:
            out["fallback"] = "「%s」无稿可发，--allow-same-kind 显式改发 %s（同类连发，破坏交替）" % (
                KIND_LABEL[want], KIND_LABEL[alt])
            want, pool = alt, alt_pool
            missing = []
            why = why + ";" + out["fallback"]
        elif alt_pool:
            # 另一类有稿也不许偷偷回退（会连发同类）。但不再返回「本轮不发」：
            # 要求**新写一篇轮到的类**，与交替规则不冲突。
            out["need_new_draft"] = True
            out.update(kind=want,
                       reason=why + "；「%s」源稿已发完 ⇒ 须新写一篇%s再发（不轮空、"
                                    "不回退；确要改发另一类用 --allow-same-kind，"
                                    "确要停发需用户明确否决）"
                              % (KIND_LABEL[want], KIND_LABEL[want]))
            return out
        else:
            # 两类都空：游戏源发完 + AI case 也缺 ⇒ 同样须补稿，不是停发。
            out["need_new_draft"] = True
            out.update(kind=want,
                       reason=why + "；两类源稿均耗尽 ⇒ 须新写一篇%s再发（不轮空）"
                              % KIND_LABEL[want])
            return out

    out.update(kind=want, reason=why, candidates=pool[:5], pool_size=len(pool))
    if missing:
        out["missing_pack"] = len(missing)
    if not pool:
        # 兜底（当前不可达：上面 not pool 的两类分支都已 return）——万一将来
        # 逻辑变动落到这里，也按红线 #6 走「须新写稿」，绝不退回旧 blocked 轮空。
        out["need_new_draft"] = True
        out.update(kind=want,
                   reason=why + "；无可用稿 ⇒ 须新写一篇%s再发（不轮空）"
                          % KIND_LABEL[want])
    return out


def report(platforms=None, day=None, allow_same_kind=False):
    rows = []
    for key, cn in scheduled_platforms(platforms):
        d = decide(key, day, allow_same_kind=allow_same_kind)
        d["name"] = cn
        rows.append(d)
    return rows


# --- 「无稿跳过」汇总闸（2026-12-09 用户裁定）-----------------------------
# 红线 #6：无稿不是停发理由，是补稿再发的信号。2026-12-09 之前这条只写在
# MEMORY.md，靠「记得」执行，结果 12-06/12-07/12-09 三次被静默轮空
# （最近一次 B站二号「游戏稿耗尽本轮不发」，靠用户追问才补第 16 期）。
# 把判据搬进代码：只要当日档期说「该发」、源稿耗尽须新写，而当天台账里
# 没有真发记录，就记为 outstanding —— 调用方必须补稿重发或显式否决，
# 否则 ledger_health --draft-gaps 报 ERROR（rc≠0）。
WAIVER_FILE = "no_draft_waivers.json"


def _waivers():
    """用户明确否决的 {day: [platform]}；文件不存在=零豁免（最严）。"""
    return _load(WAIVER_FILE) or {}


def outstanding_no_draft(day=None, platforms=None):
    """返回当日「该发却因无稿轮空、又没补稿重发」的平台列表。

    判据（缺一不报）：
      ① decide() 给出 kind 且 need_new_draft=True（源耗尽须新写，非冻结/达上限）；
      ② 当日该平台台账里没有真发记录（补稿重发后自然消失）；
      ③ 不在 WAIVER_FILE 的当日豁免名单（用户明确否决才豁免）。
    """
    day = today(day)
    waived = set((_waivers().get(day) or []))
    out = []
    for key, cn in scheduled_platforms(platforms):
        if key in waived:
            continue
        d = decide(key, day)
        if not d.get("need_new_draft") or not d.get("kind"):
            continue
        todays = [r for r in records(key) if r[0].startswith(day)]
        if todays:
            continue                      # 已补稿重发 ⇒ 缺口已消解
        out.append({"platform": key, "name": cn, "kind": d["kind"],
                    "reason": d.get("reason", "")})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="发布档期：今天每个平台该发 AI case 还是游戏")
    ap.add_argument("--platform", action="append", help="只看某平台（可多次）")
    ap.add_argument("--day", help="预演某天（YYYY-MM-DD），默认今天")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--allow-same-kind", action="store_true",
                    help="轮到的类无稿时显式回退另一类（连发同类，破坏交替，默认拦）")
    ap.add_argument("--draft-gaps", action="store_true",
                    help="汇总闸：当日「该发却因无稿轮空且没补稿重发」的平台，"
                         "有则 rc=1（红线 #6；用户否决写 data/no_draft_waivers.json 豁免）")
    args = ap.parse_args(argv)

    if args.draft_gaps:
        gaps = outstanding_no_draft(args.day, args.platform)
        if not gaps:
            print("✓ %s 无「无稿轮空」缺口" % today(args.day))
            return 0
        print("✗ %s 有 %d 个平台该发却因无稿轮空、且没补稿重发（红线 #6）："
              % (today(args.day), len(gaps)))
        for g in gaps:
            print("  · %s：%s" % (g["name"], g["reason"]))
        print("  ⇒ 须新写一篇再发；确要停发须用户明确否决并记入 "
              "data/no_draft_waivers.json（%s: [平台]）" % today(args.day))
        return 1

    rows = report(args.platform, args.day, allow_same_kind=args.allow_same_kind)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    print("档期 %s ｜ 规则：两类交替（配额 1 的平台按天轮流；配额 ≥2 的先补没发过的类，"
          "两类都发过后接着交替）\n" % today(args.day))
    print("%-8s %-6s %-6s %-12s %-12s %s" % ("平台", "今日", "上限", "上次发的", "今天该发", "依据 / 缺口"))
    print("-" * 104)
    for d in rows:
        today_s = "%d 篇" % d["today_count"] if d["today_count"] else "—"
        last_s = KIND_LABEL[d["last"]["kind"]] if d["last"] else "无记录"
        if d["last"]:
            last_s += " " + d["last"]["at"][5:10]
        want = KIND_LABEL[d["kind"]] if d["kind"] else "不发"
        print("%-8s %-6s %-6s %-12s %-12s %s" % (
            d["name"], today_s, d["quota"], last_s, want, d["reason"]))
        if d.get("need_new_draft"):
            print("         └ 🔴 NEED_NEW_DRAFT：源稿耗尽，须新写一篇%s再发，"
                  "不许记阻塞轮空（补稿后重跑；或用户明确否决）"
                  % KIND_LABEL.get(d.get("kind") or "", "稿"))
        if d.get("blocked"):
            print("         └ ⚠ %s" % d["blocked"])
        elif d.get("missing_pack"):
            print("         └ 另有 %d 篇游戏稿未发、且该平台稿未生成" % d["missing_pack"])
        if d.get("candidates"):
            head = ", ".join(d["candidates"][:3])
            print("         └ 可发（%d 篇）：%s%s" % (
                d.get("pool_size") or 0, head,
                " …" if (d.get("pool_size") or 0) > 3 else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
