"""Open AI models that run on this computer.

llama.cpp runs them, as the service zorvak-model, which has no network and no
rights here. It answers on a socket in the way most AI programs understand.
Nothing is downloaded before someone chooses a model, the service only runs once
something asks for it, and it gives the memory back when it is quiet for a while.
local_agent.py is the agent that uses them.
"""

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .base import ActionError, Base, system
from .processes import Stopped

HUB = os.environ.get("ZORVAK_MODEL_HUB", "https://huggingface.co")
SERVICE = "zorvak-model.service"
SOCKET = Path(os.environ.get("ZORVAK_MODEL_SOCKET", "/run/zorvak-model/model.sock"))
LLAMA = "/usr/libexec/zorvak-llama/llama-server"
GB = 1e9
# What the desktop and an open program or two need for themselves.
FOR_THE_DESKTOP = 3 * GB
# Without a graphics card, a bigger model than this answers too slowly to work with.
QUICK_ON_PROCESSOR = 3 * GB

# Models that call tools and may be used for anything. The size is that of the
# download, in GB. The largest one that suits the computer is suggested.
CATALOG = {
    "minicpm5-2b": {
        "title": "MiniCPM5 2B", "source": "openbmb/MiniCPM5-2B-GGUF:Q4_K_M", "size": 1.56, "license": "Apache-2.0",
        "about": "For computers with little memory. Good for short, simple tasks",
    },
    "qwen3.5-4b": {
        "title": "Qwen3.5 4B", "source": "unsloth/Qwen3.5-4B-GGUF:Q4_K_M", "size": 2.74, "license": "Apache-2.0",
        "about": "For ordinary laptops",
    },
    "qwen3.5-9b": {
        "title": "Qwen3.5 9B", "source": "unsloth/Qwen3.5-9B-GGUF:Q4_K_M", "size": 5.68, "license": "Apache-2.0",
        "about": "For graphics cards with 8 GB",
    },
    "gpt-oss-20b": {
        "title": "gpt-oss 20B", "source": "unsloth/gpt-oss-20b-GGUF:Q4_K_M", "size": 11.62, "license": "Apache-2.0",
        "about": "For graphics cards with 16 GB",
    },
    "qwen3.8-27b": {
        "title": "Qwen3.8 27B", "source": "unsloth/Qwen3.8-27B-GGUF:UD-Q4_K_M", "size": 16.56, "license": "Apache-2.0",
        "about": "For graphics cards with 24 GB. The most capable one here",
    },
}  # fmt: skip


class ModelActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._downloads: dict[str, dict] = {}
        self._model_lock = threading.Lock()
        self._graphics: list[dict] | None = None

    def model_list(self) -> dict:
        """List open AI models that can run on this computer: which are downloaded, which is in use, and what suits it.

        A download that is running says how far it is.
        """
        memory, graphics = _memory(), self._graphics_memory()
        installed = self._models()
        models = []
        for name in dict.fromkeys([*CATALOG, *installed, *self._downloads]):
            known, own = CATALOG.get(name, {}), installed.get(name)
            size = own["size"] / GB if own else known.get("size", 0)
            model = {
                "name": name, "title": known.get("title", name), "size_gb": round(size, 2),
                "license": (own or known).get("license", "unknown"), "about": known.get("about", ""),
                "speed": _speed(size * GB, memory, graphics), "installed": own is not None,
                "in_use": name == self._chosen_model(),
            }  # fmt: skip
            if name in self._downloads:
                model["downloaded_percent"] = self._percent(name)
            models.append(model)
        return {
            "models": models, "suggested": _suggest(memory, graphics),
            "memory_gb": round(memory / GB, 1), "graphics_memory_gb": round(graphics / GB, 1),
            "disk_free_gb": round(shutil.disk_usage(_existing(self._config.models)).free / GB, 1),
        }  # fmt: skip

    def model_install(self, model: str) -> str:
        """Download an open AI model and use it, if none is in use yet. Can be undone.

        Give a name from model_list, or any GGUF model on Hugging Face as
        owner/name:version, such as unsloth/Qwen3.5-4B-GGUF:Q4_K_M. A download
        that was cut off goes on where it was.
        """
        name, source = _source(model)
        if name in self._models():
            return f"{name} is already downloaded"
        with self._model_lock:
            if name in self._downloads:
                raise ActionError(f"{name} is being downloaded already; model_list says how far it is")
            self._downloads[name] = {"size": 0}
        folder = self._config.models / f".{name}.part"
        try:
            license, files = _files(*source)
            size = sum(f["size"] for f in files)
            self._downloads[name] = {"size": size}
            folder.mkdir(parents=True, exist_ok=True)
            missing = size - _size(folder)
            if missing + 2 * GB > shutil.disk_usage(folder).free:
                raise ActionError(f"{name} needs {missing / GB:.1f} GB, and the disk has too little space left")
            for file in files:
                self._download(file, folder / Path(file["path"]).name)
            about = {"source": ":".join(source), "license": license, "size": size, "file": Path(files[0]["path"]).name}
            (folder / "about.json").write_text(json.dumps(about))
            for part in folder.iterdir():
                part.chmod(0o644)  # the service that runs it is another user
            folder.chmod(0o755)
            folder.rename(self._config.models / name)
        finally:
            del self._downloads[name]
        self._reversible(f"download {name}", "model_remove", model=name)
        if not self._chosen_model():
            self._choose(name)
        return f"Downloaded {name}"

    def model_use(self, model: str) -> str:
        """Choose which downloaded model answers. Can be undone."""
        name, _ = _source(model)
        if name not in self._models():
            raise ActionError(f"{name} is not downloaded yet; model_install does that")
        before = self._chosen_model()
        if name != before:
            self._choose(name)
            if before:
                self._reversible(f"use {name}", "model_use", model=before)
        return f"{name} is in use"

    def model_remove(self, model: str) -> str:
        """Delete a downloaded model. An undo downloads it again."""
        name, _ = _source(model)
        about = self._models().get(name)
        if about is None:
            raise ActionError(f"{name} is not downloaded")
        if name == self._chosen_model():
            self.model_stop()
            self._link.unlink()
        shutil.rmtree(self._config.models / name)
        self._reversible(f"remove {name}", "model_install", model=name if name in CATALOG else about["source"])
        return f"Deleted {name}"

    def model_start(self) -> dict:
        """Start the model in use, and wait until it can answer. The first time takes longest."""
        name = self._chosen_model()
        if not name:
            raise ActionError("No model is in use; model_list names some and model_install downloads one")
        system("systemctl", "start", SERVICE)
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if self._processes.stopped:
                raise Stopped
            answer = _ask_model("/props")
            if answer:
                return {"model": name, "socket": str(SOCKET), "context": answer["default_generation_settings"]["n_ctx"]}
            if subprocess.run(["systemctl", "is-failed", "-q", SERVICE]).returncode == 0:
                break
            time.sleep(0.5)
        raise ActionError(f"{name} did not start: {self._last_words()}")

    def model_stop(self) -> str:
        """Stop the model, which gives its memory back at once. It starts again when an agent needs it."""
        subprocess.run(["systemctl", "stop", SERVICE], capture_output=True)
        return "The model is stopped"

    # What is on the disk

    @property
    def _link(self) -> Path:
        return self._config.models / "current"

    def _models(self) -> dict[str, dict]:
        found = {}
        for about in sorted(self._config.models.glob("*/about.json")):
            if about.parent.name[0] != "." and not about.parent.is_symlink():
                found[about.parent.name] = json.loads(about.read_text())
        return found

    def _chosen_model(self) -> str:
        return os.readlink(self._link) if self._link.is_dir() else ""

    def _choose(self, name: str) -> None:
        new = self._link.with_name(".current")
        new.unlink(missing_ok=True)
        new.symlink_to(name)
        new.replace(self._link)
        subprocess.run(["systemctl", "try-restart", SERVICE], capture_output=True)

    def _percent(self, name: str) -> int:
        size = self._downloads[name]["size"]
        return min(100, int(100 * _size(self._config.models / f".{name}.part") / size)) if size else 0

    def _download(self, file: dict, target: Path) -> None:
        if target.exists() and target.stat().st_size > file["size"]:
            target.unlink()
        if not target.exists() or target.stat().st_size < file["size"]:
            # Started like everything of an agent, so the stop button ends it too.
            done = self._processes.run(
                ["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "5", "--retry-all-errors",
                 "--continue-at", "-", "--output", str(target), "--", file["url"]],
                timeout=24 * 3600,
            )  # fmt: skip
            if done["exit_code"] != 0:
                raise ActionError(f"The download was cut off, and goes on when you try again: {done['stderr'].strip()}")
        with open(target, "rb") as data:
            if hashlib.file_digest(data, "sha256").hexdigest() != file["sha256"]:
                target.unlink()
                raise ActionError(f"{target.name} arrived damaged and was deleted; try again")

    # What the computer can carry

    def _graphics_memory(self) -> int:
        """Bytes of the largest graphics card. Graphics inside the processor use the ordinary memory."""
        if self._graphics is None:
            self._graphics = _graphics_cards()
        return max((card["memory"] for card in self._graphics), default=0)

    def _last_words(self) -> str:
        lines = subprocess.run(["journalctl", "-q", "-n8", "-o", "cat", "-u", SERVICE], capture_output=True, text=True)
        return lines.stdout.strip()[-600:] or "it left no message"


def _source(model: str) -> tuple[str, tuple[str, str]]:
    """The name a model gets here, and where it comes from: (owner/name, version)."""
    known = CATALOG.get(model.lower())
    if known:
        repo, _, version = known["source"].partition(":")
        return model.lower(), (repo, version)
    if re.fullmatch(r"[\w][\w.-]*/[\w][\w.-]*(:[\w.-]+)?", model):
        repo, _, version = model.partition(":")
        version = version or "Q4_K_M"
        return f"{repo}-{version}".replace("/", "-").lower(), (repo, version)
    if re.fullmatch(r"[\w][\w.-]*", model) and model != "current":
        return model.lower(), ("", "")
    raise ActionError(f"{model!r} is not a model's name; use one of {', '.join(CATALOG)}, or owner/name:version")


def _hub(path: str):
    request = urllib.request.Request(f"{HUB}/api/models/{path}", headers={"User-Agent": "ZorvakOS"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.load(answer)


def _files(repo: str, version: str) -> tuple[str, list[dict]]:
    """The license of a model, and the files of one version of it, first part first."""
    if not repo:
        raise ActionError(f"There is no such model; use one of {', '.join(CATALOG)}, or owner/name:version")
    try:
        facts = _hub(repo)
        listed = _hub(f"{repo}/tree/{facts['sha']}?recursive=true")
    except urllib.error.HTTPError as error:
        reason = "asks for an account" if error.code in (401, 403) else f"answered {error.code}"
        raise ActionError(f"Hugging Face {reason} for {repo}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise ActionError(f"Hugging Face cannot be reached: {getattr(error, 'reason', error)}") from None
    ending = re.compile(rf"(^|[-_./]){re.escape(version)}(-\d+-of-\d+)?\.gguf$", re.I)
    found = [f for f in listed if ending.search(f["path"]) and "mmproj" not in f["path"].lower() and f.get("lfs")]
    if not found:
        offered = sorted(f["path"] for f in listed if f["path"].endswith(".gguf"))
        raise ActionError(f"{repo} has no version {version}. Its files: {', '.join(offered[:40]) or 'no GGUF files'}")
    # The same version can be there both in one file and in parts, or in two folders.
    shortest = min(re.sub(r"-\d+-of-\d+\.gguf$", "", f["path"], flags=re.I) for f in found)
    found = [f for f in found if re.sub(r"-\d+-of-\d+\.gguf$", "", f["path"], flags=re.I) == shortest]
    license = (facts.get("cardData") or {}).get("license") or "unknown"
    return license, [
        {"path": f["path"], "size": f["size"], "sha256": f["lfs"]["oid"],
         "url": f"{HUB}/{repo}/resolve/{facts['sha']}/{urllib.parse.quote(f['path'])}"}
        for f in sorted(found, key=lambda f: f["path"])
    ]  # fmt: skip


def _size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.glob("*")) if folder.is_dir() else 0


def _existing(folder: Path) -> Path:
    while not folder.exists():
        folder = folder.parent
    return folder


def _memory() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def _graphics_cards() -> list[dict]:
    """Graphics cards with memory of their own, as the kernel or NVIDIA's driver reports them."""
    cards = []
    for file in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"):
        cards.append({"memory": int(file.read_text())})
    if shutil.which("nvidia-smi"):
        asked = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True)  # fmt: skip
        cards += [{"memory": int(line) << 20} for line in asked.stdout.split() if line.isdigit()]
    # The part of the ordinary memory that graphics inside a processor set aside shows up here too.
    return [card for card in cards if card["memory"] >= 3 * GB]


def _need(size: float) -> float:
    """Bytes in use while a model of this size works: itself, and what it is told and says."""
    return size * 1.1 + 1 * GB


def _speed(size: float, memory: int, graphics: int) -> str:
    if _need(size) <= graphics:
        return "fast"
    if _need(size) > memory - FOR_THE_DESKTOP + graphics:
        return "too big for this computer"
    return "usable" if size <= QUICK_ON_PROCESSOR else "slow"


def _suggest(memory: int, graphics: int) -> str:
    speeds = {name: _speed(model["size"] * GB, memory, graphics) for name, model in CATALOG.items()}
    for speed in ("fast", "usable"):
        suited = [name for name in CATALOG if speeds[name] == speed]
        if suited:
            return max(suited, key=lambda name: CATALOG[name]["size"])
    return ""


class SocketConnection(http.client.HTTPConnection):
    """HTTP to a program on this computer, over a socket instead of the network."""

    def __init__(self, path: str, timeout: float | None = None):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _ask_model(path: str) -> dict | None:
    """The model's answer, or None while it cannot give one."""
    connection = SocketConnection(str(SOCKET), timeout=10)
    try:
        connection.request("GET", path)
        answer = connection.getresponse()
        return json.load(answer) if answer.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        connection.close()
