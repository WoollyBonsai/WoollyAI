import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property string errorText: "Command failed"
    property url logoSource: ""

    signal closeRequested()

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: 16
        anchors.rightMargin: 14
        spacing: 10

        LogoBadge {
            logoSource: root.logoSource
            badgeSize: 26
            visible: String(root.logoSource).length > 0
        }

        Text {
            Layout.fillWidth: true
            text: root.errorText
            color: "#FCA5A5"
            font.pixelSize: 13
            font.weight: Font.Medium
            elide: Text.ElideRight
        }

        Button {
            id: closeBtn
            onClicked: root.closeRequested()
            contentItem: Text {
                text: "✕"
                color: "#CBD5E1"
                font.pixelSize: 12
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
            background: Rectangle {
                implicitWidth: 26
                implicitHeight: 26
                radius: 13
                color: closeBtn.hovered ? Qt.rgba(1, 1, 1, 0.14) : "transparent"
            }
        }
    }
}
