import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property int tier: 2
    property string riskLabel: "TIER 2 — SUDO / PRIVILEGE ESCALATION"
    property string reason: ""
    property string commandText: ""
    property string cwdText: ""
    property string explanation: ""

    signal decided(bool approved)

    function focusDenyButton() {
        denyBtn.forceActiveFocus()
    }

    readonly property color tierColor: tier >= 2 ? "#EF4444" : "#F59E0B"

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Rectangle {
                radius: 6
                color: Qt.rgba(root.tierColor.r, root.tierColor.g, root.tierColor.b, 0.18)
                border.color: root.tierColor
                border.width: 1
                implicitWidth: badgeTxt.implicitWidth + 16
                implicitHeight: 24

                Text {
                    id: badgeTxt
                    anchors.centerIn: parent
                    text: root.riskLabel
                    color: root.tierColor
                    font.pixelSize: 11
                    font.bold: true
                }
            }

            Text {
                Layout.fillWidth: true
                text: root.reason
                color: "#CBD5E1"
                font.pixelSize: 11
                elide: Text.ElideRight
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 62
            radius: 8
            color: "#07090D"
            border.color: "#1F2937"

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 8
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
                    text: "cwd: " + root.cwdText
                    color: "#64748B"
                    font.family: "JetBrains Mono"
                    font.pixelSize: 10
                    elide: Text.ElideMiddle
                }
            }
        }

        Text {
            Layout.fillWidth: true
            text: root.explanation
            color: "#94A3B8"
            font.pixelSize: 11
            wrapMode: Text.WordWrap
            maximumLineCount: 2
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Item { Layout.fillWidth: true }

            Button {
                id: approveBtn
                text: "Approve Once"
                onClicked: root.decided(true)
                contentItem: Text {
                    text: approveBtn.text
                    color: "#F8FAFC"
                    font.pixelSize: 12
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    implicitWidth: 116
                    implicitHeight: 32
                    radius: 8
                    color: approveBtn.hovered ? "#1E293B" : "#111827"
                    border.color: root.tierColor
                    border.width: 1.2
                }
            }

            Button {
                id: denyBtn
                text: "Deny / Cancel (Esc)"
                focus: true
                onClicked: root.decided(false)
                Keys.onReturnPressed: root.decided(false)
                Keys.onEnterPressed: root.decided(false)
                Keys.onEscapePressed: root.decided(false)
                contentItem: Text {
                    text: denyBtn.text
                    color: "#FFFFFF"
                    font.pixelSize: 12
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    implicitWidth: 152
                    implicitHeight: 32
                    radius: 8
                    color: denyBtn.activeFocus ? "#DC2626" : "#991B1B"
                    border.color: "#FCA5A5"
                    border.width: denyBtn.activeFocus ? 2 : 1
                }
            }
        }
    }
}
