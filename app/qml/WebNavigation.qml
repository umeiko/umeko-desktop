import QtQuick

Rectangle {
    id: root
    property var browser: null
    implicitWidth: buttons.width + Theme.control(6)
    implicitHeight: Theme.control(34)
    radius: height / 2
    color: Theme.surface
    border.color: Theme.line

    component NavButton: ActionButton {
        width: Theme.control(28); height: width
        quiet: true
        opacity: enabled ? 1 : 0.22
        glyphColor: Theme.ink
        Accessible.name: hint
        background: Rectangle {
            radius: height / 2
            color: parent.down ? Theme.accentBg : parent.enabled && parent.hovered ? Theme.hover : "transparent"
        }
    }

    Row {
        id: buttons
        anchors.centerIn: parent
        NavButton {
            objectName: "webBackButton"
            glyph: "arrow-left"; hint: I18n.t("后退")
            enabled: !!root.browser && root.browser.canGoBack
            onClicked: root.browser.goBack()
        }
        NavButton {
            objectName: "webForwardButton"
            glyph: "arrow-right"; hint: I18n.t("前进")
            enabled: !!root.browser && root.browser.canGoForward
            onClicked: root.browser.goForward()
        }
        Item {
            width: Theme.control(9); height: Theme.control(28)
            Rectangle { anchors.centerIn: parent; width: 1; height: Theme.control(16); color: Theme.line }
        }
        NavButton {
            objectName: "webReloadButton"
            glyph: "refresh-cw"; hint: I18n.t("刷新")
            enabled: !!root.browser
            onClicked: { root.browser.errorMessage = ""; root.browser.reload() }
        }
    }
}
