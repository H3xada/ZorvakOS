// Copying, moving, renaming and deleting, the way Dolphin does it: with progress
// on the desktop, on every place KDE can reach, and with Undo in the menu.

#pragma once

#include <QJsonValue>
#include <QList>
#include <QObject>
#include <QSet>
#include <QUrl>

#include <functional>

class KJob;
class QWidget;

class Changes : public QObject
{
public:
    Changes(QWidget *window, QObject *parent);

    std::function<void(const QString &)> tell;

    /// Replies when it is done, or after `wait` milliseconds while it goes on; how it ended is news then.
    void start(const QString &operation, const QList<QUrl> &urls, const QUrl &to, const QString &conflict, int wait,
               const std::function<void(const QJsonValue &)> &reply, const std::function<void(const QString &)> &fail);
    /// Ends what agents started, when the owner stops them.
    void cancel();

private:
    QWidget *m_window;
    QSet<KJob *> m_running;
};
