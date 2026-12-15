# 智能客服或校园事务问答系统 — 后端工程（B角色基础骨架与业务模块）

本目录为“智能客服或校园事务问答系统”模块化单体后端工程（FastAPI + SQLAlchemy 2.0 + Alembic + MySQL），由 **B 角色**搭建工程骨架、统一维护全部正式 ORM 数据模型与数据库迁移，并实现知识管理、会话问答与引用保存、回答反馈、工单创建及工作人员按授权范围处理的全部业务接口。

## 1. 模块路径与角色边界

| 路径 | 责任角色 | 说明 |
|---|---|---|
| `app/core/` | B（共用基础） | 环境变量配置加载、短事务数据库连接池、统一错误响应、带时区时间、不透明ID、脱敏 `request_id` 日志、受控上传存储 |
| `app/models/` | B（统一维护） | 全部正式 SQLAlchemy 模型（含与 C 协调的身份会话范围表、与 D 协调的知识切片与后台任务表）；禁止分叉多套同名表 |
| `migrations/` | B（统一维护） | Alembic 迁移环境与版本脚本 |
| `app/business/` | B（主责） | 知识查阅与后台维护、无长锁幂等问答与保存前引用二次复查、回答反馈、工单摘要草稿与工作人员处理接口 |
| `app/identity/` | C（主责）/ B消费 | `contracts.py` 与 `deps.py` 定义认证、CSRF、角色与工作人员范围授权依赖契约；C 可通过 `app/identity/provider.py` 与 `app/identity/router.py` 无缝接入 `/api/auth/*` 与 `/api/admin/users/*` |
| `app/ai/` | D（主责）/ B提供网关 | `contracts.py` 定义 B↔D Python 内部调用类型；`gateway.py` 由 B 提供权威有效知识复查与数据库任务表原子领取/回写原语；D 在 `app/ai/service.py` 接入真实解析、检索与模型调用（`stub.py` 仅为显式标注的并行开发契约替身） |
| `app/scripts/` | B | 合成账号及公开办事指南幂等初始化脚本、真实 MySQL 隔离自测执行脚本 |

## 2. Windows CMD 环境准备与启动方式

> 默认使用 **Windows CMD**；所有数据库密码、会话密钥、模型 API 密钥及初始账号密码均通过环境变量或本地未入库的 `.env` 提供，严禁写入代码或提交仓库。

### 2.1 创建虚拟环境并安装依赖

```cmd
cd implementation\backend
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2.2 配置环境变量与准备 MySQL 空库

1. 在 MySQL 8.x 中创建空数据库（字符集 `utf8mb4`）：

```sql
CREATE DATABASE intelligent_customer_service
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
```

2. 复制 `.env.example` 为 `.env`（已被 `.gitignore` 忽略），填入本机 MySQL 连接串及局域网前端来源：

```cmd
copy .env.example .env
```

关键环境变量说明：
- `DATABASE_URL`：`mysql+pymysql://<user>:<password>@127.0.0.1:3306/intelligent_customer_service?charset=utf8mb4`
- `CORS_ORIGINS`：如 `http://localhost:5173,http://192.168.1.100:5173`（携带 Cookie 凭据时禁止设为 `*`）
- `UPLOAD_DIR`：受控上传文件独立存储目录（默认 `./var/uploads`，位于代码与静态目录之外）
- `AI_PROVIDER`：`auto` / `real` / `stub`；生产与真实联调保持 `ALLOW_AI_STUB=false`，仅在未接入真实模型做本地契约验证时显式开启 `ALLOW_AI_STUB=true`

### 2.3 执行 Alembic 空库迁移与模型一致性检查

```cmd
cd implementation\backend
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic check
```

### 2.4 初始化合成公开办事指南与合成角色账号

合成账号初始密码必须在 CMD 会话中通过环境变量注入（脚本幂等，可重复执行）：

```cmd
cd implementation\backend
set SEED_ADMIN_PASSWORD=<自定义管理员测试密码>
set SEED_STAFF_PASSWORD=<自定义工作人员测试密码>
set SEED_STUDENT_PASSWORD=<自定义学生测试密码>
.venv\Scripts\python.exe -m app.scripts.seed_synthetic_data
```

- 仅初始化合成办事指南（跳过账号）：`.venv\Scripts\python.exe -m app.scripts.seed_synthetic_data --skip-users`
- 在 D 角色后台 Worker 未启动时本地验证契约替身切片：附加 `--build-stub-chunks`

### 2.5 启动后端服务与局域网访问

```cmd
cd implementation\backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- 本机健康检查：`http://127.0.0.1:8000/api/health`
- OpenAPI 文档：`http://127.0.0.1:8000/api/docs` 与 `http://127.0.0.1:8000/api/openapi.json`
- **局域网访问方式**：
  1. 在宿主机执行 `ipconfig` 获取局域网 IPv4 地址（例如 `192.168.1.100`）；
  2. 确保 Windows 防火墙放行当前局域网配置文件下的 TCP `8000`（或由 A 前端 Vite 开发代理统一转发 `/api` 至后端 `http://127.0.0.1:8000`）；
  3. 若前端与后端跨端口直接访问，将 `http://<局域网IP>:5173` 加入 `.env` 的 `CORS_ORIGINS`。

## 3. 统一接口规范与实际请求/响应示例

全部业务端点的完整请求/响应 JSON 示例、字段必填约束、`category` 与 `visibility_scope` 枚举、“先发布后索引”按钮规则、工单状态机、AI 失败与 `request_id` 幂等重放规则，详见 **[API_CONTRACT_AND_EXAMPLES.md](API_CONTRACT_AND_EXAMPLES.md)**（与 `/api/openapi.json` 一致）：

- **ID 规范**：所有 JSON 输入输出均采用带资源前缀的不透明字符串（`usr_`、`knw_`、`kv_`、`chk_`、`tsk_`、`conv_`、`qst_`、`ans_`、`cit_`、`fbk_`、`tkt_`、`trp_`、`tev_`、`req_`），不暴露内部自增整数或登录用户名。
- **时间规范**：统一返回带 UTC 时区偏移的 ISO 8601 字符串（如 `2026-12-10T07:30:00.123456+00:00`）。
- **分类规范**：统一 7 类 `category`（`ACADEMIC` / `FINANCIAL_AID` / `DORM_LOGISTICS` / `NETWORK_CARD` / `FINANCE` / `STUDENT_AFFAIRS` / `GENERAL`），知识与工单默认均为 `GENERAL`。
- **分页上限**：统一使用 `page`（默认 `1`）、`page_size`（默认 `20`，**上限 `50`**），超限返回 `422 INVALID_PAGINATION`。
- **错误形状**：所有 4xx/5xx（含参数校验 422 与未捕获异常 500）统一返回 `{"error": {"code": "...", "message": "中文说明", "request_id": "..."}}`。
- **受控上传**：仅允许 `.md`、`.txt`、`.pdf`、`.docx`，默认单文件上限 `10 MB`，执行扩展名 + 文件头签名/编码双重校验，按不透明文件名落盘并通过受控权限接口配合 `X-Content-Type-Options: nosniff` 下载。
- **服务端问答时间预算**：`AI_TIMEOUT_SECONDS=25`（建议 A 前端问答请求超时设置为 `>= 35s`）。

## 4. 自测执行方式（真实 MySQL 迁移与业务可靠性测试）

> 说明：本命令为 **B 模块契约替身自测**（使用真实 MySQL 实例执行 Alembic 迁移与 SQL 事务验证，C 会话通过在统一会话表种入测试会话验证，D 模型层通过 `ContractStubAIService` 及故障注入替身验证；不等同与 A/C/D 的真实四方联调）。

- 使用本机已安装的 `mysqld.exe` 自动拉起临时隔离 MySQL 空库并完成 `upgrade -> downgrade -> upgrade -> check -> pytest`：

```cmd
cd implementation\backend
.venv\Scripts\python.exe -m app.scripts.run_mysql_self_test
```

- 或连接外部已准备好的 MySQL 测试空库：

```cmd
cd implementation\backend
set TEST_DATABASE_URL=mysql+pymysql://<user>:<password>@127.0.0.1:3306/ics_test?charset=utf8mb4
.venv\Scripts\python.exe -m app.scripts.run_mysql_self_test
```
