import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

FocusScope {
    id: root
    objectName: "conversationSearch"
    property var service: backend.chatSearch
    property bool filtersOpen: false
    property string validationError: ""
    property string searchedContext: ""
    readonly property bool compactHeader: width < Theme.control(235)
    readonly property bool stackOptions: width < Theme.control(143)
    // Cowork searches every conversation of its instances; the Cowork home
    // has no open conversation, so it offers only that scope.
    readonly property bool coworkScope: backend.cowork.active
    readonly property bool coworkHome: coworkScope && !backend.cowork.activeRole
    readonly property string scopeId: scope.currentIndex <= 0 ? "global"
                                    : !coworkScope && scope.currentIndex === 1 ? "project" : "session"
    readonly property string scopeHint: scopeId === "session" ? I18n.t("在当前会话的正文中搜索")
                                      : coworkScope ? I18n.t("在全部 Cowork 会话的正文中搜索")
                                      : scopeId === "project" ? I18n.t("在当前项目的聊天正文中搜索")
                                      : I18n.t("在所有项目的聊天正文中搜索")
    onCoworkScopeChanged: scope.currentIndex = 0
    onCoworkHomeChanged: if (coworkHome) scope.currentIndex = 0
    signal backRequested()
    signal dismissRequested()
    signal resultRequested(int row)
    signal newChatRequested()
    function contextKey() {
        const target = scopeId === "project" ? backend.workspacePath : scopeId === "session" ? backend.activeSession : ""
        return (coworkScope ? "cowork:" : "coding:") + scopeId + ":" + target
    }
    // The Cowork launcher entry always searches every Cowork conversation with
    // the launcher text, even when empty, with fresh filters.
    function openFromLauncher(text) {
        includeInput.clear(); excludeInput.clear(); sinceInput.clear(); untilInput.clear()
        scope.currentIndex = 0; role.currentIndex = 0; validationError = ""
        matchCase.checked = false
        wholeWord.checked = false
        regex.checked = false
        searchInput.text = text || ""
        debounce.stop()
        searchedContext = ""
        results.currentIndex = -1
        if (!searchInput.text.trim()) service.clear()
    }
    function focusSearch() {
        if (!searchInput.text.trim()) scope.currentIndex = 0
        else if (searchedContext !== contextKey()) execute()
        searchInput.forceActiveFocus(); searchInput.selectAll()
    }
    function reset() {
        debounce.stop(); searchInput.clear(); includeInput.clear(); excludeInput.clear()
        sinceInput.clear(); untilInput.clear(); scope.currentIndex = 0; role.currentIndex = 0
        validationError = ""; service.clear(); results.currentIndex = -1
    }
    function execute() {
        debounce.stop(); validationError = ""
        searchedContext = contextKey()
        const since = sinceInput.text.trim() ? Date.parse(sinceInput.text.trim() + "T00:00:00") : 0
        const until = untilInput.text.trim() ? Date.parse(untilInput.text.trim() + "T23:59:59.999") : 0
        if (isNaN(since) || isNaN(until) || since && until && since > until) {
            validationError = I18n.t("请填写有效日期：YYYY-MM-DD"); service.cancel(); return
        }
        results.currentIndex = -1
        service.search(searchInput.text, {caseSensitive: matchCase.checked, wholeWord: wholeWord.checked,
            regex: regex.checked, scope: scopeId,
            role: role.currentIndex === 1 ? "user" : role.currentIndex === 2 ? "assistant" : "",
            include: includeInput.text, exclude: excludeInput.text, since: since, until: until})
    }
    function activate(row) {
        const item = service.item(row)
        if (!item.kind) return
        if (item.kind === "session") service.toggle(item.sessionId)
        else { debounce.stop(); root.resultRequested(row) }
    }
    function move(delta) {
        if (debounce.running) { execute(); return }
        if (!results.count) return
        results.currentIndex = Math.max(0, Math.min(results.count - 1, results.currentIndex + delta))
        results.positionViewAtIndex(results.currentIndex, ListView.Contain)
    }
    Keys.onEscapePressed: event => { root.dismissRequested(); event.accepted = true }
    Keys.onDownPressed: event => { move(1); event.accepted = true }
    Keys.onUpPressed: event => { move(-1); event.accepted = true }
    Keys.onReturnPressed: event => { activate(results.currentIndex); event.accepted = true }
    Timer { id: debounce; interval: 150; onTriggered: root.execute() }

    component SearchAction: ActionButton {
        implicitWidth: Theme.control(23); implicitHeight: Theme.control(23)
        width: Theme.control(23); height: Theme.control(23); quiet: true
        background: Rectangle { radius: 6; color: parent.down || parent.checked ? Theme.accentBg : parent.hovered ? Theme.hover : "transparent"; border.color: parent.checked ? Theme.accent : "transparent" }
    }
    component SearchField: TextField { font.family: Theme.fontFamily;
        height: Theme.control(30); font.pixelSize: Theme.font(12, visible); color: Theme.ink
        selectByMouse: true; selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
        leftPadding: 9; rightPadding: 9; placeholderTextColor: Theme.muted
        background: Rectangle { radius: 7; color: Theme.surface; border.color: parent.activeFocus ? Theme.accent : Theme.line }
        onTextEdited: { results.currentIndex = -1; debounce.restart() }
        onAccepted: root.execute()
    }
    component SearchCombo: ComboBox {
        id: combo; implicitHeight: Theme.control(30); font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
        background: Rectangle { radius: 7; color: Theme.surface; border.color: combo.activeFocus ? Theme.accent : Theme.line }
        indicator: Glyph { name: "chevron-down"; width: Theme.icon(12); height: width; x: combo.width-width-6; y: (combo.height-height)/2 }
        contentItem: Text { leftPadding: 7; rightPadding: Theme.icon(18)+5; text: combo.displayText; font: combo.font; color: Theme.ink; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
        delegate: ItemDelegate { required property var modelData; required property int index; width: combo.width; height: Theme.control(28); highlighted: combo.highlightedIndex === index
            contentItem: Text { text: modelData; font: combo.font; color: Theme.ink; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
            background: Rectangle { radius: 2; color: parent.highlighted || parent.hovered ? Theme.accentBg : "transparent" }
        }
        popup: Popup { y: combo.height+2; width: combo.width; padding: 4; implicitHeight: Math.min(contentItem.implicitHeight+8,300)
            background: Rectangle { radius: 4; color: Theme.surface; border.color: Theme.line }
            contentItem: ListView { clip: true; implicitHeight: contentHeight; model: combo.popup.visible ? combo.delegateModel : null; currentIndex: combo.highlightedIndex; ScrollIndicator.vertical: ScrollIndicator {} }
        }
    }
    RowLayout {
        id: header; x: 12; y: 10; width: parent.width - 24; height: Theme.control(30); spacing: 1
        SearchAction { objectName: "searchBackButton"; glyph: "arrow-left"; hint: I18n.t("返回并清空搜索"); onClicked: { root.reset(); root.backRequested() } }
        Text { font.family: Theme.fontFamily; text: root.compactHeader ? I18n.t("搜索") : I18n.t("搜索会话"); color: Theme.ink; font.pixelSize: Theme.font(13, visible); font.weight: Font.DemiBold; Layout.fillWidth: true; elide: Text.ElideRight; leftPadding: 5 }
        SearchAction { id: refresh; objectName: "searchRefreshButton"; visible: !root.stackOptions; glyph: root.service.busy ? "stop" : "refresh-cw"; hint: root.service.busy ? I18n.t("停止搜索") : I18n.t("重新搜索"); onClicked: root.service.busy ? root.service.cancel() : root.execute() }
        SearchAction { objectName: "searchClearButton"; visible: !root.compactHeader; glyph: "x"; hint: I18n.t("清空搜索结果"); onClicked: { root.reset(); root.focusSearch() } }
        SearchAction { objectName: "searchCollapseButton"; visible: !root.compactHeader; glyph: "layers"; hint: I18n.t("展开或折叠全部会话"); onClicked: root.service.collapseAll() }
        SearchAction { objectName: "searchNewChatButton"; visible: !root.compactHeader; glyph: "plus"; hint: I18n.t("新建会话") + " · Ctrl+N"; onClicked: root.newChatRequested() }
        SearchAction { visible: root.compactHeader; glyph: "more"; onClicked: headerMenu.open()
            Menu { id: headerMenu
                MenuItem { visible: root.stackOptions; height: visible ? implicitHeight : 0; text: refresh.hint; onTriggered: refresh.clicked() }
                MenuItem { text: I18n.t("清空搜索结果"); onTriggered: { root.reset(); root.focusSearch() } }
                MenuItem { text: I18n.t("展开或折叠全部会话"); onTriggered: root.service.collapseAll() }
                MenuItem { text: I18n.t("新建会话") + " · Ctrl+N"; onTriggered: root.newChatRequested() }
            }
        }
    }
    Column {
        id: controls; x: 12; y: header.y + header.height + 6; width: parent.width - 24; spacing: 7
        Item {
            width: parent.width; height: Theme.control(34) + (root.stackOptions ? switches.height + 3 : 0)
            SearchField {
                id: searchInput; objectName: "conversationSearchInput"; width: parent.width; height: Theme.control(34)
                placeholderText: I18n.t("搜索"); rightPadding: root.stackOptions ? 9 : switches.width + 5
                Keys.onReturnPressed: event => { if (!debounce.running && results.currentIndex >= 0) root.activate(results.currentIndex); else root.execute(); event.accepted = true }
            }
            Row {
                id: switches; anchors.right: parent.right; anchors.rightMargin: 2; y: root.stackOptions ? searchInput.height + 3 : (searchInput.height - height)/2; spacing: 1
                SearchAction { id: matchCase; objectName: "searchMatchCase"; checkable: true; hint: I18n.t("区分大小写"); onToggled: debounce.restart(); contentItem: Text { font.family: Theme.fontFamily; text: "Aa"; color: Theme.ink; font.pixelSize: Theme.font(11, visible); horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter } }
                SearchAction { id: wholeWord; objectName: "searchWholeWord"; checkable: true; hint: I18n.t("全词匹配"); onToggled: debounce.restart(); contentItem: Text { font.family: Theme.fontFamily; text: "ab"; font.underline: true; color: Theme.ink; font.pixelSize: Theme.font(11, visible); horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter } }
                SearchAction { id: regex; objectName: "searchRegex"; checkable: true; hint: I18n.t("使用正则表达式"); onToggled: debounce.restart(); contentItem: Text { text: ".*"; color: Theme.ink; font.pixelSize: Theme.font(12, visible); font.family: "monospace"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter } }
            }
        }
        RowLayout {
            width: parent.width; spacing: 5
            SearchCombo {
                id: scope; objectName: "searchScope"; Layout.fillWidth: true
                model: root.coworkHome ? [I18n.t("全部 Cowork 会话")]
                     : root.coworkScope ? [I18n.t("全部 Cowork 会话"), I18n.t("当前会话")]
                     : [I18n.t("全局"), I18n.t("当前项目"), I18n.t("当前会话")]
                onActivated: debounce.restart()
            }
            SearchAction { objectName: "searchFiltersButton"; glyph: "sliders"; checked: root.filtersOpen; hint: I18n.t("搜索筛选"); onClicked: root.filtersOpen = !root.filtersOpen }
        }
        Column {
            width: parent.width; spacing: 6; visible: root.filtersOpen
            Text { font.family: Theme.fontFamily; text: I18n.t("包含的会话"); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
            SearchField { id: includeInput; objectName: "searchInclude"; width: parent.width; placeholderText: I18n.t("会话标题，逗号分隔") }
            Text { font.family: Theme.fontFamily; text: I18n.t("排除的会话"); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
            SearchField { id: excludeInput; objectName: "searchExclude"; width: parent.width; placeholderText: I18n.t("会话标题，逗号分隔") }
            SearchCombo { id: role; objectName: "searchRole"; width: parent.width; model: [I18n.t("所有角色"),I18n.t("用户"),I18n.t("助手")]; onActivated: debounce.restart() }
            Row { width: parent.width; spacing: 5
                SearchField { id: sinceInput; objectName: "searchSince"; width: (parent.width-5)/2; placeholderText: I18n.t("开始日期") }
                SearchField { id: untilInput; objectName: "searchUntil"; width: (parent.width-5)/2; placeholderText: I18n.t("结束日期") }
            }
        }
        Row {
            width: parent.width; spacing: 6; visible: root.service.busy
            ActivitySpinner { width: Theme.icon(13); height: Theme.icon(13); anchors.verticalCenter: parent.verticalCenter }
            Text { font.family: Theme.fontFamily; text: root.service.phase === "preparing" ? I18n.t("正在读取会话…") : I18n.t("正在搜索…"); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
        }
        Text { font.family: Theme.fontFamily;
            width: parent.width; wrapMode: Text.Wrap; color: root.validationError || root.service.error ? Theme.danger : Theme.muted; font.pixelSize: Theme.font(10, visible)
            text: {
                if (root.validationError || root.service.error) return root.validationError || I18n.t(root.service.error)
                if (root.service.phase === "stopped") return I18n.t("搜索已停止")
                if (root.service.count > 0) {
                    const summary = root.stackOptions ? I18n.t("会话 %1 · 匹配 %2") : I18n.t("%1 个会话 · %2 处匹配")
                    return summary.arg(root.service.conversationCount).arg(root.service.count)
                }
                return !root.service.busy && root.service.query ? I18n.t("未找到匹配结果") : root.scopeHint
            }
        }
        Text { font.family: Theme.fontFamily; width: parent.width; wrapMode: Text.Wrap; visible: root.service.limitHit; text: I18n.t("已达到 20,000 条结果上限，请缩小搜索范围"); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
        Text { font.family: Theme.fontFamily; width: parent.width; wrapMode: Text.Wrap; visible: root.service.skipped > 0; text: I18n.t("部分会话暂时无法读取，请刷新重试"); color: Theme.muted; font.pixelSize: Theme.font(10, visible) }
    }
    ListView {
        id: results; objectName: "conversationSearchResults"
        x: controls.x; width: controls.width
        anchors.top: controls.bottom; anchors.topMargin: 6; anchors.bottom: parent.bottom; anchors.bottomMargin: 8
        model: root.service; clip: true; currentIndex: -1; boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        delegate: ConversationSearchResult {
            width: results.width
            selected: results.currentIndex === index
            onChosen: row => { results.currentIndex = row; root.activate(row) }
        }
    }
}
