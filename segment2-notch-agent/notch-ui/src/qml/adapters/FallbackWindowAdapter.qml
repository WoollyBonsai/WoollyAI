import QtQuick
import QtQuick.Window
import ".."

Window {
    id: rootWindow

    visible: true
    width: 560
    height: 420
    color: "transparent"
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool

    onWidthChanged: winAdapter.centerTopFallback(rootWindow)
    Component.onCompleted: winAdapter.centerTopFallback(rootWindow)

    Main {
        anchors.fill: parent
        hostWindow: rootWindow
    }
}
