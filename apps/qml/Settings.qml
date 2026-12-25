import QtQuick
import QtQuick.Layouts
import QtQuick.Window
import org.kde.kirigami as Kirigami

Window {
    id: window

    property string page
    property var pages: ({})
    property var found: null // settings that match the search, or null when nothing is searched
    property string problem
    readonly property var icons: ({
        look: "draw-brush", screen: "monitor", sound: "audio-volume-high-symbolic", network: "network-wireless-symbolic",
        power: "battery-080-symbolic", input: "input-mouse-symbolic", time: "clock", apps: "applications-all-symbolic",
        system: "computer-laptop-symbolic", agents: "irc-operator", memory: "bookmarks",
    })
    readonly property var names: ["look", "screen", "sound", "network", "power", "input", "time", "apps", "system", "agents", "memory"]
    readonly property var ownPages: ({agents: agentsPage, memory: memoryPage}) // those that are not a list of settings
    readonly property var shown: found ?? (pages[page]?.settings ?? []).filter(s => s.unavailable === undefined)

    function show_page(name) {
        search.text = ""
        page = names.includes(name) ? name : "look"
        view.contentY = 0
        read()
    }
    function read() {
        if (page in ownPages) {
            if (own.item)
                own.item.look()
            return
        }
        if (search.text)
            return find()
        const asked = page
        Agentd.ask("setting_list", {page: asked, all_choices: true}, (result, error) => {
            problem = error
            if (result && !same(pages[asked], result[asked]))
                pages = Object.assign({}, pages, result)
        })
    }
    // Rows are made anew only when something is different, so that what a person is typing stays.
    function same(a, b) {
        return JSON.stringify(a) === JSON.stringify(b)
    }
    function find() {
        const words = search.text
        if (!words.trim()) {
            found = null
            return
        }
        Agentd.ask("setting_find", {query: words, count: 25}, (result, error) => {
            problem = error
            const usable = (result ?? []).filter(s => s.unavailable === undefined)
            if (search.text === words && !same(found, usable))
                found = usable
        })
    }

    width: 1040
    height: 720
    minimumWidth: 720
    minimumHeight: 480
    visible: true
    title: qsTr("Settings")
    color: Kirigami.Theme.backgroundColor
    Component.onCompleted: show_page(page)
    onActiveChanged: if (active) read()

    Connections {
        target: Agentd
        function onChanged() { window.read() }
    }
    Timer {
        id: soon
        interval: 200
        onTriggered: window.find()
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
                placeholderText: qsTr("Search settings")
                onTextChanged: { if (text) soon.restart(); else window.found = null }
                Keys.onEscapePressed: text = ""
            }
            Repeater {
                model: window.names

                SideItem {
                    required property string modelData
                    Layout.fillWidth: true
                    text: window.titles[modelData]
                    icon.name: window.icons[modelData]
                    current: window.page === modelData && !window.found
                    onClicked: window.show_page(modelData)
                }
            }
            Item { Layout.fillHeight: true }
        }
        Line { Layout.fillHeight: true; Layout.preferredWidth: 1 }

        Flickable {
            id: view
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentHeight: content.implicitHeight + 56
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: content
                x: Math.max(32, (view.width - width) / 2)
                y: 28
                width: Math.min(view.width - 64, 760)
                spacing: 0

                Note {
                    Layout.bottomMargin: 12
                    text: window.found ? qsTr("Found") : window.titles[window.page] ?? ""
                    font.pixelSize: 28
                    font.weight: Font.Bold
                    Accessible.role: Accessible.Heading
                }
                Note {
                    Layout.fillWidth: true
                    visible: text !== ""
                    text: window.problem
                    color: Kirigami.Theme.negativeTextColor
                }
                Note {
                    visible: window.found !== null && window.found.length === 0
                    text: qsTr("Nothing has these words.")
                    quiet: true
                }
                Repeater {
                    model: window.page in window.ownPages && !window.found ? [] : window.shown

                    SettingRow {
                        required property var modelData
                        Layout.fillWidth: true
                        setting: modelData
                        onChanged: window.read()
                    }
                }
                Loader {
                    id: own
                    Layout.fillWidth: true
                    active: window.page in window.ownPages && !window.found
                    visible: active
                    sourceComponent: window.ownPages[window.page] ?? null
                }
                Loader {
                    Layout.fillWidth: true
                    active: window.page === "network" && !window.found
                    visible: active
                    sourceComponent: Wifi {}
                }
                Loader {
                    Layout.fillWidth: true
                    active: window.page === "system" && !window.found
                    visible: active
                    sourceComponent: update
                }
                Note {
                    Layout.topMargin: 28
                    Layout.bottomMargin: 12
                    visible: more.count > 0
                    text: qsTr("More")
                    font.weight: Font.DemiBold
                    Accessible.role: Accessible.Heading
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 10

                    Repeater {
                        id: more
                        model: window.found ? [] : Object.entries(window.pages[window.page]?.more ?? {})

                        Press {
                            required property var modelData
                            text: modelData[1]
                            onClicked: Agentd.openKdePage(modelData[0])
                        }
                    }
                }
            }
        }
    }

    readonly property var titles: ({
        look: qsTr("Look"), screen: qsTr("Screen"), sound: qsTr("Sound"), network: qsTr("Network"), power: qsTr("Power"),
        input: qsTr("Mouse and keyboard"), time: qsTr("Time and language"), apps: qsTr("Default apps"), system: qsTr("System"), agents: qsTr("Agents"), memory: qsTr("Memory"),
    })

    Component { id: agentsPage; Agents {} }
    Component { id: memoryPage; Memory {} }
    Component {
        id: update
        RowLayout {
            id: row
            property string outcome
            property bool busy: false

            spacing: 24
            ColumnLayout {
                Layout.fillWidth: true
                Layout.topMargin: 12
                Layout.bottomMargin: 12
                Note { text: qsTr("System update") }
                Note {
                    Layout.fillWidth: true
                    quiet: true
                    text: row.busy ? qsTr("Downloading. You can go on working.") : row.outcome || qsTr("Takes effect after a restart")
                }
            }
            Press {
                enabled: !row.busy
                text: row.busy ? qsTr("Updating") : qsTr("Update")
                onClicked: {
                    row.busy = true
                    Agentd.ask("system_update", {}, (result, error) => {
                        row.busy = false
                        row.outcome = error || qsTr("Done. Restart to use the newest version.")
                    })
                }
            }
        }
    }
}
