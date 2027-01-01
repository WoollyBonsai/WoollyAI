#include "notch_controller.h"
#include "ws_client.h"

#include <QDesktopServices>
#include <QFileInfo>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>

NotchController::NotchController(
    const QUrl& wsUrl,
    const QString& logoPath,
    const QString& repoRoot,
    bool hideWhenIdle,
    bool customLogoOverride,
    QObject* parent)
    : QObject(parent)
    , m_ws(new SimpleWsClient(this))
    , m_repoRoot(repoRoot)
    , m_customLogoOverride(customLogoOverride)
    , m_collapseTimer(new QTimer(this))
    , m_hideWhenIdle(hideWhenIdle) {
    for (int i = 0; i < 12; ++i) {
        m_audioBars.append(0.08);
    }

    QFileInfo fi(logoPath);
    m_logoUrl = fi.exists() ? QUrl::fromLocalFile(fi.absoluteFilePath()) : QUrl();

    m_collapseTimer->setSingleShot(true);
    m_collapseTimer->setInterval(35000);
    connect(m_collapseTimer, &QTimer::timeout, this, [this]() {
        if (m_state == QStringLiteral("responding") || m_state == QStringLiteral("error")) {
            collapseToIdle();
        }
    });

    connect(m_ws, &SimpleWsClient::textMessageReceived, this, &NotchController::onWsMessage);
    connect(m_ws, &SimpleWsClient::connectedChanged, this, &NotchController::wsConnectedChanged);
    m_ws->connectToUrl(wsUrl);
}

bool NotchController::wsConnected() const {
    return m_ws->connected();
}

QUrl NotchController::stateLogoUrl() const {
    if (!m_customLogoOverride && !m_repoRoot.isEmpty()) {
        QString key = QStringLiteral("idle");
        if (m_state == QStringLiteral("listening")) {
            key = QStringLiteral("listening");
        } else if (m_state == QStringLiteral("thinking") || m_state == QStringLiteral("tool_running")) {
            key = QStringLiteral("thinking");
        } else if (m_state == QStringLiteral("confirm_required")) {
            key = QStringLiteral("confirm");
        } else if (m_state == QStringLiteral("responding")) {
            key = QStringLiteral("answering");
        } else if (m_state == QStringLiteral("error")) {
            key = QStringLiteral("error");
        }
        const QString webpPath = m_repoRoot + QStringLiteral("/assets/states/siri_") + key + QStringLiteral(".webp");
        if (QFileInfo::exists(webpPath)) {
            return QUrl::fromLocalFile(webpPath);
        }
    }
    return m_logoUrl;
}

void NotchController::setHideWhenIdle(bool v) {
    if (m_hideWhenIdle == v) return;
    m_hideWhenIdle = v;
    emit settingsChanged();
}

void NotchController::sendJson(const QJsonObject& obj) {
    m_ws->sendTextMessage(QString::fromUtf8(QJsonDocument(obj).toJson(QJsonDocument::Compact)));
}

void NotchController::toggleListening() {
    if (m_state == QStringLiteral("listening")) {
        stopListening();
    } else if (m_state == QStringLiteral("idle") || m_state == QStringLiteral("responding")) {
        startListening();
    } else {
        collapseToIdle();
    }
}

void NotchController::startListening() {
    m_collapseTimer->stop();
    sendJson(QJsonObject{{QStringLiteral("type"), QStringLiteral("start_listening")},
                         {QStringLiteral("mode"), QStringLiteral("toggle")}});
    // Optimistic preview if daemon hasn't pushed yet
    m_state = QStringLiteral("listening");
    m_statusText = QStringLiteral("Listening...");
    emit stateChanged();
}

void NotchController::stopListening() {
    sendJson(QJsonObject{{QStringLiteral("type"), QStringLiteral("stop_listening")}});
}

void NotchController::showQuickChat() {
    m_collapseTimer->stop();
    if (m_responseMarkdown.isEmpty()) {
        m_responseMarkdown = QStringLiteral("Ask **Woolly Local Hand** anything or run a local inspection.");
        emit responseUpdated();
    }
    m_state = QStringLiteral("responding");
    m_statusText = QStringLiteral("Quick Chat");
    emit stateChanged();
}

void NotchController::submitText(const QString& text) {
    const QString trimmed = text.trimmed();
    if (trimmed.isEmpty()) return;
    m_collapseTimer->stop();
    sendJson(QJsonObject{{QStringLiteral("type"), QStringLiteral("submit_text")},
                         {QStringLiteral("text"), trimmed}});
    m_state = QStringLiteral("thinking");
    m_statusText = QStringLiteral("Thinking...");
    emit stateChanged();
}

void NotchController::sendConfirmDecision(bool approved, const QString& password) {
    QJsonObject obj{
        {QStringLiteral("type"), QStringLiteral("confirm_decision")},
        {QStringLiteral("request_id"), m_confirmRequestId},
        {QStringLiteral("approved"), approved}
    };
    if (approved && !password.isEmpty()) {
        obj.insert(QStringLiteral("password"), password);
    }
    sendJson(obj);
    m_state = approved ? QStringLiteral("tool_running") : QStringLiteral("thinking");
    m_statusText = approved ? QStringLiteral("Approved — executing...") : QStringLiteral("Denied by user");
    emit stateChanged();
}

void NotchController::collapseToIdle() {
    m_collapseTimer->stop();
    if (m_state == QStringLiteral("listening") || m_state == QStringLiteral("confirm_required")) {
        sendJson(QJsonObject{{QStringLiteral("type"), QStringLiteral("cancel_turn")}});
    }
    m_state = QStringLiteral("idle");
    m_statusText = QStringLiteral("Ready");
    emit stateChanged();
}

void NotchController::toggleOfflineLock() {
    m_offlineOnlyLock = !m_offlineOnlyLock;
    sendJson(QJsonObject{{QStringLiteral("type"), QStringLiteral("toggle_offline_lock")},
                         {QStringLiteral("enabled"), m_offlineOnlyLock}});
    emit stateChanged();
    emit offlineLockTrayChanged(m_offlineOnlyLock);
}

void NotchController::playGreeting() {
    sendJson(QJsonObject{{QStringLiteral("type"), QStringLiteral("play_greeting")}});
}

void NotchController::openAuditLog() {
    const QString path = m_repoRoot + QStringLiteral("/data/agent_memory/audit.jsonl");
    QDesktopServices::openUrl(QUrl::fromLocalFile(path));
}

void NotchController::openVoiceStudio() {
    QDesktopServices::openUrl(QUrl(QStringLiteral("http://127.0.0.1:8765")));
}

void NotchController::onWsMessage(const QString& raw) {
    const QJsonDocument doc = QJsonDocument::fromJson(raw.toUtf8());
    if (!doc.isObject()) return;
    const QJsonObject obj = doc.object();
    const QString type = obj.value(QStringLiteral("type")).toString();

    if (type == QStringLiteral("state_changed")) {
        m_state = obj.value(QStringLiteral("state")).toString(QStringLiteral("idle"));
        m_mode = obj.value(QStringLiteral("mode")).toString(QStringLiteral("offline_local"));
        m_brainProvider = obj.value(QStringLiteral("brain_provider")).toString(QStringLiteral("none"));
        m_statusText = obj.value(QStringLiteral("status_text")).toString(QStringLiteral("Ready"));
        if (m_state == QStringLiteral("error")) {
            m_errorText = m_statusText.isEmpty() ? QStringLiteral("Command failed") : m_statusText;
            emit errorUpdated();
        }
        if (obj.contains(QStringLiteral("offline_only_lock"))) {
            m_offlineOnlyLock = obj.value(QStringLiteral("offline_only_lock")).toBool(true);
            emit offlineLockTrayChanged(m_offlineOnlyLock);
        }
        if (m_state == QStringLiteral("responding") || m_state == QStringLiteral("error")) {
            m_collapseTimer->start();
        } else {
            m_collapseTimer->stop();
        }
        emit stateChanged();
    } else if (type == QStringLiteral("audio_level")) {
        m_rmsDbfs = obj.value(QStringLiteral("rms_dbfs")).toDouble(-96.0);
        m_partialTranscript = obj.value(QStringLiteral("partial_transcript")).toString();
        const QJsonArray arr = obj.value(QStringLiteral("bars")).toArray();
        if (arr.size() == 12) {
            QVariantList next;
            next.reserve(12);
            for (const auto& v : arr) next.append(v.toDouble(0.05));
            m_audioBars = next;
        }
        emit audioUpdated();
    } else if (type == QStringLiteral("confirm_required")) {
        m_collapseTimer->stop();
        m_state = QStringLiteral("confirm_required");
        m_confirmRequestId = obj.value(QStringLiteral("request_id")).toString();
        m_confirmKind = obj.value(QStringLiteral("kind")).toString();
        m_confirmTier = obj.value(QStringLiteral("tier")).toInt(2);
        m_confirmRiskLabel = obj.value(QStringLiteral("risk_label")).toString();
        m_confirmReason = obj.value(QStringLiteral("reason")).toString();
        m_confirmCommand = obj.value(QStringLiteral("command")).toString();
        m_confirmCwd = obj.value(QStringLiteral("cwd")).toString();
        m_confirmExplanation = obj.value(QStringLiteral("explanation")).toString();
        m_confirmRequiresPassword = obj.value(QStringLiteral("requires_password")).toBool(false);
        emit confirmUpdated();
        emit stateChanged();
    } else if (type == QStringLiteral("response_done")) {
        const QString err = obj.value(QStringLiteral("error")).toString().trimmed();
        const QString md = obj.value(QStringLiteral("markdown")).toString().trimmed();
        if (!err.isEmpty() && md.isEmpty()) {
            m_state = QStringLiteral("error");
            m_errorText = err;
            m_collapseTimer->start();
            emit errorUpdated();
            emit stateChanged();
        } else {
            m_state = QStringLiteral("responding");
            m_responseMarkdown = md.isEmpty() ? err : md;
            m_collapseTimer->start();
            emit responseUpdated();
            emit stateChanged();
        }
    }
}
