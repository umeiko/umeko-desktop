pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Popup {
    id: root
    objectName: "morningPreferences"
    property var presets: []
    property var signs: []
    property bool signOnly: false
    property bool running: false
    property string error: ""
    signal saveRequested(var cfg)
    function t(cn,en) { return backend.language === "en" ? en : cn }
    function edit(cfg, goToSign) {
        if (!cfg) return
        signOnly = !!goToSign
        feeds.text = cfg.subscriptions.join("\n")
        guide.checked = cfg.defaultGuide === true
        ai.checked = cfg.ai; comment.checked = cfg.commentary; recap.checked = cfg.recap
        focusText.text = cfg.focus; tone.text = cfg.tone
        autoRun.checked = cfg.automatic; notify.checked = cfg.notify
        weekdays.checked = cfg.weekdays; todos.checked = cfg.todos; clock.text = cfg.time
        zodiac.currentIndex = Math.max(0, signs.indexOf(cfg.sign)+1)
        error = ""; scroll.contentY = 0; open()
        if (goToSign) Qt.callLater(() => {
            scroll.contentY = Math.min(fields.height-scroll.height+10, zodiac.y)
            zodiac.forceActiveFocus()
        })
    }
    function lines() { return feeds.text.split("\n").map(s=>s.trim()).filter(s=>s.length) }
    function scheduleDescription(value) {
        const m = /^([01][0-9]|2[0-3]):([0-5][0-9])$/.exec(value.trim())
        if (!m) return t("前一天 16:00 备稿，预约时间前 2 小时刷新。", "Draft at 16:00 the previous day and refresh 2 hours before the scheduled time.")
        const hour = Number(m[1])
        const refreshTime = String((hour + 22) % 24).padStart(2, "0") + ":" + m[2]
        const refreshDay = hour < 2 ? t("前一天 ", "the previous day at ") : t("当天 ", "the same day at ")
        return t("前一天 16:00 备稿，" + refreshDay + refreshTime + " 刷新。",
                 "Draft at 16:00 the previous day; refresh " + refreshDay + refreshTime + ".")
    }
    function toggle(source) {
        guide.checked = false
        const items=lines()
        feeds.text=(items.includes(source) ? items.filter(s=>s!==source) : items.concat([source])).join("\n")
    }
    function save() {
        saveRequested({automatic:autoRun.checked, time:clock.text.trim(), weekdays:weekdays.checked,
            notify:notify.checked, todos:todos.checked, subscriptions:guide.checked ? [] : lines(), defaultGuide:guide.checked, recap:recap.checked,
            ai:ai.checked, commentary:comment.checked, focus:focusText.text.trim(), tone:tone.text.trim(),
            sign:zodiac.currentIndex > 0 ? zodiac.currentText : ""})
    }
    padding: 24
    modal: true
    focus: true
    background: Rectangle {color:"#101c2c"; radius:16; border.color:"#344357"}
    Overlay.modal: Rectangle {color:"#a001050e"}
    component TextLine: Text {
        color:"#f3f7ff";font.pixelSize:14;wrapMode:Text.Wrap;textFormat:Text.PlainText
    }
    component Note: TextLine { color:"#a1b5cf"; font.pixelSize:12; lineHeight:1.3; width:parent.width }
    component Input: TextField {
        id:field
        width:parent.width
        color:"#f3f7ff"; placeholderTextColor:"#879bb9";font.pixelSize:14;padding:10;maximumLength:240
        background:Rectangle {color:"#091322";radius:7;border.color:field.activeFocus ? "#78ede3":"#2c415b"}
    }
    component SwitchRow: CheckBox {
        id:toggleButton
        padding:0; spacing:9
        contentItem: TextLine {
            text:toggleButton.text;leftPadding:toggleButton.indicator.width+toggleButton.spacing;verticalAlignment:Text.AlignVCenter
        }
        indicator: Rectangle {
            width:18;height:18;radius:5;y:(parent.height-height)/2
            border.color:toggleButton.activeFocus ? "white" : "#506c89"
            color:toggleButton.checked?"#72eadb":"#091322"
            Rectangle {anchors.centerIn:parent;color:"#123034";radius:2;width:8;height:8;visible:toggleButton.checked}
        }
    }
    component Btn: AbstractButton {
        id:btn
        property bool primary:false
        implicitWidth:contentItem.implicitWidth+24; implicitHeight:34; hoverEnabled:true
        contentItem:TextLine {
            text:btn.text;wrapMode:Text.NoWrap;verticalAlignment:Text.AlignVCenter;horizontalAlignment:Text.AlignHCenter
            color:btn.primary ? "#092426":"#d1e2fa";font.pixelSize:13
        }
        background: Rectangle {
            radius:7;color:btn.primary?"#78ede3":btn.hovered ? "#27455e":"#1b2d43"
            border.color:btn.activeFocus ? "white":"transparent"
        }
        opacity: enabled ? 1 : .55
    }
    contentItem: ColumnLayout {
        spacing:16
        TextLine {text:root.t("订阅设置","Subscriptions");font.pixelSize:21;font.weight:Font.DemiBold}
        Flickable {
            id:scroll;clip:true;Layout.fillWidth:true;Layout.fillHeight:true
            contentWidth:width;contentHeight:fields.height+10;boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:ScrollBar{}
            Column {
                id:fields
                width:parent.width-12;spacing:14
                SwitchRow {id:guide;objectName:"morningDefaultGuide";text:root.t("使用默认早报指引","Use the default editorial guide")}
                Note {visible:guide.checked;text:root.t("优先 Umeko 更新，其次业界 AI 技术，再看华为公开进展。只拉取固定公开源。关闭后可自定义订阅，留空表示不拉取资讯。","Umeko updates first, then industry AI and public Huawei news. Uses fixed public feeds. Turn off to customize; leave blank for no news.")}
                Flow {
                    visible:!guide.checked
                    width:parent.width;spacing:6
                    Repeater {
                        model:root.presets
                        delegate:Btn {
                            required property string modelData
                            primary:root.lines().includes(modelData)
                            text:(primary ? "− " : "+ ")+modelData
                            onClicked:root.toggle(modelData)
                        }
                    }
                }
                TextArea {
                    id:feeds;objectName:"morningReaderFeeds";visible:!guide.checked
                    width:parent.width;implicitHeight:Math.max(76,contentHeight+22)
                    wrapMode:TextEdit.Wrap;textFormat:TextEdit.PlainText
                    placeholderText:root.t("输入关键词或 HTTPS 订阅地址，每行一项","One topic or HTTPS feed per line")
                    color:"#f3f7ff";placeholderTextColor:"#879bb9";font.pixelSize:14;padding:10
                    background:Rectangle {color:"#091322";radius:7;border.color:feeds.activeFocus?"#78ede3":"#2c415b"}
                }
                Note {visible:!guide.checked;text:root.t("最多 8 项。关键词会发给 Google 新闻，RSS / Atom 将直接访问指定站点。","Up to 8 sources. Topics go to Google News. RSS / Atom connects directly to each site.")}
                SwitchRow {id:ai;objectName:"morningAi";text:root.t("AI 智能筛选","AI curation")}
                Note {visible:ai.checked;text:root.t("当前模型将收到最多 36 条资讯的标题、摘要、来源和筛选偏好，可能产生费用。模型不可用时显示普通资讯。","The current model receives up to 36 titles, excerpts, sources and preferences. Charges may apply. If unavailable, local selection is shown.")}
                Input {id:focusText;visible:ai.checked;placeholderText:root.t("优先关注什么？例如端侧模型、OCR、开源工具","Prioritize topics such as on-device AI or OCR")}
                SwitchRow {id:comment;objectName:"morningComment";visible:ai.checked;text:root.t("让桌面伴侣点评每条精选","Add companion commentary")}
                Input {id:tone;visible:ai.checked && comment.checked;placeholderText:root.t("留空沿用预设风格，也可指定语气","Use the preset or specify a tone")}
                Note {visible:tone.visible;text:root.t("仅发送风格描述或你填写的语气，不发送伴侣记忆。自定义人格可在此指定语气。","Only the style description is shared. Custom characters can use your chosen tone. Memories stay private.")}
                SwitchRow {id:recap; objectName:"morningRecap";text:root.t("昨日工作回顾","Yesterday's work")}
                Note {visible:recap.checked;text:root.t("在本机从 Coding 和 Cowork 会话归纳明确记录的成果和待跟进事项，不会发给模型。","Summarizes explicitly recorded outcomes and follow-ups from local Coding and Cowork chats. Nothing here is sent to the model.")}
                SwitchRow {id:todos;text:root.t("今日待办","Local to-dos")}
                Row {
                    width:parent.width;spacing:18
                    SwitchRow {id:autoRun;anchors.verticalCenter:parent.verticalCenter;text:root.t("按本机时间自动生成","Auto-generate in local time")}
                    Input {id:clock;objectName:"morningReaderTime";width:90;maximumLength:5;enabled:autoRun.checked;opacity:enabled ? 1 : .55}
                }
                Note {
                    objectName: "morningScheduleHint"
                    visible: autoRun.checked
                    text: root.scheduleDescription(clock.text) + " " +
                          root.t("到点读取缓存；提前准备需要 Umeko 保持运行。",
                                 "Uses cached content at the scheduled time. Keep Umeko running to prepare it in advance.")
                }
                SwitchRow {id:weekdays;visible:autoRun.checked;text:root.t("仅工作日","Monday to Friday only")}
                SwitchRow {id:notify;visible:autoRun.checked;text:root.t("到点推荐早刊","Recommend at the scheduled time")}
                Note {text:root.t("今日运势 · 选择星座（留在本机，无需生日）","Daily reflection · optional sign, saved locally")}
                ComboBox {
                    id:zodiac; objectName:"morningSign"
                    width:Math.min(parent.width,210)
                    model:[root.t("未设置星座","No sign selected")].concat(root.signs)
                }
            }
        }
        TextLine {visible:!!root.error;text:root.error;color:"#ffa77e";Layout.fillWidth:true}
        RowLayout {
            Layout.fillWidth:true;spacing:8
            Item {Layout.fillWidth:true}
            Btn {text:root.t("取消","Cancel");onClicked:root.close()}
            Btn {objectName:"morningReaderSave";primary:true;enabled:!root.running;text:root.signOnly ? root.t("保存星座","Save sign") : root.t("仅保存设置","Save settings");onClicked:root.save()}
        }
    }
}
