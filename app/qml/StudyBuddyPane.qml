import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtMultimedia

FocusScope {
    id: root
    objectName: "studyBuddyWidget"
    property bool browserAllowed: false
    readonly property var study: backend.cowork.study
    readonly property string workspaceType: study.workspaceType
    readonly property string roleTitle: study.workspaceRole.title || ""
    readonly property bool customMode: !!study.workspaceRole.custom
    readonly property bool building: backend.cowork.builderMode
    readonly property var widget: study.workspaceRole.widget || ({})
    onBuildingChanged: if (building) actionsHidden = false
    readonly property string workspacePath: study.workspacePath
    readonly property var sources: study.sources
    readonly property bool briefingMode: workspaceType === "briefing"
    readonly property var briefingSources: study.briefingSources || []
    readonly property int enabledBriefingCount: briefingSources.filter(row => row.enabled).length
    onBriefingSourcesChanged: syncBriefingFeedModel()
    Component.onCompleted: syncBriefingFeedModel()
    function syncBriefingFeedModel() {
        const rows = root.briefingSources || []
        let sameOrder = briefingFeedModel.count === rows.length
        if (sameOrder) {
            for (let i = 0; i < rows.length; i++) {
                if (briefingFeedModel.get(i).feedId !== rows[i].id) { sameOrder = false; break }
            }
        }
        if (sameOrder) {
            for (let i = 0; i < rows.length; i++) {
                const cur = briefingFeedModel.get(i)
                const src = rows[i]
                if (cur.feedEnabled !== !!src.enabled) briefingFeedModel.setProperty(i, "feedEnabled", !!src.enabled)
                if (cur.feedName !== (src.name || "")) briefingFeedModel.setProperty(i, "feedName", src.name || "")
                if (cur.feedKind !== (src.kind || "rss")) briefingFeedModel.setProperty(i, "feedKind", src.kind || "rss")
                if (cur.feedKindTag !== (src.kindTag || "")) briefingFeedModel.setProperty(i, "feedKindTag", src.kindTag || "")
                if (cur.feedDescription !== (src.description || "")) briefingFeedModel.setProperty(i, "feedDescription", src.description || "")
                if (cur.feedUrl !== (src.url || "")) briefingFeedModel.setProperty(i, "feedUrl", src.url || "")
                if (cur.feedRepo !== (src.repo || "")) briefingFeedModel.setProperty(i, "feedRepo", src.repo || "")
                if (cur.feedPrompt !== (src.prompt || "")) briefingFeedModel.setProperty(i, "feedPrompt", src.prompt || "")
                if (cur.feedCategory !== (src.category || "custom")) briefingFeedModel.setProperty(i, "feedCategory", src.category || "custom")
            }
            return
        }
        const savedY = briefingSourceList.contentY
        briefingFeedModel.clear()
        for (let i = 0; i < rows.length; i++) {
            briefingFeedModel.append({
                feedId: rows[i].id || "",
                feedName: rows[i].name || "",
                feedKind: rows[i].kind || "rss",
                feedKindTag: rows[i].kindTag || "",
                feedDescription: rows[i].description || "",
                feedUrl: rows[i].url || "",
                feedRepo: rows[i].repo || "",
                feedPrompt: rows[i].prompt || "",
                feedCategory: rows[i].category || "custom",
                feedEnabled: !!rows[i].enabled,
                feedCustom: !!rows[i].custom
            })
        }
        briefingSourceList.contentY = Math.max(0, Math.min(savedY, Math.max(0, briefingSourceList.contentHeight - briefingSourceList.height)))
    }
    ListModel { id: briefingFeedModel }
    readonly property var briefingSchedule: study.briefingSchedule || ({})
    readonly property bool briefingScheduleEnabled: briefingSchedule.enabled !== undefined ? !!briefingSchedule.enabled : true
    readonly property string briefingScheduleSummary: {
        const freq = briefingSchedule.frequency || "daily"
        const timeText = briefingSchedule.local_time || "09:30"
        const freqLabel = freq === "weekdays" ? tr("工作日", "Weekdays")
                        : freq === "weekly_mon" ? tr("每周一", "Mondays")
                        : tr("每天", "Daily")
        return briefingScheduleEnabled
               ? tr(freqLabel + " " + timeText + " 自动出刊", freqLabel + " " + timeText + " auto-briefing")
               : tr("定时出刊已暂停（" + freqLabel + " " + timeText + "）", "Auto-briefing paused (" + freqLabel + " " + timeText + ")")
    }
    readonly property int selectedCount: sources.filter(row => row.selected).length
    property string route: "home"
    property bool actionsHidden: false
    readonly property bool canCollapseActions: workspaceType === "office" || workspaceType === "papers"
    readonly property bool actionsCollapsed: (!customMode && !actions.length) || (canCollapseActions && actionsHidden)
    property var current: ({})
    readonly property bool filesBusy: study.importing || !!study.refreshing || !!study.generating
    signal attachFileRequested(string path)
    readonly property var actions: customMode ? (widget.actions || []) : workspaceType === "office" ? [
        {id: "word", label: tr("生成 Word", "Create Word"), icon: "study-word"},
        {id: "excel", label: tr("生成 Excel", "Create Excel"), icon: "study-excel"},
        {id: "powerpoint", label: tr("生成 PowerPoint", "Create PowerPoint"), icon: "study-powerpoint"},
        {id: "html", label: tr("HTML 展示", "HTML presentation"), icon: "study-html"}
    ] : workspaceType === "papers" ? [
        {id: "translate", label: tr("翻译文稿", "Translate manuscript"), icon: "study-translate"}
    ] : workspaceType === "briefing" ? [
        {id: "daily_broadsheet", label: tr("综合晨报", "Daily broadsheet"), icon: "study-html"},
        {id: "deep_briefing", label: tr("专题深挖", "Deep-dive"), icon: "study-research"},
        {id: "quick_flash", label: tr("极速速览", "Quick flash"), icon: "study-report"},
        {id: "oss_radar", label: tr("开源雷达", "OSS radar"), icon: "study-map"},
        {id: "video_briefing", label: tr("视频早报", "Video briefing"), icon: "study-video"}
    ] : workspaceType === "study" ? [
        {id: "slides", label: tr("演示文稿", "Presentation"), icon: "study-slides"},
        {id: "map", label: tr("思维导图", "Mind map"), icon: "study-map"},
        {id: "report", label: tr("报告", "Report"), icon: "study-report"},
        {id: "quiz", label: tr("测验", "Quiz"), icon: "study-quiz"},
        {id: "research", label: tr("深度研究", "Deep research"), icon: "study-research"},
        {id: "video", label: tr("演示视频生成", "Presentation video"), icon: "study-video"}
    ] : []

    function tr(zh, en) { return backend.language === "en" ? en : zh }
    function home() {
        if (route === "app" || route === "source") study.preview.cancel()
        current = ({}); route = "home"
    }
    function openArtifact(key) {
        const opened = study.openArtifact(key)
        if (!opened.id) return
        current = opened
        route = opened.kind === "quiz" ? "quiz" : "app"
    }
    function openSource(row) {
        const opened = study.openSource(row.id)
        if (opened.id) { current = opened; route = "source" }
    }
    onWorkspacePathChanged: {
        actionsHidden = false
        fileMenu?.close()
        referenceMenu?.close()
        settingsMenu?.close()
        confirm?.close()
        home()
    }
    Component.onDestruction: if (study && study.preview) study.preview.cancel()

    FileDialog {
        id: picker
        title: root.tr("添加参考资料", "Add references")
        fileMode: FileDialog.OpenFiles
        property string owner: ""
        onAccepted: if (owner === root.workspacePath) root.study.addFiles(selectedFiles.map(url => url.toString()))
    }

    FloatingMenu {
        id: settingsMenu
        parent: root
        ContextAction {
            objectName: "studyClearChat"
            text: I18n.t("清空聊天记录"); glyph: "trash"; destructive: true
            enabled: !!backend.activeSession && !backend.busy && !backend.sessionFiles.busy
            onTriggered: confirm.ask("chat", backend.activeSession, "")
        }
    }
    FloatingMenu {
        id: referenceMenu
        objectName: "studyReferenceMenu"
        parent: root
        property bool hasFiles: false
        onAboutToShow: hasFiles = root.study.clipboardFiles().length > 0
        ContextAction {
            objectName: "studyReferenceMenuRefresh"
            text: I18n.t("刷新"); glyph: "refresh-cw"
            enabled: !root.filesBusy
            onTriggered: root.study.refreshFiles("reference")
        }
        ContextAction {
            objectName: "studyReferenceMenuPaste"
            text: I18n.t("粘贴"); glyph: "download"
            enabled: referenceMenu.hasFiles && !root.study.importing && !root.study.refreshing
            onTriggered: root.study.pasteFiles()
        }
    }
    FloatingMenu {
        id: fileMenu
        objectName: "studyFileMenu"
        parent: root
        property var target: ({})
        property string folder: ""
        property bool selecting: false
        function show(name, row, position) {
            folder = name
            target = row
            selecting = true
            openAt(position)
        }
        onClosed: selecting = false
        ContextAction {
            objectName: "studyArtifactCopy"
            text: I18n.t("复制"); glyph: "copy"
            onTriggered: backend.copyChatboxFile(fileMenu.target.projectPath || fileMenu.target.path)
        }
        ContextAction {
            objectName: "studyArtifactReveal"
            text: I18n.t("在资源管理器中打开"); glyph: "folder"
            onTriggered: backend.openChatboxPath(fileMenu.target.projectPath || fileMenu.target.path, true)
        }
        ContextAction {
            objectName: "studyArtifactAttach"
            text: I18n.t("附加到聊天"); glyph: "plus"
            onTriggered: root.attachFileRequested(fileMenu.target.path)
        }
        ContextAction {
            objectName: "studyAddArtifactReference"
            text: root.tr("添加到参考资料", "Add to references"); glyph: "plus"
            visible: fileMenu.folder === "output" && !root.briefingMode
            enabled: !root.study.importing && !root.study.refreshing
            onTriggered: root.study.addArtifactToReferences(fileMenu.target.id)
        }
        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        ContextAction {
            objectName: "studyArtifactDelete"
            text: I18n.t("删除"); glyph: "trash"; destructive: true
            enabled: !root.filesBusy
            onTriggered: confirm.ask(fileMenu.folder, fileMenu.target.id, fileMenu.target.name)
        }
    }
    FloatingMenu {
        id: briefingFeedMenu
        objectName: "briefingFeedMenu"
        parent: root
        property var target: ({})
        property bool selecting: false
        function show(row, position) {
            target = row
            selecting = true
            openAt(position)
        }
        onClosed: selecting = false
        ContextAction {
            objectName: "briefingFeedMenuEdit"
            text: root.tr("编辑信息源", "Edit source"); glyph: "edit"
            onTriggered: addFeedDialog.openEdit(briefingFeedMenu.target)
        }
        ContextAction {
            objectName: "briefingFeedMenuToggle"
            text: briefingFeedMenu.target.feedEnabled ? root.tr("停用此来源", "Disable source") : root.tr("启用此来源", "Enable source")
            glyph: "check"
            onTriggered: root.study.toggleBriefingSource(briefingFeedMenu.target.feedId, !briefingFeedMenu.target.feedEnabled)
        }
        MenuSeparator {
            contentItem: Rectangle { implicitHeight: 1; color: Theme.line }
        }
        ContextAction {
            objectName: "briefingFeedMenuRemove"
            text: root.tr("删除信息源", "Delete source"); glyph: "trash"; destructive: true
            onTriggered: confirm.ask("briefing_feed", briefingFeedMenu.target.feedId, briefingFeedMenu.target.feedName)
        }
    }

    Popup {
        id: addFeedDialog
        objectName: "briefingAddFeedDialog"
        parent: Overlay.overlay
        modal: true; focus: true; padding: 20
        width: Math.min(460, parent.width - 40)
        x: Math.round((parent.width - width) / 2); y: Math.round((parent.height - height) / 2)
        closePolicy: Popup.CloseOnEscape
        property string editingId: ""
        property string editingCategory: "custom"
        property string preservedKind: ""
        property string errorMsg: ""
        readonly property bool isEditing: !!editingId
        function openFresh() {
            editingId = ""
            editingCategory = "custom"
            preservedKind = ""
            feedName.text = ""
            feedTarget.text = ""
            feedPrompt.text = ""
            feedKind.currentIndex = 0
            errorMsg = ""
            open()
            feedPrompt.forceActiveFocus()
        }
        function openEdit(row) {
            editingId = row.feedId || ""
            editingCategory = row.feedCategory || "custom"
            const k = row.feedKind || "rss"
            const kindMap = ["prompt", "rss", "github_repo", "web_extract"]
            const idx = kindMap.indexOf(k)
            preservedKind = idx >= 0 ? "" : k
            feedKind.currentIndex = idx >= 0 ? idx : 3
            feedName.text = row.feedName || ""
            feedPrompt.text = k === "prompt" ? (row.feedPrompt || row.feedDescription || "") : ""
            feedTarget.text = k === "github_repo" ? (row.feedRepo || row.feedUrl || "") : (row.feedUrl || "")
            errorMsg = ""
            open()
            if (k === "prompt") feedPrompt.forceActiveFocus()
            else feedName.forceActiveFocus()
        }
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        Overlay.modal: Rectangle { color: Qt.alpha(Theme.ink, 0.25) }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: addFeedDialog.isEditing ? root.tr("编辑早报信息源", "Edit briefing source") : root.tr("添加早报信息源", "Add briefing source")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold
                }
                ActionButton { glyph: "x"; quiet: true; Layout.preferredWidth: 30; Layout.preferredHeight: 30; onClicked: addFeedDialog.close() }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
            Text { text: root.tr("来源类型", "Source type"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
            ComboBox {
                id: feedKind; objectName: "briefingFeedKind"; Layout.fillWidth: true; Layout.preferredHeight: Theme.control(36)
                textRole: "label"; valueRole: "value"
                onActivated: addFeedDialog.preservedKind = ""
                model: [
                    {value: "prompt", label: root.tr("一句话智能源（AI 按提示抓取）", "One-sentence AI source (default)")},
                    {value: "rss", label: root.tr("RSS / Atom 订阅源", "RSS / Atom feed")},
                    {value: "github_repo", label: root.tr("GitHub 仓库动态", "GitHub repository")},
                    {value: "web_extract", label: root.tr("网页 / 博客页面", "Web page / blog")}
                ]
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                background: Rectangle { radius: 8; color: Theme.bg; border.color: feedKind.activeFocus ? Theme.accent : Theme.line }
                contentItem: Text { text: feedKind.displayText; font: feedKind.font; color: Theme.ink; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; leftPadding: 10; rightPadding: 26 }
                indicator: Glyph { name: "chevron-down"; color: Theme.muted; width: Theme.icon(14); height: width; x: feedKind.width - width - 10; y: (feedKind.height - height) / 2 }
                delegate: ItemDelegate {
                    required property var modelData
                    required property int index
                    width: feedKind.width - 8; highlighted: feedKind.highlightedIndex === index
                    implicitHeight: Theme.control(32)
                    contentItem: Text { text: modelData.label; color: Theme.ink; font: feedKind.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 5; color: parent.highlighted ? Theme.accentBg : "transparent" }
                }
                popup: Popup {
                    y: feedKind.height + 3; width: feedKind.width; padding: 4
                    implicitHeight: feedKindList.contentHeight + 8
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
                    contentItem: ListView {
                        id: feedKindList; clip: true
                        model: feedKind.popup.visible ? feedKind.delegateModel : null
                        currentIndex: feedKind.highlightedIndex
                    }
                }
            }
            Text {
                text: feedKind.currentValue === "prompt"
                      ? root.tr("一句话引导（告诉 AI 去哪找、关注什么）", "One-sentence guidance (what should AI look for?)")
                      : feedKind.currentValue === "github_repo"
                      ? root.tr("GitHub 仓库（owner/repo 或链接）", "GitHub repo (owner/repo or URL)")
                      : root.tr("订阅地址（https://...）", "Feed or page URL (https://...)")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
            }
            ScrollView {
                visible: feedKind.currentValue === "prompt"
                Layout.fillWidth: true; Layout.preferredHeight: 88
                contentWidth: availableWidth; clip: true
                TextArea {
                    id: feedPrompt; objectName: "briefingFeedPrompt"
                    placeholderText: root.tr("例如：跟踪最近 48 小时 B 站、知乎和机器之心关于本地 AI Agent 与 DeepSeek 的热门实测与讨论", "e.g., Track the past 48h hot discussions on local AI agents and indie developer tools")
                    color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true
                    textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); padding: 10
                    background: Rectangle { radius: 8; color: Theme.bg; border.color: feedPrompt.activeFocus ? Theme.accent : Theme.line }
                }
            }
            TextField {
                id: feedTarget; objectName: "briefingFeedTarget"; Layout.fillWidth: true
                visible: feedKind.currentValue !== "prompt"
                placeholderText: feedKind.currentValue === "github_repo" ? "owner/repo" : "https://example.com/feed.xml"
                color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                background: Rectangle { radius: 8; color: Theme.bg; border.color: feedTarget.activeFocus ? Theme.accent : Theme.line }
            }
            Text {
                text: feedKind.currentValue === "prompt" ? root.tr("来源名称（可选，留空自动命名）", "Source name (optional)") : root.tr("来源名称", "Source name")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
            }
            TextField {
                id: feedName; objectName: "briefingFeedName"; Layout.fillWidth: true
                placeholderText: feedKind.currentValue === "prompt"
                                 ? root.tr("例如：B 站 AI 实测 / 独立游戏动态（可留空）", "e.g., Indie AI Tools (optional)")
                                 : root.tr("例如：阮一峰周刊 / OpenAI 仓库", "e.g., Tech Blog / GitHub Repo")
                color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                background: Rectangle { radius: 8; color: Theme.bg; border.color: feedName.activeFocus ? Theme.accent : Theme.line }
            }
            Text {
                visible: !!addFeedDialog.errorMsg; Layout.fillWidth: true; wrapMode: Text.Wrap
                text: addFeedDialog.errorMsg; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: root.tr("取消", "Cancel"); onClicked: addFeedDialog.close() }
                ActionButton {
                    objectName: "briefingConfirmAddFeed"; primary: true
                    text: addFeedDialog.isEditing ? root.tr("保存", "Save") : root.tr("添加", "Add")
                    onClicked: {
                        const kind = addFeedDialog.preservedKind || feedKind.currentValue
                        const raw = kind === "prompt" ? feedPrompt.text.trim() : feedTarget.text.trim()
                        const urlArg = kind === "github_repo" ? (raw.startsWith("http") ? raw : "") : raw
                        const repoArg = kind === "github_repo" && !raw.startsWith("http") ? raw : ""
                        const err = addFeedDialog.isEditing
                                    ? root.study.updateBriefingSource(addFeedDialog.editingId, feedName.text.trim(), kind, urlArg, repoArg, addFeedDialog.editingCategory)
                                    : root.study.addBriefingSource(feedName.text.trim(), kind, urlArg, repoArg, "custom")
                        if (err) addFeedDialog.errorMsg = err
                        else addFeedDialog.close()
                    }
                }
            }
        }
    }

    Popup {
        id: scheduleBriefingDialog
        objectName: "briefingScheduleDialog"
        parent: Overlay.overlay
        modal: true; focus: true; padding: 20
        width: Math.min(460, parent.width - 40)
        x: Math.round((parent.width - width) / 2); y: Math.round((parent.height - height) / 2)
        closePolicy: Popup.CloseOnEscape
        property string errorMsg: ""
        function openFresh() {
            const cur = root.briefingSchedule || ({})
            const freqMap = ["daily", "weekdays", "weekly_mon"]
            const kindMap = ["daily_broadsheet", "quick_flash", "oss_radar", "deep_briefing"]
            const fi = freqMap.indexOf(cur.frequency || "daily")
            const ki = kindMap.indexOf(cur.kind || "daily_broadsheet")
            schedFreq.currentIndex = fi >= 0 ? fi : 0
            schedKind.currentIndex = ki >= 0 ? ki : 0
            schedTime.text = cur.local_time || "09:30"
            errorMsg = ""
            open()
        }
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        Overlay.modal: Rectangle { color: Qt.alpha(Theme.ink, 0.25) }
        contentItem: ColumnLayout {
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                Glyph { name: "widget-alarm"; width: Theme.icon(18); height: width; color: Theme.accent }
                Text {
                    Layout.fillWidth: true
                    text: root.tr("设置定时自动出刊", "Schedule automatic briefing")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold
                }
                ActionButton { glyph: "x"; quiet: true; Layout.preferredWidth: 30; Layout.preferredHeight: 30; onClicked: scheduleBriefingDialog.close() }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: root.tr("早报实例创建后默认开启每天 09:30 自动出刊，直接同步到内置「定时任务」调度器，随时可修改时间或暂停。",
                              "Every briefing instance defaults to a daily 09:30 schedule synced directly with Scheduled Tasks. Adjust or pause anytime.")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            Text { text: root.tr("出刊频率", "Frequency"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
            ComboBox {
                id: schedFreq; objectName: "briefingScheduleFreq"; Layout.fillWidth: true; Layout.preferredHeight: Theme.control(36)
                textRole: "label"; valueRole: "value"
                model: [
                    {value: "daily", label: root.tr("每天", "Every day")},
                    {value: "weekdays", label: root.tr("每周工作日（周一至周五）", "Weekdays (Mon–Fri)")},
                    {value: "weekly_mon", label: root.tr("每周一", "Every Monday")}
                ]
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                background: Rectangle { radius: 8; color: Theme.bg; border.color: schedFreq.activeFocus ? Theme.accent : Theme.line }
                contentItem: Text { text: schedFreq.displayText; font: schedFreq.font; color: Theme.ink; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; leftPadding: 10; rightPadding: 26 }
                indicator: Glyph { name: "chevron-down"; color: Theme.muted; width: Theme.icon(14); height: width; x: schedFreq.width - width - 10; y: (schedFreq.height - height) / 2 }
                delegate: ItemDelegate {
                    required property var modelData
                    required property int index
                    width: schedFreq.width - 8; highlighted: schedFreq.highlightedIndex === index
                    implicitHeight: Theme.control(32)
                    contentItem: Text { text: modelData.label; color: Theme.ink; font: schedFreq.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 5; color: parent.highlighted ? Theme.accentBg : "transparent" }
                }
                popup: Popup {
                    y: schedFreq.height + 3; width: schedFreq.width; padding: 4
                    implicitHeight: schedFreqList.contentHeight + 8
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
                    contentItem: ListView { id: schedFreqList; clip: true; model: schedFreq.popup.visible ? schedFreq.delegateModel : null; currentIndex: schedFreq.highlightedIndex }
                }
            }
            Text { text: root.tr("出刊时间（24 小时制 HH:MM）", "Local time (24h HH:MM)"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
            RowLayout {
                Layout.fillWidth: true; spacing: 6
                TextField {
                    id: schedTime; objectName: "briefingScheduleTime"; Layout.preferredWidth: 110
                    text: "09:30"; placeholderText: "09:30"
                    color: Theme.ink; placeholderTextColor: Theme.muted; selectByMouse: true
                    leftPadding: 10; rightPadding: 10
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                    background: Rectangle { radius: 8; color: Theme.bg; border.color: schedTime.activeFocus ? Theme.accent : Theme.line }
                }
                Repeater {
                    model: ["08:00", "09:00", "09:30", "21:00"]
                    ActionButton {
                        required property string modelData
                        text: modelData; quiet: schedTime.text !== modelData; primary: schedTime.text === modelData
                        Layout.preferredHeight: Theme.control(32)
                        onClicked: schedTime.text = modelData
                    }
                }
                Item { Layout.fillWidth: true }
            }
            Text { text: root.tr("早报类型", "Briefing edition"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
            ComboBox {
                id: schedKind; objectName: "briefingScheduleKind"; Layout.fillWidth: true; Layout.preferredHeight: Theme.control(36)
                textRole: "label"; valueRole: "value"
                model: [
                    {value: "daily_broadsheet", label: root.tr("综合晨报（Umeko DAILY）", "Daily broadsheet")},
                    {value: "quick_flash", label: root.tr("极速速览", "Quick flash")},
                    {value: "oss_radar", label: root.tr("开源雷达", "OSS radar")},
                    {value: "deep_briefing", label: root.tr("专题深挖", "Deep-dive briefing")}
                ]
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                background: Rectangle { radius: 8; color: Theme.bg; border.color: schedKind.activeFocus ? Theme.accent : Theme.line }
                contentItem: Text { text: schedKind.displayText; font: schedKind.font; color: Theme.ink; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; leftPadding: 10; rightPadding: 26 }
                indicator: Glyph { name: "chevron-down"; color: Theme.muted; width: Theme.icon(14); height: width; x: schedKind.width - width - 10; y: (schedKind.height - height) / 2 }
                delegate: ItemDelegate {
                    required property var modelData
                    required property int index
                    width: schedKind.width - 8; highlighted: schedKind.highlightedIndex === index
                    implicitHeight: Theme.control(32)
                    contentItem: Text { text: modelData.label; color: Theme.ink; font: schedKind.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 5; color: parent.highlighted ? Theme.accentBg : "transparent" }
                }
                popup: Popup {
                    y: schedKind.height + 3; width: schedKind.width; padding: 4
                    implicitHeight: schedKindList.contentHeight + 8
                    background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
                    contentItem: ListView { id: schedKindList; clip: true; model: schedKind.popup.visible ? schedKind.delegateModel : null; currentIndex: schedKind.highlightedIndex }
                }
            }
            Text {
                visible: !!scheduleBriefingDialog.errorMsg; Layout.fillWidth: true; wrapMode: Text.Wrap
                text: scheduleBriefingDialog.errorMsg; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                ActionButton {
                    objectName: "briefingDialogOpenScheduledWidget"
                    glyph: "widget-alarm"; quiet: true
                    text: root.tr("管理定时任务", "Manage schedules")
                    onClicked: { scheduleBriefingDialog.close(); root.study.openBriefingScheduleWidget() }
                }
                Item { Layout.fillWidth: true }
                ActionButton { text: root.tr("取消", "Cancel"); onClicked: scheduleBriefingDialog.close() }
                ActionButton {
                    objectName: "briefingConfirmSchedule"; primary: true
                    text: root.tr("保存定时", "Save schedule")
                    enabled: !backend.historyOnly
                    onClicked: {
                        const t = schedTime.text.trim()
                        if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(t)) {
                            scheduleBriefingDialog.errorMsg = root.tr("请输入 24 小时制时间，例如 09:30", "Enter 24-hour time such as 09:30")
                            return
                        }
                        if (root.study.scheduleBriefing(schedFreq.currentValue, t, schedKind.currentValue))
                            scheduleBriefingDialog.close()
                    }
                }
            }
        }
    }

    Popup {
        id: confirm
        objectName: "studyConfirmDelete"
        parent: Overlay.overlay
        property string operation: ""
        property string targetId: ""
        property string filename: ""
        property string workspace: ""
        readonly property bool chat: operation === "chat"
        function ask(type, key, name) {
            operation = type; targetId = key; filename = name; workspace = root.workspacePath
            open()
        }
        width: Math.min(420, parent.width - 40)
        x: Math.round((parent.width - width) / 2); y: Math.round((parent.height - height) / 2)
        modal: true; focus: true; padding: 20
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        Overlay.modal: Rectangle { color: Qt.alpha(Theme.ink, 0.25) }
        contentItem: ColumnLayout {
            spacing: 13
            Text {
                Layout.fillWidth: true
                text: confirm.chat ? I18n.t("清空聊天记录")
                      : confirm.operation === "briefing_feed" ? root.tr("删除信息源", "Delete briefing source")
                      : confirm.operation === "reference" ? root.tr("删除参考资料", "Delete reference")
                      : root.tr("删除产物", "Delete artifact")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: confirm.chat ? root.tr("永久清空当前主会话的聊天记录。参考资料和产物会保留。",
                                             "Permanently clear the main conversation. References and artifacts will be kept.")
                      : confirm.operation === "briefing_feed"
                        ? root.tr("确定删除信息源「" + confirm.filename + "」吗？删除后不可恢复，是否继续？",
                                  "Delete source “" + confirm.filename + "”? This cannot be undone. Continue?")
                      : root.tr("将「" + confirm.filename + "」移到废纸篓。", "Move “" + confirm.filename + "” to the Trash.")
                textFormat: Text.PlainText; wrapMode: Text.Wrap
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                ActionButton { text: I18n.t("取消"); onClicked: confirm.close() }
                ActionButton {
                    objectName: "studyConfirmDeleteAction"
                    text: confirm.chat ? root.tr("清空", "Clear")
                          : confirm.operation === "briefing_feed" ? root.tr("继续删除", "Delete permanently")
                          : I18n.t("删除")
                    destructive: true
                    enabled: confirm.workspace === root.workspacePath
                             && (confirm.chat ? backend.activeSession === confirm.targetId && !backend.busy && !backend.sessionFiles.busy
                                              : confirm.operation === "briefing_feed" ? true : !root.filesBusy)
                    onClicked: {
                        if (confirm.operation === "briefing_feed") {
                            root.study.removeBriefingSource(confirm.targetId)
                            confirm.close()
                            return
                        }
                        const done = confirm.chat ? root.study.clearChat(confirm.targetId)
                                                  : root.study.deleteFile(confirm.operation, confirm.targetId)
                        if (done) confirm.close()
                    }
                }
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 16; Layout.rightMargin: 16
            Layout.preferredHeight: Theme.control(54)
            spacing: 8
            CoworkIcon {
                visible: root.route === "home"
                typeId: root.workspaceType
                typeName: root.roleTitle
                tone: root.study.workspaceRole.tone || "blue"
                Layout.preferredWidth: Theme.control(32); Layout.preferredHeight: Theme.control(32)
            }
            Text {
                objectName: "coworkWorkspaceTitle"
                visible: root.route === "home"
                text: root.roleTitle
                textFormat: Text.PlainText; elide: Text.ElideRight
                Layout.minimumWidth: 0
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(14); font.weight: Font.DemiBold
                color: Theme.ink
            }
            ActionButton {
                objectName: "studyBackHome"
                visible: root.route !== "home"; quiet: true; glyph: "arrow-left"; text: root.roleTitle
                hint: root.tr("返回主页", "Back to home")
                onClicked: root.home()
            }
            Glyph {
                visible: root.route !== "home"; name: "chevron-right"
                Layout.preferredWidth: Theme.icon(13); Layout.preferredHeight: width
            }
            Text {
                visible: root.route !== "home"; Layout.fillWidth: true
                text: root.route === "quiz" ? root.tr("应用  ›  测验", "App  ›  Quiz")
                      : root.route === "app" ? root.tr("应用", "App")
                      : root.route === "assets" ? root.tr("图片素材", "Image assets") : root.tr("参考资料", "Reference")
                color: Theme.ink; elide: Text.ElideRight
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            Item { Layout.fillWidth: true; visible: root.route === "home" }
            RowLayout {
                visible: root.route === "home" && root.customMode
                spacing: 2
                Text {
                    text: root.tr("搭建模式", "Build")
                    color: root.building ? Theme.accent : Theme.muted
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.Medium
                }
                Switch {
                    objectName: "coworkBuilderToggle"
                    Accessible.name: root.tr("搭建模式", "Builder mode")
                    palette.highlight: Theme.accent
                    checked: root.building
                    enabled: !backend.historyOnly
                    onToggled: {
                        backend.cowork.setBuilderMode(checked)
                        checked = Qt.binding(() => root.building)
                    }
                }
            }
            RowLayout {
                id: collapsedTools
                visible: root.route === "home" && root.actionsCollapsed
                BusyIndicator {
                    visible: !!root.study.generating; running: visible
                    Layout.preferredWidth: 20; Layout.preferredHeight: 20
                    Accessible.name: root.tr("正在生成…", "Generating…")
                }
            }
            ActionButton {
                objectName: root.workspaceType + "ActionsToggle"
                visible: root.route === "home" && root.canCollapseActions
                glyph: root.actionsCollapsed ? "chevron-down" : "chevron-up"
                quiet: true
                Layout.preferredWidth: Theme.control(32); Layout.preferredHeight: width
                hint: root.actionsCollapsed ? root.tr("展开操作", "Show actions") : root.tr("收起操作", "Hide actions")
                Accessible.name: hint
                onClicked: root.actionsHidden = !root.actionsHidden
            }
            ActionButton {
                id: briefingScheduleWidgetButton
                objectName: "briefingOpenScheduledTasks"
                visible: root.route === "home" && root.briefingMode
                glyph: "widget-alarm"; quiet: true
                text: root.tr("定时任务", "Schedule")
                Layout.preferredHeight: Theme.control(30)
                hint: root.tr("跳转到定时任务 Widget，查看或管理自动出刊计划", "Open Scheduled Tasks widget to manage briefing schedules")
                Accessible.name: hint
                onClicked: root.study.openBriefingScheduleWidget()
            }
            ActionButton {
                id: settingsButton
                objectName: "studySettings"
                visible: root.route === "home" && !root.building
                glyph: "settings"; quiet: true
                Layout.preferredWidth: Theme.control(32); Layout.preferredHeight: width
                hint: root.tr("工作区设置", "Workspace settings")
                Accessible.name: hint
                onClicked: settingsMenu.openAt(mapToItem(root, width - settingsMenu.width, height))
            }
        }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }

        SplitView {
            id: split
            objectName: "studyHomeSplit"
            visible: root.route === "home"
            Layout.fillWidth: true; Layout.fillHeight: true
            orientation: Qt.Vertical
            // Snap the first divider shut on release. Hiding the pane also
            // removes its handle, so references can start at the header.
            property real actionsHeightAtPress: 0
            onResizingChanged: {
                if (!root.canCollapseActions || root.actionsCollapsed) return
                if (resizing) {
                    actionsHeightAtPress = actionsArea.height
                } else if (actionsArea.height < Theme.control(48) && actionsArea.height < actionsHeightAtPress) {
                    root.actionsHidden = true
                    actionsArea.SplitView.preferredHeight = actionsHeightAtPress
                }
            }
            handle: Rectangle {
                objectName: "studySplitHandle"
                implicitHeight: 9; color: Theme.surface
                Rectangle { width: parent.width; height: 1; anchors.verticalCenter: parent.verticalCenter; color: Theme.line }
                Rectangle {
                    width: Theme.control(32); height: 3; radius: 2; anchors.centerIn: parent
                    color: SplitHandle.pressed || SplitHandle.hovered ? Theme.accent : Theme.muted
                    opacity: SplitHandle.pressed || SplitHandle.hovered ? 1 : 0.55
                }
                HoverHandler { cursorShape: Qt.SplitVCursor }
            }

            Flickable {
                id: actionsArea
                objectName: "studyActionsSection"
                visible: !root.actionsCollapsed
                SplitView.preferredHeight: root.customMode ? Math.min(contentHeight, split.height * .45)
                                           : root.workspaceType === "papers" ? contentHeight
                                           : root.briefingMode ? Math.max(Theme.control(172), contentHeight)
                                           : Theme.control(width >= 460 ? 138 : 178)
                SplitView.minimumHeight: root.canCollapseActions ? 0 : Math.min(Theme.control(104), split.height * .35)
                contentHeight: actionColumn.implicitHeight + 24
                clip: true; boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar {}
                ColumnLayout {
                    id: actionColumn
                    x: 16; y: 12; width: actionsArea.width - 32; spacing: 9
                    RowLayout {
                        id: actionsHeader
                        Layout.fillWidth: true
                        Text {
                            text: root.widget.actionsTitle || (root.briefingMode ? root.tr("制作早报", "Create briefing")
                                  : root.workspaceType === "study" ? root.tr("生成", "Create") : root.tr("操作", "Actions"))
                            textFormat: Text.PlainText; elide: Text.ElideRight; Layout.minimumWidth: 0
                            color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
                        }
                        Item { Layout.fillWidth: true }
                        ActionButton {
                            objectName: "studyRefreshReferences"
                            parent: root.actionsCollapsed ? collapsedTools : actionsHeader
                            glyph: "refresh-cw"; quiet: true
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            enabled: !root.filesBusy
                            hint: root.tr("刷新参考资料", "Refresh references")
                            Accessible.name: hint
                            onClicked: root.study.refreshFiles("reference")
                        }
                        BusyIndicator { visible: !!root.study.generating; running: visible; Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
                        Text {
                            visible: !!root.study.generating
                            Layout.maximumWidth: Math.max(0, actionsHeader.width - Theme.control(148))
                            elide: Text.ElideRight
                            text: !root.study.renderingBriefingVideo ? root.tr("正在生成…", "Generating…")
                                : root.study.briefingVideoPhase === "validate" ? root.tr("正在检查脚本…", "Checking script…")
                                : root.study.briefingVideoPhase.startsWith("ffmpeg:") ? "FFmpeg " + root.study.briefingVideoPhase.split(":")[1] + "%"
                                : root.study.briefingVideoPhase === "prepare" ? root.tr("正在准备视频组件…", "Preparing video tools…")
                                : root.study.briefingVideoPhase === "verify" ? root.tr("正在验证 FFmpeg…", "Verifying FFmpeg…")
                                : root.study.briefingVideoPhase === "speech" ? root.tr("正在配音…", "Narrating…")
                                : root.study.briefingVideoPhase === "music" ? root.tr("正在混合背景音乐…", "Mixing background music…")
                                : root.tr("HyperFrames 渲染中…", "Rendering with HyperFrames…")
                            color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                        }
                        ActionButton {
                            visible: root.study.renderingBriefingVideo
                            glyph: "x"; quiet: true
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            hint: root.tr("取消视频导出", "Cancel video export")
                            Accessible.name: hint
                            onClicked: root.study.cancelBriefingVideo()
                        }
                    }
                    Rectangle {
                        objectName: "coworkBuilderHint"
                        visible: root.customMode && (root.building || !root.actions.length)
                        Layout.fillWidth: true; implicitHeight: builderHint.implicitHeight + 20
                        radius: 9; color: Theme.accentBg
                        Text {
                            id: builderHint
                            x: 12; y: 10; width: parent.width - 24
                            text: root.building
                                ? root.tr("这是独立的搭建会话，沿用编程模式的工具和审批设置。可在对话里添加动作、调整工具或配置 MCP 和 Skill。修改对所有实例生效，关闭开关可回到原会话。",
                                          "This separate builder chat uses Coding tools and approvals. Ask to edit actions, tools, MCP servers or Skills for all instances. Switch off to return to your chat.")
                                : root.tr("打开搭建模式，在对话里添加第一个动作。", "Enable builder mode to add your first action in chat.")
                            color: Theme.accent; wrapMode: Text.Wrap; lineHeight: 1.35
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        }
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.customMode ? (root.width < 310 ? 1 : 2) : root.briefingMode ? 2 : (root.width >= 460 ? 3 : 2)
                        rowSpacing: 7; columnSpacing: 8
                        Repeater {
                            model: root.actions
                            delegate: ActionButton {
                                id: actionButton
                                required property var modelData
                                objectName: "studyGenerate_" + modelData.id
                                Layout.columnSpan: root.briefingMode && modelData.id === "video_briefing" ? 2 : 1
                                Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.minimumWidth: 70
                                Layout.preferredHeight: Theme.control(36)
                                glyph: modelData.icon; glyphColor: "transparent"
                                text: root.customMode ? actionLabel.elidedText : modelData.label
                                hint: root.customMode ? modelData.label : ""
                                TextMetrics {
                                    id: actionLabel
                                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                    text: actionButton.modelData.label; elide: Text.ElideRight; elideWidth: Math.max(12, actionButton.width - 48)
                                }
                                enabled: !!root.workspacePath && !backend.historyOnly
                                onClicked: root.customMode ? customSetup.begin(modelData) : setup.begin(modelData, root.sources)
                            }
                        }
                    }
                    Rectangle {
                        visible: root.briefingMode
                        objectName: "briefingAutoScheduleBar"
                        Layout.fillWidth: true
                        implicitHeight: schedRow.implicitHeight + 12
                        radius: 9
                        color: root.briefingScheduleEnabled ? Theme.accentBg : Theme.bg
                        border.color: root.briefingScheduleEnabled ? Theme.accent : Theme.line
                        RowLayout {
                            id: schedRow
                            anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 8; spacing: 6
                            Glyph {
                                name: "widget-alarm"
                                color: root.briefingScheduleEnabled ? Theme.accent : Theme.muted
                                Layout.preferredWidth: Theme.icon(15); Layout.preferredHeight: width
                            }
                            Text {
                                Layout.fillWidth: true; elide: Text.ElideRight
                                text: root.briefingScheduleSummary
                                color: root.briefingScheduleEnabled ? Theme.ink : Theme.muted
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                font.weight: root.briefingScheduleEnabled ? Font.Medium : Font.Normal
                            }
                            ActionButton {
                                objectName: "briefingEditSchedule"
                                quiet: true; text: root.tr("设置", "Edit")
                                Layout.preferredHeight: Theme.control(26)
                                enabled: !!root.workspacePath && !backend.historyOnly
                                onClicked: scheduleBriefingDialog.openFresh()
                            }
                            CheckBox {
                                objectName: "briefingScheduleToggle"
                                checked: root.briefingScheduleEnabled
                                enabled: !!root.workspacePath && !backend.historyOnly
                                Accessible.name: root.tr("定时自动出刊开关", "Auto-briefing schedule toggle")
                                onClicked: root.study.toggleBriefingSchedule(checked)
                            }
                        }
                    }
                }
            }

            Item {
                objectName: "studyReferencesSection"
                SplitView.preferredHeight: split.height * (root.actions.length ? .35 : .5)
                SplitView.minimumHeight: Math.min(Theme.control(128), split.height * .35)
                clip: true
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 16; spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: root.briefingMode
                                  ? root.tr("信息源 (" + root.enabledBriefingCount + "/" + root.briefingSources.length + ")",
                                            "Sources (" + root.enabledBriefingCount + "/" + root.briefingSources.length + ")")
                                  : root.widget.sourcesTitle || root.tr("参考资料", "References")
                            textFormat: Text.PlainText; elide: Text.ElideRight; Layout.minimumWidth: 0
                            color: Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold
                        }
                        Item { Layout.fillWidth: true }
                        ActionButton {
                            objectName: "studyOpenImageLibrary"
                            visible: !root.briefingMode
                            glyph: "image"; quiet: true
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            hint: root.tr("图片素材库", "Image library")
                            Accessible.name: hint
                            onClicked: {
                                root.study.refreshImages()
                                root.route = "assets"
                            }
                        }
                        ActionButton {
                            glyph: "folder"; quiet: true
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            hint: root.tr("打开 reference 文件夹", "Open reference folder")
                            Accessible.name: hint
                            onClicked: root.study.openFolder("reference")
                        }
                        CheckBox {
                            objectName: "studySelectAll"
                            visible: root.briefingMode ? root.briefingSources.length > 0 : root.sources.length > 0
                            text: root.tr("全选", "Select all")
                            checked: root.briefingMode
                                     ? (root.enabledBriefingCount === root.briefingSources.length && root.briefingSources.length > 0)
                                     : (root.selectedCount === root.sources.length && root.sources.length > 0)
                            onClicked: {
                                if (root.briefingMode) {
                                    root.study.toggleBriefingSource("", root.enabledBriefingCount !== root.briefingSources.length)
                                } else {
                                    referenceList.pendingScrollY = referenceList.contentY
                                    root.study.selectSource("", root.selectedCount !== root.sources.length)
                                }
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        ActionButton {
                            objectName: "briefingAddFeed"; visible: root.briefingMode
                            Layout.fillWidth: true; Layout.preferredWidth: 1
                            glyph: "plus"; text: root.tr("添加信息源", "Add feed")
                            onClicked: addFeedDialog.openFresh()
                        }
                        ActionButton {
                            objectName: "studyAddSource"; Layout.fillWidth: true; Layout.preferredWidth: 1
                            enabled: !root.study.importing && !root.study.refreshing
                            glyph: "plus"
                            text: root.study.importing ? root.tr("正在导入…", "Importing…")
                                  : root.briefingMode ? root.tr("本地参考", "Add file") : root.tr("添加来源", "Add source")
                            onClicked: { picker.owner = root.workspacePath; picker.open() }
                        }
                        ActionButton {
                            objectName: "studyCreateNote"; visible: !root.briefingMode
                            Layout.fillWidth: true; Layout.preferredWidth: 1
                            glyph: "edit"; text: root.tr("创建参考资料", "Create reference")
                            onClicked: setup.begin({id: "note", label: text, icon: "edit"}, root.sources)
                        }
                    }
                    Item {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        ListView {
                            id: briefingSourceList
                            objectName: "briefingSourceList"
                            visible: root.briefingMode
                            anchors.fill: parent; clip: true; spacing: 3
                            boundsBehavior: Flickable.StopAtBounds
                            model: briefingFeedModel
                            ScrollBar.vertical: ScrollBar {}
                            delegate: Rectangle {
                                id: feedRow
                                required property string feedId
                                required property string feedName
                                required property string feedKind
                                required property string feedKindTag
                                required property string feedDescription
                                required property string feedUrl
                                required property string feedRepo
                                required property string feedPrompt
                                required property string feedCategory
                                required property bool feedEnabled
                                required property bool feedCustom
                                readonly property bool menuTarget: briefingFeedMenu.selecting && briefingFeedMenu.target.feedId === feedId
                                width: ListView.view.width - 12
                                implicitHeight: feedRowLayout.implicitHeight + 6
                                radius: 7
                                color: menuTarget || (!briefingFeedMenu.selecting && feedHover.hovered) ? Theme.hover : "transparent"
                                HoverHandler { id: feedHover }
                                TapHandler {
                                    acceptedButtons: Qt.RightButton
                                    onTapped: point => briefingFeedMenu.show({
                                        feedId: feedRow.feedId,
                                        feedName: feedRow.feedName,
                                        feedKind: feedRow.feedKind,
                                        feedKindTag: feedRow.feedKindTag,
                                        feedDescription: feedRow.feedDescription,
                                        feedUrl: feedRow.feedUrl,
                                        feedRepo: feedRow.feedRepo,
                                        feedPrompt: feedRow.feedPrompt,
                                        feedCategory: feedRow.feedCategory,
                                        feedEnabled: feedRow.feedEnabled,
                                        feedCustom: feedRow.feedCustom
                                    }, feedRow.mapToItem(root, point.position.x, point.position.y))
                                }
                                RowLayout {
                                    id: feedRowLayout
                                    anchors.fill: parent; anchors.leftMargin: 2; anchors.rightMargin: 4
                                    spacing: 6
                                    CheckBox {
                                        objectName: "briefingFeedCheck_" + feedRow.feedId
                                        checked: feedRow.feedEnabled
                                        Accessible.name: feedRow.feedName
                                        onClicked: root.study.toggleBriefingSource(feedRow.feedId, checked)
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 1
                                        Text {
                                            Layout.fillWidth: true; elide: Text.ElideRight
                                            text: feedRow.feedName
                                            textFormat: Text.PlainText
                                            color: feedRow.feedEnabled ? Theme.ink : Theme.muted
                                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                            font.weight: feedRow.feedEnabled ? Font.Medium : Font.Normal
                                        }
                                        Text {
                                            visible: !!feedRow.feedDescription
                                            Layout.fillWidth: true; elide: Text.ElideRight
                                            text: feedRow.feedDescription
                                            textFormat: Text.PlainText; color: Theme.muted
                                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                                        }
                                    }
                                    Rectangle {
                                        radius: 5; color: (feedRow.feedKindTag === "Prompt" || feedRow.feedCustom) ? Theme.accentBg : Theme.hover
                                        implicitWidth: tagText.implicitWidth + 10; implicitHeight: 19
                                        Text {
                                            id: tagText; anchors.centerIn: parent
                                            text: feedRow.feedKindTag === "Prompt" ? root.tr("一句话", "Prompt")
                                                  : feedRow.feedCustom ? root.tr("自定义", "Custom") : feedRow.feedKindTag
                                            color: (feedRow.feedKindTag === "Prompt" || feedRow.feedCustom) ? Theme.accent : Theme.muted
                                            font.family: Theme.monoFont; font.pixelSize: Theme.font(10)
                                        }
                                    }
                                    ActionButton {
                                        visible: feedRow.feedCustom
                                        glyph: "x"; quiet: true
                                        Layout.preferredWidth: 24; Layout.preferredHeight: 24
                                        opacity: feedHover.hovered ? 1 : 0.45
                                        hint: root.tr("删除信息源", "Delete source")
                                        onClicked: confirm.ask("briefing_feed", feedRow.feedId, feedRow.feedName)
                                    }
                                }
                            }
                        }
                        ListView {
                            id: referenceList
                            objectName: "studySourceList"
                            visible: !root.briefingMode
                            property real pendingScrollY: -1
                            anchors.fill: parent; clip: true; reuseItems: true; spacing: 2
                            boundsBehavior: Flickable.StopAtBounds
                            model: root.sources
                            onModelChanged: {
                                if (pendingScrollY >= 0) {
                                    const targetY = pendingScrollY
                                    pendingScrollY = -1
                                    Qt.callLater(() => {
                                        referenceList.contentY = Math.max(0, Math.min(targetY, Math.max(0, referenceList.contentHeight - referenceList.height)))
                                    })
                                }
                            }
                            ScrollBar.vertical: ScrollBar {}
                            TapHandler {
                                acceptedButtons: Qt.RightButton
                                onTapped: point => {
                                    const content = referenceList.contentItem.mapFromItem(referenceList, point.position)
                                    if (referenceList.indexAt(content.x, content.y) < 0)
                                        referenceMenu.openAt(referenceList.mapToItem(root, point.position))
                                }
                            }
                            delegate: RowLayout {
                                id: reference
                                required property var modelData
                                readonly property bool menuTarget: fileMenu.selecting && fileMenu.folder === "reference"
                                                                   && fileMenu.target.id === modelData.id
                                width: ListView.view.width; spacing: 4
                                HoverHandler { id: hover }
                                TapHandler {
                                    acceptedButtons: Qt.RightButton
                                    onTapped: point => fileMenu.show("reference", reference.modelData,
                                                                     reference.mapToItem(root, point.position.x, point.position.y))
                                }
                                CheckBox {
                                    objectName: "studySourceCheck_" + reference.modelData.id
                                    checked: reference.modelData.selected
                                    Accessible.name: reference.modelData.title
                                    onClicked: {
                                        referenceList.pendingScrollY = referenceList.contentY
                                        root.study.selectSource(reference.modelData.id, checked)
                                    }
                                }
                                ItemDelegate {
                                    id: sourceButton
                                    objectName: "studyOpenSource_" + reference.modelData.id
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                    padding: 5
                                    background: Rectangle {
                                        radius: 7
                                        color: reference.menuTarget || !fileMenu.selecting && sourceButton.hovered ? Theme.hover : "transparent"
                                    }
                                    contentItem: RowLayout {
                                        spacing: 6
                                        Glyph { name: reference.modelData.kind === "note" ? "edit" : "file"; Layout.preferredWidth: Theme.icon(15); Layout.preferredHeight: width }
                                        Text {
                                            Layout.fillWidth: true; elide: Text.ElideMiddle
                                            text: reference.modelData.kind === "note"
                                                  ? reference.modelData.title + reference.modelData.name.slice(reference.modelData.name.lastIndexOf("."))
                                                  : reference.modelData.name
                                            textFormat: Text.PlainText; color: Theme.ink
                                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                        }
                                    }
                                    onClicked: root.openSource(reference.modelData)
                                }
                                ActionButton {
                                    glyph: "more"; quiet: true
                                    Layout.preferredWidth: 28; Layout.preferredHeight: 28
                                    opacity: reference.menuTarget || !fileMenu.selecting && (hover.hovered || activeFocus) ? 1 : 0
                                    hint: root.tr("文件操作", "File actions")
                                    Accessible.name: hint
                                    onClicked: fileMenu.show("reference", reference.modelData, mapToItem(root, 0, height))
                                }
                            }
                        }
                        Text {
                            anchors.centerIn: parent; width: parent.width
                            visible: !root.briefingMode && root.sources.length === 0
                            horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                            text: root.study.importing ? root.tr("正在导入资料…", "Importing references…") : root.tr("添加文件或创建参考资料", "Add files or create a reference")
                            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        }
                    }
                }
                DropArea {
                    id: referenceDrop
                    objectName: "studySourceDrop"
                    anchors.fill: parent
                    enabled: !root.study.importing && !root.study.refreshing
                    onEntered: drag => drag.accepted = drag.hasUrls && drag.urls.every(url => String(url).startsWith("file:"))
                    onDropped: drop => {
                        if (!drop.hasUrls) return
                        root.study.addFiles(drop.urls.map(url => String(url)))
                        drop.accept(Qt.CopyAction)
                    }
                }
                Rectangle {
                    anchors.fill: parent; anchors.margins: 7
                    color: Theme.accentBg; border.color: Theme.accent; radius: 8
                    visible: referenceDrop.containsDrag
                    Column {
                        anchors.centerIn: parent; spacing: 9
                        Glyph {
                            anchors.horizontalCenter: parent.horizontalCenter
                            name: "file"; width: Theme.icon(24); height: width; color: Theme.accent
                        }
                        Text {
                            text: root.tr("松开添加到参考资料", "Drop to add references")
                            color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                        }
                    }
                }
            }

            Item {
                objectName: "studyArtifactsSection"
                SplitView.fillHeight: true
                SplitView.minimumHeight: Math.min(Theme.control(84), split.height * .26)
                clip: true
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 16; spacing: 9
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: root.widget.artifactsTitle || root.tr("产物", "Artifacts"); color: Theme.ink
                            textFormat: Text.PlainText; elide: Text.ElideRight; Layout.minimumWidth: 0
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold
                        }
                        ActionButton {
                            objectName: "studyRefreshArtifacts"
                            glyph: "refresh-cw"; quiet: true
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            enabled: !root.filesBusy
                            hint: root.tr("刷新产物", "Refresh artifacts")
                            Accessible.name: hint
                            onClicked: root.study.refreshFiles("output")
                        }
                        ActionButton {
                            glyph: "folder"; quiet: true
                            Layout.preferredWidth: 28; Layout.preferredHeight: 28
                            hint: root.tr("打开 output 文件夹", "Open output folder")
                            Accessible.name: hint
                            onClicked: root.study.openFolder("output")
                        }
                    }
                    Item {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        ListView {
                            objectName: "studyArtifactList"
                            anchors.fill: parent; clip: true; reuseItems: true; spacing: 6
                            boundsBehavior: Flickable.StopAtBounds
                            model: root.study.artifacts
                            ScrollBar.vertical: ScrollBar {}
                            delegate: RowLayout {
                                id: artifact
                                width: ListView.view.width
                                required property var modelData
                                readonly property bool menuTarget: fileMenu.selecting && fileMenu.folder === "output"
                                                                   && fileMenu.target.id === modelData.id
                                readonly property var format: root.customMode ? null : root.actions.find(item => item.id === modelData.kind)
                                readonly property int suffixIndex: modelData.name.lastIndexOf(".")
                                readonly property string typeLabel: format ? format.label : suffixIndex > 0
                                                                    ? modelData.name.slice(suffixIndex + 1).toUpperCase() : root.tr("文件", "File")
                                readonly property string title: {
                                    const named = modelData.title || modelData.name
                                    if (named === modelData.name && suffixIndex > 0) return named.slice(0, suffixIndex)
                                    const end = " · " + typeLabel
                                    return named.endsWith(end) ? named.slice(0, -end.length) : named
                                }
                                HoverHandler { id: hoverArtifact }
                                TapHandler {
                                    acceptedButtons: Qt.RightButton
                                    onTapped: point => fileMenu.show("output", artifact.modelData,
                                                                     artifact.mapToItem(root, point.position.x, point.position.y))
                                }
                                ItemDelegate {
                                    id: artifactButton
                                    objectName: "studyOpenArtifact_" + artifact.modelData.id
                                    Layout.fillWidth: true; Layout.minimumWidth: 0; padding: 8
                                    background: Rectangle {
                                        radius: 8; border.color: Theme.line
                                        color: artifact.menuTarget || !fileMenu.selecting && artifactButton.hovered ? Theme.hover : Theme.surface
                                    }
                                    contentItem: RowLayout {
                                        spacing: 9
                                        Glyph {
                                            name: artifact.format ? artifact.format.icon : "file"
                                            color: artifact.format ? "transparent" : Theme.muted
                                            Layout.preferredWidth: Theme.icon(18); Layout.preferredHeight: width
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true; spacing: 2
                                            Text {
                                                Layout.fillWidth: true; text: artifact.typeLabel + " · " + artifact.title
                                                textFormat: Text.PlainText; elide: Text.ElideRight; color: Theme.ink
                                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: artifact.modelData.name
                                                textFormat: Text.PlainText; elide: Text.ElideMiddle; color: Theme.muted
                                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                                            }
                                        }
                                        Glyph { name: "chevron-right"; Layout.preferredWidth: Theme.icon(13); Layout.preferredHeight: width }
                                    }
                                    onClicked: root.openArtifact(artifact.modelData.id)
                                }
                                ActionButton {
                                    glyph: "more"; quiet: true
                                    Layout.preferredWidth: 28; Layout.preferredHeight: 28
                                    opacity: artifact.menuTarget || !fileMenu.selecting && (hoverArtifact.hovered || activeFocus) ? 1 : 0
                                    hint: root.tr("文件操作", "File actions")
                                    Accessible.name: hint
                                    onClicked: fileMenu.show("output", artifact.modelData, mapToItem(root, 0, height))
                                }
                            }
                        }
                        Text {
                            anchors.centerIn: parent; width: parent.width
                            visible: root.study.artifacts.length === 0
                            text: root.tr("暂无产物", "No artifacts yet")
                            horizontalAlignment: Text.AlignHCenter; color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        }
                    }
                }
            }
        }

        Loader {
            id: childPage
            Layout.fillWidth: true; Layout.fillHeight: true
            active: root.route !== "home"; visible: active
            sourceComponent: !active ? null : root.route === "assets" ? assetsPage : artifactPage
        }
    }

    StudySetup { id: setup; study: root.study }
    CoworkActionSetup { id: customSetup; study: root.study }
    Component {
        id: assetsPage
        Item {
            StudyImageLibrary {
                anchors.fill: parent; anchors.margins: 14
                library: root.study.images
                language: backend.language
            }
        }
    }
    Component {
        id: artifactPage
        ColumnLayout {
            spacing: 8
            RowLayout {
                Layout.fillWidth: true; Layout.leftMargin: 16; Layout.rightMargin: 16; Layout.topMargin: 14
                Text {
                    Layout.fillWidth: true
                    text: root.current.title || ""; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(17); font.weight: Font.DemiBold
                }
                ActionButton {
                    objectName: "studyOpenPdfExternal"
                    visible: !!root.current.pdfPreview
                    quiet: true; glyph: "external-link"
                    text: root.tr("打开原文件", "Open original file")
                    onClicked: backend.openChatboxPath(root.current.path, false)
                }
                ActionButton {
                    objectName: "studyOpenPresentation"
                    visible: !!root.current.entryPath
                    quiet: true; glyph: "external-link"
                    text: root.current.kind === "slides" ? root.tr("在浏览器中演示", "Present in browser")
                          : root.tr("在浏览器中打开", "Open in browser")
                    onClicked: backend.openChatboxPath(root.current.entryPath, false)
                }
            }
            Loader {
                Layout.fillWidth: true; Layout.fillHeight: true
                sourceComponent: root.current.kind === "quiz" ? quizPage : root.current.imageUrl ? imagePage
                                 : root.current.videoUrl ? videoPage : documentPage
            }
        }
    }
    Component {
        id: quizPage
        StudyQuiz {
            questions: root.current.questions || []
            study: root.study
            artifactId: root.current.id || ""
        }
    }
    Component {
        id: imagePage
        Image {
            source: root.current.imageUrl || ""
            sourceSize: Qt.size(1280, 1280)
            asynchronous: true; fillMode: Image.PreserveAspectFit
        }
    }
    Component {
        id: videoPage
        ColumnLayout {
            spacing: 8
            MediaPlayer {
                id: player
                source: root.current.videoUrl || ""
                videoOutput: video
                audioOutput: AudioOutput {}
            }
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true
                color: "#171b22"
                VideoOutput { id: video; anchors.fill: parent }
            }
            RowLayout {
                Layout.fillWidth: true; Layout.leftMargin: 12; Layout.rightMargin: 12
                ActionButton {
                    quiet: true
                    text: player.playbackState === MediaPlayer.PlayingState ? root.tr("暂停", "Pause") : root.tr("播放", "Play")
                    onClicked: player.playbackState === MediaPlayer.PlayingState ? player.pause() : player.play()
                }
                Slider {
                    Layout.fillWidth: true; to: player.duration || 1; value: player.position
                    enabled: player.seekable
                    onMoved: player.position = value
                }
            }
            Text {
                Layout.fillWidth: true; Layout.leftMargin: 14
                visible: !!player.errorString; text: player.errorString; wrapMode: Text.Wrap; color: Theme.muted
            }
        }
    }
    Component {
        id: documentPage
        DocumentSurface {
            objectName: "studyDocumentSurface"
            preview: root.study.preview
            webviewAvailable: root.current.pdfPreview ? backend.webviewAvailable : root.study.webviewAvailable
            browserAllowed: root.browserAllowed
            showBrowserNavigation: ["map", "report", "research"].includes(root.current.kind)
        }
    }
}
