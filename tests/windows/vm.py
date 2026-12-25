#!/usr/bin/env python3
"""Tries ZorvakOS Setup on a real Windows in a virtual machine.

vm.py SCENARIO WINDOWS.iso ZorvakOS-Setup.exe OUTPUT_FOLDER

It installs Windows, uses the program through its buttons as a person would, and
checks what is on the disk afterwards. SCENARIO is install, trouble, bitlocker or bios.
"""
import base64
import http.server
import json
import pathlib
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
OVMF = pathlib.Path("/usr/share/OVMF")
GIB = 1024**3
PASSWORD = "Zt pass-1"
failures = []


def sh(*command, **options):
    return subprocess.run([str(c) for c in command], check=True, text=True, capture_output=True, **options).stdout


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


def check(name, good, detail=""):
    log(f"{'PASS' if good else 'FAIL'} {name}" + ("" if good else f"\n{detail}"))
    if not good:
        failures.append(name)


class Commands:
    """Hands commands to agent.ps1 in Windows and takes its answers."""

    def __init__(self):
        self.waiting = queue.Queue()
        self.answers = {}
        self.last_seen = 0.0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/setup.exe":
                    data = pathlib.Path(SETUP).read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                outer.last_seen = time.time()
                try:
                    number, script, seconds = outer.waiting.get(timeout=5)
                except queue.Empty:
                    self.send_response(204)
                    self.end_headers()
                    return
                data = script.encode()
                self.send_response(200)
                self.send_header("X-Id", number)
                self.send_header("X-Seconds", str(seconds))
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                text = self.rfile.read(int(self.headers["Content-Length"])).decode(errors="replace").strip()
                outer.answers[self.path.partition("?")[2]] = text
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 8111), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def wait_for_windows(self, minutes):
        """Waits until a Windows started after now asks for work."""
        since, end = time.time(), time.time() + minutes * 60
        while time.time() < end:
            if self.last_seen > since:
                return True
            time.sleep(1)
        return False

    def send(self, script, minutes=3):
        """For commands that restart Windows: does not wait for an answer."""
        number = uuid.uuid4().hex
        self.waiting.put((number, script, int(minutes * 60)))
        return number

    def run(self, script, minutes=3, needed=True):
        number = self.send(script, minutes)
        end = time.time() + minutes * 60 + 60
        while time.time() < end:
            if number in self.answers:
                return self.answers.pop(number)
            time.sleep(0.2)
        while not self.waiting.empty():
            self.waiting.get()
        if needed:
            raise TimeoutError(f"Windows did not answer: {script[:200]}")
        return None


class Machine:
    def __init__(self, folder, output, uefi=True, secure=False, tpm=False):
        self.folder, self.output = folder, output
        self.uefi, self.secure, self.tpm = uefi, secure, tpm
        self.process = self.qmp = None
        self.shots = 0
        self.resets = 0
        self.disk, self.other, self.vars = folder / "disk.qcow2", folder / "other.qcow2", folder / "vars.qcow2"
        content = folder / "other"
        content.mkdir()
        (content / "keep.txt").write_text("keep me\n")
        sh("mkfs.ext4", "-q", "-L", "OTHERDISK", "-d", content, folder / "other.img", "64M")
        sh("qemu-img", "convert", "-f", "raw", "-O", "qcow2", folder / "other.img", self.other)
        self.empty()

    def empty(self):
        """An empty disk and firmware settings as from the factory."""
        sh("qemu-img", "create", "-q", "-f", "qcow2", self.disk, "80G")
        if self.uefi:
            source = OVMF / ("OVMF_VARS_4M.ms.fd" if self.secure else "OVMF_VARS_4M.fd")
            sh("qemu-img", "convert", "-f", "raw", "-O", "qcow2", source, self.vars)

    def start(self, *extra, until_restart=False, online=True, disk_first=False):
        socket_path = self.folder / "qmp"
        socket_path.unlink(missing_ok=True)
        command = ["qemu-system-x86_64", "-enable-kvm", "-cpu", "host,hv_relaxed,hv_vapic,hv_spinlocks=0x1fff,hv_time",
                   "-smp", "4", "-m", "4G", "-rtc", "base=utc", "-vga", "std", "-display", "none", "-usb", "-device", "usb-tablet",
                   "-machine", "q35,smm=on" if self.secure else "q35",
                   "-drive", f"if=none,id=disk,format=qcow2,file={self.disk},cache=unsafe,discard=unmap",
                   "-device", "ide-hd,bus=ide.0,drive=disk,rotation_rate=1" + (",bootindex=0" if disk_first else ""),
                   "-drive", f"if=none,id=other,format=qcow2,file={self.other}",
                   "-device", "ide-hd,bus=ide.1,drive=other",
                   "-nic", "user,model=e1000e,guestfwd=tcp:10.0.2.100:8111-cmd:nc -N 127.0.0.1 8111" + ("" if online else ",restrict=on"), "-qmp", f"unix:{socket_path},server,nowait",
                   "-serial", f"file:{self.folder}/serial.txt"]
        if self.uefi:
            code = OVMF / ("OVMF_CODE_4M.secboot.fd" if self.secure else "OVMF_CODE_4M.fd")
            command += ["-drive", f"if=pflash,format=raw,readonly=on,file={code}", "-drive", f"if=pflash,format=qcow2,file={self.vars}"]
            if self.secure:
                command += ["-global", "driver=cfi.pflash01,property=secure,value=on"]
        if self.tpm:
            state = self.folder / "tpm"
            state.mkdir(exist_ok=True)
            subprocess.Popen(["swtpm", "socket", "--tpm2", "--tpmstate", f"dir={state}", "--ctrl", f"type=unixio,path={state}/sock", "--terminate"])
            time.sleep(1)
            command += ["-chardev", f"socket,id=tpm,path={state}/sock", "-tpmdev", "emulator,id=tpm,chardev=tpm", "-device", "tpm-crb,tpmdev=tpm"]
        if until_restart:
            command.append("-no-reboot")
        self.process = subprocess.Popen(command + [str(e) for e in extra])
        for _ in range(100):
            if socket_path.exists():
                break
            time.sleep(0.1)
        connection = socket.socket(socket.AF_UNIX)
        connection.connect(str(socket_path))
        self.qmp = connection.makefile("rw")
        self.qmp.readline()
        self.resets = 0
        self.ask("qmp_capabilities")

    def ask(self, name, **arguments):
        self.qmp.write(json.dumps({"execute": name, "arguments": arguments}) + "\n")
        self.qmp.flush()
        while True:
            line = self.qmp.readline()
            if not line:
                raise ConnectionError("the virtual machine ended")
            answer = json.loads(line)
            if answer.get("event") == "RESET":
                self.resets += 1
            if "error" in answer:
                raise RuntimeError(answer["error"]["desc"])
            if "return" in answer:
                return answer["return"]

    def monitor(self, line):
        answer = self.ask("human-monitor-command", **{"command-line": line})
        if answer.strip():
            log(f"{line}: {answer.strip()}")
        return answer

    def running(self):
        return self.process.poll() is None

    def shot(self, name):
        """Keeps a picture of the screen."""
        if not self.running():
            return
        self.shots += 1
        try:
            self.ask("screendump", filename=str(self.output / f"{self.shots:03}-{name}.png"), format="png")
        except (ConnectionError, BrokenPipeError):
            pass

    def show(self):
        """Puts a small picture of the screen in the log, for where the kept ones cannot be opened."""
        if self.running():
            picture = self.folder / "show.png"
            self.ask("screendump", filename=str(picture), format="png")
            small = subprocess.run(["convert", str(picture), "-resize", "800x", "-quality", "45", "jpg:-"], check=True, capture_output=True).stdout
            print("PICTURE " + base64.b64encode(small).decode(), flush=True)

    def firmware_says(self):
        """What the firmware and the start menu wrote, without the codes that move the cursor."""
        text = (self.folder / "serial.txt").read_text(errors="replace")
        lines = re.sub(r"\x1b\[[0-9;=]*[A-Za-z]", "\n", text).splitlines()
        return "\n".join(line.strip() for line in lines if "Bds" in line or "Booting" in line or "error" in line.lower())

    def watch(self, seconds):
        """Puts what happens on the screen in the log as one sheet of pictures."""
        sheet = []
        for number in range(seconds // 5):
            if not self.running():
                break
            picture = self.folder / f"watch-{number:03}.png"
            self.ask("screendump", filename=str(picture), format="png")
            sheet.append(str(picture))
            time.sleep(5)
        data = subprocess.run(["montage", *sheet, "-tile", "6x", "-geometry", "480x360+2+2", "-quality", "40", "jpg:-"],
                              check=True, capture_output=True).stdout
        print("PICTURE " + base64.b64encode(data).decode(), flush=True)
        log(f"The firmware says:\n{self.firmware_says()}")

    def traffic(self):
        """How many bytes were read from and written to the disk since the start of this virtual machine."""
        for drive in self.ask("query-blockstats"):
            if drive.get("device") == "disk":
                return drive["stats"]["rd_bytes"], drive["stats"]["wr_bytes"]
        raise RuntimeError("no disk")

    def cut(self):
        """A power cut for the system in the machine. QEMU itself ends in order: killing it would also
        lose what the system had already been told is on the disk or in the firmware's memory."""
        try:
            self.ask("stop")
            self.ask("quit")
            self.process.wait(120)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        time.sleep(1)

    def wait_end(self, minutes, name):
        """Waits until the virtual machine ends by itself, with a picture every minute."""
        for step in range(minutes * 12):
            try:
                self.process.wait(5)
                return True
            except subprocess.TimeoutExpired:
                if step % 12 == 0:
                    self.shot(name)
                if step % 60 == 24:
                    self.show()
        self.shot(name + "-too-long")
        self.show()
        return False


def install_windows(vm, windows_iso):
    answers = vm.folder / "answers"
    answers.mkdir()
    if vm.uefi:
        kinds, system = [("EFI", 260), ("MSR", 16), ("Primary", None)], 3
    else:
        kinds, system = [("Primary", 100), ("Primary", None)], 2
    create = "".join(f'<CreatePartition wcm:action="add"><Order>{n}</Order><Type>{kind}</Type>' + (f"<Size>{size}</Size>" if size else "<Extend>true</Extend>") +
                     "</CreatePartition>" for n, (kind, size) in enumerate(kinds, 1))
    change = "".join(f'<ModifyPartition wcm:action="add"><Order>{n}</Order><PartitionID>{n}</PartitionID>' +
                     ("" if kind == "MSR" else f"<Format>{'FAT32' if kind == 'EFI' else 'NTFS'}</Format>") +
                     ("<Active>true</Active>" if not vm.uefi and n == 1 else "") + ("<Letter>C</Letter>" if n == system else "") +
                     "</ModifyPartition>" for n, (kind, _) in enumerate(kinds, 1))
    text = (HERE / "autounattend.xml").read_text().replace("@SYSTEM@", str(system))
    text = text.replace("@PARTITIONS@", f"<CreatePartitions>{create}</CreatePartitions><ModifyPartitions>{change}</ModifyPartitions>")
    (answers / "autounattend.xml").write_text(text)
    shutil.copy(HERE / "agent.ps1", answers)
    sh("xorriso", "-as", "mkisofs", "-quiet", "-J", "-R", "-V", "ANSWERS", "-o", vm.folder / "answers.iso", answers)

    for attempt in range(3):  # Windows' own setup sometimes stops for good halfway
        log("Installing Windows")
        vm.start("-drive", f"if=none,id=windows,media=cdrom,readonly=on,file={windows_iso}", "-device", "ide-cd,bus=ide.2,drive=windows,bootindex=1",
                 "-drive", f"if=none,id=answers,media=cdrom,readonly=on,format=raw,file={vm.folder}/answers.iso", "-device", "ide-cd,bus=ide.3,drive=answers",
                 online=False,  # no updates before the first start
                 disk_first=True)  # only here: later starts must follow the firmware's own list
        for _ in range(20):  # "Press any key to boot from CD"
            vm.ask("send-key", keys=[{"type": "qcode", "data": "ret"}])
            time.sleep(1)
        for _ in range(25):
            if COMMANDS.last_seen:
                break
            vm.shot("windows-setup")
            time.sleep(60)
        if COMMANDS.last_seen:
            break
        vm.show()
        vm.cut()
        vm.empty()
    else:
        raise TimeoutError("Windows was not installed")
    log("Windows runs: " + COMMANDS.run("(Get-CimInstance Win32_OperatingSystem).Caption + ' ' + [Environment]::OSVersion.Version"))
    # Let the first start calm down, then begin again without the discs.
    COMMANDS.run("Start-Sleep 60; Invoke-WebRequest http://10.0.2.100:8111/setup.exe -OutFile C:\\Users\\Tester\\Desktop\\ZorvakOS-Setup.exe -UseBasicParsing")
    COMMANDS.run("shutdown /s /t 3")
    if not vm.wait_end(10, "windows-shutdown"):
        raise TimeoutError("Windows did not shut down")


def start_windows(vm, *extra):
    vm.start(*extra)
    if not COMMANDS.wait_for_windows(10):
        vm.shot("no-windows")
        raise TimeoutError("Windows did not start")
    time.sleep(20)


def layout():
    return COMMANDS.run("Get-Partition | Where-Object DiskNumber -eq (Get-Partition -DriveLetter C).DiskNumber | Sort-Object Offset | "
                        "ForEach-Object { \"$($_.Offset) $($_.Size) $($_.GptType) $($_.DriveLetter)\" }; bcdedit /enum firmware | Select-String 'description|ZorvakOS'")


# What the test calls the things in the window, and the words a person sees on them.
BUTTONS = {"next": "Continue", "firmware": "Restart into firmware settings", "look": "Look again", "again": "Try again",
           "download": "Download", "erase": "Erase and install", "keep": "Keep Windows"}
TEXTS = {"problem": "This did not work", "last": "is given back"}


def page():
    """What the window shows: one line for each control, with the test's name for it where there is one."""
    text = COMMANDS.run("Page", needed=False, minutes=0.5) or "Windows does not answer"
    lines = text.splitlines()
    for name, words in BUTTONS.items():
        lines = [f"{name}: {line}" if line == f"Button|{words}" else line for line in lines]
    for name, words in TEXTS.items():
        lines = [f"{name}: {line}" if line.startswith("Text|") and words in line else line for line in lines]
    return "\n".join(lines)


def press(name, **options):
    return COMMANDS.run(f"Press '{BUTTONS[name]}'", **options)


def wait_page(*wanted, minutes=3):
    """Waits until the program shows one of these controls."""
    end = time.time() + minutes * 60
    while True:
        text = page()
        if any(f"{name}: " in text for name in wanted):
            return text
        if time.time() > end:
            VM.shot("unexpected-page")
            VM.show()
            raise TimeoutError(f"waited for {wanted}, got:\n{text}")
        time.sleep(3)


def open_setup():
    if "Text|" not in page():
        COMMANDS.run("Start-Process C:\\Users\\Tester\\Desktop\\ZorvakOS-Setup.exe")
    return wait_page("next", "firmware", "look")


def fill_account():
    press("next")
    wait_page("download")
    VM.shot("account")
    COMMANDS.run(f"Fill 0 'tester'; Fill 1 '{PASSWORD}'; Fill 2 '{PASSWORD}x'; Press Download")
    check("two different passwords are refused", "not the same" in page(), page())
    COMMANDS.run(f"Fill 2 '{PASSWORD}'; Press Download")


def prepare():
    fill_account()
    time.sleep(30)
    VM.shot("downloading")
    text = wait_page("erase", "problem", minutes=60)
    VM.shot("last-yes")
    if "erase: " not in text:
        raise RuntimeError(f"the program did not get ready:\n{text}")
    log(text)


def say_yes():
    check("the last button needs the word", "cannot be pressed" in press("erase"))
    COMMANDS.send("Fill 0 'ERASE'; Press 'Erase and install'")


def wait_installer(vm):
    """Waits until Windows has restarted into the installer: returns the disk traffic then."""
    before, end = vm.resets, time.time() + 300
    while vm.resets == before:
        if time.time() > end:
            raise TimeoutError("Windows did not restart")
        vm.ask("query-status")
        time.sleep(0.5)
    return vm.traffic()


def back_in_windows(vm, before, reason):
    """The person's Windows must be as it was, and the program must say what happened."""
    good = COMMANDS.wait_for_windows(15)
    vm.shot("back-in-windows")
    log(f"The firmware says:\n{vm.firmware_says()}")
    check(f"Windows is back after {reason}", good)
    if not good:
        raise TimeoutError("Windows did not come back")
    text = wait_page("last", "next", "problem", minutes=5)
    vm.shot("reopened")
    check(f"the program opens again after {reason} and explains", "last: " in text, text)
    after = layout()
    check(f"the disk is as before after {reason}", after == before, f"before:\n{before}\nafter:\n{after}")
    return text


def check_installed(vm, name):
    """Starts the new system from its own disk and start entries, and looks around in it."""
    exchange, files, out = vm.folder / f"{name}.img", vm.folder / f"{name}-files", vm.output / name
    files.mkdir()
    out.mkdir()
    shutil.copy(HERE / "installed.sh", files)
    sh("mkfs.ext4", "-q", "-L", "ZTEST", "-d", files, exchange, "128M")
    unit = ('[Unit]\nDescription=ZorvakOS test\n[Service]\nType=exec\nExecStart=/bin/bash -c "mkdir -p /run/ztest; mount /dev/disk/by-label/ZTEST /run/ztest; '
            'bash /run/ztest/installed.sh /run/ztest > /run/ztest/console.txt 2>&1; sync; umount /run/ztest; systemctl poweroff"\n')
    dropin = "[Unit]\nWants=zorvak-test.service\n"

    def credential(key, value):
        return f"type=11,value=io.systemd.credential.binary:{key}={base64.b64encode(value.encode()).decode()}"

    vm.start("-drive", f"if=virtio,format=raw,file={exchange}", "-smbios", credential("systemd.extra-unit.zorvak-test.service", unit),
             "-smbios", credential("systemd.unit-dropin.sysinit.target", dropin))
    ended = vm.wait_end(20, name)
    if not ended:
        vm.cut()
    sh("debugfs", "-R", f"rdump / {out}", exchange)
    for file in sorted(out.glob("*.txt")):
        print(f"::group::{name} {file.name}\n{file.read_text(errors='replace')[-6000:]}\n::endgroup::", flush=True)
    results = (out / "results.txt").read_text() if (out / "results.txt").exists() else ""
    check(f"{name}: ZorvakOS runs and passes its checks", "finished" in results and "FAIL" not in results, results)


def scenario_install(vm):
    """From Windows to a finished ZorvakOS, with nothing changed for the test."""
    start_windows(vm)
    log(open_setup())
    vm.shot("start-page")
    prepare()
    say_yes()
    wait_installer(vm)
    vm.ask("set-action", reboot="shutdown")
    vm.watch(180)
    check("the installer finishes and restarts", vm.wait_end(35, "installer"))
    if vm.running():
        vm.cut()
    check_installed(vm, "installed")


def scenario_trouble(vm):
    start_windows(vm)
    open_setup()
    clean = layout()
    log(f"The disk before:\n{clean}")

    log("Too little free space")
    COMMANDS.run("fsutil file createnew C:\\big.bin ((Get-PSDrive C).Free - 6GB)")
    fill_account()
    text = wait_page("problem", "erase", minutes=5)
    vm.shot("low-space")
    check("too little space is explained", " free, and the installer needs " in text, text)
    check("too little space changes nothing", layout() == clean, layout())
    COMMANDS.run("Remove-Item C:\\big.bin; Press 'Try again'")
    wait_page("next")

    log("Power cut during the download")
    fill_account()
    time.sleep(45)
    log(page())
    check("the setup partition is there meanwhile", layout() != clean)
    vm.cut()
    start_windows(vm)
    check("the program explains the power cut", "stopped before it was finished" in open_setup(), page())
    check("the disk is as before after a power cut in Windows", layout() == clean, layout())

    log("Changing one's mind")
    prepare()
    vm.monitor("savevm ready")
    press("keep")
    wait_page("next")
    check("keeping Windows puts the disk back", layout() == clean, layout())

    def again():
        vm.monitor("loadvm ready")
        time.sleep(15)
        wait_page("erase")

    log("A damaged copy")
    again()
    COMMANDS.run("$d = (Get-Volume -FileSystemLabel ZORVAKSETUP).DriveLetter; $f = Get-ChildItem \"${d}:\\container\\blobs\\sha256\" | Sort-Object Length | Select-Object -Last 1; "
                 "$s = [IO.File]::Open($f.FullName, 'Open', 'ReadWrite'); $s.Position = 1000000; $s.WriteByte(1); $s.WriteByte(2); $s.WriteByte(3); $s.Close()")
    say_yes()
    wait_installer(vm)
    text = back_in_windows(vm, clean, "a damaged copy")
    check("the damaged copy is named", "is damaged" in text, text)

    log("Power cut while the installer checks, before it erases")
    again()
    say_yes()
    read, written = wait_installer(vm)
    while vm.traffic()[0] - read < 2 * GIB:
        time.sleep(1)
    vm.shot("cut-while-checking")
    check("nothing big was written while checking", vm.traffic()[1] - written < 50 * 1024**2, str(vm.traffic()[1] - written))
    vm.cut()
    vm.start()
    back_in_windows(vm, clean, "a power cut before erasing")

    log("Power cut while the disk is being replaced")
    again()
    say_yes()
    _, written = wait_installer(vm)
    end = time.time() + 40 * 60
    while vm.traffic()[1] - written < 3 * GIB and time.time() < end:
        time.sleep(1)
    vm.shot("cut-while-installing")
    vm.cut()
    vm.start(until_restart=True)
    check("the installer starts again by itself and finishes", vm.wait_end(35, "installer-again"))
    if vm.running():
        vm.cut()
    check_installed(vm, "after-power-cut")


def scenario_bitlocker(vm):
    start_windows(vm)
    log(COMMANDS.run("Add-BitLockerKeyProtector C: -RecoveryPasswordProtector | Out-Null; Enable-BitLocker C: -TpmProtector -UsedSpaceOnly -SkipHardwareTest -EncryptionMethod XtsAes128; "
                     "while ((Get-BitLockerVolume C:).VolumeStatus -ne 'FullyEncrypted') { Start-Sleep 5 }; Resume-BitLocker C: | Out-Null; Get-BitLockerVolume C: | Format-List *", minutes=30))
    text = open_setup()
    vm.shot("secure-boot-page")
    check("Secure Boot is noticed", "firmware: " in text, text)
    check("the encryption is noticed", "This disk is encrypted" in text, text)
    press("firmware", needed=False, minutes=0.5)
    wait_installer(vm)
    time.sleep(40)
    vm.shot("firmware-settings")
    vm.cut()
    # What a person does in the firmware settings: Secure Boot off, everything else as it was.
    raw = vm.folder / "vars.fd"
    sh("qemu-img", "convert", "-O", "raw", vm.vars, raw)
    sh("virt-fw-vars", "--inplace", raw, "--set-false", "SecureBootEnable")
    sh("qemu-img", "convert", "-f", "raw", "-O", "qcow2", raw, vm.vars)
    vm.start()
    good = COMMANDS.wait_for_windows(10)
    vm.shot("after-secure-boot-off")
    check("Windows starts without the recovery key after Secure Boot is off", good)
    if not good:
        return
    time.sleep(20)
    text = open_setup()
    check("the program goes on now", "next: " in text, text)
    clean = layout()
    prepare()
    say_yes()
    read, _ = wait_installer(vm)
    while vm.traffic()[0] - read < 2 * GIB:
        time.sleep(1)
    vm.cut()
    vm.start()
    back_in_windows(vm, clean, "a power cut with BitLocker")
    status = COMMANDS.run("(Get-BitLockerVolume C:).ProtectionStatus")
    if status != "On":  # what happened, for the log
        status += "\n" + COMMANDS.run("manage-bde -status C:; Get-WinEvent 'Microsoft-Windows-BitLocker/BitLocker Management' -MaxEvents 15 | "
                                      "ForEach-Object { \"$($_.TimeCreated) $($_.Id) $($_.Message)\" }; Get-CimInstance Win32_OperatingSystem | ForEach-Object LastBootUpTime")
    check("BitLocker protects again", status == "On", status)
    prepare()
    say_yes()
    wait_installer(vm)
    vm.ask("set-action", reboot="shutdown")
    check("the installer replaces a BitLocker disk", vm.wait_end(35, "installer"))
    if vm.running():
        vm.cut()
    vm.tpm = False
    check_installed(vm, "over-bitlocker")


def scenario_bios(vm):
    start_windows(vm)
    before = COMMANDS.run("Get-Partition | Out-String")
    text = open_setup()
    vm.shot("bios")
    check("old BIOS computers are told so", "old BIOS way" in text and "next: " not in text, text)
    check("nothing changed on them", COMMANDS.run("Get-Partition | Out-String") == before)


if __name__ == "__main__":
    scenario, windows, SETUP, target = sys.argv[1:]
    target = pathlib.Path(target).resolve()
    target.mkdir(parents=True, exist_ok=True)
    COMMANDS = Commands()
    secure = scenario == "bitlocker"
    VM = Machine(pathlib.Path(tempfile.mkdtemp(dir=pathlib.Path(windows).resolve().parent)), target, uefi=scenario != "bios", secure=secure, tpm=secure)
    try:
        install_windows(VM, windows)
        pathlib.Path(windows).unlink()  # makes room; GitHub's disks are small
        globals()["scenario_" + scenario](VM)
    except Exception as problem:  # the pictures and results so far still matter
        VM.shot("problem")
        VM.show()
        check("the test ran to its end", False, repr(problem))
        raise
    finally:
        if VM.running():
            VM.cut()
        print("\nFAILED: " + ", ".join(failures) if failures else "\nEverything passed", flush=True)
    sys.exit(bool(failures))
