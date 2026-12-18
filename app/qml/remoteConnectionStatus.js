.pragma library

// Status line of the remote tab in the working-directory picker. A first
// connection uploads and starts the remote executor, which is a different wait
// from reconnecting after a lost link; a failure shows its own text.
// Keys are the Chinese source strings that I18n.t translates.
function describe(row, ensuring) {
    if (ensuring) return { busy: true, error: false, text: "正在连接服务器…", detail: "" }
    const state = row ? row.state : ""
    const download = row && row.download
    if ((state === "connecting" || state === "reconnecting") && download && download.asset)
        return { busy: true, error: false, text: "正在下载远程组件…", detail: downloadProgress(download), hint: placeHint(download) }
    if (state === "connecting") return { busy: true, error: false, text: "正在连接并准备远程组件…", detail: "" }
    if (state === "reconnecting") return { busy: true, error: false, text: "正在重新连接", detail: "" }
    if (state === "error") return { busy: false, error: true, text: "连接失败", detail: (row && (row.message || row.sshError)) || "" }
    return { busy: false, error: false, text: "", detail: "" }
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
