import QtQuick

/**
 * 3 translucent gel bubbles of varied sizes inside the clipped pill.
 * Whenever `activationKey` changes (UI activates or transitions state),
 * the bubbles glide smoothly to new pseudo-random positions inside the liquid gel.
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
            { rx: 0.16, ry: 0.30, size: 32, op: 0.22 },
            { rx: 0.56, ry: 0.68, size: 15, op: 0.28 },
            { rx: 0.84, ry: 0.34, size: 24, op: 0.20 }
        ],
        [
            { rx: 0.28, ry: 0.72, size: 22, op: 0.26 },
            { rx: 0.64, ry: 0.24, size: 38, op: 0.20 },
            { rx: 0.88, ry: 0.74, size: 13, op: 0.30 }
        ],
        [
            { rx: 0.12, ry: 0.65, size: 16, op: 0.28 },
            { rx: 0.45, ry: 0.26, size: 28, op: 0.22 },
            { rx: 0.78, ry: 0.58, size: 42, op: 0.18 }
        ],
        [
            { rx: 0.22, ry: 0.24, size: 36, op: 0.20 },
            { rx: 0.52, ry: 0.74, size: 20, op: 0.25 },
            { rx: 0.86, ry: 0.28, size: 14, op: 0.30 }
        ]
    ]

    onActivationKeyChanged: {
        phaseIndex = (phaseIndex + 1) % presets.length
    }

    Timer {
        interval: 2600
        running: root.active
        repeat: true
        onTriggered: root.phaseIndex = (root.phaseIndex + 1) % root.presets.length
    }

    Repeater {
        model: 3
        delegate: Item {
            required property int index
            readonly property var cfg: root.presets[root.phaseIndex][index]
            readonly property real targetD: cfg.size

            width: targetD
            height: targetD
            x: Math.max(4, Math.min(root.width - width - 4, root.width * cfg.rx - width * 0.5))
            y: Math.max(2, Math.min(root.height - height - 2, root.height * cfg.ry - height * 0.5))
            opacity: root.active ? cfg.op : 0.10

            Behavior on x {
                SpringAnimation { spring: 1.8; damping: 0.55; mass: 1.2 }
            }
            Behavior on y {
                SpringAnimation { spring: 1.8; damping: 0.55; mass: 1.2 }
            }
            Behavior on opacity {
                NumberAnimation { duration: 450; easing.type: Easing.InOutQuad }
            }

            Rectangle {
                anchors.fill: parent
                radius: width / 2
                gradient: Gradient {
                    GradientStop { position: 0.0; color: index === 1 ? root.tintB : "#FFFFFF" }
                    GradientStop { position: 0.45; color: index === 2 ? root.tintA : root.tintB }
                    GradientStop { position: 1.0; color: "transparent" }
                }
                border.width: 0.8
                border.color: Qt.rgba(1, 1, 1, 0.28)
            }
        }
    }
}
