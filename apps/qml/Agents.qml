// What the agents did, taking it back, and stopping them.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: agents

    property bool stopped: false
    property var steps: []
    property var undoable: ({})
    property int newest: -1 // the action that Undo would take back
    property string problem

    function look() {
        Agentd.ask("status", {}, (result, error) => {
            problem = error
            permissions.look()
            phones.look()
            if (result)
                stopped = result.agents_stopped
        })
        Agentd.ask("log", {count: 60}, (result, error) => { if (result) steps = result })
        Agentd.ask("restore_points", {}, (result, error) => {
            const open = (result ?? []).filter(r => !r.undone && !r.safety)
            newest = open.length ? open[0].id : -1
        })
    }
    function act(action) {
        Agentd.ask(action, {}, (result, error) => { look(); problem = error })
    }

    spacing: 0
    Component.onCompleted: look()

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 12
        Layout.bottomMargin: 20
        spacing: 24

        ColumnLayout {
            Layout.fillWidth: true
            Note {
                text: agents.stopped ? qsTr("Agents are stopped") : qsTr("Agents may work")
                font.pixelSize: 20
                font.weight: Font.DemiBold
            }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: agents.stopped ? qsTr("Nothing they started is running. They stay stopped after a restart too.")
                                     : qsTr("They can change anything here. Meta+Shift+Escape stops them at any time.")
            }
        }
        Press {
            main: !agents.stopped
            text: agents.stopped ? qsTr("Let agents work") : qsTr("Stop all agents")
            onClicked: agents.act(agents.stopped ? "resume" : "stop")
        }
    }
    Note {
        Layout.fillWidth: true
        visible: text !== ""
        text: agents.problem
        color: Kirigami.Theme.negativeTextColor
    }
    Permissions {
        id: permissions
        Layout.fillWidth: true
        onFailed: reason => agents.problem = reason
    }
    Phones {
        id: phones
        Layout.fillWidth: true
        onFailed: reason => agents.problem = reason
    }
    Note {
        Layout.topMargin: 28
        Layout.bottomMargin: 8
        text: qsTr("Latest actions")
        font.weight: Font.DemiBold
        Accessible.role: Accessible.Heading
    }
    Press {
        Layout.bottomMargin: 12
        text: qsTr("Open the time machine")
        onClicked: Agentd.open("/usr/share/applications/zorvak-timeline.desktop")
    }
    Repeater {
        model: agents.steps

        ColumnLayout {
            id: step
            required property var modelData

            spacing: 0
            Line { Layout.fillWidth: true }
            RowLayout {
                Layout.fillWidth: true
                Layout.minimumHeight: 46
                spacing: 16

                Note {
                    quiet: true
                    font.family: "JetBrains Mono, monospace"
                    text: new Date(step.modelData.time * 1000).toLocaleTimeString(Qt.locale(), "HH:mm")
                }
                Note {
                    Layout.preferredWidth: 90
                    text: step.modelData.agent || "–"
                    quiet: true
                    elide: Text.ElideRight
                    wrapMode: Text.NoWrap
                }
                Note {
                    Layout.fillWidth: true
                    text: `${(step.modelData.action ?? "").replace(/_/g, " ")}  ${Object.values(step.modelData.args ?? {}).map(v => typeof v === "object" ? JSON.stringify(v) : v).join(" ").slice(0, 160)}`
                    elide: Text.ElideRight
                    wrapMode: Text.NoWrap
                }
                Note {
                    visible: step.modelData.event === "failed"
                    text: qsTr("Failed")
                    color: Kirigami.Theme.negativeTextColor
                }
                Press {
                    visible: step.modelData.id === agents.newest
                    implicitHeight: 32
                    text: qsTr("Undo")
                    onClicked: agents.act("undo")
                }
            }
        }
    }
}
