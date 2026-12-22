"""一次性：把游戏仓 ep-019-vvvvvv 同步到案例库，让6平台游戏池能选到。稳定名复用。

2026-12-22 固化（标题序号 + 通用几何封面事故）：
  * 标题以 `data/toutiao_titles.json[CID]["title"]` 为单一源，同步时强制归一
    h1 / md 首行（禁止把游戏仓「游戏厅第N期：…」直接拷进案例库）；
  * 封面同步前过 `publish_guard.is_placeholder_cover()`，命中标准库几何占位图
    直接拒绝写盘、退出码非零（不许再拿占位图铺 6 个平台）。
"""
import os, json, shutil, sys, re
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import publish_guard as G
GAMES = "D:/open-source-games"
CID = "ext-ep-019-vvvvvv"
SLUG = "ep-019-vvvvvv"

def normalize_html_h1(text, title):
    """只把首个 <h1> 内容归一到标题表，其余 HTML 原样；找不到即拒绝。"""
    out, n = re.subn(r"(<h1[^>]*>).*?(</h1>)",
                     lambda m: m.group(1) + title + m.group(2),
                     text, count=1, flags=re.S)
    if n != 1:
        raise SystemExit("article-free.html 找不到 h1，拒绝同步")
    return out


def normalize_md_h1(text, title):
    """只把首行 `# ` 标题归一到标题表，其余正文原样；找不到即拒绝。"""
    out, n = re.subn(r"^# .*$", "# " + title, text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("article-free.md 找不到 `# ` 标题行，拒绝同步")
    return out


def main():
    # 1) toutiao_titles.json 加条目（game_all 读它）；已存在则以现有标题为准
    tp = os.path.join(ROOT, "data", "toutiao_titles.json")
    with open(tp, "r", encoding="utf-8") as f:
        titles = json.load(f)
    if CID not in titles:
        titles[CID] = {
            "title": "VVVVVV，没有跳跃键的跳跃游戏",
            "summary": "Terry Cavanagh 2010 年的独立平台跳跃游戏，没有跳跃键、按一键反转重力，天花板变地板。源码 2020 年开放、自定义许可，含关卡与文本但图像美术音乐仍专有，2.0 做过 C++ 移植、2.2 做过 SDL2 移植。"
        }
        with open(tp, "w", encoding="utf-8", newline="") as f:
            json.dump(titles, f, ensure_ascii=False, indent=2)
        print("toutiao_titles.json: 加", CID)
    else:
        print("toutiao_titles.json: 已存在")
    TITLE = titles[CID]["title"]
    if G.TITLE_EPISODE.search(TITLE):
        raise SystemExit("标题表里仍带期号，拒绝同步: %s" % TITLE)

    # 2) wechat html ← 游戏仓 article-free.html（标题强制归一到标题表）
    src_free = os.path.join(GAMES, "content", SLUG, "article-free.html")
    free = open(src_free, encoding="utf-8").read()
    html_txt = normalize_html_h1(free, TITLE)
    with open(os.path.join(ROOT, "out", "articles", CID + ".html"),
              "w", encoding="utf-8", newline="") as f:
        f.write(html_txt)
    # toutiao build 读 out/articles/<cid>.md（不是 html），同步 free md 并归一首行
    src_md = os.path.join(GAMES, "content", SLUG, "article-free.md")
    md = open(src_md, encoding="utf-8").read()
    md = normalize_md_h1(md, TITLE)
    with open(os.path.join(ROOT, "out", "articles", CID + ".md"),
              "w", encoding="utf-8", newline="") as f:
        f.write(md)
    print("wechat html + toutiao md: 已同步（标题=%s）" % TITLE)

    # 3) b2.html ← 产品说明标题版（同一标题表，不再另起一套）
    b2 = normalize_html_h1(html_txt, TITLE)
    with open(os.path.join(ROOT, "out", "articles", CID + "-b2.html"),
              "w", encoding="utf-8", newline="") as f:
        f.write(b2)
    print("b2 html: 已同步（产品说明标题）")

    # 4) cover ← 游戏仓封面（占位图闸）
    src_cover = os.path.join(GAMES, "content", SLUG, "cover.png")
    if G.is_placeholder_cover(src_cover):
        raise SystemExit("游戏仓封面命中通用几何占位图，拒绝同步: %s" % src_cover)
    shutil.copyfile(src_cover,
                    os.path.join(ROOT, "out", "articles", CID + "-cover.png"))
    print("cover: 已同步（非占位图）")

    print("DONE")


if __name__ == "__main__":
    main()
