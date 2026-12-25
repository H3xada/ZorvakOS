import QtQuick
import QtQuick.Layouts
import QtQuick.Window
import org.kde.kirigami as Kirigami

Window {
    id: window

    property string page // mine, automations, teach, store, or the code of a skill that an agent suggests
    property var mine: null // null while they are being read
    property var found: null
    property var shown: null // the skill that is open, over any page
    property bool isMine: false
    property bool isBusy: false
    property string problem
    property string news
    property string folder // of the file that news is about
    readonly property var pages: [
        ["mine", qsTr("My skills"), "checkmark"], ["automations", qsTr("Automations"), "chronometer"],
        ["teach", qsTr("Teach"), "input-mouse"], ["store", qsTr("Find skills"), "download"],
    ]

    function show_page(name) {
        shown = null
        say("")
        page = pages.some(p => p[0] === name) ? name : /^[0-9a-f]{12}$/.test(name) ? "store" : "mine"
        read()
        if (/^[0-9a-f]{12}$/.test(name))
            look(name)
    }
    function say(text, error) {
        news = error ? "" : text
        problem = error ?? ""
        folder = ""
    }
    function read() {
        Agentd.ask("skill_list", {}, (result, error) => {
            if (error)
                say("", error)
            else if (JSON.stringify(result) !== JSON.stringify(mine))
                mine = result
        })
        if (page === "automations")
            Agentd.ask("automation_list", {}, (result, error) => {
                if (result && JSON.stringify(result) !== JSON.stringify(automations.list))
                    automations.list = result
            })
        if (page === "teach")
            Agentd.ask("teach_status", {}, (result, error) => {
                if (result && JSON.stringify(result) !== JSON.stringify(teach.lesson))
                    teach.lesson = result
            })
        if (page === "store")
            find()
    }
    function find() {
        const words = search.text.trim()
        if (/^(https:|[/~])/.test(words))
            return // the address of a skill, opened with Return
        Agentd.ask("skill_search", {query: words}, (result, error) => {
            if (search.text.trim() !== words)
                return
            if (error)
                say("", error)
            if (JSON.stringify(result ?? []) !== JSON.stringify(found))
                found = result ?? []
        })
    }
    // Opens a skill from the store, a file or an address, before it is installed.
    function look(source) {
        say(qsTr("Reading it"))
        Agentd.ask("skill_details", {source: source}, (result, error) => {
            say("", error)
            isMine = false
            shown = result ?? null
        })
    }
    function open(name) {
        say("")
        Agentd.ask("skill_read", {name: name}, (result, error) => {
            say("", error)
            isMine = true
            shown = result ?? null
        })
    }
    function act(action, args, done) {
        say("")
        isBusy = true
        Agentd.ask(action, args, (result, error) => {
            isBusy = false
            say("", error)
            if (!error && done)
                done(result)
            read()
        })
    }

    width: 1000
    height: 720
    minimumWidth: 760
    minimumHeight: 480
    visible: true
    title: qsTr("Skills")
    color: Kirigami.Theme.backgroundColor
    Component.onCompleted: show_page(page)

    Connections {
        target: Agentd
        function onChanged() { window.read() }
    }
    Timer {
        // While someone teaches, the window they teach in is the active one, not this.
        interval: teach.lesson.on ? 700 : 3000
        running: window.page === "teach" || (window.page === "automations" && window.active)
        repeat: true
        onTriggered: window.read()
    }
    Timer { id: soon; interval: 250; onTriggered: window.find() }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        ColumnLayout {
            Layout.preferredWidth: 240
            Layout.maximumWidth: 240
            Layout.fillHeight: true
            spacing: 0

            Item { Layout.preferredHeight: 12 }
            Repeater {
                model: window.pages

                SideItem {
                    required property var modelData
                    Layout.fillWidth: true
                    text: modelData[1]
                    icon.name: modelData[2]
                    current: window.page === modelData[0]
                    onClicked: window.show_page(modelData[0])
                }
            }
            Item { Layout.fillHeight: true }
        }
        Line { Layout.fillHeight: true; Layout.preferredWidth: 1 }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            RowLayout {
                Layout.fillWidth: true
                Layout.margins: 28
                Layout.bottomMargin: 12
                spacing: 16

                Note {
                    Layout.fillWidth: true
                    text: window.shown ? window.shown.name : window.pages.find(p => p[0] === window.page)?.[1] ?? ""
                    font.pixelSize: 28
                    font.weight: Font.Bold
                    Accessible.role: Accessible.Heading
                }
                Press { visible: !!window.shown; text: qsTr("Back"); onClicked: { window.shown = null; window.say("") } }
            }
            Note {
                Layout.fillWidth: true
                Layout.leftMargin: 28
                Layout.rightMargin: 28
                Layout.bottomMargin: 8
                visible: !!text
                text: window.problem || window.news
                color: window.problem ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.textColor
                maximumLineCount: 12
                elide: Text.ElideRight
            }
            Press {
                Layout.leftMargin: 28
                Layout.bottomMargin: 12
                visible: !!window.folder
                text: qsTr("Open its folder")
                onClicked: Qt.openUrlExternally(encodeURI("file://" + window.folder))
            }

            SkillFacts {
                id: facts
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: !!window.shown
                skill: window.shown ?? ({})
                isMine: window.isMine
                isBusy: window.isBusy
                onInstall: window.act("skill_install", {source: skill.name, seen: skill.seen}, text => {
                    window.open(skill.name)
                })
                onRun: inputs => window.act("skill_run", {name: skill.name, inputs: inputs}, result => {
                    answer = typeof result === "string" ? result : [result.done, result.answer].filter(t => t).join("\n\n")
                })
                onShare: window.act("skill_share", {name: skill.name}, result => {
                    window.say(qsTr("It is in %1, for you to give to others.").arg(result.file)
                               + (result.look_at.length ? " " + qsTr("Look at these lines first, they may be private:") + "\n" + result.look_at.join("\n") : ""))
                    window.folder = result.file.replace(/[^/]*$/, "")
                })
                onRemove: window.act("skill_remove", {name: skill.name}, () => window.shown = null)
                onAutomate: {
                    const name = skill.name
                    window.show_page("automations")
                    automations.add(name)
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.leftMargin: 12
                Layout.rightMargin: 12
                visible: !window.shown && (window.page === "mine" || window.page === "store")
                spacing: 8

                Entry {
                    id: search
                    Layout.fillWidth: true
                    Layout.leftMargin: 16
                    Layout.rightMargin: 16
                    visible: window.page === "store"
                    placeholderText: qsTr("Search, or the address of a skill")
                    onTextEdited: soon.restart()
                    onAccepted: if (/^(https:|[/~])/.test(text.trim())) window.look(text.trim())
                }
                Note {
                    Layout.fillWidth: true
                    Layout.leftMargin: 16
                    visible: rows.count === 0 && !window.problem
                    quiet: true
                    text: rows.model === null || window[window.page === "mine" ? "mine" : "found"] === null ? qsTr("Looking")
                        : window.page === "mine" ? qsTr("There are none yet. Teach one, find one, or let your AI agent save what it has worked out.")
                        : qsTr("Nothing has these words.")
                }
                ListView {
                    id: rows
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    model: (window.page === "mine" ? window.mine : window.found) ?? []

                    delegate: SkillRow {
                        required property var modelData
                        width: ListView.view.width
                        skill: modelData
                        mark: modelData.broken ? qsTr("Broken") : modelData.installed ? qsTr("Installed")
                            : modelData.runs_by_itself ? "" : qsTr("Needs an AI agent")
                        onClicked: window.page === "mine" || modelData.installed ? window.open(modelData.name) : window.look(modelData.name)
                    }
                }
            }
            Automations {
                id: automations
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: !window.shown && window.page === "automations"
                skills: window.mine ?? []
                onAct: (action, args, done) => window.act(action, args, done)
            }
            Teach {
                id: teach
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: !window.shown && window.page === "teach"
                onAct: (action, args) => window.act(action, args, null)
                onSave: (name, description) => {
                    const plain = name.normalize("NFKD").toLowerCase().replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]+/g, "-")
                    const id = plain.replace(/^-+|-+$/g, "").slice(0, 64).replace(/-+$/, "") || "my-skill"
                    window.act("teach_save", {name: id, description: description}, () => { window.show_page("mine"); window.open(id) })
                }
            }
        }
    }
}
