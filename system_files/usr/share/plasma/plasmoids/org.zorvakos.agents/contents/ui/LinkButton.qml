import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.Button {
    id: link

    implicitWidth: label.implicitWidth + 4
    implicitHeight: 32
    hoverEnabled: true
    font.pixelSize: 15
    font.weight: Font.Bold
    Accessible.name: text

    contentItem: Text {
        id: label
        text: link.text
        font: link.font
        color: link.hovered || link.visualFocus ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.textColor
        verticalAlignment: Text.AlignVCenter

        Rectangle {
            y: parent.height / 2 + parent.font.pixelSize * 0.62
            width: parent.width
            height: 1.5
            color: Kirigami.Theme.focusColor
        }
    }
}
