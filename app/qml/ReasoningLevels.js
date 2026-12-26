.pragma library

var defaults = ["low", "high", "max"]
function label(value) {
    return ({none:"None", minimal:"Minimal", low:"Low", medium:"Medium", high:"High", xhigh:"XHigh", max:"Max", ultra:"Ultra"})[value] || value
}

function isSwitchOnly(format) {
    return ["qwen-switch", "reasoning-switch", "deepseek-switch", "template-thinking"].includes(format)
}

function detectedStatus(detection, format) {
    if (!detection || detection.state === "unknown") return "未识别"
    if (detection.state === "failed") return "识别失败"
    if (detection.state === "probing") return "获取中…"
    const source = detection.source || ""
    if (source === "preset" || source === "catalog") {
        if (detection.levels && detection.levels.length === 0) return "已离线识别：无思考档位"
        if (detection.levels && detection.levels.length === 1 && format && isSwitchOnly(format.format))
            return "已离线识别：仅可开关思考"
        return "已离线识别"
    }
    if (source === "metadata") return "来自供应商模型信息"
    if (source === "observed") return "已从对话回复观察到思考"
    if (source === "error") return "已从接口反馈更新档位"
    if (detection.verified === true) {
        if (detection.levels && detection.levels.length === 1)
            return format && format.offVerified === true ? "仅可开关思考" : "只有一个思考选项"
        return "已识别"
    }
    return "已识别"
}
