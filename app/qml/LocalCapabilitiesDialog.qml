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
    property string packageId: ""
    readonly property var packageNames: ({
        "quick-ocr": I18n.t("快速 OCR"),
        "complex-ocr": I18n.t("复杂 OCR"),
        "pdf-translate": I18n.t("PDF 翻译"),
        "presentation-video": I18n.t("演示视频"),
        "html-slides": I18n.t("HTML 演示文稿"),
        "html-preview": I18n.t("内嵌网页预览"),
        "speech-input": "Haidass ASR",
        "speech-output": "Umeko Local TTS",
        "image-q8": I18n.t("Haidass 生图 0.2.0 · 轻量版"),
        "image-bf16": I18n.t("Haidass 生图 0.2.0 · BF16")
    })
    readonly property var packages: {
        const groups = new Map()
        for (const asset of manager.displayAssets) {
            if (asset.id === "html-webview" && asset.state === "unsupported")
                continue
            if (!groups.has(asset.capability))
                groups.set(asset.capability, { id: asset.capability, required: [], extras: [] })
            const group = groups.get(asset.capability)
            const components = asset.optional ? group.extras : group.required
            components.push(asset)
        }
        return Array.from(groups.values())
    }
    readonly property var currentPackage: packages.find(group => group.id === packageId)
    readonly property var currentProvider: manager.providerRows.find(provider => provider.id === packageId)
    readonly property var components: currentPackage ? currentPackage.required.concat(currentPackage.extras) : []

    onOpened: if (manager.rows.length === 0) manager.refresh()
    onClosed: packageId = ""
    onPackageIdChanged: Qt.callLater(listing.positionViewAtBeginning)

    function ready(asset) { return asset.state === "installed" || asset.state === "bundled" }

    function downloadPending(id) {
        const downloads = manager.downloads
        return downloads.active === id || downloads.deploying === id || downloads.queued.includes(id) || downloads.waiting.includes(id)
    }

    function transferLabel(transfer, details) {
        const state = transfer.state
        const route = transfer.route === "direct" ? I18n.t("直连") : I18n.t("系统代理")
        const label = state === "switching-route" ? I18n.t("正在切换到%1…").replace("%1", route) : I18n.t(({
            queued: "排队中", preparing: "正在准备下载…", connecting: "正在连接…",
            downloading: "下载中", retrying: "正在重新连接…", checking: "正在校验 SHA-256…",
            installing: "正在解压安装…", assembling: "正在合并 BF16 模型…",
            "waiting-idle": "等待当前任务结束后部署", deploying: "正在部署…",
            interrupted: "下载中断", failed: "下载失败", done: "已安装"
        })[state] || "")
        if (!details || !transfer.total || state === "done" || (state === "queued" && !transfer.bytes)) return label
        const percent = Math.min(100, Math.floor(100 * (transfer.bytes || 0) / transfer.total))
        const rate = transfer.rate || 0
        const speed = rate >= 1000000 ? (rate / 1000000).toFixed(1) + " MB/s"
            : rate >= 1000 ? Math.round(rate / 1000) + " KB/s" : rate + " B/s"
        return label + "  ·  " + percent + "%" + (state === "downloading" ? "  ·  " + speed : "")
    }

    function packageTransfer(group) {
        if (!group?.required) return null
        const downloads = manager.downloads
        const includes = id => id === group.id || group.required.some(asset => asset.id === id)
            || group.extras.some(asset => asset.id === id)
        if (includes(downloads.deploying)) return { state: "deploying" }
        if (downloads.waiting.some(includes)) return { state: "waiting-idle" }
        if (includes(downloads.active)) {
            const running = Object.values(downloads.progress).find(item => item.state !== "queued" && item.state !== "done")
            return running || { state: "preparing" }
        }
        if (downloads.queued.some(includes)) return { state: "queued" }
        if (group.required.concat(group.extras).some(asset => asset.partialBytes > 0)) return { state: "interrupted" }
        if (Object.keys(downloads.failed).some(includes)) return { state: "failed" }
        return null
    }

    function componentTransfer(asset) {
        const downloads = manager.downloads
        if (downloads.progress[asset.id]) return downloads.progress[asset.id]
        if (ready(asset) || !asset.source) return null
        let state = ""
        if (downloads.active === asset.id) state = "preparing"
        else if (downloads.queued.includes(asset.id) || (!asset.optional &&
                (downloads.active === asset.capability || downloads.queued.includes(asset.capability))))
            state = "queued"
        else if (asset.partialBytes > 0) state = "interrupted"
        else if (downloads.failed[asset.id]) state = "failed"
        return state ? { state: state, bytes: asset.partialBytes || 0, total: asset.source.bytes } : null
    }

    function packageStatus(group) {
        if (!group?.required) return ""
        const transfer = packageTransfer(group)
        if (transfer) return transferLabel(transfer, false)
        if (group.required.some(asset => asset.state === "unsupported")) return I18n.t("当前平台不支持")
        if (group.required.every(root.ready)) return I18n.t("就绪")
        if (group.required.every(asset => root.ready(asset) || !!asset.legacyPaths)) return I18n.t("发现旧版文件")
        return I18n.t("缺少必需组件")
    }

    function statusLabel(state) {
        return I18n.t(({
            installed: "已安装", enabled: "已启用", missing: "未安装", incomplete: "需要修复",
            unsupported: "当前平台不支持", bundled: "随应用提供", legacy: "旧版供应商", upgrade: "可升级"
        })[state] || "未安装")
    }

    function assetSubtitle(asset) {
        const kind = I18n.t(asset.kind === "engines" ? "引擎" : "权重")
        const bytes = asset.source?.bytes || 0
        if (!bytes) return kind
        const size = bytes >= 1000000000 ? (bytes / 1000000000).toFixed(2) + " GB"
            : bytes < 1000000 ? Math.ceil(bytes / 1000) + " KB" : Math.round(bytes / 1000000) + " MB"
        return kind + "  ·  " + size
    }

    FolderDialog {
        id: folderDialog
        title: I18n.t("选择本地能力目录")
        onAccepted: root.manager.chooseRoot(selectedFolder.toString())
    }

    PidPopup {
        id: confirmRemoval
        objectName: "confirmLocalAssetRemoval"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(480, parent.width - 32)
        height: removalContent.implicitHeight + padding * 2
        property var asset: null
        property string assetRoot: ""

        contentItem: ColumnLayout {
            id: removalContent
            spacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t("删除本地组件？")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(15)
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: confirmRemoval.asset ? confirmRemoval.asset.names[backend.language === "en" ? 1 : 0] : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(13)
            }
            Text {
                Layout.fillWidth: true
                text: I18n.t("将删除此组件在资产库中的安装文件。使用该组件的能力可能需要重新下载。")
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); quiet: true; onClicked: confirmRemoval.close() }
                ActionButton {
                    objectName: "confirmDeleteLocalAsset"
                    text: I18n.t("删除")
                    destructive: true
                    enabled: !root.manager.busy && confirmRemoval.assetRoot === root.manager.root
                    onClicked: {
                        root.manager.perform("remove", confirmRemoval.asset.id, "")
                        confirmRemoval.close()
                    }
                }
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            ActionButton {
                objectName: "backLocalCapabilityPackages"
                visible: root.packageId !== ""
                glyph: "arrow-left"
                hint: I18n.t("返回能力包")
                quiet: true
                onClicked: root.packageId = ""
            }
            Text {
                Layout.fillWidth: true
                text: root.packageId ? root.packageNames[root.packageId] || root.packageId : I18n.t("本地能力管理")
                color: Theme.ink
                elide: Text.ElideRight
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(17)
                font.weight: Font.DemiBold
            }
            ActionButton {
                glyph: "refresh"
                hint: I18n.t("刷新")
                quiet: true
                enabled: !root.manager.busy
                onClicked: root.manager.refresh()
            }
            ActionButton { glyph: "x"; hint: I18n.t("关闭"); quiet: true; onClicked: root.close() }
        }
        ColumnLayout {
            visible: root.packageId === ""
            Layout.fillWidth: true
            spacing: 6
            Text {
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
        }
        RowLayout {
            visible: !!root.currentPackage
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: !root.currentPackage ? "" : root.currentProvider
                    ? root.packageStatus(root.currentPackage) + "  ·  " + root.statusLabel(root.currentProvider.state)
                    : root.packageStatus(root.currentPackage)
                color: Theme.muted
                elide: Text.ElideRight
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
            }
            ActionButton {
                objectName: "downloadLocalCapabilityPackage"
                text: I18n.t(root.currentPackage?.required.some(asset => asset.partialBytes > 0) ? "继续下载" : "下载必需组件")
                visible: !!root.currentPackage
                    && root.currentPackage.required.some(asset => !!asset.source && !root.ready(asset))
                    && !root.currentPackage.required.some(asset => asset.state === "unsupported")
                enabled: !root.downloadPending(root.packageId)
                onClicked: root.manager.perform("download", root.packageId, "")
            }
            ActionButton {
                objectName: "installLocalCapabilityProvider"
                text: I18n.t(root.currentProvider?.state === "upgrade" ? "升级供应商"
                    : root.currentProvider?.removable ? "启用" : "安装供应商")
                visible: !!root.currentProvider?.available
                         && root.currentProvider.state !== "enabled" && root.currentProvider.state !== "legacy"
                enabled: !root.downloadPending(root.packageId)
                onClicked: root.manager.perform("installProvider", root.packageId, "")
            }
            ActionButton {
                objectName: "uninstallLocalCapabilityProvider"
                text: I18n.t("卸载供应商")
                visible: !!root.currentProvider?.removable
                enabled: !root.manager.busy
                onClicked: root.manager.perform("uninstallProvider", root.packageId, "")
            }
        }
        ListView {
            id: listing
            objectName: "localCapabilityAssets"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 8
            model: root.packageId ? root.components : root.packages
            delegate: root.packageId ? componentRow : packageRow
            ScrollBar.vertical: ScrollBar { }
        }
        Text {
            Layout.fillWidth: true
            visible: root.manager.error.length > 0 || (root.manager.busy && !root.manager.downloads.active)
            text: I18n.t(root.manager.error || "正在处理本地资产…")
            color: Theme.muted
            wrapMode: Text.WrapAnywhere
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(12)
        }
    }

    Component {
        id: packageRow
        ItemDelegate {
            id: entry
            required property var modelData
            objectName: "localCapabilityPackage_" + modelData.id
            width: listing.width - 12
            padding: 12
            hoverEnabled: true
            text: root.packageNames[modelData.id] || modelData.id
            Accessible.name: text
            onClicked: root.packageId = modelData.id
            background: Rectangle {
                radius: 8
                color: entry.hovered || entry.visualFocus ? Theme.hover : Theme.surface
                border.color: Theme.line
            }
            contentItem: RowLayout {
                Text {
                    Layout.fillWidth: true
                    text: entry.text
                    color: Theme.ink
                    elide: Text.ElideRight
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(14)
                    font.weight: Font.DemiBold
                }
                Text {
                    objectName: "localCapabilityStatus_" + entry.modelData.id
                    text: root.packageStatus(entry.modelData)
                    color: root.packageTransfer(entry.modelData) ? Theme.accent : Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                }
                Glyph {
                    name: "chevron-right"
                    color: Theme.muted
                    Layout.preferredWidth: Theme.icon(14)
                    Layout.preferredHeight: width
                }
            }
        }
    }

    Component {
        id: componentRow
        ColumnLayout {
            id: componentEntry
            required property var modelData
            required property int index
            width: listing.width - 12
            spacing: 8
            Text {
                visible: componentEntry.index === 0 || (componentEntry.index === root.currentPackage?.required.length
                    && componentEntry.modelData.optional)
                text: I18n.t(componentEntry.modelData.optional ? "可选音色" : "必需组件")
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
                font.weight: Font.DemiBold
            }
            SectionCard {
                id: row
                readonly property var asset: componentEntry.modelData
                readonly property bool ready: asset.state === "installed"
                readonly property bool providerSupported: asset.optional && !!root.currentProvider?.available
                                                           && root.currentProvider.state !== "legacy"
                readonly property bool active: root.manager.busy && root.manager.activeAsset === asset.id
                readonly property var transfer: root.componentTransfer(asset)
                readonly property real fraction: transfer?.total && transfer.state !== "done"
                    ? Math.min(1, (transfer.bytes || 0) / transfer.total) : 0
                Layout.fillWidth: true
                padding: 12
                background: Rectangle {
                    radius: 12
                    color: Theme.surface
                    border.color: Theme.line
                    Rectangle {
                        objectName: "assetDownloadFill_" + row.asset.id
                        x: 1; y: 1
                        width: (parent.width - 2) * row.fraction
                        height: parent.height - 2
                        color: Theme.accentBg
                        radius: 11
                        topRightRadius: row.fraction >= 1 ? radius : 0
                        bottomRightRadius: topRightRadius
                        Behavior on width { NumberAnimation { duration: 180 } }
                    }
                }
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
                            text: (!row.ready && !!row.asset.legacyPaths ? I18n.t("可下载版本") + " " : "") + "v" + row.asset.version
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                        Text {
                            objectName: "localComponentStatus_" + row.asset.id
                            text: row.transfer ? root.transferLabel(row.transfer, true)
                                  : row.active ? I18n.t("处理中…")
                                  : !row.ready && !!row.asset.legacyPaths ? I18n.t("发现旧版文件")
                                  : root.statusLabel(row.asset.state)
                            color: row.ready || row.transfer ? Theme.accent : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                        ActionButton {
                            objectName: "openAssetDownload_" + row.asset.id
                            visible: !!row.asset.source?.url
                            glyph: "external-link"
                            hint: I18n.t("打开下载链接")
                            Accessible.name: hint
                            quiet: true
                            Layout.preferredWidth: Theme.control(28)
                            Layout.preferredHeight: Theme.control(24)
                            onClicked: backend.openConversationUrl(row.asset.source.url)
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
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: row.asset.defaultVoice ? root.assetSubtitle(row.asset) + "  ·  " + I18n.t("默认音色")
                                : root.assetSubtitle(row.asset)
                            color: Theme.muted
                            elide: Text.ElideRight
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(11)
                        }
                        ActionButton {
                            objectName: "deployLocalWeight_" + row.asset.id
                            text: I18n.t(row.asset.deployed ? "已部署" : "部署")
                            visible: row.providerSupported && row.ready
                            enabled: !root.manager.busy && !row.asset.deployed
                            onClicked: root.manager.perform("deploy", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "downloadAsset_" + row.asset.id
                            text: I18n.t(row.asset.partialBytes > 0 ? "继续下载" : "下载")
                            visible: row.asset.optional && !!row.asset.source && !row.ready
                            enabled: !root.downloadPending(row.asset.id)
                            onClicked: root.manager.perform("download", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "migrateLocalAsset_" + row.asset.id
                            text: I18n.t("迁移")
                            hint: I18n.t("复制旧版文件到当前资产库")
                            visible: !!row.asset.legacyPaths && !!row.asset.source && !row.ready
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("migrate", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "openAssetDirectory_" + row.asset.id
                            text: I18n.t("打开所在路径")
                            visible: !!row.asset.directory || !!row.asset.legacyPaths || row.asset.state === "bundled"
                            onClicked: root.manager.openAssetDirectory(row.asset.id)
                        }
                        ActionButton {
                            text: I18n.t("校验")
                            visible: row.ready
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("verify", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "deleteLocalAsset_" + row.asset.id
                            text: I18n.t("删除")
                            destructive: true
                            visible: row.asset.removable === true
                            enabled: !root.manager.busy
                            onClicked: {
                                confirmRemoval.asset = row.asset
                                confirmRemoval.assetRoot = root.manager.root
                                confirmRemoval.open()
                            }
                        }
                    }
                }
            }
        }
    }
}
