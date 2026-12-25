import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid
import org.kde.plasma.private.kicker as Kicker
import org.kde.plasma.private.sessions as Sessions

FocusScope {
    id: launcher

    property bool open: false
    signal finished()

    readonly property bool searching: field.text.trim() !== ""

    onOpenChanged: {
        field.clear();
        apps.positionViewAtBeginning();
        apps.currentIndex = 0;
        if (open) {
            field.forceActiveFocus();
        }
    }

    Kicker.RootModel {
        id: menu
        autoPopulate: true
        appletInterface: Plasmoid
        appNameFormat: 0 // the name only
        flat: true
        sorted: true
        showSeparators: false
        showAllApps: true
        showAllAppsCategorized: false
        showRecentApps: false
        showRecentDocs: false
        showPowerSession: false
        showFavoritesPlaceholder: false
    }
    Kicker.RunnerModel {
        id: search
        appletInterface: Plasmoid
        mergeResults: true
        query: field.text
    }
    Sessions.SessionManagement { id: session }

    function start(row) {
        const model = apps.model;
        if (model && row >= 0 && row < apps.count) {
            model.trigger(row, "", null);
            launcher.finished();
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Kirigami.Icon {
                source: "search"
                implicitWidth: 24
                implicitHeight: 24
                isMask: true
                color: Kirigami.Theme.focusColor
            }
            TextInput {
                id: field
                Layout.fillWidth: true
                Layout.preferredHeight: 44
                focus: true
                verticalAlignment: TextInput.AlignVCenter
                color: Kirigami.Theme.textColor
                selectionColor: Kirigami.Theme.highlightColor
                font.pixelSize: 22
                clip: true
                Accessible.role: Accessible.EditableText
                Accessible.name: i18n("Search")
                onTextEdited: apps.currentIndex = 0
                Keys.onReturnPressed: launcher.start(apps.currentIndex)
                Keys.onEnterPressed: launcher.start(apps.currentIndex)
                Keys.onDownPressed: apps.moveCurrentIndexDown()
                Keys.onUpPressed: apps.moveCurrentIndexUp()
                Keys.onEscapePressed: launcher.searching ? field.clear() : launcher.finished()
                Keys.onPressed: event => {
                    if (!launcher.searching && event.key === Qt.Key_Right) {
                        apps.moveCurrentIndexRight();
                        event.accepted = true;
                    } else if (!launcher.searching && event.key === Qt.Key_Left) {
                        apps.moveCurrentIndexLeft();
                        event.accepted = true;
                    }
                }

                Text {
                    anchors.fill: parent
                    visible: field.text === ""
                    text: i18n("Open, find or run anything")
                    font: field.font
                    color: Kirigami.Theme.disabledTextColor
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1.5
            color: Kirigami.Theme.focusColor
        }

        GridView {
            id: apps
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            cellWidth: launcher.searching ? width : Math.floor(width / 2)
            cellHeight: 50
            model: launcher.searching ? (search.count > 0 ? search.modelForRow(0) : null) : (menu.count > 0 ? menu.modelForRow(0) : null)
            Accessible.role: Accessible.List
            Accessible.name: i18n("Programs")
            Controls.ScrollBar.vertical: Controls.ScrollBar {}

            delegate: MouseArea {
                id: entry
                required property int index
                required property var model

                width: apps.cellWidth
                height: apps.cellHeight
                hoverEnabled: true
                Accessible.role: Accessible.ListItem
                Accessible.name: name.text
                Accessible.onPressAction: launcher.start(index)
                onClicked: launcher.start(index)
                onPositionChanged: apps.currentIndex = index

                Rectangle {
                    anchors.fill: parent
                    anchors.rightMargin: 6
                    color: Kirigami.Theme.highlightColor
                    visible: entry.index === apps.currentIndex
                    Rectangle {
                        width: 3
                        height: parent.height
                        color: Kirigami.Theme.focusColor
                    }
                }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 18
                    spacing: 14
                    Kirigami.Icon {
                        source: entry.model.decoration
                        implicitWidth: 28
                        implicitHeight: 28
                    }
                    Text {
                        id: name
                        Layout.fillWidth: true
                        text: entry.model.display ?? ""
                        textFormat: Text.PlainText
                        color: Kirigami.Theme.textColor
                        font.pixelSize: 15
                        elide: Text.ElideRight
                    }
                    Text {
                        visible: launcher.searching && text !== ""
                        Layout.maximumWidth: 240
                        text: entry.model.description ?? ""
                        textFormat: Text.PlainText
                        color: Kirigami.Theme.disabledTextColor
                        font.pixelSize: 13
                        elide: Text.ElideRight
                    }
                }
            }

            Text {
                anchors.centerIn: parent
                visible: launcher.searching && apps.count === 0
                text: i18n("Nothing found")
                color: Kirigami.Theme.disabledTextColor
                font.pixelSize: 15
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1.5
            color: Qt.alpha(Kirigami.Theme.textColor, 0.14)
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 4
            FootButton { text: i18n("Lock"); visible: session.canLock; onClicked: { launcher.finished(); session.lock(); } }
            FootButton { text: i18n("Sleep"); visible: session.canSuspend; onClicked: { launcher.finished(); session.suspend(); } }
            Item { Layout.fillWidth: true }
            FootButton { text: i18n("Sign out"); visible: session.canLogout; onClicked: { launcher.finished(); session.requestLogout(); } }
            FootButton { text: i18n("Restart"); visible: session.canReboot; onClicked: { launcher.finished(); session.requestReboot(); } }
            FootButton { text: i18n("Shut down"); visible: session.canShutdown; onClicked: { launcher.finished(); session.requestShutdown(); } }
        }
    }
}
