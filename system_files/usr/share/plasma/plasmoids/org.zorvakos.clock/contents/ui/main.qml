import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid
import org.kde.plasma.workspace.calendar as PlasmaCalendar

PlasmoidItem {
    id: root

    property date now: new Date()

    toolTipMainText: Qt.formatTime(now, Qt.locale().timeFormat(Locale.ShortFormat))
    toolTipSubText: Qt.formatDate(now, Qt.locale(), Locale.LongFormat)

    Timer {
        // Wakes once a minute, just after it begins.
        interval: 60050 - (root.now.getSeconds() * 1000 + root.now.getMilliseconds())
        running: true
        repeat: true
        onTriggered: root.now = new Date()
    }

    compactRepresentation: MouseArea {
        Layout.minimumWidth: row.implicitWidth + 28
        Layout.preferredWidth: Layout.minimumWidth
        hoverEnabled: true
        Accessible.role: Accessible.Button
        Accessible.name: root.toolTipMainText + ", " + root.toolTipSubText
        Accessible.onPressAction: root.expanded = !root.expanded
        onClicked: root.expanded = !root.expanded

        Rectangle {
            anchors.fill: parent
            color: root.expanded || parent.containsMouse ? Kirigami.Theme.alternateBackgroundColor : "transparent"
        }
        RowLayout {
            id: row
            anchors.centerIn: parent
            spacing: 14
            Text {
                text: Qt.formatDate(root.now, "d MMM")
                color: Kirigami.Theme.textColor
                font.family: "JetBrains Mono"
                font.pixelSize: 14
            }
            Text {
                text: root.toolTipMainText
                color: Kirigami.Theme.textColor
                font.family: "JetBrains Mono"
                font.pixelSize: 18
                font.weight: Font.Bold
            }
        }
    }

    fullRepresentation: PlasmaCalendar.MonthView {
        Layout.minimumWidth: 340
        Layout.minimumHeight: 340
        Layout.preferredWidth: 380
        Layout.preferredHeight: 380
        today: root.now
        firstDayOfWeek: Qt.locale().firstDayOfWeek
    }
}
