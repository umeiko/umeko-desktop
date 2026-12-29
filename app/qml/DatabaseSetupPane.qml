import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    objectName: "databaseSetupPane"
    property bool live: false
    signal closed()
    signal openSettingsRequested()
    signal previewDocument(var file)

    RowLayout {
        id: header
        anchors { left: parent.left; right: parent.right; leftMargin: 14; rightMargin: 10 }
        height: Theme.control(52)
        spacing: 8
        Glyph { name: "file-database"; color: Theme.accent }
        Text {
            Layout.fillWidth: true
            text: I18n.t("数据库")
            color: Theme.ink
            font.family: Theme.fontFamily
            font.pixelSize: Theme.font(14)
            font.weight: Font.DemiBold
        }
        DatabaseEngineSwitch { manager: backend.database; active: backend.database.analysisAutoSetup }
        ActionButton {
            objectName: "closeDatabasePaneButton"
            glyph: "x"; quiet: true; hint: I18n.t("关闭")
            Layout.preferredWidth: Theme.control(30); Layout.preferredHeight: Theme.control(30)
            onClicked: root.closed()
        }
    }
    Rectangle { anchors.top: header.bottom; width: parent.width; height: 1; color: Theme.line }
    Flickable {
        anchors { top: header.bottom; left: parent.left; right: parent.right; bottom: parent.bottom }
        contentWidth: width
        contentHeight: setup.height + 32
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        ScrollBar.vertical: ScrollBar {}
        DatabaseSettings {
            id: setup
            x: 16; y: 16; width: Math.max(0, parent.width - 32)
            analysisSession: true
        }
    }
}
