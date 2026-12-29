import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: editor
    objectName: "workbenchCustomize"
    required property var colors
    property var board: null
    property var tasks: []
    property int current: -1
    property string style: "builder"
    property bool assisted: false
    property bool resetting: false
    property bool selecting: false
    readonly property bool english: backend.language === "en"
    signal request(var row, string text)
    function tr(zh, en) { return english ? en : zh }
    function edit(row) {
        board = row
        assisted = false
        resetting = false
        requestText.clear()
        titleField.text = row?.name || ""
        summary.text = row?.description || ""
        style = row?.style || "builder"
        tasks = row?.tasks.slice() || []
        if (tasks.length) select(0)
        else add()
        scroll.contentY = 0
        open()
    }
    function select(index) {
        selecting = true
        current = index
        const task = tasks[index]
        taskName.text = task.name
        summaryTask.text = task.description
        prompt.text = task.prompt
        selecting = false
    }
    function revise() {
        if (selecting || current < 0 || current >= tasks.length) return
        const next = tasks.slice()
        next[current] = Object.assign({}, tasks[current], {name: taskName.text, description: summaryTask.text, prompt: prompt.text})
        tasks = next
    }
    function add() {
        tasks = tasks.concat([{id: "", icon: "spark", name: "", description: "", prompt: ""}])
        select(tasks.length - 1)
        taskName.forceActiveFocus()
    }
    function move(offset) {
        const next = tasks.slice()
        const entry = next.splice(current, 1)[0]
        if (offset) next.splice(current + offset, 0, entry)
        const index = Math.min(current + offset, next.length - 1)
        tasks = next
        select(index)
    }
    function save() {
        if (assisted) {
            request(board, requestText.text)
            return
        }
        if (backend.workbenches.saveCard(board?.key || "", {name: titleField.text.trim(),
                description: summary.text.trim(), style: style, tasks: tasks})) close()
    }
    parent: Overlay.overlay
    modal: true; dim: true; focus: true; padding: 24
    closePolicy: Popup.CloseOnEscape
    width: Math.min(parent.width - 36, 842)
    height: Math.min(parent.height - 38, assisted ? 396 : 665)
    anchors.centerIn: parent
    Overlay.modal: Rectangle { color: "#600f182d" }
    background: Rectangle { color: Theme.surface; radius: 18; border.color: Theme.line }
    contentItem: ColumnLayout {
        spacing: 14
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true; color: Theme.ink; font.family: Theme.fontFamily
                font.pixelSize: Theme.font(19); font.weight: Font.DemiBold
                text: editor.board ? editor.tr("自定义卡片", "Customize card") : editor.tr("新建卡片", "New card")
            }
            ActionButton {
                visible: !!editor.board
                objectName: "cardAsk"; glyph: editor.assisted ? "edit" : "spark"
                text: editor.assisted ? editor.tr("自己编辑", "Edit manually") : editor.tr("让 Umeko 帮我改", "Ask Umeko")
                onClicked: { editor.assisted = !editor.assisted; editor.resetting = false }
            }
        }
        ColumnLayout {
            visible: editor.assisted; Layout.fillHeight: true; Layout.fillWidth: true
            Text {
                Layout.fillWidth: true; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                wrapMode: Text.Wrap
                text: editor.tr("说说想怎么改。Umeko 会从已保存的版本开始，改好后请你确认。", "Describe the changes. Umeko will work from the saved version and ask you to review it.")
            }
            ScrollView {
                Layout.fillHeight: true; Layout.fillWidth: true
                TextArea {
                    id: requestText; objectName: "cardRequest"; padding: 12; wrapMode: TextEdit.Wrap
                    placeholderText: editor.tr("例如，换个紫色封面，把写周报放在第一位。", "Try a purple cover and put weekly updates first.")
                    font.family: Theme.fontFamily; color: Theme.ink; placeholderTextColor: Theme.muted
                    background: Rectangle { radius: 10; color: Theme.bg; border.color: Theme.line }
                }
            }
        }
        RowLayout {
            visible: !editor.assisted; spacing: 22; Layout.fillHeight: true
            ColumnLayout {
                visible: editor.width >= 745
                Layout.preferredWidth: 286; Layout.maximumWidth: 286; Layout.alignment: Qt.AlignTop
                spacing: 12
                WorkbenchStarters {
                    Layout.fillWidth: true; enabled: false
                    boards: editor.opened ? [{name: titleField.text || editor.tr("新工作台", "New workbench"), key:"preview", id:"preview",
                        description: summary.text, tasks: editor.tasks, team: editor.board?.team,
                        style: editor.style, cover: editor.board?.cover}] : []
                    colors: editor.colors; search: ""; expanded: ["preview"]
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: editor.tr("在首页展开卡片，就能看到排在前面的任务。", "Expand the home card to see the first tasks.")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                }
            }
            Flickable {
                id: scroll; Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: width; contentHeight: form.implicitHeight + 4; clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}
                ColumnLayout {
                    id: form; width: scroll.width - 12; spacing: 10
                    InputField {
                        id: titleField; objectName: "cardTitle"; Layout.fillWidth: true; maximumLength: 48
                        placeholderText: editor.tr("工作台名称", "Workbench name")
                    }
                    InputField {
                        id: summary; objectName: "cardDescription"; Layout.fillWidth: true; maximumLength: 180
                        placeholderText: editor.tr("一句话介绍这个工作台", "A short introduction")
                    }
                    RowLayout {
                        spacing: 10
                        Text { text: editor.tr("卡片风格", "Style"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13) }
                        Repeater {
                            model: ["development", "office", "finance", "builder"]
                            AbstractButton {
                                required property string modelData
                                objectName: "cardStyle_" + modelData
                                implicitWidth: 46; implicitHeight: 40
                                Accessible.name: modelData
                                onClicked: editor.style = modelData
                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                background: Rectangle {
                                    radius: 9; color: Qt.alpha(editor.colors[parent.modelData], .09)
                                    border.color: editor.style === parent.modelData ? editor.colors[parent.modelData] : "transparent"
                                }
                                contentItem: Image { source: "workbench/" + parent.modelData + ".svg"; fillMode: Image.PreserveAspectFit }
                            }
                        }
                    }
                    Rectangle { Layout.fillWidth: true; Layout.topMargin: 3; height: 1; color: Theme.line }
                    RowLayout {
                        Layout.fillWidth: true
                        ComboBox {
                            id: picker
                            objectName: "cardTaskPicker"; Layout.fillWidth: true; Layout.minimumWidth: 86
                            implicitHeight: 38; leftPadding: 12; rightPadding: 30
                            background: Rectangle {
                                radius: 8; color: Theme.surface
                                border.color: picker.activeFocus || picker.hovered ? Theme.accent : Theme.line
                            }
                            contentItem: Text {
                                text: picker.displayText; color: Theme.ink; textFormat: Text.PlainText
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                                verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
                            }
                            indicator: Glyph {
                                width: 15; height: 15; name: "chevron-down"; color: Theme.muted
                                x: picker.width - width - 10; y: (picker.height - height) / 2
                            }
                            model: editor.tasks.map((t,i) => (i+1) + ". " + (t.name || editor.tr("新任务", "New task")))
                            currentIndex: editor.current; onActivated: index => editor.select(index)
                        }
                        ActionButton { glyph: "arrow-up"; quiet: true; hint: editor.tr("上移", "Move up"); enabled: editor.current > 0; onClicked: editor.move(-1) }
                        ActionButton { glyph: "arrow-down"; quiet: true; hint: editor.tr("下移", "Move down"); enabled: editor.current < editor.tasks.length-1; onClicked: editor.move(1) }
                        ActionButton { objectName: "removeCardTask"; glyph: "trash"; quiet: true; hint: editor.tr("移除任务", "Remove"); enabled: editor.tasks.length > 1; onClicked: editor.move(0) }
                        ActionButton { objectName: "addCardTask"; glyph: "plus"; hint: editor.tr("添加任务", "Add task"); enabled: editor.tasks.length < 24; onClicked: editor.add() }
                    }
                    InputField {
                        id: taskName; objectName: "cardTaskName"; Layout.fillWidth: true; maximumLength: 40
                        placeholderText: editor.tr("任务名称，如「整理笔记」", "Task name, e.g. Organize notes")
                        onTextChanged: editor.revise()
                    }
                    InputField {
                        id: summaryTask; objectName: "cardTaskDescription"; Layout.fillWidth: true; maximumLength: 160
                        placeholderText: editor.tr("简短介绍这个任务（可选）", "Short description (optional)")
                        onTextChanged: editor.revise()
                    }
                    Text {
                        text: editor.tr("点击任务时对 Umeko 说什么", "What to tell Umeko when clicked")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    }
                    ScrollView {
                        Layout.fillWidth: true; Layout.preferredHeight: 122
                        TextArea {
                            id: prompt; objectName: "cardPrompt"; wrapMode: TextEdit.Wrap; padding: 12
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                            placeholderText: editor.tr("帮我整理笔记，先问我要整理哪次会议。", "Help organize my notes. Ask which meeting first.")
                            placeholderTextColor: Theme.muted; selectByMouse: true
                            onTextChanged: editor.revise()
                            background: Rectangle { radius: 9; color: Theme.bg; border.color: prompt.activeFocus ? Theme.accent : Theme.line }
                        }
                    }
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            ActionButton {
                visible: !editor.assisted && !!editor.board?.resettable
                objectName: "resetWorkbenchCard"; quiet: true; glyph: "refresh"
                text: editor.resetting ? editor.tr("确认恢复默认", "Confirm reset") : editor.tr("恢复默认", "Reset")
                onClicked: {
                    if (!editor.resetting) { editor.resetting = true; return }
                    backend.workbenches.resetCard(editor.board.id)
                    editor.close()
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton { objectName: "cancelCard"; text: editor.tr("取消", "Cancel"); quiet: true; onClicked: editor.close() }
            ActionButton {
                objectName: "saveCard"; primary: true
                text: editor.assisted ? editor.tr("发给 Umeko", "Send to Umeko") : editor.tr("保存卡片", "Save card")
                enabled: !backend.workbenches.busy && (editor.assisted ? !!requestText.text.trim()
                    : !!titleField.text.trim() && editor.tasks.length > 0
                    && editor.tasks.every(t => !!t.name.trim() && !!t.prompt.trim() && t.prompt.length <= 8000))
                onClicked: editor.save()
            }
        }
    }
}
