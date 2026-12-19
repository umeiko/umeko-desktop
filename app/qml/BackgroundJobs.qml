import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property bool available: true
    property var pendingDetails: null
    readonly property bool detailsVisible: details.visible
    readonly property var jobs: backend.backgroundJobs
    visible: available && jobs.length > 0
    width: Math.max(Theme.control(25), countLabel.implicitWidth + 14)
    height: Theme.control(31)

    onVisibleChanged: if (!visible && jobsPopup.desiredOpen) jobsPopup.close()
    Connections {
        target: backend
        function onViewAboutToChange() {
            root.pendingDetails = null
            if (jobsPopup.desiredOpen) jobsPopup.close()
            if (details.visible) details.close()
        }
    }

    BackgroundJobDetails { id: details }
    function closeDetails() { details.closeTop() }

    ActionButton {
        id: badge
        objectName: "backgroundJobsBadge"
        anchors.centerIn: parent
        width: parent.width
        height: Theme.control(22)
        text: String(root.jobs.length)
        Accessible.name: I18n.t("后台任务（%1）").arg(text)
        hint: jobsPopup.desiredOpen ? "" : Accessible.name
        background: Rectangle {
            radius: 6
            color: badge.hovered || jobsPopup.desiredOpen ? Theme.hover : Theme.accentBg
        }
        contentItem: Text {
            id: countLabel
            text: badge.text
            color: Theme.accent
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(11)
            font.weight: Font.DemiBold
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        onClicked: jobsPopup.toggle()
    }

    AnchoredPidPopup {
        id: jobsPopup
        objectName: "backgroundJobsPopup"
        parent: root
        fullWidth: Theme.control(380)
        fullHeight: title.implicitHeight + jobsList.preferredHeight + panel.spacing + 2 * padding
        exit: Transition { PauseAnimation { duration: root.pendingDetails ? 0 : 800 } }
        onClosed: {
            const job = root.pendingDetails
            root.pendingDetails = null
            if (job) details.showJob(job)
        }
        contentItem: Item {
            clip: true
            ColumnLayout {
                id: panel
                width: Math.max(0, jobsPopup.expandedWidth - 2 * jobsPopup.padding)
                height: Math.max(0, jobsPopup.expandedHeight - 2 * jobsPopup.padding)
                opacity: jobsPopup.contentOpacity
                enabled: jobsPopup.desiredOpen
                spacing: 8
                Text {
                    id: title
                    Layout.fillWidth: true
                    Layout.leftMargin: 5
                    text: I18n.t("后台任务")
                    color: Theme.ink
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(13)
                    font.weight: Font.DemiBold
                }
                ListView {
                    id: jobsList
                    readonly property real rowHeight: Theme.control(53)
                    readonly property real preferredHeight: Math.min(5, root.jobs.length) * rowHeight
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    boundsBehavior: Flickable.StopAtBounds
                    clip: true
                    model: root.jobs
                    ScrollBar.vertical: ScrollBar {}
                    delegate: RowLayout {
                        id: task
                        required property var modelData
                        width: jobsList.width
                        height: jobsList.rowHeight
                        spacing: 8
                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.leftMargin: 5
                            spacing: 3
                            Text {
                                Layout.fillWidth: true
                                text: task.modelData.command.replace(/\s+/g, " ").trim()
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                color: Theme.ink
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12)
                            }
                            Text {
                                Layout.fillWidth: true
                                text: I18n.t(task.modelData.stopping ? "正在停止" : "运行中") + " · " + task.modelData.cwd
                                textFormat: Text.PlainText
                                elide: Text.ElideMiddle
                                color: Theme.muted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(10)
                            }
                        }
                        ActionButton {
                            objectName: "viewBackgroundJobButton_" + task.modelData.id
                            Layout.preferredHeight: Theme.control(28)
                            text: I18n.t("任务详情")
                            glyph: "terminal"; quiet: true
                            onClicked: {
                                root.pendingDetails = task.modelData
                                jobsPopup.close()
                            }
                        }
                        ActionButton {
                            objectName: "stopBackgroundJobButton_" + task.modelData.id
                            Layout.rightMargin: 7
                            Layout.preferredHeight: Theme.control(28)
                            enabled: !task.modelData.stopping
                            text: I18n.t("停止")
                            glyph: "stop"; destructive: true; quiet: true
                            onClicked: backend.stopBackgroundJob(task.modelData.id)
                        }
                    }
                }
            }
        }
    }
}
