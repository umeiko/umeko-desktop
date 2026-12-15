import QtQuick

Item {
    id: root
    property var status: ({})
    property bool compact: false
    property bool iconOnly: false
    property bool boldIcons: false
    property bool unread: false
    property bool scheduled: false
    readonly property bool showState: state.length > 0 && !(boldIcons && finished && !unread)
    // Cowork rows show unread conversations as text only; other callers keep the icon.
    property bool hideUnreadIcon: false
    readonly property string state: status.state || ""
    readonly property bool live: state === "running" || state === "stopping"
    readonly property bool finished: state === "finished"
    readonly property bool stopped: state === "stopped"
    readonly property bool failed: state === "failed" || state === "stop_failed" || state === "stop_timed_out"
    readonly property bool finishedDot: boldIcons && finished && unread
    readonly property bool boldGlyph: boldIcons && (stopped || failed)
    readonly property string stopLabel: ({stop_requested: "正在停止（已请求）", stopping: "正在清理进程"})[status.stopStage] || "正在停止"
    readonly property string runningLabel: !compact && status.waitingSubagent ? "正在等待 subagent 结果" : "运行中"
    readonly property string label: I18n.t(({running: runningLabel, stopping: stopLabel, finished: "已完成", failed: "失败", stopped: "已停止", stop_failed: "停止清理失败", stop_timed_out: "停止清理超时", unread: "未读"})[state] || "")
    property double clock: Date.now()
    readonly property int seconds: Math.max(0, Math.floor(live && status.startedAt ? (clock - status.startedAt) / 1000 : status.elapsed || 0))
    readonly property string duration: seconds >= 60 ? Math.floor(seconds / 60) + "m " + seconds % 60 + "s" : seconds + "s"
    readonly property string statusText: label + (unread && state !== "unread" ? " · " + I18n.t("未读") : "") + (!compact && (live || typeof status.elapsed === "number") ? " · " + duration : "")
    readonly property string text: scheduled ? I18n.t("有定时任务") + (showState ? " · " + statusText : "") : statusText
    readonly property color tint: finishedDot ? (Theme.dark ? "#60a5fa" : "#2563eb")
                                : boldIcons && (stopped || failed) ? (Theme.dark ? "#f87171" : "#dc2626")
                                : failed ? Theme.danger : live || unread ? Theme.accent : Theme.muted
    readonly property real fullWidth: (scheduled ? Theme.icon(14) + statusRow.spacing : 0)
        + (hideUnreadIcon && state === "unread" ? 0 : Theme.icon(finishedDot || boldGlyph ? 14 : 13) + statusRow.spacing) + statusLabel.implicitWidth
    implicitWidth: statusRow.implicitWidth
    implicitHeight: Theme.control(24)
    visible: scheduled || showState
    Timer { interval: 250; repeat: true; running: root.live && root.visible; onTriggered: root.clock = Date.now() }
    onStatusChanged: clock = Date.now()
    Row {
        id: statusRow; spacing: 6; anchors.verticalCenter: parent.verticalCenter
        Glyph {
            objectName: "taskScheduledClock"
            visible: root.scheduled
            name: visible ? "scheduled-clock" : ""
            width: Theme.icon(14); height: width
            anchors.verticalCenter: parent.verticalCenter
            color: "transparent"
            opacity: 1
        }
        ActivitySpinner { objectName: "taskStatusSpinner"; visible: root.live; running: visible; width: Theme.icon(13); height: width; anchors.verticalCenter: parent.verticalCenter; color: root.tint }
        Item {
            objectName: "taskStatusDotSlot"
            visible: root.finishedDot
            width: Theme.icon(14); height: width
            anchors.verticalCenter: parent.verticalCenter
            Rectangle {
                objectName: "taskStatusDot"
                width: Theme.icon(8); height: width; radius: width / 2
                anchors.centerIn: parent
                color: root.tint
            }
        }
        Glyph {
            objectName: "taskStatusIcon"
            visible: root.showState && !root.live && !root.finishedDot && !(root.hideUnreadIcon && root.state === "unread")
            name: root.finished ? "check" : root.failed ? "x" : root.state === "unread" ? "chat" : "stop"
            sourceName: root.boldGlyph ? name + "-bold" : ""
            width: Theme.icon(root.boldGlyph ? 14 : 13); height: width
            anchors.verticalCenter: parent.verticalCenter
            color: root.tint
            opacity: root.boldGlyph ? 1 : (enabled ? 0.9 : 0.4)
        }
        Text {
            id: statusLabel; objectName: "taskStatusText"
            visible: root.showState && (!root.iconOnly || root.hideUnreadIcon && root.state === "unread")
            font.family: Theme.fontFamily; text: root.statusText; color: root.tint
            font.pixelSize: Theme.font(root.compact ? 10 : 12, root.visible)
            font.weight: root.unread ? Font.DemiBold : Font.Normal
        }
    }
    HoverHandler { id: statusPointer; enabled: root.iconOnly || root.scheduled }
    HoverTip { active: statusPointer.hovered; text: root.text }
    Accessible.role: Accessible.StaticText
    Accessible.name: text + (status.detail ? " · " + status.detail : "")
}
