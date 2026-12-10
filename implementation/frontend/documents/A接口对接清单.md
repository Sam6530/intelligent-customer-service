# A 前端接口对接清单（提案，未获 B/C/D 确认）

当前共享契约明确了路径类别、分页、引用和 AI 状态，但尚未确定所有业务字段。前端不修改共同契约；以下是演示及适配器暂用形状，不能作为其他成员已认可的结论。

所有字段定义及枚举以 `src/api/schema.ts` 为可检查样本；请求在 `src/api/index.ts` 集中封装。默认响应是 JSON 对象，无额外 data 包装。列表返回 `{items,total,page,page_size}`，当前请求 page_size=8、检索参数 q，ID 均为字符串。

## 给 C 的问题

1. 注册/登录请求是否使用 `{username,password,display_name?}`？建议注册返回 `{ok:true}` 后手动登录，登录与 me 返回 `{id,display_name,roles}`；退出返回 `{ok:true}`。这影响登录页及初始化。
2. 是否采用 `student/staff/admin` 角色值？一个用户能否具有多个角色？前端暂按数组处理，管理和工作人员权限分别判断。
3. CSRF 是否返回 `{csrf_token}`，请求头是否为 `X-CSRF-Token`？前端在每次登录/退出后清空 CSRF 缓存，包含注册登录在内的写请求先取 token。请确认 Cookie Path、SameSite、Secure、来源校验、局域网 HTTP 方案以及会话轮换后的 token 规则。
4. 角色修改暂用 `PATCH /api/admin/users/{id}/roles`，请求 `{roles:[...]}`，返回 User；用户列表 GET /api/admin/users。请确认最后一位管理员保护、自身降权以及工作人员授权范围规则。

## 给 B 的问题

1. 知识详情字段暂用 `{id,title,content,source,version,status,index_status,visibility,updated_at}`；version 暂为字符串。发布状态暂用 DRAFT/PUBLISHED/DISABLED，索引状态 PENDING/PROCESSING/READY/FAILED，可见范围 PUBLIC/AUTHENTICATED。列表目前复用详情类型；若列表不含正文，可分离列表 schema，请提供正式 OpenAPI。
2. 管理知识暂用 GET/POST /api/admin/knowledge、PATCH /api/admin/knowledge/{id}，正文写入 `{title,content,source,visibility}`；发布/停用暂用 POST `/{id}/publish`、`/{id}/disable`。是否要求索引就绪才能发布？前端暂按此限制按钮，请确认。
3. 上传暂用 POST /api/admin/knowledge/upload，multipart 字段 file，返回知识记录。前端暂有 10MB 和 txt/md/pdf/docx 的选择保护，不代表后端最终支持。请确认格式、上限、返回结构、错误码、任务状态接口及下载授权；正式对接时同步限制。演示模式不执行解析。
4. 会话创建暂传 `{}`，返回 Conversation `{id,title,updated_at,messages}`；消息提交 `{question,request_id}`，返回 `{id,question,answer,created_at}`；answer 在 D 的结果上增加业务 answer.id，供反馈和工单关联。请确认列表是否省略 messages，历史接口的字段与恢复方式。
5. 反馈暂传 `{helpful:boolean,comment:string}`、返回 `{ok:true}`；演示为覆盖本人原反馈。请确认是否覆盖、拒绝重复或保留多条。
6. 工单创建暂传 `{title,description,answer_id,request_id}`，answer_id 可为空；用户确认后才创建。Ticket 暂为 `{id,title,description,status,assignee_id,created_at,replies}`，回复为 `{id,content,author_name,created_at}`，状态 OPEN/ASSIGNED/REPLIED/CLOSED。请确认状态机及是否需要更多关联字段。
7. 工作人员列表/详情暂用 GET /api/staff/tickets 和 /{id}；POST /{id}/assign `{assignee_id}`、/reply `{content}`、/close `{}`，返回完整 Ticket。当前先输入工作人员 ID，是否可提供获授权的可分派人员列表？
8. 问答/工单以同用户 request_id 幂等，内容变化用新 ID；请提供冲突错误码、进行中请求重放语义和知识失效错误码。前端不会自动重试模型调用，失败后用户可重试。

## 给 D 的问题

1. 四种状态和 citation 字段按共享契约实现，正文按 Markdown 净化渲染。B 的 HTTP 返回结构是否按以上 message/answer 包装？请与 B 一起确认。
2. 浏览器当前等待 90 秒，服务端的总时间预算和超时/限流/知识更新错误码是什么？建议服务端预算低于客户端且预留传输时间。
3. 工单当前从原问题和已有回答产生可编辑草稿，没有调用尚未约定的摘要 HTTP 接口。如要使用 D 的摘要，请由 B 提供明确端点及错误语义。前端不直连模型。

以上问题不影响演示页面独立开发；确认后更新适配器、schema、mock 和测试，再做真实闭环。没有后端时，真实模式会显示连接错误，不会自动切换演示或伪造成功。
