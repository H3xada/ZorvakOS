import QtQuick
import org.kde.plasma.private.keyboardindicator as KeyboardIndicator
import org.kde.plasma.private.sessions as Sessions
import org.zorvakos.agents
import org.zorvakos.ui

// The lock screen. kscreenlocker provides "authenticator" and "wallpaper", and
// shows a plain lock screen of its own if this file ever fails to load.
Item {
    id: root

    // kscreenlocker looks for these three.
    property bool viewVisible: false
    property bool debug: false
    signal clearPassword()

    property string message: ""
    property bool open: false // unlocked without a password
    property date now: new Date()

    readonly property color ground: "#070708"
    readonly property color ink: "#efece8"
    readonly property color quiet: "#c4c0bf"
    readonly property color red: "#e5132b"
    readonly property color redText: "#ff5a6a"
    readonly property real unit: Math.max(0.6, Math.min(width / 1600, height / 900))

    implicitWidth: 800
    implicitHeight: 600

    function say(text) {
        if (text) {
            message = text;
            forget.restart();
        }
    }

    onClearPassword: field.clear()
    Component.onCompleted: {
        authenticator.startAuthenticating();
        field.forceActiveFocus();
    }

    Connections {
        target: authenticator
        function onFailed(kind) {
            if (kind !== 0) { // a fingerprint or card reader; the password still works
                return;
            }
            field.clear();
            root.say(i18n("Wrong password"));
            shake.start();
            again.restart();
        }
        function onSucceeded() {
            if (authenticator.hadPrompt) {
                Qt.quit();
            } else {
                root.open = true;
            }
        }
        function onInfoMessageChanged() { root.say(authenticator.infoMessage); }
        function onErrorMessageChanged() { root.say(authenticator.errorMessage); }
        function onPromptForSecretChanged() { field.forceActiveFocus(); }
    }
    Timer { id: again; interval: 2500; onTriggered: authenticator.startAuthenticating() }
    Timer { id: forget; interval: 5000; onTriggered: root.message = "" }
    Timer {
        interval: 60050 - (root.now.getSeconds() * 1000 + root.now.getMilliseconds())
        running: true
        repeat: true
        onTriggered: root.now = new Date()
    }

    Sessions.SessionManagement {
        id: session
        onAboutToSuspend: field.clear()
    }
    KeyboardIndicator.KeyState { id: caps; key: Qt.Key_CapsLock }
    AgentFeed { id: agents }

    MouseArea {
        anchors.fill: parent
        onClicked: field.forceActiveFocus()
    }

    // The same black as the picture that comes with ZorvakOS, so it only shows
    // as a card when someone put a picture of their own behind it.
    CutBox {
        x: 70 * root.unit
        anchors.verticalCenter: parent.verticalCenter
        width: 560 * root.unit
        height: card.height + 80 * root.unit
        color: root.ground
        cut: 24 * root.unit

        Column {
            id: card
            x: 40 * root.unit
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - 80 * root.unit
            spacing: 0

            Text {
                text: Qt.formatTime(root.now, "HH:mm")
                color: root.ink
                font.family: "JetBrains Mono"
                font.pixelSize: 158 * root.unit
                font.weight: Font.Bold
                font.letterSpacing: -9 * root.unit
                lineHeight: 0.95
            }
            Text {
                text: Qt.formatDate(root.now, "dddd d MMMM")
                color: root.quiet
                font.pixelSize: 24 * root.unit
            }
            Item { width: 1; height: 38 * root.unit }

            Rectangle {
                id: box
                width: parent.width
                height: 60 * root.unit
                color: "#0b0b0d"
                border.width: 2
                border.color: field.activeFocus ? root.ink : "#5b5a60"
                visible: !root.open

                TextInput {
                    id: field
                    anchors { fill: parent; leftMargin: 20 * root.unit; rightMargin: 64 * root.unit }
                    enabled: !again.running
                    focus: true
                    echoMode: TextInput.Password
                    passwordCharacter: "\u25A0"
                    passwordMaskDelay: 0
                    color: root.ink
                    selectionColor: "#3a3a42"
                    font.pixelSize: 24 * root.unit
                    font.letterSpacing: length > 0 ? 6 * root.unit : 0
                    verticalAlignment: TextInput.AlignVCenter
                    clip: true
                    inputMethodHints: Qt.ImhSensitiveData | Qt.ImhHiddenText | Qt.ImhNoPredictiveText | Qt.ImhNoAutoUppercase
                    cursorDelegate: Rectangle { width: 3; color: root.red; visible: field.activeFocus }
                    Accessible.role: Accessible.EditableText
                    Accessible.passwordEdit: true
                    Accessible.name: i18n("Password")
                    onAccepted: authenticator.respond(text)
                    onEnabledChanged: if (enabled) forceActiveFocus()
                    Keys.onEscapePressed: clear()

                    Text {
                        anchors.fill: parent
                        visible: field.length === 0
                        text: i18n("Password")
                        color: "#a19da0"
                        font.pixelSize: 20 * root.unit
                        verticalAlignment: Text.AlignVCenter
                        leftPadding: 10
                    }
                }
                Rectangle {
                    anchors { right: parent.right; top: parent.top; bottom: parent.bottom }
                    width: height
                    color: enter.containsMouse ? "#ff2a42" : root.red
                    Accessible.role: Accessible.Button
                    Accessible.name: i18n("Unlock")
                    Text {
                        anchors.centerIn: parent
                        text: "\u2192"
                        color: "white"
                        font.pixelSize: 26 * root.unit
                    }
                    MouseArea {
                        id: enter
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: field.accepted()
                    }
                }
                SequentialAnimation {
                    id: shake
                    NumberAnimation { target: box; property: "x"; to: 12; duration: 50 }
                    NumberAnimation { target: box; property: "x"; to: -12; duration: 80 }
                    NumberAnimation { target: box; property: "x"; to: 0; duration: 50 }
                }
            }
            CutButton {
                visible: root.open
                focus: root.open
                width: parent.width
                text: i18n("Unlock")
                onClicked: Qt.quit()
            }

            Item { width: 1; height: 16 * root.unit }
            Text {
                width: parent.width
                height: 28 * root.unit
                text: root.message || (caps.locked ? i18n("Caps Lock is on") : "")
                textFormat: Text.PlainText
                color: root.redText
                font.pixelSize: 17 * root.unit
                elide: Text.ElideRight
                Accessible.role: Accessible.AlertMessage
                Accessible.name: text
            }

            // Says that agents work, but not what they do: anyone can read this.
            Row {
                visible: agents.working.length > 0
                height: 44 * root.unit
                spacing: 20 * root.unit
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: i18np("1 agent is still working", "%1 agents are still working", agents.working.length)
                    color: root.redText
                    font.pixelSize: 17 * root.unit
                }
                LockButton { unit: root.unit; text: i18n("Kill all agents"); onClicked: agents.stop() }
            }
            Row {
                spacing: 20 * root.unit
                height: 44 * root.unit
                LockButton { unit: root.unit; text: i18n("Sleep"); visible: session.canSuspend; onClicked: session.suspend() }
                LockButton { unit: root.unit; text: i18n("Switch user"); visible: session.canSwitchUser; onClicked: session.switchUser() }
            }
        }
    }
}
