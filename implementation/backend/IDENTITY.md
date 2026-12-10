# 角色 C 身份与授权交接

适用于“智能客服或校园事务问答系统”的 C 分支。入口为 `identity.app`，生产表结构和业务路由由 B 整合。[跨模块待确认问题](../../initialization/docs/接口协调与契约.md#角色-c-的可运行接口与待核对事项2026-12-10)

## 本机启动（Windows CMD）

在仓库根目录执行，使用 Python 3.12。已有虚拟环境时可直接激活。

```bat
py -3.12 -m venv .venv
call .venv\Scripts\activate.bat
cd implementation\backend
python -m pip install -r requirements-identity-test.txt
if not exist tmp mkdir tmp
set "IDENTITY_DATABASE_URL=sqlite:///tmp/identity-demo.db"
python -m identity.bootstrap init-demo
python -m uvicorn identity.app:create_app --factory --host 127.0.0.1 --port 8000
```

启动后访问 <http://127.0.0.1:8000/docs>，机器可读契约在 `/openapi.json`。SQLite 用于单模块演示。接入 B 的 MySQL 时由环境注入 `IDENTITY_DATABASE_URL`（驱动为 `mysql+pymysql`），由 B 先执行正式迁移。应用启动只挂载路由。局域网联调可由 A 的 Vite 服务向局域网监听，将同源 `/api` 代理到后端，目标地址按实际机器配置。

在相同数据库配置和虚拟环境下，注入环境变量 `IDENTITY_ADMIN_PASSWORD` 后运行 `python -m identity.bootstrap create-admin`。默认合成账号名为 `campus.admin`，可通过 `IDENTITY_ADMIN_LOGIN` 修改。已有同名账号时命令退出并保留原权限。可注册 `demo.student` 和 `demo.staff` 作为合成用户，再由管理员将后者角色改为 `["staff"]`。所有演示密码在本机设定。过期会话到期即被拒绝，可用 `python -m identity.bootstrap prune-sessions` 清理过期行。

## A 的调用顺序

| 方法和路径 | 请求或前提 | 成功响应 |
|---|---|---|
| `GET /api/auth/csrf` | 匿名或已登录，浏览器保留 Cookie | 200，`{"csrf_token":"…"}` |
| `POST /api/auth/register` | `login_name`、`display_name`、`password` | 201，新学生身份；匿名注册后需登录 |
| `POST /api/auth/login` | `login_name`、`password` | 200，当前身份；同时轮换 Cookie 与 CSRF |
| `GET /api/auth/me` | 已登录 | 200，当前身份 |
| `POST /api/auth/logout` | 已登录 | 204，服务端撤销会话并清除 Cookie |
| `GET /api/admin/users` | 管理员；`page` 从 1 开始，`page_size` 默认 20，最大 100 | 200，`items`、`total`、`page`、`page_size` |
| `PUT /api/admin/users/{id}/roles` | 管理员；例如 `{"roles":["student","staff"]}` | 204，替换完整角色集合 |

所有写请求携带 `X-CSRF-Token`。首次注册或登录前取一次 CSRF，登录成功后再取一次。会话 Cookie 为 `ics_session`，使用 HttpOnly、SameSite=Lax 和 Path=/api；浏览器请求使用同源凭据。默认匿名会话 600 秒，登录会话 28800 秒，均为固定期限。可通过 `IDENTITY_ANONYMOUS_TTL_SECONDS` 和 `IDENTITY_SESSION_TTL_SECONDS` 调整。HTTPS 下设置 `IDENTITY_COOKIE_SECURE=1`，本地 HTTP 演示使用默认值 0。

身份示例为 `{"id":"<不透明字符串>","display_name":"演示学生","roles":["student"]}`。登录名为 3 至 64 位小写 ASCII 字母、数字及 `._-`，首位为字母或数字。显示名去除首尾空白后为 1 至 64 字符，注册密码为 8 至 128 字符。角色数组至少一个、值互异。注册时附加角色字段返回 422。

错误体包含 `error.code`、中文 `error.message` 和 `error.request_id`。401 的 `AUTH_REQUIRED` 表示需登录，`INVALID_CREDENTIALS` 表示账号或密码错误。403 的 `CSRF_INVALID` 表示需重新取令牌，`FORBIDDEN` 表示缺少管理权限。重复登录名和移除最后一个管理员分别返回 409 `LOGIN_NAME_TAKEN`、`LAST_ADMIN`；目标用户不存在返回 404 `USER_NOT_FOUND`，字段错误返回 422 `INVALID_REQUEST`。

## B、D 的接入位置

- B 在共享 FastAPI 应用调用 `auth = mount_identity(app, engine, settings)`（从 `identity.app` 导入）。应用需统一处理 `IdentityError` 和输入校验错误，生成上述错误体。C 独立入口使用 `install_identity_handlers`。共享 Engine 使用 `hide_parameters=True` 并关闭 SQL 参数日志。
- 已登录、可匿名、管理员入口分别使用 `Depends(auth.require_user)`、`Depends(auth.optional_user)`、`Depends(auth.require_admin)`。B 的写路由还需挂载 `Depends(auth.verify_csrf)`。知识维护、发布、停用等管理写操作同时需要管理员身份和 CSRF。
- 个人列表由 B 在查询条件中限定当前用户。详情、反馈及写操作以数据库里的归属为准，调用 `require_owner(actor, owner_id)`。处理工单时调用 `require_staff_ticket(actor, ticket_id, authorized_ticket_ids)`，第三个参数由 B 对当前请求人、动作及候选工单进行授权查询得到。列表查询也要施加相同范围；变更操作应在事务内重新校验。该参数和 owner 均取自服务端。
- B 从权威数据为本次请求构造 `AnswerScope(actor, granted_versions)`。D 使用 `allows_knowledge(KnowledgeAccess(...))` 约束检索候选，并用 `allows_history(owner_id)` 检查已限定会话的历史。匿名只用有效公开知识；私有知识需精确匹配授权的 ID 与版本。B 保存回答前重新读取身份、权限和知识状态后再判断。普通公开指南的详情查询可以独立于 AI 索引就绪状态。
- `identity.store.metadata` 给出三张候选表映射：`identity_users`、`identity_user_roles`、`identity_sessions`。会话表存 Cookie 的 SHA-256 摘要、CSRF 值、可空用户外键和到期秒数。密码使用随机盐和 scrypt 派生。B 可对照这些映射准备正式迁移。

## 自测与联调范围

在 `implementation\backend` 下执行 `python -m unittest discover -s tests -v`。默认使用 SQLite。通过环境变量 `IDENTITY_TEST_MYSQL_URL` 注入只指向隔离测试服务器的 `mysql+pymysql` 连接（省略库名），同一命令即可验证 MySQL；测试账号需有建库及删库权限，每个数据库用例创建随机测试库，并在结束时清理。

2026-12-10 在 Python 3.12 上，两种配置分别通过 16 项测试，包括 9 项 HTTP、4 项对象及知识授权、3 项并发事务。MySQL 实测版本为 8.0.21。另通过回环地址实际启动 Uvicorn，核验了管理员初始化、OpenAPI 七条路径、登录、用户列表、退出及退出后 401。A 页面互查、B 的正式迁移和业务端点、D 的真实检索及系统回归均待对应模块接入。
