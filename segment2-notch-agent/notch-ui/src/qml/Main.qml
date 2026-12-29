import QtQuick
import QtQuick.Layouts
import QtQuick.Controls
import "components"

Item {
    id: root

    Loader {
        id: windowLoader
        source: winAdapter.isWayland
            ? "adapters/WaylandLayerShellAdapter.qml"
            : "adapters/FallbackWindowAdapter.qml"

        onLoaded: {
            var win = item
            win.acceptKeyboardFocus = Qt.binding(function() {
                return notchCtrl.state === "confirm_required" || notchCtrl.state === "responding"
            })
            notchStage.parent = win.contentItem
            notchStage.anchors.fill = win.contentItem
            syncInputRegion()
        }
    }

    function syncInputRegion() {
        var win = windowLoader.item
        if (!win) return
        var isIdleHidden = (notchCtrl.state === "idle" && notchCtrl.hideWhenIdle && !idleHover.hovered)
        winAdapter.updateInputRegion(
            win,
            pill.x,
            pill.y,
            pill.width,
            pill.height,
            isIdleHidden
        )
    }

    Item {
        id: notchStage

        readonly property string st: notchCtrl.state
        readonly property bool isPeeking: (st === "idle" && !notchCtrl.hideWhenIdle && idleHover.hovered)

        readonly property int targetWidth: {
            if (st === "idle") {
                if (notchCtrl.hideWhenIdle && !isPeeking) return 0
                return isPeeking ? 176 : 128
            }
            if (st === "listening") return 348
            if (st === "thinking" || st === "tool_running") return 424
            if (st === "confirm_required") return 524
            if (st === "responding") return 468
            return 128
        }

        readonly property int targetHeight: {
            if (st === "idle") {
                if (notchCtrl.hideWhenIdle && !isPeeking) return 0
                return isPeeking ? 34 : 7
            }
            if (st === "listening") return 66
            if (st === "thinking" || st === "tool_running") return 84
            if (st === "confirm_required") return 226
            if (st === "responding") return 320
            return 7
        }

        Connections {
            target: notchCtrl
            function onStateChanged() {
                root.syncInputRegion()
                var win = windowLoader.item
                if (notchCtrl.state === "confirm_required") {
                    winAdapter.activateConfirmFocus(win)
                    confirmCard.focusDenyButton()
                } else if (notchCtrl.state === "responding") {
                    winAdapter.activateConfirmFocus(win)
                    responseCard.focusInput()
                }
            }
            function onSettingsChanged() { root.syncInputRegion() }
        }

        Rectangle {
            id: pill
            anchors.top: parent.top
            anchors.horizontalCenter: parent.horizontalCenter
            width: notchStage.targetWidth
            height: notchStage.targetHeight
            visible: width > 0 && height > 0
            clip: true

            color: notchCtrl.backgroundColor
            topLeftRadius: 0
            topRightRadius: 0
            bottomLeftRadius: (notchStage.st === "idle" && !notchStage.isPeeking) ? 6 : 20
            bottomRightRadius: (notchStage.st === "idle" && !notchStage.isPeeking) ? 6 : 20

            border.width: (notchStage.st === "idle" && !notchStage.isPeeking) ? 0.5 : 1.2
            border.color: {
                if (notchStage.st === "confirm_required") {
                    return notchCtrl.confirmTier >= 2 ? "#EF4444" : "#F59E0B"
                }
                if (notchCtrl.mode === "brain_escalated") return "#A855F7"
                return Qt.rgba(0.36, 0.88, 0.90, 0.45)
            }

            onWidthChanged: root.syncInputRegion()
            onHeightChanged: root.syncInputRegion()

            Behavior on width {
                SpringAnimation { spring: 4.5; damping: 0.36; mass: 1.0 }
            }
            Behavior on height {
                SpringAnimation { spring: 4.5; damping: 0.36; mass: 1.0 }
            }

            HoverHandler {
                id: idleHover
                onHoveredChanged: root.syncInputRegion()
            }

            // State 1b: Hover Peek Pill
            RowLayout {
                anchors.centerIn: parent
                visible: notchStage.isPeeking
                spacing: 8

                LogoBadge {
                    logoSource: notchCtrl.logoUrl
                    badgeSize: 20
                }
                Text {
                    text: notchCtrl.wsConnected ? "Woolly Ready" : "Offline UI"
                    color: "#CBD5E1"
                    font.pixelSize: 11
                    font.bold: true
                }
            }

            // State 2: Listening
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 14
                visible: notchStage.st === "listening"
                spacing: 12

                LogoBadge {
                    logoSource: notchCtrl.logoUrl
                    pulsing: true
                    badgeSize: 34
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    WaveformBars {
                        bars: notchCtrl.audioBars
                        accent: notchCtrl.accentColor
                    }
                    Text {
                        Layout.fillWidth: true
                        text: notchCtrl.partialTranscript.length > 0
                            ? notchCtrl.partialTranscript
                            : "Listening... speak naturally"
                        color: "#94A3B8"
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }

                Button {
                    text: "Stop"
                    onClicked: notchCtrl.stopListening()
                    contentItem: Text { text: "Stop"; color: "#FCA5A5"; font.pixelSize: 11; font.bold: true }
                    background: Rectangle {
                        implicitWidth: 46; implicitHeight: 28; radius: 8
                        color: "#450A0A"; border.color: "#EF4444"
                    }
                }
            }

            // State 3: Thinking / Tool Running
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 16
                anchors.rightMargin: 16
                visible: notchStage.st === "thinking" || notchStage.st === "tool_running"
                spacing: 12

                LogoBadge {
                    logoSource: notchCtrl.logoUrl
                    spinningRing: true
                    badgeSize: 36
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4

                    RowLayout {
                        spacing: 6
                        Rectangle {
                            radius: 5
                            color: notchCtrl.mode === "brain_escalated" ? "#3B0764" : "#083344"
                            border.color: notchCtrl.mode === "brain_escalated" ? "#A855F7" : "#06B6D4"
                            implicitWidth: modeTxt.implicitWidth + 12
                            implicitHeight: 19
                            Text {
                                id: modeTxt
                                anchors.centerIn: parent
                                text: notchCtrl.mode === "brain_escalated"
                                    ? "Brain Escalated (" + notchCtrl.brainProvider + ")"
                                    : "Offline Local"
                                color: notchCtrl.mode === "brain_escalated" ? "#E9D5FF" : "#A5F3FC"
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: notchCtrl.statusText
                        color: "#E2E8F0"
                        font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                }
            }

            // State 4: Safety Confirmation Gate (Highest Priority)
            ConfirmCard {
                id: confirmCard
                anchors.fill: parent
                visible: notchStage.st === "confirm_required"
                tier: notchCtrl.confirmTier
                riskLabel: notchCtrl.confirmRiskLabel
                reason: notchCtrl.confirmReason
                commandText: notchCtrl.confirmCommand
                cwdText: notchCtrl.confirmCwd
                explanation: notchCtrl.confirmExplanation
                onDecided: function(approved) {
                    notchCtrl.sendConfirmDecision(approved)
                }
            }

            // State 5: Response & Silent Quick-Chat
            ResponseCard {
                id: responseCard
                anchors.fill: parent
                visible: notchStage.st === "responding"
                markdownText: notchCtrl.responseMarkdown
                accent: notchCtrl.accentColor
                onSubmitChat: function(txt) { notchCtrl.submitText(txt) }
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
