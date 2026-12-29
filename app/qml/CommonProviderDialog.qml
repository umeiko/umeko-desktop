import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "commonProviderDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(440, parent.width - 32)
    height: Math.min(form.implicitHeight + 48, parent.height - 32)
    padding: 24; modal: true; focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    onOpened: form.reset()
    onClosed: form.reset()
    background: Rectangle { color: Theme.surface; radius: 14; border.color: Theme.line }
    Overlay.modal: Rectangle { color: "#66000000" }
    contentItem: Flickable {
        id: providerScroll
        objectName: "commonProviderScroll"
        contentHeight: form.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        CommonProviderForm {
            id: form
            width: providerScroll.width
            onReturnToTop: providerScroll.contentY = 0
            onCancelled: root.close()
            onAdded: root.close()
        }
    }
}
