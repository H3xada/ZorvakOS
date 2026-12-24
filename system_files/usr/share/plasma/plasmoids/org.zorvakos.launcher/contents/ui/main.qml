import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    Plasmoid.icon: "zorvakos"
    toolTipMainText: i18n("Open anything")
    toolTipSubText: ""
    hideOnWindowDeactivate: true
    preferredRepresentation: compactRepresentation

    compactRepresentation: MouseArea {
        id: button
        Layout.minimumWidth: 66
        Layout.preferredWidth: 66
        hoverEnabled: true
        Accessible.role: Accessible.Button
        Accessible.name: i18n("Launcher")
        Accessible.onPressAction: root.expanded = !root.expanded
        onClicked: root.expanded = !root.expanded

        Rectangle {
            readonly property real gap: button.mapToItem(null, 0, 0).x // what the bar keeps free at its end
            anchors.fill: parent
            anchors.leftMargin: gap < 10 ? -gap : 0
            color: root.expanded || button.containsMouse ? Qt.lighter(Kirigami.Theme.focusColor, 1.15) : Kirigami.Theme.focusColor
        }
        Kirigami.Icon {
            anchors.centerIn: parent
            width: 30
            height: 30
            source: "zorvakos"
        }
    }

    fullRepresentation: Launcher {
        Layout.minimumWidth: 640
        Layout.minimumHeight: 560
        Layout.preferredWidth: 640
        Layout.preferredHeight: 560
        open: root.expanded
        onFinished: root.expanded = false
    }
}
