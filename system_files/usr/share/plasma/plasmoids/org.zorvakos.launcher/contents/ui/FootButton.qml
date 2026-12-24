import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.Button {
    id: button

    implicitWidth: label.implicitWidth + 28
    implicitHeight: 36
    hoverEnabled: true
    Accessible.name: text

    background: Rectangle {
        color: button.hovered || button.visualFocus ? Kirigami.Theme.highlightColor : "transparent"
    }
    contentItem: Text {
        id: label
        text: button.text
        color: Kirigami.Theme.textColor
        font.pixelSize: 14
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }
}
