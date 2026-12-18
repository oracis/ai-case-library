# 性能冲刺简报：ai-case-library（拆解海外 · 本地服务）

## 你的职责

负责这个系统打开和使用的速度：先测基线，再一步步优化，每一步都用测量证明，赢下来的用棘轮锁住。
用户目标：**整个系统提速 10 倍**。主攻公开站首屏的 `/api/data` 装配链路（实测最慢、最确定的热点）。

## 系统是什么

Python 标准库写的本地服务，一个进程两个端口：
- 公开站 `127.0.0.1:5052/`：只读，静态文件 + `/api/data` `/api/stats` `/api/ping`
- 后台 `127.0.0.1:5053/`：要登录，核实/入库写接口

前端 `static/app.js`（94KB）启动即 `fetch('/api/data')`，拿到数据后一次性渲染 18 个视图。
数据链路：`/api/data` → `build_payload()` → 从 SQLite 全量读 3.7MB cases + 读 522KB inbox 等 →
`clean_snapshot_marks` 全量扫描 → 十几轮统计遍历 → json 序列化。

## 核心操作与「能用」的定义

| 操作 | 页面 | 起点 | 终点（真的能用） | 判定表达式 |
|---|---|---|---|---|
| 打开公开站首屏 | `/` | 导航开始 | 案例卡片渲染出来、能搜能点 | `document.querySelector('.case-card')?.offsetParent !== null` |
| 取数据接口 | `/api/data` | HTTP 请求发出 | 完整 JSON 返回（服务端测：装配+序列化） | 进程内 `build_payload()` + `json.dumps` 计时 |

说明：Playwright 未安装（不擅自联网装浏览器），浏览器端"打开到能用"改用**进程内装配 + 端到端 HTTP**
两档标准库测量；端点耗时是首屏的主要构成，口径前后一致。前端渲染在受阻时可补测。

## 不能动的东西

- 视觉：CSS、DOM 结构、卡片样子一律不改。
- 功能：所有字段、统计口径、搜索/筛选/排序、写操作行为不变。
- 数据契约：`schema_version`、`lang`、字段名/类型/枚举不变；`generated_at` 仍为**实时当前时间**（前端显示"生成 HH:MM:SS"）。
- SEO / 统计：无（本地只读站，无外链统计）；`static/index.html` 的 meta 不动。
- 部署：`build_static.py` / `auto_deploy.py` 的静态产物必须与动态接口语义一致。

## 目标

- 主指标：`/api/data` 服务端 p75 从 307ms 降到 ≤31ms（10 倍），配对测验证。
- 测量口径：进程内 `perf/bench/measure_api.py`（同一脚本测前后），主口径；端到端 HTTP 用本地 curl/urllib。
- 顺序：先建 golden 护栏（已存）→ 缓存装配结果 → 配对测降幅。

## 上线与回滚

- 谁批准上线：本地服务无线上环境；代码改动需用户确认后提交。
- 回滚办法：缓存逻辑集中在一个模块，开关 `CASE_LIB_NO_CACHE=1` 一键关缓存回到原路径；缓存按数据源签名失效。
- 护栏：`golden_check.py --verify` 逐字段一致；`selftest.py` 全绿；配对测量确实变快。
