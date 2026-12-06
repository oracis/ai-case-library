# Learnings

Corrections, insights, and knowledge gaps captured during development.

---

## [LRN-20261206-001] correction

**Logged**: 2026-12-06T06:59:17Z
**Priority**: critical
**Status**: pending
**Area**: config

### Summary
把「无稿就补稿、闸红就改稿再发」当成可甩给用户的待办，而不是自己该立刻执行的硬规则。

### Details
用户问「还有什么平台没发」，我把 8 个没发平台里的「游戏稿空产物闸红」「无稿可发」全列成「得你定，我不擅自改」「要么重建要么改档期口径」，把补稿责任推回用户。用户纠正：「无稿补稿，这条规则，怎么又忘了？为什么要每次提醒？闸红，改稿，再发」。这条本就在项目红线第 6 条（有旧稿就在旧稿上改、没有就新写、不轮空）+ 第 7 条（先厚后薄，新 case 直接 2000+），第 30/31 条也强调薄稿重写厚再发。发稿 runbook 同样写明「没有现成文稿才按规则新写」。错误在于：把「空产物/无稿」误判成需要用户裁定的阻塞，实际它是触发「补稿」这一常规动作的信号。

### Suggested Action
选稿时若目标平台无现成可发稿或产物空壳闸红 ⇒ 默认动作是**补稿/改稿后再发**（按红线写厚稿、走官方通道改正文），不是停住问用户。只有这几类才需用户裁定：内容禁区（宗教/被否决稿）、已发布文章要不要改、删重复稿、批量改台账、git 提交推送、以及数字裁定（库里无此指标）。「无稿/闸红」本身不是停住理由。

### Metadata
- Source: user_feedback
- Related Files: .workbuddy/memory/MEMORY.md（红线 6/7/30/31）
- Tags: publish-rules, fifo, no-draft-backfill, gate-red
- Pattern-Key: publish.no_draft_backfill
- Recurrence-Count: 1
- First-Seen: 2026-12-06
- Last-Seen: 2026-12-06

---
