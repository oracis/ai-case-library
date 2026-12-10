# -*- coding: utf-8 -*-
"""扩写 gojiberryai-v2 腾讯云稿到 2000+（2026-12-10）。纯工程，无引流/金额。"""
import re
import sys

ROOT = "D:/ai-case-library"
sys.path.insert(0, ROOT + "/scripts")
from atomicio import write_text  # noqa: E402

p = ROOT + "/drafts/newbatch/tencentcloud/gojiberryai-v2.md"
s = open(p, encoding="utf-8").read()

extra = """## 为什么误报比漏报更难处理

这类系统上线后，最先暴露的问题往往不是抓不到，而是抓到太多不该算数的东西。漏报只是少了一次机会，误报却会触发错误的对外动作，代价高得多，也更难在事后解释。

一个典型来源是时间的错位。公开页面上的信息常常没有明确的发生时间：头衔改了，但页面没有写哪天改的；岗位上线了，却分不清是新开还是长期挂着。采集时间被当成事件发生时间，是这类系统最常见的偏差。修正的办法是把两个时间字段分开存——观测时间与事件时间各自记录，前者用于调度去重，后者用于衰减计算，两者不能互相替代。

另一个来源是信号强度被高估。单一页面的孤证，和多个独立来源交叉印证同一件事，置信度本不该相同。工程上要给每个来源定权重、给交叉印证留加权逻辑，并对只有一个弱来源支撑的信号设一道最低门槛——宁可少送一条，也别把孤证当事实往下游推。

还有一类误报来自实体归一的连锁错误。前面说过合并要可回溯，这里补充它为什么关键：一旦把两家公司错误合并，之后所有挂在这条实体下的事件都会串到一处，而且系统不会报错、只会安静地产出一份看起来正常的错误结果。这类错误只能靠合并可拆分加定期抽检兜住，没有一次性修复的捷径。

"""

anchor = "## 归纳：这条管道的骨架"
assert anchor in s
s = s.replace(anchor, extra + anchor, 1)

blocks = {
    "引流": r"微信|weixin|公众号|QQ\s*群|扫码|加群|私聊",
    "交易": r"领红包|免费领取|下单|购买链接|付费咨询|充值",
    "网赚": r"月入|躺赚|暴富|被动收入|搞钱|网赚|回本",
    "官网链": r"trustmrr\.com|官网\s*https?://",
}
for k, pat in blocks.items():
    hits = re.findall(pat, s, re.I)
    assert not hits, (k, hits[:3])

money = re.findall(r"[$¥€£]\s*\d|\d[\d,.]*\s*(美元|万|亿|MRR|ARR|收入|营收)", s)
assert len(money) <= 3, money
plain = re.sub(r"\s", "", s)
print("字数", len(plain), "金额", len(money))
assert len(plain) >= 2000
write_text(p, s, newline="")
print("written")
