// The dialogs that the files app shows, as data.

#pragma once

#include <QJsonObject>

class QWidget;

namespace Dialogs
{
/// The dialog that waits for an answer, if there is one.
QWidget *front();
QJsonObject read();
/// Fills in fields and presses a button, both by name.
void answer(const QString &button, const QJsonObject &fields);
}
