#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云开发者社区「推广引流」内容闸（2026-12-22 用户「看看腾讯云的要求」落地）。

官方依据（2026-12-22 联网核对）：
  · 《腾讯云开发者社区内容推荐审核规范》(cloud.tencent.com/developer/article/2369320)
    零容忍第 6 条「推广引流内容：包括纯为推广引流的硬广内容，以及在正文以外
    添加导流话术、二维码图片等『添加剂』的内容」；不鼓励「大量 AI 生成的内容」
    「灌水内容、技术无关的内容」。
  · 《腾讯云技术社区投稿指南》(developer.cloud.tencent.com/article/1005129)
    「投稿文章中不能包含商业推广信息、公众号二维码和联系信息等推广内容」；
    标签不放具体产品名或品牌名；配图与文章耦合紧密。
  · 《关于调整腾讯云产品推广内容审核策略的通知》(article/1542110)
    「除官方外，文章内只有活动信息，无技术干货信息的不予审核通过」。

此前 `publish_one._gate_genre` 只查标题金额词，放过了一整篇围绕第三方商业工具
展开的「产品宣传」稿（2026-12-22 的 2818056「SketchUp 文件版本转换工具」，
正文首行全大写产品名直出 + 「下载型工具」「免费试用」「提交文件，拿到结果」
+ 摘要取首段，被机审判「内容包含广告/引流信息」）。

本模块只读、零依赖，把官方规范中**可判定的推广引流形态**落成判据：
  1) 首段全大写产品名直出（品牌宣传开场，而非工程问题切入）；
  2) 下载/试用/体验/官网等工具导流话术；
  3) 商业工具运营话术（下载型工具、转化率、获客等与纯技术实践无关的表述）；
  4) 摘要命中上述任一形态。

口径：只拦「像在介绍/推广一个具体产品」的形态，不拦正常技术文章中偶尔
出现的 MRR / 官网等中性词（2026-12-19~21 四篇过审稿回归验证零误伤）。
"""
import re

# ① 首段全大写品牌名直出：如 "DOWNCONVERT SKETCHUP FILES 是面向…的工具"
_ALL_CAPS_OPEN = re.compile(
    r"^\s*[A-Z0-9][A-Z0-9 ._\-]{4,}\s*(?:是|为|提供|面向|专注|主打)",
    re.M)

# ② 明确的下载 / 试用 / 导流话术（过审稿零命中）
_PROMO_PHRASES = (
    "下载型工具", "免费试用", "立即下载", "点击下载", "立即体验",
    "在线使用", "提交文件，拿到结果", "访问官网", "前往官网",
    "限时优惠", "优惠码", "折扣码", "立即购买", "注册即送",
    "一键下载", "免费版", "升级到付费",
)

# ③ 商业工具运营视角（与「技术实践/原理解析/架构设计」三类鼓励方向无关）
_OPS_PHRASES = (
    "转化率", "获客门槛", "获客成本", "拉新", "用户粘性",
    "市场天花板", "市场容量", "护城河", "定价锚点",
)


def _hits(text):
    found = []
    if _ALL_CAPS_OPEN.search(text or ""):
        found.append("首段全大写产品名直出（品牌宣传开场）")
    for p in _PROMO_PHRASES:
        if p in (text or ""):
            found.append("导流/使用话术「%s」" % p)
    for p in _OPS_PHRASES:
        if p in (text or ""):
            found.append("商业运营话术「%s」" % p)
    return found


def scan(title="", body="", abstract=""):
    """只读扫描，返回命中说明列表；空列表 = 通过。"""
    out = []
    if _ALL_CAPS_OPEN.search(title or ""):
        out.append("标题全大写产品名直出")
    for reason in _hits(body):
        out.append("正文：" + reason)
    for reason in _hits(abstract):
        out.append("摘要：" + reason)
    return out


def check(title="", body="", abstract=""):
    """返回 (ok, reason)。供 publish_one 的闸直接调用。"""
    hits = scan(title, body, abstract)
    if hits:
        return False, "腾讯云内容规范禁推广引流：%s ⇒ 改为纯技术实践/原理/架构视角，去掉产品名开场与下载试用话术" % "；".join(hits[:4])
    return True, "无产品宣传/导流形态"
