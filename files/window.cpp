#include "window.h"

#include "dialogs.h"
#include "problem.h"

#include <KActionCollection>
#include <KDirLister>
#include <KFileItemActions>
#include <KFileItemListProperties>
#include <KLocalizedString>
#include <KMessageWidget>
#include <KXmlGuiWindow>

#include <QAccessible>
#include <QAction>
#include <QApplication>
#include <QDateTime>
#include <QElapsedTimer>
#include <QEvent>
#include <QGraphicsView>
#include <QLineEdit>
#include <QMenu>
#include <QMultiHash>
#include <QSet>
#include <QTabWidget>
#include <QTimer>

using namespace Qt::StringLiterals;

namespace
{
/// Runs one of Dolphin's own slots, and says so if this version does not have it.
template<typename... Arguments>
void run(QObject *object, const char *slot, Arguments &&...arguments)
{
    if (!QMetaObject::invokeMethod(object, slot, Qt::DirectConnection, std::forward<Arguments>(arguments)...)) {
        throw Problem{u"This version of Dolphin has no %1"_s.arg(QLatin1String(slot))};
    }
}

QString plain(QString text)
{
    text = KLocalizedString::removeAcceleratorMarker(text);
    while (text.endsWith(u'…') || text.endsWith(u'.')) {
        text.chop(1);
    }
    return text.trimmed();
}
}

// What a folder view says

View::View(QWidget *view, std::function<void(const QString &)> tell)
    : QObject(view)
    , widget(view)
    , m_tell(std::move(tell))
{
    setObjectName(u"zorvak-view"_s);
    // By name, because Dolphin does not publish these classes.
    connect(view, SIGNAL(selectionChanged(KFileItemList)), SLOT(select(KFileItemList)));
    connect(view, SIGNAL(activated()), SLOT(activate()));
    connect(view, SIGNAL(errorMessage(QString, int)), SLOT(fail(QString, int)));
    connect(view, SIGNAL(operationCompletedMessage(QString)), SLOT(complete(QString)));
    connect(view, SIGNAL(statusBarTextChanged(QString)), SLOT(describe(QString)));
}

View *View::of(QWidget *view)
{
    return view->findChild<View *>(u"zorvak-view"_s, Qt::FindDirectChildrenOnly);
}

void View::select(const KFileItemList &items)
{
    selected = items;
}

void View::activate()
{
    static qint64 order = 0;
    activated = ++order;
}

void View::fail(const QString &message, int)
{
    m_tell(u"The files app reports a problem: %1"_s.arg(message));
}

void View::complete(const QString &message)
{
    m_tell(u"The files app: %1"_s.arg(message));
}

void View::describe(QString text)
{
    summary = text;
}

// The window

Window::Window(QMainWindow *window, QObject *parent)
    : QObject(parent)
    , m_window(window)
    , m_tabs(window->findChild<QTabWidget *>(u"tabWidget"_s))
{
    const auto children = window->findChildren<QWidget *>();
    for (QWidget *child : children) {
        watch(child);
    }
    qApp->installEventFilter(this);
}

bool Window::eventFilter(QObject *object, QEvent *event)
{
    if (event->type() == QEvent::Polish && object->isWidgetType()) {
        watch(static_cast<QWidget *>(object));
    }
    return false;
}

void Window::watch(QWidget *view)
{
    if (view->inherits("DolphinView") && !View::of(view)) {
        new View(view, [this](const QString &text) {
            tell(text);
        });
    }
}

QList<View *> Window::views(QWidget *tab)
{
    QList<View *> found;
    const auto children = tab->findChildren<QWidget *>();
    for (QWidget *child : children) {
        if (child->inherits("DolphinView")) {
            watch(child);
            found.append(View::of(child));
        }
    }
    return found;
}

/// The folder view that commands apply to.
View *Window::view()
{
    const QList<View *> found = m_tabs && m_tabs->currentWidget() ? views(m_tabs->currentWidget()) : QList<View *>();
    if (found.isEmpty()) {
        throw Problem{u"No folder is open in this window"_s};
    }
    View *front = found.first();
    for (View *one : found) {
        front = one->activated > front->activated ? one : front;
    }
    return front;
}

QWidget *Window::container(View *view) const
{
    QWidget *widget = view->widget;
    while (widget && !widget->inherits("DolphinViewContainer")) {
        widget = widget->parentWidget();
    }
    return widget ? widget : view->widget;
}

KDirLister *Window::lister(View *view) const
{
    auto found = view->widget->findChild<KDirLister *>();
    if (!found) {
        throw Problem{u"This version of Dolphin loads folders in another way"_s};
    }
    return found;
}

KFileItemList Window::items(View *view) const
{
    KFileItemList found;
    KDirLister *source = lister(view);
    const auto folders = source->directories(); // more than one when folders are unfolded in the list
    for (const QUrl &folder : folders) {
        found += source->itemsForDir(folder);
    }
    return found;
}

bool Window::isLoading()
{
    return !lister(view())->isFinished();
}

/// The first items in the order in which the person sees them. Items that a filter hides are not in it.
QJsonArray Window::visibleItems(View *view, int limit, int &count) const
{
    QAccessibleInterface *list = nullptr;
    const auto scenes = view->widget->findChildren<QGraphicsView *>();
    for (QGraphicsView *scene : scenes) {
        QAccessibleInterface *whole = QAccessible::queryAccessibleInterface(scene->parentWidget());
        for (int i = 0; !list && whole && i < whole->childCount(); ++i) {
            if (QAccessibleInterface *child = whole->child(i); child && child->role() == QAccessible::List) {
                list = child;
            }
        }
    }
    if (!list) {
        throw Problem{u"This version of Dolphin does not describe its list of files"_s};
    }
    QMultiHash<QString, KFileItem> byName;
    const KFileItemList all = items(view);
    for (const KFileItem &item : all) {
        byName.insert(item.text(), item);
    }
    QSet<QUrl> selected;
    for (const KFileItem &item : std::as_const(view->selected)) {
        selected.insert(item.url());
    }
    QJsonArray found;
    count = list->childCount();
    for (int i = 0; i < std::min(limit, count); ++i) {
        QAccessibleInterface *entry = list->child(i);
        if (!entry) {
            continue;
        }
        const QString name = entry->text(QAccessible::Name);
        const KFileItem item = byName.take(name);
        QJsonObject line{{u"name"_s, name}};
        if (!item.isNull()) {
            line[u"url"] = item.url().toString(QUrl::FullyEncoded);
            line[u"kind"] = item.isLink() ? u"link"_s : item.isDir() ? u"folder"_s : u"file"_s;
            line[u"type"] = item.mimetype();
            if (!item.isDir()) {
                line[u"size"] = qint64(item.size());
            }
            if (const QDateTime time = item.time(KFileItem::ModificationTime); time.isValid()) {
                line[u"modified"] = time.toSecsSinceEpoch();
            }
            if (selected.contains(item.url())) {
                line[u"selected"] = true;
            }
        }
        found.append(line);
    }
    return found;
}

QJsonObject Window::state(int limit)
{
    View *front = view();
    QJsonArray tabs;
    for (int i = 0; i < m_tabs->count(); ++i) {
        QJsonArray folders;
        const QList<View *> inTab = views(m_tabs->widget(i));
        for (View *one : inTab) {
            folders.append(lister(one)->url().toString(QUrl::FullyEncoded));
        }
        tabs.append(QJsonObject{{u"index"_s, i}, {u"folders"_s, folders}, {u"current"_s, i == m_tabs->currentIndex()}});
    }
    QJsonArray selected;
    for (const KFileItem &item : std::as_const(front->selected)) {
        selected.append(item.url().toString(QUrl::FullyEncoded));
    }
    QJsonArray messages;
    const auto shown = container(front)->findChildren<KMessageWidget *>();
    for (KMessageWidget *message : shown) {
        if (message->isVisible() && !message->text().isEmpty()) {
            messages.append(message->text());
        }
    }
    QStringList on;
    if (auto window = qobject_cast<KXmlGuiWindow *>(m_window)) {
        const auto actions = window->actionCollection()->actions();
        for (QAction *action : actions) {
            if (action->isCheckable() && action->isChecked()) {
                on.append(action->objectName());
            }
        }
        on.sort();
    }
    int count = 0;
    const QJsonArray items = visibleItems(front, limit, count);
    QJsonObject state{
        {u"active"_s, m_window->isActiveWindow()},
        {u"title"_s, m_window->windowTitle()},
        {u"folder"_s, lister(front)->url().toString(QUrl::FullyEncoded)},
        {u"tabs"_s, tabs},
        {u"items"_s, items},
        {u"count"_s, count},
        {u"selected"_s, selected},
        {u"on"_s, QJsonArray::fromStringList(on)},
        {u"loading"_s, isLoading()},
    };
    if (!messages.isEmpty()) {
        state[u"messages"] = messages;
    }
    if (!front->summary.isEmpty()) {
        state[u"summary"] = front->summary;
    }
    if (QLineEdit *field = filterField(); field && !field->text().isEmpty()) {
        state[u"filter"] = field->text();
    }
    if (const QJsonObject dialog = Dialogs::read(); !dialog.isEmpty()) {
        state[u"dialog"] = dialog;
    }
    return state;
}

/// The name and address of everything in the folder in front, however much that is.
QJsonArray Window::names()
{
    QJsonArray found;
    const KFileItemList all = items(view());
    for (const KFileItem &item : all) {
        found.append(QJsonArray{item.text(), item.url().toString(QUrl::FullyEncoded)});
    }
    return found;
}

// What can be done

void Window::open(const QUrl &url, bool newTab)
{
    run(m_window, newTab ? "openNewTabAndActivate" : "changeUrl", Q_ARG(QUrl, url));
}

void Window::select(const QList<QUrl> &urls)
{
    View *front = view();
    if (urls.isEmpty()) {
        run(front->widget, "clearSelection");
        return;
    }
    filter(QString()); // Dolphin cannot select what a filter hides
    run(m_window, "openFiles", Q_ARG(QStringList, QUrl::toStringList(urls, QUrl::FullyEncoded)), Q_ARG(bool, false));
}

bool Window::isSelected(const QList<QUrl> &urls)
{
    const QList<QUrl> selected = view()->selected.urlList();
    return QSet<QUrl>(selected.begin(), selected.end()) == QSet<QUrl>(urls.begin(), urls.end());
}

QLineEdit *Window::filterField()
{
    const auto widgets = container(view())->findChildren<QWidget *>();
    for (QWidget *widget : widgets) {
        if (widget->inherits("FilterBar")) {
            return widget->findChild<QLineEdit *>();
        }
    }
    return nullptr;
}

void Window::filter(const QString &text)
{
    QLineEdit *field = filterField();
    if (!field) {
        throw Problem{u"This version of Dolphin has no filter bar"_s};
    }
    if (field->text() != text) {
        run(container(view()), "setFilterBarVisible", Q_ARG(bool, !text.isEmpty()));
        field->setText(text);
    }
}

void Window::tab(int index, bool close)
{
    if (index < 0 || index >= m_tabs->count()) {
        throw Problem{u"There is no tab %1"_s.arg(index)};
    }
    if (close && m_tabs->count() == 1) {
        throw Problem{u"This is the only tab; the command file_quit closes the window"_s};
    }
    run(m_tabs, close ? "closeTab" : "activateTab", Q_ARG(int, index));
}

/// Everything in the menus, also what depends on the selected items, such as extracting an archive.
QList<Window::Command> Window::allCommands()
{
    QList<Command> found;
    QSet<QAction *> seen;
    const std::function<void(const QList<QAction *> &, const QString &)> collect = [&](const QList<QAction *> &actions, const QString &path) {
        for (QAction *action : actions) {
            if (action->isSeparator() || seen.contains(action) || !action->isEnabled()) {
                continue;
            }
            seen.insert(action);
            const QString text = path + plain(action->text());
            if (QMenu *menu = action->menu()) {
                Q_EMIT menu->aboutToShow(); // menus are filled in when they open
                collect(menu->actions(), text + u" > "_s);
            } else {
                found.append({action->objectName(), text, action});
            }
        }
    };
    if (auto window = qobject_cast<KXmlGuiWindow *>(m_window)) {
        collect(window->actionCollection()->actions(), QString());
    }
    View *front = view();
    KFileItemList chosen = front->selected;
    if (chosen.isEmpty()) {
        chosen.append(lister(front)->rootItem().isNull() ? KFileItem(lister(front)->url()) : lister(front)->rootItem());
    }
    m_forItems = std::make_unique<QMenu>();
    auto forItems = new KFileItemActions(m_forItems.get());
    forItems->setParentWidget(m_window);
    forItems->setItemListProperties(KFileItemListProperties(chosen));
    forItems->insertOpenWithActionsTo(nullptr, m_forItems.get(), {});
    forItems->addActionsTo(m_forItems.get());
    collect(m_forItems->actions(), QString());
    return found;
}

QJsonArray Window::commands()
{
    QJsonArray found;
    const QList<Command> all = allCommands();
    for (const Command &command : all) {
        QJsonObject line{{u"name"_s, command.name}, {u"text"_s, command.text}};
        if (command.action->isCheckable()) {
            line[u"on"] = command.action->isChecked();
        }
        if (!command.action->shortcut().isEmpty()) {
            line[u"keys"] = command.action->shortcut().toString();
        }
        found.append(line);
    }
    return found;
}

void Window::command(const QString &name)
{
    const QList<Command> all = allCommands();
    const std::function<bool(const Command &)> matches[] = {
        [&](const Command &c) { return c.name == name; },
        [&](const Command &c) { return c.text.compare(plain(name), Qt::CaseInsensitive) == 0; },
        [&](const Command &c) { return c.text.section(u" > "_s, -1).compare(plain(name), Qt::CaseInsensitive) == 0; },
        [&](const Command &c) { return c.text.contains(plain(name), Qt::CaseInsensitive); },
    };
    for (const auto &match : matches) {
        QList<Command> found;
        std::copy_if(all.begin(), all.end(), std::back_inserter(found), match);
        if (found.size() == 1) {
            // Later, because a command that opens a dialog only returns once that is closed.
            QTimer::singleShot(0, found[0].action, &QAction::trigger);
            return;
        }
        if (!found.isEmpty()) {
            QStringList names;
            for (const Command &one : std::as_const(found)) {
                names.append(one.name.isEmpty() ? one.text : u"%1 (%2)"_s.arg(one.name, one.text));
            }
            throw Problem{u"%1 commands match %2: %3"_s.arg(found.size()).arg(name, names.join(u", "_s))};
        }
    }
    throw Problem{u"No command that can be used now matches %1"_s.arg(name)};
}
