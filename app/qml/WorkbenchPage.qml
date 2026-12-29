import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

Item {
    id: root
    objectName: "workbenchPage"
    readonly property var service: backend.workbenches
    readonly property bool english: backend.language === "en"
    readonly property var colors: Theme.dark ? ({development:"#89b3ff", office:"#4fd7bd", finance:"#ffae79", builder:"#bca3ff"})
                                            : ({development:"#275fe0", office:"#00836e", finance:"#c0501d", builder:"#7452cc"})
    readonly property string title: selected?.name || tr("全部工作台", "All workbenches")
    readonly property int inset: width < 660 ? 16 : 36
    property string currentKey: ""
    readonly property var selected: currentKey ? service.cards.find(row => row.key === currentKey) : null
    readonly property bool home: !selected
    readonly property string search: query.text.trim().toLowerCase()
    function tr(zh, en) { return english ? en : zh }
    function back() {
        if (setup.opened) { setup.close(); return }
        if (editor.opened) { editor.close(); return }
        if (!home) {
            panel.source = ""
            currentKey = ""
            input.clear()
        } else root.Window.window.page = "chat"
    }
    function enter(row) {
        currentKey = row.key
        if (row.url) panel.setSource(row.url, {sdk: sdkBridge})
    }
    function ready() {
        if (backend.modelSelection.model || backend.modelGroupSelected) return true
        setup.open()
        return false
    }
    function start(row, action, text) {
        if (!row || !ready()) return false
        if (!row.url) return service.startTask(row.id, action, text || "")
        const widgets = service.enabledWidgets(row.id)
        return service.launch(row.id, action, text || "", widgets, widgets.includes(row.openWidget) ? row.openWidget : "")
    }
    Connections {
        target: root.service
        function onChanged() {
            if (panel.source.toString() && (!root.selected || root.selected.url !== panel.source.toString())) {
                panel.source = ""
                root.currentKey = ""
                input.clear()
            }
        }
    }
    function submit() {
        if (!input.inputMethodComposing && input.text.trim()) start(selected, "", input.text)
    }
    WorkbenchCustomize {
        id: editor; colors: root.colors
        onRequest: (row, text) => {
            editor.close()
            if (root.ready()) root.service.customize(row.key, text)
        }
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
        readonly property var widgets: root.selected ? root.service.enabledWidgets(root.selected.id) : []
        function launch(action, message) {
            return !!root.selected?.url && root.start(root.selected, action, message)
        }
        function run(action) { return launch(action, "") }
        function send(message) { return launch("", message) }
    }
    Popup {
        id: setup
        anchors.centerIn: parent; modal: true; focus: true
        width: Math.min(394, root.width - 32); padding: 22
        background: Rectangle { radius: 18; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 16
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: root.tr("第一次使用？先完成设置，再回来就能开始了。", "Finish setting up Umeko, then come back to start.")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(15)
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                ActionButton { text: root.tr("稍后", "Later"); quiet: true; onClicked: setup.close() }
                ActionButton {
                    primary: true; text: root.tr("去设置", "Set up")
                    onClicked: { setup.close(); root.Window.window.settings(0) }
                }
            }
        }
    }
    FileDialog {
        id: picker
        title: root.tr("选择工作台目录中的 workbench.json", "Select workbench.json")
        nameFilters: ["Workbench (workbench.json)"]
        onAccepted: root.service.importFile(selectedFile.toString())
    }
    ColumnLayout {
        visible: root.home
        anchors.fill: parent; anchors.margins: root.inset; anchors.topMargin: 12; anchors.bottomMargin: 0
        spacing: 16
        RowLayout {
            spacing: 9; Layout.fillWidth: true
            Item { Layout.fillWidth: true; visible: root.width > 620 }
            TextField {
                id: query
                objectName: "workbenchSearch"
                selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                Layout.preferredWidth: 208; Layout.fillWidth: root.width <= 620; Layout.minimumWidth: 40
                Layout.preferredHeight: addButton.height
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.ink
                placeholderText: root.tr("搜索任务或工作台", "Search tasks or workbenches"); placeholderTextColor: Theme.muted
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
                onClicked: root.enter(root.service.cards.find(row => row.key === "card:builder"))
            }
        }
        Flickable {
            id: gallery
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; contentWidth: width; contentHeight: content.height + 20; boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar {}
            Column {
                id: content
                width: gallery.width; spacing: 10
                WorkbenchBanner { visible: !root.search; width: parent.width }
                RowLayout {
                    width: parent.width; visible: !root.search
                    height: 56
                    Text {
                        Layout.fillWidth: true
                        text: root.tr("全部工作台", "All workbenches")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(15); font.weight: Font.DemiBold
                    }
                    ActionButton {
                        objectName: "workbenchFoldAll"; quiet: true
                        glyph: starters.allFolded ? "chevron-down" : "chevron-up"
                        text: hint
                        hint: starters.allFolded ? root.tr("展开常用任务", "Show shortcuts") : root.tr("收起常用任务", "Hide shortcuts")
                        Accessible.name: hint
                        enabled: !root.search && starters.count > 0
                        onClicked: root.service.setExpanded(starters.allFolded ? root.service.cards.map(row => row.key) : [])
                    }
                }
                WorkbenchStarters {
                    id: starters
                    width: parent.width; boards: root.service.cards; expanded: root.service.expanded
                    colors: root.colors; search: root.search
                    visible: count > 0
                    onEnter: row => root.enter(row)
                    onRun: (row, action) => root.start(row, action, "")
                    onCustomize: row => editor.edit(row)
                    onToggle: keys => root.service.setExpanded(keys)
                }
                Text {
                    visible: !starters.count; text: root.tr("没找到匹配的任务或工作台", "No matching tasks or workbenches")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                }
            }
        }
    }
    ColumnLayout {
        visible: !root.home
        anchors.fill: parent; anchors.topMargin: 10; anchors.bottomMargin: 24; spacing: 10
        RowLayout {
            Layout.leftMargin: 16; Layout.rightMargin: 16
            ActionButton {
                objectName: "workbenchBack"; quiet: true; glyph: "chevron-left"
                text: root.tr("全部工作台", "All workbenches"); onClicked: root.back()
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                visible: root.currentKey === "card:builder"
                objectName: "newWorkbenchCard"; glyph: "plus"; text: root.tr("新建卡片", "New card")
                onClicked: editor.edit(null)
            }
            ActionButton {
                objectName: "editWorkbench"; glyph: "edit"; quiet: true; text: root.tr("自定义", "Customize")
                onClicked: editor.edit(root.selected)
            }
        }
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true; clip: true
            Loader {
                anchors.fill: parent
                active: !!root.selected && !root.selected.url
                sourceComponent: WorkbenchStarter {
                    board: root.selected
                    accent: root.colors[root.selected.style]
                    onRun: action => root.start(root.selected, action, "")
                }
            }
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
                    selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
                    placeholderText: root.selected?.placeholder || root.tr("告诉我你想做什么…", "Tell me what you’d like to do…")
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
            Text {
                anchors.left: parent.left; anchors.leftMargin: 16; anchors.verticalCenter: sendBtn.verticalCenter
                anchors.right: sendBtn.left; anchors.rightMargin: 10; elide: Text.ElideRight
                text: root.tr("不用准备材料，从一句话开始就好。", "No files needed. Start with a sentence.")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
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
