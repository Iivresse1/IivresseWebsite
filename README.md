# livresseWebsite

这里是 livresse 的个人网站。你可以向助手咨询日常问题，也可以让它根据站内资料和知识库介绍这个网站与我的个人项目。计划页用来管理每天的待办，游戏区在 Leisure 中提供五子棋和 2048，五子棋支持本地对弈和房间联机。

## 本地启动

准备 Git 和 uv。以下命令可在 Windows PowerShell 或 Linux 终端运行，uv 会使用 Python 3.13 和仓库中的锁文件安装依赖。

```sh
git clone https://github.com/Iivresse1/IivresseWebsite.git
cd IivresseWebsite/introduceAI/src/introduceAI
uv sync --locked --python 3.13
```

如果已下载仓库，从仓库根目录进入 `introduceAI/src/introduceAI` 即可。在这个目录创建 `knowledge/` 和 `.env`。知识库目录可以先留空。

### 配置环境变量

把下面的示例保存到 `introduceAI/src/introduceAI/.env`，将占位值换成你自己的配置。服务启动需要三个 Embedding 配置。需要通过网站注册账号时，请配置 SMTP。

```dotenv
OPENAI_EMBEDDING_MODEL=your-embedding-model
OPENAI_EMBEDDING_BASE_URL=https://embedding-provider.example/v1
OPENAI_EMBEDDING_API_KEY=your-embedding-api-key

# 自定义服务端聊天模型，启用时取消下面三行的注释
# OPENAI_MODEL=your-chat-model
# OPENAI_BASE_URL=https://chat-provider.example/v1
# OPENAI_API_KEY=your-chat-api-key

# 邮件验证码
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=your-smtp-account
SMTP_PASSWORD=your-smtp-password-or-app-password
SMTP_FROM=sender@example.com
SMTP_SECURITY=starttls

# 网页搜索，可选
# TAVILY_API_KEY=your-tavily-api-key
```

- 聊天模型按账号设置、服务端自定义模型、免费模型池的顺序选择。省略 `OPENAI_MODEL` 时，服务端默认启用免费模型池，实际可用性取决于网关和模型探测结果。可额外设置 `FREE_POOL_API_KEY` 为网关提供密钥。
- SMTP 的加密方式支持 `starttls` 和 `ssl`，端口按邮件服务商的配置填写，常见组合分别为 `587` 和 `465`。
- 将真实密钥保存在本地 `.env` 或服务端环境变量中。仓库的 `.gitignore` 已排除 `.env`。

### 启动服务

在后端目录运行以下命令。

```sh
uv run --locked uvicorn service.demo:app --host 127.0.0.1 --port 8000 --workers 1
```

浏览器打开 `http://127.0.0.1:8000/`，接口文档位于 `http://127.0.0.1:8000/docs`。FastAPI 同时提供 API 和静态页面，前端随服务一起启动。按 `Ctrl+C` 停止服务。

## 网站使用方法

1. **注册与登录**。从页面右上角进入注册，填写用户名、邮箱和密码，向邮箱发送验证码后填入六位数字并提交。验证码有效期为 15 分钟。已有账号可用用户名和密码登录。
2. **向助手提问**。登录后进入顶部的 `ASSIATANT`，输入问题后按 `Enter` 发送，按 `Shift+Enter` 换行。可以上传图片，在支持语音识别的浏览器中也可以语音输入。图片能否被读取取决于所用模型。回复流式显示并支持 Markdown。
3. **管理会话与模型**。在助手侧栏新建或搜索会话，左滑会话可归档或删除。在「已归档」中可以恢复会话。打开助手页的「设置」可配置当前账号的 OpenAI 兼容模型和可选的 Tavily 密钥。
4. **管理今日待办**。进入 `PLAN`，输入事项，可设置开始时间、结束时间和截止日期。勾选完成状态，左滑待办可编辑或删除。
5. **游玩游戏**。进入 `GAME` 后默认打开五子棋，底部游戏导航可切换到 2048。五子棋默认本地对弈；使用房间联机前需要启动 Node.js 房间服务，本地联机默认连接 `127.0.0.1:4173/ws`，生产环境通过 `/games-ws/` 反向代理连接。

## 知识库与数据

把站内资料或项目文档放到后端的 `knowledge/`。服务默认每 30 秒扫描一次，支持 Markdown、TXT、HTML、PDF、DOCX、PPTX 和 XLSX。资料同步后，可以在助手中提问，例如「介绍一下这个网站有哪些功能」。

服务会创建 `data/`，其中的 SQLite 文件保存账号、助手设置、待办和会话等数据。可用 `INTRODUCEAI_KNOWLEDGE_DIR` 和 `INTRODUCEAI_DATA_DIR` 指定对应目录。

### 助手追踪

LangSmith 接入使用 `LANGSMITH_ENDPOINT`、`LANGSMITH_API_KEY` 和可选的 `LANGSMITH_PROJECT`。每轮对话导出一个 trace，记录模型调用、工具调用及公开资料库检索。可按根记录的 `otel_trace_id` 元数据查找接口返回的 `trace_id`。后台同步仅在失败时导出。

追踪启用后会导出对话文本、模型消息、工具参数与结果、检索片段。单个输入或输出的 JSON 文本超过 12,000 字符时，记录预览和 `truncated` 标记。

## 项目目录

```text
.
├── frontend/                    页面、样式、交互脚本和静态资源
│   └── games/                   Leisure 游戏页与五子棋房间服务
└── introduceAI/src/introduceAI/  Python 后端
    ├── service/                 FastAPI 入口、账号、助手设置和待办接口
    ├── agent/                   LangGraph 工作流、模型、检索和记忆
    ├── tools/                   知识库检索与网页搜索等工具
    ├── pyproject.toml
    └── uv.lock
```

## 参考与致谢

- 网站悬浮球的设计借鉴了 [blessonism/grok-icon-study](https://github.com/blessonism/grok-icon-study)。
- 助手的免费模型池参考了免费模型目录的动态获取与可用性检测思路，见 [Ebony-Vinyl/dsh-our-free-model](https://github.com/Ebony-Vinyl/dsh-our-free-model)。
