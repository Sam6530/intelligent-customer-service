# A 前端第二版自测

在 implementation/frontend 下使用锁文件安装依赖，执行以下命令。

```sh
pnpm install --frozen-lockfile
pnpm run build
pnpm run test
pnpm run test:e2e
```

生产构建通过。Element Plus 分包超过 500 kB，存在体积提示。7 项单测及 5 条演示流程通过，覆盖登录、问答、反馈、转工单、工作人员处理、知识管理、角色、页面权限及移动布局。

## B、C 联调

使用 main 的 faa9b4f、隔离 MySQL 8.0.40、迁移后的表和合成账号。问答使用 B 的 ContractStubAIService。测试会写入会话、反馈、工单、知识和合成账号原角色，只在隔离库执行。

1. 按后端说明启动 B、C，共享同一测试库，使用合成数据脚本创建 student_alice 和 admin_demo，两个合成账号使用同一测试密码。
2. 前端设置 BACKEND_URL 指向本地后端，设置 ICS_LIVE=1 和 ICS_TEST_PASSWORD，保持 VITE_DEMO=false。
3. 合成知识发布但尚未建索引时，设置 ICS_EXPECT_503=1，执行 pnpm run test:e2e。验证服务异常时保留提问并提交无回答工单。
4. 消费合成索引任务后，移除 ICS_EXPECT_503，再次执行 pnpm run test:e2e。验证错误密码、登录会话、问答、反馈、工单、历史、知识发布、附件上传、角色 PUT 和 204 空响应。

未使用线上个人数据或真实模型。D 的索引及引用由 PR #4 的独立后端回归覆盖。
