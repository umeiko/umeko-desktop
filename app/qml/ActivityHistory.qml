import QtQuick

Column {
    id: root
    property var activity: []
    property var selectionController: null
    property int messageIndex: -1
    property bool liveReply: false
    property var expansionStates: ({})
    property bool layoutExpanded: false
    readonly property var sections: activitySections()
    onSectionsChanged: layoutRefresh.restart()

    Timer {
        id: layoutRefresh
        interval: 0
        onTriggered: root.updateLayoutState()
    }

    function entryKey(entry) { return entry.kind + ":" + entry.blockOffset }
    function expandableStep(entry) { return entry.kind === "thinking" || (entry.kind === "tools" && !entry.imReply) }
    function activitySections() {
        const rows = []
        for (let start = 0; start < activity.length;) {
            let end = start + 1
            if (expandableStep(activity[start])) {
                let mixed = false
                while (end < activity.length && expandableStep(activity[end])) {
                    mixed = mixed || activity[end].kind !== activity[start].kind
                    end++
                }
                if (mixed && end - start >= 3) {
                    rows.push({start, end, key: "process:" + activity[start].blockOffset})
                    start = end
                    continue
                }
            }
            // Keep a single pair and every visible result in the normal flow.
            for (let index = start; index < end; index++)
                rows.push({start: index, end: index + 1, key: ""})
            start = end
        }
        return rows
    }
    function updateLayoutState() {
        layoutExpanded = sections.some(section => {
            const state = expansionStates[section.key || entryKey(activity[section.start])]
            return state && (state.expanded || Object.values(state.details).some(Boolean))
        })
    }
    function expansionState(key) {
        if (!expansionStates[key]) expansionStates[key] = {expanded:false, details:({})}
        return expansionStates[key]
    }
    function groupExpansionState(section) {
        if (expansionStates[section.key]) return expansionStates[section.key]
        const state = expansionState(section.key)
        // When live output makes an existing run foldable, keep any detail
        // the user already opened visible.
        for (let index = section.start; index < section.end; index++) {
            if (expansionStates[entryKey(activity[index])]?.expanded) {
                state.expanded = true
                break
            }
        }
        return state
    }
    function hideSectionDetails(section) {
        if (!selectionController) return
        for (let index = section.start; index < section.end; index++) {
            const entry = activity[index]
            if (entry.kind === "thinking") selectionController.hideDetails(messageIndex, entry.blockOffset, 1)
            else selectionController.hideDetails(messageIndex, entry.blockOffset + 1, entry.tools.length)
        }
    }
    function processSummary(section) {
        let thought = ""
        let count = 0
        let active = false
        for (let index = section.start; index < section.end; index++) {
            const entry = activity[index]
            if (!thought && entry?.kind === "thinking")
                thought = (entry.text || "").trim().replace(/\s+/g, " ")
            for (const tool of entry?.tools || []) {
                if (tool.state !== "preparing") count++
                active = active || ["preparing", "running", "queued"].includes(tool.state)
            }
        }
        return {
            active,
            thought: thought || I18n.t("处理过程"),
            tools: I18n.t("调用工具 %1 次").arg(count)
        }
    }
    function finishThoughtPreview(elided, thought) {
        if (elided === thought || !elided.endsWith("…")) return elided
        const prefix = elided.slice(0, -1)
        // If the pixel limit cuts through an English word, show up to the last complete one.
        if (/[A-Za-z0-9]$/.test(prefix) && /^[A-Za-z0-9]/.test(thought.slice(prefix.length))) {
            const complete = prefix.replace(/\s+\S+$/, "")
            if (complete) return complete + "…"
        }
        return prefix.replace(/\s+$/, "") + "…"
    }
    Connections {
        target: backend
        function onViewChanged() {
            if (!root.selectionController || !root.selectionController.retainedView) {
                root.expansionStates = ({})
                root.layoutExpanded = false
            }
        }
    }
    spacing: 4
    visible: activity.length > 0

    Repeater {
        model: root.sections.length
        Loader {
            id: sectionLoader
            required property int index
            readonly property var section: root.sections[index] || ({start: 0, end: 0, key: ""})
            width: root.width
            sourceComponent: section.key ? process : single

            Component {
                id: single
                ActivityStep { activityIndex: sectionLoader.section.start }
            }
            Component {
                id: process
                Column {
                    id: group
                    spacing: root.spacing
                    readonly property var section: sectionLoader.section
                    readonly property var fold: root.groupExpansionState(section)
                    readonly property var summary: root.processSummary(section)
                    property bool expanded: fold.expanded
                    onFoldChanged: expanded = fold.expanded
                    function toggle() {
                        expanded = !expanded
                        fold.expanded = expanded
                        if (!expanded) root.hideSectionDetails(section)
                        root.updateLayoutState()
                    }

                    Item {
                        id: heading
                        readonly property string suffix: " · " + group.summary.tools
                        readonly property real availableWidth: Math.max(0, group.width - leadingIcon.width - arrow.width - 14)
                        width: Math.min(group.width, leadingIcon.width + Math.ceil(label.implicitWidth) + arrow.width + 14)
                        height: Theme.control(24)
                        Glyph {
                            id: leadingIcon
                            name: "layers"
                            width: Theme.icon(14); height: width
                            anchors.verticalCenter: parent.verticalCenter
                            visible: !spinner.visible
                        }
                        ActivitySpinner {
                            id: spinner
                            objectName: "activityProcessSpinner"
                            anchors.fill: leadingIcon
                            visible: !group.expanded && (group.summary.active
                                || (root.liveReply && group.section.end === root.activity.length))
                        }
                        TextMetrics {
                            id: suffixMetrics
                            font: label.font
                            text: heading.suffix
                        }
                        TextMetrics {
                            id: thoughtMetrics
                            font: label.font
                            // Bound shaping work for long streamed reasoning. Display length is set in pixels.
                            text: group.summary.thought.length > 512 ? group.summary.thought.slice(0, 512) + "…" : group.summary.thought
                            elide: Qt.ElideRight
                            elideWidth: Math.max(0, Math.min(label.font.pixelSize * 32, heading.availableWidth - suffixMetrics.advanceWidth - 2))
                        }
                        Text {
                            id: label
                            objectName: "activityProcessSummary"
                            x: leadingIcon.width + 7
                            width: Math.max(0, parent.width - x - arrow.width - 7)
                            anchors.verticalCenter: parent.verticalCenter
                            text: thoughtMetrics.elidedText
                                ? root.finishThoughtPreview(thoughtMetrics.elidedText, thoughtMetrics.text) + heading.suffix
                                : group.summary.tools
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: headerMouse.interactionHovered || headerMouse.activeFocus ? Theme.ink : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12, visible, root.selectionController)
                        }
                        Glyph {
                            id: arrow
                            name: group.expanded ? "chevron-down" : "chevron-right"
                            width: Theme.icon(12); height: width
                            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        }
                        ChatHitArea {
                            id: headerMouse
                            objectName: "toggleActivityProcess_" + root.messageIndex + "_" + (root.activity[group.section.start]?.blockOffset ?? 0)
                            anchors.fill: parent; selectionController: root.selectionController
                            activeFocusOnTab: true
                            onClicked: group.toggle()
                            Keys.onReturnPressed: group.toggle()
                            Keys.onSpacePressed: group.toggle()
                        }
                        Accessible.role: Accessible.Button
                        Accessible.name: label.text
                        Accessible.description: group.expanded ? I18n.t("已展开") : I18n.t("已折叠")
                        Accessible.onPressAction: group.toggle()
                    }

                    Repeater {
                        model: group.expanded ? group.section.end - group.section.start : 0
                        ActivityStep {
                            required property int index
                            activityIndex: group.section.start + index
                            insideProcess: true
                            x: Theme.control(12)
                            width: group.width - x
                        }
                    }
                }
            }
        }
    }

    component ActivityStep: Loader {
        id: step
        required property int activityIndex
        property bool insideProcess: false
        readonly property var entry: root.activity[activityIndex] || ({kind:"", blockOffset:0})
        readonly property var fold: root.expansionState(root.entryKey(entry))
        sourceComponent: entry.kind === "text" && entry.groupReply ? groupProse : ({text: prose, thinking: thinking, tools: tools, media: media, generation: generation, subagents: subagents})[entry.kind] || null

        Component {
            id: prose
            MessageBody {
                text: step.entry.error ? I18n.t(step.entry.text || "") : step.entry.text || ""
                markdown: !step.entry.error; textColor: step.entry.error ? Theme.danger : Theme.ink
                preparedBlocks: step.entry._rendered || null
                compact: step.activityIndex < root.activity.length - 1
                selectionController: root.selectionController; messageIndex: root.messageIndex; blockOffset: step.entry.blockOffset
            }
        }
        Component {
            id: groupProse
            Column {
                spacing: 3
                Text {
                    objectName: "conversationGroupReplyLabel"
                    text: I18n.t("来自群聊")
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(11, visible, root.selectionController)
                }
                Loader { width: parent.width; sourceComponent: prose }
            }
        }
        Component {
            id: thinking
            ThinkingHistory {
                text: step.entry.text || ""
                expansionState: step.fold
                onFoldChanged: root.updateLayoutState()
                selectionController: root.selectionController; messageIndex: root.messageIndex; blockOffset: step.entry.blockOffset
            }
        }
        Component {
            id: tools
            ToolHistory {
                tools: step.entry.tools || []
                describeBatch: !step.insideProcess
                expansionState: step.fold
                onFoldChanged: root.updateLayoutState()
                selectionController: root.selectionController; messageIndex: root.messageIndex; blockOffset: step.entry.blockOffset
            }
        }
        Component {
            id: media
            ChatboxMedia {
                items: step.entry.items || []; toolId: step.entry.toolId || ""
                expansionState: step.fold
                selectionController: root.selectionController; messageIndex: root.messageIndex; blockOffset: step.entry.blockOffset
            }
        }
        Component {
            id: generation
            Item {
                implicitHeight: pendingCard.height
                GenerationPendingCard {
                    id: pendingCard
                    width: Math.min(parent.width, implicitWidth)
                    toolName: step.entry.toolName || ""
                    toolId: step.entry.toolId || ""
                    sessionActive: !root.selectionController || root.selectionController.sessionActive
                    selectionController: root.selectionController
                }
            }
        }
        Component {
            id: subagents
            SubagentCards {
                agents: step.entry.agents || []
                selectionController: root.selectionController
            }
        }
    }
}
