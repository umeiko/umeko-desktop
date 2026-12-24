import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "databasePreviewDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    closePolicy: Popup.NoAutoClose
    padding: 18
    width: Math.min(620, (parent?.width || 660) - 28)
    property var manager
    property bool hostActive: false
    palette.base: Theme.bg
    palette.text: Theme.ink
    palette.button: Theme.surface
    palette.buttonText: Theme.ink
    palette.placeholderText: Theme.muted
    property var preview: ({})
    property string scope: "global"
    property string scopeId: "global"
    property var excluded: ({})
    property bool showWarnings: false
    property bool submitted: false
    readonly property bool ready: ["ready", "error"].includes(preview.status) || preview.ready === true
    readonly property bool fallback: preview.status === "needs_model_conversion" && preview.can_convert_with_model === true
    readonly property bool modelUsed: !!preview.forceModelConversion || /\.(docx|pdf|txt|md)$/i.test(preview.path || "")
    readonly property var selected: (preview.items || []).filter((_, i) => !excluded[i])
    readonly property bool needsSource: preview.kind === "descriptions" && selected.some(item => !item.logical_source_id)
    readonly property var tables: needsSource ? manager.sourcesFor(scope, scopeId).filter(s => s.state === "ready") : []
    function openFor(value, targetScope, targetId) {
        if (visible && value.preview_id && value.preview_id === preview.preview_id && ready) {
            submitted = !!value.submitting
            preview = value
            return
        }
        scope = targetScope
        scopeId = targetId
        excluded = {}
        submitted = !!value.submitting
        showWarnings = false
        preview = value
        source.currentIndex = tables.length === 1 ? 0 : -1
        if (!visible) open()
    }
    Connections {
        target: root.manager
        function onKnowledgePreviewChanged() {
            const v = root.manager.knowledgePreview
            if (!v?.visible || ["failed", "cancelled", "committed"].includes(v.status)) {
                if (root.visible) root.close()
                return
            }
            if (root.hostActive)
                root.openFor(v, v.scope, v.scope_id || "")
        }
    }
    contentItem: ColumnLayout {
        spacing: 10
        Text {
            Layout.fillWidth: true
            text: I18n.t("导入预览与确认")
            color: Theme.ink
            font.pixelSize: Theme.font(15)
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }
        Text {
            objectName: "databasePreviewBanner"
            Layout.fillWidth: true
            text: root.fallback ? I18n.t("该文件未符合标准格式，是否使用当前对话模型智能提取？")
                : !root.ready ? I18n.t("正在提取并整理知识条目…")
                : root.modelUsed ? I18n.t("由当前对话模型整理提取，请核对无误后再保存。")
                : I18n.t("标准格式直接解析，未调用模型。")
            color: Theme.ink
            wrapMode: Text.Wrap
            font.pixelSize: Theme.font(12)
        }
        Picker {
            plainText: true
            id: source
            visible: root.needsSource
            Layout.fillWidth: true
            model: root.tables.map(t => t.name || t.display_name || t.source_id)
            displayText: currentIndex < 0 ? I18n.t("数据表") : currentText
        }
        ActionButton {
            visible: !!root.preview.warnings?.length
            text: I18n.t("查看提示（%1）").arg(root.preview.warnings?.length || 0)
            quiet: true
            onClicked: root.showWarnings = !root.showWarnings
        }
        ListView {
            id: list
            objectName: "databasePreviewItems"
            visible: root.ready
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(300, Math.max(90, (root.parent?.height || 600) - 290))
            clip: true
            spacing: 6
            model: root.preview.items || []
            ScrollBar.vertical: ScrollBar {}
            header: Text {
                width: list.width - 12
                text: root.showWarnings ? (root.preview.warnings || []).join("\n") : ""
                height: text ? implicitHeight + 10 : 0
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Theme.muted
            }
            delegate: RowLayout {
                required property var modelData
                required property int index
                width: list.width - 12
                CheckBox {
                    checked: !root.excluded[index]
                    onClicked: {
                        const flags = Object.assign({}, root.excluded)
                        flags[index] = !checked
                        root.excluded = flags
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: modelData.display_title || modelData.title || [modelData.table_name, modelData.column_name].filter(Boolean).join(".")
                        textFormat: Text.PlainText
                        color: Theme.ink
                        font.weight: Font.DemiBold
                        wrapMode: Text.Wrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: modelData.content || modelData.description || ""
                        textFormat: Text.PlainText
                        color: Theme.muted
                        wrapMode: Text.Wrap
                    }
                }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "databasePreviewCancel"
                enabled: !root.submitted
                text: root.ready || root.fallback ? I18n.t("取消") : I18n.t("取消转换")
                onClicked: {
                    root.manager.cancelKnowledgePreview(root.scope, root.scopeId, root.preview.preview_id || "")
                    root.close()
                }
            }
            ActionButton {
                objectName: "databasePreviewConfirm"
                visible: root.ready || root.fallback
                primary: true
                text: root.fallback ? I18n.t("确认") : I18n.t("确认导入（%1 项）").arg(root.selected.length)
                enabled: !root.submitted && !root.manager?.engineVersionMismatch && (root.fallback ||
                    (!!root.preview.preview_id && root.selected.length > 0 && (!root.needsSource || source.currentIndex >= 0)))
                onClicked: {
                    root.submitted = true
                    if (root.fallback) {
                        root.manager.startKnowledgePreview(root.preview.kind, root.scope, root.scopeId,
                                                           root.preview.path, root.preview.logical_source_id || "", true)
                        return
                    }
                    const items = root.selected.map(item => root.needsSource && !item.logical_source_id
                        ? Object.assign({}, item, {logical_source_id: root.tables[source.currentIndex].source_id}) : item)
                    root.manager.commitKnowledgePreview(root.scope, root.scopeId, root.preview.preview_id,
                                                        items, root.preview.commit_id || "")
                }
            }
        }
    }
}
