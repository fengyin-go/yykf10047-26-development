# 实验记录协作台

实验室人员协同管理实验方案、试剂配制批次和观测记录，按项目归属核对实验结论。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 实验项目 | `project` | 实验项目 | 项目名称、立项日期、研究目标 |
| 实验方案 | `protocol` | 实验方案 | 方案编号、方案版本、适用范围 |
| 试剂配制 | `reagent` | 试剂配制 | 试剂名称、配制日期、批次编号 |
| 样本登记 | `sample` | 样本 | 样本编号、样本类型、采集日期 |
| 观测记录 | `observation` | 观测记录 | 观测时间、观测指标、测量数值 |
| 仪器校准 | `instrument` | 仪器校准 | 仪器名称、校准日期、校准结果 |
| 实验结论 | `conclusion` | 实验结论 | 结论编号、关联方案、结论摘要 |
| 偏差记录 | `deviation` | 偏差记录 | 偏差描述、发现时间、影响评估 |
| 温控日志 | `temperature` | 温控日志 | 记录时间、设定温度、实际温度 |
| 耗材领用 | `consumable` | 耗材领用 | 耗材名称、领用数量、领用日期 |
| 标本制作 | `specimen` | 标本制作 | 标本编号、来源样本、制作方法 |
| 培养监测 | `culture` | 培养监测 | 培养基批号、接种日期、生长状态 |
| 灭菌记录 | `sterilization` | 灭菌记录 | 灭菌方法、灭菌温度、持续时间 |
| 溶液标定 | `solution` | 溶液标定 | 溶液名称、标定日期、标定浓度 |
| 检测方法 | `method` | 检测方法 | 方法编号、方法来源、适用范围、启用状态、可受理范围、待补范围 |
| 方法验证 | `validation` | 方法验证 | 验证方法、验证参数、回收率值、覆盖范围、证据版本、签收状态 |
| 启用单 | `enablement` | 启用单 | 启用单号、申请范围、启用状态、待补范围、可受理范围、启用清单 |
| 班组委托 | `commission` | 班组委托 | 委托单号、方法编号、适用范围内、受理结果、回执号 |
| 废液处理 | `waste` | 废液处理 | 废液类型、产生日期、处理方式 |
| 安全巡检 | `safety` | 安全巡检 | 巡检日期、巡检区域、隐患描述 |
| 标准物质 | `reference` | 标准物质 | 物质名称、证书编号、定值日期 |
| 同行评审 | `review` | 同行评审 | 评审编号、评审意见、评审日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 检测方法启用判定

检测方法按“适用范围”逐项核验方法验证证据，范围互不替代：

- 登记 M7 时即生成启用单（`EN-M7`），没有有效验证时给出待补范围和空态；
- 检测方法的 `启用状态` 取 `待补 / 启用中 / 已启用`，`可受理范围` 与
  `待补范围` 分开列；`启用清单` 逐范围写明已签收验证编号和版本；
- 方法验证登记 `覆盖范围 / 证据版本`，签收后同步检测方法启用清单和启用单；
  旧版、范围不符、未签收、结论不合格的证据会点名“未使用资料”；
- 班组委托的 `适用范围内` 必须写单一范围；委托只在自身范围有已签收证据时
  才可受理，回执号为 `RCPT-<委托单号>-<范围>`；
- 同一 `请求号` 书面交接重试返回原委托和原回执；换成甲/乙以外的范围按新
  委托处理，不会把甲的依据算到乙；
- 启用单保留 `初次缺项`、`本次缺项`、`本次证据`、`尝试记录` 和 `退回记录`，
  撤回后可从原启用单“恢复申请”继续办理。

启用相关接口：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/method/{id}/enablement` | 检测方法逐范围核验与启用清单 |
| GET | `/api/method/by-code/{code}/enablement` | 按方法编号取启用清单 |
| GET | `/api/enablement/{id}/summary` | 启用单初次缺项、历次证据与尝试记录 |
| GET | `/api/commission/{id}/receipt` | 班组回执、重试与重判记录 |
