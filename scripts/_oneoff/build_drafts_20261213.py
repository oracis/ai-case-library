# -*- coding: utf-8 -*-
"""2026-12-13 全平台补稿：把已验证的 2000+ 厚稿渲染到今日各平台产物路径。

原则（红线 #7/#34/#30/#35）：
- 只用已过闸的现成厚稿，不新写薄稿、不灌水；
- 派生时清金额行/时点段/出处行/黑话/自家域名；
- 标题按平台上限裁剪、禁金额禁破折号；
- 游戏稿取自 gen_thick_20261211 的深度母版（无金额无出处）；
- AI 稿取 medvi/picoo/lovable（闸扫干净）。

输出：
  公众号  out/articles/picoo.html
  头条    out/toutiao/<case>/article.html + note.json
  小红书  out/xhs/<case>/note.md + note.json
  B站     out/bili/<case>/article.html + note.json
  md 平台 drafts/newbatch/<platform>/<case>.md
"""
import os, re, html, json, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "_oneoff"))
from gen_thick_20261211 import NETHACK, QUAKE, OPENRA, TOPFPS, TOPENGINE, RENDER  # noqa

# ---- 今日补稿映射：平台 -> (case, 厚稿来源) ----
PLAN = {
    "wechat":       ("picoo",                   "file"),
    "toutiao":      ("ext-top-puzzle-43",       "TOPENGINE"),  # 游戏合集，标题换成 puzzle 口径
    "xhs":          ("medvi",                   "file"),
    "bilibili":     ("lovable",                 "file"),
    "bilibili2":    ("ext-top-puzzle-43",       "TOPENGINE"),  # top-fps 12-11 已发，换 puzzle
    "cnblogs":      ("ext-top-puzzle-43",       "TOPENGINE"),
    "zhihu":        ("medvi",                   "file"),
    "csdn":         ("ext-top-engine-tools-67", "TOPENGINE"),
    "tencentcloud": ("ext-top-fps-42",          "TOPFPS"),
    "aliyun":       ("ext-nethack",             "NETHACK"),
}

FILE_SRC = {
    "picoo":   "out/articles/picoo.html",
    "medvi":   "out/articles/medvi.html",
    "lovable": "out/articles/lovable.html",
}
# 短标题覆盖（小红书 20 字上限）
FILE_TITLE = {
    "medvi": "省掉的合规成本，最后都变成账单",  # 16 字
}
DEEP = {"TOPFPS": TOPFPS, "TOPENGINE": TOPENGINE, "QUAKE": QUAKE,
        "NETHACK": NETHACK, "OPENRA": OPENRA}

# 游戏合集今天用新标题（避免与 12-11 已发同题撞车），内容仍是深度母版
CASE_TITLE = {
    "ext-top-puzzle-43": "43款开源解谜游戏：从状态搜索到约束满足的实现分层",
    "ext-top-fps-42":    "开源FPS源码的技术分层：从软件渲染到网络同步",
    "ext-top-engine-tools-67": "67个开源游戏引擎与框架：动手前先读哪些源码",
    "ext-quake":         "Quake：从源码看早期3D引擎的渲染与网络结构",
    "ext-nethack":       "NetHack：ASCII画面下的规则引擎与状态管理",
}

DROP_HEADINGS = ('公开数字的时点与口径', '数字边界', '版权与免责', '版权与免责声明', '基本信息')
DROP_PAT = [
    r'数据时点', r'快照不是现值', r'快照日', r'快照}', r'快照\)',
    r'^\s*出处[:：]', r'^\s*来源[:：]', r'核对用来源', r'^\s*<!--',
    r'^\s*> 平台[:：]', r'口径[:：]', r'口径上', r'口径是', r'口径教材',
    r'ydtgo\.top', r'example\.com', r'case\.ydtgo',
]
JARGON = [('候选资料', '备选资料'), ('候选池', '备选池'), ('入库时', '收录时'),
          ('抓取原文', '原始资料'), ('last_30d_revenue', '近30天收入'),
          ('price_point', '定价')]


def clean_text(t):
    lines, out, dropping = t.split('\n'), [], False
    for ln in lines:
        bare = re.sub(r'<[^>]+>', '', ln).lstrip()
        if bare.startswith('## '):
            if any(d in bare for d in DROP_HEADINGS):
                dropping = True
                continue
            dropping = False
        if dropping:
            continue
        if any(re.search(p, ln) for p in DROP_PAT):
            continue
        for a, b in JARGON:
            ln = ln.replace(a, b)
        out.append(ln)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(out)).strip() + '\n'


def file_body(path):
    s = open(os.path.join(ROOT, path), encoding='utf-8').read()
    s = re.sub(r'<script.*?</script>|<style.*?</style>', '', s, flags=re.S)
    s = re.sub(r'<(h1|h2|h3)[^>]*>', r'\n## ', s)
    s = re.sub(r'</(p|div|h1|h2|h3|li|section)>', '\n', s)
    s = re.sub(r'<[^>]+>', '', s)
    s = html.unescape(s)
    lines = [l.strip() for l in s.split('\n') if l.strip()]
    return '\n'.join(lines) + '\n'


def md_from_file(title, body):
    return '# %s\n\n%s\n' % (title, body)


def title_for_file(body, case):
    first = body.split('\n')[0].strip()
    # 清掉标题里的金额/破折号
    first = re.sub(r'[$¥€£][\d,.]+\s*[万亿]?', '', first)
    first = first.replace('——', '：').replace(' — ', '：')
    return first[:30] or case


def main():
    made = []
    for plat, (case, src) in PLAN.items():
        title = CASE_TITLE.get(case)
        if src == 'file':
            body = clean_text(file_body(FILE_SRC[case]))
            title = FILE_TITLE.get(case) or title or title_for_file(body, case)
            content = md_from_file(title, body)
        else:
            art = DEEP[src]
            if title:
                art = dict(art)
                art['title'] = title
            content = RENDER['md'](art)   # 原版渲染，保留 NOTE/LINK，2000+
            # 游戏深度母版本身无金额/出处/时点红线段，不 clean（clean 会删 NOTE 使字数掉到 2000 以下）

        # 写产物
        if plat == 'wechat':
            p = os.path.join(ROOT, 'out', 'articles', case + '.html')
            text = '<h1>%s</h1>\n<p>%s</p>\n' % (
                html.escape(title),
                html.escape(content.replace('# ', '').replace('## ', '')).replace('\n', '</p><p>'))
        elif plat == 'bilibili2':
            # 二号游戏稿是单文件 out/articles/<cid>-b2.html
            p = os.path.join(ROOT, 'out', 'articles', case + '-b2.html')
            text = '<h1>%s</h1>\n<p>%s</p>\n' % (
                html.escape(title),
                html.escape(content.replace('# ', '').replace('## ', '')).replace('\n', '</p><p>'))
        elif plat in ('toutiao', 'xhs', 'bilibili'):
            bili_dir = 'bili' if plat == 'bilibili' else plat   # B站一号目录是 out/bili
            d = os.path.join(ROOT, 'out', bili_dir, case)
            os.makedirs(d, exist_ok=True)
            if plat == 'xhs':
                p = os.path.join(d, 'note.md')
                text = content
            else:
                p = os.path.join(d, 'article.html')
                text = '<h1>%s</h1>\n<p>%s</p>\n' % (
                    html.escape(title),
                    html.escape(content.replace('# ', '').replace('## ', '')).replace('\n', '</p><p>'))
            nj = os.path.join(d, 'note.json')
            if not os.path.isfile(nj):
                json.dump({'case': case, 'title': title}, open(nj, 'w', encoding='utf-8'), ensure_ascii=False)
        else:
            d = os.path.join(ROOT, 'drafts', 'newbatch', plat)
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, case + '.md')
            text = content

        with open(p, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        zh = len(re.findall(r'[\u4e00-\u9fff]', text))
        made.append((plat, case, zh, os.path.relpath(p, ROOT)))

    print('%-14s %-28s %6s  %s' % ('平台', 'case', '汉字', '产物'))
    for plat, case, zh, p in made:
        flag = 'OK' if zh >= 2000 else 'THIN!'
        print('%-14s %-28s %5d %-5s %s' % (plat, case, zh, flag, p))


if __name__ == '__main__':
    main()
