# -*- coding: utf-8 -*-
"""mausbot 发表成功补账：已发表列表按标题命中「MausBot：把电脑上的重复操作交给机器人」"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import toutiao_publish as T
T.mark_published_remote("mausbot", "", "send_existing_draft:已发表列表按标题命中MausBot")
print("marked mausbot published")
