# Umeko 更新服务器网关（Update Server Gateway）

零外部依赖的 Umeko 第三方更新分发网关（Python 3.10+ 标准库 + 单页管理控制台），支持：

- **默认账号密码认证**：通过部署环境变量配置，所有管理接口与上传页均受 HMAC-SHA256 会话 Cookie / Basic Auth 保护。
- **手动上传和固定下载**。Windows x64 的 MSI 安装版和 ZIP 便携版独立发布。管理员可复制固定直链，用户也可以收藏公开下载页。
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

升级已有网关时保留原来的 `data` 目录和管理凭据，替换服务文件后重新构建容器。Compose 未配置管理密码时，服务每次启动会生成临时密码并输出到容器日志，旧的示例密码不再生效。长期部署请显式设置管理密码。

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

## 手动发布和分享

在网关首页登录，逐个上传官方发布包。便携包优先读取 `build-info.json`。Windows MSI 保留形如 `Umeko-0.10.2-windows-x64-8143166.msi` 的文件名，重命名后可在高级选项填写版本号。网关只检查 MSI 文件头和安装数据库类型，不运行安装程序，也不能从文件名确认产品身份。建议将发布源提供的 SHA-256 粘贴到「预期 SHA-256」，不一致时保留原包。

上传成功后到「固定下载地址」复制需要的链接。下表中的 `<base>` 是配置的对外根地址，包括反向代理路径前缀。

| 用途 | 固定地址 |
| --- | --- |
| 给用户的下载页 | `<base>/downloads/` |
| Windows x64 安装版 | `<base>/downloads/windows-x64/latest.msi` |
| Windows x64 便携版 | `<base>/downloads/windows-x64/latest.zip` |
| macOS Apple Silicon | `<base>/downloads/macos-arm64/latest.zip` |
| macOS Intel | `<base>/downloads/macos-x64/latest.zip` |
| Linux x64 | `<base>/downloads/linux-x64/latest.tar.gz` |

固定直链支持 GET、HEAD 和 Range，浏览器会使用原始版本文件名。直链末尾加 `.sha256` 可下载当前校验值。分段续传时保存 ETag，并用 `If-Range` 提交原值，跨版本会重新返回完整文件。反向代理请保留 `Cache-Control: no-store`。

同一平台、同一格式只保留当前包。上传较低版本会被拒绝，确需回退时先删除该格式的在线包，再上传目标版本。未发布或已删除的直链返回 404。原有 ZIP 无需重新上传。Windows 两种格式建议同时维护，旧客户端可能按 ZIP 版本显示提示。

在 Umeko 的「关于与更新 → 第三方更新通道」填写 `<base>`。客户端通过清单获取带版本的下载地址，校验时不会因固定链接切换而取到其他版本。清单的 `assets` 只包含便携包，`installers` 单独列出 MSI，两者都有 `latest_url`。安装版通过提示打开公开下载页，退出应用后手动运行 MSI。

## 必装插件推荐

1. 登录管理台，在「必装插件推荐」选择可信的 Widget 或供应商插件 ZIP。网关根据包内清单自动识别类型。推荐语留空时，Widget 使用 `summary`，供应商插件使用可选的 `description`。
2. 点击「上传并推荐」。网关检查 ZIP 结构、清单和必要文件，不运行包内代码。ZIP 最大 128 MiB。解压后的 Widget 最多 128 MiB、2048 个条目，供应商插件最多 20 MiB、512 个条目。
3. 分享 `<base>/downloads/#widgets`。用户点击「复制提示词」，粘贴到 Umeko 普通会话并发送。提示词包含下载地址和 SHA-256。浏览器禁止自动复制时，可手动复制已选中的提示词。

Widget 使用 `widgets.import` 导入，通过 `jobs.get` 和 `widgets.status` 确认结果。供应商插件使用 `plugins.list` 查重，按需调用 `plugins.import` 并复查。导入供应商时桌面端会创建账号，提示词不会要求登录或切换默认模型。完整校验和权限审批由桌面端执行。

类型和 ID 均相同时，重新上传相同文件可修改推荐语，上传新包会替换旧包。两类插件即使 ID 相同也互不影响。替换文件或下架后，原下载地址失效。保留原有 `widgets/` 目录和网关数据库即可沿用已有推荐及链接。插件不进入客户端更新清单，也不计入客户端安装包下载量。

## 协议规范（`umeko-update-v1`）

### 公开端点（Umeko 客户端访问）
- `GET <base>/healthz` — ALB 健康检查
- `GET <base>/api/v1/latest.json` — 最新版本清单（客户端可传 `X-Umeko-Version`、`X-Umeko-Platform`）
- `GET <base>/downloads/<platform>/<filename>` — 安装包下载（支持 `Range` 206 分段续传）
- `GET <base>/downloads/<platform>/<filename>.sha256` — SHA-256 校验文本
- `GET <base>/downloads/widgets/<filename>` — 下载推荐的插件 ZIP，也可在文件名后加 `.sha256` 获取校验值

### 管理端点（需 Cookie 或 Basic Auth）
- `POST <base>/api/admin/login` / `POST <base>/api/admin/logout` / `GET <base>/api/admin/me`
- `GET <base>/api/admin/overview?days=14` — 配置、在线包、发布历史、统计看板聚合数据
- `PUT <base>/api/admin/settings` — 修改 ALB 根路径模式（`auto`/`manual`）、对外 URL 或发布说明
- `POST <base>/api/admin/upload` — 流式上传新安装包（支持 `application/octet-stream` + `X-Filename` 或 `multipart/form-data`，均可加 `X-Checksum-SHA256` 传入 64 位十六进制摘要）
- `POST <base>/api/admin/widgets` — 上传或替换 Widget 或供应商插件，表单字段为 `file` 和可选的 `notes`（最多 120 字）。也支持二进制请求体和 `X-Filename`、`X-Notes` 请求头
- `DELETE <base>/api/admin/widgets/<slot>` — 使用上传结果或管理概览中的 `slot` 下架插件。原有 Widget 的值仍为 ID，供应商插件为 `provider:<id>`
- `DELETE <base>/api/admin/packages/<slot>` — 使用管理接口返回的 `slot` 删除一个包。Windows ZIP 对应 `windows-x64`，MSI 对应 `windows-x64-msi`
- `GET <base>/api/admin/stats?days=14` — 下载统计数据
