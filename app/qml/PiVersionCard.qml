import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SectionCard {
    ColumnLayout { width: parent.width; spacing: 18
        GridLayout {
            Layout.fillWidth: true
            columns: width >= Theme.control(500) ? 2 : 1
            RowLayout {
                Layout.fillWidth: true
                Text { font.family: Theme.fontFamily; Layout.minimumWidth: 0; text: I18n.t(backend.kernelStatus); wrapMode: Text.Wrap; color: Theme.muted; font.pixelSize: Theme.settingsMetaSize(visible) }
                HelpButton { help: I18n.t("仅点击检查或更新时访问 npm 软件源。保留完整 Pi Coding Agent，仅替换内置供应商目录。新内核通过原生工具执行、会话持久化和连接策略验证后再切换；失败保留旧版本。") }
                Item { Layout.fillWidth: true }
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                SettingsAction { objectName: "checkKernelButton"; text: backend.kernelBusy ? I18n.t("处理中…") : I18n.t("检查更新"); glyph: "refresh"; enabled: !backend.kernelBusy && !backend.piManagement.busy; onClicked: backend.checkKernel() }
                SettingsAction { objectName: "updateKernelButton"; text: I18n.t("更新内核"); primary: true; enabled: !backend.kernelBusy && !backend.piManagement.busy && backend.latestVersion !== "" && backend.latestVersion !== backend.kernelVersion; onClicked: backend.updateKernel() }
            }
        }
        BusyIndicator { visible: backend.kernelBusy; running: visible; Layout.alignment: Qt.AlignHCenter; implicitWidth: 25; implicitHeight: 25 }
    }
}
