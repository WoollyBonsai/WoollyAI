#include "dbus_adaptor.h"
#include "notch_controller.h"
#include "window_adapter.h"

#include <QApplication>
#include <QCommandLineParser>
#include <QDBusConnection>
#include <QDir>
#include <QIcon>
#include <QMenu>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QSystemTrayIcon>
#include <QUrl>

static QString findRepoRoot() {
    QDir dir(QCoreApplication::applicationDirPath());
    for (int i = 0; i < 6; ++i) {
        if (dir.exists(QStringLiteral("config.toml"))) {
            return dir.absolutePath();
        }
        if (!dir.cdUp()) break;
    }
    return QDir::currentPath();
}

int main(int argc, char* argv[]) {
    QApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("woolly-notch-ui"));
    app.setOrganizationName(QStringLiteral("WoollyAI"));
    app.setQuitOnLastWindowClosed(false);

    QCommandLineParser parser;
    parser.setApplicationDescription(QStringLiteral("Woolly Animated Notch UI (KDE Plasma 6 Wayland)"));
    parser.addHelpOption();
    QCommandLineOption wsOpt(QStringLiteral("ws-url"), QStringLiteral("Daemon WebSocket URL"), QStringLiteral("url"), QStringLiteral("ws://127.0.0.1:8766"));
    QCommandLineOption logoOpt(QStringLiteral("logo"), QStringLiteral("Custom SVG/PNG logo path"), QStringLiteral("path"));
    QCommandLineOption hideOpt(QStringLiteral("hide-idle"), QStringLiteral("Hide pill completely when idle"));
    parser.addOption(wsOpt);
    parser.addOption(logoOpt);
    parser.addOption(hideOpt);
    parser.process(app);

    const QString repoRoot = findRepoRoot();
    QString logoPath = parser.value(logoOpt);
    const bool customLogoOverride = !logoPath.isEmpty();
    if (logoPath.isEmpty()) {
        logoPath = repoRoot + QStringLiteral("/assets/logo.svg");
    }

    NotchController controller(
        QUrl(parser.value(wsOpt)),
        logoPath,
        repoRoot,
        parser.isSet(hideOpt),
        customLogoOverride
    );
    WindowAdapter windowAdapter;

    // Register KDE Plasma 6 session D-Bus endpoint: org.woolly.NotchAgent /NotchAgent
    new NotchDBusAdaptor(&controller);
    auto bus = QDBusConnection::sessionBus();
    bus.registerService(QStringLiteral("org.woolly.NotchAgent"));
    bus.registerObject(QStringLiteral("/NotchAgent"), &controller);

    // Lightweight System Tray icon using custom logo
    QSystemTrayIcon trayIcon;
    if (QFileInfo::exists(logoPath)) {
        trayIcon.setIcon(QIcon(logoPath));
    } else {
        trayIcon.setIcon(QIcon::fromTheme(QStringLiteral("audio-input-microphone")));
    }
    trayIcon.setToolTip(QStringLiteral("Woolly Local AI"));

    QMenu trayMenu;
    auto* actToggle = trayMenu.addAction(QStringLiteral("Toggle Notch (Listen / Collapse)"));
    auto* actChat = trayMenu.addAction(QStringLiteral("Quick Chat"));
    auto* actGreet = trayMenu.addAction(QStringLiteral("Play Greeting"));
    auto* actLock = trayMenu.addAction(QStringLiteral("Offline-Only Lock"));
    actLock->setCheckable(true);
    actLock->setChecked(controller.offlineOnlyLock());
    trayMenu.addSeparator();
    auto* actAudit = trayMenu.addAction(QStringLiteral("Open Audit Log"));
    auto* actStudio = trayMenu.addAction(QStringLiteral("Open Voice Studio"));
    trayMenu.addSeparator();
    auto* actQuit = trayMenu.addAction(QStringLiteral("Quit"));

    QObject::connect(actToggle, &QAction::triggered, &controller, &NotchController::toggleListening);
    QObject::connect(actChat, &QAction::triggered, &controller, &NotchController::showQuickChat);
    QObject::connect(actGreet, &QAction::triggered, &controller, &NotchController::playGreeting);
    QObject::connect(actLock, &QAction::triggered, &controller, &NotchController::toggleOfflineLock);
    QObject::connect(&controller, &NotchController::offlineLockTrayChanged, actLock, &QAction::setChecked);
    QObject::connect(actAudit, &QAction::triggered, &controller, &NotchController::openAuditLog);
    QObject::connect(actStudio, &QAction::triggered, &controller, &NotchController::openVoiceStudio);
    QObject::connect(actQuit, &QAction::triggered, &app, &QApplication::quit);

    trayIcon.setContextMenu(&trayMenu);
    trayIcon.show();

    QQmlApplicationEngine engine;
    // Allow loading KDE system QML plugin org.kde.layershell cleanly
    engine.addImportPath(QStringLiteral("/usr/lib64/qt6/qml"));
    engine.rootContext()->setContextProperty(QStringLiteral("notchCtrl"), &controller);
    engine.rootContext()->setContextProperty(QStringLiteral("winAdapter"), &windowAdapter);
    const char* entryComponent = windowAdapter.isWayland()
        ? "WaylandLayerShellAdapter"
        : "FallbackWindowAdapter";
    engine.loadFromModule("WoollyNotch", entryComponent);

    if (engine.rootObjects().isEmpty()) {
        return 1;
    }
    return app.exec();
}
