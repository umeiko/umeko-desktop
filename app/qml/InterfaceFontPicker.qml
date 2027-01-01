import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SettingsValuePicker {
    id: control
    signal loadRequested()
    objectName: "interfaceFontFamily"
    plainText: true
    model: backend.availableFonts
    currentIndex: Math.max(0, model.indexOf(UiSettings.fontFamily || "系统默认"))
    displayText: label(currentText)
    Accessible.name: I18n.t("界面字体")
    onActivated: index => {
        if (index >= 0 && index < count && model[index] !== (UiSettings.fontFamily || "系统默认"))
            backend.setFontFamily(model[index])
    }

    // Qt may expose the English family even on a Chinese desktop. Keep the
    // original name for selection and persistence, and search both spellings.
    readonly property var chineseNames: ({
        "PingFang SC": "苹方", "PingFang TC": "苹方繁体", "PingFang HK": "苹方香港",
        "Microsoft YaHei": "微软雅黑", "Microsoft YaHei UI": "微软雅黑 UI",
        "SimHei": "黑体", "SimSun": "宋体", "KaiTi": "楷体", "FangSong": "仿宋",
        "Songti SC": "宋体", "Kaiti SC": "楷体", "Heiti SC": "黑体",
        "Hiragino Sans GB": "冬青黑体", "Yuanti SC": "圆体", "Lantinghei SC": "兰亭黑",
        "STSong": "华文宋体", "STHeiti": "华文黑体", "STKaiti": "华文楷体", "STFangsong": "华文仿宋",
        "Source Han Sans SC": "思源黑体", "Source Han Serif SC": "思源宋体",
        "Noto Sans CJK SC": "思源黑体", "Noto Serif CJK SC": "思源宋体"
    })

    function aliasFor(family) {
        return Object.prototype.hasOwnProperty.call(chineseNames, family) ? chineseNames[family] : ""
    }

    function label(family) {
        if (family === "系统默认") return I18n.t("系统默认")
        const alias = aliasFor(family)
        return I18n.language === "zh" && alias ? alias + "  " + family : family
    }

    function normalized(text) {
        return text.toLowerCase().replace(/\s+/g, "")
    }

    function filterFonts(query) {
        const needle = normalized(query)
        const exact = [], preferred = [], others = []
        for (const family of model) {
            const alias = aliasFor(family)
            if (needle) {
                const name = normalized(family)
                const alternate = normalized(family === "系统默认" ? I18n.t("系统默认") : alias)
                if (name === needle || alternate === needle) exact.push(family)
                else if (name.startsWith(needle) || alternate.startsWith(needle)) preferred.push(family)
                else if (name.includes(needle) || alternate.includes(needle)) others.push(family)
                continue
            }
            // Internal macOS and vertical Windows faces remain searchable.
            if (/^[.@]/.test(family) && family !== currentText) continue
            if (family === "系统默认" || (I18n.language === "zh" && (alias || /[\u4e00-\u9fff]/.test(family))))
                preferred.push(family)
            else
                others.push(family)
        }
        return exact.concat(preferred, others)
    }

    function choose(family) {
        if (!family) return
        menu.close()
        control.activated(model.indexOf(family))
    }

    popup: Popup {
        id: menu
        objectName: "interfaceFontMenu"
        padding: 8
        margins: 10
        focus: true
        width: Math.min(Math.max(control.width, 410), Overlay.overlay.width - 20)
        x: control.width - width
        readonly property bool stacked: width < Theme.control(396)
        readonly property int rowHeight: Theme.control(stacked ? 60 : 42)
        readonly property int headerHeight: padding * 2 + search.implicitHeight + fileButton.implicitHeight + 12
        property real anchorY: 0
        readonly property real below: Overlay.overlay.height - anchorY - control.height - 15
        readonly property bool above: below < headerHeight + 4 * rowHeight && anchorY - 15 > below
        readonly property real room: above ? anchorY - 15 : below
        readonly property int rows: Math.max(1, Math.min(stacked ? 5 : 7, Math.floor((room - headerHeight) / rowHeight)))
        // Keep the search box still when the popup opens upwards and matches shrink.
        y: above ? -height - 5 : control.height + 5
        height: headerHeight + rowHeight * (above ? rows : Math.min(rows, Math.max(2, results.count)))
        onAboutToShow: anchorY = control.mapToItem(Overlay.overlay, 0, 0).y
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        onOpened: {
            search.forceActiveFocus()
            results.currentIndex = Math.max(0, results.model.indexOf(control.currentText))
            results.positionViewAtIndex(results.currentIndex, ListView.Contain)
        }
        onClosed: search.clear()
        background: Item {
            Rectangle { anchors.fill: parent; anchors.margins: -4; anchors.topMargin: -1; anchors.bottomMargin: -7; radius: 15; color: "#050d2142" }
            Rectangle { anchors.fill: parent; anchors.margins: -2; radius: 13; color: "#080d2142" }
            Rectangle { anchors.fill: parent; color: Theme.settingsSurface; border.color: Theme.settingsLine; radius: 11 }
        }

        contentItem: ColumnLayout {
            spacing: 6
            SettingsField {
                id: search
                objectName: "interfaceFontSearch"
                Layout.fillWidth: true
                implicitHeight: Math.max(36, font.pixelSize + 18)
                font.pixelSize: Theme.settingsBodySize(visible)
                placeholderText: I18n.t("搜索字体名称…")
                Accessible.name: placeholderText
                leftPadding: magnifier.width + 19
                rightPadding: suffix.width + 14
                onTextChanged: {
                    results.currentIndex = results.count ? 0 : -1
                    results.positionViewAtBeginning()
                }
                Keys.onPressed: event => {
                    if (inputMethodComposing) return
                    if (event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                        results.currentIndex = Math.min(results.count - 1, Math.max(0,
                            results.currentIndex + (event.key === Qt.Key_Up ? -1 : 1)))
                        event.accepted = true
                    }
                }
                onAccepted: control.choose(results.model[results.currentIndex])
                Glyph {
                    id: magnifier
                    anchors.left: parent.left; anchors.leftMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    name: "search"; width: Theme.icon(15); height: width
                }
                Row {
                    id: suffix
                    anchors.right: parent.right; anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 5
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        color: Theme.settingsMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.settingsMetaSize(visible)
                        text: results.count === 1 ? I18n.t("1 款字体") : I18n.t("%1 款字体").arg(results.count)
                    }
                    ActionButton {
                        objectName: "clearFontSearch"
                        visible: search.text.length > 0
                        anchors.verticalCenter: parent.verticalCenter
                        width: Theme.control(25); height: width
                        quiet: true; glyph: "x"; Accessible.name: I18n.t("清空字体搜索")
                        onClicked: { search.clear(); search.forceActiveFocus() }
                    }
                }
            }

            ListView {
                id: results
                objectName: "interfaceFontResults"
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                highlightMoveDuration: 0
                highlightResizeDuration: 0
                model: menu.visible ? control.filterFonts(search.text) : []
                ScrollBar.vertical: HoverScrollBar {
                    id: scroll
                    objectName: "interfaceFontScrollBar"
                    reveal: true
                    minThumbRatio: 0.10
                }
                Text {
                    visible: results.count === 0
                    anchors.centerIn: parent
                    text: I18n.t("未找到匹配的字体")
                    font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                    color: Theme.settingsMuted
                }
                delegate: ItemDelegate {
                    id: row
                    required property string modelData
                    readonly property bool selected: modelData === control.currentText
                    width: results.width - (scroll.visible ? scroll.width + 3 : 0)
                    height: menu.rowHeight
                    padding: 10
                    hoverEnabled: true
                    highlighted: ListView.isCurrentItem
                    Accessible.name: control.label(modelData)
                    Accessible.selected: selected
                    onClicked: control.choose(modelData)
                    HoverTip { active: row.hovered && familyLabel.truncated; text: familyLabel.text }
                    background: Rectangle {
                        radius: 7
                        color: row.highlighted ? Theme.accentBg : row.hovered ? Theme.settingsSelected : "transparent"
                    }
                    contentItem: RowLayout {
                        spacing: 6
                        GridLayout {
                            Layout.fillWidth: true
                            columns: menu.stacked ? 1 : 2
                            rowSpacing: 2; columnSpacing: 10
                            Text {
                                id: familyLabel
                                Layout.preferredWidth: menu.stacked ? 0 : row.width * 0.46
                                Layout.fillWidth: menu.stacked
                                text: control.label(row.modelData)
                                textFormat: Text.PlainText; elide: Text.ElideRight
                                font.family: Theme.fontFamily; font.pixelSize: Theme.settingsBodySize(visible)
                                color: row.selected ? Theme.accent : Theme.settingsInk
                            }
                            Text {
                                objectName: "interfaceFontSample"
                                Layout.fillWidth: true
                                text: I18n.t("春风入画 Aa 123")
                                font.family: row.modelData === "系统默认" ? backend.systemFontFamily : row.modelData
                                font.pixelSize: Theme.font(17, visible)
                                textFormat: Text.PlainText; elide: Text.ElideRight
                                color: Theme.settingsInk
                            }
                        }
                        Glyph {
                            width: Theme.icon(15); height: width
                            opacity: row.selected ? 1 : 0
                            name: "check-bold"; color: Theme.accent
                        }
                    }
                }
            }
            SettingsAction {
                id: fileButton
                objectName: "loadInterfaceFont"
                Layout.fillWidth: true
                text: I18n.t("从文件加载…")
                onClicked: { menu.close(); control.loadRequested() }
            }
        }
    }
}
