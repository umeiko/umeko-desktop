import QtQuick
import QtQuick.Layouts

// Keep the intrinsic widths of the buttons, even between layout passes when
// the pane narrows or translated labels change. Only the number of rows varies.
GridLayout {
    id: grid
    required property real availableWidth
    columnSpacing: 4
    rowSpacing: 2
    Layout.alignment: Qt.AlignLeft
    columns: {
        const widths = []
        for (const item of children) {
            if (item.visible) widths.push(Math.ceil(item.implicitWidth))
        }
        for (let n = widths.length; n > 1; --n) {
            const sizes = Array(n).fill(0)
            for (let i = 0; i < widths.length; ++i)
                sizes[i % n] = Math.max(sizes[i % n], widths[i])
            if (sizes.reduce((a, b) => a + b) + (n - 1) * columnSpacing <= availableWidth)
                return n
        }
        return 1
    }
}
