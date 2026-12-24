// A line of text. Quiet ones explain, the others name.
import QtQuick
import org.kde.kirigami as Kirigami

Text {
    property bool quiet: false

    color: quiet ? Kirigami.Theme.disabledTextColor : Kirigami.Theme.textColor
    font.family: Application.font.family
    font.pixelSize: quiet ? 13 : 15
    wrapMode: Text.Wrap
    textFormat: Text.PlainText
    Accessible.role: Accessible.StaticText
    Accessible.name: text
}
