// One moment of the time machine: the screen then, what the step did, and the way back.
import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

Item {
    id: moment

    property var step
    property var pictured // the step whose picture shows the screen at this moment
    property real place: 0 // from 0, the oldest step, to 1, the latest
    property bool playing: false
    property var details: null
    property var preview: null // while it asks before going back
    property bool only: false
    property var also: []
    property var outcome: null
    property string problem
    property bool busy: false
    property string picture
    readonly property int number: step?.step ?? 0
    readonly property bool canGoBack: !!step && !["gone", "running"].includes(step.back)

    signal play()
    signal move(int by)
    signal moveTo(real place)
    signal changed()

    function look() {
        const asked = number
        if (!asked)
            return details = null
        Agentd.ask("timeline_show", {step: asked}, (result, error) => { if (asked === number) details = result ?? null })
    }
    function ask(onlyThis) {
        only = onlyThis
        also = []
        problem = ""
        outcome = null
        busy = true
        Agentd.ask("timeline_preview", {step: number, only: only}, (result, error) => {
            busy = false
            problem = error
            preview = result ?? null
        })
    }
    function goBack(step, onlyThis, paths) {
        busy = true
        Agentd.ask("timeline_go_back", {step: step, only: onlyThis, also: paths}, (result, error) => {
            busy = false
            preview = null
            problem = error
            outcome = result ?? null
            changed()
            look()
        })
    }
    function clock(time) {
        return new Date(time * 1000).toLocaleTimeString(Qt.locale(), "HH:mm:ss")
    }
    function brief(path) {
        return path.replace(/^\/(?:var\/)?home\/[^/]+\//, "~/")
    }

    onNumberChanged: { preview = null; outcome = null; problem = ""; details = null; soon.restart() }
    onPicturedChanged: {
        const asked = pictured?.step ?? 0
        if (!asked)
            return picture = ""
        if (screen.shown === asked)
            return
        Agentd.ask("timeline_picture", {step: asked}, (result, error) => {
            if (asked === pictured?.step) {
                screen.shown = asked
                picture = result ? "data:image/jpeg;base64," + result.pictures[0].image_jpeg_base64 : ""
            }
        })
    }

    // While it plays, only the step where it rests is read whole.
    Timer {
        id: soon
        interval: 120
        onTriggered: moment.look()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(moment.height * 0.46, moment.width * 0.5)
            visible: !moment.preview
            color: "black"

            Image {
                id: screen
                property int shown: 0
                anchors.fill: parent
                anchors.margins: 1
                fillMode: Image.PreserveAspectFit
                source: moment.picture
                Accessible.role: Accessible.Graphic
                Accessible.name: qsTr("The screen at this moment")
            }
            Note {
                anchors.centerIn: parent
                width: parent.width - 48
                visible: moment.picture === ""
                horizontalAlignment: Text.AlignHCenter
                quiet: true
                color: "#a19da0"
                text: qsTr("No picture of the screen. There is one after steps that use the screen.")
            }
            Rectangle {
                anchors { left: parent.left; bottom: parent.bottom }
                visible: moment.picture !== "" && moment.pictured?.step !== moment.number
                width: earlier.implicitWidth + 20
                height: 26
                color: "black"
                Note {
                    id: earlier
                    anchors.centerIn: parent
                    quiet: true
                    color: "#a19da0"
                    text: qsTr("As last seen at %1").arg(moment.pictured ? moment.clock(moment.pictured.time) : "")
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 12
            Layout.leftMargin: 24
            Layout.rightMargin: 24
            visible: !moment.preview
            enabled: !!moment.step
            spacing: 12

            Press {
                implicitWidth: 96
                text: moment.playing ? qsTr("Pause") : qsTr("Replay")
                onClicked: moment.play()
            }
            Press { implicitWidth: 44; text: "‹"; Accessible.name: qsTr("Step before"); onClicked: moment.move(1) }
            T.Slider {
                id: slider
                Layout.fillWidth: true
                implicitHeight: 32
                value: moment.place
                onMoved: moment.moveTo(value)
                Accessible.name: qsTr("Point in time")

                background: Rectangle {
                    y: (slider.height - height) / 2
                    width: slider.width
                    height: 2
                    color: Kirigami.Theme.disabledTextColor
                    Rectangle {
                        width: slider.visualPosition * parent.width
                        height: 2
                        color: Kirigami.Theme.textColor
                    }
                }
                handle: Rectangle {
                    x: slider.visualPosition * (slider.width - width)
                    y: (slider.height - height) / 2
                    width: 12
                    height: 20
                    color: Kirigami.Theme.textColor
                    border.width: slider.visualFocus ? 2 : 0
                    border.color: Kirigami.Theme.focusColor
                }
            }
            Press { implicitWidth: 44; text: "›"; Accessible.name: qsTr("Step after"); onClicked: moment.move(-1) }
            Note {
                quiet: true
                font.family: "JetBrains Mono"
                text: moment.step ? moment.clock(moment.step.time) : "--:--:--"
            }
        }
        Line { Layout.fillWidth: true; visible: !moment.preview }

        Flickable {
            id: view
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentHeight: content.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: content
                x: 24
                y: 20
                width: view.width - 48
                spacing: 8

                // What happened when going back
                Note {
                    Layout.fillWidth: true
                    visible: text !== ""
                    text: moment.problem
                    color: Kirigami.Theme.negativeTextColor
                }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.bottomMargin: 12
                    visible: !!moment.outcome
                    spacing: 16
                    Note {
                        Layout.fillWidth: true
                        text: {
                            const o = moment.outcome
                            if (!o)
                                return ""
                            const parts = [qsTr("Done. %1 files went back.").arg(o.file_count)]
                            if (o.actions.length)
                                parts.push(qsTr("Reversed: %1.").arg(o.actions.join(", ")))
                            if (o.kept)
                                parts.push(qsTr("%1 stayed as they are.").arg(o.kept.length))
                            if (o.problems)
                                parts.push(qsTr("Did not work: %1").arg(o.problems.join("; ")))
                            return parts.join(" ")
                        }
                    }
                    Press {
                        enabled: !moment.busy
                        text: qsTr("Go forward again")
                        onClicked: moment.goBack(moment.outcome.step, true, [])
                    }
                }

                // The question before it
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: !!moment.preview
                    spacing: 10

                    Note {
                        Layout.fillWidth: true
                        font.pixelSize: 24
                        font.weight: Font.Bold
                        text: moment.only ? qsTr("Take back only this step?") : qsTr("Go back to %1?").arg(moment.preview ? moment.clock(moment.preview.to) : "")
                        Accessible.role: Accessible.Heading
                    }
                    Note {
                        Layout.fillWidth: true
                        text: moment.only ? moment.step?.text ?? "" : qsTr("That is just before: %1").arg(moment.step?.text ?? "")
                    }
                    Note {
                        Layout.fillWidth: true
                        quiet: true
                        text: qsTr("What you changed yourself stays. You can go forward again afterwards.")
                    }
                    RowLayout {
                        Layout.topMargin: 6
                        Layout.bottomMargin: 10
                        spacing: 12
                        Press {
                            main: true
                            enabled: !moment.busy && !!moment.preview && (moment.preview.file_count + moment.preview.actions.length + moment.also.length > 0)
                            text: moment.busy ? qsTr("Working") : moment.only ? qsTr("Take it back") : qsTr("Go back")
                            onClicked: moment.goBack(moment.number, moment.only, moment.also)
                        }
                        Press { text: qsTr("Leave it"); enabled: !moment.busy; onClicked: moment.preview = null }
                    }
                    Heading {
                        count: (moment.preview?.file_count ?? 0) + (moment.preview?.actions.length ?? 0)
                        title: qsTr("This changes")
                        none: qsTr("Nothing on this computer")
                    }
                    Repeater {
                        model: moment.preview?.actions ?? []
                        Note { required property string modelData; Layout.fillWidth: true; text: qsTr("Reverse: %1").arg(modelData) }
                    }
                    Repeater {
                        model: moment.preview?.files ?? []
                        PathRow {
                            required property var modelData
                            path: modelData.path
                            note: modelData.do === "remove" ? qsTr("Goes away") : modelData.do === "bring back" ? qsTr("Comes back") : qsTr("Old version")
                        }
                    }
                    Note {
                        visible: (moment.preview?.file_count ?? 0) > (moment.preview?.files.length ?? 0)
                        quiet: true
                        text: qsTr("and %1 more").arg((moment.preview?.file_count ?? 0) - (moment.preview?.files.length ?? 0))
                    }
                    Heading {
                        visible: count > 0
                        Layout.topMargin: 12
                        count: moment.preview?.kept.length ?? 0
                        title: qsTr("These stay as they are")
                    }
                    Repeater {
                        model: moment.preview?.kept ?? []
                        PathRow {
                            id: keptRow
                            required property var modelData
                            path: modelData.path ?? modelData.setting
                            about: modelData.why
                            note: modelData.path ? qsTr("Go back too") : ""

                            Toggle {
                                visible: !!keptRow.modelData.path
                                Accessible.name: qsTr("Go back with %1 too").arg(keptRow.path)
                                onToggled: moment.also = checked ? [...moment.also, keptRow.modelData.path] : moment.also.filter(p => p !== keptRow.modelData.path)
                            }
                        }
                    }
                    Heading {
                        visible: count > 0
                        Layout.topMargin: 12
                        count: moment.preview?.cannot.length ?? 0
                        title: qsTr("These can't be taken back")
                    }
                    Repeater {
                        model: moment.preview?.cannot ?? []
                        PathRow {
                            required property var modelData
                            path: modelData.text
                            about: modelData.why
                        }
                    }
                }

                // The step itself
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: !moment.preview && !!moment.step
                    spacing: 8

                    Note {
                        Layout.fillWidth: true
                        font.pixelSize: 22
                        font.weight: Font.Bold
                        maximumLineCount: 3
                        elide: Text.ElideRight
                        text: moment.step?.text ?? ""
                        Accessible.role: Accessible.Heading
                    }
                    Note {
                        Layout.fillWidth: true
                        quiet: true
                        text: {
                            const s = moment.step
                            if (!s)
                                return ""
                            const who = s.agent === "you" ? qsTr("You") : s.agent
                            const took = s.seconds >= 1 ? qsTr(", took %1 s").arg(Math.round(s.seconds)) : ""
                            return `${who}, ${new Date(s.time * 1000).toLocaleString(Qt.locale(), Locale.ShortFormat)}${took}`
                        }
                    }
                    Note {
                        Layout.fillWidth: true
                        visible: text !== ""
                        text: moment.step?.error ? qsTr("It failed: %1").arg(moment.step.error) : ""
                        color: Kirigami.Theme.negativeTextColor
                    }
                    Note {
                        Layout.fillWidth: true
                        text: {
                            const s = moment.step
                            if (!s)
                                return ""
                            if (s.taken_back_by)
                                return qsTr("This was taken back.")
                            return ({
                                yes: qsTr("This can be taken back."), look: qsTr("This changed nothing."),
                                running: qsTr("This is still running."), files: s.why, no: s.why, gone: s.why, unknown: s.why,
                            })[s.back] ?? ""
                        }
                    }
                    RowLayout {
                        Layout.topMargin: 8
                        Layout.bottomMargin: 12
                        spacing: 12
                        Press {
                            main: true
                            enabled: moment.canGoBack && !moment.busy
                            text: qsTr("Go back to before this")
                            onClicked: moment.ask(false)
                        }
                        Press {
                            visible: !!moment.step && !moment.step.taken_back_by && ["yes", "files"].includes(moment.step.back)
                            enabled: !moment.busy
                            text: qsTr("Take back only this")
                            onClicked: moment.ask(true)
                        }
                    }
                    Heading {
                        visible: count > 0
                        count: moment.details?.files ?? 0
                        title: qsTr("Files it changed")
                    }
                    Repeater {
                        model: moment.details?.changed ?? []
                        ColumnLayout {
                            id: file
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: 6
                            PathRow {
                                path: file.modelData.path + (file.modelData.folder ? "/" : "")
                                note: ({created: qsTr("New"), changed: qsTr("Changed"), deleted: qsTr("Deleted")})[file.modelData.what]
                            }
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.bottomMargin: 8
                                visible: !!file.modelData.diff
                                implicitHeight: diff.implicitHeight + 20
                                color: Kirigami.Theme.alternateBackgroundColor
                                clip: true
                                Note {
                                    id: diff
                                    x: 12
                                    y: 10
                                    width: parent.width - 24
                                    font.family: "JetBrains Mono"
                                    font.pixelSize: 13
                                    wrapMode: Text.WrapAnywhere
                                    maximumLineCount: 30
                                    elide: Text.ElideRight
                                    text: (file.modelData.diff ?? "").split("\n").filter(l => !l.startsWith("@@")).join("\n")
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    component Heading: Note {
        property int count: 0
        property string title
        property string none

        Layout.fillWidth: true
        font.weight: Font.DemiBold
        text: count > 0 ? `${title} (${count})` : none
        Accessible.role: Accessible.Heading
    }
    component PathRow: ColumnLayout {
        id: line

        property string path
        property string about
        property string note
        default property alias extra: end.data

        Layout.fillWidth: true
        spacing: 2

        Line { Layout.fillWidth: true; Layout.bottomMargin: 6 }
        RowLayout {
            Layout.fillWidth: true
            spacing: 12

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2

                Note {
                    Layout.fillWidth: true
                    text: moment.brief(line.path)
                    elide: Text.ElideMiddle
                    wrapMode: Text.NoWrap
                }
                Note {
                    Layout.fillWidth: true
                    visible: text !== ""
                    quiet: true
                    text: line.about
                }
            }
            Note { quiet: true; text: line.note }
            RowLayout { id: end }
        }
    }
}
