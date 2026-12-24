// The apps' line to agentd, the control service. Whatever a person does in the
// apps is the same action that an agent would use.
#pragma once

#include <QFileInfo>
#include <QFileSystemWatcher>
#include <QJSEngine>
#include <QJSValue>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonValue>
#include <QLocalSocket>
#include <QObject>
#include <QProcess>
#include <QtQml/qqmlregistration.h>

class Agentd : public QObject
{
    Q_OBJECT
    QML_ELEMENT
    QML_SINGLETON

public:
    explicit Agentd(QObject *parent = nullptr)
        : QObject(parent)
        , m_socket(qEnvironmentVariable("AGENTD_SOCKET", QStringLiteral("/run/agentd/agentd.sock")))
        , m_changes(QFileInfo(m_socket).path() + QStringLiteral("/changed"))
    {
        // agentd writes to this file whenever an agent or an app changed something.
        connect(&m_watcher, &QFileSystemWatcher::fileChanged, this, &Agentd::changed);
        connect(&m_watcher, &QFileSystemWatcher::directoryChanged, this, &Agentd::watch);
        m_watcher.addPath(QFileInfo(m_socket).path());
        watch();
    }

    // Carries out an action and calls done(result, error), with an empty error when it went well.
    Q_INVOKABLE void ask(const QString &action, const QJsonObject &args, const QJSValue &done)
    {
        auto *line = new QLocalSocket(this);
        auto finish = [this, line, done](const QJsonValue &result, const QString &error) {
            line->disconnect(this);
            line->deleteLater();
            if (QJSEngine *engine = qjsEngine(this); engine && done.isCallable()) {
                const QJSValue answer = done.call({engine->toScriptValue(result.toVariant()), error});
                if (answer.isError())
                    qWarning() << answer.toString() << answer.property(QStringLiteral("stack")).toString();
            }
        };
        connect(line, &QLocalSocket::connected, this, [line, action, args] {
            const QJsonObject request{{QStringLiteral("action"), action},
                                      {QStringLiteral("args"), args},
                                      {QStringLiteral("agent"), QStringLiteral("owner")},
                                      {QStringLiteral("via"), QStringLiteral("app")}};
            line->write(QJsonDocument(request).toJson(QJsonDocument::Compact) + '\n');
        });
        connect(line, &QLocalSocket::readyRead, this, [line, finish] {
            if (!line->canReadLine())
                return;
            const QJsonObject reply = QJsonDocument::fromJson(line->readLine()).object();
            const bool ok = reply.value(QStringLiteral("ok")).toBool();
            finish(reply.value(QStringLiteral("result")),
                   ok ? QString() : reply.value(QStringLiteral("error")).toString(QStringLiteral("No answer")));
        });
        connect(line, &QLocalSocket::errorOccurred, this, [finish](QLocalSocket::LocalSocketError error) {
            finish({}, error == QLocalSocket::SocketAccessError
                       ? tr("Only administrators of this computer can use this.")
                       : tr("The control service of ZorvakOS does not answer."));
        });
        line->connectToServer(m_socket);
    }

    // Opens a program from the menu. The app starts it itself, so that stopping the agents does not end it.
    Q_INVOKABLE void open(const QString &menuFile)
    {
        QProcess::startDetached(QStringLiteral("gio"), {QStringLiteral("launch"), menuFile});
    }

    Q_INVOKABLE void openKdePage(const QString &page)
    {
        QProcess::startDetached(QStringLiteral("systemsettings"), {page});
    }

Q_SIGNALS:
    void changed();

private:
    void watch()
    {
        if (!m_watcher.files().contains(m_changes) && QFileInfo::exists(m_changes)) {
            m_watcher.addPath(m_changes);
            Q_EMIT changed();
        }
    }

    const QString m_socket;
    const QString m_changes;
    QFileSystemWatcher m_watcher;
};
