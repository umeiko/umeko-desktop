import QtQuick

Loader {
    id: resultRow
    required property var modelData
    required property int index
    objectName: "searchResult_" + index
    readonly property bool group: modelData.kind === "session"
    required property bool selected
    readonly property bool compact: width < Theme.control(130)
    signal chosen(int row)
    readonly property bool user: modelData.role === "user"
    readonly property string title: modelData.title || I18n.t("新会话")
    readonly property string speaker: user ? I18n.t("用户") : I18n.t("助手")
    readonly property string location: I18n.t("第 %1 行").arg(modelData.line || 1)
    readonly property string date: modelData.timestamp ? Qt.formatDateTime(new Date(modelData.timestamp), "MM-dd hh:mm") : ""
    readonly property string excerpt: (modelData.before || "") + (modelData.hit || "") + (modelData.after || "")
    sourceComponent: group ? sessionHeading : messageHit
    HoverHandler { id: hover; cursorShape: Qt.PointingHandCursor }
    TapHandler { onTapped: resultRow.chosen(resultRow.index) }
    Accessible.role: Accessible.ListItem
    Accessible.name: group ? title + " " + (modelData.projectName || "") : speaker + " " + excerpt
    Accessible.onPressAction: chosen(index)
    HoverTip {
        active: hover.hovered
        heading: resultRow.group ? "" : [resultRow.speaker, resultRow.date, resultRow.location].filter(Boolean).join(" · ")
        text: resultRow.group ? resultRow.title + (modelData.workspace ? "\n" + modelData.workspace : "") : resultRow.excerpt
    }

    Component {
        id: sessionHeading
        Rectangle {
            id: heading
            readonly property bool showProject: modelData.projectName !== undefined
            readonly property int badgeOffset: resultRow.compact && showProject ? -Theme.control(8) : 0
            implicitHeight: Theme.control(showProject ? 51 : 36)
            radius: 8
            color: resultRow.selected ? Theme.accentBg : hover.hovered ? Theme.hover : "transparent"
            Glyph {
                id: emblem
                x: 1; anchors.verticalCenter: parent.verticalCenter
                sourceName: "search-conversation"; color: resultRow.selected ? Theme.accent : Theme.muted
                width: resultRow.compact ? 0 : Theme.icon(22); height: width; visible: width > 0
            }
            Column {
                anchors.left: emblem.right; anchors.leftMargin: resultRow.compact ? 0 : 7
                anchors.right: total.left; anchors.rightMargin: 4
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3
                Text {
                    width: parent.width; text: resultRow.title; textFormat: Text.PlainText; maximumLineCount: 1
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(12); font.weight: Font.DemiBold
                    color: Theme.ink; elide: Text.ElideRight
                }
                Row {
                    visible: heading.showProject
                    width: resultRow.compact ? heading.width - parent.x : parent.width
                    spacing: 4
                    Glyph {
                        id: folder
                        anchors.verticalCenter: parent.verticalCenter
                        sourceName: "sidebar-folder"; color: Theme.muted
                        width: Theme.icon(13); height: width
                    }
                    Text {
                        width: Math.max(0, parent.width - folder.width - parent.spacing)
                        text: modelData.projectName || I18n.t("未关联项目")
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); color: Theme.muted
                        elide: Text.ElideMiddle; textFormat: Text.PlainText
                    }
                }
            }
            Rectangle {
                id: total
                anchors.right: chevron.left; anchors.rightMargin: 4
                anchors.verticalCenter: parent.verticalCenter
                anchors.verticalCenterOffset: heading.badgeOffset
                height: Theme.control(17); width: Math.max(height, number.implicitWidth + 10)
                radius: height/2; color: Theme.accentBg
                Text {
                    id: number; anchors.centerIn: parent
                    text: modelData.count; color: Theme.accent
                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); font.weight: Font.Medium
                }
            }
            Glyph {
                id: chevron; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.verticalCenterOffset: heading.badgeOffset
                name: modelData.collapsed ? "chevron-right" : "chevron-down"
                width: Theme.icon(14); height: width
            }
        }
    }

    Component {
        id: messageHit
        Item {
            implicitHeight: snippet.implicitHeight + Theme.control(40)
            Rectangle {
                anchors.fill: parent; anchors.bottomMargin: 4
                radius: 9
                color: resultRow.selected ? Theme.accentBg : hover.hovered ? Theme.hover : Theme.surface
                border.color: resultRow.selected ? Theme.accent : Theme.line
                Column {
                    anchors.left: parent.left; anchors.right: parent.right; anchors.margins: 8
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: Theme.control(5)
                    SearchExcerpt { id: snippet; width: parent.width; match: modelData }
                    Item {
                        width: parent.width; height: Theme.control(15)
                        Glyph {
                            id: speakerIcon; anchors.verticalCenter: parent.verticalCenter
                            sourceName: resultRow.user ? "search-user" : "search-assistant"; color: resultRow.selected ? Theme.accent : Theme.muted
                            width: Theme.icon(15); height: width
                        }
                        Text {
                            id: author; anchors.left: speakerIcon.right; anchors.leftMargin: 4
                            anchors.verticalCenter: parent.verticalCenter
                            text: parent.width < Theme.control(94) ? "" : resultRow.speaker
                            color: Theme.muted
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                        }
                        Text {
                            anchors.left: author.right; anchors.leftMargin: 4; anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter; horizontalAlignment: Text.AlignRight
                            readonly property bool timeOnly: parent.width - author.x - author.width - 4 < Theme.control(65)
                            text: !resultRow.date ? resultRow.location : timeOnly ? resultRow.date.slice(-5) : resultRow.date
                            color: Theme.muted; elide: Text.ElideLeft
                            font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                        }
                    }
                }
            }
        }
    }
}
