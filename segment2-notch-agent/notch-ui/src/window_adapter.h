#pragma once

#include <QObject>
#include <QRect>
#include <QWindow>

/**
 * Portable C++ windowing adapter exposing input-region masking, KWin Wayland
 * rounded backdrop blur (Liquid Glass), and focus control.
 */
class WindowAdapter : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool isWayland READ isWayland CONSTANT)

public:
    explicit WindowAdapter(QObject* parent = nullptr);

    bool isWayland() const;

    Q_INVOKABLE void updateInputRegion(
        QWindow* window,
        int x,
        int y,
        int w,
        int h,
        bool clickThrough,
        int topRadius = 24,
        int bottomRadius = 24);
    Q_INVOKABLE void centerTopFallback(QWindow* window);
    Q_INVOKABLE void activateConfirmFocus(QWindow* window);
};
