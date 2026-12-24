// Dolphin's window as data, and what can be done in it.

#pragma once

#include <KFileItem>

#include <QJsonArray>
#include <QJsonObject>
#include <QMainWindow>
#include <QUrl>

#include <functional>
#include <memory>

class KDirLister;
class QAction;
class QLineEdit;
class QMenu;
class QTabWidget;

/// Remembers what one of Dolphin's folder views says about itself.
class View : public QObject
{
    Q_OBJECT

public:
    View(QWidget *view, std::function<void(const QString &)> tell);
    static View *of(QWidget *view);

    QWidget *const widget;
    KFileItemList selected;
    qint64 activated = 0;
    QString summary;

private Q_SLOTS:
    void select(const KFileItemList &items);
    void activate();
    void fail(const QString &message, int code);
    void complete(const QString &message);
    void describe(QString text);

private:
    std::function<void(const QString &)> m_tell;
};

class Window : public QObject
{
public:
    Window(QMainWindow *window, QObject *parent);

    std::function<void(const QString &)> tell;

    bool isLoading();
    QJsonObject state(int limit);
    QJsonArray names();
    QJsonArray commands();

    void open(const QUrl &url, bool newTab);
    void select(const QList<QUrl> &urls);
    bool isSelected(const QList<QUrl> &urls);
    void filter(const QString &text);
    void tab(int index, bool close);
    void command(const QString &name);

private:
    struct Command {
        QString name, text;
        QAction *action;
    };

    bool eventFilter(QObject *object, QEvent *event) override;
    void watch(QWidget *view);
    QList<View *> views(QWidget *tab);
    View *view();
    QWidget *container(View *view) const;
    KDirLister *lister(View *view) const;
    KFileItemList items(View *view) const;
    QLineEdit *filterField();
    QJsonArray visibleItems(View *view, int limit, int &count) const;
    QList<Command> allCommands();

    QMainWindow *m_window;
    QTabWidget *m_tabs;
    std::unique_ptr<QMenu> m_forItems; // what can be done with the selected items
};
