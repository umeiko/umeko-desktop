import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

PidPopup {
    id: root
    objectName: "skinCatalogDialog"
    parent: Overlay.overlay
    z: 20
    anchors.centerIn: parent
    width: Math.min(940, parent ? parent.width - 40 : 940)
    height: Math.min(720, parent ? parent.height - 40 : 720)
    padding: Theme.control(22)

    readonly property var pet: backend.desktopPlugins.pet
    readonly property var catalogState: pet ? (pet.skinCatalogState || ({})) : ({})
    readonly property var repositories: catalogState.repositories || []
    readonly property string activeRepoId: catalogState.activeRepoId || "official"
    readonly property var activeRepo: catalogState.activeRepo || ({ id: "official", name: "Umeko 官方皮肤仓库", transport: "https-raw", builtin: true })
    readonly property var allPets: catalogState.pets || []
    readonly property var allCharacters: catalogState.mainCharacters || []
    readonly property var categories: catalogState.categories || []
    readonly property var collections: catalogState.collections || []
    readonly property var previews: catalogState.previews || ({})
    readonly property bool loading: !!catalogState.loading
    readonly property string catalogError: catalogState.error || ""
    readonly property string catalogStatus: catalogState.status || ""
    readonly property string catalogProgressText: catalogState.progressText || ""
    readonly property int catalogProgressPercent: Number(catalogState.progressPercent === undefined ? -1 : catalogState.progressPercent)
    readonly property string installingKey: catalogState.installingKey || ""
    readonly property bool importing: !!catalogState.importing

    property string scope: "pet"          // "pet" | "character"
    property string category: ""          // "" = all
    property string collection: ""        // "" = all
    property string skinFormat: "all"     // "all" | "v2" | "v1"
    property string searchQuery: ""
    property var filteredItems: []
    property var visibleCollections: []

    signal importLocalCharacterRequested()

    function openScope(nextScope) {
        scope = (nextScope === "character") ? "character" : "pet"
        category = ""
        collection = ""
        skinFormat = "all"
        searchQuery = ""
        open()
    }

    function formatBytes(bytes) {
        const value = Number(bytes || 0)
        if (value < 1048576) return Math.max(1, Math.round(value / 1024)) + " KB"
        return (value / 1048576).toFixed(1) + " MB"
    }

    function collectionLabel(colId) {
        if (!colId) return ""
        for (let i = 0; i < collections.length; i++) {
            if (collections[i].id === colId) return collections[i].name
        }
        return colId
    }

    function categoryLabel(catId) {
        if (!catId) return I18n.t("全部")
        for (let i = 0; i < categories.length; i++) {
            if (categories[i].id === catId) {
                const c = categories[i]
                return I18n.english && c.englishName ? c.englishName : I18n.t(c.name)
            }
        }
        return I18n.t(catId)
    }

    function previewFor(item) {
        if (!item) return ""
        const scopedKey = (item.kind || scope) + ":" + item.id
        return previews[scopedKey] || previews[item.id] || ""
    }

    function recompute() {
        const source = scope === "character" ? allCharacters : allPets
        // Filter collections to those present in current scope + active category
        const presentCols = {}
        for (let i = 0; i < source.length; i++) {
            const r = source[i]
            if (r.collection && (!category || r.category === category))
                presentCols[r.collection] = true
        }
        const nextCols = []
        for (let i = 0; i < collections.length; i++) {
            const c = collections[i]
            if (presentCols[c.id] && (!category || !c.category || c.category === category))
                nextCols.push(c)
        }
        if (JSON.stringify(nextCols) !== JSON.stringify(visibleCollections)) {
            visibleCollections = nextCols
            if (collection && !nextCols.some(c => c.id === collection))
                collection = ""
        }

        const tokens = searchQuery.trim().toLowerCase().split(/\s+/).filter(t => t.length > 0)
        const next = []
        for (let i = 0; i < source.length; i++) {
            const item = source[i]
            if (category && item.category !== category) continue
            if (collection && item.collection !== collection) continue
            if (scope === "pet" && skinFormat !== "all" && item.skinFormat !== skinFormat) continue
            if (tokens.length > 0) {
                const hay = [
                    item.id, item.name, item.englishName, item.description,
                    item.category, item.collection, collectionLabel(item.collection),
                    item.skinFormat, item.format,
                    (item.skinFormat === "v2" ? "live2d 2.0 骨骼" : "v1 帧动画 gif webp"),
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

    Connections {
        target: root.pet
        function onSkinCatalogChanged() { root.recompute() }
    }
    onCatalogStateChanged: recompute()
    onAllPetsChanged: recompute()
    onAllCharactersChanged: recompute()
    onScopeChanged: { category = ""; collection = ""; recompute(); grid.positionViewAtBeginning() }
    onCategoryChanged: { collection = ""; recompute(); grid.positionViewAtBeginning() }
    onCollectionChanged: { recompute(); grid.positionViewAtBeginning() }
    onSkinFormatChanged: { recompute(); grid.positionViewAtBeginning() }
    onSearchQueryChanged: { recompute(); grid.positionViewAtBeginning() }

    onOpened: {
        recompute()
        if (pet && allPets.length === 0 && allCharacters.length === 0 && !loading) {
            pet.refreshSkinCatalog()
        }
    }

    SkinRepoManagerDialog { id: repoManager }

    component FilterChip: Button {
        id: chipControl
        property bool active: false
        property bool compact: false
        hoverEnabled: true
        implicitHeight: compact ? 28 : 32
        leftPadding: compact ? 11 : 13
        rightPadding: compact ? 11 : 13
        font.family: Theme.fontFamily
        font.pixelSize: Theme.font(compact ? 11 : 12, visible)
        font.weight: active ? Font.DemiBold : Font.Normal
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        background: Rectangle {
            radius: compact ? 14 : 16
            color: chipControl.active ? Theme.button
                 : chipControl.hovered ? Theme.hover
                 : Theme.bg
            border.color: chipControl.active ? "transparent" : Theme.line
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

        // 1. Header: Title + Skin Repository Switcher + Repo Manager + Refresh + Close
        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Glyph { name: "widget-market"; width: Theme.icon(20); height: width; color: Theme.accent }
            Text {
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(18, visible)
                font.weight: Font.DemiBold
                color: Theme.ink
                text: I18n.t("皮肤商店")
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
                    font.pixelSize: Theme.font(11, visible)
                    font.weight: Font.Medium
                    color: Theme.accent
                    text: root.filteredItems.length + " / " + (root.scope === "character" ? root.allCharacters.length : root.allPets.length)
                }
            }

            Item { Layout.fillWidth: true }

            // Switchable Skin Repository Selector
            ComboBox {
                id: repoSelector
                objectName: "skinRepoSelector"
                Layout.preferredWidth: Math.min(230, root.width * 0.28)
                implicitHeight: 36
                leftPadding: 10
                rightPadding: 28
                enabled: !root.importing && !root.catalogState.repoBusy
                model: root.repositories
                textRole: "name"
                valueRole: "id"
                currentIndex: Math.max(0, root.repositories.findIndex(r => r.id === root.activeRepoId))
                font.family: Theme.fontFamily
                font.pixelSize: Theme.font(12, visible)
                onActivated: {
                    if (root.pet && currentValue && currentValue !== root.activeRepoId) {
                        root.pet.selectSkinRepository(currentValue)
                    }
                }
                contentItem: RowLayout {
                    spacing: 6
                    Glyph { name: root.activeRepo.transport === "git" ? "branch" : "globe"; width: Theme.icon(13); height: width; color: Theme.accent }
                    Text {
                        Layout.fillWidth: true
                        text: root.activeRepo.builtin ? I18n.t(root.activeRepo.name) : (root.activeRepo.name || "")
                        textFormat: Text.PlainText
                        color: Theme.ink
                        font: repoSelector.font
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                    }
                }
                indicator: Glyph {
                    name: "chevron-down"
                    color: Theme.muted
                    width: Theme.icon(13)
                    height: width
                    x: repoSelector.width - width - 10
                    y: (repoSelector.height - height) / 2
                }
                background: Rectangle {
                    radius: 8
                    color: Theme.bg
                    border.color: repoSelector.activeFocus ? Theme.accent : Theme.line
                }
                popup: Popup {
                    y: repoSelector.height + 4
                    width: repoSelector.width
                    padding: 5
                    implicitHeight: Math.min(280, repoSelectorList.contentHeight + 10)
                    background: Rectangle {
                        radius: 8
                        color: Theme.surface
                        border.color: Theme.line
                    }
                    contentItem: ListView {
                        id: repoSelectorList
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        implicitHeight: contentHeight
                        model: repoSelector.popup.visible ? repoSelector.delegateModel : null
                        currentIndex: repoSelector.highlightedIndex
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                    }
                }
                delegate: ItemDelegate {
                    id: repoDelegate
                    required property var modelData
                    required property int index
                    width: repoSelector.width - 10
                    highlighted: repoSelector.highlightedIndex === index
                    contentItem: RowLayout {
                        spacing: 6
                        Glyph {
                            name: repoDelegate.modelData.transport === "git" ? "branch" : "globe"
                            width: Theme.icon(13); height: width
                            color: repoDelegate.modelData.id === root.activeRepoId ? Theme.accent : Theme.muted
                        }
                        Text {
                            Layout.fillWidth: true
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.font(12, visible)
                            color: Theme.ink
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            text: repoDelegate.modelData.builtin ? I18n.t(repoDelegate.modelData.name) : repoDelegate.modelData.name
                        }
                    }
                    background: Rectangle {
                        radius: 5
                        color: repoDelegate.highlighted ? Theme.accentBg : "transparent"
                    }
                }
            }

            ActionButton {
                objectName: "manageSkinReposButton"
                glyph: "branch"
                text: I18n.t("皮肤仓库")
                implicitHeight: 36
                hint: I18n.t("添加、切换或移除自定义 / 内网皮肤仓库")
                onClicked: repoManager.open()
            }
            ActionButton {
                objectName: "skinCatalogRefresh"
                glyph: "refresh-cw"
                quiet: true
                implicitWidth: 36
                implicitHeight: 36
                enabled: !root.loading && !root.importing
                hint: I18n.t("刷新目录")
                onClicked: if (root.pet) root.pet.refreshSkinCatalog()
            }
            ActionButton {
                objectName: "closeSkinCatalogButton"
                glyph: "x"
                quiet: true
                implicitWidth: 36
                implicitHeight: 36
                hint: I18n.t("关闭")
                onClicked: root.close()
            }
        }

        // 2. Scope Tabs (Desktop Companion / Main Character) + Keyword Search
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Rectangle {
                radius: 10
                color: Theme.bg
                border.color: Theme.line
                implicitWidth: scopeTabs.implicitWidth + 8
                implicitHeight: 38
                RowLayout {
                    id: scopeTabs
                    anchors.centerIn: parent
                    spacing: 4
                    Button {
                        objectName: "skinScopePet"
                        implicitHeight: 30
                        leftPadding: 14; rightPadding: 14
                        hoverEnabled: true
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        onClicked: root.scope = "pet"
                        background: Rectangle {
                            radius: 7
                            color: root.scope === "pet" ? Theme.button : parent.hovered ? Theme.hover : "transparent"
                        }
                        contentItem: Row {
                            spacing: 6
                            Glyph { name: "smile"; width: Theme.icon(14); height: width; color: root.scope === "pet" ? Theme.buttonText : Theme.muted; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12, visible)
                                font.weight: root.scope === "pet" ? Font.DemiBold : Font.Normal
                                color: root.scope === "pet" ? Theme.buttonText : Theme.ink
                                text: I18n.t("桌面伴侣") + " (" + root.allPets.length + ")"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }
                    Button {
                        objectName: "skinScopeCharacter"
                        implicitHeight: 30
                        leftPadding: 14; rightPadding: 14
                        hoverEnabled: true
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        onClicked: root.scope = "character"
                        background: Rectangle {
                            radius: 7
                            color: root.scope === "character" ? Theme.button : parent.hovered ? Theme.hover : "transparent"
                        }
                        contentItem: Row {
                            spacing: 6
                            Glyph { name: "user"; width: Theme.icon(14); height: width; color: root.scope === "character" ? Theme.buttonText : Theme.muted; anchors.verticalCenter: parent.verticalCenter }
                            Text {
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(12, visible)
                                font.weight: root.scope === "character" ? Font.DemiBold : Font.Normal
                                color: root.scope === "character" ? Theme.buttonText : Theme.ink
                                text: I18n.t("主角色形象") + " (" + root.allCharacters.length + ")"
                                anchors.verticalCenter: parent.verticalCenter
                            }
                        }
                    }
                }
            }

            // Keyword Search Field
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 38
                radius: 10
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
                        objectName: "skinSearchField"
                        Layout.fillWidth: true
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.font(12, visible)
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
                            text: I18n.t("搜索名称、作品、标签（如：耄耋、奶蛙、Live2D、冰菓）…")
                        }
                    }
                    ActionButton {
                        objectName: "skinSearchClear"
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

        // 3. Level-1 Categories + Skin Format Filter (v1 / v2)
        RowLayout {
            Layout.fillWidth: true
            visible: (root.scope === "character" ? root.allCharacters.length : root.allPets.length) > 0
            spacing: 8

            Flow {
                Layout.fillWidth: true
                spacing: 6
                FilterChip {
                    objectName: "skinCategory_"
                    text: I18n.t("全部")
                    active: root.category === ""
                    onClicked: root.category = ""
                }
                Repeater {
                    model: root.categories
                    delegate: FilterChip {
                        required property var modelData
                        objectName: "skinCategory_" + modelData.id
                        text: I18n.english && modelData.englishName ? modelData.englishName : I18n.t(modelData.name)
                        active: root.category === modelData.id
                        onClicked: root.category = modelData.id
                    }
                }
            }

            // Skin Format segmented toggle (v2 Live2D / v1 Frames) for pets
            Rectangle {
                visible: root.scope === "pet"
                radius: 9
                color: Theme.bg
                border.color: Theme.line
                implicitWidth: fmtRow.implicitWidth + 6
                implicitHeight: 32
                RowLayout {
                    id: fmtRow
                    anchors.centerIn: parent
                    spacing: 2
                    Repeater {
                        model: [
                            { id: "all", label: I18n.t("全部格式") },
                            { id: "v2", label: "Live2D v2" },
                            { id: "v1", label: I18n.t("帧动画 v1") }
                        ]
                        delegate: Button {
                            required property var modelData
                            objectName: "skinFormat_" + modelData.id
                            implicitHeight: 26
                            leftPadding: 10; rightPadding: 10
                            hoverEnabled: true
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                            onClicked: root.skinFormat = modelData.id
                            background: Rectangle {
                                radius: 7
                                color: root.skinFormat === modelData.id ? Theme.accentBg : parent.hovered ? Theme.hover : "transparent"
                            }
                            contentItem: Text {
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(11, visible)
                                font.weight: root.skinFormat === modelData.id ? Font.DemiBold : Font.Normal
                                color: root.skinFormat === modelData.id ? Theme.accent : Theme.muted
                                text: modelData.label
                                verticalAlignment: Text.AlignVCenter
                                horizontalAlignment: Text.AlignHCenter
                            }
                        }
                    }
                }
            }
        }

        // 4. Level-2 Fine-grained Collections Bar
        Flow {
            Layout.fillWidth: true
            visible: root.visibleCollections.length > 0
            spacing: 6
            FilterChip {
                objectName: "skinCollection_"
                compact: true
                text: I18n.t("全部合集")
                active: root.collection === ""
                onClicked: root.collection = ""
            }
            Repeater {
                model: root.visibleCollections
                delegate: FilterChip {
                    required property var modelData
                    objectName: "skinCollection_" + modelData.id
                    compact: true
                    text: I18n.english && modelData.englishName ? modelData.englishName : modelData.name
                    active: root.collection === modelData.id
                    onClicked: root.collection = modelData.id
                }
            }
        }

        // 5. Status / Error Banner
        Rectangle {
            visible: root.loading || root.catalogError.length > 0 || root.catalogStatus.length > 0 || root.catalogProgressText.length > 0
            Layout.fillWidth: true
            implicitHeight: noticeRow.implicitHeight + 14
            radius: 9
            color: root.catalogError.length > 0 && root.filteredItems.length === 0 ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.1) : Theme.accentBg
            border.color: root.catalogError.length > 0 && root.filteredItems.length === 0 ? Theme.danger : Theme.line

            RowLayout {
                id: noticeRow
                anchors.fill: parent
                anchors.margins: 7
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                spacing: 8
                BusyIndicator {
                    running: root.loading || root.installingKey.length > 0
                    visible: running
                    implicitWidth: 16
                    implicitHeight: 16
                }
                Text {
                    id: noticeText
                    objectName: "skinCatalogNotice"
                    Layout.fillWidth: true
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    color: root.catalogError.length > 0 && root.filteredItems.length === 0 ? Theme.danger : Theme.ink
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    text: root.catalogProgressText.length > 0 ? I18n.t(root.catalogProgressText)
                        : root.loading ? I18n.t("正在从皮肤仓库同步目录…")
                        : root.catalogStatus.length > 0 ? I18n.t(root.catalogStatus)
                        : I18n.t(root.catalogError)
                }
                ProgressBar {
                    id: catalogProgress
                    objectName: "skinCatalogProgressBar"
                    Layout.fillWidth: true
                    visible: root.catalogProgressText.length > 0 || root.loading
                    from: 0
                    to: 100
                    indeterminate: root.catalogProgressPercent < 0
                    value: root.catalogProgressPercent >= 0 ? root.catalogProgressPercent : 0
                }
                Text {
                    visible: root.catalogProgressPercent >= 0
                    text: root.catalogProgressPercent + "%"
                    color: Theme.muted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(10, visible)
                }
            }
        }

        // 6. Card Grid / Empty State
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            GridView {
                id: grid
                objectName: "skinCatalogGrid"
                anchors.fill: parent
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                visible: root.filteredItems.length > 0
                property int cols: width < 560 ? 2 : 3
                cellWidth: Math.floor((width - 10) / cols)
                cellHeight: 288
                model: root.filteredItems
                ScrollBar.vertical: ScrollBar {}

                delegate: Item {
                    id: cardSlot
                    required property var modelData
                    width: grid.cellWidth
                    height: grid.cellHeight

                    readonly property string itemKey: (modelData.kind || root.scope) + ":" + modelData.id
                    readonly property bool busy: root.installingKey === itemKey
                    readonly property bool isV2: modelData.skinFormat === "v2"
                    readonly property bool isChar: modelData.kind === "character"
                    readonly property string previewUrl: root.previewFor(modelData)

                    Rectangle {
                        id: card
                        objectName: "skinCard_" + cardSlot.modelData.id
                        anchors.fill: parent
                        anchors.margins: 6
                        radius: 12
                        color: Theme.bg
                        border.color: cardHover.hovered || cardSlot.modelData.active ? Theme.accent : Theme.line
                        border.width: cardSlot.modelData.active ? 1.5 : 1

                        HoverHandler { id: cardHover }

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 8

                            // Preview Thumbnail Stage
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 132
                                radius: 9
                                color: Theme.surface
                                border.color: Theme.line
                                clip: true

                                Image {
                                    id: previewImg
                                    objectName: "skinPreview_" + cardSlot.modelData.id
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    asynchronous: true
                                    cache: true
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    mipmap: true
                                    sourceSize.width: 240
                                    sourceSize.height: 240
                                    source: cardSlot.previewUrl
                                    opacity: status === Image.Ready ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 160 } }
                                }

                                // Placeholder while preview is downloading
                                Column {
                                    anchors.centerIn: parent
                                    spacing: 4
                                    visible: previewImg.status !== Image.Ready
                                    Glyph {
                                        name: cardSlot.isChar ? "user" : "image"
                                        width: Theme.icon(24); height: width
                                        color: Theme.muted
                                        anchors.horizontalCenter: parent.horizontalCenter
                                    }
                                    Text {
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(10, visible)
                                        color: Theme.muted
                                        text: cardSlot.previewUrl ? I18n.t("加载预览中…") : I18n.t("获取预览中…")
                                        anchors.horizontalCenter: parent.horizontalCenter
                                    }
                                }

                                // Format badge (top-left)
                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.top: parent.top
                                    anchors.margins: 7
                                    radius: 6
                                    color: cardSlot.isV2 || cardSlot.isChar ? Theme.accent : Theme.bg
                                    border.color: cardSlot.isV2 || cardSlot.isChar ? "transparent" : Theme.line
                                    implicitWidth: fmtBadgeText.implicitWidth + 10
                                    implicitHeight: fmtBadgeText.implicitHeight + 5
                                    Text {
                                        id: fmtBadgeText
                                        objectName: "skinBadge_" + cardSlot.modelData.id
                                        anchors.centerIn: parent
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(10, visible)
                                        font.weight: Font.DemiBold
                                        color: cardSlot.isV2 || cardSlot.isChar ? Theme.buttonText : Theme.muted
                                        text: cardSlot.isChar ? I18n.t("主角色") : (cardSlot.isV2 ? "Live2D v2" : I18n.t("帧动画 v1"))
                                    }
                                }

                                // Collection badge (top-right)
                                Rectangle {
                                    visible: !!(cardSlot.modelData.collection)
                                    anchors.right: parent.right
                                    anchors.top: parent.top
                                    anchors.margins: 7
                                    radius: 6
                                    color: Theme.bg
                                    border.color: Theme.line
                                    opacity: 0.92
                                    implicitWidth: Math.min(colBadgeText.implicitWidth + 10, parent.width * 0.48)
                                    implicitHeight: colBadgeText.implicitHeight + 5
                                    Text {
                                        id: colBadgeText
                                        anchors.centerIn: parent
                                        width: parent.width - 8
                                        horizontalAlignment: Text.AlignHCenter
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.font(10, visible)
                                        color: Theme.muted
                                        elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: root.collectionLabel(cardSlot.modelData.collection)
                                    }
                                }
                            }

                            // Title + English Name
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Text {
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(13, visible)
                                    font.weight: Font.DemiBold
                                    color: Theme.ink
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    text: cardSlot.modelData.name || cardSlot.modelData.id
                                }
                                Text {
                                    visible: !!(cardSlot.modelData.englishName)
                                    Layout.maximumWidth: 110
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(10, visible)
                                    color: Theme.muted
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    text: cardSlot.modelData.englishName || ""
                                }
                            }

                            // Description (2 lines max)
                            Text {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.font(11, visible)
                                color: Theme.muted
                                textFormat: Text.PlainText
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                elide: Text.ElideRight
                                text: cardSlot.modelData.description || ""
                            }

                            // Footer: version/size + install/activate action
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Text {
                                    objectName: "skinMeta_" + cardSlot.modelData.id
                                    Layout.fillWidth: true
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.font(10, visible)
                                    color: Theme.muted
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    text: "v" + (cardSlot.modelData.version || "1.0.0") + " · " + root.formatBytes(cardSlot.modelData.bytes)
                                }

                                BusyIndicator {
                                    running: cardSlot.busy
                                    visible: cardSlot.busy
                                    implicitWidth: 18
                                    implicitHeight: 18
                                }

                                Rectangle {
                                    visible: !!cardSlot.modelData.active && !cardSlot.busy
                                    radius: 7
                                    color: Theme.accentBg
                                    implicitWidth: activeRow.implicitWidth + 12
                                    implicitHeight: 28
                                    Row {
                                        id: activeRow
                                        anchors.centerIn: parent
                                        spacing: 4
                                        Glyph { name: "check"; width: Theme.icon(12); height: width; color: Theme.accent; anchors.verticalCenter: parent.verticalCenter }
                                        Text {
                                            font.family: Theme.fontFamily
                                            font.pixelSize: Theme.font(11, visible)
                                            font.weight: Font.Medium
                                            color: Theme.accent
                                            text: I18n.t("使用中")
                                            anchors.verticalCenter: parent.verticalCenter
                                        }
                                    }
                                }

                                ActionButton {
                                    objectName: "skinActivate_" + cardSlot.modelData.id
                                    visible: !!cardSlot.modelData.installed && !cardSlot.modelData.active && !cardSlot.busy
                                    text: I18n.t("启用")
                                    implicitHeight: 28
                                    onClicked: if (root.pet) root.pet.activateSkin(cardSlot.modelData.kind || root.scope, cardSlot.modelData.id)
                                }

                                ActionButton {
                                    objectName: "skinAction_" + cardSlot.modelData.id
                                    visible: !cardSlot.modelData.installed || cardSlot.busy
                                    text: I18n.t(cardSlot.busy ? "取消" : "安装")
                                    primary: !cardSlot.busy
                                    implicitHeight: 28
                                    enabled: cardSlot.busy || (!cardSlot.modelData.installed && !root.importing)
                                    onClicked: {
                                        if (!root.pet) return
                                        if (cardSlot.busy) root.pet.cancelSkinInstall()
                                        else root.pet.installSkin(cardSlot.modelData.kind || root.scope, cardSlot.modelData.id)
                                    }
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
                width: Math.min(400, parent.width - 40)

                Glyph {
                    Layout.alignment: Qt.AlignHCenter
                    name: root.scope === "character" && root.allCharacters.length === 0 ? "user" : "search"
                    width: Theme.icon(30); height: width
                    color: Theme.muted
                }
                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(14, visible)
                    font.weight: Font.DemiBold
                    color: Theme.ink
                    text: root.scope === "character" && root.allCharacters.length === 0
                        ? I18n.t("当前皮肤仓库暂无社区主角色包")
                        : I18n.t("没有找到符合条件的皮肤")
                }
                Text {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.font(12, visible)
                    color: Theme.muted
                    text: root.scope === "character" && root.allCharacters.length === 0
                        ? I18n.t("你可以在「皮肤仓库」切换包含主角色形象包的自定义/内网仓库，或直接导入本地人设包。")
                        : I18n.t("试试清空搜索关键词，或切换分类与格式筛选。")
                }
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 8
                    ActionButton {
                        visible: root.searchQuery.length > 0 || root.category.length > 0 || root.collection.length > 0 || root.skinFormat !== "all"
                        text: I18n.t("重置筛选")
                        onClicked: {
                            searchField.text = ""
                            root.searchQuery = ""
                            root.category = ""
                            root.collection = ""
                            root.skinFormat = "all"
                        }
                    }
                    ActionButton {
                        visible: root.scope === "character" && root.allCharacters.length === 0
                        glyph: "branch"
                        text: I18n.t("切换皮肤仓库")
                        onClicked: repoManager.open()
                    }
                }
            }
        }
    }
}
