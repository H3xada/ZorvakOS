import QtQuick

// Shown while the desktop starts: the eyes open, and a line fills up.
Rectangle {
    id: root

    property int stage // set by ksplashqml, from 1 to 6

    color: "#070708"

    Image {
        id: eyes
        anchors.centerIn: parent
        source: "eyes.svg"
        sourceSize.width: Math.round(root.height * 0.3)
        opacity: root.stage > 0 ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: 400 } }
    }
    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        y: parent.height * 0.72
        width: eyes.width
        height: 3
        color: "#2d2d33"
        Rectangle {
            width: parent.width * Math.min(root.stage, 6) / 6
            height: parent.height
            color: "#e5132b"
            Behavior on width { NumberAnimation { duration: 250 } }
        }
    }
}
