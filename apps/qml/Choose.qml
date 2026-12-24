// A list to choose from. A long one can be searched.
import QtQuick
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

T.Button {
    id: choose

    property var choices: []
    property string value
    readonly property var current: choices.find(c => c.value === value)

    signal chosen(string value)

    implicitWidth: 280
    implicitHeight: 38
    leftPadding: 12
    rightPadding: 34
    text: current ? current.label : value === "none" ? qsTr("None") : value
    hoverEnabled: true
    Accessible.role: Accessible.ComboBox
    onClicked: list.open()

    contentItem: Note {
        text: choose.text
        wrapMode: Text.NoWrap
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
        Accessible.ignored: true
    }
    background: Rectangle {
        color: choose.hovered ? Kirigami.Theme.alternateBackgroundColor : "transparent"
        border.width: 1.5
        border.color: choose.visualFocus || list.visible ? Kirigami.Theme.textColor
            : Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.25)

        Kirigami.Icon {
            anchors { right: parent.right; rightMargin: 10; verticalCenter: parent.verticalCenter }
            width: 16
            height: 16
            source: "arrow-down"
        }
    }

    T.Popup {
        id: list

        readonly property bool isLong: choose.choices.length > 12
        readonly property var shown: {
            const words = filter.text.toLowerCase()
            return words ? choose.choices.filter(c => `${c.label} ${c.value}`.toLowerCase().includes(words)) : choose.choices
        }

        y: choose.height + 2
        width: choose.width
        height: Math.min(rows.contentHeight, 320) + (isLong ? 46 : 0) + 4
        margins: 8
        padding: 2
        modal: true
        dim: false
        onOpened: {
            filter.text = ""
            rows.currentIndex = shown.findIndex(c => c.value === choose.value)
            rows.positionViewAtIndex(Math.max(0, rows.currentIndex), ListView.Center);
            (isLong ? filter : rows).forceActiveFocus()
        }

        background: Rectangle {
            color: Kirigami.Theme.backgroundColor
            border.width: 1.5
            border.color: Kirigami.Theme.textColor
        }
        contentItem: Item {
            Entry {
                id: filter
                visible: list.isLong
                width: parent.width
                placeholderText: qsTr("Search")
                Keys.onDownPressed: rows.forceActiveFocus()
                Keys.onReturnPressed: if (list.shown.length) rows.take(list.shown[Math.max(0, rows.currentIndex)].value)
                onTextChanged: rows.currentIndex = 0
            }
            ListView {
                id: rows

                function take(value) {
                    list.close()
                    choose.chosen(value)
                }

                y: list.isLong ? 44 : 0
                width: parent.width
                height: parent.height - y
                clip: true
                model: list.shown
                boundsBehavior: Flickable.StopAtBounds
                keyNavigationEnabled: true
                Keys.onReturnPressed: if (currentIndex >= 0) take(list.shown[currentIndex].value)

                delegate: T.ItemDelegate {
                    id: row
                    required property var modelData
                    required property int index

                    width: rows.width
                    implicitHeight: 36
                    leftPadding: 12
                    rightPadding: 12
                    text: modelData.label
                    onClicked: rows.take(modelData.value)

                    contentItem: Note {
                        text: row.text
                        wrapMode: Text.NoWrap
                        elide: Text.ElideRight
                        verticalAlignment: Text.AlignVCenter
                        font.weight: row.modelData.value === choose.value ? Font.DemiBold : Font.Normal
                        Accessible.ignored: true
                    }
                    background: Rectangle {
                        color: row.hovered || row.ListView.isCurrentItem ? Kirigami.Theme.alternateBackgroundColor : "transparent"
                    }
                }
            }
        }
    }
}
