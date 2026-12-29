import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Popup {
    id: setup
    objectName: "studySetup"
    required property var study
    readonly property string workspacePath: study.workspacePath
    property string kind: ""
    property string heading: ""
    property string glyph: ""
    property var sources: []
    property var selected: []
    property var briefingFeeds: []
    property var briefingSelected: []
    property var questionTypes: ["single", "multiple"]
    property var attachmentUrls: []
    readonly property bool note: kind === "note"
    readonly property bool quiz: kind === "quiz"
    readonly property bool research: kind === "research"
    readonly property bool video: kind === "video"
    readonly property bool videoBriefing: kind === "video_briefing"
    readonly property bool briefingAction: videoBriefing || ["daily_broadsheet", "deep_briefing", "quick_flash", "oss_radar"].includes(kind)
    readonly property bool deepBriefing: kind === "deep_briefing"
    property var briefingVideo: ({})
    readonly property string missingRenderTools: [
        briefingVideo.installed ? "" : "HyperFrames",
        briefingVideo.hasEncoder ? "" : tr("FFmpeg（约 119 MB）", "FFmpeg (~119 MB)")
    ].filter(Boolean).join(tr(" 和 ", " and "))
    readonly property var briefingVoices: (briefingVideo.voices || []).map(row => ({
        value: row.key, label: (backend.language === "en" ? row.name : row.nameZh || row.name) + " · " + row.providerName
    }))
    readonly property bool documentAction: ["word", "excel", "powerpoint", "html"].includes(kind)
    readonly property bool translation: kind === "translate"
    readonly property bool requiresSetup: translation && !study.translationReady
    readonly property bool acceptsAttachments: note || documentAction || translation || briefingAction
    readonly property var languages: [
        {value: "auto", label: videoBriefing ? tr("跟随界面", "Same as app") : tr("跟随对话", "Same as chat")},
        {value: "zh", label: tr("中文（简体）", "Simplified Chinese")},
        {value: "en", label: "English"},
        {value: "ja", label: "日本語"}
    ]

    parent: Overlay.overlay
    modal: true
    focus: true
    padding: 20
    width: Math.min(620, parent.width - 48)
    height: Math.min(note ? 478 : quiz ? 605 : videoBriefing ? 582 : 470, parent.height - 50)
    x: Math.round((parent.width - width) / 2)
    y: Math.round((parent.height - height) / 2)
    closePolicy: Popup.CloseOnEscape
    background: Rectangle { color: Theme.surface; border.color: attachmentDrop.containsDrag ? Theme.accent : Theme.line; radius: 14 }
    Overlay.modal: Rectangle { color: Qt.alpha(Theme.ink, 0.25) }
    onWorkspacePathChanged: if (opened) close()
    Connections {
        target: backend.localCapabilities
        enabled: setup.opened && setup.videoBriefing
        function onAssetsChanged() { setup.refreshVideo() }
        function onOperationFinished() { setup.refreshVideo() }
    }

    function tr(zh, en) { return backend.language === "en" ? en : zh }
    function refreshVideo() {
        const selectedVoice = briefingNarrator.currentValue
        briefingVideo = study.briefingVideoOptions()
        briefingNarrator.currentIndex = Math.max(0, briefingVoices.findIndex(row => row.value === selectedVoice))
    }
    function begin(action, references) {
        kind = action.id
        heading = action.label
        glyph = action.icon
        sources = translation ? references.filter(row => row.name.toLowerCase().endsWith(".pdf")) : references.slice()
        selected = note ? [] : sources.filter(row => row.selected).map(row => row.id)
        briefingFeeds = briefingAction ? (study.briefingSources || []).slice() : []
        briefingSelected = briefingFeeds.filter(row => row.enabled).map(row => row.id)
        if (videoBriefing) {
            briefingVideo = study.briefingVideoOptions()
            briefingNarrator.currentIndex = 0
        }
        questionTypes = ["single", "multiple"]
        attachmentUrls = []
        language.currentIndex = 0
        first.currentIndex = (research || deepBriefing) ? 0 : 1
        second.currentIndex = (kind === "report" || research || deepBriefing || kind === "oss_radar") ? 0 : 1
        withImages.checked = false
        topic.text = ""
        refList.visible = false
        form.contentItem.contentY = 0
        open()
        if (note || research || video || documentAction || deepBriefing) topic.forceActiveFocus()
    }
    function setSelected(items, value, checked) {
        return checked ? items.concat(value) : items.filter(item => item !== value)
    }
    function addFiles(urls) {
        const local = urls.map(url => url.toString()).filter(url => url.startsWith("file:")
            && (!translation || filename(url).toLowerCase().endsWith(".pdf")))
        if (!local.length) return false
        const added = attachmentUrls.slice()
        local.forEach(url => {
            if (!added.includes(url)) added.push(url)
        })
        attachmentUrls = added
        return true
    }
    function filename(url) {
        const name = url.slice(url.lastIndexOf("/") + 1)
        try { return decodeURIComponent(name) } catch (error) { return name }
    }
    function submit() {
        const settings = {
            language: language.currentValue, topic: topic.text,
            sourceIds: selected, attachmentUrls: attachmentUrls
        }
        if (quiz) {
            settings.count = first.currentValue
            settings.difficulty = second.currentValue
            settings.types = questionTypes.slice()
            settings.images = withImages.checked ? "on" : "off"
        } else if (kind === "slides") {
            settings.pages = first.currentValue
            settings.minutes = second.currentValue
        } else if (kind === "map") {
            settings.depth = first.currentValue
            settings.structure = second.currentValue
        } else if (research) {
            settings.depth = first.currentValue
            settings.scope = second.currentValue
        } else if (video) {
            settings.seconds = first.currentValue
        } else if (kind === "report") {
            settings.length = first.currentValue
            settings.audience = second.currentValue
        } else if (briefingAction) {
            settings.briefingSourceIds = briefingSelected.slice()
            if (videoBriefing) {
                settings.window = first.currentValue
                settings.length = second.currentValue
                settings.briefingVideoVoice = briefingNarrator.currentValue
            } else if (kind === "daily_broadsheet") {
                settings.window = first.currentValue
                settings.density = second.currentValue
            } else if (kind === "deep_briefing") {
                settings.depth = first.currentValue
                settings.scope = second.currentValue
            } else if (kind === "quick_flash") {
                settings.window = first.currentValue
                settings.count = second.currentValue
            } else if (kind === "oss_radar") {
                settings.window = first.currentValue
                settings.comparison = second.currentValue
            }
        }
        if (study.generate(kind, settings)) close()
    }

    FileDialog {
        id: attachments
        title: setup.tr("添加参考资料素材", "Attach reference material")
        fileMode: FileDialog.OpenFiles
        nameFilters: setup.translation ? ["PDF (*.pdf)"] : [setup.tr("所有文件 (*)", "All files (*)")]
        onAccepted: if (setup.opened && setup.acceptsAttachments) setup.addFiles(selectedFiles)
    }

    contentItem: Item {
        ColumnLayout {
            anchors.fill: parent
            spacing: 12
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Rectangle {
                    Layout.preferredWidth: 34; Layout.preferredHeight: 34
                    color: setup.note ? Theme.accentBg : Theme.hover; radius: 8
                    Glyph {
                        anchors.centerIn: parent
                        name: setup.glyph; color: setup.note ? Theme.accent : Theme.iconMuted
                        softTint: !setup.note
                        width: 20; height: width
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: setup.heading
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(18); font.weight: Font.DemiBold
                }
                ActionButton {
                    glyph: "x"; quiet: true; Layout.preferredWidth: 34; Layout.preferredHeight: 34
                    Accessible.name: setup.tr("关闭", "Close")
                    onClicked: setup.close()
                }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
            ScrollView {
                id: form
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                clip: true
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ColumnLayout {
                    width: form.availableWidth - 1
                    spacing: 12

                    GridLayout {
                        visible: !setup.note && !setup.documentAction && !setup.translation
                        Layout.fillWidth: true
                        columns: width >= 490 ? 3 : 2
                        columnSpacing: 12
                        rowSpacing: 10
                        Setting {
                            id: first
                            objectName: "studySetupPrimary"
                            title: setup.research || setup.deepBriefing ? setup.tr("研究深度", "Research depth")
                                 : setup.briefingAction ? setup.tr("时间范围", "Time window")
                                 : setup.video ? setup.tr("视频时长", "Video duration")
                                 : setup.quiz ? setup.tr("题目数量", "Questions") : setup.kind === "slides" ? setup.tr("页数", "Slides")
                                 : setup.kind === "map" ? setup.tr("层级", "Depth") : setup.tr("篇幅", "Length")
                            model: setup.research || setup.deepBriefing ? [
                                     {value: "standard", label: setup.tr("标准", "Standard")},
                                     {value: "extended", label: setup.tr("深入", "Extended")}
                                 ] : setup.briefingAction ? [
                                     {value: 24, label: setup.tr("近 24 小时", "Past 24h")},
                                     {value: 48, label: setup.tr("近 48 小时", "Past 48h")},
                                     {value: 168, label: setup.tr("近 7 天", "Past 7 days")}
                                 ] : setup.video ? [15, 30, 60, 90].map(value => ({value, label: setup.tr(value + " 秒", value + " s")}))
                                 : setup.quiz ? [4, 6, 10, 15].map(value => ({value, label: setup.tr(value + " 题", String(value))}))
                                 : setup.kind === "slides" ? [5, 8, 12, 16].map(value => ({value, label: setup.tr(value + " 页", String(value))}))
                                 : setup.kind === "map" ? [2, 3, 4].map(value => ({value, label: setup.tr(value + " 层", String(value))}))
                                 : [
                                     {value: "brief", label: setup.tr("精简", "Brief")},
                                     {value: "standard", label: setup.tr("标准", "Standard")},
                                     {value: "detailed", label: setup.tr("详尽", "Detailed")}
                                 ]
                        }
                        Setting {
                            id: second
                            objectName: "studySetupSecondary"
                            visible: !setup.video
                            title: setup.videoBriefing ? setup.tr("篇幅", "Length")
                                 : setup.research ? setup.tr("研究范围", "Research scope")
                                 : setup.deepBriefing ? setup.tr("信息范围", "Source scope")
                                 : setup.kind === "daily_broadsheet" ? setup.tr("篇幅深度", "Edition density")
                                 : setup.kind === "quick_flash" ? setup.tr("速览条数", "Item count")
                                 : setup.kind === "oss_radar" ? setup.tr("图表风格", "Visual style")
                                 : setup.quiz ? setup.tr("难度", "Difficulty") : setup.kind === "slides" ? setup.tr("演示时长", "Duration")
                                 : setup.kind === "map" ? setup.tr("布局", "Layout") : setup.tr("读者", "Audience")
                            model: setup.videoBriefing ? [
                                        {value: "brief", label: setup.tr("精简（约 30–60 秒）", "Brief (about 30–60 s)")},
                                        {value: "standard", label: setup.tr("标准（约 1–2 分钟）", "Standard (about 1–2 min)")},
                                        {value: "detailed", label: setup.tr("详细（约 2–4 分钟）", "Detailed (about 2–4 min)")}
                                    ] : setup.research ? [
                                        {value: "web", label: setup.tr("网页与参考资料", "Web and references")},
                                        {value: "files", label: setup.tr("仅参考资料", "References only")}
                                    ] : setup.deepBriefing ? [
                                        {value: "web", label: setup.tr("联网 + 已选信息源", "Web + selected feeds")},
                                        {value: "sources", label: setup.tr("仅已选信息源与本地资料", "Selected feeds & files only")}
                                    ] : setup.kind === "daily_broadsheet" ? [
                                        {value: "brief", label: setup.tr("精简（8–10 篇）", "Brief (8–10)")},
                                        {value: "standard", label: setup.tr("标准（12–16 篇）", "Standard (12–16)")},
                                        {value: "detailed", label: setup.tr("详尽（18+ 篇）", "Detailed (18+)")}
                                    ] : setup.kind === "quick_flash" ? [
                                        {value: 5, label: setup.tr("5 条要点", "5 items")},
                                        {value: 8, label: setup.tr("8 条要点", "8 items")},
                                        {value: 10, label: setup.tr("10 条要点", "10 items")}
                                    ] : setup.kind === "oss_radar" ? [
                                        {value: "charts", label: setup.tr("包含横评图表", "With comparison charts")},
                                        {value: "standard", label: setup.tr("标准图文", "Standard illustrated")}
                                    ] : setup.quiz ? [
                                         {value: "easy", label: setup.tr("基础", "Easy")},
                                         {value: "medium", label: setup.tr("中等", "Medium")},
                                         {value: "hard", label: setup.tr("进阶", "Advanced")}
                                     ] : setup.kind === "slides" ? [5, 10, 15, 20].map(value => ({value, label: setup.tr(value + " 分钟", value + " min")}))
                                     : setup.kind === "map" ? [
                                         {value: "two-sided", label: setup.tr("双侧", "Two-sided")},
                                         {value: "tree", label: setup.tr("树状", "Tree")}
                                     ] : [
                                         {value: "general", label: setup.tr("通用", "General")},
                                         {value: "student", label: setup.tr("学习者", "Learners")},
                                         {value: "technical", label: setup.tr("技术读者", "Technical")}
                                     ]
                        }
                        Setting {
                            Layout.columnSpan: parent.columns === 2 && !setup.video ? 2 : 1
                            id: language
                            objectName: "studySetupLanguage"
                            title: setup.videoBriefing ? setup.tr("播报语言", "Narration language") : setup.tr("语言", "Language")
                            model: setup.languages
                        }
                    }

                    FormLabel { visible: setup.quiz; text: setup.tr("题目类型", "Question types") }
                    Flow {
                        visible: setup.quiz
                        Layout.fillWidth: true
                        spacing: 7
                        Repeater {
                            model: [
                                {value: "single", label: setup.tr("单选题", "Single choice")},
                                {value: "multiple", label: setup.tr("多选题", "Multiple choice")},
                                {value: "fill", label: setup.tr("填空题", "Fill in the blank")},
                                {value: "short", label: setup.tr("简答题", "Short answer")}
                            ]
                            delegate: ActionButton {
                                required property var modelData
                                objectName: "studyQuestionType_" + modelData.value
                                checkable: true
                                checked: setup.questionTypes.includes(modelData.value)
                                text: modelData.label
                                glyph: checked ? "check" : ""
                                height: Theme.control(34)
                                background: Rectangle {
                                    radius: 8
                                    color: parent.checked ? Theme.accentBg : parent.interactionHovered ? Theme.hover : Theme.surface
                                    border.color: parent.checked ? Theme.accent : Theme.line
                                }
                                onClicked: setup.questionTypes = setup.setSelected(setup.questionTypes, modelData.value, checked)
                            }
                        }
                    }
                    ColumnLayout {
                        visible: setup.videoBriefing
                        Layout.fillWidth: true
                        spacing: 6
                        Setting {
                            id: briefingNarrator
                            objectName: "briefingNarrator"
                            visible: setup.briefingVoices.length > 0
                            title: setup.tr("播音员", "Narrator")
                            model: setup.briefingVoices
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                objectName: "briefingVideoStatus"
                                Layout.fillWidth: true
                                wrapMode: Text.Wrap
                                color: Theme.muted
                                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                text: !setup.briefingVideo.supported
                                    ? setup.tr("视频早报目前支持 Windows x64。", "Video briefings require Windows x64.")
                                    : !setup.briefingVoices.length
                                    ? setup.tr("请先安装一个本地语音合成引擎并部署音色。", "Install a local speech engine and deploy a voice first.")
                                    : !setup.briefingVideo.hasBrowser
                                    ? setup.tr("请先安装 Chrome 或 Edge，供 HyperFrames 渲染视频。", "Install Chrome or Edge for HyperFrames to render video.")
                                    : !setup.briefingSelected.length && !setup.selected.length && !setup.attachmentUrls.length && !topic.text.trim()
                                    ? setup.tr("请至少选择一个信息源、添加资料或填写主题。", "Choose a source, add a reference or enter a topic.")
                                    : setup.missingRenderTools
                                    ? setup.tr("开始制作后，智能体会自动部署 %1，无需手动安装或重启。", "Your agent will set up %1 when you start. No manual install or restart needed.").arg(setup.missingRenderTools)
                                    : setup.tr("本地渲染已就绪。带配音和字幕的 MP4 将保存到产物。", "Ready to render. The narrated, captioned MP4 will appear in Artifacts.")
                            }
                            ActionButton {
                                objectName: "briefingVideoManage"
                                visible: !!setup.briefingVideo.supported
                                quiet: true
                                text: !setup.briefingVoices.length ? setup.tr("配置播音员", "Set up voice") : setup.tr("管理组件", "Manage tools")
                                onClicked: Window.window.openLocalCapabilities(setup.briefingVoices.length ? "presentation-video" : "speech-output")
                            }
                        }
                    }
                    CheckBox {
                        id: withImages
                        visible: setup.quiz
                        text: setup.tr("包含参考资料中的图片", "Include images from references")
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        visible: setup.briefingAction ? setup.briefingFeeds.length > 0 : (setup.sources.length > 0 || !setup.note && !setup.research)
                        FormLabel { Layout.fillWidth: true; text: setup.briefingAction ? setup.tr("本期采用的信息源", "Briefing sources") : setup.tr("来源", "Sources") }
                        ActionButton {
                            objectName: "studyChooseSources"
                            height: Theme.control(32)
                            text: setup.briefingAction
                                  ? setup.tr(setup.briefingSelected.length + " 个信息源", setup.briefingSelected.length + " feeds selected")
                                  : setup.tr(setup.selected.length + " 个来源", setup.selected.length + " selected")
                            glyph: refList.visible ? "chevron-up" : "chevron-down"
                            enabled: setup.briefingAction ? setup.briefingFeeds.length > 0 : setup.sources.length > 0
                            onClicked: refList.visible = !refList.visible
                        }
                    }
                    ScrollView {
                        id: refList
                        visible: false
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(148, refRows.implicitHeight + 10)
                        contentWidth: availableWidth
                        clip: true
                        Column {
                            id: refRows
                            width: refList.availableWidth
                            Repeater {
                                model: setup.briefingAction ? setup.briefingFeeds : setup.sources
                                delegate: CheckBox {
                                    required property var modelData
                                    width: refRows.width
                                    text: setup.briefingAction ? (modelData.name + "  [" + modelData.kindTag + "]") : modelData.title
                                    checked: setup.briefingAction ? setup.briefingSelected.includes(modelData.id) : setup.selected.includes(modelData.id)
                                    onClicked: {
                                        if (setup.briefingAction)
                                            setup.briefingSelected = setup.setSelected(setup.briefingSelected, modelData.id, checked)
                                        else
                                            setup.selected = setup.setSelected(setup.selected, modelData.id, checked)
                                    }
                                }
                            }
                        }
                        background: Rectangle { radius: 8; color: Theme.bg; border.color: Theme.line }
                    }

                    FormLabel {
                        text: setup.research ? setup.tr("研究问题", "Research question")
                             : setup.deepBriefing ? setup.tr("专题研究主题与目标", "Deep-dive topic & goal")
                             : setup.briefingAction ? setup.tr("定制要求 / 关注关键词（可选）", "Custom instructions or focus keywords (optional)")
                             : setup.note ? setup.tr("内容或整理要求", "Content or instructions")
                             : setup.translation ? setup.tr("翻译要求（可选）", "Translation instructions (optional)")
                             : setup.documentAction ? setup.tr("生成要求", "Document instructions")
                             : setup.tr("主题或重点（可选）", "Topic or emphasis (optional)")
                    }
                    ScrollView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: setup.note ? 108 : 90
                        contentWidth: availableWidth
                        clip: true
                        TextArea {
                            id: topic
                            objectName: "studySetupTopic"
                            placeholderText: setup.research ? setup.tr("例如：有哪些证据支持间隔复习？不同研究的条件有何区别？", "For example, what evidence supports spaced practice, and under what conditions?")
                                             : setup.deepBriefing ? setup.tr("例如：围绕本地桌面多智能体框架演进做一期带引文的深度早报", "e.g., Deep-dive briefing on local desktop multi-agent architectures with citations")
                                             : setup.kind === "oss_radar" ? setup.tr("例如：重点对比 Rust/Python 桌面 Agent 与 MCP 网关项目，突出 Umeko 新功能", "e.g., Compare Rust/Python desktop agents and MCP gateways alongside Umeko updates")
                                             : setup.briefingAction ? setup.tr("例如：重点关注 AI Coding Agent 与多模态模型，过滤招聘与营销广告，风格偏八奈见吐槽", "e.g., Focus on AI coding agents and multimodal models, filter out hiring posts")
                                             : setup.note ? setup.tr("输入内容，或拖入、粘贴文件…", "Enter content, or drop or paste files…")
                                             : setup.translation ? setup.tr("例如：保留术语缩写和公式", "For example, preserve abbreviations and formulas")
                                             : setup.documentAction ? setup.tr("描述你想生成的文档", "Describe the document to create")
                                             : setup.quiz ? setup.tr("例如：重点考查概念的适用条件和容易混淆的地方", "For example, focus on common misconceptions")
                                             : setup.tr("例如：聚焦可操作的练习和复习安排", "For example, focus on practical exercises")
                            color: Theme.ink; placeholderTextColor: Theme.muted
                            textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap; selectByMouse: true
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
                            padding: 11
                            Keys.onPressed: event => {
                                if (setup.acceptsAttachments && event.matches(StandardKey.Paste) && setup.addFiles(setup.study.clipboardFiles()))
                                    event.accepted = true
                            }
                            onTextChanged: if (length > 8000) remove(8000, length)
                            background: Rectangle { color: Theme.bg; border.color: topic.activeFocus ? Theme.accent : Theme.line; radius: 8 }
                        }
                    }

                    RowLayout {
                        visible: setup.acceptsAttachments
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                        Text {
                            Layout.fillWidth: true
                            text: setup.translation ? "PDF" : setup.note ? "Markdown" : ""; color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        }
                        ActionButton {
                            objectName: "studyAttachNote"
                            Layout.preferredHeight: Theme.control(36)
                            glyph: "plus"; text: setup.tr("添加附件", "Attach files")
                            onClicked: attachments.open()
                        }
                    }
                    Flow {
                        visible: setup.acceptsAttachments && setup.attachmentUrls.length > 0
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            model: setup.attachmentUrls
                            delegate: ActionButton {
                                required property string modelData
                                readonly property string filename: setup.filename(modelData)
                                text: filename.length > 26 ? filename.slice(0, 25) + "…" : filename
                                glyph: "x"; height: Theme.control(30)
                                Accessible.name: setup.tr("移除附件 ", "Remove attachment ") + filename
                                onClicked: setup.attachmentUrls = setup.setSelected(setup.attachmentUrls, modelData, false)
                            }
                        }
                    }
                    Text {
                        visible: setup.requiresSetup
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                        text: setup.tr("首次部署需要翻译引擎、约 72 MB 的版面权重和官方 Skill。各论文翻译实例共用安装，可复用已校验的本机权重。",
                                       "First-time setup requires the translation engine, about 72 MB of layout weights, and the official Skill. Paper Translator instances share the installation and can reuse verified local weights.")
                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: Theme.line }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: setup.tr("取消", "Cancel"); onClicked: setup.close() }
                ActionButton {
                    objectName: "studyConfirmGeneration"; primary: true
                    text: setup.research ? setup.tr("开始研究", "Start research")
                          : setup.videoBriefing ? setup.tr("开始制作视频早报", "Create video briefing")
                          : setup.briefingAction ? setup.tr("开始制作早报", "Create briefing")
                          : setup.note ? setup.tr("生成参考资料", "Generate reference")
                          : setup.translation ? (setup.requiresSetup && !setup.selected.length && !setup.attachmentUrls.length
                              ? setup.tr("部署翻译引擎", "Set up translator") : setup.tr("开始翻译", "Translate"))
                          : setup.tr("生成", "Generate")
                    enabled: !backend.busy && !setup.study.generating && !setup.study.importing && !setup.study.refreshing
                             && (setup.selected.length > 0 || setup.research && second.currentValue === "web"
                                 || setup.briefingAction && (setup.briefingSelected.length > 0 || setup.selected.length > 0 || topic.text.trim().length > 0)
                                 || setup.video && topic.text.trim().length > 0
                                 || (setup.note || setup.documentAction) && topic.text.trim().length > 0
                                 || setup.acceptsAttachments && setup.attachmentUrls.length > 0 || setup.requiresSetup)
                             && (!setup.research || topic.text.trim().length > 0)
                             && (!setup.deepBriefing || topic.text.trim().length > 0)
                             && (!setup.videoBriefing || setup.briefingVideo.supported
                                 && setup.briefingVideo.hasBrowser && !!briefingNarrator.currentValue)
                             && (!setup.quiz || setup.questionTypes.length > 0)
                    onClicked: setup.submit()
                }
            }
        }
        DropArea {
            id: attachmentDrop
            objectName: "studyReferenceCreationDrop"
            anchors.fill: parent
            enabled: setup.opened && setup.acceptsAttachments
            onEntered: drag => {
                drag.accepted = drag.hasUrls && drag.urls.some(url => String(url).startsWith("file:"))
            }
            onDropped: drop => {
                if (drop.hasUrls && setup.addFiles(drop.urls))
                    drop.accept(Qt.CopyAction)
            }
        }
    }

    component FormLabel: Text {
        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
    }

    component Setting: ColumnLayout {
        required property string title
        property alias model: combo.model
        property alias currentIndex: combo.currentIndex
        readonly property var currentValue: combo.currentValue
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        spacing: 5
        FormLabel { text: parent.title }
        ComboBox {
            id: combo
            objectName: parent.objectName + "Choice"
            Layout.fillWidth: true; Layout.preferredHeight: Theme.control(36)
            textRole: "label"; valueRole: "value"
            Accessible.name: parent.title
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            background: Rectangle { color: Theme.bg; border.color: combo.activeFocus ? Theme.accent : Theme.line; radius: 8 }
            contentItem: Text {
                text: combo.displayText; font: combo.font; color: Theme.ink
                elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
                leftPadding: 10; rightPadding: 24
            }
            indicator: Glyph {
                name: "chevron-down"; width: 14; height: 14
                x: combo.width - width - 10; y: (combo.height - height) / 2
            }
            delegate: ItemDelegate {
                required property var modelData
                required property int index
                width: combo.width - 8; highlighted: combo.highlightedIndex === index
                implicitHeight: Theme.control(32)
                contentItem: Text {
                    text: modelData.label; color: Theme.ink; font: combo.font
                    elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle { radius: 5; color: parent.highlighted ? Theme.accentBg : "transparent" }
            }
            popup: Popup {
                y: combo.height + 3; width: combo.width; padding: 4
                implicitHeight: Math.min(264, list.contentHeight + 8)
                background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
                contentItem: ListView {
                    id: list; clip: true
                    model: combo.popup.visible ? combo.delegateModel : null
                    currentIndex: combo.highlightedIndex
                }
            }
        }
    }
}
