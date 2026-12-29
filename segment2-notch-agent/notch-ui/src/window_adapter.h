#pragma once

#include <QObject>
#include <QRect>
#include <QWindow>

/**
 * Portable C++ windowing adapter exposing input-region masking and focus control.
 * Wayland LayerShell anchoring is isolated in WaylandLayerShellAdapter.qml;
 * this adapter handles cross-OS input pass-through regions and top-center fallback positioning.
 */
class WindowAdapter : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool isWayland READ isWayland CONSTANT)

public:
    explicit WindowAdapter(QObject* parent = nullptr);

    bool isWayland() const;

    Q_INVOKABLE void updateInputRegion(QWindow* window, int x, int y, int w, int h, bool clickThrough);
    Q_INVOKABLE void centerTopFallback(QWindow* window);
    Q_INVOKABLE void activateConfirmFocus(QWindow* window);
};
