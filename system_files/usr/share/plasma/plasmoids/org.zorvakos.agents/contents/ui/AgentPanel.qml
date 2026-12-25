import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.zorvakos.ui

Item {
    id: panel

    required property var feed
    required property string headline
    property string problem
    property bool framed: false
    property bool asking: false // before an undo that puts back whole folders

    readonly property bool busy: feed.working.length > 0
    readonly property var question: feed.asking[0]

    Kirigami.Theme.inherit: false
    Kirigami.Theme.colorSet: Kirigami.Theme.Window

    CutBox {
        anchors.fill: parent
        visible: panel.framed
        cut: 16
        lineColor: Qt.alpha(Kirigami.Theme.textColor, 0.17)
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: panel.framed ? 24 : 16
        spacing: 0

        RowLayout {
            spacing: 10
            Rectangle {
                implicitWidth: 10
                implicitHeight: 10
                color: panel.busy ? Kirigami.Theme.focusColor : "transparent"
                border.width: panel.busy ? 0 : 1.5
                border.color: Kirigami.Theme.disabledTextColor
            }
            Text {
                text: panel.feed.stopped ? i18n("Stopped by you") : panel.question ? i18n("Waiting for you") : panel.busy ? i18n("Agent working") : i18n("Quiet")
                color: panel.busy ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.disabledTextColor
                font.pixelSize: 15
                font.weight: Font.DemiBold
            }
        }
        Text {
            Layout.fillWidth: true
            Layout.topMargin: 6
            text: panel.headline
            color: Kirigami.Theme.textColor
            font.pixelSize: 28
            font.weight: Font.Bold
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: 20
            elide: Text.ElideRight
        }

        Question {
            Layout.fillWidth: true
            Layout.topMargin: 14
            visible: panel.question !== undefined
            question: panel.question
            more: panel.feed.asking.length - 1
            onAnswered: (number, answer) => panel.feed.answer(number, answer)
        }

        // Agents that work on a hidden desktop, where nobody sees them.
        ListView {
            id: hidden
            Layout.fillWidth: true
            Layout.topMargin: count > 0 ? 14 : 0
            implicitHeight: Math.min(count, 4) * 52
            visible: count > 0
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: panel.feed.desks
            Accessible.role: Accessible.List
            Accessible.name: i18n("Hidden desktops")

            delegate: Item {
                id: desk
                required property var modelData
                readonly property string state: modelData.stopped ? i18n("Stopped by you") : modelData.waiting ? i18n("Waits for its turn") : modelData.task || i18n("Open")

                width: hidden.width
                height: 52
                Accessible.role: Accessible.ListItem
                Accessible.name: title.text + ": " + state

                Rectangle {
                    width: parent.width
                    height: 1.5
                    color: Qt.alpha(Kirigami.Theme.textColor, 0.14)
                }
                RowLayout {
                    anchors.fill: parent
                    spacing: 13
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
                        Text {
                            id: title
                            Layout.fillWidth: true
                            text: desk.modelData.agent ? i18n("%1 on %2", desk.modelData.agent, desk.modelData.name) : desk.modelData.name
                            textFormat: Text.PlainText
                            color: Kirigami.Theme.textColor
                            font.pixelSize: 15
                            font.weight: Font.DemiBold
                            elide: Text.ElideRight
                        }
                        Text {
                            id: about
                            Layout.fillWidth: true
                            text: desk.state
                            textFormat: Text.PlainText
                            color: Kirigami.Theme.disabledTextColor
                            font.pixelSize: 14
                            elide: Text.ElideRight
                            HoverHandler { id: overAbout }
                            Controls.ToolTip.visible: overAbout.hovered && about.truncated
                            Controls.ToolTip.text: desk.state
                        }
                    }
                    LinkButton {
                        visible: !panel.feed.stopped
                        text: desk.modelData.stopped ? i18n("Let it work") : i18n("Stop")
                        Accessible.name: i18n("%1 on %2", text, desk.modelData.name)
                        onClicked: desk.modelData.stopped ? panel.feed.resumeDesk(desk.modelData.name) : panel.feed.stopDesk(desk.modelData.name)
                    }
                }
            }
        }

        ListView {
            id: list
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.topMargin: 16
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: panel.feed.steps
            Accessible.role: Accessible.List
            Accessible.name: i18n("What agents did")

            delegate: Item {
                id: step
                required property var modelData
                required property int index
                readonly property bool running: modelData.ended === null || modelData.ended === undefined
                readonly property bool canUndo: !running && panel.feed.undoable.id === modelData.id

                width: list.width
                height: 44
                Accessible.role: Accessible.ListItem
                Accessible.name: time.text + " " + what.text

                Rectangle {
                    width: parent.width
                    height: 1.5
                    color: Qt.alpha(Kirigami.Theme.textColor, 0.14)
                }
                RowLayout {
                    anchors.fill: parent
                    spacing: 13
                    Text {
                        id: time
                        text: Qt.formatTime(new Date(step.modelData.started * 1000), "HH:mm")
                        color: step.running ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.disabledTextColor
                        font.family: "JetBrains Mono"
                        font.pixelSize: 14
                    }
                    Text {
                        id: what
                        Layout.fillWidth: true
                        text: step.modelData.error ? i18n("%1: failed", step.modelData.text) : step.modelData.text
                        textFormat: Text.PlainText
                        color: Kirigami.Theme.textColor
                        font.pixelSize: 15
                        font.weight: step.running ? Font.DemiBold : Font.Normal
                        elide: Text.ElideRight
                        HoverHandler { id: over }
                        Controls.ToolTip.visible: over.hovered && (what.truncated || step.modelData.error !== "")
                        Controls.ToolTip.text: step.modelData.error || step.modelData.text
                    }
                    LinkButton {
                        visible: step.canUndo
                        text: i18n("Undo")
                        onClicked: panel.feed.undoable.whole ? panel.asking = true : panel.feed.undo()
                    }
                }
            }

            Text {
                anchors.fill: parent
                visible: list.count === 0
                text: panel.feed.connected ? i18n("What agents do on this computer shows up here, step by step.")
                                           : i18n("The control service agentd does not answer. Trying again.")
                color: Kirigami.Theme.disabledTextColor
                font.pixelSize: 15
                wrapMode: Text.Wrap
            }
        }

        Text {
            Layout.fillWidth: true
            Layout.topMargin: 10
            visible: text !== ""
            text: panel.asking ? i18n("This undo puts your home folder and the system settings back to how they were before that step. Files you changed since then change back too.") : panel.problem
            textFormat: Text.PlainText
            color: panel.asking ? Kirigami.Theme.textColor : Kirigami.Theme.negativeTextColor
            font.pixelSize: 14
            wrapMode: Text.Wrap
        }
        RowLayout {
            Layout.topMargin: 10
            visible: panel.asking
            spacing: 24
            LinkButton {
                text: i18n("Undo everything since")
                onClicked: { panel.asking = false; panel.feed.undo(); }
            }
            LinkButton {
                text: i18n("Leave it")
                onClicked: panel.asking = false
            }
        }

        CutButton {
            Layout.fillWidth: true
            Layout.topMargin: 14
            enabled: panel.feed.connected
            text: panel.feed.stopped ? i18n("Let agents work again") : i18n("Kill all agents")
            Accessible.description: panel.feed.stopped ? "" : i18n("Ends everything agents are running until you let them work again")
            onClicked: panel.feed.stopped ? panel.feed.resume() : panel.feed.stop()
        }
    }
}
