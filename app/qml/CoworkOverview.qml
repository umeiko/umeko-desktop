import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    objectName: "coworkHome"
    property var service: backend.cowork
    signal createRequested(string typeId)
    signal editTypeRequested(string typeId)
    signal openInstanceRequested(string instanceId)
    signal newSessionRequested(string instanceId)
    signal cloneInstanceRequested(string instanceId)
    signal deleteInstanceRequested(string instanceId, string name)
    signal renameInstanceRequested(string instanceId, string name)
    signal changeFolderRequested(string instanceId)

    color: Theme.bg
    clip: true

    function tr(zh, en) { return backend.language === "en" ? en : zh }

    Loader {
        id: sharingDialog
        active: false
        function begin(identifier) {
            active = true
            item.begin(identifier)
        }
        sourceComponent: CoworkShareDialog {
            service: root.service.sharing
            onUseRequested: typeId => root.createRequested(typeId)
            onClosed: Qt.callLater(() => { if (sharingDialog.item && !sharingDialog.item.visible) sharingDialog.active = false })
        }
    }

    readonly property var instances: service.instances || []
    readonly property var catalog: service.catalog || []
    readonly property int emptyInstanceCount: {
        let count = 0
        for (const instance of instances)
            if ((instance.sessionCount || 0) === 0) count++
        return count
    }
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
                    border.color: Theme.line
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0.4; color: Theme.surface }
                        GradientStop { position: 1; color: Qt.tint(Theme.surface, Qt.alpha(Theme.accent, Theme.dark ? 0.12 : 0.07)) }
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

                        GridLayout {
                            Layout.alignment: heroLayout.columns === 2 ? (Qt.AlignRight | Qt.AlignVCenter) : Qt.AlignLeft
                            columns: heroCard.width >= Theme.control(344) ? 2 : 1
                            columnSpacing: 8
                            ActionButton {
                                objectName: "coworkHomeInstall"
                                glyph: "download"
                                text: root.tr("安装", "Install")
                                hint: root.tr("从 Git 或本地文件安装 Coworker", "Install a Coworker from Git or a local file")
                                implicitHeight: Theme.control(38)
                                onClicked: sharingDialog.begin("")
                            }
                            ActionButton {
                                objectName: "coworkHomeNewType"
                                primary: true
                                glyph: "plus"
                                text: root.tr("新建 Coworker", "New coworker")
                                implicitHeight: Theme.control(38)
                                onClicked: root.editTypeRequested("")
                            }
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

                        ActionButton {
                            objectName: "coworkPruneEmpty"
                            visible: root.emptyInstanceCount > 0
                            quiet: true
                            glyph: "trash"
                            implicitHeight: Theme.control(26)
                            enabled: !backend.sessionFiles.busy
                            text: root.tr("清理空实例（" + root.emptyInstanceCount + "）",
                                          "Clean up empty (" + root.emptyInstanceCount + ")")
                            onClicked: pruneEmptyPopup.open()
                        }

                        Text {
                            visible: container.width > Theme.control(540)
                            text: root.tr("点击打开，右键可管理", "Click to open, right-click to manage")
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
                            delegate: RoleCard {
                                id: instanceCard
                                required property var modelData
                                readonly property int sessionCount: modelData.sessionCount || 0
                                tone: instanceIcon.colors
                                trigger: instanceAction
                                editHovered: deleteInstanceButton.hovered || deleteInstanceButton.visualFocus
                                objectName: "coworkInstanceCard_" + modelData.id
                                width: instanceFlow.cardWidth
                                height: Math.max(76, Math.round(76 * Math.max(1, Theme.fontScale)))

                                AbstractButton {
                                    id: instanceAction
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    Accessible.name: instanceCard.modelData.name
                                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                                    onClicked: root.openInstanceRequested(instanceCard.modelData.id)
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    z: 1
                                    hoverEnabled: false
                                    acceptedButtons: Qt.RightButton
                                    onClicked: mouse => {
                                        instanceContextMenu.targetInstance = instanceCard.modelData
                                        instanceContextMenu.openAt(mapToItem(root, mouse.x, mouse.y))
                                    }
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 13
                                    spacing: 10

                                    CoworkIcon {
                                        id: instanceIcon
                                        objectName: "coworkInstanceIcon_" + instanceCard.modelData.id
                                        typeId: instanceCard.modelData.typeId
                                        typeName: instanceCard.modelData.typeName
                                        tone: instanceCard.modelData.tone
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: 3

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 6

                                            Text {
                                                Layout.fillWidth: true
                                                Layout.minimumWidth: 0
                                                text: instanceCard.modelData.name
                                                textFormat: Text.PlainText
                                                elide: Text.ElideRight
                                                color: Theme.ink
                                                font.family: Theme.fontFamily
                                                font.pixelSize: Theme.font(13)
                                                font.weight: Font.DemiBold
                                            }

                                            Rectangle {
                                                objectName: "coworkInstanceCount_" + instanceCard.modelData.id
                                                radius: 4
                                                color: instanceCard.sessionCount > 0 ? instanceCard.tone.bg : Theme.bg
                                                border.color: instanceCard.sessionCount > 0 ? "transparent" : Theme.line
                                                implicitWidth: instanceBadgeText.implicitWidth + 10
                                                implicitHeight: instanceBadgeText.implicitHeight + 4
                                                Text {
                                                    id: instanceBadgeText
                                                    anchors.centerIn: parent
                                                    text: instanceCard.sessionCount > 0
                                                        ? root.tr(instanceCard.sessionCount + " 会话", instanceCard.sessionCount + (instanceCard.sessionCount === 1 ? " chat" : " chats"))
                                                        : root.tr("无会话", "Empty")
                                                    color: instanceCard.sessionCount > 0 ? instanceCard.tone.fg : Theme.muted
                                                    font.family: Theme.fontFamily
                                                    font.pixelSize: Theme.font(9)
                                                    font.weight: Font.Medium
                                                }
                                            }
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

                                    ActionButton {
                                        id: deleteInstanceButton
                                        objectName: "coworkOverviewInstanceDelete_" + instanceCard.modelData.id
                                        z: 2
                                        glyph: "trash"
                                        glyphColor: hovered ? Theme.danger : Theme.muted
                                        quiet: true
                                        implicitWidth: 28
                                        implicitHeight: 28
                                        opacity: instanceCard.cardHovered ? 1 : 0.35
                                        enabled: !backend.sessionFiles.busy
                                        hint: root.tr("删除实例", "Delete instance")
                                        Accessible.name: hint
                                        onClicked: root.deleteInstanceRequested(instanceCard.modelData.id, instanceCard.modelData.name)
                                        Behavior on opacity { NumberAnimation { duration: 140 } }
                                    }

                                    Glyph {
                                        name: "arrow-right"
                                        width: Theme.icon(14)
                                        height: Theme.icon(14)
                                        color: instanceCard.cardHovered ? instanceCard.tone.fg : Theme.muted
                                        opacity: instanceCard.cardHovered ? 1 : 0.55
                                    }
                                }

                                HoverTip {
                                    active: instanceAction.hovered && !deleteInstanceButton.hovered && !!instanceCard.modelData.workspace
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
                            delegate: RoleCard {
                                id: typeCard
                                required property var modelData
                                tone: typeIcon.colors
                                trigger: cardAction
                                editHovered: editTypeButton.hovered || editTypeButton.visualFocus || deleteTypeButton.hovered || exportTypeButton.hovered
                                readonly property int activeInstances: root.instanceCounts[modelData.id] || 0
                                objectName: "coworkCard_" + modelData.id
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                Layout.preferredWidth: 1
                                Layout.minimumWidth: 0
                                implicitHeight: Math.max(Theme.control(170), cardContent.implicitHeight + 32)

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
                                            id: typeIcon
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

                                        RowLayout {
                                            spacing: 0
                                            ActionButton {
                                                id: exportTypeButton
                                                objectName: "coworkCardExport_" + typeCard.modelData.id
                                                visible: !!typeCard.modelData.custom
                                                glyph: "share-template"; quiet: true
                                                implicitWidth: 28; implicitHeight: 30
                                                opacity: typeCard.cardHovered ? 1 : 0.72
                                                hint: root.tr("导出 Coworker", "Export Coworker")
                                                Accessible.name: hint
                                                onClicked: sharingDialog.begin(typeCard.modelData.id)
                                            }
                                            ActionButton {
                                                id: deleteTypeButton
                                                objectName: "coworkCardDelete_" + typeCard.modelData.id
                                                visible: !!typeCard.modelData.custom
                                                z: 2
                                                glyph: "trash"; quiet: true
                                                glyphColor: hovered ? Theme.danger : Theme.muted
                                                implicitWidth: 30; implicitHeight: 30
                                                opacity: typeCard.cardHovered ? 1 : 0.72
                                                hint: root.tr("删除自定义 Coworker", "Delete custom Coworker")
                                                Accessible.name: hint
                                                onClicked: deleteTypePopup.ask(typeCard.modelData)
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

    FloatingMenu {
        id: instanceContextMenu
        objectName: "coworkOverviewInstanceMenu"
        property var targetInstance: null
        ContextAction {
            objectName: "coworkOverviewOpen"
            text: root.tr("打开实例", "Open instance")
            glyph: "arrow-right"
            onTriggered: if (instanceContextMenu.targetInstance) root.openInstanceRequested(instanceContextMenu.targetInstance.id)
        }
        ContextAction {
            objectName: "coworkOverviewNewSession"
            text: root.tr("在此实例新增会话", "New conversation in this instance")
            glyph: "plus"
            onTriggered: if (instanceContextMenu.targetInstance) root.newSessionRequested(instanceContextMenu.targetInstance.id)
        }
        ContextAction {
            objectName: "coworkOverviewRename"
            text: root.tr("重命名实例", "Rename instance")
            glyph: "edit"
            enabled: !backend.sessionFiles.busy
            onTriggered: if (instanceContextMenu.targetInstance) root.renameInstanceRequested(instanceContextMenu.targetInstance.id, instanceContextMenu.targetInstance.name)
        }
        ContextAction {
            objectName: "coworkOverviewClone"
            text: root.tr("克隆实例", "Clone instance")
            glyph: "copy"
            enabled: !backend.sessionFiles.busy
            onTriggered: if (instanceContextMenu.targetInstance) root.cloneInstanceRequested(instanceContextMenu.targetInstance.id)
        }
        ContextAction {
            objectName: "coworkOverviewFolder"
            text: root.tr("更换工作目录", "Change working folder")
            glyph: "folder"
            enabled: !backend.sessionFiles.busy
            onTriggered: if (instanceContextMenu.targetInstance) root.changeFolderRequested(instanceContextMenu.targetInstance.id)
        }
        MenuSeparator { contentItem: Rectangle { implicitHeight: 1; color: Theme.line } }
        ContextAction {
            objectName: "coworkOverviewDelete"
            text: root.tr("删除实例", "Delete instance")
            glyph: "trash"
            destructive: true
            enabled: !backend.sessionFiles.busy
            onTriggered: if (instanceContextMenu.targetInstance) root.deleteInstanceRequested(instanceContextMenu.targetInstance.id, instanceContextMenu.targetInstance.name)
        }
    }

    Popup {
        id: deleteTypePopup
        property string typeId
        property string typeName
        property string problem
        readonly property var used: root.instances.filter(row => row.typeId === typeId && row.sessionCount > 0)
        function ask(row) {
            typeId = row.id
            typeName = row.name
            problem = ""
            open()
        }
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(430, parent.width - 40)
        padding: 22; modal: true; focus: true
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 14
            Text {
                Layout.fillWidth: true
                text: root.tr("删除「%1」？", "Delete “%1”?").arg(deleteTypePopup.typeName)
                textFormat: Text.PlainText; wrapMode: Text.Wrap
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(16); font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; lineHeight: 1.45
                text: deleteTypePopup.used.length
                      ? root.tr("下列实例仍有会话。请先确认是否需要保留这些会话，再分别删除实例。工作目录中的文件会保留。",
                                "These instances still have chats. Review them before removing each instance. Files on disk will be kept.")
                      : root.tr("将永久删除角色配置、动作卡片和空实例。工作目录中的资料与产物会保留。",
                              "Permanently remove this role, action cards and empty instances. References and artifacts on disk will be kept.")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(13)
            }
            ListView {
                visible: count > 0
                Layout.fillWidth: true; Layout.preferredHeight: Math.min(4, count) * Theme.control(42)
                model: deleteTypePopup.used; clip: true
                ScrollBar.vertical: ScrollBar {}
                delegate: RowLayout {
                    required property var modelData
                    width: ListView.view.width - 8; height: Theme.control(42)
                    Text {
                        Layout.fillWidth: true; elide: Text.ElideMiddle
                        text: modelData.name + " · " + modelData.folder; textFormat: Text.PlainText
                        font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); color: Theme.ink
                    }
                    ActionButton {
                        text: root.tr("查看", "Open"); quiet: true
                        onClicked: { deleteTypePopup.close(); root.openInstanceRequested(modelData.id) }
                    }
                    ActionButton {
                        text: root.tr("删除实例", "Remove instance"); destructive: true; quiet: true
                        onClicked: {
                            deleteTypePopup.close()
                            root.deleteInstanceRequested(modelData.id, modelData.name)
                        }
                    }
                }
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap
                objectName: "coworkDeleteProblem"
                text: deleteTypePopup.problem; visible: !!text
                color: Theme.danger; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton { text: root.tr("取消", "Cancel"); quiet: true; onClicked: deleteTypePopup.close() }
                ActionButton {
                    objectName: "confirmDeleteTypeButton"
                    visible: !deleteTypePopup.used.length
                    text: root.tr("确认删除", "Delete"); destructive: true
                    onClicked: {
                        deleteTypePopup.problem = root.service.deleteType(deleteTypePopup.typeId)
                        if (!deleteTypePopup.problem) deleteTypePopup.close()
                    }
                }
            }
        }
    }

    Popup {
        id: pruneEmptyPopup
        objectName: "coworkPruneEmptyPopup"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(440, parent.width - 40)
        padding: 22
        modal: true
        focus: true
        background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.line }
        contentItem: ColumnLayout {
            spacing: 14
            Text {
                Layout.fillWidth: true
                text: root.tr("清理空实例？", "Remove empty instances?")
                color: Theme.ink
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(15, visible)
                font.weight: Font.Medium
            }
            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                text: root.tr(
                    "将删除 %1 个没有会话记录的空 Coworker 实例，操作不可恢复。工作目录中的文件会保留。",
                    "Remove %1 Coworker instances that have no conversations. This cannot be undone. Files in the working folder are kept."
                ).arg(root.emptyInstanceCount)
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, visible)
                lineHeight: 1.45
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: root.tr("取消", "Cancel")
                    quiet: true
                    onClicked: pruneEmptyPopup.close()
                }
                ActionButton {
                    objectName: "confirmPruneEmptyButton"
                    text: root.tr("确认清理", "Remove")
                    destructive: true
                    enabled: !backend.sessionFiles.busy
                    onClicked: {
                        pruneEmptyPopup.close()
                        root.service.pruneEmptyInstances()
                    }
                }
            }
        }
    }

    // Keep the tint and stroke on the same rounded surface. Item.clip is rectangular.
    component RoleCard: Rectangle {
        id: frame
        required property var tone
        required property AbstractButton trigger
        property bool editHovered: false
        readonly property bool cardHovered: trigger.hovered || trigger.visualFocus || editHovered
        radius: 14
        border.color: trigger.visualFocus ? tone.fg : cardHovered ? tone.border : Theme.line
        Behavior on border.color { ColorAnimation { duration: 140 } }
        gradient: Gradient {
            GradientStop {
                position: 0
                color: frame.trigger.down ? frame.tone.bg : frame.cardHovered
                    ? Qt.tint(Theme.surface, Qt.alpha(frame.tone.bg, Theme.dark ? 0.75 : 0.52))
                    : Theme.surface
                Behavior on color { ColorAnimation { duration: 140 } }
            }
            GradientStop { position: 1; color: Theme.surface }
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
