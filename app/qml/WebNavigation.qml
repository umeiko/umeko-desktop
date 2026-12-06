import QtQuick

Row {
    id: root
    property var browser: null
    spacing: 3

    ActionButton {
        objectName: "webBackButton"
        width: Theme.control(29); height: Theme.control(30); quiet: true; glyph: "arrow-left"
        enabled: !!root.browser && root.browser.canGoBack
        hint: I18n.t("后退"); Accessible.name: hint
        onClicked: root.browser.goBack()
    }
    ActionButton {
        objectName: "webForwardButton"
        width: Theme.control(29); height: Theme.control(30); quiet: true; glyph: "arrow-right"
        enabled: !!root.browser && root.browser.canGoForward
        hint: I18n.t("前进"); Accessible.name: hint
        onClicked: root.browser.goForward()
    }
    ActionButton {
        objectName: "webReloadButton"
        width: Theme.control(29); height: Theme.control(30); quiet: true; glyph: "refresh-cw"
        enabled: !!root.browser
        hint: I18n.t("刷新"); Accessible.name: hint
        onClicked: { root.browser.errorMessage = ""; root.browser.reload() }
    }
}
