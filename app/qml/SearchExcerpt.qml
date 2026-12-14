import QtQuick

// Keep the match in view even when the preceding text alone would fill
// the entire card. Let the following text continue on one more line.
Item {
    id: excerpt
    required property var match
    readonly property real remaining: Math.max(0, width - mark.width)
    readonly property real afterWidth: measure.advanceWidth(match.after || "")
    implicitHeight: Math.max(mark.height, tail.y + tail.implicitHeight + 1)
    FontMetrics { id: measure; font: prefix.font }
    Text {
        id: prefix
        y: 1
        width: Math.min(implicitWidth, excerpt.remaining - Math.min(excerpt.afterWidth, excerpt.remaining * 0.42))
        text: match.before || ""; elide: Text.ElideLeft; textFormat: Text.PlainText
        font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); color: Theme.ink
    }
    Rectangle {
        id: mark
        objectName: "searchHitHighlight"
        x: prefix.width
        width: Math.min(excerpt.width, keyword.implicitWidth + 4)
        height: keyword.implicitHeight + 2; radius: 4
        color: Theme.dark ? "#745324" : "#ffe9ac"
        Text {
            id: keyword; anchors.centerIn: parent
            width: Math.max(0, parent.width - 4)
            text: match.hit || ""; textFormat: Text.PlainText; elide: Text.ElideRight
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); font.weight: Font.DemiBold
            color: Theme.dark ? "#fff2c6" : "#794509"
        }
    }
    // The second line uses the card's full width, aligned with the prefix.
    Text {
        id: tail
        readonly property bool nextLine: excerpt.width - mark.x - mark.width < font.pixelSize
        y: nextLine && text ? mark.height + Theme.control(2) : 1
        x: nextLine ? 0 : mark.x + mark.width
        // Balance a short wrap instead of leaving one word on the last line.
        readonly property real fullWidth: x + excerpt.afterWidth
        width: fullWidth > excerpt.width && !nextLine
             ? Math.min(excerpt.width - x, Math.max(font.pixelSize * 2, fullWidth * 0.6 - x))
             : Math.max(0, excerpt.width - x)
        text: keyword.truncated ? "" : match.after || ""; textFormat: Text.PlainText
        font: prefix.font; color: Theme.ink
        maximumLineCount: nextLine ? 1 : 2; wrapMode: Text.Wrap; elide: Text.ElideRight
        onLineLaidOut: line => {
            if (line.number === 1) {
                line.width = excerpt.width
                line.x = -tail.x
                line.y += Theme.control(3)
            }
        }
    }
}
