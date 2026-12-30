import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property int tier: 2
    property string kind: "shell_safety"
    property string commandText: ""
    property string cwdText: ""

    signal decided(bool approved)

    function focusDenyButton() {
        denyBtn.forceActiveFocus()
    }

    readonly property color dotColor: tier >= 2 ? "#EF4444" : "#F59E0B"
    readonly property string shortTitle: {
        if (kind === "brain_escalation") return "Escalate to Brain?"
        if (tier >= 2) return "Run as admin?"
        return "Allow workspace change?"
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Rectangle {
                width: 8
                height: 8
                radius: 4
                color: root.dotColor
            }

            Text {
                Layout.fillWidth: true
                text: root.shortTitle
                color: "#F8FAFC"
                font.pixelSize: 13
                font.bold: true
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 58
            radius: 12
            color: Qt.rgba(0, 0, 0, 0.34)
            border.color: Qt.rgba(1, 1, 1, 0.14)

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 10
                spacing: 3

                Text {
                    Layout.fillWidth: true
                    text: "$ " + root.commandText
                    color: "#F8FAFC"
                    font.family: "JetBrains Mono"
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
                Text {
                    Layout.fillWidth: true
                    text: "in " + root.cwdText
                    color: "#94A3B8"
                    font.family: "JetBrains Mono"
                    font.pixelSize: 11
                    elide: Text.ElideMiddle
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Item { Layout.fillWidth: true }

            Button {
                id: allowBtn
                text: "Allow once"
                onClicked: root.decided(true)
                contentItem: Text {
                    text: allowBtn.text
                    color: "#E2E8F0"
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    implicitWidth: 96
                    implicitHeight: 32
                    radius: 16
                    color: allowBtn.hovered ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.06)
                    border.color: Qt.rgba(1, 1, 1, 0.25)
                    border.width: 1
                }
            }

            Button {
                id: denyBtn
                text: "Deny"
                focus: true
                onClicked: root.decided(false)
                Keys.onReturnPressed: root.decided(false)
                Keys.onEnterPressed: root.decided(false)
                Keys.onEscapePressed: root.decided(false)
                contentItem: Text {
                    text: denyBtn.text
                    color: "#0F172A"
                    font.pixelSize: 12
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    implicitWidth: 82
                    implicitHeight: 32
                    radius: 16
                    color: denyBtn.hovered ? "#FFFFFF" : "#F1F5F9"
                    border.color: denyBtn.activeFocus ? root.dotColor : "#FFFFFF"
                    border.width: denyBtn.activeFocus ? 2 : 1
                }
            }
        }
    }
}
