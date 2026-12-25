#include "agentfeed.h"

#include <QDateTime>
#include <QJsonDocument>
#include <QJsonObject>

using namespace Qt::StringLiterals;

namespace
{
constexpr int Again = 3000; // milliseconds until the next try to reach agentd
constexpr int Lingers = 6000; // how long a window stays marked after an agent's last step in it

QString address()
{
    return qEnvironmentVariable("AGENTD_SOCKET", u"/run/agentd/agentd.sock"_s);
}
}

AgentFeed::AgentFeed(QObject *parent)
    : QObject(parent)
{
    m_retry.setSingleShot(true);
    m_retry.setInterval(Again);
    m_settle.setSingleShot(true);
    m_settle.setInterval(Lingers + 100);
    connect(&m_retry, &QTimer::timeout, this, &AgentFeed::follow);
    connect(&m_settle, &QTimer::timeout, this, &AgentFeed::changed);
    connect(&m_socket, &QLocalSocket::connected, this, [this] {
        m_socket.write("{\"action\": \"follow\"}\n");
    });
    connect(&m_socket, &QLocalSocket::readyRead, this, &AgentFeed::read);
    connect(&m_socket, &QLocalSocket::disconnected, this, [this] {
        m_state.clear();
        Q_EMIT changed();
        m_retry.start();
    });
    connect(&m_socket, &QLocalSocket::errorOccurred, this, [this] {
        if (m_socket.state() == QLocalSocket::UnconnectedState) {
            m_retry.start();
        }
    });
    follow();
}

AgentFeed::~AgentFeed()
{
    // The socket reports its own end, when the rest of this is already gone.
    m_socket.disconnect(this);
}

bool AgentFeed::connected() const
{
    return !m_state.isEmpty();
}

void AgentFeed::follow()
{
    if (m_socket.state() == QLocalSocket::UnconnectedState) {
        m_socket.connectToServer(address());
    }
}

void AgentFeed::read()
{
    QByteArray latest;
    while (m_socket.canReadLine()) {
        const QByteArray line = m_socket.readLine().trimmed();
        if (!line.isEmpty()) { // an empty line only asks whether we are still here
            latest = line;
        }
    }
    const auto state = QJsonDocument::fromJson(latest).object();
    if (state.contains("steps"_L1)) {
        m_state = state.toVariantMap();
        m_settle.start();
        Q_EMIT changed();
    }
}

QString AgentFeed::userOf(const QString &caption, const QString &windowClass, bool active) const
{
    if (stopped()) {
        return {};
    }
    const qint64 now = QDateTime::currentMSecsSinceEpoch();
    const auto all = steps();
    for (const auto &entry : all) {
        const auto step = entry.toMap();
        const auto ended = step.value(u"ended"_s);
        if (!ended.isNull() && now - qint64(ended.toDouble() * 1000) > Lingers) {
            continue;
        }
        const auto window = step.value(u"window"_s).toString();
        const bool same = window == "*"_L1
            ? active
            : !window.isEmpty() && (caption.contains(window, Qt::CaseInsensitive) || windowClass.contains(window, Qt::CaseInsensitive));
        if (same) {
            return step.value(u"agent"_s).toString();
        }
    }
    return {};
}

void AgentFeed::send(const QString &action, const QJsonObject &args)
{
    auto *socket = new QLocalSocket(this);
    connect(socket, &QLocalSocket::connected, socket, [socket, action, args] {
        // "cli" with no agent's name is how agentd knows its owner.
        const QJsonObject request{{u"action"_s, action}, {u"args"_s, args}, {u"agent"_s, u"owner"_s}, {u"via"_s, u"cli"_s}};
        socket->write(QJsonDocument(request).toJson(QJsonDocument::Compact) + '\n');
    });
    connect(socket, &QLocalSocket::readyRead, this, [this, socket, action] {
        if (!socket->canReadLine()) {
            return;
        }
        const auto reply = QJsonDocument::fromJson(socket->readLine()).object();
        if (reply.value("ok"_L1).toBool()) {
            Q_EMIT done(action);
        } else {
            Q_EMIT failed(action, reply.value("error"_L1).toString());
        }
        socket->deleteLater();
    });
    connect(socket, &QLocalSocket::errorOccurred, this, [this, socket, action] {
        if (socket->bytesAvailable() == 0) {
            Q_EMIT failed(action, socket->errorString());
            socket->deleteLater();
        }
    });
    socket->connectToServer(address());
}
