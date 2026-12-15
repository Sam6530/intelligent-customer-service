# B角色交付与协作交接记录（含 PR #2 评审修改与 C/A/D 对接定稿）

## 1. 本轮按 PR #2 评论完成的修改清单

1. **修复 Worker 租约竞态、终态覆盖与迟到停用缺陷（待交 D 复验）**
   - 在 `knowledge_documents` 与 `knowledge_index_tasks` 增加 `lifecycle_seq` 生命周期代次（每次发布、停用、改版、重触发索引递增），并同步增量迁移 `20261214_0002_session_nullable_and_worker_fencing.py`。
   - 重构 `app/ai/gateway.py` 中的 `complete_index_task`、`fail_index_task` 与新增的 `renew_index_task_lease`：
     - 强制执行五重围栏校验：终态保护（`SUCCEEDED` / `FAILED` / `SUPERSEDED` 永不被覆盖）、当前 `PROCESSING` 状态校验、当前领取者 `worker_id` 校验、当前领取代次 `attempt_count` 校验、未过期有效租约 `lease_expires_at > now` 校验。
     - 校验 `task.lifecycle_seq == doc.lifecycle_seq` 与当前文档状态：旧停用任务（`DEACTIVATE_INDEX`）或旧建索引任务（`BUILD_INDEX`）在文档重新发布或改版后迟到完成/报错时，直接归档为 `SUPERSEDED`，绝不影响重新发布后的新索引切片与 `index_status`。

2. **落实 C 角色（`Qiekan088`）全部 4 项协调需求**
   - **匿名 CSRF 会话支持**：`user_sessions.user_id` 调整为允许为空（`nullable=True`），同步 ORM、Alembic 迁移 `20261214_0002` 与 `DatabaseSessionIdentityProvider.resolve_auth_context`（匿名会话访问公开接口返回匿名 `AuthContext` 并保留 `session_id` / `csrf_token`，访问需登录接口返回 `401 AUTH_REQUIRED`）。
   - **问答保存短事务重新核验身份与角色权限**：在 `IdentityProviderProtocol` 增加 `reverify_auth_context(db, auth_context)` 并在 `app/identity/deps.py` 提供 `reverify_auth_in_tx`；`qa_service.py` 阶段 3 保存事务内首先调用该接口核验当前账号激活状态、当前会话未退出/未过期及最新角色集合，并以重查后的最新角色复查引用知识可见范围（生成期间退登返回 `401 SESSION_INVALID`，降权导致越权引用返回 `403 CITATION_FORBIDDEN`，均不落库）。
   - **最近五轮历史按当前权限过滤**：`qa_service.py` 阶段 1 加载最近 5 轮历史（及 `ticket_service.py` 提取会话上下文）时，逐条核查历史回答引用知识当前是否仍为 `PUBLISHED` 且仍在当前身份 `allowed_knowledge_scopes()` 内，失去访问权限或已停用的知识回答不会再次进入模型上下文。
   - **明确工单与知识 `category` 枚举、默认值及授权规则**：固定为 `ACADEMIC`、`FINANCIAL_AID`、`DORM_LOGISTICS`、`NETWORK_CARD`、`FINANCE`、`STUDENT_AFFAIRS`、`GENERAL` 共 7 类，默认值为 `"GENERAL"`；明确 `admin` 全范围跨处理人权限与 `staff` 的 `"*"` 全分类工作人员权限边界。

3. **落实面向 A 前端的接口示例、发布规则、无 `answer_id` 建单与错误语义**
   - 编写完整接口规范与实际请求/响应 JSON 示例文档：[API_CONTRACT_AND_EXAMPLES.md](API_CONTRACT_AND_EXAMPLES.md)，覆盖知识公开/管理列表与详情、新增/修改/上传、会话创建/列表/详情 `turns` 与扁平单轮回答、反馈首次与覆盖更新 `is_updated`、工单摘要预览/创建/列表/详情/分派/回复/关闭及可分派人员列表 `GET /api/staff/tickets/assignees`。
   - 增强 `POST /api/tickets/draft-summary`（`conversation_id` 可选，新增 `draft_question` 字段支持 AI 失败未落库时预填原提问，AI 异常平滑降级）与 `POST /api/tickets`（`category` 默认 `"GENERAL"`，完整支持无成功回答、无 `answer_id`、无 `conversation_id` 时的人工建单）。
   - 在本地合并 `origin/main`（`88df413`），完整保留 `main` 已清理的 `README.md`、`AGENTS.md` 和 `initialization/` 材料，并同步更新共享契约 [接口协调与契约.md](../../initialization/docs/接口协调与契约.md)。

---

## 2. 真实 MySQL 迁移与回归自测记录（交 D 汇总与复验）

- **测试性质声明**：本次为 **B 模块真实 MySQL 迁移与契约替身自测**（基于本机真实 **MySQL Server 8.4.13** 隔离空库执行双版本迁移往返与 SQL 事务锁验证；Worker 缺陷专项回归测试待交 D 结合真实 Worker 进一步复验）。
- **Windows CMD 复现命令**：
  ```cmd
  cd implementation\backend
  .venv\Scripts\python.exe -m app.scripts.run_mysql_self_test
  ```
- **实际执行结果**：
  1. `alembic upgrade head`（`-> 20261210_0001 -> 20261214_0002`）-> `alembic downgrade base` -> `alembic upgrade head`：**通过**。
  2. `alembic check`（ORM 与真实 MySQL 8.4.13 表结构零漂移校验）：**通过**（`No new upgrade operations detected.`）。
  3. `pytest -v`：**9 项集成与专项回归测试全部通过（`9 passed`）**，新增 `test_worker_fencing_stale_lease_terminal_protection_and_late_deactivate` 与 `test_c_and_a_coordination_anon_session_reverify_history_filter_and_manual_ticket`。
