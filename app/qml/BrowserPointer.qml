import QtQuick
import "PidTrajectory.js" as Trajectory

// This is a sibling of the native WebView, never an element in the page.
// Its small input-transparent surface follows the viewport, including when
// the window moves between screens. All dimensions below are logical pixels.
WindowContainer {
    id: pointer
    objectName: "browserPointer"
    required property Item viewport
    property point position: Qt.point(32, 58)
    property point origin
    property point goal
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

    window: Window {
        flags: Qt.FramelessWindowHint | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint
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
