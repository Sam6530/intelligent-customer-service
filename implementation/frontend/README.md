# A 角色前端

Vue 3 + TypeScript + Vite + Element Plus。只包含 A 的页面、客户端接口适配和演示替身；没有实现 B/C/D 的后端、权限或 AI。

## 启动

需要 Node.js 22.12+（建议 24 LTS）与 pnpm。

```cmd
cd implementation\frontend
pnpm install
pnpm run demo
```

打开终端显示的地址。演示登录页可点击学生、工作人员、管理员填入合成账号（student/staff/admin，演示密码 demo-only）。数据仅存内存，刷新浏览器即重置。演示资料不是学校规定，演示角色不代表真实授权。

连接后端：复制 `.env.example` 为 `.env.local`，设置 `BACKEND_URL`，保持 `VITE_DEMO=false`，运行 `pnpm run dev`。浏览器请求同源 `/api`，由 Vite 代理，不能在 VITE 变量里放密钥。默认完整 JSON 等待预算为 90 秒，可配置，需与 B/D 确认服务端预算后调整。

`dev` 和 `demo` 均监听局域网；使用终端展示的网络地址访问。同学访问时应使用同一个主机名/IP，并由 C 配置 Cookie、CSRF 来源和代理信任。生产构建用 `pnpm run build`；`pnpm run preview` 只预览静态产物，生产服务需自行配置 `/api` 反向代理及 SPA fallback，不能用 Vite 开发代理配置替代生产配置。

## 已实现页面

| 路径 | 功能 |
|---|---|
| `/login` | 注册、登录、中文错误、演示账号 |
| `/chat/:id?` | 问答、四类 AI 状态、引用、反馈、确认转工单 |
| `/knowledge/:id?` | 关键词检索、分页、详情、版本和来源 |
| `/history` | 本人咨询历史及继续咨询 |
| `/tickets/:id?` | 本人工单、提交确认、详情及处理记录 |
| `/staff/tickets/:id?` | 授权工单的分派、回复及关闭 |
| `/admin/knowledge` | 新增编辑、文件上传、发布停用、解析索引状态与刷新 |
| `/admin/users` | 用户分页、角色修改和确认 |

路由守卫和隐藏菜单只帮助交互；后端必须验证权限、对象所有者与工作人员范围。演示替身不是后端安全实现。

## 代码入口

- `src/api/schema.ts`：共享类型及真实响应运行时校验。
- `src/api/index.ts`：统一端点及字段映射，对接变更集中在这里处理。
- `src/api/http.ts`：Cookie、CSRF、超时、JSON 校验、401/403 区别、旧身份请求隔离。
- `src/api/mock.ts`：仅演示模式动态加载的内存替身；默认构建不启用。
- `src/session.ts`、`src/drafts.ts`：身份切换清理私有数据，草稿只放内存，不进入 URL 或持久存储。
- `src/components/`：Markdown 净化、来源网址协议过滤；回答不能执行脚本。

失败重试保留同一页面中问答/工单的 request_id，修改内容则创建新 ID；不会自动重试付费请求。写入成功和后续刷新失败分别提示。上传文件不由前端解析；演示上传显示等待状态，不伪造真实解析成功。

## 验证

```cmd
pnpm run build
pnpm run test
pnpm run test:e2e
```

浏览器测试默认使用已安装的 Chrome；如需 Edge，在 CMD 先执行 `set PLAYWRIGHT_CHANNEL=msedge`。浏览器测试使用演示替身，不能证明真实后端联调、MySQL 数据隔离或模型效果。

接口字段与联调说明见 `documents/A接口对接清单.md`。实际自测证据见仓库 `documents/testing/A前端自测.md`。
