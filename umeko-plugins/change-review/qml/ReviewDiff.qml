pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../app/qml" as Umeko

ListView {
    id: diff
    required property var review
    readonly property real s: review.s
    readonly property real gutter: Math.max(27 * s, (review.lineDigits + 1) * 7.5 * s)
    objectName: "changeReviewDiff"
    clip: true
    model: review.lines
    boundsBehavior: Flickable.StopAtBounds
    contentWidth: Math.max(width, metrics.advanceWidth("0") * review.lineColumns + 2 * gutter + 45 * s)
    FontMetrics { id: metrics; font.family: Umeko.Theme.monoFont; font.pixelSize: Umeko.Theme.font(12) }
    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
    ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
    onModelChanged: { contentX = 0; contentY = 0 }

    component CodeText: Text {
        textFormat: Text.PlainText
        font.family: Umeko.Theme.monoFont
        font.pixelSize: Umeko.Theme.font(12)
        verticalAlignment: Text.AlignVCenter
        height: parent.height
        color: Umeko.Theme.ink
    }
    component NumberLabel: CodeText {
        width: diff.gutter; font.pixelSize: Umeko.Theme.font(10)
        horizontalAlignment: Text.AlignRight; rightPadding: 5 * diff.s
        color: Umeko.Theme.muted
    }
    delegate: Rectangle {
        id: line
        required property var modelData
        readonly property bool addition: modelData.kind === "add"
        readonly property bool removal: modelData.kind === "remove"
        readonly property bool meta: modelData.kind === "meta"
        readonly property color tone: addition ? diff.review.addInk : removal ? diff.review.removeInk : Umeko.Theme.muted
        width: diff.contentWidth; height: Umeko.Theme.control(meta ? 29 : 23)
        color: addition || removal ? Qt.alpha(tone, Umeko.Theme.dark ? 0.16 : 0.085)
            : meta ? Umeko.Theme.sidebar : "transparent"
        Row {
            height: parent.height
            NumberLabel { visible: !line.meta; text: line.modelData.oldNumber }
            NumberLabel { visible: !line.meta; text: line.modelData.newNumber }
            Rectangle { visible: !line.meta; width: 1; height: parent.height; color: Umeko.Theme.line }
            CodeText {
                visible: !line.meta
                width: 22 * diff.s; horizontalAlignment: Text.AlignHCenter
                text: line.addition ? "+" : line.removal ? "−" : ""
                color: line.tone; font.bold: true
            }
            CodeText {
                leftPadding: line.meta ? 14 * diff.s : 0
                text: line.meta ? line.modelData.text : line.modelData.text.slice(1)
                color: line.meta ? Umeko.Theme.muted : Umeko.Theme.ink
                font.pixelSize: Umeko.Theme.font(line.meta ? 11 : 12)
            }
        }
        MouseArea {
            anchors.fill: parent; acceptedButtons: Qt.RightButton
            onClicked: event => diff.review.contextMenuAt(line, event.x, event.y, diff.review.diffEntry)
        }
    }
}
