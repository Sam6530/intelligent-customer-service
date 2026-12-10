# 智能客服或校园事务问答系统

软件工程课程项目，以校园公开办事指南为场景，提供知识查询、带来源的问答、历史记录、反馈和未解决问题转工单。

当前先完成可运行项目，不以需求分析文档为开工前提，不设置分阶段版本关卡。

## 成员分工

| 成员 | 主责 | 对应内容 |
|---|---|---|
| A | 前端与页面集成 | 用户及管理页面、接口接入、交互与前端自测 |
| B | 数据库与业务后端 | 数据结构和迁移、知识业务、问答记录、反馈、工单、事务 |
| C | 身份与治理 | 注册登录、会话、角色管理、对象访问及管理权限 |
| D | AI模块与测试组织 | 解析切分、索引检索、模型调用、提示词、引用校验、降级；系统测试与复验 |

各人负责自己模块的自测与修复。A与C交叉检查页面及权限，B与D交叉检查数据与AI调用；D组织系统回归，D的AI实现由B审查，回答效果由其他成员共同复核。

## 技术框架

前端使用 Vue 3、TypeScript、Vite、Element Plus；后端使用 Python、FastAPI、SQLAlchemy、Alembic 与 MySQL。采用模块化单体，慢任务由后台Worker处理，AI使用外部模型API。当前围绕局域网开发和演示，不安排云服务器部署。

## 目录

```text
intelligent-customer-service/
├─ README.md
├─ AGENTS.md
├─ implementation/
│  └─ skills/
│     ├─ customer-service-a-frontend/SKILL.md
│     ├─ customer-service-b-backend/SKILL.md
│     ├─ customer-service-c-identity/SKILL.md
│     └─ customer-service-d-ai/SKILL.md
├─ documents/
│  └─ development/
│     ├─ 开发共同约定.md
│     └─ 接口协调与契约.md
└─ initialization/                 原需求分析初始化参考材料
```

上图列出本次协作文件。业务代码由成员在 `implementation/frontend/`、`implementation/backend/` 中建立，实际启动命令随代码补充。

## 开始开发

先读 [共同约定](documents/development/开发共同约定.md) 和 [接口契约](documents/development/接口协调与契约.md)，再读自己的Skill：

- [A：前端](implementation/skills/customer-service-a-frontend/SKILL.md)
- [B：数据库与业务后端](implementation/skills/customer-service-b-backend/SKILL.md)
- [C：身份与治理](implementation/skills/customer-service-c-identity/SKILL.md)
- [D：AI与测试组织](implementation/skills/customer-service-d-ai/SKILL.md)

可直接告诉AI：“我是成员A（或B/C/D），读取对应Skill，按共同约定完成本角色实现。接口有无法确定的内容时，输出给相关成员的具体问句，同时继续不受影响的工作。”

成员可用契约替身并行开发，交付时完成真实接口接入和本模块验证。共享文件协调小范围合并，不整份覆盖。`main`保存全组认可的内容，角色工作在各自分支进行；GitHub操作遵守用户逐次确认规则。

`initialization/` 是此前需求分析初始化参考；本轮使用上述开发Skill，不沿用其需求章节分工，也不要求先完成其中的报告任务。
