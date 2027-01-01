import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

SectionCard {
    id: root
    required property string kind
    required property var accounts
    readonly property var manager: backend.providerPlugins
    readonly property bool haidassInstalled: kind === "transcription" && accounts.some(account => account.pluginId === "haidass-asr")
    readonly property bool canInstallHaidass: kind === "transcription" && !haidassInstalled
        && manager.availableBundles.some(bundle => bundle.id === "haidass-asr")
    readonly property var haidassAssets: haidassInstalled ? backend.voiceInput.assets : ({})
    readonly property string haidassSetupHint: {
        if (!haidassInstalled || (haidassAssets.engine && haidassAssets.weights)) return ""
        if (haidassAssets.engine) return I18n.t("需要导入模型权重")
        if (haidassAssets.weights) return I18n.t("需要导入语音引擎")
        return I18n.t("需要导入引擎和权重")
    }

    function editProvider(account) {
        if (account.presetId === "irodori-tts" || account.localCapability === "speech-irodori-service") {
            backend.toast(I18n.t("请在上方 Irodori-TTS 面板中配置本地目录、服务地址与自定义音色。"))
            return
        }
        if (account.reusedFromChat) {
            backend.toast(I18n.t("该账号复用对话供应商的 API Key，请在「模型与供应商」中管理。"))
            return
        }
        if (account.api === "plugin") pluginEditor.begin(account.id)
        else nativeEditor.openFor(kind, account)
    }

    ColumnLayout {
        width: parent.width; spacing: 10
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: I18n.t("供应商"); color: Theme.ink
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
            }
            SettingsAction {
                objectName: "addGenerationProvider"
                text: I18n.t("添加供应商"); glyph: "plus"
                onClicked: nativeEditor.openFor(root.kind)
            }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: root.canInstallHaidass
            Text {
                Layout.fillWidth: true
                text: I18n.t("在本机转写中英混合语音")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                wrapMode: Text.Wrap
            }
            SettingsAction {
                objectName: "installHaidassAsr"
                text: I18n.t("安装 Haidass ASR")
                onClicked: root.manager.installBundled("haidass-asr")
            }
        }
        Text {
            visible: !root.accounts.length && !root.canInstallHaidass; Layout.fillWidth: true
            text: I18n.t("暂无供应商"); color: Theme.muted
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
        }
        Repeater {
            model: root.accounts
            ItemDelegate {
                id: row
                required property var modelData
                objectName: "editGenerationProvider_" + modelData.id
                Layout.fillWidth: true
                padding: 12; implicitHeight: Math.max(46, implicitContentHeight + 24)
                Accessible.name: setupHint.visible ? nameLabel.text + " · " + setupHint.text : nameLabel.text
                background: Rectangle {
                    color: row.hovered ? Theme.hover : Theme.bg; radius: 8
                    border.color: row.activeFocus ? Theme.accent : Theme.line
                }
                contentItem: RowLayout {
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 3
                        Text {
                            id: nameLabel; Layout.fillWidth: true
                            text: I18n.t(row.modelData.name) + (row.modelData.accountLabel ? " · " + row.modelData.accountLabel : "")
                            textFormat: Text.PlainText; elide: Text.ElideRight
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); color: Theme.ink
                        }
                        Text {
                            id: setupHint
                            objectName: "haidassSetupHint"
                            Layout.fillWidth: true
                            text: row.modelData.pluginId === "haidass-asr" ? root.haidassSetupHint
                                : (row.modelData.reusedFromChat ? I18n.t("复用对话账号密钥") : "")
                            visible: text !== ""; elide: Text.ElideRight
                            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible); color: Theme.muted
                        }
                    }
                    Text {
                        text: I18n.modelCount(row.modelData.models[root.kind].length); color: Theme.muted
                        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                    }
                    Glyph { name: "chevron-right"; width: Theme.icon(16); height: width; color: Theme.muted }
                }
                onClicked: root.editProvider(modelData)
            }
        }
    }
    ImageProviderDialog {
        id: nativeEditor
        onZipRequested: zipPicker.open()
    }
    FileDialog {
        id: enginePicker
        objectName: "haidassEnginePicker"
        title: I18n.t("导入 Haidass 引擎")
        nameFilters: ["Haidass ASR (*.tar.gz *.zip)"]
        onAccepted: backend.voiceInput.importAssets("engine", String(selectedFile))
    }
    FileDialog {
        id: weightsPicker
        objectName: "haidassWeightsPicker"
        title: I18n.t("导入 Haidass 权重")
        nameFilters: ["Haidass weights (*.zip)"]
        onAccepted: backend.voiceInput.importAssets("weights", String(selectedFile))
    }
    FileDialog {
        id: zipPicker
        objectName: "generationZipPicker"
        title: I18n.t("导入供应商 ZIP"); nameFilters: ["Provider packages (*.zip)"]
        onAccepted: {
            const identifier = root.manager.importGenerationZip(String(selectedFile), root.kind)
            if (identifier) pluginEditor.begin(identifier)
            else importError.open()
        }
    }
    PidPopup {
        id: importError
        objectName: "generationZipError"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(440, parent.width - 32)
        height: errorBody.implicitHeight + padding * 2
        contentItem: ColumnLayout {
            id: errorBody
            spacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t("供应商导入失败"); color: Theme.ink
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText
                text: I18n.t(root.manager.importError.message); color: Theme.muted
                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
            }
            SettingsAction {
                Layout.alignment: Qt.AlignRight
                text: I18n.t("关闭"); onClicked: importError.close()
            }
        }
    }
    PidPopup {
        id: pluginEditor
        objectName: "generationPluginEditor"
        parent: Overlay.overlay; anchors.centerIn: parent
        width: Math.min(isLocalAsr ? 490 : 668, parent.width - 32)
        height: Math.min(pluginBody.implicitHeight + pluginEditor.padding * 2, parent.height - 32)
        property string providerId: ""
        property bool modelsEdited: false
        readonly property var account: root.accounts.find(p => p.id === providerId)
        readonly property bool isLocalAsr: root.kind === "transcription" && account?.pluginId === "haidass-asr"
        readonly property string modelSignature: JSON.stringify(account ? account.models[root.kind] : [])
        readonly property bool instructionsEdited: root.kind === "image"
            && promptInstructions.text.trim() !== (account?.imagePromptInstructions || "")
        function begin(identifier) {
            providerId = identifier
            modelsEdited = false
            modelEditor.load(account ? account.models[root.kind] : [])
            voicesEditor.load()
            promptInstructions.text = account?.imagePromptInstructions || ""
            pluginScroll.contentItem.contentY = 0
            open()
        }
        onModelSignatureChanged: {
            if (visible && !account) close()
            if (visible && account && !modelsEdited) modelEditor.load(account.models[root.kind])
        }
        contentItem: Item {
            ColumnLayout {
                id: pluginBody
                anchors.fill: parent; spacing: 12
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: pluginEditor.isLocalAsr ? pluginEditor.account.name : I18n.t("编辑供应商")
                        color: Theme.ink
                        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
                    }
                    SettingsAction {
                        objectName: "closeGenerationPluginEditor"
                        glyph: "x"; hint: I18n.t("关闭"); quiet: true; Accessible.name: hint
                        onClicked: pluginEditor.close()
                    }
                }
                ScrollView {
                    id: pluginScroll
                    Layout.fillWidth: true; Layout.fillHeight: true
                    contentWidth: availableWidth; contentHeight: editContent.implicitHeight
                    implicitHeight: editContent.implicitHeight; clip: true
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    Column {
                        id: editContent
                        width: pluginScroll.availableWidth; spacing: 12
                        Loader {
                            width: parent.width
                            active: pluginEditor.visible && pluginEditor.isLocalAsr
                            visible: active
                            sourceComponent: SectionCard {
                                contentItem: ColumnLayout {
                                    spacing: 12
                                    Text {
                                        text: I18n.t("本地模型文件")
                                        color: Theme.ink; font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsBodySize(visible); font.weight: Font.DemiBold
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        ColumnLayout {
                                            spacing: 4
                                            Text {
                                                text: I18n.t("语音引擎"); color: Theme.ink
                                                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                                            }
                                            Text {
                                                objectName: "haidassEngineStatus"
                                                text: I18n.t(root.haidassAssets.engine ? "已导入" : "未导入")
                                                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        SettingsAction {
                                            id: engineAction
                                            objectName: "importHaidassEngine"
                                            text: I18n.t(root.haidassAssets.engine ? "更换引擎" : "导入引擎")
                                            Layout.preferredWidth: Math.max(implicitWidth, weightsAction.implicitWidth)
                                            enabled: !root.haidassAssets.importing
                                            onClicked: enginePicker.open()
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        ColumnLayout {
                                            spacing: 4
                                            Text {
                                                text: I18n.t("模型权重"); color: Theme.ink
                                                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                                            }
                                            Text {
                                                objectName: "haidassWeightsStatus"
                                                text: I18n.t(root.haidassAssets.weights ? "已导入" : "未导入")
                                                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        SettingsAction {
                                            id: weightsAction
                                            objectName: "importHaidassWeights"
                                            text: I18n.t(root.haidassAssets.weights ? "更换权重" : "导入权重")
                                            Layout.preferredWidth: Math.max(implicitWidth, engineAction.implicitWidth)
                                            enabled: !root.haidassAssets.importing
                                            onClicked: weightsPicker.open()
                                        }
                                    }
                                    Text {
                                        visible: !!root.haidassAssets.importing
                                        text: I18n.t("正在导入 Haidass 文件…")
                                        color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                                    }
                                }
                            }
                        }
                        Loader {
                            width: parent.width
                            active: pluginEditor.visible && !!pluginEditor.account
                            sourceComponent: ProviderPluginsSection {
                                onlyProviderId: pluginEditor.providerId
                            }
                        }
                        SectionCard {
                            width: parent.width
                            visible: !pluginEditor.isLocalAsr
                            GenerationModelsEditor {
                                id: modelEditor; width: parent.width
                                onEdited: pluginEditor.modelsEdited = true
                            }
                        }
                        SectionCard {
                            width: parent.width
                            visible: root.kind === "speech" && modelEditor.models.length > 0
                            SpeechVoicesEditor {
                                id: voicesEditor; width: parent.width
                                models: modelEditor.models
                                catalog: pluginEditor.account?.speechVoices || ({})
                            }
                        }
                        SectionCard {
                            width: parent.width
                            visible: root.kind === "image"
                            ImagePromptInstructionsField {
                                id: promptInstructions; width: parent.width
                                inputName: "imagePluginPromptInstructions"
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: !pluginEditor.isLocalAsr
                    Item { Layout.fillWidth: true }
                    SettingsAction { text: I18n.t("关闭"); quiet: true; onClicked: pluginEditor.close() }
                    SettingsAction {
                        objectName: "saveGenerationPluginModels"
                        text: I18n.t("保存"); primary: true
                        enabled: pluginEditor.modelsEdited || pluginEditor.instructionsEdited || Object.keys(voicesEditor.savedEdits).length > 0
                        onClicked: {
                            const settings = {models: modelEditor.models, speechVoiceLists: voicesEditor.savedEdits}
                            if (pluginEditor.instructionsEdited) settings.imagePromptInstructions = promptInstructions.text
                            const saved = pluginEditor.instructionsEdited && !pluginEditor.modelsEdited
                                ? backend.saveImagePromptInstructions(pluginEditor.providerId, promptInstructions.text)
                                : root.manager.saveGenerationModels(pluginEditor.providerId, root.kind, JSON.stringify(settings))
                            if (saved) {
                                pluginEditor.modelsEdited = false
                                voicesEditor.load()
                                promptInstructions.text = pluginEditor.account?.imagePromptInstructions || ""
                            }
                        }
                    }
                }
            }
        }
    }
}
