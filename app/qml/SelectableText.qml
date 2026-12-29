import QtQuick
import Umeko.Text 1.0

TextEdit {
    id: root
    objectName: "selectText_" + messageIndex + "_" + blockIndex
    property var selectionController: null
    property int messageIndex: -1
    property int blockIndex: 0
    property bool conditionalSelection: false
    property bool conversationLinks: false
    property bool replyFiles: false
    function conversationLinkAt(x, y) { return conversationLinks ? linkAt(x, y) : "" }
    function activateConversationLink(href, button, x, y) {
        const info = links.linkInfo(href)
        if (!info.kind) return
        if (button === Qt.RightButton) {
            if (root.selectionController && root.selectionController.openLinkMenu)
                root.selectionController.openLinkMenu(root, info, x, y)
            else {
                linkMenuLoader.active = true
                linkMenuLoader.item.link = info
                linkMenuLoader.item.popup(x, y)
            }
        } else if (info.kind === "file") {
            const item = backend.openConversationFile(info.target)
            if (!item || !item.path) return
            const window = root.Window.window
            if (item.kind === "image") window.previewChatImage(item, [item])
            else window.previewChatDocument(item, "", root.selectionController?.dataSource)
        } else backend.openConversationUrl(info.target)
    }
    onLinkActivated: link => { if (conversationLinks && !selectionController) activateConversationLink(link, Qt.LeftButton, 0, 0) }
    function editorHelper(type, properties) {
        const helper = EditorHelpers.create(type, root)
        for (const key in properties)
            helper[key] = Qt.binding(properties[key])
        helper.document = root.textDocument
        return helper
    }
    readonly property QtObject links: editorHelper("TextLinks", {
        objectName: () => "conversationLinks",
        workspace: () => root.replyFiles ? (backend.replyFileWorkspace || "") : "",
        enabled: () => root.conversationLinks && (root.selectionController && root.selectionController.retainedView || root.visible),
        active: () => {
            if (!root.conversationLinks) return true
            const selection = root.selectionController
            if (selection && !selection.sessionActive) return false
            return !(selection?.dataSource?.busy ?? backend.busy)
        },
        color: () => Theme.accent
    })
    MouseArea {
        anchors.fill: parent; enabled: root.conversationLinks && !root.selectionController
        acceptedButtons: Qt.RightButton
        onPressed: mouse => { if (!root.conversationLinkAt(mouse.x, mouse.y)) mouse.accepted = false }
        onClicked: mouse => root.activateConversationLink(root.conversationLinkAt(mouse.x, mouse.y), mouse.button, mouse.x, mouse.y)
    }
    Loader {
        id: linkMenuLoader; active: false
        sourceComponent: FloatingMenu {
        id: linkMenu; objectName: "conversationLinkMenu"
        property var link: ({})
        ContextAction { visible: linkMenu.link.kind === "file"; text: I18n.t("复制路径"); glyph: "file"; onTriggered: backend.copy(linkMenu.link.target) }
        ContextAction { objectName: "copyConversationUrl"; visible: linkMenu.link.kind === "url"; text: I18n.t("复制网址"); glyph: "copy"; onTriggered: backend.copy(linkMenu.link.target) }
    }
    }
    readOnly: true
    font.family: Theme.fontFamily
    selectByMouse: !selectionController
    persistentSelection: true
    selectionColor: Theme.selectionBg
    selectedTextColor: Theme.selectionText
    Component.onCompleted: if (selectionController) selectionController.attach(root)
    Component.onDestruction: if (selectionController) selectionController.detach(root)
    onTextChanged: if (selectionController) selectionController.refreshSoon()
    onVisibleChanged: if (selectionController) selectionController.refreshSoon()
}
