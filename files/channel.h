// The socket through which agentd controls the window: one JSON object per line each way.

#pragma once

#include <QJsonObject>
#include <QLocalServer>
#include <QMainWindow>
#include <QUrl>

#include <functional>

class Changes;
class Window;

class Channel : public QObject
{
public:
    explicit Channel(QMainWindow *window);

private:
    void answer(QLocalSocket *client, const QJsonObject &request);
    void settle(int quiet, const std::function<void()> &done);
    void select(const QList<QUrl> &urls, int tries, const std::function<void()> &done);
    void tell(const QString &text);

    QLocalServer m_server;
    Window *m_window;
    Changes *m_changes;
};
