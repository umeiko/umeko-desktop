import QtQuick
import QtQuick.Templates as T

T.Switch {
    id: control
    property bool compactIndicator: false
    readonly property real uiScale: SurfaceStyle.uiScale
    // Keep the original pointer target even though the visible track is slimmer.
    implicitWidth: Math.max(implicitBackgroundWidth + leftInset + rightInset,
                            implicitContentWidth + leftPadding + rightPadding,
                            (compactIndicator ? implicitIndicatorWidth : 44 * uiScale + spacing) + leftPadding + rightPadding)
    implicitHeight: Math.max(32 * uiScale, implicitBackgroundHeight + topInset + bottomInset,
                             implicitContentHeight + topPadding + bottomPadding,
                             implicitIndicatorHeight + topPadding + bottomPadding)
    padding: 4 * uiScale
    spacing: 10 * uiScale
    palette.windowText: SurfaceStyle.colors.ink
    hoverEnabled: true
    opacity: enabled ? 1 : 0.46
    HoverHandler { cursorShape: control.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }

    indicator: Rectangle {
        id: track
        objectName: "umekoSoftSwitchIndicator"
        implicitWidth: Math.round((control.compactIndicator ? 32 : 40) * control.uiScale)
        implicitHeight: Math.round((control.compactIndicator ? 18 : 22) * control.uiScale)
        x: control.text ? (control.mirrored ? control.width - width - control.rightPadding : control.leftPadding)
                        : control.leftPadding + (control.availableWidth - width) / 2
        y: control.topPadding + (control.availableHeight - height) / 2
        radius: height / 2
        antialiasing: true
        readonly property real inset: Math.round(2 * control.uiScale)
        readonly property color fill: control.checked ? SurfaceStyle.accent : SurfaceStyle.track
        color: control.down ? Qt.tint(fill, SurfaceStyle.pressTint)
             : control.hovered ? Qt.tint(fill, SurfaceStyle.hoverTint) : fill
        Behavior on color { ColorAnimation { duration: 110 } }
        border.color: Qt.alpha(SurfaceStyle.colors.ink, control.checked ? 0.09 : 0.18)

        // Keep the shading static while the solid, antialiased track changes color.
        Rectangle {
            anchors.fill: parent
            anchors.margins: 1
            radius: height / 2
            gradient: Gradient {
                GradientStop { position: 0; color: "#1c000000" }
                GradientStop { position: 0.38; color: "transparent" }
                GradientStop { position: 1; color: "#1affffff" }
            }
        }

        Rectangle {
            anchors.fill: parent
            anchors.margins: -3
            visible: control.visualFocus
            radius: height / 2
            color: "transparent"
            border.width: 2
            border.color: Qt.alpha(SurfaceStyle.accent, 0.75)
        }

        Rectangle {
            objectName: "umekoSwitchOnMark"
            visible: control.checked
            width: Math.round((control.compactIndicator ? 5 : 6) * control.uiScale)
            height: width
            radius: width / 2
            antialiasing: true
            anchors.verticalCenter: parent.verticalCenter
            x: track.width * (control.mirrored ? 0.75 : 0.25) - width / 2
            color: Qt.tint(SurfaceStyle.accent, Qt.alpha(SurfaceStyle.accentMark, 0.42))
            border.color: Qt.alpha(SurfaceStyle.accentMark, 0.92)
        }

        Rectangle {
            id: thumb
            objectName: "umekoSoftSwitchThumb"
            height: track.height - 2 * track.inset
            width: height + (control.down ? 2 * control.uiScale : 0)
            y: track.inset
            // Native Switch owns pointer tracking, keyboard input and RTL direction.
            x: track.inset + control.visualPosition * (track.width - width - 2 * track.inset)
            radius: height / 2
            antialiasing: true
            color: control.checked ? SurfaceStyle.accentMark : "#ffffff"
            Behavior on x {
                enabled: !control.down
                NumberAnimation { duration: 135; easing.type: Easing.OutCubic }
            }
            Rectangle {
                z: -1
                visible: control.enabled
                x: -1; y: 0
                width: parent.width + 2
                height: parent.height + 2
                radius: height / 2
                color: control.down ? "#16000000" : "#24000000"
            }
            Rectangle {
                anchors.fill: parent
                radius: height / 2
                gradient: Gradient {
                    GradientStop { position: 0; color: "#26ffffff" }
                    GradientStop { position: 0.35; color: "transparent" }
                    GradientStop { position: 1; color: control.down ? "#22000000" : "#13000000" }
                }
            }
        }
    }

    contentItem: Text {
        text: control.text
        font: control.font
        color: control.palette.windowText
        verticalAlignment: Text.AlignVCenter
        leftPadding: control.text && !control.mirrored ? control.indicator.width + control.spacing : 0
        rightPadding: control.text && control.mirrored ? control.indicator.width + control.spacing : 0
    }
}
