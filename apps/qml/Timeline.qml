// The time machine: everything agents did, as a list to replay and to go back on.
import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import QtQuick.Window
import org.kde.kirigami as Kirigami

Window {
    id: window

    property string page // the number of a step to show, or empty for the latest
    property int chosen: 0 // the step that is shown
    property bool hasMore: false
    property bool isReading: false
    property bool isLoaded: false
    property var agentNames: []
    property var kept: null // what timeline_settings answers
    property string problem
    property bool playing: false
    readonly property int row: rowOf(chosen, steps.count)
    readonly property var current: row >= 0 ? JSON.parse(steps.get(row).json) : null

    function show_page(name) {
        if (Number(name) > 0)
            choose(Number(name))
        read()
    }
    // The count is only there so that this is worked out again when the list grows.
    function rowOf(step, count) {
        for (let i = 0; i < count; ++i) {
            if (steps.get(i).step === step)
                return i
        }
        return -1
    }
    function choose(step) {
        chosen = step
        list.positionViewAtIndex(Math.max(0, row), ListView.Contain)
    }
    function move(by) {
        const next = row + by
        if (next >= 0 && next < steps.count)
            choose(steps.get(next).step)
        else
            playing = false
        if (next > steps.count - 20)
            readOlder()
    }
    function asked(more) {
        const args = {contains: search.text.trim(), only_changes: onlyChanges.checked, agent: agent.value}
        return Object.assign(args, more)
    }
    function entry(step) {
        return {step: step.step, json: JSON.stringify(step), day: new Date(step.time * 1000).toLocaleDateString(Qt.locale(), Locale.LongFormat)}
    }
    function restart() {
        steps.clear()
        isLoaded = false
        read()
    }
    // New steps go on top and known ones are updated in place, so that the list stays where it was scrolled to.
    function read() {
        const wanted = asked({count: 60})
        Agentd.ask("timeline_list", wanted, (result, error) => {
            if (JSON.stringify(wanted) !== JSON.stringify(asked({count: 60})))
                return
            problem = error
            if (!result)
                return
            agentNames = result.agents
            if (!isLoaded || (steps.count && !result.steps.some(s => s.step <= steps.get(0).step))) {
                steps.clear() // so much is new that there would be a hole
                hasMore = result.more
            }
            for (const step of result.steps.slice().reverse()) {
                const at = rowOf(step.step, steps.count)
                const item = entry(step)
                if (at < 0 && (steps.count === 0 || step.step > steps.get(0).step))
                    steps.insert(0, item)
                else if (at >= 0 && steps.get(at).json !== item.json)
                    steps.set(at, item)
            }
            isLoaded = true
            if (rowOf(chosen, steps.count) < 0 && steps.count)
                chosen = steps.get(0).step
        })
        Agentd.ask("timeline_settings", {}, (result, error) => { if (result) kept = result })
    }
    function readOlder() {
        if (!hasMore || isReading || !steps.count)
            return
        isReading = true
        Agentd.ask("timeline_list", asked({count: 100, before: steps.get(steps.count - 1).step}), (result, error) => {
            isReading = false
            if (!result)
                return
            hasMore = result.more
            for (const step of result.steps)
                steps.append(entry(step))
        })
    }

    width: 1180
    height: 780
    minimumWidth: 860
    minimumHeight: 560
    visible: true
    title: qsTr("Time machine")
    color: Kirigami.Theme.backgroundColor
    Component.onCompleted: show_page(page)
    onActiveChanged: if (active) read()

    ListModel { id: steps }
    Timer {
        interval: 2000
        running: window.active
        repeat: true
        onTriggered: window.read()
    }
    Timer {
        interval: 1200
        running: window.playing
        repeat: true
        onTriggered: window.move(-1)
    }
    Timer {
        id: soon
        interval: 250
        onTriggered: window.restart()
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        ColumnLayout {
            Layout.preferredWidth: 400
            Layout.maximumWidth: 400
            Layout.fillHeight: true
            spacing: 0

            Entry {
                id: search
                Layout.fillWidth: true
                Layout.margins: 12
                Layout.bottomMargin: 8
                placeholderText: qsTr("Search steps and files")
                onTextEdited: soon.restart()
                Keys.onEscapePressed: { text = ""; window.restart() }
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 12
                Layout.rightMargin: 12
                Layout.bottomMargin: 12
                spacing: 12

                Choose {
                    id: agent
                    Layout.fillWidth: true
                    Accessible.name: qsTr("Agent")
                    value: ""
                    choices: [{value: "", label: qsTr("Everyone")}, ...window.agentNames.map(n => ({value: n, label: n}))]
                    onChosen: value => { agent.value = value; window.restart() }
                }
                Note { text: qsTr("Only changes"); quiet: true }
                Toggle {
                    id: onlyChanges
                    Accessible.name: qsTr("Only changes")
                    onToggled: window.restart()
                }
            }
            Line { Layout.fillWidth: true }

            ListView {
                id: list
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                activeFocusOnTab: true
                model: steps
                currentIndex: window.row
                highlightFollowsCurrentItem: false
                Accessible.role: Accessible.List
                Accessible.name: qsTr("What agents did")
                Keys.onUpPressed: window.move(-1)
                Keys.onDownPressed: window.move(1)
                onAtYEndChanged: if (atYEnd) window.readOlder()

                section.property: "day"
                section.delegate: Note {
                    required property string section
                    width: ListView.view.width
                    leftPadding: 16
                    topPadding: 14
                    bottomPadding: 6
                    quiet: true
                    font.weight: Font.DemiBold
                    text: section
                    Accessible.role: Accessible.Heading
                }
                delegate: TimelineStep {
                    required property string json
                    width: ListView.view.width
                    step: JSON.parse(json)
                    current: step.step === window.chosen
                    onClicked: { window.playing = false; window.chosen = step.step }
                }

                Note {
                    anchors { fill: parent; margins: 24 }
                    visible: steps.count === 0
                    quiet: true
                    text: window.problem || (!window.isLoaded ? "" : search.text || agent.value || onlyChanges.checked
                        ? qsTr("Nothing fits.") : qsTr("What agents do on this computer shows up here, step by step."))
                }
            }
            Line { Layout.fillWidth: true }
            RowLayout {
                Layout.fillWidth: true
                Layout.margins: 12
                spacing: 12

                Note {
                    Layout.fillWidth: true
                    quiet: true
                    text: window.kept ? qsTr("Uses %1 of %2 GB. The oldest goes first.").arg(window.kept.used_gb.toFixed(1)).arg(window.kept.limit_gb) : ""
                }
                Note { text: qsTr("Pictures"); quiet: true }
                Toggle {
                    Accessible.name: qsTr("Keep pictures of the screen")
                    checked: window.kept?.pictures === "on"
                    onToggled: Agentd.ask("timeline_settings", {pictures: checked ? "on" : "off"}, () => window.read())
                }
            }
        }
        Line { Layout.fillHeight: true; Layout.preferredWidth: 1 }

        TimelineBack {
            Layout.fillWidth: true
            Layout.fillHeight: true
            step: window.current
            place: steps.count ? 1 - Math.max(0, window.row) / Math.max(1, steps.count - 1) : 0
            playing: window.playing
            // The screen stays as it was until a later step has a picture.
            pictured: {
                for (let i = Math.max(0, window.row); i < steps.count && window.row >= 0; ++i) {
                    const seen = JSON.parse(steps.get(i).json)
                    if (seen.picture)
                        return seen
                }
                return null
            }
            onPlay: {
                if (!window.playing && window.row === 0)
                    window.choose(steps.get(steps.count - 1).step)
                window.playing = !window.playing
            }
            onMove: by => { window.playing = false; window.move(by) }
            onMoveTo: place => window.choose(steps.get(Math.round((1 - place) * (steps.count - 1))).step)
            onChanged: window.read()
        }
    }
}
