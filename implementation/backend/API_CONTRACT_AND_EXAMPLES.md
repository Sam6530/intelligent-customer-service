# B角色业务接口完整规范与实际请求/响应示例（供 A、C、D 正式对接）

本文档与 `implementation/backend/` 实际代码及 `/api/openapi.json` 完全一致，覆盖 PR #2 评审确定的全部字段、枚举、必填项、状态机、失败幂等语义与实际请求/响应 JSON 示例。A 可在前端适配层（`src/api/`）按本文档转换；所有列表接口仅返回摘要，不携带完整正文或全量对话历史。

---

## 1. 通用枚举、必填与统一规则

### 1.1 统一业务分类 `category`（知识与工单共用）

| 枚举值 | 中文含义 | 默认值与授权关系 |
|---|---|---|
| `ACADEMIC` | 教务学籍 | 需 `admin` 或 `staff_ticket_scopes` 含 `ACADEMIC` / `*` |
| `FINANCIAL_AID` | 奖助勤贷 | 需 `admin` 或 `staff_ticket_scopes` 含 `FINANCIAL_AID` / `*` |
| `DORM_LOGISTICS` | 宿管后勤 | 需 `admin` 或 `staff_ticket_scopes` 含 `DORM_LOGISTICS` / `*` |
| `NETWORK_CARD` | 校园卡与网络 | 需 `admin` 或 `staff_ticket_scopes` 含 `NETWORK_CARD` / `*` |
| `FINANCE` | 财务缴费 | 需 `admin` 或 `staff_ticket_scopes` 含 `FINANCE` / `*` |
| `STUDENT_AFFAIRS` | 学工与综合事务 | 需 `admin` 或 `staff_ticket_scopes` 含 `STUDENT_AFFAIRS` / `*` |
| `GENERAL` | 其他事务 | **知识新增与工单创建的默认值（`default="GENERAL"`）**；需 `admin` 或 `staff_ticket_scopes` 含 `GENERAL` / `*` |

- **管理员与工作人员 `*` 授权最终规则**：
  1. `admin` 角色默认拥有全部 7 个 `category` 的工单查询、任意分派、代回复与代关闭权限，不依赖 `staff_ticket_scopes` 表记录，且不受“仅当前 `assignee_id` 本人可回复/关闭”限制。
  2. `staff` 角色必须在 `staff_ticket_scopes` 表拥有对应 `category` 记录，或拥有 `scope_code = "*"`（综合服务台全分类工作人员授权），方可查询、查看及认领该分类工单；但 `staff`（含 `*` 授权）对已分派给他人的工单仍受负责人约束，非当前 `assignee_id` 本人直接回复或关闭返回 `403 TICKET_NOT_ASSIGNEE`。

### 1.2 知识可见范围 `visibility_scope`

| 枚举值 | 默认值 | 可查阅与参与检索的身份范围 |
|---|---|---|
| `PUBLIC` | **默认** | 匿名访客、学生（`student`）、工作人员（`staff`）、管理员（`admin`） |
| `AUTHENTICATED` | 否 | 任意已登录用户（`student` / `staff` / `admin`） |
| `STUDENT` | 否 | `student`、`staff`、`admin`（匿名访问详情返回 `401 AUTH_REQUIRED`） |
| `STAFF` | 否 | 仅 `staff`、`admin`（学生访问详情返回 `403 KNOWLEDGE_FORBIDDEN`） |
| `ADMIN` | 否 | 仅 `admin` |

### 1.3 来源字段与版本字段对应关系

- **知识来源字段**：
  - 知识创建、修改、公开列表/详情、管理列表/详情统一使用拆分的两个字段：
    - `source_name`（`string`，创建必填，1~200 字符，如 `"教务处公开办事指南"`）
    - `source_url`（`string | null`，可选，`<=500` 字符，若非空必须以 `http://` 或 `https://` 开头）
  - 问答回答中的引用快照 `citations[].source` 为服务端根据权威知识主表格式化后的只读字符串：有链接时为 `"source_name (source_url)"`，无链接时为 `"source_name"`（防止模型伪造来源 URL）。
- **知识版本字段（整数 `int >= 1`）**：
  - 公开接口（`GET /api/knowledge`、`GET /api/knowledge/{id}`）及问答引用（`citations[].version`）：字段名为 `version`（整数，如 `1`；若 A 前端展示层使用 `"v1"` 字符串可在适配层转换）。
  - 管理接口（`GET /api/admin/knowledge*`）：区分 `current_version`（`int`，当前最新正文版本）与 `indexed_version`（`int | null`，当前已完成索引就绪的版本），同时提供布尔快捷字段 `is_index_ready`（当且仅当 `publish_status == "PUBLISHED" && index_status == "READY" && indexed_version == current_version` 时为 `true`）。

### 1.4 “先发布、后索引”流程（请 A 取消发布按钮的 `READY` 限制）

1. **新建草稿不建索引**：新增知识或上传文档后初始状态为 `publish_status = "DRAFT"`、`index_status = "PENDING"`、`is_index_ready = false`。
2. **A 前端按钮控制规则**：
   - **“发布”按钮必须取消 `index_status === "READY"` 的前置限制**！只要 `publish_status` 为 `"DRAFT"` 或 `"DISABLED"` 即可点击调用 `POST /api/admin/knowledge/{id}/publish`。
   - **“停用”按钮**：仅在 `publish_status === "PUBLISHED"` 时可点击（草稿直接停用会返回 `409 INVALID_STATE_TRANSITION`）。
   - **“重试索引”按钮**：在 `publish_status === "PUBLISHED"`（尤其是 `index_status === "FAILED"`）时调用 `POST /api/admin/knowledge/{id}/reindex`。
3. **发布成功 ≠ 可用于 AI 问答**：
   - 调用发布接口返回 `200 OK` 时，`publish_status` 变为 `"PUBLISHED"`，但后台索引任务刚入队（`index_status = "PENDING"`，`is_index_ready = false`）。此时该指南可在公开知识页被浏览，但**尚未进入 AI 检索范围**；只有在 Worker 完成切分与索引回写、使 `index_status == "READY"` 且 `indexed_version == current_version`（即 `is_index_ready == true`）后，才能参与 AI 问答检索。
   - **状态查询与失败原因**：轮询或刷新 `GET /api/admin/knowledge`（列表含 `index_status`、`indexed_version`、`is_index_ready`、`index_error`）或 `GET /api/admin/knowledge/{id}`（额外含 `latest_task` 的 `status`、`attempt_count`、`max_attempts`、`error_code`、`error_message`）。

---

## 2. 知识接口实际请求与响应示例

### 2.1 知识公开列表 `GET /api/knowledge?page=1&page_size=8&category=ACADEMIC&q=休学`

- 权限：可匿名（已登录时自动按当前角色扩展可见范围；仅返回 `publish_status == "PUBLISHED"` 的知识摘要，**不含 `content` 正文**）。
- 分页参数：`page`（默认 `1`），`page_size`（默认 `20`，上限 `50`）。

**响应 `200 OK`**：
```json
{
  "items": [
    {
      "id": "knw_7f8a9b0c1d2e3f4a5b6c7d8e",
      "title": "本科生休学与复学办理指南",
      "category": "ACADEMIC",
      "summary": "说明本科生因病或个人事由申请休学及期满复学的材料与流程。",
      "source_name": "教务处公开办事指南",
      "source_url": "https://campus-guide.example.edu/academic/suspension",
      "visibility_scope": "PUBLIC",
      "version": 1,
      "index_status": "READY",
      "is_index_ready": true,
      "has_attachment": true,
      "published_at": "2026-12-14T11:20:00.120000+00:00",
      "updated_at": "2026-12-14T11:20:05.450000+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 8
}
```

### 2.2 知识公开详情 `GET /api/knowledge/{id}`

**响应 `200 OK`**：
```json
{
  "id": "knw_7f8a9b0c1d2e3f4a5b6c7d8e",
  "title": "本科生休学与复学办理指南",
  "category": "ACADEMIC",
  "summary": "说明本科生因病或个人事由申请休学及期满复学的材料与流程。",
  "source_name": "教务处公开办事指南",
  "source_url": "https://campus-guide.example.edu/academic/suspension",
  "visibility_scope": "PUBLIC",
  "version": 1,
  "index_status": "READY",
  "is_index_ready": true,
  "has_attachment": true,
  "published_at": "2026-12-14T11:20:00.120000+00:00",
  "updated_at": "2026-12-14T11:20:05.450000+00:00",
  "content": "# 本科生休学与复学办理指南\n\n全日制在校本科生每次休学期限一般为一学年，期满前两周内须在教务系统提交复学申请。",
  "attachment": {
    "filename": "suspension_guide.md",
    "mime_type": "text/markdown; charset=utf-8",
    "size_bytes": 1280,
    "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "download_url": "/api/knowledge/knw_7f8a9b0c1d2e3f4a5b6c7d8e/attachment"
  }
}
```

### 2.3 知识管理列表 `GET /api/admin/knowledge?page=1&page_size=20`

- 权限：管理员（`admin`）。支持可选查询参数 `publish_status`、`index_status`、`visibility_scope`、`category`、`q`。列表不含 `content` 正文。

**响应 `200 OK`**：
```json
{
  "items": [
    {
      "id": "knw_7f8a9b0c1d2e3f4a5b6c7d8e",
      "title": "本科生休学与复学办理指南",
      "category": "ACADEMIC",
      "summary": "说明本科生因病或个人事由申请休学及期满复学的材料与流程。",
      "source_name": "教务处公开办事指南",
      "source_url": "https://campus-guide.example.edu/academic/suspension",
      "visibility_scope": "PUBLIC",
      "publish_status": "PUBLISHED",
      "current_version": 2,
      "index_status": "FAILED",
      "indexed_version": null,
      "is_index_ready": false,
      "index_error": "PDF附件第3页文本流解析异常，请检查文件后点击重试索引",
      "has_attachment": true,
      "created_by": "usr_admin01a2b3c4d5e6f7a8b9",
      "updated_by": "usr_admin01a2b3c4d5e6f7a8b9",
      "published_at": "2026-12-14T11:20:00.120000+00:00",
      "disabled_at": null,
      "created_at": "2026-12-14T11:15:00.000000+00:00",
      "updated_at": "2026-12-14T11:30:10.000000+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 2.4 知识管理详情 `GET /api/admin/knowledge/{id}`

**响应 `200 OK`**：
```json
{
  "id": "knw_7f8a9b0c1d2e3f4a5b6c7d8e",
  "title": "本科生休学与复学办理指南",
  "category": "ACADEMIC",
  "summary": "说明本科生因病或个人事由申请休学及期满复学的材料与流程。",
  "source_name": "教务处公开办事指南",
  "source_url": "https://campus-guide.example.edu/academic/suspension",
  "visibility_scope": "PUBLIC",
  "publish_status": "PUBLISHED",
  "current_version": 1,
  "index_status": "READY",
  "indexed_version": 1,
  "is_index_ready": true,
  "index_error": null,
  "has_attachment": false,
  "created_by": "usr_admin01a2b3c4d5e6f7a8b9",
  "updated_by": "usr_admin01a2b3c4d5e6f7a8b9",
  "published_at": "2026-12-14T11:20:00.120000+00:00",
  "disabled_at": null,
  "created_at": "2026-12-14T11:15:00.000000+00:00",
  "updated_at": "2026-12-14T11:20:05.450000+00:00",
  "content": "# 本科生休学与复学办理指南\n\n全日制在校本科生每次休学期限一般为一学年。",
  "attachment": null,
  "versions": [
    {
      "version": 1,
      "title": "本科生休学与复学办理指南",
      "category": "ACADEMIC",
      "visibility_scope": "PUBLIC",
      "has_attachment": false,
      "created_by": "usr_admin01a2b3c4d5e6f7a8b9",
      "created_at": "2026-12-14T11:15:00.000000+00:00"
    }
  ],
  "latest_task": {
    "task_id": "tsk_3a4b5c6d7e8f9a0b1c2d3e4f",
    "task_type": "BUILD_INDEX",
    "version": 1,
    "status": "SUCCEEDED",
    "attempt_count": 1,
    "max_attempts": 3,
    "error_code": null,
    "error_message": null,
    "created_at": "2026-12-14T11:20:00.120000+00:00",
    "updated_at": "2026-12-14T11:20:05.450000+00:00"
  }
}
```

### 2.5 知识新增 `POST /api/admin/knowledge`（需 `admin` + `X-CSRF-Token`）

- 必填项：`title`（1~200）、`content`（1~200000）、`source_name`（1~200）。
- 可选项：`category`（默认 `"GENERAL"`）、`visibility_scope`（默认 `"PUBLIC"`）、`summary`（<=500）、`source_url`（<=500）。

**请求 JSON**：
```json
{
  "title": "本科生休学与复学办理指南",
  "category": "ACADEMIC",
  "summary": "说明休复学条件与材料清单。",
  "content": "# 本科生休学与复学办理指南\n\n全日制在校本科生每次休学期限一般为一学年。",
  "source_name": "教务处公开办事指南",
  "source_url": "https://campus-guide.example.edu/academic/suspension",
  "visibility_scope": "PUBLIC"
}
```
**响应 `201 Created`**：返回 `KnowledgeAdminDetail`（同 2.4，此时 `publish_status: "DRAFT"`，`current_version: 1`，`index_status: "PENDING"`，`is_index_ready: false`，`latest_task: null`）。

### 2.6 知识修改 `PATCH /api/admin/knowledge/{id}`（或 `PUT`，需 `admin` + `X-CSRF-Token`）

- 全部字段可选，传入的字段若有实际变更会自动将 `current_version + 1`、`index_status` 重置为 `"PENDING"` 并立即失活旧版切片；若当前处于 `PUBLISHED`，自动入队新版本 `BUILD_INDEX` 任务。

**请求 JSON**：
```json
{
  "content": "# 本科生休学与复学办理指南（2026修订）\n\n复学申请须于期满前四周内在线提交。",
  "visibility_scope": "STUDENT"
}
```
**响应 `200 OK`**：返回更新后的 `KnowledgeAdminDetail`（`current_version` 递增为 `2`）。

### 2.7 知识文件上传 `POST /api/admin/knowledge/upload`（`multipart/form-data`，需 `admin` + `X-CSRF-Token`）

- 支持格式：`.md`、`.txt`、`.pdf`、`.docx`，单文件大小上限 `10 MB`（超限返回 `413 FILE_TOO_LARGE`，非法格式返回 `422 UNSUPPORTED_FILE_TYPE`，伪造文件头返回 `422 INVALID_FILE_CONTENT`）。
- 表单字段：
  - `file`（必填，二进制文件）
  - `title`（必填，1~200）
  - `source_name`（必填，1~200）
  - `category`（可选，默认 `"GENERAL"`）
  - `visibility_scope`（可选，默认 `"PUBLIC"`）
  - `summary`、`content`、`source_url`（均可选；对于 `.md`/`.txt` 若未传 `content` 会自动提取文本正文；对于 `.pdf`/`.docx` 由发布后的后台 Worker 解析文件切分）
- **响应 `201 Created`**：返回 `KnowledgeAdminDetail`（`has_attachment: true`，`attachment.download_url: "/api/admin/knowledge/{id}/attachment"`）。
- 补充操作：
  - 替换已有知识附件：`POST /api/admin/knowledge/{id}/attachment`（`multipart/form-data` 字段 `file`）-> `200 OK` 返回 `KnowledgeAdminDetail`。
  - 发布知识：`POST /api/admin/knowledge/{id}/publish`（无请求体）-> `200 OK` 返回 `KnowledgeAdminDetail`（`publish_status: "PUBLISHED"`, `index_status: "PENDING"`）。
  - 停用知识：`POST /api/admin/knowledge/{id}/disable`（无请求体）-> `200 OK` 返回 `KnowledgeAdminDetail`（`publish_status: "DISABLED"`）。
  - 重试索引：`POST /api/admin/knowledge/{id}/reindex`（无请求体）-> `200 OK` 返回 `KnowledgeAdminDetail`。

---

## 3. 会话、问答引用与反馈实际请求与响应示例

### 3.1 创建会话 `POST /api/conversations`（需登录 + `X-CSRF-Token`）

**请求 JSON**（`title` 可选，传 `{}` 时默认标题为 `"校园事务咨询"`，并在首轮提问成功后自动用首个问题前 40 字更新会话标题）：
```json
{}
```
**响应 `201 Created`**：
```json
{
  "id": "conv_112233445566778899aabbcc",
  "title": "校园事务咨询",
  "turn_count": 0,
  "created_at": "2026-12-14T12:00:00.000000+00:00",
  "updated_at": "2026-12-14T12:00:00.000000+00:00"
}
```

### 3.2 本人会话摘要列表 `GET /api/conversations?page=1&page_size=20`（需登录）

- 列表仅返回摘要与 `turn_count`，**不携带 `turns` 历史明细**。

**响应 `200 OK`**：
```json
{
  "items": [
    {
      "id": "conv_112233445566778899aabbcc",
      "title": "本科生休学期限与复学申请时间是什么？",
      "turn_count": 1,
      "created_at": "2026-12-14T12:00:00.000000+00:00",
      "updated_at": "2026-12-14T12:01:12.300000+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 3.3 提问并返回扁平单轮回答 `POST /api/conversations/{id}/messages`（需登录 + `X-CSRF-Token`）

- 必填项：`request_id`（`^[A-Za-z0-9._:-]{1,64}$`）、`question`（1~2000 字符）。
- 服务端时间预算：`AI_TIMEOUT_SECONDS=25`，建议 A 客户端请求超时保持 `>= 35s`（A 当前 90s 完全覆盖）。

**请求 JSON**：
```json
{
  "request_id": "req_20261214_chat_0001",
  "question": "本科生休学期限与复学申请时间是什么？"
}
```

**响应 `200 OK`（扁平单轮 `QATurnResponse`，顶层直接包含 `status` / `answer` / `citations` / `request_id` 及供反馈和建单关联的 `answer_id`）**：
```json
{
  "request_id": "req_20261214_chat_0001",
  "conversation_id": "conv_112233445566778899aabbcc",
  "question_id": "qst_a1b2c3d4e5f60718293a4b5c",
  "answer_id": "ans_f1e2d3c4b5a69788695a4b3c",
  "sequence_no": 1,
  "question": "本科生休学期限与复学申请时间是什么？",
  "status": "ANSWERED",
  "status_label": "已依据有效指南回答",
  "answer": "根据《本科生休学与复学办理指南》（版本 v1）：每次休学期限一般为一学年，休学期满前两周内须在教务系统提交复学申请。",
  "citations": [
    {
      "knowledge_id": "knw_7f8a9b0c1d2e3f4a5b6c7d8e",
      "version": 1,
      "chunk_id": "chk_00112233445566778899aabb",
      "title": "本科生休学与复学办理指南",
      "source": "教务处公开办事指南 (https://campus-guide.example.edu/academic/suspension)",
      "excerpt": "全日制在校本科生每次休学期限一般为一学年，期满前两周内须在教务系统提交复学申请。",
      "source_current_status": "ACTIVE",
      "source_current_status_label": "来源当前有效（版本 v1）",
      "source_current_version": 1
    }
  ],
  "latency_ms": 842,
  "feedback": null,
  "question_created_at": "2026-12-14T12:01:11.450000+00:00",
  "answer_created_at": "2026-12-14T12:01:12.300000+00:00",
  "is_idempotent_replay": false
}
```
> 注：当 `status` 为 `"NEED_CLARIFICATION"` 或 `"NO_EVIDENCE"` 时，仍返回 `200 OK` 并写入历史会话（拥有 `answer_id`，可点反馈或一键转工单），且 `citations` 恒为空数组 `[]`。

### 3.4 本人会话详情 `GET /api/conversations/{id}`（含历史 `turns` 与引用当前状态说明）

- **引用 `source_current_status` 与知识 `publish_status` 的区别**：
  - 知识 `publish_status`（`DRAFT` / `PUBLISHED` / `DISABLED`）描述知识文档自身当前是否对外发布；
  - 历史回答引用中的 `source_current_status` 描述**“历史回答生成时冻结的版本快照（`citations[].version`）相对于知识当前实时状态与当前阅读者权限的关系”**：
    - `ACTIVE`：该知识目前仍为 `PUBLISHED`、当前用户可见，且现行版本仍等于引用版本；
    - `UPDATED`：该知识目前仍为 `PUBLISHED` 且可见，但已升级到更新版本（`source_current_version > version`），提示用户本条历史回答基于旧版快照；
    - `DISABLED`：该知识目前已被停用（`publish_status == "DISABLED"`），不再用于新问答，仅保留历史快照；
    - `UNAVAILABLE`：该知识不存在、未发布，或因 `visibility_scope` 收紧导致当前用户已失去查阅权限。

**响应 `200 OK`**：
```json
{
  "id": "conv_112233445566778899aabbcc",
  "title": "本科生休学期限与复学申请时间是什么？",
  "created_at": "2026-12-14T12:00:00.000000+00:00",
  "updated_at": "2026-12-14T12:01:12.300000+00:00",
  "turns": [
    {
      "request_id": "req_20261214_chat_0001",
      "conversation_id": "conv_112233445566778899aabbcc",
      "question_id": "qst_a1b2c3d4e5f60718293a4b5c",
      "answer_id": "ans_f1e2d3c4b5a69788695a4b3c",
      "sequence_no": 1,
      "question": "本科生休学期限与复学申请时间是什么？",
      "status": "ANSWERED",
      "status_label": "已依据有效指南回答",
      "answer": "根据《本科生休学与复学办理指南》（版本 v1）：每次休学期限一般为一学年，休学期满前两周内须在教务系统提交复学申请。",
      "citations": [
        {
          "knowledge_id": "knw_7f8a9b0c1d2e3f4a5b6c7d8e",
          "version": 1,
          "chunk_id": "chk_00112233445566778899aabb",
          "title": "本科生休学与复学办理指南",
          "source": "教务处公开办事指南 (https://campus-guide.example.edu/academic/suspension)",
          "excerpt": "全日制在校本科生每次休学期限一般为一学年，期满前两周内须在教务系统提交复学申请。",
          "source_current_status": "UPDATED",
          "source_current_status_label": "来源知识已更新至新版本 v2（本条回答引用的是历史版本 v1）",
          "source_current_version": 2
        }
      ],
      "latency_ms": 842,
      "feedback": {
        "id": "fbk_99887766554433221100aabb",
        "answer_id": "ans_f1e2d3c4b5a69788695a4b3c",
        "rating": "HELPFUL",
        "reason_code": null,
        "comment": "流程讲得很清楚",
        "is_updated": false,
        "created_at": "2026-12-14T12:02:00.000000+00:00",
        "updated_at": "2026-12-14T12:02:00.000000+00:00"
      },
      "question_created_at": "2026-12-14T12:01:11.450000+00:00",
      "answer_created_at": "2026-12-14T12:01:12.300000+00:00",
      "is_idempotent_replay": false
    }
  ]
}
```

### 3.5 AI 失败、幂等重试与进行中重放规则

- **不写脏问答记录**：模型超时、限流、暂不可用、知识未就绪或生成期间知识更新/权限撤销时，服务端**不会向 `question_messages` / `answers` 写入失败记录**，统一返回 4xx/5xx 错误体 `{"error":{"code":"...","message":"...","request_id":"..."}}`。A 保留输入框原问题文本，展示 `error.message` 并提供“重试”与“转人工工单”入口。
- **稳定错误码对照表**：
  | HTTP 状态码 | `error.code` | 触发场景与前端建议行为 |
  |---|---|---|
  | `504` | `AI_TIMEOUT` | 模型响应超时；可直接用**原 `request_id`**（相同问题）点击重试，或转人工工单 |
  | `429` | `AI_RATE_LIMITED` | 模型或上游触发限流；提示稍后用原 `request_id` 重试，或转人工工单 |
  | `503` | `KNOWLEDGE_NOT_READY` | 当前可见已发布知识仍在建立索引尚未就绪；提示稍后重试或转工单 |
  | `503` | `AI_UNAVAILABLE` | AI 服务暂不可用；提示重试或直接人工建单 |
  | `409` | `KNOWLEDGE_STATE_CHANGED` | 生成期间所引用知识刚刚更新或停用，保存前拦截；可用原 `request_id` 或新 `request_id` 重新提问获取最新依据 |
  | `409` | `REQUEST_IN_PROGRESS` | 同一用户 + 同一 `request_id` + 相同问题的请求仍在服务端处理中（45s 锁期内）；前端勿清空表单，等待原请求返回或稍后以同一 `request_id` 重放获取结果 |
  | `409` | `REQUEST_ID_CONFLICT` | 同一用户复用了已存在的 `request_id`，但修改了会话 ID 或问题/工单内容；**只要用户修改了输入文本，前端必须生成新的 `request_id`** |
  | `401` / `403` | `SESSION_INVALID` / `SESSION_EXPIRED` / `CITATION_FORBIDDEN` | 生成期间退登、会话过期或角色被降权导致引用无权限，保存前复查拦截 |
- **相同 `request_id` 重试语义**：
  - 若上次请求已成功落库（客户端因网络抖动未收到响应），用相同 `request_id` 和相同问题重试会直接返回 `200 OK` 原结果（`is_idempotent_replay: true`），绝不重复调用模型或新增问答行；
  - 若上次请求因 `504` / `429` / `503` / `409 KNOWLEDGE_STATE_CHANGED` 失败（幂等状态为 `FAILED_RETRYABLE`），用相同 `request_id` 和相同问题点击重试会安全重新发起生成，成功后仅产生 1 条问答记录。

### 3.6 回答反馈 `POST /api/answers/{id}/feedback`（需本人登录 + `X-CSRF-Token`）

- 统一使用 `rating: "HELPFUL" | "UNHELPFUL"`，可选 `reason_code`（`<=64`）、`comment`（`<=500`）。对同一回答重复提交时**覆盖更新本人唯一一条反馈记录**，通过 `is_updated` 区分首次创建与覆盖更新。

**首次提交请求 JSON**：
```json
{
  "rating": "HELPFUL",
  "comment": "流程讲得很清楚"
}
```
**首次提交响应 `200 OK`**（`is_updated: false`）：
```json
{
  "id": "fbk_99887766554433221100aabb",
  "answer_id": "ans_f1e2d3c4b5a69788695a4b3c",
  "rating": "HELPFUL",
  "reason_code": null,
  "comment": "流程讲得很清楚",
  "is_updated": false,
  "created_at": "2026-12-14T12:02:00.000000+00:00",
  "updated_at": "2026-12-14T12:02:00.000000+00:00"
}
```

**重复提交覆盖更新请求 JSON**：
```json
{
  "rating": "UNHELPFUL",
  "reason_code": "OUTDATED",
  "comment": "复学提前周数与学院最新通知不一致"
}
```
**覆盖更新响应 `200 OK`**（同一 `id`，`is_updated: true`）：
```json
{
  "id": "fbk_99887766554433221100aabb",
  "answer_id": "ans_f1e2d3c4b5a69788695a4b3c",
  "rating": "UNHELPFUL",
  "reason_code": "OUTDATED",
  "comment": "复学提前周数与学院最新通知不一致",
  "is_updated": true,
  "created_at": "2026-12-14T12:02:00.000000+00:00",
  "updated_at": "2026-12-14T12:03:15.200000+00:00"
}
```

---

## 4. 工单创建、摘要预览与工作人员处理接口示例

### 4.1 工单摘要草稿预览 `POST /api/tickets/draft-summary`（可选调用，不落库）

- 支持两种场景：
  1. 已有问答记录：传 `{"conversation_id": "conv_...", "answer_id": "ans_..."}`；
  2. **AI 失败无成功回答、无 `answer_id`**（甚至尚未建会话）：传 `{"conversation_id": "conv_...", "draft_question": "前端保留的用户原问题"}` 或仅传 `{"draft_question": "..."}`。当 AI 不可用时，服务端自动降级返回 `is_ai_generated: false` 并预填原问题，绝不返回 5xx 阻塞建单。

**请求 JSON（AI 失败后带保留原问题预览）**：
```json
{
  "conversation_id": "conv_112233445566778899aabbcc",
  "draft_question": "境外交换返校后跨专业选修学分如何认定？"
}
```
**响应 `200 OK`**：
```json
{
  "conversation_id": "conv_112233445566778899aabbcc",
  "answer_id": null,
  "suggested_title": "咨询：境外交换返校后跨专业选修学分如何认定？",
  "suggested_question": "境外交换返校后跨专业选修学分如何认定？",
  "suggested_category": "GENERAL",
  "context_preview": [],
  "is_ai_generated": false,
  "notice": "AI摘要服务暂不可用，已为您预填原始提问内容，确认或补充说明后即可直接提交工单。"
}
```

### 4.2 创建工单 `POST /api/tickets`（支持关联回答建单 & 无 `answer_id` 人工建单）

- **必填项**：
  - `request_id`（1~64 字符，工单幂等键）
  - `title`（1~200 字符，工单标题）
  - `confirmed_question`（1~4000 字符，用户确认后的核心问题）
- **可选项**：
  - `category`（可选，默认 `"GENERAL"`，7 个标准分类之一）
  - `description`（可选，<=4000 字符，用户补充说明）
  - `conversation_id`（可选，无会话或独立人工建单传 `null` 或省略）
  - `answer_id`（可选，**AI 失败无成功回答或直接人工建单时传 `null` 或省略**）

**请求 JSON（AI 失败后无 `answer_id` 人工建单示例）**：
```json
{
  "request_id": "req_20261214_tkt_0001",
  "title": "咨询：境外交换返校后跨专业选修学分认定材料",
  "confirmed_question": "请问境外交换一学期返校后，跨院系选修课学分认定需要交哪些表格到哪个窗口？",
  "category": "ACADEMIC",
  "description": "问答超时未返回结果，烦请教务老师人工指引。",
  "conversation_id": "conv_112233445566778899aabbcc",
  "answer_id": null
}
```
**响应 `201 Created`**（相同 `request_id` 幂等重放时返回 `200 OK` 且 `is_idempotent_replay: true`）：
```json
{
  "id": "tkt_5566778899aabbccddeeff00",
  "title": "咨询：境外交换返校后跨专业选修学分认定材料",
  "confirmed_question": "请问境外交换一学期返校后，跨院系选修课学分认定需要交哪些表格到哪个窗口？",
  "category": "ACADEMIC",
  "status": "OPEN",
  "status_label": "待分派",
  "user_id": "usr_stu01a2b3c4d5e6f7a8b9c0d",
  "submitter_display_name": "张同学",
  "assignee_id": null,
  "assignee_display_name": null,
  "conversation_id": "conv_112233445566778899aabbcc",
  "answer_id": null,
  "assigned_at": null,
  "replied_at": null,
  "closed_at": null,
  "created_at": "2026-12-14T12:10:00.000000+00:00",
  "updated_at": "2026-12-14T12:10:00.000000+00:00",
  "description": "问答超时未返回结果，烦请教务老师人工指引。",
  "resolution_note": null,
  "context_snapshot": [],
  "replies": [],
  "events": [
    {
      "id": "tev_102030405060708090a0b0c0",
      "actor_id": "usr_stu01a2b3c4d5e6f7a8b9c0d",
      "actor_display_name": "张同学",
      "event_type": "CREATED",
      "from_status": null,
      "to_status": "OPEN",
      "created_at": "2026-12-14T12:10:00.000000+00:00"
    }
  ],
  "is_idempotent_replay": false
}
```

### 4.3 工单列表 `GET /api/tickets`（本人）与 `GET /api/staff/tickets`（工作人员授权范围内）

- `GET /api/tickets?page=1&page_size=20&status=OPEN`：仅返回当前登录用户本人提交的工单摘要。
- `GET /api/staff/tickets?page=1&page_size=20&status=OPEN&category=ACADEMIC&assigned_to_me=false`：仅返回当前工作人员获授权分类内的工单摘要（查询未授权分类返回 `403 STAFF_SCOPE_FORBIDDEN`）。
- 列表项均不包含长字段 `context_snapshot`、`replies`、`events`。

**响应 `200 OK`**：
```json
{
  "items": [
    {
      "id": "tkt_5566778899aabbccddeeff00",
      "title": "咨询：境外交换返校后跨专业选修学分认定材料",
      "confirmed_question": "请问境外交换一学期返校后，跨院系选修课学分认定需要交哪些表格到哪个窗口？",
      "category": "ACADEMIC",
      "status": "OPEN",
      "status_label": "待分派",
      "user_id": "usr_stu01a2b3c4d5e6f7a8b9c0d",
      "submitter_display_name": "张同学",
      "assignee_id": null,
      "assignee_display_name": null,
      "conversation_id": "conv_112233445566778899aabbcc",
      "answer_id": null,
      "assigned_at": null,
      "replied_at": null,
      "closed_at": null,
      "created_at": "2026-12-14T12:10:00.000000+00:00",
      "updated_at": "2026-12-14T12:10:00.000000+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 4.4 工单严格状态机、处理人限制与错误码（供 A 控制工作人员操作按钮）

| 当前状态 | 允许的操作 | 禁止的操作（返回 `409 INVALID_STATE_TRANSITION`） | 处理人与范围限制 |
|---|---|---|---|
| `OPEN`（待分派） | `assign`（认领或分派 -> `ASSIGNED`） | `reply`、`close`（未分派禁止直接回复或关闭） | 操作人须具备该工单 `category` 授权（越界 `403 STAFF_SCOPE_FORBIDDEN`）；指定他人须有该类分派权，目标账号必须为活跃 `staff`/`admin`（否则 `422 INVALID_ASSIGNEE_ROLE`）且具备该分类授权（否则 `403 ASSIGNEE_OUT_OF_SCOPE`） |
| `ASSIGNED`（处理中） | `reply`（回复 -> `REPLIED`）、`assign`（改派 -> `ASSIGNED`） | `close`（**未向用户提交处理回复前禁止直接关闭**） | `reply` 仅允许当前 `assignee_id` 本人或 `admin` 执行（其他工作人员返回 `403 TICKET_NOT_ASSIGNEE`） |
| `REPLIED`（已回复待结单） | `reply`（追加回复 -> `REPLIED`）、`close`（结单 -> `CLOSED`）、`assign`（改派 -> `ASSIGNED`） | — | `reply` 与 `close` 仅允许当前 `assignee_id` 本人或 `admin` 执行（其他工作人员返回 `403 TICKET_NOT_ASSIGNEE`） |
| `CLOSED`（已关闭） | 只读查看 | `assign`、`reply`、`close`（已关闭工单禁止任何状态变更） | 本人通过 `GET /api/tickets/{id}` 查看，获授权工作人员通过 `GET /api/staff/tickets/{id}` 查看 |

> 辅助接口：`GET /api/staff/tickets/assignees?category=ACADEMIC` 仅供该类分派人员或管理员查询，返回该分类下可合法接收分派的工作人员与管理员列表 `[{"id": "usr_...", "display_name": "教务王老师", "roles": ["staff"], "staff_ticket_scopes": ["ACADEMIC"]}]`，便于 A 渲染分派下拉框；认领给本人时 `POST /api/staff/tickets/{id}/assign` 直接传 `{}` 即可。

### 4.5 工单分派、回复、关闭与详情示例

1. **认领/分派 `POST /api/staff/tickets/{id}/assign`**
   - 请求（认领给当前工作人员本人）：`{}`（或指定他人：`{"assignee_id": "usr_staff01a2b3c4d5e6f7a8b9"}`）
   - 响应 `200 OK`：返回完整 `TicketDetailResponse`（`status: "ASSIGNED"`, `assignee_id: "usr_staff01..."`, `assigned_at: "..."`）。
2. **回复工单 `POST /api/staff/tickets/{id}/reply`**
   - 请求：
     ```json
     {
       "content": "同学你好，请携带成绩单原件与《交流生学分认定申请表》经学院签章后交行政楼203教务窗口。"
     }
     ```
   - 响应 `200 OK`：返回完整 `TicketDetailResponse`（`status: "REPLIED"`, `replies` 数组新增一条回复记录）。
3. **关闭工单 `POST /api/staff/tickets/{id}/close`**
   - 请求：
     ```json
     {
       "resolution_note": "已书面指引学分认定所需表格与办理窗口"
     }
     ```
     （`resolution_note` 可选，传 `{}` 亦可）
   - 响应 `200 OK`：返回完整 `TicketDetailResponse`（`status: "CLOSED"`，`closed_at` 非空，`events` 完整记录 `CREATED -> ASSIGNED -> REPLIED -> CLOSED`）。
4. **工单详情 `GET /api/tickets/{id}`（本人）与 `GET /api/staff/tickets/{id}`（工作人员）**：均返回上述完整 `TicketDetailResponse` 结构（跨用户读取他人私人工单返回 `403 OBJECT_FORBIDDEN`）。

## 工单查询与改派示例

- GET /api/staff/tickets?group=queue&category=ACADEMIC&q=休学&page=1&page_size=8 查询待认领工单。先按分类和状态限制可见范围，再过滤标题、计数与分页。本人各组用 assigned_to_me=true 和 status 参数。group=supervise 查看有分派权分类内他人负责的工单。管理员用 group=gap 查没有在用普通工作人员覆盖的待认领单。
- GET /api/staff/tickets/assignees?category=ACADEMIC 缺少分类返回 422，无分派权返回 403。POST /api/staff/tickets/{id}/assign 用 {} 认领，用 {"assignee_id":"乙的账号ID"} 明确分派或改派。后到的空请求返回 409，空白 ID 返回 422，重复指定原处理人返回 409。改派给本人也需要分派权。提交前复查双方权限。撤权后访问原详情返回 403。
- GET /api/tickets/alerts 可返回 {"handling":["ACADEMIC"],"dispatch":[],"mine":{},"staff":{"t1":"red","t2":"blue"}}。POST /api/tickets/t1/read 发送 {"workspace":"staff","event_id":"e1"}，成功返回 {"ok":true}，事件过期返回 409。个人视图使用 mine。已读按用户、工单和视图分别保存。

同一工单 t1 的详情节选如下。甲回复后丙改派给乙，乙回复后丙再交回甲。第二次改派完成时仍需甲重新回复才能关闭。

```json
{
  "id":"t1","status":"ASSIGNED","assignee_display_name":"甲","resolution_note":null,
  "context_snapshot":[{"question":"需要什么材料？","answer":"请准备申请表。"}],
  "replies":[
    {"author_display_name":"甲","content":"请先填写申请表。","created_at":"2026-12-20T08:00:00Z"},
    {"author_display_name":"乙","content":"材料已核对。","created_at":"2026-12-20T08:10:00Z"}
  ],
  "events":[
    {"actor_display_name":"丙","previous_handler":"甲","next_handler":"乙","from_status":"REPLIED","to_status":"ASSIGNED","created_at":"2026-12-20T08:05:00Z"},
    {"actor_display_name":"丙","previous_handler":"乙","next_handler":"甲","from_status":"REPLIED","to_status":"ASSIGNED","created_at":"2026-12-20T08:15:00Z"}
  ]
}
```

直接提交时 context_snapshot 为 []，人工历史照常返回。旧事件缺失交接字段时 previous_handler 或 next_handler 为 null，不用当前处理人补写。结单后例如 {"status":"CLOSED","resolution_note":"已核验材料"}。

统一入口见[工单接口约定](../../initialization/docs/接口协调与契约.md#工单授权与提醒)。
