import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: picker
    objectName: "desktopPetExpressionPicker"
    required property string directory
    required property string chosen
    signal picked(string name)
    property string preview: ""
    // Exact order matching the 5x4 hand-painted portrait sheet (faces.png).
    readonly property var faces: [
        ["smile",    "微笑",   "Smile"],
        ["happy",    "开心",   "Happy"],
        ["laugh",    "大笑",   "Laugh"],
        ["wink",     "眨眼",   "Wink"],
        ["adore",    "心动",   "Love"],
        ["amazed",   "星星眼", "Starry"],
        ["playful",  "调皮",   "Playful"],
        ["shy",      "害羞",   "Shy"],
        ["proud",    "得意",   "Proud"],
        ["thinking", "思考",   "Thinking"],
        ["puzzled",  "疑惑",   "Puzzled"],
        ["focused",  "专注",   "Focused"],
        ["expect",   "期待",   "Hopeful"],
        ["sleepy",   "犯困",   "Sleepy"],
        ["smug",     "偷笑",   "Smug"],
        ["pouting",  "嘟嘴",   "Pouting"],
        ["nervous",  "冒汗",   "Nervous"],
        ["angry",    "生气",   "Angry"],
        ["sad",      "委屈",   "Sad"],
        ["startled", "吓一跳", "Startled"]
    ]
    readonly property int cols: 5
    readonly property int rows: 4
    readonly property int cell: Math.min(68, Theme.control(58))
    property point origin
    popupType: Popup.Window
    focus: true
    padding: Theme.control(14)
    margins: -1
    background: Rectangle { radius: 15; color: Theme.surface; border.color: Theme.line }
    function showBeside(pet, area) {
        const right = pet.x + pet.width + 6
        const left = pet.x - width - 6
        const px = right + width <= area.x + area.width - 8 ? right : left
        origin = Qt.point(Math.max(area.x + 8, Math.min(px, area.x + area.width - width - 8)),
                          Math.max(area.y + 8, Math.min(pet.y + pet.height - height, area.y + area.height - height - 8)))
        x = origin.x - pet.x
        y = origin.y - pet.y
        open()
    }
    function choose(name) { picked(name); close() }
    onAboutToShow: {
        const popup = contentItem.Window.window
        if (popup && popup !== parent.Window.window) popup.flags |= Qt.WindowStaysOnTopHint
    }
    onOpened: {
        const popup = contentItem.Window.window
        if (popup && popup !== parent.Window.window) {
            popup.x = origin.x
            popup.y = origin.y
        }
    }
    onClosed: preview = ""
    contentItem: ColumnLayout {
        spacing: Theme.control(10)
        RowLayout {
            Layout.fillWidth: true
            Text {
                text: I18n.t("切换表情")
                color: Theme.ink; font.family: Theme.fontFamily; font.bold: true; font.pixelSize: Theme.font(15)
            }
            Item { Layout.fillWidth: true }
            AbstractButton {
                id: autoButton
                objectName: "desktopPetAutoExpression"
                implicitHeight: Theme.control(28)
                implicitWidth: autoText.implicitWidth + Theme.control(20)
                hoverEnabled: true
                onClicked: picker.choose("")
                background: Rectangle {
                    color: !picker.chosen ? Theme.accentBg : autoButton.hovered ? Theme.hover : Theme.surface
                    border.color: autoButton.visualFocus ? Theme.accent : Theme.line; radius: height / 2
                }
                contentItem: Text {
                    id: autoText
                    text: I18n.t("自动表情")
                    color: !picker.chosen ? Theme.accent : Theme.ink
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                }
            }
        }
        Grid {
            columns: picker.cols
            spacing: Theme.control(4)
            Layout.preferredHeight: picker.cell * picker.rows + spacing * (picker.rows - 1)
            Layout.preferredWidth: picker.cell * picker.cols + spacing * (picker.cols - 1)
            Repeater {
                model: picker.visible ? picker.faces : []
                AbstractButton {
                    id: tile
                    required property int index
                    required property var modelData
                    readonly property string name: modelData[0]
                    objectName: "expression_" + name
                    text: modelData[I18n.language === "en" ? 2 : 1]
                    width: picker.cell; height: width
                    hoverEnabled: true
                    onClicked: picker.choose(name)
                    onHoveredChanged: {
                        if (hovered) picker.preview = name
                        else if (picker.preview === name) picker.preview = ""
                    }
                    background: Rectangle {
                        radius: 10
                        color: tile.name === picker.chosen ? Theme.accentBg : tile.hovered ? Theme.hover : "transparent"
                        border.color: tile.name === picker.chosen || tile.visualFocus ? Theme.accent : "transparent"
                    }
                    contentItem: Item {
                        anchors.fill: parent; anchors.margins: 3
                        clip: true
                        Image {
                            source: picker.directory + "faces.png"
                            asynchronous: true; mipmap: true; smooth: true
                            width: parent.width * picker.cols
                            height: parent.height * picker.rows
                            x: -(tile.index % picker.cols) * parent.width
                            y: -Math.floor(tile.index / picker.cols) * parent.height
                        }
                    }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; color: Theme.line; implicitHeight: 1 }
        Text {
            readonly property var face: picker.faces.find(row => row[0] === picker.preview)
            text: face ? face[I18n.language === "en" ? 2 : 1] :
                I18n.t(picker.chosen ? "选择自动表情可恢复联动" : "随任务和回复变化")
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); color: Theme.muted
        }
    }
}
