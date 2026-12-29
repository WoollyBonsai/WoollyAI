#include "dbus_adaptor.h"
#include "notch_controller.h"

NotchDBusAdaptor::NotchDBusAdaptor(NotchController* controller)
    : QDBusAbstractAdaptor(controller)
    , m_ctrl(controller) {}

void NotchDBusAdaptor::Toggle() { m_ctrl->toggleListening(); }
void NotchDBusAdaptor::Listen() { m_ctrl->startListening(); }
void NotchDBusAdaptor::Stop() { m_ctrl->stopListening(); }
void NotchDBusAdaptor::Show() { m_ctrl->showQuickChat(); }
