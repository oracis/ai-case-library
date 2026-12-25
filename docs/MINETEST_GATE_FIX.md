# 修闸与补稿改动清单（公众号 Minetest，#402）

- **CHANGELOG 编号**：#402
- **提交**：`ce5bac9` — 公众号 Minetest 正文源补齐 + 群发落地
- **日期**：2026-12-25
- **触发指令**：「先补好 Minetest 的正文源，再发」
- **改动范围**：7 个文件 / 53 行新增、7 行删除（含 1 个二进制台账库）
- **相关红线**：#18（发布双回读）、#25（群发后 id 变脸回填）、#28（正文只走官方通道）、#31（薄稿不直接发）、#34（生成环节禁薄稿）

---

## 一、修闸（2 项）

### 1. `scripts/fifo_content_gate.py` — 正文源反查补 `ext-` 前缀

- **问题根因**：`local_sources()` 按 `ep-011-minetest` 反查 `out/articles/ep-011-*.html`，但游戏厅产物实际命名为 `out/articles/ext-ep-011-minetest.html`。`publish_guard.norm_id()` 只做 `ext-` → 裸号的单向归一，导致形态闸报 `checked=False`「找不到正文源」。
- **改动**：反查候选 ID 由「原 ID + `norm_id()`」扩展为「原 ID + `norm_id()` + `"ext-" + norm_id()`」，去重后逐个探测；按 `ep-*` 与 `ext-ep-*` 两种 case 输入都能定位到同一组源。
- **关键 diff**：

```python
n = G.norm_id(c)
for cand in (n, "ext-" + n if n else ""):
    if cand and cand not in ids:
        ids.append(cand)
```

### 2. `scripts/test_fifo_content_gate.py` — 双向同解回归

- **新增用例**：`test_local_sources_covers_ext_ep_variant`
  - 断言 `local_sources("wechat", "ep-011-minetest")` 包含 `out/articles/ext-ep-011-minetest.html`；
  - 断言 `local_sources("wechat", "ext-ep-011-minetest")` 与前者集合相同、且无重复项。
- **验收**：`scripts.test_fifo_content_gate` **34 项全绿**。

---

## 二、补稿（1 项）

### 3. `out/articles/ext-ep-011-minetest.html` — 薄稿原地补厚

- **厚度变化**：747 → **2173 可见字**（线上平台草稿实测 2324 字，公开页回读 2431 字）。
- **素材来源**：全部取自本地已有厚稿 `drafts/newbatch/juejin/minetest.md`，未编造数字、未引入来源元叙述。
- **新增内容**：
  1. C++ / Lua 具体分工（地图存储、区块网格、渲染、网络协议、玩家物理、Lua 运行时绑定 vs 节点/物品/合成/掉落/生物/界面/命令；官方玩法与第三方 mod 平权）；
  2. `MapBlock` 16×16×16 区块存储（16³ = 4096 节点、每节点 2 字节约 8KB、渲染/存储/同步粒度对齐）；
  3. mod 注册式 API（`core.register_node`、注册表而非继承、`groups` 能力分组、`on_dig` / `on_rightclick` 回调）；
  4. 沙箱边界与网络协议（同进程 Lua 的步进预算保护、非进程级硬隔离、二进制按块增量同步与序列化版本号）；
  5. 读码与编译入口（`src/mapblock.cpp`、`src/script/lua_api`、`builtin/game`、`doc/lua_api.md`；Irrlicht / SQLite 或 LevelDB / LuaJIT / zlib / OpenAL，CMake + vcpkg）；
  6. 「能搬走的设计」小节，以及源码行补「现名 Luanti，许可证 LGPL 2.1+，以仓库为准」。
- **文末注释**：`<!-- 调性体检：通过（wechat，硬禁忌 0 项） -->`（过去的 AI 味/调性体检注释惯例，不显示给读者）。
- **发前闸**：`meta_scrub.scan` / `publish_guard.scan_content` / `platform_tone.tone_issues` 全零命中；形态闸 `block 0 / warn 0`。

---

## 三、原地替换、群发与落账（4 项）

| # | 对象 / 文件 | 改动 |
|---|---|---|
| 4 | 公众号草稿 `100001285` | 经 `scripts/_oneoff/wechat_draft_rewrite.py` 走官方 `_set_body` 原地替换正文，未另起新稿；平台正文回读 2324 字 |
| 5 | 群发结果 | `wechat_fifo.py --go --notify --timeout 600` 群发《游戏厅：Minetest》（推粉丝、占每日 1 次额度）；管理员扫码后已发表，新 `appmsg_id=2247485253`，草稿 `100001285` 消失；远端已发表列表按标题命中，公开页 `https://mp.weixin.qq.com/s/sA7rOD7K0FGGubsNY6NokQ` 登录态回读正文 2431 字（匿名 curl 遭微信「环境异常」验证） |
| 6 | `data/wechat_standalone.json`、`data/wechat_published.json` | 回填 `status=published`、`published_at=2026-12-25 14:54`、`published_appmsgid=2247485253`、`publish_type=masssend`、`published_url`，以及线上真标题「游戏厅：Minetest」；两本 JSON 保持历史无末尾换行格式 |
| 7 | `data/ledger.db`、`docs/CHANGELOG.md` | 真库 `platform_posts` 单行回填线上真标题与 `published_url`；CHANGELOG 记 #402 一条 |

---

## 四、验收清单

- [x] `scripts.test_fifo_content_gate` 34 项全绿
- [x] `py_compile` 通过，LF 行尾 + 末尾换行齐全（两本历史 JSON 除外）
- [x] 形态闸 `block 0 / warn 0`，来源元叙述 / 红线 / 调性体检零命中
- [x] 已发表列表按标题命中 + 公开页正文回读（双回读，红线 #18）
- [x] `ledger_mirror_check --check` 全表零差异
- [x] 七道提交前闸全过，post-commit 自动推送 + 同步回读一致（`main=ce5bac9`），工作区干净

---

## 五、文件总表

| 文件 | 类别 | 行数变化 |
|---|---|---|
| `scripts/fifo_content_gate.py` | 修闸 | +3 / -2 |
| `scripts/test_fifo_content_gate.py` | 修闸（回归测试） | +10 |
| `out/articles/ext-ep-011-minetest.html` | 补稿 | +14 / -1 |
| `data/wechat_standalone.json` | 台账回填 | +10 / -4 |
| `data/wechat_published.json` | 台账回填 | +9 |
| `data/ledger.db` | 真值库回填 | 二进制 |
| `docs/CHANGELOG.md` | 编号记账 | +7 |

> 与更早的 **#401**（阿里云 `yun_finalize.first_paragraph()` + `drafts/newbatch/aliyun/publbee.md` + `aliyun_set_abstract.py` 简介/正文首段原地修复）分属不同提交，不在本清单 7 个文件内。
