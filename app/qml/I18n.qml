pragma Singleton
import QtQuick
import "english.js" as English

QtObject {
    id: root
    readonly property string language: backend.language
    function widgetText(plugin, value) {
        return plugin && plugin.builtin ? t(value) : value
    }
    function modelCount(count) {
        return count === 1 ? t("1 个模型") : t("%1 个模型").arg(count)
    }
    function reasoningLabel(value) {
        return root.language === "en" ? English.strings["reasoning:" + value] : value
    }
    function t(value) {
        const text = String(value || "")
        const report = text.match(/^([\s\S]*)( \[Umeko:[a-f0-9-]{36}\])$/)
        if (report) return t(report[1]) + report[2]
        const certificate = text.match(/^TLS certificate validation failed \(([^)]+)\); check the provider's Network settings and CA file, then open request details(.*)$/)
        if (certificate) return root.language === "en" ? text : "证书校验失败（" + certificate[1] + "），请检查供应商的网络设置与 CA 证书，并查看请求详情" + certificate[2]
        if (root.language !== "en") return text
        const voiceProgress = text.match(/^正在校验语音 \((\d+) \/ (\d+)\)$/)
        if (voiceProgress) return English.strings["正在校验语音 (%1 / %2)"].arg(voiceProgress[1]).arg(voiceProgress[2])
        const packError = text.match(/^(形象目录不能包含链接|形象文件不存在|无法读取形象文件|形象目录包含非目录特殊文件|形象目录包含非普通文件|插件缺少文件或使用了符号链接)：([\s\S]+)$/)
        if (packError) {
            const prefix = packError[1] + "："
            return English.strings[prefix] ? English.strings[prefix] + packError[2]
                                           : t(prefix + "%1").arg(packError[2])
        }
        const providerError = text.match(/^供应商返回 HTTP (\d+)：([\s\S]*)$/)
        if (providerError) {
            let detail = providerError[2]
            const hint = detail.match(/（提示：([^）]+)）(?=(?: \[Retry-After: .*\])?$)/)
            if (hint && Object.prototype.hasOwnProperty.call(English.strings, hint[1]))
                detail = detail.replace(hint[0], " (Hint: " + English.strings[hint[1]] + ")")
            if (detail.indexOf("服务器未返回错误详情") === 0)
                detail = English.strings["服务器未返回错误详情"] + detail.slice("服务器未返回错误详情".length)
            return "Provider returned HTTP " + providerError[1] + ": " + detail
        }
        const groupFailed = text.match(/^模型组中的可用模型均请求失败（最后一次失败：([\s\S]*)）$/)
        if (groupFailed) return "All available models in the model group failed (last error: " + t(groupFailed[1]) + ")"
        const connectFailed = text.match(/^无法连接供应商：([\s\S]*)$/)
        if (connectFailed) return "Could not connect to provider: " + connectFailed[1]
        const petInstall = text.match(/^正在安装 ([a-z][a-z0-9-]{0,47})…$/)
        if (petInstall) return English.strings["正在安装 %1…"].arg(petInstall[1])
        if (Object.prototype.hasOwnProperty.call(English.strings, text)) return English.strings[text]
        const preflight = text.match(/^(.+?)：(数据库支持 .+|数据库引擎已更新.+|当前本地数据引擎版本较旧.+|磁盘空间不足.+|数据库服务请求失败|数据库参考文档支持 .+|业务规则支持导入 .+|字段说明支持导入 .+|这个表格.+|这个文档文件.+|该文档.+|该 PDF.+|这个文件.+|安全模式下数据库.+|数据库的数据或组件文件夹路径太长.+|本地组件库正在迁移或清理，请稍后再试。)$/)
        if (preflight) return preflight[1] + ": " + t(preflight[2])
        const assetError = text.match(/^(.+ \/ [A-Za-z ]+ \()(.*\))$/)
        if (assetError && Object.prototype.hasOwnProperty.call(English.strings, assetError[1]))
            return English.strings[assetError[1]] + assetError[2]
        const themePrefix = text.match(/^(主题导入失败|主题导出失败|界面皮肤安装失败)：([\s\S]+)$/)
        if (themePrefix) {
            const label = ({
                "主题导入失败": "Failed to import theme: ",
                "主题导出失败": "Failed to export theme: ",
                "界面皮肤安装失败": "Failed to install interface skin: ",
            })[themePrefix[1]]
            return label + t(themePrefix[2])
        }
        const themeInstalled = text.match(/^已安装并应用「([\s\S]+)」$/)
        if (themeInstalled) return "Installed and applied \"" + t(themeInstalled[1]) + "\""
        const themeRepoAdded = text.match(/^已接入皮肤仓库：([\s\S]+)$/)
        if (themeRepoAdded) return "Added theme repository: " + t(themeRepoAdded[1])
        const themeExported = text.match(/^主题已导出：([\s\S]+)$/)
        if (themeExported) return "Theme exported: " + themeExported[1]
        const patterns = [
            [/^还缺这些文件：(.+)$/, "Still missing: $1"],
            [/^已压缩：(\d+) → (\d+) tokens$/, English.strings["已压缩：{before} → {after} tokens"].replace("{before}", "$1").replace("{after}", "$2")],
            [/^下载服务器返回 HTTP (\d+)$/, "Download server returned HTTP $1"],
            [/^系统代理返回 HTTP (\d+)$/, "System proxy returned HTTP $1"],
            [/^新版本 (.+) 可下载$/, "New version available: $1"],
            [/^新版本 (.+) 已就绪，重启即可更新$/, "Update $1 is ready. Restart to update."],
            [/^已发现 (\d+) 个扩展$/, "Found $1 extensions"],
            [/^已启用 (\d+) \/ (\d+) 个扩展$/, "Enabled $1 / $2 extensions"],
            [/^发现新版本 (.+)$/, "New version available: $1"],
            [/^当前构建版本高于最新正式版（(.+)）。$/, "This build is newer than the latest stable release ($1)."],
            [/^发现发布版本 (.+)，请前往发布页确认。$/, "Found release $1. Check the release page for details."],
            [/^服务器上的目录不存在：([\s\S]+)$/, English.strings["服务器上的目录不存在：{path}"].replace("{path}", "$1")],
            [/^无法连接服务器：([\s\S]+)$/, English.strings["无法连接服务器：{error}"].replace("{error}", "$1")],
            [/^已下载 (\d+\.\d MB(?: \/ \d+\.\d MB)?)$/, English.strings["已下载 {progress}"].replace("{progress}", "$1")],
            [/^正在上传远程引擎：(\d+\.\d MB \/ \d+\.\d MB)$/, "Uploading remote engine: $1"],
            [/^正在连接服务器：(\S+)，已下载远程组件 (\d+\.\d MB(?: \/ \d+\.\d MB)?)$/,
             English.strings["正在连接服务器：{host}，已下载远程组件 {progress}"].replace("{host}", "$1").replace("{progress}", "$2")],
            [/^本机缓存目录 ([\s\S]+) 中的 (\S+) 校验值与发布版本不一致，已删除并重新下载。$/,
             English.strings["本机缓存目录 {cache} 中的 {asset} 校验值与发布版本不一致，已删除并重新下载。"].replace("{cache}", "$1").replace("{asset}", "$2")],
            [/^也可将 (\S+) 放到本机缓存目录 ([\s\S]+)，放好后自动继续。$/,
             English.strings["也可将 {asset} 放到本机缓存目录 {cache}，放好后自动继续。"].replace("{asset}", "$1").replace("{cache}", "$2")],
            [/^本机缓存目录 ([\s\S]+) 无法写入（([^）]*)），无法下载远程组件 (\S+)。请检查该目录的写入权限后重新连接。$/,
             English.strings["本机缓存目录 {cache} 无法写入（{reason}），无法下载远程组件 {asset}。请检查该目录的写入权限后重新连接。"]
                 .replace("{cache}", "$1").replace("{reason}", "$2").replace("{asset}", "$3")],
            [/^正在连接服务器：(\S+)$/, English.strings["正在连接服务器：{host}"].replace("{host}", "$1")],
            [/^下载远程组件 (\S+) 失败：([\s\S]*)。可将该文件放到本机缓存目录 ([\s\S]+) 后重新连接。$/,
             English.strings["下载远程组件 {asset} 失败：{reason}。可将该文件放到本机缓存目录 {cache} 后重新连接。"]
                 .replace("{asset}", "$1").replace("{reason}", "$2").replace("{cache}", "$3")],
            [/^附件上传到服务器失败：([\s\S]*)$/, "Could not upload the attachment to the server: $1"],
            [/^无法下载服务器文件：([\s\S]*)$/, "Could not download the server file: $1"],
            [/^该文件不在当前远程项目中：([\s\S]*)$/, "This file is not in the current remote project: $1"],
            [/^(.+?)：界面已热重载$/, "$1: UI hot-reloaded"],
            [/^(.+?)：已热重载$/, "$1: Hot-reloaded"],
            [/^(.+?)：热重载在 5 秒内连续触发超过 5 次，已自动暂停监听，请检查插件是否持续改写自身目录$/, "$1: Hot-reload triggered more than 5 times within 5 seconds and was paused; check whether the Widget modifies its own directory"],
            [/^(.+?)：权限或生命周期已提升，已暂停启用，请重新确认$/, "$1: Permissions or lifecycle escalated; disabled until re-enabled"],
            [/^(.+?)：沙箱模式下含进程执行权限的插件已停用$/, "$1: Disabled under Windows sandbox because this Widget declares process execution permission"],
            [/^(.+?)：应用级后台服务最多同时启用 8 个，已暂停启用$/, "$1: Up to 8 application services can be enabled at once; paused"],
            [/^插件进程已停止：([\s\S]*)$/, "Widget process stopped: $1"],
        ]
        for (const pair of patterns) if (pair[0].test(text)) return text.replace(pair[0], pair[1])
        return text
    }
}
