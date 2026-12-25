// When agents have to ask first.
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: permissions

    property string level: "full"
    property var about: []
    property var kinds: []
    readonly property var names: ({
        payments: qsTr("Pay, buy or subscribe"), passwords: qsTr("Read, type or change passwords"),
        delete: qsTr("Delete files or data"), send: qsTr("Send messages, post or upload"),
        install: qsTr("Install, remove or start programs from outside"),
        system: qsTr("Change the system, accounts or services"), commands: qsTr("Run any command"),
    })

    signal failed(string reason)

    function take(result, error) {
        failed(error)
        if (result) {
            level = result.level
            about = result.ask_about
            kinds = result.kinds
        }
    }
    function look() {
        Agentd.ask("permission_show", {}, (result, error) => {
            if (result)
                take(result, "")
            levelChanged() // a choice that was refused goes back
            aboutChanged()
        })
    }
    function set(level, about) {
        Agentd.ask("permission_set", about ? {level: level, ask_about: about} : {level: level}, (result, error) => {
            take(result, error)
            if (error)
                look()
        })
    }

    spacing: 0

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 16
        Layout.bottomMargin: 12
        spacing: 24

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Note { text: qsTr("Agents ask you first") }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: permissions.level === "full" ? qsTr("They have full control and never ask.")
                    : permissions.level === "ask" ? qsTr("Before the steps you choose here. This knows the usual ways to do them, not every way there is.")
                    : qsTr("Before everything that changes something. Looking and reading go on without a question.")
            }
        }
        Choose {
            choices: [{value: "full", label: qsTr("Never")}, {value: "ask", label: qsTr("For some steps")},
                      {value: "ask_all", label: qsTr("For every change")}]
            value: permissions.level
            Accessible.name: qsTr("Agents ask you first")
            onChosen: value => permissions.set(value)
        }
    }
    Repeater {
        model: permissions.level === "ask" ? permissions.kinds : []

        RowLayout {
            id: row
            required property var modelData

            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.minimumHeight: 42
            Note {
                Layout.fillWidth: true
                text: permissions.names[row.modelData.kind] ?? row.modelData.means
            }
            Toggle {
                checked: permissions.about.includes(row.modelData.kind)
                // One stays on; to be asked about nothing there is "Never".
                enabled: !checked || permissions.about.length > 1
                Accessible.name: permissions.names[row.modelData.kind] ?? row.modelData.means
                onToggled: permissions.set("ask", checked ? [...permissions.about, row.modelData.kind]
                                                          : permissions.about.filter(k => k !== row.modelData.kind))
            }
        }
    }
    Line { Layout.fillWidth: true }
}
