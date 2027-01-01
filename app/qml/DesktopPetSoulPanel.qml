import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Item {
    id: root
    required property var pet
    objectName: "desktopPetSoulPanel"
    property bool embedded: false
    property bool sleepOnly: false
    signal hooksRequested()
    onVisibleChanged: if (visible && embedded) refresh(false)
    onSleepOnlyChanged: hookScroll.contentItem.contentY = 0
    property int currentTab: 0
    property var snap: ({ state: {}, memories: [], thoughts: [], diary: [], soul_md: "", user_md: "", enabled: false, persona: "yanami", presets: [], timeHooks: [], sleep: {}, dnd: false, hooksEnabled: true, degraded: false })
    property bool userDirty: false
    property bool soulDirty: false
    property string statusNotice: ""
    property string errorText: ""
    property bool resetKeepSoul: true
    property string editingHookId: ""
    property bool editingHookBuiltin: false
    property string hookFormError: ""

    readonly property var st: snap.state || ({})
    readonly property var memories: snap.memories || []
    readonly property var thoughts: snap.thoughts || []
    readonly property var diaryList: snap.diary || []
    readonly property var timeHooks: sleepOnly
        ? (snap.timeHooks || []).filter(row => row.kind === "sleep_consolidation")
        : (snap.timeHooks || [])
    readonly property var sleepInfo: snap.sleep || ({ enabled: true, time: "03:00", running: false, lastSleepDay: "", lastSleepAt: "", lastStatus: "", lastError: "" })
    readonly property var presets: snap.presets || []
    readonly property string activePersona: snap.persona || "yanami"
    readonly property var activePresetObj: {
        for (let i = 0; i < presets.length; i++) {
            if (presets[i].id === activePersona) return presets[i]
        }
        return presets.length > 0 ? presets[0] : ({ id: "yanami", name: I18n.t("八奈见杏菜（默认）"), description: "" })
    }

    function openHookEditor(row) {
        hookFormError = ""
        if (row) {
            editingHookId = row.id || ""
            editingHookBuiltin = !!row.builtin
            hookNameField.text = row.name || ""
            hookKindPicker.currentIndex = (row.kind === "sleep_consolidation") ? 1 : 0
            hookModePicker.currentIndex = (row.mode === "first_open_after") ? 1 : 0
            hookTimeField.text = row.time || "09:00"
            hookPromptField.text = row.prompt || ""
            hookEnabledSwitch.checked = row.enabled !== false
        } else {
            editingHookId = ""
            editingHookBuiltin = false
            hookNameField.text = ""
            hookKindPicker.currentIndex = 0
            hookModePicker.currentIndex = 0
            hookTimeField.text = "15:30"
            hookPromptField.text = ""
            hookEnabledSwitch.checked = true
        }
        hookEditorDialog.open()
    }

    function invokeAction(action, args, notice, forceEditors) {
        const res = pet.soulAction(action, args || {})
        if (!res || !res.ok) {
            errorText = (res && res.error) ? res.error : I18n.t("操作失败")
            return false
        }
        errorText = ""
        if (res.result) {
            snap = res.result
            if (forceEditors) {
                userEditor.text = snap.user_md || ""
                soulEditor.text = snap.soul_md || ""
                userDirty = false
                soulDirty = false
            }
        }
        if (notice) {
            statusNotice = notice
            noticeTimer.restart()
        }
        return true
    }

    function refresh(forceEditors) {
        const res = pet.soulAction("snapshot", {})
        if (!res || !res.ok) {
            errorText = (res && res.error) ? res.error : I18n.t("无法读取人格状态")
            return
        }
        errorText = ""
        snap = res.result || ({})
        if (forceEditors || !userDirty) {
            userEditor.text = snap.user_md || ""
            userDirty = false
        }
        if (forceEditors || !soulDirty) {
            soulEditor.text = snap.soul_md || ""
            soulDirty = false
        }
    }

    function mutate(args, notice, forceEditors) {
        const res = pet.soulAction("update", args || {})
        if (!res || !res.ok) {
            errorText = (res && res.error) ? res.error : I18n.t("操作失败")
            return false
        }
        errorText = ""
        snap = res.result || ({})
        if (forceEditors) {
            userEditor.text = snap.user_md || ""
            soulEditor.text = snap.soul_md || ""
            userDirty = false
            soulDirty = false
        }
        if (notice) {
            statusNotice = notice
            noticeTimer.restart()
        }
        return true
    }

    Component.onCompleted: if (embedded) refresh(true)

    Connections {
        target: root.pet
        function onSoulChanged() {
            if (root.visible) root.refresh(false)
        }
    }

    Timer {
        id: noticeTimer
        interval: 2600
        onTriggered: root.statusNotice = ""
    }

    component TitleHelp: RowLayout {
        required property string text
        required property string help
        property bool showHelp: true
        Layout.fillWidth: true
        spacing: 4
        Text {
            Layout.minimumWidth: 0
            text: parent.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsBodySize(visible)
            font.weight: Font.DemiBold
            color: Theme.settingsInk
            wrapMode: Text.Wrap
        }
        HelpButton { help: parent.help; visible: parent.showHelp }
        Item { Layout.fillWidth: true }
    }

    component SoulBtn: Button {
        id: btn
        property bool primary: false
        property bool danger: false
        hoverEnabled: true
        opacity: enabled ? 1 : 0.45
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsBodySize(visible)
        implicitHeight: Math.round(32 * Theme.fontScale)
        leftPadding: 12 * Theme.fontScale
        rightPadding: 12 * Theme.fontScale
        HoverHandler { cursorShape: btn.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
        background: Rectangle {
            radius: 8
            color: btn.danger
                ? (btn.hovered ? Theme.danger : Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.14))
                : btn.primary
                    ? (btn.hovered ? Theme.accent : Theme.accentBg)
                    : (btn.hovered ? Theme.settingsSelected : Theme.settingsSurface)
            border.color: btn.danger ? Theme.danger : (btn.primary ? Theme.accent : Theme.settingsLine)
        }
        contentItem: Text {
            text: btn.text
            font: btn.font
            color: (btn.danger && btn.hovered) || (btn.primary && btn.hovered) ? "#ffffff"
                : btn.danger ? Theme.danger
                : btn.primary ? Theme.accent
                : Theme.settingsInk
            verticalAlignment: Text.AlignVCenter
            horizontalAlignment: Text.AlignHCenter
        }
    }

    component StatBar: RowLayout {
        id: statRow
        property string label: ""
        property int value: 0
        property color barColor: Theme.accent
        Layout.fillWidth: true
        spacing: 10
        Text {
            text: statRow.label
            color: Theme.settingsMuted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsBodySize(visible)
            Layout.preferredWidth: 46 * Theme.fontScale
        }
        Rectangle {
            id: statTrack
            Layout.fillWidth: true
            implicitHeight: 8
            height: 8
            radius: 4
            color: Theme.settingsSelected
            Rectangle {
                width: Math.round(statTrack.width * Math.max(0, Math.min(100, statRow.value)) / 100)
                height: statTrack.height
                radius: 4
                color: statRow.barColor
            }
        }
        Text {
            text: String(statRow.value)
            color: Theme.settingsInk
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsBodySize(visible)
            font.bold: true
            horizontalAlignment: Text.AlignRight
            Layout.preferredWidth: 30 * Theme.fontScale
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        // The embedded page already exposes the pet plugin's own persona controls.
        Rectangle {
            visible: !root.embedded
            Layout.fillWidth: true
            radius: Theme.radius(8)
            color: Theme.settingsSurface
            border.color: root.snap.enabled ? Theme.accent : Theme.settingsLine
            implicitHeight: masterCol.implicitHeight + 22
            ColumnLayout {
                id: masterCol
                anchors.fill: parent
                anchors.margins: 12
                spacing: 10
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    TitleHelp {
                        text: I18n.t("为桌面伴侣注入人格")
                        help: I18n.t("开启后将在内置「悬浮小助手」的 Pi 对话层叠加灵魂、情绪惯性与长期记忆，保留原有上下文与全部工具；同时自动接管基础「人物设定」。")
                    }
                    Toggle {
                        id: masterSwitch
                        objectName: "petSoulEnabledSwitch"
                        checked: !!root.snap.enabled
                        onToggled: root.mutate({ enabled: checked }, checked ? I18n.t("已开启桌面伴侣人格注入") : I18n.t("已关闭人格注入（恢复基础人物设定）"), false)
                    }
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsLine }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        text: I18n.t("当前人格")
                        color: Theme.settingsInk
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize(visible)
                        font.weight: Font.DemiBold
                    }
                    HelpButton {
                        help: [root.activePresetObj?.description || "", I18n.t("每个人格拥有独立记忆、情绪与对话空间")].filter(Boolean).join("\n")
                    }
                    SettingsPicker {
                        id: personaPicker
                        objectName: "petSoulPersonaPicker"
                        Layout.fillWidth: true
                        implicitHeight: Math.round(34 * Theme.fontScale)
                        model: root.presets
                        textRole: "name"
                        valueRole: "id"
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize(visible)
                        background: Rectangle {
                            radius: 8
                            color: personaPicker.hovered ? Theme.settingsSelected : Theme.settingsSurface
                            border.color: personaPicker.activeFocus ? Theme.accent : Theme.settingsLine
                        }
                        currentIndex: {
                            for (let i = 0; i < root.presets.length; i++) {
                                if (root.presets[i].id === root.activePersona) return i
                            }
                            return 0
                        }
                        onActivated: {
                            const val = currentValue
                            if (val === "custom") {
                                root.mutate({ persona: "custom" }, I18n.t("已切换为自定义人格，已切入其独立记忆空间"), true)
                            } else {
                                root.mutate({ persona: val }, I18n.t("已切换人格并切入其独立记忆空间"), true)
                            }
                        }
                    }
                }
            }
        }

        // Tabs
        RowLayout {
            visible: !root.embedded
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: [
                    I18n.t("状态与心智"),
                    I18n.t("记忆与画像"),
                    I18n.t("Hook 规则"),
                    I18n.t("灵魂与手账"),
                    I18n.t("设置")
                ]
                delegate: Button {
                    required property int index
                    required property string modelData
                    objectName: "petSoulTab_" + index
                    Layout.fillWidth: true
                    implicitHeight: Math.round(32 * Theme.fontScale)
                    text: modelData
                    hoverEnabled: true
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    onClicked: root.currentTab = index
                    background: Rectangle {
                        radius: 8
                        color: root.currentTab === index ? Theme.accentBg : (hovered ? Theme.settingsSelected : Theme.settingsSurface)
                        border.color: root.currentTab === index ? Theme.accent : Theme.settingsLine
                    }
                    contentItem: Text {
                        text: modelData
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize(visible)
                        font.weight: root.currentTab === index ? Font.DemiBold : Font.Normal
                        color: root.currentTab === index ? Theme.accent : Theme.settingsInk
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                }
            }
        }

        // Feedback banners
        Text {
            visible: !!root.errorText
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: root.errorText
            color: Theme.danger
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
        }
        Text {
            visible: !!root.statusNotice && !root.errorText
            Layout.fillWidth: true
            text: root.statusNotice
            color: Theme.accent
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
        }

        // Tab Stack
        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: root.currentTab

            // TAB 0: Status & Inner Thoughts
            ScrollView {
                clip: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: parent.width
                    spacing: 12

                    Rectangle {
                        Layout.fillWidth: true
                        radius: Theme.radius(8)
                        color: Theme.settingsSurface
                        border.color: Theme.settingsLine
                        implicitHeight: statCol.implicitHeight + 24
                        ColumnLayout {
                            id: statCol
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 10
                            RowLayout {
                                Layout.fillWidth: true
                                Text {
                                    text: I18n.t("当前情绪与关系")
                                    color: Theme.settingsInk
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsBodySize(visible)
                                    font.weight: Font.DemiBold
                                    Layout.fillWidth: true
                                }
                                Rectangle {
                                    radius: 999
                                    color: Theme.accentBg
                                    implicitWidth: stageText.implicitWidth + 16
                                    implicitHeight: 22
                                    Text {
                                        id: stageText
                                        objectName: "petSoulStageLabel"
                                        anchors.centerIn: parent
                                        text: root.st.stage_label || I18n.t("熟悉伙伴")
                                        color: Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        font.weight: Font.DemiBold
                                    }
                                }
                            }
                            StatBar { label: I18n.t("心情"); value: root.st.mood ?? 76; barColor: "#f59e0b" }
                            StatBar { label: I18n.t("精力"); value: root.st.energy ?? 80; barColor: "#10b981" }
                            StatBar { label: I18n.t("默契"); value: root.st.bond ?? 35; barColor: Theme.accent }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                Text {
                                    text: I18n.t("当前情绪: ") + (root.st.last_emotion || "warm")
                                        + "  ·  " + I18n.t("退避等级: ") + String(root.st.backoff_level || 0)
                                        + ((root.st.disgust_turns || 0) > 0 ? ("  ·  " + I18n.t("厌恶防备锁定中")) : "")
                                    color: (root.st.disgust_turns || 0) > 0 ? Theme.danger : Theme.settingsMuted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                }
                                SoulBtn {
                                    text: I18n.t("重置退避")
                                    visible: (root.st.backoff_level || 0) > 0
                                    onClicked: root.mutate({ reset_backoff: true }, I18n.t("已重置主动打扰退避等级"), false)
                                }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        TitleHelp {
                            text: I18n.t("内心独白与门控日志") + " (" + root.thoughts.length + ")"
                            help: I18n.t("暂无内心独白记录。开启人格注入并与「悬浮小助手」对话后，这里会实时记录她的内心想法与门控决策。")
                            showHelp: root.thoughts.length === 0
                        }
                        SoulBtn { text: I18n.t("刷新"); onClicked: root.refresh(false) }
                    }


                    Repeater {
                        model: root.thoughts
                        delegate: Rectangle {
                            required property var modelData
                            Layout.fillWidth: true
                            radius: 10
                            color: Theme.settingsSurface
                            border.color: Theme.settingsLine
                            implicitHeight: thCol.implicitHeight + 18
                            ColumnLayout {
                                id: thCol
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        text: modelData.trigger || I18n.t("对话回应")
                                        color: Theme.settingsMuted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        Layout.fillWidth: true
                                    }
                                    Text {
                                        text: modelData.decision || ""
                                        color: Theme.accent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        font.weight: Font.DemiBold
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    text: "“" + (modelData.thought || "") + "”"
                                    color: Theme.settingsInk
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsBodySize(visible)
                                }
                                Text {
                                    text: I18n.t("关怀价值 ") + String(modelData.care_value ?? "-") + "  ·  " + I18n.t("打扰成本 ") + String(modelData.interruption_cost ?? "-")
                                    color: Theme.settingsMuted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                }
                            }
                        }
                    }
                }
            }

            // TAB 1: Memories & USER.md
            ScrollView {
                clip: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: parent.width
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        TextField {
                            id: newMemoryField
                            objectName: "petSoulAddMemoryInput"
                            Layout.fillWidth: true
                            placeholderText: I18n.t("添加一条长期记忆")
                            color: Theme.settingsInk
                            placeholderTextColor: Theme.settingsMuted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            background: Rectangle { radius: 8; color: Theme.settingsSurface; border.color: newMemoryField.activeFocus ? Theme.accent : Theme.settingsLine }
                            onAccepted: addMemBtn.clicked()
                        }
                        HelpButton {
                            help: I18n.t("手动添加一条长期记忆（例如：晚上 11 点后别提醒工作）")
                        }
                        SoulBtn {
                            id: addMemBtn
                            objectName: "petSoulAddMemoryButton"
                            primary: true
                            text: I18n.t("记住")
                            enabled: newMemoryField.text.trim().length >= 4
                            onClicked: {
                                if (root.mutate({ add_memory: { text: newMemoryField.text.trim(), category: "手动添加", valid_until: "长期" } }, I18n.t("已写入长期记忆"), false)) {
                                    newMemoryField.text = ""
                                }
                            }
                        }
                    }

                    TitleHelp {
                        text: I18n.t("她记住的关于你的事") + " (" + root.memories.length + ")"
                        help: I18n.t("还没有记录下长期记忆。聊天中透露的偏好与约定会自动去重保存，清空 Pi 聊天记录也不会丢失。")
                        showHelp: root.memories.length === 0
                    }


                    Repeater {
                        model: root.memories
                        delegate: Rectangle {
                            required property var modelData
                            Layout.fillWidth: true
                            radius: 10
                            color: Theme.settingsSurface
                            border.color: Theme.settingsLine
                            implicitHeight: memRow.implicitHeight + 16
                            RowLayout {
                                id: memRow
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 8
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text {
                                        text: "[" + (modelData.category || "记忆") + "] · " + (modelData.valid_until || "长期")
                                        color: Theme.settingsMuted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        wrapMode: Text.Wrap
                                        text: modelData.text || ""
                                        color: Theme.settingsInk
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsBodySize(visible)
                                    }
                                }
                                SoulBtn {
                                    danger: true
                                    text: I18n.t("遗忘")
                                    onClicked: root.mutate({ delete_memory_id: modelData.id }, I18n.t("已删除该条记忆"), false)
                                }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "USER.md · " + I18n.t("她眼中的你")
                            color: Theme.settingsInk
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            font.weight: Font.DemiBold
                            Layout.fillWidth: true
                        }
                        SoulBtn {
                            primary: true
                            text: I18n.t("保存 USER.md")
                            enabled: root.userDirty
                            onClicked: {
                                if (root.mutate({ user_md: userEditor.text }, I18n.t("已保存 USER.md"), false)) {
                                    root.userDirty = false
                                }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 150 * Theme.fontScale
                        radius: 10
                        color: Theme.settingsSurface
                        border.color: userEditor.activeFocus ? Theme.accent : Theme.settingsLine
                        ScrollView {
                            anchors.fill: parent
                            anchors.margins: 8
                            clip: true
                            TextArea {
                                id: userEditor
                                objectName: "petSoulUserEditor"
                                wrapMode: TextArea.Wrap
                                textFormat: Text.PlainText
                                color: Theme.settingsInk
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsMetaSize(visible)
                                background: null
                                onTextChanged: if (activeFocus) root.userDirty = true
                            }
                        }
                    }
                }
            }

            // TAB 2: Time & Event Hooks
            ScrollView {
                id: hookScroll
                clip: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: parent.width
                    spacing: 12

                    Rectangle {
                        Layout.fillWidth: true
                        radius: Theme.radius(8)
                        color: Theme.settingsSurface
                        border.color: Theme.settingsLine
                        visible: !root.sleepOnly
                        implicitHeight: hookTopCol.implicitHeight + 22
                        ColumnLayout {
                            id: hookTopCol
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 8
                            RowLayout {
                                Layout.fillWidth: true
                                TitleHelp {
                                    text: I18n.t("启用时间与 Umeko 内部事件 Hook")
                                    help: I18n.t("按下方时间 Hook 列表及 Umeko 内部任务事件触发主动互动，绝不监控系统键鼠或外部窗口。")
                                }
                                Toggle {
                                    objectName: "petSoulHooksSwitch"
                                    checked: !!root.snap.hooksEnabled
                                    onToggled: root.mutate({ hooksEnabled: checked }, checked ? I18n.t("已启用时间与内部事件 Hook") : I18n.t("已暂停所有自动 Hook"), false)
                                }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        visible: !root.sleepOnly
                        spacing: 8
                        Text {
                            text: I18n.t("时间 Hook 列表") + " (" + root.timeHooks.length + ")"
                            color: Theme.settingsInk
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            font.weight: Font.DemiBold
                            Layout.fillWidth: true
                        }
                        SoulBtn {
                            text: I18n.t("恢复内置默认")
                            onClicked: root.invokeAction("reset_hooks", {}, I18n.t("已恢复内置时间 Hook 默认设置"), false)
                        }
                        SoulBtn {
                            objectName: "petSoulAddHookButton"
                            primary: true
                            text: I18n.t("+ 新建 Hook")
                            onClicked: root.openHookEditor(null)
                        }
                    }

                    RowLayout {
                        visible: root.sleepOnly
                        Layout.fillWidth: true
                        TitleHelp {
                            text: I18n.t("睡眠整理")
                            help: I18n.t("睡眠整理会在指定时间静默更新记忆、画像和手账。")
                        }
                        SoulBtn {
                            text: I18n.t("前往 Hook 规则")
                            onClicked: root.hooksRequested()
                        }
                    }
                    Repeater {
                        model: root.timeHooks
                        delegate: Rectangle {
                            required property var modelData
                            readonly property bool isSleepHook: modelData.kind === "sleep_consolidation"
                            Layout.fillWidth: true
                            radius: 10
                            color: Theme.settingsSurface
                            border.color: modelData.enabled ? Theme.settingsLine : Theme.settingsSelected
                            opacity: modelData.enabled ? 1.0 : 0.65
                            implicitHeight: hkCol.implicitHeight + 20
                            ColumnLayout {
                                id: hkCol
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        text: modelData.name || ""
                                        Layout.minimumWidth: 0
                                        wrapMode: Text.Wrap
                                        color: Theme.settingsInk
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsBodySize(visible)
                                        font.weight: Font.DemiBold
                                    }
                                    HelpButton {
                                        visible: (modelData.defaultHook || modelData.builtin) && !!help
                                        help: modelData.prompt || ""
                                    }
                                    Rectangle {
                                        radius: 999
                                        color: (modelData.defaultHook || isSleepHook) ? Theme.accentBg : (modelData.builtin ? Theme.accentBg : Theme.settingsSelected)
                                        border.color: modelData.defaultHook ? Theme.accent : "transparent"
                                        implicitWidth: hkTag.implicitWidth + 12
                                        implicitHeight: 18
                                        Text {
                                            id: hkTag
                                            anchors.centerIn: parent
                                            text: modelData.defaultHook
                                                ? I18n.t("默认 · 睡眠整理")
                                                : (isSleepHook
                                                    ? I18n.t("睡眠整理")
                                                    : (modelData.builtin ? I18n.t("内置") : I18n.t("自定义")))
                                            color: (modelData.defaultHook || modelData.builtin || isSleepHook) ? Theme.accent : Theme.settingsMuted
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.settingsMetaSize(visible)
                                            font.weight: modelData.defaultHook ? Font.DemiBold : Font.Normal
                                        }
                                    }
                                    Rectangle {
                                        radius: 999
                                        color: Theme.settingsSelected
                                        implicitWidth: hkTimeTag.implicitWidth + 12
                                        implicitHeight: 18
                                        Text {
                                            id: hkTimeTag
                                            anchors.centerIn: parent
                                            text: (modelData.mode === "first_open_after"
                                                ? I18n.t("每日 ") + (modelData.time || "06:00") + I18n.t(" 后首次打开")
                                                : I18n.t("每日 ") + (modelData.time || "11:55") + I18n.t(" 到点"))
                                            color: Theme.settingsInk
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.settingsMetaSize(visible)
                                        }
                                    }
                                    Item { Layout.fillWidth: true }
                                    Toggle {
                                        checked: !!modelData.enabled
                                        onToggled: root.invokeAction("toggle_hook", { id: modelData.id, enabled: checked }, checked ? I18n.t("已启用该 Hook") : I18n.t("已关闭该 Hook"), false)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    visible: !modelData.defaultHook && !modelData.builtin && !!text
                                    text: modelData.prompt || ""
                                    color: Theme.settingsInk
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                }
                                Text {
                                    visible: isSleepHook && !!(root.sleepInfo.running || root.sleepInfo.lastStatus || root.sleepInfo.lastError)
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    text: root.sleepInfo.running
                                        ? I18n.t("正在后台安静整理近期记忆与 USER.md 画像…")
                                        : (root.sleepInfo.lastError
                                            ? (I18n.t("上次整理失败：") + root.sleepInfo.lastError)
                                            : (I18n.t("上次整理：") + (root.sleepInfo.lastSleepAt || "") + " · " + (root.sleepInfo.lastStatus || "")))
                                    color: root.sleepInfo.lastError ? Theme.danger : Theme.accent
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        visible: !!modelData.lastTriggeredDay
                                        text: I18n.t("上次触发: ") + (modelData.lastTriggeredDay || "")
                                        color: Theme.settingsMuted
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                    }
                                    Item { Layout.fillWidth: true }
                                    SoulBtn {
                                        primary: isSleepHook
                                        text: isSleepHook
                                            ? (root.sleepInfo.running ? I18n.t("整理中…") : I18n.t("立即整理"))
                                            : I18n.t("测试触发")
                                        enabled: isSleepHook ? !root.sleepInfo.running : !!root.snap.enabled
                                        onClicked: root.invokeAction(
                                            "test_hook",
                                            { id: modelData.id },
                                            isSleepHook ? I18n.t("已开始后台睡眠整理，完成后自动刷新记忆与手账") : I18n.t("已发送触发事件，请留意桌宠气泡"),
                                            false
                                        )
                                    }
                                    SoulBtn {
                                        text: I18n.t("编辑")
                                        onClicked: root.openHookEditor(modelData)
                                    }
                                    SoulBtn {
                                        visible: !modelData.builtin
                                        danger: true
                                        text: I18n.t("删除")
                                        onClicked: root.invokeAction("delete_hook", { id: modelData.id }, I18n.t("已删除自定义 Hook"), false)
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // TAB 3: SOUL.md & Diary
            ScrollView {
                clip: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: parent.width
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "SOUL.md · " + I18n.t("灵魂底色与边界")
                            color: Theme.settingsInk
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            font.weight: Font.DemiBold
                            Layout.fillWidth: true
                        }
                        SoulBtn {
                            text: I18n.t("恢复八奈见默认")
                            onClicked: root.mutate({ persona: "yanami" }, I18n.t("已恢复默认人格（八奈见杏菜）"), true)
                        }
                        SoulBtn {
                            primary: true
                            text: I18n.t("保存 SOUL.md")
                            enabled: root.soulDirty
                            onClicked: {
                                if (root.mutate({ soul_md: soulEditor.text }, I18n.t("已保存 SOUL.md，下次对话立即生效"), false)) {
                                    root.soulDirty = false
                                }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 260 * Theme.fontScale
                        radius: 10
                        color: Theme.settingsSurface
                        border.color: soulEditor.activeFocus ? Theme.accent : Theme.settingsLine
                        ScrollView {
                            anchors.fill: parent
                            anchors.margins: 8
                            clip: true
                            TextArea {
                                id: soulEditor
                                objectName: "petSoulMarkdownEditor"
                                wrapMode: TextArea.Wrap
                                textFormat: Text.PlainText
                                color: Theme.settingsInk
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsMetaSize(visible)
                                background: null
                                onTextChanged: if (activeFocus) root.soulDirty = true
                            }
                        }
                    }

                    Text {
                        text: I18n.t("手账记录") + " (" + root.diaryList.length + ")"
                        color: Theme.settingsInk
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize(visible)
                        font.weight: Font.DemiBold
                    }

                    Text {
                        visible: root.diaryList.length === 0
                        Layout.fillWidth: true
                        text: I18n.t("暂无手账记录。")
                        color: Theme.settingsMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize(visible)
                    }

                    Repeater {
                        model: root.diaryList
                        delegate: Rectangle {
                            required property var modelData
                            Layout.fillWidth: true
                            radius: 10
                            color: Theme.settingsSurface
                            border.color: Theme.settingsLine
                            implicitHeight: dCol.implicitHeight + 18
                            ColumnLayout {
                                id: dCol
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 4
                                Text {
                                    text: modelData.title || I18n.t("今日小记")
                                    color: Theme.settingsInk
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsBodySize(visible)
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.Wrap
                                    text: modelData.body || ""
                                    color: Theme.settingsMuted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                }
                            }
                        }
                    }
                }
            }

            // TAB 4: Settings
            ScrollView {
                clip: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: parent.width
                    spacing: 14

                    Rectangle {
                        Layout.fillWidth: true
                        radius: Theme.radius(8)
                        color: Theme.settingsSurface
                        border.color: Theme.settingsLine
                        implicitHeight: sleepShortcutRow.implicitHeight + 22
                        RowLayout {
                            id: sleepShortcutRow
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 10
                            TitleHelp {
                                text: I18n.t("每日睡眠记忆整理（默认 Hook）")
                                help: I18n.t("睡眠记忆整理与每日问候、吃饭/晚间提醒已统一收拢为 Hook 规则，可自由调整触发时间、开关或立即执行。")
                            }
                            SoulBtn {
                                text: I18n.t("前往 Hook 规则")
                                onClicked: { if (root.embedded) root.hooksRequested(); else root.currentTab = 2 }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        radius: Theme.radius(8)
                        color: Theme.settingsSurface
                        border.color: Theme.settingsLine
                        implicitHeight: setCol.implicitHeight + 24
                        ColumnLayout {
                            id: setCol
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 12

                            Text {
                                text: I18n.t("主动陪伴浓度")
                                color: Theme.settingsInk
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsBodySize(visible)
                                font.weight: Font.DemiBold
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Repeater {
                                    model: [
                                        { id: "quiet", label: I18n.t("静默") },
                                        { id: "restrained", label: I18n.t("克制") },
                                        { id: "warm", label: I18n.t("温暖") },
                                        { id: "lively", label: I18n.t("活泼") }
                                    ]
                                    delegate: SoulBtn {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        text: modelData.label
                                        primary: (root.st.intensity || "warm") === modelData.id
                                        onClicked: root.mutate({ intensity: modelData.id }, I18n.t("已更新陪伴浓度"), false)
                                    }
                                }
                            }

                            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.settingsLine }

                            RowLayout {
                                Layout.fillWidth: true
                                TitleHelp {
                                    text: I18n.t("勿扰模式")
                                    help: I18n.t("开启后所有时间 Hook 与内部事件都不会主动弹出气泡，仅保留你主动发消息时的被动对话。")
                                }
                                Toggle {
                                    checked: !!root.snap.dnd
                                    onToggled: root.mutate({ dnd: checked }, checked ? I18n.t("已开启人格勿扰模式") : I18n.t("已关闭人格勿扰模式"), false)
                                }
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        radius: Theme.radius(8)
                        color: Theme.settingsSurface
                        border.color: Theme.settingsLine
                        implicitHeight: resetCol.implicitHeight + 24
                        ColumnLayout {
                            id: resetCol
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 10
                            TitleHelp {
                                text: I18n.t("数据与重置")
                                help: I18n.t("清空「悬浮小助手」的 Pi 聊天记录不会影响这里的长期记忆。如需清空人格记忆或情绪状态，请使用下方按钮。")
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                SoulBtn {
                                    danger: true
                                    text: I18n.t("重置状态与记忆（保留 SOUL.md）")
                                    onClicked: { root.resetKeepSoul = true; resetConfirmDialog.open() }
                                }
                                SoulBtn {
                                    danger: true
                                    text: I18n.t("完全恢复默认")
                                    onClicked: { root.resetKeepSoul = false; resetConfirmDialog.open() }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    component SoulDialog: Dialog {
        palette.window: Theme.settingsBg
        palette.windowText: Theme.settingsInk
        palette.text: Theme.settingsInk
        palette.button: Theme.settingsSurface
        palette.buttonText: Theme.settingsInk
        palette.dark: Theme.settingsLine
        background: Rectangle {
            color: Theme.settingsBg
            radius: 10
            border.color: Theme.settingsLine
        }
    }

    SoulDialog {
        id: hookEditorDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        objectName: "petSoulHookEditor"
        width: Math.min(460 * Theme.fontScale, parent.width - 32)
        implicitHeight: Math.min(parent.height - 32, hookForm.implicitHeight + 124)
        onOpened: hookFields.contentItem.contentY = 0
        modal: true
        title: root.editingHookId ? I18n.t("编辑时间 Hook") : I18n.t("新建时间 Hook")
        standardButtons: Dialog.Save | Dialog.Cancel
        contentItem: ScrollView {
            id: hookFields
            contentWidth: availableWidth
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                id: hookForm
                width: hookFields.availableWidth
                spacing: 10
                Text { text: I18n.t("Hook 类型"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                SettingsPicker {
                    id: hookKindPicker
                    Layout.fillWidth: true
                    implicitHeight: Math.round(34 * Theme.fontScale)
                    enabled: !root.editingHookBuiltin
                    model: [
                        { id: "chat_prompt", label: I18n.t("定时主动对话（向桌宠发送问候/提醒）") },
                        { id: "sleep_consolidation", label: I18n.t("睡眠记忆整理（静默沉淀记忆、更新 USER.md 与手账）") }
                    ]
                    textRole: "label"
                    valueRole: "id"
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible)
                }
                Text { text: I18n.t("Hook 名称"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                TextField {
                    id: hookNameField
                    Layout.fillWidth: true
                    placeholderText: I18n.t("例如：下午喝水提醒")
                    color: Theme.settingsInk
                    placeholderTextColor: Theme.settingsMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible)
                    background: Rectangle { radius: 8; color: Theme.settingsSurface; border.color: hookNameField.activeFocus ? Theme.accent : Theme.settingsLine }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text { text: I18n.t("触发方式"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                        SettingsPicker {
                            id: hookModePicker
                            Layout.fillWidth: true
                            implicitHeight: Math.round(34 * Theme.fontScale)
                            model: [
                                { id: "at_time", label: I18n.t("每天到点触发") },
                                { id: "first_open_after", label: I18n.t("该时间后每日首次打开触发") }
                            ]
                            textRole: "label"
                            valueRole: "id"
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                        }
                    }
                    ColumnLayout {
                        Layout.preferredWidth: 110 * Theme.fontScale
                        spacing: 4
                        Text { text: I18n.t("时间 (HH:MM)"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                        TextField {
                            id: hookTimeField
                            Layout.fillWidth: true
                            placeholderText: "11:55"
                            color: Theme.settingsInk
                            placeholderTextColor: Theme.settingsMuted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            background: Rectangle { radius: 8; color: Theme.settingsSurface; border.color: hookTimeField.activeFocus ? Theme.accent : Theme.settingsLine }
                        }
                    }
                }
                Text { text: I18n.t("触发场景与内容提示"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible) }
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 92 * Theme.fontScale
                    radius: 8
                    color: Theme.settingsSurface
                    border.color: hookPromptField.activeFocus ? Theme.accent : Theme.settingsLine
                    ScrollView {
                        anchors.fill: parent
                        anchors.margins: 6
                        clip: true
                        TextArea {
                            id: hookPromptField
                            wrapMode: TextArea.Wrap
                            textFormat: Text.PlainText
                            placeholderText: I18n.t("例如：提醒对方喝口水歇两分钟，用平时随口聊天的语气说。")
                            color: Theme.settingsInk
                            placeholderTextColor: Theme.settingsMuted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            background: null
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Text { text: I18n.t("启用此 Hook"); color: Theme.settingsInk; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible); Layout.fillWidth: true }
                    Toggle { id: hookEnabledSwitch; checked: true }
                }
                Text {
                    visible: !!root.hookFormError
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    text: root.hookFormError
                    color: Theme.danger
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                }
            }
        }
        onAccepted: {
            const payload = {
                id: root.editingHookId,
                kind: hookKindPicker.currentValue || "chat_prompt",
                name: hookNameField.text.trim(),
                mode: hookModePicker.currentValue || "at_time",
                time: hookTimeField.text.trim(),
                prompt: hookPromptField.text.trim(),
                enabled: hookEnabledSwitch.checked
            }
            const res = root.pet.soulAction("save_hook", payload)
            if (!res || !res.ok) {
                root.hookFormError = (res && res.error) ? res.error : I18n.t("保存失败")
                hookEditorDialog.open()
                return
            }
            root.snap = res.result || root.snap
            root.errorText = ""
            root.statusNotice = root.editingHookId ? I18n.t("已更新该时间 Hook") : I18n.t("已创建新的时间 Hook")
            noticeTimer.restart()
        }
    }

    SoulDialog {
        id: resetConfirmDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(420, parent.width - 32)
        implicitHeight: Math.max(205, resetMessage.implicitHeight + 130)
        modal: true
        title: I18n.t("确认重置人格数据")
        standardButtons: Dialog.Ok | Dialog.Cancel
        Label {
            id: resetMessage
            width: resetConfirmDialog.width - 40
            wrapMode: Text.Wrap
            color: Theme.settingsInk
            text: root.resetKeepSoul
                ? I18n.t("清空当前情绪状态、内心独白、手账与长期记忆，但保留已编辑的 SOUL.md？")
                : I18n.t("将 SOUL.md、USER.md、记忆、手账与全部情绪状态恢复到出厂默认？")
        }
        onAccepted: {
            const res = root.pet.soulAction("reset", { keepSoul: root.resetKeepSoul })
            if (res && res.ok) {
                root.snap = res.result || ({})
                userEditor.text = root.snap.user_md || ""
                soulEditor.text = root.snap.soul_md || ""
                root.userDirty = false
                root.soulDirty = false
                root.statusNotice = I18n.t("已重置人格数据")
                noticeTimer.restart()
            }
        }
    }
}
