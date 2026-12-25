import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

// The one main button of a window or panel. Use it once, for what matters most.
T.Button {
    id: button

    property bool plain: false // grey, for a choice next to others

    implicitHeight: 50
    implicitWidth: label.implicitWidth + 48
    font.pixelSize: 17
    font.weight: Font.Bold
    hoverEnabled: true
    opacity: enabled ? 1 : 0.5
    Accessible.name: text

    background: CutBox {
        color: button.plain ? (button.down || button.hovered ? Qt.lighter(Kirigami.Theme.highlightColor, 1.3) : Kirigami.Theme.highlightColor)
            : button.down ? Qt.darker(Kirigami.Theme.focusColor, 1.35) : button.hovered ? Qt.lighter(Kirigami.Theme.focusColor, 1.15) : Kirigami.Theme.focusColor
        lineColor: button.visualFocus ? Kirigami.Theme.textColor : "transparent"
        lineWidth: 2
    }
    contentItem: Text {
        id: label
        text: button.text
        font: button.font
        color: button.plain ? Kirigami.Theme.textColor : "white"
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
}
