#pragma once

#include <QJsonObject>
#include <QLocalSocket>
#include <QObject>
#include <QStringList>
#include <QTimer>
#include <QVariant>

// What agents are doing right now, straight from agentd's socket, and the
// owner's buttons: stop, resume and undo. See feed.py for the other end.
class AgentFeed : public QObject
{
    Q_OBJECT
    Q_PROPERTY(bool connected READ connected NOTIFY changed)
    Q_PROPERTY(bool stopped READ stopped NOTIFY changed)
    Q_PROPERTY(QStringList working READ working NOTIFY changed)
    Q_PROPERTY(QVariantList steps READ steps NOTIFY changed)
    Q_PROPERTY(QVariantList asking READ asking NOTIFY changed)
    Q_PROPERTY(QVariantMap undoable READ undoable NOTIFY changed)

public:
    explicit AgentFeed(QObject *parent = nullptr);
    ~AgentFeed() override;

    bool connected() const;
    bool stopped() const { return m_state.value(QStringLiteral("stopped")).toBool(); }
    QStringList working() const { return m_state.value(QStringLiteral("working")).toStringList(); }
    QVariantList steps() const { return m_state.value(QStringLiteral("steps")).toList(); }
    // Questions of agents that wait for the owner, oldest first. See approvals.py.
    QVariantList asking() const { return m_state.value(QStringLiteral("asking")).toList(); }
    QVariantMap undoable() const { return m_state.value(QStringLiteral("undo")).toMap(); }

    // The agent that uses a window at this moment, or nothing.
    Q_INVOKABLE QString userOf(const QString &caption, const QString &windowClass, bool active) const;

    Q_INVOKABLE void stop() { send(QStringLiteral("stop")); }
    Q_INVOKABLE void resume() { send(QStringLiteral("resume")); }
    Q_INVOKABLE void answer(int number, const QString &answer)
    {
        send(QStringLiteral("approval_answer"), {{QStringLiteral("number"), number}, {QStringLiteral("answer"), answer}});
    }
    Q_INVOKABLE void undo() { send(QStringLiteral("undo")); }

Q_SIGNALS:
    void changed();
    void done(const QString &action);
    void failed(const QString &action, const QString &reason);

private:
    void follow();
    void read();
    void send(const QString &action, const QJsonObject &args = {});

    QLocalSocket m_socket;
    QTimer m_retry;
    QTimer m_settle;
    QVariantMap m_state;
};
