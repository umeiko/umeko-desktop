import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: quiz
    objectName: "studyQuiz"
    required property var study
    required property string artifactId
    property var questions: []
    property var responses: ({})
    property var results: ({})
    property int currentIndex: 0
    property bool finished: false
    property bool asked: false
    property var expanded: []
    readonly property var current: questions[currentIndex] || ({})
    readonly property bool choiceQuestion: current.type === "single" || current.type === "multiple"
    readonly property var selected: choiceQuestion ? (responses[currentIndex] || []) : []
    readonly property string response: choiceQuestion ? "" : (responses[currentIndex] || "")
    readonly property bool graded: results[currentIndex] !== undefined
    readonly property bool correct: graded && results[currentIndex]
    readonly property int correctCount: Object.values(results).filter(value => value).length
    readonly property int missed: graded && choiceQuestion ? current.answers.filter(index => !selected.includes(index)).length : 0
    readonly property int mistakes: graded && choiceQuestion ? selected.filter(index => !current.answers.includes(index)).length : 0
    readonly property color successColor: Theme.dark ? "#82c9a4" : "#24744b"
    spacing: 10

    function tr(zh, en) { return backend.language === "en" ? en : zh }
    function storeResponse(value) {
        const next = Object.assign({}, responses)
        next[currentIndex] = value
        responses = next
    }
    function toggleDetails(index) {
        expanded = expanded.includes(index) ? expanded.filter(value => value !== index) : expanded.concat(index)
    }
    function choose(index) {
        if (graded) { toggleDetails(index); return }
        if (selected.includes(index)) storeResponse(selected.filter(value => value !== index))
        else storeResponse(current.type === "multiple" ? selected.concat(index) : [index])
    }
    function submit() {
        const next = Object.assign({}, results)
        next[currentIndex] = choiceQuestion
                             ? selected.length === current.answers.length && selected.every(index => current.answers.includes(index))
                             : study.matchAnswer(current, response)
        results = next
    }
    function go(index) {
        currentIndex = index
        optionsScroll.contentY = 0
        expanded = []
        asked = false
    }
    function reset() {
        responses = ({}); results = ({}); finished = false; go(0)
    }

    ColumnLayout {
        visible: !quiz.finished
        Layout.fillWidth: true; Layout.leftMargin: 16; Layout.rightMargin: 16; Layout.topMargin: 6
        spacing: 5
        Text {
            objectName: "studyQuizPosition"
            text: quiz.tr("第 " + (quiz.currentIndex + 1) + " / " + quiz.questions.length + " 题",
                          "Question " + (quiz.currentIndex + 1) + " of " + quiz.questions.length)
            font.family: Theme.fontFamily; font.pixelSize: Theme.font(11); color: Theme.muted
        }
        Rectangle {
            Layout.fillWidth: true; Layout.preferredHeight: 3; color: Theme.line; radius: 2
            Rectangle {
                width: parent.width * Math.min(1, (quiz.currentIndex + 1) / Math.max(1, quiz.questions.length))
                height: parent.height; radius: 2; color: Theme.accent
            }
        }
    }
    Flickable {
        id: optionsScroll
        Layout.fillWidth: true; Layout.fillHeight: true
        contentHeight: questionsColumn.implicitHeight + 16
        clip: true; visible: !quiz.finished
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}
        ColumnLayout {
            id: questionsColumn
            width: optionsScroll.width - 32; x: 16; y: 4; spacing: 9
            Text {
                Layout.fillWidth: true
                text: quiz.current.question || ""; textFormat: Text.PlainText; wrapMode: Text.Wrap
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(15); font.weight: Font.DemiBold
            }
            Image {
                visible: source.toString().length > 0
                Layout.fillWidth: true; Layout.preferredHeight: Math.min(200, width * .57)
                source: quiz.current.imageUrl || ""
                asynchronous: true; fillMode: Image.PreserveAspectFit; sourceSize: Qt.size(1000, 600)
            }
            Text {
                visible: quiz.current.type === "multiple"; text: quiz.tr("可多选", "Select all that apply")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(11)
            }
            Repeater {
                model: quiz.current.options || []
                delegate: AbstractButton {
                    id: option
                    required property int index
                    required property string modelData
                    objectName: "studyQuizOption_" + index
                    readonly property bool selected: quiz.selected.includes(index)
                    readonly property bool correct: quiz.graded && quiz.current.answers.includes(index)
                    readonly property bool wrong: quiz.graded && selected && !correct
                    readonly property bool details: quiz.graded && quiz.expanded.includes(index)
                    readonly property color tint: wrong ? Theme.danger : correct ? quiz.successColor : Theme.accent
                    Layout.fillWidth: true; padding: 11
                    implicitHeight: Math.max(Theme.control(44), contentItem.implicitHeight + topPadding + bottomPadding)
                    hoverEnabled: true
                    Accessible.name: modelData
                    Accessible.checked: selected
                    background: Rectangle {
                        radius: 8
                        color: option.correct || option.wrong || option.selected ? Qt.alpha(option.tint, .09) : option.hovered ? Theme.hover : Theme.surface
                        border.color: option.correct || option.wrong || option.selected || option.activeFocus ? Qt.alpha(option.tint, .55) : Theme.line
                    }
                    contentItem: ColumnLayout {
                        spacing: 5
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 9
                            Rectangle {
                                Layout.preferredWidth: Theme.control(22); Layout.preferredHeight: width
                                radius: 5; color: Qt.alpha(option.tint, .09)
                                Glyph {
                                    anchors.centerIn: parent; name: option.wrong ? "x" : "check"
                                    visible: option.correct || option.wrong
                                    color: option.tint; width: Theme.icon(13); height: width
                                }
                                Text {
                                    anchors.centerIn: parent
                                    visible: !option.correct && !option.wrong
                                    text: String.fromCharCode(65 + option.index); color: option.selected ? Theme.accent : Theme.muted
                                    font.family: Theme.fontFamily; font.pixelSize: Theme.font(10); font.weight: Font.DemiBold
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 3
                                Text {
                                    Layout.fillWidth: true; text: option.modelData; textFormat: Text.PlainText; wrapMode: Text.Wrap
                                    color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                                }
                                Text {
                                    visible: quiz.graded && (option.selected || option.correct)
                                    text: option.selected ? quiz.tr("你的选择", "Your choice") : quiz.tr("漏选", "Missed")
                                    color: option.tint; font.family: Theme.fontFamily; font.pixelSize: Theme.font(10)
                                }
                            }
                            Glyph {
                                visible: quiz.graded
                                name: option.details ? "chevron-up" : "chevron-down"
                                Layout.preferredWidth: Theme.icon(14); Layout.preferredHeight: width
                            }
                        }
                        Text {
                            objectName: "studyQuizOptionExplanation_" + option.index
                            visible: option.details; Layout.fillWidth: true; Layout.leftMargin: Theme.control(31)
                            text: (quiz.current.optionExplanations || [])[option.index] || quiz.current.explanation || ""
                            textFormat: Text.PlainText; wrapMode: Text.Wrap
                            color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
                        }
                    }
                    onClicked: quiz.choose(index)
                }
            }
            TextArea {
                id: writtenAnswer
                objectName: "studyQuizWrittenAnswer"
                visible: !quiz.choiceQuestion
                Layout.fillWidth: true; Layout.minimumHeight: Theme.control(70)
                text: quiz.response
                readOnly: quiz.graded
                placeholderText: quiz.tr("输入你的答案", "Enter your answer")
                color: Theme.ink; placeholderTextColor: Theme.muted
                textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap; selectByMouse: true
                font.family: Theme.fontFamily; font.pixelSize: Theme.font(13); padding: 10
                onTextChanged: {
                    if (length > 2000) remove(2000, length)
                    if (visible && activeFocus && !readOnly && text !== quiz.response) quiz.storeResponse(text)
                }
                background: Rectangle { color: Theme.bg; border.color: parent.activeFocus ? Theme.accent : Theme.line; radius: 8 }
            }
            ActionButton {
                objectName: "studyQuizAnalysis"
                visible: quiz.graded
                quiet: true; glyph: quiz.expanded.includes(-1) ? "chevron-up" : "chevron-down"
                text: {
                    if (quiz.correct) return quiz.tr("回答正确 · 查看解析", "Correct · View explanation")
                    if (!quiz.choiceQuestion) return quiz.tr("对照参考答案", "Compare with the reference answer")
                    return quiz.tr("错选 " + quiz.mistakes + " 项 · 漏选 " + quiz.missed + " 项", quiz.mistakes + " incorrect · " + quiz.missed + " missed")
                }
                onClicked: quiz.toggleDetails(-1)
            }
            Text {
                Layout.fillWidth: true; visible: quiz.graded && quiz.expanded.includes(-1)
                text: (quiz.choiceQuestion ? "" : quiz.tr("参考答案：", "Reference answer: ") + quiz.current.answer + "\n\n")
                    + (quiz.current.explanation || "")
                textFormat: Text.PlainText; wrapMode: Text.Wrap
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
        }
    }
    Flow {
        visible: !quiz.finished
        Layout.fillWidth: true; Layout.leftMargin: 16; Layout.rightMargin: 16; Layout.bottomMargin: 12
        layoutDirection: Qt.RightToLeft; spacing: 6
        ActionButton {
            objectName: "studyQuizAdvance"; primary: true
            enabled: quiz.graded || (quiz.choiceQuestion ? quiz.selected.length > 0 : quiz.response.trim().length > 0)
            text: !quiz.graded ? quiz.tr("提交答案", "Submit answer") : quiz.currentIndex + 1 < quiz.questions.length ? quiz.tr("下一题", "Next") : quiz.tr("完成", "Finish")
            onClicked: {
                if (!quiz.graded) quiz.submit()
                else if (quiz.currentIndex + 1 < quiz.questions.length) quiz.go(quiz.currentIndex + 1)
                else quiz.finished = true
            }
        }
        ActionButton {
            objectName: "studyQuizPrevious"; visible: quiz.currentIndex > 0
            text: quiz.tr("上一题", "Previous"); onClicked: quiz.go(quiz.currentIndex - 1)
        }
        ActionButton {
            objectName: "studyQuizExplain"; visible: quiz.graded && !quiz.correct
            enabled: !quiz.asked
            glyph: "chat"; text: quiz.asked ? quiz.tr("已发送", "Sent") : quiz.tr("请主智能体解释", "Ask the main agent")
            onClicked: quiz.asked = quiz.study.explainAnswer(quiz.artifactId, quiz.currentIndex, quiz.selected, quiz.response)
        }
    }
    Item {
        visible: quiz.finished; Layout.fillWidth: true; Layout.fillHeight: true
        Column {
            anchors.centerIn: parent; width: parent.width - 32; spacing: 10
            Text {
                width: parent.width; horizontalAlignment: Text.AlignHCenter
                text: quiz.tr("测验完成", "Quiz complete")
                color: Theme.ink; font.family: Theme.fontFamily; font.pixelSize: Theme.font(17); font.weight: Font.DemiBold
            }
            Text {
                objectName: "studyQuizScore"
                width: parent.width; horizontalAlignment: Text.AlignHCenter
                text: quiz.tr("答对 " + quiz.correctCount + " / " + quiz.questions.length + " 题",
                              quiz.correctCount + " of " + quiz.questions.length + " correct")
                color: Theme.muted; font.family: Theme.fontFamily; font.pixelSize: Theme.font(12)
            }
            ActionButton {
                objectName: "studyQuizReview"; anchors.horizontalCenter: parent.horizontalCenter
                text: quiz.tr("回看答案", "Review answers")
                onClicked: { quiz.finished = false; quiz.go(0) }
            }
            ActionButton {
                objectName: "studyQuizRetry"; anchors.horizontalCenter: parent.horizontalCenter
                glyph: "refresh-cw"; text: quiz.tr("再做一次", "Try again"); onClicked: quiz.reset()
            }
        }
    }
}
