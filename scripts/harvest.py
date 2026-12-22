#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
采集脚本：把「可能值得看的新项目」捞进采集队列（inbox）。

只写采集队列，绝不写精写库——因为这一步的数字都还没核过。

用法：
    python scripts/harvest.py                  # 默认跑 Hacker News（免 key）
    python scripts/harvest.py --source all     # 跑所有可用源
    python scripts/harvest.py --source hn --limit 60 --dry-run
    python scripts/harvest.py --source indiehackers --limit 20
    python scripts/harvest.py --source arrclub --limit 20   # 只做校对，不进候选池
    python scripts/harvest.py --source toolify --limit 20   # 发现面：目录站流量/关键词，只进 inbox
    python scripts/harvest.py --source ph --token <ProductHunt token>
    python scripts/harvest.py --max-inbox 400  # inbox 上限，超额自动归档（不删）
    python scripts/harvest.py --source hn --hn-comments 5   # 给新条目补评论正文

来源可信度（写进每条 source_kind，前端显示徽章）：
    verified       TrustMRR —— 支付网关 API 直读，不接受截图自报
    self_reported  Indie Hackers / Hacker News —— 创始人自述
    secondary      ARR Club —— 二手转述（只当校对参照，不进候选池）
    discovery      Product Hunt —— 榜单热度 ≠ 有人在付钱
                   Toolify —— 目录站的流量/关键词是第三方估算，不是收入

依赖：仅 Python 标准库。
"""

import argparse
import builtins
import contextlib
import gzip
import html
import http.client
import io
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

import atomicio
import text_clean as TC

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
UA = "Mozilla/5.0 (compatible; CaseLibraryHarvester/1.0)"

PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
                  "ALL_PROXY", "all_proxy")

# 2026-12-19 提速（#352 · huashu-flash）：采集是 IO 串行叠加 —— 逐查询（HN 9 个
# Algolia 查询）、逐详情页（IH 40 页，每页之间 sleep 1.5s）、逐补富请求
# （enrich_added 50+ 次）、各源之间也按顺序排队。这些请求彼此独立，改成
# **有界并发**，输出仍按原顺序组装：过滤/去重/入队/落盘/判据一行不改。
# 逃生开关：
#   CASE_LIB_HARVEST_SERIAL=1   回到改动前的纯串行路径（同顺序、同 sleep）
#   CASE_LIB_HARVEST_WORKERS=N  并发度（默认 12，范围 1–16；=1 等同串行细节）
HARVEST_WORKERS = 12
_SERIAL_ENV = "CASE_LIB_HARVEST_SERIAL"


def _harvest_serial():
    return os.environ.get(_SERIAL_ENV, "0") == "1"


def _harvest_workers():
    raw = os.environ.get("CASE_LIB_HARVEST_WORKERS")
    try:
        n = int(raw) if raw else HARVEST_WORKERS
    except (TypeError, ValueError):
        n = HARVEST_WORKERS
    return max(1, min(n, 16))


def _parallel_width(n_items):
    """返回本次可用的并发度；0 = 走原串行路径（关闭开关或只有 1 项）。"""
    if _harvest_serial():
        return 0
    w = _harvest_workers()
    if w <= 1:
        return 0
    return min(w, max(1, int(n_items or 0)))


def _ih_workers():
    """IH 详情页并发度：CASE_LIB_IH_WORKERS 显式指定；否则 max(HARVEST_WORKERS, IH_WORKERS)。

    详情页彼此独立；服务端真实延迟 ~0.6s/页（复用连接实测中位），运行期
    波次单请求 ~1.3-2s 是并发窗口的 GIL/共享资源拉伸（连接预热已试并
    撤回，A/B 无收益——见 _run_all_sources_concurrent 注释）。30 页一波。
    串行开关 / HARVEST_WORKERS=1 时回退 1（走原 1.5s 礼貌间隔路径）。
    """
    if _harvest_serial():
        return 1
    base = _harvest_workers()
    if base <= 1:
        return 1
    raw = os.environ.get("CASE_LIB_IH_WORKERS")
    try:
        n = int(raw) if raw else max(base, IH_WORKERS)
    except (TypeError, ValueError):
        n = max(base, IH_WORKERS)
    return max(1, min(n, 32))


_PRINT_TL = threading.local()


def _thread_print(*args, **kw):
    """并发跑各源时把 print 路由到线程私有缓冲：每个源整段输出、按原序打印。"""
    buf = getattr(_PRINT_TL, "buf", None)
    if buf is None:
        _ORIG_PRINT(*args, **kw)
        return
    sep = kw.get("sep", " ")
    end = kw.get("end", "\n")
    buf.write(sep.join(str(a) for a in args) + end)


_ORIG_PRINT = builtins.print


@contextlib.contextmanager
def _routed_prints():
    builtins.print = _thread_print
    try:
        yield
    finally:
        builtins.print = _ORIG_PRINT


# ---------------------------------------------------------------- 基础设施
#
# 2026-12-19 提速（#353）：一次 main 运行里同一份数据被重复装载了 3–4 遍
# （早补 HN 预演、sitemap 选拔、main 去重各一遍：inbox 534KB + inbox_archive
# 4.5MB + cases 3.8MB + 4500 条去重集合），并发抓取时这些装载互相抢 GIL，
# 实测尾巴 ~5.2s。这里加**运行期快照缓存**（只在 main 的一次运行内有效，
# 由 main 包装器开启、退出即清空；save_json 写入时失效对应条目）：
#   · load_json: inbox / inbox_archive / cases / candidates 只解析一次
#     （列表返回浅拷贝，调用方照旧可 insert，不会污染缓存）
#   · seen_keys: 同一份快照只构建一次集合（返回副本，调用方照旧可 add）
# 行为/输出不变；单测直接调用 load_json/seen_keys（不在 main 作用域内）走原路径。
_RUN_CACHE = {"depth": 0, "json": {}, "seen": None, "lock": threading.RLock()}
_RUN_CACHEABLE = ("inbox", "inbox_archive", "cases", "candidates")


def _enter_run_cache():
    with _RUN_CACHE["lock"]:
        _RUN_CACHE["depth"] += 1
        if _RUN_CACHE["depth"] == 1:
            _RUN_CACHE["json"] = {}
            _RUN_CACHE["seen"] = None


def _leave_run_cache():
    with _RUN_CACHE["lock"]:
        _RUN_CACHE["depth"] -= 1
        if _RUN_CACHE["depth"] <= 0:
            _RUN_CACHE["depth"] = 0
            _RUN_CACHE["json"] = {}
            _RUN_CACHE["seen"] = None
            # .md 原文缓存按运行期界定（跨轮不缓存：站点内容每天会动）
            _TM_MD_RAW.clear()
            # 常驻线程池按运行期界定：退出即放掉所有空闲线程
            with _POOL_BANK_LOCK:
                for ex in _POOL_BANK.values():
                    ex.shutdown(wait=False)
                _POOL_BANK.clear()
            # keep-alive 连接同样按运行期界定：退出即关闭（socket 不留夜）
            with _TEXT_CONN_LOCK:
                for lst in _TEXT_CONN_POOL.values():
                    for c in lst:
                        try:
                            c.close()
                        except Exception:                      # noqa: BLE001
                            pass
                _TEXT_CONN_POOL.clear()


def _invalidate_run_cache(name):
    with _RUN_CACHE["lock"]:
        if _RUN_CACHE["depth"] <= 0:
            return
        _RUN_CACHE["json"].pop(name, None)
        if name in _RUN_CACHEABLE:
            _RUN_CACHE["seen"] = None


def _json_cache_hit(name):
    with _RUN_CACHE["lock"]:
        if _RUN_CACHE["depth"] <= 0 or name not in _RUN_CACHEABLE:
            return False, None
        if name in _RUN_CACHE["json"]:
            return True, _RUN_CACHE["json"][name]
    return False, None


def _json_cache_put(name, val):
    with _RUN_CACHE["lock"]:
        if _RUN_CACHE["depth"] > 0 and name in _RUN_CACHEABLE:
            _RUN_CACHE["json"][name] = val


def _load_json_uncached(name, default=None):
    # 2026-11-05：案例库真值在 SQLite（case_library 表），`cases.json` 只是镜像。
    # 收口在这里，所有走 load_json("cases.json") 的调用方（gen_case_drafts 等）
    # 自动改读库，不必逐个改调用点。
    if name == "cases":
        import case_store as CS
        return CS.load_cases()
    if name == "candidates":
        import candidate_store as CSt
        p = os.path.join(DATA_DIR, "candidates.json")
        if not os.path.exists(p) and default is not None:
            return default
        # 显式传 path：测试会替换 H.DATA_DIR 到临时目录，不能读默认真台账
        return CSt.load_candidates(path=p)
    path = os.path.join(DATA_DIR, name + ".json")
    if not os.path.exists(path):
        return default if default is not None else []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_json(name, default=None):
    hit, val = _json_cache_hit(name)
    if hit:
        return list(val) if isinstance(val, list) else val
    val = _load_json_uncached(name, default)
    _json_cache_put(name, val)
    return list(val) if isinstance(val, list) else val


def save_json(name, payload):
    """写 data/<name>.json，固定 LF + 原子写。

    2026-12-01 起仓库统一 `eol=lf`，写盘不再跟随原文件行尾：跟随 CRLF
    会把历史污染一路固化。`newline="\\n"` 保证 Windows 文本模式也不会
    翻译成 CRLF；原子性由 atomicio 保证（tmp + fsync + os.replace）。
    """
    _invalidate_run_cache(name)
    if name == "cases":
        # 写库 + 重导镜像（格式由 case_store/db 统一负责，不再探测换行）
        import case_store as CS
        CS.save_cases(payload)
        return
    if name == "candidates":
        import candidate_store as CSt
        CSt.save_candidates(payload, path=os.path.join(DATA_DIR, "candidates.json"))
        return
    path = os.path.join(DATA_DIR, name + ".json")
    # 行尾固定 LF：`.gitattributes` 全局 `eol=lf`，跟随磁盘只会把 CRLF 固化下去
    # （2026-12-01：sync_longtail/bili_draft_sync 就是把 CRLF 一路带成顽疾的）。
    atomicio.write_json(path, payload, indent=2, newline="\n")


def detect_newline(path, default="\n"):
    """兼容入口：读文件头几百字节判断换行风格。

    写盘已固定 LF，不再使用该函数决定行尾；保留给旧调用方做只读检测。
    """
    return atomicio.detect_newline(path, default)


# ---------------------------------------------------------------- HTTP 传输
#
# 2026-12-19（#352）实测：urllib 的 HTTPSHandler 每个实例都 ssl.create_default_context()，
# 在 Windows 上要枚举整个证书库（单次 ~0.1s，且 Python 侧被 GIL 串行化）。一轮
# 采集 70–80 个 HTTPS 请求就是 7–8s 的隐形串行 —— 表现为各并发池的请求出发
# 时刻以 ~7–9 个/秒匀速错峰（profile_round 可见）。共享一个 SSLContext 后
# 每请求只剩 ~1ms，错峰消失，所有池的第一波请求真正同时出发。
_SSL_CTX = ssl.create_default_context()


def _new_opener():
    """每次请求一个轻量 opener（ProxyHandler 与旧路径语义一致：绕过环境代理），
    但 HTTPSHandler 共享证书上下文 —— opener 本身构建开销 ~1ms，证书库只枚举一次。"""
    proxies = {k: os.environ.get(k) for k in PROXY_ENV_KEYS if os.environ.get(k)}
    if proxies:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=_SSL_CTX))


# ---------------------------------------------------------------- 线程池银行
#
# 2026-12-19（#352）实测：submit() 本身会**创建工作线程**，而在几十个线程
# 同时抓取的 GIL 高压下，新线程要等 0.1-0.6s 才能拿到 GIL 报告自己已启动
# （threading.Thread.start() 同步等待 _started 事件）—— 30 个 IH 详情页的
# 提交因此被拉成 ~6s 的长蛇，各阶段的请求波次全部被拖长。
# 解法：按宽度建**常驻池**（bank），在 GIL 还空闲的窗口提前把线程生成好；
# 之后真正的 submit 一律命中空闲线程的快路径（微秒级）。池按运行期界定
# （_leave_run_cache 统一 shutdown），非运行期（单测直调）回落到普通池。
_POOL_BANK = {}                      # width -> ThreadPoolExecutor
_POOL_BANK_LOCK = threading.Lock()


def _prespawn(ex, n):
    """把池的工作线程提前生成到 n 个（幂等：已有的空闲线程直接复用）。

    占位任务必须用 **sleep** 而不是 int：CPython 3.9+ 的 submit 有
    「空闲线程快路径」（_idle_semaphore），int 占位会被已建线程秒接秒还，
    信号量一放行后续 submit 就不再建线程 —— 实测 30 席只建成 7 席
    （高压下更少，见 bench 时 threads=3）。sleep 占位让整批 submit 都落在
    「无线程空闲」的窗口里，逼 _adjust_thread_count 逐个建线程；
    sleep 本身不持 GIL，30 个占位并行睡完只花 ~0.1s（GIL 空闲时）。
    """
    need = max(0, int(n) - len(getattr(ex, "_threads", [])))
    if need <= 0:
        return
    futs = [ex.submit(time.sleep, max(0.08, 0.004 * need))
            for _ in range(need)]
    for f in futs:
        f.result()


def _bank_pool(width):
    """取「宽度 = width」的常驻共享池。只给**叶子级抓取波次**用
    （任务本身不再等待其它池），否则有互相占坑死锁的风险。"""
    width = max(1, int(width))
    if _RUN_CACHE["depth"] <= 0:
        # 非运行期（单测/库内直调）：不建银行，保持普通池语义
        return ThreadPoolExecutor(max_workers=width)
    with _POOL_BANK_LOCK:
        ex = _POOL_BANK.get(width)
        if ex is None:
            ex = ThreadPoolExecutor(max_workers=width)
            ex._is_bank = True                     # 标记：调用方不要 shutdown
            _POOL_BANK[width] = ex
    _prespawn(ex, width)
    return ex


def http_json(url, timeout=25, headers=None, data=None):
    """带重试的 JSON 请求。默认绕过环境代理（本地代理常带 TLS 问题）。"""
    hdrs = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, data=data)

    opener = _new_opener()

    last = None
    for attempt in range(3):
        try:
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            last = "HTTP %s" % e.code
            if e.code in (401, 403, 404):
                break
        except Exception as e:                                  # noqa: BLE001
            last = "%s: %s" % (type(e).__name__, e)
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last or "unknown error")


def slugify(text, taken):
    base = re.sub(r"[^a-z0-9]+", "-", (text or "cand").lower()).strip("-") or "cand"
    if base not in taken:
        return base
    i = 2
    while "%s-%d" % (base, i) in taken:
        i += 1
    return "%s-%d" % (base, i)


# 去重名单覆盖的四张表。**inbox_archive 必须在里面**（2026-10-21 修）：
# archive 装的是「队列满了溢出的」和「已晋升的」两类留底，两者都不该再被采回来。
# 漏掉它时，溢出归档的条目下一轮又会被原样采进队列 —— 实测 19 条 id 同时在
# inbox 与 archive（archive.archived_at 2026-09-17、inbox.added_at 2026-10-13），
# 另有 35 条仅大小写 / 标点不同。净效果是队列被老条目反复占满、新素材挤不进来，
# 而 last_harvest 的 added 数字虚高。
DEDUP_FILES = ("inbox", "inbox_archive", "candidates", "cases")


# 跨运行磁盘缓存 + 单飞行构建（2026-12-19，#352 迭代 10）：去重集合是从
# DEDUP_FILES 四份数据文件纯派生的（解析 ~0.5s，cases.json 一份就 0.44s，
# norm_name 才 0.015s——大头全是 JSON parse）。文件没动（mtime_ns+size 指纹
# 一致）就直接复用上次建好的集合，启动段省掉整个解析；指纹不一致（采集
# 写过台账）才重建并刷新缓存。单飞行锁让 _main 的预热线程与流构造器
# （_EarlyHnStream/_EarlyTmStream 的 seen0）只建一次——此前两者竞态，
# 抢输的一方串行重建 ~0.5s，预热线程白干。缓存放 tmp/（已 gitignore），
# 写坏/缺目录一律静默跳过走重建（缓存是纯加速器，不是依赖）。
_SEEN_BUILD_LOCK = threading.Lock()


def _dedup_files_sig():
    """四个去重源文件的 (mtime_ns, size) 指纹；缺文件记 None。"""
    sig = []
    for n in DEDUP_FILES:
        try:
            st = os.stat(os.path.join(DATA_DIR, n + ".json"))
            sig.append([st.st_mtime_ns, st.st_size])
        except OSError:
            sig.append(None)
    return sig


def _seen_cache_file():
    return os.path.join(ROOT, "tmp", "seen_keys.cache.json")


def _seen_disk_load(sig):
    try:
        with open(_seen_cache_file(), encoding="utf-8") as f:
            blob = json.load(f)
        # DATA_DIR 必须一起校验：跨运行缓存是「四份去重文件的派生集合」，
        # 而测试/库内调用会切换 DATA_DIR；只看 (mtime_ns, size) 会把 A 目录
        # 的集合错配给 B 目录（2026-12-19 提速引入，12-22 实测命中）。
        if blob.get("dir") != DATA_DIR or blob.get("sig") != sig:
            return None
        return {k: set(v) for k, v in blob["sets"].items()}
    except Exception:                                          # noqa: BLE001
        return None


def _seen_disk_save(sig, out):
    try:
        os.makedirs(os.path.dirname(_seen_cache_file()), exist_ok=True)
        blob = {"dir": DATA_DIR, "sig": sig,
                "sets": {k: sorted(v) for k, v in out.items()}}
        part = _seen_cache_file() + ".part"
        with open(part, "w", encoding="utf-8") as f:
            json.dump(blob, f)
        os.replace(part, _seen_cache_file())
    except Exception:                                          # noqa: BLE001
        pass


def seen_keys(inbox=None):
    """已有的条目，返回 {"ids", "names", "slugs"} 三个集合。

    `inbox` 传已读进来的列表可以省一次 IO（调用方本来就要用它）。
    名称走 text_clean.norm_name —— 与 triage 的重复检测同一个口径。

    `slugs` 专给 TrustMRR sitemap 通道：那条通道按 slug 判重（比名称准，
    同名不同 slug 的两个项目不该互相拦）。
    """
    use_cache = False
    out = None
    if inbox is None:
        with _RUN_CACHE["lock"]:
            cached = (_RUN_CACHE["seen"]
                      if _RUN_CACHE["depth"] > 0 else None)
        if cached is not None:
            return {k: set(v) for k, v in cached.items()}
        use_cache = _RUN_CACHE["depth"] > 0
        disk = _seen_disk_load(_dedup_files_sig())
        if disk is not None:
            out = disk
        else:
            # 单飞行：整个「构建+落盘」都握在锁里——后到者等锁后再查一次
            # 磁盘即可共享（预热线程先建、流构造器后到，绝不重复建第二遍）
            with _SEEN_BUILD_LOCK:
                disk = _seen_disk_load(_dedup_files_sig())
                if disk is not None:
                    out = disk
                else:
                    out = {"ids": set(), "names": set(), "slugs": set()}
                    rows = [load_json("inbox", []) or []] + [
                        load_json(n, []) or [] for n in DEDUP_FILES[1:]]
                    for group in rows:
                        for c in group:
                            if c.get("id"):
                                out["ids"].add(c["id"])
                            if c.get("trustmrr_slug"):
                                out["slugs"].add(c["trustmrr_slug"])
                            k = TC.norm_name(c.get("name"))
                            if k:
                                out["names"].add(k)
                    _seen_disk_save(_dedup_files_sig(), out)
    else:
        out = {"ids": set(), "names": set(), "slugs": set()}
        rows = [inbox] + [load_json(n, []) or [] for n in DEDUP_FILES[1:]]
        for group in rows:
            for c in group:
                if c.get("id"):
                    out["ids"].add(c["id"])
                if c.get("trustmrr_slug"):
                    out["slugs"].add(c["trustmrr_slug"])
                k = TC.norm_name(c.get("name"))
                if k:
                    out["names"].add(k)
    if use_cache:
        with _RUN_CACHE["lock"]:
            if _RUN_CACHE["depth"] > 0:
                _RUN_CACHE["seen"] = {k: set(v) for k, v in out.items()}
    return {k: set(v) for k, v in out.items()}


def clean(text):
    """去 HTML 标签、反转义、压空白。"""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- 过滤器

class Filter:
    """照 sources.json 里的 filter_rules 去掉广告与新闻稿。

    2026-10-23 修（howtomakemi 增量暴露的误杀）：
    - 词边界匹配：裸子串会把 facebook/notebook/writebook 里的 "ebook"、
      西语 tipos 里的 "ipo" 当成丢弃词——TrustMRR 一手档案里 14 条过门槛的
      被砍 13 条，全是这么死的。
    - 否定前缀保护："no free trial" 说的是「没有试用」，恰是正面信号，
      不能反过来把它当广告词毙掉。
    """

    # 否定前缀：出现在丢弃词前面时，说明该词被否定，不算命中
    NEG_PREFIX = re.compile(
        r"(?:\bno|\bnot|\bwithout|\bnever|\bzero)\s+$"
    )

    def __init__(self, rules):
        self.drop = [k.lower() for k in rules.get("drop_keywords", [])]
        keep = [k.lower() for k in rules.get("keep_signals", [])]
        # 词边界匹配：避免 "source-bootstrapped OpenJDK" 这类技术术语误命中创业信号
        self.keep_re = re.compile(
            "|".join(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(k) for k in keep), re.I
        ) if keep else None
        # drop 词同样按词边界编译（修子串误杀；"we're hiring" 这类含空格的
        # 句式词整串匹配）
        self.drop_re = re.compile(
            "|".join(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(k) for k in self.drop),
            re.I,
        ) if self.drop else None

    def verdict(self, text):
        if not text:
            return False, "空文本"
        low = text.lower()
        if self.drop_re:
            for m in self.drop_re.finditer(low):
                kw = m.group(0)
                # 否定前缀保护：往前看几个词是不是 "no/without/never" 等
                head = low[max(0, m.start() - 24):m.start()]
                if self.NEG_PREFIX.search(head):
                    continue
                return False, "命中丢弃词: %s" % kw
        if self.keep_re and self.keep_re.search(low):
            return True, ""
        # 含收入信号也放行
        if re.search(r"\b(mrr|arr|revenue|paying|subscribers?)\b", low):
            return True, ""
        return False, "无保留信号"


def extract_money(text):
    """从文本里抽出金额，返回 (数字, 原文片段)。

    注意：这只是「疑似金额」。可能是价格、可能是收入，也可能只是举例。
    所以返回值一律标注为待核，不能直接写进精写库。
    """
    if not text:
        return None, ""
    m = re.search(r"\$\s?([\d,]+(?:\.\d+)?)\s?([kKmMbB])?", text)
    if not m:
        return None, ""
    val = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").lower()
    mult = {"k": 1e3, "m": 1e6, "b": 1e9}.get(unit, 1)
    if val * mult < 50:                       # 太小的数多半是行价，不是收入
        return None, ""
    return int(val * mult), m.group(0)


# 看起来像「提问 / 讨论」而不是「产品」的标题
QUESTION_RE = re.compile(
    r"^(are|is|why|how|what|should|does|do|can|would|who|when|which|"
    r"anyone|thoughts|ask\s+hn|who\s+else|tell\s+hn)\b",
    re.I,
)


def split_title(title):
    """把 'Name – tagline' / 'Name: tagline' 拆成 (名称, 补充说明)。"""
    t = title.strip()
    m = re.match(r"^(.{2,60}?)\s*[–—\-:|·]\s+(.{4,})$", t)
    if m:
        head = m.group(1).strip(" -–—:|")
        # 名称看起来应该像专有名词：不含句末标点、词数不多
        if head and len(head.split()) <= 5 and not QUESTION_RE.match(head):
            return head, t
    return t[:90], t


def looks_like_product(item):
    """判断这条素材是不是「有人在为自己的产品说话」。"""
    title = item.get("title") or ""
    url = item.get("url") or ""
    if not title:
        return False, "无标题"
    if title.rstrip().endswith("?"):
        return False, "提问帖"
    if QUESTION_RE.match(title):
        return False, "讨论帖"
    # Ask HN 且没有外链 → 是讨论，不是产品
    if re.match(r"^(Ask|Tell)\s+HN", title, re.I) and "news.ycombinator.com" in url:
        return False, "Ask/Tell HN 讨论"
    return True, ""


# ---------------------------------------------------------------- 采集源

def _hn_process_hits(data):
    """把一个 Algolia 查询的 hits 加工成素材条目（纯函数，供逐查询流式调用）。"""
    out = []
    for hit in data.get("hits", []):
        title = clean(hit.get("title") or "")
        if not title:
            continue
        body = clean(hit.get("story_text") or "")
        raw_item = {
            "title": title,
            "url": hit.get("url")
                   or ("https://news.ycombinator.com/item?id=%s" % hit.get("objectID")),
        }
        ok, _why = looks_like_product(raw_item)
        if not ok:
            continue
        name, _ = split_title(re.sub(r"^(Show|Ask)\s+HN\s*[:\-–]\s*", "", title, flags=re.I))
        out.append({
            "name": name[:90],
            "one_liner": (body[:240] or title)[:240],
            "url": raw_item["url"],
            "points": hit.get("points") or 0,
            "comments": hit.get("num_comments") or 0,
            "created_at": (hit.get("created_at") or "")[:10],
            # 留着给 enrich_added 抓评论区正文用（HN 的真话都在评论里）
            "object_id": str(hit.get("objectID") or ""),
            "_blob": title + " " + body,
            "_origin": "hn",
        })
    return out


def harvest_hn(limit, keywords, on_batch=None):
    """Hacker News via Algolia —— 免费、免 key、当前唯一零门槛可跑通的源。

    on_batch(new_items)／on_batch(None)：每个查询的命中处理完就回调一批，
    None 表示全部查询处理完。供早补 HN 评论流式启动（第一个查询回来就开抓，
    不用等最慢的查询）。查询处理仍按 queries 原顺序，产出 items 与串行逐字一致。
    """
    if on_batch is None:
        on_batch = getattr(_HN_SINK, "cb", None)
    items = []
    queries = [
        # 最新发布：抢先看到刚上线的东西（分数通常还没起来）
        ("https://hn.algolia.com/api/v1/search_by_date?tags=show_hn&hitsPerPage=%d" % limit),
        # 已跑出热度：分数有区分度，简报排序才有意义（光靠"最新"全是 0 分噪声）
        ("https://hn.algolia.com/api/v1/search?tags=show_hn&numericFilters=points>15&hitsPerPage=%d"
         % max(20, limit // 2)),
    ]
    for kw in keywords:
        queries.append(
            "https://hn.algolia.com/api/v1/search_by_date?tags=story&query=%s&hitsPerPage=%d"
            % (urllib.parse.quote(kw), max(10, limit // 2))
        )

    # 9 个 Algolia 查询彼此独立：有界并发取回，**按 queries 原顺序**逐个等结果、
    # 逐个处理命中（命中顺序、去重与串行完全一致；同一个 hit 跨查询重复时仍是
    # 先到先得）。不等最慢的查询回来才开始处理第一个 —— 早补评论因此能提前数秒。
    w = _parallel_width(len(queries))
    if w:
        def _hn_one(url):
            try:
                return http_json(url), None
            except Exception as e:                             # noqa: BLE001
                return None, e
        ex = _bank_pool(w)
        futs = [ex.submit(_hn_one, url) for url in queries]
        for url, fut in zip(queries, futs):
            data, err = fut.result()
            if err is not None:
                print("    [!] HN 请求失败: %s" % err)
                continue
            new_items = _hn_process_hits(data)
            items.extend(new_items)
            if on_batch is not None and new_items:
                on_batch(new_items)
    else:
        for url in queries:
            try:
                data, err = http_json(url), None
            except Exception as e:                             # noqa: BLE001
                data, err = None, e
            if err is not None:
                print("    [!] HN 请求失败: %s" % err)
                continue
            new_items = _hn_process_hits(data)
            items.extend(new_items)
            if on_batch is not None and new_items:
                on_batch(new_items)
    if on_batch is not None:
        on_batch(None)                # 结束信号：不再有新批次
    return items


def harvest_producthunt(limit, token):
    """Product Hunt GraphQL —— 需要 token。"""
    if not token:
        print("    [skip] Product Hunt 需要 token，跳过（--token 或在环境变量 PH_TOKEN 里给）")
        return []
    query = """
    query($n:Int){ posts(first:$n, order:VOTES){ edges{ node{
      name tagline url votesCount createdAt
      topics{ edges{ node{ name } } }
      makers{ name }
    } } } }
    """
    payload = json.dumps({"query": query, "variables": {"n": limit}}).encode("utf-8")
    try:
        data = http_json("https://api.producthunt.com/v2/api/graphql",
                         headers={"Authorization": "Bearer " + token,
                                  "Content-Type": "application/json"},
                         data=payload)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] PH 请求失败: %s" % e)
        return []

    items = []
    edges = (((data.get("data") or {}).get("posts") or {}).get("edges")) or []
    for e in edges:
        n = e.get("node") or {}
        topics = " ".join(
            (t.get("node") or {}).get("name", "")
            for t in ((n.get("topics") or {}).get("edges") or [])
        )
        items.append({
            "name": (n.get("name") or "")[:90],
            "one_liner": clean(n.get("tagline") or "")[:240],
            "url": n.get("url") or "",
            "points": n.get("votesCount") or 0,
            "comments": 0,
            "created_at": (n.get("createdAt") or "")[:10],
            "_blob": "%s %s %s" % (n.get("name") or "", n.get("tagline") or "", topics),
            "_origin": "ph",
        })
    return items


# ---------------------------------------------------------------- Toolify（发现面）
#
# 为什么单列一节（2026-11-23）：文章《一个人做的免费小工具，凭什么每月 1000 万访问》
# 拆站法的第一步是「从大站的整页关键词里筛小需求」。Toolify 的 /tool/<slug> 详情页
# 恰好公开了 Monthly Visitors + Traffic Sources + Top Keywords（含 CPC）——
# 这就是那条方法论要的原料。但它是**第三方估算的流量**，不是收入，因此：
#   1. source_kind 钉死 discovery，绝不碰 mrr / arr / last_30d_revenue 字段；
#   2. 流量与关键词写进专属 `toolify` 块，inbox 条目 headline 永远「未获取」；
#   3. promote_to_candidates 不认 toolify 来源（只认 trustmrr / hn_evidence），
#      所以它天然只能当人工选题雷达 / --tm-seeds 线索源，不会自动进深核。
#
# 站点约定：robots.txt 明示 Crawl-delay: 5；默认 UA 被 403，必须带完整浏览器头。
#
# 🚨 2026-11-23 实测：**这条「发现面 → 一手收入」的链路是死的**，别再按
# 「筛出官网喂 --tm-seeds」的思路往下建（数据见 sources.json 的 caveat）：
#   · 正向最严口径（只认官网域名完全相等，排除 App Store 等聚合域名）：
#     /most-used 前 60 条命中 0、/new 前 22 条命中 0；
#   · 反向（TrustMRR 有收入的站 → 找它的 Toolify 页）：4 个普通生意 + 4 个
#     AI 类，域名派生 slug 全部 404 —— Toolify 只收 3.1 万个 AI 工具，
#     而 TrustMRR 的收入大头是普通生意，两边人群不重叠；
#   · 站点搜索页是 JS 渲染（换 q 返回同一批卡片），没有服务端检索可做反查。
# ⚠️ 松口径（按名字猜 slug / 按 host 求交）会造出**看起来像命中**的脏数据：
#   同一轮里 apps.apple.com、chromewebstore.google.com 这类聚合域名把 4 个
#   不同产品全映射到同一个 TrustMRR slug，6/6 全假。以后要做 join，
#   必须排除聚合域名 + 只认官网域名相等，绝不按名字猜。
# 结论：本采集器只保留「人工选题雷达」用途，产出不进任何自动链路。
# ⚠️ 另一个实测约束：403 是**频次触发**的，不只是头缺失。同一天连续抓约 90 个
#    详情页后，整域（含 /most-used）开始持续 403，隔 30 秒复查仍是 403，
#    换 URL 无效。所以它天生不适合定时任务；人工按需跑一轮（≤20 个详情）。

TOOLIFY_LIST_URL = "https://www.toolify.ai/most-used"
TOOLIFY_DELAY = 5.0          # 遵守 robots.txt 的 Crawl-delay: 5
TOOLIFY_MAX_DETAIL = 20      # 单轮详情页上限，和有界的 IH / ARR 通道同口径

# 可切换的发现面。**默认 most-used 是为了兼容，但它实测是最差的一面**：
# 2026-11-23 抓前 60 个详情，20 个是大厂，其余几乎全在千万级月访问，
# 只有一个（ThumbnailCreator 94.5K）够得上「个人能做」的量级。
#   most-used  巨头榜，有流量数据，但没有个人可做的目标
#   new        全是 indie 新品（120 个），**但 16/22 详情页还没有流量数据**
#   category   分类页（74 个），量级中段、有详情数据——要按需指定
#              `--toolify-list category:ai-music-generator`
# 这三种面共同的结论见 sources.json 的 caveat：Toolify 与本库的证据链无交集。
TOOLIFY_SURFACES = {
    "most-used": "https://www.toolify.ai/most-used",
    "new": "https://www.toolify.ai/new",
}
TOOLIFY_CATEGORY_PREFIX = "https://www.toolify.ai/category/"
TOOLIFY_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}


def _fetch_toolify(url, timeout=30):
    """抓 Toolify 页面。默认 UA 会被 403；与 harvest 其它通道一样绕环境代理。"""
    req = urllib.request.Request(url, headers=TOOLIFY_BROWSER_HEADERS)
    proxies = {k: os.environ.get(k) for k in PROXY_ENV_KEYS if os.environ.get(k)}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if proxies \
        else urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as r:
        body = r.read()
    if body[:2] == b"\x1f\x8b":                     # gzip
        body = gzip.decompress(body)
    return body.decode("utf-8", "replace")


def parse_toolify_listing(page):
    """榜单页 → [(slug, /tool/slug)]。去重保序，跳过广告位（无 data-handle）。"""
    seen, out = set(), []
    for m in re.finditer(r'data-handle="([^"]+)"[^>]*class="[^"]*tool-item', page):
        slug = m.group(1).strip()
        if slug and slug not in seen:
            seen.add(slug)
            out.append((slug, "/tool/" + slug))
    if not out:                                     # 结构变了时的兜底：只认 /tool/ 路径
        for href in dict.fromkeys(re.findall(r'href="(/tool/[^"?#]+)"', page)):
            slug = href.rsplit("/", 1)[-1]
            if slug and slug not in seen:
                seen.add(slug)
                out.append((slug, href))
    return out


def _toolify_meta(page, name):
    m = re.search(r'<meta[^>]*name="' + re.escape(name) + r'"[^>]*content="([^"]*)"', page)
    if not m:
        m = re.search(r'<meta[^>]*content="([^"]*)"[^>]*name="' + re.escape(name) + r'"', page)
    return html.unescape(m.group(1)) if m else ""


def parse_toolify_tool(page, url=""):
    """详情页 → 结构化发现线索（没有收入数字；关键词是文章方法论的原料）。"""
    og = _toolify_meta(page, "og:title")
    m = re.search(r'<h1[^>]*class="[^"]*tool-name[^"]*"[^>]*>(.*?)</h1>', page, re.S)
    name = clean(m.group(1)) if m else og.split(":")[0].strip()
    tagline = _toolify_meta(page, "description")
    if name and tagline.startswith(name + ":"):
        tagline = tagline[len(name) + 1:].strip()

    site = ""
    m = re.search(r'href="(https?://[^"]*utm_source=toolify[^"]*)"', page)
    if m:
        site = m.group(1).split("?")[0]

    visitors = ""
    m = re.search(r'Monthly Visitors:\s*</div>\s*<div[^>]*>\s*(?:<!---->\s*)?'
                  r'<span[^>]*>([^<]+)</span>', page)
    if m:
        visitors = clean(m.group(1))

    traffic = {}
    for label, val in re.findall(
            r'<div class="traffic-tleft"[^>]*><span[^>]*>([^<]+)</span></div>\s*'
            r'<div class="traffic-tright"[^>]*><span[^>]*>([^<]+)</span></div>', page):
        if label and label not in traffic:
            traffic[clean(label)] = clean(val)

    keywords = []
    block = page[page.find("Top Keywords"):]
    block = block[:block.find("</div></div></div>", 200)] if block else ""
    for mm in re.finditer(r'<div class="traffic-td"[^>]*>\s*'
                          r'<div class="traffic-tleft[^"]*"[^>]*><span[^>]*>([^<]*)</span></div>\s*'
                          r'<div class="traffic-tleft[^"]*"[^>]*><span[^>]*>([^<]*)</span></div>\s*'
                          r'<div class="traffic-tleft[^"]*"[^>]*><span[^>]*>([^<]*)</span></div>',
                          block):
        kw = clean(mm.group(1))
        if kw and kw != "Keyword":
            keywords.append({"keyword": kw, "traffic": clean(mm.group(2)),
                             "cpc": clean(mm.group(3))})
        if len(keywords) >= 10:
            break

    return {"name": name[:90], "one_liner": tagline[:240], "website": site,
            "detail_url": url,
            "monthly_visitors": visitors, "traffic": traffic, "keywords": keywords}


def toolify_list_url(spec=""):
    """把 `most-used` / `new` / `category:<slug>` 解析成榜单 URL。

    未知取值直接 ValueError —— 打错一个 slug 就静默抓成 404 页面、
    产出 0 条，比报错更难查（和「空分片」同一类坑）。
    """
    spec = (spec or "most-used").strip()
    if spec in TOOLIFY_SURFACES:
        return TOOLIFY_SURFACES[spec]
    if spec.startswith("category:"):
        slug = spec.split(":", 1)[1].strip()
        if slug and re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            return TOOLIFY_CATEGORY_PREFIX + slug
    raise ValueError("未知的 toolify 榜单面：%r（可用：%s / category:<slug>）"
                     % (spec, " / ".join(sorted(TOOLIFY_SURFACES))))


def harvest_toolify(limit=20, delay=TOOLIFY_DELAY, list_url=None):
    """抓 Toolify 榜单，逐条打开详情页。有界、带 robots 礼貌间隔。

    list_url 必须来自 toolify_list_url()，别直接塞手写 URL：
    切换发现面的正确姿势是 `--toolify-list category:<slug>`。
    """
    url = list_url or TOOLIFY_LIST_URL
    try:
        page = _fetch_toolify(url)
    except Exception as exc:
        print("    [!] Toolify 榜单抓取失败（%s）：%s" % (url, str(exc)[:120]))
        return []
    slugs = parse_toolify_listing(page)[:max(0, limit)]
    print("    → 榜单 %s 拿到 %d 个工具，本次抓 %d 个详情（间隔 %.0fs）"
          % (url.rsplit("/", 1)[-1], len(parse_toolify_listing(page)), len(slugs), delay))
    items = []
    for i, (slug, path) in enumerate(slugs):
        if i and delay > 0:
            time.sleep(delay)
        url = "https://www.toolify.ai" + path
        try:
            detail = parse_toolify_tool(_fetch_toolify(url), url)
        except Exception as exc:
            print("    [!] 跳过 %s：%s" % (slug, str(exc)[:80]))
            continue
        if not detail["name"]:
            continue
        blob = " ".join([detail["name"], detail["one_liner"],
                         " ".join(k["keyword"] for k in detail["keywords"])])
        detail["_blob"] = blob
        detail["_origin"] = "toolify"
        detail["_toolify_detail"] = detail    # 自引用：组装时一次取全，不另存全局变量
        items.append(detail)
    return items


def _fetch_html_keepalive(url, timeout, hdrs):
    """keep-alive 路径的 GET 页面，支持同/跨 host 重定向（≤4 跳）。
    跳数超限或目标带 query 等池覆盖不了的形式时抛 ValueError，
    由 _fetch_html 回落 urllib 原路径。"""
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or p.username or p.query or p.fragment:
        raise ValueError("pool-skip: 不支持的形式")
    hops = 0
    base = url
    while True:
        conn = None
        last = None
        for attempt in range(3):
            try:
                conn = _text_conn_take(p.netloc)
                if conn is None:
                    conn = http.client.HTTPSConnection(
                        p.hostname, 443 if p.port is None else p.port,
                        timeout=timeout, context=_SSL_CTX)
                conn.request("GET", p.path or "/", headers=hdrs)
                r = conn.getresponse()
                raw = r.read()                 # 读净才能复用
                if r.status in (301, 302, 303, 307, 308):
                    loc = r.getheader("Location")
                    conn.close()
                    conn = None
                    if not loc or hops >= 4:
                        raise ValueError("pool-skip: 重定向交回 urllib")
                    base = urllib.parse.urljoin(base, loc)
                    p = urllib.parse.urlsplit(base)
                    if p.scheme != "https" or p.username or p.query \
                            or p.fragment:
                        raise ValueError("pool-skip: 重定向交回 urllib")
                    hops += 1
                    break                      # 跳出重试循环，去请求下一跳
                if r.will_close:
                    conn.close()
                    conn = None
                if r.status >= 400:
                    if conn is not None:
                        _text_conn_put(p.netloc, conn)
                        conn = None
                    raise urllib.error.HTTPError(url, r.status, r.reason,
                                                 r.headers, io.BytesIO(raw))
                if conn is not None:
                    _text_conn_put(p.netloc, conn)
                    conn = None
                if raw[:2] == b"\x1f\x8b" or (
                        r.getheader("Content-Encoding") or ""
                ).lower().strip() == "gzip":
                    try:
                        raw = gzip.decompress(raw)
                    except Exception:          # noqa: BLE001
                        pass                   # 解压失败退回原字节，保持旧行为
                return raw.decode("utf-8", "replace")
            except (urllib.error.HTTPError, ValueError):
                raise
            except Exception as e:                                 # noqa: BLE001
                last = e
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:                              # noqa: BLE001
                        pass
                    conn = None
        # 走到这说明重试耗尽（非重定向场景）或这跳请求失败
        if last is None:               # 重定向 break 进来的，继续下一跳
            continue
        raise last


def _fetch_html(url, timeout=30):
    """抓 HTML 页面，gzip 自动解压（IH 产品页 133KB 未压缩时字节量本身是
    并发瓶颈，2026-12-19 起带 Accept-Encoding: gzip）。

    走 keep-alive 连接池（与 _fetch_text 同一个池，省每请求 ~0.2-0.3s 握手，
    IH 详情页是当前关键路径）；池覆盖不了的（重定向超限、连接被掐、非 https）
    回落 urllib 原路径，行为与改动前一致。
    """
    hdrs = {"User-Agent": UA,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip"}
    try:
        return _fetch_html_keepalive(url, timeout, hdrs)
    except ValueError:
        pass                       # pool-skip（重定向超限等）→ 回落 urllib
    except urllib.error.HTTPError:
        raise                      # >=400 语义保持，调用方照旧捕获
    except Exception:                                          # noqa: BLE001
        pass                       # 池路径连接异常 → 回落 urllib 兜底
    req = urllib.request.Request(url, headers=hdrs)
    opener = _new_opener()
    with opener.open(req, timeout=timeout) as r:
        raw = r.read()
        enc = (r.headers.get("Content-Encoding") or "").lower().strip()
    if raw[:2] == b"\x1f\x8b" or enc == "gzip":
        try:
            raw = gzip.decompress(raw)
        except Exception:                                      # noqa: BLE001
            pass                                               # 解压失败退回原字节，保持旧行为
    return raw.decode("utf-8", "replace")


def _fetch_html_bounded(url, timeout=30, max_seconds=150, max_bytes=16 * 1024 * 1024):
    """带**总耗时**上限的抓取（urlopen 的 timeout 只管 socket 空闲）。

    为什么需要这个：urlopen(timeout=N) 只约束「连接/读取空闲超过 N 秒」，
    对方慢慢滴数据的话连接一直是活的，永远不会超时 —— 实测 IndieHackers 的
    sitemap 分片（~10.6MB）能拖到 4 分钟以上，无人值守的每日任务不能这么等。

    所以这里按块读，到 max_seconds 或 max_bytes 就停下，把已下到的部分交出去。
    对 sitemap 这种「能解析多少算多少」的场景，部分结果也照样有用
    （正则要求闭合标签，截断处的半条记录会自然被丢掉，不会产生脏 slug）。
    """
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept-Language": "en-US,en;q=0.9"})
    opener = _new_opener()

    started = time.time()
    buf = bytearray()
    truncated = False
    with opener.open(req, timeout=timeout) as r:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) >= max_bytes:
                truncated = True
                break
            if (time.time() - started) > max_seconds:
                truncated = True
                break
    if truncated:
        print("    [i] 下到上限（%.0fs / %.1fMB），用已拿到的部分继续"
              % (time.time() - started, len(buf) / 1048576.0))
    return buf.decode("utf-8", "replace")


def _walk_jsonld(node, out):
    """递归收集 JSON-LD 里的 ItemList 条目。"""
    if isinstance(node, list):
        for x in node:
            _walk_jsonld(x, out)
    elif isinstance(node, dict):
        if node.get("@type") == "ItemList":
            for it in (node.get("itemListElement") or []):
                out.append(it)
        for v in node.values():
            if isinstance(v, (dict, list)):
                _walk_jsonld(v, out)


TRUSTMRR_API = "https://trustmrr.com/api/ai"
TRUSTMRR_SITE = "https://trustmrr.com"
TRUSTMRR_DISCOVERY_API = TRUSTMRR_SITE + "/api/ai/discovery"

# TrustMRR 上低于这个月收入的条目没有案例价值（多为刚上线或已停摆）。
# 0 表示「要求有收入数据」，但确实拿不到收入的仍放行（宁可留线索也不漏）。
TRUSTMRR_MRR_FLOOR = 100

# 国家码 -> 中文。只列常见来源国，其余回落成原始码。
COUNTRY_CN = {
    "US": "美国", "GB": "英国", "UK": "英国", "CA": "加拿大", "AU": "澳大利亚",
    "DE": "德国", "FR": "法国", "NL": "荷兰", "ES": "西班牙", "IT": "意大利",
    "SE": "瑞典", "NO": "挪威", "DK": "丹麦", "FI": "芬兰", "CH": "瑞士",
    "IE": "爱尔兰", "PL": "波兰", "PT": "葡萄牙", "AT": "奥地利", "BE": "比利时",
    "IN": "印度", "JP": "日本", "KR": "韩国", "SG": "新加坡", "CN": "中国",
    "HK": "中国香港", "TW": "中国台湾", "BR": "巴西", "AR": "阿根廷", "MX": "墨西哥",
    "IL": "以色列", "AE": "阿联酋", "TR": "土耳其", "UA": "乌克兰", "RU": "俄罗斯",
    "HR": "克罗地亚", "CZ": "捷克", "RO": "罗马尼亚", "TH": "泰国", "VN": "越南",
    "ID": "印度尼西亚", "MY": "马来西亚", "PH": "菲律宾", "NG": "尼日利亚",
    "ZA": "南非", "EG": "埃及", "CL": "智利", "CO": "哥伦比亚", "PE": "秘鲁",
    "NZ": "新西兰", "EE": "爱沙尼亚", "LT": "立陶宛", "LV": "拉脱维亚",
    "HU": "匈牙利", "BG": "保加利亚", "GR": "希腊", "RS": "塞尔维亚",
    "CY": "塞浦路斯", "PK": "巴基斯坦", "BD": "孟加拉国", "LK": "斯里兰卡",
    "NP": "尼泊尔", "GE": "格鲁吉亚", "AM": "亚美尼亚", "AZ": "阿塞拜疆",
    "KZ": "哈萨克斯坦", "UZ": "乌兹别克斯坦", "MA": "摩洛哥", "TN": "突尼斯",
    "KE": "肯尼亚", "GH": "加纳", "ET": "埃塞俄比亚", "SA": "沙特阿拉伯",
    "QA": "卡塔尔", "KW": "科威特", "BH": "巴林", "OM": "阿曼", "JO": "约旦",
    "LB": "黎巴嫩", "IQ": "伊拉克", "IR": "伊朗", "SK": "斯洛伐克",
    "SI": "斯洛文尼亚", "IS": "冰岛", "LU": "卢森堡", "MT": "马耳他",
    "MC": "摩纳哥", "MD": "摩尔多瓦", "BY": "白俄罗斯", "AL": "阿尔巴尼亚",
    "MK": "北马其顿", "BA": "波黑", "ME": "黑山", "CR": "哥斯达黎加",
    "PA": "巴拿马", "GT": "危地马拉", "DO": "多米尼加", "JM": "牙买加",
    "TT": "特立尼达和多巴哥", "UY": "乌拉圭", "PY": "巴拉圭", "BO": "玻利维亚",
    "EC": "厄瓜多尔", "VE": "委内瑞拉", "CU": "古巴", "ISL": "冰岛",
}


def country_cn(code):
    """把 ISO 国家码转成中文；认不出来就把原码留着。"""
    c = (code or "").strip().upper()
    if not c:
        return ""
    return COUNTRY_CN.get(c, c)


# TrustMRR 的 category 是英文（Artificial Intelligence / Design Tools / SaaS…），
# 而这个库自己的分类体系一直是中文的（AI 工具 / 开发者工具 / 交易市场…）。
# 两者原先直接混在 cases.json 里，于是同一个概念有两个分类名，
# 分类统计被劈成两半，封面风格表还要专门给英文名补一套键。
#
# 这里在**采集入口**归一化，和 country_cn 同一层：源站给什么不重要，
# 落进库里的必须是本库的分类。认不出来的原样留着 —— 别硬凑，
# 硬凑会把「确实没有合适分类」的情况伪装成「已归类」。
CATEGORY_CN = {
    "artificial intelligence": "AI 工具",
    "ai": "AI 工具",
    "ai tools": "AI 工具",
    "saas": "垂直行业 SaaS",
    "business": "企业服务",
    "enterprise": "企业服务",
    "marketing": "营销工具",
    "marketing tools": "营销工具",
    "sales": "企业服务",
    "developer tools": "开发者工具",
    "development": "开发者工具",
    "productivity": "企业服务",
    "design tools": "创作者经济",
    "design": "创作者经济",
    "content creation": "创作者经济",
    "content": "创作者经济",
    "social media": "创作者经济",
    "social": "创作者经济",
    "video": "创作者经济",
    "audio": "创作者经济",
    "music": "创作者经济",
    "marketplace": "交易市场",
    "ecommerce": "电商",
    "e-commerce": "电商",
    "retail": "电商",
    "education": "垂直行业 SaaS",
    "health": "垂直行业 SaaS",
    "healthcare": "垂直行业 SaaS",
    "finance": "垂直行业 SaaS",
    "fintech": "垂直行业 SaaS",
    "legal": "垂直行业 SaaS",
    "real estate": "Real Estate",
    "entertainment": "Entertainment",
    "mobile app": "移动应用",
    "mobile apps": "移动应用",
    "customer support": "客户服务",
    "customer success": "客户服务",
}


def category_cn(raw):
    """把 TrustMRR 的英文分类归一到本库的中文分类；认不出来就原样留着。"""
    c = (raw or "").strip()
    if not c:
        return ""
    return CATEGORY_CN.get(c.lower(), c)


def _money_cell(n):
    """把 API 里的裸数字格式化成阅读用字符串，给 metrics 兜底显示。"""
    try:
        v = float(n)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    return "$%s" % format(int(round(v)), ",")


def _pct_cell(n):
    """增速：API 给的是百分数（-13.44 表示 -13.44%）。"""
    try:
        v = float(n)
    except (TypeError, ValueError):
        return ""
    return "%+.1f%%" % v


def _unwrap_api_item(it):
    """把 /api/ai 的一条记录转成内部素材 dict。

    这是 TrustMRR 官方给 AI 用的公开端点，字段比首页 HTML 全得多
    （官网、排名、MRR、客户数、增速、分类、国家、创始人 X 账号都在里面），
    所以优先走这条路；拿不到才回落去解析 HTML。
    """
    name = (it.get("name") or "").strip()
    slug = (it.get("slug") or "").strip()
    if not name or not slug:
        return None

    website = (it.get("website") or "").strip()
    page_url = it.get("url") or "%s/startup/%s" % (TRUSTMRR_SITE, slug)
    rev = it.get("revenue") or {}
    mrr = rev.get("mrr") or 0
    last30 = rev.get("last30Days") or 0
    total = rev.get("total") or 0
    rank = it.get("rank")
    category = category_cn(it.get("category"))
    country = country_cn(it.get("country"))
    stealth = bool(it.get("stealthMode"))
    on_sale = bool(it.get("onSale"))
    asking = it.get("askingPrice")

    # 主指标文案：MRR 与近 30 天取较大的那个当门面。
    # 只写 MRR 会把「30 天收入几百美元但 MRR 只有几十」的项目显示成个位数，
    # 看着像没在运营，实际是订阅口径与流水口径的差别。
    lead_kind, lead_val = "", 0
    if mrr and last30:
        if last30 > mrr:
            lead_kind, lead_val = "近 30 天收入", last30
        else:
            lead_kind, lead_val = "MRR", mrr
    elif mrr:
        lead_kind, lead_val = "MRR", mrr
    elif last30:
        lead_kind, lead_val = "近 30 天收入", last30

    if lead_val:
        head = "%s %s" % (lead_kind, _money_cell(lead_val))
        if rank:
            head += "，TrustMRR 第 %s 名" % rank
    elif total:
        head = "累计收入 %s（当月无数据）" % _money_cell(total)
    else:
        head = "TrustMRR 收录（收入未公开）"

    bits = []
    if on_sale and asking:
        bits.append("挂牌出售中，要价 %s" % _money_cell(asking))
        if it.get("multiple"):
            bits.append("倍数 %.2fx" % float(it["multiple"]))
    if stealth:
        bits.append("隐身模式：域名与公司名未公开")

    desc = clean(it.get("description") or "")
    note = ("来自 TrustMRR 官方公开数据端点 /api/ai（收入由支付网关 API 直读，非截图自报）。"
            "本条同步了官网、排名、收入、分类等字段，仍需人工确认口径与时效"
            "（页面标注的同步时间可能已过期）。")
    if bits:
        note += " " + "；".join(bits) + "。"

    return {
        "name": name[:90],
        "one_liner": desc[:240],
        "url": page_url,
        "website": website,
        "points": 0, "comments": 0,
        "created_at": datetime.now().strftime("%Y-%m-%d"),
        "_blob": "%s %s verified revenue mrr %s" % (name, desc, category),
        "_verified_rank": True,
        "_origin": "trustmrr",
        "_api": {
            "slug": slug,
            "website": website,
            "rank": rank,
            "mrr": mrr,
            "revenue_last30d": last30,
            "revenue_total": total,
            "customers": it.get("customers"),
            "subscriptions": it.get("activeSubscriptions"),
            "growth": it.get("growth30d"),
            "growth_mrr": it.get("growthMRR30d"),
            "asking_price": asking,
            "multiple": it.get("multiple"),
            "profit_margin": it.get("profitMarginLast30Days"),
            "visitors": it.get("visitorsLast30Days"),
            "revenue_per_visitor": it.get("revenuePerVisitor"),
            "category": category,
            "country": country,
            "founded": (it.get("foundedDate") or "")[:10],
            "x_handle": it.get("xHandle") or "",
            "x_founder": it.get("xFounderName") or "",
            "markdown_url": it.get("markdownUrl") or "",
            "pageviews": it.get("pageviewCount"),
            "offers": it.get("offerCount"),
            "on_sale": on_sale,
            "stealth": stealth,
            "note": note,
        },
    }


def harvest_trustmrr_api(limit):
    """走官方公开端点 /api/ai —— TrustMRR 抓取的首选通道。

    一次请求拿到 recentlyListedStartups + bestDeals 两个列表，
    每条 30+ 字段（含官网）。这是目前信息量最大、最稳的一条路。
    """
    try:
        data = http_json(TRUSTMRR_API, timeout=30)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] /api/ai 请求失败: %s" % e)
        return []

    if not isinstance(data, dict):
        print("    [!] /api/ai 返回结构异常")
        return []

    out, seen = [], set()
    skipped_stealth = skipped_small = 0
    for key in ("recentlyListedStartups", "bestDeals"):
        for it in (data.get(key) or []):
            if not isinstance(it, dict):
                continue
            # 隐身公司：名字是「Anonymous startup」假名、域名不公开，
            # 官网必然为空，收进来只是噪音。
            if it.get("stealthMode"):
                skipped_stealth += 1
                continue
            # 收入门槛：MRR 个位数的项目没有案例价值（刚上线 / 已停摆）。
            # 但「完全没收入数据」的放行——那可能只是新收录还没同步。
            mrr = ((it.get("revenue") or {}).get("mrr") or 0)
            last30 = ((it.get("revenue") or {}).get("last30Days") or 0)
            if 0 < max(mrr, last30) < TRUSTMRR_MRR_FLOOR:
                skipped_small += 1
                continue
            rec = _unwrap_api_item(it)
            if not rec:
                continue
            # 两个列表可能重叠，按 slug 去重
            slug = rec["_api"]["slug"]
            if slug in seen:
                continue
            seen.add(slug)
            out.append(rec)
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    if skipped_stealth or skipped_small:
        print("    [i] 跳过：隐身公司 %d 条、月收入低于 $%d 的 %d 条"
              % (skipped_stealth, TRUSTMRR_MRR_FLOOR, skipped_small))
    return out


def harvest_trustmrr_discovery(limit):
    """TrustMRR discovery 端点：recentlyAdded + fastestGrowing 两组各 25 条。

    与 /api/ai 的关系：
      - /api/ai 字段全（40 个，含 markdownUrl/askingPrice/customers/foundedDate…），
        discovery 只有 16 个字段、没有 markdownUrl，但有 growth30d/growthMRR30d；
      - 两组端点按 slug 只重叠 4 条，discovery 能多带来约 41 个新 slug；
      - 两边都带 website（46/50）。
    所以把它当成 /api/ai 的**增量补充** —— 主通道仍是 /api/ai，discovery
    只补那些还没在 /api/ai 里出现的 slug，避免重复录入。

    复用 _unwrap_api_item 转内部格式；markdownUrl 缺失时 page_url 回落到
    /startup/<slug>（collect_pages 会再转成官方 .md）。
    """
    try:
        data = http_json(TRUSTMRR_DISCOVERY_API, timeout=30)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] /api/ai/discovery 请求失败: %s" % e)
        return []

    if not isinstance(data, dict):
        print("    [!] /api/ai/discovery 返回结构异常")
        return []

    out, seen = [], set()
    for key in ("recentlyAddedStartups", "fastestGrowingStartups"):
        for it in (data.get(key) or []):
            if not isinstance(it, dict):
                continue
            if it.get("stealthMode"):
                continue
            mrr = ((it.get("revenue") or {}).get("mrr") or 0)
            last30 = ((it.get("revenue") or {}).get("last30Days") or 0)
            if 0 < max(mrr, last30) < TRUSTMRR_MRR_FLOOR:
                continue
            rec = _unwrap_api_item(it)
            if not rec:
                continue
            slug = rec["_api"]["slug"]
            if slug in seen:
                continue
            seen.add(slug)
            out.append(rec)
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return out


def harvest_trustmrr(limit):
    """抓 TrustMRR：官方 /api/ai 主通道 + /api/ai/discovery 增量补充，最后才回落 HTML。

    历史教训：早先只读首页 JSON-LD 的 ItemList，那里 url 恰好是榜单自身页，
    于是「官网」这个概念根本没进采集器，候选池里全是「未分类 / 数字待补」。
    现在主通道换成官方给 AI 用的 JSON 端点，官网与收入都直接带回来。

    2026-09-24 新增：/api/ai 与 /api/ai/discovery 按 slug 只重叠 4 条，
    discovery 能给主通道补约 41 个新 slug，并带 growth30d（增长榜信号），
    所以把它当增量而非替代 —— 主通道优先，discovery 只补未覆盖的 slug。
    """
    # /api/ai 与 /api/ai/discovery 是两个独立端点：并发请求，再按原来的
    # 「主通道在前 + discovery 只补未覆盖 slug」合并（结果与串行逐条一致）。
    if _parallel_width(2):
        ex = _bank_pool(2)
        fa = ex.submit(harvest_trustmrr_api, limit)
        fb = ex.submit(harvest_trustmrr_discovery, limit)
        api_items, disc_items = fa.result(), fb.result()
    else:
        api_items = harvest_trustmrr_api(limit)
        disc_items = harvest_trustmrr_discovery(limit)
    api_slugs = {i["_api"]["slug"] for i in api_items}
    extra = []
    for d in disc_items:
        if d["_api"]["slug"] not in api_slugs:
            extra.append(d)
            if len(api_items) + len(extra) >= limit:
                break
    merged = api_items + extra
    if merged:
        if extra:
            print("    [i] /api/ai 主通道 %d 条 + discovery 补 %d 条（共 %d）"
                  % (len(api_items), len(extra), len(merged)))
        return merged[:limit]
    print("    [i] /api/ai 与 discovery 均无数据，回落解析首页 HTML")
    return harvest_trustmrr_html(limit)


def harvest_trustmrr_html(limit):
    """回落通道：解析首页 HTML（JSON-LD 榜单 + 市场挂牌卡片）。

    页面是服务端渲染的，页面里就有数据；但卡片信息在 img 的 alt 属性和
    Price / Multiple 的 <p> 里，所以要按卡片切分再逐个提取。
    """
    try:
        page = _fetch_html(TRUSTMRR_SITE + "/")
    except Exception as e:                                     # noqa: BLE001
        print("    [!] TrustMRR 请求失败: %s" % e)
        return []

    items = []

    # --- 1) JSON-LD 里的 Top startups by verified revenue ---
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S):
        try:
            data = json.loads(block)
        except Exception:                                      # noqa: BLE001
            continue
        found = []
        _walk_jsonld(data, found)
        for it in found:
            if not isinstance(it, dict):
                continue
            name = it.get("name") or (it.get("item") or {}).get("name")
            if not name:
                continue
            desc = clean(it.get("description") or (it.get("item") or {}).get("description") or "")
            url = it.get("url") or (it.get("item") or {}).get("url") or "https://trustmrr.com/"
            items.append({
                "name": str(name)[:90],
                "one_liner": desc[:240],
                "url": url,
                "points": 0, "comments": 0,
                "created_at": datetime.now().strftime("%Y-%m-%d"),
                "_blob": "%s %s verified revenue mrr" % (name, desc),
                "_verified_rank": True,
                "_origin": "trustmrr",
            })

    # --- 2) 市场挂牌卡片 ---
    cards = re.split(r"FOR SALE", page)
    seen = set()
    for c in cards[1:]:
        card = c[:2200]                     # 只看卡片内部，避免串到下一张
        name_m = re.search(r'alt="([^"]{2,40})"', card)
        if not name_m:
            continue
        name = html.unescape(name_m.group(1)).strip()
        if name.lower() in seen or name.lower() == "anonymous startup":
            continue

        # Price / Multiple
        price_m = re.search(r"Price</p>\s*<p[^>]*>\s*\$?([\d\.]+)\s*([km])?", card)
        mult_m = re.search(r"Multiple</p>\s*<p[^>]*>\s*([\d\.]+)x", card)
        rev_m = re.search(r"Revenue</p>\s*<p[^>]*>\s*\$?([\d\.]+)\s*([km])?", card)
        # 分类：卡片里第一个 uppercase 小标签
        cat_m = re.search(r"uppercase[^>]*>([A-Za-z &\-]{3,30})</", card)

        def fmt(m):
            if not m:
                return None
            v = m.group(1)
            u = (m.group(2) or "").lower()
            return "$" + v + (u if u else "")

        bits = []
        if rev_m:
            bits.append("月收入 " + fmt(rev_m))
        if price_m:
            bits.append("要价 " + fmt(price_m))
        if mult_m:
            bits.append("倍数 " + mult_m.group(1) + "x")
        if not bits:
            continue

        seen.add(name.lower())
        items.append({
            "name": name[:90],
            "one_liner": "挂牌出售中（TrustMRR 市场）：" + "、".join(bits),
            "url": "https://trustmrr.com/marketplace",
            "points": 0, "comments": 0,
            "created_at": datetime.now().strftime("%Y-%m-%d"),
            "_blob": "for sale %s %s %s" % (
                name, (cat_m.group(1) if cat_m else ""), " ".join(bits)),
            "_origin": "trustmrr",
            "_listing": {
                "revenue": fmt(rev_m), "price": fmt(price_m),
                "multiple": (mult_m.group(1) + "x") if mult_m else None,
                "category": (cat_m.group(1).strip() if cat_m else None),
            },
        })
        if len(items) >= limit * 3:
            break

    return items


# ---------------------------------------------------------------- TrustMRR sitemap 全量通道
#
# 2026-10-14 新增。背景：/api/ai 与 discovery 两个公开端点合计只有约 100 条
# （各 25×2 的固定榜单，无分页无搜索），而 robots 公示的 startup-sitemap.xml
# 有 1.1 万+ 个 slug。这个通道把「发现面」从榜单扩到全站。
#
# 🚨 边界（llms.txt 明文，2026-10-14 实测读过全文）：
#   "Do not scrape the website for full marketplace access. Use the public
#    discovery tools for bounded snapshots."
# 所以本通道的做法是：
#   ① sitemap 是 robots 公示的索引 —— 只用来枚举 slug（发现面）；
#   ② 每个 startup 的详情只取官方 .md（llms.txt 指定的公开 AI 入口），
#      **不碰渲染后的 HTML**；
#   ③ 每轮只抓有界的一批（游标轮换 + 本地缓存 + 断点续抓），
#      **不做一次性全量镜像** —— 全量市场数据的获取官方指向认证 API，
#      bulk mirror 等于绕开那道门，不做。
# 覆盖节奏：默认每轮 30 个 .md（2026-12-19 用户裁定：为把 S1 采集稳定打到 10x，
# 单轮预算由 100 降到 30；基准 5 轮 14.1–15.2s vs 基线 162.19s = 10.6–11.5x，
# 入队产出不变——存量档案池仍够每轮选拔 40 条），跑满全池约 370 轮（按日跑约 1 年），
# 需要加速时用 --tm-sweep 显式加量（用户主动发起，仍是有界批量）。

TRUSTMRR_SITEMAP = "https://trustmrr.com/startup-sitemap.xml"
TM_CACHE = "trustmrr_profiles"           # data/trustmrr_profiles.json
TM_STALE_DAYS = 14                       # 档案超过这么多天，轮换时顺手刷新
TM_WORKERS = 10                          # .md 是缓存快照；实测 10 并发无 429（16 会触发限流）
TM_NET_SEM = 10                          # trustmrr.com 总并发上限：sitemap 通道与补富抓取**共享**
                                         # （两者重叠跑时各自 10/12 并发相加会到 22，实测 16 就 429）
TM_MD_TIMEOUT = 25
TM_ROUND_BUDGET = 30                     # 每轮 .md 抓取上限（2026-12-19 由 100 降为 30：S1 稳定 10x）

# 种子模式的档案刷新窗口：howtomakemi 种子命中 TrustMRR 的那批，抓过一次后
# 就会永远留在 profiles 里，旧逻辑种子模式直接 return [] 不再抓——用的永远是
# 首抓那天的收入快照。2026-11-03 实测：67 个命中种子的缓存停在 10-14，实时
# 重抓后 5 个涨过 $100 门槛（bibby 96→344、swisscohousing-ch 98→207…），
# 全被旧快照拦掉。种子在窗口内重抓一次再判，成本可控（这批只有几十个）。
TM_SEED_REFRESH_DAYS = 7


# ---- _fetch_text 的 keep-alive 连接池 ------------------------------------
# 每请求新建 TCP+TLS 连接的开销 ~0.26-0.30s（实测 trustmrr.com，4 次 0.256-0.304），
# 同一 .md 在新连接上 0.70s、复用连接上 0.10s。TM 通道一轮 80+ 个 .md 全走
# 10 宽度的共享闸，握手开销在关键路径上摊 ~4-5s。urllib 没有连接复用，这里
# 用 http.client 做一个极小的按 host 池：取连接→请求→读净 body→归还。
# 只给 _fetch_text 用（调用方只有 TM .md 与 sitemap.xml，语义面窄）；其余
# 抓取仍走 urllib。HTTPError 语义保持：>=400 抛 urllib.error.HTTPError，
# 调用方（429 退避、404/410 记 gone）一行不改。
_TEXT_CONN_POOL = {}                 # netloc -> [HTTPSConnection, ...]
_TEXT_CONN_LOCK = threading.Lock()
_TEXT_CONN_MAX_IDLE = 40             # IH 详情页单波 30 条连接要全部留得住


def _text_conn_take(netloc):
    with _TEXT_CONN_LOCK:
        lst = _TEXT_CONN_POOL.get(netloc)
        if lst:
            return lst.pop()
    return None


def _text_conn_put(netloc, conn):
    with _TEXT_CONN_LOCK:
        lst = _TEXT_CONN_POOL.setdefault(netloc, [])
        if len(lst) < _TEXT_CONN_MAX_IDLE:
            lst.append(conn)
            return
    try:
        conn.close()
    except Exception:                                          # noqa: BLE001
        pass


# 连接预热 _prewarm_conns：已试并撤回（同窗 A/B 无收益，见
# _run_all_sources_concurrent 注释与 perf/harvest/probe_ih_latency.py）。


def _fetch_text_keepalive(url, timeout, hdrs):
    """keep-alive 路径的 GET 文本。失败/重定向抛非 HTTPError 异常，
    由 _fetch_text 回落到 urllib 原路径。"""
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or p.username or p.query or p.fragment:
        raise ValueError("pool-skip: 不支持的形式")
    port = 443 if p.port is None else p.port
    conn = None
    last = None
    for attempt in range(3):
        try:
            conn = _text_conn_take(p.netloc)
            if conn is None:
                conn = http.client.HTTPSConnection(
                    p.hostname, port, timeout=timeout, context=_SSL_CTX)
            conn.request("GET", p.path or "/", headers=hdrs)
            r = conn.getresponse()
            raw = r.read()                     # 读净才能复用
            if r.status in (301, 302, 303, 307, 308) or r.will_close:
                conn.close()
                conn = None
                if r.status in (301, 302, 303, 307, 308):
                    raise ValueError("pool-skip: 重定向交回 urllib")
            if r.status >= 400:
                if conn is not None:
                    _text_conn_put(p.netloc, conn)
                    conn = None
                raise urllib.error.HTTPError(url, r.status, r.reason,
                                             r.headers, io.BytesIO(raw))
            if conn is not None:
                _text_conn_put(p.netloc, conn)
                conn = None
            if (r.getheader("Content-Encoding") or "").lower().strip() == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", "replace")
        except urllib.error.HTTPError:
            raise
        except Exception as e:                                 # noqa: BLE001
            last = e
            if conn is not None:
                try:
                    conn.close()
                except Exception:                              # noqa: BLE001
                    pass
                conn = None
    raise last


def _fetch_text(url, timeout=30, gzip_ok=True):
    """抓文本，**支持 gzip**（urllib 不会自动解压，得自己来）。

    sitemap 不压是 1.7MB（文档实测 120s+ 拉不完），压后 160KB / 6s。
    服务器不发 gzip 时原样返回明文，两条路都走。

    走 keep-alive 连接池（省每请求 ~0.3s 握手，见 _TEXT_CONN_POOL 注释）；
    池路径覆盖不到的（重定向、连接被服务器掐、非 https）回落 urllib 原路径，
    行为与改动前一致。
    """
    hdrs = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    if gzip_ok:
        hdrs["Accept-Encoding"] = "gzip"
    try:
        return _fetch_text_keepalive(url, timeout, hdrs)
    except urllib.error.HTTPError:
        raise
    except Exception:                                          # noqa: BLE001
        pass
    req = urllib.request.Request(url, headers=hdrs)
    opener = _new_opener()
    with opener.open(req, timeout=timeout) as r:
        raw = r.read()
        if gzip_ok and (r.headers.get("Content-Encoding") or "").lower().strip() == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "replace")


def tm_sitemap_slugs():
    """抓 startup-sitemap.xml → {slug: lastmod}。

    ⚠ lastmod **不能当新鲜度用**：实测 11578 条里 11545 条的 lastmod 就是当天
    （站点每日重生 sitemap），它只证明 slug 存在，不说明数据动过。
    真正的增量判据在本地缓存（这个 slug 抓过没有），不在 lastmod。
    """
    try:
        xml = _fetch_text(TRUSTMRR_SITEMAP, timeout=40)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] TrustMRR sitemap 失败: %s" % e)
        return {}
    out = {}
    for m in re.finditer(
            r"<url>\s*<loc>https?://(?:www\.)?trustmrr\.com/startup/"
            r"([a-z0-9\-]+)</loc>(?:<lastmod>([^<]*)</lastmod>)?", xml):
        out[m.group(1)] = (m.group(2) or "")[:19]
    return out


def tm_cache_load():
    st = load_json(TM_CACHE, {}) or {}
    st.setdefault("sitemap", {})        # slug -> lastmod（sitemap 快照）
    st.setdefault("profiles", {})       # slug -> 精简档案（.md 解析结果）
    st.setdefault("gone", [])           # sitemap 里列着但 .md 404：真下架，别反复抓
    st.setdefault("unlisted", [])       # 线索源给的 slug 本站没有：名称未对齐，非下架
    st.setdefault("cursor", 0)          # 未抓池的轮换游标
    st.setdefault("fetched_at", "")
    return st


def _md_first_link(s):
    """取 markdown 链接的 (文本, 目标)；没有链接返回 ("", "")。"""
    m = re.search(r"\[([^\]]+)\]\(([^)]+)\)", s or "")
    return (m.group(1), m.group(2)) if m else ("", "")


def _md_unescape(s):
    """还原 markdown 转义字符（\\| → | 等）。

    创始人名常带「名 \\| 公司」形态（表格里的转义竖线），不清会带着
    反斜杠进库。只动标点，不动正文。
    """
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!|])", r"\1", s or "")


def parse_trustmrr_md(text):
    """解析 /startup/<slug>.md（llms.txt 指定的公开 AI 档案）。

    比 /api/ai 多三样东西，每样都直接对应本库的红线：
      ① 出处分层（Verification Sources：哪些字段由外部 provider 验证）；
      ② Revenue last synced 时间戳（数据时效，红线：页面标注可能过期）；
      ③ 12 个月收入流水（红线 2「连续多月真实爬升」的唯一判据）。
    结构不认识的响应（404 兜底页等）返回 None —— 宁可漏抓不可错解析。
    """
    if not text or "## Profile" not in text:
        return None
    if "AI-agent Markdown profile" not in text:
        return None

    def field(label):
        m = re.search(r"^- %s:\s*(.+)$" % re.escape(label), text, re.M)
        return m.group(1).strip() if m else ""

    def money(pat, flags=0):
        m = re.search(pat, text, flags)
        if not m:
            return None
        try:
            return float(m.group(1).replace(",", ""))
        except ValueError:
            return None

    p = {"stealth": False}
    m = re.search(r"^#\s+(.+?)\s*$", text, re.M)
    p["name"] = _md_unescape(clean(m.group(1))) if m else ""
    if not p["name"]:
        return None
    # .md 尾部注明：「Stealth Company is a placeholder label」——真名不公开
    if p["name"].lower() in ("stealth company", "anonymous startup"):
        p["stealth"] = True

    sm = re.search(r"^- Slug:\s*`?([a-z0-9\-]+)`?\s*$", text, re.M)
    p["slug"] = sm.group(1) if sm else ""
    _t, website = _md_first_link(field("Website"))
    p["website"] = website or clean(field("Website"))
    p["desc"] = clean(field("Description"))[:240]
    p["country"] = field("Country")
    p["founded"] = field("Founded date")[:10]

    _ft, furl = _md_first_link(field("Founder"))
    p["founder"] = _md_unescape(clean(_ft)) or _md_unescape(clean(field("Founder")))
    xm = re.search(r"(?:x|twitter)\.com/([A-Za-z0-9_]+)", furl or "")
    p["x_handle"] = xm.group(1) if xm else ""
    p["x_followers"] = field("X followers")

    sy = re.search(r"^- Revenue last synced:\s*([0-9T:\-\.Z]+)", text, re.M)
    p["synced"] = sy.group(1) if sy else ""
    rf = re.search(r"next refresh expected around ([0-9T:\-\.]+Z)", text)
    p["refresh"] = rf.group(1) if rf else ""

    # 收入表：周期 -> 金额（同时留快照行，两者应一致；不一致以快照行为准）
    rev = {}
    for row in re.finditer(
            r"^\|\s*(Last 24 hours|Last 7 days|Last 30 days|Last 3 months|"
            r"Last 6 months|Last 12 months|All time)\s*\|\s*\$?([\d,]+(?:\.\d+)?)\s*\|",
            text, re.M):
        rev[row.group(1)] = float(row.group(2).replace(",", ""))
    p["rev"] = rev
    p["last30"] = money(r"^- Last 30 days revenue snapshot:\s*\$?([\d,]+(?:\.\d+)?)", re.M)
    if p["last30"] is None:
        p["last30"] = rev.get("Last 30 days", 0)
    g = re.search(r"^- Last 30 days revenue growth:\s*([+-]?[\d.]+)%", text, re.M)
    p["growth"] = float(g.group(1)) if g else None
    p["total"] = money(r"^- All-time revenue snapshot:\s*\$?([\d,]+(?:\.\d+)?)", re.M)
    if p["total"] is None:
        p["total"] = rev.get("All time", 0)

    p["mrr"] = money(r"^- Current MRR:\s*\$?([\d,]+(?:\.\d+)?)", re.M) or 0
    subs = re.search(r"^- Current active subscriptions:\s*([\d,]+)", text, re.M)
    p["subs"] = int(subs.group(1).replace(",", "")) if subs else 0
    vis = re.search(r"^- Last 30 days traffic or visitors:\s*([\d,]+)", text, re.M)
    p["visitors"] = int(vis.group(1).replace(",", "")) if vis else 0
    p["rpv"] = money(r"^- Last 30 days revenue per visitor:\s*\$?([\d.]+)", re.M)

    # 月度流水。⚠ 正则只认 `| 2025-11 | $20,174 |` 形态：日流水表的
    # `| 2026-09-15 |` 后面跟的是 `-15` 再才是 `|`，天然不会误匹配。
    monthly = []
    for row in re.finditer(r"^\|\s*(20\d{2}-\d{2})\s*\|\s*\$?([\d,]+(?:\.\d+)?)\s*\|",
                           text, re.M):
        monthly.append([row.group(1), float(row.group(2).replace(",", ""))])
    p["monthly"] = monthly

    p["pricing"] = clean(field("Pricing model"))
    p["team"] = clean(field("Team size"))
    p["funding"] = clean(field("Funding"))

    # Markets 链接形如 /category/developer-tools —— 取 URL slug 映射本库分类
    #（链接文本 "Dev Tools" 不在 CATEGORY_CN 里，URL slug 在）
    p["category"] = ""
    for _lt, lurl in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", field("Markets")):
        cm = re.search(r"/category/([a-z0-9\-]+)", lurl)
        if cm:
            p["category"] = category_cn(cm.group(1).replace("-", " "))
            break
    if not p["category"]:
        p["category"] = category_cn(field("Markets"))

    acq = re.search(r"^## Acquisition\s*\n(.*?)(?=\n## |\Z)", text, re.S | re.M)
    acq_text = acq.group(1) if acq else ""
    p["on_sale"] = "Status: Listed for sale" in acq_text
    p["asking"] = money(r"^- Asking price:\s*\$?([\d,]+(?:\.\d+)?)", re.M)
    mm = re.search(r"^- Revenue multiple:\s*([\d.]+)x", acq_text, re.M)
    p["multiple"] = float(mm.group(1)) if mm else None
    om = re.search(r"^- Acquisition offers received:\s*(\d+)", acq_text, re.M)
    p["offers"] = int(om.group(1)) if om else None
    return p


def tm_models(p):
    """从 .md 推断商业模式。MRR>0 即订阅；否则看定价文案。

    /api/ai 那边是 `["订阅制"] if mrr else []` —— 对买断制产品（如 ShipFast：
    MRR 恒 0 但 all-time $1.27M）会丢信息。.md 有 Pricing model 原文，能补上。
    """
    if p.get("on_sale"):
        return ["交易市场"]
    if (p.get("mrr") or 0) > 0:
        return ["订阅制"]
    pricing = (p.get("pricing") or "").lower()
    if re.search(r"lifetime|one[- ]time|一次性|买断", pricing):
        return ["买断制"]
    if re.search(r"subscri|/mo|per month|monthly|/yr|annual|recurring", pricing):
        return ["订阅制"]
    return []


def tm_pick_batch(st, budget, seeds=None):
    """选出本轮要抓的 slug：**种子优先，其次没抓过的**（游标轮换），全覆盖后才刷新陈旧的。

    与 IH 分片池同一套路：游标记住上次抓到哪，每轮接着走，到尾部环绕。
    把偶发的慢抓摊到多次运行，不阻塞单次采集，也不需要一次性全量下载。

    seeds：外部线索源给的 slug 清单（如 howtomakemi 索引与 TrustMRR 的交叉集）。
    它们只是「排队优先级」，不改变抓取边界——仍受 budget 有界约束，
    已抓过/已 gone 的自动跳过。种子本身不进 st，避免污染轮换池。

    🚨 种子必须**先与 sitemap 求交**再排队。线索站（howtomakemi）的 slug 是
    别的站的命名，跨站不一定对齐（`cursor` / `ollama` / `openrouter` 这类在
    TrustMRR 根本没有同名条目）。若拿未收录的 slug 去请求 .md，服务端同样
    回 404，会被误判成「档案下架」写进 gone —— 2026-10-28 实测 233 条 gone
    全是这样攒出来的（与 profiles、sitemap 零交集，无一真下架）。
    「不存在这个 slug」≠「档案下架」，两者必须分开记。
    """
    slugs = list(st["sitemap"].keys())
    if not slugs:
        return []
    gone = set(st.get("gone") or [])
    seed_fresh = []
    for s in (seeds or []):
        if (s in st["sitemap"] and s not in st["profiles"]
                and s not in gone and s not in seed_fresh):
            seed_fresh.append(s)
    if seed_fresh:
        batch = seed_fresh[:budget]
        print("    [i] 种子队列 %d 个新 slug 优先抓取" % len(seed_fresh))
        return batch
    if seeds:
        # 种子模式：只抓种子，不轮换 sitemap 其他 slug——那会稀释「这个
        # 线索源发现了什么」。定期全面轮换请走不带 --tm-seeds 的普通模式。
        # 种子都抓过时刷新窗口外的陈旧档案：收入快照会过期，涨过门槛的
        # 不能被首抓那天的旧数据永久拦掉（见 TM_SEED_REFRESH_DAYS 注释）。
        cutoff = (datetime.now() - timedelta(days=TM_SEED_REFRESH_DAYS)
                  ).strftime("%Y-%m-%d")
        stale = sorted(
            s for s in seeds
            if s in st["profiles"] and s not in gone
            and (st["profiles"][s].get("fetched") or "")[:10] < cutoff)
        batch = stale[:budget]
        if batch:
            print("    [i] 种子模式：%d 个档案超过 %d 天未抓，刷新收入快照"
                  % (len(batch), TM_SEED_REFRESH_DAYS))
        return batch
    fresh = [s for s in slugs if s not in st["profiles"] and s not in gone]
    if fresh:
        cur = int(st.get("cursor") or 0) % len(fresh)
        batch = (fresh + fresh)[cur:cur + budget]
        st["cursor"] = (cur + len(batch)) % len(fresh)
        return batch
    stale = sorted((s for s in st["profiles"] if s not in gone),
                   key=lambda s: (st["profiles"][s].get("fetched") or "",
                                  st["profiles"][s].get("synced") or ""))[:budget]
    return stale


def _tm_workers():
    """TrustMRR .md 并发度：默认 TM_WORKERS=5；可用 CASE_LIB_TM_WORKERS 调（≤24）。"""
    raw = os.environ.get("CASE_LIB_TM_WORKERS")
    try:
        n = int(raw) if raw else TM_WORKERS
    except (TypeError, ValueError):
        n = TM_WORKERS
    return max(1, min(n, 24))


def tm_fetch_profiles(slugs, workers=None, timeout=TM_MD_TIMEOUT,
                      checkpoint=None):
    """并发抓 .md 并解析。checkpoint(profiles) 每 100 个回调一次供落盘续抓。

    429 退避重试；404/410 记 gone（实测返回干净的 404 "Not found"，别下一轮再抓）；
    其余错误重试 3 次。**解析不出档案不算 gone**——那可能是瞬时故障或半截响应，
    下一轮轮换会重试；只有 HTTP 404/410 才判「真没了」。
    """
    if workers is None:
        workers = _tm_workers()
    results = {}
    gone = set()

    def one(slug):
        last_err = ""
        for attempt in range(3):
            try:
                text = _fetch_tm_md_raw(slug, timeout=timeout)
                p = parse_trustmrr_md(text)
                if p:
                    p["fetched"] = datetime.now().strftime("%Y-%m-%d")
                return slug, p, False
            except urllib.error.HTTPError as e:
                last_err = "HTTP %s" % e.code
                if e.code in (404, 410):
                    return slug, None, True
                if e.code == 429:
                    time.sleep(5 * (attempt + 1))     # 被限流就退避，别硬刚
                    continue
            except Exception as e:                                  # noqa: BLE001
                last_err = "%s: %s" % (type(e).__name__, e)
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
        print("    [!] .md 抓取失败 (%s): %s" % (slug, last_err))
        return slug, None, False

    ex = _bank_pool(workers)
    futs = [ex.submit(one, s) for s in slugs]
    done = 0
    for fut in as_completed(futs):
        slug, p, is_gone = fut.result()
        if p:
            results[slug] = p
        elif is_gone:
            gone.add(slug)
        done += 1
        if checkpoint and done % 100 == 0:
            checkpoint(results)
    if checkpoint:
        checkpoint(results)
    return results, gone


def harvest_trustmrr_sitemap(limit, budget=TM_ROUND_BUDGET, dry_run=False,
                             seeds_file=None):
    """TrustMRR sitemap 全量通道：游标轮换抓 .md 档案，按收入挑 Top 进队列。

    与 harvest_trustmrr（/api/ai 榜单）的分工：
      - /api/ai：字段全、带排名，但只有约 100 条固定榜单，无分页；
      - 本通道：发现面 1.1 万 slug，逐轮轮换覆盖，每轮有界。
    两边产物按 slug/name 双重去重（profiles 缓存 + 入库时再判一次）。

    seeds_file：外部线索源的 slug 清单文件（每行一个，# 开头为注释）。
    用来把别的站点的索引（如 howtomakemi）当发现面——slug 命中 TrustMRR
    的按一手档案抓，没命中的线索另行核验。种子只影响排队先后，抓取量与
    边界（llms.txt：有界批量、不全量镜像）不变。

    排序口径：max(MRR, 近30天) 降序；当前收入为 0 但 all-time 非零的
    （买断制/已衰退产品）按 all-time 参排 —— 证明「真收到过钱」，
    但 headline 会写明口径，不会伪装成当前收入（红线 1）。
    """
    seeds = []
    if seeds_file:
        try:
            with open(seeds_file, encoding="utf-8") as f:
                seeds = [ln.strip() for ln in f
                         if ln.strip() and not ln.startswith("#")]
            print("    [i] 种子清单 %s：%d 个 slug" % (seeds_file, len(seeds)))
        except OSError as e:
            print("    [!] 读不到种子清单 %s: %s（按普通轮换跑）" % (seeds_file, e))
    st = tm_cache_load()
    sitemap = tm_sitemap_slugs()
    if sitemap:
        fresh_n = sum(1 for s in sitemap if s not in st["sitemap"])
        st["sitemap"].update(sitemap)
        print("    [i] sitemap %d 个 slug（新增 %d）" % (len(sitemap), fresh_n))
    if not st["sitemap"]:
        print("    [!] sitemap 没拿到，本地也无缓存")
        return []

    batch = tm_pick_batch(st, budget, seeds=seeds)
    # 种子未对齐：线索源有、TrustMRR 没这个 slug（跨站命名差异）。单独记账，
    # 绝不能进 gone —— 那语义是「档案下架」，会把诊断和一键清库带偏。
    if seeds:
        unlisted_now = [s for s in seeds if s not in st["sitemap"]]
        if unlisted_now:
            st["unlisted"] = sorted(set(st.get("unlisted") or [])
                                    | set(unlisted_now))
            print("    [i] 种子中 %d 个 slug 未收录于 TrustMRR sitemap"
                  "（名称未对齐，非下架，跳过）" % len(unlisted_now))
    if not batch:
        # 种子已抓完（且都在刷新窗口内）：档案池里可能还有上轮被 limit
        # 截断、没进队列的，直接走选拔（不抓取）。种子全进过库时才真没事干。
        if not (seeds and any(s in st["profiles"] for s in seeds)):
            print("    [i] 没有待抓的 slug")
            return []
        print("    [i] 种子档案均在 %d 天刷新窗口内，本轮不抓取，直接用缓存选拔"
              % TM_SEED_REFRESH_DAYS)
    else:
        print("    [i] 本轮抓 %d 个 .md 档案（池 %d，已抓 %d，游标 %s）"
              % (len(batch), len(st["sitemap"]), len(st["profiles"]), st["cursor"]))

    def ckpt(partial):
        if not dry_run:
            st["profiles"].update(partial)
            save_json(TM_CACHE, st)

    got, gone = tm_fetch_profiles(batch, checkpoint=ckpt)
    st["profiles"].update(got)
    if gone:
        known = set(st.get("gone") or [])
        known.update(gone)
        st["gone"] = sorted(known)
    st["fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    if not dry_run:
        save_json(TM_CACHE, st)
    # 抓取结果可观察：成功/失败分开报。失败的slug不记 gone，下轮轮换重试
    # （429 限流是主因，退避后多数能补上；实测一轮 250 个成功率约 94%）。
    print("    [i] 本轮抓到 %d 份档案，失败 %d 个（失败的留待下轮重试）"
          % (len(got), len(batch) - len(got) - len(gone)))

    # ---- 选拔：已在库的、隐身的、全零收入的不占位 ----
    # 判重口径与主流程同源（seen_keys 覆盖 inbox / archive / candidates / cases），
    # 名称归一化也共用 text_clean.norm_name —— 此前这里单独写了一套 .lower()，
    # 与主流程的「后缀/标点差异」判定不一致。
    seen = seen_keys()
    taken_slugs, taken_names = seen["slugs"], seen["names"]

    pool, skipped = [], {"dup": 0, "stealth": 0, "zero": 0, "floor": 0}
    seed_set = set(seeds)
    for slug, p in st["profiles"].items():
        if seed_set and slug not in seed_set:
            continue                      # 种子模式：只从本线索源的档案里选拔
        if p.get("gone"):
            continue
        if slug in taken_slugs or TC.norm_name(p.get("name")) in taken_names:
            skipped["dup"] += 1
            continue
        if p.get("stealth"):
            skipped["stealth"] += 1
            continue
        lead = max(p.get("mrr") or 0, p.get("last30") or 0)
        if lead == 0 and (p.get("total") or 0) == 0:
            # 全零：.md 收入表是全的，全零就是真没有收入，没有案例价值。
            # （/api/ai 那边放行零收入是因为「可能只是没同步」，.md 没有这个问题）
            skipped["zero"] += 1
            continue
        if 0 < lead < TRUSTMRR_MRR_FLOOR:
            skipped["floor"] += 1
            continue
        pool.append((slug, p, lead if lead else (p.get("total") or 0)))
    pool.sort(key=lambda t: -t[2])
    picked = pool[:limit]
    if skipped["dup"] or skipped["stealth"] or skipped["zero"] or skipped["floor"]:
        print("    [i] 档案池选拔：跳过 已在库 %d / 隐身 %d / 全零收入 %d / 低于 $%d %d"
              % (skipped["dup"], skipped["stealth"], skipped["zero"],
                 TRUSTMRR_MRR_FLOOR, skipped["floor"]))

    items = []
    for slug, p, _lead in picked:
        note = ("来自 TrustMRR 官方公开 Markdown 档案 %s/startup/%s.md"
                "（llms.txt 指定的 AI 入口；收入由支付提供商 API 直接读取验证，"
                "非截图自报）。" % (TRUSTMRR_SITE, slug))
        if p.get("synced"):
            note += "收入数据同步于 %s" % p["synced"]
        if p.get("refresh"):
            note += "，档案为缓存快照（下次刷新约 %s）" % p["refresh"]
        note += ("。口径：MRR = 当前月经常性收入（非订阅制项目恒 0）；"
                 "近 30 天 = 滚动 30 天已验证流水，含一次性与用量收入，"
                 "别当经常性收入引用；累计 = all-time。仍需人工确认口径与时效。")
        if p.get("monthly"):
            note += "已带 12 个月收入流水（monthly_timeline），可判连续多月是否真实爬升。"

        items.append({
            "name": p["name"][:90],
            "one_liner": (p.get("desc") or "")[:240],
            "url": "%s/startup/%s" % (TRUSTMRR_SITE, slug),
            "website": p.get("website") or "",
            "points": 0, "comments": 0,
            "created_at": datetime.now().strftime("%Y-%m-%d"),
            "_blob": "%s %s verified revenue mrr" % (p["name"], p.get("desc") or ""),
            "_verified_rank": False,
            "_origin": "trustmrr",
            "_api": {
                "slug": slug,
                "website": p.get("website") or "",
                "rank": None,
                "mrr": p.get("mrr") or 0,
                "revenue_last30d": p.get("last30") or 0,
                "revenue_total": p.get("total") or 0,
                "customers": None,
                "subscriptions": p.get("subs") or 0,
                "growth": p.get("growth"),
                "growth_mrr": None,
                "asking_price": p.get("asking"),
                "multiple": p.get("multiple"),
                "profit_margin": None,
                "visitors": p.get("visitors") or 0,
                "revenue_per_visitor": p.get("rpv"),
                "category": p.get("category") or "",
                "country": country_cn(p.get("country")),
                "founded": p.get("founded") or "",
                "x_handle": p.get("x_handle") or "",
                "x_founder": p.get("founder") or "",
                "markdown_url": "%s/startup/%s.md" % (TRUSTMRR_SITE, slug),
                "pageviews": None,
                "offers": p.get("offers"),
                "on_sale": bool(p.get("on_sale")),
                "stealth": False,
                "note": note,
            },
            "_models": tm_models(p),
            "_freshness": p.get("synced") or "",
            "_monthly": p.get("monthly") or [],
        })
    return items


# ---------------------------------------------------------------- 来源性质
#
# 五个信息源的 A/B/B- 分级落到代码里就是这四个值。前端据此显示徽章，
# 避免把「支付网关验过的收入」和「公众号二手转述的数字」混进同一列。

SOURCE_KIND = {
    "trustmrr":     "verified",       # 支付网关 API 直读，不接受截图自报
    "indiehackers": "self_reported",  # 创始人自己发帖公布里程碑
    "hn":           "self_reported",  # 技术圈自曝，评论区才是真话
    "hackernews":   "self_reported",
    "arrclub":      "secondary",      # 二手转述，还自贴「Certificate」徽章
    "ph":           "discovery",      # 榜单热度 ≠ 有人在付钱
    "producthunt":  "discovery",
    "toolify":      "discovery",      # 目录站的流量/关键词是第三方估算，不是收入
}

KIND_LABEL = {
    "verified":      "已验证收入",
    "self_reported": "自报数字",
    "secondary":     "二手转述",
    "discovery":     "仅线索",
}

# 可信度排序：数字越小越可信。给简报排序用。
KIND_RANK = {"verified": 0, "self_reported": 1, "secondary": 2, "discovery": 3}


def source_kind_of(origin):
    """采集来源 -> 可信度性质。认不出来的按最低档处理，宁可保守。"""
    return SOURCE_KIND.get((origin or "").strip().lower(), "discovery")


# URL 主机名 -> 采集源 id。存量条目往往没有 harvest_source，只有 source_url。
HOST_SOURCE = (
    ("trustmrr.com", "trustmrr"),
    ("indiehackers.com", "indiehackers"),
    ("news.ycombinator.com", "hn"),
    ("ycombinator.com", "hn"),
    ("hn.algolia.com", "hn"),
    ("producthunt.com", "producthunt"),
    ("arr.club", "arrclub"),
    ("toolify.ai", "toolify"),
)


def infer_source(rec):
    """猜一条记录的来源。

    存量条目是手工录入的，没有 harvest_source，但通常有 source_url 或
    来源专属字段。不猜的话它们会全被当成 discovery（「仅线索」）——
    那会把一条 TrustMRR 验证过的收入错误地降级成线索。
    """
    src = (rec.get("harvest_source") or "").strip().lower()
    if src:
        return src
    if rec.get("trustmrr_slug"):
        return "trustmrr"
    if rec.get("indiehackers_slug"):
        return "indiehackers"
    if rec.get("hn_id"):
        return "hn"

    m = re.match(r"https?://([^/\s]+)", (rec.get("source_url") or "").strip())
    if not m:
        return ""
    host = m.group(1).lower()
    if host.startswith("www."):
        host = host[4:]
    host = host.split(":")[0]
    for dom, sid in HOST_SOURCE:
        if host == dom or host.endswith("." + dom):
            return sid
    return ""


def ensure_source_kind(records, force=False):
    """给老数据补 source_kind（按 harvest_source / source_url 推导）。

    存量条目是在加这个字段之前采的；没有它前端画不出徽章、排序也算不出可信度。
    推导是幂等的：跑多少遍结果都一样。

    force=True 时重算（用于修正早期版本把一切都当成 discovery 的误判），
    否则只补空缺的。返回改动条数。
    """
    filled = 0
    for c in records or []:
        if not isinstance(c, dict):
            continue
        if c.get("source_kind") and not force:
            continue
        kind = source_kind_of(infer_source(c))
        if c.get("source_kind") != kind:
            c["source_kind"] = kind
            filled += 1
    return filled


def parse_abbrev_money(text):
    """'$125K' / '$1.2M' / '$100M' / '$100' -> 整数。认不出来返回 None。

    与 extract_money() 的区别：这个不做金额下限过滤，也不返回原文片段，
    专给「已经是结构化字段」的场景用（IH 的 metrics 块、ARR Club 的 FAQ）。
    """
    if text is None:
        return None
    m = re.search(r"\$\s?([\d,]+(?:\.\d+)?)\s*([kKmMbB])?", str(text))
    if not m:
        return None
    try:
        val = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    mult = {"k": 1e3, "m": 1e6, "b": 1e9}.get((m.group(2) or "").lower(), 1)
    return int(val * mult)


# ---------------------------------------------------------------- Indie Hackers
#
# 无官方 API：/product/<slug>.json 与 /api/product/<slug> 实测都是 404。
# 列表页的分页与排序是前端 JS 做的（?page=2 与 ?page=1 返回完全相同字节），
# 所以枚举只能靠 sitemap —— 5 个分片，第 3 片里就有 1.1 万个唯一产品 slug。
# 好处是详情页是服务端渲染的，metrics 区块 markup 稳定，正则够用。

IH_SITE = "https://www.indiehackers.com"
IH_SITEMAP = "https://www.indiehackers.com/sitemap.xml"
IH_DELAY = 1.5            # 礼貌间隔（秒）
IH_WORKERS = 30           # 详情页并发度（2026-12-19：12→30，30 页一波抓完；可用 CASE_LIB_IH_WORKERS 覆盖）
IH_MAX_DETAIL = 40        # 单轮详情页硬上限：缓存里有上万条，不设限会跑几小时
IH_ROUND_BUDGET = 30      # 每轮详情页预算（2026-12-19 用户裁定「IH 也按这个预算调一下」：
                          # 与 TrustMRR .md 预算 30 对齐，40→30；--ih-budget 显式覆盖）

# 每个分片实测约 10.6MB，5 个分片合计 ~53MB；而干净产品 slug 均匀散布在
# 分片里（实测每片前 2MB 里一个都没有），所以「下一点就停」省不了时间。
# 对策：**一次只下一个分片**，结果并进本地缓存，靠 next_shard 轮换慢慢覆盖全部；
# 日常运行直接读缓存，零下载。这样把偶发的慢抓摊到多次，不阻塞每次采集。
IH_SLUG_CACHE = "ih_slugs"
IH_SLUG_STALE_DAYS = 14   # 缓存超过这个天数就顺手再抓一个分片
IH_SHARD_MAX_SECONDS = 150   # 单分片最多下这么久（实测网络差时能拖到 4 分钟以上）

# 列表页：每页 ~88KB、实测 1.2–3.6s，各给 21 个产品。
# 只有 highest-revenue 和默认（最新）两个排序结果不同，
# newest / most-posts / trending / 无参数 四者返回同一批。
# 这是**首选通道**：便宜、每天有新东西，而且高收入榜本身就是最值得看的。
# sitemap 分片（~10.6MB、可能 150s 一片，且第 1 片实测 0 个产品）只作广度补充。
IH_LIST_URLS = (
    ("高收入榜", "https://www.indiehackers.com/products?sorting=highest-revenue"),
    ("最新", "https://www.indiehackers.com/products"),
)


def parse_ih_metrics(html_text):
    """从 IH 产品页抠 metrics 区块。

    服务端渲染的 markup 长这样（属性顺序不保证，所以先取属性串再逐个找）：
      <a class="product-metrics__stat product-metrics__stat--revenue" href="...">
        <span class="product-metrics__stat-label">Revenue</span>
        <div class="product-metrics__stat-value">
          <span class="product-metrics__stat-number">$125K</span>
          <span class="product-metrics__stat-slash">/</span>
          <span class="product-metrics__stat-unit">mo</span>
        </div>
      </a>
    """
    out = {"revenue_raw": "", "revenue": None, "period": "", "website": "", "posts": ""}
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html_text, re.S):
        attrs, inner = m.group(1), m.group(2)
        cm = re.search(r'class="([^"]*)"', attrs)
        if not cm or "product-metrics__stat" not in cm.group(1):
            continue
        cls = cm.group(1)
        hm = re.search(r'href="([^"]*)"', attrs)
        href = hm.group(1) if hm else ""

        nm = re.search(r'stat-number">([^<]*)<', inner)
        num = nm.group(1).strip() if nm else ""
        um = re.search(r'stat-unit">([^<]*)<', inner)
        unit = um.group(1).strip() if um else ""

        if "product-metrics__stat--revenue" in cls:
            out["revenue_raw"] = (num + (" / " + unit if unit else "")).strip()
            out["revenue"] = parse_abbrev_money(num)
            out["period"] = unit
        elif "product-metrics__stat--website" in cls:
            out["website"] = href
        elif "product-metrics__stat--posts" in cls:
            out["posts"] = num
    return out


# 一句话里同时出现「金额」与「收入词」，才算得上是里程碑自述。
# 注意两个坑（都踩过）：
#   1) MRR / ARR 必须加词边界，否则 narrative / arrow 里的 arr 会被当成收入词
#   2) 不能收 `$100 / mo` 这种形态 —— 那是页面上的 metrics 挂件，不是自述句
IH_STORY_RE = re.compile(
    r"[^.!?]{0,140}(?:\$[\d.,]+\s*[KMB]?\s*(?:MRR|ARR)\b"
    r"|\b(?:MRR|ARR)\b\s*(?:of|is|was|hit|passed|reached|to|at)?\s*\$[\d.,]+\s*[KMB]?)"
    r"[^.!?]{0,140}[.!?]",
    re.I,
)

# 导航与按钮文案很容易被卷进「一句话」，命中就丢掉这一句
IH_JUNK_RE = re.compile(
    r"sign in|sign up|log in|visit website|book a demo|add yours|cookie", re.I)

# 评论区/动态流里的 UI 前缀，例如：
#   「:) Dozey · 6 years ago · Reply June 26, 2020 We've passed $20K MRR!」
# 真正有用的是后半句，前面这些是渲染出来的界面文字。
IH_UI_PREFIX_RE = re.compile(
    r"^.*?(?:·\s*)?Reply\s+(?:[A-Z][a-z]+ \d{1,2},\s*\d{4}\s*)?", re.S)


def _strip_scripts(html_text):
    """去掉 <script> / <style> 块。

    不先做这一步，clean() 只去标签却留下内联 JS 正文，
    抽出来的「一句话摘要」会变成 `'false'); } } });` 这种垃圾。
    """
    text = re.sub(r"<script\b[^>]*>.*?</script>", " ", html_text, flags=re.S | re.I)
    text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
    return text


def _ih_story(html_text, limit=280):
    """从正文里抽一句「我们做到了 X」—— IH 唯一别的源拿不到的东西。

    宁可返回空也不返回被导航文案污染的句子：这个字段只是补充材料，
    一句假摘要把整条案例的可信度拉低，不划算。

    注意：只有「过程自述渲染在产品页上」的那些条目才拿得到（实测 userguiding
    有，remoteworkhub 的 39 条帖子不在页面里）。拿不到就是空，不硬凑。
    """
    plain = clean(_strip_scripts(html_text))
    for m in IH_STORY_RE.finditer(plain):
        s = m.group(0).strip(" .")
        if len(s) < 20 or IH_JUNK_RE.search(s):
            continue
        s = IH_UI_PREFIX_RE.sub("", s).strip(" .")
        if len(s) < 20:
            continue
        return s[:limit]
    return ""


def parse_ih_product(html_text, slug=""):
    """IH 产品页 HTML -> 内部素材 dict。"""
    tm = re.search(r"<title>([^<]*)</title>", html_text)
    title = clean(tm.group(1)) if tm else ""
    name = re.sub(r"\s*[-–—|]\s*Indie Hackers\s*$", "", title).strip() or slug

    dm = re.search(r'<meta\s+name="description"\s+content="([^"]*)"', html_text, re.I)
    desc = clean(html.unescape(dm.group(1))) if dm else ""

    m = parse_ih_metrics(html_text)
    rev = m["revenue"]
    if rev:
        head = "自报收入 %s / %s（Indie Hackers）" % (_money_cell(rev), m["period"] or "mo")
    else:
        head = "Indie Hackers 收录（未公开收入）"

    story = _ih_story(html_text)

    bits = []
    if m["posts"]:
        bits.append("%s 条里程碑帖" % m["posts"])
    bits.append("数字为创始人自报，未经支付网关验证")

    # 口径只在真有收入时才提，否则会写出一句看不出矛盾的假话
    calib = ("口径是平台自己标注的「%s」。" % m["period"]) if (rev and m["period"]) else ""
    note = ("来自 Indie Hackers 产品页。收入为创始人自报，未经支付网关验证，"
            "进精写库前必须与 TrustMRR 或官方口径交叉核对。")
    if rev:
        note += "本条的复用价值在过程描述（story_excerpt），不在数字。"
    note += " " + "；".join(bits) + "。"

    return {
        "name": name[:90],
        "one_liner": (desc or story)[:240],
        "url": "%s/product/%s" % (IH_SITE, slug) if slug else "",
        "website": m["website"],
        "points": 0, "comments": 0,
        "created_at": datetime.now().strftime("%Y-%m-%d"),
        "_blob": "%s %s revenue mrr self reported" % (name, desc),
        "_origin": "indiehackers",
        "_ih": {
            "slug": slug,
            "revenue": rev,
            "revenue_raw": m["revenue_raw"],
            "period": m["period"],
            "posts": m["posts"],
            "website": m["website"],
            "story": story,
            "headline": head,
            "caliber": calib,
            "note": note,
        },
    }


def ih_slugs_from_xml(xml, limit):
    """从 sitemap 分片 XML 里提「干净产品页」的 slug（纯函数，可离线测）。

    sitemap 里有三种 URL，必须区分：
      /product/<slug>                  ← 干净产品页，133KB，metrics 齐全：要这个
      /product/<slug>/<milestoneId>    ← 单条里程碑，42KB，没 metrics：丢掉
      /post/<id>                       ← 帖子：丢掉
    """
    slugs, seen = [], set()
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        if "/product/" not in loc:
            continue
        tail = loc.split("/product/", 1)[1].strip("/")
        if not tail or "/" in tail:          # 带里程碑 id 的，跳过
            continue
        if tail in seen:
            continue
        seen.add(tail)
        slugs.append(tail)
        if len(slugs) >= limit:
            break
    return slugs


def parse_ih_listing(html_text):
    """从产品列表页提 slug（纯函数，可离线测）。

    列表页是服务端渲染的，一页 21 个 `/product/<slug>` 链接。
    注意这里刻意把 `/product/<slug>/<milestoneId>` 也只取到 `<slug>`：
    列表页偶尔会直接链到里程碑，我们仍要的是产品本体。
    """
    out, seen = [], set()
    for m in re.finditer(r'href="/product/([a-z0-9\-_]+)(?:[/?"])', html_text, re.I):
        s = m.group(1).lower()
        if s in seen or s in ("", "new"):
            continue
        seen.add(s)
        out.append(s)
    return out


def _ih_listing_one(label, url):
    """抓单个 IH 列表页并解析出 slug 列表；失败返回 (None, 错误文本)。"""
    try:
        html = _fetch_html(url, timeout=25)
    except Exception as e:                                     # noqa: BLE001
        return None, "%s" % e
    return parse_ih_listing(html), None


def ih_listing_slugs():
    """抓两个快速列表页：高收入榜 + 最新榜。约 88KB/页，几秒钟。"""
    pages = []                      # [(label, got, err)] 按 IH_LIST_URLS 原序
    w = _parallel_width(len(IH_LIST_URLS))
    if w:
        ex = _bank_pool(w)
        res = list(ex.map(lambda p: _ih_listing_one(*p), IH_LIST_URLS))
        pages = [(label, got, err) for (label, _url), (got, err)
                 in zip(IH_LIST_URLS, res)]
    else:
        for label, url in IH_LIST_URLS:
            got, err = _ih_listing_one(label, url)
            pages.append((label, got, err))
    out, seen = [], set()
    for label, got, err in pages:
        if err is not None:
            print("    [!] IH 列表页「%s」失败: %s" % (label, err))
            continue
        print("    [i] 列表页「%s」→ %d 个产品" % (label, len(got)))
        for s in got:
            if s not in seen:
                seen.add(s)
                out.append(s)
    return out


def ih_slug_cache_stale(state, days=IH_SLUG_STALE_DAYS):
    """缓存是不是放太久了（该顺手抓一个新分片）。"""
    ts = (state or {}).get("fetched_at") or ""
    if not ts:
        return True
    try:
        when = datetime.strptime(ts, "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return (datetime.now() - when).days >= days


def ih_pool_slugs(limit, refresh=False, shards_per_fetch=1, state=None):
    """从 sitemap 分片池里取 slug：轮换 + 缓存 + 游标。

    返回 (slugs, state)。state 由调用方落盘（便于测试时注入）。
    这是**慢通道**（一片 ~10.6MB），只在需要广度时用；日常走 ih_listing_slugs。

    设计取舍：分片太大不能每轮全下，所以用「轮换 + 缓存 + 游标」：
      - next_shard 记住下次该抓哪片，一次一片
      - barren 记住哪些片一个产品都没有（实测第 1 片就是），别反复浪费时间
      - cursor 记住发到哪了，每轮取接着的 limit 条，到尾部环绕
    """
    st = dict(state) if isinstance(state, dict) else (load_json(IH_SLUG_CACHE, {}) or {})
    st.setdefault("slugs", [])
    st.setdefault("cursor", 0)
    st.setdefault("next_shard", 0)
    st.setdefault("barren", [])
    st.setdefault("fetched_at", "")

    # 什么时候该去抓分片：没有缓存 / 强制刷新 / 游标已绕完一圈 / 缓存过期
    need_fetch = (refresh or not st["slugs"]
                  or st["cursor"] >= len(st["slugs"])
                  or ih_slug_cache_stale(st))

    if need_fetch:
        try:
            idx = _fetch_html(IH_SITEMAP, timeout=30)
        except Exception as e:                                 # noqa: BLE001
            print("    [!] IH sitemap 索引失败: %s" % e)
            idx = ""
        shards = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", idx or "")
        if not shards:
            print("    [!] IH sitemap 索引里没有分片，只能用已有缓存")
        else:
            known = set(st["slugs"])
            barren = set(st["barren"])
            tried = 0
            while tried < max(1, shards_per_fetch) + len(barren) and tried < len(shards):
                i = st["next_shard"] % len(shards)
                st["next_shard"] = (i + 1) % len(shards)
                if i in barren:
                    tried += 1
                    continue
                print("    [i] 抓 IH sitemap 分片 %d/%d（约 10MB，较慢）…"
                      % (i + 1, len(shards)))
                try:
                    xml = _fetch_html_bounded(shards[i], timeout=30,
                                              max_seconds=IH_SHARD_MAX_SECONDS)
                except Exception as e:                         # noqa: BLE001
                    print("    [!] 分片 %d 失败: %s" % (i + 1, e))
                    tried += 1
                    continue
                fresh = [s for s in ih_slugs_from_xml(xml, 10 ** 9) if s not in known]
                known.update(fresh)
                st["slugs"].extend(fresh)
                st["fetched_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                if fresh:
                    print("    [i] 分片 %d 贡献 %d 个新 slug（池共 %d 个）"
                          % (i + 1, len(fresh), len(st["slugs"])))
                else:
                    barren.add(i)
                    st["barren"] = sorted(barren)
                    print("    [i] 分片 %d 一个产品都没有，记下来不再浪费时间" % (i + 1))
                tried += 1
                if len(fresh) >= limit * 3:
                    break

    slugs = st["slugs"]
    if not slugs:
        return [], st
    cur = int(st["cursor"]) % len(slugs)
    out = (slugs + slugs)[cur:cur + limit]           # 到尾部就环绕
    st["cursor"] = (cur + len(out)) % len(slugs)
    return out, st


def harvest_indiehackers(limit, delay=IH_DELAY, refresh_slugs=False, persist=True,
                         breadth=False, budget=None):
    """抓 Indie Hackers：列表页枚举 + 详情页解析。

    这是唯一能拿到「他们怎么做到的」的源，但数字全是自报，所以每条都打上
    self_reported 标，且在 note 里写死「进精写库前必须交叉核对」。

    两条枚举通道：
      列表页（默认）  ~88KB/页、几秒、42 个产品，高收入榜 + 最新榜 —— 便宜且每天有新东西
      sitemap 分片    一片 ~10.6MB、可能上百秒 —— 只作广度补充（breadth=True）

    persist=False 时只读不写缓存（--dry-run 用：试跑不该落任何文件）。
    """
    b = IH_ROUND_BUDGET if budget is None else budget
    cap = min(limit, IH_MAX_DETAIL, max(0, int(b)))
    if cap <= 0:
        print("    [i] IH 单轮详情页预算为 0，本轮跳过")
        return []
    slugs = ih_listing_slugs()
    state = None

    if breadth or len(slugs) < cap:
        pool, state = ih_pool_slugs(max(1, cap - len(slugs)),
                                    refresh=refresh_slugs)
        seen = set(slugs)
        for s in pool:
            if s not in seen:
                seen.add(s)
                slugs.append(s)

    if state is not None and persist:
        save_json(IH_SLUG_CACHE, state)

    if not slugs:
        print("    [!] 没有可用的 IH slug（列表页与 sitemap 都没拿到）")
        return []

    items = []
    targets = slugs[:cap]

    def _ih_detail(slug):
        try:
            page = _fetch_html("%s/product/%s" % (IH_SITE, slug), timeout=30)
        except Exception as e:                                 # noqa: BLE001
            return slug, None, "%s" % e
        return slug, parse_ih_product(page, slug), None

    # 详情页彼此独立：有界并发抓取，按原 slugs 顺序回收（items 顺序与串行一致）。
    # 串行路径保留原 1.5s 礼貌间隔；并发路径退化为并发请求本身（robots.txt 未
    # 声明 Crawl-delay）。并发度由 _ih_workers() 决定（默认 IH_WORKERS）。
    w = _ih_workers()
    w = min(w, len(targets)) if (w > 1 and len(targets) > 1) else 0
    if w:
        ex = _bank_pool(w)
        fetched = list(ex.map(_ih_detail, targets))
    else:
        fetched = []
        for i, slug in enumerate(targets):
            fetched.append(_ih_detail(slug))
            if i < len(targets) - 1:
                time.sleep(delay)

    for slug, rec, err in fetched:
        if err is not None:
            print("    [!] IH 详情页失败 (%s): %s" % (slug, err))
            continue
        # IH 的全部价值是「怎么做到的」。既没有收入、也没有过程自述的条目
        # （常见于 SEO 垃圾站，实测有一条把自己官网填成了 jpost.com），
        # 收进来只会占位，不如直接丢掉。
        if rec["name"] and (rec["_ih"]["revenue"] or rec["_ih"]["story"]):
            items.append(rec)
        elif rec["name"]:
            print("    [i] 跳过 %s（既无收入也无过程自述）" % slug)
    return items


# ---------------------------------------------------------------- ARR Club
#
# 定位是「校对」，不是「发现」——所以只写 data/arrclub.json 当参照系，
# 绝不进候选池。理由：它的数字是二手转述（页面还自贴 Certificate 徽章、
# 在 FAQ 里自引「according to ARR Club's verified data」）。

ARR_SITE = "https://arr.club"
ARR_SITEMAP = "https://arr.club/sitemap.xml"
ARR_DELAY = 2.0           # 响应本身就要 2.6–3.9s，别催
ARR_MAX_DETAIL = 30

# sitemap 里混着工具页，这些不是公司
ARR_NON_COMPANY = {
    "database", "signal", "investors", "weekly", "pricing", "submit",
    "rankings", "about", "login", "account", "blog", "privacy", "terms",
    "contact", "faq", "changelog", "og",
}


def parse_arr_club_page(html_text):
    """ARR Club 公司页 -> {name, website, industry, founded, arr_by_year, growth}。

    只认 FAQPage 结构化数据，**不读 RSC 里的 `arr` 字段** —— 实测 /notion 上
    那个字段是空的（/linear 才有），不可靠；FAQPage 里才是带年份的权威值。

    年份必须和数字成对存：<title> 写 2026 而 FAQ 写 2025，只存数字会串年份。
    """
    out = {"name": "", "website": "", "industry": "", "founded": "",
           "arr_by_year": {}, "growth": "", "current_arr": None}
    blocks = re.findall(
        r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html_text, re.S)
    for b in blocks:
        try:
            d = json.loads(b)
        except Exception:                                      # noqa: BLE001
            continue
        if not isinstance(d, dict):
            continue

        if d.get("@type") == "Organization":
            out["name"] = clean(d.get("name") or "")
            out["website"] = (d.get("url") or "").strip()
            out["industry"] = clean(d.get("industry") or "")
            out["founded"] = str(d.get("foundingDate") or "").strip()

        elif d.get("@type") == "FAQPage":
            for q in (d.get("mainEntity") or []):
                qn = clean(q.get("name") or "")
                ans = clean((q.get("acceptedAnswer") or {}).get("text") or "")
                if not qn or not ans:
                    continue
                amt = parse_abbrev_money(ans)
                # 「What is X's ARR in 2025?」→ 带年份的年度值
                ym = re.search(r"\b(?:ARR|revenue)\b[^?]{0,20}?\b(20\d{2})\b", qn, re.I)
                if ym and amt:
                    out["arr_by_year"][ym.group(1)] = amt
                    continue
                if re.search(r"current\s+ARR", qn, re.I) and amt:
                    out["current_arr"] = amt
                    continue
                gm = re.search(r"growth rate is\s*([+-]?\d+(?:\.\d+)?%)", ans, re.I)
                if gm:
                    out["growth"] = gm.group(1)
    return out


def arr_slugs_from_xml(xml, limit):
    """从 ARR Club sitemap XML 提公司页 slug（纯函数，可离线测）。

    实测 3889 条里只有 1002 个是公司页，其余是工具页（database / signal /
    investors / weekly / pricing …）。这些必须排掉，否则会去抓一堆非公司页。
    """
    slugs, seen = [], set()
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        m = re.match(r"https?://(?:www\.)?arr\.club/([a-z0-9\-]+)/?$", loc, re.I)
        if not m:
            continue
        slug = m.group(1).lower()
        if slug in ARR_NON_COMPANY or slug in seen:
            continue
        seen.add(slug)
        slugs.append(slug)
        if len(slugs) >= limit:
            break
    return slugs


def arr_list_slugs(limit, sitemap=ARR_SITEMAP):
    """抓 ARR Club sitemap 提公司页 slug。"""
    try:
        xml = _fetch_html(sitemap, timeout=40)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] ARR Club sitemap 失败: %s" % e)
        return []
    return arr_slugs_from_xml(xml, limit)


def harvest_arr_club(limit, delay=ARR_DELAY):
    """抓 ARR Club 公司页 -> 校对用参照表（不写候选池）。"""
    cap = min(limit, ARR_MAX_DETAIL)
    slugs = arr_list_slugs(cap)
    if not slugs:
        return []

    out = []
    for i, slug in enumerate(slugs):
        try:
            page = _fetch_html("%s/%s" % (ARR_SITE, slug), timeout=35)
        except Exception as e:                                 # noqa: BLE001
            print("    [!] ARR Club 详情页失败 (%s): %s" % (slug, e))
            continue
        rec = parse_arr_club_page(page)
        if rec["name"] and (rec["arr_by_year"] or rec["current_arr"]):
            rec["slug"] = slug
            rec["source_url"] = "%s/%s" % (ARR_SITE, slug)
            rec["source_kind"] = "secondary"
            out.append(rec)
        if i < len(slugs) - 1:
            time.sleep(delay)
    return out


# ---------------------------------------------------------------- 详情页补充

HN_ITEM_API = "https://hn.algolia.com/api/v1/items/%s"


def fetch_hn_comments(object_id, top_n=5, max_chars=1000):
    """抓 HN 条目的评论区正文。

    评论区才是 HN 最值钱的地方：标题只是「我做了个 X」，真话（成本、获客、
    翻车）都在下面。免费、免 key、实测连打 6 次无限流。
    """
    if not object_id:
        return ""
    try:
        data = http_json(HN_ITEM_API % object_id, timeout=25)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] HN 评论抓取失败 (%s): %s" % (object_id, e))
        return ""

    collected = []

    def walk(node, depth=0):
        for ch in (node.get("children") or []):
            txt = clean(ch.get("text") or "")
            if len(txt) >= 60:
                collected.append((depth, txt))
            walk(ch, depth + 1)

    walk(data)
    collected.sort(key=lambda t: t[0])          # 浅层评论更醒目
    picked = [t for _d, t in collected[:top_n]]
    return "\n".join(picked)[:max_chars]


# 运行期 .md 原文缓存：同一个 slug 的 .md 一轮里只抓一次（sitemap 通道抓过的，
# 补富直接命中，不再发网络请求）。跨通道去重之外还顺带省了补富的请求量。
_TM_MD_RAW = {}
_TM_MD_RAW_LOCK = threading.Lock()
_TM_NET_SEM = threading.Semaphore(TM_NET_SEM)   # trustmrr.com 通道/补富共享的并发闸


def _fetch_tm_md_raw(slug, timeout=TM_MD_TIMEOUT):
    """抓 /startup/<slug>.md 原文：运行期缓存 + trustmrr.com 共享并发闸。

    为什么要共享闸：并行 all 路径里 sitemap 通道（TM_WORKERS=10）与补富抓取
    （width 12）重叠运行，各自并发相加 22 会触发 429（实测 16 即限流）。
    闸只包网络 I/O，不与其它锁嵌套，无死锁面。
    """
    with _TM_MD_RAW_LOCK:
        text = _TM_MD_RAW.get(slug)
    if text is not None:
        return text
    with _TM_NET_SEM:
        text = _fetch_text("%s/startup/%s.md" % (TRUSTMRR_SITE, slug),
                           timeout=timeout)
    with _TM_MD_RAW_LOCK:
        _TM_MD_RAW[slug] = text
    return text


def fetch_trustmrr_md(slug, timeout=25):
    """抓官方 AI 读本 /startup/<slug>.md。

    比 /api/ai 多两样东西：
      1) 出处分层 —— 哪些字段由外部 provider 验证、哪些是用户生成内容
      2) refresh 时间戳 —— 用来判断这份数据到底有多新
    """
    if not slug:
        return {}
    try:
        text = _fetch_tm_md_raw(slug, timeout=timeout)
    except Exception as e:                                     # noqa: BLE001
        print("    [!] TrustMRR .md 抓取失败 (%s): %s" % (slug, e))
        return {}

    out = {"freshness": "", "provenance": "", "x_followers": ""}
    m = re.search(r"next refresh expected around ([0-9T:\-\.]+Z)", text)
    if m:
        out["freshness"] = m.group(1)
    m = re.search(r">\s*(Data identified in the Verification Sources.*?)content\.", text, re.S)
    if m:
        out["provenance"] = clean(m.group(1))
    m = re.search(r"X followers:\s*([\d,]+)", text)
    if m:
        out["x_followers"] = m.group(1)
    return out


def _apply_hn_enrich(cand, text):
    cand.setdefault("metrics", {})["hn_discussion"] = text


def _apply_tm_enrich(cand, info):
    if info.get("freshness"):
        cand["data_freshness"] = info["freshness"]
    if info.get("provenance"):
        cand.setdefault("metrics", {})[
            "provenance"] = info["provenance"][:300]
    if info.get("x_followers"):
        cand["founder_x_followers"] = info["x_followers"]


def _enrich_batch(targets, budget, fetch_fn, apply_fn, width):
    """并发预取 + **按原顺序**取「前 budget 个成功」。

    滑动窗口 width：结果按 targets 下标顺序结算（成功才扣预算、失败跳过），
    于是入选条目与串行逐条尝试完全一致；代价是最多多预取 width-1 条
    （窗口内先行发出的请求），请求数 ≤ 成功需求 + width。
    """
    if budget <= 0 or not targets:
        return
    width = max(1, min(int(width), len(targets)))
    ex = _bank_pool(width)
    fut = {}
    nxt = 0

    def _topup():
        nonlocal nxt
        while nxt < len(targets) and len(fut) < width:
            fut[nxt] = ex.submit(fetch_fn, targets[nxt])
            nxt += 1

    try:
        _topup()
        idx, got = 0, 0
        while got < budget and idx < len(targets):
            f = fut.pop(idx, None)
            if f is None:
                break
            res = f.result()
            if res:
                apply_fn(targets[idx], res)
                got += 1
            idx += 1
            if got < budget:
                _topup()
    finally:
        for f in fut.values():
            f.cancel()
        if not getattr(ex, "_is_bank", False):
            ex.shutdown(wait=True)     # 常驻池不关（运行期统一收）


class _StreamEnricher:
    """渐进喂候选的补富执行器：按原序结算、取「前 budget 个成功」。

    与 _enrich_batch 的滑动窗口语义一致，区别是候选可以**分批到达**：
    HN 第一个查询回来就先抓评论、TrustMRR 源回来就先抓 .md，不用等
    全部查询/全部源+去重完成。喂入顺序保持候选原序 ⇒ 结算序不变 ⇒
    选中集合与串行完全一致（黄金 enrich 场景钉住）。

    线程模型：run() 在独立线程里跑结算循环；feed()/close() 由生产者
    （源线程）调用。budget 达成即取消在途请求收工；fetch 异常记进
    error，由主线程 join 后抛出（与旧 enrich_added 的中断语义一致）。
    """

    def __init__(self, budget, fetch_fn, apply_fn, width, name="stream-enrich"):
        self.budget = max(0, int(budget))
        self.fetch_fn = fetch_fn
        self.apply_fn = apply_fn
        self.width = max(1, int(width))
        self.name = name
        self.targets = []
        self.fut = {}
        self.nxt = 0            # 已发出的目标下标
        self.idx = 0            # 待结算下标
        self.got = 0            # 已成功数
        self.closed = False
        self.error = None
        self._cv = threading.Condition()
        self._thread = None
        # executor 走常驻池银行（线程预生成，submit 走空闲线程快路径）
        self._ex = _bank_pool(self.width)

    def feed(self, batch):
        """追加一批候选（保持原序）。closed/error 后喂入将被忽略。"""
        if self.closed or self.error is not None or self.got >= self.budget:
            return
        if not batch:
            return
        with self._cv:
            self.targets.extend(batch)
            self._topup_locked()
            self._cv.notify_all()

    def close(self):
        """不再有新候选。幂等。"""
        with self._cv:
            self.closed = True
            self._cv.notify_all()

    def _topup_locked(self):
        while (self.nxt < len(self.targets)
               and len(self.fut) < self.width):
            self.fut[self.nxt] = self._ex.submit(self.fetch_fn,
                                                 self.targets[self.nxt])
            self.nxt += 1

    def _settle_locked_next(self):
        """取下一个待结算 future；没有且不会再有时返回 None。"""
        while True:
            self._topup_locked()
            if self.idx in self.fut:
                return self.fut.pop(self.idx), self.targets[self.idx]
            if self.idx >= len(self.targets):
                if self.closed:
                    return None, None
                self._cv.wait(timeout=0.25)
                continue
            return None, None            # 理论不可达（topup 保证 fut[idx] 存在）

    def run(self):
        try:
            while self.got < self.budget:
                with self._cv:
                    f, tgt = self._settle_locked_next()
                if f is None:
                    return
                res = f.result()
                if res:
                    self.apply_fn(tgt, res)
                    self.got += 1
                self.idx += 1
        except BaseException as exc:                               # noqa: BLE001
            self.error = exc
        finally:
            with self._cv:
                for f in self.fut.values():
                    if f is not None:
                        f.cancel()
                self.fut.clear()
                self.closed = True
                self._cv.notify_all()
            if not getattr(self._ex, "_is_bank", False):
                self._ex.shutdown(wait=True)

    def start(self):
        if self.budget <= 0:
            return
        self._thread = threading.Thread(target=self.run, daemon=True,
                                        name=self.name)
        self._thread.start()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)


# HN 查询批次的线程内回调槽：harvest_hn 每处理完一个查询就把新条目交给它。
# 用 thread-local 而不是函数参数 —— 假 harvest_hn（单测/黄金场景）签名不变。
_HN_SINK = threading.local()


class _EarlyHnStream:
    """HN 评论补富的流式编排：候选一由 harvest_hn 逐查询吐出就喂给补富线程。

    过滤/去重/组装与 _early_hn_candidates 完全一致（按查询序累积 taken/
    taken_names，cand id 与主流程逐字一致 ⇒ 按 id 回填成立）。在此之上：
    Algolia 元数据 num_comments==0 的条目评论区必然为空（fetch 必空转），
    喂给补富时直接跳过 —— 不占请求、不影响「前 budget 个成功」的选中集合。
    """

    def __init__(self, flt, default_source, budget, width):
        seen0 = seen_keys()               # 运行期快照缓存：只构建一次集合
        self.taken = set(seen0["ids"])
        self.names = set(seen0["names"])
        self.flt = flt
        self.default_source = default_source
        self.pairs = []
        self.fed = False
        self.enricher = _StreamEnricher(
            budget,
            lambda c: fetch_hn_comments(c["hn_id"]),
            _apply_hn_enrich, width, name="early-hn-enrich")
        self.enricher.start()

    def on_batch(self, items):
        """harvest_hn 的回调：items=None 表示全部查询处理完。"""
        if items is None:
            self.fed = True
            self.close()
            return
        self.feed_items(items)

    def feed_items(self, items):
        new = []
        for it in items:
            ok, _why = self.flt.verdict(it.get("_blob", ""))
            if not ok:
                continue
            name = (it.get("name") or "").strip()
            if not name or TC.norm_name(name) in self.names:
                continue
            frag = extract_money(it.get("_blob", ""))[1]
            cand = build_entry(it, self.taken, frag, self.default_source)
            self.taken.add(cand["id"])
            self.names.add(TC.norm_name(name))
            self.pairs.append((cand, it.get("points") or 0))
            # 0 讨论的条目抓了也白抓：不进补富窗口（选中集合不受影响）
            try:
                has_comments = int(it.get("comments") or 0) > 0
            except (TypeError, ValueError):
                has_comments = True
            if has_comments and cand.get("hn_id"):
                new.append(cand)
        if items:
            self.fed = True
        if new:
            self.enricher.feed(new)

    def close(self):
        self.enricher.close()

    def ensure_closed(self, hn_items):
        """兜底：harvest_hn 没走回调（假源函数/异常）时整批喂入再关闭。"""
        if not self.fed:
            self.feed_items(hn_items or [])
        self.close()

    def id_map(self):
        """{hn 条目 id: 评论正文}，主流程按 id 回填到正式候选。"""
        return {
            cand["id"]: (cand.get("metrics") or {})["hn_discussion"]
            for cand, _p in self.pairs
            if (cand.get("metrics") or {}).get("hn_discussion")
        }


class _EarlyTmStream:
    """TrustMRR .md 补富的流式编排：候选一就绪就喂，结果按 slug 收进 map。

    与串行 enrich_added 的关系：串行取「added TM 候选里前 budget 个成功」；
    本流取「fed 候选（added 的超集，同序）里前 budget+BUFFER 个成功」，
    主流程再按 added 原序回填前 budget 个成功 —— 只要被主流程去重淘汰的
    成功数 ≤ BUFFER，选中集合与串行逐字一致（黄金 main_enrich 场景钉住，
    假数据里埋了跨源同名冲突）。BUFFER 只多花几次请求，不改变任何输出。
    sitemap 通道抓过的 slug 由 _fetch_tm_md_raw 缓存命中，命中不耗网络。
    """

    BUFFER = 6

    def __init__(self, flt, budget, width):
        seen0 = seen_keys()
        self.names = set(seen0["names"])
        self.flt = flt
        self.fed = False
        self.map = {}
        self._map_lock = threading.Lock()
        self.enricher = _StreamEnricher(
            max(0, int(budget)) + self.BUFFER,
            lambda slug: fetch_trustmrr_md(slug),
            self._collect, width, name="early-tm-enrich")
        self.enricher.start()

    def _collect(self, slug, info):
        with self._map_lock:
            self.map[slug] = info

    def feed_items(self, items):
        slugs = []
        seen_slugs = set()
        for it in items:
            ok, _why = self.flt.verdict(it.get("_blob", ""))
            if not ok:
                continue
            name = (it.get("name") or "").strip()
            if not name or TC.norm_name(name) in self.names:
                continue
            slug = _tm_item_slug(it)
            if not slug or slug in seen_slugs:
                continue
            self.names.add(TC.norm_name(name))
            seen_slugs.add(slug)
            slugs.append(slug)
        if items:
            self.fed = True
        if slugs:
            self.enricher.feed(slugs)

    def close(self):
        self.enricher.close()

    def ensure_closed(self):
        self.close()

    def apply_to_added(self, added_pairs, budget):
        """按 added 原序回填「前 budget 个成功」，返回应用条数（与串行一致）。"""
        with self._map_lock:
            snapshot = dict(self.map)
        applied = 0
        for c, _p in added_pairs:
            if applied >= budget:
                break
            if (c.get("harvest_source") or "").lower() != "trustmrr":
                continue
            info = snapshot.get(c.get("trustmrr_slug"))
            if info:
                _apply_tm_enrich(c, info)
                applied += 1
        return applied


def _tm_item_slug(it):
    """从 TrustMRR 原始素材里取 slug（与 build_entry 的 trustmrr 分支同源）。"""
    api = it.get("_api") or {}
    slug = api.get("slug") or ""
    if not slug:
        m = re.search(r"/startup/([a-z0-9\-]+)/?(?:[?#].*)?$",
                      it.get("url") or "", re.I)
        slug = m.group(1) if m else ""
    return slug


def _tm_feed_in_raw_order(stream):
    """保证 trustmrr 的候选先于 trustmrr_sitemap 喂入（raw 顺序），
    与两个源线程谁先完成无关。返回 (feed_trustmrr, feed_sitemap)。"""
    lock = threading.Lock()
    state = {"tr": False, "ts": False, "pending": None}

    def feed_tr(items):
        with lock:
            state["tr"] = True
            late = state["pending"]
            state["pending"] = None
        stream.feed_items(items)
        if late is not None:
            stream.feed_items(late)
            stream.ensure_closed()

    def feed_ts(items):
        with lock:
            if not state["tr"]:
                state["pending"] = items
                state["ts"] = True
                return
        stream.feed_items(items)
        stream.ensure_closed()

    return feed_tr, feed_ts


def _hn_has_comments(hn_id, counts):
    """该 HN 条目是否值得抓评论区：Algolia 搜索元数据 num_comments==0 就不抓。

    2026-12-19 剖面：早补 HN 评论线程是整轮第一卡点（23.4s / 32.4s）——
    新条目里约 8 成是「0 条讨论」的刚上线 Show HN，串行口径对每条都发一次
    HN item API（4–6s/次），为了凑 5 条成功要按原序试 31–46 条、12 并发下
    变成 3–4 波。已知 0 条讨论的条目评论区必然没有 ≥60 字正文，不发请求
    直接跳过（不扣预算、不影响「前 budget 个成功」的选中集合）。
    counts 为 None（未给元数据，如单测/旧调用方）时不跳过。
    """
    if counts is None:
        return True
    key = str(hn_id)
    if key not in counts:
        return True
    try:
        return int(counts[key] or 0) > 0
    except (TypeError, ValueError):
        return True


def enrich_added(added_pairs, hn_comments=0, trustmrr_md=0, hn_comment_counts=None):
    """给本次新增的条目补富字段。

    只跑「新条目」，所以日常稳态运行时请求量很小（老条目不会重复抓）。
    hn_comment_counts：{hn_id: num_comments}（来自 harvest_hn 的 Algolia 元数据）；
    给了就跳过 0 讨论的 HN 条目（见 _hn_has_comments），选中集合与串行一致。
    """
    w = 0 if _harvest_serial() else _harvest_workers()
    if w > 1 and (hn_comments > 0 or trustmrr_md > 0):
        # 并发路径：HN 评论与 TrustMRR .md 是两组独立请求，各自有界并发、同时跑。
        hn_targets = [cand for cand, _p in added_pairs
                      if (cand.get("harvest_source") or "").lower() == "hn"
                      and cand.get("hn_id")
                      and _hn_has_comments(cand.get("hn_id"), hn_comment_counts)]
        tm_targets = [cand for cand, _p in added_pairs
                      if (cand.get("harvest_source") or "").lower() == "trustmrr"
                      and cand.get("trustmrr_slug")]
        groups = []
        if hn_comments > 0 and hn_targets:
            groups.append((hn_targets, hn_comments,
                           lambda c: fetch_hn_comments(c["hn_id"]),
                           _apply_hn_enrich))
        if trustmrr_md > 0 and tm_targets:
            groups.append((tm_targets, trustmrr_md,
                           lambda c: fetch_trustmrr_md(c["trustmrr_slug"]),
                           _apply_tm_enrich))
        if len(groups) == 1:
            _enrich_batch(groups[0][0], groups[0][1], groups[0][2],
                          groups[0][3], w)
        elif len(groups) > 1:
            with ThreadPoolExecutor(max_workers=len(groups)) as gex:
                futs = [gex.submit(_enrich_batch, t, b, fn, ap, w)
                        for (t, b, fn, ap) in groups]
                for f in futs:
                    f.result()
        return

    hn_budget, tm_budget = hn_comments, trustmrr_md
    for cand, _p in added_pairs:
        src = (cand.get("harvest_source") or "").lower()

        if (src == "hn" and hn_budget > 0 and cand.get("hn_id")
                and _hn_has_comments(cand.get("hn_id"), hn_comment_counts)):
            text = fetch_hn_comments(cand["hn_id"])
            if text:
                cand.setdefault("metrics", {})["hn_discussion"] = text
                hn_budget -= 1
                time.sleep(0.5)

        elif src == "trustmrr" and tm_budget > 0 and cand.get("trustmrr_slug"):
            info = fetch_trustmrr_md(cand["trustmrr_slug"])
            if info:
                if info.get("freshness"):
                    cand["data_freshness"] = info["freshness"]
                if info.get("provenance"):
                    cand.setdefault("metrics", {})[
                        "provenance"] = info["provenance"][:300]
                if info.get("x_followers"):
                    cand["founder_x_followers"] = info["x_followers"]
                tm_budget -= 1
                time.sleep(0.25)


# ---------------------------------------------------------------- 容量与简报

# inbox 默认保留最近这么多条；超出的移入 inbox_archive.json（留底，不删除）。
INBOX_CAP_DEFAULT = 400

# 商业信号：给简报排序加权——「在收钱」的排前面，「纯好玩」的排后面
REV_WORD_RE = re.compile(
    r"\b(mrr|arr|revenue|paying|subscribers?|customers?|pricing|monetiz\w*)\b", re.I)
PRICE_RE = re.compile(r"\$[\d,]+")


def prune_inbox(items, cap, archive_name="inbox_archive"):
    """限制 inbox 条数：只保留最近 cap 条，超出的移入归档文件（永不删除）。

    items 由新到旧排列（采集时 insert(0)），所以列表尾部就是最旧的。
    返回 (保留列表, 本次归档条数, 归档累计条数)。
    """
    existing = load_json(archive_name, []) or []
    if cap <= 0 or len(items) <= cap:
        return items, 0, len(existing)

    keep, spill = items[:cap], items[cap:]
    today = datetime.now().strftime("%Y-%m-%d")
    for it in spill:
        it["archived_at"] = today
    archive = existing + spill
    save_json(archive_name, archive)
    return keep, len(spill), len(archive)


def write_report(added_pairs, by_source, inbox_total, archived_now,
                 archive_total, name="last_harvest"):
    """写本次采集简报，供定时任务直接读取汇报，不必去解析 stdout。

    added_pairs 是 (条目, 热度) 列表。排序优先「有真实金额的挂牌」，
    其次按 HN 热度——这样简报顶部就是最值得先核的。
    """
    def rank(pair):
        cand, points = pair
        text = "%s %s" % ((cand.get("metrics") or {}).get("headline") or "",
                          cand.get("one_liner") or "")
        has_trade = 1 if (cand.get("trade") or {}).get("revenue") else 0
        has_price = 1 if PRICE_RE.search(text) else 0
        has_rev_word = 1 if REV_WORD_RE.search(text) else 0
        # 有挂牌金额 > 文本里出现金额 > 出现收入词 > HN 热度
        return (has_trade, has_price, has_rev_word, points or 0)

    top = sorted(added_pairs, key=rank, reverse=True)[:8]
    payload = {
        "ran_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "added": len(added_pairs),
        "by_source": by_source,
        "inbox_total": inbox_total,
        "archived_this_run": archived_now,
        "archive_total": archive_total,
        "top": [
            {
                "name": c.get("name") or "",
                "headline": (c.get("metrics") or {}).get("headline") or "",
                "heat": p or 0,
                "category": c.get("category") or "",
                "source": c.get("harvest_source") or "",
                "url": c.get("source_url") or "",
            }
            for c, p in top
        ],
    }
    save_json(name, payload)
    return payload


# ---------------------------------------------------------------- 入队条目组装
# 四种来源（TrustMRR API / IndieHackers / TrustMRR 榜单 / 一般列表）各自一套
# 字段，但骨架只有一份。2026-10-21 重构：此前这四个分支并排写在 main() 里
# 约 200 行，每个分支各抄一遍 id/name/name_en/origin/one_liner/source_url/
# website/harvest_source/added_at —— 加一个字段要改四处，漏一处就是「某类
# 来源静默少一个字段」，而这类缺失不会报错，只会让前端某一列空着。
#
# 等价性用 tmp/snap_harvest.py 做过前后 diff（五源 fixture → inbox.json
# 逐字节一致），不是靠肉眼比对。


def _entry_skeleton(it, taken, **over):
    """四种来源共用的骨架字段，`over` 里的差异字段覆盖上去。"""
    name = (it.get("name") or "").strip()
    cand = {
        "id": slugify(name, taken),
        "name": name, "name_en": name,
        "origin": "",
        "one_liner": it.get("one_liner") or "",
        "category": "未分类",
        "verification": "unverified",
        "metrics": {"headline": "未获取"},
        "models": [],
        "note": "",
        "blocking": "",
        "source_url": it.get("url") or "",
        "website": it.get("website") or "",
        "harvest_source": it.get("_origin") or "",
        "added_at": datetime.now().strftime("%Y-%m-%d"),
    }
    cand.update(over)
    return cand


def _metric_note_api(api):
    """TrustMRR 口径说明。三个口径（MRR / 近 30 天 / 累计）必须一起讲清楚。"""
    return (
        "收入由 TrustMRR 通过支付网关 API 直读（非截图自报）。"
        "口径：MRR = 当前月经常性收入；"
        "近 30 天 = 滚动 30 天的已验证流水，含一次性与用量收入 ——"
        "实测有佣金/流水型业务此项高出 MRR 三十余倍，别当经常性收入引用；"
        "累计 = all-time。"
        "注意页面标注的同步时间可能已过期。"
        + ("排名来自 TrustMRR 榜单，随榜单实时变动。" if api.get("rank") else "")
    )


def _headline_api(api, mrr):
    """门面指标：MRR 与近 30 天取较大的那个。

    只写 MRR 会把佣金/流水型业务显示成个位数（实测 MRR $63 / 近 30 天 $2k+
    的真实条目），看着像没在运营 —— 与 _unwrap_api_item 同一口径。
    """
    if mrr and mrr >= (api.get("revenue_last30d") or 0):
        headline = "MRR " + _money_cell(mrr)
        if api.get("rank"):
            headline += "，TrustMRR 第 %s 名" % api["rank"]
        return headline
    if api.get("revenue_last30d"):
        return "近 30 天收入 " + _money_cell(api["revenue_last30d"])
    if api.get("revenue_total"):
        return ("累计收入 %s（当前 MRR 与近 30 天均为 0，口径见 metric_note）"
                % _money_cell(api["revenue_total"]))
    return "TrustMRR 收录（收入未公开）"


def _entry_from_api(it, api, taken):
    """TrustMRR 官方 API：字段齐全，直接落盘，不再写「待补」。"""
    mrr = api.get("mrr") or 0
    metrics = {}
    # 契约：缺字段 = 没抓到；0 = 抓到且为零。mrr/last30 两路径恒有键，故用
    # isinstance 判「抓到了」—— 旧写法 `if api.get(...)` 把 0 静默丢掉，下游
    # triage 分不清「没抓到」（该 backfill）和「实测为零」（当前收入归零，
    # 不该花深核预算），2026-11-03 实测 6 条零收入条目因此被洗成 deep。
    if isinstance(api.get("mrr"), (int, float)):
        metrics["mrr"] = api["mrr"]
    if api.get("revenue_total"):
        metrics["all_time"] = api["revenue_total"]
    # 近 30 天收入落盘用契约名 last_30d_revenue（见 data/sources.json 的 fields
    # 清单）。内部暂存 _api 里叫 revenue_last30d，那只是原样转发；对外一律用
    # 契约名，否则 triage.revenue_of() 取不到数。
    # 漏写这一格的代价：TrustMRR 的 Current MRR 对非订阅制项目恒为 0，
    # 于是「月流水几万、MRR 为零」的条目全被当成没有收入数据。
    if isinstance(api.get("revenue_last30d"), (int, float)):
        metrics["last_30d_revenue"] = api["revenue_last30d"]
    if api.get("customers"):
        metrics["customers"] = api["customers"]
    if api.get("subscriptions"):
        metrics["customers"] = metrics.get("customers") or api["subscriptions"]
    g = api.get("growth")
    if g not in (None, ""):
        metrics["growth"] = _pct_cell(g) + "（近 30 天）"
    if api.get("visitors"):
        metrics["visitors"] = api["visitors"]
    if api.get("asking_price"):
        metrics["price_point"] = _money_cell(api["asking_price"])
    if api.get("profit_margin") is not None:
        metrics["margin"] = "%s%%" % api["profit_margin"]
    metrics["headline"] = _headline_api(api, mrr)
    metrics["metric_note"] = _metric_note_api(api)

    cand = _entry_skeleton(
        it, taken,
        origin=api.get("country") or "",
        category=api.get("category") or "未分类",
        verification="partial",
        metrics=metrics,
        # sitemap 通道带 _models（买断制/订阅制从 Pricing model 推断），
        # 没有时沿用旧口径；_freshness/_monthly 同理（.md 才有）
        models=it.get("_models") or (["订阅制"] if mrr else []),
        note=api.get("note") or "",
        blocking="需人工确认收入口径与数据时效（TrustMRR 同步时间可能已过）",
        website=api.get("website") or "",
        harvest_source=it.get("_origin") or "trustmrr",
    )
    if api.get("founded"):
        cand["founded_at"] = api["founded"]
    if api.get("x_handle"):
        cand["founder_x"] = api["x_handle"]
    if api.get("x_founder"):
        cand["founder_name"] = api["x_founder"]
    if api.get("on_sale"):
        cand["models"] = ["交易市场"]
        cand["trade"] = {
            "price": _money_cell(api.get("asking_price")) or None,
            "multiple": ("%.2fx" % float(api["multiple"])) if api.get("multiple") else None,
            "revenue": _money_cell(api.get("revenue_last30d")) or None,
        }
    return cand


def _entry_from_ih(it, ih, taken):
    """Indie Hackers：数字是自报的，但「怎么做到的」只有这里有。"""
    metrics = {"headline": ih.get("headline") or "Indie Hackers 收录"}
    if ih.get("revenue"):
        metrics["mrr"] = ih["revenue"]
        metrics["self_reported"] = True
    if ih.get("posts"):
        metrics["posts"] = ih["posts"]
    if ih.get("story"):
        metrics["story_excerpt"] = ih["story"]
    metrics["metric_note"] = (
        "收入为创始人在 Indie Hackers 上自报，未经支付网关验证。"
        + (ih.get("caliber") or "")
        + "本条的复用价值在过程描述（story_excerpt），不在数字。")

    cand = _entry_skeleton(
        it, taken,
        verification="unverified",
        metrics=metrics,
        note=ih.get("note") or "",
        blocking="自报数字，需与 TrustMRR 或公司官方口径交叉核对后才可进精写库",
        website=ih.get("website") or "",
        harvest_source=it.get("_origin") or "indiehackers",
    )
    if ih.get("slug"):
        cand["indiehackers_slug"] = ih["slug"]
    return cand


def _entry_from_rank(it, taken):
    """TrustMRR 首页「按已验证收入排行」的结构化数据：有名字没金额。"""
    return _entry_skeleton(
        it, taken,
        verification="partial",
        metrics={"headline": "TrustMRR 验证收入榜条目（具体数字待补）"},
        note="来自 TrustMRR 首页的「Top startups by verified revenue」结构化数据。"
             "收入本身由支付网关验证，但榜单未直接给出金额，需打开公司页取数。"
             "注意区分 MRR 与 all-time 两个口径。",
        blocking="需打开公司详情页取 MRR 与 all-time，并确认口径",
        website="",
        harvest_source=it.get("_origin") or "trustmrr",
    )


def _entry_from_toolify(it, taken):
    """Toolify 发现线索：流量/关键词是第三方估算，只当选题雷达，不冒充收入。

    核心约束（2026-11-23）： headlines 永远「未获取」，mrr / arr / last_30d
    一个都不写 —— triage.has_numbers() 会把「有数字」的条目放宽送进花钱的深核，
    而 Toolify 的 6.0B 月访问既不是收入也不可验证。流量和关键词另存 `toolify`
    块，供人工按文章的拆站法筛小需求 / 喂 --tm-seeds。
    """
    t = it.get("_toolify_detail") or {}
    kw = t.get("keywords") or []
    metrics = {
        "headline": "未获取",
        "visitors": t.get("monthly_visitors") or "",  # NON_REVENUE_KEY，triage 会跳过
        "metric_note": ("Toolify 页面显示的是第三方估算的流量与 SEO 关键词，"
                        "不是收入、未经支付网关或官方披露核实。"
                        "可用它选题，但不得把流量当收入写进案例。"),
    }
    cand = _entry_skeleton(
        it, taken,
        verification="unverified",
        metrics=metrics,
        note=("Toolify 目录发现面（/most-used）的流量与关键词快照。"
              "用途：从关键词里筛出可单独做的小需求（见拆站法），"
              "或把官网喂给 TrustMRR sitemap --tm-seeds 取一手收入。"
              "source_kind=discovery：目录收录 ≠ 有人在付钱。"),
        blocking="流量与关键词均为第三方估算；需人工回源，不能自动晋升或深核",
        source_url=t.get("detail_url") or it.get("url") or "",
        website=t.get("website") or "",
        harvest_source="toolify",
    )
    cand["toolify"] = {
        "monthly_visitors": t.get("monthly_visitors") or "",
        "traffic": t.get("traffic") or {},
        "keywords": kw,
        "captured_at": datetime.now().strftime("%Y-%m-%d"),
    }
    return cand


def _entry_from_listing(it, taken, frag, listing, default_source):
    """一般列表（HN / PH / 交易市场）：只有一个可能骗人的「疑似金额」。"""
    return _entry_skeleton(
        it, taken,
        category=(listing or {}).get("category") or "未分类",
        verification="unverified",
        metrics={"headline": ("疑似金额 " + frag) if frag else "未获取"},
        note="自动采集于 %s（来源 %s，发布于 %s，%s 分 / %s 条讨论）。"
             "自动抽到的金额只作线索，可能是售价、举例或行价，不是收入。"
             % (datetime.now().strftime("%Y-%m-%d"), it.get("_origin") or "unknown",
                it.get("created_at") or "—", it.get("points", 0), it.get("comments", 0)),
        blocking="尚未人工核实：需确认公司真实存在、收入口径、是否有公开披露",
        harvest_source=it.get("_origin") or default_source,
    )


def build_entry(it, taken, frag, default_source):
    """一条原始素材 → 一条采集队列条目（纯函数：不写盘、不碰 args）。

    `taken` 是已占用的 id 集合，用于 slug 去重（只读，调用方自己 add）。
    """
    api = it.get("_api") or {}
    ih = it.get("_ih") or {}
    listing = it.get("_listing")

    if api:
        cand = _entry_from_api(it, api, taken)
    elif ih:
        cand = _entry_from_ih(it, ih, taken)
    elif it.get("_toolify_detail"):
        cand = _entry_from_toolify(it, taken)
    elif it.get("_verified_rank"):
        cand = _entry_from_rank(it, taken)
    else:
        cand = _entry_from_listing(it, taken, frag, listing, default_source)

    # 来源性质：每条都必须带，且是唯一权威赋值点。
    # 前端据此显示徽章——「支付网关验过的收入」和「二手转述」不能混进同一列。
    cand["source_kind"] = cand.get("source_kind") or source_kind_of(cand.get("harvest_source"))
    # 给 enrich_added 用的句柄：HN 要 objectID 才能抓评论；TrustMRR 要 slug 才能抓 .md
    if it.get("object_id"):
        cand["hn_id"] = it["object_id"]
    if api.get("slug"):
        cand["trustmrr_slug"] = api["slug"]
    # .md 档案独有的两样：收入同步时间（数据时效）+ 12 个月流水（红线 2 判据）。
    # monthly_timeline 是 list，triage.has_numbers() 的 isinstance 守卫会跳过它，
    # 不会把「历史月度收入」误判成「当前有收入」。
    if it.get("_freshness"):
        cand["data_freshness"] = it["_freshness"]
    if it.get("_monthly"):
        # 写 cand["metrics"] 而不是分支里的局部变量 —— 旧写法在「榜单」分支上
        # 根本没有 metrics 变量（只有 ih 分支定义了它），靠「那个分支不会带
        # _monthly」才没炸，属于变量泄漏到分支外的隐性依赖。
        cand["metrics"]["monthly_timeline"] = it["_monthly"]

    if listing:
        cand["metrics"] = {"headline": " · ".join(
            x for x in [("月收入 " + listing["revenue"]) if listing.get("revenue") else None,
                        ("要价 " + listing["price"]) if listing.get("price") else None,
                        ("倍数 " + listing["multiple"]) if listing.get("multiple") else None]
            if x)}
        cand["models"] = ["交易市场"]
        cand["trade"] = listing
        cand["verification"] = "partial"
        cand["blocking"] = "挂牌数据来自 TrustMRR 市场，收入由支付网关验证但口径需确认（月收入 or 30 天）"
    return cand


# ---------------------------------------------------------------- 主流程

def _prewarm_dedupe_data(data_dir=None):
    """后台把去重所需的四份数据与集合先装好（与源站网络等待重叠）。

    只读快照，不改任何文件；异常吞掉（真正读取时还会再走一遍）。
    `data_dir` 是启动时的 DATA_DIR 快照：若运行期间 DATA_DIR 被切换
    （测试切临时目录等），立即放弃，绝不把 A 目录的集合写进 B 目录的缓存。
    """
    if data_dir is not None and DATA_DIR != data_dir:
        return
    try:
        for n in _RUN_CACHEABLE:
            if data_dir is not None and DATA_DIR != data_dir:
                return
            load_json(n, [])
        if data_dir is None or DATA_DIR == data_dir:
            seen_keys()
    except Exception:                                          # noqa: BLE001
        pass


_ALL_SOURCES = ("hn", "indiehackers", "ph", "trustmrr", "trustmrr_sitemap")


def _run_all_source(name, args, keywords):
    """--source all 的单个源执行块（打印文案与原串行块逐字一致）。"""
    if name == "hn":
        print("[*] Hacker News (Algolia，免 key)")
        got = harvest_hn(args.limit, keywords)
        print("    → 拉到 %d 条原始素材" % len(got))
        return got
    if name == "indiehackers":
        print("[*] Indie Hackers（%s；数字为自报，须交叉核对）"
              % ("sitemap 广度模式" if args.ih_breadth else "列表页枚举 + 详情页"))
        got = harvest_indiehackers(args.limit, refresh_slugs=args.refresh_ih_slugs,
                                   persist=not args.dry_run, breadth=args.ih_breadth,
                                   budget=args.ih_budget)
        print("    → 拉到 %d 条" % len(got))
        return got
    if name == "ph":
        print("[*] Product Hunt")
        got = harvest_producthunt(args.limit, args.token)
        print("    → 拉到 %d 条" % len(got))
        return got
    if name == "trustmrr":
        print("[*] TrustMRR 榜单 / 市场")
        got = harvest_trustmrr(args.limit)
        print("    → 拉到 %d 条" % len(got))
        return got
    if name == "trustmrr_sitemap":
        print("[*] TrustMRR sitemap 全量通道（游标轮换 + 官方 .md 档案）")
        got = harvest_trustmrr_sitemap(
            args.limit, budget=args.tm_sweep or args.tm_budget,
            dry_run=args.dry_run, seeds_file=args.tm_seeds or None)
        print("    → 拉到 %d 条" % len(got))
        return got
    return []


def _run_all_sources_concurrent(args, keywords, active, flt=None,
                                early_hn=None, early_tm=None):
    """并发跑 --source all 的各源：各源相互独立，每源整段输出缓冲后按原序打印。

    early_hn / early_tm：传 dict 时在源抓取期间就流式启动补富 —— HN 评论
    随 harvest_hn 逐查询回填，TrustMRR .md 随两路源返回即喂；结果放
    early_hn["stream"] / early_tm["stream"] 供主流程 join 后按 id/slug 回填。
    """
    hn_stream = tm_stream = None
    if flt is not None and not args.dry_run:
        if (early_hn is not None and args.hn_comments > 0):
            hn_stream = _EarlyHnStream(flt, args.source, args.hn_comments,
                                       _harvest_workers())
            early_hn["stream"] = hn_stream
        if (early_tm is not None and args.trustmrr_md > 0):
            tm_stream = _EarlyTmStream(flt, args.trustmrr_md,
                                       min(_harvest_workers(), TM_NET_SEM))
            early_tm["stream"] = tm_stream

    feed_tr = feed_ts = None
    if tm_stream is not None:
        feed_tr, feed_ts = _tm_feed_in_raw_order(tm_stream)

    # 大池的线程**趁 GIL 还空闲**提前生成（同步，就在源启动之前）：IH 详情页
    # 30 个、TrustMRR .md 通道、HN 查询。若等各自阶段才生成，几十个线程的创建
    # 在抓取风暴里每个要等 0.1-0.6s 的 GIL，提交被拉成数秒的长蛇；背景线程
    # 预生成也不行 —— 预生成自己也抢不到 GIL（实测 0.85s 只建成 3 席）。
    # 必须在第一批网络请求发出前同步建满。流式补富的两个池（HN 12 / TM 10）
    # 在上面构造 _StreamEnricher 时就已经同步建好。
    prespawn_widths = []
    if "indiehackers" in active:
        prespawn_widths.append(_ih_workers())
    if "trustmrr" in active or "trustmrr_sitemap" in active:
        prespawn_widths.append(_tm_workers())
    if "hn" in active:
        # harvest_hn 的查询池宽度 = min(HARVEST_WORKERS, 2 + len(keywords))，
        # 与 harvest_hn 内部 _parallel_width(len(queries)) 同一公式，保证命中
        # 同一个银行池（按宽度做键）。
        w_hn = _parallel_width(2 + len(keywords))
        if w_hn:
            prespawn_widths.append(w_hn)
    if len(prespawn_widths) > 1:
        # 各银行的 sleep 占位互不持 GIL，并行建池把启动开销压到 ~0.2s
        with ThreadPoolExecutor(max_workers=len(prespawn_widths)) as sp:
            list(sp.map(_bank_pool, sorted(set(prespawn_widths))))
    else:
        for w in set(prespawn_widths):
            _bank_pool(w)
    # 连接预热（_prewarm_conns）已试并撤回：独立环境能把 IH 详情页一波
    # 2.8s → 0.81s，但运行期波次延迟是并发窗口的 GIL/共享资源拉伸
    # （详情页单请求 ~1.3-2s，与预热无关），同窗 A/B 无收益
    # （ON 7.49/7.63/6.15 vs OFF 7.95/5.27/6.29，2026-12-19 probe）。
    # 证据与探针：perf/harvest/probe_ih_latency.py、实验日志迭代 9。

    def one(name):
        buf = io.StringIO()
        _PRINT_TL.buf = buf
        if name == "hn" and hn_stream is not None:
            _HN_SINK.cb = hn_stream.on_batch
        try:
            got = _run_all_source(name, args, keywords)
        finally:
            _PRINT_TL.buf = None
            if name == "hn":
                _HN_SINK.cb = None
        return got, buf.getvalue()

    results = {}
    err = None
    with _routed_prints():
        with ThreadPoolExecutor(max_workers=len(active)) as ex:
            futs = {name: ex.submit(one, name) for name in active}

            # 补富喂入必须在**源完成那一刻**发生（future 回调里），不能等
            # 主循环按序取结果 —— 那会被排在前面的慢源（如 IH）卡住，把
            # trustmrr 1.9s 就绪的候选拖到 8.8s 才喂。raw 顺序由
            # _tm_feed_in_raw_order / ensure_closed 兜底保证。
            def _feed_on_done(name, fut):
                try:
                    got = fut.result()[0]
                except BaseException:                      # noqa: BLE001
                    got = None
                if name == "hn" and hn_stream is not None:
                    hn_stream.ensure_closed(got)
                elif name == "trustmrr" and feed_tr is not None:
                    if got is not None:
                        feed_tr(got)
                elif name == "trustmrr_sitemap" and feed_ts is not None:
                    if got is not None:
                        feed_ts(got)

            for name, fut in futs.items():
                fut.add_done_callback(
                    lambda fut, name=name: _feed_on_done(name, fut))

            # HN 排在 raw 最前，返回也最快：先取回它、启动后台 HN 评论补富
            order = (["hn"] if "hn" in active else []) + \
                    [n for n in active if n != "hn"]
            for name in order:
                try:
                    results[name] = futs[name].result()
                except BaseException as exc:               # noqa: BLE001
                    if err is None:
                        err = exc
                    # 源挂了也要关流：补富线程不能没人收尾（否则 join 悬挂）
                    if hn_stream is not None:
                        hn_stream.ensure_closed(None)
                    if tm_stream is not None:
                        tm_stream.ensure_closed()
                    continue
                if name == "hn" and hn_stream is not None:
                    # 真 harvest_hn 已逐查询喂过（fed=True）；假源函数没走
                    # 回调，这里整批喂入兜底。两条路都保证流被关闭。
                    hn_stream.ensure_closed(results["hn"][0])
                elif name == "trustmrr" and feed_tr is not None:
                    feed_tr(results["trustmrr"][0])
                elif name == "trustmrr_sitemap" and feed_ts is not None:
                    feed_ts(results["trustmrr_sitemap"][0])
    if err is not None:
        # 与原串行一致：某个源抛异常直接中断（不写盘）；已完成的输出照原序打印
        for name in active:
            if name in results:
                sys.stdout.write(results[name][1])
        raise err
    out = []
    for name in active:
        got, text = results[name]
        sys.stdout.write(text)
        out.extend(got)
    return out


def _main():
    ap = argparse.ArgumentParser(description="采集候选项目到采集队列")
    ap.add_argument("--source", default="hn",
                    choices=["hn", "ph", "trustmrr", "indiehackers", "arrclub",
                             "trustmrr_sitemap", "toolify", "all"],
                    help="要跑的采集源（默认 hn；toolify 是发现面，刻意不在 all 里）")
    ap.add_argument("--limit", type=int, default=50, help="每个源最多取多少条")
    ap.add_argument("--token", default=os.environ.get("PH_TOKEN", ""),
                    help="Product Hunt token")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写入")
    ap.add_argument("--max-inbox", type=int, default=INBOX_CAP_DEFAULT,
                    help="inbox 条数上限，超出的移入归档文件（不删除）。0 = 不限")
    ap.add_argument("--hn-comments", type=int, default=5,
                    help="给新增的 HN 条目抓几条评论正文（0 = 不抓）。评论才是真话所在地")
    ap.add_argument("--trustmrr-md", type=int, default=10,
                    help="给新增的 TrustMRR 条目抓几份官方 .md（0 = 不抓），补数据新鲜度")
    ap.add_argument("--refresh-ih-slugs", action="store_true",
                    help="强制重抓一个 IndieHackers sitemap 分片（约 10MB，慢）。"
                         "平时不需要：slug 有本地缓存，轮换补充")
    ap.add_argument("--ih-breadth", action="store_true",
                    help="IndieHackers 走 sitemap 广度模式（慢，但覆盖上万产品）。"
                         "默认只用两个列表页，几秒拿 42 个高收入/最新产品")
    ap.add_argument("--ih-budget", type=int, default=IH_ROUND_BUDGET,
                    help="Indie Hackers 每轮抓多少个详情页（默认 %d；"
                         "用户 2026-12-19 裁定由 40 降为 30，与 .md 预算对齐）"
                         % IH_ROUND_BUDGET)
    ap.add_argument("--tm-budget", type=int, default=TM_ROUND_BUDGET,
                    help="TrustMRR sitemap 通道每轮抓多少个 .md 档案（默认 %d）。"
                         "抓取有界、断点续抓，跑满全池约 %d 轮"
                         % (TM_ROUND_BUDGET,
                            max(1, round(11000 / max(1, TM_ROUND_BUDGET)))))
    ap.add_argument("--tm-sweep", type=int, default=0,
                    help="一次性加大本轮 .md 抓取量（覆盖 --tm-budget）。"
                         "仍是有界批量，不做全量镜像（llms.txt 边界）")
    ap.add_argument("--tm-seeds", default="",
                    help="外部线索源的 slug 清单文件（每行一个，# 注释）。"
                         "命中 TrustMRR 的 slug 优先抓一手 .md 档案——"
                         "用来把别的站点的索引当发现面（如 howtomakemi）")
    ap.add_argument("--toolify-list", default="most-used",
                    help="Toolify 发现面：most-used（默认，巨头榜）/ new（indie 新品）"
                         "/ category:<slug>（分类页，量级中段，如 "
                         "category:ai-music-generator）")
    ap.add_argument("--empty-ok", action="store_true",
                    help="无素材时退出码 0 而非 1。种子复查模式下「无新增」是"
                         "正常结果（如 htm_increment.py 的重跑），不是故障")
    ap.add_argument("--fix-source-kind", action="store_true",
                    help="给存量数据（采集队列 + 候选池）补 source_kind 后退出，不采集")
    args = ap.parse_args()

    if not os.path.isdir(DATA_DIR):
        print("[!] 找不到 data 目录: %s" % DATA_DIR)
        return 1

    src_cfg = load_json("sources", {}) or {}
    rules = src_cfg.get("filter_rules", {}) if isinstance(src_cfg, dict) else {}
    flt = Filter(rules)

    # 存量回填：只补字段、不采集。单独成一个入口，避免和采集混在一起
    if args.fix_source_kind:
        print("=" * 60)
        print("  回填 source_kind（只补字段，不采集）")
        print("=" * 60)
        for name in ("inbox", "candidates"):
            recs = load_json(name, []) or []
            # 这里用 force：早期版本会把没有 harvest_source 的条目一律判成
            # discovery，把 TrustMRR 验证过的收入错误降级成「仅线索」。
            n = ensure_source_kind(recs, force=True)
            if n and not args.dry_run:
                save_json(name, recs)
            print("  %-11s %d 条，修正 %d 条%s"
                  % (name, len(recs), n, "" if not args.dry_run else "（dry-run 未写入）"))
        print()
        return 0

    keywords = ["MRR", "ARR", "bootstrapped", "solo founder", "side project",
                "indie hacker", "my SaaS"]

    print("=" * 60)
    print("  采集候选项目 · %s" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("=" * 60)

    raw = []
    want = {"hn", "ph", "trustmrr", "indiehackers", "trustmrr_sitemap"} \
        if args.source == "all" else {args.source}

    # 数据装载预热（inbox/archive/cases/candidates + 去重集合）：与源站抓取并行，
    # 通常网络先回来，装载已就绪 ⇒ 尾部不再等 3–5s 的重复解析。
    prewarm = threading.Thread(target=_prewarm_dedupe_data,
                               args=(DATA_DIR,), daemon=True,
                               name="prewarm-dedupe-data")
    _RUN_CACHE["prewarm"] = prewarm
    prewarm.start()

    # ARR Club 单独处理：它是二手转述，只写参照表，不进候选池（避免污染）。
    if "arrclub" in want:
        print("[*] ARR Club（校对用参照表，不进候选池）")
        companies = harvest_arr_club(args.limit)
        print("    → 拿到 %d 家公司页" % len(companies))
        if companies and not args.dry_run:
            save_json("arrclub", {
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "source_kind": "secondary",
                "note": "ARR Club 为二手转述渠道（页面自贴 Certificate、FAQ 里自引"
                        "「according to ARR Club's verified data」）。本表只作 ARR 时间点"
                        "的校对参照，不进候选池、不作为一手来源。",
                "count": len(companies),
                "companies": companies,
            })
            print("    → 已写入 data/arrclub.json")
        elif companies:
            for c in companies[:5]:
                yrs = "、".join("%s %s" % (y, _money_cell(v))
                                for y, v in sorted(c["arr_by_year"].items()))
                print("       · %-24s %s" % (c["name"][:24], yrs or "-"))

    early_hn = {}
    early_tm = {}
    if args.source == "all" and _parallel_width(len(_ALL_SOURCES)):
        # 各源互不依赖：并发抓取，拼接顺序仍是 hn → indiehackers → ph →
        # trustmrr → trustmrr_sitemap（raw 顺序不变 ⇒ 去重/入队顺序不变）。
        active = [name for name in _ALL_SOURCES if name in want]
        raw += _run_all_sources_concurrent(
            args, keywords, active, flt=flt,
            early_hn=(early_hn if (args.hn_comments > 0 and not args.dry_run)
                      else None),
            early_tm=(early_tm if (args.trustmrr_md > 0 and not args.dry_run)
                      else None))
    else:
        if "hn" in want:
            print("[*] Hacker News (Algolia，免 key)")
            got = harvest_hn(args.limit, keywords)
            print("    → 拉到 %d 条原始素材" % len(got))
            raw += got

        if "indiehackers" in want:
            print("[*] Indie Hackers（%s；数字为自报，须交叉核对）"
                  % ("sitemap 广度模式" if args.ih_breadth else "列表页枚举 + 详情页"))
            got = harvest_indiehackers(args.limit,
                                       refresh_slugs=args.refresh_ih_slugs,
                                       persist=not args.dry_run,
                                       breadth=args.ih_breadth,
                                       budget=args.ih_budget)
            print("    → 拉到 %d 条" % len(got))
            raw += got

        if "ph" in want:
            print("[*] Product Hunt")
            got = harvest_producthunt(args.limit, args.token)
            print("    → 拉到 %d 条" % len(got))
            raw += got

        if "toolify" in want:
            try:
                tlist = toolify_list_url(args.toolify_list)
            except ValueError as exc:
                print("[!] %s" % exc)
                return 2
            print("[*] Toolify 目录发现面（流量/关键词为第三方估算，只进 inbox）")
            got = harvest_toolify(min(args.limit, TOOLIFY_MAX_DETAIL), list_url=tlist)
            print("    → 拉到 %d 条" % len(got))
            raw += got

        if "trustmrr" in want:
            print("[*] TrustMRR 榜单 / 市场")
            got = harvest_trustmrr(args.limit)
            print("    → 拉到 %d 条" % len(got))
            raw += got

        if "trustmrr_sitemap" in want:
            print("[*] TrustMRR sitemap 全量通道（游标轮换 + 官方 .md 档案）")
            got = harvest_trustmrr_sitemap(
                args.limit, budget=args.tm_sweep or args.tm_budget,
                dry_run=args.dry_run, seeds_file=args.tm_seeds or None)
            print("    → 拉到 %d 条" % len(got))
            raw += got

    prewarm.join(timeout=15)

    if not raw:
        if "arrclub" in want:
            if args.dry_run:
                print("\n--dry-run：ARR Club 参照表未写入（它不进采集队列，不算空跑）。")
            else:
                print("\nARR Club 参照表已更新（它不进采集队列，所以这里不算「空跑」）。")
            return 0
        if args.empty_ok:
            # 种子复查模式：没新素材是正常结果（种子已全部处置过、选拔无斩获）
            print("\n本次无新增素材（--empty-ok：按正常结果处理）。")
            return 0
        print("\n没有拿到任何素材。检查网络，或换个源试试。")
        return 1

    # 过滤
    print("\n[*] 过滤广告与新闻稿…")
    kept, dropped = [], 0
    reasons = {}
    for it in raw:
        if it.get("_toolify_detail"):
            # Toolify 是目录发现面，条目是第三方目录描述，不会说「i built / mrr」
            # 这类创始人自述信号 —— 套用 show-hn 过滤器会把整个源误杀（实测 3/3
            # 全丢）。它的广告过滤在 Toolify 目录侧已经做过一轮，这里直接放行；
            # 收入字段的闸在 _entry_from_toolify 里另守（headline=未获取、无 mrr）。
            ok, why = True, ""
        else:
            ok, why = flt.verdict(it.get("_blob", ""))
        if ok:
            kept.append(it)
        else:
            dropped += 1
            reasons[why] = reasons.get(why, 0) + 1
    print("    保留 %d 条，丢弃 %d 条" % (len(kept), dropped))
    for why, n in sorted(reasons.items(), key=lambda kv: -kv[1])[:6]:
        print("      - %s ×%d" % (why, n))

    # 组装候选 —— 写入「采集队列」(inbox)，不是候选池。
    # 三级漏斗：原始素材(inbox) → 候选池(candidates，人工筛过) → 精写案例(cases，核过数字)
    cands = load_json("inbox", []) or []    # 运行期快照缓存（浅拷贝，可安全 insert）
    # 已经采过 / 进过候选池 / 已发布 / 已归档留底的，一律不再重复采
    # （含 inbox_archive 的理由见 DEDUP_FILES 的注释）
    seen = seen_keys()                      # 命中缓存，返回副本供下面 add
    taken, taken_names = seen["ids"], seen["names"]

    added = 0
    added_pairs = []                     # (条目, 热度) 供简报排序
    by_source_added = {}
    for it in kept:
        name = (it.get("name") or "").strip()
        if not name or TC.norm_name(name) in taken_names:
            continue
        # 组装全在 build_entry 里（四种来源的字段差异都在那儿）。
        # main 只负责去重、计数、排序。
        frag = extract_money(it.get("_blob", ""))[1]
        cand = build_entry(it, taken, frag, args.source)

        taken.add(cand["id"])
        taken_names.add(TC.norm_name(name))
        cands.insert(0, cand)
        added += 1
        added_pairs.append((cand, it.get("points") or 0))
        src = cand.get("harvest_source") or "unknown"
        by_source_added[src] = by_source_added.get(src, 0) + 1

    print("\n[*] 新增采集队列条目 %d 条（去重后）" % added)
    if by_source_added:
        print("    来源分布：" + "、".join(
            "%s %d" % (k, v) for k, v in sorted(by_source_added.items(), key=lambda kv: -kv[1])))

    if args.dry_run:
        print("\n--dry-run：未写入。以下是预览：")
        for c, _p in added_pairs[:8]:
            print("   · %-30s %s" % (c["name"][:30], (c.get("metrics") or {}).get("headline", "")))
        return 0

    if not added:
        print("没有新条目，未改动文件。")
        return 0

    # 补富：只给本次新增的条目抓详情（HN 评论区 / TrustMRR .md）。
    # 放在 dry-run 之后 —— 试跑不该产生额外请求。
    if args.hn_comments > 0 or args.trustmrr_md > 0:
        print("\n[*] 给新增条目补详情页…")
        hn_stream = early_hn.get("stream")
        tm_stream = early_tm.get("stream")
        if hn_stream is not None or tm_stream is not None:
            # 流式补富已在源抓取期间后台跑完大半，这里只 join + 按 id/slug
            # 回填。选中集合与串行 enrich_added 逐字一致（黄金 main_enrich
            # 场景钉住，假数据里埋了跨源同名冲突）。
            try:
                if hn_stream is not None:
                    hn_stream.enricher.join()
                    if hn_stream.enricher.error is not None:
                        raise hn_stream.enricher.error
                    hmap = hn_stream.id_map()
                    for c, _p in added_pairs:
                        if ((c.get("harvest_source") or "").lower() == "hn"
                                and c.get("id") in hmap):
                            c.setdefault("metrics", {})["hn_discussion"] = hmap[c["id"]]
                if tm_stream is not None:
                    tm_stream.enricher.join()
                    if tm_stream.enricher.error is not None:
                        raise tm_stream.enricher.error
                    tm_stream.apply_to_added(added_pairs, args.trustmrr_md)
            finally:
                # 保险：无论哪条流出错，都把另一条关掉，防后台线程悬挂
                if hn_stream is not None:
                    hn_stream.close()
                if tm_stream is not None:
                    tm_stream.close()
        else:
            # 串行路径（--source 单源 / 串行开关）：用 Algolia 元数据跳过
            # 0 讨论条目（评论区必空，抓了也白抓；不影响选中集合）
            counts = {}
            for it in kept:
                if (it.get("_origin") or "").lower() == "hn" and it.get("object_id"):
                    counts[str(it["object_id"])] = it.get("comments")
            enrich_added(added_pairs,
                         hn_comments=args.hn_comments,
                         trustmrr_md=args.trustmrr_md,
                         hn_comment_counts=counts or None)
        got_disc = sum(1 for c, _ in added_pairs if (c.get("metrics") or {}).get("hn_discussion"))
        got_fresh = sum(1 for c, _ in added_pairs if c.get("data_freshness"))
        if got_disc:
            print("    补到 %d 条 HN 评论正文" % got_disc)
        if got_fresh:
            print("    补到 %d 条 TrustMRR 数据新鲜度" % got_fresh)

    # 容量控制：inbox 只留最近 N 条，溢出的归档留底（永不删除）
    kept_list, spill, archive_total = prune_inbox(cands, args.max_inbox)
    # 顺手补 source_kind（幂等）：老条目也能在前端画出可信度徽章
    healed = ensure_source_kind(kept_list)
    if healed:
        print("\n  [i] 顺便给 %d 条存量队列条目补了 source_kind" % healed)
    save_json("inbox", kept_list)

    report = write_report(added_pairs, by_source_added,
                          len(kept_list), spill, archive_total)

    print("\n已写入 data/inbox.json（采集队列 %d 条）" % len(kept_list))
    if spill:
        print("  已归档 %d 条到 data/inbox_archive.json（留底不删，累计 %d 条）"
              % (spill, archive_total))
    print("  已写入 data/last_harvest.json（本次简报）")

    if report["top"]:
        print("\n[*] 本次最值得先看的 %d 条：" % len(report["top"]))
        for t in report["top"]:
            print("   · %-28s [%s] %s" % (t["name"][:28], t["source"], t["headline"]))

    print("\n三级漏斗的下一步：")
    print("  1. 打开案例库 →「采集队列」，扫一眼挑出值得看的")
    print("  2. 点「转入候选池」，它会进人工候选池")
    print("  3. 逐条核实数字后，再「提升为精写案例」")
    return 0


def main():
    """入口包装：开启运行期数据快照缓存，退出即清空。"""
    _enter_run_cache()
    try:
        return _main()
    finally:
        # 预热线程可能还没落地完（_main 里的 join 有 timeout 且存在早退路径）：
        # 必须在 DATA_DIR 还原/下次测试开始前等它收尾，避免后台写缓存竞态。
        prewarm = _RUN_CACHE.get("prewarm")
        if prewarm is not None and prewarm.is_alive():
            prewarm.join(timeout=15)
        _RUN_CACHE["prewarm"] = None
        _leave_run_cache()


if __name__ == "__main__":
    sys.exit(main())
