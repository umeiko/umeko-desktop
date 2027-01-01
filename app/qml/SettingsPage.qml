import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ReasoningLevels.js" as Reasoning
import "SettingsRegistry.js" as SettingsRegistry

Item {
    id: root
    objectName: "settingsPage"
    visible: false
    property int tab: 0
    signal tabSelected(int value)
    signal back()
    readonly property int navWidth: Math.round(Math.min(276, Math.max(158, (width < 920 ? 166 : 208) * Theme.fontScale)))
    readonly property int gutter: Math.round(Math.max(20, Math.min(66, (width - navWidth - 520) * 0.2)))

    component ProviderLabel: SettingsLabel {
        font.pixelSize: Theme.settingsBodySize()
        font.weight: Font.Medium
    }

    component ProviderLink: ItemDelegate {
        id: link
        property alias help: linkLabel.help
        property alias helpName: linkLabel.helpName
        width: parent.width
        implicitHeight: Math.max(Theme.control(60), contentItem.implicitHeight + Theme.space(24))
        leftPadding: 0
        rightPadding: 6
        Accessible.description: linkLabel.help
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            color: link.hovered || link.visualFocus ? Theme.settingsSelected : "transparent"
            Rectangle { width: parent.width; height: 1; anchors.bottom: parent.bottom; color: Theme.settingsLine }
        }
        contentItem: RowLayout {
            spacing: 12
            ProviderLabel {
                id: linkLabel
                text: link.text
            }
            Glyph { name: "chevron-right"; width: Theme.icon(16); height: Theme.icon(16); color: Theme.settingsMuted }
        }
    }

    function focusSearch() {
        globalSearchField.forceActiveFocus()
        globalSearchField.selectAll()
    }
    property bool showUmekoButton: false
    signal returnToUmeko()
    property bool editingProvider: false
    property bool editingCommon: false
    property bool requestHeadersOpen: false
    property string pendingPluginId: ""
    property bool pendingPluginImport: false
    property bool pendingPluginGitImport: false
    readonly property bool widgetSettingsOpen: tab === 7 || tab === 9
    property string editId: ""
    function openPluginManagement(identifier) {
        pendingPluginId = identifier || ""
        pendingPluginImport = false
        pendingPluginGitImport = false
        if (tab !== 7) tabSelected(7)
        else if (pluginsTabLoader.item && pendingPluginId) {
            pluginsTabLoader.item.selectPlugin(pendingPluginId)
            pendingPluginId = ""
        }
    }
    function openPluginImport() {
        pendingPluginImport = true
        pendingPluginGitImport = false
        if (tab !== 7) tabSelected(7)
        else if (pluginsTabLoader.item) {
            pendingPluginImport = false
            pluginsTabLoader.item.openImport()
        }
    }
    function openPluginGitImport() {
        pendingPluginGitImport = true
        pendingPluginImport = false
        if (tab !== 7) tabSelected(7)
        else if (pluginsTabLoader.item) {
            pendingPluginGitImport = false
            pluginsTabLoader.item.openGitImport()
        }
    }
    function setMultimodalKind(kind) {
        const value = kind || ""
        if (multimodalSettingsLoader.item) {
            multimodalSettingsLoader.item.kind = value
            multimodalSettingsLoader.pendingKind = ""
        } else {
            multimodalSettingsLoader.pendingKind = value
        }
    }
    function openMultimodalCategory(kind) {
        if (tab !== 13) tabSelected(13)
        root.setMultimodalKind(kind)
    }
    function openDatabaseSettings() { if (tab !== 15) tabSelected(15) }
    function openTranscriptionSettings() {
        openMultimodalCategory("transcription")
    }
    function openSpeechSettings() {
        openMultimodalCategory("speech")
    }
    function openRequestHeaders() {
        if (tab !== 4) tabSelected(4)
        Qt.callLater(() => { requestHeadersOpen = true })
    }
    function findChildByName(parentItem, name) {
        if (!parentItem || !name) return null
        if (parentItem.objectName === name) return parentItem
        const kids = parentItem.children || []
        for (let i = 0; i < kids.length; i++) {
            const found = findChildByName(kids[i], name)
            if (found) return found
        }
        return null
    }
    function scrollToObjectName(name, attempt) {
        if (!name) return
        const tries = attempt || 0
        Qt.callLater(() => {
            const target = findChildByName(settingsContent, name)
            if (!target) {
                if (tries < 3) scrollToObjectName(name, tries + 1)
                return
            }
            const flick = settingsScroll.contentItem
            const y = flick.contentY + target.mapToItem(flick, Qt.point(0, 0)).y - 24
            flick.cancelFlick()
            flick.contentY = Math.max(0, Math.min(y, Math.max(0, flick.contentHeight - flick.height)))
        })
    }
    function navigateToSetting(entry) {
        if (!entry) return
        globalSearchField.text = ""
        searchPopup.close()
        const targetTab = entry.tab !== undefined ? entry.tab : 0
        if (tab !== targetTab) tabSelected(targetTab)
        Qt.callLater(() => {
            if (root.tab !== targetTab) return
            if (targetTab === 0 && entry.subpage !== "modelGroup") modelGroupOpen = false
            if (targetTab === 4 && entry.subpage !== "requestHeaders") requestHeadersOpen = false
            if (targetTab === 8 && petCompanionTabLoader.item) {
                petCompanionTabLoader.item.section = entry.section || 0
                settingsScroll.contentItem.contentY = 0
            } else if (entry.subpage === "modelGroup") {
                openModelGroup(true)
            } else if (entry.subpage === "multimodal") {
                root.setMultimodalKind(entry.kind)
            } else if (entry.subpage === "requestHeaders") {
                requestHeadersOpen = true
            } else if (entry.subpage === "tools" && toolsAgentLoader.item) {
                toolsAgentLoader.item.openFold(entry.fold || "")
            } else if (entry.subpage === "kernel" && kernelAgentLoader.item) {
                kernelAgentLoader.item.openFold(entry.fold || "")
            }
            const scrollTarget = entry.target || entry.fold || ""
            if (scrollTarget) scrollToObjectName(scrollTarget, 0)
        })
    }
    CommonProviderDialog { id: commonProviders }
    property string mappingSignature: ""
    property string mappingProviderId: ""
    property string loadedMappingProviderId: ""
    property bool mappingDirty: false
    readonly property bool catalogEditing: visible && (editingProvider || mappingDirty)
    onCatalogEditingChanged: backend.setCatalogEditing(catalogEditing)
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
    onTabChanged: { root.setMultimodalKind(""); modelGroupOpen = false; requestHeadersOpen = false; activeInlineScroll = null; if (providerPopup) providerPopup.close() }
    onVisibleChanged: if (!visible) { root.setMultimodalKind(""); requestHeadersOpen = false; activeInlineScroll = null; if (providerPopup) providerPopup.close() }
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
        providerEditorLoader.ensureLoaded()
        if (providerEditorLoader.item) providerEditorLoader.item.load(p)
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
            rows.push({provider:row.provider, upstream:row.upstream, savedUpstream:row.savedUpstream, alias:row.alias, api:row.api,
                contextWindowText:row.contextWindowText, contextWindowAuto:row.contextWindowAuto,
                providerContextWindow:row.providerContextWindow, visionValue:row.visionValue, visionAuto:row.visionAuto,
                reasoningLevelsJson:row.reasoningLevelsJson, reasoningLevelsAuto:row.reasoningLevelsAuto,
                reasoningFormat:row.reasoningFormat, reasoningFormatAuto:row.reasoningFormatAuto,
                hiddenModel:row.hiddenModel})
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
            if (!draft || draft.signature !== mappingFingerprint(p)) continue
            drafts[p.id] = draft.rows.map(row => ({upstream:row.upstream, alias:row.alias,
                contextWindow:row.contextWindowText, contextWindowAuto:row.contextWindowAuto,
                vision:row.visionValue, visionAuto:row.visionAuto, reasoningLevels:JSON.parse(row.reasoningLevelsJson),
                reasoningLevelsAuto:row.reasoningLevelsAuto, reasoningFormat:row.reasoningFormat,
                reasoningFormatAuto:row.reasoningFormatAuto, hidden:row.hiddenModel}))
        }
        if (Object.keys(drafts).length && backend.saveMappingDrafts(JSON.stringify(drafts))) {
            mappingDirty = false
            mappingDrafts = ({})
        }
    }
    function mappingFingerprint(provider) {
        // Background limit reports must not replace a draft or close its popup.
        return provider ? JSON.stringify([provider.id, provider.models.map(m => {
            const row = Object.assign({}, m)
            delete row.contextDetection
            delete row.providerContextWindow
            if (row.contextWindowAuto) delete row.contextWindow
            return row
        })]) : ""
    }
    function reloadMappings() {
        if (!visible || tab !== 1) return
        const provider = mappingAccount
        const signature = mappingFingerprint(provider)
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
            mappingRows.append({provider:provider.id, upstream:model.upstream, savedUpstream:model.upstream, alias:model.alias,
                contextWindowText:String(model.contextWindow), contextWindowAuto:model.contextWindowAuto,
                providerContextWindow:Number(model.providerContextWindow || 0), visionValue:model.vision,
                visionAuto:model.visionAuto, reasoningLevelsJson:JSON.stringify(model.reasoningLevels || Reasoning.defaults),
                reasoningLevelsAuto:model.reasoningLevelsAuto === true || model.reasoningLevels === undefined,
                reasoningFormat:model.reasoningFormat || "openai", reasoningFormatAuto:model.reasoningFormatAuto !== false,
                api:provider.api || "", hiddenModel:model.hidden === true})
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
    Shortcut { sequences: [StandardKey.Find]; enabled: root.visible; onActivated: root.focusSearch() }
    Rectangle { anchors.fill: parent; color: Theme.settingsBg }
    GridLayout {
        anchors.fill: parent
        columns: 2
        rowSpacing: 0
        columnSpacing: 0
        Rectangle {
            Layout.row: 0; Layout.column: 0; Layout.rowSpan: 2
            Layout.preferredWidth: root.navWidth
            Layout.fillHeight: true
            color: Theme.settingsSide
            Rectangle {
                anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.right: parent.right
                width: 1; color: Theme.settingsLine
            }
            Item {
                id: settingsNav
                anchors.fill: parent
                anchors.margins: 13
                Item {
                    id: searchBoxContainer
                    width: parent.width
                    implicitHeight: globalSearchField.implicitHeight
                    property var matches: []
                    property int activeIndex: 0
                    function updateMatches() {
                        matches = SettingsRegistry.search(globalSearchField.text, backend.language === "en")
                        activeIndex = 0
                        if (matches.length > 0 && globalSearchField.activeFocus) {
                            if (!searchPopup.opened) searchPopup.open()
                        } else if (searchPopup.opened) {
                            searchPopup.close()
                        }
                    }
                    InputField {
                        id: globalSearchField
                        objectName: "globalSettingsSearch"
                        anchors.left: parent.left
                        anchors.right: parent.right
                        implicitHeight: Theme.control(34)
                        leftPadding: Theme.control(31)
                        rightPadding: searchKey.visible ? searchKey.width + 16 : 8
                        font.pixelSize: Theme.settingsBodySize()
                        placeholderText: I18n.t("搜索设置")
                        background: Rectangle {
                            radius: Theme.radius(7)
                            color: Theme.settingsSurface
                            border.color: globalSearchField.activeFocus ? Theme.settingsMark : Theme.settingsLine
                        }
                        Glyph {
                            anchors.left: parent.left; anchors.leftMargin: 10; anchors.verticalCenter: parent.verticalCenter
                            width: Theme.icon(14); height: width; name: "search"
                        }
                        Text {
                            id: searchKey
                            anchors.right: parent.right; anchors.rightMargin: 9; anchors.verticalCenter: parent.verticalCenter
                            text: Qt.platform.os === "osx" ? "⌘ F" : "Ctrl+F"
                            color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(); font.family: Theme.fontFamily
                            visible: !parent.text && parent.width > Theme.control(168)
                        }
                        onTextChanged: searchBoxContainer.updateMatches()
                        onActiveFocusChanged: {
                            if (activeFocus && text.trim().length > 0) searchBoxContainer.updateMatches()
                            else if (!activeFocus) Qt.callLater(() => { if (!globalSearchField.activeFocus && !searchList.activeFocus) searchPopup.close() })
                        }
                        Keys.onDownPressed: {
                            if (searchBoxContainer.matches.length > 0) {
                                searchBoxContainer.activeIndex = (searchBoxContainer.activeIndex + 1) % searchBoxContainer.matches.length
                                if (!searchPopup.opened) searchPopup.open()
                            }
                        }
                        Keys.onUpPressed: {
                            if (searchBoxContainer.matches.length > 0) {
                                searchBoxContainer.activeIndex = (searchBoxContainer.activeIndex - 1 + searchBoxContainer.matches.length) % searchBoxContainer.matches.length
                            }
                        }
                        Keys.onReturnPressed: {
                            if (searchBoxContainer.matches.length > 0) {
                                root.navigateToSetting(searchBoxContainer.matches[searchBoxContainer.activeIndex].item)
                            }
                        }
                        Keys.onEnterPressed: {
                            if (searchBoxContainer.matches.length) root.navigateToSetting(searchBoxContainer.matches[searchBoxContainer.activeIndex].item)
                        }
                        Keys.onEscapePressed: { text = ""; searchPopup.close() }
                    }
                    Popup {
                        id: searchPopup
                        objectName: "globalSettingsSearchPopup"
                        y: globalSearchField.height + 6
                        width: Math.min(root.width - 32, Math.max(searchBoxContainer.width, Theme.control(360)))
                        x: 0
                        padding: 6
                        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                        background: Rectangle {
                            radius: 10
                            color: Theme.settingsSurface
                            border.color: Theme.settingsLine
                        }
                        contentItem: ListView {
                            id: searchList
                            implicitHeight: Math.min(contentHeight, Theme.control(340))
                            clip: true
                            spacing: 2
                            model: searchBoxContainer.matches
                            currentIndex: searchBoxContainer.activeIndex
                            highlightMoveDuration: 0
                            delegate: ItemDelegate {
                                required property var modelData
                                required property int index
                                objectName: "settingsSearchResult_" + modelData.id
                                width: searchList.width
                                implicitHeight: Math.max(44, srRow.implicitHeight + 14)
                                leftPadding: 10; rightPadding: 10
                                background: Rectangle {
                                    radius: 7
                                    color: (index === searchBoxContainer.activeIndex || parent.hovered) ? Theme.settingsSelected : "transparent"
                                }
                                contentItem: RowLayout {
                                    id: srRow
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.title
                                        color: Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsBodySize(visible)
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        text: modelData.category
                                        color: Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                    }
                                }
                                onClicked: root.navigateToSetting(modelData.item)
                            }
                        }
                    }
                }
                property Item selectedButton: null
                property bool pendingSnap: true
                function stepTab(index, direction) {
                    for (let i = index + direction; i >= 0 && i < navItems.count; i += direction) {
                        const entry = navItems.itemAt(i)
                        if (!entry || entry.modelData.header) continue
                        entry.button.forceActiveFocus(Qt.TabFocusReason)
                        root.tabSelected(entry.modelData.id)
                        return
                    }
                }
                function syncTarget() {
                    let selected = null
                    for (let i = 0; i < navItems.count; i++) {
                        const row = navItems.itemAt(i)
                        if (row && !row.modelData.header && row.modelData.id === root.tab) { selected = row; break }
                    }
                    selectedButton = selected
                    if (selected && settingsNavScroll.height > 0) {
                        const maxY = Math.max(0, settingsNavScroll.contentHeight - settingsNavScroll.height)
                        const pad = 8
                        const previous = navItems.itemAt(selected.index - 1)
                        const itemTop = (previous && previous.modelData.header ? previous.y : selected.y) - pad
                        const itemBottom = selected.y + selected.height + pad
                        const viewTop = settingsNavScroll.contentY
                        const viewBottom = viewTop + settingsNavScroll.height
                        if (itemTop < viewTop) {
                            settingsNavScroll.contentY = Math.max(0, itemTop)
                        } else if (itemBottom > viewBottom) {
                            settingsNavScroll.contentY = Math.min(maxY, itemBottom - settingsNavScroll.height)
                        }
                    }
                }
                Component.onCompleted: Qt.callLater(syncTarget)
                Connections {
                    target: root
                    function onTabChanged() {
                        if (root.visible) settingsNav.pendingSnap = false
                        settingsNav.syncTarget()
                        if (settingsNav.pendingSnap) navHighlight.snap()
                    }
                    function onVisibleChanged() {
                        settingsNav.pendingSnap = true
                        if (!root.visible) return
                        settingsNav.syncTarget()
                        navHighlight.snap()
                    }
                }
                HoverHandler { id: navHover; parent: settingsNavScroll; blocking: false }
                Flickable {
                    id: settingsNavScroll
                    objectName: "settingsNavScroll"
                    anchors.fill: parent
                    anchors.topMargin: searchBoxContainer.height + 12
                    // Keep the thumb in the gap between the labels and the vertical divider.
                    anchors.rightMargin: -12
                    anchors.bottomMargin: root.showUmekoButton ? returnButton.height + Theme.control(8) + 1 : 0
                    onHeightChanged: if (root.visible) Qt.callLater(settingsNav.syncTarget)
                    contentWidth: width
                    contentHeight: navColumn.implicitHeight + 12
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    ScrollBar.vertical: SidebarScrollBar {
                        objectName: "settingsNavScrollBar"
                        reveal: navHover.hovered || settingsNavScroll.moving
                    }
                    PidHighlight {
                        id: navHighlight
                        color: Theme.settingsSelected
                        vertical: true
                        targetX: 0
                        targetY: settingsNav.selectedButton ? settingsNav.selectedButton.y : 0
                        targetWidth: settingsNav.width
                        targetHeight: settingsNav.selectedButton ? settingsNav.selectedButton.height : 36
                        onTargetYChanged: {
                            if (settingsNav.pendingSnap && targetY >= 0 && settingsNav.selectedButton) {
                                snap()
                                if (targetY > 0 || root.tab === 10) settingsNav.pendingSnap = false
                            }
                        }
                    }
                    Column {
                        id: navColumn
                        z: 1
                        width: settingsNav.width
                        spacing: 1
                        Repeater {
                            id: navItems
                            model: [
                                { header: true, title: I18n.t("基础") },
                                { id: 10, title: I18n.t("常规") },
                                { id: 5,  title: I18n.t("外观") },
                                { id: 12, title: I18n.t("快捷键设置") },
                                { id: 8,  title: I18n.t("桌宠与陪伴") },
                                { id: 9,  title: I18n.t("消息接入") },
                                { header: true, title: I18n.t("模型与能力") },
                                { id: 0,  title: I18n.t("模型与供应商") },
                                { id: 13, title: I18n.t("多模态能力") },
                                { id: 14, title: I18n.t("长期记忆") },
                                { id: 15, title: I18n.t("数据库") },
                                { id: 16, title: I18n.t("电脑操作") },
                                { id: 11, title: I18n.t("本地能力与环境") },
                                { id: 1,  title: I18n.t("API 代理服务") },
                                { id: 3,  title: I18n.t("权限与工具") },
                                { header: true, title: I18n.t("扩展与系统") },
                                { id: 7,  title: I18n.t("插件") },
                                { id: 17, title: I18n.t("事件钩子") },
                                { id: 4,  title: I18n.t("内核与高级") },
                                { id: 6,  title: I18n.t("关于与更新") }
                            ]
                            onItemAdded: Qt.callLater(settingsNav.syncTarget)
                            Item {
                                id: navEntry
                                property alias button: navButton
                                required property var modelData
                                required property int index
                                width: navColumn.width
                                height: Math.round((modelData.header ? (index === 0 ? 27 : 42) : 28) * Theme.fontScale)
                                RowLayout {
                                    objectName: navEntry.modelData.header ? "settingsGroup_" + navEntry.index : ""
                                    visible: !!navEntry.modelData.header
                                    anchors {
                                        left: parent.left; leftMargin: 5
                                        right: parent.right; rightMargin: 6
                                        bottom: parent.bottom; bottomMargin: 6
                                    }
                                    spacing: 10
                                    Text {
                                        Layout.minimumWidth: 0
                                        Layout.maximumWidth: Math.max(0, navEntry.width - 30)
                                        text: navEntry.modelData.title
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize()
                                        font.weight: Font.DemiBold
                                        font.letterSpacing: backend.language === "zh" ? 1.15 : 0.35
                                        font.capitalization: Font.AllUppercase
                                        color: Theme.settingsMuted
                                        elide: Text.ElideRight
                                        Accessible.role: Accessible.Heading
                                    }
                                    Rectangle {
                                        Layout.fillWidth: true
                                        implicitHeight: 1
                                        color: Qt.alpha(Theme.settingsInk, Theme.dark ? 0.15 : 0.14)
                                    }
                                }
                                AbstractButton {
                                    id: navButton
                                    activeFocusOnTab: activeFocus || root.tab === navEntry.modelData.id
                                    Keys.onUpPressed: settingsNav.stepTab(navEntry.index, -1)
                                    Keys.onDownPressed: settingsNav.stepTab(navEntry.index, 1)
                                    visible: !navEntry.modelData.header
                                    objectName: navEntry.modelData.header ? "" : ("settingsTab_" + navEntry.modelData.id)
                                    anchors.fill: parent
                                    text: navEntry.modelData.title
                                    hoverEnabled: true
                                    Accessible.role: Accessible.PageTab
                                    Accessible.selected: root.tab === navEntry.modelData.id
                                    Accessible.name: text
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    onClicked: root.tabSelected(navEntry.modelData.id)
                                    background: Rectangle {
                                        radius: 7
                                        color: parent.hovered && root.tab !== navEntry.modelData.id ? Qt.alpha(Theme.settingsInk, 0.045) : "transparent"
                                        border.color: parent.visualFocus ? Theme.settingsMark : "transparent"
                                    }
                                    contentItem: Text {
                                        leftPadding: 19
                                        rightPadding: 6
                                        text: navEntry.modelData.title
                                        color: Theme.settingsInk
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsBodySize(visible)
                                        font.weight: root.tab === navEntry.modelData.id ? Font.DemiBold : Font.Normal
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                }
                            }
                        }
                    }
                }
                Rectangle {
                    visible: returnButton.visible
                    anchors { left: parent.left; right: parent.right; bottom: returnButton.top; bottomMargin: Theme.control(8) }
                    height: 1; color: Theme.settingsLine
                    SidebarScrollShadow { objectName: "settingsNavMoreBelow"; list: settingsNavScroll }
                }
                SettingsAction {
                    id: returnButton
                    objectName: "settingsReturnToUmeko"
                    visible: root.showUmekoButton
                    anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                    height: Math.max(Theme.control(40), label.implicitHeight + 12)
                    text: I18n.t("返回 Umeko")
                    glyph: "arrow-left"
                    Accessible.name: text
                    onClicked: root.returnToUmeko()
                    background: Rectangle {
                        radius: 8
                        color: returnButton.interactionHovered || returnButton.visualFocus ? Theme.settingsSelected : "transparent"
                    }
                    contentItem: RowLayout {
                        spacing: 8
                        Glyph {
                            objectName: "settingsReturnArrow"
                            name: returnButton.glyph
                            color: Theme.settingsInk
                            Layout.leftMargin: returnButton.width < 158 ? 8 : 15
                            Layout.preferredWidth: Theme.icon(19)
                            Layout.preferredHeight: Layout.preferredWidth
                            Accessible.ignored: true
                        }
                        Text {
                            id: label
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.rightMargin: 6
                            text: returnButton.text; color: Theme.settingsInk
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize()
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }
        SettingsHeader {
            id: pageHeading
            Layout.row: 0; Layout.column: 1
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.leftMargin: settingsScroll.leftPadding
            Layout.rightMargin: settingsScroll.rightPadding
            Layout.topMargin: Theme.space(22)
            Layout.bottomMargin: Theme.space(13)
            visible: ![8, 9, 7, 17].includes(root.tab)
            title: settingsNav.selectedButton ? settingsNav.selectedButton.modelData.title : ""
            tab: settingsScroll.contentHeight > settingsScroll.availableHeight + 1 ? root.tab : -1
            onJump: target => {
                if (target) root.scrollToObjectName(target)
                else {
                    settingsScroll.contentItem.cancelFlick()
                    settingsScroll.contentItem.contentY = 0
                }
            }
        }
        ScrollView {
            id: settingsScroll
            Layout.row: 1; Layout.column: 1
            Layout.minimumWidth: 0
            Layout.minimumHeight: 0
            objectName: "settingsScroll"
            Layout.fillWidth: true; Layout.fillHeight: true
            leftPadding: Math.max(root.gutter, Math.floor((width - 920 * Math.max(1, Theme.fontScale)) / 2))
            rightPadding: leftPadding
            topPadding: pageHeading.visible ? 0 : Theme.space(22)
            bottomPadding: Theme.space(16)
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
                width: settingsScroll.availableWidth
                spacing: Theme.space(18)

                Column {
                    visible: root.tab === 0 && !root.modelGroupOpen; width: parent.width; spacing: Theme.space(6)
                    ProviderLink {
                        objectName: "modelGroupSettingsEntry"
                        text: I18n.t("模型组")
                        helpName: "modelGroupHelp"
                        help: I18n.t("启用后可在聊天中选择模型组。遇到网络故障、限流或额度用尽时，会按顺序自动切换到下一个可用模型。")
                        onClicked: root.openModelGroup(true)
                    }
                    ProviderLink {
                        objectName: "providersModelMappingsEntry"
                        text: I18n.t("模型映射与参数")
                        help: I18n.t("思考档位、上下文窗口、视觉开关与别名")
                        onClicked: {
                            root.tabSelected(1)
                            root.scrollToObjectName("proxyMappingsSection")
                        }
                    }
                    ProviderPluginsSection {
                        width: parent.width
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
                        width: parent.width
                        ColumnLayout {
                            width: parent.width
                            spacing: 12
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 16
                                ProviderLabel {
                                    text: I18n.t("常见供应商")
                                    help: I18n.t("填写 API Key，快速接入常见模型服务")
                                }
                                SettingsAction {
                                    objectName: "addCommonProviderButton"
                                    glyph: "plus"
                                    text: I18n.t("添加")
                                    hint: I18n.t("添加常见供应商")
                                    Accessible.name: hint
                                    onClicked: commonProviders.open()
                                }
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
                        width: parent.width
                        ColumnLayout {
                            width: parent.width
                            spacing: 12
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 16
                                ProviderLabel {
                                    text: I18n.t("API 供应商")
                                    help: I18n.t("手动配置 API 地址和密钥。一个供应商可以添加多个模型，在聊天框底部选择使用。只连接你明确保存的服务地址。")
                                }
                                SettingsAction {
                                    objectName: "addProviderButton"
                                    glyph: "plus"
                                    text: I18n.t("添加")
                                    hint: I18n.t("添加供应商")
                                    Accessible.name: hint
                                    onClicked: root.editProvider(null)
                                }
                            }
                            ProviderAccountList {
                                objectName: "apiProviderAccounts"; Layout.fillWidth: true
                                accounts: root.apiProviders.filter(p => !p.presetId)
                                editing: root.editingProvider; editingId: root.editId
                                onEditProvider: provider => root.toggleProvider(provider)
                            }
                        }
                    }
                    ProviderLink {
                        objectName: "providersRequestHeadersEntry"
                        text: I18n.t("自定义请求头")
                        help: I18n.t("配置 User-Agent 与全局 HTTP 请求头")
                        onClicked: root.openRequestHeaders()
                    }

                }
                Loader {
                    id: modelGroupTabLoader
                    width: parent.width
                    active: root.tab === 0 && root.modelGroupOpen
                    visible: active
                    source: active ? Qt.resolvedUrl("ModelGroupSettings.qml") : ""
                }
                Connections {
                    target: modelGroupTabLoader.item
                    function onBackRequested() { root.openModelGroup(false) }
                }

                Loader {
                    id: multimodalSettingsLoader
                    property string pendingKind: ""
                    width: parent.width
                    active: root.tab === 13
                    visible: root.tab === 13
                    source: active ? Qt.resolvedUrl("MultimodalSettings.qml") : ""
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => multimodalSettingsLoader.width)
                        item.expanded = Qt.binding(() => root.tab === 13)
                        if (pendingKind) {
                            item.kind = pendingKind
                            pendingKind = ""
                        }
                    }
                }
                Connections {
                    target: multimodalSettingsLoader.item
                    function onRouteChanged() { settingsScroll.contentItem.contentY = 0 }
                }

                Loader {
                    id: apiProxyTabLoader
                    width: parent.width
                    active: root.tab === 1
                    visible: root.tab === 1
                    source: active ? Qt.resolvedUrl("ApiProxySettings.qml") : ""
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => apiProxyTabLoader.width)
                    }
                }

                Column {
                    id: mappingsSection; objectName: "proxyMappingsSection"
                    visible: root.tab === 1; width: parent.width; spacing: 18
                    SectionCard {
                        width: parent.width
                        ColumnLayout { width: parent.width; spacing: 20
                            RowLayout { Layout.fillWidth: true
                                SettingsAction { objectName: "backToMappingProviders"; visible: !!root.mappingAccount; glyph: "arrow-left"; quiet: true; hint: I18n.t("返回供应商"); onClicked: root.openMappingProvider("") }
                                Text { font.family: Theme.fontFamily; text: root.mappingAccount ? root.mappingAccount.name : I18n.t("模型映射"); textFormat: Text.PlainText; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold; Layout.fillWidth: true; elide: Text.ElideRight }
                                HelpButton { objectName: "mappingHelp"; help: I18n.t("左侧填写供应商的原始模型名称，右侧是聊天与 API 代理服务使用的别名。每个供应商可有多条映射，别名必须唯一。插件供应商的模型 ID 由模型发现提供。") }
                            }
                            ColumnLayout { visible: !root.mappingAccount; Layout.fillWidth: true; spacing: 8
                                Text { font.family: Theme.fontFamily; visible: !root.mappingProviders.length; text: I18n.t("添加供应商后设置模型别名"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                                Repeater { model: root.mappingProviders
                                    ItemDelegate {
                                        required property var modelData
                                        objectName: "mappingProvider_" + modelData.id
                                        Layout.fillWidth: true; implicitHeight: Math.max(64, providerLabel.implicitHeight + 28)
                                        background: Rectangle { radius: 9; color: parent.hovered ? Theme.accentBg : Theme.bg }
                                        contentItem: RowLayout { spacing: 12
                                            ColumnLayout { id: providerLabel; Layout.fillWidth: true; spacing: 3
                                                Text { font.family: Theme.fontFamily; text: modelData.name; textFormat: Text.PlainText; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); Layout.fillWidth: true; elide: Text.ElideRight }
                                                Text { font.family: Theme.fontFamily; text: I18n.modelCount(modelData.models.length); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                                            }
                                            Glyph { name: "chevron-right"; width: Theme.icon(18); height: Theme.icon(18); color: Theme.muted }
                                        }
                                        onClicked: root.openMappingProvider(modelData.id)
                                    }
                                }
                            }
                            ColumnLayout { visible: !!root.mappingAccount; Layout.fillWidth: true; spacing: 20
                            RowLayout {
                                visible: root.mappingAccount?.presetId === "kimi"
                                    && root.mappingAccount?.baseUrl === "https://api.kimi.com/coding/v1"
                                Layout.fillWidth: true
                                CheckBox {
                                    objectName: "dailyKimiModelSync"
                                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                                    text: I18n.t("每天自动刷新模型 ID")
                                    checked: root.mappingAccount?.dailyModelSync !== false
                                    onToggled: backend.setDailyModelSync(root.mappingProviderId, checked)
                                }
                                Item { Layout.fillWidth: true }
                                SettingsAction {
                                    id: refreshKimi; objectName: "refreshKimiModelIds"
                                    glyph: "refresh"
                                    property string pending: ""
                                    text: I18n.t(pending ? "正在刷新…" : "刷新模型 ID")
                                    enabled: !root.mappingDirty && !pending
                                    Connections {
                                        target: backend
                                        function onJobStarted(name) {
                                            if (name === "common-catalog:" + root.mappingProviderId) refreshKimi.pending = name
                                        }
                                        function onJobDone(name, result) {
                                            if (name === refreshKimi.pending) refreshKimi.pending = ""
                                        }
                                    }
                                    onClicked: backend.syncCommonProviderModelsAsync(root.mappingProviderId)
                                }
                            }
                            RowLayout { Layout.fillWidth: true; spacing: 14
                                Text { font.family: Theme.fontFamily; text: I18n.t("原始模型名称"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible); Layout.fillWidth: true; Layout.preferredWidth: 1 }
                                Item { Layout.preferredWidth: 24 }
                                Text { font.family: Theme.fontFamily; text: I18n.t("对外模型别名"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible); Layout.fillWidth: true; Layout.preferredWidth: 1 }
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
                                    required property string savedUpstream
                                    required property string alias
                                    required property string contextWindowText
                                    required property bool contextWindowAuto
                                    required property double providerContextWindow
                                    required property bool visionValue
                                    required property bool visionAuto
                                    required property bool hiddenModel
                                    required property string reasoningLevelsJson
                                    active: provider === root.mappingProviderId
                                    visible: active; Layout.fillWidth: true
                                    sourceComponent: ColumnLayout {
                                    width: parent ? parent.width : 0; spacing: 4
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 14
                                        SettingsField { objectName: "mappingModelId_" + mappingDelegate.index; readOnly: mappingDelegate.pluginModel; text: mappingDelegate.upstream; Layout.fillWidth: true; Layout.preferredWidth: 1; onTextEdited: root.setMappingField(mappingDelegate.index, "upstream", text) }
                                        Glyph { name: "arrow-right"; width: Theme.icon(24); height: Theme.icon(17) }
                                        SettingsField { objectName: "mappingAlias_" + mappingDelegate.index; text: mappingDelegate.alias; Layout.fillWidth: true; Layout.preferredWidth: 1; onTextEdited: root.setMappingField(mappingDelegate.index, "alias", text) }
                                        SettingsAction { objectName: "mappingModelSettings_" + mappingDelegate.index; visible: !root.mappingEmbeddingOnly; glyph: "settings"; Layout.preferredWidth: Theme.control(34); quiet: true; hint: I18n.t("模型思考档位"); Accessible.name: hint; onClicked: mappingReasoning.edit(mappingDelegate.index, mappingDelegate.alias || mappingDelegate.upstream, mappingDelegate.reasoningLevelsJson, mappingRows.get(mappingDelegate.index), mappingDelegate.provider, mappingRows.get(mappingDelegate.index).api) }
                                        SettingsAction { visible: !root.mappingEmbeddingOnly; enabled: !mappingDelegate.pluginModel; glyph: "trash"; quiet: true; width: Theme.control(34); hint: I18n.t("删除映射"); onClicked: { root.mappingDirty = true; mappingRows.remove(mappingDelegate.index) } }
                                    }
                                    ModelOptions {
                                        prefix: "mapping"
                                        providerId: mappingDelegate.provider
                                        row: mappingDelegate
                                        embeddingOnly: root.mappingEmbeddingOnly
                                        onFieldEdited: (name, value) => root.setMappingField(mappingDelegate.index, name, value)
                                    }
                                    }
                                }
                            }
                            RowLayout { Layout.fillWidth: true; spacing: 10
                                SettingsAction { objectName: "addMappingButton"; text: I18n.t("添加映射"); glyph: "plus"; enabled: !!root.mappingAccount && (root.mappingAccount.api === "openai" || root.mappingAccount.api === "anthropic"); onClicked: { const p = root.mappingAccount; if (p) { root.mappingDirty = true; mappingRows.append({provider:p.id, upstream:"", savedUpstream:"", alias:"", contextWindowText:"", contextWindowAuto:true, providerContextWindow:0, visionValue:false, visionAuto:true, reasoningLevelsJson:JSON.stringify(Reasoning.defaults), reasoningLevelsAuto:true, reasoningFormat:"openai", reasoningFormatAuto:true, api:p.api || "", hiddenModel:false}) } } }
                                SettingsAction { objectName: "refreshProviderModelsButton"; text: I18n.t("刷新模型信息"); glyph: "refresh"; enabled: !!root.mappingAccount && (root.mappingAccount.api === "openai" || root.mappingAccount.api === "anthropic"); onClicked: backend.refreshProviderModels(root.mappingProviderId) }
                                Item { Layout.fillWidth: true }
                                SettingsAction { objectName: "saveMappingsButton"; text: I18n.t("保存映射"); primary: true; onClicked: root.saveMappingDrafts() }
                            }
                            }
                        }
                    }
                }

                // tab 10: 常规
                Loader {
                    id: generalTabLoader
                    objectName: "generalTabLoader"
                    width: parent.width
                    active: root.tab === 10
                    visible: root.tab === 10
                    function syncSource() {
                        if (active && !item && String(source) === "")
                            setSource(Qt.resolvedUrl("DesktopSettings.qml"), { section: "general" })
                    }
                    onActiveChanged: syncSource()
                    Component.onCompleted: syncSource()
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => generalTabLoader.width)
                    }
                }
                Connections {
                    target: generalTabLoader.item
                    function onRequestHeadersRequested() { root.openRequestHeaders() }
                }

                Loader {
                    objectName: "computerUseTabLoader"
                    width: parent.width
                    active: root.tab === 16
                    visible: active
                    source: active ? Qt.resolvedUrl("ComputerUseSettings.qml") : ""
                }

                Item {
                    width: parent.width
                    height: databaseTabLoader.height
                    visible: root.tab === 15
                    Loader {
                        id: databaseTabLoader
                        objectName: "databaseTabLoader"
                        active: root.tab === 15
                        source: active ? Qt.resolvedUrl("DatabaseSettings.qml") : ""
                        onLoaded: item.width = Qt.binding(() => databaseTabLoader.parent.width)
                    }
                }

                Loader {
                    id: quoteMemTabLoader
                    objectName: "quoteMemTabLoader"
                    width: parent.width
                    active: root.tab === 14
                    visible: active
                    source: active ? Qt.resolvedUrl("QuoteMemSettings.qml") : ""
                    onLoaded: item.width = Qt.binding(() => quoteMemTabLoader.width)
                }
                Connections {
                    target: quoteMemTabLoader.item
                    function onOpenEmbeddingSettings() { root.openMultimodalCategory("embedding") }
                }

                // tab 11: 本地能力与环境
                Loader {
                    id: environmentTabLoader
                    objectName: "environmentTabLoader"
                    width: parent.width
                    active: root.tab === 11
                    visible: root.tab === 11
                    function syncSource() {
                        if (active && !item && String(source) === "")
                            setSource(Qt.resolvedUrl("DesktopSettings.qml"), { section: "environment" })
                    }
                    onActiveChanged: syncSource()
                    Component.onCompleted: syncSource()
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => environmentTabLoader.width)
                    }
                }
                Connections {
                    target: environmentTabLoader.item
                    function onRequestHeadersRequested() { root.openRequestHeaders() }
                }

                // tab 3: 权限与工具
                Loader {
                    id: toolsAgentLoader
                    objectName: "toolsAgentTabLoader"
                    width: parent.width
                    active: root.tab === 3
                    visible: root.tab === 3
                    function syncSource() {
                        if (active && !item && String(source) === "")
                            setSource(Qt.resolvedUrl("AgentPage.qml"), { section: "tools" })
                    }
                    onActiveChanged: syncSource()
                    Component.onCompleted: syncSource()
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => toolsAgentLoader.width)
                        item.availableHeight = Qt.binding(() => settingsScroll.availableHeight)
                    }
                }
                Connections {
                    target: toolsAgentLoader.item
                    function onNavigated() { Qt.callLater(() => settingsScroll.contentItem.contentY = 0) }
                }

                // tab 4: 内核与高级 (Pi kernel + Windows Shell / Log retention / Custom request headers)
                Column {
                    width: parent.width
                    visible: root.tab === 4 && !root.requestHeadersOpen
                    spacing: 18
                    Loader {
                        id: kernelAgentLoader
                        objectName: "kernelAgentTabLoader"
                        width: parent.width
                        active: root.tab === 4
                        function syncSource() {
                            if (active && !item && String(source) === "")
                                setSource(Qt.resolvedUrl("AgentPage.qml"), { section: "kernel" })
                        }
                        onActiveChanged: syncSource()
                        Component.onCompleted: syncSource()
                        onLoaded: {
                            active = true
                            item.width = Qt.binding(() => kernelAgentLoader.width)
                            item.availableHeight = Qt.binding(() => settingsScroll.availableHeight)
                        }
                    }
                    Connections {
                        target: kernelAgentLoader.item
                        function onNavigated() { Qt.callLater(() => settingsScroll.contentItem.contentY = 0) }
                    }
                    Loader {
                        id: advancedDesktopTabLoader
                        objectName: "advancedDesktopTabLoader"
                        width: parent.width
                        active: root.tab === 4
                        function syncSource() {
                            if (active && !item && String(source) === "")
                                setSource(Qt.resolvedUrl("DesktopSettings.qml"), { section: "advanced" })
                        }
                        onActiveChanged: syncSource()
                        Component.onCompleted: syncSource()
                        onLoaded: {
                            active = true
                            item.width = Qt.binding(() => advancedDesktopTabLoader.width)
                        }
                    }
                    Connections {
                        target: advancedDesktopTabLoader.item
                        function onRequestHeadersRequested() { root.requestHeadersOpen = true }
                    }
                }

                // Custom request headers sub-view
                Column {
                    objectName: "customRequestsPage"
                    width: parent.width
                    visible: root.tab === 4 && root.requestHeadersOpen
                    spacing: 14
                    RowLayout {
                        width: parent.width; spacing: 8
                        SettingsAction { objectName: "backFromRequestHeaders"; text: I18n.t("内核与高级"); glyph: "arrow-left"; quiet: true; onClicked: root.requestHeadersOpen = false }
                        Glyph { name: "chevron-right"; width: Theme.icon(13); height: Theme.icon(13) }
                        Text { Layout.fillWidth: true; text: I18n.t("自定义请求"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.Medium; elide: Text.ElideRight }
                    }
                    RequestHeadersSettings { width: parent.width }
                }

                // tab 7: 插件
                Loader {
                    id: pluginsTabLoader
                    objectName: "pluginsTabLoader"
                    width: parent.width
                    height: visible ? settingsScroll.availableHeight : 0
                    active: root.tab === 7
                    visible: root.tab === 7
                    source: active ? Qt.resolvedUrl("DesktopPluginsPage.qml") : ""
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => pluginsTabLoader.width)
                        item.height = Qt.binding(() => settingsScroll.availableHeight)
                        if (root.pendingPluginId) {
                            item.selectPlugin(root.pendingPluginId)
                            root.pendingPluginId = ""
                        }
                        if (root.pendingPluginImport) {
                            root.pendingPluginImport = false
                            Qt.callLater(() => item.openImport())
                        }
                        if (root.pendingPluginGitImport) {
                            root.pendingPluginGitImport = false
                            Qt.callLater(() => item.openGitImport())
                        }
                    }
                }

                // tab 17: 事件钩子
                Loader {
                    id: hooksTabLoader
                    objectName: "hooksTabLoader"
                    width: parent.width
                    active: root.tab === 17
                    visible: root.tab === 17
                    source: active ? Qt.resolvedUrl("HookSettings.qml") : ""
                    onLoaded: item.width = Qt.binding(() => hooksTabLoader.width)
                }

                // tab 8: 桌宠与陪伴
                Loader {
                    id: petCompanionTabLoader
                    objectName: "petCompanionTabLoader"
                    width: parent.width
                    active: root.tab === 8
                    visible: active
                    source: active ? Qt.resolvedUrl("PetCompanionSettings.qml") : ""
                    onLoaded: {
                        item.width = Qt.binding(() => petCompanionTabLoader.width)
                        item.availableHeight = Qt.binding(() => settingsScroll.availableHeight)
                    }
                }

                // tab 9: 消息接入
                Loader {
                    id: imBotTabLoader
                    objectName: "imBotTabLoader"
                    width: parent.width
                    height: active ? settingsScroll.availableHeight : 0
                    active: root.tab === 9
                    visible: active
                    source: active ? Qt.resolvedUrl("ImBotSettings.qml") : ""
                    onLoaded: {
                        item.width = Qt.binding(() => imBotTabLoader.width)
                        item.height = Qt.binding(() => settingsScroll.availableHeight)
                        item.availableHeight = Qt.binding(() => settingsScroll.availableHeight)
                    }
                }

                Loader {
                    id: appearanceTabLoader
                    width: parent.width
                    active: root.tab === 5
                    visible: root.tab === 5
                    source: active ? Qt.resolvedUrl("AppearanceSettings.qml") : ""
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => appearanceTabLoader.width)
                        item.revealRequested.connect((first, last) => Qt.callLater(ensureVisible, first, last))
                    }
                    function ensureVisible(first, last) {
                        if (!visible || !first || !last) return
                        const flick = settingsScroll.contentItem
                        const top = first.mapToItem(flick, 0, 0).y - 12
                        const bottom = last.mapToItem(flick, 0, last.height).y + 12
                        if (top >= 0 && bottom <= flick.height) return
                        flick.cancelFlick()
                        const offset = top < 0 ? top : Math.min(top, bottom - flick.height)
                        flick.contentY = Math.max(0, Math.min(flick.contentY + offset, flick.contentHeight - flick.height))
                    }
                }
                Loader {
                    id: shortcutsTabLoader
                    width: parent.width
                    active: root.tab === 12
                    visible: root.tab === 12
                    source: active ? Qt.resolvedUrl("ShortcutsSettings.qml") : ""
                    onLoaded: {
                        active = true
                        item.width = Qt.binding(() => shortcutsTabLoader.width)
                    }
                }
                Connections {
                    target: shortcutsTabLoader.item
                    function onOpenAppearance() { root.tabSelected(5) }
                    function onOpenTranscription() { root.openTranscriptionSettings() }
                }
                Loader {
                    id: aboutTabLoader
                    width: parent.width
                    active: root.tab === 6
                    visible: root.tab === 6
                    source: active ? Qt.resolvedUrl("AboutPage.qml") : ""
                    onLoaded: {
                        active = true // Preserve release-note selection and scroll on return.
                        item.width = Qt.binding(() => aboutTabLoader.width)
                    }
                }
            }
        }
    }

    Popup {
        id: providerPopup; objectName: "providerEditorPopup"; parent: Overlay.overlay
        width: Math.min(Theme.control(760), parent.width - 40)
        height: Math.min(parent.height - 40, (providerEditorLoader.item ? providerEditorLoader.item.implicitHeight : 0) + providerHeader.implicitHeight
                         + providerFooter.implicitHeight + padding * 2 + 2 * formLayout.spacing)
        anchors.centerIn: parent
        onOpened: {
            providerFormScroll.contentItem.contentY = 0
            if (providerEditorLoader.item) providerEditorLoader.item.focusName()
        }
        modal: true; focus: true; padding: 24
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        enter: Transition {}
        exit: Transition {}
        background: FormDialogBackground {}
        Overlay.modal: Rectangle { color: Theme.dark ? "#80040810" : "#46142038" }
        onClosed: { root.editingProvider = false; if (providerEditorLoader.item) providerEditorLoader.item.clearKey() }
        contentItem: ColumnLayout {
            id: formLayout
            spacing: 18
            FormDialogHeader {
                titlePixelSize: Theme.settingsTitleSize(visible)
                id: providerHeader
                Layout.fillWidth: true
                artwork: "settings-provider"
                title: root.editId ? I18n.t("编辑供应商与模型") : I18n.t("添加供应商")
                closeName: "closeProviderEditorButton"
                onDismissed: providerPopup.close()
            }
            ScrollView {
                id: providerFormScroll; objectName: "providerFormScroll"
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                clip: true; contentWidth: availableWidth; contentHeight: providerEditorLoader.item ? providerEditorLoader.item.implicitHeight : 0
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical.policy: ScrollBar.AsNeeded
                property bool revealNewModel: false
                onContentHeightChanged: {
                    if (!revealNewModel) return
                    revealNewModel = false
                    Qt.callLater(() => {
                        const list = providerFormScroll.contentItem
                        list.contentY = Math.max(0, list.contentHeight - list.height)
                    })
                }
                Loader {
                    id: providerEditorLoader
                    width: providerFormScroll.availableWidth
                    function ensureLoaded() {
                        if (!item) setSource(Qt.resolvedUrl("ApiProviderFields.qml"))
                    }
                    onLoaded: item.width = Qt.binding(() => providerFormScroll.availableWidth)
                }
                Connections {
                    target: providerEditorLoader.item
                    function onAddingModel() { providerFormScroll.revealNewModel = true }
                }
            }
            RowLayout {
                id: providerFooter; Layout.fillWidth: true; spacing: 10
                Item { Layout.fillWidth: true }
                SettingsAction { objectName: "cancelProviderButton"; text: I18n.t("取消"); onClicked: providerPopup.close() }
                SettingsAction { objectName: "saveProviderButton"; enabled: !(providerEditorLoader.item && providerEditorLoader.item.keyIssue); text: I18n.t("保存供应商"); primary: true; onClicked: { if (providerEditorLoader.item && providerEditorLoader.item.save()) providerPopup.close() } }
            }
        }
    }
}
