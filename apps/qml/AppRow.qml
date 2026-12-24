// One program in a list of the store.
import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.ItemDelegate {
    id: row

    required property var app
    property var progress // {step, percent} while it is being worked on
    property bool showVersion: false

    signal install()
    signal open()
    signal update()

    implicitHeight: 76
    leftPadding: 16
    rightPadding: 16
    hoverEnabled: true
    text: app.name
    Accessible.name: app.name
    Accessible.description: app.summary ?? ""

    contentItem: RowLayout {
        spacing: 16

        Kirigami.Icon {
            Layout.preferredWidth: 44
            Layout.preferredHeight: 44
            source: row.app.icon || (row.app.source === "windows" ? "application-x-ms-dos-executable" : "application-x-executable")
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2

            Note {
                Layout.fillWidth: true
                text: row.app.name
                font.weight: Font.DemiBold
                wrapMode: Text.NoWrap
                elide: Text.ElideRight
                Accessible.ignored: true
            }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: row.progress ? row.progress.step + (row.progress.percent >= 0 ? ` ${row.progress.percent}%` : "")
                    : row.app.update ? qsTr("Version %1, %2 is out").arg(row.app.version).arg(row.app.update)
                    : row.showVersion ? row.app.version : row.app.summary ?? ""
                wrapMode: Text.NoWrap
                elide: Text.ElideRight
            }
        }
        Note { text: row.app.source === "windows" ? "Windows" : "Linux"; quiet: true }
        Press {
            visible: !!row.app.update
            enabled: !row.progress
            text: qsTr("Update")
            Accessible.name: qsTr("Update %1").arg(row.app.name)
            onClicked: row.update()
        }
        Press {
            enabled: !row.progress
            text: row.progress ? qsTr("Working") : row.app.installed ? qsTr("Open") : qsTr("Install")
            Accessible.name: `${text} ${row.app.name}`
            onClicked: row.app.installed ? row.open() : row.install()
        }
    }
    background: Rectangle {
        color: row.hovered || row.visualFocus ? Kirigami.Theme.alternateBackgroundColor : "transparent"
        Line { anchors { left: parent.left; right: parent.right; bottom: parent.bottom } }
    }
}
