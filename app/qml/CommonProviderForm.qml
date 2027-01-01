import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    property var selected: null
    property bool showClose: true
    property bool showBack: true
    readonly property bool useInternational: !!(selected && selected.international && site.currentIndex === 1)
    readonly property var effectivePreset: useInternational ? selected.international : selected
    property bool submitting: false
    readonly property bool kimi: selected?.id === "kimi"
    readonly property string keyIssue: backend.providerKeyIssue("", apiKey.text)
    property string pendingCatalog: ""
    property var catalog: []
    property string catalogError: ""
    Connections {
        target: backend
        function onCommonCatalogPreviewReady(name, result) {
            if (!root.pendingCatalog || name !== root.pendingCatalog) return
            root.pendingCatalog = ""
            root.catalog = result.rows || []
            root.catalogError = result.error || ""
        }
    }
    function clearCatalog() {
        pendingCatalog = ""
        catalog = []
        catalogError = ""
    }
    signal returnToTop()
    signal cancelled()
    signal added()
    spacing: 20

    function reset() {
        clearCatalog()
        syncModelsCheckbox.checked = true
        selected = null
        site.currentIndex = 0
        apiKey.clear()
        accountAlias.clear()
        returnToTop()
    }
    function back() {
        if (selected) reset()
        else cancelled()
    }
    function keyHint() {
        if (effectivePreset && effectivePreset.keyHint) return I18n.t(effectivePreset.keyHint)
        if (!selected || !selected.subscription) return I18n.t("填写官方 API Key，即可添加使用。")
        return useInternational ? I18n.t("填写国际站订阅 Key，即可添加使用。") : I18n.t("填写国内站订阅 Key，即可添加使用。")
    }
    function siteLabel(preset, international) {
        if (!preset || !preset.siteUrl) return I18n.t(international ? "国际站" : "国内站")
        const address = preset.siteUrl.replace(/^https?:\/\//, "").replace(/\/$/, "")
        return address + I18n.t(international ? "（国际）" : "（中国大陆）")
    }
    function choose(preset) { clearCatalog(); syncModelsCheckbox.checked = true; apiKey.clear(); accountAlias.clear(); site.currentIndex = 0; selected = preset; returnToTop(); apiKey.forceActiveFocus() }
    RowLayout {
        Layout.fillWidth: true; spacing: 10
        SettingsAction {
            objectName: "commonProviderBack"
            visible: root.showBack && !!root.selected
            glyph: "arrow-left"; quiet: true; hint: I18n.t("返回")
            onClicked: root.back()
        }
        Text { font.family: Theme.fontFamily; Layout.fillWidth: true; text: root.selected ? I18n.t(root.selected.label) : I18n.t("添加常见供应商"); color: Theme.ink; font.pixelSize: Theme.settingsTitleSize(visible); font.weight: Font.DemiBold }
        SettingsAction { visible: root.showClose; glyph: "x"; quiet: true; hint: I18n.t("关闭"); onClicked: root.cancelled() }
    }
    ColumnLayout {
        visible: !root.selected; Layout.fillWidth: true; spacing: 8
        Repeater {
            model: backend.commonProviders
            SettingsAction {
                id: vendorButton
                required property var modelData
                objectName: "commonProvider_" + modelData.id
                Layout.fillWidth: true; implicitHeight: Theme.control(62)
                Accessible.name: I18n.t(modelData.label)
                onClicked: root.choose(modelData)
                contentItem: RowLayout {
                    anchors.fill: parent; anchors.margins: 13; spacing: 13
                    Rectangle {
                        width: 34; height: 34; radius: 8; color: "white"
                        Image { anchors.centerIn: parent; width: 24; height: 24; source: "../icons/providers/" + vendorButton.modelData.icon; fillMode: Image.PreserveAspectFit }
                    }
                    Text { font.family: Theme.fontFamily; Layout.fillWidth: true; text: I18n.t(vendorButton.modelData.label); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
                    Glyph { name: "chevron-right"; width: Theme.icon(16); height: width }
                }
            }
        }
    }
    ColumnLayout {
        visible: !!root.selected; Layout.fillWidth: true; spacing: 14
        SettingsPicker {
            id: site
            objectName: "commonProviderRegion"
            visible: !!(root.selected && root.selected.international)
            Layout.fillWidth: true
            model: [root.siteLabel(root.selected, false), root.siteLabel(root.selected ? root.selected.international : null, true)]
            currentIndex: 0
            Accessible.name: I18n.t("站点")
            onCurrentIndexChanged: if (apiKey) apiKey.clear()
            onActivated: apiKey.forceActiveFocus()
        }
        Flow {
            Layout.fillWidth: true; spacing: 6
            Text { font.family: Theme.fontFamily; objectName: "commonProviderKeyHint"; width: Math.min(implicitWidth, parent.width); text: root.keyHint(); color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); wrapMode: Text.Wrap }
            Button {
                id: keyLink
                objectName: "commonProviderKeyLink"
                readonly property string targetUrl: root.effectivePreset ? root.effectivePreset.keyUrl : ""
                text: I18n.t("申请 API Key")
                enabled: targetUrl.length > 0
                padding: 0; implicitWidth: keyLinkRow.implicitWidth; implicitHeight: keyLinkRow.implicitHeight
                Accessible.role: Accessible.Link
                background: Rectangle { color: "transparent"; radius: 2; border.color: keyLink.activeFocus ? Theme.accent : "transparent" }
                contentItem: Row {
                    id: keyLinkRow; spacing: 3
                    Text { font.family: Theme.fontFamily; id: linkLabel; text: keyLink.text; color: Theme.accent; font.pixelSize: Theme.settingsMetaSize(visible); font.underline: true; anchors.verticalCenter: parent.verticalCenter }
                    Glyph { name: "external-link"; color: Theme.accent; width: Theme.icon(12); height: width; anchors.verticalCenter: parent.verticalCenter }
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                onClicked: Qt.openUrlExternally(targetUrl)
            }
            Button {
                id: benefitLink
                objectName: "commonProviderBenefitLink"
                readonly property string targetUrl: root.effectivePreset && root.effectivePreset.benefitUrl ? root.effectivePreset.benefitUrl : ""
                visible: targetUrl.length > 0
                text: I18n.t(root.effectivePreset && root.effectivePreset.benefitLabel ? root.effectivePreset.benefitLabel : "领取订阅赠金")
                enabled: targetUrl.length > 0
                padding: 0; implicitWidth: benefitLinkRow.implicitWidth; implicitHeight: benefitLinkRow.implicitHeight
                Accessible.role: Accessible.Link
                background: Rectangle { color: "transparent"; radius: 2; border.color: benefitLink.activeFocus ? Theme.accent : "transparent" }
                contentItem: Row {
                    id: benefitLinkRow; spacing: 3
                    Text { font.family: Theme.fontFamily; id: benefitLinkLabel; text: benefitLink.text; color: Theme.accent; font.pixelSize: Theme.settingsMetaSize(visible); font.underline: true; anchors.verticalCenter: parent.verticalCenter }
                    Glyph { name: "external-link"; color: Theme.accent; width: Theme.icon(12); height: width; anchors.verticalCenter: parent.verticalCenter }
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                onClicked: Qt.openUrlExternally(targetUrl)
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 7
            Text { font.family: Theme.fontFamily; text: "API Key"; color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            InputField { id: apiKey; objectName: "commonProviderKey"; onTextChanged: root.clearCatalog(); Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: I18n.t("输入 API Key"); onAccepted: if (addButton.enabled) addButton.clicked() }
            Text {
                objectName: "commonProviderKeyIssue"
                Layout.fillWidth: true
                visible: !!root.keyIssue
                text: I18n.t(root.keyIssue)
                wrapMode: Text.Wrap
                color: Theme.danger
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize(visible)
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 7
            Text { font.family: Theme.fontFamily; text: I18n.t("账号别名（可选）"); color: Theme.ink; font.pixelSize: Theme.settingsBodySize(visible) }
            InputField { id: accountAlias; objectName: "commonProviderAlias"; Layout.fillWidth: true; maximumLength: 60; placeholderText: I18n.t("例如：工作号"); onAccepted: if (addButton.enabled) addButton.clicked() }
        }
        Text { font.family: Theme.fontFamily; objectName: "commonProviderNamePreview"; visible: accountAlias.text.trim().length > 0; Layout.fillWidth: true; text: root.effectivePreset ? root.effectivePreset.name + (accountAlias.text.trim() ? "(" + accountAlias.text.trim() + ")" : "") : ""; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible); elide: Text.ElideRight }
        ColumnLayout {
            visible: root.kimi
            Layout.fillWidth: true
            spacing: 6
            RowLayout {
                Layout.fillWidth: true
                SettingsAction {
                    objectName: "previewKimiModels"
                    text: I18n.t(root.pendingCatalog ? "正在刷新…" : "刷新模型 ID")
                    glyph: "refresh"
                    enabled: !root.keyIssue && !root.pendingCatalog && !!apiKey.text.trim()
                    onClicked: {
                        root.clearCatalog()
                        root.pendingCatalog = backend.previewKimiModels(apiKey.text)
                    }
                }
                Text {
                    visible: root.catalog.length > 0
                    text: I18n.modelCount(root.catalog.length)
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible)
                }
            }
            Text {
                objectName: "kimiCatalogPreview"
                Layout.fillWidth: true
                visible: !!text
                textFormat: Text.PlainText
                text: root.catalogError ? I18n.t(root.catalogError) : root.catalog.map(row => row.upstream).join("  ·  ")
                wrapMode: Text.Wrap
                color: root.catalogError ? Theme.danger : Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize(visible)
            }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            CheckBox {
                id: syncModelsCheckbox
                objectName: "commonProviderSyncModels"
                checked: true
                text: I18n.t(root.kimi ? "添加时同步模型 ID，以后每天自动刷新" : "自动从官方接口同步可用模型（失败时使用预置）")
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            }
        }
        RowLayout {
            Layout.fillWidth: true; Layout.topMargin: 4
            Item { Layout.fillWidth: true }
            SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: root.cancelled() }
            SettingsAction {
                id: addButton; objectName: "confirmCommonProvider"; text: I18n.t("添加并使用"); primary: true
                enabled: !root.submitting && !root.pendingCatalog && !root.keyIssue && !!root.selected && apiKey.text.trim().length > 0
                onClicked: {
                    if (root.submitting) return
                    root.submitting = true
                    try {
                        if (backend.addCommonProviderFromForm(root.selected.id, apiKey.text, accountAlias.text,
                                root.useInternational ? "international" : "cn", syncModelsCheckbox.checked, root.catalog)) {
                            root.added()
                        }
                    }
                    finally { root.submitting = false }
                }
            }
        }
    }
}
