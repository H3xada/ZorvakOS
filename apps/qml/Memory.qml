// What all agents remember about the person: read it, add to it, change it, delete it.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: memory

    property bool on: true
    property bool forGood: true // false in a window that an agent opened
    property var notes: []
    property int editing: -1
    property string deleting // the number of a note, or "all", that was asked about
    property string problem
    readonly property var groups: {
        const found = new Map([["", []]])
        for (const note of notes)
            found.set(note.about, [...(found.get(note.about) ?? []), note])
        return [...found].filter(g => g[1].length).map(g => ({about: g[0], notes: g[1]}))
    }

    function look() {
        Agentd.ask("memory_find", {}, (result, error) => {
            if (error)
                problem = error
            if (!result)
                return
            on = result.on
            forGood = result.final
            // New rows would throw away what a person is typing in one.
            if (editing === -1 && JSON.stringify(notes) !== JSON.stringify(result.notes))
                notes = result.notes
        })
    }
    function act(action, args, done) {
        problem = ""
        deleting = ""
        Agentd.ask(action, args, (result, error) => {
            problem = error
            if (!error && done)
                done()
            look()
        })
    }
    function add() {
        if (fresh.text.trim())
            act("memory_save", {text: fresh.text, about: project.text}, () => fresh.text = "")
    }

    spacing: 0
    Component.onCompleted: look()
    onEditingChanged: if (editing === -1) look()

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 12
        Layout.bottomMargin: 12
        spacing: 24

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Note { text: qsTr("Let agents remember") }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: memory.on ? qsTr("Every agent on this computer can read these notes and add to them.")
                                : qsTr("Agents cannot read these notes or add to them. The notes stay here until you delete them.")
            }
        }
        Toggle {
            checked: memory.on
            Accessible.name: qsTr("Let agents remember")
            onToggled: {
                const wanted = checked ? "on" : "off"
                checked = Qt.binding(() => memory.on)
                memory.act("memory_switch", {state: wanted})
            }
        }
    }
    Line { Layout.fillWidth: true }
    Note {
        Layout.fillWidth: true
        Layout.topMargin: 16
        text: qsTr("The notes are stored only on this computer. But an agent that uses a cloud service, such as Claude Code, Codex or Gemini CLI, sends the notes it reads to the company behind it.")
    }
    Note {
        Layout.fillWidth: true
        Layout.topMargin: 6
        Layout.bottomMargin: 20
        quiet: true
        text: qsTr("Do not write passwords here. Notes that look like a password, key or card number are refused, but not every one can be noticed.")
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 10

        Entry {
            id: fresh
            Layout.fillWidth: true
            maximumLength: 500
            placeholderText: qsTr("Something to remember")
            onAccepted: memory.add()
        }
        Entry {
            id: project
            Layout.preferredWidth: 190
            maximumLength: 80
            placeholderText: qsTr("Project, or empty")
            onAccepted: memory.add()
        }
        Press {
            text: qsTr("Add")
            Accessible.name: qsTr("Add note")
            enabled: fresh.text.trim() !== ""
            onClicked: memory.add()
        }
    }
    Note {
        Layout.fillWidth: true
        Layout.topMargin: 10
        visible: text !== ""
        text: memory.problem
        color: Kirigami.Theme.negativeTextColor
    }
    Note {
        Layout.topMargin: 24
        visible: memory.notes.length === 0
        quiet: true
        text: qsTr("Nothing is remembered yet.")
    }

    Repeater {
        model: memory.groups

        ColumnLayout {
            id: group
            required property var modelData

            Layout.fillWidth: true
            spacing: 0

            Note {
                Layout.fillWidth: true
                Layout.topMargin: 28
                Layout.bottomMargin: 8
                text: group.modelData.about || qsTr("About you")
                font.weight: Font.DemiBold
                Accessible.role: Accessible.Heading
            }
            Repeater {
                model: group.modelData.notes

                ColumnLayout {
                    id: row
                    required property var modelData
                    readonly property bool editing: memory.editing === modelData.number
                    readonly property bool asked: memory.deleting === String(modelData.number)

                    function save() {
                        memory.act("memory_change", {number: modelData.number, text: words.text}, () => memory.editing = -1)
                    }

                    Layout.fillWidth: true
                    spacing: 0
                    onEditingChanged: if (editing) { words.text = modelData.text; words.forceActiveFocus() }

                    Line { Layout.fillWidth: true }
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.topMargin: 10
                        Layout.bottomMargin: 10
                        spacing: 10

                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: !row.editing
                            spacing: 2
                            Note { Layout.fillWidth: true; text: row.modelData.text }
                            Note {
                                Layout.fillWidth: true
                                quiet: true
                                text: (row.modelData.saved_by === "the person" ? qsTr("Written by you, %1") : qsTr("Saved by %2, %1"))
                                    .replace("%1", new Date(`${row.modelData.saved}T12:00`).toLocaleDateString(Qt.locale(), Locale.ShortFormat))
                                    .replace("%2", row.modelData.saved_by)
                            }
                        }
                        Entry {
                            id: words
                            Layout.fillWidth: true
                            visible: row.editing
                            maximumLength: 500
                            Accessible.name: qsTr("Note")
                            onAccepted: row.save()
                            Keys.onEscapePressed: memory.editing = -1
                        }
                        Press {
                            text: row.editing ? qsTr("Save") : qsTr("Change")
                            Accessible.name: `${text}: ${row.modelData.text}`
                            visible: !row.asked
                            onClicked: {
                                if (row.editing)
                                    return row.save()
                                memory.deleting = ""
                                memory.editing = row.modelData.number
                            }
                        }
                        // Not where Delete was, so that a double click does not delete.
                        Press {
                            text: memory.forGood ? qsTr("Delete for good") : qsTr("Delete now")
                            Accessible.name: `${text}: ${row.modelData.text}`
                            visible: row.asked
                            danger: true
                            onClicked: memory.act("memory_forget", {number: row.modelData.number})
                        }
                        Press {
                            text: row.editing || row.asked ? qsTr("Cancel") : qsTr("Delete")
                            Accessible.name: `${text}: ${row.modelData.text}`
                            onClicked: {
                                if (row.editing)
                                    memory.editing = -1
                                else
                                    memory.deleting = row.asked ? "" : String(row.modelData.number)
                            }
                        }
                    }
                }
            }
        }
    }

    RowLayout {
        Layout.topMargin: 28
        visible: memory.notes.length > 0
        spacing: 10

        Press {
            text: memory.deleting === "all" ? qsTr("Cancel") : qsTr("Delete everything")
            onClicked: memory.deleting = memory.deleting === "all" ? "" : "all"
        }
        Press {
            visible: memory.deleting === "all"
            danger: true
            text: qsTr("Delete all %1 notes").arg(memory.notes.length)
            onClicked: memory.act("memory_forget_all", {})
        }
    }
}
