import QtQuick

AnchoredPidPopup {
    id: root
    objectName: "modelPopup"
    property alias heightLimit: picker.heightLimit
    property alias sideChat: picker.sideChat
    property alias scopedModel: picker.scopedModel
    property alias allowModelGroup: picker.allowModelGroup
    property alias showUnknownConfigHint: picker.showUnknownConfigHint
    signal modelRequested(string provider, string alias)
    signal effortRequested(string effort)
    signal groupRequested()
    signal configure()
    signal configureReasoning(string provider, string alias)
    signal dismissed()
    fullWidth: 365
    fullHeight: picker.implicitHeight
    onAboutToShow: picker.resetSearch()
    onAboutToHide: { focus = false; dismissed() }
    onOpened: picker.focusSearch()
    onClosed: dismissed()
    contentItem: ModelPickerContent {
        id: picker
        popup: root
        onModelRequested: (provider, alias) => root.modelRequested(provider, alias)
        onEffortRequested: effort => root.effortRequested(effort)
        onGroupRequested: root.groupRequested()
        onConfigure: root.configure()
        onConfigureReasoning: (provider, alias) => root.configureReasoning(provider, alias)
    }
}
