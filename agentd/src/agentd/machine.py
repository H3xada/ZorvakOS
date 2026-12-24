"""Actions on the layers under the desktop: boot, kernel, drivers, packages, users, disks, logs."""

import grp
import json
import pwd
import re
import shlex
import subprocess
from pathlib import Path
from typing import Literal

from .base import ActionError, Base, system

SYSCTL_FILE = Path("/etc/sysctl.d/99-zorvak.conf")
UNITS = Path("/etc/systemd/system")
# Command, its options for "do not ask", and its option for the label.
FORMATS = {
    "ext4": ("mkfs.ext4", ["-q", "-F"], "-L"),
    "btrfs": ("mkfs.btrfs", ["-q", "-f"], "-L"),
    "xfs": ("mkfs.xfs", ["-q", "-f"], "-L"),
    "fat32": ("mkfs.fat", ["-F", "32"], "-n"),
    "exfat": ("mkfs.exfat", ["-q"], "-L"),
    "ntfs": ("mkfs.ntfs", ["-Q", "-F"], "-L"),
}
SYSTEM_SETTINGS = {
    "hostname": (["hostnamectl", "hostname"], ["/etc/hostname"]),
    "timezone": (["timedatectl", "set-timezone"], ["/etc/localtime"]),
    "language": (["localectl", "set-locale"], ["/etc/locale.conf"]),
    "keyboard": (["localectl", "set-x11-keymap"], ["/etc/vconsole.conf", "/etc/X11/xorg.conf.d/00-keyboard.conf"]),
}


def _name(value: str, what: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_][\w.@:+-]*", value):
        raise ActionError(f"{value!r} is not a valid {what}")
    return value


def _names(value: str, what: str) -> list[str]:
    names = [_name(name, what) for name in value.split()]
    if not names:
        raise ActionError(f"Name at least one {what}")
    return names


class MachineActions(Base):
    # Boot and kernel

    def boot_status(self) -> dict:
        """Show the installed system versions, the kernel, its boot arguments, and how long boot took."""
        deployments = json.loads(system("rpm-ostree", "status", "--json"))["deployments"]
        return {
            "kernel": system("uname", "-r"),
            "arguments": Path("/proc/cmdline").read_text().strip(),
            "boot_time": system("systemd-analyze", "time"),
            "versions": [
                {"running": d["booted"], "version": d.get("version"), "added_packages": d.get("requested-packages", []),
                 "removed_packages": d.get("requested-base-removals", []),
                 "image": d.get("container-image-reference")}
                for d in deployments
            ],
        }  # fmt: skip

    def boot_arguments(self, add: str = "", remove: str = "") -> str:
        """Add or remove kernel boot arguments, separated by spaces. Takes effect after a restart. Can be undone."""
        present = shlex.split(system("rpm-ostree", "kargs"))
        added = [a for a in shlex.split(add) if a not in present]
        removed = [a for a in shlex.split(remove) if a in present]
        if not added and not removed:
            return "Nothing to change"
        system("rpm-ostree", "kargs", *(f"--append-if-missing={a}" for a in added),
               *(f"--delete-if-present={a}" for a in removed))  # fmt: skip
        self._reversible("change boot arguments", "boot_arguments", add=shlex.join(removed), remove=shlex.join(added))
        return f"After a restart: added {added}, removed {removed}"

    def kernel_setting_get(self, name: str) -> str:
        """Read a kernel setting, such as vm.swappiness."""
        return system("sysctl", "-n", "--", _name(name, "kernel setting"))

    def kernel_setting_set(self, name: str, value: str) -> str:
        """Change a kernel setting now and for every later start. Can be undone."""
        before = self.kernel_setting_get(name)
        system("sysctl", "-w", f"{name}={value}")
        lines = SYSCTL_FILE.read_text().splitlines() if SYSCTL_FILE.exists() else []
        lines = [line for line in lines if line.partition("=")[0].strip() != name]
        SYSCTL_FILE.write_text("\n".join([*lines, f"{name} = {value}"]) + "\n")
        self._reversible(f"set {name}", "kernel_setting_set", name=name, value=before)
        return f"{name} is now {value} (was {before})"

    def kernel_module(self, name: str, operation: Literal["load", "unload", "block", "unblock"]) -> str:
        """Load or unload a driver now, or block one so that it never loads. Can be undone."""
        _name(name, "module")
        if operation in ("load", "unload"):
            loaded = Path("/sys/module", name.replace("-", "_")).exists()
            system("modprobe", *(["-r"] if operation == "unload" else []), "--", name)
            if loaded == (operation == "unload"):
                self._reversible(f"{operation} {name}", "kernel_module", name=name,
                                 operation="load" if operation == "unload" else "unload")  # fmt: skip
            return f"{operation} {name}: done"
        file = Path(f"/etc/modprobe.d/zorvak-{name}.conf")
        self._keep(f"{operation} {name}", [file])
        if operation == "block":
            file.write_text(f"blacklist {name}\ninstall {name} /bin/false\n")
        else:
            file.unlink(missing_ok=True)
        return f"{operation} {name}: done, and it applies the next time the driver would load"

    def device_list(self) -> str:
        """List the hardware and the driver each device uses."""
        usb = subprocess.run(["lsusb"], capture_output=True, text=True).stdout  # fails when there is none
        return f"{system('lspci', '-k')}\n\n{usb}".strip()

    # System packages

    def package_search(self, query: str) -> str:
        """Search the Fedora packages that package_install can add to the system itself."""
        return system("rpm-ostree", "search", *_names(query, "word"))

    def package_install(self, names: str) -> str:
        """Add Fedora packages to the system, separated by spaces, and use them right away. Can be undone."""
        packages = _names(names, "package")
        system("rpm-ostree", "install", "--idempotent", "--apply-live", "--assumeyes", *packages)
        self._reversible(f"install {names}", "package_remove", names=names)
        return f"Installed {names}"

    def package_remove(self, names: str) -> str:
        """Remove packages from the system, separated by spaces. Takes effect after a restart. Can be undone."""
        packages = _names(names, "package")
        pending = json.loads(system("rpm-ostree", "status", "--json"))["deployments"][0]
        added = [p for p in packages if p in pending.get("requested-packages", [])]
        built_in = [p for p in packages if p not in added]
        if added and built_in:
            raise ActionError(f"Remove these separately: {added} were added, {built_in} came with the system")
        if added:
            system("rpm-ostree", "uninstall", *added)
            self._reversible(f"remove {names}", "package_install", names=names)
        else:
            system("rpm-ostree", "override", "remove", *built_in)
            self._reversible(f"remove {names}", "package_restore", names=names)
        return f"{names} will be gone after a restart"

    def package_restore(self, names: str) -> str:
        """Bring back packages that came with the system and were removed. Takes effect after a restart."""
        system("rpm-ostree", "override", "reset", *_names(names, "package"))
        return f"{names} will be back after a restart"

    # Services

    def service_create(self, name: str, command: str, user: str = "root", schedule: str = "") -> str:
        """Turn a command into a system service that starts at every boot and restarts if it fails.

        With a schedule in systemd's calendar form, such as daily or
        "Mon..Fri 09:00", it runs at those times instead. Can be undone.
        """
        _name(name, "service name")
        unit, timer = UNITS / f"{name}.service", UNITS / f"{name}.timer"
        if unit.exists() or timer.exists():
            raise ActionError(f"A service named {name} already exists")
        if schedule:
            system("systemd-analyze", "calendar", schedule)
        script = command.replace("\\", "\\\\").replace("%", "%%").replace("$", "$$").replace('"', '\\"')
        script = script.replace("\n", "\\n")
        kind = "Type=oneshot" if schedule else "Restart=on-failure\nRestartSec=5"
        install = "" if schedule else "\n[Install]\nWantedBy=multi-user.target\n"
        unit.write_text(
            f"[Unit]\nDescription={name}, made by an AI agent\nWants=network-online.target\n"
            f"After=network-online.target\n\n[Service]\n{kind}\nUser={_name(user, 'user')}\n"
            f'ExecStart=/bin/bash -c "{script}"\n{install}'
        )
        if schedule:
            timer.write_text(
                f"[Unit]\nDescription=Runs {name}\n\n[Timer]\nOnCalendar={schedule}\nPersistent=true\n\n"
                "[Install]\nWantedBy=timers.target\n"
            )
        self._reversible(f"create service {name}", "service_delete", name=name)
        system("systemctl", "daemon-reload")
        system("systemctl", "enable", "--now", timer.name if schedule else unit.name)
        return f"Created {name}"

    def service_delete(self, name: str) -> str:
        """Stop and delete a service made with service_create. Undo brings its files back."""
        _name(name, "service name")
        files = [UNITS / f"{name}.service", UNITS / f"{name}.timer"]
        present = [f for f in files if f.exists()]
        if not present:
            raise ActionError(f"There is no service named {name} in {UNITS}")
        links = [UNITS / "multi-user.target.wants" / files[0].name, UNITS / "timers.target.wants" / files[1].name]
        self._keep(f"delete service {name}", [*files, *links])
        for file in reversed(present):
            system("systemctl", "disable", "--now", file.name)
        for file in present:
            file.unlink()
        system("systemctl", "daemon-reload")
        return f"Deleted {name}"

    # Users

    def user_list(self) -> list[dict]:
        """List the people who have an account."""
        admins = {name for group in grp.getgrall() if group.gr_name == "wheel" for name in group.gr_mem}
        return [{"name": u.pw_name, "id": u.pw_uid, "home": u.pw_dir, "admin": u.pw_name in admins}
                for u in pwd.getpwall() if 1000 <= u.pw_uid < 60000]  # fmt: skip

    def user_add(self, name: str, password: str = "", admin: bool = False) -> str:
        """Make an account. Without a password nobody can sign in to it. Can be undone."""
        _name(name, "user name")
        self._checkpoint(f"add user {name}")
        system("useradd", "--create-home", "--shell", "/bin/bash", *(["--groups", "wheel"] if admin else []), name)
        if password:
            system("chpasswd", stdin=f"{name}:{password}\n")
        return f"Added {name}"

    def user_password(self, name: str, password: str) -> str:
        """Set the password of an account. Can be undone."""
        self._keep(f"set the password of {name}", [Path("/etc/shadow")])
        system("chpasswd", stdin=f"{_name(name, 'user name')}:{password}\n")
        return f"Changed the password of {name}"

    def user_remove(self, name: str, delete_files: bool = False) -> str:
        """Delete an account, and its home folder too if asked. Can be undone."""
        _name(name, "user name")
        self._checkpoint(f"remove user {name}")
        system("userdel", *(["--remove"] if delete_files else []), name)
        return f"Removed {name}"

    # Disks

    def disk_list(self) -> list[dict]:
        """List disks and partitions: size, contents, label, where they are mounted and how full they are."""
        columns = "NAME,PATH,TYPE,SIZE,FSTYPE,LABEL,MOUNTPOINTS,FSUSE%,MODEL,RM"
        return json.loads(system("lsblk", "--json", "--output", columns))["blockdevices"]

    def disk_mount(self, device: str, folder: str = "") -> str:
        """Open a disk or partition such as /dev/sdb1 in a folder. Can be undone."""
        target = self._path(folder or f"/run/media/{Path(device).name}")
        target.mkdir(parents=True, exist_ok=True)
        system("mount", "--", device, str(target))
        self._reversible(f"mount {device}", "disk_unmount", folder=str(target))
        return f"{device} is at {target}"

    def disk_unmount(self, folder: str) -> str:
        """Close a disk, given its folder or device, so that it can be taken out."""
        system("umount", "--", str(self._path(folder)))
        return f"Closed {folder}"

    def disk_format(self, device: str, format: Literal["ext4", "btrfs", "xfs", "fat32", "exfat", "ntfs"],
                    label: str = "") -> str:  # fmt: skip
        """Erase a disk or partition and format it. This CANNOT be undone."""
        if not self._path(device).is_block_device():
            raise ActionError(f"{device} is not a disk")
        rows = system("lsblk", "--noheadings", "--output", "MOUNTPOINTS", "--", device)
        if rows.strip():
            raise ActionError(f"{device} is in use at {' '.join(rows.split())}; unmount it first")
        command, options, label_option = FORMATS[format]
        system(command, *options, *([label_option, label] if label else []), device)
        return f"Formatted {device} as {format}"

    # Processes and logs

    def process_list(self, contains: str = "", sort: Literal["cpu", "memory"] = "cpu", count: int = 25) -> str:
        """List running programs, busiest first, optionally only those whose command has some text in it."""
        rows = system("ps", "-eo", "pid,user:16,pcpu,pmem,etime,args", f"--sort=-{'pcpu' if sort == 'cpu' else 'pmem'}")
        header, *lines = rows.splitlines()
        return "\n".join([header, *[line[:300] for line in lines if contains in line][:count]])

    def process_end(self, pid: int, force: bool = False) -> str:
        """End a running program. Force does not let it save first."""
        system("kill", "-KILL" if force else "-TERM", str(pid))
        return f"Sent process {pid} the signal to end"

    def system_log(self, service: str = "", contains: str = "", since: str = "", count: int = 100,
                   kernel: bool = False, errors_only: bool = False) -> str:  # fmt: skip
        """Read the system log: all of it, one service, or the kernel. Since takes forms such as "-10min"."""
        options = ["--no-pager", "--quiet", f"--lines={count}", "--output=short-iso"]
        options += [f"--unit={service}"] if service else []
        options += [f"--since={since}"] if since else []
        options += ["--dmesg"] if kernel else []
        options += ["--priority=err"] if errors_only else []
        options += ["--case-sensitive=no", f"--grep={re.escape(contains)}"] if contains else []
        try:
            return system("journalctl", *options)
        except ActionError as error:
            if contains and str(error).endswith("(1): "):
                return ""  # nothing matched
            raise

    # Computer-wide settings and the firewall

    def system_set(self, setting: Literal["hostname", "timezone", "language", "keyboard"], value: str) -> str:
        """Change the computer's name, time zone, language (such as en_US.UTF-8) or keyboard. Can be undone."""
        command, files = SYSTEM_SETTINGS[setting]
        self._keep(f"set {setting}", [Path(f) for f in files])
        system(*command, "--", value)
        return f"{setting} is now {value}"

    def network_firewall(self, port: str, operation: Literal["open", "close"]) -> str:
        """Open or close a port in the firewall, written like 8080/tcp, now and after a restart. Can be undone."""
        if not re.fullmatch(r"\d+(-\d+)?/(tcp|udp)", port):
            raise ActionError("Write the port like 8080/tcp")
        flag = f"--{'add' if operation == 'open' else 'remove'}-port={port}"
        # Asked this way it also knows ports that are open as part of a range.
        was_open = subprocess.run(["firewall-cmd", "--quiet", f"--query-port={port}"]).returncode == 0
        if was_open == (operation == "open"):
            return f"{port} was already {'open' if was_open else 'closed'}"
        system("firewall-cmd", flag)
        system("firewall-cmd", "--permanent", flag)
        self._reversible(f"{operation} {port}", "network_firewall", port=port,
                         operation="close" if operation == "open" else "open")  # fmt: skip
        return f"{port}: {operation} done"
