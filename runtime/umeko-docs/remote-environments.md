# 远程环境

远程工作区默认开启。Umeko Desktop 启动后会把 Linux 和 Windows 的 x64、ARM64 引擎下载到本机的[本地能力库](local-capabilities.md)，合计约 207 MiB。后台下载不会发起 SSH 连接。首次连接时根据服务器架构选择引擎。

在「远程工作区设置 → 管理远程引擎」查看进度、重试失败的下载或导入离线文件。手动删除的组件不会自动补回，可在这里重新下载。关闭远程工作区会停止安排后续下载，正在下载的文件会继续完成，已有文件会保留。

点击侧栏「项目」旁的 ＋，在「选择工作目录 → 远程 → 添加机器」添加主机。可保存多台机器。每个远程项目选择一台机器和一个目录，同一台机器可以关联不同项目。手动添加时必须填写远程登录用户名和 IPv4 地址，例如 `alice@192.168.1.10`。端口请单独填写。端口可填 1 到 65535 的整数，手填值优先。留空时沿用本机 SSH 配置，未配置时使用 22。如果需要跳板机，在 OpenSSH 配置里设置 `ProxyJump`。

通过 `remote-environments.add` 指定端口时，把端口写在 `host` 末尾，例如 `dev@build:2222`。同一主机的不同端口可以分别保存为不同的环境。

服务器禁用公钥时，请用户在「添加机器」中点「填写密码或拖入 SSH 私钥」，选择「密码登录」并保持「同时配置 SSH 密钥免密登录」未勾选。此时不会生成或安装登录密钥。密码只在本次运行中用于 SSH、SFTP 和重连，独立终端单独提示。不要让用户在聊天或工具参数里提供密码。`remote-environments.list` 中 `authMode: "password"` 表示仅密码登录，`passwordRequired: true` 时请用户在该机器旁点「输入密码」，密码变更时点「重新登录」。认证成功后重试原操作。远程引擎仍需在用户目录部署并运行。

Umeko 按会话保存的终端 PATH 查找 OpenSSH，取不到终端环境时使用应用继承的 PATH。Windows 上的代理命令或密钥路径采用 POSIX 写法时，Umeko 会使用已安装的 Git for Windows OpenSSH。「远程 → 管理机器」在每台机器下显示连接错误。展开卡片可查看实际使用的 SSH 客户端、网络共享状态和可用的登录与移除操作。

用 `umeko_desktop` 调用 `remote-environments.add`，传入 `name`、`host` 和 `platform`。`platform` 取 `linux` 或 `windows`。用 `remote-environments.list` 查看环境和连接状态，用 `remote-environments.test` 加 `name` 连接测试，用 `remote-environments.home` / `remote-environments.browse` / `remote-environments.mkdir` 查询或浏览远端目录并新建目录，用 `remote-environments.remove` 加 `name` 移除配置。「远程 → 管理机器」支持逐台查看状态、测试连接、重新登录和移除配置。

也可以直接通过 `workspace.setRemote`（或界面「选择工作目录 → 远程」）把会话工作目录设到远端机器的目录。绑定远端工作目录后，内置工具（`read`、`write`、`edit`、`bash`、`ls`、`find`、`grep`）、终端、Git、变更审阅与文件管理都在远端执行，本机仅保存模型凭据、会话记录和元数据。

`remote_command` 的 `run` 操作接受环境名 `environment`、命令 `command`，以及可选的远程工作目录 `cwd` 和等待时间 `yieldMs`（毫秒）。Linux 使用远端 shell，Windows 使用 PowerShell。若返回 `running`，用同一个环境名和 `sessionId` 调用 `read` 读取新增输出。用 `write` 的 `input` 字段传入标准输入，命令按行读取时在结尾加换行。用 `kill` 停止该会话。

`remote_files` 支持 `read`、`write`、`list`、`search`、`upload` 和 `download`。用 `environment` 选环境，`path` 指远程路径，`localPath` 指传输时的本机路径。读文件支持 `offset` 和 `maxBytes`，查找文字时用 `query`。传输按分块推进，文件经 SHA-256 验证后写入目标。目录按文件合并，空目录也会复制。

首次连接时 Umeko 会将官方 Codex exec-server 复制到远端用户目录。SSH 断开后，「管理机器」和工具显示「正在重新连接」、重试次数和下次重试时间。只要环境仍在使用，间隔从 2 秒逐步增加，最多每分钟重试一次。等待中的工具在连接恢复后继续，连续断线 10 分钟时返回 SSH 错误，环境仍在后台尝试连接。

已启动的远端命令在断线期间继续执行。重新连上后，用原会话号从上次已读的位置继续读。正在等待的文件传输会从上次确认的分块继续。

服务器无法访问外网时，Umeko 会通过现有 SSH 连接共享本机网络。服务器恢复连接时会重新建立转发。可以在「设置 → 本地能力与环境 → 远程工作区设置」关闭共享，也可以用 `umeko_desktop` 调用 `network.remoteSharing`。共享启用时，普通下载命令无需添加代理参数，服务器的系统和用户配置照常保留。

使用远程工作目录时，Pi 的 `bash`、聊天里以 `!` 开头的命令，以及新打开的终端会使用该连接的代理。输入 `!!` 可让命令输出只在聊天中显示。

`remote_network` 用 `status` 查看出口和远端端口，用 `test` 加 `url` 测试 HTTP 或 HTTPS 地址。`on`、`off` 和 `auto` 可以在当前连接中临时切换。`network.remoteProxy` 可以指定本机出口，传入空地址恢复系统代理。找不到系统代理时，内置代理访问公网地址。

Linux 上不读取代理设置的 TCP 程序可用 `remote_network` 的 `proxychains` 操作，传入 `command`。它使用服务器上已安装的 proxychains-ng，无需管理员权限。
