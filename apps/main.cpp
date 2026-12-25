// The ZorvakOS Settings, Store, Skills and Time machine apps and the agent home: windows for
// people on the same actions that agents use. The name it is started by says which one it is.

#include <QDir>
#include <QFileInfo>
#include <QGuiApplication>
#include <QIcon>
#include <QLocalServer>
#include <QLocalSocket>
#include <QQmlApplicationEngine>
#include <QQuickWindow>
#include <QStandardPaths>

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

struct App {
    QString name;
    const char *title;
    const char *page;
};

App startedAs(const QString &name)
{
    if (name == QLatin1String("zorvak-store"))
        return {name, "Store", "Store"};
    if (name == QLatin1String("zorvak-skills"))
        return {name, "Skills", "Skills"};
    if (name == QLatin1String("zorvak-agent-home"))
        return {name, "Agent home", "AgentHome"};
    if (name == QLatin1String("zorvak-timeline"))
        return {name, "Time machine", "Timeline"};
    return {QStringLiteral("zorvak-settings"), "Settings", "Settings"};
}

// The agent home opens by itself once, at the first sign-in of an account.
bool wasOpenBefore(const QString &name)
{
    const QString folder = QStandardPaths::writableLocation(QStandardPaths::GenericStateLocation) + QStringLiteral("/zorvakos");
    QFile mark(folder + '/' + name + QStringLiteral("-opened"));
    if (mark.exists())
        return true;
    QDir().mkpath(folder);
    if (!mark.open(QIODevice::WriteOnly))
        qWarning() << "Could not remember that" << name << "was open:" << mark.errorString();
    return false;
}
}

int main(int argc, char *argv[])
{
    const App started = startedAs(QFileInfo(QString::fromLocal8Bit(argv[0])).fileName());
    const QString &name = started.name;
    if (argc > 1 && qstrcmp(argv[1], "--check") == 0)
        return 0; // everything it is linked to was found
    const bool byItself = argc > 1 && qstrcmp(argv[1], "--first-time") == 0;
    if (name == QLatin1String("zorvak-agent-home") && wasOpenBefore(name) && byItself)
        return 0; // before anything is loaded, because this runs at every sign-in

    QGuiApplication app(argc, argv);
    app.setApplicationName(name);
    app.setDesktopFileName(name);
    app.setApplicationDisplayName(QString::fromLatin1(started.title));
    app.setWindowIcon(QIcon::fromTheme(name));

    QString page = app.arguments().value(1);
    if (byItself)
        page.clear();
    const QString socket = qEnvironmentVariable("XDG_RUNTIME_DIR", QDir::tempPath()) + '/' + name + QStringLiteral(".sock");
    if (handOver(socket, page))
        return 0;

    QQmlApplicationEngine engine;
    engine.setInitialProperties({{QStringLiteral("page"), page}});
    engine.loadFromModule("Zorvak", started.page);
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
