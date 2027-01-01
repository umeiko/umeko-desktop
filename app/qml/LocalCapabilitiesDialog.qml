import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "localCapabilitiesDialog"
    FileDialog {
        id: videoArchive
        property string assetId: ""
        nameFilters: ["ZIP (*.zip)"]
        onAccepted: root.manager.perform("import", assetId, selectedFile.toString())
    }
    FileDialog {
        id: dataFiles
        fileMode: FileDialog.OpenFiles
        nameFilters: ["ZIP (*.zip)", I18n.t("所有文件 (*)")]
        onAccepted: root.manager.importDataFiles(selectedFiles)
    }
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(Math.max(920, Theme.control(700)), parent.width - 64)
    height: Math.min(Math.max(706, Theme.control(560)), parent.height - 54)

    readonly property var manager: backend.localCapabilities
    property string packageId: ""
    readonly property var packageNames: ({
        "data-qa": I18n.t("数据库"),
        "quotemem": I18n.t("QuoteMem 长期记忆服务"),
        "quotemem-embedding": I18n.t("Haidass 本地向量"),
        "computer-use": "Umeko CUA · " + I18n.t("桌面控制"),
        "quick-ocr": I18n.t("快速 OCR"),
        "complex-ocr": I18n.t("复杂 OCR"),
        "pdf-translate": I18n.t("PDF 翻译"),
        "presentation-video": I18n.t("演示视频"),
        "html-slides": I18n.t("HTML 演示文稿"),
        "html-preview": I18n.t("内嵌网页预览"),
        "speech-irodori": I18n.t("Haidass Irodori-TTS v5（推荐）"),
        "speech-input": "Haidass ASR",
        "speech-output": "Umeko Local TTS · GPT-SoVITS",
        "speech-qwen3": "Haidass Qwen3-TTS",
        "speech-irodori-service": I18n.t("Irodori-TTS 外部服务"),
        "image-q8": I18n.t("Haidass 生图 0.2.0 · 轻量版"),
        "image-bf16": I18n.t("Haidass 生图 0.2.0 · BF16"),
        "remote-engine": I18n.t("远程工作区引擎")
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
        const data = groups.get("data-qa")
        if (data && (data.required.length !== 2 || data.required.some(item => item.state === "unsupported")))
            groups.delete("data-qa")
        // Keep supported Qwen3 installations discoverable alongside the recommended Irodori engine.
        // Only hide unused GPT-SoVITS and unsupported Qwen3 packages.
        if (groups.has("speech-irodori") && manager.providerRows.some(p => p.id === "speech-irodori" && p.available)) {
            const providerMap = new Map(manager.providerRows.map(p => [p.id, p]))
            for (const legacyId of ["speech-output", "speech-qwen3"]) {
                const legacyGroup = groups.get(legacyId)
                const prov = providerMap.get(legacyId)
                if (!legacyGroup || (legacyId === "speech-qwen3" && prov?.available)) continue
                const allAssets = legacyGroup.required.concat(legacyGroup.extras)
                const hasAssets = allAssets.some(a =>
                    a.state === "installed" || a.state === "bundled" || a.state === "incomplete"
                    || !!a.legacyPaths || (a.partialBytes || 0) > 0
                    || (a.previousInstalls && Object.keys(a.previousInstalls).length > 0))
                const hasAccount = !!prov && (prov.state === "enabled" || prov.state === "legacy" || prov.state === "upgrade" || prov.removable)
                const inFlight = !!packageTransfer(legacyGroup)
                if (!hasAssets && !hasAccount && !inFlight)
                    groups.delete(legacyId)
            }
        }
        const order = Object.keys(packageNames)
        return order.filter(id => groups.has(id)).map(id => groups.get(id))
            .concat(Array.from(groups.values()).filter(group => !order.includes(group.id)))
    }
    readonly property var upgrades: manager.availableUpdates
    readonly property var currentUpdates: upgrades[packageId] || ({})
    readonly property bool canUpdate: Object.keys(currentUpdates).length > 0
    readonly property bool checking: ["checkUpdates", "checkQuoteMem", "checkCuaUpdate"].includes(manager.activeOperation)
    readonly property bool checkedUpdates: packageId === "computer-use" ? !!manager.cuaLatest : manager.updatesChecked
    readonly property var currentPackage: packages.find(group => group.id === packageId)
    readonly property var currentProvider: manager.providerRows.find(provider => provider.id === packageId)
    readonly property var activity: visible ? manager.activity : ({ providers: {} })
    readonly property string providerActivity: activity.providers[packageId] || ""
    readonly property var providerBlocker: activity.operationBlockers?.uninstallProvider?.[packageId]
    readonly property string stopAccount: providerBlocker?.stopAccount || currentProvider?.providerId || ""
    readonly property bool canStop: !!providerBlocker?.canStop || providerActivity === "running" || providerActivity === "loaded"
    readonly property var rootBlocker: activity.operationBlockers?.setRoot
    readonly property var moveBlocker: activity.operationBlockers?.moveRoot
    readonly property var speakerHit: browser.speakerMatch(currentPackage)
    readonly property var components: {
        if (!currentPackage) return []
        const rows = currentPackage.required.concat(currentPackage.extras)
        // Bring the matching download into view even on small displays.
        const hit = speakerHit ? rows.findIndex(asset => asset.id === speakerHit.id) : -1
        if (hit > 0) rows.unshift(rows.splice(hit, 1)[0])
        return rows
    }
    readonly property var move: manager.migration
    readonly property bool moving: !!move.state && !["done", "incomplete", "failed"].includes(move.state)
    readonly property var activeGroup: packages.find(group => belongsTo(group, manager.activeAsset))
    function guard(op, id, changed = "") {
        const pending = transferReason(id)
        if (changed || pending) return {blocked: true, hint: changed || pending}
        const blocker = activity.operationBlockers?.[op]?.[id]
            || (op === "remove" ? activity.assetBlockers?.[id] : activity.packageBlockers?.[id])
        return {blocked: !!blocker?.blocked, hint: I18n.t(blocker?.message || "")}
    }

    function transferReason(id) {
        const downloads = manager.downloads
        const includes = key => key === id || key === packageId
            || (id === packageId && belongsTo(currentPackage, key))
        if (downloads.removing.some(includes)) return I18n.t("删除或卸载已排队，当前下载结束后执行。")
        if (move.state === "waiting") return I18n.t("已安排目录迁移，取消或完成迁移后可操作。")
        if (moving || manager.activeOperation === "moveRoot") return I18n.t("正在迁移资产，完成后可操作。")
        if (manager.activeOperation === "setRoot") return I18n.t("正在切换存储位置，请稍后操作。")
        if (downloads.queued.some(includes) || downloads.waiting.some(includes))
            return I18n.t("此能力包有下载排队，完成后可操作。")
        if (downloads.deploying && includes(downloads.deploying))
            return I18n.t("正在部署 %1 权重，完成后可操作。").replace("%1", packageNames[packageId] || id)
        if (downloads.active && includes(downloads.active) && manager.activeOperation !== "installProvider"
            && manager.activeOperation !== "deploy")
            return I18n.t("正在下载并安装 %1，完成后可操作。").replace("%1", packageNames[packageId] || id)
        if (!manager.busy || (downloads.active && !includes(downloads.active))) return ""
        const name = packageNames[activeGroup?.id] || manager.activeAsset
        const reason = ({
            checkUpdates: "正在检查…",
            update: "正在下载并安装 %1，完成后可操作。",
            refresh: "正在刷新资产列表，请稍后操作。",
            setRoot: "正在切换存储位置，请稍后操作。",
            download: "正在下载并安装 %1，完成后可操作。",
            installProvider: "正在安装或启用 %1 供应商，完成后可操作。",
            deploy: "正在部署 %1 权重，完成后可操作。",
            verify: "正在校验 %1，完成后可操作。",
            import: "正在导入 %1，完成后可操作。",
            migrate: "正在迁移 %1 的旧版文件，完成后可操作。",
            remove: "正在删除 %1 的组件，请稍后操作。",
            removeLegacy: "正在删除 %1 的旧版文件，请稍后操作。",
            uninstallProvider: "正在卸载 %1 供应商，请稍后操作。"
        })[manager.activeOperation] || "正在切换队列任务，请稍后操作。"
        return I18n.t(reason).replace("%1", name)
    }

    function activityLabel(state) {
        return I18n.t(({ running: "运行中", loaded: "已加载", stopping: "正在停用", managing: "登录或刷新中" })[state] || "")
    }

    component RemovalHint: Text {
        required property ActionButton button
        Layout.fillWidth: true
        visible: button.visible && text.length > 0
        text: button.hint
        textFormat: Text.PlainText
        horizontalAlignment: Text.AlignRight
        wrapMode: Text.Wrap
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize()
    }

    onOpened: if (manager.rows.length === 0) manager.refresh()
    onClosed: {
        packageId = ""
        search.clear()
        browser.select("all")
    }
    readonly property bool hasIrodoriService: packages.some(group => group.id === "speech-irodori-service")
    onHasIrodoriServiceChanged: {
        if (!hasIrodoriService && packageId === "speech-irodori-service")
            packageId = ""
    }
    function resolveIrodoriShortcut() {
        if (packageId !== "speech-irodori-service" || !manager.rows.length || hasIrodoriService)
            return false
        packageId = packages.some(group => group.id === "speech-irodori") ? "speech-irodori" : ""
        return true
    }
    onPackagesChanged: {
        // Let service removal clear the selection before resolving a pending shortcut.
        if (packageId === "speech-irodori-service")
            Qt.callLater(resolveIrodoriShortcut)
    }
    onPackageIdChanged: {
        if (resolveIrodoriShortcut()) return
        // A shortcut opened from settings returns to the matching section.
        if (packageId && !visible) browser.select(browser.sectionFor(packageId).id)
        if (packageId) Qt.callLater(listing.positionViewAtBeginning)
    }

    function ready(asset) { return asset.state === "installed" || asset.state === "bundled" }

    function belongsTo(group, id) {
        return !!group && !!id && (id === group.id || group.required.some(asset => asset.id === id)
            || group.extras.some(asset => asset.id === id))
    }

    function downloadPending(id) {
        const downloads = manager.downloads
        return moving || downloads.active === id || downloads.deploying === id || downloads.queued.includes(id)
            || downloads.waiting.includes(id) || downloads.removing.some(key => belongsTo(currentPackage, key))
    }

    function transferLabel(transfer, details) {
        const state = transfer.state
        const route = transfer.route === "direct" ? I18n.t("直连") : transfer.route === "configured-proxy" ? I18n.t("手动代理") : I18n.t("系统代理")
        const label = state === "switching-route" ? I18n.t("正在切换到%1…").replace("%1", route) : I18n.t(({
            queued: "排队中", removing: "等待删除或卸载", preparing: "正在准备下载…", connecting: "正在连接…",
            downloading: "下载中", retrying: "正在重新连接…", checking: "正在校验 SHA-256…",
            installing: "正在解压安装…", assembling: "正在合并 BF16 模型…",
            "waiting-idle": "等待当前任务结束后部署", deploying: "正在部署…",
            paused: "已暂停", interrupted: "下载中断", failed: "下载失败", done: "已安装"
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
        const includes = id => belongsTo(group, id)
        if (downloads.removing.some(includes)) return { state: "removing" }
        if (includes(downloads.deploying)) return { state: "deploying" }
        if (downloads.waiting.some(includes)) return { state: "waiting-idle" }
        if (includes(downloads.active)) {
            const running = Object.values(downloads.progress).find(item => item.state !== "queued" && item.state !== "done")
            return running || { state: "preparing" }
        }
        if (downloads.queued.some(includes)) return { state: "queued" }
        if (downloads.paused?.some(includes)) return { state: "paused" }
        if (group.required.concat(group.extras).some(asset => asset.partialBytes > 0)) return { state: "interrupted" }
        if (Object.keys(downloads.failed).some(includes)) return { state: "failed" }
        return null
    }

    function componentTransfer(asset) {
        const downloads = manager.downloads
        if (downloads.progress[asset.id]) return downloads.progress[asset.id]
        if (!asset.source || (ready(asset) && !currentUpdates[asset.id])) return null
        let state = ""
        if (downloads.active === asset.id) state = "preparing"
        else if (downloads.queued.includes(asset.id) || (!asset.optional &&
                (downloads.active === asset.capability || downloads.queued.includes(asset.capability))))
            state = "queued"
        else if (downloads.paused?.includes(asset.id) ||
                 (asset.partialBytes > 0 && downloads.paused?.includes(asset.capability))) state = "paused"
        else if (asset.partialBytes > 0) state = "interrupted"
        else if (downloads.failed[asset.id]) state = "failed"
        return state ? { state: state, bytes: asset.partialBytes || 0, total: asset.source.bytes } : null
    }

    function packageStatus(group) {
        if (!group?.required) return ""
        const transfer = packageTransfer(group)
        if (transfer) return transferLabel(transfer, false)
        if (upgrades[group.id]) return I18n.t("有更新")
        if (group.id === "remote-engine") {
            const installed = group.required.filter(root.ready).length
            if (installed === 0) return I18n.t("未安装")
            if (installed === group.required.length) return I18n.t("就绪")
            return I18n.t("已安装 %1/%2").arg(installed).arg(group.required.length)
        }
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

    function sizeLabel(bytes) {
        if (bytes < 1000000) return Math.ceil(bytes / 1000) + " KB"
        if (bytes >= 1000000000) return (bytes / 1000000000).toFixed(2) + " GB"
        return (bytes / 1000000).toFixed(bytes < 10000000 ? 2 : 0) + " MB"
    }

    function assetSubtitle(asset) {
        const kind = I18n.t(asset.id === "irodori-sakiko" ? "参考音色 · IROSPK" : asset.kind === "engines" ? "引擎" : "权重")
        const bytes = asset.installedBytes || asset.source?.bytes || 0
        return bytes ? kind + "  ·  " + sizeLabel(bytes) : kind
    }

    function updateSummary() {
        const items = Object.values(currentUpdates)
        const versions = items.map(item => "v" + item.current + " → v" + item.version)
            .filter((value, index, values) => values.indexOf(value) === index).join("  ·  ")
        const bytes = items.reduce((total, item) => total + (item.bytes || 0), 0)
        return bytes ? versions + "  ·  " + sizeLabel(bytes) : versions
    }

    FolderDialog {
        id: folderDialog
        property bool relocating: false
        title: I18n.t(relocating ? "选择迁移目标文件夹" : "选择本地能力目录")
        onAccepted: {
            if (relocating) {
                confirmMove.target = root.manager.migrationDestination(selectedFolder.toString())
                if (confirmMove.target) confirmMove.open()
            } else {
                root.manager.chooseRoot(selectedFolder.toString())
            }
        }
    }

    PidPopup {
        id: confirmMove
        objectName: "confirmLocalLibraryMove"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(520, parent.width - 32)
        height: moveContent.implicitHeight + padding * 2
        property string target: ""
        readonly property var providers: Object.keys(root.activity.providers).filter(key => !!root.activity.providers[key])
        readonly property bool running: providers.some(key => root.activity.providers[key] === "running")
        readonly property bool loaded: providers.some(key => root.activity.providers[key] === "loaded")

        contentItem: ColumnLayout {
            id: moveContent
            spacing: 12
            Text {
                text: I18n.t(confirmMove.running || confirmMove.loaded ? "停用本地能力并迁移？" : "迁移本地能力？")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
                font.weight: Font.DemiBold
            }
            Repeater {
                model: [root.manager.root, confirmMove.target]
                delegate: ColumnLayout {
                    required property string modelData
                    required property int index
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        text: I18n.t(index === 0 ? "当前位置" : "新位置")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize()
                    }
                    Text {
                        Layout.fillWidth: true
                        text: modelData
                        textFormat: Text.PlainText
                        wrapMode: Text.WrapAnywhere
                        maximumLineCount: 3
                        elide: Text.ElideRight
                        color: Theme.ink
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize()
                    }
                }
            }
            SectionCard {
                visible: confirmMove.providers.length > 0
                Layout.fillWidth: true
                padding: 12
                contentItem: ColumnLayout {
                    spacing: 6
                    Repeater {
                        model: confirmMove.providers
                        delegate: RowLayout {
                            required property string modelData
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: root.packageNames[modelData] || modelData
                                color: Theme.ink
                                elide: Text.ElideRight
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsBodySize()
                            }
                            Text {
                                objectName: "moveActivity_" + modelData
                                text: root.activityLabel(root.activity.providers[modelData])
                                color: root.activity.providers[modelData] === "running" ? Theme.accent : Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsMetaSize()
                            }
                        }
                    }
                }
            }
            Text {
                objectName: "moveInterruptionNotice"
                Layout.fillWidth: true
                visible: confirmMove.running
                text: I18n.t("立即停用会中断上方正在运行的调用，未完成的结果可能丢失。也可以等待调用结束。")
                color: Theme.danger
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
            Text {
                Layout.fillWidth: true
                text: (root.moveBlocker?.blocked || root.manager.busy ? I18n.t("当前还有任务或下载，结束后自动迁移。") + " " : "")
                    + (confirmMove.running || confirmMove.loaded ? I18n.t("迁移时临时释放已加载的供应商，保留设置，下次调用时自动加载。") + " " : "")
                    + I18n.t("复制并校验引擎、权重和未完成的下载后，自动切换目录并清理原文件。")
                color: Theme.muted
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); quiet: true; onClicked: confirmMove.close() }
                ActionButton {
                    objectName: "waitLocalLibraryMove"
                    visible: confirmMove.running
                    text: I18n.t("空闲后迁移")
                    onClicked: {
                        root.manager.moveRoot(confirmMove.target, false)
                        confirmMove.close()
                    }
                }
                ActionButton {
                    objectName: "startLocalLibraryMove"
                    text: I18n.t(confirmMove.running || confirmMove.loaded ? "停用并迁移" : "开始迁移")
                    primary: true
                    onClicked: {
                        root.manager.moveRoot(confirmMove.target, confirmMove.running)
                        confirmMove.close()
                    }
                }
            }
        }
    }

    PidPopup {
        id: confirmProvider
        objectName: "confirmLocalProviderAction"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(460, parent.width - 32)
        height: providerContent.implicitHeight + padding * 2
        property string account: ""
        property string version: ""
        property string target: ""
        property string folder: ""
        property bool stopping: false
        function show(stop) {
            stopping = stop
            account = stop ? root.stopAccount : root.currentProvider.providerId
            version = root.currentProvider.version
            target = root.packageId
            folder = root.manager.root
            open()
        }
        contentItem: ColumnLayout {
            id: providerContent
            spacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t(confirmProvider.stopping ? "停止 %1 的占用？" : "卸载 %1 供应商？")
                    .replace("%1", root.packageNames[root.packageId] || "")
                color: Theme.ink
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                visible: confirmProvider.stopping && (root.providerBlocker?.canStop || root.providerActivity === "running")
                text: I18n.t("此能力正在运行。停止会中断当前调用，未完成的结果可能丢失。")
                color: Theme.danger
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
            }
            Text {
                Layout.fillWidth: true
                text: confirmProvider.stopping
                    ? I18n.t("将释放已加载的资源。账号、设置和已下载的文件都会保留，下次调用时自动加载。")
                    : I18n.t("将移除本地供应商账号并关闭关联功能。已下载的引擎和权重会保留。")
                color: Theme.muted
                wrapMode: Text.Wrap
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); quiet: true; onClicked: confirmProvider.close() }
                ActionButton {
                    id: confirmAction
                    objectName: "confirmLocalProviderButton"
                    text: I18n.t(confirmProvider.stopping ? "停止能力占用" : "卸载供应商")
                    destructive: !confirmProvider.stopping
                    primary: confirmProvider.stopping
                    hint: {
                        if (confirmProvider.folder !== root.manager.root)
                            return I18n.t("存储位置已改变，请取消并重新选择组件。")
                        if (confirmProvider.account !== (confirmProvider.stopping ? root.stopAccount : root.currentProvider?.providerId)
                                || confirmProvider.target !== root.packageId || confirmProvider.version !== root.currentProvider?.version)
                            return I18n.t("供应商已变更，请重新选择")
                        if (confirmProvider.stopping)
                            return root.canStop ? "" : I18n.t("此能力当前无需停止。")
                        return root.guard("uninstallProvider", root.packageId).hint
                    }
                    enabled: !hint
                    Accessible.description: hint
                    onClicked: {
                        if (confirmProvider.stopping)
                            root.manager.stopCapability(root.packageId, confirmProvider.account)
                        else
                            root.manager.perform("uninstallProvider", root.packageId, "")
                        confirmProvider.close()
                    }
                }
            }
            RemovalHint { button: confirmAction; objectName: "confirmProviderReason" }
        }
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
        property string account: ""
        readonly property var current: root.components.find(item => item.id === asset?.id)
        readonly property string changedReason: assetRoot !== root.manager.root
            ? I18n.t("存储位置已改变，请取消并重新选择组件。")
            : account !== (root.currentProvider?.providerId || "") ? I18n.t("供应商已变更，请重新选择")
            : !current || current.version !== asset?.version || current.installedVersion !== asset?.installedVersion
                || current.directory !== asset?.directory || current.state !== asset?.state
                || current.removable !== asset?.removable || (legacyOnly && JSON.stringify(current.legacyPaths) !== JSON.stringify(asset?.legacyPaths))
            ? I18n.t("本地组件已变化，请重新选择要删除的版本") : ""
        property bool legacyOnly: false

        contentItem: ColumnLayout {
            id: removalContent
            spacing: 12
            Text {
                Layout.fillWidth: true
                text: I18n.t(confirmRemoval.legacyOnly ? "删除旧版文件？" : "删除本地组件？")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: confirmRemoval.asset ? confirmRemoval.asset.names[backend.language === "en" ? 1 : 0]
                    + (!confirmRemoval.legacyOnly && confirmRemoval.asset.installedVersion
                        ? "  ·  v" + confirmRemoval.asset.installedVersion : "") : ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
            }
            Text {
                Layout.fillWidth: true
                visible: confirmRemoval.legacyOnly && !!confirmRemoval.asset?.legacyPaths
                text: confirmRemoval.asset?.legacyPaths ? Object.values(confirmRemoval.asset.legacyPaths).join("\n") : ""
                textFormat: Text.PlainText
                wrapMode: Text.WrapAnywhere
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
            Text {
                Layout.fillWidth: true
                text: I18n.t(confirmRemoval.legacyOnly
                    ? "将删除旧版路径中的该组件文件并释放空间；不会影响当前资产库中已安装的新版文件。"
                    : "将删除此组件在资产库中的安装文件。使用该组件的能力可能需要重新下载。")
                wrapMode: Text.Wrap
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); quiet: true; onClicked: confirmRemoval.close() }
                ActionButton {
                    id: confirmDelete
                    objectName: "confirmDeleteLocalAsset"
                    text: I18n.t(confirmRemoval.legacyOnly ? "删除旧版" : "删除")
                    destructive: true
                    readonly property var decision: root.guard(confirmRemoval.legacyOnly ? "removeLegacy" : "remove",
                        confirmRemoval.asset?.id, confirmRemoval.changedReason)
                    hint: decision.hint
                    Accessible.description: hint
                    enabled: !decision.blocked
                    onClicked: {
                        root.manager.perform(confirmRemoval.legacyOnly ? "removeLegacy" : "remove", confirmRemoval.asset.id, "")
                        confirmRemoval.close()
                    }
                }
            }
            RemovalHint { button: confirmDelete; objectName: "confirmDeleteReason" }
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
                font.pixelSize: Theme.settingsBodySize()
                font.weight: Font.DemiBold
            }
            InputField {
                id: search
                objectName: "localCapabilitySearch"
                visible: !root.packageId
                Layout.preferredWidth: Math.min(root.width * .40, 310)
                placeholderText: Theme.fontScale > 1.4 ? I18n.t("搜索") : I18n.t("搜索能力或组件")
                Accessible.name: placeholderText
                leftPadding: Theme.control(37)
                rightPadding: clearSearch.visible ? clearSearch.width + 8 : 10
                onTextEdited: if (text && browser.category !== "all") browser.select("all")
                Glyph {
                    anchors.left: parent.left
                    anchors.leftMargin: 12
                    anchors.verticalCenter: parent.verticalCenter
                    name: "search"
                    width: Theme.icon(16)
                    height: width
                }
                ActionButton {
                    id: clearSearch
                    objectName: "clearLocalCapabilitySearch"
                    visible: search.text.length > 0
                    anchors.right: parent.right
                    anchors.rightMargin: 4
                    anchors.verticalCenter: parent.verticalCenter
                    width: Theme.control(30)
                    height: width
                    quiet: true
                    glyph: "x"
                    hint: I18n.t("清空搜索")
                    onClicked: { search.clear(); search.forceActiveFocus() }
                }
            }
            ActionButton {
                objectName: "checkLocalCapabilityUpdates"
                text: I18n.t(root.checking ? "正在检查…" : "检查更新")
                enabled: !root.manager.busy && !root.moving
                    && (root.packageId !== "computer-use" || root.components.some(root.ready))
                onClicked: root.packageId === "computer-use" ? root.manager.checkCuaUpdate() : root.manager.checkUpdates()
            }
            ActionButton {
                glyph: "refresh"
                hint: I18n.t("刷新")
                quiet: true
                enabled: !root.manager.busy && !root.moving
                onClicked: root.manager.refresh()
            }
            ActionButton { glyph: "x"; hint: I18n.t("关闭"); quiet: true; onClicked: root.close() }
        }
        Rectangle { visible: !root.packageId; Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        LocalCapabilityBrowser {
            id: browser
            objectName: "localCapabilityBrowser"
            visible: !root.packageId
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: 1
            Layout.preferredHeight: 1
            library: root
            query: search.text
        }
        RowLayout {
            visible: !!root.currentPackage
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: !root.currentPackage ? "" : root.canUpdate && !root.packageTransfer(root.currentPackage)
                    ? root.updateSummary()
                    : root.currentProvider
                    ? root.packageStatus(root.currentPackage) + "  ·  " + root.statusLabel(root.currentProvider.state)
                        + (root.providerActivity ? "  ·  " + root.activityLabel(root.providerActivity) : "")
                    : root.packageStatus(root.currentPackage)
                color: Theme.muted
                elide: Text.ElideRight
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
            }
            ActionButton {
                visible: root.packageId === "data-qa"
                objectName: "dataQaImport"
                text: I18n.t("从本地文件导入…")
                onClicked: dataFiles.open()
            }
            ActionButton {
                visible: root.packageId === "data-qa" && root.belongsTo(root.currentPackage, root.manager.downloads.active)
                objectName: "dataQaPause"
                text: I18n.t("暂停下载")
                onClicked: root.manager.cancelDataDownload()
            }
            ActionButton {
                objectName: "updateLocalCapabilityPackage"
                visible: root.canUpdate
                primary: true
                text: I18n.t("下载更新")
                readonly property var decision: root.guard("updatePackage", root.packageId)
                enabled: !decision.blocked
                hint: decision.hint
                Accessible.description: hint
                onClicked: root.manager.perform("update", root.packageId, "")
            }
            ActionButton {
                objectName: "downloadLocalCapabilityPackage"
                text: I18n.t(root.packageId === "computer-use" ? "安装"
                    : root.currentPackage?.required.some(asset => asset.partialBytes > 0) ? "继续下载"
                    : root.packageId === "remote-engine" ? "下载全部组件" : "下载必需组件")
                visible: !!root.currentPackage && !root.canUpdate
                    && root.currentPackage.required.some(asset => !!asset.source && !root.ready(asset))
                    && !root.currentPackage.required.some(asset => asset.state === "unsupported")
                enabled: !root.downloadPending(root.packageId)
                onClicked: root.manager.perform("download", root.packageId, "")
            }
            ActionButton {
                objectName: "configureIrodoriFromLocalCapabilities"
                visible: root.packageId === "speech-irodori-service"
                primary: true
                text: I18n.t("配置 Irodori-TTS")
                onClicked: {
                    const win = ApplicationWindow.window
                    root.close()
                    if (win && win.openSpeechSettings)
                        win.openSpeechSettings(true)
                }
            }
            ActionButton {
                objectName: "installLocalCapabilityProvider"
                text: I18n.t(root.currentProvider?.state === "upgrade" ? "升级供应商"
                    : root.currentProvider?.removable ? "启用" : "安装供应商")
                visible: root.packageId !== "speech-irodori-service" && !root.canUpdate && !!root.currentProvider?.available
                         && root.currentProvider.state !== "enabled" && root.currentProvider.state !== "legacy"
                readonly property var decision: root.guard("installProvider", root.packageId)
                enabled: !decision.blocked
                hint: decision.hint
                Accessible.description: hint
                onClicked: root.manager.perform("installProvider", root.packageId, "")
            }
            ActionButton {
                objectName: "stopLocalCapability"
                text: I18n.t("停止能力占用")
                visible: root.canStop && !!root.stopAccount
                onClicked: confirmProvider.show(true)
            }
            ActionButton {
                id: uninstallProvider
                objectName: "uninstallLocalCapabilityProvider"
                text: I18n.t("卸载供应商")
                visible: !!root.currentProvider?.removable
                readonly property var decision: root.guard("uninstallProvider", root.packageId)
                enabled: !decision.blocked
                hint: decision.hint
                Accessible.description: hint
                onClicked: confirmProvider.show(false)
            }
        }
        RemovalHint { button: uninstallProvider; objectName: "uninstallProviderReason" }
        Text {
            Layout.fillWidth: true
            visible: root.packageId === "computer-use"
            color: Theme.muted
            font.pixelSize: Theme.settingsMetaSize()
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: root.components.some(root.ready)
                ? I18n.t("CUA 可独立更新。更新后请新建本机对话，已有对话继续使用原版本。")
                : I18n.t("安装后新建本机对话，默认在首次操作时确认授权。") + (Qt.platform.os === "osx"
                    ? "\n" + I18n.t("在系统设置的「隐私与安全性」中允许辅助功能。窗口截图还需 macOS 14 或更高版本及录屏权限。")
                    : Qt.platform.os === "linux" ? "\n" + I18n.t("需要系统 Python 3、PyGObject 和 AT-SPI。Wayland 下可操作无障碍控件，无法截图或发送鼠标和按键事件。") : "")
        }
        Text {
            Layout.fillWidth: true
            visible: root.packageId === "data-qa" || root.packageId === "presentation-video" || root.packageId === "speech-irodori-service"
            color: Theme.muted
            font.pixelSize: Theme.settingsMetaSize()
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            text: root.packageId === "speech-irodori-service"
                ? I18n.t("外部服务需填写正在运行的 iro serve 地址，或手动导入本机 iro 可执行文件与模型目录。一键本地安装请选择 Haidass Irodori-TTS v5。")
                : root.packageId === "presentation-video"
                ? I18n.t("视频早报会自动准备缺少的组件。若系统已有 ffmpeg 和 ffprobe，可直接使用，无需在此重复下载。")
                : I18n.t("没有网络时，可在其他电脑下载引擎与向量模型压缩包并拷到本机，点击「从本地文件导入」同时选中两个文件即可（改名或顺序不同均不影响）。")
        }
        ListView {
            id: listing
            objectName: "localCapabilityAssets"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            spacing: 8
            visible: !!root.packageId
            model: root.components
            delegate: componentRow
            ScrollBar.vertical: ScrollBar { }
        }
        Text {
            Layout.fillWidth: true
            visible: root.manager.error.length > 0 || (root.checkedUpdates && !root.manager.busy
                && (!root.packageId || !root.canUpdate))
                || (root.manager.busy && (!root.moving || root.move.state === "waiting")
                && !(root.packageId && root.transferReason(root.packageId) && (uninstallProvider.visible || root.components.some(item => item.removable))))
            text: {
                if (root.manager.error) return I18n.t(root.manager.error)
                if (root.checking) return I18n.t("正在检查…")
                if (!root.manager.busy && root.checkedUpdates) {
                    if (root.packageId === "computer-use")
                        return I18n.t("官方稳定版 v%1 · 暂无可用更新").arg(root.manager.cuaLatest)
                    if (root.packageId) return I18n.t("此能力包暂无可用更新")
                    const count = Object.keys(root.upgrades).length
                    return count ? I18n.t("%1 个能力包可更新").arg(count) : I18n.t("已安装的本地能力均为最新版本")
                }
                const downloads = root.manager.downloads
                if (downloads.removing.length) return I18n.t("删除或卸载已排队，当前下载结束后执行。")
                if (!root.activeGroup) return I18n.t("正在处理本地资产…")
                const name = root.packageNames[root.activeGroup.id] || root.activeGroup.id
                const transfer = root.packageTransfer(root.activeGroup)
                const status = transfer ? root.transferLabel(transfer, true) : I18n.t("处理中…")
                return name + "  ·  " + status
            }
            textFormat: Text.PlainText
            color: Theme.muted
            wrapMode: Text.WrapAnywhere
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize()
        }
        Rectangle {
            visible: storage.visible
            Layout.fillWidth: true
            implicitHeight: 1
            color: Theme.line
        }
        ColumnLayout {
            id: storage
            visible: !root.packageId || root.moving
            Layout.fillWidth: true
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Glyph {
                    name: "folder"
                    Layout.preferredWidth: Theme.icon(19)
                    Layout.preferredHeight: width
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text {
                        text: I18n.t("存储位置")
                        color: Theme.ink
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize()
                        font.weight: Font.DemiBold
                    }
                    Text {
                        objectName: "localCapabilitiesRoot"
                        Layout.fillWidth: true
                        text: root.moving ? root.move.target : root.manager.root
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize()
                        HoverHandler { id: pathHover }
                        HoverTip { active: pathHover.hovered; text: parent.text }
                    }
                }
                ActionButton {
                    objectName: "chooseLocalCapabilitiesRoot"
                    text: I18n.t("切换已有目录")
                    hint: I18n.t(root.rootBlocker?.message || "使用其他目录中的资产，保留当前目录的文件")
                    quiet: true
                    visible: !root.moving
                    enabled: !root.manager.busy && !root.rootBlocker?.blocked
                    onClicked: { folderDialog.relocating = false; folderDialog.open() }
                }
                ActionButton {
                    text: I18n.t("恢复默认")
                    quiet: true
                    visible: !root.moving && !root.manager.defaultLocation
                    hint: I18n.t(root.rootBlocker?.message || "")
                    enabled: !root.manager.busy && !root.rootBlocker?.blocked
                    onClicked: root.manager.chooseRoot("")
                }
                ActionButton {
                    objectName: "moveLocalCapabilitiesRoot"
                    text: I18n.t("迁移目录")
                    primary: true
                    visible: !root.moving
                    enabled: !root.manager.busy || !!root.manager.downloads.active
                    onClicked: { folderDialog.relocating = true; folderDialog.open() }
                }
                ActionButton {
                    text: I18n.t("取消")
                    visible: root.move.state === "waiting"
                    onClicked: root.manager.cancelPendingMove()
                }
            }
            RowLayout {
                Layout.fillWidth: true
                visible: root.moving || ["done", "incomplete"].includes(root.move.state)
                Text {
                    objectName: "localLibraryMoveStatus"
                    Layout.fillWidth: true
                    text: I18n.t(({
                        waiting: "等待下载和当前任务结束…", scanning: "正在统计资产…",
                        copying: "正在复制并校验文件…", verifying: "正在检查新目录…",
                        activating: "正在切换存储位置…", "waiting-cleanup": "等待当前任务结束后清理旧文件…",
                        cleaning: "正在清理旧文件…", done: "迁移完成",
                        incomplete: "已切换到新目录，部分旧文件被占用或已更改，请检查原目录。"
                    })[root.move.state] || "") + (root.move.state === "incomplete" ? " " + root.move.source : "")
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                    color: root.move.state === "incomplete" ? Theme.danger : Theme.accent
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize()
                }
                Text {
                    visible: root.move.state !== "incomplete"
                    text: Math.floor(100 * (root.move.fraction || 0)) + "%"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize()
                }
            }
            ProgressBar {
                objectName: "localLibraryMoveProgress"
                Layout.fillWidth: true
                visible: root.moving || root.move.state === "done"
                value: root.move.fraction || 0
                padding: 0
                background: Rectangle { implicitHeight: 5; radius: 3; color: Theme.accentBg }
                contentItem: Item {
                    implicitHeight: 5
                    Rectangle {
                        width: parent.width * (root.move.fraction || 0)
                        height: parent.height
                        radius: 3
                        color: Theme.accent
                        Behavior on width { NumberAnimation { duration: 100 } }
                    }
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
                visible: componentEntry.index === 0
                    || componentEntry.modelData.optional !== root.components[componentEntry.index - 1]?.optional
                    || componentEntry.modelData.id === "irodori-sakiko"
                text: I18n.t(componentEntry.index === 0 && root.speakerHit ? "匹配的音色"
                    : componentEntry.modelData.optional ? (componentEntry.modelData.id === "irodori-ja" ? "可选权重" : "可选音色")
                    : root.packageId === "remote-engine" ? "目标服务器平台组件" : "必需组件")
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize()
                font.weight: Font.DemiBold
            }
            SectionCard {
                id: row
                readonly property var asset: componentEntry.modelData
                readonly property bool ready: asset.state === "installed"
                readonly property bool voiceAction: asset.optional || (asset.defaultVoice && asset.capability === "speech-qwen3")
                readonly property bool providerSupported: voiceAction && asset.id !== "irodori-ja" && !!root.currentProvider?.available
                                                           && root.currentProvider.state !== "legacy"
                readonly property bool active: root.manager.busy && root.manager.activeAsset === asset.id
                readonly property var updateInfo: root.currentUpdates[asset.id]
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
                            text: row.asset.id === "qwen3-tts-bangdream" && root.speakerHit?.id === row.asset.id
                                ? "BanG Dream! · " + root.speakerHit.names
                                : row.asset.names[backend.language === "en" ? 1 : 0]
                            elide: Text.ElideRight
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize()
                            font.weight: Font.DemiBold
                        }
                        Text {
                            text: row.updateInfo ? "v" + (row.asset.installedVersion || row.updateInfo.current)
                                : (!row.ready && !!row.asset.legacyPaths ? I18n.t("可下载版本") + " " : "") + "v" + row.asset.version
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsMetaSize()
                        }
                        Text {
                            objectName: "localComponentStatus_" + row.asset.id
                            text: row.transfer ? root.transferLabel(row.transfer, true)
                                  : row.active ? I18n.t("处理中…")
                                  : row.updateInfo ? I18n.t("有更新")
                                  : !row.ready && !!row.asset.legacyPaths ? I18n.t("发现旧版文件")
                                  : root.statusLabel(row.asset.state)
                            color: row.ready || row.transfer || row.updateInfo ? Theme.accent : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsMetaSize()
                        }
                        ActionButton {
                            objectName: "openAssetDownload_" + row.asset.id
                            visible: !!(row.updateInfo?.url || row.asset.source?.url)?.startsWith("https:")
                            glyph: "external-link"
                            hint: I18n.t("打开下载链接")
                            Accessible.name: hint
                            quiet: true
                            Layout.preferredWidth: Theme.control(28)
                            Layout.preferredHeight: Theme.control(24)
                            onClicked: backend.openConversationUrl(row.updateInfo?.url || row.asset.source.url)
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
                        font.pixelSize: Theme.settingsMetaSize()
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
                            font.pixelSize: Theme.settingsMetaSize()
                        }
                        ActionButton {
                            objectName: "deployLocalWeight_" + row.asset.id
                            text: I18n.t(row.asset.deployed ? "已部署" : "部署")
                            visible: row.providerSupported && row.ready
                            readonly property var decision: root.guard("deploy", row.asset.id)
                            enabled: !decision.blocked && !row.asset.deployed
                            hint: decision.hint
                            Accessible.description: hint
                            onClicked: root.manager.perform("deploy", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "importVideoAsset_" + row.asset.id
                            visible: row.asset.capability === "presentation-video" && !!row.asset.source && !row.ready
                            enabled: !root.downloadPending(row.asset.id) && !root.downloadPending(row.asset.capability)
                            text: I18n.t("从本地文件导入…")
                            onClicked: {
                                videoArchive.assetId = row.asset.id
                                videoArchive.open()
                            }
                        }
                        ActionButton {
                            objectName: "downloadAsset_" + row.asset.id
                            text: I18n.t(row.asset.source?.url?.startsWith("bundle:") ? "安装"
                                : row.asset.partialBytes > 0 ? "继续下载"
                                : row.asset.legacyPaths ? "下载新版" : "下载")
                            visible: !row.updateInfo && (row.voiceAction || row.asset.capability === "remote-engine"
                                || row.asset.capability === "presentation-video" || !!row.asset.legacyPaths)
                                && !!row.asset.source && !row.ready
                            enabled: !root.downloadPending(row.asset.id) && !root.downloadPending(row.asset.capability)
                            onClicked: root.manager.perform("download", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "migrateLocalAsset_" + row.asset.id
                            text: I18n.t("迁移")
                            readonly property var blocker: root.guard("removeLegacy", row.asset.id)
                            hint: blocker.blocked ? blocker.hint : I18n.t("复制并校验旧版文件到当前资产库，完成后自动清理旧版文件")
                            visible: !!row.asset.legacyPaths && !!row.asset.source && !row.ready
                            enabled: !root.manager.busy && !blocker?.blocked
                            onClicked: root.manager.perform("migrate", row.asset.id, "")
                        }
                        ActionButton {
                            id: deleteLegacyAsset
                            objectName: "deleteLegacyAsset_" + row.asset.id
                            text: I18n.t("删除旧版")
                            destructive: true
                            visible: !!row.asset.legacyPaths
                            readonly property var decision: root.guard("removeLegacy", row.asset.id)
                            enabled: !decision.blocked
                            hint: decision.hint
                            Accessible.description: hint
                            onClicked: {
                                confirmRemoval.legacyOnly = true
                                confirmRemoval.asset = row.asset
                                confirmRemoval.assetRoot = root.manager.root
                                confirmRemoval.account = root.currentProvider?.providerId || ""
                                confirmRemoval.open()
                            }
                        }
                        ActionButton {
                            objectName: "updateLocalAsset_" + row.asset.id
                            visible: !!row.updateInfo
                            readonly property var decision: root.guard("update", row.asset.id)
                            enabled: !decision.blocked
                            text: I18n.t("下载新版")
                            glyph: "download"
                            textColor: Theme.accent
                            glyphColor: Theme.accent
                            hint: decision.hint || (row.updateInfo ? "v" + row.updateInfo.version
                                + (row.updateInfo.bytes ? "  ·  " + root.sizeLabel(row.updateInfo.bytes) : "") : "")
                            onClicked: root.manager.perform("update", row.asset.id, "")
                        }
                        ActionButton {
                            objectName: "restoreBundledCua"
                            text: I18n.t("恢复随附版本")
                            visible: row.asset.id === "umeko-cua" && !!row.asset.source?.url?.startsWith("https:")
                            enabled: !root.manager.busy
                            onClicked: root.manager.restoreBundledCua()
                        }
                        ActionButton {
                            objectName: "openAssetDirectory_" + row.asset.id
                            text: I18n.t("打开所在路径")
                            visible: !!row.asset.directory || !!row.asset.legacyPaths || row.asset.state === "bundled"
                            onClicked: root.manager.openAssetDirectory(row.asset.id)
                        }
                        ActionButton {
                            objectName: "verifyLocalAsset_" + row.asset.id
                            text: I18n.t("校验")
                            visible: row.asset.canVerify
                            enabled: !root.manager.busy
                            onClicked: root.manager.perform("verify", row.asset.id, "")
                        }
                        ActionButton {
                            id: deleteAsset
                            objectName: "deleteLocalAsset_" + row.asset.id
                            text: I18n.t("删除")
                            destructive: true
                            visible: row.asset.removable === true
                            readonly property var decision: root.guard("remove", row.asset.id)
                            enabled: !decision.blocked
                            hint: decision.hint
                            Accessible.description: hint
                            onClicked: {
                                confirmRemoval.legacyOnly = false
                                confirmRemoval.asset = row.asset
                                confirmRemoval.assetRoot = root.manager.root
                                confirmRemoval.account = root.currentProvider?.providerId || ""
                                confirmRemoval.open()
                            }
                        }
                    }
                    RemovalHint {
                        button: deleteLegacyAsset
                        visible: deleteLegacyAsset.visible && text.length > 0 &&
                                 (!deleteAsset.visible || deleteLegacyAsset.hint !== deleteAsset.hint)
                    }
                    RemovalHint { button: deleteAsset; objectName: "deleteAssetReason_" + row.asset.id }
                }
            }
        }
    }
}
