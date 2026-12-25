// One kind of agent to choose from: what it is, and what is needed to use it.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Item {
    id: card

    property string title
    property string about
    property bool current: false
    default property alias content: inside.data

    implicitHeight: inside.implicitHeight + 48
    implicitWidth: 400

    CutBox {
        anchors.fill: parent
        cut: 16
        fill: Kirigami.Theme.alternateBackgroundColor
        line: card.current ? Kirigami.Theme.textColor
            : Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.18)
    }
    ColumnLayout {
        id: inside
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 24 }
        spacing: 12

        Note {
            Layout.fillWidth: true
            text: card.title
            font.pixelSize: 20
            font.weight: Font.Bold
            Accessible.role: Accessible.Heading
        }
        Note {
            Layout.fillWidth: true
            text: card.about
            lineHeight: 1.25
        }
    }
}
