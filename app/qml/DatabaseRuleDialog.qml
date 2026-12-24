import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "databaseRuleDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    padding: 18
    width: Math.min(520, (parent?.width || 560) - 28)
    height: Math.min((parent?.height || 720) - 32, form.implicitHeight + 2 * padding)
    property var manager
    property string scope: "global"
    property string scopeId: "global"
    property var rule: ({})
    property var tables: []
    property string selectedId: ""
    palette.base: Theme.bg
    palette.text: Theme.ink
    palette.button: Theme.surface
    palette.buttonText: Theme.ink
    palette.placeholderText: Theme.muted
    palette.highlight: Theme.accent
    palette.highlightedText: Theme.bg

    function selectScope(kind, key, selected) {
        scope = kind
        scopeId = key
        selectedId = selected
        tables = manager.sourcesFor(kind, key).filter(t => t.state === "ready")
        if (selected && !tables.some(t => t.source_id === selected))
            tables = tables.concat([{source_id: selected, name: selected}])
        target.currentIndex = 1 + tables.findIndex(t => t.source_id === selected)
    }
    function openFor(value, targetScope, targetId) {
        rule = value || {}
        titleField.text = rule.title || ""
        contentField.text = rule.content || rule.desc || ""
        overrideField.text = rule.rule_key || ""
        active.checked = rule.enabled !== false
        scopeField.currentIndex = ["session", "project", "global"].indexOf(targetScope)
        selectScope(targetScope, targetId, rule.logical_source_id || "")
        scroll.contentY = 0
        open()
    }
    contentItem: Flickable {
        id: scroll
        clip: true
        contentWidth: width
        contentHeight: form.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}
        ColumnLayout {
            id: form
            width: scroll.width - 8
            spacing: 8
            Text {
                text: I18n.t(root.rule.id ? "编辑规则" : "新建业务规则")
                color: Theme.ink
                font.pixelSize: Theme.font(15)
                font.weight: Font.DemiBold
            }
            Text { text: I18n.t("规则名称"); color: Theme.muted }
            TextField {
                id: titleField
                objectName: "databaseRuleTitle"
                Layout.fillWidth: true
                placeholderText: I18n.t("例如：有效订单统计口径")
            }
            Text { text: I18n.t("规则内容"); color: Theme.muted }
            ScrollView {
                Layout.fillWidth: true
                Layout.preferredHeight: Theme.control(104)
                TextArea {
                    id: contentField
                    objectName: "databaseRuleContent"
                    placeholderText: I18n.t("例如：统计销售额时排除已退款订单，东区包含线上渠道。")
                    wrapMode: TextEdit.Wrap
                }
            }
            Text { text: I18n.t("适用范围"); color: Theme.muted }
            Picker {
                plainText: true
                id: scopeField
                objectName: "databaseRuleScope"
                Layout.fillWidth: true
                enabled: !root.rule.id
                model: [I18n.t("当前会话"), I18n.t("当前项目"), I18n.t("全局")]
                onActivated: index => root.selectScope(["session", "project", "global"][index],
                    [root.manager.sessionId, root.manager.workspaceScopeId, "global"][index] || "", "")
            }
            Text { text: I18n.t("限定数据表（可选）"); color: Theme.muted }
            Picker {
                plainText: true
                id: target
                Layout.fillWidth: true
                model: [I18n.t("全部适用资料")].concat(root.tables.map(t => t.name || t.display_name || t.source_id))
                onActivated: index => root.selectedId = index ? root.tables[index - 1].source_id : ""
            }
            Text { text: I18n.t("同口径覆盖标识（可选）"); color: Theme.muted }
            TextField {
                id: overrideField
                Layout.fillWidth: true
                placeholderText: I18n.t("例如：east_region_sales")
            }
            CheckBox { id: active; text: I18n.t("启用这条规则"); palette.windowText: Theme.ink }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: I18n.t("取消"); onClicked: root.close() }
                ActionButton {
                    objectName: "databaseRuleSave"
                    primary: true
                    text: I18n.t("保存规则")
                    enabled: !!titleField.text.trim() && !!contentField.text.trim() && !root.manager?.engineVersionMismatch
                             && (root.scope !== "project" || !!root.scopeId)
                    onClicked: {
                        const payload = {title: titleField.text.trim(), content: contentField.text.trim(),
                                         enabled: active.checked, logical_source_id: root.selectedId || null,
                                         rule_key: overrideField.text.trim() || null}
                        if (root.rule.id) root.manager.updateRule(root.scope, root.scopeId, root.rule.id, payload)
                        else root.manager.createRule(root.scope, root.scopeId, payload)
                        root.close()
                    }
                }
            }
        }
    }
}
