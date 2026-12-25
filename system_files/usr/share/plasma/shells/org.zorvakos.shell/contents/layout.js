// What a new account sees. People can change all of it afterwards.

const pinned = ["zorvak-agent-home", "zorvak-files", "zorvak-browser", "zorvak-terminal", "zorvak-editor", "zorvak-store", "steam", "zorvak-settings"];
const instead = {
    "zorvak-files": "org.kde.dolphin",
    "zorvak-terminal": "org.kde.konsole",
    "zorvak-editor": "org.kde.kwrite",
    "zorvak-store": "org.kde.discover",
    "zorvak-settings": "systemsettings",
};

function launchers() {
    const found = [];
    for (const name of pinned) {
        const id = [name, instead[name]].find(id => id && applicationExists(id + ".desktop"));
        if (id) {
            found.push("applications:" + id + ".desktop");
        }
    }
    return found;
}

const panel = new Panel;
panel.location = "bottom";
panel.height = 50;
panel.floating = false;
panel.opacity = "opaque";
panel.addWidget("org.zorvakos.launcher").globalShortcut = "Alt+F1";
const tasks = panel.addWidget("org.zorvakos.tasks");
tasks.currentConfigGroup = ["General"];
tasks.writeConfig("launchers", launchers());
panel.addWidget("org.zorvakos.agents");
panel.addWidget("org.kde.plasma.systemtray");
panel.addWidget("org.zorvakos.clock");

for (const desktop of desktops()) {
    const screen = screenGeometry(desktop.screen);
    const width = 350, height = 480;
    if (screen.width >= 1280) {
        desktop.addWidget("org.zorvakos.agents", screen.width - width - 30, 36, width, height);
    }
}
