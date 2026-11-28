#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性：把 11-23 公众号文章拆出的 3 条候选固化为可回源证据块。

只做三件事：
  1. 抓文章 + 官网原文，原样落到 data/article_evidence_raw/（可逐字复核）；
  2. 从原文里**逐字**挑出事实引文，任何一条不在原文里就整体失败；
  3. 生成 data/article_evidence.json（未在原文出现的数字一律不写）。

跑法（在任意 cwd）：
    /c/Python315/python.exe -X utf8 scripts/_oneoff/build_article_evidence_20261128.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import ai_verify as A  # noqa: E402
import atomicio  # noqa: E402

ARTICLE = "https://mp.weixin.qq.com/s/8Ml0F4k2RxQFhjVQNlB9Yw"
RAW_DIR = os.path.join(ROOT, "data", "article_evidence_raw")
OUT = os.path.join(ROOT, "data", "article_evidence.json")

# topic 只是给起草时的分节标签，不是事实；quote 必须逐字命中原文。
ARTICLE_FACTS = {
    "vocal-cut": [
        ("traffic", "同一个赛道下，美国排第三的是 Vocal Cut，今年 6 月才上线，5 个月就排上来了，还进了 Google 的 AI Overview。"),
        ("product", "打开看，你会觉得它什么都没做：没什么设计，弹窗很难看，我点一下还卡住了，中间挂着一个很伤转化的跳转链接。做站的人肯定不是做设计的，就是拿 AI 做出来的。"),
        ("playbook", "它凭什么？内页不多，但都是模板：上面一个工具框，下面一段内容，覆盖了几个核心需求词。一个月 8000 搜索量的词，它也就吃到 200 左右，细水长流。再看外链：三个月大约 1000 条，平均一天 10 条。"),
        ("growth", "流量曲线很典型：6、7、8 三个月几乎没有流量，这就是「新站要熬三个月」；一旦起量就是指数级，两个月涨到 4 万月访问。"),
    ],
    "loudly": [
        ("background", "查到的情况是（待核实）：德国柏林的公司，团队约 30 人，域名后来买的老域名。第三方估算它年收入 360–400 万美元，付费转化 1–2%，约 6000 个付费用户。光靠网站做不到 400 万，应该还有 API 收入。"),
        ("pricing", "再点进定价页：主打 24 美元一个月，旁边放了一个 8 美元的档做锚定，客单价高于我用的基准数，实际收入应该更高。"),
        ("moat", "「AI music generator」这种大词早就没法竞争了。Loudly 的切入点是版权：Suno 这类产品因为训练数据的版权问题吃过官司，Loudly 主打训练数据有授权，在它平台上做的音乐商用没有版权风险。这是它真正的差异化。"),
        ("moat", "但问题是，它有自研模型。"),
        ("moat", "有技术壁垒的方向，个人前期不值得做。 除非你本来就在这个领域有积累。很多程序员创业死在这里：花一两年迭代一个产品，越做越好，最后没人用。生意要排在技术前面。"),
        ("moat", "一个有壁垒的大产品，往往是几个没壁垒的小功能拼起来的。把关键词整页丢给 AI 筛一遍，就能翻到一个个可以单独拿出来看的小需求。"),
        ("traffic", "流量来源上，它的关键词约 1200 个，品牌词流量只有 8000 左右。说明它前期也是靠长尾词带起来的，20 多万访问是上百个页面一个词一个词堆出来的。"),
    ],
    "vocal-remover": [
        ("traffic", "那个站叫 Vocal Remover。月访问约 1071 万，域名 2016 年注册，一个人做，完全免费。"),
        ("product", "上传一首歌，把人声和伴奏分开，月访问 1071 万，完全免费，不用注册，没有付费墙。首页写着「处理大约 10 秒」。"),
        ("business", "它怎么赚钱？站内有一个用了新算法的「更好的版本」，只给订阅用户。做得非常克制，就放了一个小条，免费功能照常用。"),
        ("business", "流量这么大，它不敢大改，一改流量就会掉。它的付费入口页每月有上万访问，点进来的都是想要更好版本的人，转化应该不低，我估算这样也能有百万美元级的收入。"),
        ("cost", "再看开发者背景（AI 查的，待核实）：这个站的开发者是个人，网站免费、没广告，靠用户赞助维持。他公开过服务器成本，大约每月 1500 美元。"),
        ("competitors", "同一个赛道里还有几个站可以对照：vocal-removal.ai 是 2025 年才建的站，8 月月访问 3 万，10 月涨到 40 万；vocalremover.com 收费，还卖 API，39 美元和 17 美元两档，月访问 20 万左右，保守估算月入 1–10 万美元，SEO 其实也没怎么做；LALAL.AI 收费，月访问 200 万左右。"),
    ],
}

OFFICIAL = {
    "loudly": ("https://loudly.com/", [
        ("product", "Loudly’s AI music generator creates original, royalty-free and commercially licensed music in seconds, from instrumentals to full songs with vocals."),
    ]),
    "vocal-remover": ("https://vocalremover.org/", [
        ("product", "This free online application will help remove vocals from a song by creating karaoke."),
        ("product", "Processing usually takes about 10 seconds."),
        ("product", "Despite the complexity and high cost of service, you can use it absolutely free."),
    ]),
}

NOTES = {
    "vocal-cut": "官网 2026-11-28 抓取超时且无头渲染 0 字，只有公众号二手转述 ⇒ 来源类型 secondary，核实等级按代码封顶 founder。文章列举的 4 万访问 / 8000 搜索词吃 200 / 三个月约 1000 外链均为作者口径，正文必须标明「作者文章口径」。",
    "loudly": "官网可读，但收入数字只来自文章引用的第三方估算（文章自己标「待核实」）⇒ caliber=undisclosed、等级封顶 founder；AI 报 official 是把「抓到官网」误当成「数字来自官网」，按代码规则驳回。团队约 30 人来自文章待核实的二手背景，与 solo_possible 反证并存，正文不得写成一个人能做的生意。",
    "vocal-remover": "官网可读、免费无付费墙；文章作者估算「百万美元级收入」无支付侧证据 ⇒ 正文只能写「作者估算、未获支付侧证实」。服务器成本 1500 美元/月同为文章引述的开发者自述，须标口径。",
}


def fetch_text(url):
    try:
        raw = A.http_get(url, timeout=30)
        text = A.strip_html(raw[0] if isinstance(raw, tuple) else raw)
    except Exception:
        text = ""
    if len(text) < 200:
        text = A.render_page(url) or ""
    return text


def main():
    os.makedirs(RAW_DIR, exist_ok=True)
    article_text = A.render_page(ARTICLE) or ""
    if len(article_text) < 3000:
        raise SystemExit("文章正文抓取不足：%d 字，终止" % len(article_text))
    # 原文快照清行尾空白只为过 git diff --check；引文本身在行内，逐字性不受影响。
    def clean(t):
        return "\n".join(line.rstrip() for line in t.splitlines()) + "\n"

    atomicio.write_text(os.path.join(RAW_DIR, "wechat_8Ml0F4k2RxQFhjVQNlB9Yw.txt"),
                        clean(article_text), newline="\n")

    official_text = {}
    for cid, (url, _facts) in OFFICIAL.items():
        text = fetch_text(url)
        official_text[cid] = text
        if text:
            atomicio.write_text(os.path.join(RAW_DIR, cid + ".txt"), clean(text), newline="\n")
        print("官网 %-16s %s -> %d 字" % (cid, url, len(text)))

    items = {}
    for cid, facts in ARTICLE_FACTS.items():
        for topic, quote in facts:
            if quote not in article_text:
                raise SystemExit("引文不在文章原文：%s / %s" % (cid, quote[:40]))
        entry = {
            "name": {"vocal-cut": "Vocal Cut", "loudly": "Loudly",
                     "vocal-remover": "Vocal Remover"}[cid],
            "article_url": ARTICLE,
            "official_url": OFFICIAL.get(cid, ("", []))[0],
            "source_kinds": ["official", "secondary"] if cid in OFFICIAL else ["secondary"],
            "caliber": "undisclosed",
            "verification": "founder",
            "checked_at": "2026-11-28",
            "checked_by": "ai-assisted-quote-check",
            "article_facts": [{"topic": t, "quote": q} for t, q in facts],
            "official_facts": [],
            "note": NOTES[cid],
        }
        if cid in OFFICIAL:
            for topic, quote in OFFICIAL[cid][1]:
                if quote not in official_text[cid]:
                    raise SystemExit("引文不在官网原文：%s / %s" % (cid, quote[:40]))
                entry["official_facts"].append({"topic": topic, "quote": quote})
        items[cid] = entry

    data = {
        "version": 1,
        "updated_at": "2026-11-28",
        "source_article": {
            "url": ARTICLE,
            "title": "一个人做的免费小工具，凭什么每月 1000 万访问",
            "author": "孟健AI编程",
            "published_at": "2026-11-23",
            "checked_at": "2026-11-28",
            "raw_path": "data/article_evidence_raw/wechat_8Ml0F4k2RxQFhjVQNlB9Yw.txt",
        },
        "items": items,
    }
    atomicio.write_json(OUT, data, indent=2)
    print("已写 %s，%d 条证据；文章 %d 字" % (OUT, len(items), len(article_text)))


if __name__ == "__main__":
    main()
