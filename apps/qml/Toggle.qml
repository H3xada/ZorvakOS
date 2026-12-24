import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.Switch {
    id: toggle

    implicitWidth: 52
    implicitHeight: 28
    opacity: enabled ? 1 : 0.45

    indicator: Rectangle {
        anchors.fill: parent
        color: toggle.checked ? Kirigami.Theme.textColor : "transparent"
        border.width: 1.5
        border.color: toggle.checked || toggle.visualFocus ? Kirigami.Theme.textColor : Kirigami.Theme.disabledTextColor

        Rectangle {
            x: toggle.checked ? parent.width - width - 5 : 5
            y: 5
            width: 18
            height: 18
            color: toggle.checked ? Kirigami.Theme.backgroundColor : Kirigami.Theme.disabledTextColor
        }
    }
}
