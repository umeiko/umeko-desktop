import QtQuick
import QtQuick.Controls

FocusScope {
    id: browser
    objectName: "webBrowser"
    required property bool opened
    required property bool live
    required property real headerHeight
    required property real leftInset
    signal closeRequested()
    signal controlOpenRequested()
    property int nextControlId: 0
    BrowserControl {
        id: control
        host: browser
        viewport: surface
        onOpenRequested: browser.controlOpenRequested()
    }

    // A tab owns the native page, not its (virtualized) button. Only pages
    // actually visited create a WebView. Switching never reassigns their URLs.
    property var tabs: []
    property Item current: null
    readonly property int count: tabs.length
    readonly property int currentIndex: tabs.indexOf(current)
    readonly property bool available: backend.webviewAvailable
    readonly property bool failed: !!current && (current.status === Loader.Error || !!surface.item?.errorMessage)
    readonly property int tabLimit: 16
    readonly property string blankTitle: I18n.t("新标签页")

    function focusAddress() {
        if (!opened || !available || !current) return
        address.forceActiveFocus()
        address.selectAll()
    }
    // A disappearing WebView2 child can take native focus with it. Give the
    // new address field focus immediately and check once after the handoff.
    Timer {
        id: blankTabFocus
        interval: 80
        property Item targetTab
        onTriggered: {
            if (!browser.opened || !targetTab || browser.current !== targetTab || targetTab.location
                    || address.activeFocus || !address.focus) return
            backend.activateChatWindow()
            address.forceActiveFocus()
        }
    }
    function select(tab) {
        if (!tab || tab === current) return
        blankTabFocus.stop()
        address.focus = false
        current = tab
        address.text = tab.draft !== null ? tab.draft : tab.location
        if (!tab.location) Qt.callLater(function() {
            if (current !== tab || tab.location || !opened) return
            if (Qt.platform.os === "windows") {
                backend.activateChatWindow()
                blankTabFocus.targetTab = tab
                blankTabFocus.restart()
            }
            browser.focusAddress()
        })
    }
    function addTab(url = "", title = "", origin = null) {
        if (!opened || count >= tabLimit) {
            if (opened) backend.toast(I18n.t("最多打开 16 个标签页，请先关闭一个标签页"))
            return
        }
        const tab = page.createObject(surface, {location: url, caption: title, origin: origin,
                                                controlId: "t" + (++nextControlId)})
        tabs = tabs.concat([tab])
        select(tab)
    }
    function submit(url, title, origin) {
        // Browsers add the implicit slash to bare origins after loading.
        const key = value => /^https?:\/\/[^/?#]+$/i.test(value) ? value + "/" : value
        const target = key(url)
        const match = current && key(current.location) === target ? current : tabs.find(tab => key(tab.location) === target)
        if (match) {
            if (origin) match.origin = origin
            if (match === current && match.item) {
                match.item.errorMessage = ""
                match.item.reload()
            }
            select(match)
        } else if (current && !current.location && !current.draft) {
            current.origin = origin
            navigate(url, title)
        } else addTab(url, title, origin)
    }
    function navigate(url, title = "") {
        if (!current || !url) {
            address.selectAll()
            backend.toast(I18n.t("请输入有效的 HTTP 或 HTTPS 网址"))
            return
        }
        address.focus = false
        address.text = url
        current.draft = null
        current.caption = title
        current.location = url
        if (current.item) {
            current.item.errorMessage = ""
            if (String(current.item.url) === url) current.item.reload()
            else current.item.url = url
        }
    }
    function closeTab(tab, scope = "one") {
        const index = tabs.indexOf(tab)
        if (index < 0) return
        const kept = scope === "others" ? [tab] : scope === "left" ? tabs.slice(index)
                   : scope === "right" ? tabs.slice(0, index + 1) : tabs.filter(other => other !== tab)
        if (!kept.length) { closeRequested(); return }
        const removed = tabs.filter(other => !kept.includes(other))
        if (!kept.includes(current)) select(scope === "one" ? kept[Math.min(index, kept.length - 1)] : tab)
        tabs = kept
        for (const old of removed) {
            old.active = false
            old.destroy()
        }
    }
    function step(delta) {
        if (count) select(tabs[(currentIndex + delta + count) % count])
    }
    onOpenedChanged: {
        if (opened) return
        blankTabFocus.stop()
        address.focus = false
        address.text = ""
        current = null
        const old = tabs
        tabs = []
        for (const tab of old) {
            tab.active = false
            tab.destroy()
        }
    }

    // Avoid intercepting the main chat's editing shortcuts.
    Shortcut { sequence: "Ctrl+T"; enabled: browser.live && browser.activeFocus && browser.available; onActivated: browser.addTab() }
    Shortcut { sequence: "Ctrl+W"; enabled: browser.live && browser.activeFocus; onActivated: browser.closeTab(browser.current) }
    Shortcut { sequence: "Ctrl+L"; enabled: browser.live && browser.activeFocus; onActivated: browser.focusAddress() }
    Shortcut { sequence: "Ctrl+Tab"; enabled: browser.live && browser.activeFocus; onActivated: browser.step(1) }
    Shortcut { sequence: "Ctrl+Shift+Tab"; enabled: browser.live && browser.activeFocus; onActivated: browser.step(-1) }

    readonly property color controlBlue: Theme.dark ? "#6ec6ff" : "#328af8"
    readonly property color controlViolet: Theme.dark ? "#ae9cff" : "#7957ec"
    readonly property color controlInk: Theme.dark ? "#c1ceff" : "#384cba"
    readonly property real headerSpace: Math.max(0, width - leftInset - Theme.control(28) - 18)
    readonly property Item controlTarget: control.target
    function controlled(tab) { return control.controlled(tab) }

    BrowserTabBar {
        id: strip
        host: browser
        x: browser.leftInset
        width: Math.max(0, browser.headerSpace - (activity.visible ? activity.width + 8 : 0))
        height: browser.headerHeight
    }
    // Keep the full address field available for checking the destination.
    // Compact the indicator before it crowds the tabs or their close buttons.
    Rectangle {
        id: activity
        objectName: "browserControlActivity"
        visible: control.active
        x: browser.leftInset + browser.headerSpace - width
        y: (strip.height - height) / 2
        height: Theme.control(30)
        width: stop.width + (status.visible ? status.implicitWidth + 30 : 0)
        radius: height / 2
        readonly property real budget: browser.headerSpace - (browser.count > 1 ? 254 : 164)
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: Qt.alpha(browser.controlBlue, .10) }
            GradientStop { position: 1; color: Qt.alpha(browser.controlViolet, .08) }
        }
        border.color: Qt.alpha(browser.controlViolet, .18)
        Rectangle {
            visible: status.visible
            x: 9; anchors.verticalCenter: parent.verticalCenter
            width: 12; height: width; radius: width / 2
            color: Qt.alpha(browser.controlViolet, .16)
            Rectangle {
                anchors.centerIn: parent
                width: 6; height: width; radius: width / 2
                color: browser.controlViolet
            }
        }
        Text {
            id: status
            x: 24; anchors.verticalCenter: parent.verticalCenter
            visible: activity.budget >= implicitWidth + 30 + stop.fullWidth
            text: I18n.t("操作中")
            color: browser.controlInk
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); font.weight: Font.DemiBold
        }
        ActionButton {
            id: stop
            objectName: "stopBrowserControl"
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            height: parent.height
            readonly property int fullWidth: Math.ceil(stopText.implicitWidth) + 34
            width: activity.budget >= fullWidth ? fullWidth : Math.min(height, 36)
            hint: I18n.t("停止网页操作")
            Accessible.name: hint
            onClicked: control.bridge.stop()
            background: Rectangle {
                radius: height / 2
                color: stop.hovered || stop.visualFocus ? Qt.alpha(Theme.danger, .13) : "transparent"
                Rectangle {
                    visible: status.visible
                    height: parent.height * .48; width: 1
                    anchors.verticalCenter: parent.verticalCenter
                    color: Qt.alpha(browser.controlViolet, .22)
                }
            }
            contentItem: Item {
                Row {
                    anchors.centerIn: parent; spacing: 6
                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter
                        width: 9; height: width; radius: 2
                        color: Theme.danger
                    }
                    Text {
                        id: stopText
                        visible: stop.width >= stop.fullWidth
                        text: I18n.t("停止"); color: Theme.danger
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); font.weight: Font.DemiBold
                    }
                }
            }
        }
    }
    Row {
        id: toolbar
        x: 9; y: strip.height; spacing: 8; height: Theme.control(44)
        WebNavigation { id: navigation; browser: surface.item }
        TextField {
            id: address
            objectName: "webAddress"
            width: Math.max(0, browser.width - toolbar.x * 2 - navigation.width - toolbar.spacing)
            height: navigation.height
            enabled: browser.available
            placeholderText: I18n.t("输入网址")
            Accessible.name: placeholderText
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11, visible)
            color: Theme.ink; placeholderTextColor: Theme.muted; leftPadding: 11; rightPadding: 11
            selectByMouse: true
            activeFocusOnPress: false
            persistentSelection: addressMenu.visible
            selectionColor: Theme.selectionBg; selectedTextColor: Theme.selectionText
            background: Rectangle { radius: height / 2; color: Theme.bg; border.color: address.activeFocus ? Theme.accent : Theme.line }
            onTextEdited: if (browser.current) browser.current.draft = text
            onActiveFocusChanged: if (activeFocus && (focusReason === Qt.TabFocusReason || focusReason === Qt.BacktabFocusReason)) selectAll()
            // A first click selects the URL on release. Native text editing
            // keeps the caret, drag range and double-click word selection.
            TapHandler {
                acceptedButtons: Qt.LeftButton
                gesturePolicy: TapHandler.DragThreshold
                property bool firstClick: false
                onPressedChanged: if (pressed) {
                    firstClick = !address.activeFocus && point.modifiers === Qt.NoModifier
                    address.forceActiveFocus(Qt.MouseFocusReason)
                }
                onTapped: {
                    const triple = tapCount === 3
                    if (triple || firstClick) Qt.callLater(function() {
                        if (address.activeFocus && (triple || address.selectionStart === address.selectionEnd))
                            address.selectAll()
                    })
                }
            }
            ContextMenu.menu: TextEditMenu {
                id: addressMenu
                field: address
                popupType: Popup.Window
            }
            onAccepted: browser.navigate(backend.normalizeWebUrl(text))
            Keys.onShortcutOverride: event => {
                if (event.key === Qt.Key_Escape) event.accepted = true
            }
            Keys.onEscapePressed: {
                if (browser.current) browser.current.draft = null
                text = browser.current?.location || ""
                focus = false
            }
        }
    }
    Rectangle { x: 1; y: toolbar.y + toolbar.height; width: parent.width - 1; height: 1; color: Theme.line }
    Rectangle {
        x: 1; y: toolbar.y + toolbar.height; height: 2; color: Theme.accent
        width: surface.item ? (parent.width - 1) * surface.item.loadProgress / 100 : 0
        visible: !!surface.item?.loading
    }
    // On WKWebView and WebView2 the page sits above every QML item.
    // Paint exclusively in a fixed gutter so switching control never resizes it.
    Rectangle {
        id: controlFrame
        objectName: "browserControlFrame"
        visible: control.currentControlled && browser.opened && !browser.failed
        anchors.fill: surface; anchors.margins: -4
        radius: 9
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: browser.controlBlue }
            GradientStop { position: .48; color: Theme.dark ? "#9cabff" : "#6867fc" }
            GradientStop { position: 1; color: browser.controlViolet }
        }
        Rectangle {
            anchors.fill: parent; anchors.margins: -2
            radius: parent.radius + 2
            color: "transparent"
            border.color: Qt.alpha(browser.controlViolet, .12); border.width: 2
        }
        Rectangle {
            anchors.fill: parent; anchors.margins: 2
            radius: parent.radius - 2
            color: Theme.surface
        }
    }
    Item {
        id: surface
        objectName: "webSurfaceLoader"
        readonly property Item item: browser.current?.item ?? null
        anchors.left: parent.left; anchors.leftMargin: 6; anchors.right: parent.right; anchors.rightMargin: 12
        anchors.top: toolbar.bottom; anchors.topMargin: 7; anchors.bottom: parent.bottom; anchors.bottomMargin: 12
        visible: browser.live && !browser.failed
    }
    Component {
        id: page
        Loader {
            id: tab
            anchors.fill: parent
            required property string controlId
            property string location: ""
            property string caption: ""
            property var origin: null
            property var draft: null
            readonly property string label: item?.title || caption || location || browser.blankTitle
            visible: browser.current === tab
            active: false
            source: "WebSurface.qml"
            // WebView2 needs a settled, visible native parent on first load.
            Timer {
                interval: 0
                running: browser.live && browser.available && tab.visible && !!tab.location && !tab.active
                onTriggered: tab.active = true
            }
            onLoaded: {
                item.openLinksInTabs = true
                item.url = location
            }
            Connections {
                target: tab.item
                function onUrlChanged() {
                    const url = String(tab.item.url)
                    if (!url || url === "about:blank") return
                    tab.location = url
                    if (browser.current === tab && tab.draft === null) address.text = url
                }
                function onNewTabRequested(url) {
                    if (browser.current === tab && browser.live) browser.addTab(url, "", tab.origin)
                }
            }
        }
    }
    Column {
        visible: browser.live && !!browser.current && !browser.current.location
        anchors.centerIn: surface
        width: Math.min(surface.width - 36, 350)
        spacing: Theme.control(10)
        StyledIcon {
            anchors.horizontalCenter: parent.horizontalCenter
            width: Theme.icon(42); height: width
            assetName: "widget-browser"
        }
        Text {
            width: parent.width; horizontalAlignment: Text.AlignHCenter
            text: I18n.t("网页浏览器"); color: Theme.ink
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold
        }
        Text {
            width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
            text: browser.available ? I18n.t("在上方输入网址，或打开聊天中的链接")
                : backend.desktopSettings.webDisplay === "external"
                    ? I18n.t("请将网页打开方式改为内置网页预览，并重启 Umeko。")
                    : I18n.t("网页预览组件尚未安装或无法加载")
            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
        }
    }
    Item {
        objectName: "webLoadError"
        anchors.fill: surface
        visible: browser.live && browser.failed
        Column {
            anchors.centerIn: parent; width: Math.max(0, Math.min(parent.width - 48, 420)); spacing: 16
            Text { font.family: Theme.fontFamily; width: parent.width; text: I18n.t("网页加载失败"); color: Theme.ink; font.pixelSize: Theme.font(15, visible); wrapMode: Text.Wrap }
            Text { font.family: Theme.fontFamily; width: parent.width; textFormat: Text.PlainText; text: surface.item ? surface.item.errorMessage : I18n.t("网页组件加载失败，请重新安装最新版本。"); color: Theme.muted; font.pixelSize: Theme.font(12, visible); wrapMode: Text.WrapAnywhere }
            ActionButton {
                objectName: "retryWebLoadButton"; text: I18n.t("重试"); glyph: "refresh-cw"
                onClicked: {
                    if (surface.item) { surface.item.errorMessage = ""; surface.item.reload() }
                    else if (browser.current) browser.current.active = false
                }
            }
        }
    }
}
