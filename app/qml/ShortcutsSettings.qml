import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "shortcutsSettings"
    spacing: 16
    signal openAppearance()
    signal openTranscription()

    readonly property bool isMac: Qt.platform.os === "osx"
    readonly property string modKey: isMac ? "⌘" : "Ctrl"
    readonly property string quickWakeState: typeof quickWake === "undefined" ? "" : quickWake.state

    component GroupHeading: Text {
        property bool first: false
        width: parent.width
        topPadding: first ? 2 : 12
        bottomPadding: -4
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(12, visible)
        font.weight: Font.DemiBold
        wrapMode: Text.Wrap
    }

    component KeyCap: Rectangle {
        required property string label
        implicitWidth: Math.max(Theme.control(26), keyText.implicitWidth + 14)
        implicitHeight: Theme.control(24)
        radius: 6
        color: Theme.dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.045)
        border.width: 1
        border.color: Theme.line
        Text {
            id: keyText
            anchors.centerIn: parent
            text: parent.label
            color: Theme.ink
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(11, visible)
            font.weight: Font.Medium
        }
    }

    component ShortcutRow: RowLayout {
        required property string title
        property string subtitle: ""
        required property var keys
        property bool showDivider: true
        Layout.fillWidth: true
        spacing: 12
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                Layout.fillWidth: true
                text: I18n.t(title)
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13, visible)
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                visible: subtitle.length > 0
                text: I18n.t(subtitle)
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(11, visible)
                wrapMode: Text.Wrap
            }
        }
        Row {
            spacing: 4
            Layout.alignment: Qt.AlignVCenter
            Repeater {
                model: keys
                Row {
                    required property string modelData
                    required property int index
                    spacing: 4
                    Text {
                        visible: index > 0 && modelData !== "/"
                        text: "+"
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11, visible)
                        anchors.verticalCenter: parent.verticalCenter
                    }
                    KeyCap {
                        visible: modelData !== "/"
                        label: modelData
                        anchors.verticalCenter: parent.verticalCenter
                    }
                }
            }
        }
    }

    component RowDivider: Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.line
        opacity: 0.65
    }

    GroupHeading { first: true; text: I18n.t("全局快捷键") }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: I18n.t("快捷唤醒")
                        color: Theme.ink
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(13, visible)
                        wrapMode: Text.Wrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: I18n.t(root.isMac ? "连按两下 Option，把 Umeko 切到前台。" : "连按两下 Alt，把 Umeko 切到前台。")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12, visible)
                        wrapMode: Text.Wrap
                    }
                }
                KeyCap { label: root.isMac ? "Option × 2" : "Alt × 2" }
                Toggle {
                    id: quickWakeToggle
                    objectName: "desktopQuickWake"
                    checked: backend.desktopSettings.quickWakeEnabled !== false
                    Accessible.name: I18n.t("快捷唤醒")
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(function() { return backend.desktopSettings.quickWakeEnabled !== false })
                        backend.saveDesktopSettings(JSON.stringify({quickWakeEnabled: value}))
                    }
                }
            }
            Text {
                Layout.fillWidth: true
                visible: quickWakeToggle.checked && text.length > 0
                text: I18n.t(root.quickWakeState === "wayland" ? "Wayland 会话暂不支持双击 Alt。"
                    : root.quickWakeState === "unavailable" ? "当前桌面环境无法启用快捷唤醒。" : "")
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, visible)
                wrapMode: Text.Wrap
            }
            ActionButton {
                visible: quickWakeToggle.checked && root.quickWakeState === "permission"
                text: I18n.t("允许输入监控")
                onClicked: quickWake.requestPermission()
            }
            RowDivider {}
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: I18n.t("按住说话（语音输入）")
                        color: Theme.ink
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(13, visible)
                        wrapMode: Text.Wrap
                    }
                    Text {
                        Layout.fillWidth: true
                        objectName: "voiceShortcutHint"
                        textFormat: Text.PlainText
                        text: voiceKeys.recording ? voiceKeys.recordingHint
                            : I18n.t("启用语音输入后，在聊天页按住快捷键说话，松开结束。")
                        color: voiceKeys.hasError ? Theme.danger : Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11, visible)
                        wrapMode: Text.Wrap
                    }
                }
                VoiceShortcutEditor { id: voiceKeys }
                ActionButton {
                    objectName: "shortcutsOpenTranscription"
                    text: I18n.t("前往配置")
                    quiet: true
                    onClicked: root.openTranscription()
                }
            }
        }
    }

    GroupHeading { text: I18n.t("字号与视图") }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: 12
            ShortcutRow {
                title: "放大字体"
                subtitle: root.isMac ? "每次增加 25%，同时支持 Ctrl + 和小键盘 +" : "每次增加 25%，同时支持小键盘 +"
                keys: [root.modKey, "+"]
            }
            RowDivider {}
            ShortcutRow {
                title: "缩小字体"
                subtitle: root.isMac ? "每次减少 25%，同时支持 Ctrl - 和小键盘 -" : "每次减少 25%，同时支持小键盘 -"
                keys: [root.modKey, "-"]
            }
            RowDivider {}
            ShortcutRow {
                title: "重置字体大小"
                subtitle: root.isMac ? "恢复为默认 100%，同时支持 Ctrl 0" : "恢复为默认 100%"
                keys: [root.modKey, "0"]
            }
            RowDivider {}
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("当前字体大小：") + Math.round(backend.fontScale * 100) + "%"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                }
                ActionButton {
                    objectName: "shortcutsResetFontScale"
                    text: I18n.t("恢复默认")
                    quiet: true
                    enabled: Math.abs(backend.fontScale - 1.0) >= 0.005
                    onClicked: backend.setFontScale(1.0)
                }
                ActionButton {
                    objectName: "shortcutsOpenAppearance"
                    text: I18n.t("外观设置")
                    quiet: true
                    onClicked: root.openAppearance()
                }
            }
        }
    }

    GroupHeading { text: I18n.t("窗口与导航") }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: 12
            ShortcutRow { title: "新建会话"; keys: [root.modKey, "N"] }
            RowDivider {}
            ShortcutRow { title: "搜索会话"; keys: [root.modKey, "K"] }
            RowDivider {}
            ShortcutRow { title: "重命名会话"; subtitle: "在当前会话页使用，也可双击顶部标题"; keys: ["F2"] }
            RowDivider {}
            ShortcutRow { title: "展开 / 收起左侧栏"; keys: [root.modKey, "B"] }
            RowDivider {}
            ShortcutRow { title: "打开 / 关闭侧边聊天"; keys: [root.modKey, ";"] }
            RowDivider {}
            ShortcutRow { title: "打开设置"; keys: [root.modKey, ","] }
        }
    }

    GroupHeading { text: I18n.t("会话与输入") }
    SectionCard {
        width: parent.width
        ColumnLayout {
            width: parent.width
            spacing: 12
            ShortcutRow { title: "发送消息"; keys: ["Enter"] }
            RowDivider {}
            ShortcutRow { title: "换行"; keys: ["Shift", "Enter"] }
            RowDivider {}
            ShortcutRow { title: "立即发送消息"; subtitle: "任务运行中插队发送，不受排队设置影响"; keys: [root.modKey, "S"] }
            RowDivider {}
            ShortcutRow { title: "复制选中内容"; keys: [root.modKey, "C"] }
            RowDivider {}
            ShortcutRow { title: "全选会话内容"; keys: [root.modKey, "A"] }
            RowDivider {}
            ShortcutRow { title: "关闭弹窗 / 取消确认"; keys: ["Esc"] }
        }
    }
}
