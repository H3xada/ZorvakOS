#include "dialogs.h"

#include "problem.h"

#include <KLocalizedString>

#include <QAbstractButton>
#include <QAccessible>
#include <QApplication>
#include <QComboBox>
#include <QDialog>
#include <QJsonArray>
#include <QLabel>
#include <QLineEdit>
#include <QTextDocumentFragment>
#include <QTimer>

using namespace Qt::StringLiterals;

namespace
{
QString name(QWidget *widget)
{
    if (auto button = qobject_cast<QAbstractButton *>(widget); button && !button->text().isEmpty()) {
        return KLocalizedString::removeAcceleratorMarker(button->text());
    }
    QAccessibleInterface *described = QAccessible::queryAccessibleInterface(widget);
    const QString found = described ? described->text(QAccessible::Name) : QString();
    return KLocalizedString::removeAcceleratorMarker(found.isEmpty() ? widget->toolTip() : found);
}

struct Parts {
    QStringList text;
    QList<QWidget *> fields;
    QList<QAbstractButton *> buttons;
};

Parts parts(QWidget *dialog)
{
    Parts found;
    const auto all = dialog->findChildren<QWidget *>();
    for (QWidget *widget : all) {
        if (!widget->isVisible() || (qobject_cast<QLineEdit *>(widget) && qobject_cast<QComboBox *>(widget->parentWidget()))) {
            continue;
        }
        if (auto label = qobject_cast<QLabel *>(widget)) {
            QString text = QTextDocumentFragment::fromHtml(label->text()).toPlainText().trimmed();
            if (label->buddy() || text.endsWith(u':')) { // other labels may show a file name with & in it
                text = KLocalizedString::removeAcceleratorMarker(text);
            }
            if (!text.isEmpty()) {
                found.text.append(text);
            }
        } else if (auto button = qobject_cast<QAbstractButton *>(widget)) {
            if (button->isCheckable()) {
                found.fields.append(button);
            } else if (!name(button).isEmpty()) {
                found.buttons.append(button);
            }
        } else if (qobject_cast<QLineEdit *>(widget) || qobject_cast<QComboBox *>(widget)) {
            found.fields.append(widget);
        }
    }
    return found;
}

QString fieldName(const Parts &parts, QWidget *field)
{
    const QString found = name(field);
    return found.isEmpty() ? u"field %1"_s.arg(parts.fields.indexOf(field) + 1) : found;
}
}

QWidget *Dialogs::front()
{
    if (QWidget *modal = QApplication::activeModalWidget()) {
        return modal;
    }
    const auto windows = QApplication::topLevelWidgets();
    for (QWidget *window : windows) {
        if (window->isVisible() && qobject_cast<QDialog *>(window)) {
            return window;
        }
    }
    return nullptr;
}

QJsonObject Dialogs::read()
{
    QWidget *dialog = front();
    if (!dialog) {
        return {};
    }
    const Parts found = parts(dialog);
    QJsonArray fields, buttons;
    for (QWidget *field : found.fields) {
        QJsonObject line{{u"name"_s, fieldName(found, field)}};
        if (auto edit = qobject_cast<QLineEdit *>(field)) {
            line[u"value"] = edit->echoMode() == QLineEdit::Normal ? edit->text() : QString();
        } else if (auto choice = qobject_cast<QComboBox *>(field)) {
            line[u"value"] = choice->currentText();
        } else {
            line[u"on"] = qobject_cast<QAbstractButton *>(field)->isChecked();
        }
        fields.append(line);
    }
    for (QAbstractButton *button : found.buttons) {
        buttons.append(name(button));
    }
    return {{u"title"_s, dialog->windowTitle()},
            {u"text"_s, found.text.join(u'\n')},
            {u"fields"_s, fields},
            {u"buttons"_s, buttons}};
}

void Dialogs::answer(const QString &button, const QJsonObject &fields)
{
    QWidget *dialog = front();
    if (!dialog) {
        throw Problem{u"The files app is not asking anything"_s};
    }
    const Parts found = parts(dialog);
    QAbstractButton *press = nullptr;
    QStringList names;
    for (QAbstractButton *one : found.buttons) {
        names.append(name(one));
        if (!press && names.last().compare(button, Qt::CaseInsensitive) == 0) {
            press = one;
        }
    }
    if (!press && !button.isEmpty()) {
        throw Problem{u"There is no button %1; there are: %2"_s.arg(button, names.join(u", "_s))};
    }
    for (auto field = fields.begin(); field != fields.end(); ++field) {
        QWidget *widget = nullptr;
        for (QWidget *one : found.fields) {
            if (!widget && fieldName(found, one).compare(field.key(), Qt::CaseInsensitive) == 0) {
                widget = one;
            }
        }
        const QString value = field.value().toString();
        if (auto edit = qobject_cast<QLineEdit *>(widget)) {
            edit->setText(value);
        } else if (auto choice = qobject_cast<QComboBox *>(widget)) {
            const int index = choice->findText(value, Qt::MatchFixedString);
            if (index < 0 && !choice->isEditable()) {
                throw Problem{u"%1 has no choice %2"_s.arg(field.key(), value)};
            }
            index < 0 ? choice->setEditText(value) : choice->setCurrentIndex(index);
        } else if (auto tick = qobject_cast<QAbstractButton *>(widget)) {
            tick->setChecked(value == u"on" || value == u"true");
        } else {
            throw Problem{u"There is no field %1"_s.arg(field.key())};
        }
    }
    if (press) {
        // Some dialogs check what was filled in first, and only then let the button be pressed.
        auto timer = new QTimer(press);
        timer->callOnTimeout(press, [press, timer, tries = 0]() mutable {
            if (press->isEnabled() || ++tries == 40) {
                timer->deleteLater();
                timer->stop();
                press->click();
            }
        });
        timer->start(50);
    }
}
