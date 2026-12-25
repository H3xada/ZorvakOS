// One skill in a list: its name, what it does, and how much it may do.
import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.ItemDelegate {
    id: row

    property var skill: ({})
    property string mark // such as "Installed"

    implicitHeight: words.implicitHeight + 28
    leftPadding: 16
    rightPadding: 16
    hoverEnabled: true
    text: skill.name ?? ""
    Accessible.role: Accessible.Button
    Accessible.name: `${text}. ${skill.description ?? ""}`

    contentItem: RowLayout {
        spacing: 16

        ColumnLayout {
            id: words
            Layout.fillWidth: true
            spacing: 4

            Note { Layout.fillWidth: true; text: row.text; font.weight: Font.DemiBold; elide: Text.ElideRight; wrapMode: Text.NoWrap }
            Note { Layout.fillWidth: true; text: row.skill.description ?? ""; quiet: true; maximumLineCount: 2; elide: Text.ElideRight }
        }
        Note { visible: !!row.mark; text: row.mark; quiet: true }
    }
    background: Rectangle {
        color: row.hovered || row.visualFocus ? Kirigami.Theme.alternateBackgroundColor : "transparent"
    }
}
