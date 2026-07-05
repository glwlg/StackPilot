# StackPilot

StackPilot 是面向个人和小团队的服务器管理中枢。第一阶段使用 Vue 3、FastAPI 和 SQLite，默认通过 Docker socket 管理当前服务器上的 Docker 资源。

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
cd frontend
npm install
npm run dev
```

另开后端：

```powershell
$env:STACKPILOT_SECRET_KEY = "dev-secret"
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

## 部署

推荐把 StackPilot 直接运行在宿主机上，便于读取 Compose 配置、宿主机日志和 Docker 运行时信息。默认部署脚本会安装系统级 systemd 服务 `stackpilot.service`，以 root 身份运行：

```powershell
.\scripts\deploy-remote.ps1
```

远程默认目录：`/home/luwei/stackpilot-prod`。
默认访问地址：`http://192.168.1.100:32180`。
SQLite 数据文件：`/home/luwei/stackpilot-prod/data/stackpilot.db`。

如果只需要用户级 systemd 服务，可显式使用：

```powershell
.\scripts\deploy-remote.ps1 -UserService
```

仍可选择 Docker 运行：

```powershell
.\scripts\deploy-remote-docker.ps1
```
