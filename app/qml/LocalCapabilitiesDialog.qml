import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "localCapabilitiesDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(820, parent.width - 32)
    height: Math.min(680, parent.height - 32)
    readonly property var manager: backend.localCapabilities
    property string pickingAsset: ""
    property string section: "engines"

    onOpened: if (manager.rows.length === 0) manager.refresh()

    function assetSubtitle(asset) {
        if (asset.state === "legacy") return asset.accountName || asset.id
        const bytes = asset.downloadBytes || asset.source?.bytes || 0
        if (!bytes) return asset.id
        const size = bytes >= 1000000000 ? (bytes / 1000000000).toFixed(2) + " GB" : Math.max(1, bytes / 1000000).toFixed(0) + " MB"
        return asset.id + "  ·  " + (bytes < 1000000 ? Math.ceil(bytes / 1000) + " KB" : size)
    }

    FolderDialog {
        id: folderDialog
        title: I18n.t("选择本地能力目录")
        onAccepted: root.manager.chooseRoot(selectedFolder.toString())
    }
    FileDialog {
        id: fileDialog
        title: I18n.t("从文件加载本地资产")
        fileMode: FileDialog.OpenFile
        onAccepted: root.manager.perform("import", root.pickingAsset, selectedFile.toString())
    }

    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: I18n.t("本地能力管理")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(17)
                font.weight: Font.DemiBold
            }
            ActionButton { glyph: "x"; hint: I18n.t("关闭"); quiet: true; onClicked: root.close() }
        }
        Text {
            Layout.fillWidth: true
            text: I18n.t("资产目录")
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
        RowLayout {
            Layout.fillWidth: true
            TextField {
                objectName: "localCapabilitiesRoot"
                Layout.fillWidth: true
                text: root.manager.root
                readOnly: true
                selectByMouse: true
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
                background: Rectangle { radius: 7; color: Theme.bg; border.color: Theme.line }
            }
            ActionButton {
                objectName: "chooseLocalCapabilitiesRoot"
                text: I18n.t("选择目录")
                enabled: !root.manager.busy
                onClicked: folderDialog.open()
            }
            ActionButton {
                text: I18n.t("恢复默认")
                quiet: true
                enabled: !root.manager.busy
                onClicked: root.manager.chooseRoot("")
            }
        }
        RowLayout {
            Layout.fillWidth: true
            ActionButton {
                text: I18n.t("引擎")
                primary: root.section === "engines"
                onClicked: root.section = "engines"
            }
            ActionButton {
                objectName: "localCapabilityWeightsTab"
                text: I18n.t("权重")
                primary: root.section === "weights"
                onClicked: root.section = "weights"
            }
            ActionButton {
                objectName: "localCapabilityProvidersTab"
                text: I18n.t("供应商")
                primary: root.section === "providers"
                onClicked: root.section = "providers"
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                text: I18n.t("刷新")
                enabled: !root.manager.busy
                onClicked: root.manager.refresh()
            }
        }
        ListView {
            id: assets
            objectName: "localCapabilityAssets"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 8
            model: root.section === "providers" ? root.manager.providerRows : root.manager.displayAssets.filter(asset =>
                asset.kind === root.section && (asset.id !== "html-webview" || asset.state !== "unsupported"))
            ScrollBar.vertical: ScrollBar { }
            delegate: SectionCard {
                id: row
                required property var modelData
                readonly property var asset: modelData
                readonly property bool provider: asset.kind === "providers"
                readonly property bool ready: asset.state === "installed" || asset.state === "enabled"
                readonly property bool providerSupported: asset.deployable === true && root.manager.providerRows.some(
                    entry => entry.id === asset.capability && entry.available && entry.state !== "legacy")
                readonly property bool active: root.manager.busy && root.manager.activeAsset === asset.id
                width: assets.width - 12
                contentItem: ColumnLayout {
                    spacing: 8
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: row.asset.names[backend.language === "en" ? 1 : 0]
                            elide: Text.ElideRight
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(14)
                            font.weight: Font.DemiBold
                        }
                        Text {
                            visible: !!row.asset.version
                            text: (!row.ready && !!row.asset.legacyPaths ? I18n.t("可下载版本") + " " : "")
                                  + "v" + row.asset.version
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                        Text {
                            text: row.active ? I18n.t("处理中…") : I18n.t(!row.ready && !!row.asset.legacyPaths
                                ? "发现旧版文件" : ({
                                installed: "已安装", enabled: "已启用", missing: "未安装", incomplete: "需要修复",
                                unsupported: "当前平台不支持", bundled: "随应用提供", legacy: "旧版供应商"
                            })[row.asset.state] || "未安装")
                            color: row.ready ? Theme.accent : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: root.assetSubtitle(row.asset)
                            color: Theme.muted
                            elide: Text.ElideRight
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(11)
                        }
                        ActionButton {
                            objectName: "installLocalProvider_" + row.asset.id
                            text: I18n.t(row.asset.removable ? "启用" : "安装")
                            visible: row.provider && row.asset.available === true
                                     && row.asset.state !== "enabled" && row.asset.state !== "legacy"
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("installProvider", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "uninstallLocalProvider_" + row.asset.id
                            text: I18n.t("卸载")
                            visible: row.provider && row.asset.removable === true
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("uninstallProvider", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "deployLocalWeight_" + row.asset.id
                            text: I18n.t(row.asset.deployed ? "已部署" : "部署")
                            visible: row.providerSupported
                            enabled: !root.manager.busy && !row.asset.deployed
                            onClicked: root.manager.perform("deploy", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "downloadAsset_" + row.asset.id
                            text: I18n.t("下载")
                            visible: row.asset.source !== undefined && !row.ready
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("download", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "importAsset_" + row.asset.id
                            text: I18n.t("从文件加载")
                            visible: row.asset.source !== undefined
                            enabled: !root.manager.busy
                            onClicked: { root.pickingAsset = row.asset.id; fileDialog.open() }
                        }
                        ActionButton {
                            text: I18n.t("校验")
                            visible: row.ready && !row.provider
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("verify", row.asset.id, "")
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: !!row.asset.legacyPaths
                        text: I18n.t("旧版路径") + " · " + Object.values(row.asset.legacyPaths || {}).join(" · ")
                        textFormat: Text.PlainText
                        color: Theme.muted
                        elide: Text.ElideMiddle
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(11)
                    }
                }
            }
        }
        Text {
            Layout.fillWidth: true
            visible: root.manager.busy || root.manager.error.length > 0
            text: root.manager.error || I18n.t("正在处理本地资产…")
            color: Theme.muted
            wrapMode: Text.WrapAnywhere
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
    }
}
