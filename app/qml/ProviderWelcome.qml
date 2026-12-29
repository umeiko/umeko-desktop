import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Shapes
import QtQuick.Dialogs
import "ProviderZip.js" as ProviderZip

Rectangle {
    id: root
    objectName: "providerWelcome"
    property string stage: "choose"
    property string pluginAccountId: ""
    property string importMessage: ""
    readonly property bool guiding: stage === "project" || stage === "chat"
    signal finished(bool focusChat)
    signal projectGuideStarted()
    signal chatGuideStarted()
    implicitHeight: body.implicitHeight
    radius: 22
    color: Theme.surface
    border.color: packageDrop.containsDrag ? Theme.accent : Theme.line

    Component.onCompleted: {
        pluginAccountId = backend.pendingWelcomeProviderId()
        if (pluginAccountId) goTo("plugin")
    }
    function goTo(step) {
        stage = step
        pageScroll.contentY = 0
        if (step === "project") projectGuideStarted()
        if (step === "chat") chatGuideStarted()
    }
    function importPackage(url) {
        const identifier = backend.providerPlugins.importChatZip(String(url), false)
        if (identifier) {
            pluginAccountId = identifier
            importMessage = ""
            goTo("plugin")
        } else {
            importMessage = ProviderZip.errorText(backend.providerPlugins.importError, text => I18n.t(text))
            Qt.callLater(scrollToImportError)
        }
    }
    function scrollToImportError() {
        pageScroll.contentY = Math.max(0, pageScroll.contentHeight - pageScroll.height)
    }

    Flickable {
        id: pageScroll
        anchors.fill: parent
        anchors.margins: 1
        clip: true
        contentWidth: width
        contentHeight: body.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { }

        ColumnLayout {
            id: body
            width: parent.width
            spacing: 0

            Rectangle {
                visible: root.stage === "choose"
                Layout.fillWidth: true
                implicitHeight: introduction.implicitHeight + 42
                topLeftRadius: root.radius - 1
                topRightRadius: root.radius - 1
                color: Theme.accentBg

                RowLayout {
                    id: introduction
                    anchors.fill: parent
                    anchors.leftMargin: 24
                    anchors.rightMargin: 24
                    anchors.topMargin: 21
                    anchors.bottomMargin: 21
                    spacing: 16

                    Rectangle {
                        implicitWidth: Theme.control(74)
                        implicitHeight: implicitWidth
                        radius: 18
                        color: Theme.surface
                        border.color: Qt.alpha(Theme.accent, 0.18)
                        AssistantAvatar {
                            objectName: "welcomeAssistantAvatar"
                            anchors.centerIn: parent
                            messageKey: "provider-welcome"
                            width: Theme.control(66)
                            height: width
                            sourceSize: Qt.size(160, 160)
                            smooth: true
                            asynchronous: true
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 5
                        Text {
                            Layout.fillWidth: true
                            text: I18n.t("欢迎使用 Umeko")
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(26)
                            font.weight: Font.DemiBold
                            wrapMode: Text.Wrap
                        }
                        Text {
                            Layout.fillWidth: true
                            text: I18n.t("添加一个供应商，即可选择模型开始聊天。")
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(13)
                            wrapMode: Text.Wrap
                        }
                    }
                    SkipButton {
                        objectName: "dismissProviderWelcome"
                        Layout.alignment: Qt.AlignTop
                        onClicked: root.finished(false)
                    }
                }
            }

            ColumnLayout {
                visible: root.stage === "choose"
                Layout.fillWidth: true
                Layout.margins: 22
                spacing: 12
                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= Theme.control(450) ? 2 : 1
                    columnSpacing: 12
                    rowSpacing: 8
                    uniformCellWidths: true
                    SetupOption {
                        objectName: "welcomeCommonProvider"
                        glyph: "server"
                        text: I18n.t("添加常见供应商")
                        detail: I18n.t("选择预设并填写 API Key")
                        featured: true
                        onClicked: root.goTo("common")
                    }
                    SetupOption {
                        objectName: "welcomeCustomProvider"
                        glyph: "sliders"
                        text: I18n.t("添加自定义供应商")
                        detail: I18n.t("填写接口地址和模型")
                        onClicked: root.goTo("custom")
                    }
                }

                ItemDelegate {
                    id: zip
                    objectName: "welcomeProviderZip"
                    Layout.fillWidth: true
                    padding: 12
                    hoverEnabled: true
                    text: packageDrop.containsDrag ? I18n.t("松开鼠标，导入供应商") : I18n.t("将供应商 ZIP 拖到这里")
                    Accessible.description: I18n.t("导入后在这里登录")
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    onClicked: {
                        if (root.pluginAccountId) root.goTo("plugin")
                        else packagePicker.open()
                    }
                    background: Rectangle {
                        radius: 12
                        color: zip.hovered || packageDrop.containsDrag ? Theme.accentBg : Theme.bg
                        Shape {
                            anchors.fill: parent
                            ShapePath {
                                strokeWidth: 1
                                strokeColor: zip.hovered || zip.visualFocus || packageDrop.containsDrag
                                             ? Theme.accent : Qt.alpha(Theme.muted, 0.55)
                                fillColor: "transparent"
                                strokeStyle: ShapePath.DashLine
                                dashPattern: [4, 4]
                                startX: 0.5; startY: 0.5
                                PathRectangle { width: zip.width - 1; height: zip.height - 1; radius: 11 }
                            }
                        }
                    }
                    contentItem: RowLayout {
                        spacing: 10
                        Glyph { name: "folder-code"; width: Theme.icon(22); height: width; color: Theme.accent }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 3
                            Text {
                                Layout.fillWidth: true
                                text: zip.text
                                color: Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                font.weight: Font.DemiBold
                                wrapMode: Text.Wrap
                            }
                            Text {
                                Layout.fillWidth: true
                                text: zip.Accessible.description
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(11)
                                wrapMode: Text.Wrap
                            }
                        }
                        Text {
                            visible: zip.width >= Theme.control(400)
                            text: I18n.t("选择文件")
                            color: Theme.accent
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                            font.weight: Font.DemiBold
                        }
                        Glyph { name: "chevron-right"; width: Theme.icon(16); height: width; color: Theme.accent }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("请仅导入可信来源的插件。")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(11)
                    wrapMode: Text.Wrap
                }
                Text {
                    objectName: "welcomeImportError"
                    visible: root.importMessage.length > 0
                    Layout.fillWidth: true
                    text: root.importMessage
                    textFormat: Text.PlainText
                    color: Theme.danger
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                }
            }

            ColumnLayout {
                visible: root.stage !== "choose"
                Layout.fillWidth: true
                Layout.margins: 20
                spacing: 14
                RowLayout {
                    Layout.fillWidth: true
                    ActionButton {
                        objectName: "welcomeBack"
                        visible: root.stage !== "project"
                        glyph: "arrow-left"
                        hint: I18n.t("返回")
                        Accessible.name: hint
                        quiet: true
                        onClicked: {
                            if (root.stage === "common") stepLoader.item.back()
                            else root.goTo(root.stage === "chat" ? "project" : "choose")
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: (root.stage === "chat" ? "3 / 3" : root.stage === "project" ? "2 / 3" : "1 / 3")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                    }
                    SkipButton {
                        visible: !root.guiding
                        onClicked: root.finished(false)
                    }
                }
                Loader {
                    id: stepLoader
                    Layout.fillWidth: true
                    active: root.stage !== "choose"
                    sourceComponent: root.stage === "common" ? commonForm
                        : root.stage === "custom" ? customForm
                        : root.stage === "plugin" ? pluginForm : guide
                }
            }
        }
    }

    Component {
        id: commonForm
        Loader {
            id: common
            function back() { item.back() }
            Component.onCompleted: setSource("CommonProviderForm.qml", { showClose: false, showBack: false })
            Connections {
                target: common.item
                function onReturnToTop() { pageScroll.contentY = 0 }
                function onCancelled() { root.goTo("choose") }
                function onAdded() { root.goTo("project") }
            }
        }
    }
    Component {
        id: customForm
        ColumnLayout {
            spacing: 14
            Text {
                Layout.fillWidth: true
                text: I18n.t("添加自定义供应商")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(19)
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
            Loader {
                id: apiFields
                Layout.fillWidth: true
                Component.onCompleted: setSource("ApiProviderFields.qml", { compact: true })
                onLoaded: { item.load(null); item.focusName() }
            }
            ActionButton {
                objectName: "welcomeSaveProvider"
                Layout.alignment: Qt.AlignRight
                text: I18n.t("保存供应商")
                primary: true
                onClicked: if (apiFields.item.save()) root.goTo("project")
            }
        }
    }
    Component {
        id: pluginForm
        ColumnLayout {
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("登录供应商插件")
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(19)
                    font.weight: Font.DemiBold
                    wrapMode: Text.Wrap
                }
                Text {
                    Layout.fillWidth: true
                    text: I18n.t("填写插件需要的凭据，登录并加载模型。")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                }
            }
            Loader {
                id: account
                Layout.fillWidth: true
                Component.onCompleted: setSource("ProviderPluginsSection.qml", {
                    onlyProviderId: Qt.binding(() => root.pluginAccountId), setupMode: true
                })
            }
            ActionButton {
                objectName: "welcomePluginNext"
                Layout.alignment: Qt.AlignRight
                text: I18n.t("下一步")
                primary: true
                enabled: !!account.item?.accountReady
                onClicked: root.goTo("project")
            }
        }
    }
    Component {
        id: guide
        ColumnLayout {
            objectName: root.stage === "chat" ? "welcomeChatGuide" : "welcomeProjectGuide"
            spacing: 9
            RowLayout {
                Layout.fillWidth: true
                spacing: 9
                Glyph {
                    visible: root.stage === "project"
                    name: "folder"
                    width: Theme.icon(23); height: width
                    color: Theme.accent
                }
                AssistantAvatar {
                    visible: root.stage === "chat"
                    messageKey: "provider-welcome"
                    width: Theme.icon(37); height: width
                    asynchronous: true
                }
                Text {
                    Layout.fillWidth: true
                    text: root.stage === "chat" ? I18n.t("和 Umeko 打个招呼") : I18n.t("打开你的第一个项目")
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(19)
                    font.weight: Font.DemiBold
                    wrapMode: Text.Wrap
                }
            }
            Text {
                Layout.fillWidth: true
                text: root.stage === "chat"
                    ? I18n.t("在聊天框里试着输入「你好，Umeko！」，发出你的第一条消息。")
                    : I18n.t("把一个文件夹拖进左侧项目树，就可以在这个目录下聊天和工作。")
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13)
                wrapMode: Text.Wrap
            }
            ActionButton {
                objectName: root.stage === "chat" ? "welcomeStartChat" : "welcomeProjectNext"
                Layout.alignment: Qt.AlignRight
                text: root.stage === "chat" ? I18n.t("开始聊天") : I18n.t("下一步")
                primary: true
                onClicked: {
                    if (root.stage === "chat") root.finished(true)
                    else root.goTo("chat")
                }
            }
        }
    }
    FileDialog {
        id: packagePicker
        objectName: "welcomeProviderZipPicker"
        title: I18n.t("导入供应商 ZIP")
        nameFilters: ["Provider packages (*.zip)"]
        onAccepted: root.importPackage(selectedFile)
    }
    DropArea {
        id: packageDrop
        objectName: "welcomeProviderDropArea"
        anchors.fill: parent
        enabled: root.stage === "choose"
        onEntered: drag => { drag.accepted = drag.hasUrls && ProviderZip.accepts(drag.urls) }
        onDropped: drop => {
            if (!drop.hasUrls || !ProviderZip.accepts(drop.urls)) { drop.accepted = false; return }
            drop.acceptProposedAction()
            root.importPackage(drop.urls[0])
        }
    }

    component SkipButton: ActionButton {
        id: skip
        text: I18n.t("跳过")
        textColor: Theme.muted
        implicitHeight: Theme.control(30)
        background: Rectangle {
            radius: height / 2
            color: Qt.alpha(Theme.ink, skip.hovered || skip.visualFocus ? 0.14 : 0.07)
            border.color: skip.visualFocus ? Theme.muted : "transparent"
        }
    }

    component SetupOption: ItemDelegate {
        id: option
        required property string glyph
        required property string detail
        property bool featured: false
        Layout.fillWidth: true
        Layout.fillHeight: true
        padding: 14
        hoverEnabled: true
        Accessible.description: detail
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            radius: 12
            color: option.hovered || option.visualFocus ? Theme.hover : option.featured ? Theme.accentBg : Theme.surface
            border.color: option.visualFocus || option.hovered ? Theme.accent
                          : option.featured ? Qt.alpha(Theme.accent, 0.28) : Theme.line
        }
        contentItem: ColumnLayout {
            spacing: 7
            RowLayout {
                Layout.fillWidth: true
                Glyph { name: option.glyph; width: Theme.icon(21); height: width; color: Theme.accent }
                Item { Layout.fillWidth: true }
                Glyph { name: "arrow-right"; width: Theme.icon(16); height: width; color: option.featured ? Theme.accent : Theme.muted }
            }
            Text {
                Layout.fillWidth: true
                text: option.text
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14)
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: option.detail
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
                wrapMode: Text.Wrap
            }
        }
    }
}
