import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: root
    objectName: "studyImageLibrary"
    required property var library
    property string language: "zh"
    readonly property string workspace: library.scope
    spacing: 10
    onWorkspaceChanged: {
        editor?.close()
        search?.clear()
    }

    function tr(zh, en) { return language === "en" ? en : zh }

    readonly property var matches: {
        const words = search.text.trim().toLowerCase().split(/\s+/).filter(Boolean)
        return (library.images || []).filter(row => {
            const searchable = [row.name, row.label, row.caption, ...row.tags, ...row.sources].join(" ").toLowerCase()
            return words.every(word => searchable.includes(word))
        })
    }

    TextField {
        id: search
        objectName: "studyImageSearch"
        Layout.fillWidth: true
        placeholderText: root.tr("搜索图片、说明或标签", "Search images, captions or tags")
        selectByMouse: true
    }

    Label {
        visible: !root.matches.length
        Layout.fillWidth: true
        text: root.library.busy ? root.tr("正在索引图片…", "Indexing images…")
                                : search.text ? root.tr("没有符合条件的图片", "No matching images")
                                              : root.tr("参考资料和产物中的图片会出现在这里", "Images from references and output will appear here")
        color: Theme.muted
        wrapMode: Text.Wrap
        horizontalAlignment: Text.AlignHCenter
        Layout.topMargin: 18
    }

    GridView {
        id: results
        objectName: "studyImageResults"
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        model: root.matches
        cellWidth: width / Math.max(1, Math.floor(width / 144))
        cellHeight: 160
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}

        delegate: Item {
            required property var modelData
            width: results.cellWidth
            height: results.cellHeight

            Button {
                anchors.fill: parent
                anchors.margins: 4
                hoverEnabled: true
                Accessible.name: modelData.label || modelData.caption || modelData.name
                onClicked: editor.edit(modelData)

                contentItem: ColumnLayout {
                    spacing: 5
                    Image {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 72
                        source: modelData.thumbnail
                        sourceSize.width: 300
                        sourceSize.height: 300
                        cache: false
                        asynchronous: true
                        fillMode: Image.PreserveAspectFit
                    }

                    Label {
                        Layout.fillWidth: true
                        text: modelData.label || modelData.caption || modelData.name
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                    }
                }
            }
        }
    }

    Dialog {
        id: editor
        parent: Overlay.overlay
        anchors.centerIn: parent
        objectName: "studyImageEditor"
        modal: true
        width: Math.min(parent.width - 24, 480)
        title: root.tr("图片详情", "Image details")
        property var row: null

        function edit(asset) {
            row = asset
            labelField.text = asset.label
            captionField.text = asset.caption
            tagField.text = asset.tags.join(", ")
            open()
        }

        contentItem: ColumnLayout {
            spacing: 8
            Image {
                Layout.fillWidth: true
                Layout.preferredHeight: 128
                source: editor.row ? editor.row.thumbnail : ""
                fillMode: Image.PreserveAspectFit
                asynchronous: true
            }
            TextField {
                id: labelField
                objectName: "studyImageLabel"
                Layout.fillWidth: true
                placeholderText: root.tr("名称", "Label")
                Accessible.name: placeholderText
                maximumLength: 100
                selectByMouse: true
            }
            TextField {
                id: captionField
                objectName: "studyImageCaption"
                Layout.fillWidth: true
                placeholderText: root.tr("图片说明", "Caption")
                Accessible.name: placeholderText
                maximumLength: 500
                selectByMouse: true
            }
            TextField {
                id: tagField
                objectName: "studyImageTags"
                Layout.fillWidth: true
                placeholderText: root.tr("标签，用逗号分隔", "Tags, separated by commas")
                Accessible.name: placeholderText
                maximumLength: 360
                selectByMouse: true
            }
            Label {
                Layout.fillWidth: true
                text: editor.row ? editor.row.sources.join("\n") : ""
                textFormat: Text.PlainText
                maximumLineCount: 3
                wrapMode: Text.WrapAnywhere
                elide: Text.ElideRight
                color: Theme.muted
            }
        }

        footer: DialogButtonBox {
            Button {
                text: root.tr("移出素材库", "Remove from library")
                onClicked: if (editor.row && root.library.removeImage(editor.row.id)) editor.close()
            }
            Item { Layout.fillWidth: true }
            Button {
                text: root.tr("取消", "Cancel")
                onClicked: editor.close()
            }
            Button {
                objectName: "studySaveImageLabel"
                text: root.tr("保存", "Save")
                highlighted: true
                onClicked: if (editor.row && root.library.labelImage(editor.row.id,
                    captionField.text, labelField.text, tagField.text)) editor.close()
            }
        }

        onClosed: row = null
    }
}
