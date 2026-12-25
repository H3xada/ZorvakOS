import QtQuick
import QtQuick.Templates as T

T.Button {
    id: button

    required property real unit

    anchors.verticalCenter: parent ? parent.verticalCenter : undefined
    implicitWidth: label.implicitWidth
    implicitHeight: 40 * unit
    hoverEnabled: true
    Accessible.name: text

    contentItem: Text {
        id: label
        text: button.text
        color: button.hovered || button.visualFocus ? "#ff5a6a" : "#efece8"
        font.pixelSize: 17 * button.unit
        font.weight: Font.DemiBold
        verticalAlignment: Text.AlignVCenter
        Rectangle {
            y: parent.height / 2 + 11 * button.unit
            width: parent.width
            height: 1.5
            color: "#e5132b"
        }
    }
}
