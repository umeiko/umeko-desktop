import QtQuick

QtObject {
    readonly property Component factory: Component {
        ConversationPane {
            id: sessionPane
            property int openingRows: 0
            readonly property bool warmingTail: openingRows > 0 && openingRows === view.count
                && current && firstPaintReady && messageModel?.paged && view.followTail
                && !view.restoring && !view.moving
            // Give the existing cache extent to the leading margin
            // so ListView creates the shells before the bodies settle.
            Binding {
                target: sessionPane.view
                property: "displayMarginBeginning"
                when: sessionPane.warmingTail
                value: sessionPane.view.reach
            }
            Binding {
                target: sessionPane.view
                property: "cacheBuffer"
                when: sessionPane.warmingTail
                value: 0
            }
            // Finish the retained tail after first paint. Otherwise
            // idle incubation can spill into the next warm switch.
            // Once live rows arrive, leave streaming to the view.
            FrameAnimation {
                running: sessionPane.warmingTail
                    && Array.prototype.some.call(sessionPane.view.contentItem.children,
                        row => row.messageSlot && row.bodyIncubating)
                onTriggered: {
                    const view = sessionPane.view
                    const deadline = Date.now() + 6
                    for (const row of view.contentItem.children) {
                        if (row.messageSlot && row.bodyIncubating)
                            row.finishIncubation()
                        if (Date.now() >= deadline) break
                    }
                }
            }
            x: 0; anchors.top: parent.top; anchors.bottom: parent.bottom
            Component.onCompleted: width = parent.width
            Binding on width {
                value: parent.width
                when: visible
                restoreMode: Binding.RestoreNone
            }
            openAtBottom: true; showInternalScrollBar: false
        }
    }
}
