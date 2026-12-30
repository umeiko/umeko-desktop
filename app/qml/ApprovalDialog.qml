import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "approval-view.js" as ApprovalView

Popup {
    id: root
    property var approvalBackend: backend
    property string actionPrefix: ""
    readonly property var request: approvalBackend?.pendingApproval ?? ({})
    readonly property var requestId: request.id
    readonly property var view: ApprovalView.present(request)
    readonly property bool confirming: request.method === "confirm"
    readonly property bool dangerous: confirming && request.dangerCategory >= 1 && request.dangerCategory <= 7
    readonly property bool canGrant: !request.deferred && actionPrefix === "" && confirming && !!approvalBackend?.canGrantDangerousApproval
    readonly property bool canRemember: actionPrefix === "" && confirming && ApprovalView.isRememberablePrefix(request.rememberPrefix)
    objectName: "toolApproval"
    modal: confirming
    focus: true
    padding: 24
    width: Math.min(confirming ? Theme.control(556) : 650, parent.width - 48)
    height: Math.min(confirming || request.method === "select" ? implicitHeight : 490, parent.height - 64)
    visible: false
    anchors.centerIn: parent
    closePolicy: Popup.NoAutoClose
    function focusRequest() {
        if (!visible) return
        if (confirming) denyButton.forceActiveFocus()
        else if (request.method === "select") choice.forceActiveFocus()
        else dialogInput.forceActiveFocus()
    }
    property var initializedId
    function initializeRequest() {
        if (requestId === undefined) {
            initializedId = undefined
            dialogInput.text = ""
            return
        }
        if (!visible) return
        Qt.callLater(focusRequest)
        if (initializedId === requestId) return
        initializedId = requestId
        dialogInput.text = request.method === "editor" ? request.detail || "" : ""
        dialogInput.deselect()
        choice.currentIndex = request.options && request.options.length ? 0 : -1
    }
    onVisibleChanged: initializeRequest()
    onRequestIdChanged: initializeRequest()
    background: Rectangle {
        color: Theme.surface
        radius: 18
        border.color: Theme.line
    }
    Overlay.modal: Rectangle {
        objectName: root.actionPrefix + "approvalBackdrop"
        color: Theme.dark ? "#9904070d" : "#5810213c"
    }
    Shortcut { sequence: "Escape"; enabled: root.visible; onActivated: root.approvalBackend.respondApproval(false) }

    contentItem: ColumnLayout {
        spacing: 16
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Rectangle {
                implicitWidth: Theme.control(38)
                implicitHeight: implicitWidth
                radius: width / 2
                color: root.dangerous ? Theme.warningBg : Theme.accentBg
                Glyph {
                    anchors.centerIn: parent
                    name: root.dangerous ? "alert-triangle" : "lock"
                    color: root.dangerous ? Theme.warning : Theme.accent
                    semanticTint: true
                    width: Theme.icon(21); height: width
                }
            }
            Text {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: root.dangerous && ["批准工具操作", "Approve tool operation"].includes(root.request.title)
                    ? I18n.t("确认危险操作") : I18n.t(root.request.title || "操作确认")
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                maximumLineCount: 3
                elide: Text.ElideRight
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(18, visible)
                font.weight: Font.DemiBold
            }
            ActionButton {
                visible: root.confirming
                objectName: root.actionPrefix + "closeApprovalButton"
                glyph: "x"; quiet: true
                implicitWidth: Theme.control(32); implicitHeight: implicitWidth
                hint: I18n.t("拒绝") + " (Esc)"
                Accessible.name: hint
                onClicked: root.approvalBackend.respondApproval(false)
            }
        }
        Text {
            id: deadline
            objectName: root.actionPrefix + "approvalDeadline"
            visible: !!root.request.expiresAt || !!root.request.deferred
            Layout.fillWidth: true
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(13, visible)
            wrapMode: Text.Wrap
            property double now: Date.now()
            property int remaining: Math.max(0, Math.ceil(((root.request.expiresAt || 0) - now) / 1000))
            text: root.request.deferred && root.request.reviewKey
                ? I18n.t("本次请求已跳过。可提醒助手重新申请，届时由你确认。")
                : root.request.deferred
                ? I18n.t("本次操作已跳过。允许后将通知助手，仅可按原参数重试一次。")
                : I18n.t("%1 秒后自动跳过，助手将继续处理其他步骤。").arg(remaining)
            Timer {
                running: deadline.visible && root.visible && !!root.request.expiresAt
                repeat: true; interval: 1000; triggeredOnStart: true
                onTriggered: deadline.now = Date.now()
            }
        }
        ScrollView {
            id: detailsScroll
            objectName: "approvalDetailsScroll"
            visible: root.confirming
            Layout.fillWidth: true; Layout.fillHeight: true
            Layout.preferredHeight: details.implicitHeight
            Layout.minimumHeight: 0
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ApprovalDetails {
                id: details
                width: detailsScroll.availableWidth
                sections: root.view.structured ? root.view.sections
                    : root.confirming && root.request.detail ? [{text: root.request.detail, mono: false}] : []
            }
        }
        RowLayout {
            visible: !!root.request.batchLimit
            Text { text: I18n.t("本批次并发上限"); color: Theme.ink }
            SpinBox {
                id: batchLimit
                objectName: "batchLimit"
                from: 1; to: root.request.batchTotal || 1
                value: root.request.batchLimit || 1
            }
        }
        Picker { id: choice; Layout.fillWidth: true; visible: root.request.method === "select"; model: root.request.options || [] }
        ScrollView {
            visible: root.request.method === "input" || root.request.method === "editor"
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            TextArea {
                id: dialogInput
                objectName: root.actionPrefix + "approvalInput"
                font.family: Theme.fontFamily; color: Theme.ink; font.pixelSize: Theme.font(13, visible)
                persistentSelection: true
                selectByMouse: true; wrapMode: TextArea.Wrap
                placeholderText: root.request.method === "input" ? root.request.detail || "" : ""
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ActionButton {
                id: grantButton
                objectName: root.canGrant ? "grantDangerousToolButton" : "alwaysAllowToolButton"
                visible: root.canGrant || root.canRemember
                quiet: true
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.maximumWidth: implicitWidth
                implicitWidth: grantLabel.implicitWidth + 10
                implicitHeight: Math.max(38, grantLabel.implicitHeight + 12)
                text: root.canGrant ? I18n.t("允许本会话的所有危险操作") : I18n.t("以后都允许这类命令")
                contentItem: Text {
                    id: grantLabel
                    text: grantButton.text
                    textFormat: Text.PlainText
                    leftPadding: grantIcon.width + 10
                    rightPadding: 5
                    wrapMode: Text.Wrap
                    verticalAlignment: Text.AlignVCenter
                    color: grantButton.hovered ? Theme.ink : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    Glyph {
                        id: grantIcon
                        anchors.left: parent.left; anchors.leftMargin: 3
                        anchors.verticalCenter: parent.verticalCenter
                        name: "lock"; color: grantLabel.color
                        width: Theme.icon(15); height: width
                    }
                }
                Keys.onReturnPressed: event => { event.accepted = true }
                Keys.onEnterPressed: event => { event.accepted = true }
                onClicked: {
                    if (root.canGrant) root.approvalBackend.grantDangerousApproval()
                    else if (root.canRemember) root.approvalBackend.respondPiDialog("alwaysAllow")
                }
            }
            Item { Layout.fillWidth: true; Layout.preferredWidth: 0 }
            ActionButton {
                id: denyButton
                objectName: root.actionPrefix + "denyToolButton"
                Layout.minimumWidth: Math.max(74, implicitWidth)
                text: root.request.visionSetup ? I18n.t("否") : I18n.t("拒绝")
                onClicked: root.approvalBackend.respondApproval(false)
            }
            ActionButton {
                objectName: root.actionPrefix + "allowToolButton"
                Layout.minimumWidth: Math.max(84, implicitWidth)
                text: root.request.deferred ? (root.request.reviewKey ? I18n.t("通知重新申请") : I18n.t("允许重试一次"))
                    : root.request.visionSetup ? I18n.t("是") : root.view.structured ? I18n.t("允许一次") : I18n.t("确认")
                primary: true
                onClicked: {
                    if (root.request.batchLimit) root.approvalBackend.respondPiDialog(String(batchLimit.value))
                    else if (root.confirming) root.approvalBackend.respondApproval(true)
                    else root.approvalBackend.respondPiDialog(root.request.method === "select" ? choice.currentText : dialogInput.text)
                }
            }
        }
    }
}
