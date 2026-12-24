// One setting, with the control that suits it.
import QtQuick
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Templates as T
import org.kde.kirigami as Kirigami

ColumnLayout {
    id: row

    required property var setting
    property string problem

    signal changed(string id)

    function change(value) {
        problem = ""
        Agentd.ask("setting_change", {changes: {[setting.id]: String(value)}}, (result, error) => {
            problem = error
            changed(setting.id)
        })
    }

    spacing: 0

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 12
        Layout.bottomMargin: 12
        spacing: 24

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2

            Note { Layout.fillWidth: true; text: row.setting.label }
            Note {
                Layout.fillWidth: true
                visible: text !== ""
                quiet: true
                text: row.setting.help ?? ""
            }
            Note {
                Layout.fillWidth: true
                visible: text !== ""
                text: row.problem
                color: Kirigami.Theme.negativeTextColor
                font.pixelSize: 13
            }
        }
        Loader {
            sourceComponent: ({switch: toggle, choice: choose, number: Number.isFinite(row.setting.high) ? level : entry,
                               picture: picture, color: color, text: row.setting.choices ? choose : entry})[row.setting.kind]
        }
    }
    Line { Layout.fillWidth: true }

    Component {
        id: toggle
        Toggle {
            checked: row.setting.value === "on"
            Accessible.name: row.setting.label
            onToggled: row.change(checked ? "on" : "off")
        }
    }
    Component {
        id: choose
        Choose {
            choices: row.setting.choices
            value: row.setting.value
            Accessible.name: row.setting.label
            onChosen: value => row.change(value)
        }
    }
    Component {
        id: level
        Level {
            from: row.setting.low
            to: row.setting.high
            stepSize: row.setting.step
            unit: row.setting.unit
            value: Number(row.setting.value)
            Accessible.name: row.setting.label
            onChosen: value => { if (Number(value.toFixed(2)) !== Number(row.setting.value)) row.change(Number(value.toFixed(2))) }
        }
    }
    Component {
        id: entry
        Entry {
            text: row.setting.value
            Accessible.name: row.setting.label
            onEditingFinished: if (text !== row.setting.value) row.change(text)
        }
    }
    Component {
        id: color
        Row {
            spacing: 6

            Repeater {
                model: row.setting.choices

                T.AbstractButton {
                    id: swatch
                    required property var modelData
                    readonly property bool isNone: modelData.value === "none"

                    width: 28
                    height: 28
                    text: modelData.label
                    checked: modelData.value === row.setting.value
                    Accessible.role: Accessible.RadioButton
                    Accessible.checked: checked
                    onClicked: row.change(modelData.value)

                    background: Rectangle {
                        color: swatch.isNone ? "transparent" : swatch.modelData.value
                        border.width: swatch.checked || swatch.visualFocus ? 3 : swatch.isNone ? 1.5 : 0
                        border.color: swatch.checked || swatch.visualFocus ? Kirigami.Theme.textColor : Kirigami.Theme.disabledTextColor

                        Rectangle {
                            visible: swatch.isNone
                            anchors.centerIn: parent
                            width: 30
                            height: 1.5
                            rotation: -45
                            color: Kirigami.Theme.disabledTextColor
                        }
                    }
                }
            }
        }
    }
    Component {
        id: picture
        RowLayout {
            spacing: 12

            Image {
                Layout.preferredWidth: 96
                Layout.preferredHeight: 54
                source: row.setting.value.startsWith("/") ? `file://${row.setting.value}` : ""
                sourceSize.width: 192
                fillMode: Image.PreserveAspectCrop
                asynchronous: true
                Accessible.ignored: true
            }
            Press {
                text: qsTr("Choose")
                Accessible.name: qsTr("Choose %1").arg(row.setting.label.toLowerCase())
                onClicked: files.open()
            }
            Press {
                text: qsTr("Default")
                Accessible.name: qsTr("Default %1").arg(row.setting.label.toLowerCase())
                onClicked: row.change("default")
            }
            FileDialog {
                id: files
                title: row.setting.label
                nameFilters: [qsTr("Pictures (*.png *.jpg *.jpeg *.webp *.svg *.avif *.jxl *.bmp)")]
                onAccepted: row.change(decodeURIComponent(selectedFile.toString().replace(/^file:\/\//, "")))
            }
        }
    }
}
