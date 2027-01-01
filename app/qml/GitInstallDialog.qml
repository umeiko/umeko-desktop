import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

/* Shared, deliberately inert front-end for the two-stage plugin Git import. */
Popup {
    id: root
    objectName: "gitInstallDialog"
    property var manager
    property string token: ""
    property var preview: ({})
    property string errorText: ""
    property bool inspecting: false
    property bool confirming: false
    signal completed()
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(520, parent ? parent.width - 32 : 520)
    padding: 22
    modal: true
    focus: true
    closePolicy: Popup.NoAutoClose
    background: Rectangle { color: Theme.surface; radius: 14; border.color: Theme.line }

    onAboutToShow: {
        if (!manager || !manager.busy) {
            confirming = false
            inspecting = false
            preview = ({})
            token = ""
        }
        urlField.clear()
        errorText = ""
        urlField.forceActiveFocus()
    }
    function begin() {
        const url = urlField.text
        const nextToken = manager.inspectGitPlugin(url)
        if (nextToken) urlField.clear()
        token = nextToken
        inspecting = !!token
        errorText = token ? "" : manager.status
    }
    function cancelImport() {
        if (confirming) return
        if (token) manager.cancelGitPlugin(token)
        token = ""
        inspecting = false
        preview = ({})
        close()
    }
    function confirmImport() {
        inspecting = false
        confirming = manager.confirmGitPlugin(token)
        if (!confirming) errorText = I18n.t("Git 插件安装失败")
    }
    Connections {
        target: root.manager
        function onGitPluginPreview(value) {
            if (value.token !== root.token) return
            root.preview = value
            root.inspecting = false
        }
        function onGitPluginFinished(id, ok, message) {
            if (id !== root.token) return
            root.confirming = false
            root.inspecting = false
            root.preview = ({})
            root.token = ""
            if (ok) {
                root.close()
                root.completed()
            } else root.errorText = message
        }
    }
    contentItem: ColumnLayout {
        spacing: 13
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: root.preview.id ? I18n.t("确认安装 Git 插件") : I18n.t("从 Git 安装插件"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
        TextField { id: urlField; objectName: "gitPluginUrlField"; Layout.fillWidth: true; placeholderText: "https://example.org/team/repo.git#main:plugins/demo"; placeholderTextColor: Theme.muted; visible: !root.preview.id; enabled: !root.inspecting && !root.preview.id; color: Theme.ink; selectByMouse: true; onAccepted: root.begin(); background: Rectangle { radius: 8; color: Theme.bg; border.color: urlField.activeFocus ? Theme.accent : Theme.line } }
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: !root.preview.id; text: I18n.t("支持 https://、ssh://、git@，可追加 #分支 与子目录"); color: Theme.muted; wrapMode: Text.Wrap; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible) }
        BusyIndicator { Layout.alignment: Qt.AlignHCenter; visible: root.inspecting || root.confirming; running: visible }
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: root.inspecting || root.confirming; text: root.inspecting && root.manager && root.manager.gitProgressToken === root.token && root.manager.gitProgressText ? I18n.t(root.manager.gitProgressText) : (root.confirming ? I18n.t("正在安装 Git 插件…") : I18n.t("正在检查 Git 插件…")); color: Theme.muted; wrapMode: Text.Wrap; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible) }
        ProgressBar {
            id: gitProgress
            objectName: "gitInstallProgressBar"
            Layout.fillWidth: true
            visible: root.inspecting
            from: 0
            to: 100
            indeterminate: root.manager && root.manager.gitProgressToken === root.token && Number(root.manager.gitProgressPercent) < 0
            value: root.manager && root.manager.gitProgressToken === root.token && Number(root.manager.gitProgressPercent) >= 0 ? Number(root.manager.gitProgressPercent) : 0
        }
        Text {
            Layout.fillWidth: true
            visible: root.inspecting && root.manager && root.manager.gitProgressToken === root.token && Number(root.manager.gitProgressPercent) >= 0
            textFormat: Text.PlainText
            text: root.manager ? Number(root.manager.gitProgressPercent) + "%" : ""
            color: Theme.muted
            horizontalAlignment: Text.AlignRight
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
        }
        ScrollView {
            id: details
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(previewColumn.implicitHeight, root.parent ? root.parent.height * 0.45 : 300)
            visible: !!root.preview.id
            clip: true
            contentWidth: availableWidth
            ColumnLayout {
                id: previewColumn
                width: details.availableWidth - 12
                spacing: 7
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("名称") + "  " + (root.preview.name || root.preview.id); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold; wrapMode: Text.Wrap }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("插件 ID") + "  " + root.preview.id + "\n" + I18n.t("版本") + "  " + (root.preview.version || ""); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: I18n.t("来源") + "  " + (root.preview.sourceUrl || "") + (root.preview.commit ? "\n" + I18n.t("提交") + "  " + String(root.preview.commit).slice(0, 12) : "") + (root.preview.subdir ? "\n" + I18n.t("子目录") + "  " + root.preview.subdir : ""); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap }
            Text { textFormat: Text.PlainText; Layout.fillWidth: true; text: root.preview.replacing ? I18n.t("已存在同 ID 插件，确认后将覆盖") : I18n.t("确认后将安装为停用状态"); color: root.preview.replacing ? Theme.danger : Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap }
                Text { Layout.fillWidth: true; text: (root.preview.permissions || []).length ? I18n.t("申请的权限") + "\n" + root.preview.permissions.join(" · ") : I18n.t("此插件未申请额外系统权限"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; textFormat: Text.PlainText }
            }
        }
        Text { textFormat: Text.PlainText; Layout.fillWidth: true; visible: !!root.errorText; text: I18n.t(root.errorText); color: Theme.danger; wrapMode: Text.Wrap; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible) }
        RowLayout { Layout.fillWidth: true; Item { Layout.fillWidth: true }
            ActionButton { objectName: "cancelGitInstallButton"; enabled: !root.confirming; text: I18n.t("取消"); onClicked: root.cancelImport() }
            ActionButton { objectName: "confirmGitPluginButton"; visible: !!root.preview.id && !root.confirming; primary: true; text: I18n.t("确认安装"); onClicked: root.confirmImport() }
            ActionButton { objectName: "inspectGitPluginButton"; visible: !root.preview.id && !root.confirming; enabled: !root.inspecting; text: I18n.t("检查"); onClicked: root.begin() }
        }
    }
}
