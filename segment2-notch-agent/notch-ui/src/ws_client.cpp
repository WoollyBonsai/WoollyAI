#include "ws_client.h"

#include <QCryptographicHash>
#include <QRandomGenerator>
#include <QtEndian>

SimpleWsClient::SimpleWsClient(QObject* parent)
    : QObject(parent)
    , m_socket(new QTcpSocket(this))
    , m_reconnectTimer(new QTimer(this)) {
    connect(m_socket, &QTcpSocket::connected, this, &SimpleWsClient::onSocketConnected);
    connect(m_socket, &QTcpSocket::readyRead, this, &SimpleWsClient::onReadyRead);
    connect(m_socket, &QTcpSocket::disconnected, this, &SimpleWsClient::onSocketDisconnected);
    connect(m_socket, &QTcpSocket::errorOccurred, this, [this](QAbstractSocket::SocketError) {
        if (m_connected) {
            m_connected = false;
            emit connectedChanged(false);
        }
        if (!m_reconnectTimer->isActive()) {
            m_reconnectTimer->start(1500);
        }
    });

    m_reconnectTimer->setSingleShot(true);
    connect(m_reconnectTimer, &QTimer::timeout, this, &SimpleWsClient::tryReconnect);
}

void SimpleWsClient::connectToUrl(const QUrl& url) {
    m_url = url;
    tryReconnect();
}

void SimpleWsClient::tryReconnect() {
    if (m_url.isEmpty()) return;
    if (m_socket->state() != QAbstractSocket::UnconnectedState) {
        m_socket->abort();
    }
    m_handshakeDone = false;
    m_buffer.clear();
    const quint16 port = static_cast<quint16>(m_url.port(8766));
    const QString host = m_url.host().isEmpty() ? QStringLiteral("127.0.0.1") : m_url.host();
    m_socket->connectToHost(host, port);
}

void SimpleWsClient::onSocketConnected() {
    QByteArray nonce(16, 0);
    for (int i = 0; i < 16; ++i) {
        nonce[i] = static_cast<char>(QRandomGenerator::global()->generate() & 0xFF);
    }
    m_secKey = nonce.toBase64();

    const QString path = m_url.path().isEmpty() ? QStringLiteral("/") : m_url.path();
    const QString hostHdr = QStringLiteral("%1:%2").arg(m_url.host(), QString::number(m_url.port(8766)));

    QByteArray req;
    req += "GET " + path.toUtf8() + " HTTP/1.1\r\n";
    req += "Host: " + hostHdr.toUtf8() + "\r\n";
    req += "Upgrade: websocket\r\n";
    req += "Connection: Upgrade\r\n";
    req += "Sec-WebSocket-Key: " + m_secKey + "\r\n";
    req += "Sec-WebSocket-Version: 13\r\n\r\n";
    m_socket->write(req);
}

void SimpleWsClient::onReadyRead() {
    m_buffer.append(m_socket->readAll());

    if (!m_handshakeDone) {
        const int hdrEnd = m_buffer.indexOf("\r\n\r\n");
        if (hdrEnd < 0) return;

        const QByteArray hdr = m_buffer.left(hdrEnd);
        m_buffer.remove(0, hdrEnd + 4);

        if (!hdr.startsWith("HTTP/1.1 101")) {
            m_socket->abort();
            return;
        }
        m_handshakeDone = true;
        m_connected = true;
        emit connectedChanged(true);
    }

    processFrames();
}

void SimpleWsClient::processFrames() {
    while (m_buffer.size() >= 2) {
        const quint8 b0 = static_cast<quint8>(m_buffer[0]);
        const quint8 b1 = static_cast<quint8>(m_buffer[1]);
        const quint8 opcode = b0 & 0x0F;
        const bool masked = (b1 & 0x80) != 0;
        quint64 payloadLen = b1 & 0x7F;
        int offset = 2;

        if (payloadLen == 126) {
            if (m_buffer.size() < offset + 2) return;
            payloadLen = qFromBigEndian<quint16>(reinterpret_cast<const uchar*>(m_buffer.constData() + offset));
            offset += 2;
        } else if (payloadLen == 127) {
            if (m_buffer.size() < offset + 8) return;
            payloadLen = qFromBigEndian<quint64>(reinterpret_cast<const uchar*>(m_buffer.constData() + offset));
            offset += 8;
        }

        if (masked) {
            if (m_buffer.size() < offset + 4) return;
            offset += 4;
        }
        if (static_cast<quint64>(m_buffer.size()) < static_cast<quint64>(offset) + payloadLen) return;

        QByteArray payload = m_buffer.mid(offset, static_cast<int>(payloadLen));
        if (masked) {
            const char* maskKey = m_buffer.constData() + offset - 4;
            for (int i = 0; i < payload.size(); ++i) {
                payload[i] = payload[i] ^ maskKey[i % 4];
            }
        }
        m_buffer.remove(0, offset + static_cast<int>(payloadLen));

        if (opcode == 0x1) {
            emit textMessageReceived(QString::fromUtf8(payload));
        } else if (opcode == 0x8) {
            m_socket->close();
            return;
        } else if (opcode == 0x9) {
            sendFrame(0xA, payload); // Pong
        }
    }
}

void SimpleWsClient::sendTextMessage(const QString& text) {
    if (!m_connected || m_socket->state() != QAbstractSocket::ConnectedState) return;
    sendFrame(0x1, text.toUtf8());
}

void SimpleWsClient::sendFrame(quint8 opcode, const QByteArray& payload) {
    QByteArray frame;
    frame.append(static_cast<char>(0x80 | (opcode & 0x0F)));

    const quint64 len = static_cast<quint64>(payload.size());
    if (len < 126) {
        frame.append(static_cast<char>(0x80 | len));
    } else if (len <= 0xFFFF) {
        frame.append(static_cast<char>(0x80 | 126));
        quint16 be16 = qToBigEndian<quint16>(static_cast<quint16>(len));
        frame.append(reinterpret_cast<const char*>(&be16), 2);
    } else {
        frame.append(static_cast<char>(0x80 | 127));
        quint64 be64 = qToBigEndian<quint64>(len);
        frame.append(reinterpret_cast<const char*>(&be64), 8);
    }

    QByteArray mask(4, 0);
    for (int i = 0; i < 4; ++i) {
        mask[i] = static_cast<char>(QRandomGenerator::global()->generate() & 0xFF);
    }
    frame.append(mask);
    for (int i = 0; i < payload.size(); ++i) {
        frame.append(static_cast<char>(payload[i] ^ mask[i % 4]));
    }
    m_socket->write(frame);
}

void SimpleWsClient::onSocketDisconnected() {
    m_handshakeDone = false;
    if (m_connected) {
        m_connected = false;
        emit connectedChanged(false);
    }
    emit disconnected();
    m_reconnectTimer->start(1500);
}
