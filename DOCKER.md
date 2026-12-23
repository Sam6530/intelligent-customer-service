# Docker 部署

Web、API 和知识索引 Worker 分别运行在独立容器中。API 与 Worker 使用同一个后端镜像。MySQL 保存业务记录和索引任务，上传卷由 API 和 Worker 共同使用。预建校园知识库通过只读目录挂载。

## 启动

准备现有校园资料包中的 `records.jsonl`、`index.json`、`campus.faiss`、`model.onnx` 和 `tokenizer.json`。把它们放到同一目录，通过 `CAMPUS_KB_DIR` 指向该目录。

在仓库根目录执行以下 CMD 命令。编辑 `.env`，为数据库设置纯字母数字的长密码，填写模型密钥。

```cmd
copy .env.compose.example .env
notepad .env
docker compose up -d --build
docker compose ps -a
docker compose exec api python -m app.scripts.create_admin
```

打开 http://127.0.0.1:8088。首次启动会建立空库结构并导入知识库，数据库使用独立卷。Web 以外的服务通过 Docker 内部网络互通。若通过 HTTPS 反代访问，启用 `IDENTITY_COOKIE_SECURE=1`。

## 验证异步索引

1. 执行 `docker compose stop worker`。
2. 登录管理员，上传一份具有明确核对内容的 Markdown 并发布，观察知识处于等待处理状态。
3. 执行 `docker compose start worker`，观察知识索引就绪。
4. 使用学生账号就该资料提问，检查答案引用。模型调用依赖已配置的模型服务。

停止时用 `docker compose stop`。再次执行 `docker compose up -d` 可以保留现有数据继续运行。
