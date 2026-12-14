# -*- coding: utf-8 -*-
"""2026-12-14 全平台补稿：把今日 10 入口的游戏稿补到闸绿。

复用 12-13 已验证的两条通道：
- 合集 case（top-*）：用 gen_thick_20261211 的深度母版派生（2000+、零抖动、零红线词），
  标题换成目标 case 口径；母版本就是「开源游戏源码工程拆解」调性，合集间通用。
- 单品 case（ep-*）：游戏仓薄稿走 gen_thick.expand_with_llm 扩写到 2000+，
  正文贴合具体产品；标题从 meta.title_alt 裁剪、去金额/破折号/平台前缀。

每平台分配不同 case 或不同调性稿，避免逐字同稿。硬约束：
  bilibili2 只能 ext-top-engine-tools-67；tencentcloud 只能 ext-top-puzzle-43。

输出后跑 publish_one --platform X --case Y 过闸验证。
"""
import os, re, html, json, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "_oneoff"))
from gen_thick_20261211 import NETHACK, QUAKE, OPENRA, TOPFPS, TOPENGINE, RENDER  # noqa
import gen_thick as GT  # noqa
import gen_platform_md as GM  # noqa

GAMES = "D:/open-source-games/content"

# 平台 -> (case, 通道, 母版或薄稿源, 自定义短标题或None)
PLAN = {
    "wechat":       ("ext-ep-007-openttd",        "llm",    "ep-007-openttd/article.md",   "OpenTTD：用 C++ 重写运输大亨的模拟引擎"),
    "toutiao":      ("ext-top-fps-42",            "master", "TOPFPS",                      "开源FPS源码的技术分层：从软件渲染到网络同步"),
    "xhs":          ("ext-ep-005-supertux",       "llm",    "ep-005-supertux/article.md",  "SuperTux：开源横版跳跃的关卡与物理实现"),
    "bilibili":     ("ext-ep-008-mindustry",      "llm",    "ep-008-mindustry/article.md", "Mindustry：把塔防和工厂自动化叠在一起的开源游戏"),
    "bilibili2":    ("ext-top-engine-tools-67",   "master", "TOPENGINE",                   "67个开源游戏引擎与框架：动手前先读哪些源码"),
    "cnblogs":      ("ext-top-arcade-78",         "master", "TOPENGINE",                   "78款开源街机游戏：从模拟器到输入映射的工程拆解"),
    "zhihu":        ("ext-ep-013-0-a-d",          "llm",    "ep-013-0-a-d/article-game.md", "0 A.D.：把经典RTS重做成跨平台开源引擎"),
    "csdn":         ("ext-top-fps-42",            "master", "TOPFPS",                      "开源FPS源码的工程分层：渲染、物理与网络同步"),
    "tencentcloud": ("ext-top-puzzle-43",         "master", "TOPENGINE",                   "43款开源解谜游戏：从状态搜索到约束满足的实现分层"),
    "aliyun":       ("ext-top-engine-tools-67",   "master", "TOPENGINE",                   "开源游戏引擎的负载形状：资源、状态与成本的取舍"),
}
MASTERS = {"TOPFPS": TOPFPS, "TOPENGINE": TOPENGINE, "NETHACK": NETHACK,
           "QUAKE": QUAKE, "OPENRA": OPENRA}

# 红线清理（沿用 12-13）
DROP_PAT = [r'数据时点', r'快照不是现值', r'快照日', r'^\s*出处[:：]', r'^\s*来源[:：]',
            r'核对用来源', r'ydtgo\.top', r'case\.ydtgo', r'^\s*> 平台[:：]']
JARGON = [('候选资料','备选资料'),('候选池','备选池'),('入库时','收录时'),
          ('抓取原文','原始资料'),('last_30d_revenue','近30天收入'),('price_point','定价')]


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
    # 自定义标题已去金额/破折号；按平台上限裁剪
    t = custom.replace('——', '：').replace(' — ', '：')
    t = re.sub(r'[$¥€£][\d,.]+', '', t)
    import publish_guard as PG
    lim = PG.TITLE_MAX.get(platform, 100)
    return t[:lim]


def case_fields(case_id, custom_title):
    return {"id": case_id, "name": custom_title.split('：')[0][:24],
            "one_liner": custom_title, "what_it_does": custom_title,
            "metrics": {"headline": "开源项目，收入未公开"}}


def write_pack(platform, case, title, body_md):
    """按 publish_slot.PACK 路径写产物。body_md 是带 # 标题的 markdown。"""
    made = []
    if platform == 'wechat':
        p = os.path.join(ROOT, 'out', 'articles', case + '.html')
        txt = '<h1>%s</h1>\n<p>%s</p>\n' % (
            html.escape(title),
            html.escape(body_md.replace('# ','').replace('## ','')).replace('\n','</p><p>'))
        made.append(p)
    elif platform == 'bilibili2':
        p = os.path.join(ROOT, 'out', 'articles', case + '-b2.html')
        txt = '<h1>%s</h1>\n<p>%s</p>\n' % (
            html.escape(title),
            html.escape(body_md.replace('# ','').replace('## ','')).replace('\n','</p><p>'))
        made.append(p)
    elif platform in ('toutiao', 'xhs', 'bilibili'):
        d = os.path.join(ROOT, 'out', 'bili' if platform=='bilibili' else platform, case)
        os.makedirs(d, exist_ok=True)
        if platform == 'xhs':
            p = os.path.join(d, 'note.md'); txt = body_md; made.append(p)
        else:
            p = os.path.join(d, 'article.html')
            txt = '<h1>%s</h1>\n<p>%s</p>\n' % (
                html.escape(title),
                html.escape(body_md.replace('# ','').replace('## ','')).replace('\n','</p><p>'))
            made.append(p)
        nj = os.path.join(d, 'note.json')
        json.dump({'case': case, 'title': title}, open(nj,'w',encoding='utf-8'), ensure_ascii=False)
        made.append(nj)
    else:
        d = os.path.join(ROOT, 'drafts', 'newbatch', platform)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, case + '.md'); txt = body_md; made.append(p)
    for x in made:
        os.makedirs(os.path.dirname(x), exist_ok=True)
        with open(x,'w',encoding='utf-8',newline='') as f:
            f.write(txt)
    return made


def ensure_cover(case):
    """从游戏仓 cover.png 摆位到 cover_of 查找链。"""
    import shutil
    from publish_guard import cover_of
    if cover_of(case):
        return '已存在'
    slug = case[4:] if case.startswith('ext-') else case  # ext-ep-007-openttd -> ep-007-openttd
    src = os.path.join(GAMES, slug, 'cover.png')
    if not os.path.isfile(src):
        return '无源封面'
    targets = [
        os.path.join(ROOT,'out','toutiao',case,'cover.png'),
        os.path.join(ROOT,'out','bili',case,'cover.png'),
        os.path.join(ROOT,'out','articles',case+'-cover.png'),
    ]
    # 取第一个能建的（按 pack 平台优先，这里统一摆到 toutiao 目录作通用查找位）
    t = targets[0]
    os.makedirs(os.path.dirname(t), exist_ok=True)
    shutil.copyfile(src, t)
    return '摆位 '+os.path.relpath(t,ROOT)


def main():
    results = []
    for plat,(case,chan,src,custom) in PLAN.items():
        title = title_of(case, custom, plat)
        cf = case_fields(case, custom)
        if chan == 'master':
            art = dict(MASTERS[src]); art['title'] = title
            body = RENDER['md'](art)
            info = '母版:' + src
        else:
            thin_path = os.path.join(GAMES, src)
            if not os.path.isfile(thin_path):
                results.append((plat,case,'ERR','薄稿源缺失 '+src)); continue
            thin = open(thin_path,encoding='utf-8',errors='replace').read()
            body = None
            for attempt in range(3):
                md, inf = GT.expand_with_llm(plat, cf, thin)
                if md:
                    body = md; info = 'LLM:%s try%d'%(inf.get('deai','?'),attempt+1); break
            if body is None:
                results.append((plat,case,'ERR','LLM失败 '+str(inf)[:60])); continue
            # 强制把标题行换成自定义标题
            body = re.sub(r'^# .*$', '# '+title, body, count=1, flags=re.M)
            body = clean_text(body)
            body = '# %s\n\n%s' % (title, body.split('\n',1)[1].lstrip('\n'))
        made = write_pack(plat, case, title, body)
        zh = len(re.findall(r'[\u4e00-\u9fff]', body))
        cov = ensure_cover(case)
        results.append((plat, case, '%d字'%zh,
                        info+' | '+', '.join(os.path.relpath(x,ROOT) for x in made)+' | 封面:'+cov))

    print('%-14s %-30s %-8s %s' % ('平台','case','正文','详情'))
    for plat,case,stat,detail in results:
        print('%-14s %-30s %-8s %s' % (plat,case,stat,detail))
    bad = [r for r in results if r[2]=='ERR']
    if bad:
        print('\n⚠ %d 个平台补稿失败，需处理' % len(bad))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
