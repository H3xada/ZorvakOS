import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid
import org.zorvakos.agents

PlasmoidItem {
    id: root

    readonly property bool onDesktop: Plasmoid.location === PlasmaCore.Types.Floating
    readonly property string who: agents.working.length === 1 ? agents.working[0] : agents.working.length > 1 ? i18n("%1 agents", agents.working.length) : ""
    readonly property string headline: !agents.connected ? i18n("No connection") : agents.stopped ? i18n("Agents are stopped") : who || i18n("No agent is working")

    property string problem: ""

    AgentFeed {
        id: agents
        onFailed: (action, reason) => root.problem = reason
        onDone: root.problem = ""
    }

    Plasmoid.icon: "zorvakos"
    Plasmoid.backgroundHints: PlasmaCore.Types.NoBackground
    Plasmoid.status: agents.working.length > 0 || agents.stopped ? PlasmaCore.Types.ActiveStatus : PlasmaCore.Types.PassiveStatus
    toolTipMainText: headline
    toolTipSubText: agents.steps.length > 0 ? agents.steps[0].text : ""
    preferredRepresentation: onDesktop ? fullRepresentation : compactRepresentation

    compactRepresentation: MouseArea {
        Layout.minimumWidth: row.implicitWidth + 24
        Layout.preferredWidth: Layout.minimumWidth
        hoverEnabled: true
        Accessible.role: Accessible.Button
        Accessible.name: root.headline
        Accessible.onPressAction: root.expanded = !root.expanded
        onClicked: root.expanded = !root.expanded

        Rectangle {
            anchors.fill: parent
            color: root.expanded || parent.containsMouse ? Kirigami.Theme.alternateBackgroundColor : "transparent"
        }
        RowLayout {
            id: row
            anchors.centerIn: parent
            spacing: 9
            Rectangle {
                implicitWidth: 10
                implicitHeight: 10
                color: agents.working.length > 0 ? Kirigami.Theme.focusColor : "transparent"
                border.width: agents.working.length > 0 ? 0 : 1.5
                border.color: agents.stopped ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.disabledTextColor
            }
            Text {
                text: agents.stopped ? i18n("Stopped") : root.who || i18n("Agents")
                color: agents.working.length > 0 || agents.stopped ? Kirigami.Theme.negativeTextColor : Kirigami.Theme.disabledTextColor
                font.pixelSize: 14
                font.weight: Font.DemiBold
            }
        }
    }

    fullRepresentation: AgentPanel {
        feed: agents
        headline: root.headline
        problem: root.problem
        framed: root.onDesktop
        Layout.minimumWidth: 320
        Layout.minimumHeight: 380
        Layout.preferredWidth: 350
        Layout.preferredHeight: 480
    }
}
