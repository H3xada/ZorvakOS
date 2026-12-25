// Teach by showing: start, do the task once, look over the steps, and keep them as a skill.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Flickable {
    id: teach

    property var lesson: ({on: false, steps: [], steps_in_words: []})

    signal act(string action, var args)
    signal save(string name, string description)

    clip: true
    contentHeight: column.implicitHeight + 40
    boundsBehavior: Flickable.StopAtBounds

    ColumnLayout {
        id: column
        x: 28
        width: Math.min(teach.width - 56, 760)
        spacing: 14

        Note {
            Layout.fillWidth: true
            text: teach.lesson.on ? qsTr("Do the task now, the way you always do it. The steps appear here.")
                : steps.count > 0 ? qsTr("This is what was learned. Remove what does not belong to it, then save it.")
                : qsTr("Do a task once, and this computer can do it again by itself, or whenever an agent needs it.")
        }
        Note {
            Layout.fillWidth: true
            visible: steps.count === 0
            quiet: true
            text: qsTr("From Start until Done it notes which buttons you press, what you type into fields, the web pages you open and your commands in the terminal. What you type into password fields is not kept: you type that yourself each time. Nothing is saved until you have seen the steps.")
        }
        RowLayout {
            spacing: 12
            Press {
                visible: teach.lesson.on || steps.count === 0
                main: true
                text: teach.lesson.on ? qsTr("Done") : qsTr("Start")
                onClicked: teach.act(teach.lesson.on ? "teach_stop" : "teach_start", {})
            }
            Note { visible: teach.lesson.on; text: qsTr("Learning"); color: Kirigami.Theme.negativeTextColor; font.weight: Font.Bold }
        }

        Repeater {
            id: steps
            model: teach.lesson.steps_in_words

            RowLayout {
                id: step
                required property int index
                required property string modelData
                readonly property var args: teach.lesson.steps[index]?.args ?? {}
                readonly property string typed: args.text ?? Object.values(args.fields ?? {})[0] ?? ""
                Layout.fillWidth: true
                spacing: 12

                Note { Layout.fillWidth: true; text: `${step.index + 1}. ${step.modelData}` }
                Press {
                    visible: !teach.lesson.on && step.typed !== "" && !step.typed.startsWith("{{")
                    text: qsTr("Ask each time")
                    Accessible.description: step.modelData
                    onClicked: teach.act("teach_change", {step: step.index + 1, operation: "ask"})
                }
                Press {
                    visible: !teach.lesson.on
                    text: qsTr("Remove")
                    Accessible.description: step.modelData
                    onClicked: teach.act("teach_change", {step: step.index + 1, operation: "remove"})
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.topMargin: 12
            visible: !teach.lesson.on && steps.count > 0
            spacing: 12

            Entry { id: name; Layout.fillWidth: true; placeholderText: qsTr("Name, such as Add a customer") }
            Entry { id: about; Layout.fillWidth: true; placeholderText: qsTr("What it does and when to use it") }
            RowLayout {
                spacing: 12
                Press {
                    main: enabled
                    enabled: name.text.trim() !== "" && about.text.trim() !== ""
                    text: qsTr("Save")
                    onClicked: teach.save(name.text, about.text)
                }
                Press { danger: true; text: qsTr("Throw away"); onClicked: teach.act("teach_forget", {}) }
            }
        }
    }
}
