# -*- coding: utf-8 -*-
"""berace 发表成功补账：已发表列表按标题命中「BERACE：赛事预测产品的工程账」"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import toutiao_publish as T
T.mark_published_remote("berace", "", "send_existing_draft:已发表列表按标题命中BERACE")
print("marked berace published")
