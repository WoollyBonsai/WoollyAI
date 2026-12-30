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
        anchors.fill: parent
        radius: width / 2
        color: Qt.rgba(1, 1, 1, 0.08)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.22)

        SequentialAnimation on scale {
            running: root.pulsing
            loops: Animation.Infinite
            NumberAnimation { from: 0.94; to: 1.08; duration: 650; easing.type: Easing.InOutSine }
            NumberAnimation { from: 1.08; to: 0.94; duration: 650; easing.type: Easing.InOutSine }
        }
    }

    Canvas {
        id: arcCanvas
        visible: root.spinningRing
        anchors.centerIn: parent
        width: root.badgeSize + 8
        height: root.badgeSize + 8
        onPaint: {
            var ctx = getContext("2d")
            ctx.reset()
            ctx.strokeStyle = root.accent
            ctx.lineWidth = 2.2
            ctx.lineCap = "round"
            ctx.beginPath()
            ctx.arc(width / 2, height / 2, (width / 2) - 2, -Math.PI * 0.45, Math.PI * 0.25)
            ctx.stroke()
        }
        onVisibleChanged: if (visible) requestPaint()
        RotationAnimator on rotation {
            running: root.spinningRing
            from: 0
            to: 360
            duration: 1050
            loops: Animation.Infinite
        }
    }

    Image {
        anchors.centerIn: parent
        width: root.badgeSize - 6
        height: root.badgeSize - 6
        source: root.logoSource
        fillMode: Image.PreserveAspectFit
        smooth: true
    }
}
