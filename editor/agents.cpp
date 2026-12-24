/* The ZorvakOS editor's line to agentd: a plugin for Kate.
 *
 * It answers on $XDG_RUNTIME_DIR/zorvak-editor-PID.sock, which only the
 * person's own account and root can open. Each line is one request,
 * {"id": 1, "method": "read", "params": {"file": 3}}, and gets one line back
 * with "result" or "error". Lines with "event" say what the person does.
 *
 * Everything runs between two key presses of the person, so an edit never
 * meets half of another one. Edits go through Kate's own undo.
 */

#include <KPluginFactory>
#include <KTextEditor/Application>
#include <KTextEditor/Document>
#include <KTextEditor/Editor>
#include <KTextEditor/MainWindow>
#include <KTextEditor/Plugin>
#include <KTextEditor/View>
#include <QAction>
#include <QCoreApplication>
#include <QDir>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLocalServer>
#include <QLocalSocket>
#include <QPointer>
#include <QWidget>

using namespace Qt::StringLiterals;
using KTextEditor::Cursor;
using KTextEditor::Document;
using KTextEditor::Range;
using KTextEditor::View;

namespace
{
struct Problem {
    QString text;
};

KTextEditor::Application *app()
{
    return KTextEditor::Editor::instance()->application();
}

QString nameOf(Document *document)
{
    return document->url().isEmpty() ? document->documentName() : document->url().toDisplayString(QUrl::PreferLocalFile);
}

// People and agents count lines and columns from 1.
QJsonArray place(Cursor cursor)
{
    return {cursor.line() + 1, cursor.column() + 1};
}
}

class AgentsPlugin : public KTextEditor::Plugin
{
    Q_OBJECT

public:
    explicit AgentsPlugin(QObject *parent, const QVariantList & = {})
        : KTextEditor::Plugin(parent)
    {
        const QString path = QDir(qEnvironmentVariable("XDG_RUNTIME_DIR")).filePath(u"zorvak-editor-%1.sock"_s.arg(QCoreApplication::applicationPid()));
        QLocalServer::removeServer(path);
        m_server.setSocketOptions(QLocalServer::UserAccessOption);
        connect(&m_server, &QLocalServer::newConnection, this, &AgentsPlugin::connected);
        if (!m_server.listen(path)) {
            qWarning("Agents cannot reach the editor: %ls", qUtf16Printable(m_server.errorString()));
        }
        const auto documents = app()->documents();
        for (Document *document : documents) {
            follow(document);
        }
        connect(app(), &KTextEditor::Application::documentCreated, this, &AgentsPlugin::follow);
        connect(app(), &KTextEditor::Application::documentWillBeDeleted, this, [this](Document *document) {
            if (!document->url().isEmpty()) {
                tell(u"Closed in the editor: "_s + nameOf(document));
            }
            m_numbers.remove(document);
        });
    }

    QObject *createView(KTextEditor::MainWindow *) override
    {
        return nullptr;
    }

private:
    QLocalServer m_server;
    QList<QLocalSocket *> m_clients;
    QHash<Document *, int> m_numbers;
    int m_last = 0;
    bool m_answering = false;

    void follow(Document *document)
    {
        m_numbers.insert(document, ++m_last);
        connect(document, &Document::documentSavedOrUploaded, this, [this](Document *saved) {
            tell(u"Saved in the editor: "_s + nameOf(saved));
        });
        connect(document, &Document::documentUrlChanged, this, [this](Document *opened) {
            if (!opened->url().isEmpty()) {
                tell(u"Opened in the editor: "_s + nameOf(opened));
            }
        });
    }

    void tell(const QString &event)
    {
        if (m_answering) {
            return; // an agent did it and gets an answer
        }
        for (QLocalSocket *client : std::as_const(m_clients)) {
            client->write(QJsonDocument(QJsonObject{{u"event"_s, event}}).toJson(QJsonDocument::Compact) + '\n');
        }
    }

    void connected()
    {
        while (QLocalSocket *client = m_server.nextPendingConnection()) {
            m_clients << client;
            connect(client, &QLocalSocket::disconnected, this, [this, client] {
                m_clients.removeOne(client);
                client->deleteLater();
            });
            connect(client, &QLocalSocket::readyRead, this, [this, client = QPointer(client)] {
                while (client && client->canReadLine()) {
                    answer(client, QJsonDocument::fromJson(client->readLine()).object());
                }
            });
        }
    }

    void answer(QPointer<QLocalSocket> client, const QJsonObject &request)
    {
        QJsonObject reply{{u"id"_s, request[u"id"_s]}};
        const bool before = std::exchange(m_answering, true);
        try {
            reply[u"result"_s] = carryOut(request[u"method"_s].toString(), request[u"params"_s].toObject());
        } catch (const Problem &problem) {
            reply[u"error"_s] = problem.text;
        }
        m_answering = before;
        if (client) { // it may have left while the editor asked the person something
            client->write(QJsonDocument(reply).toJson(QJsonDocument::Compact) + '\n');
        }
    }

    QJsonValue carryOut(const QString &method, const QJsonObject &params)
    {
        if (method == u"list") {
            QJsonArray files;
            const auto documents = app()->documents();
            for (Document *document : documents) {
                files << describe(document);
            }
            return files;
        }
        if (method == u"open") {
            return open(params);
        }
        Document *document = m_numbers.key(params[u"file"_s].toInt(), nullptr);
        if (!document) {
            throw Problem{u"This file is no longer open"_s};
        }
        if (method == u"read") {
            QJsonObject file = describe(document);
            file[u"text"_s] = document->text();
            if (View *view = viewOf(document); view && view->selection()) {
                file[u"selected"_s] = view->selectionText();
            }
            return file;
        }
        if (method == u"edit") {
            return edit(document, params[u"old"_s].toString(), params[u"new"_s].toString(), params[u"every"_s].toBool());
        }
        if (method == u"write") {
            return write(document, params[u"text"_s].toString());
        }
        if (method == u"show") {
            show(document, params);
            return describe(document);
        }
        if (method == u"save") {
            return save(document, params[u"path"_s].toString());
        }
        if (method == u"close") {
            return close(document, params[u"discard"_s].toBool());
        }
        if (method == u"undo" || method == u"redo") {
            View *view = viewOf(document);
            QAction *action = view ? view->action(method == u"undo" ? "edit_undo" : "edit_redo") : nullptr;
            if (!action || !action->isEnabled()) {
                throw Problem{u"There is nothing to %1"_s.arg(method)};
            }
            action->trigger();
            return describe(document);
        }
        throw Problem{u"Unknown method: "_s + method};
    }

    View *viewOf(Document *document) const
    {
        KTextEditor::MainWindow *window = app()->activeMainWindow();
        if (window && window->activeView() && window->activeView()->document() == document) {
            return window->activeView();
        }
        return document->views().value(0);
    }

    QJsonObject describe(Document *document) const
    {
        KTextEditor::MainWindow *window = app()->activeMainWindow();
        View *view = viewOf(document);
        QJsonObject file{
            {u"file"_s, m_numbers.value(document)},
            {u"name"_s, document->documentName()},
            {u"path"_s, document->url().toDisplayString(QUrl::PreferLocalFile)},
            {u"unsaved"_s, document->isModified()},
            {u"read_only"_s, !document->isReadWrite()},
            {u"lines"_s, document->lines()},
            {u"in_front"_s, window && window->activeView() && window->activeView()->document() == document},
        };
        if (view) {
            file[u"cursor"_s] = place(view->cursorPosition());
        }
        return file;
    }

    void show(Document *document, const QJsonObject &params)
    {
        KTextEditor::MainWindow *window = app()->activeMainWindow();
        View *view = window ? window->activateView(document) : nullptr;
        if (!view) {
            throw Problem{u"The editor has no window"_s};
        }
        window->window()->raise();
        window->window()->activateWindow();
        const int line = params[u"line"_s].toInt();
        if (line < 1) {
            return;
        }
        const int last = params[u"to_line"_s].toInt();
        const int from = std::min(line, document->lines()) - 1;
        view->setCursorPosition(Cursor(from, 0));
        if (last >= line) {
            const int to = std::min(last, document->lines()) - 1;
            view->setSelection(Range(from, 0, to, document->lineLength(to)));
        } else {
            view->setSelection(Range::invalid());
        }
    }

    QJsonValue open(const QJsonObject &params)
    {
        const QString path = params[u"path"_s].toString();
        const QUrl url = path.isEmpty() ? QUrl() : QUrl::fromLocalFile(path);
        Document *document = path.isEmpty() ? nullptr : app()->findUrl(url);
        if (!document) {
            document = app()->openUrl(url);
        }
        if (!document) {
            throw Problem{path + u" could not be opened"_s};
        }
        show(document, params);
        return describe(document);
    }

    void checkEditable(Document *document) const
    {
        if (!document->isReadWrite()) {
            throw Problem{nameOf(document) + u" is read-only in the editor"_s};
        }
    }

    QJsonValue edit(Document *document, const QString &old, const QString &text, bool every)
    {
        checkEditable(document);
        const QString now = document->text();
        QList<qsizetype> found;
        for (qsizetype at = old.isEmpty() ? -1 : now.indexOf(old); at >= 0; at = now.indexOf(old, at + old.size())) {
            found << at;
        }
        if (found.isEmpty() || (found.size() > 1 && !every)) {
            throw Problem{u"The old text appears %1 times in %2"_s.arg(found.size()).arg(nameOf(document))};
        }
        {
            Document::EditingTransaction together(document);
            for (auto at = found.crbegin(); at != found.crend(); ++at) { // from the end, so that places stay right
                replace(document, now, *at, old.size(), text);
            }
        }
        QJsonObject file = describe(document);
        file[u"replaced"_s] = found.size();
        return file;
    }

    QJsonValue write(Document *document, const QString &text)
    {
        checkEditable(document);
        // Only what differs is replaced, so the person's cursor stays where it is.
        const QString now = document->text();
        const qsizetype shorter = std::min(now.size(), text.size());
        qsizetype start = 0, end = 0;
        while (start < shorter && now[start] == text[start]) {
            ++start;
        }
        while (end < shorter - start && now[now.size() - 1 - end] == text[text.size() - 1 - end]) {
            ++end;
        }
        Document::EditingTransaction together(document);
        replace(document, now, start, now.size() - start - end, text.mid(start, text.size() - start - end));
        return describe(document);
    }

    static void replace(Document *document, const QString &now, qsizetype start, qsizetype length, const QString &text)
    {
        const auto cursor = [&now](qsizetype offset) {
            const QStringView before = QStringView(now).left(offset);
            return Cursor(before.count(u'\n'), offset - before.lastIndexOf(u'\n') - 1);
        };
        const Range range(cursor(start), cursor(start + length));
        if (!range.isEmpty()) {
            document->removeText(range);
        }
        if (!text.isEmpty()) {
            document->insertText(range.start(), text);
        }
    }

    QJsonValue save(Document *document, const QString &path)
    {
        if (path.isEmpty() && document->url().isEmpty()) {
            throw Problem{u"This text has no file yet; give a path"_s};
        }
        const bool saved = path.isEmpty() ? document->documentSave() : document->saveAs(QUrl::fromLocalFile(path));
        if (!saved || document->isModified()) {
            throw Problem{nameOf(document) + u" was not saved"_s};
        }
        return describe(document);
    }

    QJsonValue close(Document *document, bool discard)
    {
        if (document->isModified()) {
            if (!discard) {
                throw Problem{nameOf(document) + u" has unsaved changes; save it first"_s};
            }
            document->setModified(false);
        }
        const QString name = nameOf(document);
        if (!app()->closeDocument(document)) {
            throw Problem{name + u" was not closed"_s};
        }
        return name;
    }
};

K_PLUGIN_CLASS_WITH_JSON(AgentsPlugin, "agents.json")

#include "agents.moc"
