// One open model in the list of the agent home.
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: row

    required property var model // as model_list describes it
    property bool suggested: false
    readonly property bool loading: model.downloaded_percent !== undefined
    readonly property bool tooBig: model.speed === "too big for this computer"

    signal use()

    spacing: 0

    Line { Layout.fillWidth: true }
    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: 10
        Layout.bottomMargin: 10
        spacing: 16

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Note {
                Layout.fillWidth: true
                text: row.suggested ? qsTr("%1, suggested for this computer").arg(row.model.title) : row.model.title
                font.weight: Font.DemiBold
                elide: Text.ElideRight
                wrapMode: Text.NoWrap
            }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: row.model.about
                visible: text !== ""
            }
            Note {
                Layout.fillWidth: true
                quiet: true
                text: [
                    qsTr("%1 GB").arg(row.model.size_gb),
                    {"fast": qsTr("Fast here"), "usable": qsTr("Usable here"), "slow": qsTr("Slow here")}[row.model.speed] ?? qsTr("Too big for this computer"),
                    row.model.license,
                ].join("  ·  ")
            }
        }
        Note {
            visible: row.loading
            text: qsTr("Downloading, %1%").arg(row.model.downloaded_percent ?? 0)
        }
        Press {
            visible: !row.loading
            enabled: row.model.installed || !row.tooBig
            text: row.model.installed ? qsTr("Use") : qsTr("Download")
            Accessible.name: `${text} ${row.model.title}`
            onClicked: row.use()
        }
    }
}
