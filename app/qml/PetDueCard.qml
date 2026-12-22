import QtQuick
import QtQuick.Layouts

Rectangle {
    required property var host
    id:reminder;objectName:"desktopPetReminderCard";z:4;anchors.horizontalCenter:parent.horizontalCenter
    width:parent.width;height:reminderContents.implicitHeight+20;radius:12
    color:Theme.surface;border.color:Theme.line
    ColumnLayout {
        id:reminderContents;anchors.left:parent.left;anchors.right:parent.right;anchors.top:parent.top;anchors.margins:10;spacing:6
        Text { font.family: Theme.fontFamily;Layout.fillWidth:true;text:host.reminderCard.length===1?I18n.t("提醒到期"):I18n.t("有 {count} 项提醒已到期").replace("{count}",host.reminderCard.length);textFormat:Text.PlainText;wrapMode:Text.Wrap;color:Theme.ink;font.bold:true;font.pixelSize: Theme.font(11, visible)}
        Text { font.family: Theme.fontFamily;objectName:"desktopPetReminderCardTitle";Layout.fillWidth:true;text:host.reminderCard.length?host.reminderCard[0].title:"";textFormat:Text.PlainText;wrapMode:Text.Wrap;maximumLineCount:3;elide:Text.ElideRight;color:Theme.ink;font.pixelSize: Theme.font(11, visible)}
        Text { font.family: Theme.fontFamily;Layout.fillWidth:true;visible:host.reminderCard.length===1;text:host.reminderCard.length?host.localTime(host.reminderCard[0].dueAt):"";textFormat:Text.PlainText;wrapMode:Text.Wrap;color:Theme.muted;font.pixelSize: Theme.font(10, visible)}
        Flow {
            Layout.fillWidth:true;spacing:4
            ReminderButton {objectName:"desktopPetReminderView";text:I18n.t(host.reminderCard.length===1?"查看":"查看待办");font.pixelSize: Theme.font(10, visible);onClicked:host.viewReminderCard()}
        }
    }
    Rectangle {
        objectName:"desktopPetReminderUnreadDot";z:6
        width:10*Theme.fontScale;height:width;radius:width/2;color:Theme.danger
        visible:host.reminderCard.length>0
        x:reminder.width-width-2;y:-3
        border.width:2;border.color:Theme.surface
        TapHandler {onTapped:host.viewReminderCard()}
    }
}
