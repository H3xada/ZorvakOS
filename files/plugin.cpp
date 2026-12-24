// ZorvakOS Files is KDE's file manager Dolphin, unchanged, with this plugin in it.
//
// Qt loads the plugin when QT_QPA_GENERIC_PLUGINS names it, which the
// zorvak-files command does. Once Dolphin's window appears, the plugin opens a
// socket that only the person's own account and root can use, and agentd
// controls the window through it. It uses only public interfaces of Qt and KDE,
// and signals, slots and commands that Dolphin has under a name, so it keeps
// working when Dolphin is updated.

#include "channel.h"

#include <QApplication>
#include <QEvent>
#include <QFileInfo>
#include <QGenericPlugin>
#include <QIcon>
#include <QMainWindow>
#include <QTimer>

class Files : public QObject
{
public:
    Files()
    {
        qApp->installEventFilter(this);
    }

    bool eventFilter(QObject *object, QEvent *event) override
    {
        // Dolphin names itself while it starts; this comes after that and before its window shows.
        if (QGuiApplication::desktopFileName() == QLatin1String("org.kde.dolphin")) {
            QGuiApplication::setDesktopFileName(QStringLiteral("zorvak-files"));
            QGuiApplication::setApplicationDisplayName(QStringLiteral("ZorvakOS Files"));
            QGuiApplication::setWindowIcon(QIcon::fromTheme(QStringLiteral("zorvak-files"), QGuiApplication::windowIcon()));
        }
        if (event->type() == QEvent::Show && object->inherits("DolphinMainWindow")) {
            qApp->removeEventFilter(this);
            auto window = qobject_cast<QMainWindow *>(object);
            // Not while it is still being shown.
            QTimer::singleShot(0, window, [window] {
                new Channel(window);
            });
        }
        return false;
    }
};

class FilesPlugin : public QGenericPlugin
{
    Q_OBJECT
    Q_PLUGIN_METADATA(IID QGenericPluginFactoryInterface_iid FILE "zorvakfiles.json")

public:
    QObject *create(const QString &, const QString &) override
    {
        // Programs that Dolphin opens inherit its environment, so they load this too.
        const bool isDolphin = QFileInfo(QCoreApplication::applicationFilePath()).fileName() == QLatin1String("dolphin");
        return isDolphin ? new Files : nullptr;
    }
};

#include "plugin.moc"
