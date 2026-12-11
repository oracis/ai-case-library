# -*- coding: utf-8 -*-
"""今日发布：把深度稿里的红线段落清掉（#30 出处行 / #35 时点口径段 / 版权段 / 来源注释）。
只删不改：删整节、删含红线标记的行；不改写正文观点。保留字数 2000+。
"""
import sys, re, os

DROP_HEADINGS = (
    '公开数字的时点与口径', '数字边界', '版权与免责', '版权与免责声明',
)
DROP_LINE_PAT = (
    r'数据时点', r'快照不是现值', r'快照}', r'快照\)', r'快照，', r'快照日',
    r'TrustMRR', r'支付网关 API 直读', r'来源[:：]', r'核对用来源',
    r'^\s*<!--', r'^\s*> 平台[:：]', r'口径[:：]', r'口径上', r'口径是',
    r'^\s*- 月度经常性收入', r'^\s*- 近 30 天收入', r'^\s*- 累计收入',
)


def scrub(text):
    lines = text.split('\n')
    out = []
    dropping = False
    for ln in lines:
        if ln.startswith('## '):
            title = ln[3:].strip()
            if any(d in title for d in DROP_HEADINGS):
                dropping = True
                continue
            dropping = False
        if dropping:
            continue
        if any(re.search(p, ln) for p in DROP_LINE_PAT):
            continue
        out.append(ln)
    text = '\n'.join(out)
    text = re.sub(r'\n{3,}', '\n\n', text).strip() + '\n'
    return text


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('dst')
    a = ap.parse_args()
    t = open(a.src, encoding='utf-8').read()
    s = scrub(t)
    with open(a.dst, 'w', encoding='utf-8', newline='') as f:
        f.write(s)
    zh = len(re.findall(r'[\u4e00-\u9fff]', s))
    print(f'{a.dst} 中文={zh} bytes={os.path.getsize(a.dst)}')
    print('  残余检查: 数据时点段=%s 出处行=%s 来源注释=%s' % (
        '数据时点' in s or '快照不是现值' in s,
        bool(re.search(r'出处[:：].*官网|依据.*官方来源', s)),
        'TrustMRR' in s or 'trustmrr.com' in s,
    ))


if __name__ == '__main__':
    main()
