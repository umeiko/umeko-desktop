import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: root
    required property var library
    required property string query
    property string category: "all"
    spacing: 18

    readonly property var sections: [
        { id: "memory", title: I18n.t("记忆与检索"), icon: "memory-thought", packages: ["quotemem", "quotemem-embedding"] },
        { id: "documents", title: I18n.t("文档处理"), icon: "file-text", packages: ["quick-ocr", "complex-ocr", "pdf-translate", "data-qa"] },
        { id: "speech", title: I18n.t("语音处理"), icon: "mic", packages: ["speech-irodori", "speech-input", "speech-output", "speech-qwen3", "speech-irodori-service"] },
        { id: "image", title: I18n.t("图像生成"), icon: "image", packages: ["image-q8", "image-bf16"] },
        { id: "presentation", title: I18n.t("演示与视频"), icon: "video", packages: ["html-slides", "presentation-video"] },
        { id: "tools", title: I18n.t("开发与环境"), icon: "terminal", packages: ["computer-use", "html-preview", "remote-engine"] },
        { id: "other", title: I18n.t("其他"), icon: "puzzle", packages: [] }
    ]
    readonly property var descriptions: ({
        "quotemem": I18n.t("在本机保存和召回对话记忆"),
        "quotemem-embedding": I18n.t("使用 Qwen3-Embedding 在本机生成检索向量"),
        "computer-use": I18n.t("在本机聊天中查看和操作桌面应用，首次使用时确认"),
        "quick-ocr": I18n.t("提取图片和截图中的文字"),
        "complex-ocr": I18n.t("识别表格和复杂文档版面"),
        "data-qa": I18n.t("在本机分析表格、参考文档与业务规则并用自然语言问答"),
        "pdf-translate": I18n.t("识别论文版面并翻译 PDF"),
        "speech-irodori-service": I18n.t("进阶：连接已运行的外部 iro serve 服务，或手工导入本机 iro 可执行文件与模型目录"),
        "speech-input": I18n.t("将语音转写为文字"),
        "speech-output": I18n.t("使用本地音色朗读文本"),
        "speech-irodori": I18n.t("推荐本地语音合成：一键下载引擎与中文 / 日文权重，支持参考音色与声音克隆"),
        "speech-qwen3": I18n.t("语音合成、预设音色与声音克隆"),
        "image-q8": I18n.t("使用量化模型在本机生成图片"),
        "image-bf16": I18n.t("使用 BF16 权重在本机生成图片"),
        "html-slides": I18n.t("制作 HTML 演示文稿"),
        "presentation-video": I18n.t("使用 HyperFrames 渲染演示视频"),
        "html-preview": I18n.t("在应用内预览网页和 HTML 文件"),
        "remote-engine": I18n.t("管理不同服务器平台的工作区引擎")
    })

    function sectionFor(id) {
        return sections.find(s => s.packages.includes(id)) || sections[sections.length - 1]
    }
    function select(id) {
        category = id
        results.positionViewAtBeginning()
    }
    readonly property var terms: query.toLowerCase().trim().split(/\s+/).filter(Boolean)
    function speakerMatch(group) {
        if (!terms.length || !group) return null
        for (const asset of group.required.concat(group.extras)) {
            const names = (asset.speakers || []).filter(speaker => {
                const keywords = speaker.join(" ").toLowerCase()
                return terms.some(t => keywords.includes(t))
            }).map(speaker => speaker[backend.language === "en" ? 1 : 2])
            if (names.length) return { id: asset.id, names: names.join(" / ") }
        }
        return null
    }
    function matches(group) {
        if (!terms.length) return true
        const text = [group.id, library.packageNames[group.id], descriptions[group.id], sectionFor(group.id).title]
        if (group.id === "speech-qwen3") text.push("qwen3tts")
        for (const asset of group.required.concat(group.extras))
            text.push(asset.id, ...(asset.names || []), ...(asset.speakers || []))
        const keywords = text.join(" ").toLowerCase()
        return terms.every(term => keywords.includes(term))
    }

    // Keep the category order independent of the native download manifest.
    // An unfamiliar package stays discoverable under Other and All.
    readonly property var catalog: {
        const counts = {}
        const grouped = new Map(sections.map(s => [s.id, []]))
        for (const group of library.packages) {
            const section = sectionFor(group.id)
            counts[section.id] = (counts[section.id] || 0) + 1
            if (matches(group))
                grouped.get(section.id).push({ group, section, hit: speakerMatch(group), ready: group.required.every(library.ready) })
        }
        const all = []
        for (const section of sections) all.push(...grouped.get(section.id))
        const menus = [
            { id: "all", title: I18n.t("全部能力"), icon: "grid", rows: all },
            { id: "ready", title: I18n.t("已就绪"), icon: "check", rows: all.filter(row => row.ready) }
        ]
        const updates = all.filter(row => !!library.upgrades[row.group.id])
        if (updates.length)
            menus.push({ id: "updates", title: I18n.t("有更新"), icon: "download", rows: updates })
        for (const section of sections) {
            if (counts[section.id])
                menus.push({ id: section.id, title: section.title, icon: section.icon, rows: grouped.get(section.id) })
        }
        return menus
    }
    readonly property var selected: catalog.find(menu => menu.id === category) || catalog[0]
    readonly property bool grouped: selected.id === "all" || selected.id === "ready"
    onQueryChanged: results.positionViewAtBeginning()

    ListView {
        id: navigation
        objectName: "localCapabilityCategories"
        Layout.preferredWidth: Math.min(318, Theme.control(187))
        Layout.fillHeight: true
        clip: true
        spacing: 4
        boundsBehavior: Flickable.StopAtBounds
        model: root.catalog
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        delegate: Column {
            required property var modelData
            required property int index
            width: navigation.width - 6
            Item {
                visible: parent.index === 2
                width: parent.width
                height: 17
                Rectangle { anchors.centerIn: parent; width: parent.width - 20; height: 1; color: Theme.line }
            }
            ItemDelegate {
                id: link
                readonly property var menu: parent.modelData
                objectName: "localCapabilityCategory_" + menu.id
                width: parent.width
                height: Theme.control(42)
                leftPadding: 11
                rightPadding: 11
                highlighted: root.selected.id === menu.id
                text: menu.title
                Accessible.name: text + " " + menu.rows.length
                Accessible.selected: highlighted
                onClicked: root.select(menu.id)
                background: Rectangle {
                    radius: 8
                    color: link.highlighted ? Theme.accentBg : link.hovered || link.visualFocus ? Theme.hover : "transparent"
                    border.color: link.visualFocus ? Theme.accent : "transparent"
                }
                contentItem: RowLayout {
                    spacing: 10
                    StyledIcon {
                        objectName: "localCapabilityIcon_" + link.menu.id
                        assetName: link.menu.icon
                        lineStyle: true
                        tint: link.highlighted ? Theme.accent : Theme.iconMuted
                        Layout.preferredWidth: Theme.icon(18)
                        Layout.preferredHeight: width
                    }
                    Text {
                        Layout.fillWidth: true
                        text: link.text
                        wrapMode: Text.WordWrap
                        maximumLineCount: 2
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsBodySize()
                        font.weight: link.highlighted ? Font.DemiBold : Font.Normal
                        elide: Text.ElideRight
                        color: link.highlighted ? Theme.accent : Theme.ink
                    }
                    Text {
                        text: link.menu.rows.length
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize()
                        color: link.highlighted ? Theme.accent : Theme.muted
                    }
                }
            }
        }
    }
    Rectangle { Layout.fillHeight: true; implicitWidth: 1; color: Theme.line }
    ListView {
        id: results
        objectName: "localCapabilityPackages"
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        model: root.selected.rows
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        Text {
            anchors.centerIn: parent
            visible: !results.count && !root.library.manager.busy && !root.library.manager.error
            text: root.selected.id === "ready" && !root.query.trim()
                  ? I18n.t("暂无已就绪的能力") : I18n.t("没有匹配的能力或组件")
            font.family: Theme.fontFamily
            font.pixelSize: Theme.settingsBodySize()
            color: Theme.muted
        }
        delegate: Column {
            id: item
            required property int index
            required property var modelData
            readonly property var group: modelData.group
            readonly property var transfer: root.library.packageTransfer(group)
            width: results.width - 12
            RowLayout {
                visible: item.index === 0 || (root.grouped &&
                    root.selected.rows[item.index - 1]?.section.id !== item.modelData.section.id)
                width: parent.width
                height: Theme.control(32) + (item.index ? 9 : 0)
                spacing: 12
                Text {
                    Layout.leftMargin: 6
                    text: item.modelData.section.title
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.settingsMetaSize()
                    font.weight: Font.DemiBold
                    color: Theme.muted
                }
                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
            }
            ItemDelegate {
                id: entry
                objectName: "localCapabilityPackage_" + item.group.id
                width: parent.width
                height: Theme.control(root.grouped ? 56 : 66)
                horizontalPadding: 10
                text: root.library.packageNames[item.group.id] || item.group.id
                Accessible.name: text
                Accessible.description: status.text
                onClicked: root.library.packageId = item.group.id
                background: Rectangle {
                    radius: 9
                    color: entry.hovered || entry.visualFocus ? Theme.hover : "transparent"
                    border.color: entry.visualFocus ? Theme.accent : "transparent"
                }
                contentItem: RowLayout {
                    spacing: 12
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            Layout.fillWidth: true
                            text: entry.text
                            textFormat: Text.PlainText
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsBodySize()
                            font.weight: Font.DemiBold
                            color: Theme.ink
                            elide: Text.ElideRight
                        }
                        Text {
                            Layout.fillWidth: true
                            text: item.modelData.hit
                                ? I18n.t(item.modelData.hit.id === "irodori-sakiko" ? "参考音色" : "模型音色") + " · " + item.modelData.hit.names
                                : root.descriptions[item.group.id] || item.group.id
                            textFormat: Text.PlainText
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.settingsMetaSize()
                            color: Theme.muted
                            elide: Text.ElideRight
                        }
                    }
                    Text {
                        id: status
                        objectName: "localCapabilityStatus_" + item.group.id
                        text: !item.transfer && !root.library.upgrades[item.group.id] && item.group.required.length
                              && item.group.required.every(asset => asset.state === "missing" && !asset.legacyPaths)
                              ? I18n.t("未安装") : root.library.packageStatus(item.group)
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.settingsMetaSize()
                        color: item.transfer || item.modelData.ready || root.library.upgrades[item.group.id] ? Theme.accent : Theme.muted
                    }
                    Glyph {
                        name: "chevron-right"
                        color: Theme.muted
                        Layout.preferredWidth: Theme.icon(14)
                        Layout.preferredHeight: width
                    }
                }
            }
        }
    }
}
