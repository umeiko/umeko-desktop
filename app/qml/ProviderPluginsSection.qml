import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import "ProviderZip.js" as ProviderZip

Column {
    id: root
    property var manager: backend.providerPlugins
    property string onlyProviderId: ""
    property string generationKind: ""
    property bool setupMode: false
    readonly property bool accountReady: !!accountDetails.item && !accountDetails.item.activity.busy
                                         && (accountDetails.item.modelData.models || []).length > 0
    readonly property bool chatAccounts: !onlyProviderId && !generationKind
    readonly property bool compactAccounts: chatAccounts && manager.chatAccountCount > 4
    property var displayedPackages: []
    readonly property var busyPackages: visible && !onlyProviderId ? manager.busyPackages : []
    property bool packagesDirty: true
    property bool openedOnce: false
    property string selectedAccount: ""
    property string currentId: ""
    property string exportKind: "sdk"
    property var uninstallTarget: ({})
    signal accountOpened(Item card)
    spacing: 14
    function showAccounts() {
        if (!visible) return
        openedOnce = true
        if (!packagesDirty || onlyProviderId) return
        displayedPackages = manager.packages.filter(row => generationKind ? row.generationCapabilities.includes(generationKind)
            : !row.generationCapabilities.length || row.generationCapabilities.includes("embedding"))
        packagesDirty = false
    }
    function invalidatePackages() { packagesDirty = true; showAccounts() }
    function packageBusy(pkg) { return busyPackages.includes(pkg.id + "/" + pkg.version) }
    onVisibleChanged: showAccounts()
    onOnlyProviderIdChanged: invalidatePackages()
    onGenerationKindChanged: invalidatePackages()
    Component.onCompleted: showAccounts()
    Connections { target: root.manager; function onChanged() { root.invalidatePackages() } }
    function importPackage(url) {
        if (root.manager.importChatZip(String(url))) importDialog.close()
        else errorDialog.open()
    }
    function installBundle(pluginId) {
        // Installing updates the Repeater synchronously and destroys its button.
        importDialog.close()
        if (!root.manager.installBundled(pluginId)) importDialog.open()
    }
    function errorText() {
        return ProviderZip.errorText(root.manager.importError, text => I18n.t(text))
    }

    SectionCard {
        visible: !root.onlyProviderId && (!root.generationKind || root.displayedPackages.length > 0)
        width: parent.width
        ColumnLayout {
            width: parent.width; spacing: 10
            RowLayout {
                Layout.fillWidth: true
                visible: !root.generationKind
                SettingsLabel {
                    text: I18n.t("自定义供应商")
                    font.pixelSize: Theme.settingsBodySize(); font.weight: Font.Medium
                    help: root.manager.chatAccountCount ? I18n.t("登录、可用模型和连接配置") : I18n.t("导入供应商实现，接入自定义的登录与模型服务")
                }
                SettingsAction {
                    objectName: "importCustomProviderButton"
                    glyph: "plus"; text: I18n.t("添加")
                    hint: I18n.t("导入自定义供应商实现")
                    onClicked: importDialog.open()
                }
            }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; visible: root.displayedPackages.length > 0; text: I18n.t("已安装插件"); color: Theme.muted; font.pixelSize: Theme.settingsBodySize(visible) }
            Repeater {
                model: root.displayedPackages
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 10
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: modelData.name; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); elide: Text.ElideRight; Layout.minimumWidth: 0; Layout.preferredWidth: implicitWidth; Layout.fillWidth: true; Layout.maximumWidth: implicitWidth }
                    Item { Layout.fillWidth: true; Layout.preferredWidth: 0 }
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: "v" + modelData.version + " · " + modelData.accountCount + I18n.t(" 个账号"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                    HelpButton { objectName: "pluginDescription_" + modelData.id + "_" + modelData.version; help: modelData.description || ""; visible: help.trim().length > 0 }
                    SettingsAction { objectName: "addPluginAccount_" + modelData.id + "_" + modelData.version; text: I18n.t("添加账号"); quiet: true; enabled: modelData.valid; onClicked: root.manager.addAccount(modelData.id, modelData.version) }
                    SettingsAction { objectName: "uninstallPlugin_" + modelData.id + "_" + modelData.version; text: I18n.t("卸载插件"); quiet: true; enabled: !root.packageBusy(modelData); onClicked: { root.uninstallTarget = modelData; uninstallDialog.open() } }
                }
            }
        }
    }
    SectionCard {
        width: root.width
        visible: root.compactAccounts
        ColumnLayout {
            width: parent.width
            spacing: 8
            SettingsField {
                objectName: "searchPluginAccounts"
                Layout.fillWidth: true
                placeholderText: I18n.t("搜索供应商账号")
                onTextChanged: root.manager.filterChatAccounts(text)
            }
            ListView {
                id: accountList
                objectName: "compactPluginAccounts"
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(count, 7) * Theme.control(48)
                visible: count > 0
                clip: true
                model: root.openedOnce && root.compactAccounts ? root.manager.filteredChatAccounts : null
                ScrollBar.vertical: ScrollBar { }
                delegate: ItemDelegate {
                    required property var account
                    objectName: "pluginAccount_" + account.id
                    width: accountList.width
                    height: Theme.control(48)
                    leftPadding: 10
                    rightPadding: 10
                    Accessible.name: account.name
                    background: Rectangle {
                        radius: 8
                        color: root.selectedAccount === account.id ? Theme.accentBg : parent.hovered ? Theme.hover : "transparent"
                    }
                    contentItem: RowLayout {
                        spacing: 10
                        Text {
                            Layout.fillWidth: true
                            text: account.name
                            textFormat: Text.PlainText
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            elide: Text.ElideRight
                        }
                        Text {
                            Layout.maximumWidth: parent.width * 0.45
                            text: I18n.t(account.status)
                            textFormat: Text.PlainText
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsMetaSize(visible)
                            elide: Text.ElideRight
                        }
                        Glyph { name: "chevron-right"; width: Theme.icon(14); height: Theme.icon(14); color: Theme.muted }
                    }
                    onClicked: {
                        root.selectedAccount = root.selectedAccount === account.id ? "" : account.id
                        if (root.selectedAccount) revealDetails.restart()
                    }
                }
            }
            Text {
                visible: !accountList.count
                text: I18n.t("没有匹配的账号")
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize(visible)
                color: Theme.muted
            }
        }
    }
    Timer {
        id: revealDetails
        interval: 16
        onTriggered: if (accountDetails.visible) root.accountOpened(accountDetails.item)
    }
    Loader {
        id: accountDetails
        width: root.width
        active: root.openedOnce && (root.onlyProviderId !== "" || root.compactAccounts && root.selectedAccount !== "")
        visible: active && !!item && !!item.modelData.id
        sourceComponent: AccountCard { providerId: root.onlyProviderId || root.selectedAccount }
    }
    Repeater {
        model: root.openedOnce && root.chatAccounts && !root.compactAccounts ? root.manager.chatAccounts : null
        AccountCard {
            required property var account
            providerId: account.id
        }
    }
    component AccountCard: SectionCard {
        id: card
        objectName: "pluginAccountCard_" + providerId
        property string providerId: ""
        property var modelData: ({})
        property var activity: ({})
        property var fields: []
        property var cardFields: []
        property var cardActions: []
        leftPadding: root.setupMode ? 16 : 0
        rightPadding: leftPadding
        width: root.width
        visible: !!modelData.id
        function refresh() {
            if (!root.visible) return
            const next = root.manager.accountRows(providerId)[0] || {}
            if (JSON.stringify(next.fields || []) !== JSON.stringify(fields)) fields = next.fields || []
            if (JSON.stringify(next.cardFields || []) !== JSON.stringify(cardFields)) cardFields = next.cardFields || []
            if (JSON.stringify(next.cardActions || []) !== JSON.stringify(cardActions)) cardActions = next.cardActions || []
            modelData = next
            activity = next
        }
        onProviderIdChanged: {
            fields = []
            cardFields = []
            cardActions = []
            modelData = ({})
            activity = ({})
            refresh()
        }
        Component.onCompleted: refresh()
        Connections {
            target: root
            function onVisibleChanged() { if (root.visible) card.refresh() }
        }
        Connections {
            target: root.manager
            enabled: root.visible
            function onChanged() { card.refresh() }
            function onAccountActivityChanged(providerId) {
                if (providerId === card.providerId) card.activity = root.manager.accountActivity(providerId)
            }
            function onAccountDetailsChanged(providerId) {
                if (providerId === card.providerId) card.refresh()
            }
        }
        function credentials() {
            let values = {}
            for (let i = 0; i < authFields.count; i++) {
                const item = authFields.itemAt(i)
                values[item.fieldKey] = item.value
            }
            return JSON.stringify(values)
        }
        function clearSecrets() {
            for (let i = 0; i < authFields.count; i++) {
                const item = authFields.itemAt(i)
                if (item.secret) item.clear()
            }
        }
        ColumnLayout {
            width: parent.width; spacing: 14
            RowLayout {
                Layout.fillWidth: true; spacing: 12
                Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: card.modelData.name || ""; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.maximumWidth: implicitWidth }
                Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: "v" + card.modelData.version; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                Item { Layout.fillWidth: true }
                HelpButton { objectName: "providerDescription_" + card.modelData.id; help: card.modelData.description || ""; visible: help.trim().length > 0 }
                SettingsAction {
                    objectName: "renamePluginAccount_" + card.providerId
                    visible: !root.setupMode
                    glyph: "edit"; quiet: true; hint: I18n.t("重命名账号")
                    onClicked: {
                        renameDialog.providerId = card.providerId
                        accountName.text = card.modelData.name
                        renameDialog.open()
                    }
                }
                ProviderProxy { visible: !root.setupMode; providerId: card.providerId; enabled: !card.activity.busy }
                SettingsAction { visible: !root.setupMode; objectName: "removePluginAccount_" + card.modelData.id; glyph: "trash"; quiet: true; hint: I18n.t("删除账号，保留已安装插件"); enabled: !card.activity.busy; onClicked: {
                    const section = root
                    const identifier = card.providerId
                    section.manager.remove(identifier)
                    if (identifier === section.selectedAccount && !section.manager.accountActivity(identifier).status)
                        section.selectedAccount = ""
                } }
            }
            SettingsAction {
                visible: !!card.modelData.loginLocked
                enabled: !card.activity.busy
                text: I18n.t("读取已保存的登录信息")
                quiet: true
                onClicked: root.manager.loadSavedLogin(card.providerId)
            }
            GridLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0
                columns: root.onlyProviderId !== "" && card.availableWidth >= Theme.control(240) * 2 + columnSpacing ? 2 : 1
                columnSpacing: 16; rowSpacing: 10; uniformCellWidths: true
                Repeater {
                    id: authFields
                    model: card.fields
                    GridLayout {
                        required property var modelData
                        property string fieldKey: modelData.key
                        property bool secret: modelData.secret
                        readonly property string value: field.text
                        function clear() { field.clear() }
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.minimumWidth: 0; Layout.preferredWidth: 1
                        columns: width >= Theme.control(440) && !root.onlyProviderId ? 2 : 1
                        columnSpacing: 12; rowSpacing: 7
                        Text {
                            id: fieldLabel
                            Layout.fillHeight: true
                            Layout.fillWidth: true; Layout.minimumWidth: 0
                            font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t(modelData.label)
                            color: Theme.settingsInk; font.pixelSize: Theme.settingsBodySize(visible); wrapMode: Text.Wrap
                        }
                        SettingsField {
                            id: field; objectName: "pluginAuth_" + card.modelData.id + "_" + fieldKey
                            Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: Theme.control(370)
                            Layout.maximumWidth: parent.columns === 1 ? parent.width : Math.min(Theme.control(370), parent.width * .62)
                            Layout.alignment: Qt.AlignBottom
                            enabled: !card.activity.busy; clip: true
                            Accessible.name: fieldLabel.text
                            text: modelData.value; echoMode: secret ? TextInput.Password : TextInput.Normal
                            placeholderText: secret && modelData.hasValue ? I18n.t("已保存，账号未变时留空可继续使用") : I18n.t("输入") + I18n.t(modelData.label)
                        }
                    }
                }
            }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t(card.activity.status || ""); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; Layout.fillWidth: true }
            Repeater {
                model: card.cardActions
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 5
                    SettingsAction {
                        objectName: "pluginCardAction_" + card.modelData.id + "_" + modelData.key
                        text: modelData.label; enabled: !card.activity.busy
                        onClicked: root.manager.cardAction(card.modelData.id, modelData.key)
                    }
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; visible: !!modelData.hint; text: modelData.hint; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; Layout.fillWidth: true }
                }
            }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; visible: !!card.modelData.cardStatus; text: card.modelData.cardStatus || ""; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; Layout.fillWidth: true }
            GridLayout {
                Layout.fillWidth: true; Layout.minimumWidth: 0
                columns: card.availableWidth >= connectionActions.Layout.preferredWidth + loginActions.Layout.preferredWidth + columnSpacing ? 2 : 1
                columnSpacing: 8; rowSpacing: 8
                Flow {
                    id: connectionActions
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    Layout.preferredWidth: connectionConfig.implicitWidth + (refreshModels.visible ? refreshModels.implicitWidth + spacing : 0)
                    spacing: 8
                    SettingsAction {
                        id: connectionConfig
                        text: I18n.t("连接配置"); quiet: true; enabled: !card.activity.busy
                        onClicked: { root.currentId = card.modelData.id; configEditor.text = root.manager.configJson(root.currentId); configDialog.open() }
                    }
                    SettingsAction {
                        id: refreshModels
                        visible: !root.setupMode; objectName: "refreshPluginModels_" + card.modelData.id
                        text: I18n.t("刷新模型"); quiet: true; enabled: !card.activity.busy
                        onClicked: root.manager.refreshModels(card.modelData.id)
                    }
                }
                Flow {
                    id: loginActions
                    Layout.fillWidth: true; Layout.minimumWidth: 0
                    Layout.preferredWidth: signIn.implicitWidth + (cancelSignIn.visible ? cancelSignIn.implicitWidth + spacing : 0)
                    spacing: 8; layoutDirection: Qt.RightToLeft
                    SettingsAction {
                        id: signIn
                        objectName: "loginPlugin_" + card.modelData.id
                        text: card.activity.busy ? I18n.t("连接中…") : I18n.t("登录并刷新模型"); primary: true; enabled: !card.activity.busy
                        onClicked: { const id = card.modelData.id; const values = card.credentials(); card.clearSecrets(); root.manager.login(id, values) }
                    }
                    SettingsAction {
                        id: cancelSignIn
                        objectName: "cancelPluginLogin_" + card.modelData.id; text: I18n.t("取消登录")
                        quiet: true; visible: !!card.activity.loginCancellable
                        onClicked: root.manager.cancelLogin(card.modelData.id)
                    }
                }
            }
            Repeater {
                model: card.cardFields
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 7
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: modelData.label; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; visible: !!modelData.hint; text: modelData.hint; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); Layout.fillWidth: true; wrapMode: Text.Wrap }
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        SettingsField {
                            id: extraSecret; objectName: "pluginCardSecret_" + card.modelData.id + "_" + modelData.key
                            Layout.fillWidth: true; echoMode: TextInput.Password; enabled: !card.activity.busy
                            placeholderText: modelData.hasValue ? I18n.t("密钥已保存，输入可替换") : I18n.t("输入密钥")
                        }
                        SettingsAction {
                            objectName: "savePluginCardSecret_" + card.modelData.id + "_" + modelData.key
                            text: I18n.t("保存密钥"); enabled: !card.activity.busy && extraSecret.text.trim().length > 0
                            onClicked: { const value = extraSecret.text; extraSecret.clear(); root.manager.saveCardSecret(card.modelData.id, modelData.key, value) }
                        }
                        SettingsAction { visible: !!modelData.link; text: I18n.t("申请密钥"); quiet: true; onClicked: Qt.openUrlExternally(modelData.link) }
                    }
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; visible: !!modelData.message; text: modelData.message; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); Layout.fillWidth: true; wrapMode: Text.Wrap }
                }
            }
            Rectangle { visible: !root.onlyProviderId && (card.modelData.models || []).length > 0; Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
            RowLayout {
                visible: !root.onlyProviderId && (card.modelData.models || []).length > 0; Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("可用模型 · ") + (card.modelData.models || []).length; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                Item { Layout.fillWidth: true }
                SettingsAction { objectName: "managePluginModels_" + card.modelData.id; text: I18n.t("模型设置"); quiet: true; enabled: !card.activity.busy; onClicked: { root.currentId = card.modelData.id; modelsEditor.load(card.modelData.models); modelsDialog.open() } }
            }
            Text { font.family: Theme.fontFamily;
                visible: !root.onlyProviderId && (card.modelData.models || []).length > 0; Layout.fillWidth: true
                text: (card.modelData.models || []).slice(0, 8).map(m => m.alias).join("  ·  ") + ((card.modelData.models || []).length > 8 ? "  …" : "")
                color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap
            }
        }
    }
    Popup {
        id: renameDialog
        objectName: "renamePluginAccountDialog"
        property string providerId: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 48)
        padding: 20
        modal: true
        focus: true
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        onOpened: { accountName.forceActiveFocus(); accountName.selectAll() }
        function save() {
            if (accountName.text.trim() && root.manager.renameAccount(providerId, accountName.text))
                close()
        }
        contentItem: ColumnLayout {
            spacing: 14
            Text {
                text: I18n.t("重命名账号"); color: Theme.ink
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            }
            SettingsField {
                id: accountName; objectName: "pluginAccountName"
                Layout.fillWidth: true; maximumLength: 100; onAccepted: renameDialog.save()
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: renameDialog.close() }
                SettingsAction {
                    objectName: "savePluginAccountName"; text: I18n.t("保存"); primary: true
                    enabled: accountName.text.trim() !== ""; onClicked: renameDialog.save()
                }
            }
        }
    }
    Popup {
        id: uninstallDialog; objectName: "uninstallProviderDialog"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(480, parent.width - 48); padding: 24; modal: true; focus: true
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 14
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("卸载插件") + " · " + (root.uninstallTarget.name || ""); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); Layout.fillWidth: true; wrapMode: Text.Wrap }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("卸载此版本的插件及其关联账号和登录凭据。其他插件和版本不受影响，卸载后可重新安装同版本修正版。"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); Layout.fillWidth: true; wrapMode: Text.Wrap }
            RowLayout {
                Layout.fillWidth: true; Item { Layout.fillWidth: true }
                SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: uninstallDialog.close() }
                SettingsAction { objectName: "confirmUninstallProviderButton"; text: I18n.t("卸载插件"); primary: true; enabled: !root.packageBusy(root.uninstallTarget); onClicked: { if (root.manager.uninstall(root.uninstallTarget.id, root.uninstallTarget.version)) uninstallDialog.close() } }
            }
        }
    }
    Popup {
        id: errorDialog; objectName: "providerImportErrorDialog"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(650, parent.width - 48); height: Math.min(360, parent.height - 64)
        padding: 24; modal: true; focus: true
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 14
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("供应商导入失败"); color: Theme.ink; font.pixelSize: Theme.settingsTitleSize(visible) }
            ScrollView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                TextArea { font.family: Theme.fontFamily; objectName: "providerImportErrorText"; text: root.errorText(); readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText; background: Rectangle { radius: 8; color: Theme.bg } }
            }
            RowLayout {
                Layout.fillWidth: true; Item { Layout.fillWidth: true }
                SettingsAction { text: I18n.t("复制错误详情"); quiet: true; onClicked: backend.copy(root.errorText()) }
                SettingsAction { objectName: "closeProviderImportErrorButton"; text: I18n.t("关闭"); onClicked: errorDialog.close() }
            }
        }
    }
    Popup {
        id: importDialog; objectName: "customProviderImportDialog"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(580, parent.width - 48); padding: 24; modal: true; focus: true
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 18
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("导入自定义供应商实现"); color: Theme.ink; font.pixelSize: Theme.settingsTitleSize(visible); font.weight: Font.Medium }
                Item { Layout.fillWidth: true }
                SettingsAction { glyph: "x"; quiet: true; onClicked: importDialog.close() }
            }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("选择包含 manifest.json 的供应商 ZIP 包。导入后即可在本页登录、查看和配置可用模型。"); Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; visible: root.chatBundles.length > 0; text: I18n.t("随应用提供的供应商"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            Repeater {
                model: root.chatBundles
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: modelData.name; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); Layout.fillWidth: true }
                    SettingsAction { objectName: "installBundledProvider_" + modelData.id; text: I18n.t("安装供应商"); onClicked: root.installBundle(modelData.id) }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: 104; radius: 10
                color: packageDrop.containsDrag ? Theme.accentBg : Theme.bg
                border.color: packageDrop.containsDrag ? Theme.accent : Theme.line
                border.width: packageDrop.containsDrag ? 2 : 1
                ColumnLayout {
                    anchors.centerIn: parent; spacing: 9
                    Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: packageDrop.containsDrag ? I18n.t("松开鼠标，导入供应商") : I18n.t("将供应商 ZIP 拖到这里"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); Layout.alignment: Qt.AlignHCenter }
                    SettingsAction { objectName: "chooseProviderZipButton"; text: I18n.t("选择供应商 ZIP"); glyph: "plus"; primary: true; Layout.alignment: Qt.AlignHCenter; onClicked: packagePicker.open() }
                }
                DropArea {
                    id: packageDrop; objectName: "providerPackageDropArea"; anchors.fill: parent
                    onEntered: drag => { drag.accepted = drag.hasUrls && ProviderZip.accepts(drag.urls) }
                    onDropped: drop => {
                        if (!drop.hasUrls || !ProviderZip.accepts(drop.urls)) { drop.accepted = false; return }
                        const url = drop.urls[0]
                        drop.acceptProposedAction()
                        root.importPackage(url)
                    }
                }
            }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("供应商实现会在本机执行代码，请使用可信来源的包。"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap; Layout.fillWidth: true }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("开发自定义供应商"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("SDK 包含公共接口、示例与打包工具；开发 Skill 可交给你的 AI，协助编写、验证和打包供应商。"); Layout.fillWidth: true; wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
            RowLayout {
                SettingsAction { objectName: "exportProviderSdkButton"; text: I18n.t("导出 Provider SDK"); onClicked: { root.exportKind = "sdk"; resourcePicker.selectedFile = root.manager.resourceFile("sdk"); resourcePicker.open() } }
                SettingsAction { objectName: "exportProviderSkillButton"; text: I18n.t("导出开发 Skill"); onClicked: { root.exportKind = "skill"; resourcePicker.selectedFile = root.manager.resourceFile("skill"); resourcePicker.open() } }
            }
        }
    }
    FileDialog {
        id: packagePicker
        title: I18n.t("导入自定义供应商实现"); nameFilters: ["Provider packages (*.zip)"]
        onAccepted: root.importPackage(selectedFile)
    }
    FileDialog {
        id: resourcePicker; title: I18n.t("保存开发资源"); fileMode: FileDialog.SaveFile; nameFilters: ["ZIP archives (*.zip)"]
        onAccepted: root.manager.exportResource(root.exportKind, selectedFile.toString())
    }
    Popup {
        id: configDialog; parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(750, parent.width - 48); height: Math.min(580, parent.height - 64); padding: 24; modal: true; focus: true
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 12
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("供应商连接配置"); color: Theme.ink; font.pixelSize: Theme.settingsTitleSize(visible) }
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("由插件定义的非秘密配置。账号、密码和令牌由系统凭据保护单独保存。"); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); Layout.fillWidth: true; wrapMode: Text.Wrap }
            ScrollView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                TextArea { id: configEditor; objectName: "pluginConfigEditor"; color: Theme.ink; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText; selectByMouse: true; font.family: "Consolas"; wrapMode: TextEdit.Wrap; background: Rectangle { color: Theme.bg; radius: 8 } }
            }
            RowLayout { Layout.fillWidth: true; Item { Layout.fillWidth: true } SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: configDialog.close() } SettingsAction { text: I18n.t("保存配置"); primary: true; onClicked: { if (root.manager.saveConfig(root.currentId, configEditor.text)) configDialog.close() } } }
        }
    }
    Popup {
        id: modelsDialog; objectName: "pluginModelsDialog"; parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(820, parent.width - 48); height: Math.min(600, parent.height - 64); padding: 24; modal: true; focus: true
        background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 16
            Text { font.family: Theme.fontFamily; textFormat: Text.PlainText; text: I18n.t("模型设置"); color: Theme.ink; font.pixelSize: Theme.settingsTitleSize(visible) }
            ScrollView { Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
                ProviderModels { id: modelsEditor; width: parent.width; fixedModels: true; providerId: root.currentId }
            }
            RowLayout { Layout.fillWidth: true; Item { Layout.fillWidth: true } SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: modelsDialog.close() } SettingsAction { objectName: "savePluginModelsButton"; text: I18n.t("保存模型设置"); primary: true; onClicked: { if (root.manager.saveModels(root.currentId, modelsEditor.json())) modelsDialog.close() } } }
        }
    }
}
