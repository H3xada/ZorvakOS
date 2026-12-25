// What this computer does by itself, and a form to add more of it.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Flickable {
    id: automations

    property var list: null // null while it is being read
    property var skills: []
    property bool isAdding: false
    readonly property var skill: skills.find(s => s.name === what.value)
    // What a file or an event tells by itself does not have to be filled in.
    readonly property var told: ({file: ["file", "file_name"], event: ["event"]})[kind.value] ?? []
    property var inputs: ({})

    signal act(string action, var args, var done)

    function add(skillName) {
        what.value = skillName
        isAdding = true
        contentY = 0
    }
    function ending(automation) {
        if (automation.running)
            return qsTr("Running now")
        const last = automation.last
        const parts = [automation.on ? "" : qsTr("Off")]
        if (automation.next)
            parts.push(qsTr("Next: %1").arg(Qt.formatDateTime(new Date(automation.next.replace(" ", "T")), "ddd d MMM, hh:mm")))
        if (last)
            parts.push((last.ok ? qsTr("Worked %1") : qsTr("Did not work %1")).arg(Qt.formatDateTime(new Date(last.time * 1000), "ddd d MMM, hh:mm")))
        return parts.filter(t => t).join("  ·  ")
    }

    clip: true
    contentHeight: column.implicitHeight + 40
    boundsBehavior: Flickable.StopAtBounds

    ColumnLayout {
        id: column
        x: 28
        width: Math.min(automations.width - 56, 760)
        spacing: 16

        Press {
            visible: !automations.isAdding
            main: true
            text: qsTr("New automation")
            onClicked: automations.isAdding = true
        }
        Item {
            Layout.fillWidth: true
            visible: automations.isAdding
            implicitHeight: form.implicitHeight + 32

            CutBox {
                anchors.fill: parent
                fill: Kirigami.Theme.alternateBackgroundColor
                thick: 0
            }

            ColumnLayout {
                id: form
                x: 16
                y: 16
                width: parent.width - 32
                spacing: 12

                Note { text: qsTr("When"); font.weight: Font.Bold }
                Choose {
                    id: kind
                    Layout.fillWidth: true
                    value: "time"
                    Accessible.name: qsTr("When") + ": " + text
                    choices: [{value: "time", label: qsTr("At a time")}, {value: "file", label: qsTr("When a file arrives")},
                              {value: "event", label: qsTr("When something happens")}, {value: "sign-in", label: qsTr("When I sign in")}]
                    onChosen: value => kind.value = value
                }
                Entry { id: time; Layout.fillWidth: true; visible: kind.value === "time"; placeholderText: qsTr("every weekday at 7:30") }
                Note {
                    Layout.fillWidth: true
                    visible: kind.value === "time"
                    quiet: true
                    text: qsTr("Also: every morning, every monday and friday at 18:00, every 2 hours, every month on day 1 at 09:00, on 2027-03-01 at 08:00. What was missed while the computer was off is done once, when it is on again.")
                }
                Entry { id: folder; Layout.fillWidth: true; visible: kind.value === "file"; text: "~/Downloads"; placeholderText: qsTr("Folder") }
                Entry { id: pattern; Layout.fillWidth: true; visible: kind.value === "file"; placeholderText: qsTr("Every file, or only names like *.pdf") }
                Entry { id: words; Layout.fillWidth: true; visible: kind.value === "event"; placeholderText: qsTr("Notification from Mail") }
                Note {
                    Layout.fillWidth: true
                    visible: kind.value === "event"
                    quiet: true
                    text: qsTr("Words from the news of this computer, such as a notification, a window that opens or a service that fails.")
                }

                Note { text: qsTr("Do this"); font.weight: Font.Bold; Layout.topMargin: 8 }
                Choose {
                    id: what
                    Layout.fillWidth: true
                    Accessible.name: qsTr("Do this") + ": " + text
                    choices: [{value: "", label: qsTr("A task for my AI agent")}].concat(automations.skills.filter(s => !s.broken).map(s => ({value: s.name, label: s.name})))
                    onChosen: value => { what.value = value; automations.inputs = {} }
                }
                Note { Layout.fillWidth: true; visible: !!text; quiet: true; text: automations.skill?.description ?? "" }
                Entry { id: task; Layout.fillWidth: true; visible: what.value === ""; placeholderText: qsTr("What it should do, in your own words") }
                Repeater {
                    model: Object.entries(automations.skill?.inputs ?? {}).filter(i => !automations.told.includes(i[0]))

                    RowLayout {
                        id: input
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 16
                        Note { Layout.preferredWidth: 220; text: input.modelData[1].about || input.modelData[0] }
                        Entry {
                            Layout.fillWidth: true
                            placeholderText: input.modelData[1].default ?? ""
                            Accessible.name: input.modelData[1].about || input.modelData[0]
                            onTextEdited: automations.inputs[input.modelData[0]] = text
                        }
                    }
                }
                Entry { id: name; Layout.fillWidth: true; Layout.topMargin: 8; placeholderText: qsTr("Name of the automation") }
                RowLayout {
                    spacing: 12
                    Press {
                        main: enabled
                        enabled: name.text.trim() !== "" && (what.value !== "" || task.text.trim() !== "")
                        text: qsTr("Add")
                        onClicked: {
                            const when = kind.value === "time" ? time.text || time.placeholderText
                                : kind.value === "file" ? `file in ${folder.text.trim()}` + (pattern.text.trim() ? ` named ${pattern.text.trim()}` : "")
                                : kind.value === "event" ? `event ${words.text || words.placeholderText}` : "sign-in"
                            const given = Object.fromEntries(Object.entries(automations.inputs).filter(v => v[1] !== ""))
                            automations.act("automation_add", {name: name.text, when: when, skill: what.value,
                                task: what.value ? "" : task.text, inputs: given}, () => {
                                automations.isAdding = false
                                automations.inputs = {}
                                for (const entry of [name, task, time, pattern, words])
                                    entry.text = ""
                            })
                        }
                    }
                    Press { text: qsTr("Cancel"); onClicked: automations.isAdding = false }
                }
            }
        }

        Note {
            visible: automations.list?.length === 0 && !automations.isAdding
            quiet: true
            text: qsTr("Nothing happens by itself yet.")
        }
        Repeater {
            model: automations.list ?? []

            ColumnLayout {
                id: row
                required property var modelData
                Layout.fillWidth: true
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Note { Layout.fillWidth: true; text: row.modelData.name; font.weight: Font.DemiBold }
                        Note {
                            Layout.fillWidth: true
                            text: qsTr("%1: %2").arg(row.modelData.when).arg(row.modelData.skill || row.modelData.task)
                        }
                        Note { Layout.fillWidth: true; quiet: true; visible: !!text; text: automations.ending(row.modelData) }
                    }
                    Press {
                        text: qsTr("Run now")
                        enabled: !row.modelData.running
                        Accessible.description: row.modelData.name
                        onClicked: automations.act("automation_run", {name: row.modelData.name}, null)
                    }
                    Press {
                        danger: true
                        text: qsTr("Remove")
                        Accessible.description: row.modelData.name
                        onClicked: automations.act("automation_remove", {name: row.modelData.name}, null)
                    }
                    Toggle {
                        checked: row.modelData.on
                        Accessible.name: qsTr("%1 is on").arg(row.modelData.name)
                        onToggled: automations.act("automation_switch", {name: row.modelData.name, on: checked}, null)
                    }
                }
                Note {
                    Layout.fillWidth: true
                    visible: !!row.modelData.last?.said
                    quiet: true
                    text: row.modelData.last?.said ?? ""
                    color: row.modelData.last?.ok ? Kirigami.Theme.disabledTextColor : Kirigami.Theme.negativeTextColor
                    maximumLineCount: 4
                    elide: Text.ElideRight
                }
                Line { Layout.fillWidth: true; Layout.topMargin: 8 }
            }
        }
    }
}
