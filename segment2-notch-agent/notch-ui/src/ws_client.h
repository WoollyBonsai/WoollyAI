#pragma once

#include <QObject>
#include <QTcpSocket>
#include <QTimer>
#include <QUrl>

/**
 * Lightweight RFC 6455 WebSocket text client built strictly on Qt6::Network (QTcpSocket)
 * so zero extra Qt6WebSockets development headers are needed across Linux/Windows/macOS.
 */
class SimpleWsClient : public QObject {
    Q_OBJECT
    Q_PROPERTY(bool connected READ connected NOTIFY connectedChanged)

public:
    explicit SimpleWsClient(QObject* parent = nullptr);

    void connectToUrl(const QUrl& url);
    bool connected() const { return m_connected; }

public slots:
    void sendTextMessage(const QString& text);

signals:
    void connectedChanged(bool connected);
    void textMessageReceived(const QString& message);
    void disconnected();

private slots:
    void onSocketConnected();
    void onReadyRead();
    void onSocketDisconnected();
    void tryReconnect();

private:
    void sendFrame(quint8 opcode, const QByteArray& payload);
    void processFrames();

    QUrl m_url;
    QTcpSocket* m_socket;
    QTimer* m_reconnectTimer;
    QByteArray m_buffer;
    QByteArray m_secKey;
    bool m_handshakeDone = false;
    bool m_connected = false;
};
