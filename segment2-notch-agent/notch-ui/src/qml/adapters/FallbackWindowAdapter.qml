import QtQuick
import QtQuick.Window

Window {
    id: rootWindow
    property bool acceptKeyboardFocus: false

    visible: true
    width: 560
    height: 420
    color: "transparent"
    flags: Qt.FramelessWindowHint
         | Qt.WindowStaysOnTopHint
         | Qt.Tool
         | (acceptKeyboardFocus ? 0 : Qt.WindowDoesNotAcceptFocus)

    onWidthChanged: winAdapter.centerTopFallback(rootWindow)
    Component.onCompleted: winAdapter.centerTopFallback(rootWindow)
}
