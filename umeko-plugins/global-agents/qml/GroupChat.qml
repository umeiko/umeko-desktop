import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtCore
import "../../../app/qml" as Umeko

Rectangle {
    id: root
    objectName: "groupChat"
    required property var sdk
    required property var agents
    required property bool active
    readonly property bool pollingActive: active && visible && !!root.Window.window
        && root.Window.window.visibility !== Window.Hidden && root.Window.window.visibility !== Window.Minimized
    property var sessionCandidates: null
    readonly property bool managesSessions: sessionCandidates !== null
    property var managedMember: null
    signal openAgent(string id)
    readonly property var c: sdk.colors
    readonly property real scale: sdk.scale
    readonly property var members: agents.map(agent => ({targetId: "agent:" + agent.id, name: "agent-" + agent.id}))
    property var messages: []
    property var files: []
    property var pending: ({})
    property var contextMember: null
    property var contextMessage: null
    property var contextEditor: null
    property string contextSelectedText: ""
    property var activeSelectionEditor: null
    property var contextFile: null
    property var quotedMessage: null
    property bool reading: false
    property bool refreshQueued: false
    property bool sending: false
    property bool clearing: false
    property bool hasOlder: false
    property int historyGeneration: 0
    property bool searchMode: false
    property bool searchReading: false
    property bool searchHasOlder: false
    property int searchGeneration: 0
    property var searchRows: []
    property string error: ""
    property int rememberedMessageId: 0
    property var rememberedRecipients: []
    property var draftMentionRefs: []
    property int mentionIndex: 0
    property string shownMentionQuery: ""
    ListModel { id: historyModel; dynamicRoles: true }
    ListModel { id: searchModel; dynamicRoles: true }
    readonly property string searchQuery: searchMode ? searchField.text.trim() : ""
    readonly property var shownMessages: searchQuery ? searchRows : messages
    readonly property var mentionChoices: [{id: "all", name: tr("所有人", "Everyone"), portrait: ""}].concat(
        members.map(member => {
            const agent = agentById(member.targetId)
            const name = agent.name || member.name
            const duplicate = members.some(other => other.targetId !== member.targetId && agentById(other.targetId).name === name)
            return {id: member.targetId, name: duplicate ? name + " (" + member.name + ")" : name, portrait: agent.portrait || ""}
        }))
    readonly property var explicitMentionTokens: parsedComposerMentions(composer.text)
    readonly property var explicitMentionIds: {
        const ids = []
        for (const token of explicitMentionTokens) {
            if (token.id === "all") return ["all"]
            if (!ids.includes(token.id)) ids.push(token.id)
        }
        return ids
    }
    readonly property var removedDraftMentions: {
        const text = composer.text
        const validIds = {}
        for (const choice of mentionChoices) validIds[choice.id] = true
        const missing = []
        const seen = {}
        for (const ref of draftMentionRefs) {
            if (!ref || !ref.id || ref.id === "all" || validIds[ref.id] || seen[ref.id]) continue
            if (containsInlineMention(text, ref.name)) {
                seen[ref.id] = true
                missing.push(ref)
            }
        }
        return missing
    }
    readonly property var lastUserRecipients: {
        let raw = []
        let lastId = 0
        for (let i = messages.length - 1; i >= 0; --i) {
            const row = messages[i]
            if (row && row.author === "user" && !row.poke) {
                raw = messageRecipients(row)
                lastId = row.id || 0
                break
            }
        }
        if (rememberedRecipients.length && (!raw.length || rememberedMessageId > lastId))
            raw = rememberedRecipients
        if (!raw.length) return []
        if (raw.includes("all")) return ["all"]
        const validIds = {}
        for (const choice of mentionChoices) validIds[choice.id] = true
        const kept = []
        for (const id of raw) {
            if (validIds[id] && !kept.includes(id)) kept.push(id)
        }
        return kept
    }
    readonly property var effectiveRecipientIds: {
        if (!members.length || removedDraftMentions.length) return []
        if (explicitMentionIds.length) return explicitMentionIds
        if (lastUserRecipients.length) return lastUserRecipients
        return ["all"]
    }
    readonly property bool usingDefaultRecipients: explicitMentionIds.length === 0 && effectiveRecipientIds.length > 0
    readonly property string recipient: effectiveRecipientIds.length ? effectiveRecipientIds[0] : ""
    readonly property var recipients: effectiveRecipientIds
    readonly property var selectedMentions: effectiveRecipientIds
        .map(id => mentionChoices.find(row => row.id === id))
        .filter(row => !!row)
    readonly property var selectedMention: selectedMentions.length ? selectedMentions[0] : null
    readonly property var mentionQuery: /(?:^|[^A-Za-z0-9._+-])@([^@\s]*)$/.exec(composer.text.slice(0, composer.cursorPosition))
    readonly property var suggestions: {
        if (!mentionQuery) return []
        const query = mentionQuery[1].toLowerCase()
        return mentionChoices.filter(row => {
            if (row.name.toLowerCase().includes(query)) return true
            if (row.id === "all") {
                return "全体成员".includes(query) || "所有人".includes(query)
                    || "everyone".includes(query) || "all".includes(query)
            }
            return false
        })
    }
    onSuggestionsChanged: Qt.callLater(showSuggestions)
    onSearchQueryChanged: {
        searchGeneration++
        searchReading = false
        searchHasOlder = false
        searchRows = []
        searchModel.clear()
        searchDelay.restart()
        list.followLatest = true
        Qt.callLater(list.followEnd)
    }
    color: c.dark ? "#182129" : "#F3F6FA"
    radius: 14

    function tr(zh, en) { return sdk.language === "en" ? en : zh }
    readonly property var agentIndex: {
        const index = {}
        for (const agent of agents)
            index["agent:" + agent.id] = agent
        return index
    }
    function agentById(id) { return agentIndex[id] || ({}) }
    function inviteSession(id) {
        const candidate = sessionCandidates?.find(row => row.id === id)
        if (!active || !candidate || renameMember.visible || renameMember.submitting) return false
        memberPicker.close()
        renameMember.begin(candidate)
        return true
    }
    function displayName(id, fallback) {
        if (id === "user") return tr("我", "Me")
        if (id === "all") return tr("所有人", "Everyone")
        return agentById(id).name || members.find(row => row.targetId === id)?.name || fallback || tr("智能体", "Agent")
    }
    function messageRecipients(message) {
        if (!message) return []
        const raw = message.recipients
        if (raw && typeof raw !== "string" && raw.length) {
            const items = []
            for (let i = 0; i < raw.length; ++i) {
                const item = raw[i]
                if (typeof item === "string" && item.length > 0) items.push(item)
            }
            if (items.length) return items
        }
        return message.recipient ? [message.recipient] : []
    }
    function recipientHeader(message) {
        const list = messageRecipients(message)
        if (!list.length) return ""
        return list.map(id => "@" + displayName(id)).join(" ")
    }
    function mentionCandidates() {
        const items = []
        const seen = {}
        const push = (id, label) => {
            if (!label) return
            const key = id + "\u0000" + label.toLowerCase()
            if (seen[key]) return
            seen[key] = true
            items.push({id, label})
        }
        for (const choice of mentionChoices) push(choice.id, choice.name)
        push("all", "全体成员")
        push("all", "所有人")
        push("all", "Everyone")
        items.sort((a, b) => b.label.length - a.label.length)
        return items
    }
    function matchMentionAt(text, atIndex, label) {
        if (atIndex > 0 && /[A-Za-z0-9._+-]/.test(text.charAt(atIndex - 1))) return false
        const rest = text.slice(atIndex + 1, atIndex + 1 + label.length)
        if (rest.length !== label.length || rest.toLowerCase() !== label.toLowerCase()) return false
        const after = text.charAt(atIndex + 1 + label.length)
        if (after && /[A-Za-z0-9_]/.test(label.charAt(label.length - 1)) && /[A-Za-z0-9_]/.test(after)) return false
        return true
    }
    function containsInlineMention(text, label) {
        if (!text || !label) return false
        let pos = 0
        while (pos < text.length) {
            const idx = text.indexOf("@", pos)
            if (idx < 0) return false
            if (matchMentionAt(text, idx, label)) return true
            pos = idx + 1
        }
        return false
    }
    function parsedComposerMentions(text) {
        if (!text || text.indexOf("@") < 0) return []
        const candidates = mentionCandidates()
        const tokens = []
        let pos = 0
        while (pos < text.length) {
            const idx = text.indexOf("@", pos)
            if (idx < 0) break
            let matched = null
            for (const candidate of candidates) {
                if (matchMentionAt(text, idx, candidate.label)) {
                    matched = candidate
                    break
                }
            }
            if (matched) {
                const end = idx + 1 + matched.label.length
                tokens.push({id: matched.id, label: matched.label, start: idx, end})
                pos = end
            } else {
                pos = idx + 1
            }
        }
        return tokens
    }
    function rememberDraftMention(choice) {
        if (!choice || !choice.id || choice.id === "all") return
        const next = draftMentionRefs.filter(row => row.id !== choice.id)
        next.push({id: choice.id, name: choice.name})
        draftMentionRefs = next
    }
    function messageText(message) {
        if (!message) return ""
        return message.text || message.files.map(file => file.name).join("\n")
    }
    function quoteLabel(message) {
        if (!message) return ""
        const author = message.authorName || displayName(message.author)
        return author + ": " + messageText(message).replace(/\s+/g, " ").trim()
    }
    function quoteMessage(message, fileIndex = -1) {
        quotedMessage = fileIndex < 0 ? message
            : Object.assign({}, message, {fileIndex, text: "", files: [message.files[fileIndex]]})
        if (message.author !== "user") {
            const member = mentionChoices.find(row => row.id === message.author)
            if (member) selectMention(member, false)
            else composer.forceActiveFocus()
        } else composer.forceActiveFocus()
    }
    function fileAction(method, messageId, index, extra) {
        return request(method, Object.assign({messageId, index}, extra || {}))
    }
    function addFiles(items) {
        if (!items.length) return false
        const next = files.slice()
        for (const item of items) {
            if (next.some(file => file.id === item.id)) continue
            if (next.length >= 8) {
                error = tr("每条消息最多附加 8 个文件", "Attach up to 8 files per message.")
                break
            }
            next.push(item)
        }
        files = next
        composer.forceActiveFocus()
        return true
    }
    function acceptChatFiles(urls) {
        const accepted = addFiles(sdk.groupChatAttachments(urls))
        if (!accepted) error = tr("请选择本地文件", "Choose local files.")
        return accepted
    }
    function selectMention(choice, replaceQuery) {
        if (!choice) return
        const tag = "@" + choice.name
        if (replaceQuery && mentionQuery) {
            const end = composer.cursorPosition
            const start = end - (mentionQuery[1].length + 1)
            const nextChar = composer.text.charAt(end)
            const insertion = tag + (nextChar === " " ? "" : " ")
            composer.remove(start, end)
            composer.insert(start, insertion)
            composer.cursorPosition = start + insertion.length
        } else if (!explicitMentionIds.includes(choice.id)) {
            const pos = Math.max(0, Math.min(composer.cursorPosition, composer.text.length))
            const before = pos > 0 ? composer.text.charAt(pos - 1) : ""
            const after = composer.text.charAt(pos)
            const prefix = before && /[A-Za-z0-9._+-]/.test(before) ? " " : ""
            const suffix = after === " " ? "" : " "
            const insertion = prefix + tag + suffix
            composer.insert(pos, insertion)
            composer.cursorPosition = pos + insertion.length
        }
        rememberDraftMention(choice)
        mentionPopup.close()
        composer.forceActiveFocus()
    }
    function removeMention(id, removedName) {
        const text = composer.text
        const ranges = []
        if (removedName) {
            let pos = 0
            while (pos < text.length) {
                const idx = text.indexOf("@", pos)
                if (idx < 0) break
                if (matchMentionAt(text, idx, removedName)) {
                    const end = idx + 1 + removedName.length
                    ranges.push({start: idx, end})
                    pos = end
                } else pos = idx + 1
            }
        } else {
            for (const token of explicitMentionTokens) {
                if (token.id === id) ranges.push({start: token.start, end: token.end})
            }
        }
        let next = text
        for (let i = ranges.length - 1; i >= 0; --i) {
            let start = ranges[i].start
            let end = ranges[i].end
            if (next.charAt(end) === " ") end += 1
            else if (start > 0 && next.charAt(start - 1) === " ") start -= 1
            next = next.slice(0, start) + next.slice(end)
        }
        composer.text = next
        composer.cursorPosition = Math.min(composer.cursorPosition, composer.text.length)
        draftMentionRefs = draftMentionRefs.filter(row => row.id !== id)
        composer.forceActiveFocus()
    }
    function clearMention() {
        for (const id of explicitMentionIds.slice()) removeMention(id)
        for (const ref of removedDraftMentions.slice()) removeMention(ref.id, ref.name)
    }
    function showSuggestions() {
        if (active && composer.activeFocus && !composer.inputMethodComposing && mentionQuery && suggestions.length) {
            const query = mentionQuery[1]
            if (!mentionPopup.opened || query !== shownMentionQuery) mentionIndex = 0
            else mentionIndex = Math.min(mentionIndex, suggestions.length - 1)
            shownMentionQuery = query
            if (!mentionPopup.opened) mentionPopup.open()
        } else {
            mentionPopup.close()
        }
    }
    function request(method, args) {
        if (!active) return false
        const id = sdk.call(method, args || {})
        if (!id) {
            error = tr("服务忙，请稍后重试", "The service is busy. Try again shortly.")
            return false
        }
        pending = Object.assign({}, pending, {
            [id]: {method, before: args?.before || 0, historyGeneration, searchGeneration,
                   addedSessionId: method === "groupChatAddMember" ? args.id : "",
                   sentRecipients: method === "groupChatSend" && Array.isArray(args?.recipients) ? args.recipients.slice() : []}
        })
        return true
    }
    function refresh(older) {
        if (!pollingActive || reading || clearing) return
        if (!older) refreshQueued = false
        const after = !older && messages.length ? messages[messages.length-1].id : 0
        const before = older && messages.length ? messages[0].id : 0
        reading = request("groupChatHistory", {after, before})
    }
    function refreshSoon() {
        if (!pollingActive) return
        if (reading || clearing) refreshQueued = true
        else refresh()
    }
    function refreshIfQueued() {
        if (refreshQueued) refresh()
    }
    function search(older) {
        if (!searchQuery || searchReading || clearing) return
        const before = older && searchRows.length ? searchRows[0].id : 0
        searchReading = request("groupChatSearch", {query: searchQuery, before})
    }
    function applyHistory(data, before, searching) {
        const rows = searching ? searchRows : messages
        if (before || !rows.length) {
            if (searching) searchHasOlder = data.hasOlder
            else hasOlder = data.hasOlder
        }
        const batch = data.messages
        if (!batch.length) return
        const model = searching ? searchModel : historyModel
        const oldY = list.contentY
        const oldHeight = list.contentHeight
        if (before && list.model === model) list.followLatest = false
        if (searching) searchRows = before ? batch.concat(rows) : rows.concat(batch)
        else messages = before ? batch.concat(rows) : rows.concat(batch)
        if (before) {
            for (let i = 0; i < batch.length; ++i) model.insert(i, {chatRow: batch[i]})
        } else {
            for (const row of batch) model.append({chatRow: row})
        }
        Qt.callLater(() => {
            if (list.model !== model) return
            if (before) {
                list.contentY = oldY + list.contentHeight - oldHeight
                list.followLatest = list.atYEnd
            } else list.followEnd()
        })
    }
    function send() {
        if (!sendButton.enabled) return
        const targetIds = effectiveRecipientIds.slice()
        sending = request("groupChatSend", {
            recipient: targetIds.length ? targetIds[0] : "",
            recipients: targetIds,
            text: composer.text.trim(), files: files.map(file => file.url),
            quoteId: quotedMessage?.id ?? null, quoteFileIndex: quotedMessage?.fileIndex ?? null
        })
    }
    function timeLabel(index) {
        if (!shownMessages[index]) return ""
        const current = new Date(shownMessages[index].created)
        if (index > 0 && current - new Date(shownMessages[index-1].created) < 300000) return ""
        return Qt.formatDateTime(current, "MM-dd HH:mm")
    }
    onActiveChanged: {
        if (!active) {
            mentionPopup.close()
            avatarMenu.close()
            messageMenu.close()
            fileMenu.close()
            detailsPopup.close()
            clearDialog.close()
            memberPicker.close()
            memberActions.close()
            renameMember.close()
        }
    }
    onPollingActiveChanged: if (pollingActive) refreshSoon()
    Timer { interval: 900; repeat: true; running: root.pollingActive; onTriggered: root.refresh() }
    Timer { id: searchDelay; interval: 260; onTriggered: root.search() }
    Connections {
        target: root.sdk
        function onResponse(id, value) {
            const entry = root.pending[id]
            if (!entry) return
            const rest = Object.assign({}, root.pending)
            delete rest[id]
            root.pending = rest
            const method = entry.method
            if (method === "groupChatHistory") root.reading = false
            if (method === "groupChatClear") root.clearing = false
            if ((method === "groupChatHistory" || method === "groupChatClear") && root.refreshQueued)
                Qt.callLater(root.refreshIfQueued)
            if ((method === "groupChatHistory" || method === "groupChatSearch")
                    && entry.historyGeneration !== root.historyGeneration) return
            if (method === "groupChatSearch" && entry.searchGeneration !== root.searchGeneration) return
            if (method === "groupChatSearch") root.searchReading = false
            if (method === "groupChatSend") root.sending = false
            const membershipForm = method === "groupChatAddMember" || method === "groupChatRenameMember"
            if (membershipForm) renameMember.submitting = false
            if (!value.ok) {
                const message = value.error || root.tr("操作失败", "Operation failed")
                if (membershipForm && renameMember.visible) renameMember.errorText = message
                else root.error = message
                return
            }
            const data = value.result
            if (method === "groupChatHistory" || method === "groupChatSearch") {
                root.applyHistory(data, entry.before, method === "groupChatSearch")
            } else if (method === "groupChatSend") {
                root.error = ""
                root.files = []
                root.quotedMessage = null
                root.draftMentionRefs = []
                const sent = data?.message
                if (sent && sent.id) {
                    root.rememberedMessageId = sent.id
                    root.rememberedRecipients = root.messageRecipients(sent)
                } else if (entry.sentRecipients && entry.sentRecipients.length) {
                    root.rememberedRecipients = entry.sentRecipients.slice()
                }
                composer.clear()
                root.refreshSoon()
            } else if (method === "groupChatPoke") {
                root.error = ""
                root.refreshSoon()
            } else if (method === "groupChatAddMember") {
                root.error = ""
                renameMember.close()
                if (root.active) {
                    detailsPopup.highlightedMember = "agent:" + entry.addedSessionId
                    detailsPopup.open()
                }
            } else if (method === "groupChatRenameMember") {
                root.error = ""
                renameMember.close()
            } else if (method === "groupChatRemoveMember") {
                // An unavailable directed recipient must not become everyone.
                root.error = ""
            } else if (method === "groupChatClear") {
                root.error = ""
                root.historyGeneration++
                root.hasOlder = false
                root.messages = []
                historyModel.clear()
                root.contextMessage = null
                root.contextEditor = null
                root.contextSelectedText = ""
                root.activeSelectionEditor = null
                root.contextFile = null
                root.quotedMessage = null
                root.rememberedMessageId = 0
                root.rememberedRecipients = []
                root.searchMode = false
                searchField.clear()
                root.refreshSoon()
            }
        }
    }

    component Caption: Text {
        textFormat: Text.PlainText
        font.family: Umeko.Theme.fontFamily
        color: root.c.ink
        font.pixelSize: 12 * root.scale
    }
    component QuoteSummary: RowLayout {
        id: quoteSummary
        property string summary: ""
        property bool trailingRule: false
        layoutDirection: trailingRule ? Qt.RightToLeft : Qt.LeftToRight
        spacing: 6 * root.scale
        Rectangle {
            Layout.preferredWidth: 2 * root.scale
            Layout.fillHeight: true
            radius: width / 2
            color: root.c.line
        }
        Caption {
            Layout.fillWidth: true
            text: quoteSummary.summary
            color: root.c.muted
            font.pixelSize: 11 * root.scale
            elide: Text.ElideRight
            horizontalAlignment: quoteSummary.trailingRule ? Text.AlignRight : Text.AlignLeft
        }
    }
    component Avatar: Rectangle {
        property string label: ""
        property url portrait
        implicitWidth: 33 * root.scale
        implicitHeight: implicitWidth
        radius: width / 3
        color: root.c.accentBg
        Image { anchors.fill: parent; source: parent.portrait; fillMode: Image.PreserveAspectFit; asynchronous: true }
        Caption { anchors.centerIn: parent; text: parent.label.slice(0, 1); color: root.c.accent; visible: !String(parent.portrait) }
    }
    component FileCard: ItemDelegate {
        id: card
        required property var attachment
        required property real widthLimit
        readonly property bool inlineImage: !!attachment.preview && thumbnail.status !== Image.Error
        readonly property real aspect: (attachment.pixelWidth || thumbnail.implicitWidth || 3)
            / (attachment.pixelHeight || thumbnail.implicitHeight || 2)
        signal menuRequested(point position)
        text: attachment.name
        width: Math.min(widthLimit, inlineImage ? Math.min(280, 210 * aspect) * root.scale : 250 * root.scale)
        height: inlineImage ? width / aspect : fileDetails.implicitHeight + 20 * root.scale
        hoverEnabled: true
        padding: 0
        function sizeLabel(bytes) {
            if (bytes === undefined) return ""
            if (bytes < 1024) return bytes + " B"
            if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KB"
            if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + " MB"
            return (bytes / 1073741824).toFixed(1) + " GB"
        }
        background: Rectangle {
            radius: 11 * root.scale
            color: card.inlineImage ? "transparent" : card.hovered ? root.c.hover : root.c.surface
            border.color: card.inlineImage ? "transparent" : root.c.line
        }
        contentItem: Item {
            Image {
                id: thumbnail
                objectName: "groupChatSentImage"
                anchors.fill: parent
                visible: card.inlineImage
                source: card.attachment.preview || ""
                sourceSize: Qt.size(560, 420)
                asynchronous: true
                fillMode: Image.PreserveAspectFit
            }
            RowLayout {
                id: fileDetails
                anchors.fill: parent
                anchors.margins: 10 * root.scale
                visible: !card.inlineImage
                spacing: 10 * root.scale
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4 * root.scale
                    Caption {
                        Layout.fillWidth: true
                        text: card.attachment.name
                        wrapMode: Text.Wrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        font.weight: Font.DemiBold
                    }
                    Caption {
                        text: card.sizeLabel(card.attachment.bytes)
                        visible: !!text
                        color: root.c.muted
                        font.pixelSize: 10 * root.scale
                    }
                }
                Rectangle {
                    Layout.preferredWidth: 31 * root.scale
                    Layout.preferredHeight: 36 * root.scale
                    radius: 6 * root.scale
                    color: root.c.accentBg
                    Umeko.Glyph {
                        anchors.centerIn: parent
                        width: 18 * root.scale
                        height: width
                        name: /\.(zip|7z|rar|tar|gz)$/i.test(card.attachment.name) ? "archive" : "file"
                        color: root.c.accent
                    }
                }
            }
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        TapHandler {
            acceptedButtons: Qt.RightButton
            onTapped: point => card.menuRequested(point.position)
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 10 * root.scale
        spacing: 8 * root.scale
        RowLayout {
            id: groupHeader
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            Umeko.InputField {
                id: searchField
                objectName: "groupChatSearchField"
                Layout.preferredWidth: Math.min(Umeko.Theme.control(344), Math.max(0, groupHeader.width - detailsButton.width - 2 * groupHeader.spacing))
                Layout.preferredHeight: Umeko.Theme.control(36)
                visible: root.searchMode
                placeholderText: root.tr("查找聊天内容", "Search messages")
                Accessible.name: placeholderText
                maximumLength: 256
                leftPadding: Umeko.Theme.control(34)
                rightPadding: Umeko.Theme.control(34)
                onAccepted: { searchDelay.stop(); root.search() }
                Keys.onShortcutOverride: event => {
                    if (event.key === Qt.Key_Escape) event.accepted = true
                }
                Keys.onEscapePressed: root.searchMode = false
                Umeko.Glyph {
                    name: "search"
                    width: Umeko.Theme.icon(15); height: width
                    anchors.left: parent.left; anchors.leftMargin: Umeko.Theme.control(11)
                    anchors.verticalCenter: parent.verticalCenter
                }
                Umeko.ActionButton {
                    objectName: "groupChatCloseSearch"
                    width: Umeko.Theme.control(27); height: width
                    anchors.right: parent.right; anchors.rightMargin: Umeko.Theme.control(4)
                    anchors.verticalCenter: parent.verticalCenter
                    glyph: "x"; quiet: true
                    hint: root.tr("关闭搜索", "Close search")
                    Accessible.name: hint
                    onClicked: root.searchMode = false
                }
            }
            Umeko.ActionButton {
                id: detailsButton
                objectName: "groupChatDetailsButton"
                Layout.preferredWidth: 34 * root.scale
                Layout.preferredHeight: 31 * root.scale
                glyph: "more"
                quiet: true
                hint: root.tr("群聊详情", "Group details")
                Accessible.name: hint
                onClicked: {
                    if (detailsPopup.visible) detailsPopup.close()
                    else detailsPopup.open()
                }
            }
        }
        Caption {
            visible: !!root.error
            Layout.fillWidth: true
            text: root.error
            color: root.c.danger
            wrapMode: Text.Wrap
        }
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Caption {
                anchors.centerIn: parent
                width: parent.width - 12
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
                color: root.c.muted
                objectName: "groupChatEmptyHint"
                visible: !root.shownMessages.length
                text: {
                    if (!root.searchQuery && root.managesSessions && !root.members.length)
                        return root.tr("在右上角 ... 中邀请智能体加入群聊吧", "Invite agents from the … menu in the upper right.")
                    if (!root.searchQuery) return root.tr("输入 @，开始群聊。", "Type @ to start the group chat.")
                    if (root.searchReading || searchDelay.running) return root.tr("正在查找…", "Searching…")
                    return root.tr("没有找到匹配的消息", "No matching messages")
                }
            }
            ListView {
                id: list
                objectName: "groupChatMessages"
                acceptedButtons: Qt.NoButton
                property bool followLatest: true
                function followEnd() {
                    if (visible && followLatest && !moving && !messageScroll.pressed) positionViewAtEnd()
                }
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                // Delegate layout can change contentHeight while the viewport is resizing.
                Binding on height {
                    delayed: true
                    value: Math.min(list.parent ? list.parent.height : 0, Math.max(96 * root.scale, list.contentHeight))
                }
                clip: true
                visible: root.shownMessages.length > 0
                model: root.searchQuery ? searchModel : historyModel
                spacing: 10 * root.scale
                onHeightChanged: Qt.callLater(followEnd)
                onContentHeightChanged: Qt.callLater(followEnd)
                onMovementStarted: followLatest = false
                onMovementEnded: followLatest = atYEnd
                ScrollBar.vertical: ScrollBar {
                    id: messageScroll
                    policy: ScrollBar.AsNeeded
                    onPressedChanged: if (!pressed) list.followLatest = list.atYEnd
                }
                header: Umeko.ActionButton {
                    visible: root.searchQuery ? root.searchHasOlder : root.hasOlder
                    height: visible ? implicitHeight : 0
                    anchors.horizontalCenter: parent?.horizontalCenter
                    text: root.tr("查看更早消息", "Earlier messages")
                    quiet: true
                    enabled: root.searchQuery ? !root.searchReading : !root.reading
                    onClicked: root.searchQuery ? root.search(true) : root.refresh(true)
                }
                delegate: Column {
                    id: entry
                    required property var chatRow
                    required property int index
                    readonly property var modelData: chatRow
                    readonly property bool mine: modelData.author === "user"
                    width: ListView.view.width
                    spacing: 5 * root.scale
                    Caption {
                        readonly property string label: root.timeLabel(entry.index)
                        width: parent.width
                        visible: label !== ""
                        text: label
                        color: root.c.muted
                        horizontalAlignment: Text.AlignHCenter
                        font.pixelSize: 10 * root.scale
                    }
                    Caption {
                        width: parent.width
                        visible: entry.modelData.poke
                        text: root.tr("我拍了拍 %1", "I poked %1").arg(root.displayName(entry.modelData.recipient))
                        color: root.c.muted
                        horizontalAlignment: Text.AlignHCenter
                    }
                    Row {
                        visible: !entry.modelData.poke
                        anchors.right: entry.mine ? parent.right : undefined
                        layoutDirection: entry.mine ? Qt.RightToLeft : Qt.LeftToRight
                        spacing: 8 * root.scale
                        Avatar {
                            objectName: "groupChatAvatar_" + entry.modelData.author
                            label: root.displayName(entry.modelData.author, entry.modelData.authorName)
                            portrait: root.agentById(entry.modelData.author).portrait || ""
                            MouseArea {
                                id: avatarMouse
                                anchors.fill: parent
                                enabled: !entry.mine && !!root.agentById(entry.modelData.author).id
                                acceptedButtons: Qt.LeftButton | Qt.RightButton
                                cursorShape: Qt.PointingHandCursor
                                onClicked: mouse => {
                                    const id = entry.modelData.author
                                    if (mouse.button === Qt.LeftButton) root.openAgent(id.slice(6))
                                    else {
                                        root.contextMember = root.mentionChoices.find(row => row.id === id)
                                        if (root.contextMember)
                                            avatarMenu.openAt(avatarMouse.mapToItem(avatarMenu.parent, mouse.x, mouse.y))
                                    }
                                }
                            }
                        }
                        Column {
                            spacing: 4 * root.scale
                            Caption {
                                width: Math.min(entry.width * 0.78, implicitWidth)
                                visible: !entry.mine
                                text: root.displayName(entry.modelData.author, entry.modelData.authorName)
                                elide: Text.ElideRight
                                color: root.c.muted
                            }
                            Caption {
                                anchors.right: entry.mine ? parent.right : undefined
                                visible: !entry.modelData.text && entry.modelData.files.length > 0
                                text: root.recipientHeader(entry.modelData)
                                color: root.c.accent
                            }
                            Rectangle {
                                id: bubbleFrame
                                objectName: "groupChatBubble_" + entry.modelData.id
                                visible: !!entry.modelData.text
                                anchors.right: entry.mine ? parent.right : undefined
                                width: Math.min(entry.width * 0.78, Math.max(78 * root.scale, bubble.implicitWidth + 20 * root.scale))
                                height: bubble.implicitHeight + 16 * root.scale
                                radius: 11 * root.scale
                                color: entry.mine ? (root.c.dark ? "#245B4D" : "#C7EEDC") : root.c.surface
                                border.color: "transparent"
                                ColumnLayout {
                                    id: bubble
                                    x: 10 * root.scale
                                    y: 8 * root.scale
                                    width: parent.width - 20 * root.scale
                                    spacing: 4 * root.scale
                                    Caption {
                                        objectName: "groupChatMessageRecipients_" + entry.modelData.id
                                        Layout.fillWidth: true
                                        text: root.recipientHeader(entry.modelData)
                                        color: entry.mine ? (root.c.dark ? "#C5F5DD" : "#1A654F") : root.c.accent
                                        wrapMode: Text.Wrap
                                        font.weight: Font.DemiBold
                                    }
                                    TextEdit {
                                        id: messageTextEdit
                                        objectName: "groupChatMessageText_" + entry.modelData.id
                                        Layout.fillWidth: true
                                        visible: !!entry.modelData.text
                                        text: entry.modelData.text
                                        textFormat: TextEdit.PlainText
                                        wrapMode: TextEdit.Wrap
                                        readOnly: true
                                        selectByMouse: true
                                        selectionColor: Umeko.Theme.selectionBg
                                        selectedTextColor: Umeko.Theme.selectionText
                                        persistentSelection: root.contextEditor === messageTextEdit && messageMenu.visible
                                        font.family: Umeko.Theme.fontFamily
                                        font.pixelSize: 12 * root.scale
                                        color: root.c.ink
                                        onSelectedTextChanged: {
                                            if (selectedText.length > 0) {
                                                if (root.activeSelectionEditor && root.activeSelectionEditor !== messageTextEdit)
                                                    root.activeSelectionEditor.deselect()
                                                root.activeSelectionEditor = messageTextEdit
                                            } else if (root.activeSelectionEditor === messageTextEdit) {
                                                root.activeSelectionEditor = null
                                            }
                                        }
                                        Component.onDestruction: {
                                            if (root.activeSelectionEditor === messageTextEdit) root.activeSelectionEditor = null
                                            if (root.contextEditor === messageTextEdit) root.contextEditor = null
                                        }
                                        HoverHandler { cursorShape: Qt.IBeamCursor }
                                        TapHandler {
                                            acceptedButtons: Qt.LeftButton
                                            onDoubleTapped: Qt.callLater(() => {
                                                messageTextEdit.forceActiveFocus()
                                                messageTextEdit.selectAll()
                                            })
                                        }
                                    }
                                }
                                MouseArea {
                                    id: bubbleMouse
                                    anchors.fill: parent
                                    acceptedButtons: Qt.RightButton
                                    onPressed: {
                                        root.contextMessage = entry.modelData
                                        root.contextEditor = messageTextEdit
                                        root.contextSelectedText = messageTextEdit.selectedText
                                    }
                                    onClicked: mouse => {
                                        root.contextMessage = entry.modelData
                                        root.contextEditor = messageTextEdit
                                        root.contextSelectedText = messageTextEdit.selectedText
                                        messageMenu.openAt(bubbleMouse.mapToItem(messageMenu.parent, mouse.x, mouse.y))
                                    }
                                }
                            }
                            Repeater {
                                model: entry.modelData.files
                                delegate: FileCard {
                                    id: card
                                    required property var modelData
                                    required property int index
                                    objectName: "groupChatFile_" + entry.modelData.id + "_" + index
                                    widthLimit: entry.width * 0.78
                                    attachment: modelData
                                    anchors.right: entry.mine ? parent.right : undefined
                                    onClicked: root.fileAction("groupChatOpenFile", entry.modelData.id, index)
                                    onMenuRequested: position => {
                                        root.contextFile = {message: entry.modelData, index}
                                        fileMenu.openAt(card.mapToItem(fileMenu.parent, position.x, position.y))
                                    }
                                }
                            }
                            QuoteSummary {
                                objectName: "groupChatQuote_" + entry.modelData.id
                                visible: !!entry.modelData.quote
                                anchors.right: entry.mine ? parent.right : undefined
                                width: Math.min(entry.width * 0.78, Math.max(bubbleFrame.width, implicitWidth))
                                summary: root.quoteLabel(entry.modelData.quote)
                                trailingRule: entry.mine
                            }
                        }
                    }
                }
            }
        }
        Rectangle {
            id: composerFrame
            Layout.fillWidth: true
            implicitHeight: controls.implicitHeight + 16 * root.scale
            radius: 12 * root.scale
            color: root.c.surface
            border.color: composer.activeFocus ? root.c.accent : root.c.line
            ColumnLayout {
                id: controls
                anchors.fill: parent
                anchors.margins: 8 * root.scale
                spacing: 5 * root.scale
                Flow {
                    id: mentionBar
                    objectName: "groupChatMentionBar"
                    Layout.fillWidth: true
                    visible: root.explicitMentionIds.length > 0 || root.removedDraftMentions.length > 0 || root.usingDefaultRecipients
                    spacing: 5 * root.scale
                    Repeater {
                        model: root.explicitMentionIds.map(id => root.mentionChoices.find(row => row.id === id)).filter(row => !!row)
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            objectName: index === 0 ? "groupChatMentionChip" : "groupChatMentionChip_" + modelData.id
                            width: Math.min(mentionBar.width, chipRow.implicitWidth + 8 * root.scale)
                            height: chipRow.implicitHeight
                            radius: 6 * root.scale
                            color: root.c.accentBg
                            RowLayout {
                                id: chipRow
                                anchors.fill: parent
                                anchors.leftMargin: 8 * root.scale
                                spacing: 2 * root.scale
                                Caption {
                                    Layout.fillWidth: true
                                    text: "@" + modelData.name
                                    color: root.c.accent
                                    elide: Text.ElideRight
                                }
                                ToolButton {
                                    objectName: index === 0 ? "groupChatClearMention" : "groupChatClearMention_" + modelData.id
                                    Layout.preferredWidth: 23 * root.scale
                                    Layout.preferredHeight: 23 * root.scale
                                    Accessible.name: root.tr("移除点名", "Remove mention")
                                    contentItem: Umeko.Glyph { name: "x"; color: root.c.accent }
                                    background: Rectangle { radius: 6 * root.scale; color: parent.hovered ? root.c.hover : "transparent" }
                                    onClicked: root.removeMention(modelData.id)
                                }
                            }
                        }
                    }
                    Repeater {
                        model: root.removedDraftMentions
                        delegate: Rectangle {
                            required property var modelData
                            objectName: "groupChatRemovedMentionChip_" + modelData.id
                            width: Math.min(mentionBar.width, removedChipRow.implicitWidth + 8 * root.scale)
                            height: removedChipRow.implicitHeight
                            radius: 6 * root.scale
                            color: Qt.alpha(root.c.danger, 0.14)
                            RowLayout {
                                id: removedChipRow
                                anchors.fill: parent
                                anchors.leftMargin: 8 * root.scale
                                spacing: 2 * root.scale
                                Caption {
                                    Layout.fillWidth: true
                                    text: "@" + modelData.name + root.tr("（已移出）", " (removed)")
                                    color: root.c.danger
                                    elide: Text.ElideRight
                                }
                                ToolButton {
                                    Layout.preferredWidth: 23 * root.scale
                                    Layout.preferredHeight: 23 * root.scale
                                    Accessible.name: root.tr("移除点名", "Remove mention")
                                    contentItem: Umeko.Glyph { name: "x"; color: root.c.danger }
                                    background: Rectangle { radius: 6 * root.scale; color: parent.hovered ? root.c.hover : "transparent" }
                                    onClicked: root.removeMention(modelData.id, modelData.name)
                                }
                            }
                        }
                    }
                    Rectangle {
                        objectName: "groupChatDefaultMentionHint"
                        visible: root.usingDefaultRecipients
                        width: Math.min(mentionBar.width, defaultRow.implicitWidth + 14 * root.scale)
                        height: defaultRow.implicitHeight + 6 * root.scale
                        radius: 6 * root.scale
                        color: root.c.hover
                        RowLayout {
                            id: defaultRow
                            anchors.fill: parent
                            anchors.leftMargin: 7 * root.scale
                            anchors.rightMargin: 7 * root.scale
                            spacing: 4 * root.scale
                            Caption {
                                Layout.fillWidth: true
                                text: root.tr("默认发送给：", "Default: ") + root.selectedMentions.map(row => "@" + row.name).join(" ")
                                color: root.c.muted
                                font.pixelSize: 11 * root.scale
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
                Umeko.ComposerAttachments {
                    objectName: "groupChatAttachments"
                    Layout.fillWidth: true
                    visible: items.length > 0
                    items: root.files
                    onRemoveRequested: id => root.files = root.files.filter(file => file.id !== id)
                }
                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 64 * root.scale
                    contentWidth: availableWidth
                    Umeko.ChatInput {
                        pasteFiles: () => root.addFiles(root.sdk.groupChatAttachments())
                        id: composer
                        objectName: "groupChatComposer"
                        placeholderText: root.members.length > 0
                            ? root.tr("输入消息，可在任意位置 @ 点名多位成员…", "Write a message, or type @ anywhere to mention members…")
                            : root.tr("邀请智能体加入群聊后开始对话", "Invite agents to start the group chat")
                        placeholderTextColor: root.c.muted
                        wrapMode: TextEdit.Wrap
                        color: root.c.ink
                        background: null
                        selectByMouse: true
                        font.family: Umeko.Theme.fontFamily
                        font.pixelSize: 13 * root.scale
                        onActiveFocusChanged: Qt.callLater(root.showSuggestions)
                        onInputMethodComposingChanged: Qt.callLater(root.showSuggestions)
                        Keys.onShortcutOverride: event => {
                            if (mentionPopup.opened && !composer.inputMethodComposing
                                    && [Qt.Key_Up, Qt.Key_Down, Qt.Key_Escape, Qt.Key_Tab].includes(event.key))
                                event.accepted = true
                        }
                        onSubmitted: {
                            if (mentionPopup.opened && root.suggestions.length)
                                root.selectMention(root.suggestions[root.mentionIndex], true)
                            else root.send()
                        }
                        Keys.onPressed: event => {
                            if (composer.inputMethodComposing) return
                            if (event.matches(StandardKey.Paste) && composer.pasteFiles()) {
                                event.accepted = true
                            } else if (mentionPopup.opened && root.suggestions.length) {
                                if (event.key === Qt.Key_Escape) { mentionPopup.close(); event.accepted = true }
                                else if (event.key === Qt.Key_Tab) {
                                    root.selectMention(root.suggestions[root.mentionIndex], true)
                                    event.accepted = true
                                } else if (event.key === Qt.Key_Down || event.key === Qt.Key_Up) {
                                    const count = root.suggestions.length
                                    root.mentionIndex = (root.mentionIndex + count + (event.key === Qt.Key_Down ? 1 : -1)) % count
                                    mentionList.positionViewAtIndex(root.mentionIndex, ListView.Contain)
                                    event.accepted = true
                                }
                            }
                        }
                    }
                }
                RowLayout {
                    objectName: "groupChatDraftQuote"
                    visible: !!root.quotedMessage
                    Layout.fillWidth: true
                    spacing: 5 * root.scale
                    QuoteSummary {
                        Layout.fillWidth: true
                        summary: root.quoteLabel(root.quotedMessage)
                    }
                    ToolButton {
                        objectName: "groupChatClearQuote"
                        Layout.preferredWidth: 23 * root.scale
                        Layout.preferredHeight: 23 * root.scale
                        Accessible.name: root.tr("移除引用", "Remove quote")
                        contentItem: Umeko.Glyph { name: "x"; color: root.c.muted }
                        background: Rectangle { radius: 6 * root.scale; color: parent.hovered ? root.c.hover : "transparent" }
                        onClicked: {
                            root.quotedMessage = null
                            composer.forceActiveFocus()
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Umeko.ActionButton {
                        glyph: "smile"
                        quiet: true
                        hint: root.tr("表情", "Emoji")
                        Accessible.name: root.tr("表情", "Emoji")
                        onClicked: emojiPopup.open()
                    }
                    Umeko.ActionButton {
                        glyph: "folder"
                        quiet: true
                        hint: root.tr("发送文件", "Send file")
                        Accessible.name: root.tr("发送文件", "Send file")
                        onClicked: filePicker.open()
                    }
                    Item { Layout.fillWidth: true }
                    Umeko.ActionButton {
                        id: sendButton
                        objectName: "groupChatSend"
                        text: root.tr("发送", "Send")
                        primary: true
                        enabled: root.members.length > 0 && !!root.selectedMention && !root.sending && !root.clearing
                            && (!!composer.text.trim() || root.files.length > 0)
                        textColor: enabled ? Umeko.Theme.buttonText : root.c.muted
                        background: Rectangle {
                            radius: 8
                            color: sendButton.enabled ? root.c.accent : root.c.line
                        }
                        onClicked: root.send()
                    }
                }
            }
        }
    }

    Umeko.ChatFileDrop {
        objectName: "groupChatDropArea"
        anchors.fill: parent
        z: 5
        enabled: root.active
        chatWindow: root
        overlayName: "groupChatDropOverlay"
        mascotName: "groupChatDropMascot"
        promptText: root.tr("松开发送到群聊", "Drop to attach to the group chat")
    }

    Popup {
        id: detailsPopup
        objectName: "groupChatDetails"
        parent: detailsButton
        x: parent.width - width
        y: parent.height + 5 * root.scale
        width: Math.min(282 * root.scale, root.width - 16 * root.scale)
        padding: 10 * root.scale
        margins: 8
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        property string highlightedMember: ""

        function revealAddedMember() {
            if (!opened || !highlightedMember) return
            const index = memberRepeater.model.findIndex(member => member.id === highlightedMember)
            const item = memberRepeater.itemAt(index)
            if (!item) return
            const view = memberScroll.contentItem
            const top = item.mapToItem(view.contentItem, 0, 0).y
            if (top < view.contentY) view.contentY = top
            else if (top + item.height > view.contentY + view.height)
                view.contentY = top + item.height - view.height
        }
        onOpened: if (highlightedMember) {
            Qt.callLater(revealAddedMember)
            memberHighlight.restart()
        }
        onClosed: {
            memberHighlight.stop()
            highlightedMember = ""
        }
        Timer {
            id: memberHighlight
            interval: 2200
            onTriggered: detailsPopup.highlightedMember = ""
        }
        background: Rectangle { radius: 10; color: root.c.surface; border.color: root.c.line }
        contentItem: ColumnLayout {
            spacing: 8 * root.scale
            Caption {
                text: root.tr("群聊成员", "Group members")
                color: root.c.muted
            }
            ScrollView {
                id: memberScroll
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(memberGrid.implicitHeight, 184 * root.scale)
                contentWidth: availableWidth
                clip: true
                Flow {
                    id: memberGrid
                    width: parent.width
                    spacing: 3 * root.scale
                    Repeater {
                        id: memberRepeater
                        model: [{id: "user", name: root.displayName("user"), portrait: ""}].concat(root.mentionChoices.slice(1))
                        delegate: ItemDelegate {
                            id: memberButton
                            required property var modelData
                            objectName: "groupChatMember_" + modelData.id
                            width: 59 * root.scale
                            height: 59 * root.scale
                            padding: 3 * root.scale
                            Accessible.name: modelData.name
                            background: Rectangle {
                                radius: 6
                                color: detailsPopup.highlightedMember === memberButton.modelData.id ? root.c.accentBg
                                    : memberButton.hovered && memberButton.modelData.id !== "user" ? root.c.hover : "transparent"
                                Behavior on color { ColorAnimation { duration: 160 } }
                            }
                            contentItem: ColumnLayout {
                                spacing: 3 * root.scale
                                Avatar {
                                    Layout.alignment: Qt.AlignHCenter
                                    label: memberButton.modelData.name
                                    portrait: memberButton.modelData.portrait
                                }
                                Caption {
                                    Layout.fillWidth: true
                                    horizontalAlignment: Text.AlignHCenter
                                    text: memberButton.modelData.name
                                    font.pixelSize: 10 * root.scale
                                    color: root.c.muted
                                    elide: Text.ElideRight
                                }
                            }
                            onClicked: {
                                if (modelData.id === "user") return
                                detailsPopup.close()
                                root.openAgent(modelData.id.slice(6))
                            }
                            MouseArea {
                                id: memberContextClick
                                anchors.fill: parent
                                enabled: root.managesSessions && memberButton.modelData.id !== "user"
                                acceptedButtons: Qt.RightButton
                                onClicked: mouse => {
                                    root.managedMember = memberButton.modelData
                                    memberActions.openAt(mapToItem(memberActions.parent, mouse.x, mouse.y))
                                }
                            }
                        }
                    }
                    ItemDelegate {
                        id: addSessionMember
                        objectName: "groupChatAddMember"
                        visible: root.managesSessions
                        width: 59 * root.scale
                        height: 59 * root.scale
                        padding: 3 * root.scale
                        Accessible.name: root.tr("添加群成员", "Add group member")
                        background: Rectangle {
                            radius: 6
                            color: addSessionMember.hovered ? root.c.hover : "transparent"
                        }
                        contentItem: ColumnLayout {
                            spacing: 3 * root.scale
                            Rectangle {
                                Layout.alignment: Qt.AlignHCenter
                                implicitWidth: 32 * root.scale; implicitHeight: width
                                radius: 7; color: "transparent"; border.color: root.c.line
                                Umeko.Glyph { name: "plus"; width: 17 * root.scale; height: width; anchors.centerIn: parent }
                            }
                            Caption {
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignHCenter
                                text: root.tr("添加", "Add")
                                font.pixelSize: 10 * root.scale
                                color: root.c.muted
                            }
                        }
                        onClicked: {
                            detailsPopup.close()
                            memberPicker.begin()
                        }
                    }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: root.c.line }
            Umeko.ActionButton {
                objectName: "groupChatStartSearch"
                Layout.fillWidth: true
                glyph: "search"
                text: root.tr("查找聊天内容", "Search messages")
                quiet: true
                onClicked: {
                    detailsPopup.close()
                    root.searchMode = true
                    Qt.callLater(() => searchField.forceActiveFocus())
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: root.c.line }
            Umeko.ActionButton {
                objectName: "groupChatClearHistory"
                Layout.fillWidth: true
                glyph: "trash"
                text: root.tr("清空聊天记录", "Clear chat history")
                destructive: true
                quiet: true
                enabled: root.messages.length > 0 && !root.clearing && !root.sending
                onClicked: {
                    detailsPopup.close()
                    clearDialog.open()
                }
            }
        }
    }
    Umeko.FloatingMenu {
        id: memberActions
        objectName: "groupChatMemberActions"
        parent: root
        Umeko.ContextAction {
            objectName: "groupChatRenameMember"
            glyph: "edit"
            text: root.tr("设置群备注", "Set group nickname")
            onTriggered: {
                const id = root.managedMember?.id || ""
                detailsPopup.close()
                renameMember.begin(null, root.agentById(id).alias || "")
            }
        }
        Umeko.ContextAction {
            objectName: "groupChatRemoveMember"
            glyph: "trash"
            text: root.tr("移出群聊", "Remove from group")
            destructive: true
            onTriggered: if (root.managedMember) {
                root.request("groupChatRemoveMember", {id: root.managedMember.id.slice(6)})
                memberActions.close()
            }
        }
    }
    GroupMemberPicker {
        id: memberPicker
        candidates: root.sessionCandidates || []
        english: root.sdk.language === "en"
        onMemberSelected: sessionId => root.inviteSession(sessionId)
    }
    Popup {
        id: renameMember
        objectName: "groupChatRenameDialog"
        parent: root
        anchors.centerIn: parent
        width: Math.min(390 * root.scale, root.width - 20)
        focus: true; modal: true; padding: 16
        closePolicy: submitting ? Popup.NoAutoClose : Popup.CloseOnEscape | Popup.CloseOnPressOutside
        property var candidate: null
        property bool submitting: false
        property string errorText: ""
        background: Rectangle { radius: 12; color: root.c.surface; border.color: root.c.line }
        onOpened: { renameInput.forceActiveFocus(); renameInput.selectAll() }
        function begin(member, alias) {
            if (submitting) return
            candidate = member
            errorText = ""
            renameInput.text = member ? "" : alias
            open()
        }
        function save() {
            const id = candidate?.id || root.managedMember?.id.slice(6)
            if (!id || submitting) return
            errorText = ""
            submitting = root.request(candidate ? "groupChatAddMember" : "groupChatRenameMember",
                                      {id, alias: renameInput.text.trim()})
            if (!submitting) errorText = root.error
        }
        contentItem: ColumnLayout {
            spacing: 10 * root.scale
            Caption {
                text: root.tr("设置群昵称", "Set group nickname")
                font.weight: Font.DemiBold
            }
            Caption {
                visible: !!renameMember.candidate
                Layout.fillWidth: true
                text: renameMember.candidate?.name || ""
                textFormat: Text.PlainText
                elide: Text.ElideRight
                color: root.c.muted
            }
            Umeko.InputField {
                id: renameInput
                objectName: "groupChatRenameInput"
                Layout.fillWidth: true
                placeholderText: root.tr("留空使用会话名称", "Leave blank to use the conversation name")
                maximumLength: 80
                enabled: !renameMember.submitting
                onAccepted: renameMember.save()
            }
            Caption {
                Layout.fillWidth: true
                visible: !!renameMember.errorText
                text: renameMember.errorText
                textFormat: Text.PlainText
                color: root.c.danger
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                Umeko.ActionButton {
                    objectName: "groupChatCancelNickname"
                    text: root.tr("取消", "Cancel"); quiet: true
                    enabled: !renameMember.submitting
                    onClicked: renameMember.close()
                }
                Umeko.ActionButton {
                    objectName: "groupChatSaveNickname"
                    text: renameMember.candidate ? root.tr("加入群聊", "Join group chat") : root.tr("保存", "Save")
                    primary: true; enabled: !renameMember.submitting
                    onClicked: renameMember.save()
                }
            }
        }
    }
    Popup {
        id: clearDialog
        objectName: "groupChatClearConfirmation"
        parent: root
        anchors.centerIn: parent
        width: Math.min(325 * root.scale, root.width - 16 * root.scale)
        padding: 15 * root.scale
        modal: true
        focus: true
        closePolicy: Popup.CloseOnEscape
        background: Rectangle { radius: 10; color: root.c.surface; border.color: root.c.line }
        contentItem: ColumnLayout {
            spacing: 10 * root.scale
            Caption {
                text: root.tr("清空聊天记录？", "Clear chat history?")
                font.weight: Font.DemiBold
                font.pixelSize: 15 * root.scale
            }
            Caption {
                Layout.fillWidth: true
                text: root.tr("群聊里的消息将被永久删除。", "The messages in this group chat will be permanently deleted.")
                color: root.c.muted
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                Umeko.ActionButton {
                    objectName: "groupChatCancelClear"
                    text: root.tr("取消", "Cancel")
                    quiet: true
                    onClicked: clearDialog.close()
                }
                Umeko.ActionButton {
                    objectName: "groupChatConfirmClear"
                    text: root.tr("清空", "Clear")
                    destructive: true
                    onClicked: {
                        root.clearing = root.request("groupChatClear", {confirmed: true})
                        clearDialog.close()
                    }
                }
            }
        }
    }
    Umeko.FloatingMenu {
        id: fileMenu
        objectName: "groupChatFileMenu"
        parent: root
        Umeko.ContextAction {
            objectName: "groupChatQuoteFile"
            text: root.tr("引用", "Quote")
            glyph: "quote"
            onTriggered: root.quoteMessage(root.contextFile.message, root.contextFile.index)
        }
        Umeko.ContextAction {
            objectName: "groupChatCopyFile"
            text: root.tr("复制", "Copy")
            glyph: "copy"
            onTriggered: root.fileAction("groupChatCopyFile", root.contextFile.message.id, root.contextFile.index)
        }
        Umeko.ContextAction {
            objectName: "groupChatRevealFile"
            text: root.tr("在文件管理器中显示", "Show in file manager")
            glyph: "folder"
            onTriggered: root.fileAction("groupChatRevealFile", root.contextFile.message.id, root.contextFile.index)
        }
        Umeko.ContextAction {
            objectName: "groupChatSaveFile"
            text: root.tr("另存为…", "Save as…")
            glyph: "download"
            onTriggered: {
                const target = root.contextFile
                savePicker.attachment = target
                const filename = target.message.files[target.index].name
                savePicker.selectedFile = String(savePicker.currentFolder).replace(/\/$/, "") + "/" + encodeURIComponent(filename)
                savePicker.open()
            }
        }
    }
    Umeko.FloatingMenu {
        id: messageMenu
        objectName: "groupChatMessageMenu"
        parent: root
        Umeko.ContextAction {
            objectName: "groupChatCopySelection"
            visible: root.contextSelectedText.length > 0
            text: root.tr("复制选中内容", "Copy selection")
            glyph: "copy"
            onTriggered: root.sdk.copyText(root.contextSelectedText)
        }
        Umeko.ContextAction {
            objectName: "groupChatCopyMessage"
            text: root.contextSelectedText.length > 0
                ? root.tr("复制整条消息", "Copy message")
                : root.tr("复制", "Copy")
            glyph: "copy"
            onTriggered: root.sdk.copyText(root.messageText(root.contextMessage))
        }
        Umeko.ContextAction {
            objectName: "groupChatSelectAllMessage"
            visible: !!root.contextEditor && root.contextEditor.length > 0
            text: root.tr("全选", "Select all")
            onTriggered: {
                const editor = root.contextEditor
                if (editor) {
                    editor.forceActiveFocus()
                    editor.selectAll()
                }
            }
        }
        Umeko.ContextAction {
            objectName: "groupChatQuoteMessage"
            text: root.tr("引用", "Quote")
            glyph: "quote"
            onTriggered: root.quoteMessage(root.contextMessage)
        }
    }
    Umeko.FloatingMenu {
        id: avatarMenu
        objectName: "groupChatAvatarMenu"
        parent: root
        Umeko.ContextAction {
            objectName: "groupChatMentionAgent"
            text: "@" + (root.contextMember?.name || "")
            onTriggered: root.selectMention(root.contextMember, false)
        }
        Umeko.ContextAction {
            objectName: "groupChatPokeAgent"
            text: root.tr("拍一拍", "Poke")
            onTriggered: if (root.contextMember) root.request("groupChatPoke", {recipient: root.contextMember.id})
        }
    }
    Popup {
        id: mentionPopup
        objectName: "groupChatMentionPopup"
        parent: composerFrame
        y: -height - 5
        width: Math.min(230 * root.scale, composerFrame.width)
        padding: 5
        implicitHeight: Math.min(6, root.suggestions.length) * 35 * root.scale + 10
        background: Rectangle { radius: 10; color: root.c.surface; border.color: root.c.line }
        contentItem: ListView {
            id: mentionList
            clip: true
            model: root.suggestions
            currentIndex: root.mentionIndex
            delegate: ItemDelegate {
                id: suggestion
                required property var modelData
                required property int index
                width: ListView.view.width
                height: 35 * root.scale
                highlighted: index === root.mentionIndex
                background: Rectangle { radius: 7; color: suggestion.highlighted || suggestion.hovered ? root.c.hover : "transparent" }
                contentItem: RowLayout {
                    Avatar { label: modelData.name; portrait: modelData.portrait; implicitWidth: 22 * root.scale }
                    Caption { text: modelData.name; Layout.fillWidth: true; elide: Text.ElideRight }
                }
                onClicked: root.selectMention(modelData, true)
            }
        }
    }
    Popup {
        id: emojiPopup
        parent: composerFrame
        y: -height - 5
        padding: 5
        background: Rectangle { radius: 10; color: root.c.surface; border.color: root.c.line }
        contentItem: GridLayout {
            columns: 5
            Repeater {
                model: ["😀", "😂", "🙂", "👍", "🎉", "🤔", "❤️", "👀", "🙏", "✅"]
                delegate: Umeko.ActionButton {
                    required property string modelData
                    text: modelData
                    quiet: true
                    onClicked: { composer.insert(composer.cursorPosition, modelData); emojiPopup.close(); composer.forceActiveFocus() }
                }
            }
        }
    }
    FileDialog {
        id: filePicker
        fileMode: FileDialog.OpenFiles
        onAccepted: root.acceptChatFiles(selectedFiles.map(file => String(file)))
    }
    FileDialog {
        id: savePicker
        objectName: "groupChatSaveDialog"
        property var attachment: null
        title: root.tr("另存为", "Save as")
        fileMode: FileDialog.SaveFile
        currentFolder: StandardPaths.writableLocation(StandardPaths.DownloadLocation)
        onAccepted: root.fileAction("groupChatSaveFile", attachment.message.id, attachment.index,
                                    {destination: String(selectedFile)})
    }
}
