# 案例归因台

本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。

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
| 案例登记 | `case` | 案例 | 案例描述、收集渠道、收件日期 |
| 分类树 | `category` | 类别 | 类别名称、父级类别、判定说明 |
| 标注样本 | `annotation` | 标注样本 | 案例编号、标注类别、标注人员 |
| 模型版本 | `model` | 模型版本 | 版本号、训练日期、训练样本数 |
| 预测结果 | `prediction` | 预测结果 | 案例编号、预测类别、置信度 |
| 置信度规则 | `confidence` | 置信度规则 | 规则名称、最低阈值、适用类别 |
| 人工复核 | `review` | 人工复核 | 预测编号、复核人员、复核意见 |
| 纠错反馈 | `feedback` | 纠错反馈 | 预测编号、错误说明、正确类别 |
| 性能指标 | `metric` | 性能指标 | 指标名称、当前值、基线值 |
| 实体提取 | `entity` | 实体提取 | 案例编号、实体名称、实体类型 |
| 关键词映射 | `keyword` | 关键词映射 | 关键词、映射类别、权重系数 |
| 批量处理 | `batch` | 批量处理 | 任务名称、案例数量、开始时间 |
| 数据来源 | `source` | 数据来源 | 来源名称、来源类型、接入方式 |
| 导出报告 | `export` | 导出报告 | 报告名称、时间范围、包含类别 |
| 审计追踪 | `audit` | 审计追踪 | 操作时间、操作类型、操作人员 |
| 阈值配置 | `threshold` | 阈值配置 | 配置名称、阈值参数、生效范围 |
| 重训触发 | `retrain` | 重训触发 | 触发原因、触发时间、新增样本数 |
| 对比视图 | `comparison` | 对比视图 | 对比名称、版本A、版本B |
| 标签建议 | `tag` | 标签建议 | 案例编号、建议标签、关联案例 |
| 超时提醒 | `overdue` | 超时提醒 | 案例编号、超时时长、提醒次数 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 模型试算凭单（模型版本 / 对比视图）

模型版本页新增「模型试算凭单」工作台，覆盖文本分类参数包同名并发试装的完整核对链路：

1. **上传工件**：发布负责人在「模型版本」页上传参数包文件（`multipart/form-data`），
   或用「载入同名演示包」得到两个团队同名、不同指纹的演示包。工件落盘到
   `backend/runtime/artifacts/<工件ID>/`，登记 SHA256；同名文件按工件 ID 分目录，
   后到的同名工件永远不会覆盖凭单快照。
2. **固定样例试算**：对同一批固定样例（`S-001` 退货退款等 3 条，定义在
   `app/trial_engine.py`）用工件自身的关键词规则做确定性分类，返回类别、得分、
   期望类别、标定预期分与合格线；每条凭单（`TV-日期-xxxxxx`）快照实际参与计算的
   工件 ID、文件名与 SHA256。
3. **执行侧与迟到回执**：`/api/model/execution/control` 可模拟执行侧断线/恢复；
   执行侧通过 `/api/model/execution/jobs/{job_id}/claim` 领走作业、通过
   `/api/model/execution/receipts` 交回证明。回执按凭单号/作业号/试算 ID 归属，
   断线恢复后迟到的通过证明与另一份同名试算都能定位到具体凭单，回执与流转记录
   在凭单明细中独立可查。
4. **确认导入（唯一入选）**：只有 `passed=true` 的凭单可调用
   `POST /api/model/vouchers/{code}/import`，在同一事务里写入 `model` 模块的
   「已确认」模型行（带回凭单号、工件 ID、完整 SHA256）并把同名其他试算办结留档。
   导入幂等：重试返回同一条模型与同一工件指纹；同名包已有入选凭单后，任何后到
   （即使同样通过样例）的凭单导入都会被 `409` 拒绝，未被选工件拿不到发布资格。
5. **对比重跑对证**：对比视图用凭单建立 A/B 对比（镜像写入 `comparison` 模块），
   `POST /api/comparison/trial-comparisons/{id}/rerun` 重新读取磁盘工件计算，
   每侧报告「凭单快照指纹 vs 重跑实际采用指纹」以及类别/得分可复现性；
   模型导入成功后可带 `?voucher=TV-...` 跳转到对比页自动重跑该凭单。

主要接口（均在通用资源路由之前注册）：

```text
GET  /api/model/trial-samples                固定样例
POST /api/model/trial-artifacts              上传工件（multipart）
POST /api/model/trial-artifacts/text        文本内容上传（脚本/集成用）
POST /api/model/trial-artifacts/seed-demo   幂等载入两份同名演示包
GET  /api/model/trial-artifacts             工件清单
POST /api/model/trials                      发起试算（在线自动交证）
GET  /api/model/trials、/api/model/trials/{ref}、/api/model/vouchers/{code}
GET  /api/model/execution/status            执行侧在线状态
POST /api/model/execution/control           模拟断线/恢复
POST /api/model/execution/jobs/{job_id}/claim
POST /api/model/execution/receipts          执行侧回执（含迟到证明归属）
GET  /api/model/receipts                    回执归属总览
POST /api/model/vouchers/{code}/import      核对通过后确认导入（幂等）
GET  /api/model/trial-registrations         试算导入登记清单
POST /api/comparison/trial-comparisons      建立凭单对比
GET  /api/comparison/trial-comparisons
POST /api/comparison/trial-comparisons/{id}/rerun
POST /api/comparison/trial-rerun            按任意凭单号直接重跑
```

端到端场景验收脚本（仅标准库，对任意运行中的服务复现题面全部断言）：

```bash
cd backend
.venv/bin/python scripts/acceptance_scenario.py http://127.0.0.1:8000
```

脚本覆盖：两个同名包同一条样例各取类别与得分、登记前后断线、迟到通过证明与
第三份同名试算交回、导入重试幂等与指纹一致、未选工件导入被拒、两份试算独立回查、
回执归属、对比重跑逐侧对证实际工件。

