import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property string markdownText: ""
    property color accent: "#5CE1E6"

    signal submitChat(string text)
    signal closeRequested()

    function focusInput() {
        chatInput.forceActiveFocus()
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "Woolly Local Hand"
                color: root.accent
                font.pixelSize: 12
                font.bold: true
            }
            Item { Layout.fillWidth: true }
            Button {
                text: "Copy"
                onClicked: {
                    copyHelper.text = root.markdownText
                    copyHelper.selectAll()
                    copyHelper.copy()
                }
                contentItem: Text { text: "Copy"; color: "#CBD5E1"; font.pixelSize: 11 }
                background: Rectangle {
                    implicitWidth: 48; implicitHeight: 22; radius: 6
                    color: "#161B26"; border.color: "#293548"
                }
            }
            Button {
                text: "Esc"
                onClicked: root.closeRequested()
                contentItem: Text { text: "Esc"; color: "#94A3B8"; font.pixelSize: 11 }
                background: Rectangle {
                    implicitWidth: 40; implicitHeight: 22; radius: 6
                    color: "#161B26"; border.color: "#293548"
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
                color: "#E2E8F0"
                font.pixelSize: 13
                selectionColor: "#2563EB"
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 36
            radius: 9
            color: "#07090D"
            border.color: chatInput.activeFocus ? root.accent : "#263147"

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 6
                spacing: 6

                TextField {
                    id: chatInput
                    Layout.fillWidth: true
                    placeholderText: "Type silently to Woolly (Enter to send, Esc to close)..."
                    placeholderTextColor: "#64748B"
                    color: "#F8FAFC"
                    font.pixelSize: 12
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
    }

    TextEdit {
        id: copyHelper
        visible: false
    }
}
