// Phones that may watch agents, answer their questions and stop them.
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: phones

    property bool allowed: false
    property bool anywhere: false
    property var paired: []
    property var square: [] // rows of 0 and 1, while a phone can be paired
    property string address
    property bool busy: false

    signal failed(string reason)

    function look() {
        Agentd.ask("phone_show", {}, (result, error) => {
            if (!result)
                return
            allowed = result.on
            anywhere = result.anywhere
            // A switch that was pressed in vain goes back.
            allowedChanged()
            anywhereChanged()
            if (square.length && (!allowed || result.phones.length > paired.length))
                square = []
            paired = result.phones
        })
    }
    function act(action, args) {
        busy = true
        square = []
        Agentd.ask(action, args, (result, error) => {
            busy = false
            failed(error)
            look()
        })
    }
    function pair() {
        Agentd.ask("phone_pair", {}, (result, error) => {
            failed(error)
            if (result) {
                address = result.address
                square = result.square
                ends.interval = result.seconds * 1000
                ends.restart()
            }
        })
    }

    spacing: 0

    Timer {
        id: ends
        onTriggered: phones.square = []
    }
    Timer {
        interval: 1500
        repeat: true
        running: phones.square.length > 0
        onTriggered: phones.look()
    }

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 12
        Layout.bottomMargin: 12
        spacing: 24

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Note { text: qsTr("Control agents from your phone") }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: qsTr("See what they do, answer their questions and stop them. Only phones you pair get in.")
            }
        }
        Toggle {
            checked: phones.allowed
            enabled: !phones.busy
            Accessible.name: qsTr("Control agents from your phone")
            onToggled: phones.act(checked ? "phone_on" : "phone_off", {})
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.leftMargin: 20
        Layout.bottomMargin: 12
        visible: phones.allowed
        spacing: 24

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Note { text: qsTr("Also away from home") }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: qsTr("Through Tailscale, a service of another company. It needs an account there and its app on your phone. Without it, the phone has to be on the same network.")
            }
        }
        Toggle {
            checked: phones.anywhere
            enabled: !phones.busy
            Accessible.name: qsTr("Also away from home")
            onToggled: phones.act("phone_on", {anywhere: checked})
        }
    }
    Repeater {
        model: phones.allowed ? phones.paired : []

        RowLayout {
            id: row
            required property var modelData

            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.minimumHeight: 46
            Note {
                Layout.fillWidth: true
                text: row.modelData.name
                elide: Text.ElideRight
                wrapMode: Text.NoWrap
            }
            Note {
                quiet: true
                text: qsTr("Last here %1").arg(new Date(row.modelData.seen * 1000).toLocaleString(Qt.locale(), Locale.ShortFormat))
            }
            Press {
                implicitHeight: 32
                danger: true
                text: qsTr("Remove")
                Accessible.name: qsTr("Remove %1").arg(row.modelData.name)
                onClicked: phones.act("phone_remove", {phone: row.modelData.id})
            }
        }
    }
    Press {
        Layout.leftMargin: 20
        Layout.bottomMargin: 14
        visible: phones.allowed && phones.square.length === 0
        enabled: !phones.busy
        text: qsTr("Pair a phone")
        onClicked: phones.pair()
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.leftMargin: 20
        Layout.bottomMargin: 16
        visible: phones.square.length > 0
        spacing: 24

        Canvas {
            id: canvas
            implicitWidth: 236
            implicitHeight: 236
            Accessible.role: Accessible.Graphic
            Accessible.name: qsTr("Square for the phone's camera")
            onPaint: {
                const rows = phones.square, brush = getContext("2d")
                brush.fillStyle = "white"
                brush.fillRect(0, 0, width, height)
                if (!rows.length)
                    return
                const size = Math.floor(width / (rows.length + 8))
                const start = Math.floor((width - size * rows.length) / 2)
                brush.fillStyle = "black"
                rows.forEach((row, y) => [...row].forEach((dark, x) => {
                    if (dark === "1")
                        brush.fillRect(start + x * size, start + y * size, size, size)
                }))
            }
            Connections {
                target: phones
                function onSquareChanged() { canvas.requestPaint() }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.alignment: Qt.AlignTop
            spacing: 10
            Note {
                Layout.fillWidth: true
                text: phones.anywhere ? qsTr("Switch on Tailscale on your phone, then point its camera at this square and open the link.")
                                      : qsTr("Connect your phone to the same network, then point its camera at this square and open the link.")
            }
            Note {
                Layout.fillWidth: true
                visible: !phones.anywhere
                quiet: true
                text: qsTr("The first time, the browser warns that it does not know this computer. Go on anyway. Do this only in a network you trust, such as at home.")
            }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: qsTr("It works for one phone, for five minutes.")
            }
            Press {
                text: qsTr("Cancel")
                onClicked: phones.square = []
            }
        }
    }
    Line { Layout.fillWidth: true }
}
