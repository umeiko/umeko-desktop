import QtQuick
import "PidTrajectory.js" as Trajectory

// This is a sibling of the native WebView, never an element in the page.
// Its small input-transparent surface follows the viewport, including when
// the window moves between screens. All dimensions below are logical pixels.
WindowContainer {
    id: pointer
    objectName: "browserPointer"
    required property Item viewport
    property bool diagnosing: false
    property point position: Qt.point(32, 58)
    property point origin
    property point goal: Qt.point(32, 58)
    property var trajectory: null
    property real elapsed: 0
    readonly property bool moving: trajectory !== null
    readonly property real tipX: Math.max(0, Math.min(viewport.width, position.x))
    readonly property real tipY: Math.max(0, Math.min(viewport.height, position.y))
    parent: viewport
    z: 100
    width: Math.min(136, viewport.width)
    height: Math.min(136, viewport.height)
    x: Math.max(0, Math.min(viewport.width - width, Math.round(tipX - 68)))
    y: Math.max(0, Math.min(viewport.height - height, Math.round(tipY - 68)))

    function cancel() { trajectory = null }
    function moveTo(point) {
        origin = Qt.point(tipX, tipY)
        goal = Qt.point(point.x * viewport.width / point.width, point.y * viewport.height / point.height)
        const distance = Math.hypot(goal.x - origin.x, goal.y - origin.y)
        elapsed = 0
        if (distance < 1) { position = goal; return }
        trajectory = Trajectory.plan(0, 0, 0, distance)
    }
    function click() { pulse.restart() }

    FrameAnimation {
        running: pointer.moving
        onTriggered: {
            const plan = pointer.trajectory
            if (!plan) return
            pointer.elapsed += frameTime * 1000
            const sample = Trajectory.sample(plan, pointer.elapsed)
            if (pointer.elapsed >= 2500 || (Math.abs(plan.destination - sample[0]) < 2.8 && Math.abs(sample[1]) < 18)) {
                pointer.position = pointer.goal
                pointer.trajectory = null
                return
            }
            const t = sample[0] / plan.destination
            pointer.position = Qt.point(pointer.origin.x + t * (pointer.goal.x - pointer.origin.x),
                                        pointer.origin.y + t * (pointer.goal.y - pointer.origin.y))
        }
    }

    readonly property int overlayFlags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint
    // Like the native CUA strip, keep the label outside the target area.
    // Choose its edge once per destination so PID overshoot cannot flip it.
    WindowContainer {
        id: strip
        objectName: "browserControlStrip"
        parent: pointer.viewport
        z: 99
        visible: pointer.visible && parent.height >= 2 * height + 40 && width >= 80
        width: Math.max(0, Math.min(parent.width - 20, Math.ceil(label.implicitWidth) + 30))
        height: Math.max(Theme.control(32), Math.ceil(label.implicitHeight) + 12)
        x: Math.round((parent.width - width) / 2)
        readonly property bool avoidBottom: pointer.goal.y > parent.height - height - 84
            && pointer.goal.x > x - 68 && pointer.goal.x < x + width + 68
        y: avoidBottom ? 10 : parent.height - height - 10
        window: Window {
            flags: pointer.overlayFlags
            color: "transparent"
            Rectangle {
                anchors.fill: parent
                radius: height / 2
                color: Qt.rgba(.08, .13, .28, .97)
                Text {
                    id: label
                    anchors.centerIn: parent
                    width: Math.max(0, parent.width - 24)
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    text: "✦  " + (pointer.diagnosing ? I18n.t("Umeko · 网页诊断中") : I18n.t("Umeko · 正在操作"))
                    color: "white"
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    font.weight: Font.DemiBold
                }
            }
        }
    }

    window: Window {
        flags: pointer.overlayFlags
        color: "transparent"
        // Use the original umeko-cua native/macos artwork and CursorArt hot spot.
        Item {
            x: pointer.tipX - pointer.x
            y: pointer.tipY - pointer.y
            Rectangle {
                id: ring
                anchors.centerIn: parent
                width: 18; height: width; radius: width / 2; opacity: 0
                color: "transparent"
                border.color: "#ff709e"; border.width: 3
                ParallelAnimation {
                    id: pulse
                    NumberAnimation { target: ring; property: "width"; from: 18; to: 66; duration: 360 }
                    NumberAnimation { target: ring; property: "opacity"; from: 1; to: 0; duration: 360 }
                }
            }
            Image {
                x: pointer.tipX > pointer.viewport.width - 64 ? -58.5 : 4.5
                y: pointer.tipY > pointer.viewport.height - 64 ? -59.5 : 5.5
                width: 56; height: 56
                source: "../icons/YanamiPortrait.png"
                smooth: true; mipmap: true
            }
            Image {
                x: -2.5; y: -2.5
                width: 26; height: 26
                source: "../icons/YanamiCursor.svg"
                smooth: true
            }
        }
    }
}
