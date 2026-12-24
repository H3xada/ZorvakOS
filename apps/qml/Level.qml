// A slider with its value. It sends the value when it is let go, not on the way.
import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.Slider {
    id: level

    property string unit

    signal chosen(real value)

    implicitWidth: 280
    implicitHeight: 32
    rightPadding: 64
    snapMode: T.Slider.SnapAlways
    Accessible.role: Accessible.Slider

    onPressedChanged: if (!pressed) chosen(value)
    Keys.onReleased: event => {
        if ([Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down].includes(event.key) && !event.isAutoRepeat)
            chosen(value)
    }

    background: Rectangle {
        y: (level.height - height) / 2
        width: level.availableWidth
        height: 4
        color: Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.25)

        Rectangle {
            width: level.visualPosition * parent.width
            height: parent.height
            color: Kirigami.Theme.textColor
        }
    }
    handle: Rectangle {
        x: level.visualPosition * (level.availableWidth - width)
        y: (level.height - height) / 2
        width: 12
        height: 22
        color: Kirigami.Theme.textColor
        border.width: level.visualFocus ? 2 : 0
        border.color: Kirigami.Theme.highlightColor
    }
    Note {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        text: Number(level.value.toFixed(2)) + level.unit
    }
}
