import QtQuick
import QtQuick.Window
import org.kde.layershell 1.0 as LayerShell
import ".."

Window {
    id: rootWindow

    visible: true
    width: 560
    height: 420
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    LayerShell.Window.anchors: LayerShell.Window.AnchorTop
    LayerShell.Window.layer: LayerShell.Window.LayerOverlay
    LayerShell.Window.exclusionZone: -1
    LayerShell.Window.wantsToBeOnActiveScreen: true
    LayerShell.Window.scope: "woolly-notch"
    LayerShell.Window.keyboardInteractivity: (
        notchCtrl.state === "confirm_required"
        || notchCtrl.state === "responding"
        || mainContent.inlineInputActive
    )
        ? LayerShell.Window.KeyboardInteractivityOnDemand
        : LayerShell.Window.KeyboardInteractivityNone

    Main {
        id: mainContent
        anchors.fill: parent
        hostWindow: rootWindow
    }
}
