import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

// The one main button of a window or panel. Use it once, for what matters most.
T.Button {
    id: button

    implicitHeight: 50
    implicitWidth: label.implicitWidth + 48
    font.pixelSize: 17
    font.weight: Font.Bold
    hoverEnabled: true
    Accessible.name: text

    background: CutBox {
        color: button.down ? Qt.darker(Kirigami.Theme.focusColor, 1.35) : button.hovered ? Qt.lighter(Kirigami.Theme.focusColor, 1.15) : Kirigami.Theme.focusColor
        lineColor: button.visualFocus ? Kirigami.Theme.textColor : "transparent"
        lineWidth: 2
    }
    contentItem: Text {
        id: label
        text: button.text
        font: button.font
        color: "white"
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
}
