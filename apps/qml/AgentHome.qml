// The first thing a new person sees: choose who works for you, then say what you want done.
import QtQuick
import QtQuick.Layouts
import QtQuick.Templates as T
import QtQuick.Window
import org.kde.kirigami as Kirigami

Window {
    id: window

    property string page // "choose", "ask", or empty while it is being found out
    property var home: null // what agentd.agent_home says about this account
    property var models: [] // the open models, from agentd
    property string suggested
    property bool stopped: false
    property bool signingIn: false
    property bool ownServer: false
    property bool allModels: false
    property string problem

    readonly property string claude: "claude"
    readonly property string open: "zorvak-agent"
    readonly property bool claudeReady: home?.claude.signed_in ?? false
    readonly property bool openReady: (home?.open.installed ?? false) && (home.open.server !== "" || models.some(m => m.in_use))
    readonly property bool ready: home?.choice === claude ? claudeReady : home?.choice === open ? openReady : false
    readonly property string who: home?.choice === claude ? "Claude" : home?.open.server ? home.open.model
        : models.find(m => m.in_use)?.title ?? ""
    readonly property bool loading: models.some(m => m.downloaded_percent !== undefined)

    function show_page(name) {
        if (["choose", "ask"].includes(name))
            page = name
        look()
    }
    function look() {
        looker.run(["state"])
        readModels()
        readStopped()
    }
    function readStopped() {
        Agentd.ask("status", {}, (result, error) => { if (result) stopped = result.agents_stopped })
    }
    function readModels(then) {
        Agentd.ask("model_list", {}, (result, error) => {
            if (result) {
                models = result.models
                suggested = result.suggested
            }
            if (then)
                then()
        })
    }
    function choose(agent) {
        problem = ""
        chooser.agent = agent
        chooser.run(["choose", agent])
    }
    // A server used before would win over the model on this computer.
    function useModel(model) {
        const use = () => Agentd.ask("model_use", {model: model.name}, (result, error) => {
            problem = error
            if (!error)
                readModels(() => home.open.server ? local.run(["local"]) : choose(open))
        })
        problem = ""
        if (model.installed) {
            use()
            return
        }
        Agentd.ask("model_install", {model: model.name}, (result, error) => {
            problem = error
            readModels()
            if (!error && page === "choose")
                use()
        })
        soon.restart()
    }
    function start() {
        const task = field.text.trim()
        if (!ready || starter.running || speech.running)
            return
        problem = ""
        starter.run(["start", home.choice, "--", task])
    }

    width: 1000
    height: 760
    minimumWidth: 640
    minimumHeight: 480
    visible: true
    title: qsTr("Agent home")
    color: Kirigami.Theme.backgroundColor
    Component.onCompleted: show_page(page)
    onActiveChanged: if (active) look()
    onProblemChanged: if (problem) scroll.contentY = 0
    onPageChanged: if (page === "ask") field.forceActiveFocus()

    Connections {
        target: Agentd
        function onChanged() { window.readStopped() }
    }
    Helper {
        id: looker
        onLine: said => {
            window.home = said
            if (window.signingIn && window.claudeReady) {
                window.signingIn = false
                window.choose(window.claude)
            } else if (window.page === "") {
                // Whether an open model is ready is agentd's to say.
                window.readModels(() => { if (window.page === "") window.page = window.ready ? "ask" : "choose" })
            }
        }
        onEnded: error => { if (error) window.problem = error }
    }
    Helper {
        id: chooser
        property string agent
        onEnded: error => {
            window.problem = error
            if (error)
                return
            window.home = Object.assign({}, window.home, {choice: agent})
            window.page = "ask"
        }
    }
    Helper {
        id: local
        onEnded: error => {
            window.problem = error
            if (error)
                return
            window.home = Object.assign({}, window.home, {open: {installed: true, server: "", model: ""}})
            window.choose(window.open)
        }
    }
    Helper {
        id: starter
        onEnded: error => {
            window.problem = error
            if (!error)
                window.close() // the agent's own window takes over
        }
    }
    Helper {
        id: signIn
        onEnded: error => {
            window.problem = error
            window.signingIn = !error
        }
    }
    Helper {
        id: speech
        property string step
        property real level: 0
        property int percent: 0
        onLine: said => {
            step = said.state
            level = said.level ?? 0
            percent = said.percent ?? 0
            if (said.state === "done")
                field.append(said.text)
        }
        onEnded: error => {
            step = ""
            window.problem = error
            looker.run(["state"])
            field.forceActiveFocus()
        }
    }
    Timer {
        interval: 2000
        repeat: true
        running: window.signingIn
        onTriggered: looker.run(["state"])
    }
    Timer {
        interval: 1000
        repeat: true
        running: window.loading
        onTriggered: window.readModels()
    }
    Timer {
        id: soon // agentd needs a moment before it lists a new download
        interval: 500
        onTriggered: window.readModels()
    }

    Flickable {
        id: scroll
        anchors.fill: parent
        contentHeight: column.implicitHeight + 2 * column.y
        boundsBehavior: Flickable.StopAtBounds
        clip: true

        ColumnLayout {
            id: column
            x: (parent.width - width) / 2
            y: 44
            width: Math.min(scroll.width - 72, 860)
            spacing: 0

            Note {
                Layout.fillWidth: true
                text: window.page === "choose" ? qsTr("Who should work for you?") : window.page === "ask" ? qsTr("What do you want done?") : ""
                font.pixelSize: 34
                font.weight: Font.Bold
                Accessible.role: Accessible.Heading
            }
            Note {
                Layout.fillWidth: true
                Layout.topMargin: 14
                visible: text !== ""
                text: window.problem
                color: Kirigami.Theme.negativeTextColor
            }

            // Choose an agent
            ColumnLayout {
                Layout.fillWidth: true
                Layout.topMargin: 10
                visible: window.page === "choose"
                spacing: 20

                Note {
                    Layout.fillWidth: true
                    text: qsTr("An agent does things on this computer for you. It can open programs, change settings and work with your files. Pick one; you can change it at any time.")
                    lineHeight: 1.25
                }
                AgentCard {
                    Layout.fillWidth: true
                    current: window.home?.choice === window.claude
                    title: "Claude"
                    about: qsTr("Claude Code, an agent from Anthropic. It needs the internet and a paid Claude plan or a Claude Console account. What it reads for your task is sent to Anthropic.")

                    Note {
                        Layout.fillWidth: true
                        visible: window.signingIn || window.claudeReady
                        font.weight: Font.DemiBold
                        text: window.claudeReady ? (window.home.claude.account ? qsTr("Signed in as %1").arg(window.home.claude.account) : qsTr("Signed in"))
                            : qsTr("Go on in the terminal window, and then in the browser. This page notices when you are signed in.")
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 12
                        Press {
                            main: !window.openReady || window.claudeReady
                            enabled: window.home !== null && !signIn.running
                            text: window.claudeReady ? qsTr("Use Claude") : window.home?.claude.installed ? qsTr("Sign in to Claude") : qsTr("Install and sign in")
                            onClicked: window.claudeReady ? window.choose(window.claude) : signIn.run(["open-sign-in"])
                        }
                        Press {
                            visible: !window.claudeReady
                            enabled: window.home !== null && !signIn.running
                            text: qsTr("I pay by use, with Claude Console")
                            onClicked: signIn.run(["open-sign-in", "--console"])
                        }
                    }
                    Note {
                        Layout.fillWidth: true
                        visible: !window.claudeReady
                        quiet: true
                        text: qsTr("Claude Code comes from Anthropic, under Anthropic's terms, and signs you in by itself. ZorvakOS never sees your password.")
                    }
                }
                AgentCard {
                    Layout.fillWidth: true
                    visible: window.home?.open.installed ?? false
                    current: window.home?.choice === window.open
                    title: qsTr("An open model")
                    about: qsTr("Free, and it runs on this computer, so what you ask stays here. It makes more mistakes than a large model and is slow without a good graphics card.")

                    ColumnLayout {
                        id: list
                        // First what suits this computer; the rest when asked for.
                        readonly property var few: window.models.filter(m => m.installed || m.name === window.suggested || m.downloaded_percent !== undefined)

                        Layout.fillWidth: true
                        spacing: 0
                        Repeater {
                            model: window.allModels ? window.models : list.few
                            ModelRow {
                                required property var modelData
                                Layout.fillWidth: true
                                model: modelData
                                suggested: modelData.name === window.suggested
                                onUse: window.useModel(modelData)
                            }
                        }
                        Note {
                            Layout.fillWidth: true
                            visible: window.models.length > 0 && window.suggested === ""
                            text: qsTr("This computer has too little memory for an open model of its own. One on a server works.")
                        }
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 12
                        Press {
                            visible: window.models.length > list.few.length
                            text: window.allModels ? qsTr("Show fewer models") : qsTr("Show all models")
                            onClicked: window.allModels = !window.allModels
                        }
                        Press {
                            text: qsTr("Use a server of my own")
                            onClicked: window.ownServer = !window.ownServer
                        }
                        Press {
                            visible: window.home?.open.server ? true : false
                            text: qsTr("Go on with %1").arg(window.home?.open.model ?? "")
                            onClicked: window.choose(window.open)
                        }
                    }
                    OwnServer {
                        Layout.fillWidth: true
                        visible: window.ownServer
                        server: window.home?.open.server ?? ""
                        model: window.home?.open.model ?? ""
                        onSaved: {
                            window.home = Object.assign({}, window.home, {open: {installed: true, server: "own", model: ""}})
                            looker.run(["state"])
                            window.choose(window.open)
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 16
                    Press {
                        text: window.ready ? qsTr("Back") : qsTr("Not now")
                        onClicked: window.ready ? window.page = "ask" : window.close()
                    }
                    Note {
                        Layout.fillWidth: true
                        quiet: true
                        visible: !window.ready
                        text: qsTr("You find this again in the menu, as Agent home.")
                    }
                }
            }

            // Say what to do
            ColumnLayout {
                Layout.fillWidth: true
                Layout.topMargin: 14
                visible: window.page === "ask"
                spacing: 16

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    Note {
                        Layout.maximumWidth: column.width - 260
                        text: window.ready ? qsTr("%1 will do it").arg(window.who) : qsTr("No agent is ready")
                        elide: Text.ElideRight
                        wrapMode: Text.NoWrap
                    }
                    Press {
                        text: window.ready ? qsTr("Change") : qsTr("Choose one")
                        Accessible.name: qsTr("Choose another agent")
                        onClicked: window.page = "choose"
                    }
                    Item { Layout.fillWidth: true }
                    Press {
                        visible: window.home?.skills ?? false
                        text: qsTr("Skills")
                        onClicked: Agentd.open("/usr/share/applications/zorvak-skills.desktop")
                    }
                }
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.max(150, Math.min(field.implicitHeight, 320))

                    CutBox {
                        anchors.fill: parent
                        cut: 16
                        fill: Kirigami.Theme.alternateBackgroundColor
                        line: field.activeFocus ? Kirigami.Theme.textColor
                            : Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.18)
                    }
                    Flickable {
                        anchors { fill: parent; margins: 3 }
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds

                        T.TextArea.flickable: T.TextArea {
                            id: field

                            function append(words) {
                                insert(length, (length && !/\s$/.test(text) ? " " : "") + words)
                                cursorPosition = length
                            }

                            padding: 18
                            implicitHeight: contentHeight + 2 * padding + 6
                            wrapMode: TextEdit.Wrap
                            textFormat: TextEdit.PlainText
                            font.family: Application.font.family
                            font.pixelSize: 19
                            color: Kirigami.Theme.textColor
                            selectionColor: Kirigami.Theme.highlightColor
                            selectedTextColor: Kirigami.Theme.highlightedTextColor
                            selectByMouse: true
                            KeyNavigation.priority: KeyNavigation.BeforeItem
                            KeyNavigation.tab: speak
                            Accessible.name: qsTr("What do you want done?")
                            Keys.onPressed: event => {
                                if ([Qt.Key_Return, Qt.Key_Enter].includes(event.key) && !(event.modifiers & Qt.ShiftModifier)) {
                                    event.accepted = true
                                    if (text.trim())
                                        window.start()
                                }
                            }

                            Note {
                                x: field.padding
                                y: field.padding
                                width: parent.width - 2 * field.padding
                                visible: field.text === "" && !field.preeditText
                                text: qsTr("Type it in your own words, as you would ask a person")
                                color: Kirigami.Theme.disabledTextColor
                                font.pixelSize: 19
                                Accessible.ignored: true
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Press {
                        id: speak
                        enabled: speech.step !== "writing" && window.home !== null
                        text: !speech.running ? (window.home?.speech_ready ? qsTr("Speak") : qsTr("Speak (60 MB download, once)"))
                            : speech.step === "listening" ? qsTr("Done speaking") : speech.step === "writing" ? qsTr("Writing it down") : qsTr("Cancel")
                        onClicked: !speech.running ? speech.run(["listen"]) : speech.step === "listening" ? speech.tell("") : speech.cancel()
                    }
                    Rectangle {
                        // How loud it is, to see that the microphone works.
                        visible: speech.step === "listening"
                        implicitWidth: 120
                        implicitHeight: 8
                        color: Kirigami.Theme.alternateBackgroundColor
                        Accessible.ignored: true
                        Rectangle {
                            height: parent.height
                            width: parent.width * Math.min(1, Math.sqrt(speech.level))
                            color: Kirigami.Theme.textColor
                        }
                    }
                    Note {
                        Layout.fillWidth: true
                        quiet: true
                        text: speech.step === "listening" ? qsTr("Listening. Your voice stays on this computer.")
                            : speech.step === "downloading" ? qsTr("Getting what understands speech, %1%").arg(speech.percent) : ""
                    }
                    Press {
                        main: true
                        enabled: window.ready && !window.stopped && !starter.running && !speech.running && field.text.trim() !== ""
                        implicitWidth: 140
                        text: qsTr("Start")
                        onClicked: window.start()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: window.stopped
                    spacing: 16
                    Note {
                        Layout.fillWidth: true
                        text: qsTr("Agents are stopped, so nothing can start.")
                        color: Kirigami.Theme.negativeTextColor
                    }
                    Press {
                        text: qsTr("Let agents work")
                        onClicked: Agentd.ask("resume", {}, (result, error) => { window.problem = error; window.look() })
                    }
                }
                Note {
                    Layout.topMargin: 10
                    text: qsTr("Or start from one of these")
                    font.weight: Font.DemiBold
                    Accessible.role: Accessible.Heading
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 12
                    Repeater {
                        model: [
                            qsTr("Show me what this computer can do"),
                            qsTr("Find what takes up the most space on the disk"),
                            qsTr("Install the programs I need for school"),
                            qsTr("Sort the files in my Downloads folder"),
                        ]
                        Press {
                            required property string modelData
                            text: modelData
                            onClicked: {
                                field.text = modelData
                                field.cursorPosition = field.length
                                field.forceActiveFocus()
                            }
                        }
                    }
                }
                Note {
                    Layout.fillWidth: true
                    Layout.topMargin: 10
                    quiet: true
                    text: qsTr("The agent works in a window you can watch. Meta+Shift+Escape stops every agent at any time.")
                }
            }
        }
    }
}
