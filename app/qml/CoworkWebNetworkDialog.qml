import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Popup {
    id: root
    objectName: "coworkWebNetworkDialog"
    required property var network
    parent: Overlay.overlay; anchors.centerIn: parent
    modal: true; focus: true; padding: 21
    width: Math.min(560, parent.width - 40)
    height: Math.min(720, parent.height - 46)
    background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.line }
    readonly property var modes: ["system", "custom", "direct"]
    readonly property var methods: ["auto", "basic", "ntlm", "negotiate"]
    readonly property var searches: ["auto", "web", "papers"]
    property bool saveFailed: false
    property bool conflict: false
    property string initial: ""
    function draft() {
        const custom = mode.currentIndex === 1
        return JSON.stringify({mode:modes[mode.currentIndex], proxy:custom ? address.text : "", caFile:caPath.text,
            proxyAuth:methods[auth.currentIndex], search:searches[search.currentIndex],
            tlsVersion:tlsVersion.currentIndex === 1 ? "1.2" : "auto",
            username:custom ? username.text : "", password:custom ? password.text : "",
            clearPassword:forget.checked, proxyDns:proxyDns.checked})
    }
    function loadSettings() {
        const value = network.settings
        mode.currentIndex = Math.max(0, modes.indexOf(value.mode))
        auth.currentIndex = Math.max(0, methods.indexOf(value.proxyAuth))
        tlsVersion.currentIndex = value.tlsVersion === "1.2" ? 1 : 0
        search.currentIndex = Math.max(0, searches.indexOf(value.search))
        address.text = value.proxy || ""
        caPath.text = value.caFile || ""
        username.text = value.username || ""
        password.text = ""
        forget.checked = false
        proxyDns.checked = value.proxyDns
        saveFailed = conflict = false
        initial = draft()
        probe.reset()
    }
    onAboutToShow: loadSettings()
    onClosed: { password.clear(); address.clear(); username.clear(); initial = "" }
    Connections {
        target: root.network
        function onPreferencesChanged() {
            if (!root.opened) return
            if (root.draft() === root.initial) root.loadSettings()
            else root.conflict = true
        }
    }

    FileDialog {
        id: certificate
        title: I18n.t("选择 CA 证书")
        nameFilters: [I18n.t("PEM 证书 (*.pem *.crt *.cer)"), I18n.t("所有文件 (*)")]
        onAccepted: caPath.text = String(selectedFile)
    }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true; text: I18n.t("联网工具设置")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsTitleSize(); font.weight: Font.DemiBold
            }
            SettingsAction { glyph: "x"; quiet: true; hint: I18n.t("关闭"); onClicked: root.close() }
        }
        ScrollView {
            id: scroll
            Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            onContentHeightChanged: {
                if (probe.requested && !root.network.testing)
                    contentItem.contentY = Math.max(0, contentHeight - availableHeight)
            }
            ColumnLayout {
                width: scroll.availableWidth - 8
                spacing: 9
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: I18n.t("主智能体、Cowork 和子智能体共用这些设置，保存后下次请求生效。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                GridLayout {
                    Layout.fillWidth: true; columns: 2; columnSpacing: 12; rowSpacing: 6
                    Text {
                        text: I18n.t("代理模式")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold
                    }
                    Text {
                        visible: auth.visible
                        text: I18n.t("代理认证")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold
                    }
                    SettingsPicker {
                        id: mode; objectName: "coworkWebProxyMode"
                        Layout.fillWidth: true; Layout.preferredWidth: 1
                        Layout.columnSpan: auth.visible ? 1 : 2
                        model: [I18n.t("跟随系统"), I18n.t("手动代理"), I18n.t("直连")]
                        Accessible.name: I18n.t("代理模式")
                    }
                    SettingsPicker {
                        id: auth; objectName: "coworkWebProxyAuth"
                        Layout.fillWidth: true; Layout.preferredWidth: 1; visible: mode.currentIndex !== 2
                        model: root.network.settings.windowsAuth ? [I18n.t("自动"), "Basic", "NTLM", "Negotiate"] : [I18n.t("自动"), "Basic"]
                        Accessible.name: I18n.t("代理认证")
                    }
                }
                Text {
                    visible: auth.visible
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: auth.currentIndex >= 2 ? I18n.t("默认使用当前 Windows 登录身份。仅对可信代理启用，也可在手动代理中指定域账号。")
                        : auth.currentIndex === 1 ? I18n.t("Basic 使用代理账号和密码。请仅对可信代理使用，建议使用 HTTPS 代理。")
                        : I18n.t("自动模式仅在有账号时发送凭据。手动代理可粘贴带账号密码的地址。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                ColumnLayout {
                    visible: mode.currentIndex === 1
                    Layout.fillWidth: true; spacing: 7
                    InputField {
                        id: address; objectName: "coworkWebProxyAddress"
                        Layout.fillWidth: true; maximumLength: 2048
                        placeholderText: "user:password@proxy.example.com:8080"
                        echoMode: text.includes("@") ? TextInput.Password : TextInput.Normal
                        onEditingFinished: {
                            if (!text.includes("@")) return
                            const parts = root.network.splitProxy(text)
                            if (!parts.proxy) return
                            text = parts.proxy
                            username.text = parts.username
                            password.text = parts.password
                            forget.checked = false
                        }
                        Accessible.name: I18n.t("代理地址")
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        InputField {
                            id: username; objectName: "coworkWebProxyUser"
                            Layout.fillWidth: true; maximumLength: 255
                            placeholderText: I18n.t("用户名（如 DOMAIN\\user）")
                        }
                        InputField {
                            id: password; objectName: "coworkWebProxyPassword"
                            Layout.fillWidth: true; maximumLength: 1024; echoMode: TextInput.Password
                            placeholderText: forget.visible && !forget.checked ? I18n.t("密码已存入系统凭据库") : I18n.t("代理密码（可选）")
                        }
                    }
                    CheckBox {
                        id: forget
                        font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                        visible: root.network.settings.hasPassword && address.text === root.network.settings.proxy
                            && username.text === root.network.settings.username
                        text: I18n.t("清除已保存的代理密码")
                        onToggled: if (checked) password.clear()
                    }
                }
                CheckBox {
                    id: proxyDns; objectName: "coworkWebProxyDns"
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                    Layout.fillWidth: true; visible: mode.currentIndex !== 2
                    text: I18n.t("通过代理解析 HTTPS 域名")
                }
                Text {
                    visible: proxyDns.visible && proxyDns.checked; Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: I18n.t("代理会收到 HTTPS 域名，并使用它自己的 DNS 解析。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: I18n.t("TLS 版本")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold
                    }
                    Item { Layout.fillWidth: true }
                    SettingsPicker {
                        id: tlsVersion; objectName: "coworkWebTlsVersion"
                        Layout.preferredWidth: 185
                        model: [I18n.t("自动协商"), I18n.t("仅 TLS 1.2")]
                        Accessible.name: I18n.t("TLS 版本")
                    }
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: I18n.t("仅在网关不兼容 TLS 1.3 时选用 TLS 1.2。证书校验始终开启。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                Text {
                    text: I18n.t("额外 CA 证书")
                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap
                    text: I18n.t("联网工具使用系统信任的证书，也可追加企业 PEM 证书。")
                    color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
                }
                RowLayout {
                    Layout.fillWidth: true
                    InputField {
                        id: caPath; objectName: "coworkWebCaPath"
                        Layout.fillWidth: true
                        placeholderText: I18n.t("PEM 证书路径（可选）")
                    }
                    SettingsAction { text: I18n.t("选择文件"); glyph: "folder"; onClicked: certificate.open() }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: I18n.t("默认搜索范围")
                        color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold
                    }
                    Item { Layout.fillWidth: true }
                    SettingsPicker {
                        id: search; objectName: "coworkWebSearch"
                        Layout.preferredWidth: 185
                        model: [I18n.t("自动"), I18n.t("网页"), I18n.t("论文")]
                        Accessible.name: I18n.t("默认搜索范围")
                    }
                }
                CoworkWebProbe {
                    id: probe
                    Layout.fillWidth: true; Layout.topMargin: 8
                    network: root.network
                    settingsJson: root.visible ? root.draft() : ""
                }
            }
        }
        RowLayout {
            visible: root.conflict
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: I18n.t("联网设置已更改。保存会覆盖新设置。")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
            }
            SettingsAction { text: I18n.t("重新加载"); onClicked: root.loadSettings() }
        }
        Text {
            visible: root.saveFailed; Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
            text: root.network.result.message || ""
            color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
        }
        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            SettingsAction { text: I18n.t("取消"); quiet: true; onClicked: root.close() }
            SettingsAction {
                objectName: "coworkWebSave"
                text: I18n.t("保存"); primary: true
                enabled: !root.network.testing
                onClicked: {
                    root.saveFailed = !root.network.save(root.draft())
                    if (!root.saveFailed) root.close()
                }
            }
        }
    }
}
