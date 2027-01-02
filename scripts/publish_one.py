#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一条命令走完「选平台 → 选稿 → 过闸 → 发布 → 回读 → 台账」。

为什么有它
----------
十平台（B站一号+二号）的发布能力早就有了，但**每次都重头攒一遍**：先跑 `publish_slot.py` 看今天
该发哪一类，再自己判断该用哪个脚本、带哪些参数、要不要先跑 katex/合规/去导流、
发完去哪个台账查是不是真落了。判断散在 9 个脚本的 argparse 和各篇
`PLAYBOOK-*.md` 里，一次发布要读四五个文件 —— 这就是这个入口要收掉的东西。

它**不重写任何平台逻辑**：CDP 选择器、封面注入、草稿箱点击全留在原脚本里
（那是几个月的踩坑沉淀）。这里只做三件事：

1. 把「今天这个平台该发哪篇」交给 `publish_slot.decide()`（唯一档期事实源）；
2. 把「发布前必过的闸」串成一条固定流水线（缺一条就是事故，见下表）；
3. 把「哪个平台用哪条命令、发完去哪回读」固化成一张表（`SPEC`）。

## 闸（缺一条都是真出过的事故）

| 闸 | 拦什么 | 谁提供 |
|---|---|---|
| `dedupe` | 该 case 在本平台已发过 / 已有远端草稿 / 长尾台账已有建稿批次 | `publish_guard.check_dupe()` |
| `draft` | 稿子产物不存在（没稿不许发） | 本文件 |
| `link` | 自家域名/索引站口气/引流话术 | `link_hygiene.scan()` |
| `katex` | KaTeX 平台 `$` 把数字吃成公式 | `katex_money_fix.scan_file()` |
| `tt` | 头条社区规范 block 级命中 | `tt_compliance.scan()` |
| `genre` | 腾讯云只收技术向：标题带金额/MRR 必被驳 | 本文件 |
| `tcpromo` | 腾讯云推广引流闸：首段产品名直出 / 下载试用导流话术 / 商业运营视角 | `tc_content_guard.check()` |
| `title` | 标题超平台上限 / 硬截断 / 空壳模板 / AI 套话 / 金额与 `$` | `publish_guard.scan_title()` |
| `template` | 管线水印 / 罐头来源句 / 每篇同一串栏目 / 知乎导流 | `publish_guard.scan_content()` |
| `preflight` | 发前内容质检：注释被 escape 成可见文本 / 公众号裸样式 / 无 h2 / 薄稿（按形态选字数口径） | `publish_preflight.check()` |
| `cover` | 本地无封面资源，或发布命令没带 `--cover` | `publish_guard.check_cover()` |
| `cover_remote` | 平台侧封面字段为空 / 回读证据已失效 / 回读模块挂了 | `cover_verify.verify()` |
| `remote` | 两朵云没有远端草稿 id（还没上传过） | `data/yun_finalize.json` |

🚨 **判据读不到 = 拦，不是「跳过」**（2026-12-04 统一口径）。产物是目录时
按 `article.html → note.md → note.json` 找正文真扫；`katex`/`rules` 这类只读 md
的闸遇到非 md 产物判失败，不再静默跳过；闸表为空（`GATES[x] == []`）也判失败
—— 「没验过」和「验过没问题」必须是两种结果。

⚠ `cover` 闸只保证「本地有资源 + 命令会带参数」；**平台侧封面是否真的落库**
必须按 `VERIFY_HINT` 回读（腾讯云 `tc_manage.py status`、CSDN `csdn_list_drafts.py`）。
本地有 PNG ≠ 封面已设置 —— 2026-11-04 CSDN 三篇草稿就是这么裸着进去的。

发表后还有一道 `_check_mirror_after_publish()`：只读调用 `ledger_mirror_check.run()`，
确认 `yun_finalize.json` / `publish_manifest.json` 与 `ledger.db` 零差异，漂移即拦截并
返回 1（与 pre-commit 第 6/7 道真值闸同一口径）。

## 用法

    python scripts/publish_one.py                     # 今日计划（只读，不碰浏览器）
    python scripts/publish_one.py --json              # 机器可读
    python scripts/publish_one.py --platform csdn     # 该平台今天该发的那篇：先干跑
    python scripts/publish_one.py --platform csdn --yes    # 真发
    python scripts/publish_one.py --platform tencentcloud --case chessigma --yes
    python scripts/publish_one.py --all --yes         # 今天该发的平台全发（串行）

退出码：0 = 计划/成功；1 = 被闸拦下或发布失败；2 = 参数错误（argparse）；
         4 = NEED_NEW_DRAFT（源稿耗尽，须新写一篇再发——不是失败，别当「今天不发」）。

⚠ 默认**干跑**：不加 `--yes` 只打印闸结果和将要执行的命令。真发一律逐平台来，
别拿一批去赌 —— 各平台的限额与审核是独立账本，一起失败时说不清是谁的锅。
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

from _bootstrap import DATA, ROOT, SCRIPTS  # noqa: E402  统一入口样板（P1-1）

import atomicio                                                          # noqa: E402
import db  # noqa: E402  SQLite 统一台账：两朵云发布记录读 platform_posts (platform='tencentcloud'/'aliyun')

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import csdn_rules as CR          # noqa: E402
import katex_money_fix as KX      # noqa: E402
import link_hygiene as LH         # noqa: E402
import publish_guard as G         # noqa: E402  幂等/标题/形态/封面 单一判据源（只读）
import publish_slot as SLOT       # noqa: E402
import tt_compliance as TT        # noqa: E402

PY = sys.executable or "python"

# 游戏仓：游戏稿的平台产物在那边（一期 10 份 platform/*.md）。跨仓引用只此一处，
# 用环境变量可覆盖（CI/换机时不必改代码）。
# ⚠ 真正的跨仓判据在 publish_slot.GAMES_ROOT（pack_of 在那里）；这里只用于
# 把路径显示成「游戏仓:xxx」，两处默认值必须一致。
GAMES_ROOT = os.environ.get("GAMES_ROOT", r"D:/open-source-games")

# --gen 可按需生成 AI 稿的平台（= gen_case_drafts.PLATFORMS，腾讯云/阿里云技术向
# 稿另有流程不在内）。注意 aliyun 在 gen 里能出「商业拆解」骨架，但要走
# 腾讯云体裁口径时仍需人工技术向重写 —— 现在阿里云过审口径与博客园一致，先放行。
GEN_PLATFORMS = ("cnblogs", "zhihu", "csdn", "aliyun",
                 "oschina", "segmentfault", "51cto")

# 阶段 B（2026-12-25）：长尾三平台统一走 `longtail_publish.py` 薄封装
LONGTAIL_PLATFORMS = ("oschina", "segmentfault", "51cto")
GEN_SCRIPT = os.path.join(SCRIPTS, "gen_case_drafts.py")

# 平台 → 平台稿文件名（游戏仓 content/<slug>/platform/<file>）
GAME_FILE = {
    "wechat": "wechat.md", "toutiao": "toutiao.md", "xhs": "xhs.md",
    "bilibili": "bilibili.md", "cnblogs": "cnblogs.md", "zhihu": "zhihu.md",
    "csdn": "csdn.md", "tencentcloud": "tencentcloud.md", "aliyun": "aliyun.md",
    "oschina": "oschina.md", "segmentfault": "segmentfault.md", "51cto": "51cto.md",
    # 🚨 二号**发布时不读这个文件**：它走 bridge 从免费变体（article-free.md）
    #   生成 `out/articles/<cid>-b2.html`。这里登记只为「平台表不留洞」
    #   （test_publish_one 要求每平台四张表齐全），改了它不影响二号发布。
    "bilibili2": "bilibili2.md",
}

# 发布终点：draft = 脚本只能到草稿（后台还得人点一下），published = 真发表
TERMINAL = {
    # FIFO 默认路径是 send（真发表，但需管理员微信扫码）；只有 --new 新写才是草稿。
    "wechat": "published",
    "toutiao": "published",
    "xhs": "published",
    "bilibili": "published",
    "bilibili2": "published",   # 走游戏仓 bridge，发表完自己回读补账
    "cnblogs": "published",
    "zhihu": "published",    # 2026-11-19 用户裁定：终点=发表（推翻 PRD #25「终点=草稿」）。
                             # 规则：每天一篇消化积压——优先发台账最久 draft，箱空才按
                             # 档期新写（zhihu_publish draft 建稿后自动 PUT publish）。
                             # publish 端点已实测可用（zhihu_publish.publish_draft）。
    "csdn": "published",
    "tencentcloud": "published",
    "aliyun": "published",
    "oschina": "published",        # 阶段 B：统一薄封装存草稿→核对→发表→双回读→落账
    "segmentfault": "published",
    "51cto": "published",
}

# 每平台必过的闸（顺序即执行顺序）
# 🚨 2026-11-04：`dedupe` / `title` / `template` / `cover` 补到**全部平台**。
#   2026-11-06 加入 B站二号（bilibili2），闸与一号同一套。
#   此前只有 4 个平台有 cover 闸、0 个平台有 case 级去重，B站/小红书的
#   FIFO 分支更是一条闸都不进 —— 重复草稿与裸图就是从这两处漏出去的。
#   🚨 2026-12-14：全平台加 `preflight`（发前内容质检）——把当天四类「发完才
#   发现」的内容事故（注释被渲染成可见文本 / 样式丢 / 分段无主次 / 薄稿）挡在
#   发布前。判据单一源在 scripts/publish_preflight.py，本文件只包一层 (ok, detail)。
#   封面不在这里重复（已有 cover + cover_remote 两道）。
# 🚨 2026-12-14 P0-2：闸表单一源。此前 10 个平台各写一份几乎相同的清单，
#   加一道全平台闸要改 10 行；改成 `BASE_GATES`（全平台共有）+ `EXTRA_GATES`
#   （平台特有）由 `_build_gates()` 拼出，行为与改前**逐平台完全一致**
#   （test_publish_one.TestGateTable.test_gates_match_baseline_20261214 钉死）。
#   新增平台只要进 `TERMINAL` 就自动带全套基础闸，不再有「漏写 GATES 条目」的洞。
# 所有平台共有的闸（顺序即执行顺序）
BASE_GATES = ("dedupe", "draft", "link", "title", "template", "preflight",
              "cover", "cover_remote")

# 平台特有的闸：键=平台，值=该平台在 BASE 之外额外要过的闸。
EXTRA_GATES = {
    "toutiao": ("tt",),                       # 头条社区规范（11-02 禁言根因）
    "csdn": ("katex", "rules"),               # KaTeX + CSDN 创作规范
    "tencentcloud": ("katex", "genre", "tcpromo", "remote"),  # + 体裁闸 + 引流闸 + 远端草稿闸
    "aliyun": ("katex", "remote"),
}

# 全量闸的唯一次序。BASE 与 EXTRA 都按这张表归位（声明顺序不影响执行顺序），
# 新增一道闸必须先在表里登记位置。
GATE_ORDER = (
    "dedupe", "draft", "link", "katex", "tt", "genre", "tcpromo", "rules",
    "title", "template", "preflight", "cover", "cover_remote", "remote",
)


def _build_gates():
    """按「BASE_GATES ∪ EXTRA_GATES[平台]」在 GATE_ORDER 里的位置生成 GATES。

    表写错（平台/闸名没登记）直接抛错，别等发布当天才发现某道闸静默消失。
    """
    base = set(BASE_GATES)
    unknown = (base | {g for v in EXTRA_GATES.values() for g in v}) - set(GATE_ORDER)
    if unknown:
        raise ValueError("闸表引用了未在 GATE_ORDER 登记的闸：%s" % sorted(unknown))
    unknown_plat = set(EXTRA_GATES) - set(TERMINAL)
    if unknown_plat:
        raise ValueError("EXTRA_GATES 引用了未在 TERMINAL 登记的平台：%s"
                         % sorted(unknown_plat))
    out = {}
    for platform in TERMINAL:
        extra = set(EXTRA_GATES.get(platform, ()))
        out[platform] = [g for g in GATE_ORDER if g in base or g in extra]
    return out


GATES = _build_gates()

# 缺产物时的补建命令（确定性产物才有：排版/二版图，不含 AI 改写）
BUILD = {
    "toutiao": lambda case: ["toutiao_publish.py", "build", "--case", case],
    "bilibili": lambda case: ["bilibili_publish.py", "build", "--case", case],
    "xhs": lambda case: ["xhs_publish.py", "build", "--case", case],
}

# 回读：发完去哪查「是不是真落了」
VERIFY_HINT = {
    "wechat": "FIFO：已发表列表按标题命中 + 台账 status=published（发布模式需扫码）；"
              "--new 路径只到草稿，群发仍要后台点",
    "toutiao": "「已发表」列表按标题命中才算成功（内容管理里的草稿不算）",
    "xhs": "data/xhs_published.json 按标题；创作中心笔记列表复核",
    "bilibili": "data/bili_published.json + 创作中心稿件列表",
    "bilibili2": "匿名空间文章 API（mid 409825959）按标题命中 + 同接口 "
                 "summary/words/image_urls 核正文与封面；B站 opus 公开页是 SPA 壳、"
                 "匿名 GET 与 CDP 渲染都拿不到正文，别拿 200 当正文回读。"
                 "台账 platform_posts(platform='bilibili2', state=published)"
                 "（aid 会重分配，不按 aid 判）",
    "cnblogs": "python scripts/cnblogs_publish.py list --n 5",
    "zhihu": "登录态已发表列表命中（zhihu_creator.py articles）+ 草稿箱移出"
             "（zhihu_creator.py list）；匿名公开页被知乎反爬全挡"
             "（API 404 / curl 403 / 无头渲染 40362），不可当回读通道。"
             "台账 platform_posts(platform='zhihu', state='published')",
    "csdn": "python scripts/csdn_publish.py list --query <标题片段>",
    "tencentcloud": "脚本内已校验封面落库；python scripts/tc_manage.py status",
    "aliyun": "data/yun_finalize.json 的 al_draft；公开文章页复核",
    "oschina": "创作中心文章管理按标题命中 + 匿名无头渲染公开页正文可见且无"
               "『未通过/审核中』横幅（匿名 GET 是 SPA 壳，不可当正文证据；"
               "账号级风控需人工申诉后复核），双回读通过才记 published",
    "segmentfault": "登录态专栏文章页按标题命中且正文可见 + 匿名公开页正文回读"
                    "（匿名 404/410 多为审核态或 WAF，按红线 #18 保持 auditing）",
    "51cto": "创作中心纯 HTTP 读（scripts/cto_http_read.py，不占 9333 lane）："
             "公开列表按标题唯一命中 + 待审核(0)/未通过(0) + type/is_hide 辅助判态；"
             "匿名页 EdgeOne JS 挑战不作判据，未过记 auditing 由 "
             "audit_pending_recheck 下一轮自动补回读",
}

MONEY_WORDS = ("MRR", "mrr", "月入", "月收入", "营收", "ARR", "美金", "美元",
               "$", "¥", "赚了", "变现", "付费率")


# ---------------------------------------------------------------- 台账 / 稿件

def _load(name):
    p = os.path.join(DATA, name)
    try:
        return atomicio.read_json(p, default={})
    except (OSError, ValueError):
        return {}


def pack_path(platform, case):
    """该平台这一篇的产物路径；没有就 None。

    判据只有一份：`publish_slot.pack_of()`（AI case 与游戏稿、本地与游戏仓
    两条来源都在那儿统一）。这里不另写一套，免得档期说「有稿」、发布说「没有」。
    """
    return SLOT.pack_of(platform, case) if case else None


def _html_of(path):
    """所有闸都作用于「真正要发出去的正文」：公众号发 HTML，其余发 markdown。"""
    if not path:
        return "", False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return "", False
    if path.lower().endswith((".html", ".htm")):
        return raw, True
    return raw, False


def _scrub_pack_before_publish(pack, case=None):
    """真发前把本次待发 pack 的来源元叙述改掉并写回。返回清掉的处数（0=无需改）。

    🚨 单一源：范围守门 / 改写 / 破损守卫全部委托 `meta_scrub.scrub_file()`，
    不在发布侧另写判据。已发布(out/ 或 case 已 published)一律不动（红线 #35）；
    只读探测（run_gates 默认）不调本函数（红线 #13）。
    支持 md / html / note.json（只改 title/body/desc/content 字段）。
    """
    if not pack:
        return 0
    import meta_scrub as MS
    paths = []
    if os.path.isdir(pack):
        for name in ("article.html", "note.md", "note.json"):
            p = os.path.join(pack, name)
            if os.path.isfile(p):
                paths.append(p)
    elif os.path.isfile(pack):
        paths.append(pack)
    total = 0
    for p in paths:
        ok, _reason = MS.scrub_target_allowed(p, case=case, pending=True)
        if not ok:
            continue
        if p.lower().endswith(".json"):
            try:
                old = open(p, encoding="utf-8").read()
                d = json.loads(old)
            except Exception:
                continue
            changed = False
            for k in ("title", "body", "desc", "content"):
                if isinstance(d.get(k), str):
                    new, h = MS.scrub(d[k])
                    if h:
                        safe, reason = MS.scrub_result_safe(d[k], new)
                        if not safe:
                            print("  ↻ 跳过清洗 %s: %s" % (p, reason))
                            continue
                        d[k] = new
                        total += h
                        changed = True
            if changed:
                with open(p, "w", encoding="utf-8", newline="") as f:
                    json.dump(d, f, ensure_ascii=False, indent=2)
                    f.write("\n")
            continue
        new, hits, reason = MS.scrub_file(p, case=case, pending=True, apply=True)
        if reason:
            print("  ↻ 跳过清洗 %s: %s" % (p, reason))
            continue
        total += hits
    return total


def cover_of(case):
    """封面资源查找链委托给 `publish_guard.cover_of()`（单一真理）。

    旧实现只查 `out/toutiao/<case>/cover.*`，而头条题图其实是
    `out/xhs/<case>/card-1.png`，漏掉就会把「有封面」误判成「没有」。
    """
    return G.cover_of(case)


# ---------------------------------------------------------------- 闸

def _gate_draft(platform, case, pack, **kw):
    if pack:
        return True, pack.replace(ROOT + os.sep, "").replace(GAMES_ROOT + "/", "游戏仓:")
    b = BUILD.get(platform)
    if b:
        return False, "缺产物，可补建：python scripts/%s" % " ".join(b(case))
    return False, ("缺产物且无确定性补建路径（正文要 AI 写）⇒ 先补稿："
                   "drafts/newbatch/%s/%s.md 或游戏仓 platform/%s"
                   % (platform, case, GAME_FILE.get(platform, "?")))


def _pack_body(pack):
    """读产物的**真实正文**，目录产物按 `article.html → note.md → note.json` 找。

    头条的正文在 `<dir>/article.html`，小红书在 `note.json` 的 body 里。
    改前 `_gate_tt` 直接 `_html_of(dir)` —— 打开目录抛 OSError、返回 ""，
    `TT.scan("")` 命中 0 ⇒ 打印「干净」。头条那一道合规闸对目录产物
    **从来没验过一个字**（2026-12-04 审计）。

    返回 `(text, is_html, src)`；找不到返回 `("", False, None)`。
    """
    if not pack:
        return "", False, None
    if not os.path.isdir(pack):
        text, is_html = _html_of(pack)
        return text, is_html, (pack if text.strip() else None)
    for name in ("article.html", "note.md"):
        p = os.path.join(pack, name)
        if os.path.isfile(p):
            text, is_html = _html_of(p)
            if text.strip():
                return text, is_html, p
    p = os.path.join(pack, "note.json")
    if os.path.isfile(p):
        d = G._load_json(p, {}) or {}
        if isinstance(d, dict):
            text = "\n".join(str(d.get(k) or "")
                             for k in ("title", "body", "desc", "content"))
            if text.strip():
                return text, False, p
    return "", False, None


def _gate_link(platform, case, pack, **kw):
    text, is_html, src = _pack_body(pack)
    if not text.strip():
        # 「读不到正文」有两种，方向相反，不能都判干净：
        #   · 目录产物（头条/小红书/B站的二版）正文由发布脚本现算，静态这里
        #     本来就取不到 —— 如实说「闸未生效」，别冒充「干净」；
        #   · pack 是文件却读不出内容（权限/编码/被锁）是真错误 —— 拦。
        # 2026-12-04 实证：改前两者都返回 (True, "干净")，`LH.scan("")`
        # 命中 0 条 ⇒ 没检查过的稿子被盖上「干净」的章。
        if pack and os.path.isdir(pack):
            return False, ("目录产物里找不到正文（article.html/note.md/note.json）"
                           "⇒ 链接闸未生效，先重建产物")
        return False, ("正文读不到（%s）⇒ 链接闸未生效，不能判「干净」"
                       % (os.path.basename(str(pack)) if pack else "pack 为空"))
    hits = LH.scan(text)
    if hits:
        return False, "%d 处营销推广痕迹（%s）⇒ scripts/link_hygiene.py --strip 修" % (
            len(hits), hits[0][0])
    return True, "干净（%s）" % os.path.basename(src)


def _gate_katex(platform, case, pack, **kw):
    if not pack:
        return False, "没有产物路径 ⇒ 公式闸无法生效（先补稿：--gen 或 build）"
    if not pack.lower().endswith(".md"):
        # 该闸只读 md（csdn/腾讯云/阿里云的产物规格是 md）。产物换成 html 时
        # 静默「跳过」= 这道闸从此不存在，且日志里是个绿色 ✓。
        return False, ("产物不是 md（%s）⇒ 公式闸无法生效，不能当验过"
                       % os.path.basename(str(pack)))
    hits = KX.scan_file(pack)
    if hits:
        return False, "%d 处 `$N` 会被吃成公式（例 %s）⇒ scripts/katex_money_fix.py %s --go" % (
            len(hits), hits[0], os.path.relpath(pack, ROOT))
    return True, "无 `$N`"


def _gate_tt(platform, case, pack, **kw):
    text, is_html, src = _pack_body(pack)
    if not text.strip():
        return False, ("正文读不到（%s）⇒ 头条合规闸未生效，不能当干净"
                       % (os.path.basename(str(pack)) if pack else "pack 为空"))
    fs = TT.scan(text, is_html=is_html)
    level = TT.worst(fs)
    if level == "block":
        bad = [f for f in fs if f.level == "block"]
        return False, "%d 条 block（%s）⇒ scripts/tt_compliance.py --fix" % (
            len(bad), bad[0].label)
    if level == "warn":
        return True, "warn %d 条（不拦，但别当没看见）" % len([f for f in fs if f.level == "warn"])
    return True, "干净（%s）" % os.path.basename(src)


def _gate_genre(platform, case, pack, **kw):
    # 取不到 h1 时改前拿 case id 顶替去扫金额词 —— 那是空转：case id 里永远
    # 不会有「$」「付费」，闸恒过，日志还写「技术向标题：<case>」。
    head = G.title_of(pack) if pack else ""
    if not head:
        return False, ("取不到标题（%s）⇒ 体裁闸无法生效；别拿 case id 顶替"
                       % (os.path.basename(str(pack)) if pack else "pack 为空"))
    hit = [w for w in MONEY_WORDS if w in head]
    if hit:
        return False, "标题含「%s」⇒ 腾讯云只收技术向（商务体两篇全被驳）" % hit[0]
    return True, "技术向标题：%s" % head[:24]


def _gate_tcpromo(platform, case, pack, **kw):
    """腾讯云推广引流闸：官方《内容推荐审核规范》零容忍第 6 条 + 投稿指南。

    判据单一源在 `tc_content_guard.check()`；这里只负责取标题/正文/摘要。
    此前 genre 闸只查标题金额词，放过了整篇围绕第三方商业工具展开的产品宣传稿
    （2026-12-22 的 2818056 被机审判「内容包含广告/引流信息」）。
    """
    if not pack:
        return False, "没有产物路径 ⇒ 腾讯云引流闸无法生效（先补稿）"
    try:
        import tc_content_guard as TCG
    except Exception as e:                                 # noqa: BLE001
        return False, "腾讯云引流判据模块不可用（%s）⇒ 不能当通过" % str(e)[:80]
    text, is_html, _src = _pack_body(pack)
    title = G.title_of(pack)
    body = re.sub(r"<!--.*?-->", "", text or "", flags=re.S)
    if is_html:
        body = re.sub(r"<[^>]+>", " ", body)
    body = re.sub(r"^\s*#{1,6}\s+.*$", "", body or "", flags=re.M).strip()
    abstract = next((p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()), "")
    return TCG.check(title, body, abstract)


def _gate_cover(platform, case, pack, **kw):
    """封面：本地有资源 + 对 `--file` 平台确认发布命令真的带 `--cover`。

    只查本地 PNG 是不够的：2026-11-04 CSDN 三篇草稿「本地有图、平台侧
    coverImage 全空」，因为封面没随 `saveArticle` 一次提交。
    """
    c = G.check_cover(platform, case)
    if not c["ok"]:
        return False, c["detail"]
    if platform in G.COVER_ARG_PLATFORMS:
        cmd = build_cmd(platform, case, pack, True)
        if "--cover" not in cmd:
            return False, "发布命令没带 --cover ⇒ 本地有图也不会落到平台侧"
        return True, "%s ｜ 命令已带 --cover" % c["detail"]
    return True, c["detail"]


def _gate_cover_remote(platform, case, pack, **kw):
    """封面回读：平台侧到底有没有封面（`scripts/cover_verify.py`）。

    `_gate_cover` 是**静态**的（本地有没有图、命令带不带 --cover），
    这一道是**动态**的（平台侧字段读出来是什么）。

    三种「没读到」不再一律放行（2026-12-04 审计）：
      · 回读模块挂了 ⇒ 拦（这一道没跑，不是「没问题」）；
      · 台账**有记录**但 `verify()` 降级成 unknown（过期 / 属于别的文章 id /
        探针失败）⇒ 拦 —— 那是「以前读过、现在证据失效」，不是首发；
      · `none` / `local` ⇒ 该平台根本没有独立封面字段，闸不适用，放行但写明。
    真正放行的只有一种 unknown：**从没读过**（新稿首发的正常状态），
    并且必须提示「发后立刻 record/live」，不许说「干净」。
    """
    try:
        import cover_verify as CV
    except Exception as e:                                 # noqa: BLE001
        return False, ("封面回读模块不可用（%s）⇒ 平台侧有没有封面无法判，"
                       "不能当「没记录=通过」发" % str(e)[:60])
    v = CV.verify(platform, case)
    if v["state"] == "ok":
        return True, "平台侧已落库：%s" % v["evidence"][:70]
    if v["state"] == "empty":
        return False, ("%s ⇒ 补封面后再发，别把裸图发出去"
                       % v["detail"][:150])
    if v["state"] in ("none", "local"):
        return True, "该平台无独立封面字段（不适用）：%s" % v["detail"][:110]
    rec = CV.get_record(case, platform)
    if rec:
        return False, ("有回读记录但已失效/不属于本篇（%s）⇒ 重跑 cover_verify "
                       "--live 或 --record 后再发，别拿旧证据当通过"
                       % v["detail"][:130])
    return True, ("未回读（新稿首发正常态）：%s；发完立刻 cover_verify "
                  "--record/--live 把证据记上" % v["detail"][:110])


def _gate_dedupe(platform, case, pack, force=False, allow_existing_draft=False,
                 **kw):
    """case 级幂等：已发过 / 已有远端草稿都不许再来一次。

    `--force` 只绕这一道闸（补发确有其事），且必须显式给；标题/形态/封面
    三道不许绕 —— 那是内容质量，不是「要不要重发」的选择题。

    `allow_existing_draft`：两朵云「发已有草稿」的正道（显式 `--al-draft` /
    `--tc-draft`）走这里，只把「草稿已存在」判成复用；published/auditing 仍拦。
    """
    r = G.check_dupe(platform, case, allow_existing_draft=allow_existing_draft)
    degraded = r.get("level") == "db-unknown"
    if r["ok"] and degraded:
        # `check_dupe` 对「台账读不到」是放行的（B站二号的真相在游戏仓，本地
        # 库缺失属正常）。但**发布闸**这一侧要收紧：判重只做了兜底那几路，
        # 「查不到」不能当「没发过」。--force 仍是显式逃生口。
        if force:
            return True, "⚠ 判重不完整，显式 --force 放行（%s）" % r["detail"]
        return False, ("判重不完整：%s。修好台账再发；确属补发用 --force（会留痕）"
                       % r["detail"])
    if r["ok"]:
        return True, r["detail"]
    if force:
        return True, "⚠ 显式 --force 放行（%s）" % r["detail"]
    return False, r["detail"]


def _gate_title(platform, case, pack, **kw):
    """标题：平台上限 / 硬截断 / 空壳模板 / AI 套话 / 金额与 `$`。"""
    from ext_ep_title import title_for
    t = G.title_of(pack)
    # ext-ep-* 的标题表是单一真值：产物 h1 必须与之相符，不许带期号发到线上
    want = title_for(case, "")
    if want and t != want:
        return False, ("产物标题「%s」与标题表「%s」不一致（禁带期号）⇒ 先改产物 h1"
                       % (t[:24], want[:24]))
    if not t and pack and os.path.isdir(pack):
        # 目录产物读标题：`title_of()` 已按 meta.json → note.json 找。
        # 两个都没有就是产物残缺（或 build 换了文件名），不能靠
        # 「发前跑 audit_cover_title.py 复核」顶替 —— 那句话没人执行。
        return False, ("产物目录里取不到标题（meta.json/note.json 都没有 title）"
                       "⇒ 标题闸无法生效，先重建产物")
    fs = G.scan_title(platform, t, pack)
    bad = [f for f in fs if f["level"] == "block"]
    if bad:
        return False, "%d 条（%s：%s）" % (len(bad), bad[0]["rule"], bad[0]["detail"])
    if fs:
        return True, "%d 字 / 上限 %d，warn %d 条（%s）" % (
            len(t), G.TITLE_MAX.get(platform, 100), len(fs), fs[0]["detail"][:60])
    return True, "%d 字 / 上限 %d，干净" % (len(t), G.TITLE_MAX.get(platform, 100))


def _gate_template(platform, case, pack, **kw):
    """内容形态：管线水印 / 罐头来源句 / 机械栏目 / 知乎导流。

    正文取不到时不许判「形态干净」——`body_of()` 读失败返回 ""，
    `scan_content("")` 自然 0 命中，那就是「没检查 = 通过」的假绿。
    目录产物同样要读（头条 `article.html`、小红书 `note.json`）：改前这里
    整条 return「未生效」，头条/小红书/B站三平台的内容形态**从未被验过**。
    """
    if not pack:
        return False, "pack 为空 ⇒ 形态闸未生效，不能判「干净」"
    text, _is_html, src = _pack_body(pack)
    if not text.strip():
        return False, ("正文读不到（%s）⇒ 形态闸未生效，不能判「干净」"
                       % os.path.basename(str(pack)))
    fs = G.scan_content(platform, text, pack)
    bad = [f for f in fs if f["level"] == "block"]
    if bad:
        return False, "%d 条（%s：%s）⇒ 改稿或重建产物（不要 --force）" % (
            len(bad), bad[0]["rule"], bad[0]["detail"])
    if fs:
        return True, "warn %d 条（%s）" % (len(fs), fs[0]["detail"][:60])
    return True, "形态干净"


def _gate_preflight(platform, case, pack, **kw):
    """发前内容质检：注释被渲染 / 样式丢 / 分段无主次 / 薄稿。

    判据单一源在 `publish_preflight.scan()`，本函数只负责取正文 + 转 (ok, detail)。
    与 template 闸的分工：template 查「自曝批量/水印/导流」，这里查「读者能不能
    正常读这篇稿」（注释漏到正文、裸样式、薄稿）。只读，不改产物。
    """
    try:
        import publish_preflight as PF
        import platform_shape_guard as PSG
    except Exception as e:                                 # noqa: BLE001
        return False, "发前质检模块不可用（%s）⇒ 不能当通过" % str(e)[:80]
    # 🚨 2026-12-26 平台形态红线（不新增 GATES 条目，避免在既有闸表基线上叠闸）：
    #   小红书正文 ≤1000 字 + 卡片非纯色且尺寸一致；
    #   B站二号游戏稿必须游戏仓已物化 + 标题单一源 ≤30 字。
    if platform == "xhs" and pack and os.path.isdir(str(pack)):
        nj = os.path.join(str(pack), "note.json")
        if not os.path.isfile(nj):
            return False, "小红书产物目录缺 note.json ⇒ 形态闸未生效，先重建"
        try:
            note = json.load(open(nj, encoding="utf-8"))
        except (OSError, ValueError) as e:
            return False, "小红书 note.json 不可读：%s" % str(e)[:80]
        bad = PSG.guard_xhs_pack(note, str(pack))
        if bad:
            return False, "%s：%s" % (bad["rule"], bad["detail"])
    if platform == "bilibili2":
        bad = PSG.guard_b2_game_ready(case)
        if bad:
            return False, "%s：%s" % (bad["rule"], bad["detail"])
    fs, _text, _is_html = PF.check(platform, case, pack)
    blocks = [f for f in fs if f["level"] == "block"]
    if blocks:
        return False, "%d 条（%s：%s）⇒ 先修稿，别发" % (
            len(blocks), blocks[0]["rule"], blocks[0]["detail"][:90])
    warns = [f for f in fs if f["level"] == "warn"]
    if warns:
        return True, "内容质检通过，warn %d 条（%s）" % (
            len(warns), warns[0]["rule"])
    return True, "内容质检干净"


def _gate_rules(platform, case, pack, **kw):
    """CSDN《社区内容创作规范》硬闸（scripts/csdn_rules.py）。"""
    if not pack:
        return False, "没有产物路径 ⇒ 规范闸无法生效（先补稿）"
    if not pack.lower().endswith(".md"):
        # 同上：只读 md。产物变 html 时「跳过」等于闸消失，日志还是绿的。
        return False, ("产物不是 md（%s）⇒ 规范闸无法生效，不能当验过"
                       % os.path.basename(str(pack)))
    R = CR
    title, body = R.read_md(pack)
    v = R.scan(title, R.clean(body))
    if v["block"]:
        it = v["block"][0]
        return False, "%d 条会驳回（%s：%s）⇒ scripts/csdn_rules.py %s" % (
            len(v["block"]), it["rule"], it["spec"], os.path.relpath(pack, ROOT))
    return True, "无违规词条（warn %d 条）" % len(v["warn"])


def _yun_row(case, platform):
    """从 SQLite ledger 读两朵云发布记录，返回兼容 yun_finalize.json 格式的 dict。

    映射：draft_id → tc_draft/al_draft，remote_id → tc_article/al_article，
    state → tc_state/al_state，url → tc_url/al_url。
    找不到返回 {}。
    """
    conn = db.get_conn()
    try:
        p = db.get_post(conn, case, platform)
        if not p:
            return {}
        key = "tc_" if platform == "tencentcloud" else "al_"
        row = {}
        if p.get("draft_id"):
            row[key + "draft"] = p["draft_id"]
        if p.get("remote_id"):
            row[key + "article"] = p["remote_id"]
        if p.get("state"):
            row[key + "state"] = p["state"]
        if p.get("url"):
            row[key + "url"] = p["url"]
        if p.get("title"):
            row[key + "title"] = p["title"]
        if p.get("note"):
            row[key + "note"] = p["note"]
        if p.get("updated_at"):
            row["updated"] = p["updated_at"]
        return row
    finally:
        db.close_conn()


def _gate_remote(platform, case, pack, draft_override=None, **kw):
    row = _yun_row(case, platform) or {}
    key = "tc_draft" if platform == "tencentcloud" else "al_draft"
    # 显式 --al-draft/--tc-draft 优先：台账 draft_id 可能还没跟上平台（#113 才
    # 对齐过两行），而「发哪一份草稿」是操作者当场看着平台决定的。
    did = str(draft_override or row.get(key) or "")
    if not did:
        return False, "台账没有远端草稿 id（还没上传到 %s 草稿箱）" % platform
    state = row.get("tc_state" if platform == "tencentcloud" else "al_state") or ""
    # 🚨 2026-11-04 修：旧写法恒读 `tc_state`，阿里云分支永远拿不到状态
    #   ⇒ 已 published 的稿子也过闸，重复发不会被拦。
    if state == "published":
        art = row.get("tc_article" if platform == "tencentcloud" else "al_article") or "?"
        return False, "台账已是 published（article %s）⇒ 重复发会出第二篇" % art
    # 🚨 2026-11-09 #119：**复用草稿 ≠ 正文已是新稿**。
    #   两朵云「导入MD」在**已有草稿**上不替换正文（静默留旧文），发布抽屉只填
    #   来源/标签/摘要/封面。于是本地新稿过了全部内容闸，平台却把旧稿发出去 ——
    #   11-09 getdavid 复用 338079 就是这样，20:42 判「内容包含广告/引流信息」驳回，
    #   而驳回的那篇根本不是本地新写的技术稿。
    #   判据：台账 `title` 是**平台草稿标题镜像**（建稿时写进去的），与本地稿 h1
    #   不一致 ⇒ 正文几乎肯定没刷进平台。标题为空（对账前老行）放行，避免误拦。
    if draft_override and pack:
        want = G.title_of(pack)
        have = (row.get("tc_title" if platform == "tencentcloud" else "al_title")
                or "").strip()
        if want and have and have != want.strip():
            return False, ("复用草稿 %s 的平台标题是旧镜像（%r），与本地稿 h1（%r）不一致 ⇒ "
                           "正文很可能没刷进平台（「导入MD」在已有草稿上不替换正文）。"
                           "先新建草稿再发，或在编辑器里全选替换正文+改标题并回读一致"
                           % (did, have[:20], want.strip()[:20]))
    if draft_override:
        return True, "draftId=%s（显式 --%s 覆盖台账）" % (
            did, key.replace("_", "-"))
    return True, "draftId=%s" % did


GATE_FN = {
    "dedupe": _gate_dedupe, "draft": _gate_draft, "link": _gate_link,
    "katex": _gate_katex, "tt": _gate_tt, "genre": _gate_genre,
    "tcpromo": _gate_tcpromo,
    "cover": _gate_cover, "rules": _gate_rules,
    "cover_remote": _gate_cover_remote,
    "title": _gate_title, "template": _gate_template,
    "preflight": _gate_preflight,
    "remote": _gate_remote,
}


def _all_ok(gates):
    """空闸表不算通过 —— `all([])` 恒真是本仓最隐蔽的一类假绿。

    2026-12-04 审计：`run_gates()` 在 `GATES[platform]` 被误删成 `[]` 时
    返回空列表，三处 `all(g["ok"] for g in gates)` 全部为真 ⇒ 计划视图写
    「✓ 可发」，一个闸都没跑。
    """
    return bool(gates) and all(g["ok"] for g in gates)


def run_gates(platform, case, pack, force=False, allow_existing_draft=False,
              draft_override=None, apply_scrub=False):
    # 🚨 红线 #13「读函数不许写盘」+ #35「已发布的不管」（2026-12-23 修）：
    #    run_gates 默认**只读探测**，绝不改写 pack；来源元叙述清洗写盘只在真发
    #    分支显式调用 _scrub_pack_before_publish(pack, case=case) 时进行。
    #    旧版在这里无条件写回，导致扫候选闸时误改 5 份已发布 out/articles/*.html。
    if apply_scrub:
        scrub_hits = _scrub_pack_before_publish(pack, case=case)
        if scrub_hits:
            print("  ↻ 发布前清洗：%s 清掉 %d 处来源元叙述（已写回产物）"
                  % (os.path.basename(str(pack)), scrub_hits))
    rows = []
    names = GATES.get(platform, ["dedupe", "draft"])
    if not names:
        return [{"gate": "gates", "ok": False,
                 "detail": "平台 %r 的闸表是空的 ⇒ 不能当通过" % platform}]
    for name in names:
        fn = GATE_FN[name]
        try:
            ok, detail = fn(platform, case, pack, force=force,
                            allow_existing_draft=allow_existing_draft,
                            draft_override=draft_override)
        except SystemExit as e:                     # 闸自己 raise 也算拦下
            ok, detail = False, str(e).strip().splitlines()[0][:120]
        rows.append({"gate": name, "ok": bool(ok), "detail": detail})
    return rows


# ---------------------------------------------------------------- 命令

def _zhihu_backlog():
    """知乎草稿积压（2026-11-19 新规则）：platform_posts 里 state=draft 的行，
    按 updated_at 升序（最久在前）。返回 [(case_id, remote_id, updated_at)]。

    只认 db（zhihu_drafts.json 是镜像，remote_id 以 db 为真值）；remote_id
    为空的 draft 行跳过（没有远端 id 没法发表，留给人工）。
    """
    try:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT case_id, remote_id, updated_at FROM platform_posts "
                "WHERE platform='zhihu' AND state='draft' AND remote_id != '' "
                "ORDER BY COALESCE(updated_at, '') ASC").fetchall()
        finally:
            db.close_conn()
    except Exception:                                          # noqa: BLE001
        return []
    return [(r[0], r[1], r[2] or "") for r in rows]


def build_cmd(platform, case, pack, yes, draft_override=None,
             captcha_wait=0):
    """真正的发布命令。每个平台的参数口径都来自该脚本自己的 argparse。"""
    if not pack:
        # 2026-11-07：显式 `--case` 指向一个还没写稿的 AI case 时，pack=None
        # 会一路流到末尾 os.path.normpath(None) 抛 TypeError —— 既不是被闸拦
        # 下、也没给任何修复提示。run_gates 会把 SystemExit 收成该闸的红灯。
        raise SystemExit("缺稿件（pack=None）：先补 drafts/newbatch/%s/%s.md，"
                         "别拿空路径组发布命令" % (platform, case))
    s = lambda *a: list(a)
    if platform == "wechat":
        cmd = s("wechat_publish.py", "publish", "--file", pack, "--slug", case)
    elif platform == "toutiao":
        cmd = s("toutiao_publish.py", "publish", "--case", case)
        if yes:
            cmd.append("--yes")
    elif platform == "xhs":
        cmd = s("xhs_publish.py", "publish", "--case", case)
        if yes:
            cmd.append("--yes")
    elif platform == "bilibili":
        cmd = s("bilibili_publish.py", "publish", "--case", case)
    elif platform == "bilibili2":
        if not str(case).startswith("ext-"):
            # AI case（2026-11-15 开通道）：走本仓 B站二版产物，由 publish-ai
            # 在 9224 账号下「存草稿 → UI 发布 → 已发表列表回读 → 记账」。
            # ⚠ 不能走一号 `publish --case` 的直连：那条不串发布步，且账号由
            #   CDP_BILI_PORT 决定，漏传 BILI2_ENV 就会发到一号。
            cmd = s("bilibili_publish.py", "publish-ai", "--case", case)
        else:
            # 🚨 游戏稿不能走老仓 `bilibili_publish.py`：它按 `--case` 读
            #   `out/bili/<cid>/`（一号的游戏版正文），发出去就是两号同稿 ⇒
            #   判重复投稿。二号必须走游戏仓 bridge：按 free 变体取稿、把 h1
            #   换成 title_alt、stage 成 `out/articles/<cid>-b2.html`，再建草稿
            #   + 发表 + 自己补账。slug 要剥 `ext-`（游戏仓内容目录是
            #   `content/ep-003-freedoom/`）。
            slug = case[4:] if str(case).startswith("ext-") else case
            cmd = s(os.path.join(SLOT.GAMES_ROOT, "publish", "bridge.py"),
                    "publish", "--slug", slug, "--platform", "bilibili2")
            # bridge 的 publish 子命令硬性要求显式 --yes（内部确认门）；
            # publish_one 层已过 --yes 门，必须透传，否则 rc=1 空跑（2026-11-19 实测）
            if yes:
                cmd.append("--yes")
    elif platform == "csdn":
        cmd = s("csdn_publish.py", "publish", "--file", pack, "--case", case)
        # 封面必须随发表一起提交（saveArticle 的 cover_images）；
        # 事后补封面要重发一次、重新过审，2026-11-04 三篇全裸图就是漏了这一步
        c = cover_of(case)
        if c:
            cmd += ["--cover", c]
    elif platform == "cnblogs":
        cmd = s("cnblogs_publish.py", "publish", "--file", pack, "--case", case)
    elif platform == "zhihu":
        # 2026-11-19 规则固定：终点=发表。已有草稿 ⇒ 发表这一份（不新建）；
        # 没有草稿 ⇒ 新写（zhihu_publish draft 建稿后自动 PUT publish）。
        rid = ""
        try:
            c2 = db.get_conn()
            _r = c2.execute(
                "SELECT remote_id FROM platform_posts "
                "WHERE platform='zhihu' AND case_id=? AND state='draft' "
                "AND remote_id != '' LIMIT 1", (case,)).fetchone()
            rid = _r[0] if _r else ""
        finally:
            db.close_conn()
        if rid:
            cmd = s("zhihu_publish.py", "publish", "--id", rid, "--case", case)
        else:
            cmd = s("zhihu_publish.py", "draft", "--file", pack, "--case", case)
    elif platform in ("tencentcloud", "aliyun"):
        row = _yun_row(case, platform) or {}
        key = "tc_draft" if platform == "tencentcloud" else "al_draft"
        did = str(draft_override or row.get(key) or "")
        cmd = s("yun_finalize.py", "--case", case, "--file", pack,
                "--publish", "--i-said-publish", "i-said-publish",
                "--" + key.replace("_", "-"), did)
        # ⚠ 阿里云必带 --headed：滑块验证码是人机验证，无头窗口用户看不见
        #   ⇒ 拖不了。2026-11-03 踩过：build_cmd 漏传，yun_finalize 自己
        #   起了无头实例，用户报告「看不到滑块」。
        if platform == "aliyun":
            cmd.append("--headed")
            # 滑块人工等待秒数（0 = 用 yun_finalize 自带默认 300s）。真发前
            # 人在电脑前也可能走开两分钟，publish_one 不透传就只能去改默认值。
            if captcha_wait:
                cmd += ["--captcha-wait", str(int(captcha_wait))]
        c = cover_of(case)
        if c:
            cmd += ["--cover", c]
    elif platform in LONGTAIL_PLATFORMS:
        # 阶段 B（LONGTAIL_EXPANSION_PLAN §3）：统一薄封装在 9333 登录态下
        # 完成「存草稿 → 核对 → 发表 → 双回读 → 记 db」，不许绕过回读判据。
        cmd = s("longtail_publish.py", "--case", case, "--platform", platform,
                "--file", pack)
        if yes:
            cmd.append("--yes")
    else:
        raise SystemExit("未知平台：%s" % platform)
    cmd = [os.path.normpath(c) for c in cmd]
    if not yes and platform not in ("wechat", "bilibili", "bilibili2", "csdn",
                                    "cnblogs", "zhihu"):
        cmd.append("--dry")
    return [PY, "-X", "utf8"] + [os.path.join(SCRIPTS, cmd[0])] + cmd[1:]


# ---------------------------------------------------------------- 选稿 / 计划

def pick(platform, case=None, day=None, allow_same_kind=False):
    """返回 (case, 档期行) 或 (None, 档期行)。"""
    row = SLOT.decide(platform, day, allow_same_kind=allow_same_kind)
    pool = t = row.get("candidates") or []
    if case:
        if case in t:
            return case, row
        # 允许显式指定池外的稿（补发/重发），但要说清为什么不在池里
        row = dict(row, note="指定 %s 不在今日候选池（%s）" % (
            case, "、".join(t[:3]) or "空"))
        return case, row
    return (t[0] if t else None), row


def plan(day=None, platforms=None, as_json=False, allow_same_kind=False):
    rows = []
    for key, cn in SLOT.scheduled_platforms(platforms):
        # 知乎积压消化（2026-11-19 规则固定）：有积压时今天发的是「台账最久
        # draft」，不是档期候选——按候选跑闸只会出 dedupe 假红。显示积压目标。
        if key == "zhihu":
            bl = _zhihu_backlog()
            if bl:
                cid, rid, ups = bl[0]
                rows.append({
                    "platform": key, "name": cn, "kind": SLOT.kind_of(cid),
                    "case": cid, "pack": None, "terminal": TERMINAL[key],
                    "reason": "积压消化：每天发表一篇（最久优先）",
                    "blocked": None,
                    "note": "草稿积压 %d 篇 ⇒ 今天发表 %s（remote_id=%s，"
                            "updated_at=%s）；箱空才按档期新写"
                            % (len(bl), cid, rid, ups),
                    "gates": [{"gate": "dedupe", "ok": True,
                               "detail": "draft-reuse：发表这份已有草稿"}],
                    "ready": True,
                })
                continue
        d = SLOT.decide(key, day, allow_same_kind=allow_same_kind)
        case, _ = pick(key, day=day, allow_same_kind=allow_same_kind)
        pack = pack_path(key, case) if case else None
        gates = run_gates(key, case, pack) if case else []
        rows.append({
            "platform": key, "name": cn, "kind": d.get("kind"),
            "case": case, "pack": pack, "terminal": TERMINAL[key],
            "reason": d.get("reason"), "blocked": d.get("blocked"),
            "note": d.get("note"), "gates": gates,
            "ready": bool(case) and _all_ok(gates),
        })
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    print("今日发布计划 %s ｜ 规矩：两类交替（配额 1 的平台按天轮流；配额 ≥2 的先补没发过的类，"
          "两类都发过后接着交替）\n" % SLOT.today(day))
    print("%-12s %-8s %-22s %-6s %s" % ("平台", "该发", "稿件", "闸", "说明"))
    print("-" * 108)
    for r in rows:
        if not r["kind"]:
            print("%-12s %-8s %-22s %-6s %s" % (r["name"], "不发", "—", "—", r["reason"] or ""))
            continue
        bad = [g for g in r["gates"] if not g["ok"]]
        if not r["case"]:
            st = "✗ 无稿"
        else:
            st = "✓ 可发" if r["ready"] else "✗ %d 条拦" % len(bad)
        print("%-12s %-8s %-22s %-6s %s" % (
            r["name"], SLOT.KIND_LABEL[r["kind"]], r["case"] or "无稿", st,
            "终点=%s" % ("草稿" if r["terminal"] == "draft" else "发表")))
        for g in bad:
            print("             └ [%s] %s" % (g["gate"], g["detail"]))
        if r["note"]:
            print("             └ %s" % r["note"])
    print("\n下一步：python scripts/publish_one.py --platform <平台> --yes")
    return 0


# ---------------------------------------------------------------- 执行

def upload_remote(platform, case, dry=False, pack=None):
    """把稿子上传到两朵云草稿箱（拿到 tc_draft / al_draft）。

    ⚠ 2026-11-04 修：显式带 `--via cdp`（`yun_draft_cdp.py`，9228 常驻
    Chrome，登录态磁盘持久），**不依赖 CSDN 同步助手扩展**。旧写法漏传
    `--via`，而 `sync_longtail.py` 默认是 `mcp` ⇒ 扩展没连上时 `--upload`
    必失败，报错还把人往「浏览器/扩展没开」上带，其实两朵云早有
    不依赖扩展的通道（sync_longtail 的 help 自己都写着「推荐」）。
    仍不做默认自动执行 —— 失败时给明确的下一步，不静默跳过。
    🚨 2026-12-19 补 `--file pack`：sync_longtail 不带 `--file` 时读的是
    `drafts/wechat/<case>.md`（11-23 老母版），而闸校验/发表读的是
    `drafts/newbatch/<platform>/<case>.md` —— 实测 tool-site-teardown
    因此在腾讯云建出一条**标题/正文都不是过闸那篇**的草稿（draftId=365865，
    已删）。path 由调用方传当前过闸的 pack，建稿与发表同源。
    """
    cmd = [PY, "-X", "utf8", os.path.join(SCRIPTS, "sync_longtail.py"),
           "--case", case, "--platforms", platform, "--via", "cdp"]
    if pack and os.path.isfile(pack):
        cmd += ["--file", pack]
    print("上传草稿：%s" % " ".join(_q(c) for c in cmd))
    if dry:
        return 0
    return subprocess.call(cmd, cwd=ROOT)


# 草稿箱即 FIFO 队列的平台（用户定，2026-11-03）：发最久草稿，箱空才新写。
# 两家的 send-draft 都「默认取存入最久的一条」，正好是队列语义。
# 🚨 **二号 2026-11-06 晚进表**：此前不进的理由是「箱里积着 10-31 批量建的 8 条
#   旧稿（旧栏目标题 + 旧口径正文），走 FIFO 就先把旧稿发出去」。那 8 条已全部
#   换技术向标题、正文对齐母版、删掉栏目标语（PRD #69/#73/#75）⇒ 理由消失。
#   现在走 FIFO 省掉每天的 bridge 建稿/复用，直接发箱里最久一条。
#   ⚠ 代价：FIFO **不经过 bridge**，母版以后再改（如再动正文）不会同步到箱里
#   旧稿 —— 要同步得先跑 `bili2_draft_refresh.py` 再发。
#   ⚠ 二号是**另一个账号**：端口 9224 + chrome-bili2-profile，靠环境变量切换，
#   见 `BILI2_ENV`。漏传就会在一号的浏览器里找二号草稿箱（症状像「箱空」）。
# 🚨 2026-11-07 补上公众号：11-03 定「草稿箱是 FIFO」时只接了 B站/小红书，
#    wechat 仍是 `publish --file` 新写 ⇒ 11-07 又往箱里塞了第 12 条，且与
#    10-31 已发表的《游戏厅：Freedoom》同标题重复（`ep-*` / `ext-ep-*` 两套
#    id 让 dedupe 没拦住）。公众号走 `wechat_fifo.py`（远端对账 + 剔已发表
#    同名 + 按 update_time 挑最久），不是 send-draft，见 FIFO 分支与脚本模块头。
FIFO_PLATFORMS = ("bilibili", "xhs", "bilibili2", "wechat")

# 子进程「已提交待审核」退出码（单一源：bilibili_publish.EXIT_AUDITING）。
# 发布脚本点完发布、短探未命中却已提交 ⇒ 退 8：**不是失败、不许重发**，
# 本层把它当「已提交」继续批次（不阻塞），发布状态由下一轮
# audit_pending_recheck 按匿名公开页/公开列表补回读推进。
EXIT_AUDITING = 8

# 二号账号的进程环境（与 `cover_verify` 的能力表、`_launch_cdp.py --name bili2` 同值）。
# `bilibili_publish.PUB_PORT` 读 `CDP_BILI_PORT`，profile 读 `CDP_PLAT_PROFILE`。
BILI2_ENV = {
    "CDP_BILI_PORT": "9224",
    "CDP_PLAT_PROFILE": os.path.expandvars(r"%USERPROFILE%\chrome-bili2-profile"),
}


def _fifo_env(platform):
    """发布子进程要带的环境：二号切账号，其余平台沿用当前环境。

    FIFO 与档期新写两条路径都调它 —— 二号 AI 通道走的是档期新写，
    漏传同样会把稿发进一号账号。
    """
    if platform == "bilibili2":
        return dict(os.environ, **BILI2_ENV)
    return None


def _append_kind_log(platform, case, note=None, at=None, same_day=False):
    """锁内读改写地补一条档期日志，返回是否真的新增。

    旧实现先在锁外读整份 JSON，进锁后再写回去；两个发布进程并发时，
    后写者会拿旧快照覆盖前一个进程刚补的记录。这里把「读 → 查重 →
    追加 → 原子写」全部放进同一把文件锁。
    """
    path = os.path.join(DATA, "publish_kind_log.json")
    stamp = str(at or time.strftime("%Y-%m-%d %H:%M"))
    cid = str(case)
    with atomicio.file_lock(path + ".lock", timeout=30.0):
        try:
            data = atomicio.read_json(path)
        except FileNotFoundError:
            data = {}
        if not isinstance(data, dict):
            raise ValueError("publish_kind_log.json 顶层不是对象，拒绝覆盖")
        records = data.setdefault("records", {})
        if not isinstance(records, dict):
            raise ValueError("publish_kind_log.json.records 不是对象，拒绝覆盖")
        rows = records.setdefault(platform, [])
        if not isinstance(rows, list):
            raise ValueError("publish_kind_log.json.records.%s 不是列表，拒绝覆盖" % platform)

        want = SLOT._norm_id(cid)
        for row in rows:
            if not isinstance(row, dict):
                continue
            if SLOT._norm_id(str(row.get("case_id") or "")) != want:
                continue
            if not same_day or str(row.get("at") or "")[:10] == stamp[:10]:
                return False

        item = {"case_id": cid, "kind": SLOT.kind_of(cid), "at": stamp}
        if note:
            item["note"] = note
        rows.append(item)
        atomicio.write_json(path, data, indent=1)
    return True


def fifo_note(platform):
    """send-draft 发的那篇不经过本地选稿 ⇒ 发完把它的类型补进档期日志。

    档期轮换（AI/游戏按天轮流）只管「新写」时的选稿；FIFO 发出的旧稿类型
    可能与当日档期不同，如实按台账记，别让轮换计数失真。

    二号直接读 `SLOT.records('bilibili2')`（游戏仓 ∪ 本仓 db 的并集，见
    `publish_slot._rows_games_bili2`）—— 它发完只写本仓 db，
    本仓 `publish_manifest.json` 里没有它的记录，按 manifest 找永远是空。
    """
    try:
        cid = None
        if platform == "bilibili2":
            today = SLOT.today()
            hit = [r for r in SLOT.records("bilibili2") if r[0].startswith(today)]
            cid = hit[-1][1] if hit else None
        elif platform == "bilibili":
            m = _load("publish_manifest.json") or {}
            best = ""
            for c, plats in m.items():
                b = (plats or {}).get("bilibili") if isinstance(plats, dict) else None
                if isinstance(b, dict) and b.get("state") == "published" \
                        and (b.get("at") or "")[:10] == SLOT.today():
                    if (b.get("at") or "") > best:
                        best, cid = b.get("at"), c
        elif platform == "wechat":
            # send 自己写两本台账；这里按「今天 + sent_via=send」反查刚发的那条。
            # 不补就会漏记档期（明天按上次类型又轮到同一类）。
            today = SLOT.today()
            best = ""
            for path in ("wechat_published.json", "wechat_standalone.json"):
                for c, r in (_load(path) or {}).items():
                    r = r or {}
                    at = str(r.get("published_at") or "")
                    if (r.get("status") == "published" and at.startswith(today)
                            and r.get("sent_via") == "send" and at > best):
                        best, cid = at, c
        else:  # xhs：台账是 [{id, at}, …]，取今天最新一条
            rows = _load("xhs_published.json") or []
            today = SLOT.today()
            hit = [r for r in rows if str(r.get("at") or "").startswith(today)]
            if hit:
                cid = hit[-1].get("id")
        if not cid:
            return
        if _append_kind_log(platform, cid, note="send-draft FIFO 最久草稿",
                            at=SLOT.today() + " " + time.strftime("%H:%M")):
            print("  台账：publish_kind_log.json 记 %s/%s（%s）"
                  % (platform, cid, SLOT.kind_of(cid)))
    except Exception as e:                                  # noqa: BLE001
        print("  ⚠ 档期日志补记失败（不影响发布）：%s" % str(e)[:80])


def gen_pack(platform, case):
    """按需生成一篇 AI case 平台稿（gen_case_drafts.py）；失败返回 None。

    ⚠ 必须带 NO_PROXY：ModelScope 端点走直连（本机有全局代理时会 403/超时，
    与 scripts 直连发布同一坑）。生成失败不拦发布 —— 它只负责把稿补出来，
    补不出来就走原来的「稿件（缺）」路径报闸。
    """
    env = dict(os.environ, NO_PROXY="*", no_proxy="*")
    cmd = [PY, "-X", "utf8", GEN_SCRIPT, "--case", case, "--platforms", platform]
    try:
        rc = subprocess.call(cmd, cwd=ROOT, env=env)
    except OSError as e:
        print("  ✗ 生成失败：%s" % e)
        return None
    return pack_path(platform, case) if rc == 0 else None


def _human_heads_up(msg):
    """人工闸（扫码/滑块）前置提醒：打印 + 响一声（静默失败，不阻断发布）。"""
    print(msg)
    try:
        import human_alert
        human_alert.beep(1)
    except Exception:                                          # noqa: BLE001
        pass


def _run_fifo(platform, cn, d, yes=False, as_json=False, scan_wait=0):
    """FIFO 分支：发草稿箱里存入最久的一条（send-draft 默认），返回退出码。

    从 `run()` 抽出来的（2026-12-14 P0-3）：`d` 是调用方已经算好的
    `SLOT.decide()` 结果 —— **只调一次**，别在这里重算（旧代码在 `run()` 里
    先 `_d0 = decide(...)` 判二号 AI 通道、进分支又 `d = decide(...)` 算一遍，
    同一份「计划」算两次，判据与执行可能看到两份不一致的结果）。
    """
    # 🚨 2026-11-04：FIFO 分支原本连档期都不看，直接 send-draft。
    #   「今日已到上限」时重跑一次就是第二篇 ⇒ 先把配额闸补上。
    # 🚨 2026-11-07：`kind=None` 有三种来源，只有前两种是 FIFO 的真硬闸：
    #   ① 平台冻结（frozen）② 当日配额已满（today_count >= quota）
    #   ③ 「轮到的类无稿」——档期轮换/交替**只管新写选稿**（fifo_note 的
    #      注释本来就写明「FIFO 发出的旧稿类型可能与当日档期不同」）。
    #   旧代码三种一律 `return 1`，导致 11-07 小红书箱里明明存着 48 条草稿，
    #   却因为「轮到游戏无稿」发不出去，与 11-03「草稿箱即 FIFO、箱空才新写」
    #   的规则直接冲突（和公众号那次同源：入口按新写的判据卡住了旧稿）。
    hard = (bool(d.get("frozen"))
            or d.get("today_count", 0) >= d.get("quota", 1))
    if not d.get("kind") and hard:
        print("✗ %s 今天不发/已到上限：%s" % (cn, d.get("blocked") or d.get("reason")))
        print("  （FIFO 发的是箱内存最久的一条；重跑前先按标题查已发表列表，别重发）")
        return 1
    if not d.get("kind"):
        print("  ⓘ 档期没有新稿可写（%s），但草稿箱里还有积压 ⇒ 按 FIFO 发最久一条"
              % (d.get("blocked") or d.get("reason")))
    print("▶ %s ｜ FIFO：发草稿箱里存入最久的一条（send-draft 默认）" % cn)
    print("  规则：箱空才新写 —— 那时加 --new 走当日档期选稿。")
    print("  ⚠ 这条路径不经过本地选稿；失败先查已发表列表，别原地重跑。")
    # PRD #124 + P1-2：FIFO 分支仍是 subprocess 直调平台脚本，run_gates()
    # 全套不跑 —— FIFO 发的是箱里旧稿、没有本地新稿的 pack，照搬 dedupe /
    # cover / template / 其余 title 规则会误杀（#90 实跑把公众号候选从 49
    # 误杀到 12）。内容形态闸 + 发前质检因此下沉到四个入口「点发布之前」
    # （B站验平台 draft/view 真实正文），并且**分级**：注释被渲染 / 内部核验
    # 注记 / 标题破折号作 block；薄稿、样式、分段只 warn（存量旧稿会整批误拦）。
    # 这里只提示，不在干跑里起浏览器/挑稿（#88 的教训）。
    print("  ⚠ 内容形态闸在四个入口的发布动作之前硬拦（PRD #124）：命中内部"
          "核验注记等 block ⇒ 不发布、不记账、不跳到下一条。")
    print("    发前质检分级（P1-2）：注释被渲染 block；薄稿/样式/分段只 warn。")
    if as_json:
        print(json.dumps({"platform": platform, "mode": "fifo"},
                         ensure_ascii=False))
        return 0
    if platform == "wechat":
        # 公众号的「最久」必须按**远端对账**算：本地台账滞后，且草稿箱里
        # 混着已发表过的同名旧稿。干跑也做一次只读对账，让人先看到今天
        # 要发箱里哪一条；真发加 --go，最后一步仍需管理员扫码。
        cmd = [PY, "-X", "utf8", os.path.join(SCRIPTS, "wechat_fifo.py"),
               "--list"] + (["--go"] if yes else [])
        if yes and scan_wait:
            cmd += ["--timeout", str(int(scan_wait))]
        print("  ⚠ 终点=发表（发布模式不推送、不占额度）；扫码框出现后需管理员微信扫")
        if yes:
            _human_heads_up("👤 公众号即将走发表：请留意 9222 浏览器窗口，"
                            "弹出「微信验证」二维码后需管理员微信扫码（会响铃+置前）")
        rc = subprocess.call(cmd, cwd=ROOT, env=_fifo_env(platform))
        if rc == 0 and yes:
            fifo_note(platform)
        return rc
    script = ("xhs_publish.py" if platform == "xhs"
              else "bilibili_publish.py")
    if platform == "bilibili2":
        # 干跑也要说：二号和一号是两个浏览器，看错账号会以为「箱空」
        print("  账号：二号 9224 / chrome-bili2-profile（不是一号）")
    if not yes:
        print("\n（干跑）将会执行：\n  %s" % _q(os.path.join(
            SCRIPTS, script)) + " send-draft")
        return 0
    print("\n执行 send-draft…")
    rc = subprocess.call([PY, "-X", "utf8",
                          os.path.join(SCRIPTS, script), "send-draft"],
                         cwd=ROOT, env=_fifo_env(platform))
    if rc == EXIT_AUDITING:
        print("\n⏳ send-draft 已提交待审核（退出码 %d）：不阻塞、**别重发**；"
              "下一轮发布前 `audit_pending_recheck --apply` 自动补回读"
              "推进 auditing→published。" % rc)
        fifo_note(platform)
        return 0
    if rc != 0:
        print("\n✗ send-draft 未成功。两种常见情形：")
        if platform == "bilibili2":
            print("  · 箱空 → 先按档期建稿：python scripts/publish_one.py "
                  "--platform bilibili2 --new --yes")
            print("  · 反查不到 case（「请用 --case 指定」）→ 箱里那条标题"
                  "与游戏仓 meta.title_alt 不一致，先跑 bili2_draft_refresh.py")
        else:
            print("  · 箱空 → 新写：python scripts/publish_one.py "
                  "--platform %s --new --yes" % platform)
        print("  · 点了发布但回读没命中 → B站常见 toast「提交成功」+ aid "
              "重分配，按标题查已发表列表补账（别重发）")
    else:
        fifo_note(platform)
    return rc


def run(platform, case=None, yes=False, timeout=900, day=None, upload=False,
        as_json=False, gen=False, new=False, force=False,
        allow_same_kind=False, draft_override=None, captcha_wait=0,
        scan_wait=0):
    # ⛔ 永久停发闸（单一源 publish_slot.RETIRED_PLATFORMS）：自动排期已不选它，
    # 这里再拦显式 `--platform segmentfault`——「不要再发了」不是只停自动排期。
    rs = SLOT.retired_reason(platform)
    if rs:
        raise SystemExit("⛔ %s 已永久停发（%s）⇒ 不建稿、不过闸、不发布；"
                         "恢复须用户明确解除并移除 publish_slot.RETIRED_PLATFORMS 条目"
                         % (platform, rs))
    cn = dict(SLOT.PLATFORMS)[platform]
    # 草稿箱即 FIFO 队列（用户定，2026-11-03）：先发**存入最久**的那条，
    # 箱空了才按当日档期新写。旧 SPEC 接成 `publish`（无脑新写）是错的——
    # B站一天只烧 1 篇额度，新写等于把箱里积压的稿晾着、额度拿去发新稿；
    # 小红书同病：箱里 48 条还往里塞第 49 条。send-draft 本来就「默认取
    # 存入最久的一条」，这里只是把入口接对。
    # 二号轮到 AI case 时不进 FIFO（2026-11-15 开 AI 通道）：FIFO 箱里是
    # 游戏稿，直接 send-draft 会把「今天该发 AI」变成又发一篇游戏，交替失效。
    # 只有二号有这条分支，其余三个 FIFO 入口行为不变。
    # 🚨 2026-12-14 P0-3：`decide()` 只在这里调一次，结果 `d` 直接传给
    #   `_run_fifo()`（旧代码先 `_d0 = SLOT.decide(...)` 判二号 AI 通道，
    #   进 FIFO 分支后又 `d = SLOT.decide(...)` 再算一遍 —— 同一份「计划」
    #   算两次，判据与执行可能看到两份不一致的结果）。
    d = None
    if platform in FIFO_PLATFORMS and not new and not case:
        d = SLOT.decide(platform, day, allow_same_kind=allow_same_kind)
    _ai2 = (platform == "bilibili2" and d is not None
            and d.get("kind") == "ai")
    if _ai2:
        print("  ⓘ 二号今天轮到 AI case ⇒ 走档期选稿 + publish-ai（不进游戏 FIFO 箱）")
    if d is not None and not _ai2:
        return _run_fifo(platform, cn, d, yes=yes, as_json=as_json,
                         scan_wait=scan_wait)

    # 知乎积压消化（2026-11-19 用户裁定：终点=发表，每天一篇消化积压）：
    # 轮到知乎（无显式 --case）时优先发表台账里**最久**的 draft；草稿积压 0
    # 才落到主路径按当日档期新写（新写后 zhihu_publish 自动发表）。类别交替
    # 在积压消化期让位——积压发什么类别算什么（与 FIFO「发箱内存最久」同理）。
    if platform == "zhihu" and not case and not new:
        d = SLOT.decide(platform, day, allow_same_kind=allow_same_kind)
        if d.get("frozen") or d.get("today_count", 0) >= d.get("quota", 1):
            print("✗ 知乎今天不发/已到上限：%s" % (
                d.get("blocked") or d.get("reason")))
            return 1
        # ⛔ 隔日预演（--day 非今天）只读不写：预演是验稿工具，真发只许今天。
        _is_today = SLOT.today(day) == SLOT.today(None)
        if _is_today and yes:
            pass          # 今天 + 显式 --yes ⇒ 允许真发
        else:
            yes = False   # 隔日 / 干跑 ⇒ 一律只读
        bl = _zhihu_backlog()
        if bl:
            cid, rid, ups = bl[0]
            print("▶ 知乎 ｜ 积压消化：草稿积压 %d 篇 ⇒ 今天发表最久的一条"
                  % len(bl))
            print("  目标：%s（remote_id=%s，updated_at=%s）" % (cid, rid, ups))
            print("  规则：每天发表一篇；箱空才按当日档期新写并直接发表。")
            print("  ⚠ 发布成功判据：登录态已发表列表命中 + 草稿箱移出"
                  "（匿名公开页被知乎反爬挡，不可用）")
            if as_json:
                print(json.dumps({"platform": platform, "mode": "zhihu-backlog",
                                  "case": cid, "remote_id": rid,
                                  "backlog": len(bl)}, ensure_ascii=False))
                return 0
            if not yes:
                # 🚨 干跑铁律（默认干跑，--yes 才写）：2026-11-19 实测教训——
                #   本分支最初漏掉这道门，`--day` 隔日预演直接真发了
                #   headshotpro（旧草稿 10-30）。任何写路径必须先过 not yes。
                print("\n（干跑）将会执行：\n  %s %s" % (
                    _q(os.path.join(SCRIPTS, "zhihu_publish.py")),
                    "publish --id %s --case %s" % (rid, cid)))
                print("\n加 --yes 才真发。")
                return 0
            cmd = [PY, "-X", "utf8", os.path.join(SCRIPTS, "zhihu_publish.py"),
                   "publish", "--id", rid, "--case", cid]
            print("\n执行：%s\n" % " ".join(_q(c) for c in cmd))
            rc = subprocess.call(cmd, cwd=ROOT, env=dict(
                os.environ, NO_PROXY="*", no_proxy="*"))
            if rc == 0:
                # 复核：登录态已发表列表按 id 命中（zhihu_creator articles 走
                # 同一 API 且含标题；这里只读回读一次，失败只提示不翻账——
                # publish_existing 的记账以 PUT 200 为准，假绿人工核）
                try:
                    rc_v = subprocess.call(
                        [PY, "-X", "utf8",
                         os.path.join(SCRIPTS, "zhihu_creator.py"),
                         "articles"], cwd=ROOT, env=dict(
                            os.environ, NO_PROXY="*", no_proxy="*"),
                        stdout=subprocess.DEVNULL)
                    print("  回读已发表列表：rc=%d%s" % (
                        rc_v, "" if rc_v == 0 else "（⚠ 请人工核对）"))
                except OSError as e:
                    print("  ⚠ 回读失败：%s —— 请人工跑 zhihu_creator.py articles" % e)
            return rc
        print("  ⓘ 草稿积压 0 篇 ⇒ 按当日档期新写（新写后自动发表）")

    case, row = pick(platform, case, day, allow_same_kind=allow_same_kind)
    if not row.get("kind"):
        print("✗ %s 今天不发：%s" % (cn, row.get("reason")))
        return 1
    if not case:
        if row.get("need_new_draft"):
            # 2026-12-09 用户裁定：源稿耗尽**不是停发理由**，是「新写一篇」的
            # 触发信号（红线 #6）。这里给专用退出码 4（2 是 argparse 参数错误）
            # 与硬提示，调用方必须补新稿再发、或拿到用户对该篇的明确否决
            # ——不许当「今天不发」收工。
            print("🔴 %s 源稿耗尽 ⇒ NEED_NEW_DRAFT（不是停发）：%s" % (
                cn, row.get("reason")))
            print("  ⇒ 按红线 #6：新写一篇%s再发；补稿后重跑本命令。"
                  % SLOT.KIND_LABEL.get(row.get("kind") or "", "稿"))
            print("  ⇒ 若确要停发，须用户明确否决该篇并记入台账，不能静默轮空。")
            return 4
        if row.get("need_draft") and row.get("kind") == "game":
            # 2026-11-18 用户定「没有轮空」：轮到游戏而平台产物缺 ⇒ 从游戏仓源
            # 补产物再发（取编号最久的缺产物一期；产物补建在下面 pack 缺失分支）。
            _miss = SLOT.game_missing_pack(platform)
            if not _miss:
                print("✗ %s 游戏期全部发完，也没有可补的平台产物" % cn)
                return 1
            case = _miss[0]
            print("  无稿补写（游戏线）：缺平台产物 %d 篇 ⇒ 取编号最久的一期 %s"
                  "（产物按需补建）" % (len(_miss), case))
        elif row.get("need_draft"):
            # 2026-11-05 用户定「无稿补写」：轮到 AI 无稿 => 从源补收录最久的一篇，不轮空。
            if gen and platform in GEN_PLATFORMS:
                import gen_case_drafts as _G
                case = _G.pick_by_oldest(platform)
                if not case:
                    print("✗ %s 想补稿但库里挑不出 eligible 的未发 case" % cn)
                    return 1
                print("  无稿补写：从源挑收录最久 => %s（稿件随后按需生成）" % case)
            else:
                tip = ("按无稿补写规则需先产出稿件：四平台加 --gen 自动生成；"
                       "腾讯云只收技术向稿，走人工重写（参照 drafts/newbatch/tencentcloud/mort.md 口径）")
                print("✗ %s 「AI case」无现成稿。%s" % (cn, tip))
                return 1
        else:
            print("✗ %s 今日无稿可发：%s" % (cn, row.get("blocked") or row.get("reason")))
            return 1

    # 平台级题材黑名单（publish_slot.TOPIC_BLOCK）兜底：ai_pool 已经把这类
    # case 剔出候选池，这里挡的是**显式 `--case`** 绕过池子的路径。
    # 这是监管/平台红线，不给 `--force` 开关。
    _blk = SLOT.topic_block(platform, case)
    if _blk:
        print("⛔ %s 拒发 %s：%s" % (cn, case, _blk))
        print("  （平台级题材黑名单，见 publish_slot.TOPIC_BLOCK；"
              "同一 case 换平台不受影响）")
        return 1

    pack = pack_path(platform, case)
    print("▶ %s ｜ %s ｜ %s" % (cn, case, SLOT.KIND_LABEL.get(
        SLOT.kind_of(case), "?")))
    print("  档期：%s" % row.get("reason"))
    # 两朵云「发已有草稿」：显式 draft id 才允许复用（PRD #113）。别把
    # allow_existing_draft 默认打开 —— 那等于给其他平台开后门。
    draft_override = str(draft_override or "").strip() or None
    # 知乎 2026-11-19 起恒允许复用已有草稿（新规则：遇 draft 就发表这一份，
    # 不拦不新建）；两朵云仍要求显式 draft id（PRD #113 原语义不变）。
    allow_existing = ((bool(draft_override)
                       and platform in ("tencentcloud", "aliyun"))
                      or platform == "zhihu")
    if allow_existing:
        print("  远端草稿：显式指定 %s ⇒ 复用这一份（不新建）" % draft_override)
    if row.get("note"):
        print("  ⚠ %s" % row["note"])
    if not pack and gen and platform in GEN_PLATFORMS:
        # AI 稿库断供（五个 --file 平台共用同 3 篇早发完了）⇒ 按需生成这一篇。
        # ⚠ 档期在 AI 池空时会**回退到游戏稿**（decide 的 fallback），显式 --gen
        # 就是要把 AI 稿补出来 ⇒ 此时选稿交给 gen_case_drafts（按质量挑第一篇
        # 没发过的），别顺着回退把游戏稿发了 —— 那会多烧一期游戏额度。
        # 显式 --gen 才做，不静默：生成的稿子标题是模型写的，人得有机会看到。
        fb = row.get("fallback") or ""
        ai_wanted = row.get("kind") == "ai" or (SLOT.kind_of(case) == "game"
                                                and "改发 AI" in fb)
        if ai_wanted:
            if SLOT.kind_of(case) == "game":
                import gen_case_drafts as _G
                new_case = _G.pick_by_oldest(platform)
                if new_case:
                    case = new_case
                    pack = pack_path(platform, case)
                    print("  档期本该发 AI 但稿库为 0 ⇒ 按质量补选：%s" % case)
            if not pack and SLOT.kind_of(case) == "ai":
                print("  稿件缺货 ⇒ 按需生成（gen_case_drafts，模板拼装+LLM 只写标题）")
                pack = gen_pack(platform, case)
                if pack:
                    print("  稿件：%s（新生成）" % pack)
    if not pack and platform in BUILD and str(case).startswith("ext-"):
        # 游戏线「无稿补写」（2026-11-18 用户定）：产物是确定性排版/二版图，
        # 不含 AI 改写 ⇒ 按需补建一次再过闸。补建失败如实报闸，不假装有稿。
        bargv = BUILD[platform](case)
        print("  产物缺 ⇒ 确定性补建：python scripts/%s" % " ".join(bargv))
        try:
            rc_b = subprocess.call(
                [PY, "-X", "utf8", os.path.join(SCRIPTS, bargv[0])] + bargv[1:],
                cwd=ROOT, env=dict(os.environ, NO_PROXY="*", no_proxy="*"))
        except OSError as e:
            print("  ✗ 补建失败：%s" % e)
            rc_b = 1
        pack = pack_path(platform, case) if rc_b == 0 else None
        if pack:
            print("  稿件：%s（新补建）" % pack)
    print("  稿件：%s" % (pack or "（缺）"))

    gates = run_gates(platform, case, pack, force=force,
                      allow_existing_draft=allow_existing,
                      draft_override=draft_override)
    if as_json:
        print(json.dumps({"platform": platform, "case": case, "pack": pack,
                          "gates": gates,
                          "ready": _all_ok(gates)}, ensure_ascii=False, indent=1))
        return 0 if _all_ok(gates) else 1
    # remote 闸不过 + 用户给了 --upload ⇒ 先补上传，再重跑闸（别的闸不因此放行）
    if upload and platform in ("tencentcloud", "aliyun") and any(
            g["gate"] == "remote" and not g["ok"] for g in gates):
        if upload_remote(platform, case, dry=not yes, pack=pack) == 0:
            gates = run_gates(platform, case, pack, force=force,
                              allow_existing_draft=allow_existing,
                              draft_override=draft_override)
        else:
            print("✗ 上传失败（CDP 通道）：查 9228 Chrome 是否常驻、"
                  "chrome-yun-profile 登录态是否还在，按上面报错处理")
            return 1
    for g in gates:
        print("  %s %-6s %s" % ("✓" if g["ok"] else "✗", g["gate"], g["detail"]))
    if not _all_ok(gates):
        print("\n✗ 被闸拦下，未执行任何写操作。修完再来。")
        return 1
    if not yes:
        cmd = build_cmd(platform, case, pack, False, draft_override,
                        captcha_wait)
        print("\n（干跑）将会执行：\n  %s" % " ".join(_q(c) for c in cmd))
        print("\n加 --yes 才真发。")
        return 0

    # 真发前最后一道自动清洗（只在确认真发后写盘；范围/状态/破损守卫在 meta_scrub 单一源）
    scrub_hits = _scrub_pack_before_publish(pack, case=case)
    if scrub_hits:
        print("  ↻ 发布前清洗：清掉 %d 处来源元叙述（已写回本次待发产物）" % scrub_hits)
        gates = run_gates(platform, case, pack, force=force,
                          allow_existing_draft=allow_existing,
                          draft_override=draft_override)
        if not _all_ok(gates):
            print("\n✗ 清洗后闸未通过，未执行任何写操作。")
            return 1

    if force:
        print("\n⚠ --force 只绕过 dedupe 闸；title / template / cover / remote 照常硬拦。")
    cmd = build_cmd(platform, case, pack, True, draft_override, captcha_wait)
    print("\n执行：%s\n" % " ".join(_q(c) for c in cmd))
    if platform == "aliyun":
        _human_heads_up("👤 阿里云即将发表：请留意 9228 浏览器窗口，"
                        "弹出滑块验证码时需人工拖一次（会响铃+置前）")
    t0 = time.time()
    # ⚠ 子进程必须带二号账号环境（CDP_BILI_PORT=9224 + bili2 profile）。
    #   档期路径以前不传 env，二号 AI 命令会在默认 9223 的一号浏览器里建草稿
    #   并发表 —— 不报错，只是发错账号、台账还判不出错。
    rc = subprocess.call(cmd, cwd=ROOT, env=_fifo_env(platform))
    dt = time.time() - t0
    print("\n%s 退出码 %d，用时 %.0fs" % (cn, rc, dt))
    if rc == EXIT_AUDITING:
        print("⏳ %s 已提交待审核（退出码 %d）：不阻塞、**别重发** —— 下一轮发布前"
              "`audit_pending_recheck --apply` 自动按匿名公开页/公开列表补回读推进。"
              % (cn, rc))
        _note_kind(platform, case)
        if _check_mirror_after_publish(platform, case):
            return 1
        return 0
    if rc == 0:
        print("复核：%s" % VERIFY_HINT.get(platform, "—"))
        _note_kind(platform, case)
        if _check_mirror_after_publish(platform, case):
            return 1
    else:
        print("失败先别重跑：%s" % VERIFY_HINT.get(platform, "—"))
        print("（「发布成功」唯一判据是远端列表按标题命中；脚本报错也可能其实成功了）")
    return 0 if rc == 0 else 1


def _check_mirror_after_publish(platform, case):
    """发表后自动拦截（2026-12-23，#393 补记）：镜像必须与 ledger.db 零差异。

    发稿是台账漂移的高发点 —— 平台脚本写了 db 却漏写 yun_finalize.json /
    publish_manifest.json，下一轮发稿才被判重或状态对账翻出来。这里复用
    `ledger_mirror_check.run()` 的同一口径只读全扫，漂移即判本次发布流程失败
    （**文章可能已上线**，提示里必须说清「拦截的是台账镜像，不是发表本身」）。
    """
    try:
        import ledger_mirror_check as MC                       # noqa: PLC0415
        rc, diffs, _ = MC.run()
    except Exception as e:                                     # noqa: BLE001
        print("⛔ 发表后镜像对账异常：%s" % str(e)[:160])
        print("  文章可能已上线，请人工跑 python -X utf8 scripts/ledger_mirror_check.py --check")
        return 1
    if rc:
        print("⛔ 发表后镜像对账未过（%s / %s，%d 处漂移）："
              % (platform, case, len(diffs)))
        for d in diffs[:20]:
            print("   DIFF %s/%s.%s: %s → %s"
                  % (d["scope"], d["case"], d["field"],
                     d["old"] or "(空)", d["new"] or "(空)"))
        if len(diffs) > 20:
            print("   ... 另有 %d 处" % (len(diffs) - 20))
        print("  文章可能已上线；拦截的是台账镜像，修法 → "
              "python -X utf8 scripts/ledger_mirror_check.py --apply")
        return 1
    print("✓ 发表后镜像对账：db 与两份 JSON 零差异")
    return 0


def _note_kind(platform, case):
    """补记档期日志：头条的 ext-ep-* 不进 toutiao_published.json，只能这里补。

    ⚠ 别的平台**台账自己就读得到**，再补一条会让 `records()` 把同一篇算两次
    —— 2026-11-03 实测：博客园发完后补记，quota=2 被一条稿占满，当天第二篇
    直接被判「今日已发 2 篇」。所以先按归一口径查一遍，台账里已经有就不补。
    """
    try:
        sent = {SLOT._norm_id(cid) for _, cid in SLOT.records(platform)}
    except Exception:                                      # noqa: BLE001
        sent = set()
    if SLOT._norm_id(case) in sent:
        return
    try:
        if _append_kind_log(platform, case, same_day=True):
            print("台账：publish_kind_log.json 记 %s/%s" % (platform, case))
    except (OSError, TimeoutError, ValueError) as e:        # noqa: BLE001
        print("⚠ 档期日志没写进去：%s" % e)


def _q(s):
    return '"%s"' % s if " " in str(s) else str(s)


# ---------------------------------------------------------------- CLI

_AUDIT_SENTINEL = "CASE_LIB_AUDIT_RECHECK_DONE"


def _recheck_auditing(apply=False):
    """发布前复核审核态稿件。env 哨兵保证一次发布只跑一次（并发子进程跳过）。"""
    if os.environ.get(_AUDIT_SENTINEL) == "1":
        return
    os.environ[_AUDIT_SENTINEL] = "1"     # 先占坑，失败也不让子进程重复跑
    print("\n── 审核态复核（发布前）%s ──" % ("[写盘]" if apply else "[只读]"))
    try:
        import audit_pending_recheck as AR
        AR.run_once(apply=apply)
    except Exception as e:                                      # noqa: BLE001
        print("  ⚠ 审核态复核失败（不影响本次发布）：%s: %s"
              % (type(e).__name__, str(e)[:200]))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="一条命令走完发布：选平台→选稿→过闸→发布→回读→台账")
    ap.add_argument("--platform", action="append", choices=[k for k, _ in SLOT.PLATFORMS],
                    help="要跑的平台（可多次；缺省只出计划）")
    ap.add_argument("--case", help="指定案例 id（缺省取今日档期候选的第一篇）")
    ap.add_argument("--all", action="store_true", help="今天该发的平台全跑（串行）")
    ap.add_argument("--parallel", type=int, default=0, metavar="N",
                    help="与 --all 同用：按浏览器分组并行（lane 内串行 / lane 间"
                         "并行），N=并发 lane 上限（缺省=lane 数）。人工门禁平台"
                         "（公众号扫码/阿里云滑块）额外抢全局人工道，同一时刻只放"
                         "一个。逃生开关 CASE_LIB_PUBLISH_PARALLEL=0 退回串行")
    ap.add_argument("--yes", action="store_true", help="真发（缺省干跑）")
    ap.add_argument("--json", action="store_true", help="计划表机器可读")
    ap.add_argument("--day", help="预演某天（YYYY-MM-DD）")
    ap.add_argument("--timeout", type=int, default=900, help="单平台超时秒数")
    ap.add_argument("--upload", action="store_true",
                    help="两朵云没草稿时先跑 sync_longtail 上传（要浏览器+扩展）")
    ap.add_argument("--gen", action="store_true",
                    help="AI 稿缺货时按需生成（gen_case_drafts，模板拼装+LLM 只写标题）")
    ap.add_argument("--new", action="store_true",
                    help="B站/小红书跳过 FIFO 直发，按当日档期新写草稿（箱空时用）")
    ap.add_argument("--allow-same-kind", action="store_true",
                    help="轮到的类无稿时显式回退另一类（连发同类破坏交替，默认拦）")
    ap.add_argument("--force", action="store_true",
                    help="补发时只绕过 dedupe 闸（标题/形态/封面/remote 仍硬拦）；"
                         "默认不许对已发过或已有草稿的 case 再来一次")
    ap.add_argument("--al-draft", metavar="AID",
                    help="阿里云：显式指定要发布的草稿 aid（复用这一份、不新建）。"
                         "台账 draft_id 与平台不一致时用它，仍走全套闸")
    ap.add_argument("--tc-draft", metavar="ID",
                    help="腾讯云：显式指定要发布的草稿 draftId（同上）")
    ap.add_argument("--captcha-wait", type=int, default=0, metavar="SEC",
                    help="阿里云滑块人工等待秒数（缺省 0 = 用 yun_finalize 的 300s）")
    ap.add_argument("--scan-wait", type=int, default=0, metavar="SEC",
                    help="公众号扫码人工等待秒数（缺省 0 = 用 wechat_fifo 的 300s）")
    ap.add_argument("--no-recheck-audit", action="store_true",
                    help="跳过发布前的审核态复核（默认每次真发前复核并推进过审稿）")
    a = ap.parse_args(argv)

    # 两朵云「发已有草稿」：显式 id 才放行 dedupe 的草稿分支（PRD #113）。
    # ⛔ 不做成默认 —— 别的平台看到 draft 记录就该拦住「再来一份」。
    for flag, val, plat in (("--al-draft", a.al_draft, "aliyun"),
                            ("--tc-draft", a.tc_draft, "tencentcloud")):
        if not val:
            continue
        if not str(val).isdigit():
            ap.error("%s 只收纯数字草稿 id（平台 aid / draftId），收到 %r"
                     % (flag, val))
        if a.all:
            ap.error("%s 不能与 --all 同用（一次只发一份已知草稿）" % flag)
        if not a.platform or plat not in a.platform:
            ap.error("%s 必须与 --platform %s 同用" % (flag, plat))
        if len(a.platform) > 1:
            ap.error("%s 只能配单个 --platform" % flag)

    if a.all and a.platform:
        ap.error("--all 与 --platform 只能二选一")
    if a.parallel and not a.all:
        ap.error("--parallel 只能与 --all 同用（单平台没有并行可言）")

    # 永久停发闸前置：显式点了停发平台就立刻拒，别先跑审核复核/连浏览器
    for k in (a.platform or []):
        rs = SLOT.retired_reason(k)
        if rs:
            raise SystemExit("⛔ %s 已永久停发（%s）⇒ 不建稿、不过闸、不发布；"
                             "恢复须用户明确解除并移除 publish_slot.RETIRED_PLATFORMS 条目"
                             % (k, rs))

    # 审核态复核（2026-12-21 用户定「新发布时复核」）：每次真发前把台账里
    # 所有 auditing 行过一遍判据，过审的推进 published。**一次发布只跑一次**
    # —— `--parallel` 的子进程也是 publish_one，靠 env 哨兵跳过，避免 N 个
    # 进程并发写同一本台账。干跑 / --day 预演只报告不写盘。
    # 复核失败只告警，不挡本次发布（它是台账卫生，不是本次发布的闸）。
    if not a.no_recheck_audit:
        _recheck_auditing(apply=bool(a.yes and not a.day))

    if a.all:
        todo = [k for k, _ in SLOT.scheduled_platforms()
                if SLOT.decide(k, a.day, allow_same_kind=a.allow_same_kind).get("kind") and (a.yes or True)]
        if a.parallel:
            # 2026-12-19 发布提速第二轮：按浏览器分组并行。每个平台仍是一个
            # 独立的 `publish_one --platform X` 子进程（选稿→闸→发布→回读→台账
            # 一条不少），本层只改调度。缺省干跑 = 各平台只跑选稿+闸，不发布。
            import publish_parallel as PP
            extra = []
            if a.day:
                extra += ["--day", a.day]
            if a.upload:
                extra.append("--upload")
            if a.gen:
                extra.append("--gen")
            if a.new:
                extra.append("--new")
            if a.force:
                extra.append("--force")
            if a.allow_same_kind:
                extra.append("--allow-same-kind")
            if a.captcha_wait:
                extra += ["--captcha-wait", str(a.captcha_wait)]
            if a.scan_wait:
                extra += ["--scan-wait", str(a.scan_wait)]
            rc, _ = PP.run(todo, yes=a.yes, workers=a.parallel or None,
                           extra=extra, timeout=a.timeout)
            return rc
        if not a.yes:
            return plan(a.day, todo, a.json, allow_same_kind=a.allow_same_kind)
        rc = 0
        for k in todo:
            rc |= run(k, None, True, a.timeout, a.day, a.upload, a.json, a.gen,
                      a.new, a.force, a.allow_same_kind, None,
                      a.captcha_wait, a.scan_wait)
        return rc
    if not a.platform:
        return plan(a.day, None, a.json, allow_same_kind=a.allow_same_kind)
    if len(a.platform) > 1 and a.case:
        ap.error("--case 只能配单个 --platform")
    rc = 0
    for k in a.platform:
        rc |= run(k, a.case, a.yes, a.timeout, a.day, a.upload, a.json, a.gen,
                  a.new, a.force, a.allow_same_kind,
                  a.al_draft if k == "aliyun" else a.tc_draft,
                  a.captcha_wait, a.scan_wait)
    return rc


if __name__ == "__main__":
    sys.exit(main())
