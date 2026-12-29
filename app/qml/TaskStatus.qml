import QtQuick
import QtQuick.Window
import "sidebarTime.js" as SidebarTime

Item {
    id: root
    property var status: ({})
    property bool compact: false
    property bool iconOnly: false
    property bool boldIcons: false
    property bool unread: false
    property bool scheduled: false
    property var timerInfo: null
    property double nowMs: Date.now()
    property bool waitingApproval: false
    property bool externalHovered: false
    property bool showHoverDetails: false
    property string activityHint: ""
    // Cowork rows show unread conversations as text only; other callers keep the icon.
    property bool hideUnreadIcon: false
    readonly property string state: status.state || ""
    readonly property bool live: state === "running" || state === "stopping"
    readonly property bool finished: state === "finished"
    readonly property bool stopped: state === "stopped"
    readonly property bool failed: state === "failed" || state === "stop_failed" || state === "stop_timed_out"
    readonly property bool waitingState: boldIcons && waitingApproval
    readonly property bool finishedDot: boldIcons && finished && unread && !waitingState
    readonly property bool finishedRead: boldIcons && finished && !unread && !waitingState
    readonly property bool showState: waitingState || (state.length > 0 && !finishedRead)
    readonly property bool boldGlyph: boldIcons && (stopped || failed) && !waitingState
    readonly property bool timerActive: scheduled || (!!timerInfo && timerInfo.state === "active")
    readonly property bool timerPaused: !timerActive && !!timerInfo && timerInfo.state === "paused"
    readonly property bool timerVisible: timerActive || timerPaused
    readonly property double timerNextAt: timerInfo && typeof timerInfo.nextAt === "number" && isFinite(timerInfo.nextAt) ? timerInfo.nextAt : 0
    readonly property int timerActiveCount: timerInfo && typeof timerInfo.activeCount === "number" ? timerInfo.activeCount : (scheduled ? 1 : 0)
    readonly property int timerPausedCount: timerInfo && typeof timerInfo.pausedCount === "number" ? timerInfo.pausedCount : 0
    readonly property bool hovered: statusPointer.hovered || externalHovered
    readonly property int slotIconSize: compact ? Math.min(Theme.icon(14), 20) : Theme.icon(14)
    readonly property int smallIconSize: compact ? Math.min(Theme.icon(13), 18) : Theme.icon(13)
    readonly property int dotSize: compact ? Math.min(Theme.icon(8), 12) : Theme.icon(8)
    readonly property string stopLabel: ({
        stop_requested: "正在停止（已请求）",
        stopping: "正在清理进程",
        stopped: "已停止",
        stop_failed: "停止清理失败",
        stop_timed_out: "停止清理超时"
    })[status.stopStage] || "正在停止"
    readonly property string runningLabel: status.waitingSubagent ? (compact ? "等待子代理" : "正在等待 subagent 结果") : "运行中"
    readonly property string label: I18n.t(waitingState ? "待确认" : ({running: runningLabel, stopping: stopLabel, finished: "已完成", failed: "失败", stopped: "已停止", stop_failed: "停止清理失败", stop_timed_out: "停止清理超时", unread: "未读"})[state] || "")
    property double clock: Date.now()
    readonly property bool hasStartedAt: typeof status.startedAt === "number" && isFinite(status.startedAt) && status.startedAt > 0
    readonly property bool hasRecordedElapsed: typeof status.elapsed === "number" && isFinite(status.elapsed)
    readonly property bool hasDetailDuration: (live || waitingState) ? hasStartedAt : hasRecordedElapsed
    readonly property int seconds: Math.max(0, Math.floor((live || waitingState) && hasStartedAt ? (clock - status.startedAt) / 1000 : (hasRecordedElapsed ? status.elapsed : 0)))
    readonly property string duration: seconds >= 60 ? Math.floor(seconds / 60) + "m " + seconds % 60 + "s" : seconds + "s"
    readonly property string sidebarLiveDuration: SidebarTime.formatRunDuration(seconds)
    readonly property bool sidebarLiveText: boldIcons && !waitingState && state === "running" && hasStartedAt
    readonly property string statusText: sidebarLiveText
        ? sidebarLiveDuration
        : label + (unread && state !== "unread" ? " · " + I18n.t("未读") : "") + (!compact && hasDetailDuration ? " · " + duration : "")
    readonly property string detailStatusText: {
        if (!state && !waitingState) return ""
        const base = waitingState ? I18n.t("等待你的确认")
            : state === "running" && status.waitingSubagent ? I18n.t("正在等待 subagent 结果")
            : label
        return base
            + (unread && state !== "unread" ? " · " + I18n.t("未读") : "")
            + (hasDetailDuration ? " · " + duration : "")
            + (status.detail ? " · " + status.detail : "")
    }
    readonly property string timerText: {
        if (timerActive) {
            let summary = timerActiveCount > 1
                ? I18n.t("有 %1 个定时任务").replace("%1", timerActiveCount)
                : I18n.t("有定时任务")
            if (timerNextAt > 0) {
                const when = SidebarTime.formatShortTimestamp(timerNextAt, root.nowMs)
                const remaining = SidebarTime.formatRemaining(timerNextAt, root.nowMs, I18n.language)
                summary += " · " + (remaining
                    ? I18n.t("下次 %1（%2）").replace("%1", when).replace("%2", remaining)
                    : I18n.t("下次 %1").replace("%1", when))
            }
            if (timerPausedCount > 0)
                summary += " · " + I18n.t("另暂停 %1 个").replace("%1", timerPausedCount)
            return summary
        }
        if (timerPaused) {
            return timerPausedCount > 1
                ? I18n.t("定时任务已暂停（%1 个）").replace("%1", timerPausedCount)
                : I18n.t("定时任务已暂停")
        }
        return ""
    }
    readonly property string text: timerActive
        ? I18n.t("有定时任务") + (showState ? " · " + statusText : "")
        : timerPaused
        ? timerText + (showState ? " · " + statusText : "")
        : statusText
    readonly property string tooltipText: timerText && detailStatusText
        ? timerText + "\n" + detailStatusText
        : timerText || detailStatusText || text
    readonly property color tint: waitingState ? (Theme.dark ? "#fbbf24" : "#b45309")
                                : finishedDot ? (Theme.dark ? "#60a5fa" : "#2563eb")
                                : boldIcons && (stopped || failed) ? (Theme.dark ? "#f87171" : "#dc2626")
                                : failed ? Theme.danger : live || unread ? Theme.accent : Theme.muted
    readonly property real fullWidth: (timerActive ? slotIconSize + statusRow.spacing : timerPaused ? smallIconSize + statusRow.spacing : 0)
        + (showState ? (hideUnreadIcon && state === "unread" ? 0 : (finishedDot || boldGlyph ? slotIconSize : smallIconSize) + statusRow.spacing) + statusLabel.implicitWidth : 0)
    implicitWidth: statusRow.implicitWidth
    implicitHeight: Theme.control(24)
    visible: timerVisible || showState
    Timer {
        id: liveDurationTimer
        objectName: "taskStatusLiveTimer"
        interval: 250; repeat: true
        running: (root.live || root.waitingState) && root.visible
                 && (!root.Window.window || root.Window.window.visibility !== Window.Minimized)
        onRunningChanged: if (running) root.clock = Date.now()
        onTriggered: root.clock = Date.now()
    }
    onStatusChanged: clock = Date.now()
    Row {
        id: statusRow; spacing: root.compact ? 4 : 6; anchors.verticalCenter: parent.verticalCenter
        Glyph {
            objectName: "taskScheduledClock"
            visible: root.timerActive
            name: visible ? "scheduled-clock" : ""
            width: root.slotIconSize; height: width
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.accent
        }
        Glyph {
            objectName: "taskScheduledPaused"
            visible: root.timerPaused
            name: visible ? "clock" : ""
            width: root.smallIconSize; height: width
            anchors.verticalCenter: parent.verticalCenter
            color: Theme.iconMuted
            opacity: 0.65
        }
        ActivitySpinner {
            objectName: "taskStatusSpinner"
            visible: root.live && !root.waitingState
            running: visible
            width: root.smallIconSize; height: width
            anchors.verticalCenter: parent.verticalCenter
            color: root.tint
        }
        Glyph {
            objectName: "taskWaitingIcon"
            visible: root.waitingState
            name: visible ? "hourglass" : ""
            width: root.smallIconSize; height: width
            anchors.verticalCenter: parent.verticalCenter
            color: root.tint
        }
        Item {
            objectName: "taskStatusDotSlot"
            visible: root.finishedDot
            width: root.slotIconSize; height: width
            anchors.verticalCenter: parent.verticalCenter
            Rectangle {
                objectName: "taskStatusDot"
                width: root.dotSize; height: width; radius: width / 2
                anchors.centerIn: parent
                color: root.tint
            }
        }
        Glyph {
            objectName: "taskStatusIcon"
            visible: root.showState && !root.live && !root.waitingState && !root.finishedDot && !(root.hideUnreadIcon && root.state === "unread")
            name: root.finished ? "check" : root.failed ? "x" : root.state === "unread" ? "chat" : "stop"
            sourceName: root.boldGlyph ? name + "-bold" : ""
            width: root.boldGlyph ? root.slotIconSize : root.smallIconSize; height: width
            anchors.verticalCenter: parent.verticalCenter
            color: root.tint
            opacity: root.boldGlyph ? 1 : (enabled ? 0.9 : 0.4)
        }
        Text {
            id: statusLabel; objectName: "taskStatusText"
            visible: root.showState && (!root.iconOnly || root.hideUnreadIcon && root.state === "unread")
            font.family: root.sidebarLiveText ? Theme.monoFont : Theme.fontFamily
            text: root.statusText; color: root.tint
            font.pixelSize: Theme.font(root.compact ? 10 : 12, root.visible)
            font.weight: root.unread || root.waitingState ? Font.DemiBold : Font.Normal
            anchors.verticalCenter: parent.verticalCenter
        }
    }
    HoverHandler { id: statusPointer; enabled: root.showHoverDetails || root.iconOnly || root.timerVisible || root.boldIcons }
    HoverTip {
        objectName: "taskStatusTip"; active: root.hovered
        heading: root.activityHint ? root.tooltipText : ""
        text: root.activityHint || root.tooltipText
    }
    Accessible.role: Accessible.StaticText
    Accessible.name: text + (status.detail ? " · " + status.detail : "")
}
