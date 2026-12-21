# B站 `send-draft --case` 认亲失败排查结论（viktor 案例）

> 适用：`bilibili_publish.py send-draft --case <id>` 报「草稿箱里没有属于 X 的草稿」时，先按本文排查，**不要急着改认亲函数**。
> 本文件由 2026-12-21 viktor 稿排查沉淀；相关决策链见 `docs/CHANGELOG.md` #375（B站二号纳入复核）/ #381–#383（A 层重发与流程成文）/ #384（封面清理），判据见 `docs/AUDIT_RECHECK.md`、重发流程见 `docs/REPUBLISH_FLOW.md`。
> **核心结论**：这次「认亲失败」**不是 bug**——认亲函数两级匹配都正常，失败是剔重逻辑在保护「不重复发已发稿」，外加我最初把账号和草稿来源判断错了。改代码前必须先厘清事实。

**排查四图总览**（过程视角①–③，结论视角④）：

![排查四图总览](diagrams/bili-case-match-overview.svg)

## 1. 现象

`send-draft --case viktor` 报：

```
✗ 草稿箱里没有属于 viktor 的草稿（标题既不等于《Viktor：住进 Slack 的 AI 同事》，也不含 case 名）
```

第一反应是「认亲 bug：脚本按 case 名匹配不上草稿标题」。**这个判断是错的。**

## 2. 排查链（按顺序做，别跳步）

本次 viktor 排查的真实轨迹（每步带实测数据）：

![viktor 真实排查轨迹](diagrams/bili-case-match-trace.svg)

### 2.1 先验证认亲函数本身——它是好的

纯函数 `_match_case_draft(pool, cid, want_title)` 两级匹配：① 标题精确等于预期标题；② 标题含 case 名。实测 viktor：

| 项 | 值 |
|---|---|
| `case_title('viktor', html)` | `Viktor：住进 Slack 的 AI 同事` |
| 真实草稿标题 | `Viktor：住进 Slack 的 AI 同事` |
| `_norm_title` 后精确相等 | **True**（一级命中）|
| `viktor in 标题` | **True**（二级也命中）|

`_norm_title(s) = re.sub(r"\s+", "", s.lower())`——大小写、空白都归一，匹配没问题。**认亲函数排除。**

### 2.2 认亲发生在剔重之后——pool 里早已没它

`send_draft()` 的顺序是：拉草稿箱 → ①按 manifest published 剔 → ②FIFO 剔重（`fifo_dedupe`） → ③内容禁区剔 → ④才 `_pick_target_draft` 认亲。写个诊断脚本逐步打印 `350472` 是否还在 pool：

```
草稿箱总数: 26 | 350472在: True
①按published剔后: 24 | 350472在: False   ← 在这里消失
```

**viktor 标题在一号 manifest 里是 published，被①正常剔除**——它早就发过了，不该再发。认亲时 pool 里没有它，当然报「没有属于 viktor 的草稿」。**这是正确行为，不是 bug。**

### 2.3 账号归属：一号 9223 vs 二号 9224

B站一号/二号是**两个账号**，靠端口 + profile 切换，写错账比报错更危险：

| 账号 | 端口 | profile | `_plat()` 返回值 |
|---|---|---|---|
| 一号 | 9223（默认）| `chrome-debug-profile` | `bilibili` |
| 二号 | 9224 | `chrome-bili2-profile` | `bilibili2` |

`_plat()` 按 `PUB_PORT == 9224` 判定，`PUB_PORT = int(os.environ.get("CDP_BILI_PORT", 9223))`。`send-draft` 子命令**没有 `--port` 参数**，只能靠环境变量：

```bash
CDP_BILI_PORT=9224 CDP_PLAT_PROFILE="C:/Users/DELL/chrome-bili2-profile" \
  python -X utf8 scripts/bilibili_publish.py send-draft --case <id> --dry
```

实测：
- 一号 9223：viktor 被 published 剔重 → 报「没有属于 viktor 的草稿」。✅ 正确（已发过）。
- 二号 9224：草稿箱只有 2 条（ai-voice-calls、chatsell-co），**根本没有 viktor 草稿** → 报「全是已发表案例旧稿」。✅ 正确。

### 2.4 草稿 aid 会被反复更新/消费——不能当「本次新建」的证据

`bili_drafts.json` 里 viktor 的 note 串：`350233 → 350472`，末尾还有 `verified_at=2026-10-19`、`evidence=read_page_verify`。说明：

- `350472` 是 **2026-10-05 那次发表的草稿 aid**，被草稿账反复补登更新，不是本次重发新建的。
- 草稿被发布动作消费后 aid 会重分配，旧 aid 两边都读不到（`draft/view` 报 `47030 已失效`）——这是**发布成功的正常表现**，不是失败（见 `probe_aid_state` 的 `consumed` 判据）。

## 3. 真相时间线（viktor）

| 时间 | 事件 |
|---|---|
| 2026-10-05 12:11 | viktor 在**一号 bilibili** 发表成功：`remote_id=53298456`、`published_at=2026-10-05` |
| 2026-10-19 | 草稿账补登 `read_page_verify`，确认公开页正文 |
| 12-21 重发流程 | 误把一号的 350472 当成「本次新建的二号待发草稿」，删了旧 350233、清了 bilibili2 失效指针 |
| 12-21 排查 | 一号 `cv53298456` 公开页 HTTP 200 + API 含标题，确认已发；`bilibili2` 那条 rejected 是历史重复登记，从未在二号发过 |

**结论**：viktor 业务已完成（一号已发）。`bilibili2` 的 rejected 行与 `bilibili` 的 published 行是同一篇稿的两个平台登记，不是待发稿。什么都不用做。

四路证据如何汇流到这个结论：

![排查结论证据收敛图](diagrams/bili-case-match-evidence.svg)

## 4. 方法论：以后遇到「认亲失败」怎么查

六步排查法（前五步查清事实，最后一步才动手）：

![6 步排查法](diagrams/bili-case-match-method.svg)

判定分支与五种处置（绿色为本次 viktor 落点）：

![认亲失败决策流程图](diagrams/bili-case-match-decision.svg)

1. **别第一反应改认亲函数**。先按 §2.1 纯函数验证两级匹配——大概率是好的。
2. **看认亲之前的剔重链路**：逐步打印草稿在每个 filter 步骤后是否还在 pool（`send_draft` 前半段可复制成诊断脚本）。已被 published 剔掉的稿，认亲必然失败——这是对的。
3. **确认账号**：`_plat()` 靠端口判，先问「这条稿属于哪个账号、草稿在哪个箱」。一号/二号草稿箱互不通用。
4. **确认 aid 的性质**：草稿 aid 会被消费重分配、被草稿账反复补登——`draft_id` 字段不等于「本次新建」，看 `published_at` 和 note 的证据串。
5. **核验公开页再下结论**：`cv<id>` 页 HTTP 200 + `api.bilibili.com/x/article/view?id=<id>` 含标题 = 已发。`-352` 是风控限流，不能据此判失败；换 UA + Referer 或改走 API。
6. **先只读核验，再动手**：删草稿、清指针、改代码前都要先厘清事实（本次就是先删了 350233 才发现前提错了——虽然删的是重复死稿、无实害，但顺序不严谨）。

## 5. 相关红线

- 红线 #18：发布成功 = 已发表列表命中 + 公开页正文回读，缺一不可。
- 红线 #20：报 failed 先查列表别重发；没跑通不许写「已修好」。
- 红线 #22/#23：db 真值、manifest 镜像；清空字段只能单条 UPDATE。
- 红线 #14：推远端先确认。
- 内容禁区 #32/#33：宗教/用户否决稿优先于 FIFO 剔除——`filter_banned_drafts` 在 `_pick_target_draft` 之前跑，本次 dry 就剔了一条 Quran Unlock 旧稿。

## 6. 相关文件

- `scripts/bilibili_publish.py`：`_match_case_draft` / `case_title` / `_pick_target_draft` / `_draft_case_id` / `send_draft` / `_plat` / `probe_aid_state`
- `scripts/bili_draft_api.py`：`list_drafts` / `view_draft` / `delete_draft`
- `scripts/fifo_dedupe.py`：`filter_rows` / `published_case_ids`（剔重链）
- `docs/AUDIT_RECHECK.md`：审核态复核判据（B站二号按标题唯一命中、绝不按 aid）
- `docs/REPUBLISH_FLOW.md`：废弃稿重发 SOP（本文纠正了其中 viktor 的处置前提）
