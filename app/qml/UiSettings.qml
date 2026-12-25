pragma Singleton
import QtQuick

// Keep one small snapshot per engine. Full provider details belong to the
// settings editors, not to each font, permission or status binding.
QtObject {
    readonly property var snapshot: backend.interfaceSettings || backend.config
    readonly property var agent: snapshot.agent
    readonly property var server: snapshot.server
    readonly property var ui: snapshot.ui
    readonly property string fontFamily: snapshot.fontFamily || ""
    readonly property string theme: snapshot.theme || ""
}
