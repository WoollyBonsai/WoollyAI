import QtQuick

Item {
    id: root
    property url logoSource: ""
    property bool pulsing: false
    property bool spinningRing: false
    property color accent: "#5CE1E6"
    property int badgeSize: 34

    width: badgeSize
    height: badgeSize

    Rectangle {
        id: ring
        anchors.centerIn: parent
        width: parent.width + 6
        height: parent.height + 6
        radius: width / 2
        color: "transparent"
        border.width: root.spinningRing ? 2.2 : 1.2
        border.color: root.spinningRing ? root.accent : Qt.rgba(0.36, 0.88, 0.90, 0.35)
        opacity: root.pulsing ? 0.95 : 0.75

        SequentialAnimation on scale {
            running: root.pulsing
            loops: Animation.Infinite
            NumberAnimation { from: 0.94; to: 1.12; duration: 650; easing.type: Easing.InOutSine }
            NumberAnimation { from: 1.12; to: 0.94; duration: 650; easing.type: Easing.InOutSine }
        }
    }

    Rectangle {
        id: spinnerArc
        visible: root.spinningRing
        anchors.centerIn: parent
        width: parent.width + 8
        height: parent.height + 8
        radius: width / 2
        color: "transparent"
        border.width: 2
        border.color: "transparent"
        Rectangle {
            width: 8
            height: 8
            radius: 4
            color: root.accent
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: -2
        }
        RotationAnimator on rotation {
            running: root.spinningRing
            from: 0
            to: 360
            duration: 1200
            loops: Animation.Infinite
        }
    }

    Image {
        anchors.centerIn: parent
        width: root.badgeSize
        height: root.badgeSize
        source: root.logoSource
        fillMode: Image.PreserveAspectFit
        smooth: true
    }
}
