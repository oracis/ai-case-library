# 性能冲刺简报：写稿链路（gen_platform_md → gen_thick → de_ai）

## 你的职责

负责「给各平台写稿」这条链路的速度：先测基线，再按 huashu-flash 爬山，每一步用测量证明，赢下来的用棘轮锁住。
用户目标：**写稿提速 10 倍**。主攻 `scripts/gen_platform_md.py` 触发的 LLM 扩写 / 去 AI 味链路。

## 核心操作与「能用」的定义

| 操作 | 入口 | 起点 | 终点（真的能用） | 判定表达式 |
|---|---|---|---|---|
| 生成一个 case 的多平台成稿 | `python -X utf8 scripts/gen_platform_md.py --ids <id> --platforms <p1,p2,...> --overwrite` | 进程启动 | 每篇 md 落盘且通过全部写稿闸 | `GM.body_char_count(md) >= 2000 and MS.scan(md) == [] and 调性体检注释 == 2` |
| 单篇厚稿生成 | `gen_thick.expand_with_llm(platform, case, thin_md)` | 函数调用 | 返回 `(md, info)`，`info["ok"]` 为真 | `info.get("ok") is True and body_char_count(md) >= 2000` |

说明：本任务不涉及浏览器渲染，测的是真实的 LLM 生成耗时（墙钟）。基准脚本 `perf/gen/bench_gen.py` 在临时目录跑 `gen_platform_md.main()`，不碰 `drafts/`。

## 不能动的东西

- 厚度硬闸：正文 `body_char_count >= 2000`（`MIN_THICK_CHARS`），薄稿拒绝落盘。
- 数字守卫：正文数字必须全部来自 case 素材；红线词 `meta_scrub.scan()` 归零。
- 调性：`platform_tone.tone_issues()` 结果如实写进成稿注释；标题旁 + 文末各一份 `<!-- 调性体检：... -->`（幂等、单一源）。
- 标题规则：禁金额（技术平台）、禁破折号、平台上限；`render()` 纯函数与 `--no-llm` 路径行为不变。
- 已有单测：`test_gen_platform_md` / `test_gen_thick` / `test_de_ai` / `test_gen_case_drafts` / `test_meta_scrub` / `test_out_article_tone_comment` 全绿。
- 已知基线红项（非本任务）：`test_platform_tone.TestRepoState.test_no_cross_platform_duplicate_copy`（仓库存量 drafts 跨平台重复），不动它、不作为本次回归判据。

## 目标

- 主指标：`picoo` 五平台（zhihu,cnblogs,csdn,aliyun,tencentcloud）`gen_platform_md.main` 墙钟 p75 从 248.9s 降到 ≤24.9s（10 倍）。
- 测量口径：`perf/gen/bench_gen.py`，真实 LLM、同一时段 A/B 交替配对（每组 ≥10 次，报 p50/p75/p95）。
- 次要指标（确定性代理，需证明与墙钟挂钩）：LLM 调用次数 / 平台并行度 / 单平台成功所需调用数。

## 上线与回滚

- 谁批准上线：用户；代码改动需用户确认后才提交/推送（红线 #14）。
- 回滚办法：环境变量逃生开关 `CASE_LIB_GEN_FAST=0`（回退两次调用链路）+ `CASE_LIB_GEN_WORKERS=1`（回退串行）；或 revert 对应 commit。
- 护栏：`perf/gen/guard_gen.py`（黄金对拍 + 闸检查）与相关单测全绿；棘轮上限写 `perf/gen/ceilings.json`。
