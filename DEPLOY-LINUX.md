# IntroduceAI Linux 部署

适用于 Ubuntu 或 Debian 的 Linux 服务器。发布前先提交代码，再从指定提交生成部署包。

```sh
git archive --format=tar.gz --output=introduceai-linux.tar.gz HEAD
```

只上传生成的归档。归档规则排除 `.env` 和 `.env.*` 配置，保留 `.env.example` 模板。在目标机器的上传目录执行以下命令。首次启动需要网络访问 uv、Python 和依赖下载源。

```bash
install -d -m 700 introduceai
tar -xzf introduceai-linux.tar.gz -C introduceai
cd introduceai
test -e introduceAI/src/introduceAI/.env || install -m 600 deploy/.env.example introduceAI/src/introduceAI/.env
# 首次部署时在服务器上填写环境变量，再启动服务。
bash start.sh
```

启动脚本会安装或复用 uv，准备 Python 3.13 和项目虚拟环境，按 uv.lock 安装运行依赖，再启动统一提供前端和 API 的 Uvicorn 服务。启动后在另一个终端检查状态。

```bash
curl -fsS http://127.0.0.1:8000/api/auth/session
```

默认监听本机的 8000 端口。需要让服务器外部临时访问时，可运行以下命令，并确认防火墙允许所用端口。终端前台运行时用 Ctrl+C 停止服务。

```bash
INTRODUCEAI_HOST=0.0.0.0 INTRODUCEAI_PORT=8000 bash start.sh
```

Leisure 的五子棋房间联机由独立的 Node.js 服务提供。生产部署要求 Node.js 20 或更高版本。先在部署包的 `frontend/games/` 运行 `npm ci --omit=dev`，再用 `frontend/games/server/server.js` 启动监听 `127.0.0.1:4173` 的房间服务；可参考 `deploy/introduceai-games.service`。Nginx 模板已包含 `/games-ws/` 的 WebSocket 转发规则。

在精简的 Ubuntu 或 Debian 环境中，可先执行 sudo apt-get install -y ca-certificates curl。若需要预装依赖以供 systemd 使用，运行 bash start.sh --install-only。deploy/ 里的 systemd 和 Nginx 模板使用 /opt/introduceai 和服务账号 introduceai，公网长期运行可在 Nginx 上配置 HTTPS。

在服务器上填写站点专用的 Embedding 等运行配置，并保留站点的免费模型池。更新旧实例时复用服务端已有的 `.env` 和 `data/`，首次部署的配置命令只运行一次。

个人 OpenAI 兼容模型在登录后通过「助手 → 设置」填写。模型 ID、接口地址和 API Key 随账号保存在 `accounts.sqlite` 的 `assistant_settings` 表，对应当前账号的用户 ID。生产站点用免费模型池作为默认聊天模型，个人账号凭据放在账号设置中。
