import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "coworkTone.js" as CoworkTone

Rectangle {
    id: root
    objectName: "coworkHome"
    required property var service
    signal createRequested(string typeId)
    signal editTypeRequested(string typeId)
    signal openInstanceRequested(string instanceId)

    color: Theme.bg
    clip: true

    function tr(zh, en) { return backend.language === "en" ? en : zh }

    readonly property var instances: service.instances || []
    readonly property var catalog: service.catalog || []
    readonly property var instanceCounts: {
        const counts = {}
        for (const instance of instances)
            counts[instance.typeId] = (counts[instance.typeId] || 0) + 1
        return counts
    }

    // Carry the banner accent into the page background.
    Rectangle {
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: 220
        gradient: Gradient {
            GradientStop { position: 0.0; color: Qt.alpha(Theme.accent, Theme.dark ? 0.08 : 0.045) }
            GradientStop { position: 1.0; color: "transparent" }
        }
    }

    ScrollView {
        id: scroller
        objectName: "coworkHomeScroll"
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

        Item {
            width: scroller.availableWidth
            implicitHeight: container.implicitHeight + 64

            ColumnLayout {
                id: container
                readonly property real maxContentWidth: Math.min(940, Math.max(0, parent.width - 56))
                width: maxContentWidth
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.top: parent.top
                anchors.topMargin: 24
                spacing: 24

                // Hero banner
                Rectangle {
                    id: heroCard
                    Layout.fillWidth: true
                    implicitHeight: heroLayout.implicitHeight + 44
                    radius: 16
                    color: Theme.surface
                    border.color: Theme.line
                    clip: true

                    Rectangle {
                        width: 220; height: 220; radius: 110
                        anchors.right: parent.right; anchors.rightMargin: -56
                        anchors.top: parent.top; anchors.topMargin: -92
                        color: Qt.alpha(Theme.accent, Theme.dark ? 0.12 : 0.07)
                    }
                    Rectangle {
                        width: 140; height: 140; radius: 70
                        anchors.right: parent.right; anchors.rightMargin: 96
                        anchors.bottom: parent.bottom; anchors.bottomMargin: -76
                        color: Qt.alpha(Theme.accent, Theme.dark ? 0.07 : 0.045)
                    }

                    GridLayout {
                        id: heroLayout
                        anchors.fill: parent
                        anchors.margins: 22
                        columns: heroCard.width >= Theme.control(640) ? 2 : 1
                        columnSpacing: 20
                        rowSpacing: 16

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 15

                            Rectangle {
                                Layout.preferredWidth: 48
                                Layout.preferredHeight: 48
                                Layout.alignment: Qt.AlignTop
                                radius: 13
                                color: Theme.accentBg
                                border.color: Qt.alpha(Theme.accent, Theme.dark ? 0.35 : 0.18)
                                Image {
                                    anchors.centerIn: parent
                                    source: "../icons/cowork-mode.svg"
                                    width: 30; height: width
                                    sourceSize: Qt.size(width, height)
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 5

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        text: "Cowork"
                                        color: Theme.ink
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(21)
                                        font.weight: Font.DemiBold
                                    }
                                    ExperimentalBadge {}
                                    Item { Layout.fillWidth: true }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: root.tr(
                                        "为不同任务配置专属 AI 协作者，独立管理工作目录、Tools、Skills 与子智能体。",
                                        "Configure dedicated AI coworkers with scoped working folders, Tools, Skills and subagents."
                                    )
                                    color: Theme.muted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(12)
                                    lineHeight: 1.45
                                    wrapMode: Text.Wrap
                                }
                            }
                        }

                        ActionButton {
                            objectName: "coworkHomeNewType"
                            Layout.alignment: heroLayout.columns === 2 ? (Qt.AlignRight | Qt.AlignVCenter) : Qt.AlignLeft
                            primary: true
                            glyph: "plus"
                            text: root.tr("新建 Coworker", "New coworker")
                            implicitHeight: Theme.control(38)
                            onClicked: root.editTypeRequested("")
                        }
                    }
                }

                // Existing Coworker instances (shown when the user already has instances)
                ColumnLayout {
                    visible: root.instances.length > 0
                    Layout.fillWidth: true
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            text: root.tr("我的 Coworkers", "My Coworkers")
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(14)
                            font.weight: Font.DemiBold
                        }

                        Rectangle {
                            radius: 9
                            color: Theme.accentBg
                            implicitWidth: instanceCountText.implicitWidth + 14
                            implicitHeight: Theme.control(20)
                            Text {
                                id: instanceCountText
                                anchors.centerIn: parent
                                text: String(root.instances.length)
                                color: Theme.accent
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(10)
                                font.weight: Font.DemiBold
                            }
                        }

                        Item { Layout.fillWidth: true }

                        Text {
                            visible: container.width > Theme.control(460)
                            text: root.tr("点击卡片继续协作", "Click a card to jump back in")
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(11)
                        }
                    }

                    Flow {
                        id: instanceFlow
                        Layout.fillWidth: true
                        spacing: 12
                        readonly property int columns: width >= Theme.control(760) ? 3 : width >= Theme.control(460) ? 2 : 1
                        readonly property real cardWidth: Math.floor((width - spacing * (columns - 1)) / columns)

                        Repeater {
                            model: root.instances
                            delegate: Rectangle {
                                id: instanceCard
                                required property var modelData
                                readonly property var tone: CoworkTone.palette(modelData.tone, Theme.dark)
                                readonly property bool highlighted: instanceAction.hovered || instanceAction.activeFocus
                                objectName: "coworkInstanceCard_" + modelData.id
                                width: instanceFlow.cardWidth
                                height: Math.max(76, Math.round(76 * Math.max(1, Theme.fontScale)))
                                radius: 13
                                color: highlighted ? (Theme.dark ? Qt.lighter(Theme.surface, 1.07) : Theme.hover) : Theme.surface
                                border.color: highlighted ? tone.border : Theme.line
                                Behavior on color { ColorAnimation { duration: 130 } }
                                Behavior on border.color { ColorAnimation { duration: 130 } }

                                AbstractButton {
                                    id: instanceAction
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    Accessible.name: instanceCard.modelData.name
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    onClicked: root.openInstanceRequested(instanceCard.modelData.id)
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 13
                                    spacing: 12

                                    CoworkIcon {
                                        objectName: "coworkInstanceIcon_" + instanceCard.modelData.id
                                        typeId: instanceCard.modelData.typeId
                                        typeName: instanceCard.modelData.typeName
                                        tone: instanceCard.modelData.tone
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3

                                        Text {
                                            Layout.fillWidth: true
                                            text: instanceCard.modelData.name
                                            textFormat: Text.PlainText
                                            elide: Text.ElideRight
                                            color: Theme.ink
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.font(13)
                                            font.weight: Font.DemiBold
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 5
                                            Glyph {
                                                name: "folder"
                                                width: Theme.icon(11)
                                                height: Theme.icon(11)
                                                color: Theme.muted
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: instanceCard.modelData.folder + " · " + instanceCard.modelData.typeName
                                                textFormat: Text.PlainText
                                                elide: Text.ElideRight
                                                color: Theme.muted
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.font(11)
                                            }
                                        }
                                    }

                                    Glyph {
                                        name: "arrow-right"
                                        width: Theme.icon(15)
                                        height: Theme.icon(15)
                                        color: instanceCard.highlighted ? instanceCard.tone.fg : Theme.muted
                                        opacity: instanceCard.highlighted ? 1 : 0.55
                                    }
                                }

                                HoverTip {
                                    active: instanceAction.hovered && !!instanceCard.modelData.workspace
                                    text: instanceCard.modelData.workspace || ""
                                }
                            }
                        }
                    }
                }

                // Available Coworker catalog section
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Text {
                            text: root.tr("可用 Coworker", "Available Coworkers")
                            color: Theme.ink
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(14)
                            font.weight: Font.DemiBold
                        }

                        Rectangle {
                            radius: 9
                            color: Theme.surface
                            border.color: Theme.line
                            implicitWidth: catalogCountText.implicitWidth + 14
                            implicitHeight: Theme.control(20)
                            Text {
                                id: catalogCountText
                                anchors.centerIn: parent
                                text: String(root.catalog.length)
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(10)
                                font.weight: Font.DemiBold
                            }
                        }

                        Item { Layout.fillWidth: true }

                        Text {
                            visible: container.width > Theme.control(460)
                            text: root.tr("选择角色卡片即可快速创建实例", "Choose a role card to create an instance")
                            color: Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(11)
                        }
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        columns: width >= Theme.control(760) ? 3 : width >= Theme.control(460) ? 2 : 1
                        columnSpacing: 14
                        rowSpacing: 14

                        Repeater {
                            model: root.catalog
                            delegate: Rectangle {
                                id: typeCard
                                required property var modelData
                                readonly property var tone: CoworkTone.palette(modelData.tone, Theme.dark)
                                readonly property int activeInstances: root.instanceCounts[modelData.id] || 0
                                readonly property bool cardHovered: cardAction.hovered || cardAction.activeFocus || editTypeButton.hovered
                                objectName: "coworkCard_" + modelData.id
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                Layout.preferredWidth: 1
                                Layout.minimumWidth: 0
                                implicitHeight: Math.max(Theme.control(170), cardContent.implicitHeight + 32)
                                radius: 14
                                color: cardHovered ? (Theme.dark ? Qt.lighter(Theme.surface, 1.07) : Theme.surface) : Theme.surface
                                border.color: cardHovered ? tone.border : Theme.line
                                clip: true
                                Behavior on color { ColorAnimation { duration: 140 } }
                                Behavior on border.color { ColorAnimation { duration: 140 } }

                                // Soft top highlight strip revealed on hover.
                                Rectangle {
                                    anchors.top: parent.top
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    height: 3
                                    color: typeCard.tone.fg
                                    opacity: typeCard.cardHovered ? 0.85 : 0
                                    Behavior on opacity { NumberAnimation { duration: 150 } }
                                }

                                AbstractButton {
                                    id: cardAction
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    Accessible.name: root.tr("创建实例：", "Create instance: ") + typeCard.modelData.name
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    onClicked: root.createRequested(typeCard.modelData.id)
                                }

                                ColumnLayout {
                                    id: cardContent
                                    anchors.fill: parent
                                    anchors.margins: 16
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 11

                                        CoworkIcon {
                                            objectName: "coworkTypeIcon_" + typeCard.modelData.id
                                            typeId: typeCard.modelData.id
                                            typeName: typeCard.modelData.name
                                            tone: typeCard.modelData.tone
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 3

                                            Text {
                                                Layout.fillWidth: true
                                                text: typeCard.modelData.name
                                                textFormat: Text.PlainText
                                                wrapMode: Text.Wrap
                                                color: Theme.ink
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.font(14)
                                                font.weight: Font.DemiBold
                                            }

                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 5

                                                Rectangle {
                                                    visible: typeCard.modelData.custom === true
                                                    radius: 4
                                                    color: Theme.accentBg
                                                    implicitWidth: customLabel.implicitWidth + 10
                                                    implicitHeight: customLabel.implicitHeight + 4
                                                    Text {
                                                        id: customLabel
                                                        anchors.centerIn: parent
                                                        text: root.tr("自定义", "Custom")
                                                        color: Theme.accent
                                                        font.family: Theme.fontFamily
                                                        font.pixelSize: Theme.font(9)
                                                        font.weight: Font.Medium
                                                    }
                                                }

                                                Rectangle {
                                                    visible: typeCard.activeInstances > 0
                                                    radius: 4
                                                    color: typeCard.tone.bg
                                                    implicitWidth: activeCountLabel.implicitWidth + 10
                                                    implicitHeight: activeCountLabel.implicitHeight + 4
                                                    Text {
                                                        id: activeCountLabel
                                                        anchors.centerIn: parent
                                                        text: root.tr(typeCard.activeInstances + " 个实例", typeCard.activeInstances + " active")
                                                        color: typeCard.tone.fg
                                                        font.family: Theme.fontFamily
                                                        font.pixelSize: Theme.font(9)
                                                        font.weight: Font.Medium
                                                    }
                                                }

                                                Text {
                                                    visible: !typeCard.modelData.custom && typeCard.activeInstances === 0
                                                    Layout.fillWidth: true
                                                    text: typeCard.modelData.context || ""
                                                    textFormat: Text.PlainText
                                                    elide: Text.ElideRight
                                                    color: Theme.muted
                                                    font.family: Theme.fontFamily
                                                    font.pixelSize: Theme.font(10)
                                                }
                                            }
                                        }

                                        ActionButton {
                                            id: editTypeButton
                                            objectName: "coworkCardEdit_" + typeCard.modelData.id
                                            z: 2
                                            glyph: "settings"
                                            quiet: true
                                            implicitWidth: 30
                                            implicitHeight: 30
                                            opacity: typeCard.cardHovered ? 1 : 0.45
                                            hint: root.tr("配置 Coworker", "Configure Coworker")
                                            Accessible.name: hint
                                            onClicked: root.editTypeRequested(typeCard.modelData.id)
                                            Behavior on opacity { NumberAnimation { duration: 140 } }
                                        }
                                    }

                                    Text {
                                        objectName: "coworkDescription_" + typeCard.modelData.id
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        text: typeCard.modelData.description || root.tr("使用自定义提示词与工具协助完成任务。", "Assists with tasks using custom instructions and tools.")
                                        textFormat: Text.PlainText
                                        color: Theme.muted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(12)
                                        lineHeight: 1.4
                                        wrapMode: Text.Wrap
                                    }

                                    Item { Layout.fillHeight: true }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        // Let the badges wrap within their own column. Their combined
                                        // minimum width must never push the entire card off its grid.
                                        Flow {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            Layout.preferredWidth: 1
                                            spacing: 5
                                            CapabilityChip {
                                                visible: !!typeCard.modelData.fullTools || (typeCard.modelData.toolCount || 0) > 0
                                                label: typeCard.modelData.fullTools ? root.tr("主智能体工具", "Main agent tools")
                                                    : typeCard.modelData.toolCount + " Tools"
                                            }
                                            CapabilityChip {
                                                visible: (typeCard.modelData.skillCount || 0) > 0
                                                label: typeCard.modelData.skillCount + (typeCard.modelData.skillCount === 1 ? " Skill" : " Skills")
                                            }
                                            CapabilityChip {
                                                visible: (typeCard.modelData.subagentCount || 0) > 0
                                                label: root.tr(typeCard.modelData.subagentCount + " 子智能体", typeCard.modelData.subagentCount + " Agents")
                                            }
                                        }
                                        Row {
                                            objectName: "coworkUse_" + typeCard.modelData.id
                                            Layout.alignment: Qt.AlignBottom
                                            spacing: 4
                                            Text {
                                                text: root.tr("使用", "Use")
                                                color: typeCard.cardHovered ? typeCard.tone.fg : Theme.muted
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.font(11)
                                                font.weight: Font.Medium
                                                anchors.verticalCenter: parent.verticalCenter
                                                Behavior on color { ColorAnimation { duration: 140 } }
                                            }
                                            Glyph {
                                                name: "arrow-right"
                                                width: Theme.icon(13)
                                                height: Theme.icon(13)
                                                color: typeCard.cardHovered ? typeCard.tone.fg : Theme.muted
                                                anchors.verticalCenter: parent.verticalCenter
                                                transform: Translate {
                                                    x: typeCard.cardHovered ? 2 : 0
                                                    Behavior on x { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                    }
                }
            }
        }
    }

    component CapabilityChip: Rectangle {
        property string label: ""
        radius: 6
        color: Theme.bg
        border.color: Theme.line
        implicitWidth: chipText.implicitWidth + 10
        implicitHeight: chipText.implicitHeight + 6
        Text {
            id: chipText
            anchors.centerIn: parent
            text: parent.label
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(10)
        }
    }
}
