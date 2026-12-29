import QtQuick
import QtQuick.Controls

FloatingMenu {
    id: menu
    required property var field
    objectName: field.objectName + "ContextMenu"
    readonly property bool selected: field.selectionStart !== field.selectionEnd
    // A separate popup window can return focus to the application root.
    // Restore the editor only after a command, never on an outside click.
    function edit(command) {
        field.forceActiveFocus()
        command()
        if (popupType === Popup.Window) Qt.callLater(function() {
            if (field && field.visible && field.enabled) field.forceActiveFocus()
        })
    }

    ContextAction {
        objectName: menu.field.objectName + "Cut"
        text: I18n.t("剪切")
        visible: !menu.field.readOnly
        enabled: visible && menu.selected
        onTriggered: menu.edit(() => menu.field.cut())
    }
    ContextAction {
        objectName: menu.field.objectName + "Copy"
        text: I18n.t("复制")
        enabled: menu.selected
        onTriggered: menu.edit(() => menu.field.copy())
    }
    ContextAction {
        objectName: menu.field.objectName + "Paste"
        text: I18n.t("粘贴")
        visible: !menu.field.readOnly
        enabled: visible && menu.field.canPaste
        onTriggered: menu.edit(() => menu.field.paste())
    }
    ContextAction {
        objectName: menu.field.objectName + "SelectAll"
        text: I18n.t("全选")
        enabled: menu.field.length > 0
        onTriggered: menu.edit(() => menu.field.selectAll())
    }
}
