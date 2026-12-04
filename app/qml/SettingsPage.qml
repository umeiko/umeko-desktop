import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning

Item {
    id: root
    property int tab: 0
    signal tabSelected(int value)
    signal back()
    property bool editingProvider: false
    property bool editingCommon: false
    property bool multimodalOpen: false
    readonly property bool widgetSettingsOpen: tab === 3 && agentPage.pluginsOpen
    property string editId: ""
    function openPluginManagement(identifier) { agentPage.openPlugins(identifier) }
    function openPluginImport() { agentPage.openPlugins("", true) }
    CommonProviderDialog { id: commonProviders }
    property string mappingSignature: ""
    property string mappingProviderId: ""
    property string loadedMappingProviderId: ""
    property bool mappingDirty: false
    property var mappingDrafts: ({})
    readonly property var apiProviders: visible && tab === 0 ? backend.apiProviderSettings : []
    readonly property var mappingProviders: visible && tab === 1 ? backend.config.providers.filter(p =>
        (!p.generationOnly || p.embeddingOnly) && !["image", "speech", "video", "transcription"].includes(p.api)) : []
    readonly property var mappingAccount: mappingProviders.find(p => p.id === mappingProviderId) || null
    readonly property bool mappingEmbeddingOnly: !!(mappingAccount && mappingAccount.embeddingOnly)
    property bool modelGroupOpen: false
    property real providersScrollPosition: 0
    function openModelGroup(value) {
        const flick = settingsScroll.contentItem
        if (value) providersScrollPosition = flick.contentY
        modelGroupOpen = value
        Qt.callLater(() => {
            if (root.modelGroupOpen !== value) return
            flick.cancelFlick()
            flick.contentY = value ? 0 : Math.min(root.providersScrollPosition, Math.max(0, flick.contentHeight - flick.height))
        })
    }
    property var activeInlineScroll: null
    function activateInlineScroll(item) { activeInlineScroll = item }
    function scrollSettings(delta) {
        const flick = settingsScroll.contentItem
        flick.cancelFlick()
        flick.contentY = Math.max(0, Math.min(Math.max(0, flick.contentHeight - flick.height), flick.contentY - delta))
    }
    onTabChanged: { multimodalOpen = false; modelGroupOpen = false; activeInlineScroll = null; if (providerPopup) providerPopup.close() }
    onVisibleChanged: if (!visible) { multimodalOpen = false; activeInlineScroll = null; if (providerPopup) providerPopup.close() }
    TapHandler {
        onPressedChanged: if (pressed && root.activeInlineScroll) {
            const target = root.activeInlineScroll
            const p = root.mapToItem(target, point.position.x, point.position.y)
            if (p.x < 0 || p.y < 0 || p.x > target.width || p.y > target.height) {
                root.activeInlineScroll = null
                root.forceActiveFocus()
            }
        }
    }
    function editProvider(p) {
        editingCommon = !!(p && p.presetId)
        editId = p ? p.id : ""
        providerName.text = p ? p.name : ""
        providerUrl.text = p ? p.baseUrl : ""
        providerKey.clear()
        providerKey.placeholderText = p && p.hasKey ? I18n.t("已保存，留空保持现有密钥") : I18n.t("输入 API Key")
        providerModels.load(p ? p.models : [])
        providerProtocol.currentIndex = p && p.api === "anthropic" ? 1 : 0
        editingProvider = true
        providerPopup.open()
    }
    function toggleProvider(p) {
        if (editingProvider && editId === p.id) {
            providerPopup.close()
        } else editProvider(p)
    }
    function openMappingProvider(identifier) {
        stashMappingDraft()
        if (identifier && tab !== 1) tabSelected(1)
        mappingProviderId = identifier
        Qt.callLater(() => {
            const flick = settingsScroll.contentItem
            const top = flick.contentY + mappingsSection.mapToItem(flick, Qt.point(0, 0)).y
            flick.contentY = Math.max(0, Math.min(top, flick.contentHeight - flick.height))
        })
    }
    function mappingSnapshot() {
        const rows = []
        for (let i = 0; i < mappingRows.count; ++i) {
            const row = mappingRows.get(i)
            rows.push({provider:row.provider, upstream:row.upstream, alias:row.alias, api:row.api,
                contextWindowText:row.contextWindowText, contextWindowAuto:row.contextWindowAuto,
                providerContextWindow:row.providerContextWindow, visionValue:row.visionValue, visionAuto:row.visionAuto,
                reasoningLevelsJson:row.reasoningLevelsJson, reasoningLevelsAuto:row.reasoningLevelsAuto,
                reasoningFormat:row.reasoningFormat, reasoningFormatAuto:row.reasoningFormatAuto})
        }
        return rows
    }
    function stashMappingDraft() {
        if (mappingDirty && loadedMappingProviderId)
            mappingDrafts[loadedMappingProviderId] = {signature:mappingSignature, rows:mappingSnapshot()}
    }
    function saveMappingDrafts() {
        stashMappingDraft()
        const drafts = {}
        for (const p of mappingProviders) {
            const draft = mappingDrafts[p.id]
            if (!draft || draft.signature !== JSON.stringify([p.id, p.models])) continue
            drafts[p.id] = draft.rows.map(row => ({upstream:row.upstream, alias:row.alias,
                contextWindow:row.contextWindowText, contextWindowAuto:row.contextWindowAuto,
                vision:row.visionValue, visionAuto:row.visionAuto, reasoningLevels:JSON.parse(row.reasoningLevelsJson),
                reasoningLevelsAuto:row.reasoningLevelsAuto, reasoningFormat:row.reasoningFormat,
                reasoningFormatAuto:row.reasoningFormatAuto}))
        }
        if (Object.keys(drafts).length && backend.saveMappingDrafts(JSON.stringify(drafts))) {
            mappingDirty = false
            mappingDrafts = ({})
        }
    }
    function reloadMappings() {
        if (!visible || tab !== 1) return
        const provider = mappingAccount
        const signature = provider ? JSON.stringify([provider.id, provider.models]) : ""
        if (signature === mappingSignature) return
        mappingSignature = signature
        loadedMappingProviderId = provider ? provider.id : ""
        mappingDirty = false
        mappingRows.clear()
        if (!provider) return
        const draft = mappingDrafts[provider.id]
        if (draft && draft.signature === signature) {
            for (const row of draft.rows) mappingRows.append(row)
            mappingDirty = true
            return
        }
        delete mappingDrafts[provider.id]
        for (const model of provider.models) {
            mappingRows.append({provider:provider.id, upstream:model.upstream, alias:model.alias,
                contextWindowText:String(model.contextWindow), contextWindowAuto:model.contextWindowAuto,
                providerContextWindow:Number(model.providerContextWindow || 0), visionValue:model.vision,
                visionAuto:model.visionAuto, reasoningLevelsJson:JSON.stringify(model.reasoningLevels || Reasoning.defaults),
                reasoningLevelsAuto:model.reasoningLevelsAuto === true || model.reasoningLevels === undefined,
                reasoningFormat:model.reasoningFormat || "openai", reasoningFormatAuto:model.reasoningFormatAuto !== false,
                api:provider.api || ""})
        }
    }
    function setMappingField(index, name, value) {
        mappingRows.setProperty(index, name, value)
        mappingDirty = true
    }
    onMappingAccountChanged: Qt.callLater(reloadMappings)
    ListModel { id: mappingRows }
    ModelReasoningDialog {
        id: mappingReasoning; objectName: "mappingModelReasoning"
        onConfirmed: (rowIndex, levelsJson, levelsAuto, format, formatAuto) => {
            mappingRows.set(rowIndex, {reasoningLevelsJson:levelsJson, reasoningLevelsAuto:levelsAuto, reasoningFormat:format, reasoningFormatAuto:formatAuto})
            root.mappingDirty = true
        }
    }
    ColumnLayout {
        anchors.fill: parent; anchors.leftMargin: 40; anchors.rightMargin: 40; anchors.topMargin: 19; anchors.bottomMargin: 24; spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Text { font.family: Theme.fontFamily; text: I18n.t("设置"); font.pixelSize: Theme.font(24, visible); font.weight: Font.Medium; color: Theme.ink }
            Item { Layout.fillWidth: true }
            ActionButton { text: I18n.t("返回会话"); glyph: "arrow-left"; quiet: true; onClicked: root.back() }
        }
        Item {
            id: settingsNav
            Layout.topMargin: 30; Layout.fillWidth: true
            implicitHeight: tabButtons.implicitHeight
            property Item selectedButton: null
            function syncTarget() {
                let selected = null
                for (let i = 0; i < tabItems.count; i++) {
                    const button = tabItems.itemAt(i)
                    if (button && button.modelData.id === root.tab) { selected = button; break }
                }
                selectedButton = selected
                if (selected) settingsNavScroll.contentX = Math.max(0,Math.min(Math.max(0,settingsNavScroll.contentWidth-settingsNavScroll.width),selected.x-(settingsNavScroll.width-selected.width)/2))
            }
            Component.onCompleted: Qt.callLater(syncTarget)
            Connections { target: root; function onTabChanged() { settingsNav.syncTarget() } }
            Flickable {
                id: settingsNavScroll
                anchors.fill: parent; contentWidth: tabButtons.implicitWidth; contentHeight: height
                clip: true; boundsBehavior: Flickable.StopAtBounds
            PidHighlight {
                height: settingsNav.selectedButton ? settingsNav.selectedButton.height : 38
                targetX: settingsNav.selectedButton ? settingsNav.selectedButton.x : 0
                targetWidth: settingsNav.selectedButton ? settingsNav.selectedButton.width : 0
            }
            Row {
                id: tabButtons; z: 1; spacing: 8
                Repeater {
                    id: tabItems
                    model: [{id:0, title:I18n.t("账号与供应商")}, {id:1, title:I18n.t("API 代理服务")}, {id:3, title:"Agent"}, {id:5, title:I18n.t("外观")}, {id:6, title:I18n.t("关于")}]
                    onItemAdded: Qt.callLater(settingsNav.syncTarget)
                    ActionButton {
                        required property var modelData
                        objectName: "settingsTab_" + modelData.id
                        text: modelData.title; quiet: true
                        onClicked: root.tabSelected(modelData.id)
                        background: Rectangle { radius: 7; color: parent.hovered && root.tab !== modelData.id ? Theme.hover : "transparent" }
                    }
                }
            }
            }
        }
        Rectangle { Layout.fillWidth: true; Layout.topMargin: 15; height: 1; color: Theme.line }
        ScrollView {
            id: settingsScroll; objectName: "settingsScroll"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.topMargin: 23
            Connections { target: root; function onTabChanged() { settingsScroll.contentItem.contentY = 0 } }
            contentWidth: availableWidth; clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical.policy: root.widgetSettingsOpen ? ScrollBar.AlwaysOff : ScrollBar.AsNeeded
            // The Widget manager owns its scrolling. Make the outer viewport
            // inert on this route, including at the ends of the Widget list.
            Binding {
                target: settingsScroll.contentItem
                property: "interactive"
                value: false
                when: root.widgetSettingsOpen
            }
            Connections {
                target: root
                function onWidgetSettingsOpenChanged() {
                    if (!root.widgetSettingsOpen) return
                    settingsScroll.contentItem.cancelFlick()
                    settingsScroll.contentItem.contentY = 0
                }
            }
            Column {
                id: settingsContent
                width: settingsScroll.availableWidth; spacing: 18

                Column {
                    visible: root.tab === 0 && !root.modelGroupOpen; width: parent.width; spacing: 18
                    MultimodalSettings {
                        width: parent.width; expanded: root.multimodalOpen
                        onOpenRequested: { root.multimodalOpen = true; settingsScroll.contentItem.contentY = 0 }
                        onBackRequested: { root.multimodalOpen = false; settingsScroll.contentItem.contentY = 0 }
                        onRouteChanged: settingsScroll.contentItem.contentY = 0
                    }
                    ItemDelegate {
                        objectName: "modelGroupSettingsEntry"
                        visible: !root.multimodalOpen; width: parent.width
                        implicitHeight: Math.max(60, groupEntry.implicitHeight + 28)
                        leftPadding: 20; rightPadding: 20
                        background: Rectangle { radius: 10; color: parent.hovered ? Theme.hover : Theme.surface; border.color: Theme.line }
                        contentItem: RowLayout {
                            id: groupEntry; spacing: 12
                            Glyph { name: "layers"; width: Theme.icon(20); height: Theme.icon(20); color: Theme.muted }
                            Text { text: I18n.t("模型组"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(14) }
                            HelpButton {
                                objectName: "modelGroupHelp"
                                help: I18n.t("启用后可在聊天中选择模型组。遇到网络故障、限流或额度用尽时，会按顺序自动切换到下一个可用模型。")
                            }
                            Item { Layout.fillWidth: true }
                            Glyph { name: "chevron-right"; width: Theme.icon(16); height: Theme.icon(16); color: Theme.muted }
                        }
                        onClicked: root.openModelGroup(true)
                    }
                    ProviderPluginsSection {
                        visible: !root.multimodalOpen; width: parent.width
                        onAccountOpened: card => {
                            const flick = settingsScroll.contentItem
                            const position = card.mapToItem(flick, 0, 0).y
                            if (position + Math.min(card.height, 150) <= flick.height) return
                            flick.cancelFlick()
                            flick.contentY = Math.min(flick.contentY + position - 14,
                                Math.max(0, flick.contentHeight - flick.height))
                        }
                    }
                    SectionCard {
                        objectName: "commonProvidersSection"
                        visible: !root.multimodalOpen
                        width: parent.width
                        ColumnLayout {
                            id: commonProviderContent
                            width: parent.width; spacing: 18
                            RowLayout {
                                Layout.fillWidth: true; spacing: 16
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 5
                                    Text { font.family: Theme.fontFamily; text: I18n.t("常见供应商"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold }
                                    Text { font.family: Theme.fontFamily; Layout.fillWidth: true; text: I18n.t("填写 API Key，快速接入常见模型服务"); color: Theme.muted; font.pixelSize: Theme.font(11, visible); wrapMode: Text.Wrap }
                                }
                                ActionButton { objectName: "addCommonProviderButton"; glyph: "plus"; hint: I18n.t("添加常见供应商"); onClicked: commonProviders.open() }
                            }
                            ProviderAccountList {
                                objectName: "commonProviderAccounts"; Layout.fillWidth: true
                                accounts: root.apiProviders.filter(p => !!p.presetId)
                                editing: root.editingProvider; editingId: root.editId
                                onEditProvider: provider => root.toggleProvider(provider)
                            }
                        }
                    }
                    SectionCard {
                        objectName: "apiProvidersSection"
                        visible: !root.multimodalOpen
                        width: parent.width
                        ColumnLayout { id: apiProviderContent; width: parent.width; spacing: 18
                            RowLayout { Layout.fillWidth: true
                                Text { font.family: Theme.fontFamily; text: I18n.t("API 供应商"); color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold }
                                HelpButton { help: I18n.t("手动配置 API 地址和密钥。一个供应商可以添加多个模型，在聊天框底部选择使用。只连接你明确保存的服务地址。") }
                                Item { Layout.fillWidth: true }
                                ActionButton { objectName: "addProviderButton"; text: I18n.t("添加供应商"); glyph: "plus"; onClicked: root.editProvider(null) }
                            }
                            Text { font.family: Theme.fontFamily; visible: root.visible && root.tab === 0 && !ordinaryProviders.accounts.length && (!root.editingProvider || root.editingCommon); text: I18n.t("暂无 API 供应商"); color: Theme.muted; font.pixelSize: Theme.font(11, visible); Layout.topMargin: 8; Layout.bottomMargin: 8 }
                            ProviderAccountList {
                                objectName: "apiProviderAccounts"; Layout.fillWidth: true
                                id: ordinaryProviders
                                accounts: root.apiProviders.filter(p => !p.presetId)
                                editing: root.editingProvider; editingId: root.editId
                                onEditProvider: provider => root.toggleProvider(provider)
                            }
                        }
                    }

                }
                Loader {
                    width: parent.width
                    active: root.tab === 0 && root.modelGroupOpen
                    visible: active
                    sourceComponent: ModelGroupSettings { onBackRequested: root.openModelGroup(false) }
                }

                ApiProxySettings { visible: root.tab === 1; width: parent.width }

                Column {
                    id: mappingsSection; objectName: "proxyMappingsSection"
                    visible: root.tab === 1; width: parent.width; spacing: 18
                    SectionCard {
                        width: parent.width
                        ColumnLayout { width: parent.width; spacing: 20
                            RowLayout { Layout.fillWidth: true
                                ActionButton { objectName: "backToMappingProviders"; visible: !!root.mappingAccount; glyph: "arrow-left"; quiet: true; hint: I18n.t("返回供应商"); onClicked: root.openMappingProvider("") }
                                Text { font.family: Theme.fontFamily; text: root.mappingAccount ? root.mappingAccount.name : I18n.t("模型映射"); textFormat: Text.PlainText; color: Theme.ink; font.pixelSize: Theme.font(14, visible); font.weight: Font.DemiBold; Layout.fillWidth: true; elide: Text.ElideRight }
                                HelpButton { objectName: "mappingHelp"; help: I18n.t("左侧填写供应商的原始模型名称，右侧是聊天与 API 代理服务使用的别名。每个供应商可有多条映射，别名必须唯一。插件供应商的模型 ID 由模型发现提供。") }
                            }
                            ColumnLayout { visible: !root.mappingAccount; Layout.fillWidth: true; spacing: 8
                                Text { font.family: Theme.fontFamily; visible: !root.mappingProviders.length; text: I18n.t("添加供应商后设置模型别名"); color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                                Repeater { model: root.mappingProviders
                                    ItemDelegate {
                                        required property var modelData
                                        objectName: "mappingProvider_" + modelData.id
                                        Layout.fillWidth: true; implicitHeight: Math.max(64, providerLabel.implicitHeight + 28)
                                        background: Rectangle { radius: 9; color: parent.hovered ? Theme.accentBg : Theme.bg }
                                        contentItem: RowLayout { spacing: 12
                                            ColumnLayout { id: providerLabel; Layout.fillWidth: true; spacing: 3
                                                Text { font.family: Theme.fontFamily; text: modelData.name; textFormat: Text.PlainText; color: Theme.ink; font.pixelSize: Theme.font(12, visible); Layout.fillWidth: true; elide: Text.ElideRight }
                                                Text { font.family: Theme.fontFamily; text: I18n.modelCount(modelData.models.length); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
                                            }
                                            Glyph { name: "chevron-right"; width: Theme.icon(18); height: Theme.icon(18); color: Theme.muted }
                                        }
                                        onClicked: root.openMappingProvider(modelData.id)
                                    }
                                }
                            }
                            ColumnLayout { visible: !!root.mappingAccount; Layout.fillWidth: true; spacing: 20
                            RowLayout { Layout.fillWidth: true; spacing: 14
                                Text { font.family: Theme.fontFamily; text: I18n.t("原始模型名称"); color: Theme.muted; font.pixelSize: Theme.font(10, visible); Layout.fillWidth: true; Layout.preferredWidth: 1 }
                                Item { Layout.preferredWidth: 24 }
                                Text { font.family: Theme.fontFamily; text: I18n.t("对外模型别名"); color: Theme.muted; font.pixelSize: Theme.font(10, visible); Layout.fillWidth: true; Layout.preferredWidth: 1 }
                                Item { visible: !root.mappingEmbeddingOnly; Layout.preferredWidth: 82 }
                            }
                            Repeater {
                                model: mappingRows
                                Loader {
                                    id: mappingDelegate
                                    required property int index
                                    required property string provider
                                    required property string api
                                    readonly property bool pluginModel: api === "plugin"
                                    required property string upstream
                                    required property string alias
                                    required property string contextWindowText
                                    required property bool contextWindowAuto
                                    required property double providerContextWindow
                                    required property bool visionValue
                                    required property bool visionAuto
                                    required property string reasoningLevelsJson
                                    active: provider === root.mappingProviderId
                                    visible: active; Layout.fillWidth: true
                                    sourceComponent: ColumnLayout {
                                    width: parent ? parent.width : 0; spacing: 4
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 14
                                        InputField { objectName: "mappingModelId_" + mappingDelegate.index; readOnly: mappingDelegate.pluginModel; text: mappingDelegate.upstream; Layout.fillWidth: true; Layout.preferredWidth: 1; onTextEdited: root.setMappingField(mappingDelegate.index, "upstream", text) }
                                        Glyph { name: "arrow-right"; width: Theme.icon(24); height: Theme.icon(17) }
                                        InputField { objectName: "mappingAlias_" + mappingDelegate.index; text: mappingDelegate.alias; Layout.fillWidth: true; Layout.preferredWidth: 1; onTextEdited: root.setMappingField(mappingDelegate.index, "alias", text) }
                                        ActionButton { objectName: "mappingModelSettings_" + mappingDelegate.index; visible: !root.mappingEmbeddingOnly; glyph: "settings"; Layout.preferredWidth: Theme.control(34); quiet: true; hint: I18n.t("模型思考档位"); Accessible.name: hint; onClicked: mappingReasoning.edit(mappingDelegate.index, mappingDelegate.alias || mappingDelegate.upstream, mappingDelegate.reasoningLevelsJson, mappingRows.get(mappingDelegate.index), mappingDelegate.provider, mappingRows.get(mappingDelegate.index).api) }
                                        ActionButton { visible: !root.mappingEmbeddingOnly; enabled: !mappingDelegate.pluginModel; glyph: "trash"; quiet: true; width: Theme.control(34); hint: I18n.t("删除映射"); onClicked: { root.mappingDirty = true; mappingRows.remove(mappingDelegate.index) } }
                                    }
                                    RowLayout {
                                        visible: !root.mappingEmbeddingOnly; Layout.fillWidth: true; spacing: 8
                                        Text { font.family: Theme.fontFamily; text: I18n.t("上下文长度"); color: Theme.muted; font.pixelSize: Theme.font(11, visible) }
                                        HelpButton { help: I18n.t("自动优先使用供应商提供的上下文长度；未提供时按原始模型名匹配，未知名称使用 128000 token。输入整数、256K 或 1M 可自定义；K=1024，M=1048576。供应商上限为只读信息，可在模型映射中刷新。") }
                                        ContextWindowField {
                                            id: mappingContext
                                            objectName: "mappingContext_" + mappingDelegate.index
                                            Layout.preferredWidth: 190; Layout.fillWidth: false
                                            modelName: mappingDelegate.upstream; customText: mappingDelegate.contextWindowText; automatic: mappingDelegate.contextWindowAuto; providerTokens: mappingDelegate.providerContextWindow
                                            onEdited: (value, automatic) => { root.setMappingField(mappingDelegate.index, "contextWindowText", value); root.setMappingField(mappingDelegate.index, "contextWindowAuto", automatic) }
                                        }
                                        VisionField {
                                            objectName: "mappingVision_" + mappingDelegate.index
                                            Layout.leftMargin: 12; Layout.preferredWidth: 190; Layout.fillWidth: false
                                            modelName: mappingDelegate.upstream; visionEnabled: mappingDelegate.visionValue; automatic: mappingDelegate.visionAuto
                                            onEdited: (value, automatic) => { root.setMappingField(mappingDelegate.index, "visionValue", value); root.setMappingField(mappingDelegate.index, "visionAuto", automatic) }
                                        }
                                        Item { Layout.fillWidth: true }
                                    }
                                    }
                                }
                            }
                            RowLayout { Layout.fillWidth: true; spacing: 10
                                ActionButton { objectName: "addMappingButton"; text: I18n.t("添加映射"); glyph: "plus"; enabled: !!root.mappingAccount && (root.mappingAccount.api === "openai" || root.mappingAccount.api === "anthropic"); onClicked: { const p = root.mappingAccount; if (p) { root.mappingDirty = true; mappingRows.append({provider:p.id, upstream:"", alias:"", contextWindowText:"", contextWindowAuto:true, providerContextWindow:0, visionValue:false, visionAuto:true, reasoningLevelsJson:JSON.stringify(Reasoning.defaults), reasoningLevelsAuto:true, reasoningFormat:"openai", reasoningFormatAuto:true, api:p.api || ""}) } } }
                                ActionButton { objectName: "refreshProviderModelsButton"; text: I18n.t("刷新模型信息"); glyph: "refresh"; enabled: !!root.mappingAccount && (root.mappingAccount.api === "openai" || root.mappingAccount.api === "anthropic"); onClicked: backend.refreshProviderModels(root.mappingProviderId) }
                                Item { Layout.fillWidth: true }
                                ActionButton { objectName: "saveMappingsButton"; text: I18n.t("保存映射"); primary: true; onClicked: root.saveMappingDrafts() }
                            }
                            }
                        }
                    }
                }

                AgentPage { id: agentPage; visible: root.tab === 3; width: parent.width; availableHeight: settingsScroll.availableHeight; onNavigated: Qt.callLater(() => settingsScroll.contentItem.contentY = 0) }

                AppearanceSettings { visible: root.tab === 5; width: parent.width }
                AboutPage { visible: root.tab === 6; width: parent.width }
                Item { visible: !root.widgetSettingsOpen; width: 1; height: 12 }
            }
        }
    }

    Popup {
        id: providerPopup; objectName: "providerEditorPopup"; parent: Overlay.overlay
        width: Math.min(Theme.control(760), parent.width - 40)
        height: Math.min(parent.height - 40, providerEditor.implicitHeight + providerHeader.implicitHeight + providerFooter.implicitHeight + padding * 2 + 60)
        x: (parent.width - width) / 2; y: (parent.height - height) / 2
        onOpened: providerName.forceActiveFocus()
        modal: true; focus: true; padding: Theme.control(24)
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        enter: Transition {}
        exit: Transition {}
        background: Rectangle { radius: 16; color: Theme.surface; border.color: Theme.line }
        Overlay.modal: Rectangle { color: "#32000000" }
        onClosed: { root.editingProvider = false; providerKey.clear() }
        contentItem: ColumnLayout {
            spacing: 20
            RowLayout {
                id: providerHeader; Layout.fillWidth: true; spacing: 16
                Text { font.family: Theme.fontFamily; Layout.fillWidth: true; text: root.editId ? I18n.t("编辑供应商与模型") : I18n.t("添加供应商"); color: Theme.ink; font.pixelSize: Theme.font(18, visible); font.weight: Font.DemiBold; wrapMode: Text.Wrap }
                ActionButton { objectName: "closeProviderEditorButton"; glyph: "x"; quiet: true; hint: I18n.t("关闭"); onClicked: providerPopup.close() }
            }
            ScrollView {
                id: providerFormScroll; objectName: "providerFormScroll"
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true; contentWidth: availableWidth; contentHeight: providerEditor.implicitHeight
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical.policy: ScrollBar.AsNeeded
                ColumnLayout {
                    id: providerEditor; objectName: "providerEditor"
                    width: providerFormScroll.availableWidth; spacing: 18
                    RowLayout { Layout.fillWidth: true; spacing: 16
                        ColumnLayout { Layout.fillWidth: true; spacing: 8
                            Text { font.family: Theme.fontFamily; text: I18n.t("供应商名称"); color: Theme.ink; font.pixelSize: Theme.font(11, visible) }
                            InputField { id: providerName; objectName: "providerName"; Layout.fillWidth: true; placeholderText: I18n.t("例如：我的模型服务") }
                        }
                        ColumnLayout { Layout.preferredWidth: Theme.control(220); Layout.fillWidth: false; spacing: 8
                            Text { font.family: Theme.fontFamily; text: I18n.t("API 协议"); color: Theme.ink; font.pixelSize: Theme.font(11, visible) }
                            Picker { id: providerProtocol; Layout.fillWidth: true; model: [I18n.t("OpenAI 兼容"), I18n.t("Anthropic 兼容")] }
                        }
                    }
                    ColumnLayout { Layout.fillWidth: true; spacing: 8
                        RowLayout { Text { font.family: Theme.fontFamily; text: "Base URL"; color: Theme.ink; font.pixelSize: Theme.font(11, visible) } HelpButton { help: I18n.t("OpenAI 兼容地址需包含服务的版本路径，例如 /v1；Anthropic 地址可填根路径或 /v1。") } }
                        InputField { id: providerUrl; objectName: "providerUrl"; Layout.fillWidth: true; placeholderText: I18n.t("https://你的服务地址/v1") }
                    }
                    ColumnLayout { Layout.fillWidth: true; spacing: 8
                        RowLayout { Text { font.family: Theme.fontFamily; text: "API Key"; color: Theme.ink; font.pixelSize: Theme.font(11, visible) } HelpButton { help: I18n.t("密钥使用系统凭据保护保存。编辑供应商时留空可保持已有密钥。") } }
                        InputField { id: providerKey; objectName: "providerKey"; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: I18n.t("输入 API Key") }
                    }
                    ProviderModels { id: providerModels; objectName: "providerModelsEditor"; Layout.fillWidth: true; providerId: root.editId; api: providerProtocol.currentIndex === 0 ? "openai" : "anthropic" }
                }
            }
            RowLayout {
                id: providerFooter; Layout.fillWidth: true; spacing: 12
                Item { Layout.fillWidth: true }
                ActionButton { objectName: "cancelProviderButton"; text: I18n.t("取消"); quiet: true; onClicked: providerPopup.close() }
                ActionButton { objectName: "saveProviderButton"; text: I18n.t("保存供应商"); primary: true; onClicked: { if (backend.saveProvider(root.editId, providerName.text, providerProtocol.currentIndex === 0 ? "openai" : "anthropic", providerUrl.text, providerKey.text, providerModels.json())) providerPopup.close() } }
            }
        }
    }
}
