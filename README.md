# 在线聊天室

一个在本机运行的公共聊天室。前端使用 Vue 3 和 Vite，后端使用 FastAPI，账号、登录会话和消息存入 SQLite。三个公共房间各自收发消息，支持历史翻页、断线补拉和超时重试。

## 第一次在 Windows 上运行

需要 Python 3.11 或更新版本、Node.js 24 和 npm。在 PowerShell 执行：

```powershell
cd E:\HOUSECOD\room-chat
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

打开 [127.0.0.1:8000](http://127.0.0.1:8000)。第一次启动会创建 `data/chat.sqlite`，再次运行只需执行最后一条命令。终端中按 Ctrl+C 停止。改动网页后需要重新构建，正常开发用下面的热更新模式。

## 边改边看

在项目根目录开两个 PowerShell。

```powershell
# 后端终端
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend
```

```powershell
# 前端终端
npm.cmd --prefix frontend run dev
```

打开 [127.0.0.1:5173](http://127.0.0.1:5173)。浏览器向 Vite 发请求，Vite 把 `/api` 和 `/ws` 转给 8000 端口的 FastAPI。这样前端在开发和构建后都使用相同的接口路径。

## 双窗口演示

1. 在普通窗口注册并登录「小明」，在无痕窗口注册并登录「小红」。两者各用一个自选密码。
2. 让双方都进「大厅」，小明发送一条消息，小红可以直接看到。让小红进另一个房间，再发一条消息以观察房间隔离。
3. 回到大厅并刷新，检查历史仍然可以读取。可以把小红的窗口临时断网，在小明窗口发送消息，再恢复小红连接，检查补回的消息。

普通窗口里的两个标签页会共享登录 Cookie。用普通窗口和无痕窗口，或用两个浏览器配置文件，就能同时登录两个账号。

## 本机地址和云端地址

`127.0.0.1` 总是指运行浏览器的那台机器，所以这个地址适合自己开发和双窗口演示。部署到云端后，访客访问同一个公网域名。HTTPS 提供网页和 API，浏览器用 WSS 连接同一域名下的 WebSocket 路径。

上云时可以继续用单个 FastAPI 进程提供构建后的 Vue 页面，前面接支持 TLS 和 WebSocket 升级的反向代理。到时设置 `ROOM_CHAT_ORIGINS` 为实际 HTTPS 来源、设置 `ROOM_CHAT_SECURE_COOKIE=1`，为 SQLite 准备持久可写目录，并给公开的注册和登录接口加限频。运行数据目录也可以通过 `ROOM_CHAT_DB` 指定数据库文件路径。

[完整设计与面试思路](./设计说明.md)
