import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "changeReviewSettings"
    required property var sdk
    readonly property bool temporary: sdk.config.checkpoints === false
    property string pending: ""
    property string error: ""
    spacing: 8 * sdk.scale

    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: root.temporary
              ? root.sdk.t("沿用旧版设置，变更记录将在退出时清除。")
              : root.sdk.t("检查点自动保存在本机，保留目标为最近 %1 份，空间预算 %2 MiB。")
                .arg(root.sdk.config.maxCheckpoints || 20).arg(root.sdk.config.maxCheckpointMB || 512)
        color: root.sdk.colors.muted
        font.pixelSize: root.sdk.metaSize ?? Math.max(1, Math.round(12 * root.sdk.scale))
    }
    Button {
        font.pixelSize: root.sdk.bodySize ?? Math.max(1, Math.round(13 * root.sdk.scale))
        visible: root.temporary
        enabled: root.sdk.active && !root.pending
        text: root.sdk.t("恢复默认设置")
        onClicked: {
            const config = Object.assign({}, root.sdk.config)
            delete config.checkpoints
            delete config.autoOpen
            root.error = ""
            root.pending = root.sdk.saveConfig(config)
            if (!root.pending) root.error = root.sdk.t("保存失败，请重试")
        }
    }
    Label {
        visible: !!root.error
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        text: root.error
        color: root.sdk.colors.danger
        font.pixelSize: root.sdk.metaSize ?? Math.max(1, Math.round(12 * root.sdk.scale))
    }
    Connections {
        target: root.sdk
        function onConfigSaved(request, value) {
            if (request !== root.pending) return
            root.pending = ""
            if (!value.ok) root.error = value.error || root.sdk.t("保存失败，请重试")
        }
    }
}
