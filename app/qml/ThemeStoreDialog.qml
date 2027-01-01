import QtCore
import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "themeStoreDialog"
    parent: Overlay.overlay
    z: 22
    anchors.centerIn: parent
    width: Math.min(960, parent ? parent.width - 40 : 960)
    height: Math.min(740, parent ? parent.height - 40 : 740)
    padding: Theme.control(22)

    readonly property var marketplace: backend && backend.themeMarketplace ? backend.themeMarketplace : null
    readonly property var marketState: marketplace ? (marketplace.state || ({})) : ({})
    readonly property var repositories: marketState.repositories || []
    readonly property var allItems: marketState.items || []
    readonly property bool loading: !!marketState.loading
    readonly property string storeError: marketState.error || ""
    readonly property string storeStatus: marketState.status || ""
    readonly property string installingKey: marketState.installingKey || ""

    property string modeFilter: "all"       // "all" | "light" | "dark" | "installed"
    property string repoFilter: ""          // "" = all enabled repositories
    property string searchQuery: ""
    property string exportTargetId: ""
    property var filteredItems: []
    property var repoFilterModel: []

    function displayName(item) {
        if (!item) return ""
        return I18n.language === "en" && item.englishName ? item.englishName : (item.name || item.id)
    }

    function repoDisplayName(repo) {
        if (!repo) return ""
        return repo.builtin ? (I18n.language === "en" && repo.englishName ? repo.englishName : I18n.t(repo.name)) : (repo.name || "")
    }

    function rebuildRepoModel() {
        const list = [{ id: "", name: I18n.t("全部来源"), builtin: false, all: true }]
        for (let i = 0; i < repositories.length; i++) {
            const r = repositories[i]
            if (r.enabled) {
                list.push({ id: r.id, name: repoDisplayName(r), builtin: !!r.builtin, transport: r.transport || "builtin" })
            }
        }
        if (JSON.stringify(list) !== JSON.stringify(repoFilterModel)) {
            repoFilterModel = list
        }
        if (repoFilter && !list.some(r => r.id === repoFilter)) {
            repoFilter = ""
        }
    }

    function recompute() {
        rebuildRepoModel()
        const tokens = searchQuery.trim().toLowerCase().split(/\s+/).filter(t => t.length > 0)
        const next = []
        for (let i = 0; i < allItems.length; i++) {
            const item = allItems[i]
            if (repoFilter && item.repoId !== repoFilter) continue
            if (modeFilter === "light" && item.isDark && !item.hasVariants) continue
            if (modeFilter === "dark" && !item.isDark && !item.hasVariants) continue
            if (modeFilter === "installed" && !item.installed) continue
            if (tokens.length > 0) {
                const tok = item.tokens || ({})
                const hay = [
                    item.id, item.name, item.englishName, item.description, item.author,
                    item.repoName, item.base, item.isDark ? "dark 深色" : "light 浅色",
                    tok.surfaceStyle || "", tok.density || "",
                    (item.tags || []).join(" ")
                ].join(" ").toLowerCase()
                let ok = true
                for (let j = 0; j < tokens.length; j++) {
                    if (hay.indexOf(tokens[j]) === -1) { ok = false; break }
                }
                if (!ok) continue
            }
            next.push(item)
        }
        if (JSON.stringify(next) !== JSON.stringify(filteredItems)) {
            const savedY = grid.contentY
            filteredItems = next
            grid.contentY = Math.min(savedY, Math.max(0, grid.contentHeight - grid.height))
        }
    }

    function tokenSummary(tokens) {
        if (!tokens || typeof tokens !== "object") return ""
        const parts = []
        if (tokens.surfaceStyle && tokens.surfaceStyle !== "solid") {
            parts.push(tokens.surfaceStyle === "soft" ? I18n.t("柔和表面") : I18n.t("轻染表面"))
        }
        if (tokens.density && tokens.density !== "standard") {
            parts.push(tokens.density === "compact" ? I18n.t("紧凑") : I18n.t("舒朗"))
        }
        if (tokens.radiusScale && Math.abs(Number(tokens.radiusScale) - 1.0) >= 0.05) {
            parts.push(Number(tokens.radiusScale) > 1.0 ? I18n.t("大圆角") : I18n.t("利落圆角"))
        }
        return parts.join(" · ")
    }

    function startExport(themeId) {
        exportTargetId = themeId
        const cleanId = themeId.startsWith("custom:") ? themeId.slice(7) : themeId
        const folder = String(exportDialog.currentFolder || StandardPaths.writableLocation(StandardPaths.DownloadLocation))
        exportDialog.selectedFile = folder + "/" + encodeURIComponent(cleanId) + ".zip"
        exportDialog.open()
    }

    Connections {
        target: root.marketplace
        function onChanged() { root.recompute() }
    }
    onModeFilterChanged: { recompute(); grid.positionViewAtBeginning() }
    onRepoFilterChanged: { recompute(); grid.positionViewAtBeginning() }
    onSearchQueryChanged: { recompute(); grid.positionViewAtBeginning() }
    onOpened: recompute()

    ThemeRepoManagerDialog { id: repoManager }

    FileDialog {
        id: exportDialog
        objectName: "themeStoreExportDialog"
        title: I18n.t("导出界面皮肤")
        fileMode: FileDialog.SaveFile
        defaultSuffix: "zip"
        currentFolder: StandardPaths.writableLocation(StandardPaths.DownloadLocation)
        nameFilters: [
            I18n.t("Umeko 界面皮肤包 (*.zip)"),
            I18n.t("Umeko 主题 JSON (*.umeko-theme.json *.json)")
        ]
        onAccepted: {
            if (root.marketplace && root.exportTargetId) {
                root.marketplace.exportTheme(root.exportTargetId, selectedFile.toString())
            }
        }
    }

    component StoreFilterChip: Button {
        id: chipControl
        property bool active: false
        hoverEnabled: true
        implicitHeight: Theme.control(32)
        leftPadding: 13
        rightPadding: 13
        font.family: Theme.fontFamily
        font.pixelSize: Theme.settingsMetaSize(visible)
        font.weight: active ? Font.DemiBold : Font.Normal
        Accessible.role: Accessible.RadioButton
        Accessible.name: text
        Accessible.checked: active
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            radius: Math.round(chipControl.implicitHeight / 2)
            color: chipControl.active ? Theme.button
                 : chipControl.hovered ? Theme.hover
                 : Theme.bg
            border.color: chipControl.visualFocus ? Theme.accent : (chipControl.active ? "transparent" : Theme.line)
            border.width: chipControl.visualFocus ? 2 : 1
        }
        contentItem: Text {
            text: chipControl.text
            textFormat: Text.PlainText
            font: chipControl.font
            color: chipControl.active ? Theme.buttonText : Theme.ink
            verticalAlignment: Text.AlignVCenter
            horizontalAlignment: Text.AlignHCenter
        }
    }

    contentItem: ColumnLayout {
        spacing: 12

        // 1. Header: Title + Count + Repository Filter + Manage Repos + Refresh + Close
        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Glyph { name: "layers"; width: Theme.icon(20); height: width; color: Theme.accent }
            Text {
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsTitleSize(visible)
                font.weight: Font.DemiBold
                color: Theme.ink
                text: I18n.t("界面皮肤商店")
            }
            Rectangle {
                radius: 10
                color: Theme.accentBg
                implicitWidth: countText.implicitWidth + 14
                implicitHeight: 22
                Text {
                    id: countText
                    anchors.centerIn: parent
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    font.weight: Font.Medium
                    color: Theme.accent
                    text: root.filteredItems.length + " / " + root.allItems.length
                }
            }

            Item { Layout.fillWidth: true }

            ComboBox {
                id: repoFilterBox
                objectName: "themeStoreRepoFilter"
                Layout.preferredWidth: Math.min(210, root.width * 0.26)
                implicitHeight: 36
                leftPadding: 10
                rightPadding: 28
                model: root.repoFilterModel
                textRole: "name"
                valueRole: "id"
                currentIndex: Math.max(0, root.repoFilterModel.findIndex(r => r.id === root.repoFilter))
                font.family: Theme.fontFamily
                font.pixelSize: Theme.settingsMetaSize(visible)
                onActivated: {
                    root.repoFilter = currentValue || ""
                }
                contentItem: RowLayout {
                    spacing: 6
                    Glyph { name: "branch"; width: Theme.icon(13); height: width; color: Theme.accent }
                    Text {
                        Layout.fillWidth: true
                        text: repoFilterBox.displayText
                        textFormat: Text.PlainText
                        color: Theme.ink
                        font: repoFilterBox.font
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                }
                indicator: Glyph {
                    name: "chevron-down"
                    color: Theme.muted
                    width: Theme.icon(13)
                    height: width
                    x: repoFilterBox.width - width - 10
                    y: (repoFilterBox.height - height) / 2
                }
                background: Rectangle {
                    radius: Theme.controlRadius
                    color: Theme.bg
                    border.color: repoFilterBox.activeFocus ? Theme.accent : Theme.line
                }
                popup: Popup {
                    y: repoFilterBox.height + 4
                    width: repoFilterBox.width
                    padding: 5
                    implicitHeight: Math.min(240, repoFilterList.contentHeight + 10)
                    background: Rectangle {
                        radius: Theme.controlRadius
                        color: Theme.surface
                        border.color: Theme.line
                    }
                    contentItem: ListView {
                        id: repoFilterList
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        implicitHeight: contentHeight
                        model: repoFilterBox.popup.visible ? repoFilterBox.delegateModel : null
                        currentIndex: repoFilterBox.highlightedIndex
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    }
                }
                delegate: ItemDelegate {
                    id: repoOpt
                    required property var modelData
                    required property int index
                    width: repoFilterBox.width - 10
                    highlighted: repoFilterBox.highlightedIndex === index
                    contentItem: Text {
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize(visible)
                        color: Theme.ink
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: repoOpt.modelData.name
                    }
                    background: Rectangle {
                        radius: 5
                        color: repoOpt.highlighted ? Theme.accentBg : "transparent"
                    }
                }
            }

            ActionButton {
                objectName: "manageThemeReposButton"
                glyph: "branch"
                text: I18n.t("皮肤仓库")
                implicitHeight: 36
                hint: I18n.t("管理界面皮肤 Git / HTTPS 仓库来源")
                onClicked: repoManager.open()
            }
            ActionButton {
                objectName: "themeStoreRefresh"
                glyph: "refresh-cw"
                quiet: true
                implicitWidth: 36
                implicitHeight: 36
                enabled: !root.loading
                hint: I18n.t("刷新目录")
                onClicked: if (root.marketplace) root.marketplace.refreshCatalog(root.repoFilter)
            }
            ActionButton {
                objectName: "closeThemeStoreButton"
                glyph: "x"
                quiet: true
                implicitWidth: 36
                implicitHeight: 36
                hint: I18n.t("关闭")
                onClicked: root.close()
            }
        }

        // 2. Mode Filter Chips + Search Box
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            RowLayout {
                spacing: 6
                Repeater {
                    model: [
                        { id: "all", label: I18n.t("全部") },
                        { id: "light", label: I18n.t("浅色") },
                        { id: "dark", label: I18n.t("深色") },
                        { id: "installed", label: I18n.t("已安装") }
                    ]
                    delegate: StoreFilterChip {
                        required property var modelData
                        objectName: "themeFilter_" + modelData.id
                        text: modelData.label
                        active: root.modeFilter === modelData.id
                        onClicked: root.modeFilter = modelData.id
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 36
                radius: Theme.radius(10)
                color: Theme.bg
                border.color: searchField.activeFocus ? Theme.accent : Theme.line
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 12
                    anchors.rightMargin: 8
                    spacing: 8
                    Glyph { name: "search"; width: Theme.icon(15); height: width; color: Theme.muted }
                    TextInput {
                        id: searchField
                        objectName: "themeStoreSearchField"
                        Layout.fillWidth: true
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize(visible)
                        color: Theme.ink
                        selectionColor: Theme.selectionBg
                        selectedTextColor: Theme.selectionText
                        clip: true
                        text: root.searchQuery
                        onTextChanged: root.searchQuery = text
                        Text {
                            anchors.fill: parent
                            verticalAlignment: Text.AlignVCenter
                            visible: searchField.text.length === 0
                            font: searchField.font
                            color: Theme.muted
                            elide: Text.ElideRight
                            text: I18n.t("搜索皮肤名称、作者、标签（如：护眼、紧凑、双色、Slate）…")
                        }
                    }
                    ActionButton {
                        objectName: "themeStoreSearchClear"
                        visible: root.searchQuery.length > 0
                        glyph: "x"
                        quiet: true
                        implicitWidth: 24
                        implicitHeight: 24
                        onClicked: { searchField.text = ""; root.searchQuery = "" }
                    }
                }
            }
        }

        // 3. Status / Error Banner
        Rectangle {
            visible: root.loading || root.storeError.length > 0 || root.storeStatus.length > 0
            Layout.fillWidth: true
            implicitHeight: noticeRow.implicitHeight + 14
            radius: Theme.radius(9)
            color: root.storeError.length > 0 ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.1) : Theme.accentBg
            border.color: root.storeError.length > 0 ? Theme.danger : Theme.line

            RowLayout {
                id: noticeRow
                anchors.fill: parent
                anchors.margins: 7
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                spacing: 8
                ActivitySpinner {
                    running: root.loading || root.installingKey.length > 0
                    visible: running
                    color: Theme.accent
                    implicitWidth: 16
                    implicitHeight: 16
                }
                Text {
                    objectName: "themeStoreNotice"
                    Layout.fillWidth: true
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    color: root.storeError.length > 0 ? Theme.danger : Theme.ink
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    text: root.storeError.length > 0 ? I18n.t(root.storeError)
                        : root.storeStatus.length > 0 ? I18n.t(root.storeStatus)
                        : I18n.t("正在刷新界面皮肤目录…")
                }
            }
        }

        // 4. Visual Preview Card Grid
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            GridView {
                id: grid
                objectName: "themeStoreGrid"
                anchors.fill: parent
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                visible: root.filteredItems.length > 0
                property int cols: width < 580 ? 2 : 3
                cellWidth: Math.floor((width - 10) / cols)
                cellHeight: Math.round(306 + Math.max(0, Theme.fontScale - 1.0) * 140)
                model: root.filteredItems
                ScrollBar.vertical: ScrollBar {}

                delegate: Item {
                    id: cardSlot
                    required property var modelData
                    width: grid.cellWidth
                    height: grid.cellHeight

                    readonly property var pal: modelData.palette || ({})
                    readonly property var toks: modelData.tokens || ({})
                    readonly property real rScale: Number(toks.radiusScale || 1.0)
                    readonly property bool busy: root.installingKey === modelData.key
                    readonly property string tokInfo: root.tokenSummary(toks)

                    Rectangle {
                        id: card
                        objectName: "themeStoreCard_" + cardSlot.modelData.id
                        anchors.fill: parent
                        anchors.margins: 6
                        radius: Theme.cardRadius
                        color: Theme.bg
                        border.color: cardHover.hovered || cardSlot.modelData.active ? Theme.accent : Theme.line
                        border.width: cardSlot.modelData.active ? 1.5 : 1

                        HoverHandler { id: cardHover }

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 8

                            // Mini UI Preview Stage (or Custom Preview Image) + 5-Color Swatch Strip
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 136
                                radius: Math.max(4, Math.round(9 * cardSlot.rScale))
                                color: cardSlot.pal.bg || Theme.bg
                                border.color: cardSlot.pal.line || Theme.line
                                clip: true

                                // Live miniature interface preview built from pure-data tokens
                                Rectangle {
                                    x: 4; y: 4
                                    width: parent.width * 0.24
                                    height: parent.height - 32
                                    radius: Math.max(3, Math.round(6 * cardSlot.rScale))
                                    color: cardSlot.pal.sidebar || Theme.sidebar
                                    opacity: Number(cardSlot.toks.sidebarOpacity || 1.0)
                                    Column {
                                        anchors.fill: parent
                                        anchors.margins: 6
                                        spacing: 5
                                        Rectangle { width: parent.width * 0.8; height: 5; radius: 2; color: cardSlot.pal.accent || Theme.accent }
                                        Rectangle { width: parent.width * 0.65; height: 4; radius: 2; color: cardSlot.pal.muted || Theme.muted; opacity: 0.7 }
                                        Rectangle { width: parent.width * 0.75; height: 4; radius: 2; color: cardSlot.pal.muted || Theme.muted; opacity: 0.45 }
                                    }
                                }
                                Rectangle {
                                    x: parent.width * 0.30; y: 12
                                    width: parent.width * 0.46; height: 22
                                    radius: Math.max(3, Math.round(7 * cardSlot.rScale))
                                    color: cardSlot.pal.userBubble || Theme.userBubble
                                    Rectangle { x: 8; y: 9; width: parent.width * 0.55; height: 4; radius: 2; color: cardSlot.pal.ink || Theme.ink; opacity: 0.85 }
                                }
                                Rectangle {
                                    x: parent.width * 0.30; y: 42
                                    width: parent.width * 0.64; height: 54
                                    radius: Math.max(3, Math.round(8 * cardSlot.rScale))
                                    color: cardSlot.pal.surface || Theme.surface
                                    border.color: cardSlot.pal.line || Theme.line
                                    Rectangle { x: 10; y: 12; width: parent.width * 0.62; height: 5; radius: 2; color: cardSlot.pal.ink || Theme.ink; opacity: 0.85 }
                                    Rectangle { x: 10; y: 23; width: parent.width * 0.44; height: 4; radius: 2; color: cardSlot.pal.muted || Theme.muted; opacity: 0.75 }
                                    Rectangle {
                                        anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 8
                                        width: 34; height: 15
                                        radius: Math.max(3, Math.round(5 * cardSlot.rScale))
                                        color: cardSlot.pal.button || Theme.button
                                        Rectangle { anchors.centerIn: parent; width: 16; height: 3; radius: 1.5; color: cardSlot.pal.buttonText || Theme.buttonText }
                                    }
                                }

                                // Optional Thumbnail Preview Image (from ZIP or Git repo preview/)
                                Image {
                                    id: thumbImg
                                    objectName: "themeStorePreview_" + cardSlot.modelData.id
                                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                                    height: parent.height - 26
                                    visible: source.toString().length > 0 && status === Image.Ready
                                    source: cardSlot.modelData.previewUrl || ""
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true
                                    smooth: true
                                    sourceSize.width: 360
                                    sourceSize.height: 200
                                }

                                // Light / Dark / Dual Mode Badge (top-left)
                                Rectangle {
                                    anchors.left: parent.left; anchors.top: parent.top; anchors.margins: 6
                                    radius: 6
                                    color: cardSlot.modelData.isDark ? "#CC111827" : "#E6FFFFFF"
                                    border.color: cardSlot.modelData.isDark ? "#55FFFFFF" : "#33000000"
                                    implicitWidth: modeBadge.implicitWidth + 10
                                    implicitHeight: modeBadge.implicitHeight + 4
                                    Text {
                                        id: modeBadge
                                        anchors.centerIn: parent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        font.weight: Font.DemiBold
                                        color: cardSlot.modelData.isDark ? "#F8FAFC" : "#111827"
                                        text: cardSlot.modelData.hasVariants ? I18n.t("浅/深双色")
                                            : cardSlot.modelData.isDark ? I18n.t("深色") : I18n.t("浅色")
                                    }
                                }

                                // Status Badge (top-right)
                                Rectangle {
                                    visible: !!cardSlot.modelData.active || !!cardSlot.modelData.updateAvailable || !!cardSlot.modelData.installed
                                    anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 6
                                    radius: 6
                                    color: cardSlot.modelData.updateAvailable ? Theme.button
                                         : cardSlot.modelData.active ? Theme.accent : Theme.surface
                                    border.color: cardSlot.modelData.active || cardSlot.modelData.updateAvailable ? "transparent" : Theme.line
                                    implicitWidth: statusBadge.implicitWidth + 10
                                    implicitHeight: statusBadge.implicitHeight + 4
                                    Text {
                                        id: statusBadge
                                        anchors.centerIn: parent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        font.weight: Font.DemiBold
                                        color: cardSlot.modelData.active || cardSlot.modelData.updateAvailable ? Theme.buttonText : Theme.ink
                                        text: cardSlot.modelData.updateAvailable ? I18n.t("可更新")
                                            : cardSlot.modelData.active ? I18n.t("使用中") : I18n.t("已安装")
                                    }
                                }

                                // 5-Color Swatch Strip along bottom of preview stage
                                Rectangle {
                                    anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                                    height: 26
                                    color: Theme.surface
                                    Rectangle { anchors.top: parent.top; width: parent.width; height: 1; color: Theme.line }
                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 8; anchors.rightMargin: 8
                                        spacing: 5
                                        Repeater {
                                            model: [
                                                cardSlot.pal.bg || "#ffffff",
                                                cardSlot.pal.sidebar || "#f7f9fc",
                                                cardSlot.pal.surface || "#ffffff",
                                                cardSlot.pal.accent || "#2864f0",
                                                cardSlot.pal.ink || "#182238"
                                            ]
                                            delegate: Rectangle {
                                                required property string modelData
                                                width: 14; height: 14; radius: 7
                                                color: modelData
                                                border.color: Theme.line
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        Text {
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.settingsMetaSize(visible)
                                            color: Theme.muted
                                            elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: cardSlot.modelData.repoBuiltin ? I18n.t("官方") : (cardSlot.modelData.repoName || "")
                                        }
                                    }
                                }
                            }

                            // Title + Version
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Text {
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsBodySize(visible)
                                    font.weight: Font.DemiBold
                                    color: Theme.ink
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    text: root.displayName(cardSlot.modelData)
                                }
                                Text {
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.settingsMetaSize(visible)
                                    color: Theme.muted
                                    textFormat: Text.PlainText
                                    text: "v" + (cardSlot.modelData.version || "1.0.0")
                                }
                            }

                            // Author + Token Traits
                            Text {
                                Layout.fillWidth: true
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsMetaSize(visible)
                                color: Theme.muted
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                text: {
                                    const author = cardSlot.modelData.author || ""
                                    const trait = cardSlot.tokInfo
                                    if (author && trait) return author + " · " + trait
                                    return author || trait || (cardSlot.modelData.tags || []).slice(0, 3).join(" · ")
                                }
                            }

                            // Description (2 lines max)
                            Text {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.settingsMetaSize(visible)
                                color: Theme.muted
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                                text: cardSlot.modelData.repoBuiltin ? I18n.t(cardSlot.modelData.description || "") : (cardSlot.modelData.description || "")
                            }

                            // Action Buttons Footer
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                RowLayout {
                                    visible: cardSlot.busy
                                    Layout.fillWidth: true
                                    implicitHeight: Theme.control(30)
                                    spacing: 6
                                    ActivitySpinner {
                                        running: cardSlot.busy
                                        visible: cardSlot.busy
                                        color: Theme.accent
                                        implicitWidth: Theme.icon(16)
                                        implicitHeight: Theme.icon(16)
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.settingsMetaSize(visible)
                                        color: Theme.muted
                                        elide: Text.ElideRight
                                        text: I18n.t("安装中…")
                                    }
                                }

                                ActionButton {
                                    objectName: "themeStoreInstall_" + cardSlot.modelData.id
                                    Layout.fillWidth: true
                                    visible: !cardSlot.modelData.installed && !cardSlot.busy
                                    text: I18n.t("安装并应用")
                                    primary: true
                                    implicitHeight: Theme.control(30)
                                    enabled: !root.installingKey
                                    onClicked: if (root.marketplace) root.marketplace.installTheme(cardSlot.modelData.repoId, cardSlot.modelData.id)
                                }

                                ActionButton {
                                    objectName: "themeStoreUpdate_" + cardSlot.modelData.id
                                    Layout.fillWidth: true
                                    visible: !!cardSlot.modelData.installed && !!cardSlot.modelData.updateAvailable && !cardSlot.busy
                                    text: I18n.t("更新")
                                    primary: true
                                    implicitHeight: Theme.control(30)
                                    enabled: !root.installingKey
                                    onClicked: if (root.marketplace) root.marketplace.installTheme(cardSlot.modelData.repoId, cardSlot.modelData.id)
                                }

                                ActionButton {
                                    objectName: "themeStoreApply_" + cardSlot.modelData.id
                                    Layout.fillWidth: true
                                    visible: !!cardSlot.modelData.installed && !cardSlot.modelData.active && !cardSlot.modelData.updateAvailable && !cardSlot.busy
                                    text: I18n.t("应用")
                                    implicitHeight: Theme.control(30)
                                    onClicked: if (root.marketplace) root.marketplace.applyTheme(cardSlot.modelData.customId)
                                }

                                Rectangle {
                                    visible: !!cardSlot.modelData.active && !cardSlot.modelData.updateAvailable && !cardSlot.busy
                                    Layout.fillWidth: true
                                    radius: Theme.controlRadius
                                    color: Theme.accentBg
                                    implicitHeight: Theme.control(30)
                                    Row {
                                        anchors.centerIn: parent
                                        spacing: 4
                                        Glyph { name: "check"; width: Theme.icon(13); height: width; color: Theme.accent; anchors.verticalCenter: parent.verticalCenter }
                                        Text {
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.settingsMetaSize(visible)
                                            font.weight: Font.Medium
                                            color: Theme.accent
                                            text: I18n.t("当前使用中")
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }
                                }

                                ActionButton {
                                    objectName: "themeStoreExport_" + cardSlot.modelData.id
                                    visible: !!cardSlot.modelData.installed && !cardSlot.busy
                                    glyph: "download"
                                    quiet: true
                                    implicitWidth: Theme.control(30)
                                    implicitHeight: Theme.control(30)
                                    hint: I18n.t("导出皮肤包")
                                    onClicked: root.startExport(cardSlot.modelData.customId)
                                }

                                ActionButton {
                                    objectName: "themeStoreUninstall_" + cardSlot.modelData.id
                                    visible: !!cardSlot.modelData.installed && !cardSlot.busy
                                    glyph: "trash"
                                    quiet: true
                                    destructive: true
                                    implicitWidth: Theme.control(30)
                                    implicitHeight: Theme.control(30)
                                    hint: I18n.t("卸载皮肤")
                                    onClicked: if (root.marketplace) root.marketplace.uninstallTheme(cardSlot.modelData.customId)
                                }
                            }
                        }
                    }
                }
            }

            // Empty State
            ColumnLayout {
                anchors.centerIn: parent
                visible: !root.loading && root.filteredItems.length === 0
                spacing: 10
                width: Math.min(420, parent.width - 40)

                Glyph {
                    Layout.alignment: Qt.AlignHCenter
                    name: "layers"
                    width: Theme.icon(30); height: width
                    color: Theme.muted
                }
                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsBodySize(visible)
                    font.weight: Font.DemiBold
                    color: Theme.ink
                    text: I18n.t("没有找到符合条件的界面皮肤")
                }
                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize(visible)
                    color: Theme.muted
                    text: I18n.t("试试清空搜索词、切换筛选条件，或在「皮肤仓库」中启用更多仓库来源。")
                }
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 8
                    ActionButton {
                        visible: root.searchQuery.length > 0 || root.modeFilter !== "all" || root.repoFilter.length > 0
                        text: I18n.t("重置筛选")
                        onClicked: {
                            searchField.text = ""
                            root.searchQuery = ""
                            root.modeFilter = "all"
                            root.repoFilter = ""
                        }
                    }
                    ActionButton {
                        glyph: "branch"
                        text: I18n.t("管理皮肤仓库")
                        onClicked: repoManager.open()
                    }
                }
            }
        }
    }
}
