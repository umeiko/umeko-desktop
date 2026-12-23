import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: card
    required property var study
    readonly property bool building: backend.cowork.builderMode
    readonly property string instanceId: study.instanceId
    readonly property int revision: study.workspaceRole.revision || 0
    readonly property int sourceCount: visible ? study.sources.filter(row => row.selected).length : 0
    property var action: ({})
    property var values: ({})
    property string error: ""
    readonly property bool complete: (action.fields || []).every(field =>
        !field.required || (field.type === "boolean" ? !!values[field.id] : !!String(values[field.id] || "").trim()))
    function tr(zh, en) { return backend.language === "en" ? en : zh }
    function begin(item) {
        const defaults = {}
        for (const field of item.fields) defaults[field.id] = field.default
        values = defaults
        action = item
        error = ""
        scroll.contentY = 0
        open()
    }
    function update(key, value) {
        if (values[key] === value) return
        const next = Object.assign({}, values)
        next[key] = value
        values = next
        error = ""
    }
    function execute() {
        if (building || !complete) return
        const ok = study.generate("custom:" + action.id, {values, instanceId, revision})
        if (ok) close()
        else error = tr("未能执行，请检查模型、参考资料和输入内容。", "Could not start. Check your model, references and inputs.")
    }
    onInstanceIdChanged: if (visible) close()
    onRevisionChanged: if (visible) close()
    Connections {
        target: backend
        function onViewChanged() { if (card.visible) card.close() }
    }
    onClosed: action = ({})
    parent: Overlay.overlay
    modal: true; focus: true; padding: 22
    anchors.centerIn: parent
    width: Math.min(530, parent.width - 40)
    height: Math.min(form.implicitHeight + header.implicitHeight + footer.implicitHeight + 82, parent.height - 52)
    background: Rectangle { color: Theme.surface; border.color: Theme.line; radius: 14 }
    Overlay.modal: Rectangle { color: Qt.alpha(Theme.ink, .23) }
    contentItem: ColumnLayout {
        spacing: 16
        RowLayout {
            id: header
            Layout.fillWidth: true; spacing: 10
            Glyph {
                name: card.action.icon || ""; color: "transparent"
                Layout.preferredWidth: Theme.icon(24); Layout.preferredHeight: width
            }
            Text {
                Layout.fillWidth: true
                text: card.action.label || ""; textFormat: Text.PlainText; elide: Text.ElideRight
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(17); font.weight: Font.DemiBold
            }
            Text {
                visible: card.building; text: card.tr("搭建预览", "Preview")
                color: Theme.accent; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            ActionButton {
                objectName: "closeCoworkAction"
                glyph: "x"; quiet: true; implicitWidth: 30; implicitHeight: 30
                Accessible.name: card.tr("关闭", "Close")
                onClicked: card.close()
            }
        }
        Flickable {
            id: scroll
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; contentHeight: form.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            ColumnLayout {
                id: form
                width: scroll.width - 8
                spacing: 14
                Text {
                    visible: !!text; Layout.fillWidth: true
                    text: card.action.description || ""; textFormat: Text.PlainText
                    color: Theme.muted; wrapMode: Text.Wrap; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                }
                Repeater {
                    model: card.action.fields || []
                    delegate: ColumnLayout {
                        id: row
                        required property var modelData
                        readonly property var field: modelData
                        Layout.fillWidth: true; spacing: 7
                        Text {
                            visible: row.field.type !== "boolean"; Layout.fillWidth: true
                            text: row.field.label + (row.field.required ? " *" : ""); textFormat: Text.PlainText
                            color: Theme.ink; wrapMode: Text.Wrap; font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(13); font.weight: Font.Medium
                        }
                        Loader {
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            sourceComponent: row.field.type === "boolean" ? toggle : row.field.type === "select" ? choice
                                           : row.field.type === "textarea" ? area : line
                        }
                        Component {
                            id: line
                            InputField {
                                objectName: "coworkField_" + row.field.id
                                text: row.field.default; placeholderText: row.field.placeholder
                                Accessible.name: row.field.label
                                maximumLength: 500
                                onTextEdited: card.update(row.field.id, text)
                            }
                        }
                        Component {
                            id: area
                            ScrollView {
                                implicitHeight: Theme.control(94)
                                clip: true
                                background: Rectangle { radius: 8; color: Theme.surface; border.color: notes.activeFocus ? Theme.accent : Theme.line }
                                TextArea {
                                    id: notes
                                    objectName: "coworkField_" + row.field.id
                                    placeholderText: row.field.placeholder; placeholderTextColor: Theme.muted
                                    text: row.field.default; textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                                    Accessible.name: row.field.label; selectByMouse: true; padding: 11
                                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                                    color: Theme.ink; background: null
                                    onTextChanged: if (card.visible) card.update(row.field.id, text)
                                }
                            }
                        }
                        Component {
                            id: toggle
                            CheckBox {
                                objectName: "coworkField_" + row.field.id
                                text: row.field.label + (row.field.required ? " *" : "")
                                palette.windowText: Theme.ink; palette.highlight: Theme.accent
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                                checked: row.field.default
                                onToggled: card.update(row.field.id, checked)
                                contentItem: Text {
                                    leftPadding: parent.indicator.width + 8
                                    text: parent.text; textFormat: Text.PlainText; color: Theme.ink
                                    font: parent.font; wrapMode: Text.Wrap; verticalAlignment: Text.AlignVCenter
                                }
                            }
                        }
                        Component {
                            id: choice
                            ComboBox {
                                objectName: "coworkField_" + row.field.id
                                model: row.field.options; currentIndex: row.field.options.indexOf(row.field.default)
                                Accessible.name: row.field.label
                                implicitHeight: Theme.control(40)
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                                palette.buttonText: Theme.ink; palette.windowText: Theme.ink; palette.window: Theme.surface
                                background: Rectangle { radius: 8; color: Theme.surface; border.color: parent.activeFocus ? Theme.accent : Theme.line }
                                onActivated: card.update(row.field.id, currentText)
                            }
                        }
                    }
                }
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: info.implicitHeight + 22
                    color: Theme.bg; radius: 8; border.color: Theme.line
                    ColumnLayout {
                        id: info
                        x: 12; y: 11; width: parent.width - 24; spacing: 7
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.Wrap
                            text: card.tr("已选 %1 份资料", "%1 references selected").arg(card.sourceCount) + "   ·   " +
                                  (card.action.output === "reference" ? card.tr("保存为参考资料", "Save as a reference")
                                  : card.action.output === "chat" ? card.tr("在对话中回复", "Reply in chat")
                                  : card.tr("生成 %1 产物", "Create %1").arg((card.action.output || "").toUpperCase()))
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.muted
                        }
                        Text {
                            visible: card.building || !card.action.fields?.length
                            Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                            text: card.action.prompt || ""
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                        }
                    }
                }
                Text {
                    visible: !!text; text: card.error; color: Theme.danger
                    Layout.fillWidth: true; wrapMode: Text.Wrap; font.pixelSize: Theme.font(12); font.family: Theme.fontFamily
                }
            }
        }
        RowLayout {
            id: footer
            Layout.fillWidth: true
            Text {
                visible: card.building || !card.complete
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: card.building ? card.tr("关闭搭建模式后可执行", "Turn off builder mode to run") : card.tr("请填写必填项", "Complete required fields")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                text: card.building ? card.tr("关闭预览", "Close preview") : card.tr("取消", "Cancel")
                quiet: true; onClicked: card.close()
            }
            ActionButton {
                objectName: "runCoworkAction"
                text: card.tr("执行", "Run"); primary: true
                visible: !card.building
                enabled: card.complete && !backend.busy && !card.study.generating && !card.study.importing && !card.study.refreshing
                onClicked: card.execute()
            }
        }
    }
}
