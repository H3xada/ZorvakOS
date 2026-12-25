// The ZorvakOS Settings, Store, Skills and Time machine apps: windows for people on the
// same actions that agents use. The name it is started by says which one opens.

#include <QDir>
#include <QFileInfo>
#include <QGuiApplication>
#include <QIcon>
#include <QLocalServer>
#include <QLocalSocket>
#include <QQmlApplicationEngine>
#include <QQuickWindow>

#include <algorithm>
#include <iterator>

namespace
{
// Hands the page to a window that is already open, if there is one.
bool handOver(const QString &socket, const QString &page)
{
    QLocalSocket line;
    line.connectToServer(socket);
    if (!line.waitForConnected(500))
        return false;
    const QByteArray token = qgetenv("XDG_ACTIVATION_TOKEN");
    line.write(page.toUtf8() + '\t' + token + '\n');
    line.waitForBytesWritten(1000);
    line.disconnectFromServer();
    return true;
}
}

int main(int argc, char *argv[])
{
    struct App { QString name, title; const char *window; };
    const App apps[] = {{QStringLiteral("zorvak-settings"), QStringLiteral("Settings"), "Settings"},
                        {QStringLiteral("zorvak-store"), QStringLiteral("Store"), "Store"},
                        {QStringLiteral("zorvak-skills"), QStringLiteral("Skills"), "Skills"},
                        {QStringLiteral("zorvak-timeline"), QStringLiteral("Time machine"), "Timeline"}};
    const QString called = QFileInfo(QString::fromLocal8Bit(argv[0])).fileName();
    const App *chosen = std::find_if(std::begin(apps), std::end(apps), [&](const App &a) { return a.name == called; });
    const auto &[name, title, window_file] = chosen == std::end(apps) ? apps[0] : *chosen;
    if (argc > 1 && qstrcmp(argv[1], "--check") == 0)
        return 0; // everything it is linked to was found

    QGuiApplication app(argc, argv);
    app.setApplicationName(name);
    app.setDesktopFileName(name);
    app.setApplicationDisplayName(title);
    app.setWindowIcon(QIcon::fromTheme(name));

    const QString page = app.arguments().value(1);
    const QString socket = qEnvironmentVariable("XDG_RUNTIME_DIR", QDir::tempPath()) + '/' + name + QStringLiteral(".sock");
    if (handOver(socket, page))
        return 0;

    QQmlApplicationEngine engine;
    engine.setInitialProperties({{QStringLiteral("page"), page}});
    engine.loadFromModule("Zorvak", window_file);
    if (engine.rootObjects().isEmpty())
        return 1;
    auto *root = qobject_cast<QQuickWindow *>(engine.rootObjects().constFirst());

    QLocalServer server;
    server.setSocketOptions(QLocalServer::UserAccessOption);
    QLocalServer::removeServer(socket);
    server.listen(socket);
    QObject::connect(&server, &QLocalServer::newConnection, &app, [&server, root] {
        QLocalSocket *line = server.nextPendingConnection();
        QObject::connect(line, &QLocalSocket::disconnected, line, &QObject::deleteLater);
        QObject::connect(line, &QLocalSocket::readyRead, root, [line, root] {
            if (!line->canReadLine())
                return;
            const QList<QByteArray> parts = line->readLine().trimmed().split('\t');
            if (!parts.value(0).isEmpty())
                QMetaObject::invokeMethod(root, "show_page", QVariant(QString::fromUtf8(parts.value(0))));
            if (!parts.value(1).isEmpty())
                qputenv("XDG_ACTIVATION_TOKEN", parts.value(1));
            root->show();
            root->raise();
            root->requestActivate();
        });
    });
    return app.exec();
}
