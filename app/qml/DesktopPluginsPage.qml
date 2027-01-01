import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
Item {
    id: root
    objectName: "desktopPluginsPage"
    property var manager: backend.desktopPlugins
    property string selectedId: ""
    readonly property bool compactActions: width < Theme.control(335)
    readonly property var allRows: manager.rows
    readonly property var filteredRows: allRows.filter(p => {
        const searchable = [p.name, p.id, p.description, I18n.widgetText(p, p.name), I18n.widgetText(p, p.description)]
        return searchable.join(" ").toLowerCase().includes(search.text.toLowerCase())
    })
    onFilteredRowsChanged: {
        if (!filteredRows.some(p => p.id === selectedId))
            selectedId = filteredRows.length ? filteredRows[0].id : ""
    }
    readonly property var selected: allRows.find(p=>p.id===selectedId) || null
    readonly property var detail: selected && I18n.language ? manager.details(selectedId) : ({})
    function selectPlugin(identifier) {
        if (!filteredRows.some(p => p.id === identifier)) search.clear()
        selectedId = identifier
    }
    function openImport() { picker.open() }
    function openGitImport() { gitImport.open() }
    property bool settingsReloading: false
    Timer {
        id: settingsReloadTimer
        interval: 1
        property string targetId: ""
        property string targetUrl: ""
        onTriggered: {
            if (root.selectedId !== targetId || !root.visible || !root.selected || !root.selected.enabled || (root.detail.settingsUrl || "") !== targetUrl) {
                root.settingsReloading = false
                return
            }
            root.manager.clearQmlCache(root)
            root.settingsReloading = false
        }
    }
    FileDialog {id:picker;objectName:"desktopPluginImportDialog";title:I18n.t("导入 Umeko 插件");nameFilters:["Umeko plugins (*.zip)"];onAccepted:root.manager.importZip(String(selectedFile))}
    FileDialog {id:exportPicker;objectName:"desktopPluginExportDialog";title:I18n.t("导出自定义插件 ZIP");fileMode:FileDialog.SaveFile;defaultSuffix:"zip";nameFilters:["Umeko plugins (*.zip)"];onAccepted:root.manager.exportPlugin(root.selectedId,String(selectedFile))}
    FileDialog {id:sdkPicker;title:I18n.t("导出插件 SDK 和示例");fileMode:FileDialog.SaveFile;defaultSuffix:"zip";nameFilters:["ZIP (*.zip)"];onAccepted:root.manager.exportSdk(String(selectedFile))}
    QtObject {
        id: settingsSdk
        readonly property int bodySize: Theme.settingsBodySize()
        readonly property int metaSize: Theme.settingsMetaSize()
        readonly property Component helpButton: HelpButton {}
        readonly property var colors: ({
            bg: Theme.settingsBg, surface: Theme.settingsSurface, ink: Theme.settingsInk, muted: Theme.settingsMuted, iconMuted: Theme.iconMuted,
            line: Theme.settingsLine, hover: Theme.settingsSelected, accent: Theme.accent, accentBg: Theme.accentBg,
            danger: Theme.danger, tintBlue: Theme.tintBlue, tintSage: Theme.tintSage, tintViolet: Theme.tintViolet,
            dark: Theme.dark
        })
        readonly property bool lineIcons: Theme.lineIcons
        readonly property real scale:Theme.fontScale
        readonly property bool active:root.visible && !!root.selected && root.selected.enabled
        readonly property var config:root.detail.configText ? JSON.parse(root.detail.configText) : ({})
        signal response(string request,var value)
        signal configSaved(string request,var value)
        function t(text){return I18n.t(text)}
        function call(method,args){return root.manager.settingsCall(root.selectedId,method,JSON.stringify(args || {}))}
        function saveConfig(value){return root.manager.saveConfig(root.selectedId,JSON.stringify(value))}
    }
    Connections {
        target:root.manager
        function onResponse(request,value){settingsSdk.response(request,value)}
        function onManaged(request,value){settingsSdk.configSaved(request,value)}
    }
    component Rule: Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: Theme.settingsLine
    }
    component DetailRow: RowLayout {
        Layout.fillWidth: true
        Layout.minimumHeight: Theme.control(54)
        spacing: Theme.space(10)
    }
    component DisclosureRow: AbstractButton {
        id: entry
        property string value: ""
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        implicitHeight: Math.max(Theme.control(54), implicitContentHeight + 12)
        checkable: true
        hoverEnabled: true
        Accessible.description: value
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        contentItem: RowLayout {
            spacing: Theme.space(8)
            Text {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: entry.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
                wrapMode: Text.Wrap
                color: Theme.settingsInk
            }
            Text {
                text: entry.value
                visible: text.length > 0
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsBodySize()
                color: entry.hovered ? Theme.settingsInk : Theme.settingsMuted
            }
            Glyph {
                name: entry.checked ? "chevron-down" : "chevron-right"
                Layout.preferredWidth: Theme.icon(15)
                Layout.preferredHeight: Layout.preferredWidth
                color: entry.hovered ? Theme.settingsInk : Theme.settingsMuted
            }
        }
        background: Rectangle {
            radius: Theme.radius(6)
            color: entry.hovered ? Qt.alpha(Theme.settingsInk, 0.04) : "transparent"
            border.color: entry.visualFocus ? Theme.settingsMark : "transparent"
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.space(16)
        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.space(8)
            Text {
                text: I18n.t("插件")
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsTitleSize()
                font.weight: Font.DemiBold
                color: Theme.settingsInk
            }
            SettingsAction {
                id: listToggle
                objectName: "desktopPluginListToggle"
                glyph: "layout"
                hint: checked ? I18n.t("展开列表") : I18n.t("收起列表")
                Accessible.name: hint
                checkable: true
                quiet: true
            }
            Item { Layout.fillWidth: true }
            HelpButton {
                help: I18n.t("插件包含本机执行的 Python、QML 或可执行文件，请仅导入可信来源的 ZIP 或 Git 仓库。")
            }
            SettingsAction {
                objectName: "importDesktopPluginButton"
                text: root.compactActions ? "" : I18n.t("导入 ZIP")
                glyph: root.compactActions ? "archive" : ""
                hint: root.compactActions ? I18n.t("导入 ZIP") : ""
                Accessible.name: I18n.t("导入 ZIP")
                enabled: !root.manager.busy
                onClicked: root.openImport()
            }
            SettingsAction {
                objectName: "importDesktopPluginGitButton"
                text: root.compactActions ? "" : I18n.t("从 Git 安装…")
                glyph: root.compactActions ? "branch" : ""
                hint: root.compactActions ? I18n.t("从 Git 安装…") : ""
                Accessible.name: I18n.t("从 Git 安装…")
                enabled: !root.manager.busy
                onClicked: root.openGitImport()
            }
            SettingsAction {
                id: more
                objectName: "desktopPluginMore"
                glyph: "more"
                quiet: true
                hint: I18n.t("更多操作")
                Accessible.name: hint
                onClicked: tools.open()
                Popup {
                    id: tools
                    x: more.width - width
                    y: more.height + 4
                    padding: 5
                    focus: true
                    onOpened: icons.forceActiveFocus(Qt.TabFocusReason)
                    background: Rectangle { color: Theme.settingsSurface; border.color: Theme.settingsLine; radius: 9 }
                    contentItem: ColumnLayout {
                        spacing: 2
                        SettingsAction {
                            id: icons
                            objectName: "desktopPluginIconCatalogButton"
                            Layout.fillWidth: true
                            text: I18n.t("内置图标")
                            quiet: true
                            onClicked: { tools.close(); iconCatalog.open() }
                        }
                        SettingsAction {
                            objectName: "exportDesktopPluginSdkButton"
                            Layout.fillWidth: true
                            text: I18n.t("导出 SDK 和示例")
                            quiet: true
                            onClicked: { tools.close(); sdkPicker.open() }
                        }
                    }
                }
            }
        }
        Text {
            id: statusLabel
            visible: !!root.manager.status
            Layout.fillWidth: true
            text: I18n.t(root.manager.status)
            textFormat: Text.PlainText
            color: Theme.settingsMuted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsMetaSize(visible)
            wrapMode: Text.Wrap
            maximumLineCount: 2
            elide: Text.ElideRight
            HoverTip { active: statusHover.hovered && statusLabel.truncated; text: statusLabel.text }
            HoverHandler { id: statusHover }
        }
        SplitView {
            id: split
            objectName: "desktopPluginSplit"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            readonly property int inset: Math.max(6, Math.min(18, Math.round(width * 0.021)))
            handle: Item {
                id: divider
                objectName: "desktopPluginSplitHandle"
                implicitWidth: 11
                readonly property bool highlighted: SplitHandle.hovered || SplitHandle.pressed
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    height: parent.height
                    width: divider.highlighted ? 2 : 1
                    color: divider.highlighted ? Theme.settingsMuted : Theme.settingsLine
                }
                HoverHandler { cursorShape: Qt.SplitHCursor }
            }
            ColumnLayout {
                id: library
                visible: !listToggle.checked
                SplitView.minimumWidth: Math.min(split.width * 0.31, Theme.control(172))
                SplitView.preferredWidth: Math.min(split.width * 0.39, Math.max(split.width * 0.28, Theme.control(218)))
                SplitView.maximumWidth: Math.max(SplitView.minimumWidth, Math.min(split.width * 0.48, split.width - 320))
                spacing: Theme.space(12)
                SettingsField {
                    id: search
                    objectName: "desktopPluginSearch"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.rightMargin: split.inset
                    placeholderText: I18n.t("搜索插件")
                    Accessible.name: I18n.t("搜索已安装插件…")
                    leftPadding: magnifier.width + 18
                    rightPadding: clearSearch.visible ? clearSearch.width + 4 : 8
                    Keys.onDownPressed: list.moveSelection(1)
                    Keys.onUpPressed: list.moveSelection(-1)
                    Keys.onEscapePressed: event => {
                        if (text.length) clear()
                        else event.accepted = false
                    }
                    onAccepted: if (list.count) list.forceActiveFocus(Qt.TabFocusReason)
                    Glyph {
                        id: magnifier
                        x: 10
                        anchors.verticalCenter: parent.verticalCenter
                        name: "search"
                        width: Theme.icon(15)
                        height: width
                        color: Theme.settingsMuted
                    }
                    SettingsAction {
                        id: clearSearch
                        objectName: "clearDesktopPluginSearch"
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        implicitWidth: Theme.control(28)
                        implicitHeight: search.height - 4
                        visible: search.text.length > 0
                        quiet: true
                        glyph: "x"
                        hint: I18n.t("清空搜索")
                        Accessible.name: hint
                        onClicked: { search.clear(); search.forceActiveFocus() }
                    }
                }
                ListView {
                    id: list
                    objectName: "desktopPluginInstalledList"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.fillHeight: true
                    Layout.minimumHeight: 0
                    clip: true
                    spacing: 3
                    model: root.filteredRows
                    boundsBehavior: Flickable.StopAtBounds
                    currentIndex: root.filteredRows.findIndex(p => p.id === root.selectedId)
                    keyNavigationEnabled: false
                    activeFocusOnTab: true
                    Keys.onUpPressed: moveSelection(-1)
                    Keys.onDownPressed: moveSelection(1)
                    function moveSelection(delta) {
                        if (!count) return
                        const next = Math.max(0, Math.min(count - 1, currentIndex + delta))
                        root.selectedId = root.filteredRows[next].id
                        positionViewAtIndex(next, ListView.Contain)
                    }
                    HoverHandler { id: listHover; blocking: false }
                    ScrollBar.vertical: HoverScrollBar { reveal: listHover.hovered || list.moving }
                    delegate: AbstractButton {
                        id: pluginRow
                        required property var modelData
                        readonly property bool selected: root.selectedId === modelData.id
                        readonly property string statusText: I18n.t(modelData.enabled ? "已启用" : "已停用")
                        objectName: "desktopPluginRow_" + modelData.id
                        width: list.width - split.inset
                        height: Theme.control(39)
                        horizontalPadding: 10
                        hoverEnabled: true
                        focusPolicy: Qt.NoFocus
                        text: I18n.widgetText(modelData, modelData.name)
                        Accessible.name: text + " · " + statusText
                        Accessible.selected: selected
                        onClicked: {
                            root.selectedId = modelData.id
                            list.forceActiveFocus(Qt.MouseFocusReason)
                        }
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        HoverTip { active: pluginRow.hovered; text: pluginRow.text + " · " + pluginRow.statusText }
                        background: Rectangle {
                            radius: Theme.radius(7)
                            color: pluginRow.selected ? Theme.settingsSelected
                                 : pluginRow.hovered ? Qt.alpha(Theme.settingsInk, 0.045) : "transparent"
                            border.color: pluginRow.selected && list.visualFocus ? Theme.settingsMark : "transparent"
                        }
                        contentItem: RowLayout {
                            spacing: Theme.space(9)
                            WidgetIcon {
                                objectName: "widgetListIcon_" + pluginRow.modelData.id
                                plugin: pluginRow.modelData
                                color: pluginRow.selected ? Theme.settingsInk : Theme.settingsMuted
                                Layout.preferredWidth: Theme.icon(17)
                                Layout.preferredHeight: Layout.preferredWidth
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: pluginRow.text
                                textFormat: Text.PlainText
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsBodySize()
                                font.weight: pluginRow.selected ? Font.DemiBold : Font.Normal
                                color: pluginRow.selected || pluginRow.modelData.enabled ? Theme.settingsInk : Theme.settingsMuted
                                elide: Text.ElideRight
                            }
                            Text {
                                visible: !pluginRow.modelData.enabled && pluginRow.width >= Theme.control(176)
                                text: I18n.t("已停用")
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsMetaSize()
                                color: Theme.settingsMuted
                            }
                        }
                    }
                }
            }
            ScrollView {
                id: details
                objectName: "desktopPluginDetails"
                SplitView.fillWidth: true
                leftPadding: library.visible ? split.inset : 0
                rightPadding: 10
                clip: true
                contentWidth: availableWidth
                Connections {
                    target: root
                    function onSelectedIdChanged() {
                        readmeToggle.checked = false
                        configToggle.checked = false
                        capabilities.checked = false
                        details.contentItem.contentY = 0
                    }
                }
                ColumnLayout {
                    width: details.availableWidth
                    spacing: 0
                    Text {
                        visible: !root.selected
                        Layout.fillWidth: true
                        Layout.topMargin: Theme.space(40)
                        horizontalAlignment: Text.AlignHCenter
                        text: I18n.t("没有匹配的插件")
                        color: Theme.settingsMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize()
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 0
                        visible: !!root.selected
                        GridLayout {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.topMargin: 3
                            Layout.bottomMargin: Theme.space(18)
                            columns: details.availableWidth < Theme.control(218) ? 1 : detailIcon.visible ? 3 : 2
                            columnSpacing: Theme.space(12)
                            rowSpacing: Theme.space(10)
                            WidgetIcon {
                                id: detailIcon
                                plugin: root.selected || ({})
                                color: Theme.settingsInk
                                Layout.preferredWidth: Theme.icon(30)
                                Layout.preferredHeight: Layout.preferredWidth
                                visible: details.availableWidth > Theme.control(320)
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                spacing: 4
                                SettingsLabel {
                                    id: pluginTitle
                                    text: root.selected ? I18n.widgetText(root.selected, root.selected.name) : ""
                                    font.pixelSize: Theme.settingsBodySize()
                                    font.weight: Font.DemiBold
                                    helpName: "desktopPluginDescriptionHelp"
                                    help: !root.selected ? "" : [
                                        I18n.widgetText(root.selected, root.selected.description || ""),
                                        root.selected.lifecycle === "application" ? I18n.t("启用后随应用启动，跨聊天常驻") : ""
                                    ].filter(Boolean).join("\n\n")
                                }
                                Text {
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    text: root.selected ? [root.selected.builtin ? I18n.t("官方内置") : "",
                                        root.selected.author || root.selected.id, "v" + root.selected.version].filter(Boolean).join("  ·  ") : ""
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    color: Theme.settingsMuted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize()
                                }
                            }
                            RowLayout {
                                Layout.alignment: Qt.AlignRight
                                spacing: Theme.space(12)
                                SettingsAction {
                                    objectName: "openDesktopPluginPageButton"
                                    glyph: "panel-right"
                                    text: details.availableWidth > Theme.control(390) ? I18n.t("打开页面") : ""
                                    hint: text ? "" : I18n.t("打开页面")
                                    Accessible.name: I18n.t("打开页面")
                                    visible: !!root.selected && !!root.selected.hasPage
                                    enabled: !!root.selected && root.selected.enabled && (root.selectedId === "database" ? backend.database.sessionSupported : !!root.selected.sessionEnabled)
                                    onClicked: root.manager.openPage(root.selectedId)
                                }
                                Toggle {
                                    objectName: "desktopPluginGlobalSwitch"
                                    Accessible.name: pluginTitle.text
                                    checked: !!root.selected && !!root.selected.enabled
                                    onToggled: root.manager.setEnabled(root.selectedId, checked)
                                }
                            }
                        }
                        Rule {}
                        DetailRow {
                            SettingsLabel {
                                id: sessionLabel
                                text: I18n.t("在当前会话启用")
                                visible: !!root.selected && root.selected.lifecycle !== "application"
                            }
                            Toggle {
                                objectName: "desktopPluginSessionSwitch"
                                visible: sessionLabel.visible
                                Accessible.name: sessionLabel.text
                                checked: !!root.selected && (root.selectedId === "database" ? !!backend.database.sessionEnabled : !!root.selected.sessionEnabled)
                                enabled: !!root.selected && !!root.selected.enabled && (root.selectedId !== "database" || backend.database.sessionSupported)
                                onToggled: root.selectedId === "database" ? backend.database.setSessionEnabled(checked) : root.manager.setSessionEnabled(root.selectedId, checked)
                            }
                            SettingsLabel {
                                visible: !sessionLabel.visible
                                text: I18n.t(root.selected && root.selected.hasPage ? "应用级插件" : "应用级后台服务")
                            }
                            Text {
                                visible: !sessionLabel.visible
                                text: I18n.t(root.selected && root.selected.running ? "运行中" : root.selected && root.selected.starting ? "正在启动" : "已停止")
                                color: Theme.settingsMuted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsBodySize()
                            }
                        }
                        Rule { visible: developerRow.visible }
                        DetailRow {
                            id: developerRow
                            visible: !!root.selected && !root.selected.builtin
                            SettingsLabel {
                                id: reloadLabel
                                text: I18n.t("开发热重载（监听文件变化）")
                            }
                            Toggle {
                                objectName: "desktopPluginHotReloadSwitch"
                                Accessible.name: reloadLabel.text
                                checked: !!root.selected && !!root.selected.hotReload
                                enabled: !root.manager.busy
                                onToggled: root.manager.setHotReload(root.selectedId, checked)
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            visible: developerRow.visible
                            Layout.bottomMargin: Theme.space(10)
                            SettingsAction {
                                objectName: "reloadDesktopPluginButton"
                                text: details.availableWidth < Theme.control(170) ? "" : I18n.t("重载")
                                glyph: text ? "" : "refresh-cw"
                                hint: text ? "" : I18n.t("重载")
                                Accessible.name: I18n.t("重载")
                                enabled: !root.manager.busy
                                onClicked: root.manager.reloadWidget(root.selectedId)
                            }
                            SettingsAction {
                                objectName: "exportDesktopPluginButton"
                                text: details.availableWidth < Theme.control(170) ? "" : I18n.t("导出 ZIP")
                                glyph: text ? "" : "download"
                                hint: text ? "" : I18n.t("导出 ZIP")
                                Accessible.name: I18n.t("导出 ZIP")
                                enabled: !root.manager.busy
                                onClicked: exportPicker.open()
                            }
                            Item { Layout.fillWidth: true }
                        }
                        Text {
                            objectName: "desktopPluginReloadError"
                            visible: developerRow.visible && !!root.selected.reloadError
                            Layout.fillWidth: true
                            Layout.bottomMargin: Theme.space(10)
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            text: root.selected ? String(root.selected.reloadError || "") : ""
                            textFormat: Text.PlainText
                            color: Theme.danger
                            wrapMode: Text.Wrap
                        }
                        Rule { visible: capabilities.visible }
                        DisclosureRow {
                            id: capabilities
                            objectName: "desktopPluginCapabilities"
                            readonly property var permissions: root.selected && root.selected.permissions || []
                            visible: permissions.length > 0
                            text: I18n.t("声明的能力")
                            value: String(permissions.length)
                        }
                        TextEdit {
                            objectName: "desktopPluginPermissionList"
                            visible: capabilities.visible && capabilities.checked
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.bottomMargin: Theme.space(16)
                            text: capabilities.permissions.join("\n")
                            textFormat: TextEdit.PlainText
                            selectByMouse: true
                            readOnly: true
                            wrapMode: TextEdit.Wrap
                            color: Theme.settingsMuted
                            font.family: "monospace"
                            font.pixelSize: Theme.settingsBodySize(visible)
                        }
                        Rule { objectName: "desktopPluginSettingsDivider" }
                        Loader {
                            id:widgetSettings;objectName:"desktopPluginSettingsLoader";Layout.fillWidth:true
                            active:!root.settingsReloading && root.visible && !!root.selected && root.selected.enabled && !!root.detail.settingsUrl
                            visible:active
                            Layout.minimumWidth: 0
                            Layout.topMargin: Theme.space(14)
                            Layout.bottomMargin: Theme.space(10)
                            Layout.preferredHeight:active && item ? item.implicitHeight : 0
                            onActiveChanged:if(active)setSource(root.detail.settingsUrl,{sdk:settingsSdk})
                            property string settingsUrl:root.detail.settingsUrl || ""
                            property int settingsRev:Number(root.detail.uiRevision || 0)
                            onSettingsUrlChanged:if(active)setSource(settingsUrl,{sdk:settingsSdk})
                            onSettingsRevChanged:if(root.visible && root.selected && !root.selected.builtin && settingsUrl){
                                setSource("")
                                root.settingsReloading = true
                                settingsReloadTimer.targetId = root.selectedId
                                settingsReloadTimer.targetUrl = settingsUrl
                                settingsReloadTimer.restart()
                            }
                            Component.onCompleted:if(active)setSource(settingsUrl,{sdk:settingsSdk})
                        }
                        DisclosureRow {
                            id: readmeToggle
                            objectName: "desktopPluginReadmeHeading"
                            text: I18n.t("功能说明")
                            visible: !!root.detail.readmeText
                        }
                        TextEdit {
                            objectName: "desktopPluginReadme"
                            visible: readmeToggle.checked
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.maximumWidth: Theme.control(780)
                            Layout.bottomMargin: Theme.space(16)
                            selectionColor: Theme.selectionBg
                            selectedTextColor: Theme.selectionText
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize(visible)
                            text: String(root.detail.readmeText || "").replace(/!\[[^\]]*\]\([^)]*\)/g, "[图片]").replace(/<[^>]+>/g, "")
                            textFormat: text.length > 24000 || text.split("\n").length > 400 || text.split("|").length > 256 || text.split("[").length > 256 ? TextEdit.PlainText : TextEdit.MarkdownText
                            readOnly: true
                            selectByMouse: true
                            wrapMode: TextEdit.Wrap
                            color: Theme.settingsInk
                        }
                        Rule { visible: readmeToggle.visible }
                        DisclosureRow {
                            id: configToggle
                            objectName: "desktopPluginConfigToggle"
                            visible: !root.detail.settingsUrl
                            text: I18n.t("插件配置")
                            value: "JSON"
                        }
                        ScrollView {
                            id: editor
                            visible: configToggle.visible && configToggle.checked
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.preferredHeight: Math.min(Theme.control(280), Math.max(Theme.control(120), config.implicitHeight))
                            clip: true
                            TextArea {
                                id: config
                                objectName: "desktopPluginConfig"
                                text: root.detail.configText || "{}"
                                textFormat: TextEdit.PlainText
                                wrapMode: TextEdit.WrapAnywhere
                                selectByMouse: true
                                Accessible.name: configToggle.text
                                padding: 12
                                font.family: "monospace"
                                font.pixelSize: Theme.settingsMetaSize(visible)
                                color: Theme.settingsInk
                                background: Rectangle {
                                    color: Theme.settingsSurface
                                    radius: 8
                                    border.color: config.activeFocus ? Theme.settingsMark : Theme.settingsLine
                                }
                            }
                        }
                        SettingsAction {
                            visible: editor.visible
                            Layout.alignment: Qt.AlignRight
                            Layout.topMargin: Theme.space(10)
                            Layout.bottomMargin: Theme.space(16)
                            objectName: "saveDesktopPluginConfigButton"
                            text: I18n.t("保存配置")
                            enabled: !root.manager.busy
                            onClicked: root.manager.saveConfig(root.selectedId, config.text)
                        }
                        Rule { visible: configToggle.visible }
                        SettingsAction {
                            objectName: "uninstallDesktopPluginButton"
                            Layout.topMargin: Theme.space(16)
                            text: I18n.t("卸载插件")
                            visible: developerRow.visible
                            enabled: !root.manager.busy
                            destructive: true
                            onClicked: uninstall.open()
                        }
                    }
                }
            }
        }
    }
    Popup {
        id:iconCatalog;objectName:"desktopPluginIconCatalog";parent:Overlay.overlay;anchors.centerIn:parent
        width:Math.min(480,parent.width-32);padding:18;modal:true;focus:true
        closePolicy:Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background:Rectangle {color:Theme.settingsSurface;radius:12;border.color:Theme.settingsLine}
        contentItem:ColumnLayout {
            spacing:12
            RowLayout {
                Layout.fillWidth:true
                Text { font.family: Theme.fontFamily;text:I18n.t("内置图标");color:Theme.settingsInk;font.pixelSize: Theme.settingsBodySize(visible);font.weight:Font.DemiBold;Layout.fillWidth:true}
                SettingsAction {text:I18n.t("关闭");quiet:true;onClicked:iconCatalog.close()}
            }
            GridView {
                id:iconGrid;objectName:"desktopPluginIconGrid";Layout.fillWidth:true
                Layout.preferredHeight:Math.min(5*Theme.control(66),Math.max(100,iconCatalog.parent.height-140))
                readonly property int columns:Math.max(2,Math.floor(width/Theme.control(100)))
                cellWidth:width/columns;cellHeight:Theme.control(66);clip:true;model:root.manager.iconCatalog
                ScrollBar.vertical:ScrollBar {policy:ScrollBar.AsNeeded}
                delegate:ItemDelegate {
                    id:iconOption;required property var modelData;width:iconGrid.cellWidth-4;height:iconGrid.cellHeight-4
                    HoverHandler {cursorShape:Qt.PointingHandCursor}
                    background:Rectangle {color:iconOption.hovered?Theme.settingsSelected:"transparent";radius:7}
                    contentItem:Column {
                        spacing:5
                        Glyph {name:iconOption.modelData.glyph;anchors.horizontalCenter:parent.horizontalCenter;width:Theme.icon(22);height:Theme.icon(22);color:Theme.settingsInk}
                        Text { font.family: Theme.fontFamily;anchors.horizontalCenter:parent.horizontalCenter;text:iconOption.modelData.id;color:Theme.settingsInk;font.pixelSize: Theme.settingsBodySize(visible)}
                    }
                    HoverTip {active:iconOption.hovered;text:I18n.t("点击复制图标清单配置")}
                    onClicked:{backend.copy('"icon": "'+modelData.id+'"');backend.toast(I18n.t("已复制图标清单配置"))}
                }
            }
        }
    }
    Popup {
        id:uninstall;parent:Overlay.overlay;anchors.centerIn:parent;width:Math.min(420,parent.width-48);padding:24;modal:true;focus:true
        background:Rectangle {color:Theme.settingsSurface;radius:12;border.color:Theme.settingsLine}
        contentItem:ColumnLayout {spacing:18
            Text { font.family: Theme.fontFamily;Layout.fillWidth:true;wrapMode:Text.Wrap;text:I18n.t("卸载所选插件及其配置？插件创建的会话和工作文件会保留。");color:Theme.settingsInk;font.pixelSize: Theme.settingsBodySize(visible)}
            RowLayout {Item {Layout.fillWidth:true} SettingsAction {text:I18n.t("取消");onClicked:uninstall.close()} SettingsAction {text:I18n.t("卸载插件");destructive:true;onClicked:{root.manager.uninstall(root.selectedId);uninstall.close()}}}
        }
    }
    GitInstallDialog {
        id:gitImport
        objectName:"desktopPluginGitInstallDialog"
        manager:root.manager
        onClosed: { if (token) cancelImport() }
    }
}
