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
        if(row.state==="quota_paused")return Umeko.I18n.t("模型额度不足，等待切换")
        const seconds=row.busySince?Math.max(0,Math.floor((clock-row.busySince)/1000)):0
        return row.busy?"busy: "+Math.floor(seconds/60)+"min"+String(seconds%60).padStart(2,"0")+"s":"idle"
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
        if (toolsDialog.opened) args.toolsFor = editing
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
                root.skillCatalog=result.result.skills || []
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
                if (toolsDialog.opened && data.automaticTools && data.automaticTools.agent === root.editing) {
                    root.activeAutomaticTools = data.automaticTools.names
                    root.widgetToolCatalog = (data.automaticTools.catalog || []).map(tool =>
                        ({id: tool.name, automatic: true, description: tool.description}))
                }
                if(data.unchanged){root.showPetAssistantSettings();return}
                root.state = data
                if (root.selected && !data.agents.some(agent => agent.id === root.selected)) {
                    if (createDialog.opened && root.editing === root.selected) createDialog.close()
                    root.openAgent("")
                }
                root.showPetAssistantSettings()
            } else {
                if(method==="create"){root.openAgent(value.result.id);root.section="agents";createDialog.close()}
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
                if(method==="delete"){root.openAgent("");deleteDialog.close()}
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
    component CompactCheckBox: CheckBox {
        id:check
        implicitHeight:28*root.sdk.scale;spacing:8*root.sdk.scale;padding:0
        contentItem:Text {text:check.text;color:root.c.ink;font.pixelSize:12*root.sdk.scale;leftPadding:24*root.sdk.scale;verticalAlignment:Text.AlignVCenter}

    }
    ColumnLayout {
        anchors.fill:parent;anchors.margins:18;spacing:14
        RowLayout {
            visible: root.section !== "group" || !!root.selected
            Layout.fillWidth:true;spacing:10
            SmallButton {visible:!!root.selected;glyphName:"chevron-left";Accessible.name:Umeko.I18n.t("返回");onClicked:{root.openAgent("")}}
            Image {visible:!!root.selected;source:root.current.portrait || "";Layout.preferredWidth:38;Layout.preferredHeight:38;fillMode:Image.PreserveAspectFit;sourceSize.width:76;sourceSize.height:76}
            ColumnLayout {
                Layout.fillWidth:true;spacing:3
                RowLayout {Layout.fillWidth:true;spacing:6
                    LabelText {objectName:"globalSubagentsHeading";text:root.selected?(root.current.name || Umeko.I18n.t("全局智能体")):Umeko.I18n.t("全局智能体");font.pixelSize:19*root.sdk.scale;font.weight:Font.DemiBold;Layout.fillWidth:true}
                    ToolButton {
                        visible: !root.selected
                        id:helpButton;objectName:"globalSubagentsHelpButton";Layout.preferredWidth:28;Layout.preferredHeight:28
                        Accessible.name:Umeko.I18n.t("使用说明")
                        background:Rectangle {radius:8;color:helpButton.hovered?root.c.hover:"transparent"}
                        contentItem:Item {Rectangle {anchors.centerIn:parent;width:16;height:16;radius:8;color:"transparent";border.color:root.c.muted
                            Text {anchors.centerIn:parent;text:"?";color:root.c.muted;font.pixelSize:12}
                        }}
                        onClicked:helpPopup.open()
                    }
                }
                LabelText {visible:!!root.selected;text:root.activityText(root.current);color:root.c.muted;font.pixelSize:12*root.sdk.scale;Layout.fillWidth:true}
            }
            SmallButton {objectName:"newGlobalAgentButton";visible:!root.selected;text:Umeko.I18n.t("＋ 创建");primary:true;onClicked:root.form("")}
            Umeko.ActionButton {
                objectName: "openGlobalAgentSettings"
                visible: !!root.selected && !root.current.busy && root.current.state !== "quota_paused"
                quiet: true
                glyph: "settings"
                hint: Umeko.I18n.t("设置")
                Layout.preferredWidth: 32
                Layout.preferredHeight: 36
                onClicked: root.form(root.selected)
            }
        }
        Flow {
            Layout.fillWidth: true
            visible: !root.selected
            spacing: 6
            SmallButton {objectName:"globalSubagentsTabButton";text:Umeko.I18n.t("全局智能体  %1").arg(root.state.agents.length);primary:root.section==="agents";onClicked:root.section="agents"}
            SmallButton {objectName:"groupChatTabButton";text:Umeko.I18n.t("群聊");primary:root.section==="group";onClicked:root.section="group"}
        }
        LabelText {visible:!!root.error || !!root.state.error;text:root.error || root.state.error || "";color:root.c.danger;wrapMode:Text.Wrap;elide:Text.ElideNone;Layout.fillWidth:true}
        StackLayout {
            Layout.fillWidth:true;Layout.fillHeight:true
            currentIndex:root.selected?1:root.section==="agents"?0:2
            Item {
                ColumnLayout {anchors.centerIn:parent;spacing:12;visible:!root.state.agents.length
                    LabelText {text:Umeko.I18n.t("暂无全局智能体");color:root.c.muted;Layout.alignment:Qt.AlignHCenter}
                    SmallButton {objectName:"createFirstGlobalAgentButton";text:Umeko.I18n.t("创建第一个全局智能体");primary:true;Layout.alignment:Qt.AlignHCenter;onClicked:root.form("")}
                }
                ListView {
                    objectName:"globalAgentsList"
                    // An empty Flickable still grabs presses over the empty-state button.
                    visible:count>0
                    anchors.fill:parent;spacing:10;clip:true;model:root.state.agents
                    delegate:Rectangle {
                        required property var modelData
                        width:ListView.view.width;height:88;radius:14;color:agentHover.hovered?root.c.hover:root.c.bg;border.color:root.c.line
                        HoverHandler {id:agentHover}
                        TapHandler {onTapped:root.openAgent(modelData.id)}
                        RowLayout {anchors.fill:parent;anchors.margins:14;spacing:14
                            Image {source:modelData.portrait;Layout.preferredWidth:54;Layout.preferredHeight:54;fillMode:Image.PreserveAspectFit;sourceSize.width:108;sourceSize.height:108}
                            ColumnLayout {Layout.fillWidth:true;spacing:5
                                LabelText {text:modelData.name;Layout.fillWidth:true;font.weight:Font.Medium}
                                LabelText {text:root.activityText(modelData)+(modelData.queued?Umeko.I18n.t(" · 待处理 %1").arg(modelData.queued):"");color:root.c.accent;font.pixelSize:12*root.sdk.scale;Layout.fillWidth:true}
                            }
                            Umeko.Glyph {name:"chevron-right";color:root.c.muted;Layout.preferredWidth:16*root.sdk.scale;Layout.preferredHeight:16*root.sdk.scale}
                        }
                    }
                }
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
        id:createDialog;objectName:"createGlobalAgentDialog"
        anchors.centerIn:parent;width:Math.min(460,root.width-28);modal:true;closePolicy:Popup.CloseOnEscape
        height:Math.min(root.height-28,formBody.implicitHeight+formHeader.implicitHeight+formFooter.implicitHeight+2*padding+28)
        padding:20;background:Rectangle {radius:18;color:root.c.surface;border.color:root.c.line}
        onOpened: if (root.editingPetAssistant) Qt.callLater(root.openPetModelChooser)
        onClosed: formModelPopup.close()
        contentItem:ColumnLayout {
            spacing:14
            RowLayout {id:formHeader;Layout.fillWidth:true
                LabelText {text:root.editingPetAssistant?Umeko.I18n.t("悬浮小助手设置"):root.switchOnly?Umeko.I18n.t("切换模型"):root.editing?Umeko.I18n.t("全局智能体设置"):Umeko.I18n.t("创建全局智能体");font.pixelSize:18*root.sdk.scale;font.weight:Font.DemiBold;Layout.fillWidth:true}
                ToolButton {
                    id:closeForm;objectName:"cancelGlobalCreation";Layout.preferredWidth:28;Layout.preferredHeight:28
                    Accessible.name:Umeko.I18n.t("关闭")
                    background:Rectangle {radius:6;color:closeForm.hovered?root.c.hover:"transparent"}
                    contentItem:Item {Umeko.Glyph {anchors.centerIn:parent;name:"x";color:root.c.muted;width:15*root.sdk.scale;height:width}}
                    onClicked:createDialog.close()
                }
            }
            ScrollView {
                id:formScroll;objectName:"globalAgentFormScroll";Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                clip:true;ScrollBar.horizontal.policy:ScrollBar.AlwaysOff
                contentHeight: formBody.implicitHeight
                ColumnLayout {
                    id:formBody;width:formScroll.availableWidth;height:implicitHeight;spacing:14
            Field {id:nameInput;objectName:"globalAgentName";visible:!root.switchOnly;Layout.fillWidth:true;placeholderText:Umeko.I18n.t("名称（可选，留空使用人物名）");maximumLength:60}
            LabelText {visible:!root.switchOnly;text:Umeko.I18n.t("形象");font.pixelSize:12*root.sdk.scale;color:root.c.muted}
            ScrollView {
                 visible:!root.switchOnly;Layout.fillWidth:true;Layout.preferredHeight:Math.min(188,appearanceFlow.implicitHeight)
                clip:true;ScrollBar.horizontal.policy:ScrollBar.AlwaysOff
                Flow {
                id:appearanceFlow;width:parent.width;spacing:8
                Repeater {model:root.state.appearances
                    delegate:Rectangle {
                        required property var modelData
                        width:80;height:90;radius:12;color:root.chosenCharacter===modelData.id?root.c.accentBg:root.c.bg;border.color:root.chosenCharacter===modelData.id?root.c.accent:root.c.line
                        TapHandler {onTapped:root.chosenCharacter=modelData.id}
                        Column {anchors.centerIn:parent;spacing:5
                            Image {anchors.horizontalCenter:parent.horizontalCenter;source:modelData.portrait;width:52;height:52;fillMode:Image.PreserveAspectFit;sourceSize.width:104;sourceSize.height:104}
                            LabelText {text:Umeko.I18n.t(modelData.name);font.pixelSize:11*root.sdk.scale;width:72;horizontalAlignment:Text.AlignHCenter;wrapMode:Text.WordWrap;maximumLineCount:2}
                        }
                    }
                }
            }
            }
            LabelText {text:Umeko.I18n.t("成员模型");font.pixelSize:12*root.sdk.scale;color:root.c.muted}
            Umeko.ModelSelectorButton {
                id: formModelButton
                objectName: "globalAgentModel"
                Layout.fillWidth: true
                Layout.preferredHeight: 42
                sideModel: root.formModel
                chooserVisible: formModelPopup.visible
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
            RowLayout {visible:!root.switchOnly;Layout.fillWidth:true
                LabelText {text:"Skills";color:root.c.muted;font.pixelSize:12*root.sdk.scale;Layout.fillWidth:true}
                SmallButton {objectName:"globalAgentSkillsButton";text:root.chosenSkills.length?Umeko.I18n.t("已启用")+" "+root.chosenSkills.length:Umeko.I18n.t("未启用");onClicked:{skillsDialog.open();root.loadSkills()}}
            }
            RowLayout {visible:!root.switchOnly;Layout.fillWidth:true
                LabelText {text:Umeko.I18n.t("可用工具");color:root.c.muted;font.pixelSize:12*root.sdk.scale;Layout.fillWidth:true}
                SmallButton {objectName:"globalAgentToolsButton";text:root.chosenTools.length?Umeko.I18n.t("已启用")+" "+root.chosenTools.length:Umeko.I18n.t("默认");onClicked:toolsDialog.open()}
            }
            Rectangle {visible:!root.switchOnly;Layout.fillWidth:true;implicitHeight:100;radius:10;color:root.c.bg;border.color:root.c.line
                ScrollView {anchors.fill:parent;anchors.margins:8;clip:true
                    TextArea {id:instructions;objectName:"globalAgentInstructions";placeholderText:Umeko.I18n.t("职责与偏好（可选）");color:root.c.ink;placeholderTextColor:root.c.muted;wrapMode:TextArea.Wrap;font.pixelSize:13*root.sdk.scale;background:null}
                }
            }
            SmallButton {
                objectName: "clearGlobalAgentHistory"
                visible: !!root.editing && !root.switchOnly
                text: Umeko.I18n.t("清空聊天记录")
                dangerous: true
                onClicked: {
                    root.clearHistoryId = root.editing
                    root.clearHistoryError = ""
                    clearHistoryDialog.open()
                }
            }
            LabelText {id:formError;visible:!!text;color:root.c.danger;wrapMode:Text.Wrap;elide:Text.ElideNone;Layout.fillWidth:true}
                }
            }
            RowLayout {id:formFooter;Layout.fillWidth:true;spacing:8
                SmallButton {objectName:"deleteGlobalAgentButton";visible:!!root.editing && !root.editingBuiltin;text:Umeko.I18n.t("删除");dangerous:true;onClicked:{root.deleteId=root.editing;deleteDialog.open()}}
                LabelText {visible:!!root.editing && root.editingBuiltin;text:Umeko.I18n.t("内置角色不可删除");color:root.c.muted;font.pixelSize:11.5*root.sdk.scale}
                Item {Layout.fillWidth:true}
                SmallButton {text:Umeko.I18n.t("取消");onClicked:createDialog.close()}
                SmallButton {objectName:"confirmCreateGlobalAgent";text:root.switchOnly?Umeko.I18n.t("应用模型"):root.editing?Umeko.I18n.t("保存"):Umeko.I18n.t("创建");primary:true;enabled:!root.formSubmitting;onClicked:root.submitForm()}
            }
        }
    }
    Dialog {
        id:skillsDialog;objectName:"globalAgentSkillsDialog";anchors.centerIn:parent
        width:Math.min(460,root.width-28);height:Math.min(520,root.height-28);modal:true;padding:20
        background:Rectangle {radius:18;color:root.c.surface;border.color:root.c.line}
        contentItem:ColumnLayout {spacing:14
            RowLayout {Layout.fillWidth:true;spacing:8
                LabelText {text:"Skills";font.pixelSize:18*root.sdk.scale;font.weight:Font.DemiBold;Layout.fillWidth:true}
                SmallButton {objectName:"importGlobalAgentSkill";text:Umeko.I18n.t("导入");enabled:!root.skillWorking;onClicked:skillImportMenu.popup()}
            }
            LabelText {text:Umeko.I18n.t("仅对这个全局智能体启用");color:root.c.muted;font.pixelSize:12*root.sdk.scale;Layout.fillWidth:true}
            Field {id:skillSearch;objectName:"globalAgentSkillSearch";Layout.fillWidth:true;placeholderText:Umeko.I18n.t("搜索 Skills")}
            ListView {
                objectName:"globalAgentSkillsList";Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:4
                model:root.skillCatalog.filter(row=>(row.name+" "+root.skillDescription(row)).toLowerCase().includes(skillSearch.text.toLowerCase()))
                delegate:Rectangle {
                    required property var modelData
                    width:ListView.view.width;height:78*root.sdk.scale;radius:10;color:skillHover.hovered?root.c.hover:root.c.bg
                    HoverHandler {id:skillHover}
                    ColumnLayout {anchors.fill:parent;anchors.margins:10;spacing:4
                        RowLayout {Layout.fillWidth:true
                            CompactCheckBox {objectName:"globalSkill_"+modelData.id;text:modelData.name;checked:root.chosenSkills.includes(modelData.id);enabled:modelData.valid;Layout.fillWidth:true;onToggled:root.toggleSkill(modelData.id,checked)}
                            LabelText {text:modelData.source==="builtin"?Umeko.I18n.t("内置"):Umeko.I18n.t("已导入");color:root.c.muted;font.pixelSize:11*root.sdk.scale}
                        }
                        LabelText {text:root.skillDescription(modelData);color:root.c.muted;Layout.fillWidth:true;font.pixelSize:11*root.sdk.scale;maximumLineCount:2;wrapMode:Text.Wrap}
                    }
                }
                LabelText {anchors.centerIn:parent;visible:!parent.count;text:root.skillWorking?Umeko.I18n.t("正在加载…"):Umeko.I18n.t("暂无 Skills");color:root.c.muted}
            }
            LabelText {objectName:"globalAgentSkillError";visible:!!root.skillError;text:root.skillError;color:root.c.danger;Layout.fillWidth:true;wrapMode:Text.Wrap;elide:Text.ElideNone;font.pixelSize:12*root.sdk.scale}
            RowLayout {Layout.fillWidth:true
                SmallButton {text:Umeko.I18n.t("全部关闭");enabled:root.chosenSkills.length>0;onClicked:root.chosenSkills=[]}
                Item {Layout.fillWidth:true}
                SmallButton {objectName:"doneGlobalAgentSkills";text:Umeko.I18n.t("完成");primary:true;onClicked:skillsDialog.close()}
            }
        }
    }
    Dialog {
        id:toolsDialog;objectName:"globalAgentToolsDialog";anchors.centerIn:parent
        width:Math.min(460,root.width-28);height:Math.min(550,root.height-28);modal:true;padding:20
        onAboutToShow: root.activeAutomaticTools = root.desktopTools
        onOpened: root.refresh()
        background:Rectangle {radius:18;color:root.c.surface;border.color:root.c.line}
        contentItem:ColumnLayout {spacing:14
            RowLayout {Layout.fillWidth:true
                LabelText {text:Umeko.I18n.t("可用工具");font.pixelSize:18*root.sdk.scale;font.weight:Font.DemiBold;Layout.fillWidth:true}
                SmallButton {objectName:"selectAllGlobalAgentTools";text:Umeko.I18n.t("全选");enabled:root.chosenTools.length<root.nativeToolCatalog.length;onClicked:root.chosenTools=root.nativeToolCatalog.map(tool=>tool.id)}
            }
            LabelText {text:Umeko.I18n.t("勾选要启用的 Pi 原生工具。灰色项由宿主管理，勾选表示当前可用。");color:root.c.muted;font.pixelSize:12*root.sdk.scale;Layout.fillWidth:true;wrapMode:Text.Wrap;elide:Text.ElideNone}
            ListView {
                objectName:"globalAgentToolsList";Layout.fillWidth:true;Layout.fillHeight:true;clip:true;spacing:5
                model:root.nativeToolCatalog.concat(root.automaticToolCatalog, root.widgetToolCatalog)
                delegate:Rectangle {
                    id: toolItem
                    required property var modelData
                    readonly property bool automatic: modelData.automatic === true
                    width:ListView.view.width;height:Math.max(66*root.sdk.scale, toolRow.implicitHeight+20)
                    radius:10;color:toolHover.hovered?root.c.hover:root.c.bg
                    HoverHandler {id:toolHover;enabled:!toolItem.automatic}
                    ColumnLayout {
                        id:toolRow
                        anchors.fill:parent;anchors.margins:10;spacing:4
                        CompactCheckBox {
                            objectName:"globalTool_"+modelData.id
                            text:modelData.id
                            checked:toolItem.automatic ? root.activeAutomaticTools.includes(modelData.id) : root.chosenTools.includes(modelData.id)
                            enabled:!toolItem.automatic
                            opacity:1
                            Layout.fillWidth:true
                            onToggled:root.toggleTool(modelData.id,checked)
                        }
                        LabelText {
                            text:modelData.description;color:root.c.muted;Layout.fillWidth:true
                            font.pixelSize:11*root.sdk.scale;wrapMode:Text.Wrap;elide:Text.ElideNone
                        }
                    }
                }
                ScrollBar.vertical:ScrollBar {}
            }
            RowLayout {Layout.fillWidth:true
                SmallButton {objectName:"resetGlobalAgentTools";text:Umeko.I18n.t("恢复默认");enabled:root.chosenTools.length>0;onClicked:root.chosenTools=[]}
                Item {Layout.fillWidth:true}
                SmallButton {objectName:"doneGlobalAgentTools";text:Umeko.I18n.t("完成");primary:true;onClicked:toolsDialog.close()}
            }
        }
    }
    Menu {
        id:skillImportMenu
        padding:6
        background:Rectangle {radius:12;color:root.c.surface;border.color:root.c.line}
        delegate:MenuItem {
            id:importItem
            implicitHeight:36;leftPadding:12;rightPadding:12
            contentItem:Text {text:importItem.text;color:root.c.ink;font.pixelSize:13*root.sdk.scale;verticalAlignment:Text.AlignVCenter}
            background:Rectangle {radius:8;color:importItem.highlighted?root.c.hover:"transparent"}
        }
        MenuItem {text:Umeko.I18n.t("从文件夹导入…");onTriggered:skillFolderPicker.open()}
        MenuItem {text:Umeko.I18n.t("从压缩包导入…");onTriggered:skillFilePicker.open()}
    }
    NativeDialogs.FolderDialog {id:skillFolderPicker;title:Umeko.I18n.t("导入 Skill 文件夹");onAccepted:root.loadSkills("importSkills",{source:selectedFolder.toString()})}
    NativeDialogs.FileDialog {id:skillFilePicker;title:Umeko.I18n.t("导入 Skill 压缩包");nameFilters:["Skills (*.zip *.skill)"];onAccepted:root.loadSkills("importSkills",{source:selectedFile.toString()})}
    Dialog {
        id: clearHistoryDialog
        objectName: "clearGlobalAgentHistoryDialog"
        anchors.centerIn: parent
        width: Math.min(380, root.width - 28)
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
        id:deleteDialog;anchors.centerIn:parent;width:Math.min(380,root.width-28);modal:true;padding:20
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
