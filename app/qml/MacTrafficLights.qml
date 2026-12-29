import QtQuick
import QtQuick.Controls

Item {
    id: root
    property bool activeWindow: true
    property bool maximized: false
    signal closeClicked()
    signal minimizeClicked()
    signal maximizeClicked()

    readonly property bool groupHovered: hoverZone.hovered || closeBtn.hovered || minBtn.hovered || maxBtn.hovered
    implicitWidth: row.implicitWidth
    implicitHeight: 20

    HoverHandler { id: hoverZone }

    component TrafficLight: AbstractButton {
        id: btn
        property color activeFill: "#ff5f57"
        property color activeBorder: "#e0443e"
        property color pressedFill: "#bf4943"
        property color symbolColor: "#4d0000"
        property string hint: ""
        property string kind: "close"

        width: 12; height: 12
        hoverEnabled: true
        focusPolicy: Qt.TabFocus
        Accessible.name: hint
        HoverHandler { cursorShape: Qt.PointingHandCursor }

        readonly property bool colored: root.activeWindow || root.groupHovered
        background: Rectangle {
            radius: width / 2
            color: btn.down ? btn.pressedFill
                 : btn.colored ? btn.activeFill
                 : (Theme.dark ? "#3e4240" : "#d4d6d9")
            border.width: 0.75
            border.color: btn.visualFocus ? Theme.accent
                        : btn.colored ? btn.activeBorder
                        : (Theme.dark ? "#4f5451" : "#c1c4c8")
        }

        contentItem: Item {
            visible: root.groupHovered
            opacity: btn.down ? 0.95 : 0.78

            // Close: crisp diagonal X
            Item {
                visible: btn.kind === "close"
                anchors.centerIn: parent
                width: 6; height: 6
                Rectangle {
                    anchors.centerIn: parent
                    width: 7.5; height: 1.25; radius: 0.6
                    rotation: 45; antialiasing: true
                    color: btn.symbolColor
                }
                Rectangle {
                    anchors.centerIn: parent
                    width: 7.5; height: 1.25; radius: 0.6
                    rotation: -45; antialiasing: true
                    color: btn.symbolColor
                }
            }

            // Minimize: horizontal minus bar
            Rectangle {
                visible: btn.kind === "minimize"
                anchors.centerIn: parent
                width: 7; height: 1.3; radius: 0.65
                color: btn.symbolColor
            }

            // Maximize / Zoom: crisp macOS plus/expand mark
            Item {
                visible: btn.kind === "maximize"
                anchors.centerIn: parent
                width: 7; height: 7
                // Opposing corner triangles / plus-style zoom glyph
                Canvas {
                    id: zoomCanvas
                    anchors.fill: parent
                    property bool isMax: root.maximized
                    property color ink: btn.symbolColor
                    onIsMaxChanged: requestPaint()
                    onInkChanged: requestPaint()
                    onVisibleChanged: if (visible) requestPaint()
                    onPaint: {
                        const ctx = getContext("2d")
                        ctx.clearRect(0, 0, width, height)
                        ctx.fillStyle = ink
                        if (!isMax) {
                            // Two outward-pointing triangles (top-left and bottom-right)
                            ctx.beginPath()
                            ctx.moveTo(0.8, 0.8); ctx.lineTo(4.6, 0.8); ctx.lineTo(0.8, 4.6)
                            ctx.closePath(); ctx.fill()
                            ctx.beginPath()
                            ctx.moveTo(6.2, 6.2); ctx.lineTo(2.4, 6.2); ctx.lineTo(6.2, 2.4)
                            ctx.closePath(); ctx.fill()
                        } else {
                            // Two inward-pointing triangles (restore)
                            ctx.beginPath()
                            ctx.moveTo(3.3, 3.3); ctx.lineTo(0.4, 3.3); ctx.lineTo(3.3, 0.4)
                            ctx.closePath(); ctx.fill()
                            ctx.beginPath()
                            ctx.moveTo(3.7, 3.7); ctx.lineTo(6.6, 3.7); ctx.lineTo(3.7, 6.6)
                            ctx.closePath(); ctx.fill()
                        }
                    }
                }
            }
        }

        HoverTip { active: btn.hovered && !btn.down; text: btn.hint }
    }

    Row {
        id: row
        anchors.verticalCenter: parent.verticalCenter
        spacing: 8

        TrafficLight {
            id: closeBtn
            objectName: "macCloseToTrayButton"
            kind: "close"
            activeFill: "#ff5f57"; activeBorder: "#e0443e"; pressedFill: "#bf4943"; symbolColor: "#4d0000"
            hint: I18n.t("收起到托盘")
            onClicked: root.closeClicked()
        }
        TrafficLight {
            id: minBtn
            objectName: "macMinimizeWindowButton"
            kind: "minimize"
            activeFill: "#febc2e"; activeBorder: "#d89e24"; pressedFill: "#d49a1e"; symbolColor: "#784200"
            hint: I18n.t("最小化")
            onClicked: root.minimizeClicked()
        }
        TrafficLight {
            id: maxBtn
            objectName: "macMaximizeWindowButton"
            kind: "maximize"
            activeFill: "#28c840"; activeBorder: "#1aab29"; pressedFill: "#1f9a31"; symbolColor: "#005c00"
            hint: root.maximized ? I18n.t("退出全屏") : I18n.t("全屏")
            onClicked: root.maximizeClicked()
        }
    }
}
