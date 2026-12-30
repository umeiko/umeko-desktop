import QtQuick

Column {
    id: root
    property var activity: []
    property var activityModel: null
    property var sessionRouter: null
    property int detailRevision: 0
    Connections {
        target: root.activityModel
        function onDataChanged(first, last) {
            // Output can change while the summary and call states are identical.
            if (root.messageIndex >= first.row && root.messageIndex <= last.row)
                root.detailRevision++
        }
    }
    property var selectionController: null
    property int messageIndex: -1
    property string viewKey: ""
    property string messageId: ""
    property string previousMessageId: ""
    property bool initialized: false
    Component.onCompleted: initialized = true
    // Completing a partial transcript renumbers existing rows in place.
    // A saved entry keeps its identity across that prepend.
    onMessageIndexChanged: if (!messageId && !selectionController?.prependingHistory) resetHistory()
    onViewKeyChanged: resetHistory()
    onMessageIdChanged: {
        // A live reply receives its first native entry ID after streaming starts.
        if (previousMessageId) resetHistory()
        previousMessageId = messageId
    }
    onActivityModelChanged: resetHistory()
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
    function resetHistory() {
        if (!initialized) return
        sectionSlots.clear()
        expansionStates = ({})
        layoutExpanded = false
        sectionSlots.reconcile()
    }
    function expandableStep(entry) {
        return entry.kind === "thinking" || entry.kind === "backgroundJobs" || (entry.kind === "tools" && !entry.imReply)
    }
    function activitySections() {
        const rows = []
        for (let start = 0; start < activity.length;) {
            let end = start + 1
            if (expandableStep(activity[start])) {
                let mixed = false
                let hasJobs = activity[start].kind === "backgroundJobs"
                while (end < activity.length && expandableStep(activity[end])) {
                    mixed = mixed || activity[end].kind !== activity[start].kind
                    hasJobs = hasJobs || activity[end].kind === "backgroundJobs"
                    end++
                }
                const batches = !mixed && activity[start].kind === "tools" && end - start > 1
                if (hasJobs || batches || (mixed && end - start >= 3)) {
                    rows.push({start, end, key: "process:" + activity[start].blockOffset})
                    start = end
                    continue
                }
            }
            // Keep a single pair and every visible result in the normal flow.
            for (let index = start; index < end; index++)
                rows.push({start: index, end: index + 1, key: "", stepKey: entryKey(activity[index])})
            start = end
        }
        return rows
    }
    function updateLayoutState() {
        layoutExpanded = sections.some(section => {
            const state = expansionStates[section.key || section.stepKey]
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
            else selectionController.hideDetails(messageIndex, entry.blockOffset + 1, (entry.jobs || entry.tools).length)
        }
    }
    function jobLabel(status) {
        return status === "completed" ? I18n.t("后台任务已完成")
            : status === "killed" ? I18n.t("后台任务已停止") : I18n.t("后台任务执行失败")
    }
    function processSummary(section) {
        let thought = ""
        let count = 0
        let jobs = 0
        let jobStatus = ""
        let failures = 0
        let active = false
        for (let index = section.start; index < section.end; index++) {
            const entry = activity[index]
            if (!thought && entry?.kind === "thinking")
                thought = (entry.text || "").slice(0, 513).trim().replace(/\s+/g, " ")
            for (const tool of entry?.tools || []) {
                if (tool.state !== "preparing") count++
                active = active || ["preparing", "running", "queued"].includes(tool.state)
            }
            for (const job of entry?.jobs || []) {
                jobs++
                jobStatus = job.status
                if (job.status === "failed") failures++
            }
        }
        const labels = []
        if (count || !jobs) labels.push(I18n.t("调用工具 %1 次").arg(count))
        if (jobs === 1) labels.push(jobLabel(jobStatus))
        else if (jobs) labels.push(I18n.t("后台任务（%1）").arg(jobs)
            + (failures ? " · " + I18n.t("%1 项失败").arg(failures) : ""))
        return {
            active,
            thought: thought || (jobs && !count ? "" : I18n.t("处理过程")),
            tools: labels.join(" · ")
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
            if (!root.selectionController || !root.selectionController.retainedView)
                root.resetHistory()
        }
    }
    spacing: 4
    visible: activity.length > 0

    HistorySlots {
        id: sectionSlots
        keys: root.sections.map(section => section.key || section.stepKey)
    }
    Repeater {
        model: sectionSlots
        Loader {
            id: sectionLoader
            required property int slot
            readonly property var section: root.sections[slot] || ({start: 0, end: 0, key: ""})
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
                        model: HistorySlots {
                            keys: group.expanded ? root.activity.slice(group.section.start, group.section.end).map(root.entryKey) : []
                        }
                        ActivityStep {
                            required property int slot
                            // Do not instantiate a long history of controls in a single frame.
                            asynchronous: slot >= 16
                            activityIndex: group.section.start + slot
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
        readonly property var entry: {
            const preview = root.activity[activityIndex]
            if (!preview) return {kind:"", blockOffset:0}
            if (!preview.deferred || !root.activityModel) return preview
            root.detailRevision // Depend on edits that leave the preview unchanged.
            const detail = root.activityModel.activityDetail(root.messageIndex, activityIndex)
            return detail.kind === preview.kind ? detail : preview
        }
        readonly property var fold: root.expansionState(root.entryKey(entry))
        sourceComponent: ({text: prose, thinking: thinking, tools: tools, backgroundJobs: backgroundJobs,
                           media: media, generation: generation, subagents: subagents})[entry.kind] || null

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
            id: thinking
            ThinkingHistory {
                text: step.entry.text || ""
                summary: step.entry.summary === true
                expansionState: step.fold
                onFoldChanged: root.updateLayoutState()
                selectionController: root.selectionController; messageIndex: root.messageIndex; blockOffset: step.entry.blockOffset
            }
        }
        Component {
            id: tools
            ToolHistory {
                tools: step.entry.tools || []
                sessionRouter: root.sessionRouter
                describeBatch: !step.insideProcess
                expansionState: step.fold
                onFoldChanged: root.updateLayoutState()
                selectionController: root.selectionController; messageIndex: root.messageIndex; blockOffset: step.entry.blockOffset
            }
        }
        Component {
            id: backgroundJobs
            ToolHistory {
                objectName: "backgroundJobReceipt"
                flat: true
                selectionController: root.selectionController
                messageIndex: root.messageIndex
                blockOffset: step.entry.blockOffset
                expansionState: step.fold
                tools: (step.entry.jobs || []).map(job => {
                    const output = job.output || {}
                    const parts = []
                    if (output.stdout) parts.push("stdout\n" + output.stdout)
                    if (output.stderr) parts.push("stderr\n" + output.stderr)
                    if (output.hasMore) parts.push(I18n.t("输出过长，完整输出见日志文件。"))
                    return {
                        id: "background-result-" + job.id, label: root.jobLabel(job.status),
                        name: job.status === "completed" ? "background_job_end" : "background_job",
                        state: job.status === "completed" ? "done" : job.status === "killed" ? "stopped" : "error",
                        arguments: {command: job.command, cwd: job.cwd, exitCode: job.exitCode,
                            signal: job.signal, reason: job.reason, error: job.error,
                            stdoutPath: output.stdoutPath, stderrPath: output.stderrPath},
                        result: parts.join("\n\n")
                    }
                })
                onFoldChanged: root.updateLayoutState()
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
