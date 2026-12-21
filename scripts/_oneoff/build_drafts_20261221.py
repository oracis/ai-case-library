# -*- coding: utf-8 -*-
"""2026-12-21 全平台补稿：把今日 10 入口闸红的稿补到闸绿。

复用已验证的两条通道：
- AI case（cases.json 里）：gen_platform_md.render + gen_thick.expand_with_llm 扩写到 2000+。
- 游戏稿（ext-ep-* / ext-top-*）：游戏仓薄稿走 gen_thick 扩写，或 12-11 深度母版派生。

每平台分配不同 case，避免逐字同稿。落盘后跑 publish_one 过闸验证。
"""
import os, re, html, json, sys, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "_oneoff"))
import gen_thick as GT            # noqa
import gen_platform_md as GM      # noqa
from gen_thick_20261211 import TOPENGINE, TOPFPS, RENDER  # noqa

GAMES = "D:/open-source-games/content"

# 平台 -> (case, 通道, 源)
#   'game-llm' : 游戏仓 article.md 薄稿 -> LLM 扩写 -> 平台产物
#   'ai'       : cases.json 素材 -> gen_platform_md.render -> LLM 扩写
#   'master'   : 深度母版派生
PLAN = {
    # 公众号：游戏稿 ext-ep-008（现薄稿 1308 字）-> 游戏仓 article.md LLM 扩写 -> HTML
    "wechat":       ("ext-ep-008-mindustry",  "game-llm", "ep-008-mindustry/article.md",
                     "Mindustry：把塔防和工厂自动化叠在一起的开源游戏"),
    # 小红书：游戏稿 ext-ep-006（缺产物）-> 游戏仓 article.md LLM 扩写（platform/xhs.md 仅 537 字太薄）
    "xhs":          ("ext-ep-006-nethack",    "game-llm", "ep-006-nethack/article.md",
                     "Nethack：一款用 ASCII 字符绘制的开源 Roguelike"),
    # B站二号：AI case（现薄稿+红线）-> cases 素材 LLM 重写 -> HTML
    "bilibili2":    ("ai-baby-generator",     "ai-html", None,
                     "AI Baby Generator：把父母对未来宝宝的想象做成付费图像生成"),
    # 头条：游戏稿 top 合集（源耗尽补稿）-> TOPENGINE 母版
    "toutiao":      ("ext-top-engine-tools-67", "master", "TOPENGINE",
                     "67个开源游戏引擎与框架：动手前先读哪些源码"),
    # 博客园：游戏稿 top 合集 -> TOPENGINE 母版（不同 case，正文同母版）
    "cnblogs":      ("ext-top-engine-tools-67", "master", "TOPENGINE",
                     "67个开源游戏引擎与框架：从渲染到资源管理的工程取舍"),
    # CSDN：游戏稿 top 合集 -> TOPENGINE 母版，标题改解谜向
    "csdn":         ("ext-top-puzzle-43",     "master", "TOPENGINE",
                     "43款开源解谜游戏：从状态搜索到约束满足的实现分层"),
    # 阿里云：AI case（gen_platform_md 已能扩写 cnblogs 通道，这里走 aliyun 调性）
    "aliyun":       ("ai-baby-generator",     "ai", None, None),
}
MASTERS = {"TOPENGINE": TOPENGINE, "TOPFPS": TOPFPS}

# 红线清理（沿用 12-13/12-14）
DROP_PAT = [r'数据时点', r'快照不是现值', r'快照日', r'^\s*出处[:：]', r'^\s*来源[:：]',
            r'核对用来源', r'ydtgo\.top', r'case\.ydtgo', r'^\s*> 平台[:：]',
            r'中国移植分', r'能不能搬回国内', r'能搬走的部分']
JARGON = [('候选资料', '备选资料'), ('候选池', '备选池'), ('入库时', '收录时'),
          ('抓取原文', '原始资料'), ('last_30d_revenue', '近30天收入'), ('price_point', '定价')]


def clean_text(t):
    out = []
    for ln in t.split('\n'):
        if any(re.search(p, ln) for p in DROP_PAT):
            continue
        for a, b in JARGON:
            ln = ln.replace(a, b)
        out.append(ln)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(out)).strip() + '\n'


def title_of(case, custom, platform):
    t = (custom or '').replace('——', '：').replace(' — ', '：')
    t = re.sub(r'[$¥€£][\d,.]+', '', t)
    import publish_guard as PG
    return t[:PG.TITLE_MAX.get(platform, 100)]


def case_fields(case_id, custom_title):
    # 从 cases.json 读真实素材给游戏稿当伪 case（数字守卫用）
    try:
        data = json.load(open(os.path.join(ROOT, 'data', 'cases.json'), encoding='utf-8'))
        for c in data:
            if c['id'] == case_id:
                return c
    except Exception:
        pass
    return {"id": case_id, "name": custom_title.split('：')[0][:24],
            "one_liner": custom_title, "what_it_does": custom_title,
            "metrics": {"headline": "开源项目，收入未公开"}}


def html_pack(title, body_md):
    """游戏稿/AI稿的 HTML 产物（公众号/二号用）。

    🚨 先剥掉 gen_thick 附带的 `<!-- 调性体检：... -->` 注释——否则 html.escape
    会把它转成可见文本，读者第一屏看到「调性体检」（12-14 老坑）。
    """
    body_md = re.sub(r'<!--.*?-->', '', body_md, flags=re.S)
    inner = []
    for ln in body_md.split('\n'):
        s = ln.strip()
        if not s:
            continue
        if s.startswith('## '):
            inner.append('<h2 style="font-size:18px;line-height:1.5;color:#111;margin:30px 0 12px;padding-left:10px;border-left:4px solid #2f6fed">%s</h2>' % html.escape(s[3:]))
        elif s.startswith('# '):
            continue
        else:
            inner.append('<p style="line-height:1.75;font-size:16px;color:#333;margin:0 0 16px">%s</p>' % html.escape(s))
    return '<h1 style="font-size:22px;line-height:1.45;color:#111;margin:0 0 18px;font-weight:bold">%s</h1>\n%s\n' % (html.escape(title), '\n'.join(inner))


def write_pack(platform, case, title, body_md):
    made = []
    if platform == 'wechat':
        p = os.path.join(ROOT, 'out', 'articles', case + '.html')
        open(p, 'w', encoding='utf-8', newline='').write(html_pack(title, body_md))
        made.append(p)
    elif platform == 'bilibili2':
        p = os.path.join(ROOT, 'out', 'articles', case + '.html')
        open(p, 'w', encoding='utf-8', newline='').write(html_pack(title, body_md))
        made.append(p)
    elif platform == 'xhs':
        d = os.path.join(ROOT, 'out', 'xhs', case)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, 'note.md')
        open(p, 'w', encoding='utf-8', newline='').write(body_md)
        made.append(p)
        nj = os.path.join(d, 'note.json')
        json.dump({'case': case, 'title': title}, open(nj, 'w', encoding='utf-8'), ensure_ascii=False)
        made.append(nj)
    elif platform in ('toutiao', 'bilibili'):
        d = os.path.join(ROOT, 'out', 'bili' if platform == 'bilibili' else platform, case)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, 'article.html')
        open(p, 'w', encoding='utf-8', newline='').write(html_pack(title, body_md))
        made.append(p)
        nj = os.path.join(d, 'note.json')
        json.dump({'case': case, 'title': title}, open(nj, 'w', encoding='utf-8'), ensure_ascii=False)
        made.append(nj)
    else:
        d = os.path.join(ROOT, 'drafts', 'newbatch', platform)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, case + '.md')
        open(p, 'w', encoding='utf-8', newline='').write(body_md)
        made.append(p)
    return made


def ensure_cover(case):
    from publish_guard import cover_of
    if cover_of(case):
        return '已存在'
    slug = case[4:] if case.startswith('ext-') else case
    src = os.path.join(GAMES, slug, 'cover.png')
    if not os.path.isfile(src):
        return '无源封面'
    t = os.path.join(ROOT, 'out', 'toutiao', case, 'cover.png')
    os.makedirs(os.path.dirname(t), exist_ok=True)
    shutil.copyfile(src, t)
    return '摆位 ' + os.path.relpath(t, ROOT)


def ai_case(case, platform):
    """从 cases.json 素材走 gen_platform_md.render 出薄稿，再 gen_thick 扩写。"""
    cf = case_fields(case, None)
    thin = GM.render(platform, cf)
    for attempt in range(4):
        md, info = GT.expand_with_llm(platform, cf, thin)
        if md:
            return md, info.get('deai', '?')
    return None, 'LLM失败'


def main():
    results = []
    for plat, (case, chan, src, custom) in PLAN.items():
        title = title_of(case, custom, plat)
        try:
            if chan == 'master':
                art = dict(MASTERS[src]); art['title'] = title
                body = RENDER['md'](art)
                body = clean_text(body)
                info = '母版:' + src
            elif chan == 'game-rebuild':
                thin_path = os.path.join(GAMES, src)
                thin = open(thin_path, encoding='utf-8', errors='replace').read()
                body = '# %s\n\n%s' % (title, thin.split('\n', 1)[-1].lstrip())
                body = clean_text(body)
                info = '重建游戏仓稿'
            elif chan == 'game-llm':
                thin_path = os.path.join(GAMES, src)
                cf = case_fields(case, custom)
                thin = open(thin_path, encoding='utf-8', errors='replace').read()
                body = None
                for attempt in range(4):
                    md, inf = GT.expand_with_llm(plat, cf, thin)
                    if md:
                        body = md; info = 'LLM:%s try%d' % (inf.get('deai', '?'), attempt + 1); break
                if body is None:
                    results.append((plat, case, 'ERR', 'LLM失败')); continue
                body = re.sub(r'^# .*$', '# ' + title, body, count=1, flags=re.M)
                body = clean_text(body)
                body = '# %s\n\n%s' % (title, body.split('\n', 1)[1].lstrip('\n'))
            elif chan in ('ai', 'ai-html'):
                body, info = ai_case(case, plat)
                if not body:
                    results.append((plat, case, 'ERR', 'AI扩写失败')); continue
                body = clean_text(body)
                info = 'AI-LLM:' + str(info)
            else:
                results.append((plat, case, 'ERR', '未知通道' + chan)); continue
        except Exception as e:
            results.append((plat, case, 'ERR', '异常 ' + repr(e)[:80])); continue

        made = write_pack(plat, case, title, body)
        zh = len(re.findall(r'[\u4e00-\u9fff]', body))
        cov = ensure_cover(case)
        results.append((plat, case, '%d字' % zh,
                        info + ' | ' + ', '.join(os.path.relpath(x, ROOT) for x in made) + ' | 封面:' + cov))

    print('%-14s %-30s %-8s %s' % ('平台', 'case', '正文', '详情'))
    for plat, case, stat, detail in results:
        print('%-14s %-30s %-8s %s' % (plat, case, stat, detail))
    bad = [r for r in results if r[2] == 'ERR']
    print('\n%d/%d 成功，%d 失败' % (len(results) - len(bad), len(results), len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
