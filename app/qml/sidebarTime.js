.pragma library

function _validMs(value) {
    return typeof value === "number" && isFinite(value) && value > 0
}

function _pad2(value) {
    return value < 10 ? "0" + value : String(value)
}

function formatElapsed(timestampMs, nowMs) {
    if (!_validMs(timestampMs) || !_validMs(nowMs))
        return ""
    const diffSec = Math.max(0, Math.floor((nowMs - timestampMs) / 1000))
    if (diffSec < 60)
        return "<1m"
    if (diffSec < 3600)
        return Math.floor(diffSec / 60) + "m"
    if (diffSec < 86400)
        return Math.floor(diffSec / 3600) + "h"
    if (diffSec < 7 * 86400)
        return Math.floor(diffSec / 86400) + "d"
    if (diffSec < 30 * 86400)
        return Math.floor(diffSec / (7 * 86400)) + "w"
    if (diffSec < 365 * 86400) {
        const months = Math.min(11, Math.max(1, Math.floor(diffSec / (30 * 86400))))
        return months + "mo"
    }
    return Math.floor(diffSec / (365 * 86400)) + "y"
}

function formatTimestamp(timestampMs) {
    if (!_validMs(timestampMs))
        return ""
    const d = new Date(timestampMs)
    if (isNaN(d.getTime()))
        return ""
    return d.getFullYear() + "-" + _pad2(d.getMonth() + 1) + "-" + _pad2(d.getDate())
        + " " + _pad2(d.getHours()) + ":" + _pad2(d.getMinutes())
}

function formatShortTimestamp(timestampMs, nowMs) {
    if (!_validMs(timestampMs))
        return ""
    const d = new Date(timestampMs)
    if (isNaN(d.getTime()))
        return ""
    const clock = _pad2(d.getHours()) + ":" + _pad2(d.getMinutes())
    if (_validMs(nowMs)) {
        const now = new Date(nowMs)
        if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate())
            return clock
        if (d.getFullYear() === now.getFullYear())
            return _pad2(d.getMonth() + 1) + "-" + _pad2(d.getDate()) + " " + clock
    }
    return d.getFullYear() + "-" + _pad2(d.getMonth() + 1) + "-" + _pad2(d.getDate()) + " " + clock
}

function formatRemaining(targetMs, nowMs, language) {
    if (!_validMs(targetMs) || !_validMs(nowMs))
        return ""
    const diffSec = Math.ceil((targetMs - nowMs) / 1000)
    if (diffSec <= 0)
        return language === "en" ? "due now" : "即将触发"
    let amount
    if (diffSec < 60) {
        amount = "<1m"
    } else {
        const totalMins = Math.ceil(diffSec / 60)
        if (totalMins < 60) {
            amount = totalMins + "m"
        } else if (totalMins < 1440) {
            const h = Math.floor(totalMins / 60)
            const m = totalMins % 60
            amount = m > 0 ? h + "h " + m + "m" : h + "h"
        } else {
            const d = Math.floor(totalMins / 1440)
            const h = Math.floor((totalMins % 1440) / 60)
            amount = h > 0 ? d + "d " + h + "h" : d + "d"
        }
    }
    return language === "en" ? "in " + amount : "剩余 " + amount
}

function formatRunDuration(seconds) {
    const secs = Math.max(0, Math.floor(typeof seconds === "number" && isFinite(seconds) ? seconds : 0))
    if (secs < 60)
        return secs + "s"
    if (secs < 600)
        return Math.floor(secs / 60) + "m " + (secs % 60) + "s"
    if (secs < 3600)
        return Math.floor(secs / 60) + "m"
    const h = Math.floor(secs / 3600)
    const m = Math.floor((secs % 3600) / 60)
    return m > 0 ? h + "h " + m + "m" : h + "h"
}
