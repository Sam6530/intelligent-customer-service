# 智能客服或校园事务问答系统 · 身份与授权

在 `v1-c` 单独开发时使用下方的[独立演示与复测](#独立演示与复测)。共享入口依赖 B 在 main 提供的工程，联调可在临时目录展开 main 后仅加入 C 的身份模块和测试。

## B、C 共用后端（Windows CMD）

使用 Python 3.12，在包含双方代码的工程根目录激活虚拟环境。按 main 的后端说明配置 `DATABASE_URL` 和上传目录。共享入口读取环境变量或后端目录的 `.env`，C 的会话时长及 Secure 开关通过进程环境变量提供。下面清除独立演示库的覆盖配置。

```bat
call .venv\Scripts\activate.bat
cd implementation\backend
set "IDENTITY_DATABASE_URL="
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m identity.bootstrap check-schema
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

共享 API 文档位于 `/api/docs`，契约位于 `/api/openapi.json`。A 的同源代理将 `/api` 转发到该服务。启动服务不会建表。迁移 `20261214_0002` 允许匿名 CSRF 会话。检查命令核对四表列名及会话用户外键可空性。

可通过进程环境变量注入 `SEED_ADMIN_PASSWORD`、`SEED_STAFF_PASSWORD` 和 `SEED_STUDENT_PASSWORD` 后，运行 `python -m app.scripts.seed_synthetic_data` 初始化演示账号和知识。登录名包括 admin_demo、staff_academic、staff_dorm、student_alice、student_bob。只需创建管理员时，注入 `IDENTITY_ADMIN_PASSWORD` 后执行 `python -m identity.bootstrap create-admin`，默认登录名 campus.admin，可用 `IDENTITY_ADMIN_LOGIN` 指定。清理过期会话使用 `python -m identity.bootstrap prune-sessions`。

## A 的调用顺序

| 方法和路径 | 请求或前提 | 成功响应 |
|---|---|---|
| `GET /api/auth/csrf` | 匿名或已登录，浏览器保留 Cookie | 200，`{"csrf_token":"…"}` |
| `POST /api/auth/register` | `username`、`display_name`、`password` | 201，`{"ok":true}`，注册后单独登录 |
| `POST /api/auth/login` | `username`、`password` | 200，当前身份；同时轮换 Cookie 与 CSRF |
| `GET /api/auth/me` | 已登录 | 200，当前身份 |
| `POST /api/auth/logout` | 已登录 | 200，`{"ok":true}`，服务端撤销会话并清除 Cookie |
| `GET /api/admin/users` | 管理员；`page` 从 1 开始，`page_size` 默认 20，最大 50 | 200，`items`、`total`、`page`、`page_size` |
| `PUT /api/admin/users/{id}/roles` | 管理员；例如 `{"roles":["student","staff"]}` | 204，替换完整角色集合 |

所有写请求携带 `X-CSRF-Token`。首次注册或登录前取一次 CSRF，登录成功后再取一次。会话 Cookie 为 `ics_session`，使用 HttpOnly、SameSite=Lax 和 Path=/api；浏览器请求使用同源凭据。默认匿名会话 600 秒，登录会话 28800 秒，均为固定期限。可通过 `IDENTITY_ANONYMOUS_TTL_SECONDS` 和 `IDENTITY_SESSION_TTL_SECONDS` 调整。HTTPS 下设置 `IDENTITY_COOKIE_SECURE=1`，本地 HTTP 演示使用默认值 0。

身份示例为 `{"id":"<不透明字符串>","display_name":"演示学生","roles":["student"]}`。登录名为 3 至 64 位小写 ASCII 字母、数字及 `._-`，首位为字母或数字。显示名去除首尾空白后为 1 至 64 字符，注册密码为 8 至 128 字符。角色数组至少一个、值互异。注册时附加角色字段返回 422。

错误体包含 `error.code`、中文 `error.message` 和 `error.request_id`。401 的 `SESSION_INVALID` 表示已携带的会话失效，`AUTH_REQUIRED` 表示需登录，`INVALID_CREDENTIALS` 表示账号或密码错误。403 的 `CSRF_INVALID` 表示需重新取令牌，`FORBIDDEN` 表示缺少管理权限。重复登录名和移除最后一个管理员分别返回 409 `LOGIN_NAME_TAKEN`、`LAST_ADMIN`；目标用户不存在返回 404 `USER_NOT_FOUND`，共享入口字段错误返回 422 `VALIDATION_ERROR`，独立入口返回 422 `INVALID_REQUEST`。

## 数据与权限

- `app.main` 自动加载 `app.identity.router.router`，业务依赖通过 `app.identity.provider.get_identity_provider()` 获取身份解析器。启动前可用 `SESSION_COOKIE_NAME`、`CSRF_HEADER_NAME` 调整默认名称。业务写入保持 `ENFORCE_CSRF=true`。
- C 使用 `app.core.database.get_engine()` 和 B 的 `app.models.identity`。用户名为 users.username，角色为 user_roles.role_code，授权人写入 granted_by。工单范围由 staff_ticket_scopes.scope_code 表达。授予 staff 后还需配置分类。管理员及带 * 范围的工作人员可处理全部七类。重新分派后工单回到 ASSIGNED。
- user_sessions 使用 session_token_hash、csrf_token、UTC expires_at 和 revoked_at。登录在同一事务内撤销旧会话并创建新会话，退出后旧 Cookie 失效。共享身份解析复用 DatabaseSessionIdentityProvider。共享业务入口可能返回 SESSION_EXPIRED、ACCOUNT_DISABLED 或 ROLE_FORBIDDEN。
- 问答保存前通过 reverify_auth_in_tx 复查身份和当前角色，再按最新可见范围校验引用。撤权导致引用不可见返回 403 CITATION_FORBIDDEN。知识版本变化或停用返回 409 KNOWLEDGE_STATE_CHANGED。业务层按当前用户和会话筛选最近五轮历史。
- 角色管理保留 PUT 全量更新及 204 响应，A 的 PATCH 调用仍待协调。

## 独立演示与复测

在仓库根目录执行以下命令。独立演示使用简化的测试表，旧版 SQLite 使用不同表结构，保留旧文件并选择新的演示库路径。

```bat
call .venv\Scripts\activate.bat
cd implementation\backend
python -m pip install -r requirements-identity-test.txt
if not exist tmp mkdir tmp
set "IDENTITY_DATABASE_URL=sqlite:///tmp/identity-bc.db"
python -m identity.bootstrap init-demo
python -m uvicorn identity.app:create_app --factory --host 127.0.0.1 --port 8000
```

独立文档位于 `/docs`。C 单测使用 `python -m unittest discover -s tests -p "test_identity*.py"`，默认 SQLite。可通过 `IDENTITY_TEST_MYSQL_URL` 指定有建库权限的隔离 MySQL 服务，省略库名，测试自动创建并清理随机库。

完整联调使用专用空测试库，按上方执行迁移后运行 `python -m pytest -q tests`。B 的测试夹具会清空 DATABASE_URL 指向的业务表，务必与开发库隔离。AI 采用契约替身。A 页面与 D 真实模型需另行验证。

2026-12-15，C 独立 SQLite 测试通过 26 项。共享环境以 main 的 `145bce5` 和 C 侧文件在临时目录组装，MySQL 8.0.21 迁移至 `20261214_0002` 后通过身份表结构检查。完整回归 38 项通过，其中 3 项 B、C 联调覆盖合成账号、创建会话、跨用户拒绝、注销重放及角色变更。更换 Cookie 和 CSRF 头名称后单独复跑这 3 项，全部通过。

## 角色与分类授权

管理员通过 GET /api/admin/users 读取每名用户的 roles、handling、dispatch。PUT /api/admin/users/{id}/roles 一次保存角色和范围。丙的请求如下。

```json
{"roles":["staff"],"handling":["ACADEMIC","DORM_LOGISTICS"],"dispatch":["ACADEMIC"]}
```

两组范围同时省略时保留原授权。传两个空数组清空全部分类。只传一组、未知编码、重复分类或越出处理范围的分派权返回 422。撤销 staff 同时清空两组授权，重新授予时不恢复。不能移除最后一位管理员。

执行 alembic upgrade head 后，staff_ticket_scopes 保留原处理权，ticket_dispatch_scopes 另存分派权。原工作人员默认无分派权。每组可单独用 ["*"] 表示全部分类，处理全类的工作人员也须另获教务分派权才能分派教务。管理员的全局权限独立于工作人员配置。

GET /api/auth/me 提供身份，GET /api/tickets/alerts 提供当前有效范围。按最新权限检查每次请求。历史署名不会授予访问权，撤权时保留原回复。管理员能查工单归档及随单快照，私人会话仍按所有者授权。

统一入口见[工单接口约定](../../initialization/docs/接口协调与契约.md#工单授权与提醒)。
