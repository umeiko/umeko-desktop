pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: root
    objectName: "morningReader"
    title: "Umeko Morning"
    transientParent: null
    color: "#080f1c"
    flags: Qt.Window
    width: Math.min(1250, Screen.desktopAvailableWidth - 48)
    height: Math.min(914, Screen.desktopAvailableHeight - 68)
    minimumWidth: 730
    minimumHeight: 540
    readonly property var manager: backend.desktopPlugins
    readonly property var service: manager.morningService
    readonly property bool needsCoworkConversation: backend.cowork.active && !backend.cowork.activeRole
    readonly property bool zh: backend.language !== "en"
    readonly property color ink: "#f3f7ff"
    readonly property color muted: "#98abc4"
    readonly property color accent: "#78ede3"
    readonly property color rule: "#223044"
    readonly property int pad: Math.max(30, Math.round(width * .052))
    readonly property int inside: width - pad * 2
    readonly property bool wide: width >= 975
    property var state: ({})
    property string notice: ""
    property int selected: 0
    property int tab: 0
    property string day: ""
    function cardArt(kind) {
        return kind === "fortune" || kind === "tarot" || kind === "draw"
              ? Qt.resolvedUrl("morning-art-" + kind + ".jpg") : ""
    }
    function resultArt(kind, key) {
        const patterns = {fortune: /^fortune-(0[1-9]|1[0-2])$/,
                          tarot: /^tarot-0[1-3]$/, draw: /^draw-0[1-4]$/}
        const pattern = patterns[kind]
        return pattern && pattern.test && typeof key === "string" && pattern.test(key)
               ? Qt.resolvedUrl("result-art/" + key + ".jpg") : cardArt(kind)
    }
    function cardTap(kind, before) {
        if (before && before.title) {
            cardDetail.artKind = kind
            cardDetail.artKey = before.artKey || ""
            cardDetail.titleText = before.title
            cardDetail.detailText = before.detail
            cardDetail.open()
            return
        }
        const reply = action("reveal", {kind:kind})
        if (reply.needsSign) prefs.edit(state.config, true)
        else if (reply.face) sync()
    }
    readonly property var issue: state.edition || ({})
    readonly property var stories: issue.news || []
    readonly property var article: stories[selected] || ({})
    readonly property var work: issue.recap || []
    readonly property var outcomes: workEvidence(work, "outcomes")
    readonly property var followUps: workEvidence(work, "followUps")
    readonly property var workPreview: followUps.length
        ? outcomes.slice(0, 2).concat(followUps.slice(0, 1)) : outcomes.slice(0, 3)
    function workEvidence(rows, kind) {
        const evidence = []
        for (const row of rows) {
            for (const statement of row[kind] || []) {
                if (!evidence.some(entry => entry.statement === statement))
                    evidence.push({id:row.id, title:row.title, time:row.time,
                                   cowork:row.cowork, statement:statement, kind:kind})
            }
        }
        return evidence
    }
    readonly property var todos: issue.todos || []
    readonly property bool ai: issue.selection === "ai"
    readonly property string date: issue.date || Qt.formatDate(new Date(), "yyyy-MM-dd")
    readonly property string newsStatus: editionStatus()
    function t(cn,en) { return zh ? cn : en }
    function editionStatus() {
        if (state.pendingDate && !day) {
            return issue.date
                ? t("今日早报尚未就绪，正在显示 " + issue.date + " 的早报。", "Today’s edition isn’t ready. Showing the edition for " + issue.date + ".")
                : t("今日早报尚未就绪，暂无可读的缓存。", "Today’s edition isn’t ready and there is no cached edition yet.")
        }
        if (issue.newsFromCache !== true) return ""
        const stamp = new Date(issue.newsAsOf || "")
        if (isNaN(stamp.getTime()))
            return t("正文来自缓存，暂未刷新。", "Showing cached news. It hasn’t refreshed yet.")
        const asOf = Qt.formatDateTime(stamp, "yyyy-MM-dd HH:mm")
        return t("正文来自缓存 · 内容截至 " + asOf, "Cached news · Content as of " + asOf)
    }
    function sync() {
        const current = service.reader("read", {date:day})
        if (current.disabled) { close(); return }
        state = current
        if (selected >= stories.length) selected = 0
    }
    function present() { day = ""; selected = 0; tab = 0; sync(); showNormal(); raise(); requestActivate() }
    function announce(text) { notice = text; messageTimer.restart() }
    function action(method,args) {
        const data = service.reader(method,args || {})
        if (data.error) announce(data.error)
        return data
    }
    function generate() {
        if (state.busy) return
        day = ""; selected = 0; tab = 0
        action("generate"); sync()
    }
    function pick(index) {
        leadEnter.restart(); selected = index; tab = 0; view.contentY = 0
    }
    function original() {
        if (/^https?:\/\//i.test(article.url)) Qt.openUrlExternally(article.url)
    }
    function research() {
        if (needsCoworkConversation) {
            hide()
            manager.pet.restoreRequested()
            return
        }
        const result = action("research",{date:issue.date,url:article.url,token:manager.session.token})
        if (result.url) { hide(); manager.pet.restoreRequested() }
    }
    function openWork(row) {
        const reply = action("resume", {date:issue.date, id:row.id})
        if (reply.opened) { hide(); manager.pet.restoreRequested() }
    }
    function prettyDate() {
        const d = new Date(date+"T12:00:00")
        return Qt.locale(zh ? "zh_CN" : "en_US").toString(d, zh ? "yyyy 年 M 月 d 日   dddd" : "dddd, MMMM d, yyyy")
    }
    Connections {
        target: root.service
        function onUpdated() { if (root.visible) root.sync() }
    }
    Timer { id: messageTimer; interval: 4200; onTriggered: root.notice = "" }
    Shortcut { sequence: "Right"; enabled: root.visible && !prefs.opened && root.stories.length > 1; onActivated: root.pick((root.selected+1)%root.stories.length) }
    Shortcut { sequence: "Left"; enabled: root.visible && !prefs.opened && root.stories.length > 1; onActivated: root.pick((root.selected+root.stories.length-1)%root.stories.length) }

    component Type: Text {
        color: root.ink
        textFormat: Text.PlainText
        font.family: Qt.platform.os === "windows" ? "Segoe UI" : "sans-serif"
        font.pixelSize: 14
        wrapMode: Text.Wrap
        renderType: Text.QtRendering
    }
    component Small: Type { font.pixelSize: 12; color: root.muted }
    component Mono: Type { font.family: "Georgia"; font.pixelSize: 13; color: root.muted; font.letterSpacing: .6 }
    component LabelText: Type { font.pixelSize: 20; font.weight: Font.DemiBold }
    component Rule: Rectangle { height: 1; width: parent.width; color: root.rule }
    component Press: AbstractButton {
        id: button
        property bool primary: false
        property bool quiet: false
        property color tint: root.ink
        hoverEnabled: true
        padding: quiet ? 3 : 15
        implicitHeight: quiet ? 28 : 38
        implicitWidth: contentItem.implicitWidth + 2*padding
        opacity: enabled ? 1 : .5
        contentItem: Type {
            text: button.text
            color: button.primary ? "#041a21" : button.hovered ? root.accent : button.tint
            font.pixelSize: button.quiet ? 13 : 14
            font.weight: Font.Medium
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
            wrapMode: Text.NoWrap
        }
        background: Rectangle {
            radius: 8
            color: button.primary ? (button.hovered ? "#b8fff6" : root.accent)
                    : button.quiet ? "transparent" : button.hovered ? "#24394e" : "#98142439"
            border.color: button.activeFocus ? root.accent : button.quiet || button.primary ? "transparent" : "#50687e"
        }
        HoverHandler {cursorShape: Qt.PointingHandCursor}
    }

    Item {
        id: readerBody
        width: root.width
        height: root.height

    Rectangle {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top }
        height: 68; color: "#060d19"
        Row {
            x: root.pad; anchors.verticalCenter: parent.verticalCenter; spacing: 10
            Image {
                objectName: "morningMascot"
                width: 35; height: width
                source: "morning-mascot.svg"
                fillMode: Image.PreserveAspectFit
            }
            Type {
                anchors.verticalCenter: parent.verticalCenter
                font.family: "Segoe UI"; font.pixelSize: 23; font.weight: Font.DemiBold
                text: "Umeko Morning"; font.letterSpacing: -.55
            }
        }
        Row {
            anchors.centerIn: parent; spacing: root.wide ? 30 : 13
            Repeater {
                model: [root.t("今日早报","Today"),root.t("昨日回顾","Yesterday"),root.t("往期","Archive")]
                delegate: Press {
                    id: nav
                    required property int index
                    required property string modelData
                    quiet: true; height: 68; text: modelData
                    tint: root.tab === index ? root.accent : root.muted
                    onClicked: {
                        if (index === 0) { root.day = ""; root.selected = 0; root.sync() }
                        root.tab = index; view.contentY = 0
                    }
                    Rectangle { visible: nav.index === root.tab; anchors.bottom: parent.bottom; height: 2; width: parent.width; color: root.accent }
                }
            }
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: root.pad
            anchors.verticalCenter: parent.verticalCenter; spacing: 15
            Press {
                objectName: "morningRefresh"; enabled: !root.state.busy
                text: root.state.busy ? root.t("生成中…","Preparing…") : root.t("刷新今日","Refresh")
                quiet: true; tint: root.muted; onClicked: root.generate()
            }
            Press {
                objectName: "morningConfigure"; text: root.t("订阅设置","Settings"); implicitHeight: 33
                onClicked: prefs.edit(root.state.config)
            }
        }
    }
    Flickable {
        id: view
        anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: parent.bottom }
        contentWidth: width
        contentHeight: page.height + 46
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        Column {
            id: page
            width: root.width
            spacing: 24
            Item {
                id: hero
                objectName: "morningMasthead"
                visible: root.tab === 0
                width: parent.width; height: root.wide ? 362 : 350
                clip: true
                Image {
                    anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.right: parent.right
                    width: parent.width * .57
                    source: "orbit.png"; fillMode: Image.PreserveAspectCrop; asynchronous: true; mipmap: true
                    verticalAlignment: Image.AlignVCenter
                }
                Rectangle {
                    anchors.fill: parent
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: "#0b1525" }
                        GradientStop { position: .48; color: "#0b1525" }
                        GradientStop { position: .84; color: "#42081120" }
                        GradientStop { position: 1; color: "#16081120" }
                    }
                }
                Rectangle {
                    anchors.fill: parent
                    gradient: Gradient {
                        GradientStop { position: .67; color: "transparent" }
                        GradientStop { position: 1; color: "#080f1c" }
                    }
                }
                RowLayout {
                    id: dateBar
                    x: root.pad; width: root.inside; y: 17; height: 64; spacing: 15
                    Type {
                        text: root.date.slice(-2)
                        font.family: "Georgia"; font.pixelSize: root.wide ? 57 : 47
                        font.weight: Font.Normal; color: "#f6eddd"
                    }
                    Column {
                        spacing: 6
                        Small { text: Qt.locale(root.zh ? "zh_CN" : "en_US").toString(new Date(root.date+"T12:00:00"), root.t("M 月 · dddd", "MMMM · dddd")); font.letterSpacing: 1.1; color: "#e1d8cd" }
                        Small { text: "DAILY EDITION"; font.letterSpacing: 1.65 }
                    }
                    Item { Layout.fillWidth: true }
                    Repeater {
                        model: [
                            {key:"fortune", title:root.t("今日运势","Fortune"), sub:root.t("翻开今日寄语","Daily reflection"), tint:"#a1d5f6", fill:"#182b43"},
                            {key:"tarot", title:root.t("今日占卜","Tarot"), sub:root.t("翻开塔罗","Reveal a card"), tint:"#c8b4f4", fill:"#252640"},
                            {key:"draw", title:root.t("抽一签","Draw"), sub:root.t("翻开今日签","Reveal your lot"), tint:"#f0ca91", fill:"#332e30"}
                        ]
                        delegate: AbstractButton {
                            id: card
                            required property var modelData
                            objectName: "morningCard-" + modelData.key
                            property var exposed: (root.state.cards || {})[modelData.key]
                            Accessible.name: exposed ? exposed.title : modelData.title
                            hoverEnabled: true
                            Layout.preferredWidth: root.wide ? 132 : 110
                            Layout.preferredHeight: 54
                            onClicked: root.cardTap(modelData.key, exposed)
                            onExposedChanged: if (exposed && root.visible) cardFlip.restart()
                            background: Rectangle {
                                radius: 9; color: card.hovered ? Qt.lighter(card.modelData.fill, 1.35) : card.modelData.fill
                                border.color: card.activeFocus ? "#fff5de" : Qt.darker(card.modelData.tint, 1.65)
                            }
                            contentItem: Item {
                                id: cardLabel
                                transform: Rotation { id: hinge; origin.x:cardLabel.width/2; origin.y:cardLabel.height/2; axis.y:1; angle:0 }
                                RowLayout {
                                    anchors.fill:parent; anchors.margins: 6; spacing:7
                                    Image {
                                        objectName: "morningArtThumb-" + card.modelData.key
                                        source: root.cardArt(card.modelData.key)
                                        Layout.preferredWidth: 26; Layout.preferredHeight: 42
                                        sourceSize: Qt.size(80,160)
                                        fillMode: Image.PreserveAspectCrop
                                    }
                                    Column {
                                        Layout.fillWidth:true; spacing:4
                                        Small {
                                            width:parent.width; maximumLineCount:1; elide:Text.ElideRight
                                            text:card.exposed ? card.exposed.title : card.modelData.title
                                            font.weight:Font.DemiBold; color:card.modelData.tint; font.pixelSize:12
                                        }
                                        Small {
                                            width:parent.width; maximumLineCount:1; elide:Text.ElideRight
                                            text:card.exposed ? root.t("查看详解","View details") : card.modelData.sub
                                            font.pixelSize:11
                                        }
                                    }
                                }
                            }
                            SequentialAnimation {
                                id: cardFlip
                                NumberAnimation { target:hinge; property:"angle"; from:-82; to:0; duration:270; easing.type:Easing.OutCubic }
                            }
                        }
                    }
                    Small {
                        visible: root.wide
                        text: root.t("UMEKO MORNING / 早刊","UMEKO MORNING / EDITION")
                        font.letterSpacing: 1.3; color:"#ddd2c9"
                        Layout.leftMargin: 8
                    }
                }
                Rectangle { x:root.pad; y:92; width:root.inside; height:1; color:"#465668" }
                Column {
                    id: lead
                    x: root.pad; y: 119
                    width: Math.min(root.inside - 58, 790)
                    spacing: 12
                    Small {
                        text: root.t("今日头条","TOP STORY") + "  ·  " + (root.article.source || "Umeko Morning")
                        color: "#edcbaa"; font.letterSpacing: 1.3; width:parent.width
                        maximumLineCount:1; elide:Text.ElideRight
                    }
                    Type {
                        width: parent.width
                        text: root.article.title || root.t("打开今天的早刊","Open today’s edition")
                        font.family: Qt.platform.os === "windows" ? "Microsoft YaHei UI" : "sans-serif"
                        font.pixelSize: root.wide ? 41 : 31
                        font.weight: Font.DemiBold; font.letterSpacing: -.65
                        maximumLineCount: 2; elide: Text.ElideRight
                    }
                    Small {
                        text: root.article.reason || root.article.summary || root.t("选择订阅后，Umeko 会为你整理每日头条。","Choose sources and Umeko will prepare your briefing.")
                        color: "#c0cde1"; font.pixelSize: 14; maximumLineCount: 2; elide: Text.ElideRight
                        width: Math.min(parent.width,710); lineHeight:1.25
                    }
                    Row {
                        spacing: 12
                        Press {
                            objectName:"morningLeadAction"; primary:true
                            text: root.article.url ? root.t("阅读原文","Read source") : root.t("选择订阅","Choose topics")
                            onClicked: root.article.url ? root.original() : prefs.edit(root.state.config)
                        }
                        Press {
                            objectName:"morningAsk"
                            text: !root.article.url ? root.t("生成早刊","Generate") : root.needsCoworkConversation
                                  ? root.t("选择会话再研究","Choose a conversation") : root.t("进一步研究","Research")
                            enabled: !root.state.busy
                            onClicked: root.article.url ? root.research() : root.generate()
                        }
                    }
                }
                NumberAnimation { id:leadEnter; target:lead; property:"opacity"; from:.35; to:1; duration:235; easing.type:Easing.OutCubic }
                Press {
                    objectName:"morningPrev"; text:"‹"; x:6; y:hero.height/2; quiet:true
                    width:32; height:42; visible:root.stories.length>1
                    Accessible.name:root.t("上一条","Previous")
                    contentItem: Type { text:"‹"; color:"#e4ebf4"; font.pixelSize:23; horizontalAlignment:Text.AlignHCenter; verticalAlignment:Text.AlignVCenter }
                    background: Rectangle { radius:9; color:parent.hovered ? "#29435c" : "#b40c1829"; border.color:parent.activeFocus ? root.accent : "#40546a" }
                    onClicked:root.pick((root.selected+root.stories.length-1)%root.stories.length)
                }
                Press {
                    objectName:"morningNext"; text:"›"; x:hero.width-width-6; y:hero.height/2; quiet:true
                    width:32; height:42; visible:root.stories.length>1
                    Accessible.name:root.t("下一条","Next")
                    contentItem: Type { text:"›"; color:"#e4ebf4"; font.pixelSize:23; horizontalAlignment:Text.AlignHCenter; verticalAlignment:Text.AlignVCenter }
                    background: Rectangle { radius:9; color:parent.hovered ? "#29435c" : "#b40c1829"; border.color:parent.activeFocus ? root.accent : "#40546a" }
                    onClicked:root.pick((root.selected+1)%root.stories.length)
                }
                Mono {
                    anchors.right:parent.right; anchors.rightMargin:root.pad
                    anchors.bottom:parent.bottom; anchors.bottomMargin:16
                    visible:root.stories.length>1; color:"#ddccba"
                    text:String(root.selected+1).padStart(2,"0")+" / "+String(root.stories.length).padStart(2,"0")
                }
            }
            RowLayout {
                objectName: "morningCacheStatus"
                visible: root.tab === 0 && root.newsStatus !== ""
                width: root.inside; x: root.pad; spacing: 9
                Rectangle {
                    Layout.preferredWidth: 6; Layout.preferredHeight: 6
                    Layout.alignment: Qt.AlignTop; Layout.topMargin: 5
                    radius: 3; color: "#ffbf8c"
                }
                Small {
                    Layout.fillWidth: true
                    text: root.newsStatus; color: "#ffbf8c"
                    Accessible.name: text
                }
            }
            Small {
                visible: text !== ""; width: root.inside; x:root.pad; color: "#ffbf8c"
                text: root.state.error || [root.issue.selection === "fallback" ? root.t("模型未配置或筛选未完成，现按来源交替展示。","Local ordering used for this edition.") : "",
                        (root.issue.failed || []).length ? root.t("未能更新 ","Could not refresh ") + root.issue.failed.map(s=>s.split("?")[0]).join(" · ") : ""].filter(Boolean).join("   ·   ")
            }
            GridLayout {
                id: grid
                x:root.pad; width: root.inside
                visible: root.tab !== 2
                columns: root.wide ? 2 : 1
                columnSpacing: 42; rowSpacing: 25
                Column {
                    id: mainList
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: root.wide ? root.inside*.6 : root.inside
                    Layout.fillWidth: true
                    spacing: 2
                    RowLayout {
                        width: parent.width; height: 42
                        LabelText { text: root.tab === 1 ? root.t("昨日工作回顾","Yesterday's work") : root.ai ? root.t("今天值得看的 "+Math.min(root.stories.length,3)+" 件事","Today’s "+Math.min(root.stories.length,3)+" essentials") : root.t("过去 24 小时","Past 24 hours") }
                        Item { Layout.fillWidth: true }
                        Small {
                            text: root.tab === 1 ? (root.issue.recapDate || "") : root.ai ?
                                root.t("从 "+(root.issue.candidateCount || root.stories.length)+" 条中精选 "+root.stories.length+" 条",root.stories.length+" of "+(root.issue.candidateCount || root.stories.length)+" sources")
                                : root.issue.time ? (root.issue.newsFromCache === true ? root.t("出刊于 ","Published ") : root.t("更新于 ","Updated "))+root.issue.time : ""
                        }
                    }
                    Small {
                        width: parent.width
                        visible: root.tab === 1 ? !root.work.length : !root.stories.length
                        text: root.tab === 1 ? (root.issue.recap ? root.t("昨天没有找到会话活动。","No recent work.") : root.t("在订阅设置中开启本机回顾。","Enable local recap in settings.")) :
                              root.issue.sourceCount ? root.t("暂时没有新的精选资讯。","No fresh picks yet.") : root.t("添加关键词或订阅源，生成第一份早报。","Choose topics or feeds for your first edition.")
                    }
                    Repeater {
                        model: root.tab === 0 ? root.stories : []
                        delegate: AbstractButton {
                            id: news
                            required property var modelData
                            required property int index
                            readonly property bool current: index === root.selected
                            objectName: "morningItem"+index
                            width: mainList.width
                            height: Math.max(94, story.height+22) + (index === 3 ? 33 : 0)
                            hoverEnabled: true
                            onClicked: root.pick(index)
                            Accessible.name: modelData.title
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            Rectangle {
                                anchors.fill:parent; anchors.leftMargin:-12; anchors.rightMargin:-12
                                radius:10; anchors.topMargin: news.index === 3 ? 33 : 0
                                color: news.hovered || news.activeFocus ? "#17283b" : news.current ? "#101d2c" : "transparent"
                            }
                            Small {
                                visible: news.index === 3
                                text: root.t("更多动态", "More stories"); color: "#8191a8"
                                y: 4
                            }
                            Rule { visible: news.index !== 0; y: news.index === 3 ? 33 : 0 }
                            Mono {
                                y: (news.index === 3 ? 33 : 0) + 17
                                width: 47
                                text: String(news.index + 1).padStart(2,"0")
                                color: news.current ? "#ff8387" : "#8c9ab0"
                                font.pixelSize: 22; font.weight: Font.Normal
                            }
                            Column {
                                id: story
                                y: (news.index === 3 ? 33 : 0) + 11
                                x: 48; width: parent.width-52; spacing: 5
                                Row {
                                    spacing: 10
                                    Small {
                                        text: news.modelData.source
                                        elide: Text.ElideRight; width:Math.min(implicitWidth,story.width*.56); maximumLineCount:1
                                        color:news.current ? root.accent : "#b0c3dc"
                                    }
                                    Mono { font.pixelSize:12; text:Qt.formatDateTime(new Date(news.modelData.published),"MM-dd HH:mm") }
                                }
                                Type {
                                    width:parent.width; font.pixelSize:17; font.weight:Font.DemiBold
                                    maximumLineCount:2; elide:Text.ElideRight
                                    color: news.current ? root.accent : root.ink
                                    text: news.modelData.title
                                }
                                Small {
                                    width:parent.width; font.pixelSize:13; visible:!!text
                                    text: news.modelData.reason || news.modelData.summary; maximumLineCount:2; elide:Text.ElideRight
                                }
                            }
                        }
                    }
                    Column {
                        visible: root.tab === 1 && root.work.length > 0
                        width: parent.width; spacing: 10
                        Small { width:parent.width; text:root.t("仅整理会话中明确记录的信息，点击可查看出处。","Based on explicit notes in your chats. Click to see the source.") }
                        LabelText { text:root.t("做了什么","What was done"); font.pixelSize:18 }
                        Small { visible:!root.outcomes.length; text:root.t("没有找到明确记录的工作结果。","No explicit outcomes were recorded.") }
                        Repeater {
                            model: root.tab === 1 ? root.outcomes : []
                            delegate: WorkLine { width:mainList.width; full:true }
                        }
                        LabelText { text:root.t("待跟进","Follow-ups"); font.pixelSize:18 }
                        Small { visible:!root.followUps.length; text:root.t("没有明确记录待跟进事项。","No follow-ups were explicitly recorded.") }
                        Repeater {
                            model: root.tab === 1 ? root.followUps : []
                            delegate: WorkLine { width:mainList.width; full:true }
                        }
                        Small {
                            visible:!!root.work.length && !root.outcomes.length && !root.followUps.length
                            text:root.t("相关会话","Related conversations")
                        }
                        Repeater {
                            model: root.tab === 1 && !root.outcomes.length && !root.followUps.length ? root.work : []
                            delegate: WorkLine { width:mainList.width; full:true }
                        }
                    }
                }
                Column {
                    id: rail
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: root.wide ? root.inside*.4-42 : root.inside
                    spacing: 20
                    Rectangle {
                        width:parent.width; visible:root.tab === 0 && !!root.article.comment
                        height: thought.height+38
                        radius:15; border.color:"#224957"
                        gradient: Gradient {
                            orientation:Gradient.Horizontal
                            GradientStop { position:0; color:"#10303a" }
                            GradientStop { position:1; color:"#101e31" }
                        }
                        Column {
                            id:thought
                            x:21;y:18;width:parent.width-42;spacing:12
                            RowLayout {
                                width:parent.width; spacing:10
                                Image { Layout.preferredWidth:26; Layout.preferredHeight:26; source:"morning-mascot.svg"; fillMode:Image.PreserveAspectFit }
                                Type {
                                    Layout.fillWidth:true; font.weight:Font.Medium; font.pixelSize:15; color:root.accent
                                    text: (root.article.byline || "Umeko")+root.t(" · 点评"," · Take")
                                }
                                Mono { text:"AI"; color:"#7dc7c8"; font.pixelSize:12 }
                            }
                            Type {width:parent.width;text:root.article.comment || "";color:"#d2ebf3";font.pixelSize:15;lineHeight:1.4}
                        }
                    }
                    Column {
                        visible:root.tab === 0 && root.issue.recap !== undefined
                        width:parent.width;spacing:3
                        RowLayout {
                            width:parent.width
                            LabelText { text:root.t("昨日回顾","Yesterday");font.pixelSize:18 }
                            Item {Layout.fillWidth:true}
                            Press {quiet:true;tint:root.muted;text:root.t("全部  →","View all  →"); onClicked:{root.tab=1;view.contentY=0}}
                        }
                        Small {
                            visible:!root.workPreview.length
                            text:root.work.length ? root.t("未找到明确记录的结果或待跟进事项。","No explicit outcomes or follow-ups were recorded.")
                                                  : root.t("昨天没有找到会话活动。","No recent work.")
                        }
                        Repeater {
                            model:root.workPreview
                            delegate:WorkLine {width:rail.width}
                        }
                    }
                    Column {
                        width:parent.width;spacing:10;visible:!!root.issue.hasTodos
                        RowLayout {
                            width:parent.width
                            LabelText {text:root.t("今日要事","To-dos");font.pixelSize:18}
                            Item {Layout.fillWidth:true}
                            Press {quiet:true;tint:root.muted;text:root.t("管理  ↗","Manage  ↗");onClicked:root.action("reminders")}
                        }
                        Small {visible: !root.todos.length; text:root.t("今天暂无待处理事项。","Nothing scheduled today.")}
                        Repeater {
                            model:root.todos.slice(0,6)
                            delegate:RowLayout {
                                id:todo
                                required property var modelData
                                width:rail.width;spacing:12
                                Mono {text:todo.modelData.overdue ? root.t("逾期","Late") : todo.modelData.due || "—";color:"#fab884";Layout.preferredWidth:52}
                                Type {text:todo.modelData.title;Layout.fillWidth:true}
                            }
                        }
                    }
                }
            }
            Column {
                x:root.pad; width:root.inside;visible:root.tab===2;spacing:10
                LabelText {text:root.t("往期早报","Archive")}
                Small {visible:!(root.state.dates||[]).length;text:root.t("还没有保存的早报。","No editions yet.")}
                Repeater {
                    model:root.tab===2 ? root.state.dates || [] : []
                    delegate:Press {
                        required property string modelData
                        width:parent.width; height:48
                        text:modelData+"      "+root.t("打开早报  →","Read  →")
                        onClicked:{root.day=modelData;root.sync();root.pick(0)}
                    }
                }
            }
        }
    }
    component WorkLine: AbstractButton {
        id: workButton
        required property var modelData
        property bool full:false
        height:Math.max(44,info.height+22)
        hoverEnabled:true
        onClicked:root.openWork(modelData)
        Accessible.name:modelData.statement || modelData.title
        HoverHandler {cursorShape:Qt.PointingHandCursor}
        Rule {anchors.bottom:parent.bottom}
        Mono {text:workButton.modelData.time;y:13;color:root.muted}
        Column {
            id:info;x:57;y:11;width:parent.width-62;spacing:8
            Type {
                width:parent.width
                text:workButton.modelData.statement || workButton.modelData.title
                textFormat:Text.PlainText
                color:workButton.hovered || workButton.activeFocus ? root.accent : root.ink
                maximumLineCount:workButton.full ? 3 : 1;elide:Text.ElideRight
            }
            Small {
                visible:workButton.full; width:parent.width
                textFormat:Text.PlainText
                text:(workButton.modelData.cowork ? "Cowork" : "Coding")+"   ·   "+workButton.modelData.title
            }
            Small {
                visible:!workButton.full && workButton.modelData.kind === "followUps"
                text:root.t("待跟进","Follow-up"); color:root.accent
            }
        }
    }
    Popup {
        id: cardDetail
        objectName: "morningCardDetails"
        property string titleText: ""
        property string detailText: ""
        property string artKind: ""
        property string artKey: ""
        readonly property url artSource: resultIllustration.source
        readonly property int artStatus: resultIllustration.status
        width: Math.min(root.width - 56, 472)
        anchors.centerIn: Overlay.overlay
        modal: true; focus:true; padding:24
        background:Rectangle {color:"#101c2c"; radius:14; border.color:"#46576e"}
        contentItem: ColumnLayout {
            spacing:16
            RowLayout {
                spacing: 18
                Layout.fillWidth: true
                Image {
                    id: resultIllustration
                    objectName: "morningArtDetail"
                    source: root.resultArt(cardDetail.artKind, cardDetail.artKey)
                    Layout.preferredWidth: 154; Layout.preferredHeight: 206
                    fillMode: Image.PreserveAspectFit
                }
                ColumnLayout {
                    spacing: 12
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    LabelText {text:cardDetail.titleText; Layout.fillWidth:true}
                    Type {text:cardDetail.detailText; Layout.fillWidth:true; wrapMode: Text.Wrap}
                }
            }
            Small {text:root.t("不作为现实事件的预测。","Not a prediction of real events."); Layout.fillWidth:true}
            Press {text:root.t("关闭","Close"); Layout.alignment:Qt.AlignRight; onClicked:cardDetail.close()}
        }
    }
    MorningPreferences {
        id:prefs
        anchors.centerIn:parent
        width: Math.min(root.width-50,540)
        height: Math.min(root.height-48,765)
        presets: root.state.presets || []
        signs: root.state.signs || []
        running:!!root.state.busy
        onSaveRequested: cfg => {
            const data = root.service.reader("save",cfg)
            if (data.error) {prefs.error=data.error;return}
            if (prefs.signOnly) {
                prefs.close()
                if (cfg.sign) {
                    root.action("reveal", {kind:"fortune"})
                    root.sync()
                }
            } else {
                prefs.close()
                root.generate()
            }
        }
    }
    Rectangle {
        anchors.bottom:parent.bottom;anchors.bottomMargin:24;anchors.horizontalCenter:parent.horizontalCenter
        visible:!!root.notice; color:"#162e40";radius:10;width:message.width+32;height:message.height+24
        Type {id:message;text:root.notice;anchors.centerIn:parent;width:Math.min(implicitWidth,root.width-140)}
    }
    }
}
