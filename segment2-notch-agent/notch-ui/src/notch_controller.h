#pragma once

#include <QObject>
#include <QTimer>
#include <QUrl>
#include <QVariantList>

class SimpleWsClient;

class NotchController : public QObject {
    Q_OBJECT
    Q_PROPERTY(QString state READ state NOTIFY stateChanged)
    Q_PROPERTY(QString mode READ mode NOTIFY stateChanged)
    Q_PROPERTY(QString brainProvider READ brainProvider NOTIFY stateChanged)
    Q_PROPERTY(QString statusText READ statusText NOTIFY stateChanged)
    Q_PROPERTY(bool offlineOnlyLock READ offlineOnlyLock NOTIFY stateChanged)
    Q_PROPERTY(bool wsConnected READ wsConnected NOTIFY wsConnectedChanged)
    Q_PROPERTY(bool hideWhenIdle READ hideWhenIdle WRITE setHideWhenIdle NOTIFY settingsChanged)
    Q_PROPERTY(QUrl logoUrl READ logoUrl NOTIFY settingsChanged)
    Q_PROPERTY(QUrl stateLogoUrl READ stateLogoUrl NOTIFY stateChanged)
    Q_PROPERTY(QString accentColor READ accentColor CONSTANT)
    Q_PROPERTY(QString backgroundColor READ backgroundColor CONSTANT)

    // Listening audio telemetry
    Q_PROPERTY(QVariantList audioBars READ audioBars NOTIFY audioUpdated)
    Q_PROPERTY(double rmsDbfs READ rmsDbfs NOTIFY audioUpdated)
    Q_PROPERTY(QString partialTranscript READ partialTranscript NOTIFY audioUpdated)

    // Safety / Brain confirmation card
    Q_PROPERTY(QString confirmRequestId READ confirmRequestId NOTIFY confirmUpdated)
    Q_PROPERTY(QString confirmKind READ confirmKind NOTIFY confirmUpdated)
    Q_PROPERTY(int confirmTier READ confirmTier NOTIFY confirmUpdated)
    Q_PROPERTY(QString confirmRiskLabel READ confirmRiskLabel NOTIFY confirmUpdated)
    Q_PROPERTY(QString confirmReason READ confirmReason NOTIFY confirmUpdated)
    Q_PROPERTY(QString confirmCommand READ confirmCommand NOTIFY confirmUpdated)
    Q_PROPERTY(QString confirmCwd READ confirmCwd NOTIFY confirmUpdated)
    Q_PROPERTY(QString confirmExplanation READ confirmExplanation NOTIFY confirmUpdated)
    Q_PROPERTY(bool confirmRequiresPassword READ confirmRequiresPassword NOTIFY confirmUpdated)

    // Response & error cards
    Q_PROPERTY(QString responseMarkdown READ responseMarkdown NOTIFY responseUpdated)
    Q_PROPERTY(QString errorText READ errorText NOTIFY errorUpdated)

public:
    explicit NotchController(
        const QUrl& wsUrl,
        const QString& logoPath,
        const QString& repoRoot,
        bool hideWhenIdle = false,
        bool customLogoOverride = false,
        QObject* parent = nullptr);

    QString state() const { return m_state; }
    QString mode() const { return m_mode; }
    QString brainProvider() const { return m_brainProvider; }
    QString statusText() const { return m_statusText; }
    bool offlineOnlyLock() const { return m_offlineOnlyLock; }
    bool wsConnected() const;
    bool hideWhenIdle() const { return m_hideWhenIdle; }
    void setHideWhenIdle(bool v);
    QUrl logoUrl() const { return m_logoUrl; }
    QUrl stateLogoUrl() const;
    QString accentColor() const { return QStringLiteral("#5CE1E6"); }
    QString backgroundColor() const { return QStringLiteral("#0D0F14"); }

    QVariantList audioBars() const { return m_audioBars; }
    double rmsDbfs() const { return m_rmsDbfs; }
    QString partialTranscript() const { return m_partialTranscript; }

    QString confirmRequestId() const { return m_confirmRequestId; }
    QString confirmKind() const { return m_confirmKind; }
    int confirmTier() const { return m_confirmTier; }
    QString confirmRiskLabel() const { return m_confirmRiskLabel; }
    QString confirmReason() const { return m_confirmReason; }
    QString confirmCommand() const { return m_confirmCommand; }
    QString confirmCwd() const { return m_confirmCwd; }
    QString confirmExplanation() const { return m_confirmExplanation; }
    bool confirmRequiresPassword() const { return m_confirmRequiresPassword; }

    QString responseMarkdown() const { return m_responseMarkdown; }
    QString errorText() const { return m_errorText; }

public slots:
    void toggleListening();
    void startListening();
    void stopListening();
    void showQuickChat();
    void submitText(const QString& text);
    void sendConfirmDecision(bool approved, const QString& password = QString());
    void collapseToIdle();
    void toggleOfflineLock();
    void playGreeting();
    void openAuditLog();
    void openVoiceStudio();

signals:
    void stateChanged();
    void wsConnectedChanged();
    void settingsChanged();
    void audioUpdated();
    void confirmUpdated();
    void responseUpdated();
    void errorUpdated();
    void offlineLockTrayChanged(bool locked);

private slots:
    void onWsMessage(const QString& raw);

private:
    void sendJson(const QJsonObject& obj);

    SimpleWsClient* m_ws;
    QUrl m_logoUrl;
    QString m_repoRoot;
    bool m_customLogoOverride = false;
    QTimer* m_collapseTimer;

    QString m_state = QStringLiteral("idle");
    QString m_mode = QStringLiteral("offline_local");
    QString m_brainProvider = QStringLiteral("none");
    QString m_statusText = QStringLiteral("Ready");
    bool m_offlineOnlyLock = true;
    bool m_hideWhenIdle = false;

    QVariantList m_audioBars;
    double m_rmsDbfs = -96.0;
    QString m_partialTranscript;

    QString m_confirmRequestId;
    QString m_confirmKind;
    int m_confirmTier = 2;
    QString m_confirmRiskLabel;
    QString m_confirmReason;
    QString m_confirmCommand;
    QString m_confirmCwd;
    QString m_confirmExplanation;
    bool m_confirmRequiresPassword = false;

    QString m_responseMarkdown;
    QString m_errorText = QStringLiteral("Command failed");
};
