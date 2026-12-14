# Umeko 更新服务器网关（Update Server Gateway）

零外部依赖的 Umeko 第三方更新分发网关（Python 3.10+ 标准库 + 单页管理控制台），支持：

- **默认账号密码认证**：通过部署环境变量配置，所有管理接口与上传页均受 HMAC-SHA256 会话 Cookie / Basic Auth 保护。
- **手动上传 ZIP 自动解析与替换**：自动读取包内 `build-info.json`（或规范文件名）识别版本号、平台与提交哈希，自动计算 SHA-256 并原子替换同平台旧压缩包。
- **ALB 根路径自动探测 & 手动设置**：兼容 ALB/Nginx 保留前缀或剥离前缀两种转发方式，一键复制发给用户的「第三方更新通道地址」。
- **下载量统计看板**：自动合并 Umeko 3 线程 Range 分段续传请求，准确统计总下载、今日/近 7 天/近 30 天下载、独立 IP、按平台/版本分布与客户端检查更新频次。
- **完整协议同步 (`umeko-update-v1`)**：支持 `Accept-Ranges: bytes` 分段续传与 SHA-256 校验，与 Umeko 客户端「关于 → 更新通道 → 第三方更新通道」无缝对接。

## 快速启动

```bash
export UMEKO_GATEWAY_ADMIN_USER=admin
export UMEKO_GATEWAY_ADMIN_PASS='YourStrongPassword!'
# 可选：若挂在 ALB 路径前缀下（如 https://alb.example.com/umeko-update）
export UMEKO_GATEWAY_BASE_PATH=/umeko-update

python3 update-gateway/server.py --port 8090
```

PowerShell 示例：

```powershell
$env:UMEKO_GATEWAY_ADMIN_USER = "admin"
$env:UMEKO_GATEWAY_ADMIN_PASS = "YourStrongPassword!"
python update-gateway/server.py --port 8090
```

Docker 部署：

```bash
cd update-gateway
UMEKO_GATEWAY_ADMIN_USER=admin UMEKO_GATEWAY_ADMIN_PASS='YourStrongPassword!' docker compose up -d --build
```

## 环境变量说明

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `UMEKO_GATEWAY_HOST` | `0.0.0.0` | 监听地址 |
| `UMEKO_GATEWAY_PORT` | `8090` | 监听端口 |
| `UMEKO_GATEWAY_DATA_DIR` | `./data` | SQLite 数据库与安装包存储目录 |
| `UMEKO_GATEWAY_ADMIN_USER` | `admin` | 管理员登录账号 |
| `UMEKO_GATEWAY_ADMIN_PASS` | （未设则随机生成并打印） | 管理员登录密码 |
| `UMEKO_GATEWAY_ADMIN_PASS_HASH` | 空 | 可选 PBKDF2-SHA256 密码哈希（替代明文密码） |
| `UMEKO_GATEWAY_BASE_PATH` | 空 | 可选 ALB 根路径前缀（如 `/umeko-update`） |
| `UMEKO_GATEWAY_PUBLIC_URL` | 空 | 可选强制对外完整根地址（如 `https://alb.example.com/umeko-update`） |
| `UMEKO_GATEWAY_SESSION_SECRET` | 自动持久化在 `data/.session_secret` | 会话签名密钥 |

## 协议规范（`umeko-update-v1`）

### 公开端点（Umeko 客户端访问）
- `GET <base>/healthz` — ALB 健康检查
- `GET <base>/api/v1/latest.json` — 最新版本清单（客户端可传 `X-Umeko-Version`、`X-Umeko-Platform`）
- `GET <base>/downloads/<platform>/<filename>` — 安装包下载（支持 `Range` 206 分段续传）
- `GET <base>/downloads/<platform>/<filename>.sha256` — SHA-256 校验文本

### 管理端点（需 Cookie 或 Basic Auth）
- `POST <base>/api/admin/login` / `POST <base>/api/admin/logout` / `GET <base>/api/admin/me`
- `GET <base>/api/admin/overview?days=14` — 配置、在线包、发布历史、统计看板聚合数据
- `PUT <base>/api/admin/settings` — 修改 ALB 根路径模式（`auto`/`manual`）、对外 URL 或发布说明
- `POST <base>/api/admin/upload` — 流式上传新安装包（支持 `application/octet-stream` + `X-Filename` 或 `multipart/form-data`）
- `DELETE <base>/api/admin/packages/<platform>` — 删除指定平台在线包
- `GET <base>/api/admin/stats?days=14` — 下载统计数据
