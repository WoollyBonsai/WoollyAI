import QtQuick

/**
 * Three minimal pulsing dots shown in the Working state (low verbosity).
 */
Row {
    id: root
    spacing: 8
    height: 12

    property color dotColor: "#E2E8F0"

    Repeater {
        model: 3
        delegate: Rectangle {
            required property int index
            width: 7
            height: 7
            radius: 3.5
            anchors.verticalCenter: parent.verticalCenter
            color: root.dotColor
            opacity: 0.35

            SequentialAnimation on opacity {
                loops: Animation.Infinite
                PauseAnimation { duration: index * 180 }
                NumberAnimation { from: 0.30; to: 1.0; duration: 420; easing.type: Easing.InOutSine }
                NumberAnimation { from: 1.0; to: 0.30; duration: 420; easing.type: Easing.InOutSine }
                PauseAnimation { duration: Math.max(0, (2 - index) * 180) }
            }
        }
    }
}
