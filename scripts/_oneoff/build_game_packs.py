"""从已有工程向厚母版派生缺失的游戏线平台稿（稳定名复用脚本）。

约束（红线 #7/#30/#34/#35/#37/#38）：
  * 标题单一源 data/toutiao_titles.json，h1 强制一致、禁期号；
  * 正文 ≥2000 净字（GM.body_char_count），不足拒绝写盘；
  * meta_scrub 来源元叙述归零，publish_guard.scan_content 无 block；
  * 调性注释按单一源 ensure_tone_comments 附标题旁 + 文末各一份；
  * LF + 末尾换行，写盘前全部自检通过。

用法：
    python -X utf8 scripts/_oneoff/build_game_packs.py            # 干跑
    python -X utf8 scripts/_oneoff/build_game_packs.py --yes      # 写盘
"""
import argparse
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import atomicio  # noqa: E402
import gen_platform_md as GM  # noqa: E402
import md2wechat  # noqa: E402
import meta_scrub as MS  # noqa: E402
import platform_tone as TONE  # noqa: E402
import publish_guard as G  # noqa: E402

# (平台, case, 母版相对路径, 标题；None=读游戏标题单一源)
JOBS = [
    ("cnblogs", "ext-ep-021-veloren", "drafts/newbatch/oschina/ext-ep-021-veloren.md", None),
    ("csdn", "ext-ep-021-veloren", "drafts/newbatch/tencentcloud/ext-ep-021-veloren.md", None),
    ("aliyun", "ext-ep-021-veloren", "drafts/newbatch/oschina/ext-ep-021-veloren.md", None),
    ("zhihu", "bankstatemently", "out/articles/bankstatemently.md",
     "Bankstatemently：银行对账单结构化解析的工程约束"),
    ("segmentfault", "bankstatemently", "out/articles/bankstatemently.md",
     "Bankstatemently：银行对账单 PDF 解析与字段映射的工程拆解"),
]

# 每个平台的差异化导语与收束（只讲工程，不写来源元叙述、不造新数字）
LEAD = {
    "cnblogs": (
        "把「客户端与服务器怎么共享规则」当成一道编译期约束题来看，比从玩法<float>聊起更有用。"
        "Veloren 的 Rust 工作区把这道题写在了 Cargo.toml 的 member 列表里：哪些 crate 能进共享层、"
        "哪些依赖只能留在某一端，都可以通过依赖图直接核对。下面按「依赖方向 → 共享层 → 渲染与传输 → 构建验证」拆开。"
    ).replace("玩法<float>", "玩法"),
    "csdn": (
        "多人在线体素游戏最容易在架构上失控的地方，不是帧率，而是两端规则副本的语义漂移。"
        "Veloren 用一份 Rust 工作区给出了可阅读的切法：共享 ECS 与状态、客户端独立渲染、服务端独立权威模拟。"
        "本文只分析工作区划分、依赖边界与构建配置，不涉及玩法体验。"
    ),
    "aliyun": (
        "从工程约束反推架构：当客户端预测和服务端权威校验必须跑同一套规则，代码该放在哪一层？"
        "Veloren 的答案落在一个 26 member 的 Rust 工作区里。下面按目录职责、共享层设计与传输/渲染栈逐段拆解，"
        "所有判断都可以回到仓库配置文件逐条核对。"
    ),
}

TAIL = {
    "cnblogs": "以上都能从仓库的 Cargo.toml 与源码目录逐条复核，结论只覆盖这里列出的依赖与构建配置。",
    "csdn": "这套切法的边界也清楚：它解决的是共享规则与依赖方向，不替代网络同步策略或反作弊运营。",
    "aliyun": "把依赖方向写进工作区结构，比靠团队约定维持两端一致更稳；能落地的部分就是上面这些配置与目录边界。",
    "zhihu": "回到开头的问题：它的壁垒不在格式转换本身，而在对银行对账单版式与下游科目映射的持续维护。",
    "segmentfault": "把 PDF 解析看成一条数据管道，每一步的失败模式与兜底策略比「一键转换」的口号更值得实现者关注。",
}

AI_LEAD = {
    "zhihu": "先给结论：Bankstatemently 解决的是银行对账单进入财务系统前那段最脏的清洗工作，"
             "技术路径是不依赖银行 API、直接解析 PDF 版式，再把字段映射到下游科目。"
             "下面按「替代了什么 → 解析链路怎么成立 → 边界在哪」三层展开。",
    "segmentfault": "把银行对账单 PDF 转 CSV 当成一条数据管道来看，难点不在读取 PDF 文本，"
                    "而在版式漂移、字段映射与异常行的处理。下面按解析、映射、校验三个环节拆解，"
                    "只看工程实现，不评价定价与市场规模。",
}


def load_title(case):
    t = atomicio.read_json(os.path.join(ROOT, "data", "toutiao_titles.json"), default={})
    return (t.get(case) or {}).get("title", "")


def strip_header_and_notes(text):
    """剥调性体检注释与母版里所有 # 一级标题行，保留正文（含 ## 小节）。"""
    text = GM._TONE_NOTE_RE.sub("", text)
    text = re.sub(r"^#[ \t]+.*(?:\n|$)", "", text, flags=re.M)
    return text.strip()


def build(platform, case, src_rel, title=None, dry=False):
    title = title or load_title(case)
    if not title:
        return False, "标题表缺 %s" % case
    src = os.path.join(ROOT, src_rel)
    if not os.path.isfile(src):
        return False, "母版不存在 %s" % src_rel
    body = strip_header_and_notes(open(src, encoding="utf-8").read())
    # 母版末尾的体检注释已剥掉；文末若带一般结论段则保留
    lead = LEAD.get(platform) or AI_LEAD.get(platform)
    if lead:
        body = lead + "\n\n" + body
    if platform in TAIL:
        body = body.rstrip() + "\n\n" + TAIL[platform]
    text = "# " + title + "\n\n" + body.strip() + "\n"
    text, _hits = MS.scrub(text)
    if MS.scan(text):
        return False, "meta_scrub 后仍有命中：%s" % (MS.scan(text)[:2],)
    issues = TONE.tone_issues(platform, title, text)
    if issues:
        return False, "调性体检新增命中：%s" % (issues[:2],)
    fs = [x for x in G.scan_content(platform, text, None) if x["level"] == "block"]
    if fs:
        return False, "形态闸 block：%s" % (fs[:2],)
    n = GM.body_char_count(text)
    if n < GM.MIN_THICK_CHARS:
        return False, "正文仅 %d 净字 < %d" % (n, GM.MIN_THICK_CHARS)
    text = GM.ensure_tone_comments(platform, {"id": case, "name": title}, text).replace("\r\n", "\n")
    if not text.endswith("\n"):
        text += "\n"
    dst = os.path.join(ROOT, "drafts", "newbatch", platform, case + ".md")
    if dry:
        return True, "干跑 %s ← %s（%d 净字，调性通过）" % (dst, src_rel, n)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return True, "已写 %s（%d 净字，调性通过）" % (dst, n)


# (平台, case, 母版相对路径, 输出 HTML 相对路径)
HTML_JOBS = [
    ("bilibili", "ext-ep-013-0-a-d", "drafts/newbatch/zhihu/ext-ep-013-0-a-d.md",
     "out/articles/ext-ep-013-0-a-d.html"),
    ("bilibili2", "ext-ep-021-veloren", "drafts/newbatch/tencentcloud/ext-ep-021-veloren.md",
     "out/articles/ext-ep-021-veloren-b2.html"),
]


def build_html(platform, case, src_rel, dst_rel, dry=False):
    title = load_title(case)
    if not title:
        return False, "标题表缺 %s" % case
    src = os.path.join(ROOT, src_rel)
    if not os.path.isfile(src):
        return False, "母版不存在 %s" % src_rel
    body = strip_header_and_notes(open(src, encoding="utf-8").read())
    text = "# " + title + "\n\n" + body.strip() + "\n"
    text, _hits = MS.scrub(text)
    if MS.scan(text):
        return False, "meta_scrub 后仍有命中：%s" % (MS.scan(text)[:2],)
    issues = TONE.tone_issues(platform, title, text)
    if issues:
        return False, "调性体检新增命中：%s" % (issues[:2],)
    fs = [x for x in G.scan_content(platform, text, None) if x["level"] == "block"]
    if fs:
        return False, "形态闸 block：%s" % (fs[:2],)
    n = GM.body_char_count(text)
    if n < GM.MIN_THICK_CHARS:
        return False, "正文仅 %d 净字 < %d" % (n, GM.MIN_THICK_CHARS)
    html = md2wechat.md_to_html(text)
    html = GM.ensure_tone_comments(platform, {"id": case, "name": title}, html).replace("\r\n", "\n")
    if not html.endswith("\n"):
        html += "\n"
    dst = os.path.join(ROOT, dst_rel)
    if dry:
        return True, "干跑 %s ← %s（%d 净字，调性通过）" % (dst, src_rel, n)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    return True, "已写 %s（%d 净字，调性通过）" % (dst, n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    rc = 0
    for platform, case, src, title in JOBS:
        ok, msg = build(platform, case, src, title=title, dry=not a.yes)
        print(("✓ " if ok else "✗ ") + msg)
        rc |= 0 if ok else 1
    for platform, case, src, dst in HTML_JOBS:
        ok, msg = build_html(platform, case, src, dst, dry=not a.yes)
        print(("✓ " if ok else "✗ ") + msg)
        rc |= 0 if ok else 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
