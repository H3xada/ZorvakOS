// One line of the list of pages at the side.
import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.ItemDelegate {
    id: item

    property bool current: false

    implicitHeight: 42
    leftPadding: 16
    rightPadding: 12
    spacing: 12
    hoverEnabled: true
    Accessible.role: Accessible.PageTab
    Accessible.selected: current

    contentItem: Row {
        spacing: item.spacing

        Kirigami.Icon {
            anchors.verticalCenter: parent.verticalCenter
            width: 22
            height: 22
            source: item.icon.name
            isMask: true
            color: Kirigami.Theme.textColor
        }
        Note {
            anchors.verticalCenter: parent.verticalCenter
            width: item.availableWidth - 34
            text: item.text
            wrapMode: Text.NoWrap
            elide: Text.ElideRight
            font.weight: item.current ? Font.DemiBold : Font.Normal
            Accessible.ignored: true
        }
    }
    background: Rectangle {
        color: item.current || item.hovered || item.visualFocus ? Kirigami.Theme.alternateBackgroundColor : "transparent"

        Rectangle {
            visible: item.current
            width: 3
            height: parent.height
            color: Kirigami.Theme.textColor
        }
    }
}
