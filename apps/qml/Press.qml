// A button. The main one of a page is filled, dangerous ones are red text.
import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.Button {
    id: button

    property bool main: false
    property bool danger: false

    implicitWidth: Math.max(88, words.implicitWidth + 32)
    implicitHeight: 38
    padding: 8
    opacity: enabled ? 1 : 0.45
    font.pixelSize: 15
    hoverEnabled: true
    Accessible.name: text

    contentItem: Text {
        id: words
        text: button.text
        textFormat: Text.PlainText
        font.family: Application.font.family
        font.pixelSize: button.font.pixelSize
        font.weight: Font.DemiBold
        elide: Text.ElideRight
        color: button.main ? Kirigami.Theme.highlightedTextColor
             : button.danger ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.textColor
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }
    background: CutBox {
        cut: Math.min(12, button.height / 3)
        thick: button.main && !button.visualFocus ? 0 : 1.5
        line: button.visualFocus ? Kirigami.Theme.textColor
            : Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.25)
        fill: button.main ? (button.down || button.hovered ? Qt.lighter(Kirigami.Theme.highlightColor, 1.15) : Kirigami.Theme.highlightColor)
            : button.down || button.hovered ? Kirigami.Theme.alternateBackgroundColor : "transparent"
    }
}
