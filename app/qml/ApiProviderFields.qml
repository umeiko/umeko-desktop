import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "providerEditor"
    property string providerId: ""
    property string savedBaseUrl: ""
    property string savedApi: ""
    property bool compact: false
    readonly property string keyIssue: backend.providerKeyIssue(providerId, providerKey.text)
    signal addingModel()
    spacing: 14

    function load(provider) {
        providerId = provider ? provider.id : ""
        savedBaseUrl = provider ? provider.baseUrl : ""
        savedApi = provider ? provider.api : ""
        providerName.text = provider ? provider.name : ""
        providerUrl.text = provider ? provider.baseUrl : ""
        providerKey.clear()
        providerKey.placeholderText = provider && provider.hasKey ? I18n.t("已保存，留空保持现有密钥") : I18n.t("输入 API Key")
        providerModels.load(provider ? provider.models : [])
        providerProtocol.currentIndex = provider && provider.api === "anthropic" ? 1 : 0
    }
    function save() {
        if (keyIssue) {
            providerKey.forceActiveFocus()
            return false
        }
        return backend.saveProvider(providerId, providerName.text, providerProtocol.currentIndex === 0 ? "openai" : "anthropic",
                                    providerUrl.text, providerKey.text, providerModels.json())
    }
    function focusName() { providerName.forceActiveFocus() }
    function clearKey() { providerKey.clear() }

    GridLayout {
        Layout.fillWidth: true
        columns: width < Theme.control(500) ? 1 : 2
        columnSpacing: 16; rowSpacing: 10
        ColumnLayout { Layout.fillWidth: true; spacing: 5
            Text { font.family: Theme.fontFamily; text: I18n.t("供应商名称"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            InputField { id: providerName; objectName: "providerName"; Layout.fillWidth: true; placeholderText: I18n.t("例如：我的模型服务") }
        }
        ColumnLayout { Layout.preferredWidth: Theme.control(220); Layout.fillWidth: parent.columns === 1; spacing: 5
            Text { font.family: Theme.fontFamily; text: I18n.t("API 协议"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            SettingsPicker { id: providerProtocol; Layout.fillWidth: true; Layout.preferredHeight: providerName.implicitHeight; model: [I18n.t("OpenAI 兼容"), I18n.t("Anthropic 兼容")] }
        }
    }
    ColumnLayout { Layout.fillWidth: true; spacing: 5
        RowLayout { Text { font.family: Theme.fontFamily; text: "Base URL"; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) } HelpButton { help: I18n.t("OpenAI 兼容地址需包含服务的版本路径，例如 /v1；Anthropic 地址可填根路径或 /v1。") } }
        InputField {
            id: providerUrl
            objectName: "providerUrl"
            Layout.fillWidth: true
            leftPadding: Theme.control(39)
            placeholderText: I18n.t("https://你的服务地址/v1")
            Glyph {
                name: "globe"
                x: 12
                anchors.verticalCenter: parent.verticalCenter
                width: Theme.icon(16); height: width
            }
        }
    }
    ColumnLayout { Layout.fillWidth: true; spacing: 5
        RowLayout { Text { font.family: Theme.fontFamily; text: "API Key"; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) } HelpButton { help: I18n.t("密钥使用系统凭据保护保存。编辑供应商时留空可保持已有密钥。") } }
        InputField {
            id: providerKey
            objectName: "providerKey"
            Layout.fillWidth: true
            leftPadding: Theme.control(39)
            echoMode: TextInput.Password
            placeholderText: I18n.t("输入 API Key")
            Glyph {
                name: "lock"
                x: 12
                anchors.verticalCenter: parent.verticalCenter
                width: Theme.icon(16); height: width
            }
        }
        Text {
            objectName: "providerKeyIssue"
            visible: !!root.keyIssue
            Layout.fillWidth: true
            text: I18n.t(root.keyIssue)
            color: Theme.danger
            wrapMode: Text.Wrap
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
        }
    }
    Rectangle { Layout.fillWidth: true; Layout.topMargin: 4; implicitHeight: 1; color: Theme.line }
    ProviderModels {
        id: providerModels
        objectName: "providerModelsEditor"
        Layout.fillWidth: true
        providerId: root.providerId
        savedRoute: !providerKey.text && api === root.savedApi && baseUrl.trim() === root.savedBaseUrl
        compact: root.compact
        api: providerProtocol.currentIndex === 0 ? "openai" : "anthropic"
        baseUrl: providerUrl.text
        apiKey: providerKey.text
        onAddingModel: root.addingModel()
    }
}
