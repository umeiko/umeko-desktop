import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Frame {
    id: root
    objectName: "databaseProposalCard"
    required property var proposal
    property var manager: backend.database
    property string runId: proposal?.run_id || proposal?.runId || ""
    // The host API uses singular proposal kinds. The trace keeps the
    // corresponding nested proposal object for rendering.
    property string proposalKind: ""
    property string kind: proposalKind || (proposal?.rule_proposal ? "rule" : "description")
    readonly property var payload: kind === "rule" ? (proposal?.rule_proposal || {}) : (proposal?.description_proposal || {})
    function scopeIdFor(value) {
        return value === "session" ? (manager?.sessionId || "") :
               value === "project" ? (manager?.workspaceScopeId || "") : "global"
    }
    function inferScope() {
        var explicit = proposal?.scope || payload?.scope || ""
        if (explicit === "session" || explicit === "project" || explicit === "global") return explicit
        if (kind === "description" && manager && typeof manager.proposalSource === "function") {
            var logical = manager.proposalSource(runId, payload) || ""
            if (logical && typeof manager.sourcesFor === "function") {
                for (var candidate of ["session", "project", "global"]) {
                    var rows = manager.sourcesFor(candidate, scopeIdFor(candidate)) || []
                    if (rows.some(row => (row.logical_source_id || row.source_id || "") === logical)) return candidate
                }
            }
        }
        return "global"
    }
    property string scope: { sourcesRevision; return inferScope() }
    property string scopeId: scopeIdFor(scope)
    property bool editing: false
    property string proposalTitle: payload?.title || payload?.name || payload?.desc || ""
    property string proposalContent: payload?.content || payload?.description || payload?.desc || ""
    property int sourcesRevision: 0
    property var sourceRows: { sourcesRevision; return manager && typeof manager.sourcesFor === "function" ? (manager.sourcesFor(root.scope, root.scopeId) || []) : [] }
    property int sourceIndex: -1
    function sourceLabel(row) { return row.name || row.filename || row.source_name || row.source_id || "" }
    function refreshSourceIndex() {
        if (root.kind !== "description" || !root.sourceRows || !root.payload) return
        var selected = root.payload.logical_source_id || ""
        if (!selected && root.manager && typeof root.manager.proposalSource === "function") selected = root.manager.proposalSource(root.runId, root.payload) || ""
        root.sourceIndex = -1
        for (var i = 0; i < root.sourceRows.length; i++) if ((root.sourceRows[i].source_id || root.sourceRows[i].logical_source_id || "") === selected) { root.sourceIndex = i; break }
    }
    onSourceRowsChanged: refreshSourceIndex()
    onScopeIdChanged: refreshSourceIndex()
    Connections {
        target: root.manager
        function onSourcesChanged() { root.sourcesRevision++ ; root.refreshSourceIndex() }
        function onChanged() { root.sourcesRevision++ ; root.refreshSourceIndex() }
    }
    Component.onCompleted: refreshSourceIndex()
    width: parent ? parent.width : 0
    padding: 10
    palette.window: Theme.surface
    palette.base: Theme.bg
    palette.alternateBase: Theme.surface
    palette.text: Theme.ink
    palette.button: Theme.surface
    palette.buttonText: Theme.ink
    palette.placeholderText: Theme.muted
    palette.highlight: Theme.accent
    palette.highlightedText: Theme.bg
    background: Rectangle { color: Theme.accentBg; radius: 8; border.color: Theme.accent }
    ColumnLayout { width: parent.width; spacing: 7
        Text { text: I18n.t(root.kind === "rule" ? "建议保存为业务规则" : "建议补充字段说明"); color: Theme.ink; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold }
        Text { visible: !root.editing; Layout.fillWidth: true; text: root.proposalContent; color: Theme.ink; wrapMode: Text.Wrap; font.pixelSize: Theme.font(11) }
        ColumnLayout { visible: root.editing; Layout.fillWidth: true; spacing: 5
            TextField { id: titleField; objectName: "databaseProposalTitle"; visible: root.kind === "rule"; Layout.fillWidth: true; text: root.proposalTitle; placeholderText: I18n.t("规则名称") }
            TextArea { id: contentField; objectName: "databaseProposalContent"; Layout.fillWidth: true; text: root.proposalContent; placeholderText: I18n.t(root.kind === "description" ? "填写该字段的业务含义或统计口径…" : "规则内容"); wrapMode: TextEdit.Wrap; Layout.preferredHeight: Math.max(64, contentHeight + 12) }
        }
        ComboBox { objectName: "databaseProposalScope"; Layout.fillWidth: true; model: [I18n.t("当前会话"), I18n.t("当前项目"), I18n.t("全局")]; currentIndex: Math.max(0, ["session", "project", "global"].indexOf(root.scope)); onActivated: index => root.scope = ["session", "project", "global"][index] }
        ComboBox { objectName: "databaseProposalSource"; visible: root.kind === "description"; Layout.fillWidth: true; model: root.sourceRows.map(root.sourceLabel); currentIndex: root.sourceIndex; onActivated: index => { root.sourceIndex = index } }
        Flow { Layout.fillWidth: true; spacing: 4
            ActionButton { objectName: "databaseProposalEdit"; text: I18n.t("编辑"); quiet: true; onClicked: root.editing = !root.editing }
            ActionButton { objectName: "databaseProposalAccept"; primary: true; text: I18n.t("采纳保存"); enabled: root.manager.supportsKnowledge && !root.manager.engineVersionMismatch && (root.kind === "description" ? root.sourceIndex >= 0 : !!titleField.text.trim()) && !!contentField.text.trim(); onClicked: { var next = Object.assign({}, root.payload); { if (root.kind === "rule") { next.title = titleField.text.trim(); next.content = contentField.text; next.desc = contentField.text } else { next.content = contentField.text; next.description = contentField.text } } if (root.kind === "description" && root.sourceIndex >= 0 && root.sourceRows[root.sourceIndex]) next.logical_source_id = root.sourceRows[root.sourceIndex].logical_source_id || root.sourceRows[root.sourceIndex].source_id || ""; if (typeof root.manager?.acceptProposal === "function") root.manager.acceptProposal(root.runId, root.kind, root.scope, root.scopeId, next); } }
            ActionButton { objectName: "databaseProposalDismiss"; text: I18n.t("忽略"); quiet: true; onClicked: if (typeof root.manager?.dismissProposal === "function") root.manager.dismissProposal(root.runId, root.kind) }
        }
    }
}
