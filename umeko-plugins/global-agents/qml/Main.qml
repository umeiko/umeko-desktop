import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl
import QtQuick.Layouts
import QtQuick.Dialogs as NativeDialogs
import "../../../app/qml" as Umeko
Rectangle {
    id: root
    objectName: "globalAgentsPage"
    required property var sdk
    readonly property var c: sdk.colors
    property var state: ({agents:[],appearances:[],models:[],messages:[],queue:[]})
    property string selected: ""
    readonly property var chatModel: state.selectedId === selected && state.modelSelection
        ? state.modelSelection : ({provider:"", alias:"", effort:"off", levels:[]})
    property string formModelAlias: ""
    property string formEffort: "off"
    readonly property var formRoute: state.models.find(row => row.id === formModelAlias)
    readonly property var formModel: ({
        alias: formModelAlias, provider: formRoute?.providerID || "",
        group: !!formRoute?.group, levels: formRoute?.reasoningLevels || [],
        format: formRoute?.reasoningFormat || "openai", effort: formEffort
    })
    function selectFormModel(route, effort) {
        formModelAlias = route?.id || ""
        formEffort = route?.reasoningLevels?.includes(effort) ? effort : "off"
    }
    function setChatModel(alias, effort) {
        if (!selected || !alias || (alias === chatModel.alias && effort === chatModel.effort)) return
        call("setModel", {id:selected, model:alias, reasoningEffort:effort})
    }
    property var drafts: ({})
    property double editorRevision: 0
    property double backendRevision: 0
    property var deferredRestore: null
    property var pendingSends: ({})
    property var stagedAttachments: ({})
    property bool restoringDraft: false
    property string pendingAgent: ""
    property string pendingAgentSection: "agents"
    property bool pendingAgentRequested: false
    readonly property var currentAttachments: stagedAttachments[selected] || []
    property string clearHistoryId: ""
    property string clearHistoryError: ""
    function setAttachments(id, items) {
        const next = Object.assign({}, stagedAttachments)
        if (items.length) next[id] = items
        else delete next[id]
        stagedAttachments = next
        if (id && id === selected && !restoringDraft) captureDraft(id)
    }
    property var savedFileIds: []
    function mergeDraftFiles(id, live) {
        if (id !== selected || !Number.isInteger(live.attachmentBaseRevision)
                || live.attachmentBaseRevision > backendRevision || live.revision <= backendRevision)
            return false
        // Keep local additions/removals, and never apply a text snapshot for
        // a prune, fingerprint or availability change.
        const files = Array.from(live.attachments || [])
        const byId = new Map(files.map(item => [item.id, item]))
        const merged = currentAttachments.filter(item => !savedFileIds.includes(item.id) || byId.has(item.id))
                                         .map(item => byId.get(item.id) || item)
        backendRevision = live.revision
        savedFileIds = files.map(item => item.id)
        restoringDraft = true
        setAttachments(id, merged)
        restoringDraft = false
        return true
    }
    function captureDraft(id, passive) {
        if (!id || restoringDraft) return false
        // Focus, cursor and navigation snapshots can arrive after backend consumption.
        if (Object.values(pendingSends).some(sent => sent.agent === id
                && sent.editorRevision === editorRevision && (passive ||
                    (input.text === sent.value && currentAttachments.length === sent.files.length
                     && currentAttachments.every((item, index) => item.id === sent.files[index]))))) return false
        if (deferredRestore) return false
        const live = sdk.globalAgentDraft(id) || ({})
        // Only a full restore should supersede local editor state.
        if ((live.revision || 0) > backendRevision && !mergeDraftFiles(id, live)) {
            syncRestoredDraft(id, drafts[id] || "")
            return false
        }
        if (!passive) ++editorRevision
        const snapshot = {text: String(input.text || ""), attachments: (stagedAttachments[id] || [])}
        Object.assign(snapshot, input.captureDraft())
        const saved = sdk.saveGlobalAgentDraft(id, snapshot)
        if (saved) {
            const updated = sdk.globalAgentDraft(id)
            savedFileIds = snapshot.attachments.map(item => item.id)
            if (!mergeDraftFiles(id, updated)) backendRevision = updated.revision || 0
        }
        const next = Object.assign({}, drafts, {[id]: snapshot.text})
        drafts = next
        return saved
    }
    function syncRestoredDraft(id, before) {
        if (!id || id !== selected) return
        if (input.editor.inputMethodComposing || String(input.editor.preeditText || "").length) {
            if (!deferredRestore) deferredRestore = {id: id, before: before}
            return
        }
        const committed = deferredRestore ? String(input.text || "") : before
        deferredRestore = null
        restoreDraft(id)
        if (committed !== before && input.text.startsWith(before)) {
            const suffix = input.text.slice(before.length)
            input.text = committed + (!before && committed && suffix ? "\n\n" : "") + suffix
        }
    }
    function restoreDraft(id) {
        if (!id) return
        ++editorRevision
        const saved = sdk.globalAgentDraft(id) || ({})
        backendRevision = saved.revision || 0
        const files = Array.from(saved.attachments || [])
        savedFileIds = files.map(item => item.id)
        restoringDraft = true
        const text = typeof saved.text === "string" ? saved.text : ""
        drafts = Object.assign({}, drafts, {[id]: text})
        input.applyDraft(Object.assign({}, saved, {scopeKey: id}))
        setAttachments(id, files)
        // Only rebind an unchanged submission that the backend has yet to consume.
        const sent = Object.values(pendingSends).find(entry => entry.agent === id)
        if (sent && Number.isInteger(sent.revision) && sent.revision === saved.revision
                && sent.value === text && currentAttachments.length === sent.files.length
                && currentAttachments.every((item, index) => item.id === sent.files[index]))
            sent.editorRevision = editorRevision
        restoringDraft = false
    }
    function acceptChatFiles(urls) {
        if (!selected) return false
        const added = sdk.globalAgentAttachments(urls)
        if (!added.length) return false
        const paths = new Map(currentAttachments.map(item => [item.path, item]))
        for (const item of added) if (!paths.has(item.path) && paths.size < 20) paths.set(item.path, item)
        setAttachments(selected, Array.from(paths.values()))
        input.focusInput(true, true)
        return true
    }
    property string section: "agents"
    readonly property bool groupChatVisible: visible && sdk.active && !selected && section === "group"
    property string error: ""
    property string snapshotSelection: ""
    property bool polling: false
    property var pending: ({})
    property string editing: ""
    property bool editingBuiltin: false
    property bool editingPetAssistant: false
    property bool switchOnly: false
    property string chosenCharacter: ""
    property string deleteId: ""
    property bool formSubmitting: false
    property var chosenSkills: []
    property var chosenTools: []
    readonly property var desktopTools: ["umeko_desktop", "super_agent", "reminder"]
    property var activeAutomaticTools: desktopTools
    property var widgetToolCatalog: []
    readonly property var nativeToolCatalog: [
        {id:"read",description:Umeko.I18n.t("读取文件和图片")}, {id:"bash",description:Umeko.I18n.t("执行终端命令")},
        {id:"powershell",description:Umeko.I18n.t("执行 PowerShell 命令")}, {id:"edit",description:Umeko.I18n.t("编辑已有文件")},
        {id:"write",description:Umeko.I18n.t("创建或覆盖文件")}, {id:"grep",description:Umeko.I18n.t("搜索文件内容")},
        {id:"find",description:Umeko.I18n.t("查找文件")}, {id:"ls",description:Umeko.I18n.t("列出目录")}
    ]
    readonly property var automaticToolCatalog: [
        {id:"umeko_desktop",automatic:true,description:Umeko.I18n.t("访问宿主提供的桌面能力。")},
        {id:"super_agent",automatic:true,description:Umeko.I18n.t("与普通会话和全局智能体直接通信。")},
        {id:"reply_to_groupchat",automatic:true,description:Umeko.I18n.t("由 Umeko 群聊触发的回合可用，用于回复该群聊。")},
        {id:"send_to_user",automatic:true,description:Umeko.I18n.t("桌面小宠物的悬浮助手可用，用于通过气泡告诉用户。")},
        {id:"analyze_image",automatic:true,description:Umeko.I18n.t("启用辅助视觉后，桌面小助手可按需分析桌面聊天中的图片。")},
        {id:"soul_note",automatic:true,description:Umeko.I18n.t("开启实验性人格注入后可用，静默同步内心独白、情绪惯性与长期记忆。")},
        {id:"reminder",automatic:true,description:Umeko.I18n.t("管理 Umeko 提醒事项。到期时通过桌宠或系统通知提醒。")}
    ]
    function toggleTool(id,enabled) {let next=chosenTools.filter(value=>value!==id);if(enabled)next.push(id);chosenTools=next}
    property var skillCatalog: []
    property string skillJob: ""
    property bool skillPolling: false
    property bool skillStarting: false
    property string skillError: ""
    readonly property bool skillWorking: skillStarting || !!skillJob
    function loadSkills(method,args) {if(skillWorking)return;skillError="";skillStarting=!!call(method || "listSkills",args || {})}
    function toggleSkill(id,enabled) {let next=chosenSkills.filter(value=>value!==id);if(enabled)next.push(id);chosenSkills=next}
    function skillDescription(row) {return (row.descriptions || {})[sdk.language] || row.description || ""}
    Timer {interval:120;repeat:true;running:root.sdk.active && !!root.skillJob;onTriggered:if(!root.skillPolling)root.skillPolling=!!root.call("skillsJob",{id:root.skillJob})}
    property var queuePreview: ({})
    QtObject {
        id:agentQueueController
        readonly property var queuedMessages:root.state.queue || []
        function steerQueued(id){root.call("prioritizeRequest",{id:id})}
        function removeQueued(id){root.call("cancelRequest",{id:id})}
        function copy(text){root.sdk.copyText(text)}
        function editQueued(id){}
    }
    property double clock: Date.now()
    function activityText(row) {
        if (row.state === "quota_paused") return Umeko.I18n.t("模型额度不足，等待切换")
        if (!row.busy) return row.queued ? Umeko.I18n.t("排队中") : Umeko.I18n.t("空闲")
        const elapsed = row.busySince ? Math.max(0, Math.floor((clock - row.busySince) / 1000)) : 0
        return Umeko.I18n.t("运行中") + " " + Math.floor(elapsed / 60) + ":" + String(elapsed % 60).padStart(2, "0")
    }
    Timer {interval:1000;repeat:true;running:root.sdk.active;onTriggered:root.clock=Date.now()}
    readonly property var current: state.agents.find(row => row.id===selected) || ({})
    readonly property string helpTitle: Umeko.I18n.t("全局智能体")
    readonly property string helpText: Umeko.I18n.t("全局智能体拥有独立的对话和上下文，可以与普通会话或其他全局智能体直接通信。")
    color: c.surface
    function call(method,args) {
        const id=sdk.call(method,args || {})
        if(!id){error=Umeko.I18n.t("服务忙，请稍后重试");return}
        const next=Object.assign({},pending);next[id]=method;pending=next
        return id
    }
    function refresh() {
        if (polling) return
        snapshotSelection = selected
        const args = {selected: selected, revision: state.selectedId === selected ? state.revision : -1, includeMessages: false}
        if (createDialog.showingTools) args.toolsFor = editing
        polling = !!call("snapshot", args)
    }
    property string returnSection: "agents"
    function openAgentNow(id, fromSection) {
        captureDraft(selected, true)
        sdk.flushGlobalAgentDrafts()
        if (!sdk.openConversation(id)) return
        chatModelPopup.close()
        if (id) returnSection = fromSection || "agents"
        selected = id
        restoreDraft(id)
        section = id ? "agents" : returnSection
        refresh()
    }
    function notifyGlobalComposition() {
        sdk.setPaneComposing("global_agent", !!input.editor.inputMethodComposing
                             || String(input.editor.preeditText || "").length > 0)
    }
    function openAgent(id, fromSection) {
        if (input.editor.inputMethodComposing || String(input.editor.preeditText || "").length > 0) {
            pendingAgent = id
            pendingAgentSection = fromSection || "agents"
            pendingAgentRequested = true
            if (typeof input.prepareForNavigation === "function") input.prepareForNavigation()
            notifyGlobalComposition()
            return
        }
        openAgentNow(id, fromSection)
    }
    function finishPendingAgent() {
        if (deferredRestore) syncRestoredDraft(deferredRestore.id, deferredRestore.before)
        if (!pendingAgentRequested) return
        if (input.editor.inputMethodComposing || String(input.editor.preeditText || "").length > 0) return
        const id = pendingAgent
        const fromSection = pendingAgentSection
        pendingAgent = ""
        pendingAgentSection = "agents"
        pendingAgentRequested = false
        if (typeof input.prepareForNavigation === "function") input.navigationPending = false
        openAgentNow(id, fromSection)
    }
    function showPetAssistantSettings() {
        const id = sdk.petAssistantSettingsTarget
        if (!id || !sdk.active || formSubmitting || !state.agents.some(row => row.id === id)) return
        form(sdk.takePetAssistantSettings())
        editingPetAssistant = true
        Qt.callLater(openPetModelChooser)
    }
    function openPetModelChooser() {
        if (editingPetAssistant && createDialog.opened && !formModelPopup.desiredOpen)
            formModelPopup.open()
    }
    function form(id) {
        formSubmitting=false
        editing=id || ""
        editingPetAssistant = false
        const row=state.agents.find(value=>value.id===editing) || ({})
        editingBuiltin = !!editing && (row.builtin === true || row.managedBy === "desktop-pet")
        switchOnly=!!editing && (row.busy || row.state==="quota_paused")
        nameInput.text=row.autoName?"":row.name || ""
        instructions.text=row.instructions || ""
        chosenSkills=(row.skills || []).slice()
        chosenTools=(row.tools || []).slice()
        chosenCharacter=state.appearances.some(value=>value.id===row.character)?row.character:(state.defaultCharacter || "")
        selectFormModel(state.models.find(value => value.id === (row.model || state.defaultModel))
                        || state.models[0], row.reasoningEffort)
        createDialog.tab = 0
        createDialog.skillsLoaded = false
        createDialog.writing = false
        activeAutomaticTools = desktopTools
        widgetToolCatalog = []
        skillPage.reset()
        toolPage.reset()
        instructions.cursorPosition = 0
        formError.text="";createDialog.open()
        Qt.callLater(() => formScroll.contentItem.contentY = formScroll.contentItem.originY)
    }
    function submitForm() {
        if(formSubmitting)return
        if (!formRoute) { formError.text=Umeko.I18n.t("请先在设置中添加模型供应商"); return }
        const selection = {id:editing, model:formModelAlias, reasoningEffort:formEffort}
        formSubmitting = !!(switchOnly ? call("setModel", selection)
            : call(editing ? "update" : "create", Object.assign(selection, {
                name:nameInput.text, character:chosenCharacter,
                instructions:instructions.text, skills:chosenSkills, tools:chosenTools
            })))
    }
    function send(value, priority) {
        if (!selected || Object.values(pendingSends).some(send => send.agent === selected)) return
        const revision = captureDraft(selected) ? sdk.globalAgentDraft(selected).revision : undefined
        const files = currentAttachments
        const request = call("send", {id:selected, text:value, draftRevision:revision, priority:priority, attachments:files.map(item => item.url)})
        if (request) pendingSends = Object.assign({}, pendingSends, {[request]: {
            agent:selected, value:value, revision:revision, editorRevision:editorRevision, files:files.map(item => item.id)
        }})
    }
    function persistDraft() {
        if (!sdk || typeof sdk.saveGlobalAgentDraft !== "function") return
        captureDraft(selected, true)
        sdk.flushGlobalAgentDrafts()
    }
    Component.onCompleted: refresh()
    Component.onDestruction: persistDraft()
    Connections {
        target: input.editor
        function onInputMethodComposingChanged() { root.notifyGlobalComposition(); if (!input.editor.inputMethodComposing) Qt.callLater(root.finishPendingAgent) }
        function onPreeditTextChanged() { root.notifyGlobalComposition(); if (!String(input.editor.preeditText || "").length) Qt.callLater(root.finishPendingAgent) }
    }
    Connections {
        target: root.sdk
        ignoreUnknownSignals: true
        function onEvent(topic, data) {
            if (topic === "globalAgentDraftFilesChanged" && data.id === root.selected)
                root.mergeDraftFiles(data.id, root.sdk.globalAgentDraft(data.id))
            if (topic === "globalAgentDraftRestored") root.syncRestoredDraft(data.id, root.drafts[data.id] || "")
        }
        function onActiveChanged() { if (!root.sdk.active) root.persistDraft() }
    }
    Timer {interval:650;repeat:true;running:root.sdk.active;onTriggered:root.refresh()}
    Connections {
        target:root.sdk
        function onPetAssistantSettingsTargetChanged() {
            if (root.sdk.petAssistantSettingsTarget) root.refresh()
        }
        function onActiveChanged() {
            if (root.sdk.active && root.sdk.petAssistantSettingsTarget) root.refresh()
        }
        function onResponse(id,value) {
            if(!root.pending[id])return
            const method=root.pending[id];const next=Object.assign({},root.pending);delete next[id];root.pending=next
            if(["create","update","setModel"].includes(method))root.formSubmitting=false
            if(method==="snapshot")root.polling=false
            if(method==="listSkills" || method==="importSkills")root.skillStarting=false
            if(method==="skillsJob")root.skillPolling=false
            if(["listSkills","importSkills","skillsJob"].includes(method)) {
                if(!value.ok){root.skillJob="";root.skillError=value.error || Umeko.I18n.t("Skills 加载失败");return}
                const result=value.result || ({})
                if(method!=="skillsJob"){root.skillJob=result.jobId || "";return}
                if(result.status==="running")return
                root.skillJob=""
                if(result.status!=="completed" || !result.result || !result.result.ok){root.skillError=(result.result || {}).error || Umeko.I18n.t("Skills 加载失败");return}
                const skills = result.result.skills || []
                const imported = result.result.imported || []
                if (imported.length) {
                    // Show the new choices without enabling them on the user's behalf.
                    const ids = new Set(imported.map(name => "imported:" + name))
                    root.skillCatalog = skills.filter(row => ids.has(row.id)).concat(skills.filter(row => !ids.has(row.id)))
                    skillPage.reset()
                } else {
                    root.skillCatalog = skills
                }
                return
            }
            const sent = root.pendingSends[id]
            if (sent) {
                const remaining = Object.assign({}, root.pendingSends)
                delete remaining[id]
                root.pendingSends = remaining
            }
            if (!value.ok) {
                root.error = value.error || Umeko.I18n.t("操作失败")
                if (method === "clearHistory") root.clearHistoryError = root.error
                else if (createDialog.opened) formError.text = root.error
                return
            }
            root.error=""
            if(method==="snapshot") {
                if(root.snapshotSelection!==root.selected){Qt.callLater(root.refresh);return}
                const data=value.result
                if (createDialog.showingTools && data.automaticTools && data.automaticTools.agent === root.editing) {
                    root.activeAutomaticTools = data.automaticTools.names
                    root.widgetToolCatalog = (data.automaticTools.catalog || []).map(tool =>
                        ({id: tool.name, automatic: true, description: tool.description}))
                }
                if(data.unchanged){root.showPetAssistantSettings();return}
                root.state = data
                if (createDialog.opened && root.editing && !data.agents.some(agent => agent.id === root.editing))
                    createDialog.close()
                if (root.selected && !data.agents.some(agent => agent.id === root.selected))
                    root.openAgent("")
                root.showPetAssistantSettings()
            } else {
                if(method==="create"){directory.resetFilters();root.openAgent(value.result.id);root.section="agents";createDialog.close()}
                if(method==="update" || method==="setModel")createDialog.close()
                if (sent) {
                    if (Number.isInteger(sent.revision) && root.selected === sent.agent && root.editorRevision === sent.editorRevision) {
                        input.text = ""
                        if (root.drafts[sent.agent] === sent.value) {
                            const nextDrafts = Object.assign({}, root.drafts)
                            delete nextDrafts[sent.agent]
                            root.drafts = nextDrafts
                        }
                        root.setAttachments(sent.agent, (root.stagedAttachments[sent.agent] || [])
                            .filter(item => !sent.files.includes(item.id)))
                        root.captureDraft(sent.agent)
                    }
                }
                if (method === "clearHistory") clearHistoryDialog.close()
                if(method==="delete"){if (root.selected === root.deleteId) root.openAgent("");deleteDialog.close()}
                root.refresh()
            }
        }
    }
    component LabelText: Text {
        color:root.c.ink;font.pixelSize:14*root.sdk.scale;textFormat:Text.PlainText
        elide:Text.ElideRight
    }
    component SmallButton: Button {
        id:button
        property bool primary:false
        property bool dangerous:false
        property string glyphName:""
        font.pixelSize:13*root.sdk.scale
        implicitHeight:36;leftPadding:12;rightPadding:12
        contentItem:Item {
            implicitWidth:button.glyphName ? 16*root.sdk.scale : btnText.implicitWidth
            implicitHeight:Math.max(16*root.sdk.scale, btnText.implicitHeight)
            Umeko.Glyph {visible:button.glyphName!=="";anchors.centerIn:parent;name:button.glyphName;color:button.dangerous?root.c.danger:button.primary?"white":root.c.ink;width:16*root.sdk.scale;height:width;opacity:button.enabled?1:0.4}
            Text {id:btnText;visible:button.glyphName==="";anchors.fill:parent;text:button.text;color:button.dangerous?root.c.danger:button.primary?"white":root.c.ink;font:button.font;horizontalAlignment:Text.AlignHCenter;verticalAlignment:Text.AlignVCenter;opacity:button.enabled?1:0.4}
        }
        background:Rectangle {radius:10;color:button.primary?root.c.accent:button.down?root.c.hover:root.c.bg;border.color:button.primary?root.c.accent:root.c.line;border.width:1;opacity:button.enabled?1:0.6}
    }
    component Field: TextField {
        color:root.c.ink;font.pixelSize:14*root.sdk.scale
        placeholderTextColor:root.c.muted;implicitHeight:42;leftPadding:12;rightPadding:12
        background:Rectangle {radius:10;color:root.c.bg;border.color:parent.activeFocus?root.c.accent:root.c.line}
    }
    component SectionTab: AbstractButton {
        id: tab
        required property string target
        readonly property bool activeTab: root.section === target
        Layout.fillHeight: true
        implicitWidth: titleRow.implicitWidth + 8
        Accessible.role: Accessible.PageTab
        Accessible.selected: activeTab
        Accessible.name: text
        onClicked: root.section = target
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        contentItem: Row {
            id: titleRow
            spacing: 6
            LabelText {
                anchors.verticalCenter: parent.verticalCenter
                text: tab.text
                font.pixelSize: Math.min(Umeko.Theme.font(14), Math.floor(tabs.width / 15))
                color: tab.activeTab || tab.hovered ? root.c.ink : root.c.muted
                font.weight: tab.activeTab ? Font.DemiBold : Font.Medium
            }
            Rectangle {
                visible: tab.target === "agents" && tabs.width >= Umeko.Theme.control(235)
                anchors.verticalCenter: parent.verticalCenter
                width: Math.max(height, number.implicitWidth + 11)
                height: Umeko.Theme.control(19)
                radius: height / 2
                color: tab.activeTab ? root.c.accentBg : root.c.hover
                LabelText {
                    id: number
                    anchors.centerIn: parent
                    text: root.state.agents.length
                    font.pixelSize: Umeko.Theme.font(11)
                    font.weight: Font.Medium
                    color: tab.activeTab ? root.c.accent : root.c.muted
                }
            }
        }
        background: Rectangle {
            color: "transparent"
            border.color: tab.visualFocus ? root.c.accent : "transparent"
            radius: 6
            Rectangle {
                visible: tab.activeTab
                anchors.bottom: parent.bottom
                height: 2
                width: titleRow.implicitWidth
                radius: 1
                color: root.c.accent
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        anchors.topMargin: root.selected ? 16 : 0
        spacing: 12
        Item {
            visible: !root.selected
            Layout.fillWidth: true
            Layout.preferredHeight: Umeko.Theme.control(50)
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: root.c.line }
            RowLayout {
                id: tabs
                anchors.fill: parent
                spacing: 8
                SectionTab {
                    objectName: "globalSubagentsTabButton"
                    target: "agents"
                    text: Umeko.I18n.t("智能体")
                }
                SectionTab {
                    objectName: "groupChatTabButton"
                    target: "group"
                    text: Umeko.I18n.t("群聊")
                }
                Item { Layout.fillWidth: true }
                Umeko.ActionButton {
                    objectName: "globalSubagentsHelpButton"
                    visible: root.section === "agents"
                    Layout.preferredWidth: Math.min(42, Umeko.Theme.control(30))
                    Layout.preferredHeight: Layout.preferredWidth
                    glyph: "help"
                    quiet: true
                    hint: Umeko.I18n.t("使用说明")
                    Accessible.name: hint
                    onClicked: helpPopup.open()
                }
                Umeko.ActionButton {
                    objectName: "newGlobalAgentButton"
                    visible: root.section === "agents"
                    Layout.preferredHeight: Umeko.Theme.control(32)
                    primary: true
                    glyph: "plus"
                    text: tabs.width < Umeko.Theme.control(310) ? "" : Umeko.I18n.t("创建")
                    hint: Umeko.I18n.t("创建全局智能体")
                    Accessible.name: hint
                    onClicked: root.form("")
                }
            }
        }
        RowLayout {
            visible: !!root.selected
            Layout.fillWidth: true
            spacing: 10
            SmallButton { glyphName: "chevron-left"; Accessible.name: Umeko.I18n.t("返回"); onClicked: root.openAgent("") }
            Image {
                source: root.current.portrait || ""
                Layout.preferredWidth: 38; Layout.preferredHeight: 38
                fillMode: Image.PreserveAspectFit
                sourceSize.width: 76; sourceSize.height: 76
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                LabelText {
                    objectName: "globalSubagentsHeading"
                    text: root.current.name || Umeko.I18n.t("全局智能体")
                    font.pixelSize: 19 * root.sdk.scale
                    font.weight: Font.DemiBold
                    Layout.fillWidth: true
                }
                LabelText {
                    text: root.activityText(root.current)
                    color: root.c.muted
                    font.pixelSize: 12 * root.sdk.scale
                    Layout.fillWidth: true
                }
            }
            Umeko.ActionButton {
                objectName: "openGlobalAgentSettings"
                visible: !root.current.busy && root.current.state !== "quota_paused"
                quiet: true
                glyph: "settings"
                hint: Umeko.I18n.t("设置")
                Layout.preferredWidth: 32
                Layout.preferredHeight: 36
                onClicked: root.form(root.selected)
            }
        }
        LabelText {visible:!!root.error || !!root.state.error;text:root.error || root.state.error || "";color:root.c.danger;wrapMode:Text.Wrap;elide:Text.ElideNone;Layout.fillWidth:true}
        StackLayout {
            Layout.fillWidth:true;Layout.fillHeight:true
            currentIndex:root.selected?1:root.section==="agents"?0:2
            AgentDirectory {
                id: directory
                agents: root.state.agents
                onOpenAgent: id => root.openAgent(id)
                onConfigure: id => root.form(id)
                activityText: row => root.activityText(row)
            }
            ColumnLayout {
                spacing:12
                Loader {
                    id:conversation
                    Layout.fillWidth:true;Layout.fillHeight:true
                    active:!!root.selected && !!root.sdk.conversation
                    sourceComponent:root.sdk.conversationComponent
                    onLoaded: {
                        item.controller=root.sdk.conversation
                        item.viewName="globalAgentConversation"
                        item.messagePrefix="widget"
                        item.assistantName=Qt.binding(()=>root.current.name || Umeko.I18n.t("全局智能体"))
                        item.portrait=Qt.binding(()=>root.current.portrait || "")
                        item.replyPortrait=Qt.binding(()=>root.current.replyPortrait || root.current.portrait || "")
                    }
                }
                Rectangle {
                    visible:!!root.state.approval && !!root.state.approval.id
                    Layout.fillWidth:true;implicitHeight:approvalBox.implicitHeight+24;radius:12;color:root.c.accentBg;border.color:root.c.accent
                    ColumnLayout {id:approvalBox;anchors.fill:parent;anchors.margins:12;spacing:8
                        LabelText {text:(root.state.approval || {}).title || Umeko.I18n.t("等待你的确认");font.weight:Font.Medium;Layout.fillWidth:true}
                        ScrollView {Layout.fillWidth:true;Layout.preferredHeight:Math.min(120,approvalDetail.implicitHeight);clip:true
                            TextArea {id:approvalDetail;text:((root.state.approval || {}).detail || "").slice(0,16000);readOnly:true;selectByMouse:true;wrapMode:TextArea.Wrap;color:root.c.ink;font.pixelSize:12*root.sdk.scale;background:null;padding:0}
                        }
                        Field {id:approvalInput;visible:["input","editor"].includes((root.state.approval || {}).method);Layout.fillWidth:true;placeholderText:Umeko.I18n.t("回复")}
                        Umeko.Picker {id:approvalChoice;plainText:true;visible:(root.state.approval || {}).method==="select";model:(root.state.approval || {}).options || [];Layout.fillWidth:true}
                        RowLayout {Layout.fillWidth:true;Item {Layout.fillWidth:true}
                            SmallButton {text:Umeko.I18n.t("拒绝");onClicked:root.call("respond",{id:root.selected,requestId:root.state.approval.id,value:root.state.approval.method==="confirm"?false:null})}
                            SmallButton {objectName:"confirmGlobalAgentApproval";text:Umeko.I18n.t("确认");primary:true;onClicked:root.call("respond",{id:root.selected,requestId:root.state.approval.id,value:root.state.approval.method==="confirm"?true:root.state.approval.method==="select"?approvalChoice.currentText:approvalInput.text})}
                        }
                    }
                }
                ColumnLayout {
                    Layout.fillWidth:true;spacing:0
                    Loader {
                        id:busQueue;objectName:"globalAgentPendingQueue"
                        Layout.fillWidth:true;Layout.preferredHeight:item?item.implicitHeight:0
                        visible:Layout.preferredHeight>0
                        sourceComponent:root.sdk.queuedMessagesComponent
                        onLoaded:{item.controller=agentQueueController;item.objectPrefix="global_agent_";item.primaryActionText=Umeko.I18n.t("优先");item.showSourceNames=true;item.editEnabled=false;item.heightLimit=170*root.sdk.scale}
                        Connections {target:busQueue.item;function onInspected(message){root.queuePreview=message;queueMessageDialog.open()}}
                    }
                    Umeko.PaneChatComposer {
                        id: input
                        objectName: "globalAgentComposer"
                        Layout.fillWidth: true
                        Layout.preferredHeight: implicitHeight
                        inputObjectName: "globalAgentInput"
                        imeToken: "global_agent"
                        onDraftSnapshotEdited: snapshot => {
                            if (!root.restoringDraft && snapshot.scopeKey === root.selected)
                                root.captureDraft(root.selected)
                        }
                        attachObjectName: "attachGlobalAgentFilesButton"
                        sendObjectName: "sendGlobalAgentButton"
                        usageObjectName: "globalAgentContextUsage"
                        modelObjectName: "globalAgentModelSelector"
                        voiceDestination: "global"
                        placeholder: root.current.busy ? Umeko.I18n.t("补充或引导当前任务…") : Umeko.I18n.t("输入任务…")
                        canSend: !!root.selected && !Object.values(root.pendingSends).some(send => send.agent === root.selected)
                        running: !!root.current.busy
                        stoppable: running || !!root.state.hasPendingDispatch
                        usageController: root.sdk.conversation
                        selectedModel: root.selected ? root.chatModel : null
                        modelChooserVisible: chatModelPopup.visible
                        attachments: root.currentAttachments
                        onFilesRequested: urls => root.acceptChatFiles(urls)
                        onRemoveAttachmentRequested: id => root.setAttachments(root.selected, attachments.filter(item => item.id !== id))
                        onVoiceSetupRequested: root.sdk.openAgentVoiceSettings()
                        onModelRequested: chatModelPopup.toggle()
                        onStopRequested: root.call("stop", {id:root.selected})
                        onSendRequested: (value, priority) => root.send(value, priority)
                        Umeko.ChatFileDrop {
                            anchors.fill: parent; z: 3; chatWindow: root
                            enabled: !!root.selected
                        }
                    }
                }
            }
            Item {
                id: groupChatHost
                property bool visited: false
                readonly property bool shown: root.groupChatVisible
                onShownChanged: if (shown) visited = true
                Loader {
                    id: groupChatLoader
                    anchors.top: parent.top
                    anchors.bottom: parent.bottom
                    Component.onCompleted: width = parent.width
                    Binding on width {
                        value: groupChatHost.width
                        when: groupChatHost.shown
                        restoreMode: Binding.RestoreNone
                    }
                    active: groupChatHost.visited || groupChatHost.shown
                    sourceComponent: GroupChat {
                        sdk: root.sdk
                        agents: root.state.agents
                        active: root.groupChatVisible
                        onOpenAgent: id => root.openAgent(id, "group")
                    }
                }
            }
        }
    }
    Umeko.ModelPopup {
        id: chatModelPopup
        objectName: "globalAgentModelPopup"
        parent: input.modelAnchor
        scopedModel: root.chatModel
        alignRight: true
        onModelRequested: (provider, alias) => {
            const route = root.state.models.find(row => row.id === alias && row.providerID === provider)
            if (route) root.setChatModel(alias, route.reasoningLevels.includes(root.chatModel.effort) ? root.chatModel.effort : "off")
        }
        onEffortRequested: effort => root.setChatModel(root.chatModel.alias, effort)
        onGroupRequested: {
            const group = root.state.models.find(row => row.group)
            if (group) root.setChatModel(group.id, "off")
        }
        onConfigure: root.sdk.openAgentProviderSettings()
    }
    Dialog {
        id:queueMessageDialog;objectName:"globalAgentQueueMessageDialog";anchors.centerIn:parent
        width:Math.min(460,root.width-28);height:Math.min(420,root.height-28);modal:true;padding:16
        background:Rectangle {radius:14;color:root.c.surface;border.color:root.c.line}
        contentItem:ColumnLayout {spacing:10
            LabelText {text:root.queuePreview.sourceTitle || Umeko.I18n.t("待处理消息");font.weight:Font.Medium;Layout.fillWidth:true}
            ScrollView {Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                TextArea {objectName:"globalAgentQueuePreviewText";text:root.queuePreview.text || "";readOnly:true;selectByMouse:true;wrapMode:TextArea.Wrap;color:root.c.ink;font.pixelSize:13*root.sdk.scale;background:null}
            }
            SmallButton {text:Umeko.I18n.t("关闭");Layout.alignment:Qt.AlignRight;onClicked:queueMessageDialog.close()}
        }
    }
    Popup {
        id:helpPopup;objectName:"globalSubagentsHelpPopup";parent:root
        width:Math.min(340,root.width-36);x:Math.max(18,root.width-width-18);y:64
        padding:14;focus:true;closePolicy:Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background:Rectangle {radius:12;color:root.c.surface;border.color:root.c.line}
        contentItem:ColumnLayout {spacing:8
            LabelText {objectName:"globalSubagentsHelpTitle";text:root.helpTitle;font.weight:Font.Medium;Layout.fillWidth:true}
            LabelText {objectName:"globalSubagentsHelpText";text:root.helpText;wrapMode:Text.Wrap;elide:Text.ElideNone;Layout.fillWidth:true;font.pixelSize:12*root.sdk.scale}
        }
    }
    Dialog {
        id: createDialog
        objectName: "createGlobalAgentDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true; focus: true
        closePolicy: Popup.CloseOnEscape
        readonly property real unit: root.sdk.scale
        readonly property real inset: 26 * unit
        property int tab: 0
        property bool writing: false
        property bool skillsLoaded: false
        readonly property var appearance: root.state.appearances.find(row => row.id === root.chosenCharacter)
        readonly property bool showingTools: opened && tab === 2
        width: Math.min((root.switchOnly ? 480 : 756) * unit, (parent ? parent.width : root.width) - 36)
        height: Math.min((root.switchOnly ? 246 : 638) * unit, (parent ? parent.height : root.height) - 36)
        padding: 0
        background: Rectangle { radius: 16; color: root.c.surface; border.color: root.c.line }
        Overlay.modal: Rectangle { color: "#520e172b" }
        onOpened: if (root.editingPetAssistant) Qt.callLater(root.openPetModelChooser)
        onClosed: formModelPopup.close()
        function showPage(index) {
            if (index === tab) return
            tab = index
            if (index === 1 && !skillsLoaded) {
                skillsLoaded = true
                root.loadSkills()
            }
            if (index === 2) root.refresh()
        }
        contentItem: ColumnLayout {
            spacing: 0
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: createDialog.inset; Layout.rightMargin: 16 * createDialog.unit
                Layout.topMargin: 15 * createDialog.unit; Layout.bottomMargin: 10 * createDialog.unit
                LabelText {
                    Layout.maximumWidth: createDialog.availableWidth * 0.65
                    text: root.editingPetAssistant ? Umeko.I18n.t("悬浮小助手设置")
                        : root.switchOnly ? Umeko.I18n.t("切换模型")
                        : root.editing ? Umeko.I18n.t("全局智能体设置") : Umeko.I18n.t("创建全局智能体")
                    font.pixelSize: 19 * createDialog.unit; font.weight: Font.DemiBold
                }
                Item { Layout.fillWidth: true }
                RowLayout {
                    visible: createDialog.tab !== 0
                    Layout.fillWidth: false
                    Layout.maximumWidth: 0.43 * createDialog.availableWidth
                    spacing: 8 * createDialog.unit
                    Image {
                        source: createDialog.appearance?.portrait || ""
                        Layout.preferredWidth: 28 * createDialog.unit; Layout.preferredHeight: Layout.preferredWidth
                        fillMode: Image.PreserveAspectFit; sourceSize.width: 64; sourceSize.height: 64
                    }
                    LabelText {
                        text: nameInput.text.trim() || Umeko.I18n.t(createDialog.appearance?.name || "")
                        Layout.minimumWidth: 0; font.pixelSize: 13 * createDialog.unit
                    }
                }
                Umeko.ActionButton {
                    objectName: "cancelGlobalCreation"
                    quiet: true; glyph: "x"
                    Accessible.name: Umeko.I18n.t("关闭")
                    onClicked: createDialog.close()
                }
            }
            RowLayout {
                visible: !root.switchOnly
                Layout.leftMargin: createDialog.inset
                spacing: 26 * createDialog.unit
                Repeater {
                    id: agentTabs
                    model: [Umeko.I18n.t("基本信息"), "Skills", Umeko.I18n.t("工具")]
                    delegate: Button {
                        id: tabButton
                        required property int index
                        required property string modelData
                        readonly property int amount: index === 1 ? root.chosenSkills.length : root.chosenTools.length
                        objectName: ["globalAgentBasicButton", "globalAgentSkillsButton", "globalAgentToolsButton"][index]
                        text: modelData
                        Accessible.role: Accessible.PageTab
                        Accessible.name: text
                        checked: createDialog.tab === index
                        padding: 0
                        implicitHeight: 42 * createDialog.unit
                        onClicked: createDialog.showPage(index)
                        Keys.onLeftPressed: if (index > 0) agentTabs.itemAt(index - 1).forceActiveFocus(Qt.TabFocusReason)
                        Keys.onRightPressed: if (index < 2) agentTabs.itemAt(index + 1).forceActiveFocus(Qt.TabFocusReason)
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        contentItem: RowLayout {
                            spacing: 7 * createDialog.unit
                            LabelText {
                                text: tabButton.text
                                font.weight: tabButton.checked ? Font.DemiBold : Font.Medium
                                color: tabButton.checked || tabButton.hovered ? root.c.accent : root.c.ink
                            }
                            Rectangle {
                                visible: tabButton.index !== 0
                                radius: 6
                                implicitWidth: Math.max(21 * createDialog.unit, countLabel.implicitWidth + 10)
                                implicitHeight: 19 * createDialog.unit
                                color: tabButton.checked ? root.c.accentBg : root.c.hover
                                LabelText {
                                    id: countLabel
                                    anchors.centerIn: parent
                                    text: tabButton.amount
                                    font.pixelSize: 11 * createDialog.unit; font.weight: Font.DemiBold
                                    color: tabButton.checked ? root.c.accent : root.c.muted
                                }
                            }
                        }
                        background: Rectangle {
                            color: "transparent"
                            border.color: tabButton.visualFocus ? root.c.accent : "transparent"
                            Rectangle {
                                visible: tabButton.checked
                                anchors.bottom: parent.bottom; width: parent.width; height: 2
                                radius: 1; color: root.c.accent
                            }
                        }
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: root.c.line }
            StackLayout {
                Layout.fillHeight: true; Layout.minimumHeight: 0
                Layout.fillWidth: true; Layout.minimumWidth: 0
                Layout.leftMargin: createDialog.inset; Layout.rightMargin: createDialog.inset
                Layout.topMargin: 20 * createDialog.unit; Layout.bottomMargin: 18 * createDialog.unit
                currentIndex: createDialog.tab
                ScrollView {
                    id: formScroll
                    objectName: "globalAgentFormScroll"
                    Layout.minimumHeight: 0; Layout.minimumWidth: 0
                    clip: true; ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    contentWidth: availableWidth
                    contentHeight: formBody.implicitHeight
                    implicitHeight: 0
                    implicitWidth: 0
                    ColumnLayout {
                        id: formBody
                        width: formScroll.availableWidth
                        height: Math.max(implicitHeight, formScroll.availableHeight)
                        spacing: 20 * createDialog.unit
                        GridLayout {
                            visible: !createDialog.writing
                            Layout.fillWidth: true
                            columns: formBody.width < 510 * createDialog.unit ? 1 : 2
                            columnSpacing: 18 * createDialog.unit
                            rowSpacing: 16 * createDialog.unit
                            ColumnLayout {
                                visible: !root.switchOnly
                                Layout.fillWidth: true; Layout.preferredWidth: 3
                                spacing: 8 * createDialog.unit
                                LabelText { id: nameLabel; text: Umeko.I18n.t("名称"); font.weight: Font.Medium }
                                Field {
                                    id: nameInput
                                    objectName: "globalAgentName"
                                    Accessible.name: nameLabel.text
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                    implicitHeight: 42 * createDialog.unit
                                    placeholderText: Umeko.I18n.t("留空使用人物名")
                                    maximumLength: 60
                                    background: Rectangle {
                                        radius: 8; color: root.c.surface
                                        border.color: nameInput.activeFocus ? root.c.accent : root.c.line
                                    }
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.preferredWidth: 4
                                spacing: 8 * createDialog.unit
                                LabelText { text: Umeko.I18n.t("成员模型"); font.weight: Font.Medium }
                                Umeko.ModelSelectorButton {
                                    id: formModelButton
                                    objectName: "globalAgentModel"
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                    Layout.preferredHeight: 42 * createDialog.unit
                                    sideModel: root.formModel
                                    chooserVisible: formModelPopup.visible
                                    quiet: false
                                    contentItem: RowLayout {
                                        LabelText {
                                            Layout.leftMargin: 12 * createDialog.unit
                                            Layout.fillWidth: true; Layout.minimumWidth: 0
                                            text: formModelButton.accessibleLabel
                                        }
                                        Umeko.Glyph {
                                            Layout.rightMargin: 12 * createDialog.unit
                                            Layout.preferredWidth: 14 * createDialog.unit
                                            Layout.preferredHeight: Layout.preferredWidth
                                            name: formModelButton.chooserVisible ? "chevron-up" : "chevron-down"
                                        }
                                    }
                                    onClicked: formModelPopup.toggle()
                                }
                                Umeko.ModelPopup {
                                    id: formModelPopup
                                    objectName: "globalAgentSettingsModelPopup"
                                    parent: formModelButton
                                    scopedModel: root.formModel
                                    openBelow: anchorPosition.y < (anchorWindow?.height || 0) / 2
                                    onModelRequested: (provider, alias) => {
                                        const route = root.state.models.find(row => row.id === alias && row.providerID === provider)
                                        if (route) root.selectFormModel(route, root.formEffort)
                                    }
                                    onEffortRequested: effort => root.formEffort = effort
                                    onGroupRequested: root.selectFormModel(root.state.models.find(row => row.group), "off")
                                    onConfigure: { createDialog.close(); root.sdk.openAgentProviderSettings() }
                                }
                            }
                        }
                        ColumnLayout {
                            visible: !root.switchOnly && !createDialog.writing
                            Layout.fillWidth: true
                            spacing: 8 * createDialog.unit
                            LabelText { text: Umeko.I18n.t("形象"); font.weight: Font.Medium }
                            GridView {
                                id: portraits
                                objectName: "globalAgentPortraits"
                                Layout.fillWidth: true
                                Layout.preferredHeight: Math.min(2 * cellHeight, Math.ceil(count / columns) * cellHeight)
                                readonly property int columns: Math.max(1, Math.min(7, Math.floor(width / (86 * createDialog.unit))))
                                cellWidth: Math.floor(width / columns)
                                cellHeight: 98 * createDialog.unit
                                clip: true
                                model: root.state.appearances
                                currentIndex: (model || []).findIndex(row => row.id === root.chosenCharacter)
                                ScrollBar.vertical: ScrollBar {}
                                delegate: Button {
                                    id: portrait
                                    required property var modelData
                                    objectName: "globalAgentPortrait_" + modelData.id
                                    width: portraits.cellWidth - 6 * createDialog.unit
                                    height: portraits.cellHeight - 6 * createDialog.unit
                                    text: Umeko.I18n.t(modelData.name)
                                    checked: root.chosenCharacter === modelData.id
                                    onClicked: root.chosenCharacter = modelData.id
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 10
                                        color: portrait.checked ? root.c.accentBg : portrait.hovered ? root.c.hover : root.c.bg
                                        border.color: portrait.checked || portrait.visualFocus ? root.c.accent : "transparent"
                                    }
                                    contentItem: Column {
                                        spacing: 5 * createDialog.unit
                                        topPadding: 4 * createDialog.unit
                                        Image {
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            source: portrait.modelData.portrait
                                            width: 52 * createDialog.unit; height: width
                                            fillMode: Image.PreserveAspectFit
                                            sourceSize.width: width * 2; sourceSize.height: height * 2
                                        }
                                        LabelText {
                                            text: portrait.text
                                            font.pixelSize: 12 * createDialog.unit
                                            color: portrait.checked ? root.c.accent : root.c.ink
                                            font.weight: portrait.checked ? Font.DemiBold : Font.Normal
                                            width: parent.width
                                            horizontalAlignment: Text.AlignHCenter
                                        }
                                    }
                                }
                            }
                        }
                        ColumnLayout {
                            visible: !root.switchOnly
                            Layout.fillWidth: true; Layout.fillHeight: true
                            spacing: 8 * createDialog.unit
                            RowLayout {
                                LabelText { id: roleLabel; text: Umeko.I18n.t("职责与偏好"); font.weight: Font.Medium }
                                Item { Layout.fillWidth: true }
                                LabelText {
                                    text: instructions.length + " / 8000"
                                    color: instructions.length > 8000 ? root.c.danger : root.c.muted
                                    font.pixelSize: 12 * createDialog.unit
                                }
                                Umeko.ActionButton {
                                    objectName: "expandGlobalAgentInstructions"
                                    quiet: true
                                    glyph: createDialog.writing ? "minus" : "expand"
                                    hint: createDialog.writing ? Umeko.I18n.t("收起") : Umeko.I18n.t("展开编辑")
                                    Accessible.name: hint
                                    Layout.preferredWidth: 26 * createDialog.unit
                                    Layout.preferredHeight: Layout.preferredWidth
                                    onClicked: {
                                        createDialog.writing = !createDialog.writing
                                        instructions.forceActiveFocus()
                                    }
                                }
                            }
                            Rectangle {
                                Layout.fillWidth: true; Layout.fillHeight: true
                                implicitHeight: 138 * createDialog.unit
                                radius: 8; color: root.c.surface
                                border.color: instructions.activeFocus ? root.c.accent : root.c.line
                                ScrollView {
                                    anchors.fill: parent; anchors.margins: 6
                                    clip: true
                                    TextArea {
                                        id: instructions
                                        objectName: "globalAgentInstructions"
                                        Accessible.name: roleLabel.text
                                        placeholderText: Umeko.I18n.t("描述它的任务、工作方式或回复风格（可选）")
                                        padding: 6 * createDialog.unit
                                        color: root.c.ink; placeholderTextColor: root.c.muted
                                        wrapMode: TextArea.Wrap; font.pixelSize: 14 * createDialog.unit
                                        background: null
                                    }
                                }
                            }
                        }
                    }
                }
                AgentCatalog {
                    id: skillPage
                    host: root; skills: true
                    actions: [
                        Umeko.ActivitySpinner { visible: root.skillWorking; running: visible },
                        Umeko.ActionButton {
                            objectName: "importGlobalAgentSkill"
                            text: Umeko.I18n.t("导入")
                            glyph: "plus"
                            enabled: !root.skillWorking
                            onClicked: skillImportMenu.openAt(Qt.point(width - skillImportMenu.width, height + 4))
                            Umeko.FloatingMenu {
                                id: skillImportMenu
                                objectName: "globalAgentSkillImportMenu"
                                transformOrigin: Popup.TopRight
                                implicitWidth: Math.ceil(Math.max(folderAction.implicitWidth, archiveAction.implicitWidth) + leftPadding + rightPadding)
                                Umeko.ContextAction {
                                    id: folderAction
                                    objectName: "globalAgentImportFolder"
                                    text: Umeko.I18n.t("从文件夹导入…")
                                    glyph: "folder"
                                    onTriggered: skillFolderPicker.open()
                                }
                                Umeko.ContextAction {
                                    id: archiveAction
                                    objectName: "globalAgentImportArchive"
                                    text: Umeko.I18n.t("从压缩包导入…")
                                    glyph: "archive"
                                    onTriggered: skillFilePicker.open()
                                }
                            }
                        }
                    ]
                }
                AgentCatalog {
                    id: toolPage
                    host: root; skills: false
                    actions: [
                        Umeko.ActionButton {
                            objectName: "selectAllGlobalAgentTools"
                            text: Umeko.I18n.t("全选")
                            enabled: toolPage.matchingTools.some(tool => !root.chosenTools.includes(tool.id))
                            onClicked: {
                                const ids = new Set(root.chosenTools.concat(toolPage.matchingTools.map(tool => tool.id)))
                                root.chosenTools = root.nativeToolCatalog.filter(tool => ids.has(tool.id)).map(tool => tool.id)
                            }
                        },
                        Umeko.ActionButton {
                            objectName: "resetGlobalAgentTools"
                            text: Umeko.I18n.t("恢复默认")
                            enabled: !toolPage.query && root.chosenTools.length > 0
                            onClicked: root.chosenTools = []
                        }
                    ]
                }
            }
            LabelText {
                objectName: "globalAgentSkillError"
                visible: createDialog.tab === 1 && !!text
                text: root.skillError
                color: root.c.danger
                Layout.fillWidth: true; Layout.leftMargin: createDialog.inset; Layout.rightMargin: createDialog.inset
                Layout.bottomMargin: 10; wrapMode: Text.Wrap; elide: Text.ElideNone
            }
            LabelText {
                id: formError
                visible: !!text
                color: root.c.danger
                Layout.fillWidth: true; Layout.leftMargin: createDialog.inset; Layout.rightMargin: createDialog.inset
                Layout.bottomMargin: 10; wrapMode: Text.Wrap; elide: Text.ElideNone
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: root.c.line }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: createDialog.inset; Layout.rightMargin: createDialog.inset
                Layout.topMargin: 15 * createDialog.unit; Layout.bottomMargin: 15 * createDialog.unit
                spacing: 10 * createDialog.unit
                Umeko.ActionButton {
                    objectName: "globalAgentMoreActions"
                    visible: !!root.editing && !(root.switchOnly && root.editingBuiltin)
                    quiet: true; glyph: "more"
                    text: Umeko.I18n.t("更多操作")
                    onClicked: moreActions.openAt(Qt.point(0, -moreActions.height - 4))
                    Umeko.FloatingMenu {
                        id: moreActions
                        objectName: "globalAgentActionsMenu"
                        transformOrigin: Popup.BottomLeft
                        Umeko.ContextAction {
                            objectName: "clearGlobalAgentHistory"
                            visible: !root.switchOnly
                            text: Umeko.I18n.t("清空聊天记录")
                            glyph: "clock"
                            onTriggered: {
                                root.clearHistoryId = root.editing
                                root.clearHistoryError = ""
                                clearHistoryDialog.open()
                            }
                        }
                        Umeko.ContextAction {
                            objectName: "deleteGlobalAgentButton"
                            visible: !root.editingBuiltin
                            text: Umeko.I18n.t("删除全局智能体")
                            destructive: true; glyph: "trash"
                            onTriggered: { root.deleteId = root.editing; deleteDialog.open() }
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                Umeko.ActionButton {
                    text: Umeko.I18n.t("取消")
                    Layout.minimumWidth: 78 * createDialog.unit
                    onClicked: createDialog.close()
                }
                Umeko.ActionButton {
                    objectName: "confirmCreateGlobalAgent"
                    text: root.switchOnly ? Umeko.I18n.t("应用模型")
                        : root.editing ? Umeko.I18n.t("保存") : Umeko.I18n.t("创建")
                    Layout.minimumWidth: 86 * createDialog.unit
                    primary: true; enabled: !root.formSubmitting
                    onClicked: root.submitForm()
                }
            }
        }
    }
    NativeDialogs.FolderDialog {
        id: skillFolderPicker
        objectName: "globalAgentSkillFolderPicker"
        title: Umeko.I18n.t("导入 Skill 文件夹")
        onAccepted: root.loadSkills("importSkills", {source: selectedFolder.toString()})
    }
    NativeDialogs.FileDialog {
        id: skillFilePicker
        objectName: "globalAgentSkillFilePicker"
        title: Umeko.I18n.t("导入 Skill 压缩包")
        nameFilters: ["Skills (*.zip *.skill)"]
        onAccepted: root.loadSkills("importSkills", {source: selectedFile.toString()})
    }
    Dialog {
        id: clearHistoryDialog
        parent: Overlay.overlay
        objectName: "clearGlobalAgentHistoryDialog"
        anchors.centerIn: parent
        width: Math.min(380, parent.width - 28)
        modal: true; padding: 20
        background: Rectangle {radius:16;color:root.c.surface;border.color:root.c.line}
        contentItem: ColumnLayout {
            spacing: 18
            LabelText {
                text: Umeko.I18n.t("清空该全局智能体的聊天记录？")
                wrapMode: Text.Wrap; elide: Text.ElideNone; Layout.fillWidth: true
            }
            LabelText {
                visible: !!root.clearHistoryError
                text: root.clearHistoryError
                color: root.c.danger
                wrapMode: Text.Wrap; elide: Text.ElideNone; Layout.fillWidth: true
            }
            RowLayout {
                Item { Layout.fillWidth: true }
                SmallButton { text: Umeko.I18n.t("取消"); onClicked: clearHistoryDialog.close() }
                SmallButton {
                    objectName: "confirmClearGlobalAgentHistory"
                    text: Umeko.I18n.t("清空"); dangerous: true
                    enabled: !Object.values(root.pending).includes("clearHistory")
                    onClicked: {
                        root.clearHistoryError = ""
                        if (!root.call("clearHistory", {id:root.clearHistoryId}))
                            root.clearHistoryError = root.error
                    }
                }
            }
        }
    }
    Dialog {
        id:deleteDialog;parent:Overlay.overlay;anchors.centerIn:parent;width:Math.min(380,parent.width-28);modal:true;padding:20
        background:Rectangle {radius:16;color:root.c.surface;border.color:root.c.line}
        contentItem:ColumnLayout {spacing:18
            LabelText {text:Umeko.I18n.t("删除这个全局智能体？\n正在运行的任务会停止，原始上下文文件会保留。");wrapMode:Text.Wrap;elide:Text.ElideNone;Layout.fillWidth:true}
            RowLayout {Item {Layout.fillWidth:true}
                SmallButton {text:Umeko.I18n.t("取消");onClicked:deleteDialog.close()}
                SmallButton {text:Umeko.I18n.t("删除");dangerous:true;onClicked:{createDialog.close();root.call("delete",{id:root.deleteId})}}
            }
        }
    }
}
