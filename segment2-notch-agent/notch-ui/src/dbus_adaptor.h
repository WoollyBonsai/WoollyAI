#pragma once

#include <QDBusAbstractAdaptor>

class NotchController;

/**
 * Exposes `org.woolly.NotchAgent` on the session D-Bus (`/NotchAgent`)
 * for KDE Plasma 6 Global Shortcuts (`Meta+Space`) and `woolly-ctl`.
 */
class NotchDBusAdaptor : public QDBusAbstractAdaptor {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.woolly.NotchAgent")

public:
    explicit NotchDBusAdaptor(NotchController* controller);

public slots:
    void Toggle();
    void Listen();
    void Stop();
    void Show();

private:
    NotchController* m_ctrl;
};
