import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

Item {
    id: root
    objectName: "workbenchPage"
    readonly property var service: backend.workbenches
    readonly property bool english: backend.language === "en"
    readonly property string title: selected?.name || tr("全部工作台", "All workbenches")
    readonly property int inset: width < 660 ? 16 : 36
    property var selected: null
    function tr(zh, en) { return english ? en : zh }
    function back() {
        if (widgetPicker.opened) { widgetPicker.dismiss(); return }
        if (selected) {
            panel.source = ""
            selected = null
            input.clear()
        } else root.Window.window.page = "chat"
    }
    function enter(row) {
        if (!row) return
        selected = row
        widgetPicker.reset(row)
        panel.setSource(row.url || Qt.resolvedUrl("WorkbenchBuilder.qml"), {sdk: sdkBridge})
    }
    Connections {
        target: root.service
        function onChanged() {
            if (root.selected && !root.service.rows.some(row => row.id === root.selected.id && row.url === root.selected.url))
                root.back()
        }
    }
    function submit() {
        if (!input.inputMethodComposing && input.text.trim()) sdkBridge.send(input.text)
    }
    QtObject {
        id: sdkBridge
        readonly property int apiVersion: 1
        readonly property string name: root.title
        readonly property string language: backend.language
        readonly property color background: Theme.bg
        readonly property color ink: Theme.ink
        readonly property color muted: Theme.muted
        readonly property color accent: Theme.accent
        readonly property color surface: Theme.surface
        readonly property color line: Theme.line
        readonly property bool dark: Theme.dark
        readonly property string fontFamily: Theme.fontFamily
        readonly property var widgets: widgetPicker.selected
        function run(action) { return !!root.selected && root.service.launch(root.selected.id, action, "", widgets, widgetPicker.panel) }
        function send(message) { return !!root.selected && root.service.launch(root.selected.id, "", message, widgets, widgetPicker.panel) }
    }
    FileDialog {
        id: picker
        title: root.tr("选择工作台目录中的 workbench.json", "Select workbench.json")
        nameFilters: ["Workbench (workbench.json)"]
        onAccepted: root.service.importFile(selectedFile.toString())
    }
    ColumnLayout {
        visible: !root.selected
        anchors.fill: parent; anchors.margins: root.inset; anchors.topMargin: 20; anchors.bottomMargin: 0
        spacing: 22
        RowLayout {
            spacing: 9; Layout.fillWidth: true
            Text {
                visible: root.width > 620
                text: root.tr("工作台", "Workbenches"); font.family: Theme.fontFamily; font.pixelSize: Theme.font(21)
                color: Theme.ink; font.weight: Font.DemiBold
            }
            Item { Layout.fillWidth: true; visible: root.width > 620 }
            TextField {
                id: query
                objectName: "workbenchSearch"
                Layout.preferredWidth: 208; Layout.fillWidth: root.width <= 620; Layout.minimumWidth: 40
                Layout.preferredHeight: addButton.height
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.ink
                placeholderText: root.tr("搜索工作台", "Search workbenches"); placeholderTextColor: Theme.muted
                leftPadding: 32; selectByMouse: true
                background: Rectangle { radius: Theme.controlRadius; border.color: query.activeFocus ? Theme.accent : Theme.line; color: Theme.surface }
                Glyph { x: 10; anchors.verticalCenter: parent.verticalCenter; name: "search"; width: 15; height: 15 }
            }
            ActionButton {
                glyph: "download"; text: root.tr("导入", "Import"); enabled: !root.service.busy
                objectName: "workbenchImport"; onClicked: picker.open()
            }
            ActionButton {
                id: addButton; objectName: "workbenchCreate"
                primary: true; glyph: "plus"; text: root.tr("创建", "Create")
                onClicked: root.enter(root.service.rows[0])
            }
        }
        Flickable {
            id: gallery
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; contentWidth: width; contentHeight: content.height + 20; boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            Column {
                id: content
                width: gallery.width; spacing: 24
                WorkbenchBanner { width: parent.width }
                Text {
                    text: query.text.trim() ? root.tr("搜索结果", "Search results") : root.tr("推荐", "Recommended")
                    font.family: Theme.fontFamily; color: Theme.ink; font.pixelSize: Theme.font(15); font.weight: Font.DemiBold
                }
                Grid {
                    id: cards
                    width: parent.width; columns: Math.max(1, Math.min(3, Math.floor((width + 18) / 330)))
                    columnSpacing: 18; rowSpacing: 14
                    Repeater {
                        id: results
                        model: root.service.rows.filter(row => (row.name + " " + row.description + " " + row.id)
                            .toLowerCase().includes(query.text.trim().toLowerCase()))
                        delegate: AbstractButton {
                            id: card
                            required property var modelData
                            objectName: "workbenchCard_" + modelData.id
                            width: (cards.width + 18) / cards.columns - 18
                            height: Math.max(100, info.implicitHeight + 32); hoverEnabled: true
                            Accessible.name: modelData.name; onClicked: root.enter(modelData)
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle {
                                radius: 14; color: card.hovered ? Theme.hover : Theme.surface; border.color: Theme.line
                            }
                            contentItem: RowLayout {
                                spacing: 12
                                Rectangle {
                                    Layout.leftMargin: 14; width: 44; height: width; radius: 12
                                    color: Theme.accentBg
                                    WorkbenchMark { visible: card.modelData.id === "builder"; width: 23; height: width; anchors.centerIn: parent }
                                    Glyph { visible: card.modelData.id !== "builder"; name: "layers"; color: Theme.accent; anchors.centerIn: parent }
                                }
                                ColumnLayout {
                                    id: info
                                    Layout.fillWidth: true; spacing: 6
                                    Text {
                                        Layout.fillWidth: true; text: card.modelData.name; textFormat: Text.PlainText
                                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold; elide: Text.ElideRight
                                    }
                                    Text {
                                        Layout.fillWidth: true; text: card.modelData.description; textFormat: Text.PlainText
                                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); wrapMode: Text.Wrap
                                        maximumLineCount: 2; elide: Text.ElideRight
                                    }
                                }
                                Rectangle {
                                    Layout.rightMargin: 14; width: useLabel.implicitWidth + 22; height: 30; radius: 8
                                    color: card.hovered ? Theme.accentBg : Theme.surface; border.color: Theme.line
                                    Text {
                                        id: useLabel; anchors.centerIn: parent; color: card.hovered ? Theme.accent : Theme.ink
                                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); text: root.tr("使用", "Open")
                                    }
                                }
                            }
                        }
                    }
                }
                Text {
                    visible: results.count === 0; text: root.tr("没有找到匹配的工作台", "No matching workbenches")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                }
            }
        }
    }
    ColumnLayout {
        visible: !!root.selected
        anchors.fill: parent; anchors.topMargin: 10; anchors.bottomMargin: 24; spacing: 10
        RowLayout {
            Layout.leftMargin: 16; Layout.rightMargin: 16
            ActionButton {
                objectName: "workbenchBack"; quiet: true; glyph: "chevron-left"
                text: root.tr("全部工作台", "All workbenches"); onClicked: root.back()
            }
            Item { Layout.fillWidth: true }
            WorkbenchWidgets { id: widgetPicker }
            ActionButton {
                visible: !backend.modelSelection.model && !backend.modelGroupSelected
                text: root.tr("配置模型", "Set up model"); onClicked: root.Window.window.settings(0)
            }
        }
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            Loader { id: panel; objectName: "workbenchPanel"; anchors.fill: parent; asynchronous: true }
            BusyIndicator { anchors.centerIn: parent; running: panel.status === Loader.Loading }
            Text {
                visible: panel.status === Loader.Error; anchors.centerIn: parent
                text: root.tr("页面加载失败，请检查 Main.qml 后重新导入。", "Check Main.qml and import the workbench again.")
                color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14)
            }
        }
        Rectangle {
            Layout.alignment: Qt.AlignHCenter; Layout.preferredWidth: Math.min(820, root.width - 2 * root.inset)
            Layout.preferredHeight: Math.min(170, Math.max(92, input.contentHeight + 66))
            color: Theme.surface; border.color: input.activeFocus ? Theme.accent : Theme.line; radius: 17
            ScrollView {
                anchors.fill: parent; anchors.margins: 11; anchors.bottomMargin: 50
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                TextArea {
                    id: input; objectName: "workbenchInput"
                    placeholderText: root.selected?.id === "builder" ? root.tr("描述你想搭建的工作台或协同办公场景…", "Describe a workbench or Cowork scenario…")
                        : root.tr("发送消息，开始新会话…", "Start a new chat…")
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); color: Theme.ink; placeholderTextColor: Theme.muted
                    wrapMode: TextEdit.Wrap; selectByMouse: true; background: null
                    Keys.onReturnPressed: event => {
                        event.accepted = !(event.modifiers & Qt.ShiftModifier) && !input.inputMethodComposing
                        if (event.accepted) root.submit()
                    }
                    Keys.onEnterPressed: event => {
                        event.accepted = !(event.modifiers & Qt.ShiftModifier) && !input.inputMethodComposing
                        if (event.accepted) root.submit()
                    }
                }
            }
            Row {
                anchors.left: parent.left; anchors.leftMargin: 16; anchors.verticalCenter: sendBtn.verticalCenter; spacing: 7
                Glyph { name: "folder"; width: 15; height: width; anchors.verticalCenter: parent.verticalCenter }
                Text {
                    text: "workbenches/" + (root.selected?.id || ""); color: Theme.muted
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
            }
            ActionButton {
                id: sendBtn; objectName: "workbenchSend"; primary: true; glyph: "arrow-up"
                anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 10
                width: 34; height: 34
                Accessible.name: root.tr("发送", "Send"); enabled: !!input.text.trim(); onClicked: root.submit()
            }
        }
    }
}
