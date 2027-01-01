import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Column {
    id: root
    objectName: "quoteMemSettings"
    spacing: Theme.space(8)
    signal openEmbeddingSettings()
    readonly property var memory: backend.quoteMem
    readonly property var hub: status.defaultEmbedding || ({})
    readonly property bool validHub: !!hub.model && [1024, 2048].includes(hub.dimensions)
    readonly property bool useHaidass: embedding.sourceId === "umeko"
    readonly property var status: memory.state
    readonly property var saved: memory.settings
    readonly property var assets: backend.localCapabilities
    readonly property var update: assets.quoteMemUpdate
    readonly property bool supported: ["windows-x64", "macos-arm64"].includes(assets.platform)
    readonly property bool missing: !status.service || (useHaidass && !status.embedding)
    readonly property var requiredAssets: assets.rows.filter(row => row.capability === "quotemem"
            || (useHaidass && row.capability === "quotemem-embedding"))
    readonly property int missingBytes: requiredAssets.reduce((sum, row) =>
            sum + (["installed", "bundled"].includes(row.state) ? 0 : row.source?.bytes || 0), 0)
    readonly property bool downloading: requiredAssets.some(row =>
            [row.capability, row.id].some(id => assets.downloads.active === id || assets.downloads.queued.includes(id)))
    readonly property bool failed: requiredAssets.some(row =>
            !!assets.downloads.failed[row.capability] || !!assets.downloads.failed[row.id])
    readonly property string phase: ({
        embedding: I18n.t("请检查默认嵌入模型"),
        unavailable: I18n.t("已选模型不可用，请重新选择供应商和模型 ID"),
        off: I18n.t("未开启"), missing: I18n.t("等待下载组件"), starting: I18n.t("正在启动并校验模型…"),
        stopping: I18n.t("正在停止…"), ready: I18n.t("已就绪"), failed: I18n.t("启动失败")
    })[status.phase] || ""

    function save(enabled) {
        const values = {enabled: enabled, dimensions: dims.currentIndex === 1 ? 2048 : 1024,
                        sendDimensions: sendDims.checked}
        chat.collect(values)
        embedding.collect(values)
        if (memory.save(values)) {
            chat.resetKey()
            embedding.resetKey()
            return true
        }
        return false
    }

    component FieldLabel: Caption {
        color: Theme.settingsInk
        font.pixelSize: Theme.settingsBodySize()
    }

    component Caption: Text {
        Layout.fillWidth: true
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize()
        color: Theme.muted
    }
    component Title: RowLayout {
        id: heading
        required property string text
        required property string help
        required property string helpId
        Layout.fillWidth: true
        spacing: 4
        Caption {
            Layout.fillWidth: false
            Layout.minimumWidth: 0
            text: heading.text
            color: Theme.ink
            font.pixelSize: Theme.settingsBodySize()
            font.weight: Font.DemiBold
        }
        HelpButton {
            objectName: heading.helpId
            help: heading.help
            Accessible.name: heading.text
            Accessible.description: help
        }
        Item { Layout.fillWidth: true }
    }
    component DownloadRow: RowLayout {
        required property string title
        required property string capability
        required property bool installed
        Layout.fillWidth: true
        spacing: 12
        Caption { text: parent.title; color: Theme.ink; font.pixelSize: Theme.settingsBodySize() }
        Text {
            text: !root.assets.platform ? I18n.t("正在检查…") : parent.installed ? I18n.t("已安装") : I18n.t("未安装")
            color: parent.installed ? Theme.accent : Theme.muted
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
        }
        SettingsAction {
            objectName: "quoteMemCheckUpdate-" + parent.capability
            visible: parent.capability === "quotemem" && root.supported
            enabled: !root.assets.busy
            text: I18n.t(root.update.checking ? "检查中…" : "检查更新")
            glyph: "refresh"
            onClicked: root.assets.checkQuoteMemUpdate()
        }
        SettingsAction {
            objectName: "manage-" + parent.capability
            enabled: root.supported
            text: parent.installed ? I18n.t("管理") : I18n.t("去下载")
            onClicked: root.Window.window.openLocalCapabilities(parent.capability)
        }
    }
    component ModelRoute: ColumnLayout {
        id: route
        required property string roleName
        required property string title
        readonly property bool isEmbedding: roleName === "embed"
        property string sourceId: root.saved[roleName + "Source"]
        property string providerId: root.saved[roleName + "ProviderId"]
        property string selected: root.saved[roleName + "ModelId"]
        readonly property bool custom: sourceId === "custom"
        readonly property bool fixedModel: sourceId === "provider"
        property var accounts: root.memory.providers(roleName)
        readonly property var choices: {
            const options = []
            if (isEmbedding) options.push({source: "default", label: I18n.t("跟随 Umeko 默认嵌入模型")})
            for (const p of accounts)
                options.push({source: "provider", id: p.id, label: p.label})
            if (isEmbedding) options.push({source: "umeko", label: I18n.t("Haidass 本地向量")})
            options.push({source: "custom", label: I18n.t("第三方 API（OpenAI 兼容）")})
            return options
        }
        function chooseProvider(index) {
            const row = choices[index]
            if (!row || (row.source === sourceId && (row.id || "") === providerId)) return
            providerId = row.id || ""
            sourceId = row.source
            selected = ""
        }
        readonly property bool keySaved: !!root.saved[roleName + "KeySet"] && !clearKey
                                         && address.text.trim().replace(/\/+$/, "") === root.saved[roleName + "Url"]
        property bool clearKey: false
        spacing: 9
        Layout.fillWidth: true
        function collect(values) {
            values[roleName + "Source"] = sourceId
            values[roleName + "ProviderId"] = fixedModel ? providerId : ""
            values[roleName + "ModelId"] = fixedModel ? selected : ""
            values[roleName + "Url"] = address.text
            values[roleName + "Model"] = modelId.text
            values[roleName + "Key"] = secret.text
            values[roleName + "Clear"] = clearKey
        }
        function resetKey() { secret.clear(); clearKey = false }
        Title {
            text: route.title
            helpId: route.isEmbedding ? "quoteMemEmbeddingHelp" : "quoteMemChatHelp"
            help: route.isEmbedding
                ? I18n.t("嵌入模型按语义检索记忆。首次建库会多次调用模型，可能产生费用。更换服务、模型或维度会切换记忆库，切回即可恢复原库。")
                  + (route.sourceId === "default" ? "\n\n" + I18n.t("默认使用已有供应商和密钥，无需下载模型。未指定维度时使用 1024 维。") : "")
                : I18n.t("所选模型会收到对话文本，提炼并审核记忆。使用付费 API 可能产生费用。")
                  + (route.custom ? "" : "\n\n" + I18n.t("Umeko 模型网关仅在本机开放，自动映射专用 ID。"))
        }
        GridLayout {
            id: routeFields
            Layout.fillWidth: true
            columns: width >= Theme.control(420) ? 2 : 1
            readonly property real fieldWidth: columns === 1 ? width : Math.min(Theme.control(370), width * .62)
            columnSpacing: 12
            rowSpacing: Theme.space(12)
            FieldLabel { text: I18n.t("供应商") }
            SettingsPicker {
                id: source
                objectName: "quoteMem-" + route.roleName + "-source"
                Accessible.name: route.title + " " + I18n.t("供应商")
                Layout.fillWidth: true; Layout.minimumWidth: 0
                Layout.preferredWidth: routeFields.fieldWidth
                Layout.maximumWidth: routeFields.fieldWidth
                plainText: true
                model: route.choices
                textRole: "label"
                currentIndex: route.choices.findIndex(p => p.source === route.sourceId
                    && (!route.fixedModel || p.id === route.providerId))
                displayText: currentIndex >= 0 ? currentText
                           : route.providerId ? I18n.t("供应商已变更，请重新选择") : I18n.t("选择供应商")
                onActivated: index => route.chooseProvider(index)
                Connections {
                    target: source.popup
                    function onAboutToShow() { route.accounts = root.memory.providers(route.roleName) }
                }
            }
            FieldLabel { text: I18n.t("模型 ID") }
            SettingsField {
                id: modelId
                visible: route.custom
                objectName: "quoteMem-" + route.roleName + "-model"
                Layout.fillWidth: true; Layout.minimumWidth: 0
                Layout.preferredWidth: routeFields.fieldWidth
                Layout.maximumWidth: routeFields.fieldWidth
                placeholderText: I18n.t("输入模型 ID")
                Accessible.name: route.title + " " + I18n.t("模型 ID")
                Component.onCompleted: text = root.saved[route.roleName + "Model"]
            }
            SettingsPicker {
                id: ids
                visible: !route.custom
                enabled: route.fixedModel && !!route.providerId && source.currentIndex >= 0
                objectName: "quoteMem-" + route.roleName + "-modelId"
                Accessible.name: route.title + " " + I18n.t("模型 ID")
                Layout.fillWidth: true; Layout.minimumWidth: 0
                Layout.preferredWidth: routeFields.fieldWidth
                Layout.maximumWidth: routeFields.fieldWidth
                plainText: true
                model: enabled ? root.memory.modelIds(route.roleName, route.providerId) : []
                currentIndex: route.selected ? model.indexOf(route.selected) : -1
                displayText: route.fixedModel ? route.selected || I18n.t("选择模型 ID")
                           : root.useHaidass ? "Qwen3-Embedding-0.6B" : root.hub.model || I18n.t("未选择模型")
                indicator.visible: enabled
                onActivated: index => { if (index >= 0) route.selected = model[index] }
                function choose(value) {
                    if (!value) return
                    route.selected = value
                    popup.close()
                }
                popup: Popup {
                    id: menu
                    padding: 7
                    focus: true
                    width: ids.width
                    margins: 8
                    height: 64 + Math.min(5, Math.max(1, list.count)) * Theme.control(36)
                    y: ids.height + 5
                    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                    background: Rectangle { color: Theme.surface; radius: 9; border.color: Theme.line }
                    onOpened: {
                        search.forceActiveFocus()
                        if (list.count) {
                            list.currentIndex = Math.max(0, ids.currentIndex)
                            list.positionViewAtIndex(list.currentIndex, ListView.Contain)
                        }
                    }
                    onClosed: search.clear()
                    contentItem: ColumnLayout {
                        spacing: 6
                        SettingsField {
                            id: search
                            objectName: "quoteMem-" + route.roleName + "-search"
                            Layout.fillWidth: true
                            placeholderText: I18n.t("搜索模型 ID…")
                            onTextChanged: {
                                list.currentIndex = list.count ? 0 : -1
                                list.positionViewAtBeginning()
                            }
                            Keys.onPressed: event => {
                                if (inputMethodComposing) return
                                if (event.key === Qt.Key_Down || event.key === Qt.Key_Up) {
                                    list.currentIndex = Math.min(list.count - 1, Math.max(0,
                                        list.currentIndex + (event.key === Qt.Key_Down ? 1 : -1)))
                                    event.accepted = true
                                }
                            }
                            onAccepted: ids.choose(list.model[list.currentIndex])
                        }
                        Caption {
                            visible: !list.count
                            text: ids.count ? I18n.t("没有匹配的模型") : I18n.t("此供应商暂无可用模型")
                        }
                        ListView {
                            id: list
                            objectName: "quoteMem-" + route.roleName + "-results"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            highlightMoveDuration: 0
                            boundsBehavior: Flickable.StopAtBounds
                            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                            model: {
                                if (!menu.visible) return []
                                const q = search.text.trim().toLowerCase()
                                return q ? ids.model.filter(id => id.toLowerCase().includes(q)) : ids.model
                            }
                            delegate: ItemDelegate {
                                id: option
                                required property string modelData
                                width: ListView.view.width
                                height: Theme.control(36)
                                text: modelData
                                Accessible.name: modelData
                                onClicked: ids.choose(modelData)
                                background: Rectangle {
                                    radius: 6
                                    color: option.hovered || option.ListView.isCurrentItem ? Theme.accentBg : "transparent"
                                }
                                contentItem: Text {
                                    text: option.modelData
                                    textFormat: Text.PlainText
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsBodySize()
                                    color: option.modelData === route.selected ? Theme.accent : Theme.ink
                                    elide: Text.ElideMiddle
                                    verticalAlignment: Text.AlignVCenter
                                }
                            }
                        }
                    }
                }
            }
            FieldLabel { visible: route.custom; text: "Base URL" }
            SettingsField {
                id: address
                visible: route.custom
                Layout.maximumWidth: routeFields.fieldWidth
                objectName: "quoteMem-" + route.roleName + "-url"
                Layout.fillWidth: true
                placeholderText: "https://api.example.com/v1"
                Accessible.name: "Base URL"
                Component.onCompleted: text = root.saved[route.roleName + "Url"]
            }
            FieldLabel { visible: route.custom; text: "API Key" }
            RowLayout {
                visible: route.custom
                Layout.fillWidth: true
                Layout.maximumWidth: routeFields.fieldWidth
                SettingsField {
                    id: secret
                    objectName: "quoteMem-" + route.roleName + "-key"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: route.keySaved ? I18n.t("已保存 API Key，留空保留") : "API Key"
                    Accessible.name: "API Key"
                }
                SettingsAction {
                    visible: route.keySaved || route.clearKey
                    text: route.clearKey ? I18n.t("撤销清除") : I18n.t("清除密钥")
                    onClicked: { secret.clear(); route.clearKey = !route.clearKey }
                }
            }
        }
    }

    SectionCard {
        width: parent.width
        contentItem: ColumnLayout {
            spacing: Theme.space(13)
            RowLayout {
                Layout.fillWidth: true
                Title {
                    text: I18n.t("启用长期记忆")
                    helpId: "quoteMemEnabledHelp"
                    help: I18n.t("桌面对话会跨项目保存和调用记忆，也可要求助手遗忘。悬停在自己的消息上，点击「记忆系统」查看详情。关闭功能或删除对话不会清除记忆。")
                }
                Text {
                    Layout.minimumWidth: 0
                    Layout.maximumWidth: root.width * 0.42
                    wrapMode: Text.Wrap
                    text: root.phase
                    color: root.status.phase === "ready" ? Theme.accent : Theme.muted
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                Toggle {
                    id: enabledToggle
                    objectName: "quoteMemEnabled"
                    Accessible.name: I18n.t("启用长期记忆")
                    checked: root.saved.enabled
                    enabled: root.supported || root.saved.enabled
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.saved.enabled)
                        if (value) root.save(true)
                        else root.memory.save({enabled: false})
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Title {
                    text: I18n.t("保存未脱敏原文")
                    helpId: "quoteMemPrivacyHelp"
                    help: I18n.t("密码、密钥、邮箱和手机号等会原样保存在本地，其他项目也可能显示。关闭后仅隐藏已保存的敏感信息，原文仍会保留。")
                }
                Toggle {
                    objectName: "quoteMemKeepPrivacyData"
                    Accessible.name: I18n.t("保存未脱敏原文")
                    checked: root.saved.keepPrivacyData
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.saved.keepPrivacyData)
                        root.memory.save({keepPrivacyData: value})
                    }
                }
            }
            Caption {
                visible: !!root.status.error
                color: Theme.danger
                text: I18n.t(root.status.error || "")
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Item { Layout.fillWidth: true }
                SettingsAction {
                    objectName: "quoteMemServiceAction"
                    text: I18n.t("打开 QuoteMem 管理页")
                    glyph: "external-link"
                    hint: enabled ? I18n.t("在浏览器中查看和管理记忆") : root.saved.enabled ? root.phase : I18n.t("启用长期记忆后可打开")
                    enabled: root.status.phase === "ready"
                    onClicked: root.memory.openConsole()
                }
                SettingsAction {
                    visible: root.status.phase === "failed"
                    objectName: "quoteMemRestart"
                    text: I18n.t("重新启动")
                    onClicked: root.memory.restart()
                }
            }
        }
    }
    SectionCard {
        objectName: "quoteMemAssets"
        width: parent.width
        contentItem: ColumnLayout {
            spacing: Theme.space(13)
            RowLayout {
                Layout.fillWidth: true
                Title {
                    text: I18n.t("本地能力管理")
                    helpId: "quoteMemComponentsHelp"
                    help: I18n.t("QuoteMem 在本机管理记忆。使用本地向量检索时还需下载嵌入模型。已启用的服务会在组件就绪后自动启动。")
                }
                SettingsAction {
                    objectName: "quoteMemDownload"
                    visible: root.supported && root.missing
                    enabled: !root.downloading && root.missingBytes > 0
                    text: root.downloading ? I18n.t("下载中") : I18n.t("下载所需组件") + " · " + Math.ceil(root.missingBytes / 1048576) + " MiB"
                    onClicked: {
                        if (!root.status.service) root.assets.perform("download", "quotemem", "")
                        if (root.useHaidass && !root.status.embedding) root.assets.perform("download", "quotemem-embedding", "")
                    }
                }
            }
            DownloadRow {
                title: "QuoteMem" + (root.update.version ? " " + root.update.version : "")
                capability: "quotemem"
                installed: root.status.service
            }
            RowLayout {
                visible: root.supported
                Layout.fillWidth: true
                spacing: 12
                Title {
                    text: I18n.t("自动更新 QuoteMem")
                    helpId: "quoteMemUpdateHelp"
                    help: I18n.t("启动时和每隔 24 小时检查更新。仅自动安装同系列稳定补丁，空闲时生效。关闭后仍可手动检查。")
                }
                Toggle {
                    objectName: "quoteMemAutoUpdate"
                    Accessible.name: I18n.t("自动更新 QuoteMem")
                    enabled: !root.update.updating
                    checked: root.update.enabled
                    onClicked: {
                        const value = checked
                        checked = Qt.binding(() => root.update.enabled)
                        root.assets.setQuoteMemAutoUpdate(value)
                    }
                }
            }
            RowLayout {
                visible: root.supported && !!(root.update.latest || root.update.available || root.update.error
                                             || root.update.updating || root.status.updatePending)
                Layout.fillWidth: true
                Caption {
                    objectName: "quoteMemUpdateStatus"
                    color: root.update.error ? Theme.danger : Theme.muted
                    text: {
                        if (root.update.updating) return I18n.t("正在下载并校验 QuoteMem…")
                        if (root.status.updatePending) return I18n.t("新版已安装，当前任务结束后自动切换。")
                        if (root.update.error) return I18n.t(root.update.error)
                        if (root.update.manual) return I18n.t("新版本 %1 可能需要迁移记忆库，请先查看发布说明。").arg(root.update.available)
                        if (root.update.available) return I18n.t("可更新至 %1").arg(root.update.available)
                        if (root.update.latest) return I18n.t("官方最新稳定版 %1").arg(root.update.latest)
                        return ""
                    }
                }
                SettingsAction {
                    visible: root.update.manual
                    text: I18n.t("发布说明")
                    onClicked: backend.openConversationUrl("https://github.com/QuoteMem/QuoteMem/releases/tag/v" + root.update.available)
                }
                SettingsAction {
                    objectName: "quoteMemInstallUpdate"
                    visible: !!root.update.available && !root.update.updating
                    enabled: !root.assets.busy
                    text: I18n.t("下载更新")
                    onClicked: root.assets.perform("update", "quotemem-service", "")
                }
            }
            DownloadRow {
                visible: root.useHaidass
                title: "Haidass · Qwen3-Embedding-0.6B INT8"
                capability: "quotemem-embedding"
                installed: root.status.embedding
            }
            Caption {
                visible: root.update.cleanupDeferred && root.status.service
                text: I18n.t("部分旧版文件暂时无法清理。服务下次就绪后会重试，已修改的文件会保留。")
            }
            Caption {
                visible: root.failed && !root.downloading && root.missing
                text: I18n.t("下载中断，请在本地能力管理中查看详情或重试。")
                color: Theme.danger
            }
            Caption {
                visible: !root.supported
                text: !root.assets.platform ? (root.assets.error || I18n.t("正在检查本地组件…"))
                      : I18n.t("当前仅提供 Windows x64 和 Apple 芯片 Mac 的服务包。")
            }
        }
    }
    SectionCard {
        objectName: "quoteMemRoutes"
        width: parent.width
        contentItem: ColumnLayout {
            spacing: 15
            ModelRoute {
                id: chat
                roleName: "chat"
                title: I18n.t("记忆提炼与审核")
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
            ModelRoute {
                id: embedding
                objectName: "quoteMemVectors"
                roleName: "embed"
                title: I18n.t("向量检索")
            }
            RowLayout {
                visible: embedding.sourceId === "default"
                Layout.fillWidth: true
                Caption {
                    color: root.hub.model && !root.validHub ? Theme.danger : Theme.muted
                    text: !root.hub.model
                          ? I18n.t("请设置默认嵌入模型，或选择本地向量。")
                          : !root.validHub
                          ? I18n.t("QuoteMem 仅支持 1024 或 2048 维，请调整默认维度或换用其他模型。")
                          : root.hub.providerName + " · " + root.hub.dimensions
                }
                SettingsAction {
                    objectName: "quoteMemEmbeddingSettings"
                    text: I18n.t("设置默认嵌入模型")
                    onClicked: root.openEmbeddingSettings()
                }
            }
            RowLayout {
                visible: embedding.custom || embedding.fixedModel
                Layout.fillWidth: true
                FieldLabel { text: I18n.t("向量维度") }
                SettingsPicker {
                    id: dims
                    model: ["1024", "2048"]
                    Component.onCompleted: currentIndex = root.saved.dimensions === 2048 ? 1 : 0
                }
            }
            RowLayout {
                visible: embedding.custom
                Layout.fillWidth: true
                FieldLabel { text: I18n.t("发送 dimensions 参数") }
                Toggle {
                    id: sendDims
                    Accessible.name: I18n.t("发送 dimensions 参数")
                    Component.onCompleted: checked = root.saved.sendDimensions
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                SettingsAction {
                    objectName: "quoteMemSave"
                    primary: true
                    text: I18n.t("保存配置")
                    onClicked: if (root.save(root.saved.enabled)) backend.toast(I18n.t("长期记忆配置已保存"))
                }
            }
        }
    }
}
