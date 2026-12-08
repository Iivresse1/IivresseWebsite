# IntroduceAI Linux 部署

适用于 Ubuntu 或 Debian 的 Linux 服务器。在目标机器的上传目录执行以下命令。首次启动需要网络访问 uv、Python 和依赖下载源。

```bash
install -d -m 700 introduceai
tar -xzf introduceai-linux.tar.gz -C introduceai
cd introduceai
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

聊天室由监听 `127.0.0.1:8081` 的 Java 服务提供。Nginx 将 `/messenger/`、`/api/messenger/` 和 `/ws/messenger` 同源转发到该服务。Java 可转发当前请求的 `introduceai_session` Cookie，调用网站服务的 `/api/auth/session`、`/api/auth/users/search` 和 `/api/auth/users/{user_id}`。

在精简的 Ubuntu 或 Debian 环境中，可先执行 sudo apt-get install -y ca-certificates curl。若需要预装依赖以供 systemd 使用，运行 bash start.sh --install-only。deploy/ 里的 systemd 和 Nginx 模板使用 /opt/introduceai 和服务账号 introduceai，公网长期运行可在 Nginx 上配置 HTTPS。

包内 .env 位于 introduceAI/src/introduceAI/.env，包含现用配置，需要私下传输。更新旧实例前先备份服务端的 .env 和 data/。应用会创建本地数据库。归档带有空的 knowledge/ 目录，站点公开资料可放到该目录。
