import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.plasmoid
import org.kde.taskmanager as TaskManager
import org.zorvakos.agents

PlasmoidItem {
    id: root

    preferredRepresentation: fullRepresentation
    Plasmoid.constraintHints: Plasmoid.CanFillArea

    AgentFeed { id: feed }
    TaskManager.ActivityInfo { id: activities }
    TaskManager.VirtualDesktopInfo { id: desktops }

    TaskManager.TasksModel {
        id: tasks
        activity: activities.currentActivity
        virtualDesktop: desktops.currentDesktop
        filterByVirtualDesktop: true
        filterByActivity: true
        sortMode: TaskManager.TasksModel.SortManual
        groupMode: TaskManager.TasksModel.GroupApplications
        separateLaunchers: false
        launchInPlace: true
        onLauncherListChanged: Plasmoid.configuration.launchers = launcherList
        Component.onCompleted: launcherList = Plasmoid.configuration.launchers
    }

    fullRepresentation: ListView {
        id: bar

        readonly property int slot: 54

        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumWidth: slot
        Layout.preferredWidth: count * slot
        orientation: ListView.Horizontal
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        model: tasks
        Accessible.role: Accessible.List
        Accessible.name: i18n("Programs")

        delegate: MouseArea {
            id: task
            required property int index
            required property var model

            readonly property var place: tasks.makeModelIndex(index)
            readonly property bool open: model.IsLauncher !== true
            readonly property bool active: model.IsActive === true
            // Looked up again whenever agents did something or the window changed.
            readonly property string agent: feed.steps, open ? feed.userOf(model.display ?? "", (model.AppId ?? "").replace(/\.desktop$/, ""), active) : ""

            width: bar.slot
            height: bar.height
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
            Accessible.role: Accessible.Button
            Accessible.name: (model.AppName || model.display || "") + (agent ? ", " + i18n("%1 is in here", agent) : "")
            Accessible.description: open ? model.display ?? "" : i18n("Not open")
            Accessible.onPressAction: use()

            function use() {
                if (!open) {
                    tasks.requestActivate(place);
                } else if (model.IsGroupParent) {
                    // Goes round the windows of one program.
                    let next = 0;
                    for (let i = 0; i < model.ChildCount; ++i) {
                        if (tasks.data(tasks.makeModelIndex(index, i), TaskManager.AbstractTasksModel.IsActive)) {
                            next = (i + 1) % model.ChildCount;
                        }
                    }
                    tasks.requestActivate(tasks.makeModelIndex(index, next));
                } else if (active) {
                    tasks.requestToggleMinimized(place);
                } else {
                    tasks.requestActivate(place);
                }
            }

            onClicked: mouse => {
                if (mouse.button === Qt.RightButton) {
                    menu.openRelative();
                } else if (mouse.button === Qt.MiddleButton) {
                    tasks.requestNewInstance(place);
                } else {
                    use();
                }
            }

            Rectangle {
                anchors.fill: parent
                color: Kirigami.Theme.textColor
                opacity: task.active ? 0.09 : task.containsMouse ? 0.06 : 0
            }
            Rectangle {
                width: parent.width
                height: 3
                visible: task.open
                color: task.agent !== "" ? Kirigami.Theme.focusColor : task.active ? Kirigami.Theme.textColor : Kirigami.Theme.disabledTextColor
                opacity: task.active || task.agent !== "" ? 1 : 0.6
            }
            Kirigami.Icon {
                anchors.centerIn: parent
                width: 26
                height: 26
                source: task.model.decoration
            }
            Rectangle { // wants attention
                anchors { right: parent.right; top: parent.top; margins: 10 }
                width: 8
                height: 8
                visible: task.model.IsDemandingAttention === true
                color: Kirigami.Theme.textColor
            }

            PlasmaExtras.Menu {
                id: menu
                visualParent: task
                placement: PlasmaExtras.Menu.TopPosedLeftAlignedPopup

                PlasmaExtras.MenuItem {
                    text: i18n("Open a new window")
                    visible: task.model.CanLaunchNewInstance === true || !task.open
                    onClicked: tasks.requestNewInstance(task.place)
                }
                PlasmaExtras.MenuItem {
                    readonly property bool pinned: tasks.launcherList, tasks.launcherPosition(task.model.LauncherUrlWithoutIcon) !== -1
                    text: pinned ? i18n("Take off the bar") : i18n("Keep on the bar")
                    onClicked: pinned ? tasks.requestRemoveLauncher(task.model.LauncherUrlWithoutIcon) : tasks.requestAddLauncher(task.model.LauncherUrlWithoutIcon)
                }
                PlasmaExtras.MenuItem {
                    text: task.model.IsGroupParent ? i18n("Close all windows") : i18n("Close")
                    visible: task.open
                    onClicked: tasks.requestClose(task.place)
                }
            }
        }
    }
}
