# B角色交付与协作交接记录（数据库与业务后端）

## 1. 本次实现范围

在 `implementation/backend/` 完成模块化单体后端骨架、统一 SQLAlchemy 2.0 ORM 数据模型与 Alembic MySQL 迁移、业务服务与 HTTP 接口、配置样例、合成数据初始化脚本以及真实 MySQL 自测验证：

1. **统一正式数据模型与迁移（`app/models/`、`migrations/`）**
   - 统一维护全部 17 张表及初始迁移 `20261210_0001_initial_schema.py`（MySQL `InnoDB` + `utf8mb4_unicode_ci` + 微秒级 UTC 带时区 `DATETIME(6)` + `MEDIUMTEXT`）：
     - 身份与范围（供 C 核对复用）：`users`、`user_roles`、`staff_ticket_scopes`、`user_sessions`
     - 知识与后台任务（B 主责 + 供 D 核对复用）：`knowledge_documents`、`knowledge_versions`、`knowledge_chunks`、`knowledge_index_tasks`
     - 问答与反馈（B 主责）：`conversations`、`question_messages`、`answers`、`answer_citations`、`answer_feedbacks`
     - 工单与流转审计（B 主责）：`tickets`、`ticket_replies`、`ticket_events`
     - 幂等账本（B 主责）：`idempotency_requests`

2. **知识维护与有效知识读取（`/api/knowledge*`、`/api/admin/knowledge*`）**
   - 严格区分发布状态（`DRAFT` / `PUBLISHED` / `DISABLED`）与索引就绪状态（`PENDING` / `PROCESSING` / `READY` / `FAILED` + `indexed_version`）。
   - 支持受控附件上传（`.md`、`.txt`、`.pdf`、`.docx`，大小上限可配置默认 `10 MB`，校验文件头签名与编码，存放于独立 `UPLOAD_DIR`）与按可见范围受控下载（`X-Content-Type-Options: nosniff`）。
   - 修改知识或替换附件自动递增 `current_version`、写入不可变 `knowledge_versions` 快照并立即失活旧版切片；发布/停用严格校验合法前态（如草稿禁直接停用、已发布禁重复发布）。

3. **无长锁幂等问答、保存前引用二次复查与本人反馈（`/api/conversations*`、`/api/answers/{id}/feedback`）**
   - 三阶段短事务编排：阶段 1 短事务校验会话本人所有权、登记 `(user_id, QA_MESSAGE, request_id)` 幂等账本并加载有限历史，立即提交归还数据库连接；阶段 2 在无数据库锁状态下调用 D 内部接口；阶段 3 短事务二次复查每条引用的 `knowledge_id`、`version`、当前 `PUBLISHED` 与 `READY` 状态、`chunk_id` 有效性及用户可见权限，失效时拒绝保存并返回 `409 KNOWLEDGE_STATE_CHANGED`（越权引用返回 `403 CITATION_FORBIDDEN`，伪造引用返回 `502 AI_INVALID_CITATION`）。
   - 模型超时（`504 AI_TIMEOUT`）、限流（`429 AI_RATE_LIMITED`）、知识未就绪（`503 KNOWLEDGE_NOT_READY`）返回明确中文错误且不写入脏业务记录；同 `request_id` 失败后重试或成功后重放均不会产生重复消息。
   - 历史会话读取保留生成时的引用快照，并动态标注来源当前状态（`ACTIVE` / `UPDATED` / `DISABLED` / `UNAVAILABLE` 及中文说明）。
   - 回答反馈通过 `(answer_id, user_id)` 唯一约束保证单条记录，本人重复提交执行幂等覆盖更新并返回 `is_updated`。

4. **转工单及工作人员按授权范围与合法前态处理（`/api/tickets*`、`/api/staff/tickets*`）**
   - 提供 `POST /api/tickets/draft-summary` 生成待用户确认的建议摘要（AI 故障时平滑降级预填原问题，不阻塞人工求助），不会自动创建工单。
   - `POST /api/tickets` 支持 `(user_id, TICKET_CREATE, request_id)` 幂等与请求内容冲突检测（`409 REQUEST_ID_CONFLICT`），保存用户确认问题与会话上下文快照。
   - `/api/staff/tickets*` 在列表查询与单对象操作逐入口核查 `staff_ticket_scopes` 分类授权范围，越界返回 `403 STAFF_SCOPE_FORBIDDEN`。
   - 严格校验工单状态转换合法前态：`OPEN -> ASSIGNED -> REPLIED -> CLOSED`（拒绝未分派直接回复/关闭、拒绝未回复处理结果直接关闭、拒绝已关闭工单再次分派/回复/关闭）。

---

## 2. 实际运行与自测验证记录（交 D 汇总）

- **测试性质声明**：本次验证为 **B 模块真实 MySQL 迁移与契约替身自测**（数据库采用本机真实 **MySQL Server 8.4.13** 空库执行 Alembic 迁移与 SQL 事务验证；C 会话通过在统一 `user_sessions` 表种入测试会话验证；D AI 调用通过 `ContractStubAIService` 及超时/限流/并发改版故障替身验证）。**当前尚未与 A、C、D 真实代码合入联调，不将本自测计为四方真实联调或 D 模块独立审查结论。**
- **复现命令（Windows CMD）**：
  ```cmd
  cd implementation\backend
  .venv\Scripts\python.exe -m app.scripts.run_mysql_self_test
  ```
- **实际执行结果**：
  1. `alembic upgrade head` -> `alembic downgrade base` -> `alembic upgrade head`（MySQL 8.4.13 空库迁移往返）：通过（修复了首轮实测发现的 MySQL InnoDB 外键复合索引在 `downgrade` 时需随表一并删除的 1553 号错误并完成复验）。
  2. `alembic check`（ORM 元数据与真实 MySQL 表结构漂移检测）：通过（`No new upgrade operations detected.`）。
  3. `pytest -v`（共 7 项集成测试）：全部通过（`7 passed`），覆盖空库表结构、合成数据幂等初始化、401/403 与 CSRF/过期/退出会话区分、角色与跨用户对象越权拦截、知识可见范围隔离、受控上传校验、知识合法前态机、Worker 租约恢复与防重复索引、问答 `request_id` 幂等与冲突、AI 超时/限流/知识未就绪无脏数据重试、并发改版/停用/伪造引用保存前拦截、历史引用当前状态标注、重复反馈幂等更新、工单摘要降级、工作人员范围越界拦截及工单状态机合法前态检查。

---

## 3. 待与 A、C、D 协商确认的具体问题

> 以下问题在收到对应成员答复前，B 已按不破坏共享契约的稳妥默认实现落地，不单方声称对方已确认：

1. **致 A、D（问答暂不可用与超时限流的 HTTP 返回约定）**：
   - **背景**：《接口协调与契约》规定 HTTP 失败采用 4xx/5xx `{"error":{"code","message","request_id"}}`，同时在“B与D内部调用”中列出了 `UNAVAILABLE` 状态。
   - **当前实现与建议**：当 D 内部返回 `status="UNAVAILABLE"`（如模型超时、限流、知识尚未完成首次索引）时，B 不写入脏问答记录，并将其转换为对应的 HTTP 状态码与稳定错误码（`504 AI_TIMEOUT`、`429 AI_RATE_LIMITED`、`503 KNOWLEDGE_NOT_READY` / `AI_UNAVAILABLE`）返回统一错误 JSON，以便 A 直接走错误提示与重试按钮且避免污染会话历史。请问 A 的问答页面按 4xx/5xx `error.code` 处理上述暂不可用分支是否合适，还是希望 `200 OK` 返回 `status="UNAVAILABLE"`？

2. **致 A（本人回答重复提交反馈的交互语义）**：
   - **背景**：契约要求 `POST /api/answers/{id}/feedback`“明确重复提交行为”。
   - **当前实现与建议**：数据库已对 `(answer_id, user_id)` 建唯一约束；同一用户重复提交反馈时，B 当前采用“幂等覆盖更新单条记录”并返回 `200 OK`（附 `is_updated: true`），便于用户在“有帮助/无帮助”之间改选或补充文字原因且绝不产生多条反馈记录。请问 A 前端交互倾向保留该覆盖更新方式，还是希望首次提交后锁定并对重复提交返回 `409 FEEDBACK_ALREADY_EXISTS`？

3. **致 A、D（转工单前的 AI 建议摘要预览接口）**：
   - **背景**：契约约定“B → D：工单摘要 | 建议摘要，用户确认后由B创建工单”，且浏览器统一只访问 B 的 `/api`。
   - **当前实现与建议**：B 新增了 `POST /api/tickets/draft-summary`（入参 `conversation_id`、可选 `answer_id`；出参 `suggested_title`、`suggested_question`、`suggested_category`、`context_preview`、`is_ai_generated`），不会写工单表；用户确认编辑后再调用 `POST /api/tickets` 正式建单。请 A、D 核对该路径与字段命名是否满足前端弹窗与 D 摘要输出对接？

4. **致 C（统一身份表结构、工作人员工单授权范围与知识可见范围矩阵）**：
   - **背景**：B 统一维护正式模型和迁移，C 主责身份、会话、CSRF 及授权规则。
   - **当前实现与建议**：
     1) B 已在 `app/models/identity.py` 建立 `users`、`user_roles`、`staff_ticket_scopes`（按工单 `category` 授权工作人员处理范围，`*` 为全范围）、`user_sessions`（存 `session_token_hash`、`csrf_token`、`expires_at`、`revoked_at`），并预留 `app/identity/provider.py` 与 `app/identity/router.py` 自动挂载点。请问 C 是否需要补充额外字段（如邮箱、学工号、密码更新时间或会话滑动续期字段），以便 B 合入下一条 Alembic 迁移？
     2) 知识 `visibility_scope` 当前定义为 `PUBLIC`（匿名可见）、`AUTHENTICATED`（登录可见）、`STUDENT`（学生/工作人员/管理员可见）、`STAFF`（仅工作人员与管理员可见）、`ADMIN`（仅管理员可见）；个人会话 `/api/conversations/*` 严格限制仅会话本人可读写（管理员与工作人员亦不可通过该接口越权翻阅他人私人会话，仅通过用户主动提交的工单 `context_snapshot` 查看必要上下文）。请 C 核对该授权边界是否需要调整？

5. **致 D（数据库任务表租约领取、切片唯一键及内部模块挂载约定）**：
   - **背景**：B 统一建模慢任务与切片表，D 实现解析、切分、检索、模型调用与 Worker。
   - **当前实现与建议**：B 已在 `app/ai/gateway.py` 提供基于 MySQL `FOR UPDATE SKIP LOCKED` 与 `lease_expires_at` 租约恢复的任务原语（`claim_next_index_task`、`complete_index_task`、`fail_index_task`）以及检索前权限过滤读取（`list_retrievable_chunks`、`verify_knowledge_snapshots`、`load_knowledge_version_for_worker`）。`knowledge_chunks` 采用 `(knowledge_id, version, chunk_index)` 唯一约束并在激活新版本时原子失活旧版本。请问 D 的检索实现是否需要在 `knowledge_chunks` 增加 MySQL `FULLTEXT` 索引或额外元数据列（如 `token_count`、`metadata_json`），以及 `app/ai/contracts.py` 中的 `AIServiceProtocol` 方法签名是否需要微调？

---

## 4. 后续联调与审查待办

- 待 C 提交 `app/identity/` 真实登录会话与角色管理代码后，与 C 逐端点交叉核验真实 Cookie/CSRF 及权限变更即时生效。
- 待 D 提交 `app/ai/` 真实解析、检索、外部模型适配与 Worker 代码后，**由 B 对 D 的 AI 代码与数据衔接进行独立代码审查**（按约定不将 D 的自测计作独立复核），并在关闭 `ALLOW_AI_STUB` 的真实配置下与 A、C、D 共同走通完整业务闭环。
