import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ColumnLayout {
    id:root
    objectName:"desktopPetSettings"
    required property var sdk
    readonly property int bodySize: sdk.bodySize ?? Math.max(1, Math.round(13 * sdk.scale))
    readonly property int metaSize: sdk.metaSize ?? Math.max(1, Math.round(12 * sdk.scale))
    property var snapshot: ({config:{},appearances:[],state:{}})
    property string error:""
    property string personaId:""
    property bool personaDirty:false
    property var pending: ({})
    property int saving: 0
    readonly property var engines:snapshot.speechEngines || []
    readonly property var umekoSpeech:snapshot.umekoSpeech || ({ready:false,configured:false,capability:"",model:"",voice:"",voices:[]})
    readonly property var umekoVoices:umekoSpeech.voices || []
    readonly property bool qwenSpeech:!!cfg.speechSoundEnabled && cfg.speechEngine==="umeko" && !!umekoSpeech.qwen3
    readonly property bool chirps:!cfg.speechEngine || cfg.speechEngine==="bibibobo"
    readonly property var cfg:snapshot.config || ({})
    readonly property var packs:snapshot.appearances || []
    readonly property var soulPresets:snapshot.soulPresets || [
        {id:"yanami",name:root.sdk.t("八奈见杏菜（默认）"),description:root.sdk.t("原作气口 · 嘴硬护短 · 鲜明好恶与真实嫌弃边界")},
        {id:"komari",name:root.sdk.t("小鞠知花"),description:root.sdk.t("原作气口 · 社恐别扭 · 细心惦记与冷淡防线")},
        {id:"tiara",name:root.sdk.t("马剃天爱星"),description:root.sdk.t("原作气口 · 认真较真 · 嘴硬易害羞但极其可靠")},
        {id:"sakiko",name:root.sdk.t("丰川祥子"),description:root.sdk.t("原作气口 · 清冷体面 · 嘴硬克制但暗自挂念")},
        {id:"companion",name:root.sdk.t("自然桌面伙伴"),description:root.sdk.t("通用原味 · 克制自然 · 不抢戏且有独立边界")},
        {id:"custom",name:root.sdk.t("自定义人格"),description:root.sdk.t("自由编辑 SOUL.md，完全按你的设定运行")}
    ]
    readonly property string selectedSoulPersona:root.cfg.soulPersona || "yanami"

    // The Widget inspector and the dedicated preference page share the same settings.
    readonly property bool dedicated: typeof sdk.companionSection === "number"
    readonly property bool basic: !dedicated || sdk.companionSection === 0
    readonly property bool persona: !dedicated || sdk.companionSection === 1
    readonly property real fieldWidth: Math.min(width * 0.45, 220 * sdk.scale)
    readonly property real sliderWidth: Math.min(width * 0.42, 275 * sdk.scale)
    readonly property real rowHeight: Math.max(48 * sdk.scale, 58)
    spacing: 14

    component Option: RowLayout {
        Layout.fillWidth: true
        Layout.minimumHeight: root.rowHeight
        spacing: 8
    }
    component Caption: Label {
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        font.pixelSize: root.bodySize
        font.weight: Font.Medium
        color: root.sdk.colors.ink
        wrapMode: Text.Wrap
    }
    component PetHelp: Loader {
        id: helpLoader
        required property string help
        sourceComponent: root.sdk.helpButton ?? null
        visible: !!item && !!help
        onLoaded: item.help = Qt.binding(() => helpLoader.help)
    }
    component HelpCaption: RowLayout {
        property alias text: caption.text
        property alias help: note.help
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        spacing: 4
        Caption { id: caption; Layout.fillWidth: false }
        PetHelp { id: note; help: "" }
        Item { Layout.fillWidth: true }
    }
    component Hint: Label {
        Layout.fillWidth: true
        font.pixelSize: root.metaSize
        color: root.sdk.colors.muted
        wrapMode: Text.Wrap
    }
    component Rule: Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: root.sdk.colors.line
    }
    component Heading: Caption {
        Layout.minimumHeight: 32 * root.sdk.scale
        verticalAlignment: Text.AlignVCenter
        font.pixelSize: root.bodySize
        font.weight: Font.DemiBold
    }
    component Readout: Label {
        Layout.preferredWidth: Math.max(78 * root.sdk.scale, implicitWidth + 12)
        Layout.preferredHeight: 29 * root.sdk.scale
        color: root.sdk.colors.ink
        font.pixelSize: root.bodySize
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        background: Rectangle {
            radius: 6
            color: root.sdk.colors.surface
            border.color: root.sdk.colors.line
        }
    }
    component PetButton:Button {
        id:control
        property bool primary:false
        hoverEnabled:true;opacity:enabled?1:0.45
        font.pixelSize: root.bodySize
        implicitHeight:32*root.sdk.scale
        leftPadding:10*root.sdk.scale;rightPadding:10*root.sdk.scale
        HoverHandler {cursorShape:control.enabled?Qt.PointingHandCursor:Qt.ArrowCursor}
        background:Rectangle {radius:6;color:control.primary?root.sdk.colors.accent:control.down?root.sdk.colors.accentBg:control.hovered?root.sdk.colors.hover:root.sdk.colors.surface;border.color:control.primary?color:root.sdk.colors.line}
        contentItem:Text {textFormat:Text.PlainText;text:control.text;font:control.font;color:control.primary?(root.sdk.colors.markText || "white"):root.sdk.colors.ink;verticalAlignment:Text.AlignVCenter;horizontalAlignment:Text.AlignHCenter}
    }
    component PetSlider:Slider {
        id:slider
        padding:0
        implicitHeight:Math.max(24, 24*root.sdk.scale)
        opacity:enabled?1:0.45
        hoverEnabled:true
        HoverHandler {cursorShape:slider.enabled?Qt.PointingHandCursor:Qt.ArrowCursor}
        background:Rectangle {
            x:slider.handle.width / 2
            y:(slider.height - height) / 2
            width:Math.max(0, slider.availableWidth - slider.handle.width)
            height:Math.max(4, Math.round(4*root.sdk.scale))
            radius:height / 2
            color:root.sdk.colors.line
            Rectangle {
                x:slider.mirrored ? parent.width - width : 0
                width:parent.width * slider.position
                height:parent.height
                radius:parent.radius
                color:root.sdk.colors.accent
            }
        }
        handle:Rectangle {
            x:slider.visualPosition * Math.max(0, slider.availableWidth - width)
            y:(slider.height - height) / 2
            width:Math.max(16, Math.round(16*root.sdk.scale))
            height:width
            radius:width / 2
            color:slider.pressed ? root.sdk.colors.accent : root.sdk.colors.surface
            border.color:root.sdk.colors.accent
            border.width:(slider.visualFocus || slider.hovered || slider.pressed) ? 2 : 1.5
        }
    }
    component PetComboBox:ComboBox {
        id:combo
        hoverEnabled:true;opacity:enabled?1:0.45
        font.pixelSize: root.bodySize
        implicitHeight:Math.max(32, 32*root.sdk.scale)
        leftPadding:12;rightPadding:30
        HoverHandler {cursorShape:combo.enabled?Qt.PointingHandCursor:Qt.ArrowCursor}
        background:Rectangle {
            radius:6
            color:root.sdk.colors.surface
            border.color:(combo.activeFocus || combo.popup.visible)?root.sdk.colors.accent:combo.hovered?root.sdk.colors.muted:root.sdk.colors.line
            border.width:1
        }
        contentItem:Text {
            text:combo.displayText
            font:combo.font
            color:root.sdk.colors.ink
            elide:Text.ElideRight
            verticalAlignment:Text.AlignVCenter
        }
        indicator:Text {
            text:"\u25BE"
            color:root.sdk.colors.muted
            font.pixelSize: root.bodySize
            x:combo.width - width - 10
            y:(combo.height - height) / 2
        }
        popup:Popup {
            y:combo.height + 4
            width:Math.max(combo.width, Math.min(225*root.sdk.scale,root.width))
            padding:5
            implicitHeight:Math.min(280, contentItem.implicitHeight + 10)
            background:Rectangle {
                radius:6
                color:root.sdk.colors.surface
                border.color:root.sdk.colors.line
                border.width:1
            }
            contentItem:ListView {
                clip:true
                implicitHeight:contentHeight
                model:combo.popup.visible ? combo.delegateModel : null
                currentIndex:combo.highlightedIndex
                ScrollIndicator.vertical:ScrollIndicator {}
            }
        }
        delegate:ItemDelegate {
            id:option
            required property var modelData
            required property int index
            readonly property string labelText:combo.textRole && modelData && modelData[combo.textRole] !== undefined ? String(modelData[combo.textRole]) : String(modelData ?? "")
            width:combo.popup.width - 10
            implicitHeight:Math.max(32, 32*root.sdk.scale)
            leftPadding:10;rightPadding:10
            hoverEnabled:true
            highlighted:combo.highlightedIndex === index
            text:labelText
            font:combo.font
            contentItem:Text {
                text:option.labelText
                font.family:option.font.family
                font.pixelSize:option.font.pixelSize
                font.weight:combo.currentIndex === option.index ? Font.Medium : Font.Normal
                color:combo.currentIndex === option.index ? root.sdk.colors.accent : root.sdk.colors.ink
                elide:Text.ElideRight
                verticalAlignment:Text.AlignVCenter
            }
            background:Rectangle {
                radius:6
                color:option.highlighted ? root.sdk.colors.accentBg : option.hovered ? root.sdk.colors.hover : "transparent"
            }
        }
    }
    function call(method,args) {
        if(method!=="status") error=""
        const id=sdk.call(method,args || {})
        if(id) pending[id]=method
        if(id && method === "configure") root.saving++
        return id
    }
    function refresh(){if(sdk.active)call("status",{})}
    Component.onCompleted:refresh()
    Connections {
        target:root.sdk
        function onResponse(id,value) {
            if(!root.pending[id])return
            const method=root.pending[id];delete root.pending[id]
            if(method === "configure") root.saving--
            if(id===advanced.requestId){
                advanced.requestId=""
                advanced.error=value.ok?"":value.error
                if(value.ok && method==="configure")advanced.close()
            }
            if(!value.ok){
                root.error=value.error || ""
                if(method==="importAppearance")root.refresh()
                return
            }
            const result=value.result || {}
            if(method==="importAppearance"){
                if(result.appearance)root.call("selectAppearance",{id:result.appearance})
                else root.refresh()
                return
            }
            if(method==="status" || result.config){
                if(method==="setPersona")root.personaDirty=false
                if(!root.personaDirty || root.personaId!==(result.config || {}).appearance){
                    personaField.text=result.persona || "";root.personaId=(result.config || {}).appearance || "";root.personaDirty=false
                }
                root.snapshot=result
            }
        }
    }
    Timer {interval:1500;repeat:true;running:root.visible && root.sdk.active;onTriggered:root.refresh()}
    FileDialog {
        id:picker;title:root.sdk.t("导入伴侣形象")
        nameFilters:["Pet appearance (*.zip *.json *.webp *.gif *.png)"]
        onAccepted:root.call("importAppearance",{path:String(selectedFile)})
    }
    FileDialog {
        id:skillPicker;title:root.sdk.t("导出伴侣制作 Skill")
        fileMode:FileDialog.SaveFile
        nameFilters:["Skill ZIP (*.zip)"]
        onAccepted:root.call("exportPetSkill",{path:String(selectedFile)})
    }
    FileDialog {
        id:speechFile
        title:root.sdk.t("导入语音插件")
        nameFilters:["ZIP (*.zip)"]
        onAccepted:trust.open()
    }
    component PetDialog: Dialog {
        palette.window: root.sdk.colors.bg
        palette.windowText: root.sdk.colors.ink
        palette.text: root.sdk.colors.ink
        palette.button: root.sdk.colors.surface
        palette.buttonText: root.sdk.colors.ink
        palette.dark: root.sdk.colors.line
        background: Rectangle {
            color: root.sdk.colors.bg
            radius: 10
            border.color: root.sdk.colors.line
        }
    }

    PetDialog {
        id:trust
        parent:Overlay.overlay;anchors.centerIn:parent;modal:true
        width:Math.min(420,parent.width-32);implicitHeight:Math.max(240,confirmText.implicitHeight+130)
        title:root.sdk.t("信任并启用此语音插件？")
        standardButtons:Dialog.Ok | Dialog.Cancel
        Label {
            id:confirmText; width:trust.width-40;wrapMode:Text.Wrap;textFormat:Text.PlainText
            text:root.sdk.t("第三方插件会收到小宠物的回复文本，并以当前用户权限执行 Python 代码，可能访问文件和网络。请只导入可信来源。") +
                 "\n\n" + decodeURIComponent(String(speechFile.selectedFile).split("/").pop())
        }
        onAccepted:root.call("installSpeechPlugin",{path:String(speechFile.selectedFile),trusted:true})
    }
    Popup {
        id:advanced
        objectName:"desktopPetAdvancedSpeech"
        parent:Overlay.overlay
        anchors.centerIn:parent
        modal:true
        focus:true
        padding:22*root.sdk.scale
        width:Math.min(436*root.sdk.scale,parent.width-32)
        closePolicy:Popup.CloseOnEscape | Popup.CloseOnPressOutside
        Overlay.modal:Rectangle {color:"#48000000"}
        background:Rectangle {radius:14*root.sdk.scale;color:root.sdk.colors.surface;border.color:root.sdk.colors.line}
        property var requestId:""
        property string error:""
        function submit(method){
            error=""
            requestId=root.call(method,{speechLanguage:language.currentValue,speechInstruct:hint.text.trim()})
        }
        onAboutToShow:{
            error=""
            language.currentIndex=Math.max(0,language.indexOfValue(root.cfg.speechLanguage || ""))
            hint.text=root.cfg.speechInstruct || ""
        }
        contentItem:ColumnLayout {
            spacing:10*root.sdk.scale
            RowLayout {
                Layout.fillWidth:true
                Layout.bottomMargin:8*root.sdk.scale
                Label {text:root.sdk.t("高级语音选项");font.pixelSize: root.bodySize;font.bold:true;color:root.sdk.colors.ink;Layout.fillWidth:true}
                Label {text:"Qwen3-TTS";color:root.sdk.colors.muted;font.pixelSize: root.metaSize}
            }
            Label {text:root.sdk.t("合成语言");color:root.sdk.colors.ink;font.pixelSize: root.bodySize}
            PetComboBox {
                id:language
                objectName:"desktopPetSpeechLanguage"
                Layout.fillWidth:true
                textRole:"name";valueRole:"id"
                Accessible.name:root.sdk.t("合成语言")
                model:[
                    {id:"",name:root.sdk.t("供应商默认")},{id:"auto",name:root.sdk.t("自动检测")},
                    {id:"chinese",name:root.sdk.t("中文")},{id:"english",name:root.sdk.t("英语")},
                    {id:"japanese",name:root.sdk.t("日语")},{id:"korean",name:root.sdk.t("韩语")},
                    {id:"german",name:root.sdk.t("德语")},{id:"french",name:root.sdk.t("法语")},
                    {id:"russian",name:root.sdk.t("俄语")},{id:"portuguese",name:root.sdk.t("葡萄牙语")},
                    {id:"spanish",name:root.sdk.t("西班牙语")},{id:"italian",name:root.sdk.t("意大利语")}
                ]
            }
            HelpCaption { text: root.sdk.t("语气提示（可选）"); help: root.sdk.t("仅影响桌宠。八奈见等 0.6B 音色可能忽略语气提示。") }
            TextField {
                id:hint
                objectName:"desktopPetSpeechInstruct"
                Layout.fillWidth:true
                implicitHeight:38*root.sdk.scale
                leftPadding:12;rightPadding:12
                maximumLength:200
                selectByMouse:true
                font.pixelSize: root.bodySize
                color:root.sdk.colors.ink;placeholderTextColor:root.sdk.colors.muted
                Accessible.name:root.sdk.t("语气提示（可选）")
                placeholderText:root.sdk.t("例如，语气轻快，语速稍慢")
                background:Rectangle {radius:8;color:root.sdk.colors.surface;border.color:hint.activeFocus?root.sdk.colors.accent:root.sdk.colors.line}
            }
            Label {
                Layout.fillWidth:true;visible:!!text;wrapMode:Text.Wrap;textFormat:Text.PlainText
                text:advanced.error;color:root.sdk.colors.danger;font.pixelSize: root.metaSize
            }
            RowLayout {
                Layout.fillWidth:true;Layout.topMargin:10*root.sdk.scale;spacing:8*root.sdk.scale
                PetButton {
                    objectName:"desktopPetAdvancedPreview"
                    text:root.snapshot.speechPending?root.sdk.t("合成中…"):root.sdk.t("试听")
                    enabled:root.qwenSpeech && !advanced.requestId && !root.snapshot.speechPending
                    onClicked:advanced.submit("previewSpeech")
                }
                Item {Layout.fillWidth:true}
                PetButton {text:root.sdk.t("取消");onClicked:advanced.close()}
                PetButton {
                    objectName:"desktopPetAdvancedSave"
                    text:root.sdk.t("保存");primary:true
                    enabled:root.qwenSpeech && !advanced.requestId
                    onClicked:advanced.submit("configure")
                }
            }
        }
    }

    Column {
        Layout.fillWidth: true
        visible: root.basic
        spacing: 20
        ColumnLayout {
            width: parent.width
            spacing: 0
            Heading { text: root.sdk.t("显示与动画") }
            Option {
                HelpCaption { text: root.sdk.t("显示桌面伴侣"); help: root.sdk.t("隐藏后仍会在后台跟随任务状态。") }
                Switch {
                    padding: 0
                    implicitWidth: 48 * root.sdk.scale
                    objectName: "desktopPetVisibleSwitch"
                    checked: !!root.cfg.visible
                    enabled: root.sdk.active
                    Accessible.name: root.sdk.t("显示桌面伴侣")
                    onToggled: root.call("configure", {visible: checked})
                }
            }
            Rule {}
            Option {
                Caption { text: root.sdk.t("桌宠形象") }
                PetButton {
                    objectName: "desktopPetRecommendedButton"
                    text: root.sdk.t("皮肤商店…")
                    enabled: root.sdk.active
                    onClicked: root.call("openSkinCatalog", {scope: "pet"})
                }
                PetComboBox {
                    id:appearance;objectName:"desktopPetAppearancePicker";Layout.preferredWidth:root.fieldWidth; Layout.minimumWidth:45; Layout.maximumWidth:root.fieldWidth
                    Accessible.name: root.sdk.t("桌宠形象")
                    model:root.packs;textRole:"name";valueRole:"id"
                    font.pixelSize: root.bodySize
                    currentIndex:root.packs.findIndex(p=>p.id===root.cfg.appearance)
                    enabled:root.sdk.active
                    onActivated:root.call("selectAppearance",{id:currentValue})
                }
            }
            Rule {}
            Option {
                HelpCaption {
                    text: root.sdk.t("动画性能")
                    help: root.sdk.t("降低实时伴侣帧率与视线采样频率，可显著减少高刷屏下的 CPU 占用；拖动主窗口侧栏时会自动暂停。")
                }
                PetComboBox {
                    id:performanceMode
                    displayText: [root.sdk.t("流畅 · 60 FPS"), root.sdk.t("均衡 · 30 FPS"), root.sdk.t("省电 · 15 FPS")][currentIndex] || ""
                    objectName:"desktopPetPerformanceMode"
                    Layout.preferredWidth:root.fieldWidth; Layout.minimumWidth:45; Layout.maximumWidth:root.fieldWidth
                    model:[
                        {label:root.sdk.t("流畅（60 FPS）"),value:"high"},
                        {label:root.sdk.t("均衡（30 FPS，推荐）"),value:"balanced"},
                        {label:root.sdk.t("省电（15 FPS）"),value:"low"}
                    ]
                    textRole:"label"
                    valueRole:"value"
                    currentIndex:root.cfg.performanceMode==="high"?0:root.cfg.performanceMode==="low"?2:1
                    enabled:root.sdk.active
                    Accessible.name:root.sdk.t("动画性能")
                    onActivated:root.call("configure",{performanceMode:currentValue})
                }
            }
            Rule {}
            Option {
                Caption { text: root.sdk.t("伴侣大小") }
                PetSlider {
                    id: sizeSlider
                    objectName: "desktopPetSizeSlider"
                    Layout.fillWidth: true
                    Layout.preferredWidth: root.sliderWidth
                    Layout.maximumWidth: root.sliderWidth
                    from: 96; to: 320; stepSize: 8
                    snapMode: Slider.SnapAlways
                    value: root.cfg.size || 192
                    enabled: root.sdk.active
                    Accessible.name: root.sdk.t("伴侣大小")
                    function saveSize() {
                        const size = Math.round(value)
                        if (root.cfg.size !== size) root.call("configure", {size: size})
                    }
                    onPressedChanged: if (!pressed) saveSize()
                    onMoved: if (!pressed) saveSize()
                }
                Readout { text: Math.round(sizeSlider.value) + " px" }
            }
            Rule {}
            Option {
                Caption { text: root.sdk.t("保持置顶") }
                Switch {
                    padding: 0
                    implicitWidth: 48 * root.sdk.scale
                    objectName: "desktopPetOnTopSwitch"
                    checked: !!root.cfg.alwaysOnTop
                    enabled: root.sdk.active
                    Accessible.name: root.sdk.t("保持置顶")
                    onToggled: root.call("configure", {alwaysOnTop: checked})
                }
            }
            Rule {}
            Option {
                Caption { text: root.sdk.t("暂停动作") }
                Switch {
                    padding: 0
                    implicitWidth: 48 * root.sdk.scale
                    objectName: "desktopPetPauseSwitch"
                    checked: !!root.cfg.paused
                    enabled: root.sdk.active
                    Accessible.name: root.sdk.t("暂停动作")
                    onToggled: root.call("configure", {paused: checked})
                }
            }
            Rule {}
            Option {
                Caption { text: root.sdk.t("桌宠位置") }
                PetButton {text:root.sdk.t("重置位置");enabled:root.sdk.active;onClicked:root.call("resetPosition",{})}
            }
            Rule {}
            Option {
                HelpCaption { text: root.sdk.t("形象管理"); help: root.sdk.t("支持 1.0 透明 WebP/GIF/PNG（或动作 ZIP），以及 2.0 Live2D/2.5D 实时互动伴侣 ZIP。") }
                Flow {
                    Layout.maximumWidth: root.width * 0.75
                    spacing: 8
                    PetButton {objectName:"desktopPetImportAppearanceButton";text:root.sdk.t("导入形象…");enabled:root.sdk.active && !root.snapshot.state.importing;onClicked:picker.open()}
                    PetButton {objectName:"desktopPetExportSkillButton";text:root.sdk.t("导出制作 Skill");enabled:root.sdk.active;onClicked:{skillPicker.selectedFile=String(skillPicker.currentFolder)+"/create-umeko-pet.zip";skillPicker.open()}}
                    PetButton {text:root.sdk.t("删除形象");enabled:root.sdk.active && !!root.packs[appearance.currentIndex] && !root.packs[appearance.currentIndex].builtin;onClicked:removeDialog.open()}
                }
            }
            Label {visible:!!root.snapshot.state.importing;text:root.sdk.t("正在验证动画形象…");color:root.sdk.colors.muted;font.pixelSize: root.metaSize}
            Rule {}
            Option {
                HelpCaption { text: root.sdk.t("悬浮小助手"); help: root.sdk.t("显示桌面伴侣并启用全局智能体后自动绑定") }
                Label {objectName:"desktopPetAssistantBinding";text:root.sdk.t((root.snapshot.assistant || {}).bound?"已绑定":"桌宠未绑定全局智能体");wrapMode:Text.Wrap;Layout.maximumWidth:300*root.sdk.scale;color:root.sdk.colors.muted;font.pixelSize: root.metaSize}
            }
            Label {Layout.fillWidth:true;visible:!!text;text:(root.snapshot.assistant || {}).error || "";wrapMode:Text.Wrap;color:root.sdk.colors.danger}
            Rule { visible: !!root.ext.configured || !!root.ext.enabled }
            Option {
                visible:!!root.ext.configured || !!root.ext.enabled
                HelpCaption { text: root.sdk.t("启用外部 Live2D 伴侣"); help: root.sdk.t("保留原版 60 FPS Live2D 动作、换装、面具与视线交互，同时复用 Umeko 的悬浮对话、提醒与统一语音设置。") + "\n" + root.sdk.t("启用外部 Live2D 伴侣不会强行更改现有对话人格，需要时可手动切换。") }
                Switch {
                    padding: 0
                    implicitWidth: 48 * root.sdk.scale
                    objectName:"desktopPetExternalEnabledSwitch"
                    Accessible.name: root.sdk.t("启用外部 Live2D 伴侣")
                    enabled:root.sdk.active
                    checked:!!root.ext.enabled
                    onToggled:root.call("configureExternalCompanion",{enabled:checked})
                }
            }
            Rectangle {
                objectName:"desktopPetExternalSettings"
                visible:!!root.ext.enabled
                Layout.fillWidth:true
                radius:10
                color:root.sdk.colors.surface
                border.color:root.ext.enabled ? root.sdk.colors.accent : root.sdk.colors.line
                implicitHeight:externalColumn.implicitHeight + 20
                ColumnLayout {
                    id:externalColumn
                    anchors.fill:parent
                    anchors.margins:10
                    spacing:8
                    RowLayout {
                        Label {Layout.fillWidth:true;text:root.sdk.t("独立 Live2D 伴侣");font.bold:true;color:root.sdk.colors.ink}
                        Label {
                            padding:4
                            color:root.ext.lastError ? root.sdk.colors.danger : root.sdk.colors.accent
                            background:Rectangle {radius:8;color:root.sdk.colors.accentBg}
                            text:root.sdk.t(root.ext.active ? "已连接" : root.ext.lastError ? "连接异常，已回退内置形象" :
                                            ["hello","loading"].includes(root.ext.phase) ? "启动中…" : "未启用")
                        }
                    }
                    Label { visible: !root.ext.configured; Layout.fillWidth: true; wrapMode: Text.Wrap; color: root.sdk.colors.danger; text: root.sdk.t("未检测到外部伴侣配置。请检查 external-companion.json 或关闭外部伴侣。") }
                    RowLayout {
                        Label {text:root.sdk.t("Live2D 窗口宽度");color:root.sdk.colors.ink}
                        PetSlider {
                            id:externalWidth
                            objectName:"desktopPetExternalWidthSlider"
                            Layout.fillWidth:true
                            from:240;to:760;stepSize:10;value:root.ext.width || 420
                            enabled:root.sdk.active
                            function save(){if(!pressed)root.call("configureExternalCompanion",{width:Math.round(value)})}
                            onPressedChanged:save()
                            onMoved:save()
                        }
                        Label {text:Math.round(externalWidth.value)+" px";color:root.sdk.colors.muted}
                    }
                    RowLayout {
                        HelpCaption { text: root.sdk.t("人格情绪联动 Live2D 表情与互动"); help: root.sdk.t("开启后，会根据当前人格的心情、精力、默契与厌恶防备状态微调待机神态和摸头反应；关闭后立即恢复原版表现。") }
                        Label {padding:4;text:root.sdk.t("实验性");color:root.sdk.colors.accent;background:Rectangle {radius:8;color:root.sdk.colors.accentBg}}
                        Switch {
                            padding: 0
                            implicitWidth: 48 * root.sdk.scale
                            Accessible.name: root.sdk.t("人格情绪联动 Live2D 表情与互动")
                            objectName:"desktopPetExternalSoulExprSwitch"
                            enabled:root.sdk.active
                            checked:root.ext.soulExpressionEnabled !== false
                            onToggled:root.call("configureExternalCompanion",{soulExpressionEnabled:checked})
                        }
                    }
                    PetButton {
                        id:switchPersona
                        objectName:"desktopPetSwitchSakikoPersonaButton"
                        visible:!!root.ext.enabled && root.selectedSoulPersona !== "sakiko"
                        text:root.sdk.t("切换人格为「丰川祥子」")
                        onClicked:root.call("configure",{soulPersona:"sakiko"})
                    }
                }
            }
        }
        ColumnLayout {
            width: parent.width
            spacing: 0
            Heading { text: root.sdk.t("声音") }
            Option {
                HelpCaption { text: root.sdk.t("说话时有声音"); help: root.sdk.t(root.cfg.speechSoundEnabled ? "使用所选引擎播放桌宠的回复。" : "静音已开启，重新打开声音后将保留当前声线。") }
                Switch {
                    padding: 0
                    implicitWidth: 48 * root.sdk.scale
                    Accessible.name: root.sdk.t("说话时有声音")
                    objectName:"desktopPetSpeechSoundSwitch"
                    checked:!!root.cfg.speechSoundEnabled
                    enabled:root.sdk.active && root.cfg.speechSoundEnabled !== undefined
                    onToggled:{
                        const patch = {speechSoundEnabled:checked}
                        if (checked && root.cfg.speechVoiceMode === "off") patch.speechVoiceMode = "default_beep"
                        root.call("configure", patch)
                    }
                }
            }
            Rule {}
            Option {
                enabled: !!root.cfg.speechSoundEnabled
                Caption { text: root.sdk.t("语音引擎") }
                PetButton {text:root.sdk.t("导入 ZIP");onClicked:speechFile.open()}
                PetComboBox {
                    id:engine
                    objectName:"desktopPetSpeechEngine"
                    Accessible.name: root.sdk.t("语音引擎")
                    Layout.preferredWidth:root.fieldWidth; Layout.minimumWidth:45; Layout.maximumWidth:root.fieldWidth
                    model:root.engines.map(row=>({name:row.builtin?root.sdk.t(row.name):row.name,id:row.id}))
                    textRole:"name";valueRole:"id"
                    currentIndex:Math.max(0,model.findIndex(row=>row.id===root.cfg.speechEngine))
                    enabled:root.sdk.active
                    onActivated:{
                        const patch = {speechEngine:currentValue}
                        if (root.cfg.speechVoiceMode === "off") patch.speechVoiceMode = "default_beep"
                        root.call("configure", patch)
                    }
                }
            }
            PetButton {Layout.alignment:Qt.AlignRight;text:root.sdk.t("移除");visible:root.engines[engine.currentIndex]?.builtin===false;onClicked:root.call("removeSpeechPlugin",{})}
            Rule {}
            ColumnLayout {
                visible: !!root.cfg.speechSoundEnabled && root.cfg.speechEngine === "umeko"
                Layout.fillWidth: true
                spacing: 10
                Layout.topMargin: 10
                Caption { text: root.sdk.t("音色") }
                PetComboBox {
                    id:umekoVoicePicker
                    objectName:"desktopPetUmekoVoice"
                    Layout.fillWidth:true
                    visible:root.umekoVoices.length > 0
                    readonly property bool isEn: (root.sdk.t("音色") === "Voice")
                    model:root.umekoVoices.map(row => ({
                        label: isEn ? (row.name || row.id) : (row.nameZh || row.name || row.id),
                        id: row.id,
                        model: row.model || ""
                    }))
                    textRole:"label";valueRole:"id"
                    currentIndex:Math.max(0, model.findIndex(row => row.id === root.umekoSpeech.voice && (!root.umekoSpeech.model || row.model === root.umekoSpeech.model)))
                    enabled:root.sdk.active
                    Accessible.name:root.sdk.t("音色")
                    onActivated:index => {
                        const chosen = root.umekoVoices[index]
                        if (!chosen) return
                        root.call("selectUmekoVoice", {voice: chosen.id, model: chosen.model})
                    }
                }
                Label {
                    visible:root.umekoVoices.length === 0
                    Layout.fillWidth:true;wrapMode:Text.Wrap;color:root.sdk.colors.muted;font.pixelSize: root.metaSize
                    text:root.sdk.t("请先在「多模态能力 → 语音生成」中启用语音合成供应商（支持本地引擎、第三方插件及 API）。")
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    PetButton {
                        objectName:"desktopPetAdvancedSpeechButton"
                        visible:root.qwenSpeech
                        text:root.sdk.t("高级语音选项")
                        onClicked:advanced.open()
                    }
                    PetButton {
                        objectName:"desktopPetOpenSpeechSettings"
                        visible:typeof root.sdk.openSpeechSettings === "function"
                        text:root.sdk.t("前往语音生成")
                        onClicked:root.sdk.openSpeechSettings()
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                enabled: !!root.cfg.speechSoundEnabled
                visible: root.chirps
                spacing: 0
                Option {
                    Caption { text: root.sdk.t("声线") }
                    PetComboBox {
                        id:voice
                        objectName:"desktopPetSpeechVoice"
                        Layout.preferredWidth:root.fieldWidth; Layout.minimumWidth:45; Layout.maximumWidth:root.fieldWidth
                        model:[
                            {label:root.sdk.t("正常"),value:"lumo"},
                            {label:root.sdk.t("轻快"),value:"fish"}
                        ]
                        textRole:"label"
                        valueRole:"value"
                        currentIndex:root.cfg.speechVoice==="lumo"?0:1
                        enabled:root.sdk.active
                        Accessible.name:root.sdk.t("声线")
                        onActivated:root.call("configure",{speechVoice:currentValue})
                    }
                }
                Rule {}
                Option {
                    Caption { text: root.sdk.t("音高") }
                    PetSlider {
                        id:speechPitch
                        objectName:"desktopPetSpeechPitchSlider"
                        Layout.fillWidth:true; Layout.preferredWidth:root.sliderWidth; Layout.maximumWidth:root.sliderWidth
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
                    Readout { text: (speechPitch.value > 0 ? "+" : "") + Math.round(speechPitch.value) }
                }
                Rule {}
                Option {
                    Caption { text: root.sdk.t("语速") }
                    PetSlider {
                        id:speechInterval
                        objectName:"desktopPetSpeechIntervalSlider"
                        Layout.fillWidth:true; Layout.preferredWidth:root.sliderWidth; Layout.maximumWidth:root.sliderWidth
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
                    Readout { text: root.sdk.t("{ms} 毫秒/字").replace("{ms}", Math.round(speechInterval.value)) }
                }
                Rule {}
                Option {
                    Caption { text: root.sdk.t("语音试听") }
                    Canvas {
                        id: waveform
                        visible: root.width > 550 * root.sdk.scale
                        Layout.preferredWidth: Math.min(root.width * 0.24, 180 * root.sdk.scale)
                        Layout.preferredHeight: 28 * root.sdk.scale
                        property real pitch: speechPitch.value
                        property real interval: speechInterval.value
                        property color ink: root.sdk.colors.accent
                        property var levels: []
                        onPitchChanged: requestPaint()
                        onIntervalChanged: requestPaint()
                        onInkChanged: requestPaint()
                        onPaint: {
                            const ctx = getContext("2d")
                            ctx.clearRect(0, 0, width, height)
                            ctx.strokeStyle = ink
                            ctx.lineWidth = 2
                            ctx.lineCap = "round"
                            ctx.globalAlpha = meter.running ? 1 : 0.65
                            ctx.beginPath()
                            for (let x = 2; x < width; x += 4) {
                                const t = x / interval
                                const idle = Math.abs(Math.sin(12 * t) * Math.cos(5 * t) * Math.sin((31 + pitch) * t))
                                const level = meter.running ? (levels[Math.floor((width - x) / 4)] || 0) : idle
                                const h = 1 + level * Math.max(0, height / 2 - 3)
                                ctx.moveTo(x, height / 2 - h)
                                ctx.lineTo(x, height / 2 + h)
                            }
                            ctx.stroke()
                        }
                        Timer {
                            id: meter
                            property int ticks: 0
                            interval: 40
                            repeat: true
                            onTriggered: {
                                waveform.levels.unshift(root.sdk.amplitude())
                                if (waveform.levels.length > 256) waveform.levels.pop()
                                if (++ticks >= 100 || !waveform.visible) stop()
                                waveform.requestPaint()
                            }
                        }
                    }
                    PetButton {
                        objectName: "desktopPetSpeechPreviewButton"
                        text: root.sdk.t("试听")
                        enabled: root.sdk.active && !!root.snapshot.visible
                        ToolTip.visible: hovered && !root.snapshot.visible
                        ToolTip.text: root.sdk.t("显示桌宠后可试听。")
                        onClicked: {
                            root.call("previewSpeech", {})
                            if (root.dedicated) {
                                waveform.levels = []
                                meter.ticks = 0
                                meter.restart()
                            }
                        }
                    }
                    Hint {
                        Layout.fillWidth: false
                        visible: root.dedicated
                        text: root.sdk.t("应用音量")
                    }
                    PetSlider {
                        id: volume
                        objectName: "desktopPetVolume"
                        visible: root.dedicated
                        Layout.preferredWidth: Math.min(105, root.width * 0.26)
                        from: 0; to: 100; stepSize: 1
                        value: root.dedicated ? root.sdk.volume : 0
                        onPressedChanged: if (!pressed && root.dedicated) root.sdk.setVolume(Math.round(value))
                        onMoved: if (!pressed && root.dedicated) root.sdk.setVolume(Math.round(value))
                        Accessible.name: root.sdk.t("应用音量")
                        ToolTip.visible: hovered || pressed
                        ToolTip.text: Math.round(value) + "%  " + root.sdk.t("使用桌面应用的共用音量。")
                    }
                }
            }
        }
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        visible: !!text
        textFormat: Text.PlainText
        text: root.sdk.t(root.error || root.snapshot.state.error || "")
        color: root.sdk.colors.danger
        font.pixelSize: root.bodySize
    }
    PetDialog {
        id: defaults
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(420, parent.width - 32)
        implicitHeight: Math.max(215, resetText.implicitHeight + 130)
        title: root.sdk.t("恢复显示和声音的默认设置？")
        standardButtons: Dialog.Ok | Dialog.Cancel
        Label {
            id: resetText
            width: defaults.width - 40
            wrapMode: Text.Wrap
            text: root.sdk.t("仅重置桌宠显示、动作和声音，保留形象、人格、记忆和已安装的插件。")
        }
        onAccepted: root.call("configure", {
            visible:true, size:192, alwaysOnTop:true, paused:false, performanceMode:"balanced",
            speechSoundEnabled:true, speechPitch:0, speechIntervalMs:95, speechVoice:"fish",
            speechEngine:"bibibobo", speechVoiceMode:"follow_pack", speechLanguage:"", speechInstruct:""
        })
    }
    Rule { visible: root.basic }
    RowLayout {
        Layout.fillWidth: true
        visible: root.basic && root.dedicated
        Hint { text: root.error || root.snapshot.state.error ? "" : root.sdk.t(root.saving ? "保存中…" : "已自动保存") }
        PetButton {
            objectName: "desktopPetResetDefaults"
            text: root.sdk.t("恢复默认设置")
            onClicked: defaults.open()
        }
    }
    readonly property var ext: snapshot.externalCompanion || ({})
    ColumnLayout {
        visible: root.persona
        Layout.fillWidth: true
        spacing: 8
        RowLayout {
            Layout.fillWidth:true
            spacing:8
            Label {text:root.sdk.t("为桌面伴侣注入人格");color:root.sdk.colors.ink;font.pixelSize: root.bodySize;font.weight:Font.DemiBold}
            PetHelp { help: root.sdk.t("在内置「悬浮小助手」的 Pi 会话上叠加情绪惯性、长期记忆与内部事件门控，兼容原有上下文与工具。") }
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
                    font.pixelSize: root.metaSize
                    font.weight:Font.DemiBold
                }
            }
            Item {Layout.fillWidth:true}
            Switch {
                padding: 0
                implicitWidth: 48 * root.sdk.scale
                objectName:"desktopPetSoulEnabledSwitch"
                Accessible.name: root.sdk.t("为桌面伴侣注入人格")
                checked:!!root.cfg.soulEnabled
                enabled:root.sdk.active
                onToggled:root.call("configure",{soulEnabled:checked})
            }
        }
        Rule {}
        Option {
            Caption { text: root.sdk.t("人格选择") }
            PetComboBox {
                id:soulPersonaPicker
                objectName:"desktopPetSoulPersonaPicker"
                Accessible.name: root.sdk.t("人格选择")
                Layout.preferredWidth:root.fieldWidth
                model:root.soulPresets
                textRole:"name"
                valueRole:"id"
                font.pixelSize: root.bodySize
                currentIndex:Math.max(0, root.soulPresets.findIndex(p=>p.id===root.selectedSoulPersona))
                enabled:root.sdk.active
                onActivated:root.call("configure",{soulPersona:currentValue})
            }
            PetButton {
                objectName:"desktopPetPersonaManagerButton"
                visible: !root.dedicated
                text:root.sdk.t("人格管理")
                enabled:root.sdk.active
                onClicked:root.call("openPersonaManager",{})
            }
        }
    }
    ColumnLayout {
        id:legacyPersonaSection
        visible: root.persona && (!root.dedicated || !root.cfg.soulEnabled)
        objectName:"desktopPetLegacyPersonaSection"
        Layout.fillWidth:true
        spacing:8
        opacity:root.cfg.soulEnabled ? 0.45 : 1.0
        RowLayout {
            Layout.fillWidth:true
            Label {text:root.sdk.t("人物设定");color:root.sdk.colors.ink;font.pixelSize: root.bodySize}
            Label {
                visible:!!root.cfg.soulEnabled
                Layout.fillWidth:true
                wrapMode:Text.Wrap
                text:root.sdk.t("已开启人格注入，当前由「人格管理」接管（关闭后恢复生效）")
                color:root.sdk.colors.muted
                font.pixelSize: root.metaSize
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
    PetDialog {
        parent: Overlay.overlay
        anchors.centerIn: parent
        id:removeDialog;title:root.sdk.t("删除形象");width:320*root.sdk.scale;modal:true;standardButtons:Dialog.Ok | Dialog.Cancel
        Label {text:root.sdk.t("删除所选形象？当前形象会先恢复为八奈见。");wrapMode:Text.Wrap;width:280;color:root.sdk.colors.ink}
        onAccepted:root.call("removeAppearance",{id:root.cfg.appearance})
    }
}
