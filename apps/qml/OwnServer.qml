// A model on a server that the person chose, such as Ollama on another computer.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: own

    property string server
    property string model
    property string problem

    signal saved()

    spacing: 10

    Helper {
        id: helper
        onEnded: error => {
            own.problem = error
            if (!error) {
                key.clear()
                own.saved()
            }
        }
    }

    Entry {
        id: address
        Layout.fillWidth: true
        text: own.server
        placeholderText: qsTr("Address, such as http://localhost:11434/v1")
    }
    Entry {
        id: name
        Layout.fillWidth: true
        text: own.model
        placeholderText: qsTr("Name of the model on that server")
    }
    Entry {
        id: key
        Layout.fillWidth: true
        echoMode: TextInput.Password
        placeholderText: qsTr("Key, if the server needs one")
    }
    Note {
        Layout.fillWidth: true
        quiet: true
        text: qsTr("What the agent reads on this computer for your task is sent to that server.")
    }
    Note {
        Layout.fillWidth: true
        visible: text !== ""
        text: own.problem
        color: Kirigami.Theme.negativeTextColor
    }
    Press {
        enabled: !helper.running && address.text.trim() !== "" && name.text.trim() !== ""
        text: qsTr("Use this server")
        onClicked: {
            helper.run(["server"])
            helper.tell(JSON.stringify({server: address.text.trim(), model: name.text.trim(), key: key.text}))
        }
    }
}
