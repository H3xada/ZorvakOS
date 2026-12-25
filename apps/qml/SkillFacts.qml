// Everything about one skill: what it does, what it may do, and its steps. Whoever installs it reads this first.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Flickable {
    id: facts

    property var skill: ({})
    property bool isMine: false // on this computer already
    property bool isBusy: false
    property string answer
    property var values: ({})
    readonly property var levels: ({
        full: qsTr("Can do anything on this computer"), some: qsTr("Can do only this"), little: qsTr("Changes nothing by itself"),
    })

    signal install()
    signal run(var inputs)
    signal share()
    signal remove()
    signal automate()

    onSkillChanged: { values = {}; answer = ""; contentY = 0 }
    clip: true
    contentHeight: column.implicitHeight + 40
    boundsBehavior: Flickable.StopAtBounds

    ColumnLayout {
        id: column
        x: 28
        width: Math.min(facts.width - 56, 760)
        spacing: 14

        Note { Layout.fillWidth: true; text: facts.skill.description ?? "" }
        Note {
            Layout.fillWidth: true
            quiet: true
            text: [facts.skill.author ? qsTr("Says it is by %1").arg(facts.skill.author) : "", facts.skill.version, facts.skill.license,
                   facts.skill.from === "here" ? qsTr("Made on this computer") : qsTr("From %1").arg(facts.skill.from ?? "")]
                .filter(t => t).join("  ·  ")
        }

        Item {
            Layout.fillWidth: true
            implicitHeight: allowed.implicitHeight + 32

            CutBox {
                anchors.fill: parent
                fill: Kirigami.Theme.alternateBackgroundColor
                line: Kirigami.Theme.negativeTextColor
                thick: facts.skill.level === "full" ? 1.5 : 0
            }

            ColumnLayout {
                id: allowed
                x: 16
                y: 16
                width: parent.width - 32
                spacing: 10

                Note {
                    Layout.fillWidth: true
                    text: facts.levels[facts.skill.level] ?? ""
                    font.weight: Font.Bold
                    color: facts.skill.level === "full" ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.textColor
                    Accessible.role: Accessible.Heading
                }
                Repeater {
                    // Each thing it may do, followed by the exact commands, folders or words
                    model: (facts.skill.may ?? []).reduce((all, m) => all.concat([[m.text, false]], m.details.map(d => [d.trim(), true])), [])

                    Note {
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.leftMargin: modelData[1] ? 12 : 0
                        quiet: modelData[1]
                        font.family: modelData[1] ? "JetBrains Mono" : Application.font.family
                        text: modelData[0]
                    }
                }
                Note {
                    Layout.fillWidth: true
                    visible: !facts.isMine && facts.skill.level === "full"
                    text: qsTr("Install it only if you trust whoever made it, or understand every line above.")
                }
            }
        }

        // What it needs to know, for a run right now
        Repeater {
            model: facts.isMine ? Object.entries(facts.skill.inputs ?? {}) : []

            RowLayout {
                id: input
                required property var modelData
                Layout.fillWidth: true
                spacing: 16

                Note { Layout.preferredWidth: 260; text: input.modelData[1].about || input.modelData[0] }
                Entry {
                    Layout.fillWidth: true
                    placeholderText: input.modelData[1].default ?? ""
                    Accessible.name: input.modelData[1].about || input.modelData[0]
                    onTextEdited: facts.values[input.modelData[0]] = text
                }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: 12

            Press {
                visible: !facts.isMine
                main: enabled
                enabled: !facts.isBusy
                text: qsTr("Install")
                onClicked: facts.install()
            }
            Press {
                visible: facts.isMine
                main: enabled
                enabled: !facts.isBusy
                text: facts.isBusy ? qsTr("Running") : qsTr("Run now")
                onClicked: {
                    facts.answer = ""
                    facts.run(Object.fromEntries(Object.entries(facts.values).filter(v => v[1] !== "")))
                }
            }
            Press { visible: facts.isMine; text: qsTr("Automate"); onClicked: facts.automate() }
            Press { visible: facts.isMine; text: qsTr("Share"); onClicked: facts.share() }
            Press { visible: facts.isMine; danger: true; text: qsTr("Remove"); onClicked: facts.remove() }
        }
        Note { Layout.fillWidth: true; visible: !!text; text: facts.answer }

        Note {
            visible: steps.count > 0
            text: qsTr("Steps")
            font.weight: Font.Bold
            Accessible.role: Accessible.Heading
        }
        Repeater {
            id: steps
            model: facts.skill.steps_in_words ?? []

            Note {
                required property int index
                required property string modelData
                Layout.fillWidth: true
                text: `${index + 1}. ${modelData}`
            }
        }
        Note {
            visible: !!facts.skill.instructions
            text: steps.count > 0 ? qsTr("What its maker says") : qsTr("What your AI agent is told")
            font.weight: Font.Bold
            Accessible.role: Accessible.Heading
        }
        Note { Layout.fillWidth: true; text: facts.skill.instructions ?? ""; lineHeight: 1.3 }
    }
}
