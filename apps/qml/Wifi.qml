// The Wi-Fi networks in reach.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: wifi

    property var networks: []
    property string asked // the network whose password is being typed
    property string busy
    property string problem

    function look() {
        Agentd.ask("network_wifi_list", {}, (result, error) => networks = result ?? [])
    }
    function join(name, password) {
        busy = name
        problem = ""
        Agentd.ask("network_wifi_connect", {name: name, password: password}, (result, error) => {
            busy = ""
            problem = error
            if (!error)
                asked = ""
            look()
        })
    }

    visible: networks.length > 0
    spacing: 0
    Component.onCompleted: look()

    Note {
        Layout.topMargin: 24
        Layout.bottomMargin: 8
        text: qsTr("Networks")
        font.weight: Font.DemiBold
        Accessible.role: Accessible.Heading
    }
    Note {
        Layout.fillWidth: true
        visible: text !== ""
        text: wifi.problem
        color: Kirigami.Theme.negativeTextColor
    }
    Repeater {
        model: wifi.networks.slice(0, 15)

        ColumnLayout {
            id: network
            required property var modelData
            readonly property string name: modelData.name

            spacing: 0
            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 8
                Layout.bottomMargin: 8
                spacing: 12

                Kirigami.Icon {
                    Layout.preferredWidth: 22
                    Layout.preferredHeight: 22
                    source: `network-wireless-connected-${Math.min(100, 25 * Math.ceil(network.modelData.signal / 25)).toString().padStart(2, "0")}`
                    fallback: "network-wireless"
                }
                Note { Layout.fillWidth: true; text: network.name; wrapMode: Text.NoWrap; elide: Text.ElideRight }
                Note { visible: network.modelData.connected; text: qsTr("Connected"); quiet: true }
                Entry {
                    id: password
                    visible: wifi.asked === network.name
                    onVisibleChanged: if (visible) forceActiveFocus()
                    implicitWidth: 200
                    echoMode: TextInput.Password
                    placeholderText: qsTr("Password")
                    onAccepted: wifi.join(network.name, text)
                }
                Press {
                    visible: !network.modelData.connected
                    enabled: wifi.busy === ""
                    text: wifi.busy === network.name ? qsTr("Joining") : qsTr("Join")
                    Accessible.name: qsTr("Join %1").arg(network.name)
                    onClicked: {
                        if (network.modelData.secured && !password.visible)
                            wifi.asked = network.name
                        else
                            wifi.join(network.name, password.text)
                    }
                }
            }
            Line { Layout.fillWidth: true }
        }
    }
}
