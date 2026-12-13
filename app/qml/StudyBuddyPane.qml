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
    readonly property string workspacePath: study.workspacePath
    readonly property var sources: study.sources
    readonly property int selectedCount: sources.filter(row => row.selected).length
    property string route: "home"
    property bool actionsHidden: false
    readonly property bool canCollapseActions: workspaceType === "office" || workspaceType === "papers"
    readonly property bool actionsCollapsed: !actions.length || (canCollapseActions && actionsHidden)
    property var current: ({})
    readonly property bool filesBusy: study.importing || !!study.refreshing || !!study.generating
    signal attachFileRequested(string path)
    readonly property var actions: workspaceType === "office" ? [
        {id: "word", label: tr("生成 Word", "Create Word"), icon: "study-word"},
        {id: "excel", label: tr("生成 Excel", "Create Excel"), icon: "study-excel"},
        {id: "powerpoint", label: tr("生成 PowerPoint", "Create PowerPoint"), icon: "study-powerpoint"},
        {id: "html", label: tr("HTML 展示", "HTML presentation"), icon: "study-html"}
    ] : workspaceType === "papers" ? [
        {id: "translate", label: tr("翻译文稿", "Translate manuscript"), icon: "study-translate"}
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
            visible: fileMenu.folder === "output"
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
                text: confirm.chat ? I18n.t("清空聊天记录") : confirm.operation === "reference"
                      ? root.tr("删除参考资料", "Delete reference") : root.tr("删除产物", "Delete artifact")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: confirm.chat ? root.tr("永久清空当前主会话的聊天记录。参考资料和产物会保留。",
                                             "Permanently clear the main conversation. References and artifacts will be kept.")
                                   : root.tr("将「" + confirm.filename + "」移到废纸篓。", "Move “" + confirm.filename + "” to the Trash.")
                textFormat: Text.PlainText; wrapMode: Text.Wrap
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                ActionButton { text: I18n.t("取消"); onClicked: confirm.close() }
                ActionButton {
                    objectName: "studyConfirmDeleteAction"
                    text: confirm.chat ? root.tr("清空", "Clear") : I18n.t("删除")
                    destructive: true
                    enabled: confirm.workspace === root.workspacePath
                             && (confirm.chat ? backend.activeSession === confirm.targetId && !backend.busy && !backend.sessionFiles.busy
                                              : !root.filesBusy)
                    onClicked: {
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
                id: settingsButton
                objectName: "studySettings"
                visible: root.route === "home"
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
                SplitView.preferredHeight: root.workspaceType === "papers" ? contentHeight : Theme.control(width >= 460 ? 138 : 178)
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
                            text: root.workspaceType === "study" ? root.tr("生成", "Create") : root.tr("操作", "Actions")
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
                            text: root.tr("正在生成…", "Generating…"); color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
                        }
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.width >= 460 ? 3 : 2
                        rowSpacing: 7; columnSpacing: 8
                        Repeater {
                            model: root.actions
                            delegate: ActionButton {
                                required property var modelData
                                objectName: "studyGenerate_" + modelData.id
                                Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.minimumWidth: 70
                                Layout.preferredHeight: Theme.control(36)
                                glyph: modelData.icon; glyphColor: "transparent"; text: modelData.label
                                enabled: !!root.workspacePath && !backend.historyOnly
                                onClicked: setup.begin(modelData, root.sources)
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
                            text: root.tr("参考资料", "References"); color: Theme.ink
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); font.weight: Font.DemiBold
                        }
                        Item { Layout.fillWidth: true }
                        ActionButton {
                            objectName: "studyOpenImageLibrary"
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
                            visible: root.sources.length > 0
                            text: root.tr("全选", "Select all")
                            checked: root.selectedCount === root.sources.length && root.sources.length > 0
                            onClicked: root.study.selectSource("", root.selectedCount !== root.sources.length)
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        ActionButton {
                            objectName: "studyAddSource"; Layout.fillWidth: true; Layout.preferredWidth: 1
                            enabled: !root.study.importing && !root.study.refreshing
                            glyph: "plus"; text: root.study.importing ? root.tr("正在导入…", "Importing…") : root.tr("添加来源", "Add source")
                            onClicked: { picker.owner = root.workspacePath; picker.open() }
                        }
                        ActionButton {
                            objectName: "studyCreateNote"; Layout.fillWidth: true; Layout.preferredWidth: 1
                            glyph: "edit"; text: root.tr("创建参考资料", "Create reference")
                            onClicked: setup.begin({id: "note", label: text, icon: "edit"}, root.sources)
                        }
                    }
                    Item {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        ListView {
                            id: referenceList
                            objectName: "studySourceList"
                            anchors.fill: parent; clip: true; reuseItems: true; spacing: 2
                            boundsBehavior: Flickable.StopAtBounds
                            model: root.sources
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
                                    onClicked: root.study.selectSource(reference.modelData.id, checked)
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
                            visible: root.sources.length === 0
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
                            text: root.tr("产物", "Artifacts"); color: Theme.ink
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
                                readonly property var format: root.actions.find(item => item.id === modelData.kind)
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
