import QtQuick
import QtQuick.Layouts
import QtQuick.Window
import org.kde.kirigami as Kirigami

Window {
    id: window

    property string page // a program to show, "installed", a category, or empty for the start
    property var apps: null // null while they are being looked up
    property var installed: ({})
    property var working: ({})
    property var details: null
    property string problem
    readonly property var categories: [
        ["", qsTr("Start here"), "go-home-symbolic"], ["installed", qsTr("Installed"), "checkmark"],
        ["AudioVideo", qsTr("Music and video"), "applications-multimedia-symbolic"], ["Game", qsTr("Games"), "applications-games-symbolic"],
        ["Graphics", qsTr("Pictures and design"), "applications-graphics-symbolic"], ["Network", qsTr("Internet"), "applications-internet-symbolic"],
        ["Office", qsTr("Office"), "applications-office-symbolic"], ["Development", qsTr("Programming"), "applications-development-symbolic"],
        ["Education", qsTr("Learning"), "applications-education-symbolic"], ["Science", qsTr("Science"), "applications-science-symbolic"],
        ["System", qsTr("System"), "applications-system-symbolic"], ["Utility", qsTr("Tools"), "applications-utilities-symbolic"],
    ]
    readonly property bool isDetails: page.includes(".")
    readonly property bool isBusy: Object.keys(working).length > 0

    function show_page(name) {
        if (!name.includes("."))
            search.text = ""
        problem = ""
        details = null
        apps = null
        page = name
        read()
    }
    function read() {
        Agentd.ask("app_list", {}, (result, error) => {
            if (result)
                installed = result.reduce((all, a) => Object.assign(all, {[a.id]: Object.assign({installed: true}, a)}), {})
            if (page === "installed" && !search.text)
                apps = Object.values(installed)
        })
        const asked = page, words = search.text.trim()
        if (isDetails) {
            Agentd.ask("app_details", {app_id: asked}, (result, error) => {
                if (page === asked) {
                    problem = error
                    details = result ?? null
                }
            })
        } else if (page !== "installed" || words) {
            const args = {query: words, count: words ? 40 : 200, category: words || page === "installed" ? "" : page}
            Agentd.ask("app_search", args, (result, error) => {
                if (page === asked && search.text.trim() === words) {
                    problem = error
                    apps = result ?? []
                }
            })
        }
    }
    function work(action, id, name) {
        problem = ""
        working = Object.assign({}, working, {[id]: {step: qsTr("Starting"), percent: -1}})
        Agentd.ask(action, {app_id: id}, (result, error) => {
            const rest = Object.assign({}, working)
            delete rest[id]
            working = rest
            read()
            if (error)
                failed = `${name}: ${error}`
        })
    }
    property string failed

    width: 1080
    height: 740
    minimumWidth: 760
    minimumHeight: 480
    visible: true
    title: qsTr("Store")
    color: Kirigami.Theme.backgroundColor
    Component.onCompleted: show_page(page)

    Connections {
        target: Agentd
        function onChanged() { window.read() }
    }
    Timer {
        // Also shows what agents install, but only while someone looks.
        interval: window.isBusy ? 700 : 3000
        running: window.active || window.isBusy
        repeat: true
        onTriggered: Agentd.ask("app_progress", {}, (result, error) => {
            if (result && JSON.stringify(result) !== JSON.stringify(window.working))
                window.working = result
        })
    }
    Timer {
        id: soon
        interval: 250
        onTriggered: { window.page = window.isDetails ? "" : window.page; window.details = null; window.read() }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        ColumnLayout {
            Layout.preferredWidth: 240
            Layout.maximumWidth: 240
            Layout.fillHeight: true
            spacing: 0

            Entry {
                id: search
                Layout.fillWidth: true
                Layout.margins: 12
                placeholderText: qsTr("Search programs")
                onTextEdited: soon.restart()
                Keys.onEscapePressed: window.show_page("")
            }
            Repeater {
                model: window.categories

                SideItem {
                    required property var modelData
                    Layout.fillWidth: true
                    text: modelData[1]
                    icon.name: modelData[2]
                    current: window.page === modelData[0] && !search.text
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
                    text: window.isDetails ? window.details?.name ?? "" : search.text ? qsTr("Found")
                        : window.categories.find(c => c[0] === window.page)?.[1] ?? ""
                    font.pixelSize: 28
                    font.weight: Font.Bold
                    Accessible.role: Accessible.Heading
                }
                Press {
                    visible: window.isDetails
                    text: qsTr("Back")
                    onClicked: search.text ? (window.page = "", window.details = null, window.read()) : window.show_page("")
                }
                Press {
                    visible: window.page === "installed" && !search.text
                    enabled: !window.working["all"]
                    text: window.working["all"] ? qsTr("Updating") : qsTr("Update all")
                    onClicked: {
                        window.working = Object.assign({}, window.working, {all: {step: "", percent: -1}})
                        Agentd.ask("app_update", {}, (result, error) => {
                            const rest = Object.assign({}, window.working)
                            delete rest["all"]
                            window.working = rest
                            window.failed = error || (result.includes("could not") ? result : "")
                            window.read()
                        })
                    }
                }
            }
            Repeater {
                model: [window.problem, window.failed].filter(t => t)

                Note {
                    required property string modelData
                    Layout.fillWidth: true
                    Layout.leftMargin: 28
                    Layout.rightMargin: 28
                    Layout.bottomMargin: 8
                    text: modelData
                    color: Kirigami.Theme.negativeTextColor
                    maximumLineCount: 5
                    elide: Text.ElideRight
                }
            }
            Note {
                Layout.leftMargin: 28
                visible: !window.isDetails && !window.problem && (window.apps === null || window.apps.length === 0)
                text: window.apps === null ? qsTr("Looking. The first time, the list of programs is downloaded.")
                    : window.page === "installed" ? qsTr("Nothing is installed from the store yet.") : qsTr("Nothing has these words.")
                quiet: true
            }
            ListView {
                id: list
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.leftMargin: 12
                Layout.rightMargin: 12
                visible: !window.isDetails
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: window.apps ?? []
                reuseItems: true

                delegate: AppRow {
                    required property var modelData
                    width: ListView.view.width
                    app: Object.assign({}, modelData, window.installed[modelData.id] ? {
                        installed: true, icon: window.installed[modelData.id].icon || modelData.icon,
                        version: window.installed[modelData.id].version, update: window.installed[modelData.id].update,
                    } : {installed: false})
                    showVersion: window.page === "installed" && !search.text
                    progress: window.working[modelData.id]
                    onClicked: window.show_page(app.id)
                    onInstall: window.work("app_install", app.id, app.name)
                    onUpdate: window.work("app_update", app.id, app.name)
                    onOpen: Agentd.open(window.installed[app.id].menu)
                }
            }
            Flickable {
                id: about
                readonly property var app: window.details ?? ({})
                readonly property var have: window.installed[app.id]
                readonly property var progress: window.working[app.id]

                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: window.isDetails && window.details !== null
                clip: true
                contentHeight: facts.implicitHeight + 40
                boundsBehavior: Flickable.StopAtBounds

                ColumnLayout {
                    id: facts
                    x: 28
                    width: Math.min(about.width - 56, 760)
                    spacing: 16

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 20

                        Kirigami.Icon {
                            Layout.preferredWidth: 80
                            Layout.preferredHeight: 80
                            source: about.have?.icon || about.app.icon
                                || (about.app.source === "windows" ? "application-x-ms-dos-executable" : "application-x-executable")
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            Note { Layout.fillWidth: true; text: about.app.summary ?? "" }
                            Note {
                                Layout.fillWidth: true
                                quiet: true
                                text: [about.app.publisher, about.app.version, about.app.license].filter(t => t).join("  ·  ")
                                elide: Text.ElideRight
                                maximumLineCount: 2
                            }
                        }
                    }
                    RowLayout {
                        spacing: 12
                        Press {
                            main: enabled
                            enabled: !about.progress && !about.app.cannot_install
                            text: about.have ? qsTr("Open") : qsTr("Install")
                            onClicked: about.have ? Agentd.open(about.have.menu)
                                                  : window.work("app_install", about.app.id, about.app.name)
                        }
                        Press {
                            visible: !!about.have
                            enabled: !about.progress
                            danger: true
                            text: qsTr("Remove")
                            onClicked: window.work("app_remove", about.app.id, about.app.name)
                        }
                        Note {
                            visible: !!about.progress
                            text: (about.progress?.step ?? "") + (about.progress?.percent >= 0 ? ` ${about.progress.percent}%` : "")
                        }
                    }
                    Note {
                        Layout.fillWidth: true
                        visible: about.app.source === "windows"
                        quiet: true
                        text: about.app.cannot_install ?? (qsTr("This is a Windows program. Many work here, but not all of them. It gets a Windows folder of its own, and removing it removes everything in that folder.")
                              + (about.app.asks_questions ? " " + qsTr("Its installer will ask you some questions.") : ""))
                    }
                    ListView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 240
                        visible: count > 0
                        orientation: ListView.Horizontal
                        spacing: 12
                        clip: true
                        model: about.app.pictures ?? []
                        delegate: Image {
                            required property string modelData
                            height: 240
                            width: status === Image.Ready ? 240 * implicitWidth / implicitHeight : 380
                            sourceSize.height: 480
                            source: modelData
                            asynchronous: true
                            Accessible.role: Accessible.Graphic
                            Accessible.name: qsTr("Picture of the program")
                        }
                    }
                    Note { Layout.fillWidth: true; text: about.app.description ?? ""; lineHeight: 1.3 }
                    Press {
                        visible: /^https?:/.test(about.app.homepage ?? "")
                        text: qsTr("Website")
                        onClicked: Qt.openUrlExternally(about.app.homepage)
                    }
                }
            }
        }
    }
}
