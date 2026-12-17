# 问答与知识索引

在 `implementation/backend` 目录安装 `python -m pip install -r requirements.txt`。按后端说明初始化 MySQL，API 与后台任务共用数据库及上传目录。

在启动 API 的终端设置 `AI_PROVIDER=real`，通过进程环境变量注入 `DEEPSEEK_API_KEY` 或 `AI_API_KEY`。默认模型为 `deepseek-flash`，可用 `AI_MODEL`、`AI_API_URL` 和 `AI_TIMEOUT_SECONDS` 调整。密钥只提供给后端。

另开一个终端，在相同虚拟环境和目录执行 `python -m app.ai.worker`。发布知识后，后台任务从数据库领取任务，写入切片。停用后，旧切片退出检索。TXT 和 Markdown 使用上传时提取的正文，DOCX 读取段落及表格，PDF 读取文字层，扫描件需提供正文。

## 复验

在未设置 DATABASE_URL 且没有开发库配置的独立测试目录，设置 MYSQLD_BIN 指向 mysqld，执行 `python -m app.scripts.run_mysql_self_test`。测试夹具会清空指定库的业务表，禁止使用业务库。

基于 main 的 faa9b4f，Python 3.11 和临时 MySQL 8.0.29 下后端全套 64 项通过。身份模块的独立用例使用 SQLite。模型响应采用固定样例，验证范围不含外部模型效果和前端联调。

- `tests/test_ai.py` 检查检索范围、引用、无依据、撤权、重复请求与异常处理。
- `tests/test_ai_model.py` 检查模型请求及错误处理。
- `tests/test_d_integration.py` 通过业务接口发布知识，运行后台任务，核对回答引用的切片编号，停用后再次提问应无依据，并检查 Word 和 PDF 文字读取。
