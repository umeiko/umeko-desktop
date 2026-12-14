import QtQuick
import "../../../app/qml" as Umeko

Text {
    property int pixels: 12
    textFormat: Text.PlainText
    font.family: Umeko.Theme.fontFamily
    font.pixelSize: Umeko.Theme.font(pixels)
    color: Umeko.Theme.ink
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
}
