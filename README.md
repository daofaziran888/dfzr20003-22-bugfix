# 非遗手工艺传承工作台

手工艺传承人、学徒和技艺保护专员共同管理技艺图谱、传承档案与作品认证，确保每一项非遗技艺有完整的师徒传承与作品记录。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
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
| 技艺分类 | `craft_category` | 技艺门类 | 门类名称、所属级别、申报批次 |
| 传承人档案 | `artisan` | 传承人 | 姓名、技艺方向、传承谱系 |
| 学徒培养 | `apprentice` | 学徒 | 学徒姓名、拜师日期、学习阶段 |
| 技艺图谱 | `skill_card` | 技艺卡片 | 技艺名称、工艺流程、核心原料 |
| 原材料管理 | `raw_material` | 原料批次 | 原料名称、产地来源、采购日期 |
| 工具器械 | `tooling` | 工具 | 工具名称、制作材质、维护周期 |
| 传习所管理 | `workshop` | 传习所 | 场所名称、所在地区、容纳人数 |
| 培训方案 | `training_plan` | 培训计划 | 课程名称、授课师傅、培训周期 |
| 作品创作 | `creation_work` | 作品 | 作品名称、所用技艺、创作周期 |
| 作品认证 | `authentication` | 认证 | 认证类型、评审专家、认证日期 |
| 展览策划 | `exhibition` | 展览活动 | 展览主题、展出地点、展期起止 |
| 资助经费 | `grant_fund` | 经费申请 | 申请项目、资助来源、获批金额 |
| 田野调查 | `field_survey` | 调查记录 | 调查地点、调查日期、访谈对象 |
| 数字化采集 | `digitization` | 数字资源 | 资源类型、采集设备、分辨率规格 |
| 出版成果 | `publication` | 出版物 | 出版物名称、编著者、出版社 |
| 知识产权 | `ip_right` | 权属登记 | 权利类型、权利人、登记日期 |
| 传承评估 | `evaluation` | 评估报告 | 评估对象、评估周期、评分结果 |
| 濒危抢救 | `emer_rescue` | 抢救项目 | 濒危等级、抢救方案、实施团队 |

## 借展登记与作品进场交接

展览策划提交的展品编号清单会先校验作品是否存在：

- 全部编号都存在：整单关联 `ok=true`，按「展览 + 展期 + 作品编号」登记借展，
  并生成进场交接单。
- 混入不存在的编号：不存在的编号**不会**写入 `展品ID列表`、不会出现 `?` 占位，
  也不会生成交接凭据；已确认的展品清单完整保留，返回 `ok=false` 并列出
  `rejected_creation_work_ids`。
- 同一清单、同一展期重送：沿用原借展登记和原进场交接单，返回原
  `进场交接单号` 与 `首次签收时间`，不会重复进场。
- 同一展期补件：新作品单独生成补件交接单，原交接单与原首次签收时间不变。

作品创作侧只能依据**当前有效借展登记**办理进场交接，且只允许登记里实际
准许出借的作品编号和有效展期（展期不一致会拒绝）。

相关接口（`/api/cross`）：

| 接口 | 说明 |
| --- | --- |
| `POST /exhibition/relations?exhibition_id=&creation_work_ids=&artisan_ids=` | 展览策划关联入口：校验清单、登记借展、幂等生成交接 |
| `POST /creation_work/handover` | 作品创作办理进场交接（body: `exhibition_id`、`creation_work_ids`、`period`） |
| `GET /exhibition/loan-detail?exhibition_id=` | 展览的当前有效借展登记、交接历史与首次签收时间 |
| `GET /creation_work/loan-detail?creation_work_id=` | 作品的有效展品、有效展期、旧交接展期与在途交接 |
| `GET /exhibition/handovers?exhibition_id=&period=&creation_work_ids=` | 按原展期和作品编号核对在途交接，并报告 `重复进场作品ID` |

内部流水表 `_exhibition_loans`、`_exhibition_handovers` 不对外暴露成业务模块。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，用于承载真实业务差异并维持36题位容量。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

领域：应用开发
子方向：web前端
