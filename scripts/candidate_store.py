#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""候选池统一存取层 —— `data/candidates.json` 的唯一读写入口。

为什么要这层（2026-11-06）
-------------------------
收口前全仓有约 50 处各自 `open()` / `json.dump()` 直接读写候选池，
每处自己判断缩进、换行、末尾换行、原子性。结果同一个文件被写成了
**三种互不兼容的形态**，而且没人能一次改对：

  * `apply_draft_text.py` 写死 `.replace("\\n", "\\r\\n")` —— 磁盘其实是 LF，
    跑一次就把整本翻成 CRLF；它的「字节级自检」比的是自己刚写的输出，永远通过。
  * `verify_case.py` 用文本模式 `open(..., "w")` + `f.write("\\n")` —— Windows
    上换行被翻译，还凭空补了末尾换行（磁盘本来没有）。
  * `sync_headline_numbers.py` / `audit_delisted.py` 是原地截断写，没有 fsync
    和 `os.replace`，被中断就留半截 JSON；半截 JSON 会被上层当空池继续跑。
  * 其余脚本各自写一份 `_write_like` / `save_like` / `detect_fmt`。

于是「改格式」这件事得改 50 处，改漏一处就又分裂一次；将来候选池真要
迁 SQLite（或加字段校验、审计日志），更是无从下手。现在统一到三个接口，
**报方只管拿 list[dict]、交回 list[dict]**，格式/原子性/并发锁都归这里。

格式口径
--------
不写死。每次写盘前按**文件现有字节**探测 `(indent, newline, trailing_newline)`，
枚举 indent∈{1,2,4} × 末尾换行∈{有,无} 找逐字节匹配的那一种，再按它写回
（算法来自 `contentpack_ready.detect_fmt`，2026-10-10 那次全量 diff 事故的产物）。
2026-11-06 实测磁盘是 **LF + indent=2 + 无末尾换行**；仓库里若干注释写 CRLF
是历史漂移，不要照注释改代码，跑 `--check` 看磁盘。

原子性由 `atomicio.write_text()` 保证（tmp + fsync + os.replace）。
`upsert_candidate()` 额外用 `atomicio.file_lock()` 把「读-改-写」整段包住，
避免两个进程并发改同一条时后写者静默覆盖先写者。

用法
----
    import candidate_store as CSt

    cands = CSt.load_candidates()                 # list[dict]
    by_id = CSt.load_by_id()                      # {id: dict}
    CSt.save_candidates(cands)                    # 整批写回，返回探测到的格式
    CSt.upsert_candidate({"id": "x", ...})        # 单条按 id 插入/合并（并发安全）

测试隔离
--------
所有接口都接受 `path=`，显式传了就**绝不碰默认文件**；也可以替换模块级
`CAND_PATH`（`test_atomicio` / `test_publish_ready` 用的就是这种）。
单测请用临时目录，别拿真台账练手。

写盘准入（2026-11-13，PRD #164）
-------------------------------
`upsert_candidate()` 默认过 `validate_candidate()`：HN 自述线索只能写独立
线索池，主候选池只收 trustmrr（或 legacy 空来源）。PRD #162 的教训是
「只校验 id」让 HN 线索绕过 `promote_to_candidates.py` 的
`harvest_source=="trustmrr"` 安全阀直接进主池，污染 triage 并造成 S3 死循环。
这里把「记录形状 + 目标池」的一致性钉在存储层，两路数据不许倒进同一张表。

校验只看**来源标签与字段形状**，不判断数字真假、不改字段口径。
整批写 `save_candidates()` 默认不校验（主流水线内部通道），外来记录须显式
`validate=True`；`validate=False` 仅供一次性数据修复，且会往 stderr 留痕。

⚠️ 边界：本层管「怎么读怎么写」+「谁准写进来」，**不做事实裁定**。
`verification` 同名三义（候选池 = 支付侧直读标记）见 `docs/DATA_SCHEMA.md`。
"""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import atomicio  # noqa: E402

_DEFAULT_PATH = os.path.join(ROOT, "data", "candidates.json")
#: 模块级路径，测试可替换；`path=` 参数优先级更高
CAND_PATH = _DEFAULT_PATH

#: 文件不存在时新建用的格式（与 2026-11-06 实测磁盘一致）
DEFAULT_FMT = (2, "\n", False)


def _resolve(path):
    return path or CAND_PATH


def _rel(path):
    try:
        # 统一正斜杠：错误消息会进 PRD / 日志，别让 Windows 反斜杠混进留痕
        return os.path.relpath(path, ROOT).replace("\\", "/")
    except ValueError:                    # 跨盘符
        return path


# ------------------------------------------------------- 池与写盘准入（PRD #164）

HN_LEADS_BASENAME = "hn_leads.json"     # PRD #163 新建的独立线索池
POOL_MAIN = "main"
POOL_LEADS = "leads"

#: 主候选池允许的来源标签。空串 = legacy 手工录入（`verify_case.py` 造的
#: 脚手架候选在案例里没有 trustmrr 引用时会留空），不放宽成任意来源。
#: `hn_evidence` 是 PRD #166 新增的证据通道：线索必须先在
#: `data/hn_evidence.json` 登记可回源证据，才允许以这个来源进主池。
#: 它不等于「HN 自述」——`hn` 仍然只许写线索池。
MAIN_POOL_SOURCES = frozenset(("trustmrr", "hn_evidence", ""))

#: 线索池禁止出现的收入数字字段。HN 自述数字是发帖当时的快照，
#: 只能回源拿一手证据后按正常采集流程重进 inbox，不许在线索池里补数。
_REVENUE_KEYS = frozenset((
    "mrr", "arr", "revenue", "last_30d_revenue", "all_time",
    "all_time_revenue", "customers", "current_subscriptions",
))


def infer_pool(path=None):
    """按目标文件推断池类型；只看文件名，不要求文件存在（测试可传临时路径）。

    未命中 `hn_leads.json` 一律按主候选池处理 —— 这是**保守**方向：
    临时文件、脚本新拼的路径都走主池严格准入，换个文件名不会变成无闸。
    """
    base = os.path.basename(os.path.abspath(_resolve(path)))
    return POOL_LEADS if base == HN_LEADS_BASENAME else POOL_MAIN


def _is_hn_lead(cand):
    src = str(cand.get("harvest_source") or "").strip().lower()
    cid = str(cand.get("id") or "")
    # 双信号：来源标签 + id 前缀。只认一个的话，删掉 harvest_source
    # 或改个 id 就能绕过去。
    return src == "hn" or cid.startswith("hn-")


def validate_candidate(cand, pool=None, path=None):
    """写盘准入：返回错误列表，空列表 = 放行。**不判断数字真假。**

    `pool` 可显式给（用于把路径临时重定向到 tmp 的探针/测试）；
    不给就按 `path` 推断。刻意做成纯函数：不联网、不读盘、不写盘。
    """
    if not isinstance(cand, dict) or not cand.get("id"):
        return ["需要带 id 的 dict"]
    errs = []
    pool = pool or infer_pool(path)
    is_hn = _is_hn_lead(cand)
    cid = str(cand.get("id") or "")
    src = str(cand.get("harvest_source") or "").strip().lower()
    metrics = cand.get("metrics") or {}
    if not isinstance(metrics, dict):
        errs.append("metrics 必须是 dict")
        metrics = {}

    if pool == POOL_LEADS:
        if not is_hn:
            errs.append("独立线索池只收 HN 线索"
                        "（harvest_source=hn 或 id 以 hn- 开头）")
        if str(cand.get("verification") or "") != "unverified":
            errs.append("线索池要求 verification=unverified"
                        "（HN 自述不许冒充已核验）")
        if str(cand.get("source_kind") or "") != "self_reported":
            errs.append("线索池要求 source_kind=self_reported")
        bad = sorted(_REVENUE_KEYS & set(metrics))
        if bad:
            errs.append("线索池禁止收入数字字段 %s："
                        "数字须回源后走正式采集流程" % ",".join(bad))
    else:
        # `hn_evidence` 保留 `hn-` 前缀（血缘不断），但它已经不是「未回源的
        # HN 自述」——区别在证据字段，不在 id 前缀。只按前缀打死会把新通道
        # 一起打死，#162 的教训是「别把线索混进主池」，不是「永远不许 HN 进来」。
        is_raw_hn = src == "hn" or (cid.startswith("hn-") and src != "hn_evidence")
        if is_raw_hn:
            errs.append("HN 线索只允许写 data/hn_leads.json；"
                        "主候选池由 promote_to_candidates 的安全阀准入"
                        "（PRD #162/#163；已回源的走 hn_evidence，PRD #166）")
        if src and src not in MAIN_POOL_SOURCES:
            errs.append("主候选池不收来源 %s（允许 trustmrr / hn_evidence / legacy 空串）" % src)
        if src == "hn_evidence":
            ev = cand.get("hn_evidence")
            if not isinstance(ev, dict):
                errs.append("hn_evidence 来源必须带 hn_evidence 证据块")
            else:
                url = str(ev.get("evidence_url") or "")
                if not url.startswith(("http://", "https://")):
                    errs.append("hn_evidence.evidence_url 必须是 http(s) 链接")
                if not str(ev.get("source_kind") or "").strip():
                    errs.append("hn_evidence.source_kind 必填")
            if str(cand.get("verification") or "") in ("", "unverified"):
                errs.append("hn_evidence 候选必须已由证据定级（不能是 unverified）")
        if metrics.get("headline") == "未获取":
            errs.append("带「未获取」指标占位的是线索不是候选，请写独立线索池")
    return errs


def detect_fmt(path=None, default_indent=2):
    """探测现有 JSON 文件的 `(indent, newline, trailing_newline)`。

    不许凭注释写死缩进：仓库里 candidates.json 的换行说明互相矛盾（有写 CRLF
    有写 LF），只有磁盘字节算数 —— 但**只用来反解 indent**。

    ⚠ 返回的 newline **恒为 `"\\n"`**（2026-12-01 更正）：原实现把探测到的行尾
    原样返回，于是「文件是 CRLF → 以后每次写都 CRLF」形成自我固化，而
    `.gitattributes` 的 `* text=auto eol=lf` 早就规定了唯一正确答案。探测侧仍用
    实际行尾参与逐字节比对（否则 CRLF 文件解不出 indent），只是不再把它传回去。
    """
    path = _resolve(path)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return default_indent, "\n", False
    nl = "\r\n" if b"\r\n" in raw[:4096] else "\n"   # 仅用于反解 indent，不返回
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return default_indent, "\n", False
    # 🚨 退化输入（空列表 / 空字典 / 纯标量）在 1/2/4 三种 indent 下序列化
    # 结果**逐字节相同**，下面循环的第一次「匹配」只是碰巧，不能把 ind=1
    # 当成磁盘格式。2026-11-12 实测：候选池为空（文件就是 `[]`）时晋升 81 条，
    # detect_fmt 误判 indent=1 → 整本写成单空格缩进，而仓库历史非空版本
    # 一直是 indent=2。此时按文档承诺回落 default_indent。
    bodies = {ind: json.dumps(data, ensure_ascii=False, indent=ind)
              for ind in (1, 2, 4)}
    if len(set(bodies.values())) == 1:
        return default_indent, "\n", False
    for ind in (1, 2, 4):
        for tail_nl in (True, False):
            cand = (bodies[ind] + ("\n" if tail_nl else "")).replace("\n", nl)
            if cand.encode("utf-8") == raw:
                return ind, "\n", tail_nl
    return default_indent, "\n", False


def serialize(cands, fmt=None, path=None):
    """按给定（或探测到的）格式序列化，返回**文本**（未落盘）。"""
    fmt = fmt or detect_fmt(path)
    ind, nl, tail_nl = fmt
    body = json.dumps(cands, ensure_ascii=False, indent=ind)
    return (body + ("\n" if tail_nl else "")).replace("\n", nl)


# ------------------------------------------------------------------ 读

def load_candidates(path=None):
    """读全部候选，`list[dict]`（保序）。

    文件不存在 → `[]`（与 `server.load_json` 既有语义一致）；
    **解析失败必须响亮抛错** —— 半截 JSON 被静默当空池，会让去重、
    triage、发布闸全部误判「这条是新的」，比报错危险得多。
    """
    path = _resolve(path)
    if not os.path.isfile(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("%s 结构异常：候选池必须是列表，实际是 %s"
                         % (_rel(path), type(data).__name__))
    return data


def load_by_id(path=None):
    """`{id: dict}` —— 原来好几个脚本各自拼这个字典。无 id 的条目跳过。"""
    return {c["id"]: c for c in load_candidates(path) if c.get("id")}


def load_ids(path=None):
    return [c["id"] for c in load_candidates(path) if c.get("id")]


def get_candidate(cid, path=None):
    """单条，找不到返回 None。"""
    return next((c for c in load_candidates(path) if c.get("id") == cid), None)


def count(path=None):
    return len(load_candidates(path))


# ------------------------------------------------------------------ 写

def save_candidates(cands, path=None, fmt=None, validate=False):
    """整批写回，**按文件原生格式**原子落盘。

    返回 `(indent, newline, trailing_newline)` —— `contentpack_ready.cmd_apply`
    会打印它，保持既有返回值不变。

    `validate=True` 时逐条过 `validate_candidate()`；默认关闭，因为这是主
    流水线自己的整批写通道，历史脚本写回时字段未必齐全。外部来源的数据
    写回主池（如 PRD #163 迁移）须显式开启。

    ⚠️ 语义是「把我手上这份完整列表写进去」，读-改-写整段不在锁内；
    并发场景下请改用 `upsert_candidate()`（单条）或先自行持锁。
    """
    path = _resolve(path)
    if validate:
        pool = infer_pool(path)
        bad = []
        for c in cands:
            errs = validate_candidate(c, pool=pool, path=path)
            if errs:
                bad.append("%s: %s" % (c.get("id"), "; ".join(errs)))
        if bad:
            raise ValueError("拒绝整批写入 %s（%d 条不合规）：\n  - %s"
                             % (_rel(path), len(bad), "\n  - ".join(bad[:5])))
    fmt = fmt or detect_fmt(path)
    text = serialize(cands, fmt=fmt)
    atomicio.write_text(path, text)
    return fmt


def upsert_candidate(cand, path=None, replace=False, prepend=False,
                     pool=None, validate=True):
    """按 `id` 插入/更新一条候选，**读-改-写全程持文件锁**。

    默认字段合并（`dict.update`，不会误删调用方没带的字段）；
    `replace=True` 则整条替换。默认已有条目保持原位置、新条目追加到末尾；
    `prepend=True` 把该条置于列表开头 —— `server.py` 的「新增候选」和
    `verify_case.py` 的插入流程历来是置顶的，前端展示顺序依赖这一点。

    返回 `(cands, added)`，`added=True` 表示是新插入。
    缺 `id` 直接抛 ValueError —— 静默追加一条无 id 的脏数据，
    后面所有按 id 的索引都会错位。

    写盘准入（PRD #164）：默认先过 `validate_candidate()`，不合规直接抛
    ValueError，**一个字节都不写**。`pool=` 可显式指定目标池（探针/迁移把
    路径重定向到 tmp 时用）；`validate=False` 仅限一次性数据修复，会留痕。
    """
    if not isinstance(cand, dict) or not cand.get("id"):
        raise ValueError("upsert_candidate() 需要带 id 的 dict")
    path = _resolve(path)
    if validate:
        errs = validate_candidate(cand, pool=pool, path=path)
        if errs:
            raise ValueError("拒绝写入 %s：\n  - %s"
                             % (_rel(path), "\n  - ".join(errs)))
    else:
        print("[!] candidate_store: validate=False 已跳过写盘准入闸"
              "（仅限一次性数据修复）", file=sys.stderr)
    lock_path = path + ".lock"
    with atomicio.file_lock(lock_path):
        cands = load_candidates(path)
        fmt = detect_fmt(path)
        idx = next((i for i, c in enumerate(cands)
                    if c.get("id") == cand["id"]), None)
        added = idx is None
        merged = (dict(cand) if replace or added
                  else {**cands[idx], **cand})
        if idx is not None:
            cands.pop(idx)
        if prepend:
            cands.insert(0, merged)
        elif added:
            cands.append(merged)
        else:
            cands.insert(idx, merged)
        save_candidates(cands, path=path, fmt=fmt)
    return cands, added


def check(path=None):
    """字节级自检：按探测格式重序列化，与磁盘逐字节比。返回 `(ok, 说明)`。"""
    path = _resolve(path)
    if not os.path.isfile(path):
        return False, "文件不存在：%s" % _rel(path)
    with open(path, "rb") as f:
        raw = f.read()
    try:
        cands = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        return False, "JSON 解析失败：%s" % exc
    fmt = detect_fmt(path)
    rebuilt = serialize(cands, fmt=fmt).encode("utf-8")
    if rebuilt == raw:
        return True, "格式一致（indent=%d / %s / 末尾换行=%s，%d 条，%d bytes）" % (
            fmt[0], "CRLF" if fmt[1] == "\r\n" else "LF",
            "有" if fmt[2] else "无", len(cands), len(raw))
    return False, "格式不一致：磁盘 %d bytes，按探测格式重建 %d bytes" % (
        len(raw), len(rebuilt))


# ------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="候选池统一存取层（唯一读写入口）")
    ap.add_argument("--path", default="", help="指定候选池文件（默认 data/candidates.json）")
    ap.add_argument("--count", action="store_true", help="条数")
    ap.add_argument("--check", action="store_true", help="格式逐字节自检")
    ap.add_argument("--get", default="", help="按 id 打印一条")
    a = ap.parse_args(argv)
    p = a.path or CAND_PATH

    if a.count:
        print(count(p))
        return 0
    if a.check:
        ok, msg = check(p)
        print("%s：%s" % ("OK" if ok else "FAIL", msg))
        return 0 if ok else 1
    if a.get:
        cand = get_candidate(a.get, p)
        if cand is None:
            print("没找到 %s" % a.get)
            return 1
        print(json.dumps(cand, ensure_ascii=False, indent=2))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
