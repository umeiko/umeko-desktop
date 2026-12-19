.pragma library

// Status line of the remote tab in the working-directory picker. A first
// connection uploads and starts the remote executor, which is a different wait
// from reconnecting after a lost link; a failure shows its own text.
// Keys are the Chinese source strings that I18n.t translates.
function describe(row, ensuring) {
    if (ensuring) return { busy: true, error: false, text: "正在连接服务器…", detail: "", progress: -1, percent: -1, phaseText: "" }
    const state = row ? row.state : ""
    const download = row && row.download
    const prog = row && row.progress
    if ((state === "connecting" || state === "reconnecting") && download && download.asset) {
        const total = Number(download.total) || 0
        const received = Number(download.received) || 0
        const ratio = total > 0 ? Math.max(0, Math.min(1, received / total)) : -1
        return {
            busy: true,
            error: false,
            text: "正在下载远程组件…",
            detail: downloadProgress(download),
            hint: placeHint(download),
            progress: ratio,
            percent: ratio >= 0 ? Math.round(ratio * 100) : -1,
            phaseText: downloadProgress(download)
        }
    }
    if (state === "connecting") {
        const info = phaseInfo(prog)
        return {
            busy: true,
            error: false,
            text: "正在连接并准备远程组件…",
            detail: info.phaseText,
            progress: info.progress,
            percent: info.percent,
            phaseText: info.phaseText
        }
    }
    if (state === "reconnecting") {
        const info = phaseInfo(prog)
        return {
            busy: true,
            error: false,
            text: "正在重新连接",
            detail: info.phaseText,
            progress: info.progress,
            percent: info.percent,
            phaseText: info.phaseText
        }
    }
    if (state === "error") {
        const missingEngine = row && row.missingEngine && row.missingEngine.assetId ? row.missingEngine : null
        return {
            busy: false,
            error: true,
            text: missingEngine ? "需要下载远程引擎" : "连接失败",
            detail: (row && (row.message || row.sshError)) || "",
            missingEngine: missingEngine,
            progress: -1,
            percent: -1,
            phaseText: ""
        }
    }
    return { busy: false, error: false, text: "", detail: "", progress: -1, percent: -1, phaseText: "" }
}

function phaseInfo(prog) {
    if (!prog || typeof prog !== "object" || !prog.phase) {
        return { progress: -1, percent: -1, phaseText: "" }
    }
    const percent = typeof prog.percent === "number" && prog.percent >= 0 ? Math.min(100, Math.round(prog.percent)) : -1
    const progress = percent >= 0 ? percent / 100 : -1
    const sent = Number(prog.sent) || 0
    const total = Number(prog.total) || 0
    let phaseText = ""
    switch (prog.phase) {
    case "discover":
        phaseText = "正在检查远程环境与架构…"
        break
    case "upload":
        phaseText = total > 0
            ? ("正在上传远程引擎：" + megabytes(sent) + " / " + megabytes(total))
            : "正在上传远程引擎…"
        break
    case "install":
        phaseText = "正在解压并安装远程引擎…"
        break
    case "start":
        phaseText = "正在启动远程工作区服务…"
        break
    case "tunnel":
        phaseText = "正在建立安全隧道并初始化…"
        break
    default:
        phaseText = ""
    }
    return { progress: progress, percent: percent, phaseText: phaseText }
}

// "已下载 2.1 MB / 28.8 MB": the received count keeps moving while data
// arrives, so a slow download reads differently from a stalled one.
// Same unit and rounding as the client update download progress
// (AboutPage.qml bytes(): value / 1048576, one decimal, labelled MB).
function megabytes(bytes) {
    return (Math.max(0, Number(bytes) || 0) / 1048576).toFixed(1) + " MB"
}
// The download step picks up a file placed in the cache folder while it runs
// (remote-transport.mjs remoteExecAsset).
// A cached file whose digest did not match was deleted before this download
// (remote-transport.mjs remoteExecAsset); say so and name the file.
function placeHint(download) {
    if (download.discarded && download.cacheDir)
        return "本机缓存目录 " + download.cacheDir + " 中的 " + download.asset + " 校验值与发布版本不一致，已删除并重新下载。"
    return download.cacheDir ? "也可将 " + download.asset + " 放到本机缓存目录 " + download.cacheDir + "，放好后自动继续。" : ""
}
function downloadProgress(download) {
    const total = Number(download.total) || 0
    return "已下载 " + megabytes(download.received) + (total > 0 ? " / " + megabytes(total) : "")
}
