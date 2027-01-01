import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SectionCard {
    id: card
    objectName: "desktopGitBashSettings"
    readonly property string downloadUrl: "https://git-scm.com/install/windows"
    property int checkRequest: 0
    readonly property bool checking: checkRequest !== 0
    property string checkedPath: ""
    property var checkResult: null

    Connections {
        target: backend
        function onGitBashChecked(request, result) {
            if (request !== card.checkRequest) return
            card.checkRequest = 0
            if (card.checkedPath === gitBashPath.text.trim())
                card.checkResult = result
        }
    }

    ColumnLayout {
        width: parent.width
        spacing: 8
        Text { text: I18n.t("命令行工具"); color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(); font.weight: Font.DemiBold }
        Switch {
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            objectName: "desktopPowerShellEnabled"
            text: I18n.t("允许 Agent 使用 PowerShell")
            checked: backend.desktopSettings.powerShellEnabled
            onToggled: {
                if (!backend.saveDesktopSettings(JSON.stringify({powerShellEnabled: checked})))
                    checked = Qt.binding(() => backend.desktopSettings.powerShellEnabled)
            }
        }
        Switch {
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
            id: preferGitBash
            objectName: "preferGitBash"
            text: I18n.t("仅使用 Git for Windows 提供的 Bash")
            checked: backend.desktopSettings.preferGitBash === true
        }
        Text {
            objectName: "desktopGitBashDownload"
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.RichText
            text: I18n.t("默认优先使用 Git Bash，自动跳过 WSL 启动器。开启后可指定 bash.exe 的完整路径，留空则自动查找。")
                  + "<br><a href=\"" + card.downloadUrl + "\">" + I18n.t("下载 Git for Windows") + "</a>"
            color: Theme.muted; linkColor: Theme.accent
            font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
            onLinkActivated: url => { if (url === card.downloadUrl) Qt.openUrlExternally(url) }
            HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
        }
        InputField {
            id: gitBashPath
            objectName: "gitBashPath"
            Layout.fillWidth: true
            text: backend.desktopSettings.gitBashPath || ""
            placeholderText: "C:\\Program Files\\Git\\bin\\bash.exe"
            Accessible.name: I18n.t("Git Bash 路径")
            onTextChanged: card.checkResult = null
        }
        Text {
            objectName: "checkGitBashResult"
            visible: card.checking || card.checkResult !== null
            Layout.fillWidth: true
            wrapMode: Text.WrapAnywhere
            textFormat: Text.PlainText
            text: card.checking ? I18n.t("正在检查 Git Bash…")
                  : card.checkResult === null ? ""
                  : card.checkResult.status === "available" ? I18n.t("Git Bash 可用") + "\n" + card.checkResult.path
                  : card.checkResult.status === "missing" ? I18n.t("找不到 Git Bash，请检查路径或安装 Git for Windows。")
                  : I18n.t("找到了 bash.exe，但无法运行。请检查 Git for Windows 的安装。")
            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize()
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            SettingsAction {
                objectName: "checkGitBash"
                text: I18n.t("检查 Git Bash")
                enabled: !card.checking
                onClicked: {
                    card.checkedPath = gitBashPath.text.trim()
                    card.checkResult = null
                    card.checkRequest = backend.checkGitBash(card.checkedPath)
                }
            }
            SettingsAction {
                objectName: "saveGitBashSettings"
                text: I18n.t("保存")
                enabled: preferGitBash.checked !== backend.desktopSettings.preferGitBash
                         || gitBashPath.text.trim() !== backend.desktopSettings.gitBashPath
                onClicked: backend.saveDesktopSettings(JSON.stringify({
                    preferGitBash: preferGitBash.checked,
                    gitBashPath: gitBashPath.text.trim()
                }))
            }
        }
    }
}
