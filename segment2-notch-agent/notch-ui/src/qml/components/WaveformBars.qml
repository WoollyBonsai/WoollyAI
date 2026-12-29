import QtQuick

Row {
    id: root
    property var bars: [0.1, 0.2, 0.4, 0.6, 0.5, 0.3, 0.2, 0.4, 0.6, 0.4, 0.2, 0.1]
    property color accent: "#5CE1E6"

    spacing: 4
    height: 28

    Repeater {
        model: 12
        delegate: Rectangle {
            required property int index
            width: 4
            radius: 2
            anchors.verticalCenter: parent.verticalCenter
            property real amp: (root.bars && index < root.bars.length) ? root.bars[index] : 0.08
            height: Math.max(5, Math.min(26, amp * 26))
            color: index % 2 === 0 ? root.accent : "#7B61FF"

            Behavior on height {
                NumberAnimation { duration: 60; easing.type: Easing.OutQuad }
            }
        }
    }
}
