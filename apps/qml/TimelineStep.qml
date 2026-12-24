// One step in the list of the time machine.
import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.ItemDelegate {
    id: item

    required property var step
    property bool current: false
    readonly property string note: step.taken_back_by ? qsTr("Taken back") : step.error ? qsTr("Failed")
        : step.back === "running" ? qsTr("Working") : step.back === "no" ? qsTr("Stays") : step.back === "gone" ? qsTr("Too old") : ""

    implicitHeight: 48
    leftPadding: 16
    rightPadding: 16
    hoverEnabled: true
    text: step.text
    Accessible.role: Accessible.ListItem
    Accessible.name: `${time.text} ${step.text} ${note}`
    Accessible.selected: current

    contentItem: RowLayout {
        spacing: 12

        Note {
            id: time
            quiet: true
            font.family: "JetBrains Mono, monospace"
            text: new Date(item.step.time * 1000).toLocaleTimeString(Qt.locale(), "HH:mm")
        }
        Note {
            Layout.fillWidth: true
            text: item.step.text
            opacity: item.step.taken_back_by ? 0.6 : 1
            font.strikeout: !!item.step.taken_back_by
            elide: Text.ElideRight
            wrapMode: Text.NoWrap
            Accessible.ignored: true
        }
        Note { visible: text !== ""; text: item.note; quiet: true }
        Note {
            Layout.maximumWidth: 90
            quiet: true
            text: item.step.agent === "you" ? qsTr("You") : item.step.agent
            elide: Text.ElideRight
            wrapMode: Text.NoWrap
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
