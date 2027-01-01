import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Window {
    id: root
    objectName: "desktopPetSoulWindow"
    required property var pet
    width: Math.min(660 * Theme.fontScale, Screen.desktopAvailableWidth - 48)
    height: Math.min(750 * Theme.fontScale, Screen.desktopAvailableHeight - 64)
    minimumWidth: 500
    minimumHeight: 520
    title: I18n.t("人格管理")
    color: Theme.settingsBg
    flags: Qt.Window | Qt.FramelessWindowHint | (pet.config.alwaysOnTop ? Qt.WindowStaysOnTopHint : 0)
    transientParent: null

    property alias currentTab: panel.currentTab
    readonly property var snap: panel.snap
    function present() {
        panel.refresh(false)
        show()
        raise()
        requestActivate()
    }
    Component.onCompleted: Qt.callLater(present)

    // Window Titlebar
    Item {
        id: chrome
        objectName: "desktopPetSoulTitleBar"
        width: parent.width
        height: 38 * Theme.fontScale
        TitleBarDrag { anchors.fill: parent; targetWindow: root }
        Row {
            anchors.left: parent.left
            anchors.leftMargin: 20 * Theme.fontScale
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8
            Text {
                text: "Umeko · " + I18n.t("人格管理")
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, true)
                color: Theme.settingsInk
                font.weight: Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
            }
            Rectangle {
                radius: 999
                color: root.snap.degraded ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.14) : Theme.settingsSurface
                border.color: Theme.settingsLine
                implicitWidth: engineLbl.implicitWidth + 14
                implicitHeight: 20
                anchors.verticalCenter: parent.verticalCenter
                Text {
                    id: engineLbl
                    anchors.centerIn: parent
                    text: root.snap.degraded ? I18n.t("Python 降级模式") : I18n.t("Rust 原生引擎")
                    color: root.snap.degraded ? Theme.danger : Theme.settingsMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(10, true)
                }
            }
        }
        Row {
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            spacing: 0
            WindowControlButton { objectName: "desktopPetSoulMinimize"; operation: "minimize"; width: 42; height: parent.height; hint: I18n.t("最小化"); onClicked: root.showMinimized() }
            WindowControlButton { objectName: "desktopPetSoulClose"; operation: "close"; width: 42; height: parent.height; hint: I18n.t("关闭"); onClicked: root.close() }
        }
    }

    DesktopPetSoulPanel {
        id: panel
        pet: root.pet
        anchors { top: chrome.bottom; bottom: parent.bottom; left: parent.left; right: parent.right }
        anchors.margins: 16 * Theme.fontScale
    }

    Rectangle { anchors.fill: parent; color: "transparent"; border.color: Theme.settingsLine; z: 30 }
    WindowResizeHandles { anchors.fill: parent; targetWindow: root; z: 100 }
}
