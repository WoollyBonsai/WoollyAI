import QtQuick

/**
 * 3 translucent refractive bubbles suspended in high-viscosity liquid gel.
 * Uses slow, heavy-drag sine easing (no snappy bounce) and subtle squash/stretch
 * breathing, shifting smoothly whenever the UI activates or transitions states.
 */
Item {
    id: root
    property string activationKey: "idle"
    property bool active: false
    property color tintA: "#5CE1E6"
    property color tintB: "#7B61FF"
    property int phaseIndex: 0

    readonly property var presets: [
        [
            { rx: 0.17, ry: 0.34, size: 30, op: 0.42 },
            { rx: 0.54, ry: 0.68, size: 14, op: 0.48 },
            { rx: 0.82, ry: 0.36, size: 22, op: 0.38 }
        ],
        [
            { rx: 0.29, ry: 0.66, size: 22, op: 0.44 },
            { rx: 0.62, ry: 0.28, size: 36, op: 0.36 },
            { rx: 0.86, ry: 0.70, size: 12, op: 0.50 }
        ],
        [
            { rx: 0.14, ry: 0.62, size: 15, op: 0.46 },
            { rx: 0.46, ry: 0.30, size: 26, op: 0.40 },
            { rx: 0.76, ry: 0.58, size: 38, op: 0.34 }
        ],
        [
            { rx: 0.24, ry: 0.28, size: 34, op: 0.36 },
            { rx: 0.53, ry: 0.72, size: 18, op: 0.45 },
            { rx: 0.85, ry: 0.30, size: 13, op: 0.50 }
        ]
    ]

    onActivationKeyChanged: {
        phaseIndex = (phaseIndex + 1) % presets.length
    }

    Timer {
        interval: 4200
        running: root.active
        repeat: true
        onTriggered: root.phaseIndex = (root.phaseIndex + 1) % root.presets.length
    }

    Repeater {
        model: 3
        delegate: Item {
            id: bubbleItem
            required property int index
            readonly property var cfg: root.presets[root.phaseIndex][index]
            readonly property int driftDuration: 3600 + index * 1300

            width: cfg.size
            height: cfg.size
            x: Math.max(6, Math.min(root.width - width - 6, root.width * cfg.rx - width * 0.5))
            y: Math.max(3, Math.min(root.height - height - 3, root.height * cfg.ry - height * 0.5))
            opacity: root.active ? cfg.op : 0.14

            // Heavy-drag viscous fluid motion
            Behavior on x {
                NumberAnimation { duration: bubbleItem.driftDuration; easing.type: Easing.InOutSine }
            }
            Behavior on y {
                NumberAnimation { duration: bubbleItem.driftDuration + 700; easing.type: Easing.InOutSine }
            }
            Behavior on width {
                NumberAnimation { duration: 2400; easing.type: Easing.InOutSine }
            }
            Behavior on height {
                NumberAnimation { duration: 2400; easing.type: Easing.InOutSine }
            }
            Behavior on opacity {
                NumberAnimation { duration: 900; easing.type: Easing.InOutQuad }
            }

            // Subtle droplet squash/stretch in thick liquid
            property real deformX: 1.0
            property real deformY: 1.0
            transform: Scale {
                origin.x: bubbleItem.width * 0.5
                origin.y: bubbleItem.height * 0.5
                xScale: bubbleItem.deformX
                yScale: bubbleItem.deformY
            }

            SequentialAnimation on deformX {
                running: root.active
                loops: Animation.Infinite
                NumberAnimation { from: 0.96; to: 1.06; duration: 3100 + index * 600; easing.type: Easing.InOutSine }
                NumberAnimation { from: 1.06; to: 0.96; duration: 3100 + index * 600; easing.type: Easing.InOutSine }
            }
            SequentialAnimation on deformY {
                running: root.active
                loops: Animation.Infinite
                NumberAnimation { from: 1.05; to: 0.95; duration: 3400 + index * 500; easing.type: Easing.InOutSine }
                NumberAnimation { from: 0.95; to: 1.05; duration: 3400 + index * 500; easing.type: Easing.InOutSine }
            }

            Canvas {
                anchors.fill: parent
                onWidthChanged: requestPaint()
                onHeightChanged: requestPaint()
                onPaint: {
                    var ctx = getContext("2d")
                    ctx.reset()
                    var cx = width * 0.5
                    var cy = height * 0.5
                    var r = Math.min(cx, cy) - 1
                    if (r <= 1) return

                    // Inner refractive liquid sphere
                    var grad = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.08, cx, cy, r)
                    grad.addColorStop(0.0, "rgba(255, 255, 255, 0.55)")
                    grad.addColorStop(0.45, index === 1 ? "rgba(123, 97, 255, 0.22)" : "rgba(92, 225, 230, 0.22)")
                    grad.addColorStop(0.82, "rgba(255, 255, 255, 0.10)")
                    grad.addColorStop(1.0, "rgba(255, 255, 255, 0.34)")

                    ctx.beginPath()
                    ctx.arc(cx, cy, r, 0, Math.PI * 2)
                    ctx.fillStyle = grad
                    ctx.fill()

                    // Caustic bubble rim
                    ctx.lineWidth = 0.9
                    ctx.strokeStyle = "rgba(255, 255, 255, 0.45)"
                    ctx.stroke()

                    // Crisp crescent specular highlight (top-left)
                    ctx.beginPath()
                    ctx.arc(cx - r * 0.32, cy - r * 0.32, Math.max(1.5, r * 0.22), 0, Math.PI * 2)
                    ctx.fillStyle = "rgba(255, 255, 255, 0.65)"
                    ctx.fill()
                }
            }
        }
    }
}
