import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property string markdownText: ""
    property color accent: "#5CE1E6"
    property url logoSource: ""

    signal submitChat(string text)
    signal closeRequested()

    function focusInput() {
        chatInput.forceActiveFocus()
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            LogoBadge {
                logoSource: root.logoSource
                badgeSize: 24
                visible: String(root.logoSource).length > 0
            }

            Item { Layout.fillWidth: true }

            Button {
                id: copyBtn
                onClicked: {
                    copyHelper.text = root.markdownText
                    copyHelper.selectAll()
                    copyHelper.copy()
                }
                contentItem: Text {
                    text: "⧉"
                    color: "#CBD5E1"
                    font.pixelSize: 13
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    implicitWidth: 26
                    implicitHeight: 26
                    radius: 13
                    color: copyBtn.hovered ? Qt.rgba(1, 1, 1, 0.14) : "transparent"
                }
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

        ScrollView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true

            TextEdit {
                width: parent.width
                text: root.markdownText
                textFormat: TextEdit.MarkdownText
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                color: "#F1F5F9"
                font.pixelSize: 13
                selectionColor: "#3B82F6"
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 38
            radius: 19
            color: Qt.rgba(0, 0, 0, 0.28)
            border.color: chatInput.activeFocus ? root.accent : Qt.rgba(1, 1, 1, 0.20)

            TextField {
                id: chatInput
                anchors.fill: parent
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                placeholderText: "Ask..."
                placeholderTextColor: "#94A3B8"
                color: "#F8FAFC"
                font.pixelSize: 13
                background: null
                onAccepted: {
                    if (text.trim().length > 0) {
                        root.submitChat(text)
                        text = ""
                    }
                }
                Keys.onEscapePressed: root.closeRequested()
            }
        }
    }

    TextEdit {
        id: copyHelper
        visible: false
    }
}
