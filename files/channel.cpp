#include "channel.h"

#include "changes.h"
#include "dialogs.h"
#include "problem.h"
#include "window.h"

#include <QApplication>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLocalSocket>
#include <QPointer>
#include <QStandardPaths>
#include <QTimer>

#include <functional>

namespace
{
constexpr int Look = 30; // milliseconds between looks at whether a folder has loaded
constexpr int LongestLoad = 10'000;

void send(QLocalSocket *client, const QJsonObject &message)
{
    client->write(QJsonDocument(message).toJson(QJsonDocument::Compact) + '\n');
    client->flush();
}

QUrl url(const QJsonValue &address)
{
    // Of the ways to write a path as an address, the one that Dolphin uses, because it compares them.
    const QUrl given(address.toString());
    return given.isLocalFile() ? QUrl::fromLocalFile(given.toLocalFile()) : given;
}

QList<QUrl> urls(const QJsonValue &list)
{
    QList<QUrl> found;
    const QJsonArray addresses = list.toArray();
    for (const QJsonValue &address : addresses) {
        found.append(url(address));
    }
    return found;
}
}

Channel::Channel(QMainWindow *window)
    : QObject(window)
    , m_window(new Window(window, this))
    , m_changes(new Changes(window, this))
{
    m_window->tell = m_changes->tell = [this](const QString &text) {
        tell(text);
    };
    m_server.setSocketOptions(QLocalServer::UserAccessOption);
    connect(&m_server, &QLocalServer::newConnection, this, [this] {
        QLocalSocket *client = m_server.nextPendingConnection();
        connect(client, &QLocalSocket::disconnected, client, &QObject::deleteLater);
        connect(client, &QLocalSocket::readyRead, this, [this, client] {
            while (client->canReadLine()) {
                answer(client, QJsonDocument::fromJson(client->readLine()).object());
            }
        });
    });
    const QString path = QStringLiteral("%1/zorvak-files-%2.sock")
                             .arg(QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation))
                             .arg(QCoreApplication::applicationPid());
    QLocalServer::removeServer(path);
    if (!m_server.listen(path)) {
        qWarning("ZorvakOS Files: agents cannot reach this window: %s", qPrintable(m_server.errorString()));
    }
}

void Channel::tell(const QString &text)
{
    const auto clients = m_server.findChildren<QLocalSocket *>();
    for (QLocalSocket *client : clients) {
        send(client, {{QStringLiteral("event"), text}});
    }
}

/// Goes on once the folder in front has loaded and nothing happened for a while, or a dialog asks something.
void Channel::settle(int quiet, const std::function<void()> &done)
{
    auto timer = new QTimer(this);
    QElapsedTimer started;
    started.start();
    connect(timer, &QTimer::timeout, this, [=, this] {
        const qint64 waited = started.elapsed();
        if ((waited >= quiet && !m_window->isLoading()) || (waited >= Look * 3 && Dialogs::front()) || waited > LongestLoad) {
            timer->stop();
            timer->deleteLater();
            done();
        }
    });
    timer->start(Look);
}

/// Dolphin forgets what to select when it was still showing the folder for the first time, so this looks and tries again.
void Channel::select(const QList<QUrl> &urls, int tries, const std::function<void()> &done)
{
    m_window->select(urls);
    settle(400, [=, this] { // Dolphin reports a selection after 300
        if (tries > 1 && !m_window->isSelected(urls)) {
            select(urls, tries - 1, done);
        } else {
            done();
        }
    });
}

void Channel::answer(QLocalSocket *client, const QJsonObject &request)
{
    const QJsonValue id = request[u"id"];
    const auto reply = [id, client = QPointer(client)](const QJsonValue &result) {
        if (client) {
            send(client, {{QStringLiteral("id"), id}, {QStringLiteral("result"), result}});
        }
    };
    const auto fail = [id, client = QPointer(client)](const QString &problem) {
        if (client) {
            send(client, {{QStringLiteral("id"), id}, {QStringLiteral("error"), problem}});
        }
    };
    const int limit = request[u"limit"].toInt(200);
    const auto replyWithState = [this, reply, limit] {
        reply(m_window->state(limit));
    };
    const QString what = request[u"do"].toString();
    try {
        if (what == u"read") {
            // Right after a change, the folder may still be loading.
            settle(0, replyWithState);
        } else if (what == u"open") {
            m_window->open(url(request[u"url"]), request[u"new_tab"].toBool());
            settle(100, replyWithState);
        } else if (what == u"select") {
            select(urls(request[u"urls"]), 3, replyWithState);
        } else if (what == u"filter") {
            m_window->filter(request[u"text"].toString());
            settle(200, replyWithState);
        } else if (what == u"tab") {
            m_window->tab(request[u"index"].toInt(), request[u"close"].toBool());
            settle(100, replyWithState);
        } else if (what == u"names") {
            reply(m_window->names());
        } else if (what == u"commands") {
            reply(m_window->commands());
        } else if (what == u"command") {
            // A person could not use the menus now either, and quitting would crash Dolphin.
            if (QApplication::activeModalWidget()) {
                throw Problem{QStringLiteral("A dialog is open: %1. Answer it with files_answer first").arg(Dialogs::front()->windowTitle())};
            }
            m_window->command(request[u"name"].toString());
            settle(400, replyWithState);
        } else if (what == u"answer") {
            Dialogs::answer(request[u"button"].toString(), request[u"fields"].toObject());
            settle(300, replyWithState);
        } else if (what == u"change") {
            m_changes->start(request[u"operation"].toString(), urls(request[u"urls"]), url(request[u"to"]),
                             request[u"conflict"].toString(), request[u"wait"].toInt(), reply, fail);
        } else if (what == u"cancel") {
            m_changes->cancel();
            reply(true);
        } else {
            fail(QStringLiteral("Unknown request: %1").arg(what));
        }
    } catch (const Problem &problem) {
        fail(problem.text);
    }
}
