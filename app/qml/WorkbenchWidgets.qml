import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ActionButton {
    id: picker
    objectName: "workbenchWidgets"
    property var options: []
    property var selected: []
    property string panel: ""
    readonly property bool english: backend.language === "en"
    readonly property bool opened: popup.visible
    visible: options.length > 0
    glyph: "puzzle"; text: "Widget · " + selected.length
    hint: english ? "Choose Widgets for this chat" : "选择本次会话的 Widget"
    function reset(row) {
        options = backend.workbenches.widgetOptions(row.id)
        selected = options.filter(o => o.enabled).map(o => o.id)
        panel = selected.includes(row.openWidget) ? row.openWidget : ""
    }
    function dismiss() { popup.close() }
    function toggle(id) {
        if (panel === id) panel = ""
        selected = selected.includes(id) ? selected.filter(key => key !== id) : selected.concat([id])
    }
    onClicked: popup.open()
    Popup {
        id: popup
        x: picker.width - width; y: picker.height + 6
        width: Math.min(350, picker.Window.width - 32)
        height: 102 + Math.min(list.contentHeight, 320, Math.max(96, picker.Window.height - 240))
        padding: 14; focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        background: Rectangle { color: Theme.surface; radius: 13; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 6
            Text {
                text: picker.english ? "Widgets for this chat" : "本次会话的 Widget"
                font.family: Theme.fontFamily; color: Theme.ink; font.weight: Font.DemiBold; font.pixelSize: Theme.font(14)
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: picker.english ? "Choose one panel to open on launch." : "可指定一个面板在会话开始时自动打开。"
                font.family: Theme.fontFamily; color: Theme.muted; font.pixelSize: Theme.font(12)
            }
            ListView {
                id: list
                Layout.fillWidth: true; Layout.fillHeight: true
                model: picker.options; clip: true; boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}
                delegate: RowLayout {
                    id: row
                    required property var modelData
                    width: list.width - 6; height: Math.max(45, enabledSwitch.implicitHeight + 8)
                    readonly property bool chosen: picker.selected.includes(modelData.id)
                    Text {
                        Layout.fillWidth: true; elide: Text.ElideRight; textFormat: Text.PlainText
                        text: row.modelData.name; color: row.modelData.enabled ? Theme.ink : Theme.muted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    }
                    Text {
                        visible: !row.modelData.enabled; text: picker.english ? "Unavailable" : "全局未启用"
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                    }
                    ActionButton {
                        objectName: "workbenchPanel_" + row.modelData.id
                        visible: row.chosen && row.modelData.hasPage
                        readonly property bool active: picker.panel === row.modelData.id
                        glyph: active ? "check" : ""
                        glyphColor: Theme.accent
                        text: picker.english ? "Auto-open" : "自动打开"
                        textColor: active ? Theme.accent : Theme.muted; quiet: true
                        onClicked: picker.panel = active ? "" : row.modelData.id
                    }
                    Toggle {
                        id: enabledSwitch
                        objectName: "workbenchToggle_" + row.modelData.id
                        Accessible.name: row.modelData.name; enabled: row.modelData.enabled; checked: row.chosen
                        onClicked: {
                            picker.toggle(row.modelData.id)
                            checked = Qt.binding(() => row.chosen)
                        }
                    }
                }
            }
        }
    }
}
