# livresse / Websites

一份基于 `selfWebPage` 内容制作的独立前端重设计，采用克制的内容阅读版式。

## 设计范围

- 保留绿色三栏顶栏：livresse 品牌按钮、居中的 Home / Skills / Experiences / 助手 / 休闲、Sign in / Sign up。
- Project 导航内容：Yuan计划、Meo Agent、UI Collect Skills，并收纳进按需打开的侧栏。
- 主区保留原站正文，并提供助手、休闲丶计划导航视图。
- `assistant-prototype.html` 是独立的助手交互原型页：用于验证聊天气泡动效、「试发」按钮、会话侧栏和设置弹窗，导航模型为 Home / ASSISTANT / PLAN / GAME，不代表正式站点导航。

## 内容来源

页面文案、导航、项目名称和 GitHub 链接来自 `D:\codex_workspace\selfWebPage\frontend\index.html`。

## 文件结构

```text
共同父目录/
├── introduceAI/
│   └── src/introduceAI/
│       └── service/demo.py
└── frontend/
    ├── index.html
    ├── assets/
    ├── css/
    │   ├── style.css
    │   └── assistant-prototype.css
    ├── js/
    │   ├── api.js
    │   ├── app.js
    │   └── assistant-prototype.js
    ├── assistant-prototype.html
    └── README.md
```

## 本地预览

从两个目录的共同父目录打开 PowerShell，启动 FastAPI 联调入口。

```powershell
Set-Location .\introduceAI\src\introduceAI
uv run --python 3.13 uvicorn service.demo:app --host 127.0.0.1 --port 8000 --workers 1
```

打开 `http://127.0.0.1:8000/`。如果之前已在此端口运行 `service.controller:app`，先在对应终端按 Ctrl+C，再启动上述命令。用静态服务器或双击文件也能查看版式，登录和聊天需要通过联调入口访问。

## 前后端接入

1. 使用后端现有的 `.env`。助手需要既有的模型和 Embedding 配置。已有账号可以直接用用户名登录。注册发信需要设置 `SMTP_HOST`、`SMTP_PORT`、`SMTP_USERNAME`、`SMTP_PASSWORD`、`SMTP_FROM` 和 `SMTP_SECURITY`，参数取自邮箱服务商。
2. 首次使用时点 **Sign up**，输入用户名和邮箱，点 **Send verification code**，填入六位验证码与密码后提交。注册成功即登录，顶部显示 **Sign out**。刷新页面时，页面调用会话接口恢复登录状态。
3. 在助手页或悬浮助手发一条消息，再切换到另一处续聊。生成与验收期间显示等待状态，复核通过后两处共用原始模型增量。聊天失败时显示接口错误和可用的追踪 ID。
4. 在同一标签页刷新后继续追问。页面按 `user_id` 在 `sessionStorage` 保存会话 ID 和最近选中的会话，后端从 SQLite 恢复对话记录和模型上下文。退出时清除页面上的会话内容。
5. 打开顶栏的「计划」，在今日、未排期和逾期三个列表中管理待办。日期和时间沿用待办服务的北京时间。

| 页面操作 | 接口 | 主要数据 |
| --- | --- | --- |
| 检查是否登录 | `GET /api/auth/session` | 返回 `authenticated`，已登录时还返回 `user_id` 和 `username` |
| 发送注册验证码 | `POST /api/auth/register/code` | `{email}` |
| 注册 | `POST /api/auth/register` | `{username, email, code, password}` |
| 登录 | `POST /api/auth/login` | `{username, password}` |
| 退出 | `POST /api/auth/logout` | 浏览器自动携带会话 Cookie |
| 流式聊天 | `POST /api/chat/stream` | 发送 `{message, thread_id}`（带 `todo_decision` 时只发送会话与决策），首条 `thread_id` 用 `null`。接收逐行 JSON 事件 `start`、`activity`、`delta`、`todo_confirmation`、`done` 或 `error` |
| 会话记录 | `GET /api/chat/{thread_id}` | 返回登录用户的消息列表 |
| 待办确认状态 | `GET /api/chat/{thread_id}/todo-confirmation` | 返回当前待确认的待办预览；无待确认时返回 `null`，会话正在回复时返回 `409` |
| 今日计划 | `GET /api/todos/today` | 返回今日、未排期和逾期待办 |
| 编辑待办 | `POST /api/todos`、`PATCH /api/todos/{todo_id}`、`DELETE /api/todos/{todo_id}` | 新增、编辑、切换完成状态和删除 |

`service/demo.py` 根据自身文件位置找到最外层 `introduceAI` 旁边的 `frontend`，并在 API 路由之后挂载静态站点。两个目录可以一起搬到其他位置。`js/api.js` 统一发送相对路径请求和读取错误，浏览器自动保存并携带后端签发的 HttpOnly Cookie。`js/app.js` 负责表单状态、对话气泡和续聊。部署时可以沿用同源布局，由站点域名提供静态文件，并把同一域名下的 `/api/` 转发到 FastAPI。

后端接口可在同源的 `/docs` 查看。部署时给聊天流关闭反向代理响应缓冲，以便浏览器逐段接收增量。

## 交互

- 点击最左侧的 `livresse` 品牌按钮打开 Project 抽屉；桌面端宽度沿用原项目的响应式栅格公式，并从顶栏下缘延伸至视口底部，手机端从底部弹出。
- 左侧外部项目链接在新标签页打开，并保留安全的 `noopener noreferrer`。
- 抽屉尺寸与位置在页面滚动时保持不变；手机端保持紧凑顶栏和底部抽屉，内容超出时在抽屉内滚动。
- Skills / Experiences 保持原项目的标题与正文排版；支持键盘焦点、跳转到主要内容及 `prefers-reduced-motion`。
- 悬浮助手在助手和 Leisure 页面隐藏。
- 悬浮球收起时支持鼠标与触屏拖动。点击后，输入框从球心伸出并展开，优先落在球的正下方，空间不足时换到上方并避开屏幕边缘。展开期间悬浮球锁定。发送后，消息以气泡显示，长内容可滚动。
- 聊天支持 Enter 发送、Shift + Enter 换行。点击助手外部、再次点击悬浮球或按 Esc 会同时收起输入框和气泡。收起后请求继续执行，重新打开可查看答复。
- 助手识别新增待办后展示「确认」「取消」卡片，确认或取消前锁定输入。刷新后打开同一会话会自动取回待确认状态；待办保存成功后计划列表刷新。
- 「计划」位于「助手」右侧。窄屏导航使用紧凑间距，空间不足时可横向拖动查看其余选项。
- Leisure 底部 Game Navigation 与顶栏共用同一居中导航语言；Project 抽屉是原生顶层对话框，打开时会覆盖游戏导航。
- 顶栏的 Sign in 和 Sign up 分别打开登录和注册表单。两种表单都在居中弹窗中展示，支持键盘操作和逐项校验。

## 字体说明

当前前端统一使用系统字体，不打包本机分发的字体文件。若需要专用显示字体或等宽字体，请使用具备网页分发授权的资源。
