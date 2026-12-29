#include "window_adapter.h"

#include <QGuiApplication>
#include <QRegion>
#include <QScreen>

WindowAdapter::WindowAdapter(QObject* parent) : QObject(parent) {}

bool WindowAdapter::isWayland() const {
    const QString platform = QGuiApplication::platformName().toLower();
    return platform.contains(QStringLiteral("wayland"));
}

void WindowAdapter::updateInputRegion(QWindow* window, int x, int y, int w, int h, bool clickThrough) {
    if (!window) return;
    if (clickThrough || w <= 0 || h <= 0) {
        window->setMask(QRegion(0, 0, 1, 1)); // minimal non-interactive region when click-through
        window->setFlag(Qt::WindowTransparentForInput, true);
    } else {
        window->setFlag(Qt::WindowTransparentForInput, false);
        window->setMask(QRegion(x, y, w, h));
    }
}

void WindowAdapter::centerTopFallback(QWindow* window) {
    if (!window || isWayland()) return;
    QScreen* screen = window->screen() ? window->screen() : QGuiApplication::primaryScreen();
    if (!screen) return;
    const QRect geom = screen->availableGeometry();
    const int x = geom.x() + (geom.width() - window->width()) / 2;
    window->setPosition(x, geom.y());
}

void WindowAdapter::activateConfirmFocus(QWindow* window) {
    if (!window) return;
    window->setFlag(Qt::WindowTransparentForInput, false);
    window->requestActivate();
}
