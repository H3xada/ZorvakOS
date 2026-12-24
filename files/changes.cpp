#include "changes.h"

#include "problem.h"

#include <KIO/CopyJob>
#include <KIO/DeleteJob>
#include <KIO/EmptyTrashJob>
#include <KIO/FileUndoManager>
#include <KIO/MkpathJob>
#include <KIO/RestoreJob>
#include <KJobWidgets>

#include <QJsonObject>
#include <QTimer>

#include <memory>

using namespace Qt::StringLiterals;
using KIO::FileUndoManager;

Changes::Changes(QWidget *window, QObject *parent)
    : QObject(parent)
    , m_window(window)
{
}

void Changes::start(const QString &operation, const QList<QUrl> &urls, const QUrl &to, const QString &conflict, int wait,
                    const std::function<void(const QJsonValue &)> &reply, const std::function<void(const QString &)> &fail)
{
    const KIO::JobFlags flags = conflict == u"replace" ? KIO::Overwrite : KIO::DefaultFlags;
    FileUndoManager *undo = FileUndoManager::self();
    KIO::Job *job = nullptr;
    KIO::CopyJob *copy = nullptr;
    if (operation == u"copy") {
        job = copy = KIO::copy(urls, to, flags);
    } else if (operation == u"move") {
        job = copy = KIO::move(urls, to, flags);
    } else if (operation == u"link") {
        job = copy = KIO::link(urls, to, flags);
    } else if (operation == u"rename") {
        job = copy = KIO::moveAs(urls.value(0), to, flags);
    } else if (operation == u"trash") {
        job = copy = KIO::trash(urls);
    } else if (operation == u"delete") {
        job = KIO::del(urls);
    } else if (operation == u"new_folder") {
        job = KIO::mkpath(to);
        undo->recordJob(FileUndoManager::Mkpath, {}, to, job);
    } else if (operation == u"restore") {
        job = KIO::restoreFromTrash(urls);
    } else if (operation == u"empty_trash") {
        job = KIO::emptyTrash();
    } else {
        throw Problem{u"Unknown operation: %1"_s.arg(operation)};
    }
    if (copy) {
        copy->setAutoSkip(conflict == u"skip");
        copy->setAutoRename(conflict == u"keep_both");
        undo->recordCopyJob(copy);
    }
    if (conflict == u"ask") {
        KJobWidgets::setWindow(job, m_window);
    } else {
        job->setUiDelegate(nullptr); // problems go to the agent instead of into a dialog
    }
    m_running.insert(job);
    auto replied = std::make_shared<bool>(false);
    connect(job, &KJob::result, this, [=, this] {
        m_running.remove(job);
        const QString problem = job->error() ? job->errorString() : QString();
        if (*replied) {
            tell(problem.isEmpty() ? u"The files app finished: %1"_s.arg(operation)
                                   : u"The files app could not finish %1: %2"_s.arg(operation, problem));
        } else if (problem.isEmpty()) {
            reply(QJsonObject{{u"finished"_s, true}});
        } else {
            fail(problem);
        }
        *replied = true;
    });
    QTimer::singleShot(wait, job, [=] {
        if (!*replied) {
            *replied = true;
            reply(QJsonObject{{u"finished"_s, false}, {u"percent"_s, int(job->percent())}});
        }
    });
}

void Changes::cancel()
{
    const auto running = m_running;
    for (KJob *job : running) {
        job->kill(KJob::EmitResult);
    }
}
