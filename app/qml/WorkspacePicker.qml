/**
 * Local / Remote working directory picker dialog.
 * Dialog layout, copy, per-host+folder 30s listing cache, concurrent request
 * deduplication, fresh bypass, host-match check, and Windows drive listing are
 * adapted from dsh-remote 1.4.1 (lib/client.js, lib/routes-fs.js),
 * Copyright (c) 2026 dsh-remote contributors (MIT).
 * Full license: ../../licenses/dsh-remote-MIT.txt.
 */
import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Window
import "remoteConnectionStatus.js" as RemoteStatus

Popup {
    id: root
    objectName: "workspacePicker"
    parent: Overlay.overlay
    anchors.centerIn: parent
    modal: true
    focus: true
    padding: 0
    closePolicy: Popup.CloseOnPressOutside
    width: Math.min(parent ? parent.width - 40 : 680, Theme.control(680))

    signal browseLocalRequested()
    signal workspaceSelected()
    signal projectSessionRequested(var row)

    property string activeTab: "local"
    onActiveTabChanged: if (activeTab === "remote" && backend.localCapabilities) backend.localCapabilities.ensureRefreshed()
    property bool allowRemote: false
    onAllowRemoteChanged: if (!allowRemote) {
        activeTab = "local"
        _afterEnsure = null
        autocompleteTimer.stop()
    }
    property bool newConversation: false
    property bool useExternalPi: false
    property string localProjectStatus: ""
    property string pendingLocalProjectPath: ""
    property var hostChoices: []
    property string selectedEnvName: ""
    property string selectedHost: ""
    property string selectedPlatform: "linux"
    property bool ensuringHost: false
    property string ensureReqId: ""
    property bool addHostOpen: false
    property bool managingHosts: false
    property bool returnToMachines: false
    property bool addingHost: false
    property string addHostReqId: ""
    property string addHostError: ""
    property bool addAuthRequired: false
    property string addAuthMode: "password"
    property string addAuthKeyPath: ""
    property bool addAuthShowPassword: false
    property bool addAuthPassphraseNeeded: false
    property string awaitingEngineId: ""
    onClosed: {
        managingHosts = false
        awaitingEngineId = ""
        resetAddAuthState()
    }

    property string typedPath: ""
    property bool browserOpen: false
    property string currentBrowsePath: ""
    property string parentBrowsePath: ""
    property var browserEntries: []
    property int selectedIndex: -1
    property bool browserLoading: false
    property string browserError: ""

    property bool mkdirOpen: false
    property string mkdirName: ""
    property bool mkdirBusy: false
    property string mkdirReqId: ""
    property string mkdirTargetPath: ""

    property bool homeLoading: false
    property string homeReqId: ""

    property var autocompleteItems: []
    property int autocompleteIndex: -1
    property bool autocompleteVisible: false

    // Per-host+dir 30s cache, concurrent request merge, and host-match validation.
    property var dirCache: ({})
    property var inflightByKey: ({})
    property var pendingRequests: ({})
    readonly property int cacheTtlMs: 30000

    readonly property var selectedEnvRow: {
        const list = backend.remoteEnvironments || []
        for (let i = 0; i < list.length; i++) {
            if (list[i].name === selectedEnvName || (!selectedEnvName && list[i].host === selectedHost))
                return list[i]
        }
        return null
    }

    readonly property var connectionStatus: RemoteStatus.describe(selectedEnvRow, ensuringHost)
    readonly property var missingEngine: connectionStatus.missingEngine || null
    readonly property var missingEngineProgress: missingEngine && backend.localCapabilities ? (backend.localCapabilities.downloads.progress[missingEngine.assetId] || null) : null
    readonly property bool missingEngineDownloading: !!missingEngine && !!backend.localCapabilities
        && (backend.localCapabilities.downloads.active === missingEngine.assetId
            || backend.localCapabilities.downloads.queued.includes(missingEngine.assetId))
    // True while the selected machine is being reached: detecting it, connecting
    // (which prepares the remote component) or reconnecting.
    readonly property bool isReconnecting: connectionStatus.busy
    // The failure text: the listing's own error, else the connection error.
    readonly property string connectionErrorText: connectionStatus.error && !missingEngine ? (browserError || connectionStatus.detail) : ""

    readonly property string effectiveSelectedPath: {
        if (browserOpen && selectedIndex >= 0 && selectedIndex < browserEntries.length) {
            return browserEntries[selectedIndex].path || currentBrowsePath
        }
        if (browserOpen && currentBrowsePath) return currentBrowsePath
        return typedPath.trim()
    }

    function openPicker(initialTab) { openForWorkspace(initialTab, false) }
    function openForConversation() { openForWorkspace("", true) }

    function openForWorkspace(initialTab, newConversation) {
        root.newConversation = newConversation === true
        root.useExternalPi = false
        activeTab = allowRemote ? (initialTab || (backend.activeRemoteWorkspace && backend.activeRemoteWorkspace.environment ? "remote" : "local")) : "local"
        mkdirOpen = false
        mkdirName = ""
        managingHosts = false
        addHostOpen = false
        addHostError = ""
        awaitingEngineId = ""
        browserError = ""
        autocompleteVisible = false
        const defaultPath = root.newConversation ? backend.defaultWorkspace : backend.projectPickerDefaultPath
        localPathInput.text = typeof defaultPath === "function" ? (root.newConversation ? backend.defaultWorkspace() : backend.projectPickerDefaultPath()) : ""
        localProjectStatus = ""
        pendingLocalProjectPath = ""
        if (allowRemote) {
            backend.refreshSshConfigHosts()
            rebuildHostChoices()
        }
        if (activeTab === "remote") {
            const active = backend.activeRemoteWorkspace
            if (active && active.environment && selectHostByKey(active.environment, active.host)) {
                typedPath = active.remotePath || ""
                pathInput.text = typedPath
            } else if (!selectedHost && hostChoices.length > 0) {
                applyHostChoice(0)
            }
        }
        open()
        Qt.callLater(() => {
            if (activeTab === "remote") pathInput.forceActiveFocus()
            else localPathInput.forceActiveFocus()
        })
    }

    function finishSelection() {
        root.close()
        root.workspaceSelected()
    }

    function chooseLocalUrl(url) {
        if (backend.openWorkspaceConversation(url.toString(), selectedRuntime(), root.newConversation))
            finishSelection()
    }

    function selectedRuntime() {
        return root.newConversation && root.useExternalPi && backend.externalPiReady ? "external_pi" : "builtin"
    }

    function localProjectText(code) {
        const english = backend.language === "en"
        switch (code) {
        case "missing":
            return root.newConversation
                ? I18n.t("目录不存在。要创建此目录和缺失的上级目录吗？")
                : (english ? "This directory does not exist." : "目录不存在。")
        case "invalid": return english ? "Enter a valid absolute local path." : "请输入有效的本机绝对路径。"
        case "not_directory": return english ? "The path is not a directory." : "该路径不是目录。"
        case "missing_parent": return english ? "Choose an existing parent directory." : "请使用已有的父目录。"
        case "permission": return english ? "Permission denied. Choose a writable directory." : "权限不足，请选择有写入权限的目录。"
        case "changed": return english ? "The path changed. Check it and try again." : "路径已发生变化，请确认后重试。"
        default: return english ? "This path is unavailable. Check it and try again." : "该路径不可用，请检查后重试。"
        }
    }

    function chooseTypedLocal(create) {
        const value = localPathInput.text.trim()
        if (!value) return
        if (create && value !== pendingLocalProjectPath) return
        const result = backend.selectLocalProjectDirectory(value, create, root.newConversation, selectedRuntime())
        if (result === "selected") {
            root.finishSelection()
            return
        }
        localProjectStatus = result
        pendingLocalProjectPath = result === "missing" || (create && result === "permission") ? value : ""
    }

    function cancelLocalCreation() {
        localProjectStatus = ""
        pendingLocalProjectPath = ""
        localPathInput.forceActiveFocus()
    }

    function rebuildHostChoices() {
        const configured = backend.remoteEnvironments || []
        const sshHosts = backend.sshConfigHosts || []
        const seenHosts = ({})
        const items = []
        for (let i = 0; i < configured.length; i++) {
            const row = configured[i]
            seenHosts[row.host] = true
            items.push({
                envName: row.name,
                host: row.host,
                platform: row.platform,
                configured: true,
                label: row.name === row.host ? row.host : (row.host + " (" + row.name + ")")
            })
        }
        if (!configured.length) managingHosts = false
        // Forget cached listings and in-flight replies even if an SSH alias survives removal.
        for (const old of hostChoices) {
            if (!old.configured || seenHosts[old.host]) continue
            for (const key of Object.keys(dirCache)) {
                if (dirCache[key].host === old.host) delete dirCache[key]
            }
            for (const id of Object.keys(pendingRequests)) {
                const request = pendingRequests[id]
                if (request.host !== old.host) continue
                delete inflightByKey[request.key]
                delete pendingRequests[id]
            }
        }
        for (let j = 0; j < sshHosts.length; j++) {
            const h = sshHosts[j]
            if (!h || !h.alias || seenHosts[h.alias]) continue
            seenHosts[h.alias] = true
            items.push({
                envName: "",
                host: h.alias,
                platform: "",
                configured: false,
                label: h.alias
            })
        }
        if (selectedEnvName && !configured.some(row => row.name === selectedEnvName)) {
            resetRemoteBrowseState()
            selectedEnvName = ""
            selectedHost = ""
        }
        hostChoices = items
        if (selectedHost) {
            for (let k = 0; k < items.length; k++) {
                if (selectedEnvName ? items[k].envName === selectedEnvName : items[k].host === selectedHost) {
                    selectedEnvName = items[k].envName
                    selectedHost = items[k].host
                    if (items[k].platform) selectedPlatform = items[k].platform
                    if (hostCombo.currentIndex !== k) hostCombo.currentIndex = k
                    return
                }
            }
        }
        if (items.length > 0 && !selectedHost) {
            selectedEnvName = items[0].envName
            selectedHost = items[0].host
            selectedPlatform = items[0].platform || "linux"
            hostCombo.currentIndex = 0
        }
    }

    function selectHostByKey(envName, host) {
        for (let i = 0; i < hostChoices.length; i++) {
            if ((!envName || hostChoices[i].envName === envName) && (!host || hostChoices[i].host === host)) {
                hostCombo.currentIndex = i
                applyHostChoice(i)
                return true
            }
        }
        return false
    }

    function friendlySshErrorHeadline(raw) {
        const msg = String(raw || "").toLowerCase()
        if (!msg) return ""
        if (msg.indexOf("timed out") >= 0 || msg.indexOf("timeout") >= 0)
            return I18n.t("连接超时：无法访问目标主机，请检查 IP、网络连通性或 SSH 端口。")
        if (msg.indexOf("connection refused") >= 0)
            return I18n.t("连接被拒绝：目标主机的 SSH 服务未启动或端口未开放。")
        if (msg.indexOf("permission denied") >= 0 || msg.indexOf("authentication failed") >= 0)
            return I18n.t("登录失败，请检查远程机器的用户名、密码或 SSH 私钥。")
        if (msg.indexOf("could not resolve hostname") >= 0 || msg.indexOf("nodename nor servname") >= 0 || msg.indexOf("name or service not known") >= 0)
            return I18n.t("无法解析地址，请检查 IP 地址和 SSH 配置。")
        if (msg.indexOf("host key verification failed") >= 0)
            return I18n.t("主机密钥校验失败：请先在终端手动执行一次 ssh 确认主机指纹。")
        if (msg.indexOf("no route to host") >= 0 || msg.indexOf("network is unreachable") >= 0)
            return I18n.t("网络不可达：本机与目标主机当前不在可连通的网络中。")
        return I18n.t("无法连接到目标远程机器，请检查主机地址与 SSH 配置。")
    }

    function resetRemoteBrowseState() {
        _afterEnsure = null
        ensuringHost = false
        ensureReqId = ""
        awaitingEngineId = ""
        typedPath = ""
        pathInput.text = ""
        currentBrowsePath = ""
        parentBrowsePath = ""
        browserEntries = []
        selectedIndex = -1
        browserOpen = false
        browserLoading = false
        browserError = ""
        homeLoading = false
        homeReqId = ""
        autocompleteItems = []
        autocompleteVisible = false
        mkdirOpen = false
        mkdirReqId = ""
        mkdirBusy = false
        mkdirName = ""
    }

    function resetAddAuthState() {
        addAuthRequired = false
        installLoginKey.checked = false
        addAuthMode = "password"
        addAuthKeyPath = ""
        addAuthShowPassword = false
        addAuthPassphraseNeeded = false
        if (typeof pickerAddPasswordField !== "undefined" && pickerAddPasswordField) pickerAddPasswordField.text = ""
        if (typeof pickerAddPassphraseField !== "undefined" && pickerAddPassphraseField) pickerAddPassphraseField.text = ""
    }

    function decodeFileUrlToPath(rawUrl) {
        let value = String(rawUrl || "").trim()
        if (!value) return ""
        if (value.indexOf("file://") === 0) {
            value = value.slice(7)
            if (/^\/[A-Za-z]:/.test(value)) value = value.slice(1)
            try { value = decodeURIComponent(value) } catch (e) {}
        }
        return value
    }

    function acceptDroppedKeyUrl(rawUrl) {
        const cleaned = decodeFileUrlToPath(rawUrl)
        if (!cleaned) return
        addAuthKeyPath = cleaned
        addAuthRequired = true
        addAuthMode = "key"
        addAuthPassphraseNeeded = false
        addHostError = ""
    }

    function keyBasename(rawPath) {
        const text = String(rawPath || "").replace(/[\\/]+$/, "")
        if (!text) return ""
        const parts = text.split(/[\\/]/)
        return parts[parts.length - 1] || text
    }

    function openAddHostView() {
        returnToMachines = managingHosts
        managingHosts = false
        addHostOpen = true
        pickerAddHostField.clear()
        pickerAddPort.clear()
        pickerAddPlatformCombo.currentIndex = 0
        addHostError = ""
        resetAddAuthState()
        autocompleteVisible = false
        mkdirOpen = false
        backend.refreshSshConfigHosts()
        Qt.callLater(() => pickerAddHostField.forceActiveFocus())
    }

    function signInAgain() {
        const parts = selectedHost.split(":")
        openAddHostView()
        pickerAddHostField.text = parts[0]
        pickerAddPort.text = parts[1] || ""
        addAuthRequired = true
        Qt.callLater(() => pickerAddPasswordField.forceActiveFocus())
    }

    function cancelAddHost() {
        if (addingHost) {
            addingHost = false
            addHostReqId = ""
            Qt.callLater(() => {
                if (addAuthRequired && addAuthMode === "password") pickerAddPasswordField.forceActiveFocus()
                else pickerAddHostField.forceActiveFocus()
            })
            return
        }
        addHostOpen = false
        addHostError = ""
        resetAddAuthState()
        managingHosts = returnToMachines && (backend.remoteEnvironments || []).length > 0
        if (!managingHosts && hostChoices.length > 0) Qt.callLater(() => pathInput.forceActiveFocus())
    }

    function applyHostChoice(index) {
        if (index < 0 || index >= hostChoices.length) return
        const choice = hostChoices[index]
        const changedHost = choice.host !== selectedHost || choice.envName !== selectedEnvName
        selectedHost = choice.host
        selectedEnvName = choice.envName
        if (choice.platform) selectedPlatform = choice.platform
        if (changedHost) {
            resetRemoteBrowseState()
        }
        if (!choice.configured && choice.host) {
            ensuringHost = true
            browserError = ""
            ensureReqId = backend.ensureRemoteHost(choice.host, "")
        }
    }

    function ensureReadyThen(callback) {
        if (selectedEnvRow && selectedEnvRow.passwordRequired) {
            signInAgain()
            return
        }
        if (selectedEnvName) {
            callback(selectedEnvName)
            return
        }
        if (!selectedHost) {
            browserError = I18n.t("请先选择一台远程机器")
            return
        }
        root._afterEnsure = callback
        if (!ensuringHost) {
            ensuringHost = true
            browserError = ""
            ensureReqId = backend.ensureRemoteHost(selectedHost, "")
        }
    }
    property var _afterEnsure: null

    function cacheKeyFor(host, dirPath) {
        return String(host || "") + "\n" + String(dirPath || "")
    }

    function invalidateDirCache(host, dirPath) {
        const key = cacheKeyFor(host, dirPath)
        const next = Object.assign({}, dirCache)
        delete next[key]
        dirCache = next
    }

    function requestDirListing(dirPath, opts) {
        const fresh = !!(opts && opts.fresh)
        const purpose = (opts && opts.purpose) || "browse"
        const attempt = (opts && opts.attempt) || 0
        const targetHost = selectedHost
        const targetEnv = selectedEnvName
        if (!targetEnv || !targetHost || (selectedEnvRow && selectedEnvRow.passwordRequired)) return

        const key = cacheKeyFor(targetHost, dirPath)
        const now = Date.now()
        if (!fresh) {
            const cached = dirCache[key]
            if (cached && (now - cached.at) < cacheTtlMs && cached.host === targetHost) {
                applyListingResult(cached.result, purpose, targetHost)
                return
            }
        }

        if (purpose === "browse") {
            browserLoading = true
            browserError = ""
        }

        // Concurrent request merge for identical (host, dirPath) when not bypassing cache.
        if (!fresh && inflightByKey[key]) {
            const existingReq = inflightByKey[key]
            if (pendingRequests[existingReq]) {
                pendingRequests[existingReq].waiters.push({ purpose: purpose, host: targetHost })
                return
            }
        }

        const reqId = backend.browseRemoteDirectory(targetEnv, dirPath)
        const waiters = [{ purpose: purpose, host: targetHost }]
        pendingRequests[reqId] = {
            key: key,
            host: targetHost,
            envName: targetEnv,
            dirPath: dirPath,
            attempt: attempt,
            fresh: fresh,
            waiters: waiters
        }
        if (!fresh) inflightByKey[key] = reqId
    }

    function applyListingResult(result, purpose, expectedHost) {
        // Host-match check: discard stale listings belonging to a different machine.
        if (expectedHost !== selectedHost) return
        if (result.host && result.host !== selectedHost) return

        if (purpose === "browse") {
            browserLoading = false
            if (!result.ok) {
                browserError = result.error || I18n.t("无法读取远程目录")
                return
            }
            browserError = ""
            if (result.platform) selectedPlatform = result.platform
            currentBrowsePath = result.path || ""
            parentBrowsePath = result.parent || ""
            browserEntries = result.directories || result.entries || []
            selectedIndex = browserEntries.length > 0 ? 0 : -1
            if (currentBrowsePath) {
                typedPath = currentBrowsePath
                pathInput.text = currentBrowsePath
            }
        } else if (purpose === "autocomplete") {
            if (!result.ok) {
                autocompleteItems = []
                autocompleteVisible = false
                return
            }
            updateAutocompleteFromEntries(result.path || "", result.directories || result.entries || [])
        }
    }

    function splitForAutocomplete(raw) {
        const text = String(raw || "").trim()
        if (!text) return null
        const isWin = selectedPlatform === "windows" || /^[a-zA-Z]:/.test(text) || text.indexOf("\\") >= 0
        if (isWin) {
            const norm = text.replace(/\//g, "\\")
            if (/^[a-zA-Z]:\\?$/.test(norm)) {
                return { dir: norm.endsWith("\\") ? norm : norm + "\\", prefix: "" }
            }
            const idx = norm.lastIndexOf("\\")
            if (idx < 0) return null
            const dir = idx === 2 && /^[a-zA-Z]:/.test(norm) ? norm.slice(0, 3) : norm.slice(0, idx)
            return { dir: dir, prefix: norm.slice(idx + 1) }
        }
        if (text === "~" || text === "~/") return { dir: "~", prefix: "" }
        const idx = text.lastIndexOf("/")
        if (idx < 0) return null
        const dir = idx === 0 ? "/" : text.slice(0, idx)
        return { dir: dir, prefix: text.slice(idx + 1) }
    }

    function updateAutocompleteFromEntries(baseDir, entries) {
        const split = splitForAutocomplete(typedPath)
        if (!split) {
            autocompleteItems = []
            autocompleteVisible = false
            return
        }
        const needle = split.prefix.toLowerCase()
        const filtered = []
        for (let i = 0; i < entries.length; i++) {
            const item = entries[i]
            const name = String(item.name || "")
            if (!needle || name.toLowerCase().indexOf(needle) === 0 || name.toLowerCase().indexOf(needle) >= 0) {
                filtered.push(item)
                if (filtered.length >= 12) break
            }
        }
        autocompleteItems = filtered
        autocompleteIndex = filtered.length > 0 ? 0 : -1
        autocompleteVisible = filtered.length > 0 && pathInput.activeFocus
    }

    function triggerAutocomplete() {
        if (!selectedEnvName || !typedPath.trim()) {
            autocompleteItems = []
            autocompleteVisible = false
            return
        }
        const split = splitForAutocomplete(typedPath)
        if (!split) {
            autocompleteItems = []
            autocompleteVisible = false
            return
        }
        requestDirListing(split.dir, { fresh: false, purpose: "autocomplete" })
    }

    function acceptAutocomplete(index) {
        if (index < 0 || index >= autocompleteItems.length) return
        const item = autocompleteItems[index]
        const sep = (selectedPlatform === "windows" || String(item.path).indexOf("\\") >= 0) ? "\\" : "/"
        const completed = String(item.path || "").endsWith(sep) ? item.path : (item.path + sep)
        typedPath = completed
        pathInput.text = completed
        pathInput.cursorPosition = completed.length
        autocompleteVisible = false
        autocompleteTimer.restart()
    }

    function openBrowserFresh(pathOverride) {
        const startPath = pathOverride !== undefined ? pathOverride : typedPath.trim()
        browserOpen = true
        autocompleteVisible = false
        mkdirOpen = false
        ensureReadyThen(function() {
            requestDirListing(startPath, { fresh: true, purpose: "browse" })
        })
    }

    function goUpDirectory() {
        if (!selectedEnvName) return
        if (selectedPlatform === "windows") {
            if (!currentBrowsePath) return
            const up = parentBrowsePath || ""
            requestDirListing(up, { fresh: false, purpose: "browse" })
        } else {
            if (!currentBrowsePath || currentBrowsePath === "/") return
            requestDirListing(parentBrowsePath || "/", { fresh: false, purpose: "browse" })
        }
    }

    function enterSelectedDirectory() {
        if (selectedIndex < 0 || selectedIndex >= browserEntries.length) return
        const entry = browserEntries[selectedIndex]
        if (!entry || !entry.path) return
        requestDirListing(entry.path, { fresh: false, purpose: "browse" })
    }

    function joinChildPath(parent, child) {
        const p = String(parent || "")
        const c = String(child || "").trim()
        if (!p) return c
        const sep = (selectedPlatform === "windows" || p.indexOf("\\") >= 0) ? "\\" : "/"
        return p.endsWith(sep) ? (p + c) : (p + sep + c)
    }

    function submitMkdir() {
        const name = mkdirName.trim()
        if (!name || /[\\/\0]/.test(name) || name === "." || name === "..") {
            browserError = I18n.t("请输入有效的目录名")
            return
        }
        const base = currentBrowsePath || typedPath.trim()
        if (!base) {
            browserError = I18n.t("请先进入一个目录后再新建子目录")
            return
        }
        mkdirBusy = true
        browserError = ""
        mkdirTargetPath = joinChildPath(base, name)
        mkdirReqId = backend.createRemoteDirectory(selectedEnvName, mkdirTargetPath)
    }

    function confirmRemoteSelection() {
        if (!allowRemote) return
        const chosen = effectiveSelectedPath
        if (!chosen) return
        ensureReadyThen(function(envName) {
            if (root.allowRemote && backend.setRemoteWorkspace(envName, chosen, root.newConversation)) root.finishSelection()
        })
    }

    function submitNewHost() {
        const host = pickerAddPort.endpoint
        if (!host || addingHost) return
        const plat = pickerAddPlatformCombo.currentIndex === 1 ? "linux"
            : pickerAddPlatformCombo.currentIndex === 2 ? "windows" : ""
        if (addAuthRequired) {
            if (addAuthMode === "password") {
                const pw = pickerAddPasswordField.text
                if (!pw) {
                    addHostError = I18n.t("请输入 SSH 登录密码")
                    pickerAddPasswordField.forceActiveFocus()
                    return
                }
                addingHost = true
                addHostError = ""
                browserError = ""
                addHostReqId = backend.addRemoteEnvironmentWithAuth("", host, plat, {
                    mode: installLoginKey.checked ? "installKey" : "password",
                    password: pw
                })
                return
            }
            if (!addAuthKeyPath) {
                addHostError = I18n.t("请先拖入或选择一个 SSH 私钥文件")
                return
            }
            addingHost = true
            addHostError = ""
            browserError = ""
            addHostReqId = backend.addRemoteEnvironmentWithAuth("", host, plat, {
                mode: "key",
                keyPath: addAuthKeyPath,
                passphrase: pickerAddPassphraseField.text
            })
            return
        }
        addingHost = true
        addHostError = ""
        browserError = ""
        addHostReqId = backend.addRemoteEnvironment("", host, plat)
    }

    function handleEscape() {
        if (managingHosts) {
            managingHosts = false
            pathInput.forceActiveFocus()
            return
        }
        if (activeTab === "local" && pendingLocalProjectPath) {
            cancelLocalCreation()
            return
        }
        if (addHostOpen) {
            cancelAddHost()
            return
        }
        if (mkdirOpen) {
            mkdirOpen = false
            mkdirName = ""
            return
        }
        if (autocompleteVisible) {
            autocompleteVisible = false
            return
        }
        if (activeTab === "remote" && browserOpen) {
            browserOpen = false
            pathInput.forceActiveFocus()
            return
        }
        root.close()
    }

    Connections {
        target: backend && backend.localCapabilities ? backend.localCapabilities : null
        ignoreUnknownSignals: true
        function onAssetsChanged() {
            if (!root.awaitingEngineId || !backend.localCapabilities) return
            const rows = backend.localCapabilities.rows || []
            const ready = rows.some(r => r.id === root.awaitingEngineId && (r.state === "installed" || r.state === "bundled"))
            if (ready) {
                root.awaitingEngineId = ""
                root.browserError = ""
                if (root.visible && root.activeTab === "remote" && root.selectedEnvName) {
                    root.homeLoading = true
                    root.homeReqId = backend.fetchRemoteHome(root.selectedEnvName)
                }
            }
        }
    }

    Timer {
        id: autocompleteTimer
        interval: 140
        repeat: false
        onTriggered: root.triggerAutocomplete()
    }

    Connections {
        target: backend
        function onRemoteEnvironmentsChanged() { root.rebuildHostChoices() }
        function onRemoteHostsChanged() { root.rebuildHostChoices() }

        function onRemoteAddHostFinished(reqId, result) {
            if (root.addHostReqId && reqId === root.addHostReqId) {
                root.addingHost = false
                root.addHostReqId = ""
                if (!result.ok) {
                    if (result.code === "REMOTE_AUTH_REQUIRED") {
                        root.addAuthRequired = true
                        if (result.passphraseRequired === true) {
                            root.addAuthMode = "key"
                            root.addAuthPassphraseNeeded = true
                        }
                        if (!result.authFailed) {
                            const methods = Array.isArray(result.authMethods) ? result.authMethods : []
                            const allowsPassword = methods.length === 0
                                || methods.indexOf("password") >= 0
                                || methods.indexOf("keyboard-interactive") >= 0
                            root.addAuthMode = allowsPassword ? "password" : "key"
                            root.addHostError = ""
                            Qt.callLater(() => {
                                if (root.addAuthMode === "password") pickerAddPasswordField.forceActiveFocus()
                            })
                        } else {
                            pickerAddPasswordField.clear()
                            pickerAddPassphraseField.clear()
                            root.addHostError = result.error || I18n.t("认证失败，请检查密码或 SSH 私钥。")
                            Qt.callLater(() => {
                                if (root.addAuthPassphraseNeeded) pickerAddPassphraseField.forceActiveFocus()
                                else if (root.addAuthMode === "password") pickerAddPasswordField.forceActiveFocus()
                            })
                        }
                        return
                    }
                    root.addHostError = result.error || I18n.t("无法添加远程机器")
                    return
                }
                const added = result.environment || {}
                root.addHostOpen = false
                root.addHostError = ""
                root.resetAddAuthState()
                pickerAddHostField.text = ""
                pickerAddPort.clear()
                root.resetRemoteBrowseState()
                root.selectedEnvName = added.name || ""
                root.selectedHost = added.host || ""
                root.selectedPlatform = added.platform || "linux"
                root.rebuildHostChoices()
                if (root.selectedEnvName) {
                    root.browserOpen = true
                    root.homeLoading = true
                    root.homeReqId = backend.fetchRemoteHome(root.selectedEnvName)
                }
                return
            }
            if (!root.ensureReqId || reqId !== root.ensureReqId) return
            root.ensuringHost = false
            root.ensureReqId = ""
            if (!result.ok) {
                root.browserError = result.error || I18n.t("无法添加远程机器")
                root._afterEnsure = null
                return
            }
            const env = result.environment || {}
            root.selectedEnvName = env.name || ""
            root.selectedHost = env.host || root.selectedHost
            root.selectedPlatform = env.platform || root.selectedPlatform
            root.rebuildHostChoices()
            const cb = root._afterEnsure
            root._afterEnsure = null
            if (cb && root.selectedEnvName) cb(root.selectedEnvName)
        }

        function onRemoteHomeFinished(reqId, result) {
            if (reqId !== root.homeReqId) return
            root.homeLoading = false
            root.homeReqId = ""
            root.awaitingEngineId = ""
            if (!result.ok) {
                if (result.code === "REMOTE_ENGINE_REQUIRED" || root.missingEngine) {
                    // A startup download can finish without a click on the download button.
                    if (root.visible && root.activeTab === "remote" && root.missingEngine)
                        root.awaitingEngineId = root.missingEngine.assetId
                    root.browserOpen = false
                    root.browserError = ""
                } else {
                    root.browserError = result.error || I18n.t("无法获取远程主目录")
                }
                return
            }
            if (result.host && result.host !== root.selectedHost) return
            if (result.platform) root.selectedPlatform = result.platform
            const homePath = result.home || result.cwd || ""
            if (homePath) {
                root.typedPath = homePath
                pathInput.text = homePath
                root.browserOpen = true
                root.requestDirListing(homePath, { fresh: true, purpose: "browse" })
            }
        }

        function onRemoteBrowseFinished(reqId, result) {
            const meta = root.pendingRequests[reqId]
            if (!meta) return
            delete root.pendingRequests[reqId]
            if (root.inflightByKey[meta.key] === reqId) delete root.inflightByKey[meta.key]

            // Auto-retry a failed listing once (except when path simply does not exist).
            // A failed remote component download already used its whole time
            // limit; retrying would start the same download again.
            if (!result.ok && !result.missing && result.code !== "REMOTE_ASSET_DOWNLOAD"
                    && meta.attempt === 0 && meta.host === root.selectedHost) {
                const retryWaiter = meta.waiters[0] || { purpose: "browse" }
                root.requestDirListing(meta.dirPath, { fresh: true, purpose: retryWaiter.purpose, attempt: 1 })
                return
            }

            if (result.ok && (!result.host || result.host === meta.host)) {
                const nextCache = Object.assign({}, root.dirCache)
                nextCache[meta.key] = { at: Date.now(), host: meta.host, result: result }
                root.dirCache = nextCache
            }

            for (let i = 0; i < meta.waiters.length; i++) {
                root.applyListingResult(result, meta.waiters[i].purpose, meta.waiters[i].host)
            }
        }

        function onRemoteMkdirFinished(reqId, result) {
            if (reqId !== root.mkdirReqId) return
            root.mkdirBusy = false
            root.mkdirReqId = ""
            if (!result.ok) {
                root.browserError = result.error || I18n.t("无法新建目录")
                return
            }
            root.mkdirOpen = false
            root.mkdirName = ""
            const base = root.currentBrowsePath || ""
            root.invalidateDirCache(root.selectedHost, base)
            const created = result.path || root.mkdirTargetPath
            root.typedPath = created
            pathInput.text = created
            root.requestDirListing(created, { fresh: true, purpose: "browse" })
        }
    }

    Overlay.modal: Rectangle { color: Theme.dark ? "#80040810" : "#46142038" }
    background: FormDialogBackground {}

    contentItem: Item {
        implicitWidth: root.width
        implicitHeight: dialogColumn.implicitHeight + 44
        Keys.onEscapePressed: event => { root.handleEscape(); event.accepted = true }

        ColumnLayout {
            id: dialogColumn
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 22
            spacing: 18

            FormDialogHeader {
                visible: !root.managingHosts
                Layout.fillWidth: true
                artwork: root.activeTab === "remote" ? "sidebar-remote-folder" : "sidebar-folder"
                tint: Theme.accent
                title: root.activeTab === "remote" && root.addHostOpen ? I18n.t("添加远程机器") : I18n.t("选择工作目录")
                subtitle: root.activeTab === "remote"
                    ? (root.addHostOpen
                        ? I18n.t("请按「用户名@IP 地址」填写，使用你登录远程机器时的用户名。")
                        : root.newConversation
                            ? I18n.t("在远程服务器所选目录中开始新会话。")
                            : I18n.t("将远程服务器目录作为远程项目打开。"))
                    : root.newConversation
                        ? I18n.t("在所选文件夹中开始新会话。")
                        : I18n.t("将本机文件夹作为项目打开。")
                closeName: root.managingHosts ? "" : "workspacePickerClose"
                onDismissed: root.close()
            }

            // Segmented tabs: 本机 / 远程
            RowLayout {
                Layout.fillWidth: true
                visible: root.allowRemote && !root.managingHosts
                Rectangle {
                    implicitHeight: Theme.control(34)
                    implicitWidth: tabRow.implicitWidth + 8
                    radius: 8
                    color: Theme.bg
                    border.color: Theme.line
                    Row {
                        id: tabRow
                        anchors.centerIn: parent
                        spacing: 4
                        Button {
                            objectName: "workspaceTabLocal"
                            implicitHeight: Theme.control(26)
                            leftPadding: 14; rightPadding: 14
                            hoverEnabled: true
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle {
                                radius: 6
                                color: root.activeTab === "local" ? Theme.surface : (parent.hovered ? Theme.hover : "transparent")
                                border.color: root.activeTab === "local" ? Theme.line : "transparent"
                            }
                            contentItem: Text {
                                text: I18n.t("本机")
                                color: root.activeTab === "local" ? Theme.ink : Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                font.weight: root.activeTab === "local" ? Font.DemiBold : Font.Normal
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: {
                                if (root.addingHost) {
                                    root.addingHost = false
                                    root.addHostReqId = ""
                                }
                                root.addHostOpen = false
                                root.addHostError = ""
                                root.resetAddAuthState()
                                root.activeTab = "local"
                            }
                        }
                        Button {
                            objectName: "workspaceTabRemote"
                            implicitHeight: Theme.control(26)
                            leftPadding: 14; rightPadding: 14
                            hoverEnabled: true
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle {
                                radius: 6
                                color: root.activeTab === "remote" ? Theme.surface : (parent.hovered ? Theme.hover : "transparent")
                                border.color: root.activeTab === "remote" ? Theme.line : "transparent"
                            }
                            contentItem: Text {
                                text: I18n.t("远程")
                                color: root.activeTab === "remote" ? Theme.ink : Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                font.weight: root.activeTab === "remote" ? Font.DemiBold : Font.Normal
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: {
                                root.activeTab = "remote"
                                backend.refreshSshConfigHosts()
                                root.rebuildHostChoices()
                                Qt.callLater(() => pathInput.forceActiveFocus())
                            }
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    objectName: "remotePickerManageMachines"
                    visible: root.activeTab === "remote" && !root.addHostOpen && (backend.remoteEnvironments || []).length > 0
                    quiet: true
                    text: I18n.t("管理机器")
                    glyph: "settings"
                    onClicked: {
                        root.autocompleteVisible = false
                        root.managingHosts = true
                    }
                }
            }

            // Local Tab Content
            ColumnLayout {
                Layout.fillWidth: true
                visible: root.activeTab === "local"
                spacing: 12

                Picker {
                    id: welcomeDrafts
                    objectName: "workspaceWelcomeDrafts"
                    Layout.fillWidth: true
                    plainText: true
                    readonly property var drafts: root.visible && backend && typeof backend.workspaceDrafts === "function"
                                                  ? backend.workspaceDrafts("") : []
                    visible: drafts.length > 0
                    model: [I18n.t("未发送草稿")].concat(drafts.map(row =>
                        (row.runtime === "external_pi" ? "Pi · " : "") + row.title))
                    currentIndex: 0
                    onActivated: index => {
                        const row = drafts[index - 1]
                        currentIndex = 0
                        if (row && backend.openDraft("", row.id, row.runtime)) root.finishSelection()
                    }
                }

                Picker {
                    id: recentLocalFolders
                    objectName: "workspaceRecentLocal"
                    plainText: true
                    Layout.fillWidth: true
                    readonly property var folders: root.visible && root.newConversation ?
                        backend.projectRows.filter(row => row.kind === "project" && !row.isRemote) : []
                    visible: folders.length > 0
                    model: [I18n.t("已打开的目录")].concat(folders.map(row => row.title + "  ·  " + row.path))
                    currentIndex: 0
                    Accessible.name: I18n.t("已打开的目录")
                    onActivated: index => {
                        const project = folders[index - 1]
                        currentIndex = 0
                        if (!project) return
                        root.close()
                        if (root.useExternalPi && backend.externalPiReady) {
                            if (backend.newExternalPiSessionIn(project.path || "")) root.workspaceSelected()
                        } else {
                            root.projectSessionRequested(project)
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: Math.max(48, browse.implicitHeight + 10, pathScroll.implicitHeight + 10)
                    radius: 11
                    color: Theme.surface
                    border.color: root.localProjectStatus && root.localProjectStatus !== "missing" ? Theme.danger
                        : localPathInput.activeFocus ? Theme.accent : Theme.line
                    Rectangle {
                        anchors.fill: parent
                        anchors.margins: -3
                        radius: parent.radius + 3
                        visible: localPathInput.activeFocus
                        color: "transparent"
                        border.width: 3
                        border.color: Qt.alpha(parent.border.color, .09)
                    }
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 5
                        spacing: 6
                        ScrollView {
                            id: pathScroll
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            implicitHeight: Math.min(localPathInput.implicitHeight, Theme.control(90))
                            contentWidth: availableWidth
                            clip: true
                            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                            TextArea {
                                id: localPathInput
                                objectName: "localPathInput"
                                background: null
                                leftPadding: 9; rightPadding: 2
                                topPadding: 7; bottomPadding: 7
                                color: Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                selectByMouse: true
                                wrapMode: TextEdit.Wrap
                                textFormat: TextEdit.PlainText
                                placeholderTextColor: Theme.muted
                                placeholderText: I18n.t("输入或浏览本机目录路径")
                                Accessible.name: I18n.t("工作目录")
                                onTextChanged: {
                                    root.localProjectStatus = ""
                                    root.pendingLocalProjectPath = ""
                                }
                                Keys.onReturnPressed: if (text.trim()) root.chooseTypedLocal(false)
                                Keys.onEnterPressed: if (text.trim()) root.chooseTypedLocal(false)
                            }
                        }
                        ActionButton {
                            id: browse
                            objectName: "localBrowseButton"
                            glyph: "folder"
                            glyphColor: Theme.accent
                            textColor: Theme.accent
                            text: I18n.t("浏览…")
                            background: Rectangle {
                                radius: 7
                                color: browse.hovered ? Qt.tint(Theme.accentBg, Qt.alpha(Theme.accent, .08)) : Theme.accentBg
                            }
                            onClicked: root.browseLocalRequested()
                        }
                    }
                }

                Text {
                    objectName: "localProjectStatus"
                    Layout.fillWidth: true
                    visible: root.localProjectStatus.length > 0
                    text: visible ? root.localProjectText(root.localProjectStatus) : ""
                    color: root.localProjectStatus === "missing" ? Theme.muted : Theme.danger
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 6
                    spacing: 10
                    Rectangle {
                        id: runtimeSwitch
                        objectName: "workspaceRuntimeSwitch"
                        visible: root.newConversation && backend.externalPiReady
                        implicitHeight: Theme.control(32)
                        implicitWidth: runtimeSwitchRow.implicitWidth + 6
                        radius: 8
                        color: Theme.bg
                        border.color: Theme.line
                        RowLayout {
                            id: runtimeSwitchRow
                            anchors.centerIn: parent
                            spacing: 2
                            Button {
                                objectName: "workspaceRuntimeBuiltin"
                                implicitHeight: Theme.control(26)
                                leftPadding: 10; rightPadding: 10
                                hoverEnabled: true
                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                background: Rectangle {
                                    radius: 6
                                    color: !root.useExternalPi ? Theme.surface : (parent.hovered ? Theme.hover : "transparent")
                                    border.color: !root.useExternalPi ? Theme.line : "transparent"
                                }
                                contentItem: Text {
                                    text: I18n.t("Umeko 原生")
                                    color: !root.useExternalPi ? Theme.ink : Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                    font.weight: !root.useExternalPi ? Font.DemiBold : Font.Normal
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                }
                                onClicked: root.useExternalPi = false
                            }
                            Button {
                                objectName: "workspaceRuntimeExternal"
                                implicitHeight: Theme.control(26)
                                leftPadding: 10; rightPadding: 10
                                hoverEnabled: true
                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                background: Rectangle {
                                    radius: 6
                                    color: root.useExternalPi ? "#10b9811f" : (parent.hovered ? Theme.hover : "transparent")
                                    border.color: root.useExternalPi ? "#10b98166" : "transparent"
                                }
                                contentItem: RowLayout {
                                    spacing: 5
                                    Image {
                                        Layout.preferredWidth: Theme.icon(13)
                                        Layout.preferredHeight: Theme.icon(13)
                                        source: "../icons/pi.svg"
                                        sourceSize.width: 28
                                        sourceSize.height: 28
                                        fillMode: Image.PreserveAspectFit
                                        smooth: true
                                    }
                                    Text {
                                        text: I18n.t("外部 Pi")
                                        color: root.useExternalPi ? "#059669" : Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12)
                                        font.weight: root.useExternalPi ? Font.DemiBold : Font.Normal
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                }
                                onClicked: root.useExternalPi = true
                            }
                        }
                    }
                    Item { Layout.fillWidth: true }
                    ActionButton {
                        objectName: "localCancelCreateButton"
                        text: I18n.t("取消")
                        onClicked: root.handleEscape()
                    }
                    ActionButton {
                        objectName: "localCreateProjectButton"
                        visible: root.pendingLocalProjectPath.length > 0
                        enabled: visible
                        text: root.newConversation ? I18n.t("创建目录并新建会话")
                            : (backend.language === "en" ? "Create folder and project" : "创建目录并新建项目")
                        primary: true
                        onClicked: root.chooseTypedLocal(true)
                    }
                    ActionButton {
                        objectName: "localChooseButton"
                        visible: root.pendingLocalProjectPath.length === 0
                        enabled: localPathInput.text.trim().length > 0
                        primary: true
                        text: root.newConversation ? I18n.t("新建会话") : I18n.t("打开项目")
                        onClicked: root.chooseTypedLocal(false)
                    }
                }
            }

            Loader {
                Layout.fillWidth: true
                visible: active
                active: root.activeTab === "remote" && root.managingHosts
                sourceComponent: RemoteMachineList {
                    onBackRequested: root.handleEscape()
                    onDismissed: root.close()
                    onAddRequested: root.openAddHostView()
                    onLoginRequested: (name, host) => {
                        if (root.selectHostByKey(name, host)) root.signInAgain()
                    }
                    onEngineSettingsRequested: {
                        root.close()
                        root.parent.Window.window.openLocalCapabilities("remote-engine")
                    }
                }
            }

            // Remote Tab Content
            ColumnLayout {
                Layout.fillWidth: true
                visible: root.activeTab === "remote" && !root.managingHosts
                spacing: 12

                // 1. Host row (hidden while in dedicated Add Machine sub-view)
                RowLayout {
                    Layout.fillWidth: true
                    visible: !root.addHostOpen
                    spacing: 10
                    Text {
                        text: I18n.t("远程机器：")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(13)
                    }
                    ComboBox {
                        id: hostCombo
                        objectName: "remoteHostCombo"
                        Layout.preferredWidth: 250
                        implicitHeight: Theme.control(34)
                        model: root.hostChoices.map(item => item.label)
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(13)
                        palette.text: Theme.ink
                        palette.buttonText: Theme.ink
                        palette.base: Theme.surface
                        palette.window: Theme.surface
                        palette.highlight: Theme.accentBg
                        palette.highlightedText: Theme.ink
                        Accessible.name: I18n.t("远程机器")
                        onActivated: index => root.applyHostChoice(index)
                        background: Rectangle {
                            radius: 7
                            color: Theme.bg
                            border.color: hostCombo.activeFocus ? Theme.accent : Theme.line
                        }
                        contentItem: Text {
                            text: hostCombo.count > 0 ? hostCombo.displayText : I18n.t("未找到远程机器")
                            font: hostCombo.font
                            color: hostCombo.count > 0 ? Theme.ink : Theme.muted
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            leftPadding: 10
                            rightPadding: 28
                        }
                        indicator: Glyph {
                            name: "chevron-down"
                            width: Theme.icon(13)
                            height: width
                            x: parent.width - width - 10
                            y: (parent.height - height) / 2
                            color: Theme.muted
                        }
                        delegate: ItemDelegate {
                            id: hostOpt
                            required property var modelData
                            required property int index
                            width: hostCombo.width - 8
                            height: Theme.control(32)
                            highlighted: hostCombo.highlightedIndex === index
                            background: Rectangle {
                                radius: 6
                                color: hostOpt.highlighted || hostOpt.hovered ? Theme.accentBg : Theme.surface
                            }
                            contentItem: Text {
                                text: String(hostOpt.modelData)
                                color: hostOpt.index === hostCombo.currentIndex ? Theme.accent : Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                font.weight: hostOpt.index === hostCombo.currentIndex ? Font.DemiBold : Font.Normal
                                verticalAlignment: Text.AlignVCenter
                                elide: Text.ElideRight
                                leftPadding: 8
                                rightPadding: 8
                            }
                        }
                        popup: Popup {
                            y: hostCombo.height + 4
                            width: hostCombo.width
                            padding: 4
                            implicitHeight: Math.min(220, hostListView.contentHeight + 8)
                            background: Rectangle {
                                radius: 8
                                color: Theme.surface
                                border.color: Theme.line
                            }
                            contentItem: ListView {
                                id: hostListView
                                clip: true
                                implicitHeight: contentHeight
                                model: hostCombo.popup.visible ? hostCombo.delegateModel : null
                                currentIndex: hostCombo.highlightedIndex
                            }
                        }
                    }
                    ActionButton {
                        id: addHostToggleBtn
                        objectName: "remotePickerAddHostButton"
                        height: Theme.control(34)
                        glyph: "plus"
                        text: I18n.t("添加机器")
                        primary: root.hostChoices.length === 0
                        quiet: root.hostChoices.length > 0
                        onClicked: root.openAddHostView()
                    }
                    RowLayout {
                        visible: root.isReconnecting || root.connectionStatus.error || root.homeLoading
                        spacing: 6
                        BusyIndicator {
                            running: root.isReconnecting || root.homeLoading
                            visible: running
                            Layout.preferredWidth: Theme.icon(16)
                            Layout.preferredHeight: Theme.icon(16)
                        }
                        Text {
                            objectName: "remoteReconnectingLabel"
                            text: (root.isReconnecting || root.connectionStatus.error)
                                ? I18n.t(root.connectionStatus.text)
                                : I18n.t("正在读取主目录…")
                            color: root.connectionStatus.error ? Theme.danger : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                    }
                    Item { Layout.fillWidth: true }
                }

                RowLayout {
                    visible: !root.addHostOpen && !!root.selectedEnvRow && root.selectedEnvRow.authMode === "password"
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: root.selectedEnvRow && root.selectedEnvRow.passwordRequired
                            ? I18n.t("请输入密码以重新连接这台机器。") : I18n.t("仅用密码登录")
                        color: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                        wrapMode: Text.Wrap
                    }
                    ActionButton {
                        objectName: "remotePickerPasswordLogin"
                        text: root.selectedEnvRow && root.selectedEnvRow.passwordRequired ? I18n.t("输入密码") : I18n.t("重新登录")
                        quiet: true
                        glyph: "lock"
                        onClicked: root.signInAgain()
                    }
                }

                // 1a-inline. Compact progress bar when connecting with browser panel collapsed
                Rectangle {
                    objectName: "remoteInlineProgressCard"
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && root.hostChoices.length > 0 && !root.browserOpen && root.isReconnecting && !root.missingEngine
                    radius: 9
                    color: Theme.bg
                    border.color: Theme.line
                    implicitHeight: inlineProgCol.implicitHeight + 20

                    ColumnLayout {
                        id: inlineProgCol
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: I18n.t(root.connectionStatus.phaseText || root.connectionStatus.text)
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                color: Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12)
                            }
                            Text {
                                visible: root.connectionStatus.percent >= 0
                                text: root.connectionStatus.percent + "%"
                                color: Theme.accent
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12)
                                font.weight: Font.DemiBold
                            }
                        }

                        Rectangle {
                            id: inlineTrack
                            Layout.fillWidth: true
                            height: 6
                            radius: 3
                            color: Theme.line
                            clip: true

                            Rectangle {
                                visible: root.connectionStatus.progress >= 0
                                height: parent.height
                                radius: 3
                                color: Theme.accent
                                width: Math.max(parent.height, parent.width * Math.max(0, Math.min(1, root.connectionStatus.progress)))
                                Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                            }

                            Rectangle {
                                id: inlineIndeterminate
                                visible: root.connectionStatus.progress < 0
                                width: Math.max(36, parent.width * 0.3)
                                height: parent.height
                                radius: 3
                                color: Theme.accent
                                property real phase: 0
                                x: (parent.width + width) * phase - width
                                NumberAnimation on phase {
                                    running: inlineIndeterminate.visible && root.visible
                                    from: 0; to: 1; duration: 1200; loops: Animation.Infinite
                                    easing.type: Easing.InOutQuad
                                }
                            }
                        }
                    }
                }

                // 1a. Empty-machine welcome state (when no remote host exists yet)
                Rectangle {
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && root.hostChoices.length === 0
                    radius: 10
                    color: Theme.bg
                    border.color: Theme.line
                    implicitHeight: emptyRemoteCol.implicitHeight + 36

                    ColumnLayout {
                        id: emptyRemoteCol
                        anchors.fill: parent
                        anchors.margins: 18
                        spacing: 8
                        Glyph {
                            Layout.alignment: Qt.AlignHCenter
                            sourceName: "sidebar-remote-folder"
                            name: "server"
                            color: Theme.accent
                            Layout.preferredWidth: Theme.icon(28)
                            Layout.preferredHeight: Theme.icon(28)
                        }
                        Text {
                            Layout.fillWidth: true
                            horizontalAlignment: Text.AlignHCenter
                            text: I18n.t("尚未配置远程机器")
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(13)
                            font.weight: Font.DemiBold
                        }
                        Text {
                            Layout.fillWidth: true
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.Wrap
                            text: I18n.t("先添加一台可通过 SSH 访问的 Linux 或 Windows 服务器，之后即可直接浏览并选择远程工作目录。")
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                        }
                    }
                }

                // 1b. Dedicated Add-Machine sub-view (hides browse UI to prevent mixing two machines)
                Rectangle {
                    id: addHostPanel
                    objectName: "remotePickerAddHostPanel"
                    Layout.fillWidth: true
                    visible: root.addHostOpen
                    radius: 10
                    color: addHostDropArea.containsDrag ? Theme.accentBg : Theme.bg
                    border.color: addHostDropArea.containsDrag ? Theme.accent : Theme.line
                    border.width: addHostDropArea.containsDrag ? 2 : 1
                    implicitHeight: addHostCol.implicitHeight + 28

                    FileDialog {
                        id: sshKeyFileDialog
                        objectName: "remotePickerSshKeyDialog"
                        title: I18n.t("选择 SSH 私钥文件")
                        fileMode: FileDialog.OpenFile
                        onAccepted: root.acceptDroppedKeyUrl(selectedFile)
                    }

                    DropArea {
                        id: addHostDropArea
                        objectName: "remotePickerAddHostDropArea"
                        anchors.fill: parent
                        enabled: root.addHostOpen && !root.addingHost
                        onEntered: drag => {
                            if (drag.hasUrls) drag.accept(Qt.CopyAction)
                            else drag.accepted = false
                        }
                        onDropped: drop => {
                            if (drop.hasUrls && drop.urls.length > 0) {
                                root.acceptDroppedKeyUrl(drop.urls[0])
                                drop.accept(Qt.CopyAction)
                            }
                        }
                    }

                    FontMetrics {
                        id: platformComboMetrics
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(13)
                    }

                    ColumnLayout {
                        id: addHostCol
                        anchors.fill: parent
                        anchors.margins: 14
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ActionButton {
                                objectName: "remotePickerAddHostBack"
                                height: Theme.control(28)
                                quiet: true
                                glyph: "arrow-left"
                                text: I18n.t("返回")
                                onClicked: root.cancelAddHost()
                            }
                            Text {
                                Layout.fillWidth: true
                                text: I18n.t("端口单独填写，不确定时可留空。")
                                color: Theme.muted
                                wrapMode: Text.Wrap
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12)
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            SshAddressField {
                                id: pickerAddHostField
                                objectName: "remotePickerAddHostInput"
                                enabled: !root.addingHost
                                onTextEdited: {
                                    if (root.addHostError) root.addHostError = ""
                                    pickerAddPasswordField.clear()
                                    installLoginKey.checked = false
                                }
                                onAccepted: root.submitNewHost()
                            }
                            SshPortField {
                                id: pickerAddPort
                                objectName: "remotePickerAddPortInput"
                                hostText: pickerAddHostField.address
                                enabled: !root.addingHost
                                onTextEdited: {
                                    root.addHostError = ""
                                    pickerAddPasswordField.clear()
                                    installLoginKey.checked = false
                                }
                                onAccepted: root.submitNewHost()
                            }
                            ComboBox {
                                id: pickerAddPlatformCombo
                                objectName: "remotePickerAddPlatformInput"
                                enabled: !root.addingHost
                                padding: 0; leftPadding: 0; rightPadding: 0
                                Layout.preferredWidth: Math.max(
                                    Theme.control(128),
                                    Math.ceil(Math.max(
                                        platformComboMetrics.advanceWidth(I18n.t("自动检测")),
                                        platformComboMetrics.advanceWidth("Linux"),
                                        platformComboMetrics.advanceWidth("Windows")
                                    )) + 52
                                )
                                implicitHeight: Theme.control(36)
                                model: [I18n.t("自动检测"), "Linux", "Windows"]
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                background: Rectangle {
                                    radius: 8
                                    color: Theme.surface
                                    border.color: pickerAddPlatformCombo.activeFocus ? Theme.accent : Theme.line
                                }
                                contentItem: Text {
                                    text: pickerAddPlatformCombo.displayText
                                    font: pickerAddPlatformCombo.font
                                    color: Theme.ink
                                    verticalAlignment: Text.AlignVCenter
                                    elide: Text.ElideRight
                                    leftPadding: 11; rightPadding: 26
                                }
                                indicator: Glyph {
                                    name: "chevron-down"
                                    width: Theme.icon(12); height: width
                                    x: parent.width - width - 9
                                    y: (parent.height - height) / 2
                                    color: Theme.muted
                                }
                                delegate: ItemDelegate {
                                    id: platOpt
                                    required property var modelData
                                    required property int index
                                    width: pickerAddPlatformCombo.width - 8
                                    height: Theme.control(32)
                                    highlighted: pickerAddPlatformCombo.highlightedIndex === index
                                    background: Rectangle {
                                        radius: 6
                                        color: platOpt.highlighted || platOpt.hovered ? Theme.accentBg : Theme.surface
                                    }
                                    contentItem: Text {
                                        text: String(platOpt.modelData)
                                        color: platOpt.index === pickerAddPlatformCombo.currentIndex ? Theme.accent : Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(13)
                                        font.weight: platOpt.index === pickerAddPlatformCombo.currentIndex ? Font.DemiBold : Font.Normal
                                        verticalAlignment: Text.AlignVCenter
                                        leftPadding: 8
                                    }
                                }
                                popup: Popup {
                                    y: pickerAddPlatformCombo.height + 4
                                    width: pickerAddPlatformCombo.width
                                    padding: 4
                                    implicitHeight: platList.contentHeight + 8
                                    background: Rectangle { radius: 8; color: Theme.surface; border.color: Theme.line }
                                    contentItem: ListView {
                                        id: platList
                                        clip: true
                                        implicitHeight: contentHeight
                                        model: pickerAddPlatformCombo.popup.visible ? pickerAddPlatformCombo.delegateModel : null
                                        currentIndex: pickerAddPlatformCombo.highlightedIndex
                                    }
                                }
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            objectName: "remotePickerAddressError"
                            visible: text.length > 0
                            text: pickerAddHostField.errorText || pickerAddPort.errorText
                            color: Theme.danger
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12)
                            wrapMode: Text.Wrap
                        }

                        // Proactive toggle to specify password or SSH key before first probe
                        RowLayout {
                            Layout.fillWidth: true
                            visible: !root.addAuthRequired && !root.addingHost
                            spacing: 6
                            ActionButton {
                                objectName: "remotePickerShowAuthButton"
                                height: Theme.control(26)
                                quiet: true
                                glyph: "lock"
                                text: I18n.t("填写密码或拖入 SSH 私钥")
                                onClicked: {
                                    root.addAuthRequired = true
                                    root.addHostError = ""
                                    Qt.callLater(() => {
                                        if (root.addAuthMode === "password") pickerAddPasswordField.forceActiveFocus()
                                    })
                                }
                            }
                            Item { Layout.fillWidth: true }
                        }

                        // Password authentication never installs a key without explicit opt-in.
                        Rectangle {
                            id: addAuthCard
                            objectName: "remotePickerAuthCard"
                            Layout.fillWidth: true
                            visible: root.addAuthRequired
                            radius: 9
                            color: Theme.surface
                            border.color: addHostDropArea.containsDrag ? Theme.accent : Qt.alpha(Theme.accent, 0.45)
                            implicitHeight: addAuthCol.implicitHeight + 24

                            ColumnLayout {
                                id: addAuthCol
                                anchors.fill: parent
                                anchors.margins: 12
                                spacing: 10

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Glyph {
                                        name: "lock"
                                        color: Theme.accent
                                        Layout.preferredWidth: Theme.icon(15)
                                        Layout.preferredHeight: Theme.icon(15)
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: I18n.t("SSH 身份认证")
                                        color: Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(13)
                                        font.weight: Font.DemiBold
                                    }
                                    Rectangle {
                                        implicitHeight: Theme.control(28)
                                        implicitWidth: authModeRow.implicitWidth + 6
                                        radius: 7
                                        color: Theme.bg
                                        border.color: Theme.line
                                        Row {
                                            id: authModeRow
                                            anchors.centerIn: parent
                                            spacing: 3
                                            Button {
                                                objectName: "remotePickerAuthPasswordTab"
                                                implicitHeight: Theme.control(22)
                                                leftPadding: 10; rightPadding: 10
                                                enabled: !root.addingHost
                                                hoverEnabled: true
                                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                                background: Rectangle {
                                                    radius: 5
                                                    color: root.addAuthMode === "password" ? Theme.surface : (parent.hovered ? Theme.hover : "transparent")
                                                    border.color: root.addAuthMode === "password" ? Theme.line : "transparent"
                                                }
                                                contentItem: Text {
                                                    text: I18n.t("密码登录")
                                                    color: root.addAuthMode === "password" ? Theme.ink : Theme.muted
                                                    font.family: Theme.fontFamily
                                                    font.pixelSize: Theme.font(12)
                                                    font.weight: root.addAuthMode === "password" ? Font.DemiBold : Font.Normal
                                                    horizontalAlignment: Text.AlignHCenter
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                                onClicked: {
                                                    root.addAuthMode = "password"
                                                    root.addHostError = ""
                                                    Qt.callLater(() => pickerAddPasswordField.forceActiveFocus())
                                                }
                                            }
                                            Button {
                                                objectName: "remotePickerAuthKeyTab"
                                                implicitHeight: Theme.control(22)
                                                leftPadding: 10; rightPadding: 10
                                                enabled: !root.addingHost
                                                hoverEnabled: true
                                                HoverHandler { cursorShape: Qt.PointingHandCursor }
                                                background: Rectangle {
                                                    radius: 5
                                                    color: root.addAuthMode === "key" ? Theme.surface : (parent.hovered ? Theme.hover : "transparent")
                                                    border.color: root.addAuthMode === "key" ? Theme.line : "transparent"
                                                }
                                                contentItem: Text {
                                                    text: I18n.t("SSH 密钥")
                                                    color: root.addAuthMode === "key" ? Theme.ink : Theme.muted
                                                    font.family: Theme.fontFamily
                                                    font.pixelSize: Theme.font(12)
                                                    font.weight: root.addAuthMode === "key" ? Font.DemiBold : Font.Normal
                                                    horizontalAlignment: Text.AlignHCenter
                                                    verticalAlignment: Text.AlignVCenter
                                                }
                                                onClicked: {
                                                    root.addAuthMode = "key"
                                                    root.addHostError = ""
                                                }
                                            }
                                        }
                                    }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: root.addAuthMode === "password"
                                            ? (installLoginKey.checked ? I18n.t("将本机公钥写入服务器，后续使用密钥登录。")
                                                : I18n.t("仅用密码登录，不写入公钥。退出 Umeko 后需重新输入密码。"))
                                            : I18n.t("将 SSH 私钥文件拖放到下方区域，或点击选择文件，连接后将自动安全保管私钥。")
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                }

                                // Password mode fields
                                RowLayout {
                                    Layout.fillWidth: true
                                    visible: root.addAuthMode === "password"
                                    spacing: 8
                                    TextField {
                                        id: pickerAddPasswordField
                                        objectName: "remotePickerAuthPasswordInput"
                                        Layout.fillWidth: true
                                        implicitHeight: Theme.control(36)
                                        enabled: !root.addingHost
                                        echoMode: root.addAuthShowPassword ? TextInput.Normal : TextInput.Password
                                        placeholderText: I18n.t("请输入 SSH 登录密码")
                                        placeholderTextColor: Theme.muted
                                        color: Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(13)
                                        selectByMouse: true
                                        leftPadding: 11; rightPadding: 11
                                        background: Rectangle {
                                            radius: 8
                                            color: Theme.bg
                                            border.color: pickerAddPasswordField.activeFocus ? Theme.accent : Theme.line
                                        }
                                        onTextEdited: if (root.addHostError) root.addHostError = ""
                                        Keys.onReturnPressed: root.submitNewHost()
                                        Keys.onEnterPressed: root.submitNewHost()
                                    }
                                    ActionButton {
                                        height: Theme.control(36)
                                        quiet: true
                                        enabled: !root.addingHost
                                        glyph: root.addAuthShowPassword ? "eye-off" : "eye"
                                        hint: root.addAuthShowPassword ? I18n.t("隐藏密码") : I18n.t("显示密码")
                                        onClicked: root.addAuthShowPassword = !root.addAuthShowPassword
                                    }
                                }

                                CheckBox {
                                    id: installLoginKey
                                    objectName: "remotePickerInstallLoginKey"
                                    visible: root.addAuthMode === "password"
                                    enabled: !root.addingHost
                                    text: I18n.t("同时配置 SSH 密钥免密登录")
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                }

                                // SSH Key mode (Drag & Drop + Browse + optional Passphrase)
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    visible: root.addAuthMode === "key"
                                    spacing: 8

                                    Rectangle {
                                        id: keyDropZone
                                        objectName: "remotePickerAuthKeyDropZone"
                                        Layout.fillWidth: true
                                        implicitHeight: Math.max(Theme.control(72), keyDropContent.implicitHeight + 20)
                                        radius: 8
                                        color: addHostDropArea.containsDrag ? Theme.accentBg : (keyDropHover.hovered && !root.addAuthKeyPath ? Theme.hover : Theme.bg)
                                        border.color: addHostDropArea.containsDrag || root.addAuthKeyPath ? Theme.accent : Theme.line
                                        border.width: addHostDropArea.containsDrag ? 2 : 1

                                        HoverHandler {
                                            id: keyDropHover
                                            cursorShape: !root.addAuthKeyPath && !root.addingHost ? Qt.PointingHandCursor : Qt.ArrowCursor
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            enabled: !root.addAuthKeyPath && !root.addingHost
                                            onClicked: sshKeyFileDialog.open()
                                        }

                                        ColumnLayout {
                                            id: keyDropContent
                                            anchors.left: parent.left
                                            anchors.right: parent.right
                                            anchors.verticalCenter: parent.verticalCenter
                                            anchors.margins: 12
                                            spacing: 4

                                            // Empty drop prompt
                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                visible: !root.addAuthKeyPath
                                                spacing: 3
                                                RowLayout {
                                                    Layout.alignment: Qt.AlignHCenter
                                                    spacing: 6
                                                    Glyph {
                                                        name: "paperclip"
                                                        color: Theme.accent
                                                        Layout.preferredWidth: Theme.icon(15)
                                                        Layout.preferredHeight: Theme.icon(15)
                                                    }
                                                    Text {
                                                        text: addHostDropArea.containsDrag
                                                            ? I18n.t("松开鼠标以使用此 SSH 私钥")
                                                            : I18n.t("将 SSH 私钥文件拖放到此处，或点击选择文件")
                                                        color: addHostDropArea.containsDrag ? Theme.accent : Theme.ink
                                                        font.family: Theme.fontFamily
                                                        font.pixelSize: Theme.font(12.5)
                                                        font.weight: Font.DemiBold
                                                    }
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    horizontalAlignment: Text.AlignHCenter
                                                    text: I18n.t("支持 id_ed25519、id_rsa、.pem 等 OpenSSH 私钥（勿拖入 .pub 公钥）")
                                                    color: Theme.muted
                                                    font.family: Theme.fontFamily
                                                    font.pixelSize: Theme.font(11.5)
                                                }
                                            }

                                            // Selected key display
                                            RowLayout {
                                                Layout.fillWidth: true
                                                visible: !!root.addAuthKeyPath
                                                spacing: 10
                                                Glyph {
                                                    name: "lock"
                                                    color: Theme.accent
                                                    Layout.preferredWidth: Theme.icon(16)
                                                    Layout.preferredHeight: Theme.icon(16)
                                                }
                                                ColumnLayout {
                                                    Layout.fillWidth: true
                                                    spacing: 2
                                                    Text {
                                                        objectName: "remotePickerAuthKeyName"
                                                        Layout.fillWidth: true
                                                        text: root.keyBasename(root.addAuthKeyPath)
                                                        textFormat: Text.PlainText
                                                        elide: Text.ElideRight
                                                        color: Theme.ink
                                                        font.family: Theme.fontFamily
                                                        font.pixelSize: Theme.font(13)
                                                        font.weight: Font.DemiBold
                                                    }
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: root.addAuthKeyPath
                                                        textFormat: Text.PlainText
                                                        elide: Text.ElideMiddle
                                                        color: Theme.muted
                                                        font.family: Theme.fontFamily
                                                        font.pixelSize: Theme.font(11)
                                                    }
                                                }
                                                ActionButton {
                                                    height: Theme.control(28)
                                                    quiet: true
                                                    enabled: !root.addingHost
                                                    text: I18n.t("更换")
                                                    onClicked: sshKeyFileDialog.open()
                                                }
                                                ActionButton {
                                                    height: Theme.control(28)
                                                    quiet: true
                                                    enabled: !root.addingHost
                                                    text: I18n.t("清除")
                                                    onClicked: {
                                                        root.addAuthKeyPath = ""
                                                        root.addAuthPassphraseNeeded = false
                                                        pickerAddPassphraseField.text = ""
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    TextField {
                                        id: pickerAddPassphraseField
                                        objectName: "remotePickerAuthPassphraseInput"
                                        Layout.fillWidth: true
                                        implicitHeight: Theme.control(34)
                                        enabled: !root.addingHost
                                        echoMode: TextInput.Password
                                        placeholderText: root.addAuthPassphraseNeeded
                                            ? I18n.t("此私钥已加密，请输入私钥口令（Passphrase）")
                                            : I18n.t("私钥口令（如私钥未加密可留空）")
                                        placeholderTextColor: Theme.muted
                                        color: Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12.5)
                                        selectByMouse: true
                                        leftPadding: 11; rightPadding: 11
                                        background: Rectangle {
                                            radius: 8
                                            color: Theme.bg
                                            border.color: pickerAddPassphraseField.activeFocus || root.addAuthPassphraseNeeded ? Theme.accent : Theme.line
                                        }
                                        onTextEdited: if (root.addHostError) root.addHostError = ""
                                        Keys.onReturnPressed: root.submitNewHost()
                                        Keys.onEnterPressed: root.submitNewHost()
                                    }
                                }
                            }
                        }

                        // Live connecting / probing progress state
                        Rectangle {
                            Layout.fillWidth: true
                            visible: root.addingHost
                            radius: 8
                            color: Theme.accentBg
                            border.color: Qt.alpha(Theme.accent, 0.35)
                            implicitHeight: addProgressRow.implicitHeight + 18

                            RowLayout {
                                id: addProgressRow
                                anchors.fill: parent
                                anchors.margins: 9
                                spacing: 10
                                BusyIndicator {
                                    running: root.addingHost
                                    Layout.preferredWidth: Theme.icon(18)
                                    Layout.preferredHeight: Theme.icon(18)
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Text {
                                        Layout.fillWidth: true
                                        text: root.addAuthRequired && root.addAuthMode === "password"
                                            ? (installLoginKey.checked ? I18n.t("正在验证密码并自动配置免密 SSH 密钥…") : I18n.t("正在验证 SSH 登录密码…"))
                                            : root.addAuthRequired && root.addAuthMode === "key"
                                                ? I18n.t("正在使用私钥连接 %1 并探测系统平台…").arg(pickerAddPort.endpoint)
                                                : I18n.t("正在连接 %1 并探测系统平台…").arg(pickerAddPort.endpoint)
                                        textFormat: Text.PlainText
                                        color: Theme.ink
                                        wrapMode: Text.Wrap
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12.5)
                                        font.weight: Font.DemiBold
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: root.addAuthRequired && root.addAuthMode === "password"
                                            ? (installLoginKey.checked ? I18n.t("正在写入本机公钥到目标服务器并校验免密连接，完成后不会保留密码。")
                                                : I18n.t("仅用密码登录，不写入公钥。退出 Umeko 后需重新输入密码。"))
                                            : I18n.t("正在执行 SSH 握手并检测目标架构；若地址有误可点击「取消」立即中止。")
                                        textFormat: Text.PlainText
                                        color: Theme.muted
                                        wrapMode: Text.Wrap
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(11.5)
                                    }
                                }
                            }
                        }

                        // Friendly SSH error box
                        Rectangle {
                            Layout.fillWidth: true
                            visible: !root.addingHost && root.addHostError.length > 0
                            radius: 8
                            color: Qt.alpha(Theme.danger, Theme.dark ? 0.14 : 0.07)
                            border.color: Qt.alpha(Theme.danger, 0.35)
                            implicitHeight: addErrorCol.implicitHeight + 18

                            ColumnLayout {
                                id: addErrorCol
                                anchors.fill: parent
                                anchors.margins: 9
                                spacing: 4
                                Text {
                                    Layout.fillWidth: true
                                    text: root.friendlySshErrorHeadline(root.addHostError)
                                    textFormat: Text.PlainText
                                    color: Theme.danger
                                    wrapMode: Text.Wrap
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12.5)
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: root.addHostError
                                    textFormat: Text.PlainText
                                    color: Theme.muted
                                    wrapMode: Text.Wrap
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(11.5)
                                }
                            }
                        }

                        // Footer inside Add-Machine sub-view
                        RowLayout {
                            Layout.fillWidth: true
                            Layout.topMargin: 2
                            spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: I18n.t("登录成功后将保存机器地址，并打开远程目录。")
                                color: Theme.muted
                                wrapMode: Text.Wrap
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12)
                            }
                            ActionButton {
                                height: Theme.control(34)
                                quiet: true
                                text: I18n.t("取消")
                                onClicked: root.cancelAddHost()
                            }
                            ActionButton {
                                objectName: "remotePickerAddHostConfirm"
                                height: Theme.control(34)
                                primary: true
                                text: root.addingHost ? I18n.t("连接中…")
                                    : root.addAuthRequired && pickerAddPort.endpoint === root.selectedHost ? I18n.t("登录")
                                    : root.addAuthRequired ? I18n.t("认证并添加")
                                    : I18n.t("连接并添加")
                                enabled: !root.addingHost && pickerAddPort.endpoint.length > 0
                                    && (!root.addAuthRequired
                                        || (root.addAuthMode === "password" ? pickerAddPasswordField.text.length > 0 : root.addAuthKeyPath.length > 0))
                                onClicked: root.submitNewHost()
                            }
                        }
                    }
                }

                // 1c. Missing remote engine prompt banner
                Rectangle {
                    id: missingEngineBanner
                    objectName: "remotePickerMissingEngineBanner"
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && !!root.missingEngine
                    radius: 10
                    color: Theme.accentBg
                    border.color: Theme.accent
                    implicitHeight: missingEngineCol.implicitHeight + 20

                    ColumnLayout {
                        id: missingEngineCol
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 3
                                Text {
                                    Layout.fillWidth: true
                                    text: root.missingEngine
                                        ? I18n.t("检测到目标服务器架构为 %1，需先下载对应的远程工作区引擎。").arg(root.missingEngine.label || root.missingEngine.targetPlatform)
                                        : ""
                                    color: Theme.ink
                                    wrapMode: Text.Wrap
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(13)
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: {
                                        if (!root.missingEngine) return ""
                                        const prog = root.missingEngineProgress
                                        if (prog && prog.total > 0) {
                                            const pct = Math.min(100, Math.floor(100 * (prog.bytes || 0) / prog.total))
                                            return I18n.t("正在下载远程引擎…") + " " + pct + "%"
                                        }
                                        if (root.missingEngineDownloading) return I18n.t("正在准备下载远程引擎…")
                                        const mb = root.missingEngine.bytes ? Math.max(1, Math.round(root.missingEngine.bytes / 1048576)) + " MB" : ""
                                        return I18n.t("下载完成后将自动继续连接。") + (mb ? " (" + mb + ")" : "")
                                    }
                                    color: Theme.muted
                                    wrapMode: Text.Wrap
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                }
                            }
                            ActionButton {
                                objectName: "remotePickerDownloadEngineButton"
                                height: Theme.control(32)
                                primary: true
                                text: root.missingEngineDownloading ? I18n.t("下载中…") : I18n.t("立即下载引擎")
                                enabled: !!root.missingEngine && !root.missingEngineDownloading && !!backend.localCapabilities
                                onClicked: {
                                    if (!root.missingEngine || !backend.localCapabilities) return
                                    root.awaitingEngineId = root.missingEngine.assetId
                                    backend.localCapabilities.perform("download", root.missingEngine.assetId, "")
                                }
                            }
                            ActionButton {
                                objectName: "remotePickerOpenCapabilitiesButton"
                                height: Theme.control(32)
                                quiet: true
                                text: I18n.t("本地能力管理")
                                onClicked: {
                                    if (root.Window.window && root.Window.window.openLocalCapabilities)
                                        root.Window.window.openLocalCapabilities("remote-engine")
                                }
                            }
                        }
                    }
                }

                // 2. Path input row + Browse... + ~ Home
                Item {
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && root.hostChoices.length > 0
                    implicitHeight: pathRow.implicitHeight
                    z: 20

                    RowLayout {
                        id: pathRow
                        anchors.left: parent.left
                        anchors.right: parent.right
                        spacing: 8

                        TextField {
                            id: pathInput
                            objectName: "remotePathInput"
                            Layout.fillWidth: true
                            implicitHeight: Theme.control(38)
                            placeholderText: I18n.t("输入远程路径（自动补全）")
                            placeholderTextColor: Theme.muted
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(13)
                            selectByMouse: true
                            leftPadding: 12; rightPadding: 12
                            background: Rectangle {
                                radius: 8
                                color: Theme.bg
                                border.color: pathInput.activeFocus ? Theme.accent : Theme.line
                            }
                            onTextEdited: {
                                root.typedPath = text
                                root.browserError = ""
                                autocompleteTimer.restart()
                            }
                            Keys.onDownPressed: event => {
                                if (root.autocompleteVisible && root.autocompleteItems.length > 0) {
                                    root.autocompleteIndex = (root.autocompleteIndex + 1) % root.autocompleteItems.length
                                    event.accepted = true
                                } else if (root.browserOpen && root.browserEntries.length > 0) {
                                    dirListView.forceActiveFocus()
                                    event.accepted = true
                                }
                            }
                            Keys.onUpPressed: event => {
                                if (root.autocompleteVisible && root.autocompleteItems.length > 0) {
                                    root.autocompleteIndex = (root.autocompleteIndex - 1 + root.autocompleteItems.length) % root.autocompleteItems.length
                                    event.accepted = true
                                }
                            }
                            Keys.onTabPressed: event => {
                                if (root.autocompleteVisible && root.autocompleteIndex >= 0) {
                                    root.acceptAutocomplete(root.autocompleteIndex)
                                    event.accepted = true
                                }
                            }
                            Keys.onReturnPressed: event => {
                                if (root.autocompleteVisible && root.autocompleteIndex >= 0) {
                                    root.acceptAutocomplete(root.autocompleteIndex)
                                } else {
                                    root.openBrowserFresh(pathInput.text.trim())
                                }
                                event.accepted = true
                            }
                            Keys.onEscapePressed: event => {
                                root.handleEscape()
                                event.accepted = true
                            }
                        }

                        Button {
                            objectName: "remoteBrowseButton"
                            implicitHeight: Theme.control(38)
                            leftPadding: 14; rightPadding: 14
                            hoverEnabled: true
                            enabled: !!root.selectedHost
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle {
                                radius: 8
                                color: parent.hovered ? Theme.hover : Theme.bg
                                border.color: Theme.line
                            }
                            contentItem: Text {
                                text: I18n.t("浏览…")
                                color: Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: root.openBrowserFresh()
                        }

                        Button {
                            objectName: "remoteHomeButton"
                            implicitHeight: Theme.control(38)
                            leftPadding: 12; rightPadding: 12
                            hoverEnabled: true
                            enabled: !!root.selectedHost && !root.homeLoading
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            background: Rectangle {
                                radius: 8
                                color: parent.hovered ? Theme.hover : Theme.bg
                                border.color: Theme.line
                            }
                            contentItem: Text {
                                text: I18n.t("~ 主目录")
                                color: Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(13)
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: {
                                root.autocompleteVisible = false
                                root.browserError = ""
                                root.browserOpen = true
                                root.ensureReadyThen(function(envName) {
                                    root.homeLoading = true
                                    root.homeReqId = backend.fetchRemoteHome(envName)
                                })
                            }
                        }
                    }

                    // Autocomplete dropdown anchored directly below pathInput
                    Rectangle {
                        id: autocompleteBox
                        objectName: "remoteAutocompleteBox"
                        visible: root.autocompleteVisible && root.autocompleteItems.length > 0
                        x: pathInput.x
                        y: pathInput.y + pathInput.height + 4
                        width: pathInput.width
                        height: Math.min(autocompleteList.contentHeight + 8, 220)
                        radius: 8
                        color: Theme.surface
                        border.color: Theme.line
                        z: 30

                        ListView {
                            id: autocompleteList
                            anchors.fill: parent
                            anchors.margins: 4
                            clip: true
                            model: root.autocompleteItems
                            delegate: Rectangle {
                                required property var modelData
                                required property int index
                                width: autocompleteList.width
                                height: Theme.control(30)
                                radius: 6
                                color: index === root.autocompleteIndex || autoHover.hovered ? Theme.hover : "transparent"
                                HoverHandler { id: autoHover; cursorShape: Qt.PointingHandCursor }
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    spacing: 8
                                    Glyph {
                                        name: "folder"
                                        color: "#d99b26"
                                        Layout.preferredWidth: Theme.icon(14)
                                        Layout.preferredHeight: Theme.icon(14)
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.name
                                        textFormat: Text.PlainText
                                        color: Theme.ink
                                        elide: Text.ElideRight
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(13)
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: root.acceptAutocomplete(index)
                                }
                            }
                        }
                    }
                }

                // 3. Directory browser panel (bordered card)
                Rectangle {
                    id: browserPanel
                    objectName: "remoteBrowserPanel"
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && root.hostChoices.length > 0 && root.browserOpen
                    implicitHeight: browserLayout.implicitHeight
                    radius: 10
                    color: Theme.bg
                    border.color: Theme.line
                    clip: true

                    ColumnLayout {
                        id: browserLayout
                        anchors.left: parent.left
                        anchors.right: parent.right
                        spacing: 0

                        // Browser toolbar: ^ 回上一级 | current path | 新建目录 | ×
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: Theme.control(44)
                            color: "transparent"
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                spacing: 10

                                Button {
                                    id: upButton
                                    objectName: "remoteUpButton"
                                    implicitHeight: Theme.control(28)
                                    leftPadding: 10; rightPadding: 10
                                    hoverEnabled: true
                                    enabled: root.selectedPlatform === "windows" ? (root.currentBrowsePath !== "") : (root.currentBrowsePath !== "" && root.currentBrowsePath !== "/")
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 6
                                        color: upButton.hovered ? Theme.hover : Theme.surface
                                        border.color: Theme.line
                                    }
                                    contentItem: Row {
                                        spacing: 4
                                        Glyph {
                                            name: "chevron-up"
                                            color: upButton.enabled ? Theme.ink : Theme.muted
                                            width: Theme.icon(12)
                                            height: Theme.icon(12)
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                        Text {
                                            text: I18n.t("回上一级")
                                            color: upButton.enabled ? Theme.ink : Theme.muted
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.font(12)
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }
                                    onClicked: root.goUpDirectory()
                                }

                                Text {
                                    objectName: "remoteBrowsePathLabel"
                                    Layout.fillWidth: true
                                    text: root.currentBrowsePath || (root.selectedPlatform === "windows" ? I18n.t("磁盘列表") : "/")
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                }

                                Button {
                                    id: mkdirBtn
                                    objectName: "remoteMkdirButton"
                                    implicitHeight: Theme.control(28)
                                    leftPadding: 10; rightPadding: 10
                                    hoverEnabled: true
                                    enabled: !!root.currentBrowsePath && !root.browserLoading
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 6
                                        color: mkdirBtn.hovered ? Theme.hover : Theme.surface
                                        border.color: Theme.line
                                    }
                                    contentItem: Text {
                                        text: I18n.t("新建目录")
                                        color: mkdirBtn.enabled ? Theme.ink : Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12)
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                    onClicked: {
                                        root.mkdirOpen = !root.mkdirOpen
                                        root.mkdirName = ""
                                        if (root.mkdirOpen) Qt.callLater(() => mkdirInput.forceActiveFocus())
                                    }
                                }

                                Button {
                                    objectName: "remoteBrowserCloseButton"
                                    implicitWidth: Theme.control(26)
                                    implicitHeight: Theme.control(26)
                                    padding: 0
                                    hoverEnabled: true
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 6
                                        color: parent.hovered ? Theme.hover : "transparent"
                                    }
                                    contentItem: Glyph {
                                        name: "x"
                                        color: Theme.muted
                                        anchors.centerIn: parent
                                        width: Theme.icon(14)
                                        height: Theme.icon(14)
                                    }
                                    onClicked: {
                                        root.browserOpen = false
                                        pathInput.forceActiveFocus()
                                    }
                                }
                            }
                        }

                        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }

                        // Inline mkdir input bar
                        Rectangle {
                            Layout.fillWidth: true
                            visible: root.mkdirOpen
                            implicitHeight: Theme.control(44)
                            color: Theme.surface
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 10
                                anchors.rightMargin: 10
                                spacing: 8
                                TextField {
                                    id: mkdirInput
                                    objectName: "remoteMkdirInput"
                                    Layout.fillWidth: true
                                    implicitHeight: Theme.control(30)
                                    text: root.mkdirName
                                    placeholderText: I18n.t("输入新目录名")
                                    placeholderTextColor: Theme.muted
                                    color: Theme.ink
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                    selectByMouse: true
                                    leftPadding: 10; rightPadding: 10
                                    background: Rectangle {
                                        radius: 6
                                        color: Theme.bg
                                        border.color: mkdirInput.activeFocus ? Theme.accent : Theme.line
                                    }
                                    onTextEdited: root.mkdirName = text
                                    Keys.onReturnPressed: event => { root.submitMkdir(); event.accepted = true }
                                    Keys.onEscapePressed: event => { root.mkdirOpen = false; event.accepted = true }
                                }
                                Button {
                                    objectName: "remoteMkdirConfirm"
                                    implicitHeight: Theme.control(30)
                                    leftPadding: 12; rightPadding: 12
                                    enabled: !root.mkdirBusy && root.mkdirName.trim().length > 0
                                    hoverEnabled: true
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 6
                                        color: parent.enabled ? Theme.button : Theme.hover
                                    }
                                    contentItem: Text {
                                        text: I18n.t("创建")
                                        color: parent.enabled ? Theme.buttonText : Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12)
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                    onClicked: root.submitMkdir()
                                }
                                Button {
                                    implicitHeight: Theme.control(30)
                                    leftPadding: 10; rightPadding: 10
                                    hoverEnabled: true
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 6
                                        color: parent.hovered ? Theme.hover : "transparent"
                                        border.color: Theme.line
                                    }
                                    contentItem: Text {
                                        text: I18n.t("取消")
                                        color: Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12)
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                    onClicked: { root.mkdirOpen = false; root.mkdirName = "" }
                                }
                            }
                        }
                        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line; visible: root.mkdirOpen }

                        // Directory listing body
                        Item {
                            Layout.fillWidth: true
                            implicitHeight: Theme.control(34) * 8
                            clip: true

                            ListView {
                                id: dirListView
                                objectName: "remoteDirList"
                                anchors.fill: parent
                                visible: !root.browserLoading && root.browserEntries.length > 0
                                clip: true
                                boundsBehavior: Flickable.StopAtBounds
                                model: root.browserEntries
                                currentIndex: root.selectedIndex
                                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                                Keys.onDownPressed: event => {
                                    if (root.browserEntries.length > 0) {
                                        root.selectedIndex = Math.min(root.browserEntries.length - 1, root.selectedIndex + 1)
                                        positionViewAtIndex(root.selectedIndex, ListView.Contain)
                                    }
                                    event.accepted = true
                                }
                                Keys.onUpPressed: event => {
                                    if (root.browserEntries.length > 0) {
                                        root.selectedIndex = Math.max(0, root.selectedIndex - 1)
                                        positionViewAtIndex(root.selectedIndex, ListView.Contain)
                                    }
                                    event.accepted = true
                                }
                                Keys.onReturnPressed: event => { root.enterSelectedDirectory(); event.accepted = true }
                                Keys.onEnterPressed: event => { root.enterSelectedDirectory(); event.accepted = true }
                                Keys.onEscapePressed: event => { root.handleEscape(); event.accepted = true }

                                delegate: Item {
                                    required property var modelData
                                    required property int index
                                    width: dirListView.width
                                    height: Theme.control(34)

                                    Rectangle {
                                        anchors.fill: parent
                                        color: index === root.selectedIndex ? Theme.hover : (rowHover.hovered ? Theme.accentBg : "transparent")
                                    }
                                    Rectangle {
                                        anchors.left: parent.left
                                        anchors.right: parent.right
                                        anchors.bottom: parent.bottom
                                        height: 1
                                        color: Theme.line
                                        opacity: 0.45
                                    }
                                    HoverHandler { id: rowHover; cursorShape: Qt.PointingHandCursor }
                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 12
                                        anchors.rightMargin: 12
                                        spacing: 10
                                        Glyph {
                                            name: modelData.isDrive ? "server" : "folder"
                                            color: "#d99b26"
                                            Layout.preferredWidth: Theme.icon(15)
                                            Layout.preferredHeight: Theme.icon(15)
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.name
                                            textFormat: Text.PlainText
                                            elide: Text.ElideRight
                                            color: Theme.ink
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.font(13)
                                        }
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        onClicked: {
                                            root.selectedIndex = index
                                            dirListView.forceActiveFocus()
                                        }
                                        onDoubleClicked: {
                                            root.selectedIndex = index
                                            root.enterSelectedDirectory()
                                        }
                                    }
                                }
                            }

                            // Loading / Reconnecting / Empty / Error placeholder
                            ColumnLayout {
                                anchors.centerIn: parent
                                width: parent.width - 32
                                spacing: 8
                                visible: root.homeLoading || root.browserLoading || root.browserEntries.length === 0

                                BusyIndicator {
                                    Layout.alignment: Qt.AlignHCenter
                                    running: root.homeLoading || root.browserLoading || root.isReconnecting
                                    visible: running
                                    Layout.preferredWidth: Theme.icon(24)
                                    Layout.preferredHeight: Theme.icon(24)
                                }

                                Text {
                                    objectName: "remoteBrowserStatusText"
                                    Layout.fillWidth: true
                                    horizontalAlignment: Text.AlignHCenter
                                    wrapMode: Text.Wrap
                                    textFormat: Text.PlainText
                                    text: root.isReconnecting ? [root.connectionStatus.text, root.connectionStatus.detail, root.connectionStatus.hint].filter(Boolean).map(line => I18n.t(line)).join("\n")
                                        : root.homeLoading ? I18n.t("正在连接远程机器并读取主目录…")
                                        : root.browserLoading ? I18n.t("正在加载…")
                                        : root.browserError ? I18n.t(root.browserError)
                                        : root.connectionErrorText ? I18n.t(root.connectionErrorText)
                                        : I18n.t("此目录下没有子目录")
                                    color: (!root.isReconnecting && !root.homeLoading && !root.browserLoading && (root.browserError || root.connectionErrorText)) ? Theme.danger : Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(13)
                                }

                                RowLayout {
                                    objectName: "remoteConnectionProgressBar"
                                    Layout.alignment: Qt.AlignHCenter
                                    Layout.preferredWidth: Math.min(parent.width, 320)
                                    visible: root.isReconnecting && !root.missingEngine
                                    spacing: 8

                                    Rectangle {
                                        id: browserProgTrack
                                        Layout.fillWidth: true
                                        height: 6
                                        radius: 3
                                        color: Theme.line
                                        clip: true

                                        Rectangle {
                                            objectName: "remoteConnectionProgressFill"
                                            visible: root.connectionStatus.progress >= 0
                                            height: parent.height
                                            radius: 3
                                            color: Theme.accent
                                            width: Math.max(parent.height, parent.width * Math.max(0, Math.min(1, root.connectionStatus.progress)))
                                            Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                        }

                                        Rectangle {
                                            id: browserIndeterminate
                                            visible: root.connectionStatus.progress < 0
                                            width: Math.max(40, parent.width * 0.3)
                                            height: parent.height
                                            radius: 3
                                            color: Theme.accent
                                            property real phase: 0
                                            x: (parent.width + width) * phase - width
                                            NumberAnimation on phase {
                                                running: browserIndeterminate.visible && root.visible && root.browserOpen
                                                from: 0; to: 1; duration: 1200; loops: Animation.Infinite
                                                easing.type: Easing.InOutQuad
                                            }
                                        }
                                    }

                                    Text {
                                        objectName: "remoteConnectionProgressPercent"
                                        visible: root.connectionStatus.percent >= 0
                                        text: root.connectionStatus.percent + "%"
                                        color: Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12)
                                        font.weight: Font.DemiBold
                                    }
                                }
                            }
                        }

                        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.line }

                        // Browser footer: 所选：…  |  选用此路径
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: Theme.control(52)
                            color: "transparent"
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: 12
                                anchors.rightMargin: 12
                                spacing: 12

                                Text {
                                    objectName: "remoteSelectedLabel"
                                    Layout.fillWidth: true
                                    text: I18n.t("所选：") + (root.effectiveSelectedPath || I18n.t("未选择"))
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                }

                                Button {
                                    id: chooseBtn
                                    objectName: "remoteChooseButton"
                                    implicitHeight: Theme.control(34)
                                    leftPadding: 16; rightPadding: 16
                                    enabled: !!root.selectedHost && !!root.effectiveSelectedPath
                                    hoverEnabled: true
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    background: Rectangle {
                                        radius: 7
                                        color: chooseBtn.enabled ? Theme.button : Theme.hover
                                        opacity: chooseBtn.enabled ? (chooseBtn.hovered ? 0.9 : 1.0) : 0.5
                                    }
                                    contentItem: Text {
                                        text: I18n.t("选用此路径")
                                        color: chooseBtn.enabled ? Theme.buttonText : Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(13)
                                        font.weight: Font.DemiBold
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                    onClicked: root.confirmRemoteSelection()
                                }
                            }
                        }
                    }
                }

                // Error line + direct choose button when browser pane is collapsed
                RowLayout {
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && root.hostChoices.length > 0 && !root.browserOpen
                    spacing: 10
                    Text {
                        Layout.fillWidth: true
                        visible: !root.missingEngine && !!(root.browserError || root.connectionErrorText) && !root.isReconnecting
                        text: I18n.t(root.browserError || root.connectionErrorText)
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: Theme.danger
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12)
                    }
                    Item { Layout.fillWidth: true; visible: root.missingEngine || !(root.browserError || root.connectionErrorText) || root.isReconnecting }
                    Button {
                        objectName: "remoteDirectChooseButton"
                        implicitHeight: Theme.control(34)
                        leftPadding: 16; rightPadding: 16
                        enabled: !!root.selectedHost && root.typedPath.trim().length > 0
                        hoverEnabled: true
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        background: Rectangle {
                            radius: 7
                            color: parent.enabled ? Theme.button : Theme.hover
                            opacity: parent.enabled ? (parent.hovered ? 0.9 : 1.0) : 0.5
                        }
                        contentItem: Text {
                            text: I18n.t("选用此路径")
                            color: parent.enabled ? Theme.buttonText : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(13)
                            font.weight: Font.DemiBold
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        onClicked: root.confirmRemoteSelection()
                    }
                }

                // 4. Keyboard hint line (matches target-dialog.jpg)
                Text {
                    objectName: "remoteKeyboardHint"
                    Layout.fillWidth: true
                    visible: !root.addHostOpen && root.hostChoices.length > 0
                    text: I18n.t("Enter 进入目录  Esc 返回路径输入")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12)
                }
            }
        }
    }
}
