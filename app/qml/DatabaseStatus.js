function progress(source) {
    const value = Number(source.pending_rebuild?.progress ?? source.progress ?? 0)
    return value > 1 ? value / 100 : Math.max(0, value)
}
function statusText(source, i18n) {
    const p = Math.round(progress(source) * 100)
    const state = source.pending_rebuild ? "rebuilding" : source.state || ""
    const labels = {received: i18n.t("等待学习"), reading: i18n.t("读取中 %1%").arg(p), learning: i18n.t("学习中 %1%").arg(p), rebuilding: i18n.t("重建中 %1%").arg(p), paused: i18n.t("已暂停"), ready: i18n.t("已就绪"), failed: i18n.t("失败")}
    return labels[state] || state || i18n.t("等待学习")
}

function engineText(state, i18n, detailed = false) {
    const labels = {starting: i18n.t("正在启动"), learning: i18n.t("正在处理资料"),
                    running: i18n.t("运行中"), error: i18n.t("启动失败")}
    return labels[state] || i18n.t(detailed ? "已就绪 · 使用时自动启动" : "已就绪")
}
