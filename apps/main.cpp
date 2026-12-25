// The ZorvakOS Settings, Store and Skills apps: windows for people on the same
// actions that agents use. The name it is started by says which one it is.

#include <QDir>
#include <QFileInfo>
#include <QGuiApplication>
#include <QIcon>
#include <QLocalServer>
#include <QLocalSocket>
#include <QQmlApplicationEngine>
#include <QQuickWindow>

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
    QString name = QFileInfo(QString::fromLocal8Bit(argv[0])).fileName();
    QString window = QStringLiteral("Settings");
    if (name == QLatin1String("zorvak-store"))
        window = QStringLiteral("Store");
    else if (name == QLatin1String("zorvak-skills"))
        window = QStringLiteral("Skills");
    else
        name = QStringLiteral("zorvak-settings");
    if (argc > 1 && qstrcmp(argv[1], "--check") == 0)
        return 0; // everything it is linked to was found

    QGuiApplication app(argc, argv);
    app.setApplicationName(name);
    app.setDesktopFileName(name);
    app.setApplicationDisplayName(window);
    app.setWindowIcon(QIcon::fromTheme(name));

    const QString page = app.arguments().value(1);
    const QString socket = qEnvironmentVariable("XDG_RUNTIME_DIR", QDir::tempPath()) + '/' + name + QStringLiteral(".sock");
    if (handOver(socket, page))
        return 0;

    QQmlApplicationEngine engine;
    engine.setInitialProperties({{QStringLiteral("page"), page}});
    engine.loadFromModule("Zorvak", window);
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
