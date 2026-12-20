#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 自动核实流水线 —— 把「找卡点 → 补材料 → 核实 → 发布」跑成一条命令。

为什么要有这个文件
------------------
候选池里每条都挂着「卡在哪」，以前要人一条条开网页对口径、找一手来源。
这些活机器干得了：检索、抓原文、对口径都是确定性劳动；规则引擎又能
客观判断"够了没有"。所以分工是——

    机器：找卡点 → 搜原文 → 抓正文 → 按规则填草稿 → 判定 →（可选）发布
    人：  打开工作台扫一眼来源，勾「我亲自看过原文」，为数字背书

`human_read` 这一项**任何模式都不自动勾**：它是这个库唯一 "必须由人承担" 的
动作，勾了就代表为这条数字背书。它不拦发布（不勾也能入库），但案例上会把它和
核读时间戳一起存下来 —— 所以 AI 更不能代勾，那等于伪造一条人工核读记录。

用法
----
    python scripts/ai_verify.py --plan                # 离线：只列卡点，不联网
    python scripts/ai_verify.py --limit 5             # AI 预核 5 条（只存草稿）
    python scripts/ai_verify.py --id gojiberry-ai     # 单条
    python scripts/ai_verify.py --limit 5 --publish   # 够格的直接发布成案例
    python scripts/ai_verify.py --all --publish --min-score 60

环境变量（LLM 走 OpenAI 兼容接口，GLM / DeepSeek / Kimi 都行）
    CASE_LIB_AI_KEY     必填（--plan 除外）。也可放 data/secrets.json 的 ai_key
                        （该文件已被 .gitignore 排除，是 key 的正规位置）
    CASE_LIB_AI_BASE    默认 https://discovery-api.intern-ai.org.cn/v1（书生·端砚）
    CASE_LIB_AI_MODEL   默认 Sage-A1.5-1124（2026-12-20 切；免费 512K；**必须配 ai_extra 关思考**）
    CASE_LIB_AI_EXTRA   JSON：按模型名透传端点私有参数，默认见 secrets.json 的 ai_extra
                        例 {"Sage-A1.5-1124":{"chat_template_kwargs":{"enable_thinking":false}}}
    CASE_LIB_ADMIN_PASSWORD   后台密码（写草稿/发布要登录 5053）

    读取优先级：环境变量 > data/secrets.json > 上面这些默认值。
    ⚠ space-bunny-free（opencode.ai/zen）2026-10-11 起被上游封直连，已弃用；
       ModelScope DeepSeek/Qwen 魔粒已耗尽，2026-11-03 已移除。
       当前主端点 = 端砚 Sage-A1.5-1124（2026-12-20 切；同价 512K、关思考 ~5s/条），
       备1 = 端砚 Sage-A1.5（旧主模型，仍有效；Agents-A1 2026-12-29 下线已移出链），
       备2 = 智谱 glm-4-flash（额度独立，平台级故障兜底）。浦语 intern-s2 与 Atria-Dawn
       因单条 90~300s 且会超时，不进自动降级链。

换模型（CLI 覆盖环境变量，不传就用上面的默认值）
    # 先花几秒验端点，别直接跑一批才发现 key 不对
    python scripts/ai_verify.py --ping
    # 通了再核
    python scripts/ai_verify.py --triage --limit 5
    python scripts/ai_verify.py --limit 5 --ai-model <模型名> \
                                --ai-base <OpenAI 兼容 base，结尾 /v1> \
                                --ai-key <API Key>

    端点约定：base 填到 /v1（别带 /chat/completions），尾部斜杠会被rstrip。
    ⚠ 换端点最常见的两个坑，--ping 会直接指出来：
      · HTTP 403 = Cloudflare/WAF 拦 UA，不是 key 问题（请求头已带浏览器 UA）
      · HTTP 400 = 该端点不支持 response_format={"type":"json_object"}

设计约束
--------
- 零依赖：只用标准库。检索顺序 HN Algolia → DuckDuckGo → cn.bing（默认关，
  `CASE_LIB_ALLOW_BING=1` 才开）。Google CSE 通道 2026-10-29 已整条移除
  （见 `search()` 的说明），抓正文用 html.parser 剥标签。
- 不编造：prompt 只许依据抓回来的原文判断；来源 URL 必须来自检索结果。
- 不过闸门不发布：发布走 server 的 /promote，规则引擎是唯一闸门，
  本脚本不自己写 cases.json。
"""

import argparse
import gzip
import html as html_mod
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import verify_rules as VR                                        # noqa: E402
import triage as TR                                              # noqa: E402

def _load_secrets():
    """读 data/secrets.json 里的 LLM 配置（该文件已被 .gitignore 排除，key 放这里）。

    缺文件 / 读失败都返回空 dict —— 缺一个密钥文件不该让整个脚本起不来。
    """
    p = os.path.join(ROOT, "data", "secrets.json")
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:                                        # noqa: BLE001
        return {}


_SEC = _load_secrets()


def _cfg(env_key, sec_key, default):
    """配置优先级：环境变量 > data/secrets.json > 内置默认。

    ⚠ 用 `in os.environ` 判「设过没有」，不用真值 —— 显式设成空串
    （表示清空）也必须赢过 secrets.json，否则旧 key 会被悄悄沿用。
    """
    if env_key in os.environ:
        return os.environ[env_key]
    v = _SEC.get(sec_key)
    return v if v else default


ADMIN_BASE = os.environ.get("CASE_LIB_ADMIN_BASE", "http://127.0.0.1:5053")
# 🚨 默认端点 = 书生·端砚 Sage-A1.5-1124（2026-12-20 切；此前 Sage-A1.5 →
#    浦语 intern-s2 → 智谱 glm-4-flash）。切换依据：同批真实任务 A/B 见 CHANGELOG 对应条目。
# 上一个默认 space-bunny-free（opencode.ai/zen）2026-10-11 起被上游封直连，已弃用；
# 再上一个 ModelScope DeepSeek/Qwen 魔粒已耗尽，2026-11-03 已从端点链移除。
# 端砚要点：base 是 discovery-api.intern-ai.org.cn/v1（不是浦语的 chat.intern-ai.org.cn，
# 也不是门户 internlm.intern-ai.org.cn）；key 形如 sk-xxx 走 Bearer（AK/SK 那对是平台
# 服务凭证，调模型一律 401）。Sage-A1.5-1124 / Sage-A1.5 / Atria-Dawn 均 512K。
# 🚨 **Sage-A1.5-1124 必须关思考**（见 AI_EXTRA_MAP）：默认会一直思考，max_tokens 全被
# reasoning 吃光、content 恒为空 —— 旧主 Sage-A1.5 实测 2000 token 烧完仍没正文，
# 不是额度不够。关掉后同一条 0.4s 返回，开思考 36s 且仍可能是空壳。
# key 走 CASE_LIB_AI_KEY 或 secrets.json 的 ai_key。
AI_BASE = _cfg("CASE_LIB_AI_BASE", "ai_base",
               "https://discovery-api.intern-ai.org.cn/v1").rstrip("/")
AI_KEY = _cfg("CASE_LIB_AI_KEY", "ai_key", "")
AI_MODEL = _cfg("CASE_LIB_AI_MODEL", "ai_model", "Sage-A1.5-1124")
# 这些base 走本机代理会超时/403，LLM 请求时绕过代理（仅 LLM，不影响其他）
AI_BASE_NO_PROXY = ("opencode.ai/zen",)
# 🚨 备端点链（429/402/403/5xx 自动降级，2026-10-26 起；2026-10-29 扩成两级）。
#
# 2026-11-03：ModelScope 魔粒已耗尽，DeepSeek-V4.1-Flash / Qwen3.8-Flash-Next
# 已从端点链移除，不再作为主 / 备端点。
#
# 端点优先级（越往下越便宜、越不容易撞限）：
#   主   = 书生·端砚 Sage-A1.5-1124（2026-12-20 切，同价 512K；关思考后 ~5s/条；
#          按节扩写 6 任务均 ≥520 字、核验累计/当期口径优于旧主）
#   备 1 = 端砚 Sage-A1.5（旧主模型，仍有效；关思考 7.5s，4 条候选与智谱口径 4/4 一致）
#          ⚠ 原备 1 Agents-A1 已 deprecated，2026-12-29 下线，不再进链。
#   备 2 = 智谱 glm-4-flash（真免费、额度**独立于端砚**，平台级故障时的最后兜底）
# ⚠ Atria-Dawn **不进自动降级链**：实测 90~300s/条且在真实核验里两次 300s 超时，
#   当备端点等于让整批卡死。需要时手动 `--ai-model Atria-Dawn`。
# ⚠ 浦语 intern-s2（chat.intern-ai.org.cn）实测 150~300s/条、也超时过，不再作主/备。
# 读 secrets.json 的 ai_fallback_* / ai_fallback2_*（env CASE_LIB_AI_FALLBACK*
# 优先）。没配 = 链短一级，行为同旧版。
AI_FB_BASE = (_cfg("CASE_LIB_AI_FALLBACK_BASE", "ai_fallback_base", "") or "").rstrip("/")
AI_FB_KEY = _cfg("CASE_LIB_AI_FALLBACK_KEY", "ai_fallback_key", "")
AI_FB_MODEL = _cfg("CASE_LIB_AI_FALLBACK_MODEL", "ai_fallback_model", "")
AI_FB2_BASE = (_cfg("CASE_LIB_AI_FALLBACK2_BASE", "ai_fallback2_base", "") or "").rstrip("/")
AI_FB2_KEY = _cfg("CASE_LIB_AI_FALLBACK2_KEY", "ai_fallback2_key", "")
AI_FB2_MODEL = _cfg("CASE_LIB_AI_FALLBACK2_MODEL", "ai_fallback2_model", "")
# 最近一次实际用的端点（llm() 成功后写）。草稿 note 必须记这个，
# 而不是记配置里的主模型 —— 降级发生时两者不是一回事（见 llm() 内注释）。
LAST_ENDPOINT = {"tag": "", "model": "", "base": ""}
# 线程局部副本：写稿链路并发调用 LLM 时，全局 LAST_ENDPOINT 会互相覆盖，
# 每篇稿要记「自己那次实际用的端点」。last_endpoint() 优先取本线程记录。
_LLM_TLS = threading.local()


def last_endpoint():
    """返回当前线程最近一次 llm() 实际用的端点（无则回退全局 LAST_ENDPOINT）。"""
    ep = getattr(_LLM_TLS, "endpoint", None)
    return dict(ep) if ep else dict(LAST_ENDPOINT)
# 🚨 **截断自动重试**（2026-10-10）。
# 推理模型把思考 token 也算进 max_tokens，核一条要烧 4000+（思考约 3600），
# 16000 仍偶发被吃光 —— `publbee`、`vectosolve` 都因此失败过，而同批里
# 知识面窄的条目一次就过，说明是**模型思考长度波动**、不是条目问题。
# 所以这属于「可重试失败」，不该让人手动重跑（实测重跑一次就好）。
AI_MAX_TOKENS = int(os.environ.get("CASE_LIB_AI_MAX_TOKENS") or 16000)
LLM_TRUNCATE_RETRIES = 2
LLM_TRUNCATE_STEP = 4000
# 🚨 2026-12-18 实测：Sage-A1.5 偶发「空白洪泛」——正常写了 JSON 开头后
#    突然连吐几千个空格/制表符直到吃满 max_tokens（finish_reason=length）。
#    单节 max_tokens=3000 时一次空转 45~52s，原逻辑还按「思考太长」把预算
#    加到 7000 重试，但 reasoning_tokens=0、根本不是预算不够。判据：被截断的
#    正文里空白字符占比 ≥ 此阈值即视为退化，保持原预算立即重试（不加 4000）。
LLM_DEGENERATE_WS_RATIO = 0.5


def _parse_extra_map(raw):
    """解析「按模型名给额外请求参数」的配置（JSON 对象）。

    形状：{"Sage-A1.5-1124": {"chat_template_kwargs": {"enable_thinking": false}}}

    为什么需要它：有些端点（书生·端砚 Sage-A1.5-1124 / Sage-A1.5）默认**一直思考**，
    max_tokens 全被 reasoning 吃光、content 永远为空 —— 2000 token 烧完
    仍然没正文，16000 也只是更久地空转。唯一解是在请求体里关思考，
    而这不是 OpenAI 标准字段，只能按模型透传。
    按**模型名**而不是按端点位置索引：降级到别的模型时自动不带这些参数，
    不会拿着 Sage 的私有字段去敲智谱（那会 400）。
    解析失败只告警、不抛 —— 配置写错不该让整批核验停下来。
    """
    if not raw:
        return {}
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except Exception as e:                                  # noqa: BLE001
        print("[!] ai_extra 不是合法 JSON，已忽略：%s" % e)
        return {}
    if not isinstance(obj, dict):
        print("[!] ai_extra 必须是 {模型名: {参数}} 形式的对象，已忽略")
        return {}
    return {k: v for k, v in obj.items() if isinstance(v, dict)}


AI_EXTRA_MAP = _parse_extra_map(_cfg("CASE_LIB_AI_EXTRA", "ai_extra", ""))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _direct_opener():
    """一个绕开系统代理的 opener，只给免鉴权端点用（stdlib，零依赖）。"""
    if not hasattr(_direct_opener, "_cached"):
        _direct_opener._cached = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _direct_opener._cached

GATE_KEYS = [g["key"] for g in VR.GATES]
MUST_KEYS = [m["key"] for m in VR.MUSTS]
BONUS_KEYS = [b["key"] for b in VR.BONUS]


def configure(api_key=None, base=None, model=None):
    """运行期改 LLM 配置（后台 GUI 保存的 key 在 server 进程里生效就靠它）。

    ⚠ **判据是 `is not None`，不是真值** —— 空串必须能真清空key。
    免key 端点（opencode.ai/zen 的space-bunny-free）只认「空 Bearer」，
    而 `if api_key:` 会把 `""` 当falsy 跳过赋值 ⇒ 旧的付费 key 被沿用下来
    ⇒ 拿 DeepSeek 的 key 去调免 key 端点，必401 Invalid API key。
    2026-10-04 切换模型时踩到：后台把 key 清成空串，configure 却不生效。
    """
    global AI_KEY, AI_BASE, AI_MODEL
    if api_key is not None:
        AI_KEY = api_key
    if base is not None:
        AI_BASE = base.rstrip("/")
    if model is not None:
        AI_MODEL = model


def is_no_key_endpoint(base=None):
    """这个 base 是不是免 key 端点（不需要 API key）。

    后台/CLI 判断「能不能跑」的统一口径 —— 免 key 端点没有 key 也能调，
    用 `if notkey` 卡门会把它们全挡在门外。
    """
    b = (base or AI_BASE or "")
    return any(h in b for h in AI_BASE_NO_PROXY)


def ai_ready(key=None, base=None):
    """LLM 是否处于可调用状态：有 key，或者 base 走免 key 端点。"""
    k = AI_KEY if key is None else key
    b = AI_BASE if base is None else base
    return bool(k) or is_no_key_endpoint(b)


class AdminError(Exception):
    """连不上后台 / 登录失败 / 存草稿被拒。CLI 里转成非零退出，服务端里当任务错误。"""


# ---------------------------------------------------------------------------
# 纯函数：挑候选、算卡点、组搜索词（可离线单测）
# ---------------------------------------------------------------------------
def triage_index():
    """建一份初筛用的索引（已发布案例 / 候选池 / 草稿）。

    两处用它：排序（哪条先核）、跳过（草稿已判定可发布的别再核）。
    读不到某份数据不致命 —— 索引缺一份顶多少一条去重线索，不该让流水线起不来。
    """
    out = {}
    for name in ("cases", "candidates", "inbox", "verifications"):
        try:
            out[name] = load_json(name)
        except Exception:
            out[name] = {} if name == "verifications" else []
    return TR.build_index(out)


def _priority(c):
    """人工显式标的优先级。0 = 人已经写了「这条最重要」。"""
    b = c.get("blocking") or ""
    return 0 if ("第一" in b or "高优先级" in b) else 1


def pick_candidates(cands, limit=None, ids=None, include_small=False,
                    index=None, skip_ready=True, include_held=False):
    """从候选池挑出值得核实的条目。

    自动跳过：占位条目（名字带（ 的观察/待发现）、headline 还是「未获取」的、
    标了「体量太小」的（除非 include_small）、**人工挂起的**（除非 include_held）、
    以及**初筛判定材料已齐的**
    （那种条目缺的是人点发布，不是 AI 核实 —— 核它等于重复花钱）。

    ⚠ include_held 只应出现在「人明确点名要重核」的场合。挂起是作者写下的
    「这条不推进」，让批量任务默默把它捡回来，等于机器替人撤销决定。
    --id 显式点名不受挂起影响（人点名本身就是最新决定）。

    排序（2026-09-20 改）：
      1. 人显式标的「高优先级复核」置顶 —— 机器分不许覆盖人的判断；
      2. 其余按初筛分（triage）降序 —— 分数高的先核。

    改之前是「按 blocking 文本粗分三档 + 原始顺序」，等于按录入顺序核：
    采到什么就先核什么，队列里最值得核的那条可能永远排在最后。
    """
    if ids:
        want = [i.strip() for i in ids if i.strip()]
        return [c for c in cands if c.get("id") in want]

    index = index if index is not None else TR.Index()
    pool = []
    for c in cands:
        name = c.get("name") or ""
        head = (c.get("metrics") or {}).get("headline") or ""
        blocking = c.get("blocking") or ""
        if name.startswith("（"):                 # （待发现）（方法论）（基准线）…
            continue
        # HN 证据通道的候选可能仍带「未获取」占位（历史线索），但它已有
        # 可回源证据，不该被这条「占位条目」规则挡在预核门外（PRD #166）。
        if "未获取" in head and not c.get("hn_evidence"):
            continue
        if not include_small and "体量太小" in blocking:
            continue
        if not include_held and TR.is_held(c):
            continue
        r = TR.score_record(c, "candidate", index)
        if skip_ready and r["grade"] == "ready":
            continue
        pool.append((c, r))

    pool.sort(key=lambda pair: (_priority(pair[0]), -pair[1]["score"],
                                pair[0].get("id") or ""))
    out = [c for c, _ in pool]
    return out[:limit] if limit else out


def current_blockers(draft):
    """把规则引擎的判定翻译成「卡在哪」清单。

    返回 (kind, key, label) 三元组列表：key 给人快速扫（--plan 里紧凑打印），
    label 给 LLM（它需要完整语义才能判断这条卡点怎么补）。
    """
    r = VR.evaluate(draft or VR.blank())
    out = [("gate", g["key"], g["label"]) for g in r["gates_failed"]]
    out += [("must", m["key"], m["label"]) if isinstance(m, dict)
            else ("must", str(m), str(m)) for m in r["missing"]]
    return out, r


def build_queries(cand):
    """给一条候选生成检索词。头两条找官网/定价，后两条找收入披露。"""
    name = cand.get("name_en") or cand.get("name") or ""
    head = (cand.get("metrics") or {}).get("headline") or ""
    qs = [
        "%s official site pricing" % name,
        '"%s" MRR ARR revenue founder' % name,
    ]
    if "TrustMRR" in head or "trustmrr" in (cand.get("note") or ""):
        qs.append("TrustMRR %s" % name)
    if cand.get("one_liner"):
        qs.append('"%s" %s' % (name, cand["one_liner"][:40]))
    seen, out = set(), []
    for q in qs:
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out[:4]


# 与「核实一个软件生意」无关的来源域名 —— 直接丢掉，不写进 sources。
#
# 两类真实污染（都在这条流水线上实际发生过）：
#   1) 产品名恰好是常见英文词时，AI 会去查词典：
#      eloquent 那次拿回来的全是 dictionary.cambridge.org / iciba.com 的词条释义。
#   2) 中文二手转述里夹带的音乐 / 影视平台（music.163.com / y.qq.com）。
# 这类来源一旦进了 sources，会拉高「来源条数」、干扰一手来源判定，
# 让一条本该被否的条目看起来「有多个来源互相印证」。
SOURCE_DENY = (
    # 词典 / 翻译
    "dictionary.cambridge.org", "dictionary.com", "merriam-webster.com",
    "collinsdictionary.com", "thefreedictionary.com", "vocabulary.com",
    "wordreference.com", "oxfordlearnersdictionaries.com", "ldoceonline.com",
    "iciba.com", "dict.youdao.com", "youdao.com", "fanyi.baidu.com",
    "linguee.com", "bab.la", "deepl.com", "translate.google.com",
    # 音乐 / 影视
    "music.163.com", "y.qq.com", "kugou.com", "kuwo.cn", "xiami.com",
    "spotify.com", "music.apple.com", "bilibili.com", "douyin.com",
    "iqiyi.com", "youku.com", "v.qq.com", "netflix.com",
    # 电商 / 软件下载站
    "amazon.com", "ebay.com", "taobao.com", "tmall.com", "jd.com",
    "softonic.com", "download.com", "cnet.com",
    # 中文问答 / 题库 / 作业帮 —— 2026-09-24 le19emetrou 那轮实测：cn.bing.com
    # 查不到小众外文站时会吐「无结果兜底模块」，一次塞进 5 个这类页，
    # 且 irrelevant_sources_dropped 仍为 0（当时没进名单）。
    "baidu.com", "sogou.com", "so.com", "zybang.com", "koolearn.com",
    "jyeoo.com", "21cnjy.com", "xuexi.la", "360doc.com", "doc88.com",
    "docin.com", "iteslj.org",
    # 中文二手 / 转载站（2026-09-24 第二轮）：同上，cn.bing 查不到时会吐聚合页。
    # 实测 mort 那轮 5 个名额有 3 个给了 uuyc.163.com 与 blog.gitcode.com，
    # stealth-company 那轮混进 zhihu.com/explore。
    # 项目原则是「一手证据 > 二手转述」——拿不到一手宁可让 AI 说「无法核实」，
    # 也不能用中文转载站的转述冒充证据。
    "zhihu.com", "csdn.net", "gitcode.com", "jianshu.com", "juejin.cn",
    "cnblogs.com", "oschina.net", "51cto.com", "163.com", "sina.com.cn",
    "ai-bot.cn", "mcpworld.com",
)


def source_host(url):
    """取 URL 的主机名（去掉 www.）。取不到返回空串。"""
    m = re.match(r"https?://([^/\s]+)", (url or "").strip())
    if not m:
        return ""
    host = m.group(1).lower()
    if host.startswith("www."):
        host = host[4:]
    return host.split(":")[0]


def is_irrelevant_source(url):
    """这个来源域名是否与核实案例无关（词典 / 音乐 / 电商…）。"""
    host = source_host(url)
    if not host:
        return False
    return any(host == d or host.endswith("." + d) for d in SOURCE_DENY)


def domains_of(sources):
    out = set()
    for s in sources or []:
        m = re.match(r"https?://([^/]+)", s.get("url") or "")
        if m:
            out.add(m.group(1).lower().replace("www.", ""))
    return out


def map_ai_to_draft(cand, ai, publish_mode, model_name="", ep_tag=""):
    """把 AI 的回答映射成服务端认的草稿。

    每一个勾都要求有结构性证据，不裸信 AI 的布尔值：
    - 门槛三态：只有 AI 明确说 no 才记进 gates_denied；拿不准不判死。
      反证是否构成否决由 verify_rules 定：**一道成立就进库**，反证降级成提醒
    - 有无一手来源不再阻塞（由 verify_rules 从来源构成算成「待人工复核」提醒）
    - bonus 各项：与来源构成、修正表对得上
    - human_read：**任何模式都不勾**。它不拦发布，但案例上会把它和时间戳一起
      存下来当「有没有人核过」的凭据，AI 代勾就是伪造记录
    """
    # 先过滤掉词典 / 音乐这类无关来源，再取前 6 条。
    # 顺序很重要：如果先截断再过滤，被丢掉的垃圾会白占名额。
    sources = []
    irrelevant_dropped = 0
    for s in (ai.get("sources") or []):
        url = str(s.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            continue
        if is_irrelevant_source(url):
            irrelevant_dropped += 1
            continue
        kind = s.get("kind") if s.get("kind") in (
            "stripe", "official", "press", "review", "founder", "secondary",
            "aggregator", "homepage") else "press"
        sources.append({"label": str(s.get("label") or "")[:80],
                        "url": url, "kind": kind})
        if len(sources) >= 6:
            break

    kinds = {s["kind"] for s in sources}
    has_primary = bool(kinds & {"stripe", "official"})

    # 门槛三态：yes → 通过；"no" → 明确反证（写进 gates_denied）；
    # unknown / 没答 / 越界值 → 一律不算被否，留给人复核。
    #
    # 关键：布尔 False 不当作 "no"。老提示词教过模型「不确定就 false」，
    # 那个 False 携带的是「拿不准」而不是「已证伪」——当反证处理就等于
    # 把这次修好的批量误杀原封不动放回来。真有反证时应按提示词答字符串 "no"。
    gates = []
    denied = []
    for k in GATE_KEYS:
        gv = ai.get(k)
        s = gv.strip().lower() if isinstance(gv, str) else ""
        if gv is True or s == "yes":
            gates.append(k)
        elif s == "no":
            denied.append(k)

    musts = []
    caliber = ai.get("caliber") if ai.get("caliber") in VR.CALIBER_KEYS else ""
    if caliber:
        musts.append("caliber_decided")
        if ai.get("caliber_consistent") is True:
            musts.append("caliber_consistent")
    # human_read **任何模式都不由 AI 勾**。它是「有没有人核过」的唯一凭据，
    # 而案例上会连时间戳一起存下来（见 server.py 的 apply_human_read）——
    # AI 代勾等于伪造一条人工核读记录。2026-09-17 之前 publish_mode 会代勾，
    # 那是因为它拦发布、不勾就发不出去；现在它不拦了，代勾就只剩「造假」一个效果。
    #
    # 已经勾上的必填项，AI 这一轮不许抹掉。一个勾代表「有人断言过这件事」——
    # AI 某轮答 False 只是它**那次**没核到（十有八九是支付侧页面没抓下来），
    # 不等于之前那个断言错了。静默删掉会让候选在「已齐」与「被卡住」之间来回跳：
    # 实测过，草稿里已有 caliber_consistent 的候选重跑一遍 AI 就变回「还差 1 项」。
    # AI 观点变化记录在 caliber_reason / caliber_consistent_ai 里给人看，而不是靠删勾。
    musts = set(musts) | {k for k in (cand.get("_old_musts") or []) if k in MUST_KEYS}
    musts = [k for k in MUST_KEYS if k in musts]      # 按规则表顺序，结果稳定

    # 等级由来源构成推导（结构说话），AI 只在拿不准时兜底；
    # AI 说 stripe 但来源里根本没有 stripe → 降回 partial
    if has_primary and "stripe" in kinds:
        verification = "stripe"
    elif "official" in kinds:
        verification = "official"
    else:
        verification = (ai.get("verification")
                        if ai.get("verification") in VR.VERIFICATION_KEYS else "partial")
    if verification == "stripe" and "stripe" not in kinds:
        verification = "partial"

    # HN 证据通道：等级以人工登记的证据为准。AI 这轮没抓到官方页，
    # 不代表那条证据不存在 —— 让它把 official 洗成 partial 等于
    # 「用一次抓取失败否定一次人工回源」。允许 AI 因**发现反证**而降级
    # （比登记值弱），但不允许它在没有新证据时升级。
    if str(cand.get("harvest_source") or "") == "hn_evidence":
        registered = str((cand.get("hn_evidence") or {}).get("verification") or "")
        if (registered in VR.VERIFICATION_KEYS
                and VR.LEVEL_RANK.get(verification, 0) > VR.LEVEL_RANK.get(registered, 0)):
            verification = registered

    corrections = []
    for x in (ai.get("corrections") or [])[:4]:
        if str(x.get("claim") or "").strip():
            corrections.append({
                "claim": str(x.get("claim"))[:200],
                "truth": str(x.get("truth") or "")[:200],
                "source": str(x.get("source") or "")[:300],
            })

    bonus = ai.get("bonus") or {}
    hits = []
    if bonus.get("founder_disclosure") and (kinds & {"official", "founder", "stripe"}):
        hits.append("founder_disclosure")
    if bonus.get("pricing_confirmed") and "official" in kinds:
        hits.append("pricing_confirmed")
    if bonus.get("replicable_low"):
        hits.append("replicable_low")
    if bonus.get("secondary_corroborated") and len(domains_of(sources)) >= 2:
        hits.append("secondary_corroborated")
    if corrections:
        hits.append("corrections_found")
    if len(cand.get("playbook") or []) >= 3:
        hits.append("solo_playbook")
    hits = [h for h in hits if h in BONUS_KEYS]

    conf = ai.get("confidence", 0)
    # note 必须记**实际用的端点**：降级（主端点限流→备2）时判定质量明显更弱，
    # 但如果不记下来，事后只能靠 caliber_reason 是不是英文去反推（2026-11-03
    # 就是这么找出 5 条降级草稿的）。端点标签非「主」就标出来。
    _ep = "·%s端点" % ep_tag if ep_tag and ep_tag != "主" else ""
    note = "AI 自动核实（%s%s，%s，置信度 %.0f%%）" % (
        model_name or AI_MODEL, _ep,
        datetime.now().strftime("%Y-%m-%d %H:%M"), conf * 100)
    if irrelevant_dropped:
        note += "；已剔除 %d 条无关来源（词典/音乐/电商等，不计入来源数）" % irrelevant_dropped
    if ai.get("summary"):
        note += "。" + str(ai["summary"])[:160]

    return {
        "gates": gates,
        # AI 明确说「不是」的那些门槛。拿不准的既不进 gates 也不进这里
        "gates_denied": denied,
        "musts": musts,
        "bonus": hits,
        "caliber": caliber,
        # AI 对口径的判断理由 —— 以前直接丢掉，于是后台只剩「还差 N 项必填」，
        # 看不出它是「没找到证据」还是「找到了反证」。这两件事的处理方式完全不同，
        # 所以必须存下来给人看（界面在口径下拉框下面显示）。
        "caliber_reason": str(ai.get("caliber_reason") or "")[:1200],
        # AI 这一轮对「口径与数字一致」的原始回答（True / False / None）。
        # 勾是粘的（见上面的 musts 合并逻辑），所以 AI 观点翻转只体现在这里：
        # caliber_consistent 留着勾、caliber_consistent_ai=False 就是「它这次不同意」。
        "caliber_consistent_ai": (ai.get("caliber_consistent")
                                  if isinstance(ai.get("caliber_consistent"), bool)
                                  else None),
        "verification": verification,
        "source_kinds": sorted(kinds),
        "sources": sources,
        # 被域名黑名单挡掉的来源条数，供后台/测试观察
        "irrelevant_sources_dropped": irrelevant_dropped,
        "corrections": corrections,
        "note": note,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def extract_json(text):
    """从 LLM 回答里抠出第一个完整 JSON 对象（容忍 ```json 围栏与废话）。"""
    text = re.sub(r"```(?:json)?", "", text or "")
    start = text.find("{")
    if start < 0:
        raise ValueError("回答里没有 JSON")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("JSON 没闭合")


# ---------------------------------------------------------------------------
# 网络：抓页面 / 搜索（Bing 优先，国内可达；DDG 兜底）
# ---------------------------------------------------------------------------
def http_get(url, timeout=15, max_bytes=300000, proxy=None):
    """GET 一个 URL 返回文本。`proxy` 只给个别通道用（需要单独指定出口时）。

    默认走 urllib 的默认 opener，也就是吃环境里的 HTTPS_PROXY；传 proxy 时
    换成只带这一个代理的 opener，不影响其它请求。
    """
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
        "Accept-Encoding": "identity",
    })
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        r = opener.open(req, timeout=timeout)
    else:
        r = urllib.request.urlopen(req, timeout=timeout)
    with r:
        return r.read(max_bytes).decode("utf-8", "replace")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data)


def strip_html(page):
    p = _Text()
    try:
        p.feed(page)
    except Exception:
        pass
    text = re.sub(r"[ \t]+", " ", "".join(p.parts))
    return re.sub(r"\n{2,}", "\n", text).strip()


HN_ALGOLIA_SEARCH = "https://hn.algolia.com/api/v1/search"


def search_hn_algolia(q, n=5):
    """HN Algolia 讨论检索（免 key、无 Cloudflare）。

    返回该产品的 HN 讨论页（news.ycombinator.com/item?id=<objectID>），
    外加帖子指向的外部链接（多半是产品官网）。评论区是「真话」来源，
    比标题可信得多；外部链接则能更快定位官网。

    边界：Algolia 只索引 HN 内容，**查不到产品官网以外的通用页面**，
    所以它替代不了 cn.bing —— 这里只当补充证据源，排在所有通用搜索之前；
    无讨论时返回空，不阻塞 bing/ddg 兜底。
    """
    try:
        raw = http_get("%s?query=%s&tags=story&hitsPerPage=%d"
                       % (HN_ALGOLIA_SEARCH, urllib.parse.quote(q), n), timeout=12)
        data = json.loads(raw)
    except Exception:                                     # noqa: BLE001
        return []
    out = []
    for h in (data.get("hits") or []):
        oid = h.get("objectID")
        if oid:
            item = "https://news.ycombinator.com/item?id=%s" % oid
            if item not in out:
                out.append(item)
        ext = (h.get("url") or "").strip()
        if ext.startswith("http") and ext not in out:
            out.append(ext)
    return out


# cn.bing 兜底开关（默认关）。核验链路的通用搜索现在只剩 DuckDuckGo 一路，
# 它被限流或改版时 Bing 是临时替补，所以留这个开关而不是直接删掉。
ALLOW_BING = os.environ.get("CASE_LIB_ALLOW_BING") == "1"


def search_bing(q):
    page = http_get("https://cn.bing.com/search?q=%s&count=15" % urllib.parse.quote(q),
                    timeout=12)
    out = []
    for m in re.finditer(r'<h2[^>]*><a[^>]+href="(http[^"]+)"', page):
        u = html_mod.unescape(m.group(1))
        if "bing.com" in u or "microsoft" in u.lower():
            continue
        out.append(u)
    return out


def search_ddg(q):
    page = http_get("https://html.duckduckgo.com/html/?q=%s" % urllib.parse.quote(q),
                    timeout=12)
    out = []
    for m in re.finditer(r'uddg=([^&"]+)', page):
        u = urllib.parse.unquote(m.group(1))
        if u.startswith("http") and u not in out:
            out.append(u)
    return out


def search(q, per_query=6):
    """返回去重后的 URL 列表。HN Algolia 当补充证据源排最前。

    顺序（2026-10-29 改）：HN Algolia → DuckDuckGo → cn.bing（默认关闭）。

    为什么不再是「HN → Google CSE → DDG」：CSE 这条通道已于 2026-10-29
    按要求整条移除 —— 它需要 Google Cloud 项目结算 + 给 key 单独授权，
    实测该 key 打 `/customsearch/v1` 返回 403「This project does not have
    the access to Custom Search JSON API」，即使 API 在项目里显示 Enabled
    （key 的 API 限制没放开同样报这句）。留下来的 `search_google` 只能是
    一条永远返回空列表的死路，不如删掉 —— 保留它会让「搜不到」和「通道坏
    了」长得一模一样。

    为什么要保留 DDG：CSE 走了以后它是唯一的通用搜索，虽然对这批小众海外
    SaaS 召回一般，但免 key、免注册，至少不会因为账户问题整体失效。

    cn.bing 仍然是负收益（查 `gtm.help` 回来知乎/MC 百科/搜狐，查
    `AEO Checker` 回来百度百科「AEO 认证」+ 海关总署），所以默认不调用，
    临时要用设 `CASE_LIB_ALLOW_BING=1`。

    HN 最多贡献 3 条，给后面的通用搜索留名额 —— 它查不到官网。
    """
    urls = []
    backends = [(search_hn_algolia, 3), (search_ddg, per_query)]
    if ALLOW_BING:
        backends.append((search_bing, per_query))
    for fn, cap in backends:
        try:
            urls += fn(q)[:cap]
        except Exception:                                     # noqa: BLE001
            pass
        if len(urls) >= per_query:
            break
    seen, out = set(), []
    for u in urls:
        key = u.split("#")[0]
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out[:per_query]


# 正文少于这个字数就当作「没抓到正文」——多为纯 SPA 的空壳。
MIN_TEXT = 200

# 纯 SPA 的官网，正文全在 JS 里，strip_html 得到接近 0 字 —— 于是一个真实存在的
# 官网在 AI 眼里等于不存在（实测 stan.store：HTTP 200 但只有 2913 字节的 Vue 壳，
# 去标签后 0 字）。meta 与 <title> 是服务端渲染的：不含收入数字，但能说明
# 「这家是做什么的」，比空手强。_Text.SKIP 里有 "head"，所以这些标签本来就进不了
# strip_html 的结果，必须单独抠。
META_WANT = ("og:title", "og:description", "twitter:title", "twitter:description",
             "description", "og:site_name")
META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.I)
META_ATTR_RE = re.compile(r'([a-zA-Z][a-zA-Z:._-]*)\s*=\s*"([^"]*)"')


def page_meta(html_text):
    """从 <meta> / <title> 里抠页面摘要（服务端渲染的那部分）。"""
    out = []
    for m in META_TAG_RE.finditer(html_text or ""):
        attrs = {k.lower(): v for k, v in META_ATTR_RE.findall(m.group(0))}
        # 有的站点把 name 写成 ame（stan.store 就是这样），兜一下
        key = (attrs.get("property") or attrs.get("name")
               or attrs.get("ame") or "").lower()
        val = html_mod.unescape((attrs.get("content") or "").strip())
        if key in META_WANT and val and val not in out:
            out.append(val)
    t = re.search(r"<title[^>]*>(.*?)</title>", html_text or "", re.S | re.I)
    if t:
        val = html_mod.unescape(re.sub(r"\s+", " ", t.group(1))).strip()
        if val and val not in out:
            out.append(val)
    return out[:6]


def _jsonld_blocks(html_text, per_block=1200, max_blocks=3):
    """抠出页面里的 JSON-LD 结构化数据（<script type="application/ld+json">）。

    TrustMRR 的挂牌价就只写在这里（schema.org/Offer 的 price 字段）——
    挂牌横幅本身由客户端渲染，可见正文里没有。超出 per_block 的大块
    （@graph 整谱）只摘报价相关字段，防止截断把 price 挤掉。
    """
    out = []
    for m in re.finditer(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html_text or "", re.S | re.I):
        raw = html_mod.unescape(m.group(1)).strip()
        try:
            data = json.loads(raw)
        except Exception:
            continue
        s = json.dumps(data, ensure_ascii=False)
        if len(s) > per_block and '"price"' in s:
            pairs = re.findall(
                r'"(price|priceCurrency|availability|name|description|@type)"'
                r'\s*:\s*("(?:[^"\\]|\\.)*"|[\d.]+)', s)
            if pairs:
                s = "{" + ",".join('"%s":%s' % p for p in pairs[:40]) + "}"
        out.append(s[:per_block])
        if len(out) >= max_blocks:
            break
    return out


def fetch_text(url, cap=6000):
    """抓一个页面转纯文本；真的没东西可给时返回 None（流程继续）。

    正文几乎为空（纯 SPA）时回落到 meta 摘要，并**标明这段是 meta** ——
    让 AI 知道它的证据强度弱于正文，而不至于以为官网什么都没有。
    """
    try:
        raw = http_get(url)
    except Exception:
        return None
    text = strip_html(raw)
    if len(text) < MIN_TEXT:
        metas = page_meta(raw)
        if not metas:
            return None
        text = ("（本页正文由 JS 渲染，抓不到；以下为页面的 meta 摘要）\n"
                + "\n".join(metas))
    else:
        # 正文很长时也要带上 meta 摘要 + JSON-LD：有些关键数字**只**写在这两处，
        # 可见正文里反而没有。2026-09-24 search1api 实测：TrustMRR 的挂牌横幅
        # 由客户端渲染，"listed for sale at $50,000" 只存在于 meta description
        # 与 JSON-LD Offer 里；只看可见文本会把真挂牌价当成「误读」纠错掉。
        extra = page_meta(raw) + _jsonld_blocks(raw)
        if extra:
            body_cap = max(MIN_TEXT, cap - 1400)
            text = (text[:body_cap]
                    + "\n（以下为本页 meta 摘要 / JSON-LD 结构化数据，"
                      "可能含正文没有的挂牌价、报价等字段）\n"
                    + "\n".join(extra))
    return text[:cap]


# ---------------------------------------------------------------------------
# LLM（OpenAI 兼容 /chat/completions）
# ---------------------------------------------------------------------------
def llm(messages, temperature=0.2, max_tokens=None):
    """调一次模型。**截断了会自动加大预算重试**（见下方注释）。

    `max_tokens=None` 表示用默认 `AI_MAX_TOKENS`。
    另有自动降级：端点不可用 → 顺次切下一个端点（主 → 备1 → 备2）。
    「不可用」的三种情形（2026-10-29 扩）：
      · HTTP 429 限流 —— 不消耗截断重试次数；
      · HTTP 402/403 额度耗尽或权限被挡（魔粒用完、账户欠费）；
      · HTTP 5xx 或连不上（DNS/拒绝连接/TLS 失败）。
    **400/401 仍是硬错误**：请求形状不合法或 key 不对，换端点同样错，
    降级只会把配置问题藏起来。整条链都不可用才最终报错。
    没配备端点则行为同旧版。
    """
    # 端点表：主端点用全局 AI_*（--ai-* CLI 覆盖照常生效）；
    # 备端点与已登记端点同 base+model 时跳过（切过去等于没切）。
    eps = [{"base": AI_BASE, "key": AI_KEY, "model": AI_MODEL, "tag": "主",
            "extra": AI_EXTRA_MAP.get(AI_MODEL)}]
    for tag, b, k, m in (("备1", AI_FB_BASE, AI_FB_KEY, AI_FB_MODEL),
                         ("备2", AI_FB2_BASE, AI_FB2_KEY, AI_FB2_MODEL)):
        if not b:
            continue
        if any((b, m) == (e["base"], e["model"]) for e in eps):
            continue
        eps.append({"base": b, "key": k, "model": m, "tag": tag,
                    "extra": AI_EXTRA_MAP.get(m)})
    last_err = None
    budget = max_tokens or AI_MAX_TOKENS
    ei = 0
    truncates = 0
    while truncates <= LLM_TRUNCATE_RETRIES:
        ep = eps[ei]
        try:
            out = _llm_once(messages, temperature, budget,
                             ep["base"], ep["key"], ep["model"],
                             ep.get("extra"))
            # 🚨 记录**这次实际用的是哪个端点**。2026-11-03 实测踩坑：
            # 主端点限流后自动降级到备端点，但草稿 note 仍写主模型名 —— 于是
            # 降级模型判的草稿混进「主模型核的」堆里，事后无从分辨。
            # 谱系必须写进每一条草稿，降级不是小事：备端点的判断质量明显更弱。
            LAST_ENDPOINT["tag"] = ep["tag"]
            LAST_ENDPOINT["model"] = ep["model"]
            LAST_ENDPOINT["base"] = ep["base"]
            _LLM_TLS.endpoint = {"tag": ep["tag"], "model": ep["model"],
                                 "base": ep["base"]}
            return out
        except (_RateLimited, _QuotaBlocked, _EndpointDown) as e:
            last_err = e
            if ei + 1 >= len(eps):
                break
            ei += 1
            # 文案要把**原因**带出来：原来写死「限流(HTTP 429)」，
            # 402/5xx 也印成 429 会把人往错方向带（去查限流，实际是欠费）。
            print("   ⇄ %s端点不可用（%s），自动切下一级 %s：%s (%s)"
                  % (ep["tag"], type(e).__name__, eps[ei]["tag"],
                     eps[ei]["base"], eps[ei]["model"]))
            continue
        except _Truncated as e:
            last_err = e
            # 🚨 截断是**可重试**的失败，不该让人手动重跑（2026-10-10）。
            # 实测这条坑反复踩：`publbee`、`vectosolve` 两次都因
            # finish_reason=length 失败，而同一批次里知识面窄的条目
            # （augora-ai）一次就过 —— 说明是模型思考长度波动，不是条目问题。
            #
            # 为什么原来「调大 max_tokens」没根治：推理模型把**思考**
            # 也算进 max_tokens，16000 仍会被吃光。
            # 正确解法是让模型**别再想那么久**：显式要求
            # 直接输出 JSON 决策、压缩思考过程，而不是无限加预算。
            truncates += 1
            if truncates > LLM_TRUNCATE_RETRIES:
                break
            # 🚨 2026-12-18：空白洪泛退化不是预算不够，加预算只会让它继续
            #    空转更久；保持当前预算立即重试（见 LLM_DEGENERATE_WS_RATIO）。
            if getattr(e, "degenerate", False):
                print("   ↻ LLM 输出退化（空白占比 %.0f%%），保持预算 %d 重试"
                      % (getattr(e, "whitespace_ratio", 0.0) * 100, budget))
                continue
            # 🚨 2026-10-29 修：这里原来写 `AI_MAX_TOKENS + truncates * STEP`，
            # 把调用方传的 `max_tokens` 直接扔掉 —— `llm(max_tokens=900)`
            # （backfill_narrative）或 2200（draft_case_text）一旦截断，
            # 预算会跳到 20000，一次重试烧掉 20 倍的额度，还违背调用方
            # 「这一问只要一句话」的本意。改为在**当前预算**上加步长，
            # `max_tokens=None` 的老路径数值不变（16000 → 20000 → 24000）。
            grown = budget + LLM_TRUNCATE_STEP
            print("   ↻ LLM 输出被截断，自动加预算重试"
                  "（%d → %d）" % (budget, grown))
            budget = grown
    raise RuntimeError(str(last_err))


class _RateLimited(RuntimeError):
    """端点限流（HTTP 429），可降级到备端点（可重试）。"""


class _QuotaBlocked(RuntimeError):
    """端点额度/权限被挡（HTTP 402/403），可降级到备端点。

    🚨 2026-10-29 实测：魔搭魔粒耗尽、硅基流动余额不足都返回 402，
    原来这类错误直接抛 RuntimeError，整批中断 —— 后备端点配了也永远轮不到。
    """


class _EndpointDown(RuntimeError):
    """端点自身故障（HTTP 5xx / 连不上），可降级到备端点。"""


class _Truncated(RuntimeError):
    """内部信号：回答被 max_tokens 截断（可重试）。

    `degenerate=True` 表示内容主要是空白字符（空白洪泛退化），不是思考
    吃光预算；`llm()` 对这种情况保持预算重试，不按步长加预算。
    """

    def __init__(self, msg, degenerate=False, whitespace_ratio=0.0):
        super().__init__(msg)
        self.degenerate = bool(degenerate)
        self.whitespace_ratio = float(whitespace_ratio)


def _whitespace_ratio(text):
    if not text:
        return 0.0
    return sum(1 for c in text if c.isspace()) / float(len(text))


def _llm_once(messages, temperature, max_tokens,
              base=None, key=None, model=None, extra=None):
    base = base if base is not None else AI_BASE
    key = key if key is not None else AI_KEY
    model = model if model is not None else AI_MODEL
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        # 推理模型的思考 token 也计入 max_tokens——
        # 实测核一条要烧 4000+（其中思考约 3600），2000/8000 都会被截断，
        # 这里放宽到 AI_MAX_TOKENS；不够时llm() 会自动加重试预算。
        "max_tokens": max_tokens,
    }
    # 端点私有参数按模型名透传（见 _parse_extra_map 的注释）。
    # 放在标准字段之后合并：允许端点覆盖 temperature 等，但不允许它把
    # model/messages 改掉（那会让 LAST_ENDPOINT 记的谱系变成假话）。
    if extra:
        payload.update({k: v for k, v in extra.items()
                        if k not in ("model", "messages")})
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 # ⚠ key 为空时必须发「空 Bearer」（等号后什么都不给），
                 # 不能省略这个头、也不能填占位串：
                 #· 省略 Authorization → 端点等到超时才报错，难排查；
                 #   · 填 `Bearer free` / `Bearer sk-xxx` → 401 Invalid API key，
                 #     因为服务端会校验 key 是否真实存在。
                 # 空值才走「免鉴权/ 隐身模型」分支。
                 # 2026-10-01 实测：space-bunny-free 只有这样才能免 key 调通。
                 "Authorization": "Bearer " + (key or ""),
                 # ⚠ 必须带 UA：OpenCode Zen（Space Bunny）这类端点前面挂
                 # Cloudflare，urllib 默认 UA 会被 403「error code: 1010」拦掉
                 # —— 那是 WAF 拦截，不是 key 或参数问题，换真 key 也照样403。
                 # 2026-10-01 实测：加上浏览器 UA 后 403 → 401（=请求形状通了）。
                 "User-Agent": UA,
                 "Accept": "application/json"})
    # 免鉴权端点（opencode.ai/zen）走本机代理会超时/403，直接绕过。
    # 只对 LLM 请求生效，不动其他网络行为。
    opener = _direct_opener() if any(
        h in base for h in AI_BASE_NO_PROXY) else None
    # ⚠ OpenerDirector 的方法叫 .open()，没有 .urlopen() —— 两者接口不同，
    #   不能简单互换（写错会AttributeError）。
    try:
        if opener is not None:
            resp = opener.open(req, timeout=300)
        else:
            resp = urllib.request.urlopen(req, timeout=300)
    except urllib.error.HTTPError as e:
        # 只抛 "HTTP Error 400" 没法排障——服务端的 reason（模型名错、key 无效、
        # 参数不合法）都在响应体里，带出来写进任务日志。
        # ⚠ 401 在「空 Bearer」语境下含义不同：多半是「这个模型不支持免 key」，
        #    而非「key 填错了」——两者要分开报，否则会一直往换 key 的方向查。
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:                                    # noqa: BLE001
            pass
        # 🚨 429 = 限流（账号级/单模型动态限流），
        # 抛专用异常让 llm() 切备端点，别混进普通 RuntimeError。
        if e.code == 429:
            raise _RateLimited("LLM 端点限流 HTTP 429%s%s" % (
                ("：" + detail) if detail else "", "（%s）" % base)) from e
        # 🚨 2026-10-29 补：402/403 = 额度耗尽 / 权限被挡（魔粒耗尽、账户欠费
        # 余额不足都走这条），5xx = 端点自己挂了。这两类**换端点有可能好**，
        # 所以与限流一样要降级 —— 否则备端点配了也是摆设，整批白断一次。
        # ⚠ 400（参数不合法）和 401（key 错）**故意不降级**：那是请求形状或
        #   凭据问题，换端点只会把配置错误藏起来，必须原样炸出来。
        if e.code in (402, 403):
            raise _QuotaBlocked("LLM 端点额度/权限被挡 HTTP %s%s%s" % (
                e.code, ("：" + detail) if detail else "",
                "（%s）" % base)) from e
        if 500 <= e.code < 600:
            raise _EndpointDown("LLM 端点故障 HTTP %s%s%s" % (
                e.code, ("：" + detail) if detail else "",
                "（%s）" % base)) from e
        hint = ""
        if e.code == 401 and not key:
            hint = ("（当前是免 key 模式：这个模型不支持空 Bearer，"
                    "多半是「限时免费但锁客户端」或需要真 key，"
                    "换 --ai-model 试别的）")
        raise RuntimeError("LLM 接口 HTTP %s%s%s" % (
            e.code, ("：" + detail) if detail else "", hint)) from e
    except urllib.error.URLError as e:
        # 连不上（DNS / 拒绝连接 / TLS 握手失败）也属于「这个端点此刻不可用」，
        # 与 5xx 同类处理：降级。原因保留在消息里，别把排障线索丢了。
        raise _EndpointDown("LLM 端点连不上（%s）：%s"
                            % (base, e.reason)) from e
    with resp:
        data = json.loads(resp.read().decode("utf-8"))
    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    content = msg.get("content") or msg.get("reasoning_content") or ""
    if ch.get("finish_reason") == "length":
        ratio = _whitespace_ratio(content)
        if ratio >= LLM_DEGENERATE_WS_RATIO:
            raise _Truncated(
                "LLM 输出退化：空白占比 %.0f%%（重复空格/制表符吃满 max_tokens）"
                % (ratio * 100), degenerate=True, whitespace_ratio=ratio)
        raise _Truncated("LLM 回答被 max_tokens 截断（finish_reason=length）"
                         "——正文没输出完整 JSON")
    # 🚨 2026-11-03 实测：同一个模型名在不同入口的行为并不一致。
    # 浦语 `chat.intern-ai.org.cn` 的 intern-s2 把 JSON 放 content、
    # 思考放 reasoning_content；端砚 `discovery-api` 的 intern-s2 却把
    # **答案本身**写进 reasoning_content，content=None。
    # `_llm_once` 原来只读 content → 拿到 None，ping 显示「[OK] 响应：」
    # 后面空一串，看起来像通了其实是空壳，后面 extract_json 必然炸。
    # 所以 content 为空时回落到 reasoning_content；两者都空才算真空。
    return content


def ping_llm():
    """只验证「当前模型端点通不通」，不改任何数据、不烧核验额度。

    换模型前先跑这个：403/401/404 指向完全不同的问题，
    混在一起报「调用失败」会让人白排查半天。
    """
    if not ai_ready():
        print("[!] 没设 key。--ai-key 传，或设 CASE_LIB_AI_KEY 环境变量。")
        print("    （免 key 端点 %s 不需要 key，可直接 --ping）"
              % "opencode.ai/zen")
        return 2
    print("端点：%s\n模型：%s\n认证：%s\n"
          % (AI_BASE, AI_MODEL, "带 key" if AI_KEY else "免 key（空 Bearer）"))
    t0 = time.time()
    try:
        out = llm([{"role": "user",
                    "content": "只回这个 JSON，不要任何解释："
                               "{\"ok\":1,\"n\":\"<模型名>\"}"}],
                  temperature=0.0)
    except RuntimeError as e:
        msg = str(e)
        print("[X] 端点不通：%s" % msg)
        if "HTTP 403" in msg:
            print("    → 多半是 Cloudflare/WAF 拦 UA（不是 key 问题）。"
                  "确认请求带了浏览器 User-Agent。")
        elif "HTTP 401" in msg:
            if not AI_KEY:
                print("    → 当前是**免 key 模式**，这个模型不支持空 Bearer。"
                      "多半是「限时免费但锁客户端」或需真 key。")
                print("    → 换 --model 试别的。")
            else:
                print("    → key 无效/没这个订阅。检查 --ai-key。")
        elif "HTTP 404" in msg:
            print("    → base 或模型名写错。这个端点的模型名很挑，"
                  "先用 GET <base>/models 列出可用值。")
        elif "HTTP 400" in msg:
            print("    → 参数被拒。常见原因：模型不支持 response_format="
                  "{\"type\":\"json_object\"}（部分第三方端点不支持），"
                  "或 max_tokens 超出上限。")
        else:
            print("    → 看上面的原始报错。")
        return 1
    dt = time.time() - t0
    print("[OK] %.1fs 响应：%s" % (dt, (out or "")[:200].replace("\n", " ")))
    # 🚨 降级发生时，上面那行「模型：」印的是**配置里的主模型**，不是实际应答的
    # 那个 —— 2026-11-03 实测就靠这条才没把 Agents-A1 的回答当成 Sage 的。
    used = LAST_ENDPOINT.get("model") or AI_MODEL
    if used != AI_MODEL:
        print("[!] 注意：实际应答的是 **%s**（%s），不是配置里的 %s —— 主端点已降级。"
              % (used, LAST_ENDPOINT.get("tag"), AI_MODEL))
    if not (out or "").strip():
        print("[!] 但响应正文是空的：端点通了却没有内容。多半是模型把输出全放在"
              " reasoning_content 里或思考吃光了 max_tokens —— 加 ai_extra 关思考"
              "（chat_template_kwargs.enable_thinking=false），别只看 [OK] 就放行。")
        return 1
    print("\n可以直接用了：python scripts/ai_verify.py --triage --limit 5")
    return 0


SYSTEM_PROMPT = """你是「拆解海外」案例库的核实研究员。给你一条候选案例的资料、
它当前卡在哪，以及几段刚抓回来的网页原文（每段标注了来源 URL）。

铁律：
1. 只依据给的原文判断，原文里没有的不要脑补。
2. 三道门槛是三态：填 "yes"（原文有明确证据支持）、"no"（原文有明确反证，
   如已关站/已下架/明确不是付费生意）、"unknown"（原文没提或不足以判断）。
   拿不准就填 "unknown" —— 别填 false，也别为了让候选通过而凑一个 yes。
   "no" 是有分量的：三道里一道都没成立、却有明确反证时，这条会被判不进库。
3. 来源 URL 只能用原文段里出现的，禁止编造。
4. 收入口径是重点：分清 MRR / ARR / run-rate / 累计收入 / 年度收入 / 平台流水(GMV) /
   毛利 / 近30天流水。
   「累计收入被当年化」「平台流水被当收入」是这个库踩过的真实坑。
   非订阅制生意（买断/用量/一次性入账）的门面数字是 TrustMRR 直读的近 30 天
   已验证收入 —— 选 last_30d，不要硬套 MRR（它不是经常性收入）。
   「按自然年合计的已发生收入」（如「2025 全年 $1.03M」）选 annual：它既不是
   ARR（前瞻值）、也不是 lifetime（跨年累计）、更不是 run-rate（某月×12 的估计）。
5. 原文摘录太短、不足以支撑判断的项，一律 unknown 并在 evidence 里说明缺什么。
6. sources 里的 kind 按「这条来源**凭什么可信**」来填，不要按站点名气：
   stripe    = 支付网关侧的验证数据。**TrustMRR 的收入页就属于这一类** ——
               它的数字由 Stripe 等支付商 API 直读，不是编辑写的。
   official  = 公司自己的官网 / 定价页 / 官方公告
   founder   = 创始人在公开渠道的自述（帖子、访谈、Newsletter）
   press     = 媒体报道
   review    = 第三方评测 / 用户评价
   secondary = 二手转述（聚合站、搬运文、论坛转贴）
   这一项判错会直接改变核实等级与质量分，所以拿不准时选**更低**的那一档，
   并在 evidence 里写清为什么。
7. corrections 的 claim / truth 以及 metric_note **会原样印进发布正文**，是给读者看的。
   不许出现流水线内部词汇与字段名：「候选」「候选资料」「本次核实」「抓取原文」
   「入库时」，也不要写 headline / last_30d_revenue / price_point / monthly_timeline
   这类 key。说来源就说「TrustMRR 档案」，说数字就说「近 30 天收入 / 累计收入」。
   反例（2026-11-03 真实写出来的）：「近 30 天收入 $957（候选资料 headline 与
   last_30d_revenue 字段）」「早期入库时收入未公开」—— 读者看不懂在说什么。
   正例：「近 30 天收入 $957（据 TrustMRR 档案）」「早期收录时收入未公开」。

8. 收入数字是**抓取当天的快照**，不是现值（用户 2026-11-05 口径：「金额不准确，
   并且是动态的」）。所以：
   · 写数字时要把口径写清 —— MRR 就写「MRR」，滚动 30 天流水就写「近 30 天收入」，
     累计就写「累计收入」，**不许把三者互相折算**（月 ×12 ≠ 年收入；
     累计 ≠ 当期；滚动 30 天含一次性收入，不等于经常性收入）。
   · `caliber` 字段只能填枚举值（arr/mrr/run_rate/lifetime/annual/gmv/gross/last_30d），
     不许自造词；拿不准就填最保守的那个，并在 `caliber_reason` 里说明。
   · 正文里出现金额的地方，时点由生成器统一印（`数据时点` 行），
     **你不要自己编日期**；如果你认为抓取日期不可信，把它写进 `caliber_reason`
     或 corrections，而不是在正文里含糊说「最近」。

输出一个 JSON 对象（不要 markdown 围栏）：
{
 "still_alive": "yes|no|unknown", "still_alive_evidence": "str",
 "is_business": "yes|no|unknown", "is_business_evidence": "str",
 "solo_possible": "yes|no|unknown", "solo_possible_evidence": "str",
 "verification": "stripe|official|partial|founder|disputed",
 "caliber": "arr|mrr|run_rate|lifetime|annual|gmv|gross|last_30d|undisclosed",
 "caliber_reason": "str", "caliber_consistent": bool,
 "number": "写进库的那个数字，带 $ 与单位",
 "sources": [{"label":"str","url":"str","kind":"stripe|official|press|review|founder|secondary"}],
 "corrections": [{"claim":"别人的错误说法","truth":"实际是","source":"url"}],
 "bonus": {"founder_disclosure":bool,"pricing_confirmed":bool,
           "replicable_low":bool,"secondary_corroborated":bool},
 "summary": "一句话概括这个生意",
 "confidence": 0.0
}"""

USER_TMPL = """【候选资料】
%(cand)s

【当前卡点】
%(blockers)s

【网页原文摘录】
%(pages)s

请按系统提示的 JSON 结构输出。"""


# ---------------------------------------------------------------------------
# 后台 API（登录 → 存草稿 → 发布）
# ---------------------------------------------------------------------------
class Admin(object):
    """后台 API 客户端。

    两种用法：给 password 走登录（CLI）；给 cookie 直接带身份（server 自己
    跑流水线时自己铸 token，免得再把明文密码翻出来）。
    """

    def __init__(self, base, password=None, cookie=None):
        self.base = base.rstrip("/")
        if cookie:
            self.cookie = cookie
        else:
            self.cookie = self._login(password)

    def _login(self, password):
        body = json.dumps({"password": password}).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/api/login", data=body,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                r.read()
                setc = r.headers.get("Set-Cookie", "")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read().decode("utf-8")).get("error", "")
            except Exception:
                pass
            raise AdminError("登录失败（%s）%s" % (e.code, detail))
        except urllib.error.URLError:
            raise AdminError("连不上后台 %s —— 先启动 server.py" % self.base)
        m = re.search(r"case_admin=([^;]+)", setc)
        if not m:
            raise AdminError("后台没有下发登录 cookie")
        return "case_admin=" + m.group(1)

    def _req(self, method, path, payload=None):
        data = json.dumps(payload or {}).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json", "Cookie": self.cookie})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8")), r.status
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode("utf-8")), e.code
            except Exception:
                return {"error": "HTTP %s" % e.code}, e.code

    def get_draft(self, cid):
        d, st = self._req("GET", "/api/candidates/%s/verification" % urllib.parse.quote(cid))
        return (d or {}).get("draft") if st == 200 else None

    def put_draft(self, cid, draft):
        d, st = self._req("PUT", "/api/candidates/%s/verification" % urllib.parse.quote(cid), draft)
        if st != 200:
            raise AdminError("存草稿失败（%s）：%s" % (st, (d or {}).get("error")))
        return (d or {}).get("result") or {}

    def promote(self, cid):
        d, st = self._req("POST", "/api/candidates/%s/promote" % urllib.parse.quote(cid), {})
        return d, st


# ---------------------------------------------------------------------------
# 单条流水线
# ---------------------------------------------------------------------------
# 采集站挂牌页根地址（与 harvest.py 的 TRUSTMRR_SITE 同源，此处单独定义以免
# 为了一个常量去 import 整个采集脚本）。候选 id 即挂牌 slug。
TRUSTMRR_SITE = "https://trustmrr.com"

# TrustMRR 官方给 AI 用的**免 key** 端点（见 https://trustmrr.com/llms.txt）：
#   GET  /startup/{slug}.md     单个挂牌页的干净 Markdown（含挂牌价/倍数/逐日收入）
#   GET  /api/ai/discovery      25 条新入库 + 25 条增长最快，**每条带 website**
#   POST /api/mcp/discovery     MCP；其中 get_startup(slug) 要 OAuth，用不了
# llms.txt 明确要求「别爬渲染后的 HTML 拿全量市场数据」，所以 TrustMRR 侧一律
# 走上面这两个官方通道，不套无头浏览器。
TRUSTMRR_API = TRUSTMRR_SITE + "/api/ai"
TRUSTMRR_DISCOVERY_API = TRUSTMRR_SITE + "/api/ai/discovery"

# robots.txt 里公布的全站 sitemap（2026-09-24 实测 10,691 条 startup slug）。
# 这是「缺 trustmrr_slug 也能复核」的关键一环：/api/ai 两个端点只有 90 条且
# 轮换，旧候选一旦不在当轮就再也对不上号；sitemap 覆盖全站，能直接确认
# 「id / 名称归一后的 slug 到底存不存在」，不用一个个 404 试探。
TRUSTMRR_SITEMAP = TRUSTMRR_SITE + "/startup-sitemap.xml"

_DISCOVERY_CACHE = {"data": None}
_INDEX_CACHE = {"data": None}
_SITEMAP_CACHE = {"data": None}
# 并发预核时多条线程会同时首次填充这三个缓存：加锁避免并发重复拉取/互相覆盖
_CACHE_LOCK = threading.RLock()   # 可重入：trustmrr_index 持锁内还会调 trustmrr_discovery


def trustmrr_discovery(force=False):
    """拉 TrustMRR discovery 快照，返回 {slug: {name, website, ...}}。

    2026-09-24 实测：200 / 33KB，两个固定分组各 25 条，含 revenue(last30Days/
    mrr/total)、category、paymentProvider、website。**免 key、限次不分页**。

    两个用途：
      1. 给候选补网址 —— 候选池本来 0/28 带 URL，导致 known_urls 恒为空、
         每次退化成 cn.bing 搜索（小众外文站基本搜不到）；
      2. 当新案例发现源用。

    失败一律返回 {}（不抛），抓取流程照常继续。
    """
    if _DISCOVERY_CACHE["data"] is not None and not force:
        return _DISCOVERY_CACHE["data"]
    with _CACHE_LOCK:
        if _DISCOVERY_CACHE["data"] is not None and not force:
            return _DISCOVERY_CACHE["data"]
        out = {}
        try:
            raw = http_get(TRUSTMRR_DISCOVERY_API, timeout=20, max_bytes=400000)
            data = json.loads(raw)
        except Exception:
            _DISCOVERY_CACHE["data"] = out
            return out

        for group in ("recentlyAddedStartups", "fastestGrowingStartups"):
            for it in (data.get(group) or []):
                slug = (it.get("slug") or "").strip()
                if slug:
                    out[slug] = it
        _DISCOVERY_CACHE["data"] = out
        return out


# ---------------------------------------------------------------- slug 反查
#
# 「缺 trustmrr_slug 就不能复核了吗」——不是。slug 只是**TrustMRR 这一条通道**的
# 钥匙，而入库闸门要的是 source_kinds 非空（官网 official / 创始人 founder /
# 评测 review 都算数）。2026-09-24 voklit 实测：挂牌页已撤、slug 试了 4 个变体
# 全 404，只靠官网照样过闸入库（等级 official）。所以缺 slug 时有两条路：
#   ① 用官方公开索引反查 slug（下面这套），把 TrustMRR 一手证据找回来；
#   ② 反查不到就换其它一手来源复核，别因为「没有 slug」就整条放弃。
# 这里实现 ①；返回空则由调用方走 ②。


def trustmrr_sitemap_slugs(force=False):
    """官方 startup-sitemap.xml 里的**全量 slug 集合**（robots.txt 公布）。

    2026-09-24 实测：gzip 160KB / 6 秒，解压后 1.7MB、10,691 条。
    必须显式要 gzip —— http_get 发的是 `Accept-Encoding: identity`，同一个文件
    下发 1.7MB 时 120 秒都拉不完（实测截断），而压缩后 6 秒就完。

    失败一律返回空集合（不抛），反查流程照常退到下一层。
    """
    if _SITEMAP_CACHE["data"] is not None and not force:
        return _SITEMAP_CACHE["data"]
    with _CACHE_LOCK:
        if _SITEMAP_CACHE["data"] is not None and not force:
            return _SITEMAP_CACHE["data"]
        slugs = set()
        try:
            req = urllib.request.Request(TRUSTMRR_SITEMAP, headers={
                "User-Agent": UA,
                "Accept": "application/xml,text/xml,*/*;q=0.8",
                "Accept-Encoding": "gzip",
            })
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read(4 * 1024 * 1024)
            if raw[:2] == b"\x1f\x8b":                   # gzip 魔数
                raw = gzip.decompress(raw)
            text = raw.decode("utf-8", "replace")
            for loc in re.findall(r"<loc>([^<]+)</loc>", text):
                m = re.search(r"/startup/([^/<]+)", loc)
                if m:
                    slugs.add(m.group(1).strip().lower())
        except Exception:
            slugs = set()
        _SITEMAP_CACHE["data"] = slugs
        return slugs


def trustmrr_index(force=False):
    """汇总两个公开端点，返回 {slug: {name, website, ...}}（含 askingPrice/multiple）。

    /api/ai           → recentlyListedStartups(25) + bestDeals(25)
    /api/ai/discovery → recentlyAddedStartups(25) + fastestGrowingStartups(25)
    合起来约 90 个唯一 slug（重叠个位数），是「名称/官网 → slug」的匹配表。
    失败一律返回 {}（不抛）。
    """
    if _INDEX_CACHE["data"] is not None and not force:
        return _INDEX_CACHE["data"]
    with _CACHE_LOCK:
        if _INDEX_CACHE["data"] is not None and not force:
            return _INDEX_CACHE["data"]
        out = dict(trustmrr_discovery(force=force))
        try:
            data = json.loads(http_get(TRUSTMRR_API, timeout=30, max_bytes=400000))
            for key in ("recentlyListedStartups", "bestDeals"):
                for it in (data.get(key) or []):
                    slug = (it.get("slug") or "").strip()
                    if slug:
                        out.setdefault(slug, it)
        except Exception:
            pass
        _INDEX_CACHE["data"] = out
        return out


def _norm_key(s):
    """归一化名称用于比对：只留小写字母数字。"""
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _host_of(url):
    """取 URL 主机名（去 www.），非 http 开头返回空。"""
    u = (url or "").strip().lower()
    if not u.startswith("http"):
        return ""
    m = re.match(r"https?://([^/\s]+)", u)
    if not m:
        return ""
    host = m.group(1).split(":")[0]
    return host[4:] if host.startswith("www.") else host


def slug_guesses(cand):
    """从候选的 id / 名称推出可能的 slug，按可信度排序。"""
    out = []

    def add(s):
        s = re.sub(r"[^a-z0-9\-]+", "-", (s or "").lower())
        s = re.sub(r"-{2,}", "-", s).strip("-")
        if s and s not in out:
            out.append(s)

    cid = (cand.get("id") or "").strip()
    name = (cand.get("name_en") or cand.get("name") or "").strip()
    for base in (cid, name):
        add(base)
    for base in (cid, name):
        b = re.sub(r"[^a-z0-9\-]+", "-", (base or "").lower()).strip("-")
        # 「Private Venture（榜单条目 1）」这类榜单后缀：去掉尾部数字
        b2 = re.sub(r"-\d+$", "", b)
        if b2 and b2 != b:
            add(b2)
        # 产品名常见的域名后缀词，去掉再试一次（layzr-ai → layzr）
        for suf in ("-ai", "-app", "-io", "-com", "-hq", "-inc", "-llc"):
            if b2.endswith(suf):
                add(b2[: -len(suf)])
    return out


def trustmrr_md_title(slug, timeout=20):
    """抓挂牌页 .md 的 `# 标题`（买不到/抓不到返回空）。"""
    try:
        md = fetch_text("%s/startup/%s.md" % (TRUSTMRR_SITE, slug), cap=400)
    except Exception:
        return ""
    m = re.search(r"^#\s*(.+)$", md or "", re.M)
    return m.group(1).strip() if m else ""


def resolve_trustmrr_slug(cand, index=None, slugs=None, confirm=False):
    """反查候选对应的 TrustMRR slug。返回 (slug, how)；查不到返回 ("", "")。

    how 就是证据强度，从强到弱：
      "已登记"   —— 候选自己带 trustmrr_slug（最可靠）
      "来源页"   —— source_url 本身就是挂牌页
      "官网匹配" —— /api/ai 索引里同官网域名的条目（机器可判的强匹配）
      "官网子域" —— 索引里官网域名互为子域（www./app. 之类）
      "名称匹配" —— 索引里名称归一后完全相同
      "站点索引" —— sitemap（全站 1.07 万条）里存在同名 / 同 id 的 slug

    confirm=True 时**只对最弱的「站点索引」层做身份确认**（抓 .md 比对标题）：
    sitemap 只能证明「这个 slug 存在」，不能证明「就是同一个产品」。2026-09-24
    实测踩到过 —— 候选 `private-venture-1`（榜单条目，$1M 挂牌 / 卖家 david）
    按 id 命中同名 slug，抓回来却是另一个隐身挂牌（Stealth Company /
    Kostadin Ristovski / MRR $44.92 / 未挂牌），数字全对不上。喂错证据比没有
    证据更危险（AI 会「基于不完整证据做错误否定」），所以默认就确认一次。
    隐身挂牌的标题是占位符（Stealth Company），也会被确认挡掉 —— 这是对的，
    宁可退回「无果」让深核走官网，也不要塞一个身份不明的一手来源进去。
    """
    s = (cand.get("trustmrr_slug") or "").strip()
    if s:
        return s, "已登记"

    m = re.search(r"trustmrr\.com/startup/([\w.\-]+)", cand.get("source_url") or "")
    if m:
        return m.group(1), "来源页"

    if not (cand.get("id") or cand.get("name") or cand.get("name_en")):
        return "", ""

    idx = trustmrr_index() if index is None else index
    host = _host_of(cand.get("website"))
    if host and idx:
        for slug, it in idx.items():
            if _host_of(it.get("website")) == host:
                return slug, "官网匹配"
        for slug, it in idx.items():
            oh = _host_of(it.get("website"))
            if oh and (oh.endswith("." + host) or host.endswith("." + oh)):
                return slug, "官网子域"

    key = _norm_key(cand.get("name_en") or cand.get("name"))
    if key and idx:
        for slug, it in idx.items():
            if _norm_key(it.get("name")) == key:
                return slug, "名称匹配"

    known = trustmrr_sitemap_slugs() if slugs is None else slugs
    for g in slug_guesses(cand):
        if g not in known:
            continue
        if confirm:
            title = trustmrr_md_title(g)
            if not title or (_norm_key(title) != key
                             and _norm_key(title) != _norm_key(cand.get("name"))):
                continue
        return g, "站点索引"
    return "", ""


# ---------------------------------------------------------------- 无头浏览器
#
# 只用来对付 Cloudflare 挡住的站（Indie Hackers / Product Hunt 实测 403）
# 和纯 SPA。TrustMRR 侧不要用它 —— 官方 llms.txt 写了别爬渲染后的 HTML，
# 而且 .md 端点本来就比渲染结果全。
def _find_browser():
    for p in (os.environ.get("CASE_LIB_CHROME"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              "/usr/bin/google-chrome", "/usr/bin/chromium"):
        if p and os.path.exists(p):
            return p
    return None


def render_page(url, timeout=40, budget_ms=8000):
    """用本机无头 Chrome 渲染后返回纯文本；不可用/失败返回 None。

    2026-09-24 实测 `--headless --dump-dom` 能把客户端渲染的挂牌横幅渲出来
    （静态 HTML 里抓不到），代价是每页 5–8 秒，所以只在常规抓取拿不到东西时兜底。
    """
    exe = _find_browser()
    if not exe or not (url or "").startswith("http"):
        return None
    try:
        proc = subprocess.run(
            [exe, "--headless", "--disable-gpu", "--no-sandbox",
             "--disable-extensions", "--no-first-run",
             "--virtual-time-budget=%d" % budget_ms, "--dump-dom", url],
            capture_output=True, timeout=timeout)
    except Exception:
        return None
    html = (proc.stdout or b"").decode("utf-8", "replace")
    if len(html) < 500:
        return None
    text = strip_html(html)
    if len(text) < MIN_TEXT:
        metas = page_meta(html)
        if not metas:
            return None
        text = ("（本页由无头浏览器渲染后仍几乎无正文；以下为 meta 摘要）\n"
                + "\n".join(metas))
    return text[:6000]


def known_urls(cand):
    """候选自带的已知地址：官网、来源详情页。

    这条很关键 —— 搜索对「小众产品」经常完全无效。实测查 GojiberryAI，
    Bing 返回的是「无结果」兜底模块（一堆高校页面），因为该产品根本没被收录；
    但候选自己就带着 TrustMRR 详情页（3.4k 字正文）和官网，那才是最有价值的原文。

    顺序即优先级：详情页（带数字）在前，官网在后。
    """
    out = []

    def add(u):
        u = (u or "").strip()
        if u.startswith("http") and u not in out:
            out.append(u)

    cid = (cand.get("id") or "").strip()

    # 候选 id 若在 TrustMRR discovery 快照里（免 key，25 新入库 + 25 增长最快各一次请求），
    # 直接拿它自带的官网 —— 候选池本来 0/28 带 URL，这条用来补空。
    info = trustmrr_discovery().get(cid)
    if info:
        add(info.get("website"))

    add(cand.get("source_url"))
    # HN 证据通道（PRD #166）：人工回源登记的 evidence_url 是这条案例最可靠的
    # 一手地址，旧实现只认 source_url / website / sources ⇒ 11-14 实测 Linum 的
    # /about 页 HTTP 200 且正文可读，却因候选只带着抓不到的 field-notes 页被判
    # 「没抓到任何原文」而跳过预核。排在详情页之后、官网之前：它比官网更具体。
    add((cand.get("hn_evidence") or {}).get("evidence_url"))
    add(cand.get("website"))
    for s in (cand.get("sources") or []):
        if isinstance(s, dict):
            add(s.get("url"))

    # 兜底 1：缺 slug 时**反查**（2026-09-24 新增）。官方 sitemap 覆盖全站
    # 1.07 万条 slug，比「id 直拼了事」强：直拼在 livecrew-ai 那种 id≠slug
    # 的情况下必然 404，反查则能对上 layzr-ai → layzr 这类变形。
    # confirm=True：站点索引层只证明 slug 存在，不证明是同一产品（踩过
    # private-venture-1 的坑），所以抓一次 .md 核对标题才用。
    # 已有的 TrustMRR 链接不动，只在完全没有时才补 —— 不干扰人工登记的选择。
    if not any("trustmrr.com/startup/" in u for u in out):
        slug, _how = resolve_trustmrr_slug(cand, confirm=True)
        if slug:
            add("%s/startup/%s" % (TRUSTMRR_SITE, slug))

    # 兜底 2：反查不出来，就按候选 id 直拼一次（可能 404，404 时抓取层自然跳过）。
    if cid and not out:
        add("%s/startup/%s" % (TRUSTMRR_SITE, cid))

    # TrustMRR 挂牌页一律改成官方 .md：2026-09-24 实测它返回 13KB 干净 Markdown，
    # 比渲染后的 HTML 更全（挂牌价、倍数、逐日收入表都在），且 llms.txt 明确把
    # .md 定为 AI 入口、要求别爬渲染后的 HTML。.md 排在前，先占抓取名额。
    md, rest = [], []
    for u in out:
        m = re.match(r"^(https://trustmrr\.com/startup/[^?#\s]+?)(?:\.md)?/?$", u)
        if m:
            md.append(m.group(1) + ".md")
        rest.append(u)
    seen, merged = set(), []
    for u in md + rest:
        if u not in seen:
            seen.add(u)
            merged.append(u)
    return merged


def _fetch_workers():
    """抓取并发度（CASE_LIB_FETCH_WORKERS；1 = 逐页串行旧行为）。"""
    try:
        n = int(os.environ.get("CASE_LIB_FETCH_WORKERS") or 5)
    except (TypeError, ValueError):
        n = 5
    return max(1, min(n, 12))


def _map_ordered(fn, items, workers):
    """保序并发 map；workers<=1 或单条时走原串行路径（异常向外抛，同串行）。"""
    items = list(items)
    if workers <= 1 or len(items) <= 1:
        return [fn(x) for x in items]
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as ex:
        return list(ex.map(fn, items))


def _render_hedge_sec():
    """慢抓取时提前并行起渲染的延迟秒数（0=关闭对冲，退回先抓取后渲染）。"""
    try:
        return max(0.0, float(os.environ.get("CASE_LIB_RENDER_HEDGE_SEC") or 4.0))
    except (TypeError, ValueError):
        return 4.0


def _fetch_known_one(u):
    """抓一个已知地址：常规抓不到/正文过短 → 无头渲染兜底。

    返回 (text_or_None, 是否靠渲染拿到)。

    2026-12-19 提速（#351）：慢网下 `fetch_text` 常等 15–25s 才失败，之后才轮到
    无头渲染（又 20–40s）—— 实测 5 条预核里渲染占 216–276s。这里对渲染做**对冲**：
    抓取超过 `CASE_LIB_RENDER_HEDGE_SEC`（默认 4s）仍未返回就先并行起渲染；
    - 抓取最终成功且正文够长 → 丢弃渲染结果（与原判定一致）；
    - 抓取失败/过短 → 直接采用已在跑的渲染结果（省掉串行叠加）。
    结果判据与原逻辑完全一致（同一 `fetch_text` / `render_page` 返回）。
    """
    hedge = _render_hedge_sec()
    if hedge <= 0:
        text = fetch_text(u)
        used_render = False
        if text is None or len(text) < MIN_TEXT:
            text = render_page(u)
            if text:
                used_render = True
        return text, used_render

    box = {}
    done = threading.Event()
    fired = {"v": False}

    def _bg():
        fired["v"] = True
        try:
            box["text"] = render_page(u)
        except Exception:                                  # noqa: BLE001
            box["text"] = None
        finally:
            done.set()

    timer = threading.Timer(hedge, _bg)
    timer.daemon = True
    timer.start()
    try:
        text = fetch_text(u)
    finally:
        timer.cancel()
    if text is not None and len(text) >= MIN_TEXT:
        return text, False
    # 常规抓取拿不到东西（Cloudflare 403 / 纯 SPA）→ 无头 Chrome 兜底。
    # 对冲已起跑就等它；否则就地跑一次。
    if fired["v"]:
        done.wait()
        rtext = box.get("text")
    else:
        rtext = render_page(u)
    return rtext, bool(rtext)


def collect_pages(cand, max_pages=5, log=None):
    """抓原文：**先抓候选自带的已知地址，不够再用搜索补**。

    返回 (pages, used_urls)。顺序很重要 —— 先去拿已知的好料，避免搜索
    返回的垃圾把名额占满（历史上 eloquent 那次就是搜索把词典页塞满了）。

    这里就滤掉与「核实一个软件生意」无关的域名（词典/音乐/电商…）：
    黑名单以前只在 map_ai_to_draft 阶段生效，那时名额早被垃圾占了
    （实测 stan 那轮 5 个名额里 4 个给了音乐站与 baidu 问答）。
    候选自带的已知地址不过滤 —— 那是录入时的选择，有问题该暴露而不是静默丢弃。

    2026-12-19 提速（#351）：页与查询改为**保序分批并发**（`CASE_LIB_FETCH_WORKERS`
    默认 5，=1 原串行）。批大小 ≤ 剩余名额 ⇒ 抓取次数与串行一致；结果按原顺序
    追加 ⇒ pages / used_urls 与串行逐字相同（黄金对拍 `perf/ingest/guard_ingest.py`）。
    """
    def say(msg):
        (log or (lambda _m: None))(msg)

    pages, used_urls = [], []
    skipped = 0
    rendered = 0
    workers = _fetch_workers()

    # ---- 1) 已知地址：保序并发（官方 .md 与官网并行抓；孪生 HTML 仍等 .md 结果）----
    known = list(known_urls(cand))
    kset = set(known)
    outcomes = {}
    i = 0
    while i < len(known) and len(used_urls) < max_pages:
        slots = max_pages - len(used_urls)
        if workers > 1:
            window, j = [], i
            while j < len(known) and len(window) < slots:
                u = known[j]
                is_twin = (u + ".md") in kset
                if is_twin:
                    md = u + ".md"
                    # 官方 .md 已经抓到了就不抓孪生 HTML；md 结果还没出则等它先
                    if md not in used_urls and md in outcomes and u not in outcomes:
                        window.append(u)
                elif u not in outcomes and u not in window:
                    window.append(u)
                j += 1
            if window:
                res = _map_ordered(_fetch_known_one, window, workers)
                for u, r in zip(window, res):
                    outcomes[u] = r
        progressed = False
        while i < len(known) and len(used_urls) < max_pages:
            u = known[i]
            is_twin = (u + ".md") in kset
            if is_twin and (u + ".md") in used_urls:
                i += 1
                progressed = True
                continue
            res = outcomes.get(u)
            if res is None:
                if workers > 1 and not is_twin:
                    break                      # 等下一轮窗口预取
                res = _fetch_known_one(u)      # 孪生 HTML（md 未成）→ 同步补抓
                outcomes[u] = res
            text, used_render = res
            if used_render:
                rendered += 1
            if text:
                used_urls.append(u)
                pages.append("----- 来源URL: %s -----\n%s" % (u, text))
            i += 1
            progressed = True
        if not progressed:
            i += 1

    if pages:
        say("   已知地址：抓到 %d 页%s"
            % (len(pages), "（其中 %d 页靠无头浏览器渲染）" % rendered if rendered else ""))

    # ---- 2) 搜索补料 ----
    queries = build_queries(cand)
    q_results = None
    if queries and len(used_urls) < max_pages and workers > 1 and len(queries) > 1:
        # 并行把各查询都搜一遍（按 queries 原顺序消费结果；名额满后的结果丢弃）。
        # 抓页集合/顺序不变；只在首查询已填满名额时会多出并行搜索调用。
        q_results = _map_ordered(search, queries, workers)

    def _take_search_urls(urls):
        nonlocal skipped
        pend = list(urls)
        while pend and len(used_urls) < max_pages:
            slots = max_pages - len(used_urls)
            limit = min(workers, slots) if workers > 1 else 1
            batch, pend = pend[:limit], pend[limit:]
            run = []
            for u in batch:
                if u in used_urls or len(used_urls) + len(run) >= max_pages:
                    continue
                if is_irrelevant_source(u):
                    skipped += 1
                    continue
                run.append(u)
            if not run:
                continue
            results = _map_ordered(fetch_text, run, workers)
            for u, text in zip(run, results):
                if len(used_urls) >= max_pages:
                    break
                if u in used_urls:
                    continue
                if text:
                    used_urls.append(u)
                    pages.append("----- 来源URL: %s -----\n%s" % (u, text))

    if q_results is not None:
        for urls in q_results:
            if len(used_urls) >= max_pages:
                break
            _take_search_urls(urls)
    else:
        for q in queries:
            if len(used_urls) >= max_pages:
                break
            _take_search_urls(search(q))
    if skipped:
        say("   搜索跳过 %d 个无关域名（词典/音乐/电商等，不占名额）" % skipped)
    return pages, used_urls


def verify_one(cand, admin, publish=False, min_score=0, log=None):
    """核一条候选。log 缺省用 print；server 里传一个收集行的小函数。

    min_score：发布所需的最低质量分（60 = 只发精品档）。判定分够但
    质量分不够时，草稿照存、发布跳过 —— 档位这事让规则引擎说了算。
    """
    def say(msg):
        (log or print)(msg)

    cid = cand["id"]
    old = admin.get_draft(cid) or VR.blank()
    cand = dict(cand, _old_musts=(old.get("musts") or []))

    blockers, _ = current_blockers(old)
    gk = [k for kind, k, _ in blockers if kind == "gate"]
    mk = [k for kind, k, _ in blockers if kind == "must"]
    say("== %s  %s" % (cid, cand.get("name") or ""))
    if gk:
        say("   卡点：门槛 %d 项（%s）" % (len(gk), " ".join(gk)))
    if mk:
        say("   卡点：必填缺 %d 项（%s）" % (len(mk), " ".join(mk)))

    # 1) 抓原文：先已知地址，不够再用搜索补
    pages, used_urls = collect_pages(cand, max_pages=5, log=say)
    if not pages:
        say("   没抓到任何原文，无法负责任地填草稿 —— 跳过")
        return {"id": cid, "name": cand.get("name"), "ok": False,
                "why": "没抓到任何原文，无法负责任地填草稿"}

    # 2) LLM 判读
    cand_brief = {k: cand.get(k) for k in
                  ("id", "name", "name_en", "origin", "one_liner", "category",
                   "metrics", "models", "note", "blocking")}
    user = USER_TMPL % {
        "cand": json.dumps(cand_brief, ensure_ascii=False, indent=1),
        "blockers": "\n".join("- %s" % label for _, _, label in blockers) or "（空）",
        "pages": "\n\n".join(pages)[:24000],
    }
    ai = extract_json(llm([{"role": "system", "content": SYSTEM_PROMPT},
                           {"role": "user", "content": user}]))

    # 3) 映射成草稿并存回后台
    say("   检索：抓到 %d 页原文" % len(pages))
    _ep = last_endpoint()
    draft = map_ai_to_draft(cand, ai, publish,
                            model_name=_ep.get("model") or AI_MODEL,
                            ep_tag=_ep.get("tag") or "主")
    result = admin.put_draft(cid, draft)
    say("   AI：口径=%s 等级=%s 来源=%d 置信度=%.0f%%" % (
        draft["caliber"] or "-", draft["verification"] or "-",
        len(draft["sources"]), (ai.get("confidence") or 0) * 100))
    say("   判定：%s（质量分 %s）" % (result.get("verdict"), result.get("bonus_score")))
    # 「AI 核不动」的项单独列一行 —— 它不挡发布，但人得知道哪些没核到
    _unver = [g["label"] for g in (result.get("unverified_gates") or [])]
    _warns = [w["label"] for w in (result.get("warnings") or [])]
    if _unver:
        say("   门槛未确认：%s（人工在工作台勾上后点发布）" % "；".join(_unver))
    if _warns:
        say("   提醒：%s" % "；".join(_warns))

    # 4) 够格就发布（服务端会再过一遍规则引擎，这里是第二次闸门）
    #
    # 返回结构是后台「这一轮审了哪些」那张结果表的全部原料：
    # 光有 verdict 不够 —— 界面要能一条条说清「它是什么、审成什么样、
    # 还差什么、点哪儿去接着做」，人才接得下去手。
    out = {"id": cid,
           "name": cand.get("name"),
           "ok": True,
           "verdict": result.get("verdict"),
           "tier": result.get("tier"),
           "tier_label": result.get("tier_label"),
           "tier_reason": result.get("tier_reason"),
           "score": result.get("bonus_score"),
           "caliber": draft.get("caliber") or "",
           "verification": draft.get("verification") or "",
           "source_count": len(draft.get("sources") or []),
           "pages": len(pages),
           "published": False}
    # 判定里没通过的那些项，逐条列出来 —— 这正是人要接着做的事
    out["unverified"] = [g.get("label") for g in (result.get("unverified_gates") or [])]
    out["denied"] = [g.get("label") for g in (result.get("denied_gates") or [])]
    out["warnings"] = [w.get("label") for w in (result.get("warnings") or [])]
    out["remain"] = [m.get("label") if isinstance(m, dict) else str(m)
                     for m in (result.get("missing") or [])]
    if publish and result.get("publishable"):
        if min_score and (result.get("bonus_score") or 0) < min_score:
            out["held"] = True
            say("   → 质量分 %s 低于阈值 %d，只存草稿不发布" % (
                result.get("bonus_score"), min_score))
            return out
        d, st = admin.promote(cid)
        if st in (200, 201):
            out["published"] = True
            out["case_id"] = (d or {}).get("case", {}).get("id")
            say("   → 已发布为案例：%s（%s）" % (
                out["case_id"], result.get("tier_label")))
        else:
            out["publish_error"] = (d or {}).get("error")
            say("   → 发布被拒：%s" % out["publish_error"])
    elif not publish and out["remain"]:
        say("   还差：%s（人工在工作台确认后点发布）" % "；".join(out["remain"]))
    return out


def _ingest_workers():
    """整批并发度（CASE_LIB_INGEST_WORKERS；1 = 串行旧行为）。"""
    try:
        n = int(os.environ.get("CASE_LIB_INGEST_WORKERS") or 5)
    except (TypeError, ValueError):
        n = 5
    return max(1, min(n, 12))


def verify_many(cands, admin, publish=False, min_score=0, workers=1, emit=None):
    """并发跑多条 `verify_one`（workers=1 时与原串行循环同输出同顺序）。

    每条日志先收进自己的缓冲，完成后由调用线程一次写出（不交错）；
    单条异常只记进结果、不中断其它条（与 verify_cookie 原 try/except 一致）。
    返回与 `cands` 同序：`[{"cand": c, "result": out|None, "error": exc|None}]`。
    """
    emit = emit or print
    cands = list(cands)
    if workers <= 1 or len(cands) <= 1:
        results = []
        for c in cands:
            try:
                r = verify_one(c, admin, publish=publish, min_score=min_score,
                               log=emit)
                results.append({"cand": c, "result": r, "error": None})
            except Exception as e:                            # noqa: BLE001
                emit("== %s  [失败] %s" % (c.get("id"), e))
                results.append({"cand": c, "result": None, "error": e})
            emit("")
        return results

    def _one(c):
        buf = []
        try:
            r = verify_one(c, admin, publish=publish, min_score=min_score,
                           log=buf.append)
            return c, r, None, buf
        except Exception as e:                                # noqa: BLE001
            buf.append("== %s  [失败] %s" % (c.get("id"), e))
            return c, None, e, buf

    out = [None] * len(cands)
    with ThreadPoolExecutor(max_workers=min(workers, len(cands))) as ex:
        fut_idx = {ex.submit(_one, c): i for i, c in enumerate(cands)}
        for fut in as_completed(fut_idx):
            i = fut_idx[fut]
            c, r, err, buf = fut.result()
            for line in buf:
                emit(line)
            emit("")
            out[i] = {"cand": c, "result": r, "error": err}
    return out


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def load_json(name):
    if name == "candidates":
        # 2026-11-06：统一走 candidate_store（server / verify_cookie / peek_ai 都经这里）
        import candidate_store as CSt
        return CSt.load_candidates(path=os.path.join(ROOT, "data", name + ".json"))
    with open(os.path.join(ROOT, "data", name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def plan_data(include_small=False, limit=None, index=None, cands=None,
              drafts=None):
    """给后台 GUI 的结构化 plan：每条可选候选的卡点与判定（离线，只读）。

    带上前端要显示的初筛结论（档位 / 分数 / 下一步）—— 后台因此能直接告诉人
    「这条为什么排在前面」，而不是只给一个没有排序依据的清单。

    ⚠ `cands` / `drafts` 可注入，别把测试写死成读真实data/。
    候选池里ready 档的条目会被pick_candidates 跳过 —— 一旦真跑过一轮AI 核实
    （草稿落进 verifications.json），可选集可能变成空，依赖真实数据的测试
    会随数据状态漂移而失败。固件自带数据 ⇒ 不受数据变化影响。
    """
    if cands is None:
        cands = load_json("candidates")
    index = index if index is not None else triage_index()
    selected = pick_candidates(cands, limit=limit, include_small=include_small,
                               index=index)
    if drafts is None:
        try:
            drafts = load_json("verifications")
        except Exception:
            drafts = {}
    items = []
    for c in selected:
        blockers, r = current_blockers(drafts.get(c["id"]))
        t = TR.score_record(c, "candidate", index)
        items.append({
            "id": c.get("id"),
            "name": c.get("name") or "",
            "headline": (c.get("metrics") or {}).get("headline") or "",
            "gate_keys": [k for kind, k, _ in blockers if kind == "gate"],
            "must_keys": [k for kind, k, _ in blockers if kind == "must"],
            "verdict": r.get("verdict"),
            "publishable": r.get("publishable"),
            "grade": t["grade"],
            "grade_label": t["grade_label"],
            "score": t["score"],
            "action": t["action"],
        })
    return {"total": len(cands), "selectable": len(selected), "items": items}


def print_triage(limit=None, ids=None, include_small=False):
    """离线打印「本次会按什么顺序核、为什么」—— 零成本、不联网、不改动。"""
    index = triage_index()
    cands = load_json("candidates")
    selected = pick_candidates(cands, limit=limit, ids=ids or None,
                               include_small=include_small, index=index)
    scored = [(c, TR.score_record(c, "candidate", index)) for c in cands]
    by_grade = {}
    for _, r in scored:
        by_grade.setdefault(r["grade"], 0)
        by_grade[r["grade"]] += 1

    print("候选池 %d 条 → 本次可选 %d 条（按初筛分排序，零成本、不联网）\n"
          % (len(cands), len(selected)))
    if not selected:
        print("  没有可处理的候选：占位 / 未获取 / 体量太小 / 材料已齐 都已跳过。")
    for c in selected:
        r = TR.score_record(c, "candidate", index)
        print("  %-9s %3d  %-24s %s"
              % (r["grade_label"], r["score"], (c.get("id") or "")[:24],
                 (r["hint"] or r["action"])[:52]))
        for h in r["hits"][:2]:
            print("              · %s" % h["why"])
    print("\n  全池分级：%s"
          % " · ".join("%s %d" % (TR.GRADE_LABEL[g], by_grade.get(g, 0))
                       for g in TR.GRADE_ORDER))
    print("  完整分级（含采集队列，跑 scripts/triage.py 看）")
    return 0


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="AI 自动核实流水线（找卡点→补材料→核实→发布）")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--plan", action="store_true", help="离线列出每条候选的卡点，不联网不改动")
    g.add_argument("--triage", action="store_true",
                   help="离线列出本次的核实顺序与理由（零成本初筛排序）")
    g.add_argument("--all", action="store_true", help="全部可选候选（跳过占位/太小）")
    g.add_argument("--id", action="append", default=[], help="指定候选 id，可多次")
    ap.add_argument("--limit", type=int, default=None, help="最多处理几条（默认 5）")
    # 换模型：CLI 优先于环境变量，不传就用CASE_LIB_AI_* 的默认值。
    # 换端点只需 --ai-base + --ai-model；--ai-key 单独给时沿用原 base/model。
    ap.add_argument("--ai-model", default=None,
                    help="覆盖模型名（如 glm-4-flash / deepseek-chat）")
    ap.add_argument("--ai-base", default=None,
                    help="覆盖 API base（如 https://open.bigmodel.cn/api/paas/v4）")
    ap.add_argument("--ai-key", default=None,
                    help="覆盖 API key（默认读 CASE_LIB_AI_KEY / secrets.json）")
    ap.add_argument("--ping", action="store_true",
                    help="只测当前模型端点通不通（发一个极短请求，不改任何数据）")
    ap.add_argument("--include-small", action="store_true", help="连「体量太小」的也处理")
    ap.add_argument("--publish", action="store_true",
                    help="够格的直接发布成案例（human_read 仍不勾：它只能由人勾，"
                         "案例上会因此记成「未经人工核读」）")
    ap.add_argument("--min-score", type=int, default=0,
                    help="发布所需最低质量分（60=只发精品档）")
    ap.add_argument("--password", default=os.environ.get("CASE_LIB_ADMIN_PASSWORD"),
                    help="后台密码（默认读 CASE_LIB_ADMIN_PASSWORD）")
    args = ap.parse_args()

    # CLI 覆盖优先于环境变量；configure() 不传的项保持原值。
    # ⚠ 用 `is not None` 判据：`--ai-key ""` 是「显式清空」的有效用法，
    #    真值判据会把它当没传 ⇒ 旧 key 沿用 ⇒ 免 key 端点必401。
    if any(v is not None for v in (args.ai_key, args.ai_base, args.ai_model)):
        # 切到免 key 端点却还留着旧付费 key = 必 401（端点只认空 Bearer）。
        # 这里主动清掉并说明，不让用户撞 401 才发现。
        if (args.ai_base and is_no_key_endpoint(args.ai_base)
                and args.ai_key is None and AI_KEY):
            print("已切到免 key 端点，自动清掉旧 key"
                  "（免 key 端点只认空 Bearer，带旧 key 必定 401）")
            args.ai_key = ""
        configure(api_key=args.ai_key, base=args.ai_base, model=args.ai_model)
        print("AI 已切换 → %s @ %s\n" % (AI_MODEL, AI_BASE))

    if args.ping:
        return ping_llm()

    cands = load_json("candidates")
    index = triage_index()
    selected = pick_candidates(cands, limit=args.limit, ids=args.id or None,
                               include_small=args.include_small, index=index)
    if args.all:
        selected = pick_candidates(cands, limit=None, ids=None,
                                   include_small=args.include_small, index=index)
    if args.triage:
        return print_triage(limit=args.limit, ids=args.id or None,
                            include_small=args.include_small)
    if not selected:
        print("没有可处理的候选（占位条目与「未获取」已跳过；--all --include-small 可放宽）")
        return 0

    drafts = {}
    try:
        drafts = load_json("verifications")
    except Exception:
        pass

    if args.plan:
        print("候选池 %d 条，可选 %d 条（--plan 只看不动）\n" % (len(cands), len(selected)))
        for c in selected:
            blockers, r = current_blockers(drafts.get(c["id"]))
            gk = [k for kind, k, _ in blockers if kind == "gate"]
            mk = [k for kind, k, _ in blockers if kind == "must"]
            print("== %-24s %s" % (c["id"], c.get("name") or ""))
            print("   数字：%s" % ((c.get("metrics") or {}).get("headline") or "未获取")[:60])
            if gk:
                print("   卡点：门槛 %d 项（%s）" % (len(gk), " ".join(gk)))
            if mk:
                print("   卡点：必填缺 %d 项（%s）" % (len(mk), " ".join(mk)))
            if not blockers:
                print("   卡点：（无——草稿已齐，去后台点发布）")
            print("   判定：%s" % r["verdict"])
        return 0

    #免鉴权端点压根没有 key，别在这里挡住（判据是 ai_ready 而不是「有没有 key」）。
    if not ai_ready():
        raise SystemExit("[!] 缺 LLM key：设 CASE_LIB_AI_KEY 环境变量，"
                         "或写进 data/secrets.json 的 ai_key。"
                         "只想看卡点请用--plan。\n"
                         "    免 key 端点例外：--ai-base <免key端点> "
                         "--ai-model <模型> 不用给key。")
    if not args.password:
        raise SystemExit("[!] 缺后台密码：--password 或 CASE_LIB_ADMIN_PASSWORD。"
                         "密码忘了跑 python scripts/auth.py --reset")

    try:
        admin = Admin(ADMIN_BASE, password=args.password)
    except AdminError as e:
        raise SystemExit("[!] %s" % e)

    print("AI：%s @ %s｜后台：%s｜%s\n" % (
        AI_MODEL, AI_BASE, ADMIN_BASE,
        "核完直接发布" if args.publish else "只存草稿（--publish 才会发布）"))

    done, published, failed, held = 0, 0, 0, 0
    for c in selected:
        try:
            r = verify_one(c, admin, publish=args.publish, min_score=args.min_score)
            done += 1
            if r.get("published"):
                published += 1
            elif r.get("held"):
                held += 1
            elif not r.get("ok", True):
                failed += 1
        except AdminError as e:
            failed += 1
            print("== %s  [失败] %s" % (c["id"], e))
        except Exception as e:
            failed += 1
            print("== %s  [失败] %s" % (c["id"], e))
        print("")

    print("=" * 56)
    print("处理 %d 条｜已发布 %d 条｜够格但分不够 %d 条｜未成 %d 条" % (
        done, published, held, failed))
    if not args.publish:
        print("草稿已存好：后台「候选池」里草稿进度会显示，人工确认后点发布。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
