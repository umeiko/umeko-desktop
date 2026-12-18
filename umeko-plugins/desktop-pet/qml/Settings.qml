import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ColumnLayout {
    id:root
    objectName:"desktopPetSettings"
    required property var sdk
    property var snapshot: ({config:{},appearances:[],state:{}})
    property string error:""
    property string personaId:""
    property bool personaDirty:false
    property var pending: ({})
    property string gitImportStatus:""
    property string gitImportError:""
    property string gitImportToken:""
    property string gitImportCallId:""
    readonly property var cfg:snapshot.config || ({})
    readonly property var packs:snapshot.appearances || []
    readonly property var soulPresets:snapshot.soulPresets || [
        {id:"yanami",name:root.sdk.t("八奈见杏菜（默认）"),description:root.sdk.t("原作气口 · 嘴硬护短 · 鲜明好恶与真实嫌弃边界")},
        {id:"komari",name:root.sdk.t("小鞠知花"),description:root.sdk.t("原作气口 · 社恐别扭 · 细心惦记与冷淡防线")},
        {id:"tiara",name:root.sdk.t("马剃天爱星"),description:root.sdk.t("原作气口 · 认真较真 · 嘴硬易害羞但极其可靠")},
        {id:"companion",name:root.sdk.t("自然桌面伙伴"),description:root.sdk.t("通用原味 · 克制自然 · 不抢戏且有独立边界")},
        {id:"custom",name:root.sdk.t("自定义人格"),description:root.sdk.t("自由编辑 SOUL.md，完全按你的设定运行")}
    ]
    readonly property string selectedSoulPersona:root.cfg.soulPersona || "yanami"
    implicitHeight:childrenRect.height
    spacing:14
    component PetButton:Button {
        id:control
        hoverEnabled:true;opacity:enabled?1:0.45
        font.pixelSize:12*root.sdk.scale
        implicitHeight:38*root.sdk.scale
        leftPadding:14*root.sdk.scale;rightPadding:14*root.sdk.scale
        HoverHandler {cursorShape:control.enabled?Qt.PointingHandCursor:Qt.ArrowCursor}
        background:Rectangle {radius:8;color:control.down?root.sdk.colors.accentBg:control.hovered?root.sdk.colors.hover:root.sdk.colors.surface;border.color:root.sdk.colors.line}
        contentItem:Text {text:control.text;font:control.font;color:root.sdk.colors.ink;verticalAlignment:Text.AlignVCenter;horizontalAlignment:Text.AlignHCenter}
    }
    function call(method,args) {
        const id=sdk.call(method,args || {})
        if(id) pending[id]=method
        return id
    }
    function refresh(){if(sdk.active)call("status",{})}
    function cancelGitImport() {
        const state=root.snapshot.state || ({})
        const token=root.gitImportToken || (state.gitImporting ? state.importId : "")
        if(token) root.call("cancelGitImport",{importId:token})
        root.gitImportToken=""
        root.gitImportCallId=""
        root.gitImportStatus=""
    }
    Component.onCompleted:refresh()
    Component.onDestruction: {
        if(root.gitImportToken || root.gitImportCallId) root.cancelGitImport()
        root.gitImportToken=""
        root.gitImportCallId=""
    }
    Connections {
        target:root.sdk
        function onResponse(id,value) {
            if(!root.pending[id])return
            const method=root.pending[id];delete root.pending[id]
            if(!value.ok){
                if(method==="importAppearanceFromGit") {
                    if(root.gitImportCallId!==id) return
                    root.gitImportStatus=""; root.gitImportError=root.sdk.t(value.error || "Git 形象安装失败"); root.gitImportToken=""; root.gitImportCallId=""
                }
                root.error=value.error || "";return
            }
            const result=value.result || {}
            if(method==="importAppearanceFromGit") {
                if(!root.gitImportCallId || id!==root.gitImportCallId) {
                    if(result.importId) root.call("cancelGitImport",{importId:result.importId})
                    return
                }
                if(result.importId) gitUrl.text = ""
                root.gitImportToken=result.importId
                root.gitImportCallId=""
                root.refresh()
                return
            }
            if(method==="status" || result.config){
                const state=result.state || {}
                const completed=state.importResult || {}
                if(root.gitImportToken && state.importId===root.gitImportToken)
                    root.gitImportStatus=root.sdk.t(state.importStatus)
                if(root.gitImportToken && completed.importId===root.gitImportToken) {
                    root.gitImportToken=""
                    root.gitImportCallId=""
                    root.gitImportStatus=""
                    if(completed.ok) {
                        root.gitImportStatus=root.sdk.t("Git 形象安装完成")
                        gitImportDialog.close()
                    } else root.gitImportError=root.sdk.t(completed.error || "Git 形象安装失败")
                }
                if(root.gitImportToken && !state.importing && completed.importId!==root.gitImportToken) {
                    root.gitImportToken=""
                    root.gitImportCallId=""
                    root.gitImportStatus=""
                }
                if(method==="setPersona")root.personaDirty=false
                if(!root.personaDirty || root.personaId!==(result.config || {}).appearance){
                    personaField.text=result.persona || "";root.personaId=(result.config || {}).appearance || "";root.personaDirty=false
                }
                root.snapshot=result;root.error=""
            }
        }
    }
    Timer {interval:root.gitImportToken ? 300 : 1500;repeat:true;running:root.visible && root.sdk.active;onTriggered:root.refresh()}
    FileDialog {
        id:picker;title:root.sdk.t("导入伴侣形象")
        nameFilters:["Pet appearance (*.zip *.json *.webp *.gif *.png)"]
        onAccepted:root.call("importAppearance",{path:String(selectedFile)})
    }
    Popup {
        id:gitImportDialog
        objectName:"desktopPetGitInstallDialog"
        parent:Overlay.overlay; anchors.centerIn:parent
        width:Math.min(500,parent ? parent.width-32 : 500); padding:22; modal:true; focus:true
        closePolicy:Popup.NoAutoClose
        background:Rectangle {color:root.sdk.colors.surface;radius:14;border.color:root.sdk.colors.line}
        onClosed:if(root.gitImportToken || root.gitImportCallId) root.cancelGitImport()
        contentItem:ColumnLayout {
            spacing:13
            Label {Layout.fillWidth:true;text:root.sdk.t("从 Git 安装形象");color:root.sdk.colors.ink;font.pixelSize:16*root.sdk.scale;font.bold:true}
            TextField {id:gitUrl;objectName:"desktopPetGitUrlField";Layout.fillWidth:true;placeholderText:"https://example.org/team/repo.git#main:pets/cat";placeholderTextColor:root.sdk.colors.muted;enabled:!root.gitImportToken && !root.gitImportCallId;color:root.sdk.colors.ink;selectByMouse:true;onAccepted:gitImportDialog.startImport();background:Rectangle {radius:8;color:root.sdk.colors.bg;border.color:gitUrl.activeFocus?root.sdk.colors.accent:root.sdk.colors.line}}
            Label {Layout.fillWidth:true;text:root.sdk.t("支持 https://、ssh://、git@，可追加 #分支 与子目录");color:root.sdk.colors.muted;wrapMode:Text.Wrap;font.pixelSize:11*root.sdk.scale}
            BusyIndicator {Layout.alignment:Qt.AlignHCenter;visible:!!root.gitImportToken;running:visible}
            Label {Layout.fillWidth:true;visible:!!root.gitImportToken || !!root.gitImportStatus || !!root.snapshot.state.importStatus;text:root.gitImportStatus || (root.snapshot.state.importStatus ? root.sdk.t(root.snapshot.state.importStatus) : "") || root.sdk.t("正在检查 Git 形象…");color:root.sdk.colors.muted;wrapMode:Text.Wrap;font.pixelSize:12*root.sdk.scale}
            Label {Layout.fillWidth:true;visible:!!root.gitImportError;textFormat:Text.PlainText;text:root.gitImportError;color:root.sdk.colors.danger;wrapMode:Text.Wrap;font.pixelSize:12*root.sdk.scale}
            RowLayout {Layout.fillWidth:true;Item {Layout.fillWidth:true}
                PetButton {objectName:"desktopPetGitCancelButton";text:root.sdk.t("取消");onClicked:{root.cancelGitImport();gitImportDialog.close()}}
                PetButton {objectName:"desktopPetGitInstallButton";text:root.sdk.t("安装");enabled:!!gitUrl.text.trim() && !root.gitImportToken && !root.gitImportCallId;onClicked:gitImportDialog.startImport()}
            }
        }
        function startImport() {
            const url=gitUrl.text
            root.gitImportError=""
            root.gitImportStatus=root.sdk.t("正在下载 Git 形象…")
            const id=root.call("importAppearanceFromGit",{url:url})
            root.gitImportCallId=id || ""
            if(!id){root.gitImportStatus="";root.gitImportError=root.sdk.t("无法开始 Git 安装")}
        }
    }
    FileDialog {
        id:skillPicker;title:root.sdk.t("导出伴侣制作 Skill")
        fileMode:FileDialog.SaveFile
        nameFilters:["Skill ZIP (*.zip)"]
        onAccepted:root.call("exportPetSkill",{path:String(selectedFile)})
    }
    RowLayout {
        Layout.fillWidth:true
        Label {text:root.sdk.t("显示桌面伴侣");color:root.sdk.colors.ink;font.pixelSize:14*root.sdk.scale;Layout.fillWidth:true}
        Switch {objectName:"desktopPetVisibleSwitch";checked:!!root.cfg.visible;enabled:root.sdk.active;onToggled:root.call("configure",{visible:checked})}
    }
    Label {Layout.fillWidth:true;wrapMode:Text.Wrap;text:root.sdk.t("后台观察已启用；隐藏桌面伴侣时也会继续跟随任务状态。");color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
    RowLayout {
        Layout.fillWidth:true
        Label {text:root.sdk.t("说话时有声音");color:root.sdk.colors.ink;font.pixelSize:14*root.sdk.scale;Layout.fillWidth:true}
        Switch {
            objectName:"desktopPetSpeechSoundSwitch"
            checked:!!root.cfg.speechSoundEnabled
            enabled:root.sdk.active && root.cfg.speechSoundEnabled !== undefined
            onToggled:root.call("configure",{speechSoundEnabled:checked})
        }
    }
    RowLayout {
        Layout.fillWidth:true
        visible:!!root.cfg.speechSoundEnabled
        Label {text:root.sdk.t("声线");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
        ComboBox {
            id:voice
            objectName:"desktopPetSpeechVoice"
            Layout.fillWidth:true
            model:[
                {label:root.sdk.t("正常"),value:"lumo"},
                {label:root.sdk.t("轻快"),value:"fish"}
            ]
            textRole:"label"
            valueRole:"value"
            currentIndex:root.cfg.speechVoice==="lumo"?0:1
            enabled:root.sdk.active
            Accessible.name:root.sdk.t("声线")
            palette.text:root.sdk.colors.ink;palette.buttonText:root.sdk.colors.ink;palette.base:root.sdk.colors.surface;palette.highlight:root.sdk.colors.accent
            background:Rectangle {radius:8;color:root.sdk.colors.surface;border.color:voice.activeFocus?root.sdk.colors.accent:root.sdk.colors.line}
            onActivated:root.call("configure",{speechVoice:currentValue})
        }
    }
    RowLayout {
        Layout.fillWidth:true
        visible:!!root.cfg.speechSoundEnabled
        Label {text:root.sdk.t("音高");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
        Slider {
            id:speechPitch
            objectName:"desktopPetSpeechPitchSlider"
            Layout.fillWidth:true
            from:-12
            to:12
            stepSize:1
            snapMode:Slider.SnapAlways
            value:root.cfg.speechPitch ?? 0
            enabled:root.sdk.active
            function savePitch() {
                const pitch = Math.round(value)
                if (pitch !== root.cfg.speechPitch) root.call("configure", {speechPitch:pitch})
            }
            onPressedChanged:if(!pressed)savePitch()
            onMoved:if(!pressed)savePitch()
            Accessible.name:root.sdk.t("音高")
        }
        Label {
            text:(speechPitch.value>0?"+":"")+Math.round(speechPitch.value)
            color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale
        }
    }
    RowLayout {
        Layout.fillWidth:true
        visible:!!root.cfg.speechSoundEnabled
        Label {text:root.sdk.t("语速");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
        Slider {
            id:speechInterval
            objectName:"desktopPetSpeechIntervalSlider"
            Layout.fillWidth:true
            from:50
            to:140
            stepSize:5
            snapMode:Slider.SnapAlways
            value:root.cfg.speechIntervalMs ?? 95
            enabled:root.sdk.active
            function saveInterval() {
                const interval = Math.round(value)
                if (interval !== root.cfg.speechIntervalMs) root.call("configure", {speechIntervalMs:interval})
            }
            onPressedChanged:if(!pressed)saveInterval()
            onMoved:if(!pressed)saveInterval()
            Accessible.name:root.sdk.t("语速")
        }
        Label {
            text:root.sdk.t("每字 {ms} 毫秒").replace("{ms}", Math.round(speechInterval.value))
            color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale
        }
        PetButton {
            objectName:"desktopPetSpeechPreviewButton"
            text:root.sdk.t("试听")
            enabled:root.sdk.active && root.snapshot.visible
            onClicked:root.call("previewSpeech",{})
        }
    }
    Rectangle {Layout.fillWidth:true;implicitHeight:1;color:root.sdk.colors.line}
    RowLayout {
        Layout.fillWidth:true
        Label {text:root.sdk.t("动画形象");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
        ComboBox {
            id:appearance;objectName:"desktopPetAppearancePicker";Layout.fillWidth:true
            model:root.packs;textRole:"name";valueRole:"id"
            font.pixelSize:12*root.sdk.scale
            palette.text:root.sdk.colors.ink;palette.buttonText:root.sdk.colors.ink;palette.base:root.sdk.colors.surface;palette.highlight:root.sdk.colors.accent
            background:Rectangle {radius:8;color:root.sdk.colors.surface;border.color:appearance.activeFocus?root.sdk.colors.accent:root.sdk.colors.line}
            currentIndex:root.packs.findIndex(p=>p.id===root.cfg.appearance)
            enabled:root.sdk.active
            onActivated:root.call("selectAppearance",{id:currentValue})
        }
    }
    RowLayout {
        Layout.fillWidth:true
        Label {text:root.sdk.t("悬浮小助手");color:root.sdk.colors.ink;Layout.fillWidth:true}
        Label {objectName:"desktopPetAssistantBinding";text:root.sdk.t((root.snapshot.assistant || {}).bound?"已绑定":"显示桌面伴侣并启用全局智能体后自动绑定");wrapMode:Text.Wrap;Layout.maximumWidth:300*root.sdk.scale;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
    }
    Label {Layout.fillWidth:true;visible:!!text;text:(root.snapshot.assistant || {}).error || "";wrapMode:Text.Wrap;color:root.sdk.colors.danger}
    Rectangle {
        Layout.fillWidth:true
        radius:10
        color:root.sdk.colors.surface
        border.color:root.cfg.soulEnabled ? root.sdk.colors.accent : root.sdk.colors.line
        implicitHeight:soulCardCol.implicitHeight + 20
        ColumnLayout {
            id:soulCardCol
            anchors.fill:parent
            anchors.margins:10
            spacing:8
            RowLayout {
                Layout.fillWidth:true
                spacing:8
                Label {text:root.sdk.t("为桌面伴侣注入人格");color:root.sdk.colors.ink;font.pixelSize:13.5*root.sdk.scale;font.weight:Font.DemiBold}
                Rectangle {
                    radius:999
                    color:root.sdk.colors.accentBg
                    border.color:root.sdk.colors.accent
                    implicitWidth:soulExpText.implicitWidth + 12
                    implicitHeight:19*root.sdk.scale
                    Text {
                        id:soulExpText
                        anchors.centerIn:parent
                        text:root.sdk.t("实验性")
                        color:root.sdk.colors.accent
                        font.pixelSize:10.5*root.sdk.scale
                        font.weight:Font.DemiBold
                    }
                }
                Item {Layout.fillWidth:true}
                Switch {
                    objectName:"desktopPetSoulEnabledSwitch"
                    checked:!!root.cfg.soulEnabled
                    enabled:root.sdk.active
                    onToggled:root.call("configure",{soulEnabled:checked})
                }
            }
            Label {
                Layout.fillWidth:true
                wrapMode:Text.Wrap
                text:root.sdk.t("在内置「悬浮小助手」的 Pi 会话上叠加情绪惯性、长期记忆与内部事件门控，兼容原有上下文与工具。")
                color:root.sdk.colors.muted
                font.pixelSize:11.5*root.sdk.scale
            }
            RowLayout {
                Layout.fillWidth:true
                spacing:8
                Label {text:root.sdk.t("人格选择");color:root.sdk.colors.ink;font.pixelSize:12.5*root.sdk.scale}
                ComboBox {
                    id:soulPersonaPicker
                    objectName:"desktopPetSoulPersonaPicker"
                    Layout.fillWidth:true
                    model:root.soulPresets
                    textRole:"name"
                    valueRole:"id"
                    font.pixelSize:12*root.sdk.scale
                    palette.text:root.sdk.colors.ink;palette.buttonText:root.sdk.colors.ink;palette.base:root.sdk.colors.surface;palette.highlight:root.sdk.colors.accent
                    background:Rectangle {radius:8;color:root.sdk.colors.surface;border.color:soulPersonaPicker.activeFocus?root.sdk.colors.accent:root.sdk.colors.line}
                    currentIndex:Math.max(0, root.soulPresets.findIndex(p=>p.id===root.selectedSoulPersona))
                    enabled:root.sdk.active
                    onActivated:root.call("configure",{soulPersona:currentValue})
                }
                PetButton {
                    objectName:"desktopPetPersonaManagerButton"
                    text:root.sdk.t("人格管理")
                    enabled:root.sdk.active
                    onClicked:root.call("openPersonaManager",{})
                }
            }
        }
    }
    ColumnLayout {
        id:legacyPersonaSection
        objectName:"desktopPetLegacyPersonaSection"
        Layout.fillWidth:true
        spacing:8
        opacity:root.cfg.soulEnabled ? 0.45 : 1.0
        RowLayout {
            Layout.fillWidth:true
            Label {text:root.sdk.t("人物设定");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
            Label {
                visible:!!root.cfg.soulEnabled
                Layout.fillWidth:true
                wrapMode:Text.Wrap
                text:root.sdk.t("已开启人格注入，当前由「人格管理」接管（关闭后恢复生效）")
                color:root.sdk.colors.muted
                font.pixelSize:11.5*root.sdk.scale
            }
        }
        ScrollView {
            Layout.fillWidth:true;Layout.preferredHeight:88*root.sdk.scale
            TextArea {
                id:personaField
                objectName:"desktopPetPersona"
                enabled:root.sdk.active && !root.cfg.soulEnabled
                readOnly:!!root.cfg.soulEnabled
                placeholderText:root.sdk.t("可选，影响性格和说话方式")
                wrapMode:TextEdit.Wrap;textFormat:Text.PlainText;selectByMouse:!root.cfg.soulEnabled
                color:root.sdk.colors.ink
                onTextChanged:if(activeFocus && !root.cfg.soulEnabled)root.personaDirty=true
                background:Rectangle {radius:8;color:root.sdk.colors.surface;border.color:personaField.activeFocus?root.sdk.colors.accent:root.sdk.colors.line}
            }
        }
        RowLayout {
            PetButton {text:root.sdk.t("恢复形象设定");enabled:root.sdk.active && !root.cfg.soulEnabled;onClicked:root.call("setPersona",{id:root.cfg.appearance,reset:true})}
            Item {Layout.fillWidth:true}
            PetButton {objectName:"desktopPetPersonaSave";text:root.sdk.t("保存");enabled:root.sdk.active && !root.cfg.soulEnabled && root.personaDirty && personaField.text.length<=1000;onClicked:root.call("setPersona",{id:root.cfg.appearance,persona:personaField.text})}
        }
    }
    Flow {
        Layout.fillWidth:true;spacing:8
        PetButton {objectName:"desktopPetImportAppearanceButton";text:root.sdk.t("导入形象…");enabled:root.sdk.active && !root.snapshot.state.importing;onClicked:picker.open()}
        PetButton {objectName:"desktopPetImportGitButton";text:root.sdk.t("从 Git 安装…");enabled:root.sdk.active && !root.snapshot.state.importing && !root.gitImportToken && !root.gitImportCallId;onClicked:{root.gitImportError="";root.gitImportStatus="";gitUrl.text="";gitImportDialog.open()}}
        PetButton {objectName:"desktopPetExportSkillButton";text:root.sdk.t("导出制作 Skill");enabled:root.sdk.active;onClicked:{skillPicker.selectedFile=String(skillPicker.currentFolder)+"/create-umeko-pet.zip";skillPicker.open()}}
        PetButton {text:root.sdk.t("删除形象");enabled:root.sdk.active && !!root.packs[appearance.currentIndex] && !root.packs[appearance.currentIndex].builtin;onClicked:removeDialog.open()}
        PetButton {text:root.sdk.t("重置位置");enabled:root.sdk.active;onClicked:root.call("resetPosition",{})}
    }
    RowLayout {Layout.fillWidth:true;visible:!!root.gitImportToken || !!root.snapshot.state.gitImporting
        Label {Layout.fillWidth:true;text:root.sdk.t("正在导入 Git 形象…");color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
        PetButton {objectName:"desktopPetGitCancelStatusButton";text:root.sdk.t("取消");onClicked:root.cancelGitImport()}
    }
    Label {visible:!!root.snapshot.state.importing;text:root.sdk.t("正在验证动画形象…");color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
    Label {visible:!gitImportDialog.visible && !!root.gitImportStatus;text:root.gitImportStatus;color:root.sdk.colors.muted}
    Label {Layout.fillWidth:true;wrapMode:Text.Wrap;visible:!!text;textFormat:Text.PlainText;text:root.sdk.t(root.error || root.snapshot.state.error || "");color:root.sdk.colors.danger;font.pixelSize:12*root.sdk.scale}
    Label {Layout.fillWidth:true;wrapMode:Text.Wrap;text:root.sdk.t("支持 1.0 透明 WebP/GIF/PNG（或动作 ZIP），以及 2.0 Live2D/2.5D 实时互动伴侣 ZIP。");color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
    RowLayout {
        Layout.fillWidth:true
        Label {text:root.sdk.t("伴侣大小");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
        Slider {objectName:"desktopPetSizeSlider";Layout.fillWidth:true;from:96;to:320;stepSize:8;value:root.cfg.size || 192;enabled:root.sdk.active;onPressedChanged:if(!pressed)root.call("configure",{size:Math.round(value)})}
        Label {text:String(root.cfg.size || 192)+" px";color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
    }
    RowLayout {
        Layout.fillWidth:true
        CheckBox {text:root.sdk.t("保持置顶");checked:!!root.cfg.alwaysOnTop;enabled:root.sdk.active;palette.windowText:root.sdk.colors.ink;onToggled:root.call("configure",{alwaysOnTop:checked})}
        CheckBox {text:root.sdk.t("暂停动作");checked:!!root.cfg.paused;enabled:root.sdk.active;palette.windowText:root.sdk.colors.ink;onToggled:root.call("configure",{paused:checked})}
    }
    Dialog {
        id:removeDialog;title:root.sdk.t("删除形象");width:320*root.sdk.scale;modal:true;standardButtons:Dialog.Ok | Dialog.Cancel
        Label {text:root.sdk.t("删除所选形象？当前形象会先恢复为八奈见。");wrapMode:Text.Wrap;width:280;color:root.sdk.colors.ink}
        onAccepted:root.call("removeAppearance",{id:root.cfg.appearance})
    }
}
