import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.zorvakos.ui

// What an agent asks before it goes on, with exactly what it wants to do.
Item {
    id: box

    property var question
    property int more: 0
    readonly property int number: question?.id ?? 0

    signal answered(int number, string answer)

    implicitHeight: content.implicitHeight + 28
    Accessible.role: Accessible.AlertMessage
    Accessible.name: who.text + ": " + what.text

    // A question that appears under the pointer must not be answered by a click meant for something else.
    onNumberChanged: ready.restart()
    Timer {
        id: ready
        interval: 1000
    }

    Rectangle {
        anchors.fill: parent
        color: Kirigami.Theme.alternateBackgroundColor
    }
    Rectangle {
        width: 3
        height: parent.height
        color: Kirigami.Theme.focusColor
    }
    ColumnLayout {
        id: content
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14; leftMargin: 17 }
        spacing: 6

        Text {
            id: who
            Layout.fillWidth: true
            text: box.more > 0 ? i18n("%1 asks first, %2 more wait", box.question?.agent ?? "", box.more) : i18n("%1 asks first", box.question?.agent ?? "")
            textFormat: Text.PlainText
            color: Kirigami.Theme.disabledTextColor
            font.pixelSize: 14
            elide: Text.ElideRight
        }
        Text {
            id: what
            Layout.fillWidth: true
            text: box.question?.text ?? ""
            textFormat: Text.PlainText
            color: Kirigami.Theme.textColor
            font.pixelSize: 17
            font.weight: Font.Bold
            wrapMode: Text.Wrap
            maximumLineCount: 3
            elide: Text.ElideRight
        }
        Controls.ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(detail.implicitHeight, 110)
            visible: detail.text !== ""
            contentWidth: availableWidth
            Text {
                id: detail
                width: scroll.availableWidth
                text: box.question?.detail ?? ""
                textFormat: Text.PlainText
                color: Kirigami.Theme.textColor
                font.family: "JetBrains Mono"
                font.pixelSize: 13
                wrapMode: Text.WrapAnywhere
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 10
            CutButton {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                implicitHeight: 42
                font.pixelSize: 15
                plain: true
                enabled: !ready.running
                text: i18n("Don't allow")
                onClicked: box.answered(box.number, "no")
            }
            CutButton {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                implicitHeight: 42
                font.pixelSize: 15
                plain: true
                enabled: !ready.running
                text: i18n("Allow once")
                onClicked: box.answered(box.number, "yes")
            }
        }
        LinkButton {
            visible: (box.question?.kinds ?? []).length > 0
            enabled: !ready.running
            text: i18n("Allow such steps for an hour")
            onClicked: box.answered(box.number, "hour")
        }
    }
}
