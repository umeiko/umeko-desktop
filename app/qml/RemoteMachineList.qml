import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Basic as Basic
import QtQuick.Layouts
import QtQuick.Window

ColumnLayout {
    id: root
    objectName: "remoteMachineManager"
    signal loginRequested(string name, string host)
    signal engineSettingsRequested()
    signal backRequested()
    signal addRequested()
    signal dismissed()
    readonly property var machines: backend.remoteEnvironments || []
    readonly property string query: search.visible ? search.text.trim().toLowerCase() : ""
    readonly property var results: query ? machines.filter(row =>
        (row.name + " " + row.host).toLowerCase().includes(query)) : machines
    property string expandedName: ""
    property string testingName: ""
    property string testReqId: ""
    property string outcomeName: ""
    property string testError: ""
    spacing: 16

    function testConnection(name) {
        clearResult.stop()
        outcomeName = ""
        testError = ""
        testingName = name
        testReqId = backend.testRemoteEnvironment(name)
    }
    function revealDetails() {
        if (!expandedName) return
        const index = results.findIndex(row => row.name === expandedName)
        const item = index < 0 ? null : rows.itemAt(index)
        if (!item) return
        const bottom = item.y + item.height
        if (item.y < viewport.contentY || bottom > viewport.contentY + viewport.height)
            viewport.contentY = Math.min(item.y, Math.max(0, bottom - viewport.height))
    }
    Connections {
        target: backend
        function onRemoteTestFinished(reqId, result) {
            if (!root.testReqId || reqId !== root.testReqId) return
            root.testError = result.ok ? "" : result.error || I18n.t("连接失败")
            root.outcomeName = root.testingName
            root.testingName = ""
            root.testReqId = ""
            if (result.ok) clearResult.restart()
        }
    }
    Timer {
        id: clearResult
        interval: 3000
        onTriggered: root.outcomeName = ""
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        ActionButton {
            objectName: "remoteMachineManagerBack"
            glyph: "arrow-left"
            quiet: true
            implicitWidth: Theme.control(32)
            implicitHeight: implicitWidth
            hint: I18n.t("返回")
            Accessible.name: hint
            onClicked: root.backRequested()
        }
        Text {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.maximumWidth: implicitWidth
            elide: Text.ElideRight
            text: I18n.t("管理远程机器")
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(18)
            font.weight: Font.DemiBold
            color: Theme.ink
        }
        Rectangle {
            implicitWidth: Math.max(implicitHeight, countLabel.implicitWidth + 14)
            implicitHeight: Theme.control(22)
            radius: height / 2
            color: Theme.hover
            Text {
                id: countLabel
                anchors.centerIn: parent
                text: root.machines.length
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12)
                font.weight: Font.DemiBold
                color: Theme.muted
            }
        }
        Item { Layout.fillWidth: true }
        ActionButton {
            objectName: "remoteManagerAddMachine"
            glyph: "plus"
            text: I18n.t("添加机器")
            primary: true
            implicitHeight: Theme.control(34)
            onClicked: root.addRequested()
        }
        ActionButton {
            objectName: "workspacePickerClose"
            glyph: "x"
            quiet: true
            implicitWidth: Theme.control(32)
            implicitHeight: implicitWidth
            Accessible.name: I18n.t("关闭")
            onClicked: root.dismissed()
        }
    }
    Basic.TextField {
        id: search
        objectName: "remoteMachineSearch"
        Layout.fillWidth: true
        visible: root.machines.length > 5
        onVisibleChanged: if (!visible) clear()
        onTextChanged: viewport.contentY = 0
        implicitHeight: Theme.control(38)
        leftPadding: Theme.control(36)
        rightPadding: Theme.control(36)
        color: Theme.ink
        selectionColor: Theme.selectionBg
        selectedTextColor: Theme.selectionText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(13)
        placeholderText: I18n.t("按名称或地址搜索")
        placeholderTextColor: Theme.muted
        background: Rectangle {
            color: Theme.bg
            radius: Theme.controlRadius
            border.color: search.activeFocus ? Theme.accent : Theme.line
        }
        Glyph {
            name: "search"
            anchors.left: parent.left
            anchors.leftMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            width: Theme.icon(16); height: width
        }
        ActionButton {
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            visible: !!search.text
            quiet: true
            glyph: "x"
            Accessible.name: I18n.t("清空搜索")
            onClicked: search.clear()
        }
    }
    Flickable {
        id: viewport
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(Math.max(140, root.Window.height - Theme.control(220)),
                                         Math.max(contentHeight, search.visible ? Theme.control(360) : 0))
        contentWidth: width
        contentHeight: cards.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {
            policy: viewport.contentHeight > viewport.height ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
        }
        ColumnLayout {
            id: cards
            width: viewport.width - (viewport.contentHeight > viewport.height ? 12 : 0)
            spacing: 10
            Repeater {
                id: rows
                model: root.results
                RemoteMachineCard {
                    Layout.fillWidth: true
                    expanded: root.expandedName === modelData.name
                    testing: root.testingName === modelData.name
                    canTest: !root.testReqId
                    tested: root.outcomeName === modelData.name
                    testError: tested ? root.testError : ""
                    onDetailsRequested: {
                        root.expandedName = expanded ? "" : modelData.name
                        Qt.callLater(root.revealDetails)
                    }
                    onTestRequested: root.testConnection(modelData.name)
                    onLoginRequested: root.loginRequested(modelData.name, modelData.host)
                    onEngineSettingsRequested: root.engineSettingsRequested()
                }
            }
        }
        Text {
            anchors.centerIn: parent
            visible: !root.results.length
            text: I18n.t("没有匹配的机器")
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(13)
        }
    }
}
