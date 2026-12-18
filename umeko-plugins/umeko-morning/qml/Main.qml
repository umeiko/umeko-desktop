pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    objectName: "morningWidget"
    required property var sdk
    readonly property var c: sdk.colors
    readonly property bool zh: sdk.language.startsWith("zh")
    readonly property color ember: c.dark ? "#ffc78d" : "#934019"
    readonly property color paper: c.dark ? "#322820" : "#fff4e6"
    property var state: ({})
    readonly property var issue: state.edition || ({})
    readonly property var dates: state.dates || []
    readonly property bool busy: !!state.busy || pending !== ""
    property string pending: ""
    property string action: ""
    property string error: ""
    property bool editing: false
    property bool showAll: false
    property bool again: false
    property string appended: ""
    Timer { id: resetAppended; interval: 2500; onTriggered: root.appended = "" }
    color: c.surface
    clip: true

    function t(cn, en) { return zh ? cn : en }
    function call(method, args) {
        if (pending || !sdk.active) return
        action = method
        pending = sdk.call(method, args || {})
        if (!pending) error = t("暂时无法连接早报服务", "Morning is unavailable")
    }
    function edit() {
        const cfg = state.config
        sources.text = cfg.subscriptions.join("\n")
        autoRun.checked = cfg.automatic
        weekdays.checked = cfg.weekdays
        notify.checked = cfg.notify
        todos.checked = cfg.todos
        clock.text = cfg.time
        editing = true
        scroll.contentY = 0
    }
    function lines() { return sources.text.split("\n").map(s => s.trim()).filter(s => s.length) }
    function toggle(name) {
        const values = lines()
        sources.text = (values.includes(name) ? values.filter(s => s !== name) : values.concat([name])).join("\n")
    }
    function save() {
        call("save", Object.assign({}, state.config, {automatic:autoRun.checked, weekdays:weekdays.checked, time:clock.text.trim(),
                      notify:notify.checked, todos:todos.checked, subscriptions:lines()}))
    }
    Component.onCompleted: call("read")
    Connections {
        target: root.sdk
        function onActiveChanged() { if (root.sdk.active && !root.editing) root.call("read") }
        function onEvent(topic, data) {
            if (topic !== "morning.changed") return
            if (root.pending) root.again = true
            else root.call("read")
        }
        function onResponse(id, response) {
            if (id !== root.pending) return
            root.pending = ""
            if (!response.ok) { root.error = response.error; return }
            if (root.action === "research") {
                root.appended = response.result.url
                resetAppended.restart()
                if (root.again) { root.again = false; root.call("read") }
                return
            }
            root.state = response.result
            root.error = root.state.error || ""
            if (root.action === "save") {
                root.editing = false
                scroll.contentY = 0
                root.call("generate")
            } else if (root.again) {
                root.again = false
                root.call("read")
            } else if (root.action === "read" && !root.editing) {
                root.showAll = false
                scroll.contentY = 0
            }
        }
    }

    component Copy: Text {
        color: root.c.ink
        textFormat: Text.PlainText
        font.pixelSize: Math.round(14 * root.sdk.scale)
        wrapMode: Text.Wrap
        lineHeight: 1.16
    }
    component Hint: Copy {
        color: root.c.muted
        font.pixelSize: Math.round(12 * root.sdk.scale)
    }
    component Heading: Copy {
        font.pixelSize: Math.round(17 * root.sdk.scale)
        font.weight: Font.DemiBold
    }
    component MorningButton: Button {
        id: control
        property bool primary: false
        property bool chosen: false
        implicitWidth: label.implicitWidth + 22
        implicitHeight: Math.max(32, label.implicitHeight + 12)
        opacity: enabled ? 1 : 0.55
        hoverEnabled: true
        contentItem: Text {
            id: label
            text: control.text
            font.pixelSize: Math.round(13 * root.sdk.scale)
            font.weight: Font.Medium
            textFormat: Text.PlainText
            color: control.primary ? (root.c.dark ? "#28180e" : "white") : control.chosen ? root.ember : root.c.ink
            verticalAlignment: Text.AlignVCenter
            horizontalAlignment: Text.AlignHCenter
        }
        background: Rectangle {
            radius: 7
            color: control.primary ? root.ember : control.chosen ? root.paper : control.hovered ? root.c.hover : root.c.surface
            border.color: control.visualFocus ? root.c.accent : control.primary || control.chosen ? root.ember : root.c.line
            border.width: control.visualFocus ? 2 : 1
            opacity: control.down ? 0.7 : 1
        }
    }
    component Rule: Rectangle { width: parent.width; height: 1; color: root.c.line }
    component Option: CheckBox {
        id: opt
        padding: 0
        spacing: 8
        contentItem: Copy {
            leftPadding: opt.indicator.width + opt.spacing
            text: opt.text
            verticalAlignment: Text.AlignVCenter
        }
    }

    Flickable {
        id: scroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: body.height + 48
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}
        Column {
            id: body
            x: root.width > 440 ? 24 : 15
            width: Math.max(1, scroll.width - x * 2)
            y: 18
            spacing: 16
            Rectangle {
                width: parent.width
                height: mast.height + 36
                color: root.paper
                radius: 12
                clip: true
                Canvas {
                    anchors.fill: parent
                    property bool dark: root.c.dark
                    onDarkChanged: requestPaint()
                    onWidthChanged: requestPaint()
                    onHeightChanged: requestPaint()
                    onPaint: {
                        const p = getContext("2d")
                        p.clearRect(0, 0, width, height)
                        const r = Math.min(width * 0.12, 52)
                        const x = width - 1.45 * r, y = height - r * .72
                        p.fillStyle = dark ? "#c77842" : "#ffb461"
                        p.beginPath(); p.arc(x, y, r, 0, Math.PI * 2); p.fill()
                        for (let i=0; i<2; i++) {
                            p.fillStyle = dark ? ["#85513b","#533a2e"][i] : ["#f5cca2","#e9ae81"][i]
                            p.beginPath()
                            p.moveTo(width * .34, height)
                            p.bezierCurveTo(width*.65, height - 2, width*.83, height-r*(1.45-i), width, height-r*(.4+i*.4))
                            p.lineTo(width,height); p.closePath(); p.fill()
                        }
                    }
                }
                Column {
                    id: mast
                    x: 17; y: 17; width: parent.width - 28
                    spacing: 6
                    Hint {
                        text: "UMEKO  /  MORNING"
                        color: root.ember
                        font.letterSpacing: 1.6
                        font.weight: Font.Bold
                    }
                    Heading {
                        text: root.editing ? root.t("订阅设置", "Subscriptions") : root.t("每日早报", "Daily brief")
                        color: root.c.dark ? "#fff2e5" : "#432919"
                        font.pixelSize: Math.round(25 * root.sdk.scale)
                    }
                    Hint {
                        width: parent.width * .72
                        color: root.ember
                        text: root.editing ? root.t("按本机时间生成", "Local time") :
                              root.issue.date ? root.issue.date + "   ·   " + root.issue.time :
                              Qt.formatDate(new Date(), "yyyy-MM-dd")
                    }
                }
            }
            Copy { visible: !!text; width: parent.width; text: root.error; color: root.c.danger }
            Column {
                width: parent.width
                visible: !root.editing
                spacing: 16
                Flow {
                    width: parent.width
                    spacing: 8
                    MorningButton {
                        objectName: "morningOpenReader"
                        text: root.t("打开独立早报  ↗", "Open reader  ↗")
                        enabled: !root.pending
                        onClicked: root.call("reader")
                    }
                    MorningButton {
                        objectName: "morningGenerate"
                        primary: true
                        enabled: !root.busy && !!root.state.config
                        text: root.state.busy ? root.t("整理中…", "Preparing…") :
                              root.dates.includes(Qt.formatDate(new Date(), "yyyy-MM-dd")) ?
                              root.t("刷新今日", "Refresh today") : root.t("生成今日早报", "Generate today")
                        onClicked: root.call("generate")
                    }
                    MorningButton {
                        objectName: "morningSettings"
                        enabled: !root.busy && !!root.state.config
                        text: root.t("订阅设置", "Subscriptions")
                        onClicked: root.edit()
                    }
                    MorningButton {
                        visible: root.dates.length > 1
                        text: root.t("往期", "Archive")
                        onClicked: history.open()
                        Menu {
                            id: history
                            Instantiator {
                                model: root.dates
                                delegate: MenuItem {
                                    required property string modelData
                                    text: modelData
                                    checkable: true
                                    checked: modelData === root.issue.date
                                    onTriggered: root.call("read",{date:modelData})
                                }
                                onObjectAdded: (i, o) => history.insertItem(i, o)
                                onObjectRemoved: (i, o) => history.removeItem(o)
                            }
                        }
                    }
                }
                Hint {
                    width: parent.width
                    text: root.t("在独立早报中设置 AI 精选、人格点评和昨日回顾。", "Open the reader to configure AI picks, companion notes and yesterday's work.")
                }
                Hint {
                    width: parent.width
                    visible: !!root.state.config && root.state.config.automatic
                    text: visible ? (root.state.config.weekdays ? root.t("工作日 ", "Weekdays ") : root.t("每天 ", "Daily "))
                                    + root.state.config.time + root.t(" 自动生成", " · Scheduled") : ""
                }
                Column {
                    visible: !root.issue.date && !root.busy
                    width: parent.width
                    spacing: 12
                    Heading { text: root.t("早安，今天想关注什么？", "What would you like to follow?"); width: parent.width }
                    Copy {
                        width: parent.width
                        text: root.t("每天醒来，世界发生了什么，你关心的事有了什么进展，今天有什么值得做的。Umeko 都替你整理好了。",
                                     "Wake up to what's happening, what's changed for you, and what's worth doing today. Umeko has it ready.")
                    }
                    Hint {
                        width: parent.width
                        text: root.t("先生成一份本机待办，或在订阅设置里加入感兴趣的话题。", "Start with local to-dos or add topics in Subscriptions.")
                    }
                }
                Column {
                    width: parent.width
                    spacing: 12
                    visible: !!root.issue.hasTodos
                    RowLayout {
                        width: parent.width
                        Heading { text: root.t("今日要事", "On your list"); Layout.fillWidth: true }
                        MorningButton { text: root.t("管理待办", "To-dos"); onClicked: root.call("reminders") }
                    }
                    Hint {
                        visible: !(root.issue.todos || []).length
                        text: root.t("今天没有待处理的事项。", "You're all caught up.")
                    }
                    Repeater {
                        model: (root.issue.todos || []).slice(0, root.showAll ? 50 : 5)
                        delegate: RowLayout {
                            id: todo
                            required property var modelData
                            width: parent.width
                            spacing: 10
                            Copy {
                                Layout.preferredWidth: 65 * root.sdk.scale
                                color: todo.modelData.overdue ? root.c.danger : root.ember
                                text: todo.modelData.overdue ? root.t("已逾期", "Overdue") : todo.modelData.due || root.t("待办", "To-do")
                            }
                            Copy { Layout.fillWidth: true; text: todo.modelData.title }
                        }
                    }
                    MorningButton {
                        visible: (root.issue.todos || []).length > 5
                        text: root.showAll ? root.t("收起", "Less") : root.t("展开待办", "More to-dos")
                        onClicked: root.showAll = !root.showAll
                    }
                }
                Rule { visible: !!root.issue.date }
                Column {
                    width: parent.width
                    visible: !!root.issue.date
                    spacing: 12
                    Heading { text: root.t("过去 24 小时", "The past 24 hours") }
                    Hint {
                        width: parent.width
                        visible: !!(root.issue.failed || []).length
                        color: root.c.danger
                        text: root.t("未能更新以下订阅，已保留今日已有条目。", "Update failed. Any earlier items from today are retained.") +
                              "\n" + (root.issue.failed || []).map(s => s.split("?")[0]).join(" · ")
                    }
                    Hint {
                        width: parent.width
                        visible: !(root.issue.news || []).length
                        text: !root.issue.sourceCount ? root.t("在订阅设置中添加关键词或 RSS，即可查看资讯。", "Add topics or feeds in Subscriptions to see news.") :
                              root.t("暂无可显示的新资讯。", "No new articles to display.")
                    }
                    Repeater {
                        model: root.issue.news || []
                        delegate: Column {
                            id: story
                            required property var modelData
                            required property int index
                            width: parent.width
                            spacing: 7
                            Rule { visible: story.index > 0 }
                            RowLayout {
                                width: parent.width
                                Hint {
                                    Layout.fillWidth: true
                                    color: root.ember
                                    text: story.modelData.source + "   ·   " +
                                          Qt.formatDateTime(new Date(story.modelData.published), "MM-dd HH:mm")
                                }
                                Hint {
                                    id: research
                                    objectName: "morningResearch" + story.index
                                    enabled: !root.busy && root.appended !== story.modelData.url
                                    color: root.c.accent
                                    wrapMode: Text.NoWrap
                                    topPadding: 4
                                    bottomPadding: 4
                                    activeFocusOnTab: true
                                    font.underline: researchHover.hovered || activeFocus
                                    text: root.appended === story.modelData.url ? root.t("已加入草稿", "In draft") : root.t("深入了解", "Research")
                                    signal clicked()
                                    Accessible.role: Accessible.Button
                                    Accessible.onPressAction: clicked()
                                    HoverHandler { id: researchHover; cursorShape: Qt.PointingHandCursor }
                                    TapHandler { onTapped: research.clicked() }
                                    Keys.onReturnPressed: clicked()
                                    Keys.onSpacePressed: clicked()
                                    ToolTip.visible: researchHover.hovered
                                    ToolTip.text: root.t("追加到当前聊天草稿，不会自动发送", "Add to the current draft without sending")
                                    onClicked: root.call("research", {date:root.issue.date, url:story.modelData.url, token:root.sdk.session.token})
                                }
                            }
                            Copy {
                                width: parent.width
                                font.weight: Font.DemiBold
                                font.pixelSize: Math.round(16 * root.sdk.scale)
                                text: story.modelData.title + "  ↗"
                                font.underline: hover.hovered || activeFocus
                                activeFocusOnTab: true
                                function open() {
                                    if (/^https?:\/\//i.test(story.modelData.url)) Qt.openUrlExternally(story.modelData.url)
                                }
                                HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
                                TapHandler { onTapped: parent.open() }
                                Keys.onReturnPressed: open()
                            }
                            Copy { visible: !!text; width: parent.width; color: root.c.muted; text: story.modelData.summary }
                        }
                    }
                }
            }
            Column {
                visible: root.editing
                width: parent.width
                spacing: 14
                Heading { text: root.t("我的关注", "My topics") }
                Flow {
                    width: parent.width
                    spacing: 6
                    Repeater {
                        model: root.state.presets || []
                        delegate: MorningButton {
                            required property string modelData
                            chosen: root.lines().includes(modelData)
                            text: (chosen ? "− " : "+ ") + modelData
                            onClicked: root.toggle(modelData)
                        }
                    }
                }
                TextArea {
                    id: sources
                    objectName: "morningSources"
                    width: parent.width
                    implicitHeight: Math.max(92, contentHeight + 22)
                    padding: 10
                    textFormat: TextEdit.PlainText
                    color: root.c.ink
                    placeholderTextColor: root.c.muted
                    wrapMode: TextEdit.Wrap
                    font.pixelSize: 14 * root.sdk.scale
                    placeholderText: root.t("关键词或 HTTPS 订阅地址，每行一项", "One topic or HTTPS feed URL per line")
                    background: Rectangle { radius: 7; color: root.c.bg; border.color: sources.activeFocus ? root.c.accent : root.c.line }
                }
                Hint {
                    width: parent.width
                    text: root.t("最多 8 项。关键词会发送至 Google 新闻，RSS / Atom 直接访问订阅站点。待办只保存在本机。", "Up to 8 sources. Topics go to Google News. RSS / Atom connects directly to the site. To-dos stay local.")
                }
                Option { id: todos; text: root.t("包含本机待办", "Include local to-dos") }
                Rule {}
                RowLayout {
                    width: parent.width
                    Option { id: autoRun; text: root.t("定时生成", "Schedule"); Layout.fillWidth: true }
                    TextField {
                        id: clock
                        objectName: "morningTime"
                        maximumLength: 5
                        enabled: autoRun.checked
                        color: root.c.ink
                        opacity: enabled ? 1 : 0.55
                        Layout.preferredWidth: 82 * root.sdk.scale
                        horizontalAlignment: TextInput.AlignHCenter
                        font.pixelSize: 14 * root.sdk.scale
                        background: Rectangle { radius: 6; color: root.c.bg; border.color: clock.activeFocus ? root.c.accent : root.c.line }
                    }
                }
                Option { id: weekdays; visible: autoRun.checked; text: root.t("仅周一至周五", "Monday to Friday only") }
                Option { id: notify; visible: autoRun.checked; text: root.t("生成后提醒我", "Notify me when ready") }
                Hint {
                    visible: autoRun.checked; width: parent.width
                    text: root.t("当天错过时间，启动后补一份。已有早报时不重复生成。", "Catches up on launch the same day, unless today's edition exists.")
                }
                Flow {
                    width: parent.width
                    spacing: 8
                    MorningButton {
                        objectName: "morningSave"
                        text: root.t("保存并生成", "Save & generate")
                        primary: true
                        enabled: !root.busy
                        onClicked: root.save()
                    }
                    MorningButton {
                        text: root.t("取消", "Cancel")
                        onClicked: { root.editing = false; root.error = ""; scroll.contentY = 0 }
                    }
                }
            }
        }
    }
}
