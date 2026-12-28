import QtQuick
import QtQuick.Controls
import QtQuick.Controls.impl
import QtQuick.Layouts
import "Commands.js" as Commands

Rectangle {
    id: root
    objectName: "piManagerWidget"
    required property var sdk
    color: sdk.colors.surface
    clip: true
    property bool componentReady: false
    property bool initialized: false
    property string sessionKey: ""
    property bool inventoryRequested:false
    property bool inventoryLoading:false
    property var rows: []
    property var selected: null
    property var details: ({})
    property var profile: ({preset:"full"})
    readonly property bool readOnly: !!sdk.session.cowork || !!profile.readOnly
    readonly property bool remoteWorkspaceEnabled: sdk.session.remoteWorkspaceEnabled === true
    onRemoteWorkspaceEnabledChanged: {
        initialized = false
        inventoryRequested = false
        inventoryLoading = false
        toolPages = {}
        initialize()
    }
    readonly property bool sessionBusy: !!sdk.session.busy
    onSessionBusyChanged:if(initialized && !sessionBusy && sdk.active && Object.keys(pending).length===0){ mcpDeferred=false; status(false) }
    property var mcpInstall: ({})
    property bool mcpDeferred: false
    readonly property var scopeChoices: [t("全局 · 所有项目", "Global · all projects"), t("当前项目", "Current project")]
    function mcpStatus(row) {
        const state = row.mcpState || ""
        if (state.startsWith("connected")) return t("已连接 · %1 个工具", "Connected · %1 tools").replace("%1", row.toolCount)
        if (state === "needs sign-in" || state === "needs-auth") return t("需要登录", "Sign-in required")
        if (state.startsWith("starting") || state.startsWith("connecting")) return t("连接中", "Connecting")
        if (state === "disabled") return t("已停用", "Disabled")
        if (state === "remote") return t("服务器项目配置，不在本机启动", "Configured in the server project; not started on this computer")
        if (state.startsWith("failed") || state === "disconnected") return t("失败：%1", "Failed: %1").replace("%1", state.replace(/^failed:\s*/, ""))
        return ""
    }
    property string expandedId: ""
    property var toolPages: ({})
    function loadTools(id,append) {
        if(!id || !sdk.active || !sdk.hostCapabilities.operations["pi.tools"])return
        const page=toolPages[id] || {}
        request("pi.tools",{id:id,query:query,offset:append ? (page.tools || []).length : 0,limit:60},append ? "tools-append" : "tools")
    }
    function expand(row) {expandedId=expandedId===row.id ? "" : row.id;if(expandedId)loadTools(row.id,false)}
    function presetHint(id) {
        if(id==="standard")return t("8 个 Pi 原生工具，关闭桌面和其他插件能力。","Eight native Pi tools; desktop and extension capabilities are off.")
        if(id==="minimal")return "read · bash · edit · write"
        if(id==="full")return t("保留目前配置的全部 Pi、Umeko 与插件能力。","Keep your configured Pi, Umeko and extension capabilities.")
        return t("逐插件、逐工具调整，仅保存到当前会话。","Per-extension and per-tool choices, saved only for this chat.")
    }
    property var update: ({})
    property var pending: ({})
    property string notice: ""
    property bool lastError:false
    property string job: ""
    property string jobOperation: ""
    property bool hostBusy: false
    property bool canCancel: false
    property bool polling: false
    property bool hasMore: false
    property int total: 0
    property string query: ""
    readonly property bool working: job!=="" || hostBusy || Object.keys(pending).length>0
    readonly property var paletteColors: sdk.colors
    function t(zh,en) { return sdk.language.indexOf("zh")===0 ? zh : en }
    function request(operation,args,kind) {
        if (!sdk.active) return
        if (!sdk.hostCapabilities || !sdk.hostCapabilities.operations[operation]) {
            notice=t("请升级到支持此 Widget 的 Umeko 版本","Please upgrade Umeko to use this Widget"); return
        }
        const id=sdk.requestHost(operation,args || {})
        if (!id) {notice=t("宿主忙碌，请稍后重试","Host is busy; please retry");return}
        const next=Object.assign({},pending);next[id]={operation:operation,kind:kind || "",detail:root.selected ? root.selected.id : "",query:root.query,args:operation === "pi.mcpCheck" ? {} : args || {}};pending=next
        return id
    }
    function status(append) {
        const args=selected ? {details:selected.id,limit:1} : {query:query,offset:append ? rows.length : 0,limit:12}
        request("pi.status",args,append ? "append" : "status")
    }
    function scan() { selected=null; inventoryRequested=false; lastError=false; notice=""; if(readOnly)status(false);else request("pi.scan") }
    function select(row) {
        selected=row;details={};update={};notice=""
        if(row.id==="builtin:pi-tools")status(false);else request("pi.details",{id:row.id})
        loadTools(row.id,false)
    }
    function back() { selected=null;notice="";status(false) }
    function openLink(url) { if(/^https?:\/\//i.test(url)) Qt.openUrlExternally(url) }
    function initialize() {
        // Initial session bindings can change while the async Loader is still
        // creating Connections. A fast pi.status reply would be lost.
        if (!componentReady) return
        const identity=[sdk.session.token,sdk.session.workspace]
        if(sdk.session.cowork) identity.push(sdk.session.coworkRevision || 0)
        const key=JSON.stringify(identity)
        if(sessionKey!==key){sessionKey=key;initialized=false;selected=null;rows=[];toolPages={};pending={};job="";hostBusy=false;inventoryRequested=false;inventoryLoading=false;expandedId="";mcpDeferred=false;if(mcpDialog.opened)mcpDialog.close()}
        if(sdk.active && !initialized){initialized=true;status(false)}
    }
    Component.onCompleted: { componentReady = true; initialize() }
    component SmallButton: Button {
        id: button
        property string iconName: ""
        padding: 9
        implicitHeight: 36
        background: Rectangle {radius:8;color:button.down ? root.sdk.colors.accentBg : button.hovered ? root.sdk.colors.hover : "transparent";border.color:root.sdk.colors.line}
        contentItem:Item {implicitWidth:buttonLabel.implicitWidth+(button.iconName ? (button.text ? 22 : 18)*root.sdk.scale : 0);implicitHeight:Math.max(buttonLabel.implicitHeight,18*root.sdk.scale)
            IconImage {visible:button.iconName!=="";source:button.iconName ? "assets/ui/"+button.iconName+".svg" : "";color:root.sdk.colors.muted;width:15*root.sdk.scale;height:width;sourceSize:Qt.size(width,height);x:button.text ? 0 : (parent.width-width)/2;anchors.verticalCenter:parent.verticalCenter}
            Text {id:buttonLabel;visible:!!button.text;anchors.fill:parent;anchors.leftMargin:button.iconName ? 20*root.sdk.scale : 0;text:button.text;textFormat:Text.PlainText;color:button.enabled ? root.sdk.colors.ink : root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale;horizontalAlignment:Text.AlignHCenter;verticalAlignment:Text.AlignVCenter;elide:Text.ElideRight}
        }
        ToolTip.visible: hovered && ToolTip.text!==""
    }
    component ThemedInput: TextField {
        id: field
        implicitHeight: 38 * root.sdk.scale
        padding: 10 * root.sdk.scale
        selectByMouse: true
        font.pixelSize: 12 * root.sdk.scale
        color: root.sdk.colors.ink
        placeholderTextColor: root.sdk.colors.muted
        selectionColor: root.sdk.colors.accentBg
        selectedTextColor: root.sdk.colors.ink
        background: Rectangle {
            radius: 8
            color: field.enabled ? root.sdk.colors.bg : root.sdk.colors.hover
            border.color: field.activeFocus ? root.sdk.colors.accent : root.sdk.colors.line
        }
    }
    component ScopePicker: ComboBox {
        id: picker
        implicitHeight: 38; leftPadding: 12; rightPadding: 30
        palette.buttonText: root.sdk.colors.ink
        palette.text: root.sdk.colors.ink
        palette.window: root.sdk.colors.surface
        palette.base: root.sdk.colors.surface
        palette.highlight: root.sdk.colors.accentBg
        palette.highlightedText: root.sdk.colors.ink
        background: Rectangle {radius:8;color:picker.enabled ? root.sdk.colors.bg : root.sdk.colors.hover;border.color:picker.activeFocus ? root.sdk.colors.accent : root.sdk.colors.line}
        contentItem: Text {text:picker.displayText;textFormat:Text.PlainText;elide:Text.ElideRight;color:picker.enabled ? root.sdk.colors.ink : root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale;verticalAlignment:Text.AlignVCenter}
        indicator:IconImage {x:picker.width-width-10;y:(picker.height-height)/2;width:14*root.sdk.scale;height:width;source:"assets/ui/chevron-down.svg";color:root.sdk.colors.muted;sourceSize:Qt.size(width,height)}
        popup: Popup {
            y: picker.height + 4; width: picker.width; padding: 5
            implicitHeight: entries.implicitHeight + 10
            background: Rectangle {radius:8;color:root.sdk.colors.surface;border.color:root.sdk.colors.line}
            contentItem: ListView {
                id: entries
                clip: true; implicitHeight: contentHeight
                model: picker.popup.visible ? picker.delegateModel : null
                currentIndex: picker.highlightedIndex
            }
        }
        delegate: ItemDelegate {
            id: scopeItem
            required property string modelData
            required property int index
            width: picker.width - 10; height: picker.implicitHeight
            leftPadding: 10
            highlighted: picker.highlightedIndex === index
            Accessible.name: modelData
            contentItem: Text {
                text: scopeItem.modelData; color: root.sdk.colors.ink
                font.pixelSize: 12*root.sdk.scale; verticalAlignment: Text.AlignVCenter
            }
            background: Rectangle {
                radius: 5
                color: scopeItem.highlighted || picker.currentIndex === scopeItem.index ? root.sdk.colors.accentBg
                    : scopeItem.hovered ? root.sdk.colors.hover : "transparent"
            }
        }
    }
    component SessionSwitch: Switch {
        id:toggle
        implicitWidth:48*root.sdk.scale;implicitHeight:28*root.sdk.scale;padding:0;spacing:0
        contentItem:Item {}
        HoverHandler {cursorShape:parent.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor}
    }
    component ToolGroup: Column {
        id:group
        required property string pluginId
        property bool pluginEnabled:true
        readonly property var page:root.toolPages[pluginId] || {}
        spacing:2
        Repeater {
            model:group.page.tools || []
            delegate:ItemDelegate {
                id:toolRow
                required property var modelData
                objectName:"piTool_"+modelData.name
                Accessible.name:modelData.label || modelData.name
                width:group.width;height:36*root.sdk.scale;padding:0
                background:Rectangle {radius:5;color:toolRow.hovered ? root.sdk.colors.hover : "transparent"}
                contentItem:RowLayout {
                    spacing:8
                    Text {Layout.leftMargin:12;Layout.fillWidth:true;text:toolRow.modelData.label || toolRow.modelData.name;textFormat:Text.PlainText;elide:Text.ElideMiddle;color:group.pluginEnabled ? root.sdk.colors.ink : root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
                    SessionSwitch {objectName:"piToolSwitch_"+toolRow.modelData.name;Layout.rightMargin:4;checked:!!toolRow.modelData.enabled;enabled:!root.readOnly && group.pluginEnabled && !root.working && !root.sessionBusy;onClicked:root.request("pi.tool",{name:toolRow.modelData.name,enabled:checked})}
                }
                onClicked:if(!root.readOnly && group.pluginEnabled && !root.working && !root.sessionBusy)root.request("pi.tool",{name:modelData.name,enabled:!modelData.enabled})
                ToolTip.visible:hovered;ToolTip.delay:450;ToolTip.timeout:12000
                ToolTip.text:modelData.label && modelData.label !== modelData.name && modelData.description
                    ? modelData.name + "\n" + modelData.description : modelData.description || modelData.name
                HoverHandler {cursorShape:Qt.PointingHandCursor}
            }
        }
        Text {width:parent.width;visible:!(group.page.tools || []).length;text:group.page.loading ? root.t("正在读取工具…","Loading tools…") : group.pluginEnabled ? root.t("此插件未注册工具","This extension has no registered tools") : root.t("启用插件后可查看其工具","Enable this extension to discover its tools");wrapMode:Text.Wrap;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale;leftPadding:12;topPadding:8;bottomPadding:8}
        SmallButton {width:parent.width;visible:!!group.page.hasMore;text:root.t("更多工具","More tools");enabled:!root.working;onClicked:root.loadTools(group.pluginId,true)}
    }
    ColumnLayout {
        anchors.fill: parent;anchors.margins:12;spacing:10
        RowLayout {
            Layout.fillWidth:true
            SmallButton {objectName:"piManagerBack";visible:!!root.selected;iconName:"chevron-left";text:root.t("返回","Back");onClicked:root.back()}
            Item {Layout.fillWidth:true}
            SmallButton {objectName:"piManagerCancelInstall";visible:root.jobOperation==="pi.install" && !!root.job;enabled:root.canCancel;text:root.t("取消安装","Cancel install");onClicked:{root.canCancel=false;root.request("pi.cancel",{id:root.job})}}
            SmallButton {objectName:"piManagerAddMcp";visible:!root.selected && !root.readOnly;enabled:!root.working;text:root.t("添加 MCP", "Add MCP");onClicked:mcpDialog.open()}
            SmallButton {objectName:"piManagerInstall";visible:!root.selected && !root.readOnly;iconName:"add";text:"";ToolTip.text:root.t("安装插件","Install extension");enabled:!root.working;onClicked:install.open()}
            SmallButton {objectName:"piManagerRefresh";visible:!root.selected;iconName:"refresh";text:"";ToolTip.text:root.t("刷新本地列表","Refresh local inventory");enabled:!root.working;onClicked:root.scan()}
        }
        RowLayout {
            objectName:"piCapabilityPresets";visible:!root.readOnly;Layout.fillWidth:true;spacing:3
            Repeater {
                model:[{id:"standard",label:"标准 Pi",en:"Standard"},{id:"minimal",label:"极简",en:"Minimal"},{id:"full",label:"默认",en:"Default"},{id:"custom",label:"自定义",en:"Custom"}]
                delegate:Button {
                    id:presetButton
                    required property var modelData
                    objectName:"piPreset_"+modelData.id
                    Layout.fillWidth:true;Layout.preferredWidth:1;implicitHeight:34*root.sdk.scale;padding:4
                    enabled:!root.working && !root.sessionBusy
                    background:Rectangle {radius:6;color:root.profile.preset===presetButton.modelData.id ? root.sdk.colors.accentBg : presetButton.hovered ? root.sdk.colors.hover : "transparent";border.color:root.profile.preset===presetButton.modelData.id ? root.sdk.colors.accent : root.sdk.colors.line}
                    contentItem:Text {text:root.t(presetButton.modelData.label,presetButton.modelData.en);color:root.profile.preset===presetButton.modelData.id ? root.sdk.colors.accent : root.sdk.colors.ink;font.pixelSize:12*root.sdk.scale;horizontalAlignment:Text.AlignHCenter;verticalAlignment:Text.AlignVCenter;elide:Text.ElideRight}
                    onClicked:root.request("pi.preset",{preset:modelData.id})
                    ToolTip.visible:hovered;ToolTip.delay:350;ToolTip.text:root.sessionBusy ? root.t("任务结束后可调整","Available after the current task finishes") : root.presetHint(modelData.id)
                    HoverHandler {cursorShape:parent.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor}
                }
            }
        }
        Text {
            objectName:"piManagerNotice";visible:text!=="";Layout.fillWidth:true
            text:root.mcpDeferred ? root.t("当前任务结束后加载", "Loads when the current task ends") : root.notice || (root.readOnly ? root.t("工具由所属 Coworker 大类配置。","Tools are configured by the Coworker type.") : "");textFormat:Text.PlainText;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale
            wrapMode:Text.Wrap;maximumLineCount:3;elide:Text.ElideRight
        }
        ColumnLayout {
            visible:!root.selected;Layout.fillWidth:true;Layout.fillHeight:true;spacing:12
            RowLayout {
                Layout.fillWidth:true
                ThemedInput {
                    id:search;objectName:"piManagerSearch";Layout.fillWidth:true
                    placeholderText:root.t("搜索插件或工具…","Search extensions or tools…")
                    onTextChanged:filterTimer.restart()
                    onAccepted:{filterTimer.stop();root.query=text;root.status(false)}
                }
                SmallButton {objectName:"piManagerSearchButton";iconName:"search";text:"";ToolTip.text:root.t("搜索本地插件","Search installed extensions");onClicked:{filterTimer.stop();root.query=search.text;root.status(false)}}
            }
            ListView {
                id:list;objectName:"piManagerList";Layout.fillWidth:true;Layout.fillHeight:true;clip:true;reuseItems:true
                model:root.rows;spacing:4
                ScrollBar.vertical:ScrollBar {}
                delegate:Column {
                    id:entry
                    required property var modelData
                    width:list.width;spacing:2
                    ItemDelegate {
                        id:header
                        objectName:"piExtension_"+entry.modelData.id
                        width:parent.width;height:48*root.sdk.scale;padding:6
                        background:Rectangle {radius:7;color:header.hovered ? root.sdk.colors.hover : "transparent"}
                        contentItem:RowLayout {
                            spacing:7
                            IconImage {source:"assets/ui/chevron.svg";color:root.sdk.colors.muted;Layout.preferredWidth:12*root.sdk.scale;Layout.preferredHeight:12*root.sdk.scale;rotation:root.expandedId===entry.modelData.id ? 90 : 0;Behavior on rotation {NumberAnimation {duration:120}}}
                            ExtensionIcon {colors:root.paletteColors;lineIcons:root.sdk.lineIcons === true;iconName:entry.modelData.info.icon || "package";Layout.preferredWidth:25;Layout.preferredHeight:25}
                            ColumnLayout {Layout.fillWidth:true;spacing:1
                                Text {Layout.fillWidth:true;text:entry.modelData.id==="builtin:pi-tools" ? root.t("Pi 原生工具","Native Pi tools") : entry.modelData.name;elide:Text.ElideRight;textFormat:Text.PlainText;color:root.sdk.colors.ink;font.pixelSize:12*root.sdk.scale}
                                Text {Layout.fillWidth:true;visible:entry.modelData.source==="mcp" || entry.modelData.toolCount>0;text:entry.modelData.source==="mcp" ? [entry.modelData.scope==="project" ? root.scopeChoices[1] : root.scopeChoices[0], root.mcpStatus(entry.modelData)].filter(Boolean).join(" · ") : entry.modelData.enabledToolCount+" / "+entry.modelData.toolCount;textFormat:Text.PlainText;elide:Text.ElideRight;color:root.sdk.colors.muted;font.pixelSize:11*root.sdk.scale}
                            }
                            SessionSwitch {objectName:"piPluginSwitch_"+entry.modelData.id;checked:!!entry.modelData.sessionEnabled;enabled:!root.readOnly && !root.working && !root.sessionBusy;onClicked:root.request("pi.plugin",{id:entry.modelData.id,enabled:checked})}
                            SmallButton {
                                objectName:"piManagerMcpRemove_"+entry.modelData.id
                                visible:!root.readOnly && entry.modelData.source==="mcp" && ["global","project"].includes(entry.modelData.scope)
                                enabled:!root.working
                                iconName:"trash"
                                padding:4*root.sdk.scale; implicitWidth:28*root.sdk.scale; implicitHeight:implicitWidth
                                Layout.preferredWidth:implicitWidth; Layout.preferredHeight:implicitWidth
                                ToolTip.text:root.t("删除 MCP 服务器","Remove MCP server")
                                Accessible.name:ToolTip.text
                                onClicked:root.request("pi.mcpRemove",{id:entry.modelData.id})
                            }
                            SmallButton {objectName:"piExtensionDetails_"+entry.modelData.id;visible:!root.readOnly && entry.modelData.id!=="builtin:pi-tools" && entry.modelData.source!=="mcp";iconName:"more";text:"";padding:4*root.sdk.scale;horizontalPadding:4*root.sdk.scale;verticalPadding:4*root.sdk.scale;implicitWidth:28*root.sdk.scale;implicitHeight:28*root.sdk.scale;Layout.minimumWidth:implicitWidth;Layout.maximumWidth:implicitWidth;Layout.preferredHeight:implicitHeight;Layout.alignment:Qt.AlignVCenter;ToolTip.text:root.t("说明与管理","Details and management");onClicked:root.select(entry.modelData)}
                        }
                        onClicked:root.expand(entry.modelData)
                        HoverHandler {cursorShape:Qt.PointingHandCursor}
                    }
                    ToolGroup {width:parent.width;visible:root.expandedId===entry.modelData.id;height:visible ? implicitHeight : 0;pluginId:entry.modelData.id;pluginEnabled:!!entry.modelData.sessionEnabled}
                    Rectangle {width:parent.width;height:1;color:root.sdk.colors.line;opacity:0.65}
                }
                footer:SmallButton {visible:root.hasMore;width:list.width;text:root.t("加载更多","Load more");enabled:!root.working;onClicked:root.status(true)}
            }
        }
        ScrollView {
            id:detailScroll;objectName:"piManagerDetailScroll";visible:!!root.selected
            Layout.fillWidth:true;Layout.fillHeight:true;clip:true
            contentWidth:availableWidth
            ScrollBar.horizontal.policy:ScrollBar.AlwaysOff
            Column {
                id:detailBody;objectName:"piManagerDetailBody";width:detailScroll.availableWidth;spacing:16
                RowLayout {
                    width:parent.width;spacing:12
                    ExtensionIcon {colors:root.paletteColors;lineIcons:root.sdk.lineIcons === true;iconName:root.selected ? root.selected.info.icon || "package" : "package";Layout.preferredWidth:52;Layout.preferredHeight:52}
                    ColumnLayout {
                        Layout.fillWidth:true;spacing:4
                        Text {objectName:"piManagerName";text:root.selected ? root.selected.name : "";Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;textFormat:Text.PlainText;color:root.sdk.colors.ink;font.pixelSize:20*root.sdk.scale;font.bold:true}
                        Text {text:root.selected ? root.selected.info.version || root.t("Umeko 内置扩展","Bundled with Umeko") : "";Layout.fillWidth:true;wrapMode:Text.Wrap;textFormat:Text.PlainText;color:root.sdk.colors.muted;font.pixelSize:11*root.sdk.scale}
                    }
                }
                Text {width:parent.width;text:root.selected ? root.selected.info.description || "" : "";textFormat:Text.PlainText;wrapMode:Text.Wrap;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
                RowLayout {width:parent.width
                    Text {Layout.fillWidth:true;text:root.t("当前会话","Current chat");color:root.sdk.colors.ink;font.pixelSize:13*root.sdk.scale}
                    SessionSwitch {objectName:"piManagerSessionSwitch";checked:!!(root.selected && root.selected.sessionEnabled);enabled:!root.working && !root.sessionBusy;onClicked:root.request("pi.plugin",{id:root.selected.id,enabled:checked})}
                }
                ToolGroup {width:parent.width;pluginId:root.selected ? root.selected.id : "";pluginEnabled:!!(root.selected && root.selected.sessionEnabled)}
                Flow {
                    width:parent.width;spacing:8
                    SmallButton {objectName:"piManagerHomepage";visible:!!(root.selected && root.selected.info.homepage);iconName:"external-link";text:root.t("主页","Homepage");onClicked:root.openLink(root.selected.info.homepage)}
                    SmallButton {objectName:"piManagerRepository";visible:!!(root.selected && root.selected.info.repository);iconName:"external-link";text:"GitHub";onClicked:root.openLink(root.selected.info.repository)}
                    SmallButton {objectName:"piManagerCheckUpdate";visible:!!(root.selected && ["npm","git"].indexOf(root.selected.info.updateKind)>=0);enabled:!root.working;text:root.t("检查更新","Check for updates");onClicked:root.request("pi.checkUpdate",{id:root.selected.id})}
                }
                Text {objectName:"piManagerUpdate";width:parent.width;visible:text!=="";text:root.update.message ? root.update.message+(root.update.latest ? " · "+root.update.latest : "") : (root.selected && root.selected.info.updateKind==="desktop" ? root.t("随 Umeko 更新","Updated with Umeko") : "");textFormat:Text.PlainText;wrapMode:Text.Wrap;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
                Rectangle {width:parent.width;height:1;color:root.sdk.colors.line}
                TextEdit {
                    objectName:"piManagerReadme";width:parent.width;height:Math.max(32,contentHeight)
                    text:root.details.markdown || root.t("正在读取本地说明…","Reading local documentation…")
                    textFormat:TextEdit.MarkdownText;readOnly:true;selectByMouse:true;wrapMode:TextEdit.WrapAnywhere
                    color:root.sdk.colors.ink;selectionColor:root.sdk.colors.accentBg;font.pixelSize:13*root.sdk.scale
                    onLinkActivated:link=>root.openLink(link)
                }
                Item {width:1;height:8}
            }
        }
    }
    Timer {interval:450;repeat:true;running:root.sdk.active && !!((root.toolPages[root.selected ? root.selected.id : root.expandedId] || {}).loading);onTriggered:if(Object.keys(root.pending).length===0)root.loadTools(root.selected ? root.selected.id : root.expandedId,false)}
    Timer {id:filterTimer;interval:180;onTriggered:{root.query=search.text;root.status(false)}}
    Timer {interval:400;repeat:true;running:root.sdk.active && (!!root.job || root.hostBusy || root.inventoryLoading);onTriggered:{if(root.job && !root.polling){root.polling=true;root.request("pi.job",{id:root.job})}else if(!root.job && (root.hostBusy || root.inventoryLoading) && Object.keys(root.pending).length===0)root.status(false)}}
    Timer {interval:750;repeat:true;running:root.sdk.active && !root.sessionBusy && root.rows.some(row=>/^(starting|connecting)/.test(row.mcpState || ""));onTriggered:if(!root.working)root.status(false)}
    Connections {
        target:root.sdk;ignoreUnknownSignals:true
        function onActiveChanged() { root.initialize() }
        function onSessionChanged() {root.initialize()}
        function onHostResponse(id,value) {
            const entry=root.pending[id];if(!entry)return
            if((entry.operation==="pi.mcpCheck" || entry.operation==="pi.mcpAdd") && value.progress) {
                if(id===mcpDialog.ticket)mcpDialog.updateProbes(value.progress)
                return
            }
            const next=Object.assign({},root.pending);delete next[id];root.pending=next
            const op=entry.operation
            if(op==="pi.mcpCheck" || op==="pi.mcpAdd") {
                if(id===mcpDialog.ticket)mcpDialog.receive(id,op,value)
                return
            }
            if(op==="pi.mcpCancel")return
            if(op==="pi.mcpRemove" && value.ok) {
                root.mcpDeferred=!!value.result.deferred
                if(root.expandedId===entry.args.id)root.expandedId=""
                root.status(false)
                return
            }
            if(op==="pi.job")root.polling=false
            if(!value.ok){root.lastError=true;root.notice=value.error || value.status;root.job="";root.inventoryLoading=false;if(["pi.preset","pi.tool","pi.plugin"].indexOf(op)>=0)root.status(false);return}
            if(value.jobId){root.job=value.jobId;root.jobOperation=op;root.notice=root.t("处理中…","Working…");return}
            if(op==="pi.tools") {
                const id=entry.args.id,result=value.result || {},old=root.toolPages[id] || {},pages=Object.assign({},root.toolPages)
                pages[id]={tools:entry.kind==="tools-append" ? (old.tools || []).concat(result.tools || []) : result.tools || [],total:result.total,hasMore:result.hasMore,loading:result.loading}
                root.toolPages=pages
                return
            }
            if(["pi.preset","pi.tool","pi.plugin"].indexOf(op)>=0) {root.lastError=false;root.notice="";root.profile=value.result.profile;root.status(false);return}
            if(op==="pi.status") {
                if(entry.detail!==(root.selected ? root.selected.id : "") || (!root.selected && entry.query!==root.query))return
                const result=value.result
                root.mcpInstall=result.mcpInstall || {}
                root.hostBusy=!!result.busy;root.profile=result.profile || {preset:"full"}
                const inventoryFailed=!result.inventoryReady && !!result.inventoryFailed && root.inventoryRequested
                if(result.inventoryReady || inventoryFailed)root.inventoryLoading=false
                if(result.contextCurrent && !result.inventoryReady && !root.inventoryRequested && !result.agentBusy && !root.hostBusy && root.sdk.hostCapabilities.operations["pi.inventory"]){root.inventoryRequested=true;root.inventoryLoading=true;root.request("pi.inventory")}
                if(!result.contextCurrent){if(!root.job && !root.hostBusy)root.request("pi.scan");return}
                if(root.hostBusy && !root.job)root.notice=root.t("正在同步本地插件…","Synchronizing installed extensions…");else if(inventoryFailed){root.lastError=true;root.notice=root.t("工具列表加载失败，请刷新重试。","Tool inventory failed to load; refresh to retry.")}else if(!root.lastError)root.notice=""
                if(root.selected) {
                    const row=(result.extensions || [])[0];if(row)root.selected=row
                    root.details=result.details || {}
                    root.update=result.extensionUpdate && result.extensionUpdate.id===root.selected.id ? result.extensionUpdate : {}
                } else {root.rows=entry.kind==="append" ? root.rows.concat(result.extensions || []) : result.extensions || [];root.total=result.total;root.hasMore=result.hasMore}
                const openId=root.selected ? root.selected.id : root.expandedId
                if(openId && ((result.extensions || []).some(row=>row.id===openId) || root.selected))root.loadTools(openId,false)
            } else if(op==="pi.job") {
                if(value.progress){root.notice=value.progress.message;root.canCancel=value.progress.cancellable}
                const item=(value.jobs || [])[0]
                if(item && (item.status==="done" || item.status==="failed")) {
                    root.job="";root.notice=item.result.error || ""
                    if(item.status==="done")root.status(false)
                }
            }
        }
    }
    Popup {
        id:install;objectName:"piManagerInstaller";parent:Overlay.overlay
        anchors.centerIn:parent;width:Math.min(480,parent.width-32);padding:20
        modal:true;focus:true;closePolicy:Popup.CloseOnEscape
        background:Rectangle {radius:14;color:root.sdk.colors.surface;border.color:root.sdk.colors.line}
        onOpened:{installError.text="";command.forceActiveFocus()}
        ColumnLayout {
            width:parent.width;spacing:14
            Text {text:root.t("安装 Pi 插件","Install a Pi extension");color:root.sdk.colors.ink;font.pixelSize:18*root.sdk.scale}
            Text {Layout.fillWidth:true;text:root.t("粘贴安装命令，或输入 npm、Git、本地来源。","Paste a Pi install command, npm, Git or local source.");wrapMode:Text.Wrap;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
            ThemedInput {
                id: command
                objectName: "piManagerInstallCommand"
                Layout.fillWidth: true
                placeholderText: "pi install npm:package"
                onAccepted: if (installNow.enabled) installNow.clicked()
            }
            ScopePicker {id:scope;objectName:"piManagerInstallScope";Layout.fillWidth:true;model:root.scopeChoices;property bool forced:false;enabled:!forced}
            Text {id:installError;Layout.fillWidth:true;visible:text!=="";textFormat:Text.PlainText;wrapMode:Text.Wrap;color:root.sdk.colors.danger;font.pixelSize:12*root.sdk.scale}
            SmallButton {objectName:"piManagerCatalog";iconName:"external-link";text:root.t("Pi 官方插件目录","Official Pi packages");onClicked:root.openLink("https://pi.dev/packages")}
            RowLayout {
                Layout.fillWidth:true
                Item {Layout.fillWidth:true}
                SmallButton {objectName:"piManagerInstallCancel";text:root.t("取消","Cancel");onClicked:install.close()}
                SmallButton {
                    id:installNow;objectName:"piManagerInstallConfirm";text:root.t("安装","Install");enabled:command.text.trim()!=="" && !root.working
                    onClicked:{try{const args=Commands.parse(command.text,scope.currentIndex===1);delete args.forcedProject;root.request("pi.install",args);install.close()}catch(error){installError.text=error.message}}
                }
            }
        }
        Connections {target:command;function onTextChanged(){try{const args=Commands.parse(command.text,false);scope.forced=args.forcedProject;if(args.forcedProject)scope.currentIndex=1}catch(error){scope.forced=false}}}
    }

    Popup {
        id: mcpDialog
        objectName: "piManagerMcpInstaller"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(650, parent.width - 32)
        height: Math.min(parent.height - 32, mcpContent.implicitHeight + 40)
        modal: true
        focus: true
        padding: 20
        closePolicy: activity==="add" ? Popup.NoAutoClose : Popup.CloseOnEscape
        background: Rectangle {radius:14;color:root.sdk.colors.surface;border.color:root.sdk.colors.line}
        property var preview: null
        property string error: ""
        property bool nameRequired: false
        property string activity: ""
        property string ticket: ""
        property string previewTicket: ""
        readonly property bool submitting: activity !== ""
        readonly property bool canSubmit: !root.mcpInstall.recovery && !submitting
            && mcpInput.text.trim() !== "" && (!nameRequired || mcpName.text.trim() !== "")
        property bool showDetails: false
        property var probes: []
        readonly property bool hasConflict: !!preview && preview.conflicts.length > 0
        onOpened: { mcpScope.currentIndex=0; mcpInput.forceActiveFocus() }
        onClosed: {
            if (ticket && activity!=="add") root.request("pi.mcpCancel",{id:ticket})
            ticket=""
            resetResults()
            nameRequired=false; activity=""; mcpInput.text=""; mcpName.text=""
        }
        function resetResults() {
            if (previewTicket) root.request("pi.mcpCancel",{id:previewTicket})
            previewTicket=""
            preview=null
            probes=[]
            showDetails=false
            error=""
        }
        function check(testing) {
            error=""
            if (testing) probes=[]
            ticket=root.request("pi.mcpCheck",{text:mcpInput.text,project:mcpScope.currentIndex===1,
                    name:mcpName.text,probe:testing}) || ""
            if (ticket)
                activity=testing ? "test" : "prepare"
        }
        function updateProbes(rows) {
            if (!opened) return
            const next=probes.slice()
            for (const row of rows) {
                const index=next.findIndex(current=>current.name===row.name)
                if (index < 0) next.push(row)
                else next[index]=row
            }
            probes=next
        }
        function add() {
            error=""
            ticket=root.request("pi.mcpAdd",{id:preview.id,replace:hasConflict}) || ""
            if (ticket) activity="add"
        }
        function probeText(row) {
            if (row.state==="installing") return root.t("正在准备依赖…", "Preparing dependencies…")
            if (row.state==="connecting") return root.t("连接中", "Connecting")
            if (row.state==="connected") return root.t("已连接 · %1 个工具", "Connected · %1 tools").replace("%1",row.count)
            if (row.state==="needs-auth") return root.t("需要登录", "Sign-in required")+"\n"+row.message
            if (row.state==="disabled") return root.t("已停用", "Disabled")
            const failure=root.t("失败：%1", "Failed: %1").replace("%1",row.detail)
            return row.message===failure ? failure : failure+"\n"+row.message
        }
        function receive(id, operation, reply) {
            const finished=activity
            activity=""
            ticket=""
            if (!opened) return
            if (!reply.ok) {
                error=reply.error || root.t("MCP 管理暂时不可用：%1", "MCP management is not available right now: %1").replace("%1",operation)
                preview=null
                probes=probes.filter(row=>row.state!=="connecting" && row.state!=="installing")
                if (reply.code==="name-required") { nameRequired=true; mcpName.text=reply.suggestion || ""; mcpName.forceActiveFocus() }
                return
            }
            if (operation==="pi.mcpCheck") {
                preview=reply.result
                previewTicket=id
                if (finished==="test") probes=preview.probes || []
                if (finished==="prepare" && preview.id && !hasConflict) add()
                return
            }
            root.mcpDeferred=!!reply.result.deferred
            previewTicket=""
            close()
            root.status(false)
        }
        function previewText() {
            if (!preview) return ""
            const before={}
            for (const row of preview.conflicts || []) before[row.name]=row.before
            const review={mcpServers:preview.configs}
            if (Object.keys(before).length) review.before=before
            return JSON.stringify(review,null,2)
        }
        ScrollView {
            anchors.fill: parent
            contentWidth: availableWidth
            clip: true
            ColumnLayout {
                id: mcpContent
                width: parent.width
                spacing: 12
                Text {text:root.t("添加 MCP 服务器", "Add MCP server");color:root.sdk.colors.ink;font.pixelSize:18*root.sdk.scale}
                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 130*root.sdk.scale
                    contentWidth: availableWidth
                    clip: true
                    TextArea {
                        id:mcpInput;objectName:"piManagerMcpInput";selectByMouse:true;wrapMode:TextEdit.Wrap
                        enabled:!mcpDialog.submitting && !root.mcpInstall.recovery
                        textFormat:TextEdit.PlainText;color:root.sdk.colors.ink
                        placeholderText:root.t("粘贴 MCP 配置（JSON）", "Paste the MCP configuration (JSON)")
                        placeholderTextColor:root.sdk.colors.muted
                        selectionColor:root.sdk.colors.accentBg;selectedTextColor:root.sdk.colors.ink
                        background:Rectangle {radius:8;color:root.sdk.colors.bg;border.color:mcpInput.activeFocus ? root.sdk.colors.accent : root.sdk.colors.line}
                        onTextChanged: { mcpDialog.nameRequired=false; mcpName.text=""; mcpDialog.resetResults() }
                    }
                }
                ThemedInput {id:mcpName;objectName:"piManagerMcpName";Layout.fillWidth:true;visible:mcpDialog.nameRequired;enabled:!mcpDialog.submitting;onTextEdited:mcpDialog.resetResults()}
                ScopePicker {id:mcpScope;objectName:"piManagerMcpScope";Layout.fillWidth:true;model:root.scopeChoices;enabled:!mcpDialog.submitting && !!root.mcpInstall.projectPath && !root.mcpInstall.recovery;onActivated:mcpDialog.resetResults()}
                Text {Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;textFormat:Text.PlainText;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale;text:root.t("将写入：", "Will write to: ")+(mcpDialog.preview ? mcpDialog.preview.path : (mcpScope.currentIndex===1 ? root.mcpInstall.projectPath : root.mcpInstall.globalPath) || "")}
                Text {Layout.fillWidth:true;visible:text!=="";wrapMode:Text.Wrap;textFormat:Text.PlainText;color:root.sdk.colors.danger;font.pixelSize:12*root.sdk.scale;text:root.mcpInstall.recovery ? root.t("恢复模式下不加载 MCP 配置，请先关闭恢复模式", "MCP configuration is not loaded in recovery mode. Turn off recovery mode first") : mcpDialog.error}
                Repeater {
                    model:mcpDialog.preview ? (mcpDialog.preview.conflicts || []).map(row=>row.message).concat(mcpDialog.preview.issues || []) : []
                    Text {required property string modelData;Layout.fillWidth:true;text:modelData;wrapMode:Text.Wrap;textFormat:Text.PlainText;color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale}
                }
                Repeater {
                    model:mcpDialog.probes
                    Text {
                        required property var modelData
                        Layout.fillWidth:true;wrapMode:Text.Wrap;textFormat:Text.PlainText;color:root.sdk.colors.ink;font.pixelSize:12*root.sdk.scale
                        text:modelData.name + " · " + mcpDialog.probeText(modelData)
                    }
                }
                SmallButton {visible:!!mcpDialog.preview;text:root.t("详情", "Details");onClicked:mcpDialog.showDetails=!mcpDialog.showDetails}
                ScrollView {
                    Layout.fillWidth:true;Layout.preferredHeight:160*root.sdk.scale;contentWidth:availableWidth;clip:true
                    visible:!!mcpDialog.preview && mcpDialog.showDetails
                    TextArea {
                        readOnly:true;selectByMouse:true;wrapMode:TextEdit.Wrap;textFormat:TextEdit.PlainText
                        color:root.sdk.colors.ink;text:mcpDialog.previewText()
                        selectionColor:root.sdk.colors.accentBg;selectedTextColor:root.sdk.colors.ink
                        background:Rectangle {radius:8;color:root.sdk.colors.bg;border.color:root.sdk.colors.line}
                    }
                }
                RowLayout {
                    Layout.fillWidth:true
                    BusyIndicator {visible:mcpDialog.submitting;running:visible;implicitWidth:24;implicitHeight:24}
                    Text {
                        visible:mcpDialog.submitting
                        text:mcpDialog.activity==="test" ? root.t("正在测试…", "Testing…")
                            : root.t("正在添加…", "Adding…")
                        color:root.sdk.colors.muted;font.pixelSize:12*root.sdk.scale
                    }
                    Item {Layout.fillWidth:true}
                    SmallButton {objectName:"piManagerMcpCancel";text:root.t("取消", "Cancel");enabled:mcpDialog.activity!=="add";onClicked:mcpDialog.close()}
                    SmallButton {objectName:"piManagerMcpTest";text:root.t("测试", "Test");enabled:mcpDialog.canSubmit;onClicked:mcpDialog.check(true)}
                    SmallButton {
                        objectName:"piManagerMcpConfirm"
                        text:mcpDialog.hasConflict ? root.t("替换并添加", "Replace and add") : root.t("添加", "Add")
                        enabled:mcpDialog.canSubmit
                        onClicked: {
                            if (mcpDialog.preview?.id) mcpDialog.add()
                            else mcpDialog.check(false)
                        }
                    }
                }
            }
        }
    }
}
