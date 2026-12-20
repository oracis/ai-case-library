# -*- coding: utf-8 -*-
"""腾讯云两篇驳回稿去广告化改稿：genius-ai / sandra-ai。

背景（2026-12-19）：腾讯云创作中心「未通过」两篇，驳回原因均为
「内容包含广告/引流信息」（hostStatus=3）：
  · genius-ai 2815819 —— 金额密度 6 处 + 商业化叙述 8 处超限（2亿美元/70亿美元/复刻引流）
  · sandra-ai 2815326 —— 产品名堆砌 11 次 + 通篇营销八股（原稿还把「漏接电话亏的钱」当卖点）

改法（红线 #16 功能罗列/营销判广告、#30 禁来源行、#35 禁来源元叙述）：
LLM 按纯工程调性重写，只给工程事实素材（金额/营收/背书/产品名堆砌一律不进 prompt），
过三闸才落盘：csdn_rules（商业化词≤6/金额≤3/无引流）+ meta_scrub（来源元叙述归零）
+ platform_tone.tone_issues（腾讯云商业拆解体裁）+ 厚度≥2000。

默认 dry-run；--yes 才写盘（写盘前备份到 tmp/rejected_backup_20261219/）。
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
import ai_verify as A       # noqa: E402
import csdn_rules as CR     # noqa: E402
import gen_platform_md as GM  # noqa: E402
import meta_scrub as M      # noqa: E402
import platform_tone as PT  # noqa: E402

SYS = ("你是云原生/架构技术作者，为腾讯云开发者社区写稿。只写工程实现与架构拆解："
       "状态机、幂等、多租户、一致性、适配层、可观测性、失败降级。"
       "严禁出现：任何金额数字、营收/收入/ARR/MRR、定价、付费门店数、估值、融资背书、"
       "产品名反复堆砌（产品名全文最多出现 2 次，且只在开头点明一次）、"
       "「复刻」「抄」「怎么赚钱」「漏接电话亏的钱」这类引流/营销话术、"
       "来源出处/官网链接/核验快照/数据来自 XX。"
       "用朴实中文，2000 字以上，按小节组织，不得编造素材里没有的具体数字。")

JOBS = {
    "genius-ai": {
        "title": "# 门店一体化后台的工程拆解：预约状态机、支付幂等与多租户",
        "mat": ("主题：给美发/美甲/理疗门店做的一体化后台，把预约、收银、员工管理、短信提醒接管掉。"
                "工程要点（只用这些，不要写任何钱/数量/公司背景）：\n"
                "1) 预约不是日历而是带约束的状态机：服务时长不均匀（剪发/染色占用不同）、"
                "服务步骤有前置依赖（洗→染→冲）、资源冲突（人/椅/洗头床多资源）、"
                "变更取消要原子迁移，状态 created/confirmed/checked_in/completed/cancelled/no_show，"
                "时段在「服务×人×设备」三元组上计算。\n"
                "2) 支付通道可靠性：门店网络不稳→本地队列+断点补传、幂等键（门店+订单号+请求序号）"
                "防重复扣款、平台/通道/门店三口径自动对账日清日结。\n"
                "3) 短信提醒：按历史爽约概率个性化时机、按门店本地时区调度（分区调度器+夏令时边界）、"
                "退订即时生效+静默时段+频次上限的合规校验链。\n"
                "4) 多租户：租户逻辑隔离（查询默认带租户键）、报表走从库+大查询限流防 noisy neighbor、"
                "灰度发布+按租户分批+特性开关保证 7×24 交易不丢。\n"
                "全文聚焦这些工程机制，不写这家公司赚多少钱、有多少门店、值多少钱、怎么复刻。"),
    },
    "sandra-ai": {
        "title": "# 车行 AI 语音前台的工程拆解：实时链路、DMS 适配与状态一致性",
        "mat": ("主题：给汽车经销商/修理厂做 AI 语音前台，24/7 多语种接电话，答车型库存、"
                "报服务时间、通话里排试驾保养，并深层接入经销商 DMS 查真实库存与排期。"
                "工程要点（只用这些，不要写营收/融资/背书/漏接电话亏钱/产品名堆砌）：\n"
                "1) 实时链路约束：端到端延迟低于 500ms（采集→ASR→NLU→业务→TTS），"
                "PSTN/VoIP 弱网抖动丢包下保持会话、本地缓存近期库存快照做降级。\n"
                "2) DMS 适配层：经销商系统老旧异构（SOAP/DB 直连、接口无文档），"
                "用适配器模式为每种 DMS 写适配器、策略模式切换；DMS 多状态（在途/维修中/已售出）"
                "映射成「有货/无货」领域对象，在映射层过滤聚合。\n"
                "3) 会话状态机：初始化/采集/识别/意图/查询/确认/挂断由事件驱动，"
                "每状态有前置条件与后置动作，失败回滚或进错误分支播报替代方案。\n"
                "4) 一致性与韧性：跨系统预约用事件驱动最终一致+消息队列+死信队列+幂等防重复创建，"
                "DMS 超时按错误类型分级降级（重试/记日志/切缓存/引导其他渠道）。\n"
                "全文聚焦这些工程机制，不写这门生意怎么赚钱、有多少客户、谁背书、怎么把痛点换算成金额。"),
    },
}


def unwrap(raw):
    """拆掉模型偶尔包的外壳：```fence``` 与 {"thought":..., "content":...} JSON。

    2026-12-19 事故：LLM 返回 JSON 包了一层，脚本把整段 JSON 当正文写盘
    （转义 \\n 拉长字数骗过了厚度闸）。这里统一拆包；拆不出正文返回 ''。
    """
    txt = re.sub(r"^\s*```[a-zA-Z]*\s*$", "", raw or "", flags=re.M).strip()
    if txt.startswith("{"):
        try:
            d = json.loads(txt[txt.index("{"):])
        except Exception:      # noqa: BLE001
            # 尾部有杂物时只截到最后一个 } 再试一次
            try:
                d = json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
            except Exception:  # noqa: BLE001
                return ""
        if isinstance(d, dict):
            for k in ("content", "body", "article", "text", "markdown"):
                v = d.get(k)
                if isinstance(v, str) and len(v.strip()) >= 200:
                    return v.strip()
            return ""
    return txt


def check(title, body):
    r = CR.scan(title, body)
    n = GM.body_char_count(body)
    txt = title + "\n" + body
    clean, cnt = M.scrub(txt)
    meta_left = len(M.scan(clean))
    tone = PT.tone_issues("tencentcloud", title, body)
    return {
        "n": n, "block": [(b["rule"], b["count"]) for b in r["block"]],
        "meta": meta_left, "meta_fixed": cnt, "tone": tone[:3],
    }


def salvage():
    """把已落盘但带 JSON 外壳的稿子拆包写回（不重新调模型）。"""
    import shutil
    for cid, job in JOBS.items():
        p = os.path.join(ROOT, "drafts", "newbatch", "tencentcloud", cid + ".md")
        if not os.path.isfile(p):
            print(cid, "无文件，跳过")
            continue
        s = open(p, encoding="utf-8").read()
        title = job["title"][2:].strip()
        s2 = re.sub(r"^\s*#\s+.*\n+", "", s, count=1).strip()
        body = unwrap(s2)
        if body.startswith("# "):
            body = re.sub(r"^\s*#\s+.*\n+", "", body, count=1).strip()
        body, _ = M.scrub(body)
        res = check(title, body)
        print("=== %s === 字数=%d block=%s meta=%d tone=%s"
              % (cid, res["n"], res["block"], res["meta"], res["tone"]))
        if res["block"] or res["meta"] or res["tone"] or res["n"] < 2000:
            print("  ✗ 不过闸，不写回")
            continue
        if '"thought"' in body or "\\n\\n" in body:
            print("  ✗ 仍含 JSON 外壳字样，不写回")
            continue
        bdir = os.path.join(ROOT, "tmp", "rejected_backup_20261219")
        os.makedirs(bdir, exist_ok=True)
        shutil.copy(p, os.path.join(bdir, cid + ".md.jsonleak.bak"))
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(job["title"] + "\n\n" + body + "\n")
        print("  ✅ 已拆包写回:", os.path.relpath(p, ROOT),
              "前 40 字:", body[:40])


def main():
    if "--salvage" in sys.argv:
        salvage()
        return 0
    yes = "--yes" in sys.argv
    rc = 0
    import shutil
    for cid, job in JOBS.items():
        print("=== %s ===" % cid)
        ok = False
        for i in range(3):
            raw = A.llm([{"role": "system", "content": SYS},
                         {"role": "user", "content": job["mat"]}],
                        temperature=0.4, max_tokens=5200)
            txt = unwrap(raw)
            if not txt:
                print(" 尝试 %d: LLM 返回空/拆不出正文，重试" % (i + 1))
                continue
            # 标题一律用 JOBS 里定好的工程标题；正文若自带 `# 标题` 行则剥掉
            title = job["title"][2:].strip()
            body = re.sub(r"^\s*#\s+.*\n+", "", txt, count=1).strip()
            if '"thought"' in body or "\\n\\n" in body:
                print(" 尝试 %d: 正文疑似未拆包的 JSON 外壳，重试" % (i + 1))
                continue
            txt = job["title"] + "\n\n" + body
            body, cnt = M.scrub(body)
            res = check(title, body)
            print(" 尝试 %d 字数=%d block=%s meta=%d tone=%s" % (
                i + 1, res["n"], res["block"], res["meta"], res["tone"]))
            if not res["block"] and res["meta"] == 0 and not res["tone"] and res["n"] >= 2000:
                p = os.path.join(ROOT, "drafts", "newbatch", "tencentcloud", cid + ".md")
                if yes:
                    bdir = os.path.join(ROOT, "tmp", "rejected_backup_20261219")
                    os.makedirs(bdir, exist_ok=True)
                    if os.path.isfile(p):
                        shutil.copy(p, os.path.join(bdir, cid + ".md.bak"))
                    with open(p, "w", encoding="utf-8", newline="") as f:
                        f.write(txt)
                    print("  CLEAN 已落盘:", os.path.relpath(p, ROOT))
                else:
                    print("  CLEAN (dry，未写盘)")
                ok = True
                break
        if not ok:
            print("  三次均未过闸，未落盘")
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
