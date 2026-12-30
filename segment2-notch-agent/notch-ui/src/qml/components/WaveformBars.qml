import QtQuick

Row {
    id: root
    property var bars: [0.22, 0.38, 0.62, 0.34, 0.85, 0.55, 0.96, 0.42, 0.68, 0.30, 0.52, 0.20]
    property color accent: "#5CE1E6"

    spacing: 5
    height: 30

    Repeater {
        model: 12
        delegate: Rectangle {
            required property int index
            width: 5
            radius: 2.5
            anchors.verticalCenter: parent.verticalCenter
            property real amp: (root.bars && index < root.bars.length) ? root.bars[index] : 0.12
            height: Math.max(6, Math.min(28, amp * 28))
            color: "#F8FAFC"
            opacity: 0.92

            Behavior on height {
                SpringAnimation { spring: 5.5; damping: 0.45 }
            }
        }
    }
}
