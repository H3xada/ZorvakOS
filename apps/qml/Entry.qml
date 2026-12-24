import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.TextField {
    id: entry

    implicitWidth: 280
    implicitHeight: 38
    leftPadding: 12
    rightPadding: 12
    verticalAlignment: Text.AlignVCenter
    font.family: Application.font.family
    font.pixelSize: 15
    color: Kirigami.Theme.textColor
    placeholderTextColor: Kirigami.Theme.disabledTextColor
    selectionColor: Kirigami.Theme.highlightColor
    selectedTextColor: Kirigami.Theme.highlightedTextColor
    selectByMouse: true
    Accessible.name: placeholderText

    background: Rectangle {
        color: Kirigami.Theme.alternateBackgroundColor
        border.width: 1.5
        border.color: entry.activeFocus ? Kirigami.Theme.textColor
            : Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.18)

        Note {
            anchors { left: parent.left; right: parent.right; margins: 12; verticalCenter: parent.verticalCenter }
            visible: entry.text === ""
            text: entry.placeholderText
            quiet: true
            font.pixelSize: 15
            elide: Text.ElideRight
            wrapMode: Text.NoWrap
            Accessible.ignored: true
        }
    }
}
