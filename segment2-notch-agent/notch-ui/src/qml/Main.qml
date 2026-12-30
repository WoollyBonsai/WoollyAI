import QtQuick
import QtQuick.Layouts
import QtQuick.Controls
import "components"

Item {
    id: root
    property var hostWindow: null

    function syncInputRegion() {
        if (!root.hostWindow) return
        var isIdleHidden = (notchCtrl.state === "idle" && notchCtrl.hideWhenIdle && !idleHover.hovered)
        winAdapter.updateInputRegion(
            root.hostWindow,
            Math.round(pill.x),
            Math.round(pill.y),
            Math.round(pill.width),
            Math.round(pill.height),
            isIdleHidden,
            Math.round(pill.topLeftRadius),
            Math.round(pill.bottomLeftRadius)
        )
    }

    Component.onCompleted: syncInputRegion()

    Item {
        id: notchStage
        anchors.fill: parent

        readonly property string st: notchCtrl.state
        readonly property bool isPeeking: (st === "idle" && !notchCtrl.hideWhenIdle && idleHover.hovered)
        // Attached to top bezel ONLY during idle and listening; disconnects into a floating pill afterwards!
        readonly property bool bezelAttached: (st === "idle" || st === "listening")

        readonly property int targetWidth: {
            if (st === "idle") {
                if (notchCtrl.hideWhenIdle && !isPeeking) return 0
                return isPeeking ? 164 : 124
            }
            if (st === "listening") return notchCtrl.partialTranscript.length > 0 ? 336 : 286
            if (st === "thinking" || st === "tool_running") return 212
            if (st === "confirm_required") return 392
            if (st === "responding") return 424
            if (st === "error") return 296
            return 124
        }

        readonly property int targetHeight: {
            if (st === "idle") {
                if (notchCtrl.hideWhenIdle && !isPeeking) return 0
                return isPeeking ? 32 : 7
            }
            if (st === "listening") return notchCtrl.partialTranscript.length > 0 ? 74 : 58
            if (st === "thinking" || st === "tool_running") return 56
            if (st === "confirm_required") return 184
            if (st === "responding") return 284
            if (st === "error") return 58
            return 7
        }

        readonly property int targetTopMargin: bezelAttached ? 0 : 14
        readonly property int targetTopRadius: bezelAttached ? 0 : 24
        readonly property int targetBottomRadius: (st === "idle" && !isPeeking) ? 6 : 24

        Connections {
            target: notchCtrl
            function onStateChanged() {
                root.syncInputRegion()
                if (notchCtrl.state === "confirm_required") {
                    winAdapter.activateConfirmFocus(root.hostWindow)
                    confirmCard.focusDenyButton()
                } else if (notchCtrl.state === "responding") {
                    winAdapter.activateConfirmFocus(root.hostWindow)
                    responseCard.focusInput()
                } else if (notchCtrl.state === "error") {
                    winAdapter.activateConfirmFocus(root.hostWindow)
                }
            }
            function onSettingsChanged() { root.syncInputRegion() }
        }

        // Concave bezel ears visible only while attached during listening / hover-peek
        Canvas {
            id: leftBezelEar
            width: 14
            height: 14
            anchors.top: pill.top
            anchors.right: pill.left
            opacity: (notchStage.bezelAttached && (notchStage.st === "listening" || notchStage.isPeeking)) ? 1.0 : 0.0
            visible: opacity > 0.02
            Behavior on opacity { NumberAnimation { duration: 180 } }
            onPaint: {
                var ctx = getContext("2d")
                ctx.reset()
                ctx.fillStyle = "rgba(255, 255, 255, 0.24)"
                ctx.beginPath()
                ctx.moveTo(14, 0)
                ctx.lineTo(0, 0)
                ctx.quadraticCurveTo(14, 0, 14, 14)
                ctx.closePath()
                ctx.fill()
            }
        }

        Canvas {
            id: rightBezelEar
            width: 14
            height: 14
            anchors.top: pill.top
            anchors.left: pill.right
            opacity: leftBezelEar.opacity
            visible: opacity > 0.02
            onPaint: {
                var ctx = getContext("2d")
                ctx.reset()
                ctx.fillStyle = "rgba(255, 255, 255, 0.24)"
                ctx.beginPath()
                ctx.moveTo(0, 0)
                ctx.lineTo(14, 0)
                ctx.quadraticCurveTo(0, 0, 0, 14)
                ctx.closePath()
                ctx.fill()
            }
        }

        Rectangle {
            id: pill
            anchors.top: parent.top
            anchors.topMargin: notchStage.targetTopMargin
            anchors.horizontalCenter: parent.horizontalCenter
            width: notchStage.targetWidth
            height: notchStage.targetHeight
            visible: width > 0 && height > 0
            clip: true

            topLeftRadius: notchStage.targetTopRadius
            topRightRadius: notchStage.targetTopRadius
            bottomLeftRadius: notchStage.targetBottomRadius
            bottomRightRadius: notchStage.targetBottomRadius

            // Apple Liquid Glass fill over KWin live Wayland blur (universal for Light & Dark themes)
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(1.0, 1.0, 1.0, 0.24) }
                GradientStop { position: 0.35; color: Qt.rgba(0.16, 0.20, 0.28, 0.32) }
                GradientStop { position: 1.0; color: Qt.rgba(0.06, 0.09, 0.14, 0.44) }
            }

            border.width: (notchStage.st === "idle" && !notchStage.isPeeking) ? 0.9 : 1.3
            border.color: {
                if (notchStage.st === "error") return Qt.rgba(0.97, 0.44, 0.44, 0.88)
                if (notchStage.st === "confirm_required") {
                    return notchCtrl.confirmTier >= 2
                        ? Qt.rgba(0.94, 0.27, 0.27, 0.85)
                        : Qt.rgba(0.96, 0.62, 0.04, 0.85)
                }
                if (notchCtrl.mode === "brain_escalated") return Qt.rgba(0.75, 0.52, 0.99, 0.72)
                if (notchStage.st !== "idle") return Qt.rgba(1.0, 1.0, 1.0, 0.52)
                return Qt.rgba(1.0, 1.0, 1.0, 0.42)
            }

            onXChanged: root.syncInputRegion()
            onYChanged: root.syncInputRegion()
            onWidthChanged: root.syncInputRegion()
            onHeightChanged: root.syncInputRegion()
            onTopLeftRadiusChanged: root.syncInputRegion()
            onBottomLeftRadiusChanged: root.syncInputRegion()

            Behavior on anchors.topMargin {
                SpringAnimation { spring: 4.2; damping: 0.38; mass: 1.0 }
            }
            Behavior on topLeftRadius {
                SpringAnimation { spring: 4.2; damping: 0.42 }
            }
            Behavior on topRightRadius {
                SpringAnimation { spring: 4.2; damping: 0.42 }
            }
            Behavior on bottomLeftRadius {
                SpringAnimation { spring: 4.2; damping: 0.42 }
            }
            Behavior on bottomRightRadius {
                SpringAnimation { spring: 4.2; damping: 0.42 }
            }
            Behavior on width {
                SpringAnimation { spring: 4.4; damping: 0.36; mass: 1.0 }
            }
            Behavior on height {
                SpringAnimation { spring: 4.4; damping: 0.36; mass: 1.0 }
            }

            // Liquid Glass top specular caustic sheen
            Rectangle {
                anchors.top: parent.top
                anchors.left: parent.left
                anchors.right: parent.right
                height: Math.min(parent.height * 0.48, 36)
                topLeftRadius: pill.topLeftRadius
                topRightRadius: pill.topRightRadius
                gradient: Gradient {
                    GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, 0.28) }
                    GradientStop { position: 1.0; color: Qt.rgba(1, 1, 1, 0.0) }
                }
            }

            // Inner dual-rim contrast hairline (keeps edges legible on both pure white & dark backgrounds)
            Rectangle {
                anchors.fill: parent
                anchors.margins: 1
                topLeftRadius: Math.max(0, pill.topLeftRadius - 1)
                topRightRadius: Math.max(0, pill.topRightRadius - 1)
                bottomLeftRadius: Math.max(0, pill.bottomLeftRadius - 1)
                bottomRightRadius: Math.max(0, pill.bottomRightRadius - 1)
                color: "transparent"
                border.width: 1
                border.color: Qt.rgba(0, 0, 0, 0.22)
            }

            // 3 drifting liquid-gel bubbles that activate and glide on state transitions
            GelBubbles {
                anchors.fill: parent
                activationKey: notchStage.st + "_" + (notchStage.isPeeking ? "peek" : "rest")
                active: notchStage.st !== "idle" || notchStage.isPeeking
                tintA: notchCtrl.mode === "brain_escalated" ? "#C084FC" : "#5CE1E6"
                tintB: notchStage.st === "error" ? "#F87171" : "#7B61FF"
            }

            HoverHandler {
                id: idleHover
                onHoveredChanged: root.syncInputRegion()
            }

            // State 1b: Subtle Hover Peek
            RowLayout {
                anchors.centerIn: parent
                visible: notchStage.isPeeking
                spacing: 8

                LogoBadge {
                    logoSource: notchCtrl.logoUrl
                    badgeSize: 20
                }
                Text {
                    text: "Woolly"
                    color: "#F1F5F9"
                    font.pixelSize: 12
                    font.weight: Font.Medium
                }

                TapHandler {
                    onTapped: notchCtrl.toggleListening()
                }
            }

            // State 2: Listening (attached top-bezel pill + optional live streaming partial transcript)
            ColumnLayout {
                anchors.fill: parent
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                anchors.topMargin: 8
                anchors.bottomMargin: 8
                visible: notchStage.st === "listening"
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    LogoBadge {
                        logoSource: notchCtrl.logoUrl
                        pulsing: true
                        badgeSize: 36
                    }

                    WaveformBars {
                        Layout.alignment: Qt.AlignVCenter
                        bars: notchCtrl.audioBars
                        accent: notchCtrl.accentColor
                    }

                    Item { Layout.fillWidth: true }

                    Button {
                        id: stopBtn
                        onClicked: notchCtrl.stopListening()
                        background: Rectangle {
                            implicitWidth: 34
                            implicitHeight: 34
                            radius: 17
                            color: stopBtn.hovered ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.08)
                            border.color: Qt.rgba(1, 1, 1, 0.24)
                            Rectangle {
                                anchors.centerIn: parent
                                width: 11
                                height: 11
                                radius: 2.5
                                color: "#F8FAFC"
                            }
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    visible: notchCtrl.partialTranscript.length > 0
                    text: notchCtrl.partialTranscript
                    color: "#E2E8F0"
                    font.pixelSize: 11
                    elide: Text.ElideLeft
                    horizontalAlignment: Text.AlignHCenter
                }
            }

            // State 3: Working (detached floating pill: spinner + 3 dots + close)
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 14
                anchors.rightMargin: 12
                visible: notchStage.st === "thinking" || notchStage.st === "tool_running"
                spacing: 14

                LogoBadge {
                    logoSource: notchCtrl.logoUrl
                    spinningRing: true
                    accent: notchCtrl.mode === "brain_escalated" ? "#C084FC" : "#5CE1E6"
                    badgeSize: 34
                }

                WorkingDots {
                    Layout.alignment: Qt.AlignVCenter
                }

                Item { Layout.fillWidth: true }

                Button {
                    id: cancelWorkBtn
                    onClicked: notchCtrl.collapseToIdle()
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
                        color: cancelWorkBtn.hovered ? Qt.rgba(1, 1, 1, 0.14) : "transparent"
                    }
                }
            }

            // State 4: Confirm (detached floating pill, default focus on Deny)
            ConfirmCard {
                id: confirmCard
                anchors.fill: parent
                visible: notchStage.st === "confirm_required"
                tier: notchCtrl.confirmTier
                kind: notchCtrl.confirmKind
                commandText: notchCtrl.confirmCommand
                cwdText: notchCtrl.confirmCwd
                onDecided: function(approved) {
                    notchCtrl.sendConfirmDecision(approved)
                }
            }

            // State 5: Answer (detached floating pill)
            ResponseCard {
                id: responseCard
                anchors.fill: parent
                visible: notchStage.st === "responding"
                markdownText: notchCtrl.responseMarkdown
                accent: notchCtrl.accentColor
                onSubmitChat: function(txt) { notchCtrl.submitText(txt) }
                onCloseRequested: notchCtrl.collapseToIdle()
            }

            // State 6: Error (detached floating pill)
            ErrorCard {
                id: errorCard
                anchors.fill: parent
                visible: notchStage.st === "error"
                errorText: notchCtrl.errorText
                onCloseRequested: notchCtrl.collapseToIdle()
            }

            Shortcut {
                sequence: "Escape"
                onActivated: {
                    if (notchStage.st === "confirm_required") {
                        notchCtrl.sendConfirmDecision(false)
                    } else if (notchStage.st !== "idle") {
                        notchCtrl.collapseToIdle()
                    }
                }
            }
        }
    }
}
