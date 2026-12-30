#include "window_adapter.h"

#include <QGuiApplication>
#include <QPainterPath>
#include <QPolygon>
#include <QRegion>
#include <QScreen>

#ifdef WOOLLY_HAS_KWINDOWSYSTEM
#include <KWindowEffects>
#endif

WindowAdapter::WindowAdapter(QObject* parent) : QObject(parent) {}

bool WindowAdapter::isWayland() const {
    const QString platform = QGuiApplication::platformName().toLower();
    return platform.contains(QStringLiteral("wayland"));
}

static QRegion buildRoundedRegion(int x, int y, int w, int h, int topR, int bottomR) {
    if (w <= 0 || h <= 0) return QRegion();
    const int tr = qBound(0, topR, qMin(w, h) / 2);
    const int br = qBound(0, bottomR, qMin(w, h) / 2);
    if (tr == 0 && br == 0) {
        return QRegion(x, y, w, h);
    }

    QPainterPath path;
    path.moveTo(x + tr, y);
    path.lineTo(x + w - tr, y);
    if (tr > 0) path.arcTo(x + w - 2 * tr, y, 2 * tr, 2 * tr, 90, -90);
    path.lineTo(x + w, y + h - br);
    if (br > 0) path.arcTo(x + w - 2 * br, y + h - 2 * br, 2 * br, 2 * br, 0, -90);
    path.lineTo(x + br, y + h);
    if (br > 0) path.arcTo(x, y + h - 2 * br, 2 * br, 2 * br, 270, -90);
    path.lineTo(x, y + tr);
    if (tr > 0) path.arcTo(x, y, 2 * tr, 2 * tr, 180, -90);
    path.closeSubpath();

    return QRegion(path.toFillPolygon().toPolygon());
}

void WindowAdapter::updateInputRegion(
    QWindow* window,
    int x,
    int y,
    int w,
    int h,
    bool clickThrough,
    int topRadius,
    int bottomRadius) {
    if (!window) return;
    if (clickThrough || w <= 0 || h <= 0) {
        window->setMask(QRegion(0, 0, 1, 1));
#ifdef WOOLLY_HAS_KWINDOWSYSTEM
        KWindowEffects::enableBlurBehind(window, false);
#endif
        return;
    }

    const QRegion pillRegion = buildRoundedRegion(x, y, w, h, topRadius, bottomRadius);
    window->setMask(pillRegion);
#ifdef WOOLLY_HAS_KWINDOWSYSTEM
    KWindowEffects::enableBlurBehind(window, true, pillRegion);
#endif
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
    window->requestActivate();
}
