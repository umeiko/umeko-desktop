import QtQuick
import QtQuick.Layouts

SectionCard {
    id: root
    objectName: "cuaPermissions"
    padding: 20
    property var results: ({})
    property bool checking: false
    property bool openFailed: false
    readonly property bool compact: availableWidth < Theme.control(420)
    readonly property bool missing: results.accessibility === "missing" || results.screenCapture === "missing"

    function refresh() {
        if (!visible) return
        checking = true
        backend.checkComputerUsePermissions()
    }

    // The settings page can be retained when switching back to a chat.
    Component.onCompleted: refresh()
    onVisibleChanged: if (visible) refresh()
    Connections {
        target: root.Window.window
        function onActiveChanged() {
            if (root.Window.window?.active) root.refresh()
        }
    }
    Connections {
        target: backend
        function onComputerUsePermissionsChecked(result) {
            root.results = result
            root.checking = false
        }
    }

    component Caption: Text {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12)
        color: Theme.muted
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }
    component Permission: RowLayout {
        id: row
        required property string permission
        required property string title
        required property string detail
        readonly property string access: root.results[permission] || (root.checking ? "checking" : "unknown")
        readonly property bool granted: access === "granted"
        readonly property color tone: granted ? (Theme.dark ? "#69d6a0" : "#198354")
            : access === "missing" ? (Theme.dark ? "#edb65c" : "#a9630b") : Theme.muted
        spacing: 12
        Rectangle {
            implicitWidth: Theme.icon(20)
            implicitHeight: implicitWidth
            radius: width / 2
            color: row.granted ? row.tone : Qt.alpha(row.tone, 0.09)
            border.width: row.granted ? 0 : 1
            border.color: Qt.alpha(row.tone, 0.5)
            Glyph {
                visible: row.granted
                anchors.centerIn: parent
                width: Theme.icon(14)
                height: width
                name: "check-bold"
                color: Theme.dark ? "#122c21" : "white"
            }
            Rectangle {
                visible: !row.granted
                anchors.centerIn: parent
                width: Theme.icon(8)
                height: 2
                radius: 1
                color: row.tone
            }
        }
        ColumnLayout {
            spacing: 4
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Caption {
                text: row.title
                font.pixelSize: Theme.font(13)
                font.weight: Font.Medium
                color: Theme.ink
            }
            Caption { text: row.detail }
        }
        Caption {
            objectName: "cuaPermissionState_" + row.permission
            Layout.fillWidth: false
            Layout.minimumWidth: implicitWidth
            color: row.tone
            text: row.granted ? I18n.t("已授权")
                : row.access === "missing" ? I18n.t("未授权")
                : row.access === "unsupported" ? I18n.t("不支持")
                : row.access === "checking" ? I18n.t("检查中…") : I18n.t("无法检测")
        }
        ActionButton {
            objectName: "cuaPermissionOpen_" + row.permission
            visible: row.access !== "unsupported"
            text: root.compact ? "" : I18n.t("前往设置")
            glyph: "external-link"
            textColor: Theme.accent
            glyphColor: Theme.accent
            quiet: true
            hint: I18n.t("前往设置") + " · " + row.title
            Accessible.name: hint
            onClicked: root.openFailed = !backend.openComputerUsePermission(row.permission)
        }
    }

    ColumnLayout {
        width: parent.width
        spacing: 12
        RowLayout {
            Caption {
                text: I18n.t("macOS 权限")
                color: Theme.ink
                font.pixelSize: Theme.font(14)
                font.weight: Font.DemiBold
            }
            ActionButton {
                objectName: "cuaPermissionsRefresh"
                quiet: true
                glyph: "refresh"
                text: root.compact ? "" : root.checking ? I18n.t("检查中…") : I18n.t("重新检查")
                hint: I18n.t("重新检查")
                Accessible.name: hint
                enabled: !root.checking
                onClicked: root.refresh()
            }
        }
        Permission {
            permission: "accessibility"
            title: I18n.t("辅助功能")
            detail: I18n.t("读取窗口、点击控件和填写表单时需要。")
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        Permission {
            permission: "screenCapture"
            title: I18n.t("屏幕录制")
            detail: access === "unsupported" ? I18n.t("窗口截图需要 macOS 14 或更高版本。")
                : I18n.t("仅在截取窗口或按图定位点击时需要。")
        }
        Caption {
            visible: root.missing || root.openFailed
            color: root.openFailed ? Theme.danger : Theme.muted
            text: root.openFailed ? I18n.t("无法打开系统设置，请在「隐私与安全性」中手动查看对应权限。")
                : I18n.t("请在系统设置中允许 Umeko。若更新后开关已打开却仍未授权，请移除旧授权条目，重新添加当前应用并重启 Umeko。")
        }
    }
}
