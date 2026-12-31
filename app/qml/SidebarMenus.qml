import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

Item {
    id: root
    property var target: ({})
    property string exportId: ""
    signal coworkInstanceRequested(string id, string action)
    signal featureSessionRequested(string typeId, point point)
    signal instanceSessionRequested(string id)
    signal featureInstanceRequested(string typeId)
    signal featureConfigureRequested(string typeId)
    // The feature whose menu or instance chooser is open keeps its row actions visible.
    readonly property string menuTypeId: coworkTypeMenu.visible ? coworkTypeMenu.typeId
                                       : instanceChooser.visible ? instanceChooser.typeId : ""
    readonly property bool menuOpen: coworkTypeMenu.visible || instanceChooser.visible || sessionMenu.visible || projectMenu.visible
    readonly property bool renameOpen: renamePopup.visible
    readonly property bool modalOpen: menuOpen || renamePopup.visible || deletePopup.visible || deleteProjectPopup.visible || recoveryPopup.visible || transferDialog.visible
    signal projectRebuilt(bool newSession)
    function tr(zh, en) { return backend.language === "en" ? en : zh }
    function openFor(item, point) {
        target = item
        if (item.kind === "coworkType") {
            coworkTypeMenu.typeId = item.typeId
            coworkTypeMenu.instances = backend.cowork.featureInstances(item.typeId)
            coworkTypeMenu.openAt(point)
            return
        }
        if (item.kind === "project") projectMenu.drafts = backend.workspaceDrafts(item.path)
        const menu = item.kind === "project" ? projectMenu : sessionMenu
        // The first implicit size still contains unpolished, wrapped labels.
        // Keep the actual click as Popup's requested position; Qt and
        // FloatingMenu fit it to the window again when its final size is known.
        menu.openAt(point)
    }
    function confirmTransfer(row, projectId, title, anchor, after) {
        transferDialog.session = row
        transferDialog.projectId = projectId
        transferDialog.destination = title
        transferDialog.targetRow = anchor
        transferDialog.insertAfter = after
        transferDialog.open()
    }
    function recoverProject(row, newSession) {
        recoveryPopup.project = row
        recoveryPopup.newSession = newSession
        recoveryPopup.rebuildFailed = false
        recoveryPopup.open()
    }
    function confirmDeleteProject(clearOnly) {
        deleteProjectPopup.cowork = false
        deleteProjectPopup.clearOnly = !!clearOnly
        deleteProjectPopup.summary = backend.sessionFiles.projectSummary(target.id)
        deleteProjectPopup.open()
    }
    function chooseInstance(typeId, point) {
        instanceChooser.typeId = typeId
        instanceChooser.instances = backend.cowork.featureInstances(typeId)
        instanceChooser.openAt(point)
    }
    function rename() {
        renamePopup.instance = false
        renamePopup.errorText = ""
        renameField.text = target.title || ""
        renamePopup.open()
    }
    function renameSession(sessionId, currentTitle) {
        if (!sessionId) return
        target = { kind: "session", id: sessionId, title: currentTitle || "" }
        rename()
    }
    // Instance actions always name their instance: on a feature row the
    // menu target is the feature, not a conversation of the instance.
    function renameInstance(instanceId, name) {
        renamePopup.instance = true
        renamePopup.instanceId = instanceId
        renamePopup.errorText = ""
        renameField.text = name
        renamePopup.open()
    }
    function confirmDeleteInstance(instanceId, name) {
        deleteProjectPopup.cowork = true
        deleteProjectPopup.clearOnly = false
        deleteProjectPopup.instanceId = instanceId
        deleteProjectPopup.instanceName = name
        deleteProjectPopup.summary = backend.sessionFiles.coworkSummary(instanceId)
        deleteProjectPopup.open()
    }
    function saveRename() {
        const raw = renameField.text
        const limit = renamePopup.instance ? 60 : 120
        const hasDisallowedCtrl = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/.test(raw)
        const cleaned = raw.replace(/\s+/g, " ").trim()
        if (hasDisallowedCtrl || !cleaned || cleaned.length > limit) {
            renamePopup.errorText = renamePopup.instance
                ? root.tr("实例名称需为 1–60 个字符", "Instance name must be 1–60 characters")
                : target.kind === "project"
                    ? I18n.t("项目名称需为 1–120 个字符")
                    : I18n.t("会话名称需为 1–120 个字符，且不能包含控制字符")
            return
        }
        if (renamePopup.instance) {
            renamePopup.errorText = backend.cowork.renameInstance(renamePopup.instanceId, cleaned)
            if (renamePopup.errorText) return
        } else if (target.kind === "project") backend.renameProject(target.id, cleaned)
        else if (!backend.renameSession(target.id, cleaned)) {
            renamePopup.errorText = I18n.t("未能重命名会话，请重试")
            return
        }
        renamePopup.close()
    }
    component RowMenu: FloatingMenu {}

    RowMenu {
        id: sessionMenu; objectName: "sessionContextMenu"
        readonly property bool savedSession: root.target.kind === "session"
        readonly property bool draftSession: root.target.kind === "coworkDraft"
        readonly property bool editableSession: savedSession && !root.target.historyOnly
        readonly property bool instance: !!root.target.instanceId
        // Conversation actions only; instance actions live in the feature menu.
        ContextAction { objectName: "contextDiscardDraft"; visible: sessionMenu.draftSession; text: root.tr("关闭空草稿", "Discard draft"); glyph: "x"; onTriggered: backend.cowork.discardDraft(root.target.instanceId || root.target.id) }
        ContextAction { objectName: "contextDeleteDraftInstance"; visible: sessionMenu.draftSession && sessionMenu.instance; text: root.tr("删除此实例", "Delete instance"); glyph: "trash"; destructive: true; enabled: !backend.sessionFiles.busy; onTriggered: root.confirmDeleteInstance(root.target.instanceId, root.target.instanceName || root.target.title) }
        ContextAction { objectName: "contextFork"; visible: sessionMenu.editableSession; text: I18n.t("分支会话"); glyph: "chat-fork"; enabled: root.target.canFork === true; onTriggered: backend.forkSessionById(root.target.id) }
        ContextAction { objectName: "contextPinSession"; visible: sessionMenu.savedSession; text: root.target.pinned ? I18n.t("取消置顶") : I18n.t("置顶"); glyph: "pin"; onTriggered: backend.togglePinned("session", root.target.id) }
        ContextAction { objectName: "contextArchiveSession"; visible: sessionMenu.savedSession; text: root.target.archived ? I18n.t("取消归档") : I18n.t("归档"); glyph: "archive"; enabled: !backend.sessionFiles.busy; onTriggered: backend.archiveSession(root.target.id, !root.target.archived) }
        ContextAction { objectName: "contextRenameSession"; visible: sessionMenu.editableSession; text: sessionMenu.instance ? I18n.t("重命名会话") : I18n.t("重命名"); glyph: "edit"; enabled: !backend.sessionFiles.busy; onTriggered: root.rename() }
        MenuSeparator { visible: sessionMenu.savedSession; height: visible ? implicitHeight : 0; contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        ContextAction { objectName: "contextCopyId"; visible: sessionMenu.savedSession; text: I18n.t("复制 Session ID"); glyph: "copy"; onTriggered: backend.copy(root.target.id) }
        ContextAction { objectName: "contextExportSession"; visible: sessionMenu.editableSession; text: I18n.t("导出会话"); glyph: "download"; enabled: !root.target.busy; onTriggered: { root.exportId = root.target.id; exportDialog.open() } }
        MenuSeparator { visible: sessionMenu.savedSession; height: visible ? implicitHeight : 0; contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        ContextAction { objectName: "contextDeleteSession"; visible: sessionMenu.savedSession; text: sessionMenu.instance ? root.tr("删除会话", "Delete conversation") : I18n.t("删除"); glyph: "trash"; destructive: true; enabled: !root.target.busy && !backend.sessionFiles.busy; onTriggered: {
            deletePopup.isCowork = !!root.target.cowork && !!root.target.instanceId
            deletePopup.instanceId = deletePopup.isCowork ? (root.target.instanceId || "") : ""
            deletePopup.instanceName = deletePopup.isCowork ? (root.target.instanceName || root.target.title || "") : ""
            deletePopup.instanceSummary = deletePopup.isCowork ? backend.sessionFiles.coworkSummary(deletePopup.instanceId) : ({})
            deletePopup.alsoDeleteInstance = deletePopup.isCowork && ((deletePopup.instanceSummary.count || 0) <= 1)
            deletePopup.open()
        } }
    }
    RowMenu {
        // Feature row menu, from right-click or the row's more button. The
        // archive view keeps configuration, rename and folder changes only.
        id: coworkTypeMenu; objectName: "coworkTypeContextMenu"
        property string typeId: ""
        property var instances: []
        readonly property bool archive: backend.showArchived
        readonly property int instanceStart: 5
        delegate: ContextAction { glyph: "folder"; objectName: subMenu ? "coworkInstanceItem_" + subMenu.objectName.slice("coworkInstanceMenu_".length) : "" }
        ContextAction { objectName: "coworkTypeNewSession"; visible: !coworkTypeMenu.archive; text: I18n.t("新增会话"); glyph: "plus"
            onTriggered: root.featureSessionRequested(coworkTypeMenu.typeId, Qt.point(coworkTypeMenu.x, coworkTypeMenu.y)) }
        ContextAction { objectName: "coworkTypeNewInstance"; visible: !coworkTypeMenu.archive; text: I18n.t("新建实例…"); glyph: "folder"
            enabled: !backend.sessionFiles.busy; onTriggered: root.featureInstanceRequested(coworkTypeMenu.typeId) }
        ContextAction { objectName: "coworkTypeConfigure"; text: I18n.t("配置 Coworker"); glyph: "settings"
            onTriggered: root.featureConfigureRequested(coworkTypeMenu.typeId) }
        MenuSeparator { visible: coworkTypeMenu.instances.length > 0; height: visible ? implicitHeight : 0; contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        MenuItem {
            objectName: "coworkTypeInstancesHeader"
            visible: coworkTypeMenu.instances.length > 0; height: visible ? implicitHeight : 0
            enabled: false; leftPadding: 11; topPadding: 4; bottomPadding: 2
            background: null
            contentItem: Text { text: I18n.t("实例"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
        }
        Instantiator {
            model: coworkTypeMenu.instances
            delegate: RowMenu {
                id: instanceMenu
                required property var modelData
                objectName: "coworkInstanceMenu_" + modelData.id
                title: modelData.label
                ContextAction { objectName: "coworkInstanceNew_" + instanceMenu.modelData.id; visible: !coworkTypeMenu.archive
                    text: I18n.t("在此实例新增会话"); glyph: "plus"
                    onTriggered: { coworkTypeMenu.close(); backend.cowork.requestTask(instanceMenu.modelData.id) } }
                ContextAction { objectName: "coworkInstanceRename_" + instanceMenu.modelData.id
                    text: root.tr("重命名实例", "Rename instance"); glyph: "edit"; enabled: !backend.sessionFiles.busy
                    onTriggered: { coworkTypeMenu.close(); root.renameInstance(instanceMenu.modelData.id, instanceMenu.modelData.name) } }
                ContextAction { objectName: "coworkInstanceClone_" + instanceMenu.modelData.id; visible: !coworkTypeMenu.archive
                    text: root.tr("克隆实例", "Clone instance"); glyph: "copy"; enabled: !backend.sessionFiles.busy
                    onTriggered: { coworkTypeMenu.close(); root.coworkInstanceRequested(instanceMenu.modelData.id, "clone") } }
                ContextAction { objectName: "coworkInstanceFolder_" + instanceMenu.modelData.id
                    text: root.tr("更换工作目录", "Change working folder"); glyph: "folder"; enabled: !backend.sessionFiles.busy
                    onTriggered: { coworkTypeMenu.close(); root.coworkInstanceRequested(instanceMenu.modelData.id, "folder") } }
                MenuSeparator { visible: !coworkTypeMenu.archive; height: visible ? implicitHeight : 0; contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
                ContextAction { objectName: "coworkInstanceDelete_" + instanceMenu.modelData.id; visible: !coworkTypeMenu.archive
                    text: root.tr("删除实例", "Delete instance"); glyph: "trash"; destructive: true; enabled: !backend.sessionFiles.busy
                    onTriggered: { coworkTypeMenu.close(); root.confirmDeleteInstance(instanceMenu.modelData.id, instanceMenu.modelData.name) } }
            }
            onObjectAdded: (index, object) => coworkTypeMenu.insertMenu(coworkTypeMenu.instanceStart + index, object)
            onObjectRemoved: (index, object) => coworkTypeMenu.removeMenu(object)
        }
    }
    RowMenu {
        // The plus button of a feature with several instances asks where to
        // start; the most recently used instance comes first.
        id: instanceChooser; objectName: "coworkInstanceChooser"
        property string typeId: ""
        property var instances: []
        MenuItem {
            enabled: false; leftPadding: 11; topPadding: 4; bottomPadding: 2
            background: null
            contentItem: Text { text: I18n.t("在哪个实例新增会话"); color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10, visible) }
        }
        Instantiator {
            model: instanceChooser.instances
            delegate: ContextAction {
                required property var modelData
                objectName: "coworkChooseInstance_" + modelData.id
                text: modelData.label; glyph: "folder"
                onTriggered: root.instanceSessionRequested(modelData.id)
            }
            onObjectAdded: (index, object) => instanceChooser.insertItem(1 + index, object)
            onObjectRemoved: (index, object) => instanceChooser.removeItem(object)
        }
        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        ContextAction { objectName: "coworkChooseNewInstance"; text: I18n.t("新建实例…"); glyph: "plus"
            enabled: !backend.sessionFiles.busy; onTriggered: root.featureInstanceRequested(instanceChooser.typeId) }
    }
    RowMenu {
        id: projectMenu; objectName: "projectContextMenu"
        property var drafts: []
        Instantiator {
            model: projectMenu.drafts
            delegate: ContextAction {
                required property var modelData
                glyph: "edit"
                text: I18n.t("未发送草稿") + (modelData.runtime === "external_pi" ? " · Pi" : "")
                      + " · " + modelData.title
                onTriggered: {
                    if (backend.openDraft(root.target.path, modelData.id, modelData.runtime))
                        root.projectRebuilt(false)
                }
            }
            onObjectAdded: (index, object) => projectMenu.insertItem(index, object)
            onObjectRemoved: (index, object) => projectMenu.removeItem(object)
        }
        ContextAction { objectName: "contextPinProject"; text: root.target.pinned ? I18n.t("取消置顶") : I18n.t("置顶"); glyph: "pin"; onTriggered: backend.togglePinned("project", root.target.id) }
        ContextAction { objectName: "contextRenameProject"; text: I18n.t("重命名"); glyph: "edit"; onTriggered: root.rename() }
        ContextAction {
            objectName: "contextExpandProjectSessions"
            visible: root.target.hasMoreSessions === true && !root.target.collapsed
            glyph: root.target.expandedSessions ? "chevron-up" : "chevron-down"
            text: root.target.expandedSessions ? I18n.t("恢复精简列表") : I18n.t("在侧栏展开全部会话")
            onTriggered: root.target.expandedSessions ? backend.limitProjectSessions(root.target.id) : backend.showMoreProjectSessions(root.target.id)
        }
        ContextAction {
            objectName: "contextSortProjectByRecent"
            visible: !backend.showArchived && root.target.manualSessionOrder === true
            text: I18n.t("按最近对话排序")
            glyph: "clock"
            onTriggered: backend.sortProjectByRecent(root.target.id)
        }
        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        // Remote projects never open Windows Explorer: the folder lives on the server.
        ContextAction { objectName: "contextRevealProject"; text: root.target.isRemote === true ? I18n.t("在文件树中打开") : I18n.t("在资源管理器中打开"); glyph: "folder"; onTriggered: backend.revealProject(root.target.id) }
        ContextAction { objectName: "contextCopyRemoteProjectPath"; visible: root.target.isRemote === true; text: I18n.t("复制远程目录路径"); glyph: "copy"; onTriggered: backend.copyRemoteProjectPath(root.target.id) }
        ContextAction { objectName: "contextArchiveProject"; text: backend.showArchived ? I18n.t("恢复项目会话") : I18n.t("归档项目会话"); glyph: "archive"; enabled: !backend.sessionFiles.busy; onTriggered: backend.archiveProject(root.target.id, !backend.showArchived) }
        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        ContextAction { objectName: "contextRemoveProject"; text: I18n.t("删除项目"); glyph: "trash"; destructive: true; enabled: !backend.sessionFiles.busy; onTriggered: root.confirmDeleteProject() }
    }
    Popup {
        id: renamePopup; objectName: "renamePopup"; parent: Overlay.overlay
        property string errorText: ""
        property bool instance: false
        property string instanceId: ""
        width: 420; height: 188 + (errorText ? 36 : 0); padding: 22; modal: true; focus: true
        x: (parent.width-width)/2; y: (parent.height-height)/2
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        onOpened: { renameField.forceActiveFocus(); renameField.selectAll() }
        ColumnLayout {
            anchors.fill: parent; spacing: 15
            Text { font.family: Theme.fontFamily; text: renamePopup.instance ? root.tr("重命名实例", "Rename instance") : root.target.kind === "project" ? I18n.t("重命名项目") : I18n.t("重命名会话"); color: Theme.ink; font.pixelSize: Theme.font(15, visible); font.weight: Font.Medium }
            InputField {
                id: renameField; objectName: "renameInput"; Layout.fillWidth: true
                maximumLength: renamePopup.instance ? 60 : 120
                Keys.onReturnPressed: root.saveRename()
                Keys.onEnterPressed: root.saveRename()
                Keys.onEscapePressed: renamePopup.close()
                onTextEdited: renamePopup.errorText = ""
            }
            Text { Layout.fillWidth: true; visible: !!renamePopup.errorText; text: renamePopup.errorText; wrapMode: Text.Wrap; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
            RowLayout { Layout.fillWidth: true; Item { Layout.fillWidth: true }
                ActionButton { objectName: "cancelRenameButton"; text: I18n.t("取消"); quiet: true; onClicked: renamePopup.close() }
                ActionButton { objectName: "confirmRenameButton"; text: I18n.t("保存"); primary: true; enabled: renameField.text.trim().length > 0; onClicked: root.saveRename() }
            }
        }
    }
    Popup {
        id: deletePopup; objectName: "deleteSessionPopup"; parent: Overlay.overlay
        property bool isCowork: false
        property string instanceId: ""
        property string instanceName: ""
        property var instanceSummary: ({})
        property bool alsoDeleteInstance: false
        readonly property int otherSessionCount: Math.max(0, (instanceSummary.count || 0) - 1)
        readonly property bool instanceBusy: instanceSummary.busy === true
        width: Math.min(460, parent.width - 40); height: Math.min(parent.height - 40, deleteSessionContent.implicitHeight + 44); padding: 22; modal: true; focus: true
        x: (parent.width-width)/2; y: (parent.height-height)/2
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        ColumnLayout { id: deleteSessionContent; anchors.fill: parent; spacing: 14
            Text { font.family: Theme.fontFamily; text: I18n.t("永久删除这条会话？"); color: Theme.ink; font.pixelSize: Theme.font(15, visible); font.weight: Font.Medium }
            Text { Layout.fillWidth: true; text: I18n.t("会话历史、附件副本、子智能体记录和缓存将被删除，无法撤销。"); wrapMode: Text.Wrap; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
            CheckBox {
                id: deleteInstanceCheck
                objectName: "deleteSessionWithInstanceCheck"
                visible: deletePopup.isCowork
                checked: deletePopup.alsoDeleteInstance
                enabled: !deletePopup.instanceBusy
                Layout.fillWidth: true
                padding: 0
                spacing: 8
                onToggled: deletePopup.alsoDeleteInstance = checked
                indicator: Rectangle {
                    implicitWidth: 16; implicitHeight: 16
                    x: 0; y: (parent.height - height) / 2
                    radius: 4
                    color: deleteInstanceCheck.checked ? Theme.danger : Theme.bg
                    border.color: deleteInstanceCheck.checked ? Theme.danger : Theme.line
                    Glyph {
                        anchors.centerIn: parent
                        visible: deleteInstanceCheck.checked
                        name: "check"
                        width: 11; height: 11
                        color: "#ffffff"
                    }
                }
                contentItem: Text {
                    leftPadding: deleteInstanceCheck.indicator.width + deleteInstanceCheck.spacing
                    text: deletePopup.otherSessionCount > 0
                        ? root.tr("同时删除所属实例「%1」（含其余 %2 条会话，工作目录文件保留）", "Also delete instance “%1” (including %2 other chats; working folder files are kept)").arg(deletePopup.instanceName).arg(deletePopup.otherSessionCount)
                        : root.tr("同时删除所属 Coworker 实例「%1」（工作目录文件保留）", "Also delete Coworker instance “%1” (working folder files are kept)").arg(deletePopup.instanceName)
                    wrapMode: Text.Wrap
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    verticalAlignment: Text.AlignVCenter
                }
            }
            Text {
                Layout.fillWidth: true
                visible: deletePopup.isCowork && deletePopup.alsoDeleteInstance && deletePopup.instanceBusy
                text: root.tr("该实例仍有任务运行，请先停止任务。", "This instance still has a running task; stop it first.")
                wrapMode: Text.Wrap
                color: Theme.danger
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, visible)
            }
            RowLayout { Layout.fillWidth: true; Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); quiet: true; onClicked: deletePopup.close() }
                ActionButton {
                    objectName: "confirmDeleteSessionButton"
                    text: deletePopup.isCowork && deletePopup.alsoDeleteInstance ? root.tr("删除会话与实例", "Delete chat & instance") : I18n.t("删除")
                    destructive: true
                    enabled: !(deletePopup.isCowork && deletePopup.alsoDeleteInstance && deletePopup.instanceBusy) && !backend.sessionFiles.busy
                    onClicked: {
                        if (deletePopup.isCowork && deletePopup.alsoDeleteInstance && deletePopup.instanceId) {
                            backend.sessionFiles.deleteCoworker(deletePopup.instanceId)
                        } else {
                            backend.deleteSession(root.target.id)
                        }
                        deletePopup.close()
                    }
                }
            }
        }
    }
    FolderDialog {
        id: migrationFolder
        objectName: "projectMigrationFolder"
        property string sourceId: ""
        title: I18n.t("选择会话迁移的目标目录")
        onAccepted: backend.sessionFiles.moveProjectSessions(sourceId, selectedFolder.toString())
    }
    Popup {
        id: recoveryPopup; objectName: "projectRecoveryPopup"; parent: Overlay.overlay
        property var project: ({})
        property bool newSession: false
        property bool rebuildFailed: false
        anchors.centerIn: parent
        width: Math.min(500, parent.width - 40)
        height: recoveryContent.implicitHeight + 44
        padding: 22; modal: true; focus: true
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        ColumnLayout {
            id: recoveryContent
            anchors.fill: parent
            spacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t("项目目录已失效")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16, visible); font.weight: Font.Medium
            }
            Text {
                Layout.fillWidth: true
                text: recoveryPopup.project.path || ""; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                maximumLineCount: 3; elide: Text.ElideRight
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible)
            }
            Text {
                Layout.fillWidth: true
                text: I18n.t("重建目录会一并创建缺失的上级目录，并保留原有会话。")
                wrapMode: Text.Wrap; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
            }
            Text {
                objectName: "projectRecoveryError"
                Layout.fillWidth: true
                visible: recoveryPopup.rebuildFailed
                text: I18n.t("无法重建目录。请检查磁盘、目录权限，以及路径是否被文件占用。")
                wrapMode: Text.Wrap; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible)
            }
            ActionButton {
                objectName: "projectRecoveryRebuild"
                Layout.fillWidth: true
                primary: true; text: I18n.t("重建目录")
                onClicked: {
                    if (backend.rebuildProject(recoveryPopup.project.id, recoveryPopup.newSession)) {
                        recoveryPopup.close()
                        root.projectRebuilt(recoveryPopup.newSession)
                    } else {
                        recoveryPopup.rebuildFailed = true
                    }
                }
            }
            ActionButton {
                objectName: "projectRecoveryMove"
                Layout.fillWidth: true
                text: I18n.t("迁移全部会话"); enabled: !backend.sessionFiles.busy
                onClicked: {
                    migrationFolder.sourceId = recoveryPopup.project.id
                    recoveryPopup.close()
                    migrationFolder.open()
                }
            }
            ActionButton {
                objectName: "projectRecoveryDelete"
                Layout.fillWidth: true
                text: I18n.t("清空此目录的会话"); destructive: true; enabled: !backend.sessionFiles.busy
                onClicked: {
                    root.target = recoveryPopup.project
                    recoveryPopup.close()
                    root.confirmDeleteProject(true)
                }
            }
            ActionButton {
                Layout.alignment: Qt.AlignRight
                objectName: "projectRecoveryCancel"
                text: I18n.t("取消"); quiet: true
                onClicked: recoveryPopup.close()
            }
        }
    }
    Popup {
        id: deleteProjectPopup; objectName: "deleteProjectPopup"; parent: Overlay.overlay
        property var summary: ({})
        property bool cowork: false
        property string instanceId: ""
        property string instanceName: ""
        property bool clearOnly: false
        width: Math.min(460, parent.width - 40); height: Math.min(parent.height - 40, deleteProjectContent.implicitHeight + 44); padding: 22; modal: true; focus: true
        x: (parent.width-width)/2; y: (parent.height-height)/2
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        ColumnLayout { id: deleteProjectContent; anchors.fill: parent; spacing: 16
            Text {
                text: deleteProjectPopup.cowork ? root.tr("删除 Coworker 实例及其会话？", "Delete Coworker instance and its conversations?")
                    : deleteProjectPopup.clearOnly ? I18n.t("清空此目录的会话？") : I18n.t("删除项目及其会话？")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16, visible); font.weight: Font.Medium
            }
            Text { Layout.fillWidth: true; text: (deleteProjectPopup.cowork ? deleteProjectPopup.instanceName : root.target.title) || ""; elide: Text.ElideRight; color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13, visible) }
            Text { Layout.fillWidth: true; text: deleteProjectPopup.cowork ? root.tr("将永久删除此实例的全部会话和归档。工作目录中的文件会保留。", "This permanently deletes this instance’s conversations and archives. Files in the working folder are kept.") : I18n.t("将永久删除项目下的全部会话（含归档），以及会话历史、附件副本、子智能体记录和缓存。项目文件夹和源文件会保留。此操作无法撤销。"); wrapMode: Text.Wrap; color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
            Text { Layout.fillWidth: true; visible: deleteProjectPopup.summary.busy === true; text: I18n.t("项目仍有任务运行，请先停止任务。"); wrapMode: Text.Wrap; color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12, visible) }
            Item { Layout.fillHeight: true }
            RowLayout { Layout.fillWidth: true; Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); quiet: true; onClicked: deleteProjectPopup.close() }
                ActionButton { objectName: "confirmDeleteProjectButton"; text: I18n.t("永久删除"); destructive: true; enabled: !deleteProjectPopup.summary.busy && !backend.sessionFiles.busy; onClicked: {
                    if (deleteProjectPopup.cowork) backend.sessionFiles.deleteCoworker(deleteProjectPopup.instanceId)
                    else if (deleteProjectPopup.clearOnly) backend.sessionFiles.clearProjectSessions(root.target.id)
                    else backend.removeProject(root.target.id)
                    deleteProjectPopup.close()
                } }
            }
        }
    }
    SessionFilesNotice {}
    Popup {
        id: transferDialog
        objectName: "sessionTransferDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(Theme.control(435), parent.width - 32)
        padding: Theme.control(18)
        modal: true; focus: true
        property var session: null
        property string projectId: ""
        property string destination: ""
        property var targetRow: null
        property bool insertAfter: false
        function acceptOperation(operation) {
            const id = session?.id || ""
            close()
            if (id) backend.sessionFiles.transfer(id, projectId, operation, targetRow?.id || "", insertAfter)
        }
        background: Rectangle { color: Theme.surface; border.color: Theme.line; radius: 12 }
        contentItem: ColumnLayout {
            spacing: Theme.control(12)
            Text {
                Layout.fillWidth: true
                text: root.tr("移动或克隆会话", "Move or clone conversation")
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(17)
                font.weight: Font.DemiBold; color: Theme.ink
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: root.tr("是否将「%1」移动到 %2？", "Move “%1” to %2?")
                        .arg(transferDialog.session?.title || "").arg(transferDialog.destination)
                textFormat: Text.PlainText
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                wrapMode: Text.WrapAnywhere
            }
            Text {
                Layout.fillWidth: true
                visible: !!transferDialog.targetRow
                text: (transferDialog.insertAfter ? root.tr("放在「%1」之后", "Place after “%1”")
                                                  : root.tr("放在「%1」之前", "Place before “%1”"))
                      .arg(transferDialog.targetRow?.title || "")
                      + (transferDialog.targetRow?.pinned ? root.tr(" · 置顶", " · Pinned")
                         : transferDialog.session?.pinned ? root.tr(" · 不置顶", " · Unpinned") : "")
                textFormat: Text.PlainText; elide: Text.ElideMiddle
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.muted
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                ActionButton {
                    objectName: "cancelSessionTransfer"
                    text: root.tr("取消", "Cancel"); quiet: true
                    onClicked: transferDialog.close()
                }
                ActionButton {
                    objectName: "cloneSessionTransfer"
                    text: root.tr("克隆", "Clone")
                    onClicked: transferDialog.acceptOperation("clone")
                }
                ActionButton {
                    objectName: "confirmSessionTransfer"
                    text: root.tr("移动", "Move")
                    primary: true
                    onClicked: transferDialog.acceptOperation("move")
                }
            }
        }
    }
    FileDialog {
        id: exportDialog; title: I18n.t("导出 Pi 会话"); fileMode: FileDialog.SaveFile
        nameFilters: [I18n.t("Pi 会话 (*.jsonl)")]; defaultSuffix: "jsonl"
        onAccepted: backend.exportSession(root.exportId, selectedFile.toString())
    }
}
