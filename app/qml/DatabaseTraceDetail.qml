import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    required property var trace
    readonly property bool pureDocument: trace.mode === "documents" && !trace.sql
    signal back()
    signal previewCsv(string path)
    spacing: 0
    objectName: "databaseTraceCard_" + (trace.run_id || trace.id || trace.status || "")
    focus: true
    Keys.onEscapePressed: root.back()

    function scopeLabel(scope) {
        return ({ global: I18n.t("全局"), project: I18n.t("当前项目"), session: I18n.t("当前会话") })[scope] || ""
    }
    function sourceNames() {
        const names = (trace.used_sources || []).map(item =>
            item.name || item.display_name || item.title || item.source_name || item.source_id || item)
        return names.join(" · ") || [trace.source_name || trace.source, scopeLabel(trace.scope)].filter(Boolean).join(" · ")
    }
    function ruleLabel(item) {
        return [item.title || item.name || item.content || item, scopeLabel(item.scope) || item.scope]
            .filter(Boolean).join(" · ")
    }
    function citationHeader(citation) {
        const title = citation?.title || citation?.display_name || citation?.document_title || citation?.source_name || ""
        const section = citation?.section || citation?.heading || ""
        const verbatimLabel = I18n.t(citation?.verbatim === true ? "逐字核验" : "未逐字核验")
        const inaccessibleLabel = citation?.accessible === false ? I18n.t("该引用来源当前不可访问") : ""
        return [title, section, verbatimLabel, inaccessibleLabel].filter(Boolean).join(" · ")
    }
    function showCitationPages(citation) {
        if (!citation || citation.page_start === undefined || citation.page_start === null)
            return false
        if (citation.accessible === false)
            return false
        const fmt = String(citation.format || "").trim().toLowerCase()
        if (fmt)
            return fmt === "pdf"
        const names = [citation.path, citation.display_name, citation.source_name, citation.title]
            .filter(v => typeof v === "string" && v.trim())
            .map(v => v.trim().toLowerCase())
        return names.some(v => v.endsWith(".pdf"))
    }

    RowLayout {
        Layout.fillWidth: true
        Layout.leftMargin: 6
        Layout.rightMargin: 16
        Layout.topMargin: 4
        Layout.bottomMargin: 4
        spacing: 6
        ActionButton {
            objectName: "databaseTraceBack"
            glyph: "arrow-left"
            text: I18n.t("查询记录")
            quiet: true
            onClicked: root.back()
        }
        Item { Layout.fillWidth: true }
        DatabaseTraceStatus { status: root.trace.status || "" }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
    Flickable {
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: width
        contentHeight: body.implicitHeight + 32
        ScrollBar.vertical: ScrollBar {}
        ColumnLayout {
            id: body
            x: 16
            y: 14
            width: Math.max(0, parent.width - 32)
            spacing: 10
            Text {
                Layout.fillWidth: true
                text: root.trace.question || I18n.t("查询详情")
                textFormat: Text.PlainText
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(14)
                font.weight: Font.DemiBold
                wrapMode: Text.Wrap
            }
            Text {
                visible: !!root.trace.timestamp
                text: visible ? new Date(root.trace.timestamp).toLocaleString(Qt.locale(I18n.language === "en" ? "en_US" : "zh_CN"), Locale.ShortFormat) : ""
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(11)
            }
            Text {
                visible: !!root.trace.answer_preview
                text: root.trace.answer_preview || ""
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
                lineHeight: 1.2
            }
            Text {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                visible: (root.trace.used_sources || []).length > 0 || !!root.trace.source_name || !!root.trace.source
                text: I18n.t("涉及资料") + "  " + root.sourceNames()
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(11)
                wrapMode: Text.Wrap
            }
            Text {
                visible: (root.trace.citations || []).length > 0
                text: I18n.t("文档引用")
                color: Theme.ink
                font.pixelSize: Theme.font(11)
                font.weight: Font.DemiBold
            }
            ColumnLayout {
                visible: (root.trace.citations || []).length > 0
                Layout.fillWidth: true
                spacing: 4
                Repeater {
                    model: root.trace.citations || []
                    delegate: Rectangle {
                        required property var modelData
                        property bool expanded: false
                        Layout.fillWidth: true
                        implicitHeight: citationColumn.implicitHeight + 18
                        color: Theme.bg
                        radius: 8
                        border.color: Theme.line
                        Column {
                            id: citationColumn
                            width: parent.width - 20
                            x: 10
                            y: 9
                            spacing: 4
                            Text {
                                objectName: "databaseCitationHeader"
                                width: parent.width
                                text: root.citationHeader(modelData)
                                textFormat: Text.PlainText
                                color: Theme.muted
                                font.pixelSize: Theme.font(11)
                                wrapMode: Text.Wrap
                            }
                            Text {
                                id: quoteText
                                width: parent.width
                                text: modelData.quote || modelData.text || ""
                                color: Theme.ink
                                font.pixelSize: Theme.font(11)
                                wrapMode: Text.Wrap
                                textFormat: Text.PlainText
                                maximumLineCount: expanded ? 2147483647 : 3
                                elide: Text.ElideRight
                            }
                            Text {
                                visible: root.showCitationPages(modelData)
                                text: modelData.page_end !== undefined && modelData.page_end !== null && modelData.page_end !== modelData.page_start ? I18n.t("第 %1–%2 页").arg(modelData.page_start).arg(modelData.page_end) : I18n.t("第 %1 页").arg(modelData.page_start)
                                color: Theme.muted
                                font.pixelSize: Theme.font(9)
                            }
                        }
                        MouseArea {
                            anchors.fill: parent
                            enabled: parent.expanded || quoteText.truncated
                            cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                            onClicked: parent.expanded = !parent.expanded
                        }
                    }
                }
            }
            Text {
                Layout.fillWidth: true
                textFormat: Text.PlainText
                visible: (root.trace.applied_rules || []).length > 0
                text: I18n.t("本次参考的业务规则") + "  " + (root.trace.applied_rules || []).map(root.ruleLabel).join("；")
                color: Theme.muted
                font.pixelSize: Theme.font(11)
                wrapMode: Text.Wrap
            }
            Text {
                visible: !!root.trace.error
                text: root.trace.error || ""
                textFormat: Text.PlainText
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: Theme.danger
                font.pixelSize: Theme.font(11)
            }
            TextArea {
                visible: !root.pureDocument && !!root.trace.sql
                Layout.fillWidth: true
                text: root.trace.sql || ""
                readOnly: true
                wrapMode: TextEdit.WrapAnywhere
                selectByMouse: true
                textFormat: TextEdit.PlainText
                padding: 10
                font.family: Theme.monoFont
                font.pixelSize: Theme.font(11)
                color: Theme.ink
                Layout.preferredHeight: contentHeight + 2 * padding
                background: Rectangle {
                    color: Theme.bg
                    radius: 5
                    border.color: Theme.line
                }
            }
            Text {
                objectName: "databaseTraceMeta"
                visible: !root.pureDocument && !!text
                text: [root.trace.row_count != null ? I18n.t("%1 行").arg(root.trace.row_count) : "",
                       root.trace.duration_ms != null ? root.trace.duration_ms + " ms" : ""].filter(Boolean).join(" · ")
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(11)
                Layout.fillWidth: true
                elide: Text.ElideRight
            }
            DatabaseActionGrid {
                availableWidth: body.width
                objectName: "databaseTraceActions"
                visible: !root.pureDocument && (!!root.trace.sql || !!root.trace.csv_path || !!root.trace.csv)
                ActionButton {
                    objectName: "databaseTraceCopySql"
                    glyph: body.width >= Theme.control(382) ? "copy" : ""
                    visible: !!root.trace.sql
                    text: I18n.t("复制 SQL")
                    quiet: true
                    onClicked: backend.database.copySql(root.trace.sql)
                }
                ActionButton {
                    objectName: "databaseTraceOpenCsv"
                    glyph: body.width >= Theme.control(382) ? "file-spreadsheet" : ""
                    visible: !!root.trace.csv_path || !!root.trace.csv
                    text: I18n.t("打开 CSV")
                    quiet: true
                    onClicked: root.previewCsv(root.trace.csv_path || root.trace.csv)
                }
                ActionButton {
                    objectName: "databaseTraceOpenFolder"
                    glyph: body.width >= Theme.control(382) ? "folder" : ""
                    visible: !!root.trace.csv_path || !!root.trace.csv
                    text: I18n.t("所在文件夹")
                    quiet: true
                    onClicked: backend.openChatboxPath(root.trace.csv_path || root.trace.csv, true)
                }
            }
        }
    }
}
