pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

Picker {
    id: control
    objectName: "iconStylePicker"
    readonly property var styles: ["line", "color", "full", "custom"]
    readonly property var packs: Theme.iconPacks
    readonly property int selectedIndex: Math.max(0, styles.indexOf(Theme.iconStyle))
    model: [I18n.t("单线"), I18n.t("柔彩"), I18n.t("全彩"), I18n.t("自定义")]
    currentIndex: selectedIndex
    enabled: !packs || !packs.busy
    implicitHeight: Theme.control(40)
    font.pixelSize: Theme.font(13)
    Accessible.name: I18n.t("图标风格")
    displayText: !enabled ? I18n.t("正在导入图标包…")
        : selectedIndex === 3 && packs && packs.name ? model[3] + " · " + packs.name : model[selectedIndex]
    onActivated: index => {
        // Do not commit the file-picker entry until the import succeeds.
        if (styles[index] === "custom") filePicker.open()
        else backend.setIconStyle(styles[index])
        currentIndex = Qt.binding(() => selectedIndex)
    }
    FileDialog {
        id: filePicker
        objectName: "iconPackFileDialog"
        title: I18n.t("选择图标包")
        nameFilters: [I18n.t("图标包 (*.zip)")]
        onAccepted: control.packs.importFile(selectedFile.toString())
    }

    component StyleRow: RowLayout {
        id: row
        required property string styleId
        required property string label
        property bool chooseFile: false
        property bool checked: false
        spacing: Theme.control(7)
        Row {
            spacing: Theme.control(6)
            Layout.preferredWidth: 3 * Theme.icon(18) + 2 * spacing
            leftPadding: row.chooseFile ? Theme.icon(18) + spacing : 0
            visible: row.width >= Theme.control(132)
            Repeater {
                model: row.chooseFile ? ["folder"] : ["file-markdown", "cowork-knowledge", "tool-agent"]
                StyledIcon {
                    required property string modelData
                    assetName: modelData
                    iconStyle: row.chooseFile ? "line" : row.styleId
                    softTint: true
                    width: Theme.icon(18)
                    height: width
                }
            }
        }
        Text {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: row.label
            textFormat: Text.PlainText
            elide: Text.ElideRight
            font: control.font
            color: row.checked ? Theme.accent : Theme.ink
        }
        Glyph {
            visible: row.checked
            name: "check"
            color: Theme.accent
            Layout.preferredWidth: Theme.icon(15)
            Layout.preferredHeight: Layout.preferredWidth
        }
    }
    contentItem: StyleRow {
        styleId: control.styles[control.selectedIndex]
        label: control.displayText
    }
    delegate: ItemDelegate {
        id: choice
        required property int index
        required property string modelData
        readonly property string styleId: control.styles[index]
        objectName: "iconStyle_" + styleId
        width: control.width - 10
        height: Theme.control(40)
        highlighted: control.highlightedIndex === index
        hoverEnabled: true
        Accessible.name: modelData
        Accessible.checked: control.selectedIndex === index
        ToolTip.visible: hovered && styleId === "custom"
        ToolTip.delay: 450
        ToolTip.text: I18n.t("选择包含同名 SVG 或 PNG 图标的 ZIP 文件，未提供的图标沿用单线风格。")
        contentItem: StyleRow {
            styleId: choice.styleId
            label: choice.modelData + (chooseFile ? "…" : "")
            chooseFile: choice.styleId === "custom"
            checked: control.selectedIndex === choice.index
        }
        background: Rectangle {
            radius: Theme.radius(6)
            color: choice.highlighted ? Theme.accentBg : choice.hovered ? Theme.hover : "transparent"
            Rectangle {
                visible: choice.styleId === "custom" && !choice.hovered && !choice.highlighted
                x: 8; width: parent.width - 16; height: 1
                color: Theme.line
            }
        }
    }
}
