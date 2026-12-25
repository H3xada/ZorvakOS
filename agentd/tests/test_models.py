import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from agentd import models
from agentd.client import AgentdError
from agentd.models import CATALOG, GB

PARTS = {"small-Q4_K_M.gguf": b"small model" * 1000, "big-Q8_0-00001-of-00002.gguf": b"first" * 500,
         "big-Q8_0-00002-of-00002.gguf": b"second" * 500, "mmproj-Q8_0.gguf": b"eyes"}  # fmt: skip


@pytest.fixture
def hub(monkeypatch):
    """Answers like Hugging Face. Its files dict can be changed, and asked lists the ranges asked for."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.partition("?")[0]
            if path == "/api/models/me/tiny":
                return self.answer(json.dumps({"sha": "abc", "cardData": {"license": "apache-2.0"}}).encode())
            if path == "/api/models/me/tiny/tree/abc":
                return self.answer(json.dumps([
                    {"path": name, "size": len(data), "lfs": {"oid": hashlib.sha256(data).hexdigest()}}
                    for name, data in PARTS.items()
                ]).encode())  # fmt: skip
            name = path.removeprefix("/me/tiny/resolve/abc/")
            if name in server.files:
                return self.answer(server.files[name])
            self.send_error(404)

        def answer(self, data):
            start = self.headers.get("Range")
            server.asked.append(start)
            begin = int(start.removeprefix("bytes=").rstrip("-")) if start else 0
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {begin}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(data) - begin))
            self.end_headers()
            self.wfile.write(data[begin:])

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.files, server.asked = dict(PARTS), []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(models, "HUB", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield server
    server.shutdown()


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_MODELS", str(tmp_path / "models"))
    return tmp_path / "models"


def listed(call, name):
    return next((m for m in call("model_list")["models"] if m["name"] == name), None)


def test_a_model_is_downloaded_used_and_undone(folder, hub, call):
    assert not any(m["installed"] for m in call("model_list")["models"])
    call("model_install", model="me/tiny")
    model = listed(call, "me-tiny-q4_k_m")
    assert model["installed"] and model["in_use"] and model["license"] == "apache-2.0"
    assert (folder / "current" / "small-Q4_K_M.gguf").read_bytes() == PARTS["small-Q4_K_M.gguf"]
    call("undo")
    assert listed(call, "me-tiny-q4_k_m") is None
    assert not (folder / "current").is_symlink()


def test_a_model_in_parts_comes_whole_and_choosing_is_undone(folder, hub, call):
    call("model_install", model="me/tiny:Q4_K_M")
    call("model_install", model="me/tiny:Q8_0")
    names = {f.name for f in (folder / "me-tiny-q8_0").glob("*.gguf")}
    assert names == {"big-Q8_0-00001-of-00002.gguf", "big-Q8_0-00002-of-00002.gguf"}
    assert json.loads((folder / "me-tiny-q8_0" / "about.json").read_text())["file"] == "big-Q8_0-00001-of-00002.gguf"
    assert listed(call, "me-tiny-q4_k_m")["in_use"]
    call("model_use", model="me-tiny-q8_0")
    assert listed(call, "me-tiny-q8_0")["in_use"]
    call("undo")
    assert listed(call, "me-tiny-q4_k_m")["in_use"]


def test_a_cut_off_download_goes_on_and_a_damaged_one_is_refused(folder, hub, call):
    part = folder / ".me-tiny-q4_k_m.part"
    part.mkdir(parents=True)
    (part / "small-Q4_K_M.gguf").write_bytes(PARTS["small-Q4_K_M.gguf"][:4000])
    call("model_install", model="me/tiny")
    assert "bytes=4000-" in hub.asked
    call("model_remove", model="me-tiny-q4_k_m")
    hub.files["small-Q4_K_M.gguf"] = b"x" * len(PARTS["small-Q4_K_M.gguf"])
    with pytest.raises(AgentdError, match="damaged"):
        call("model_install", model="me/tiny")
    assert listed(call, "me-tiny-q4_k_m") is None


def test_wrong_names_are_explained(folder, hub, call):
    with pytest.raises(AgentdError, match="small-Q4_K_M.gguf"):
        call("model_install", model="me/tiny:Q2_K")
    for name in ("current", "../../etc", "nothing", "a/../b"):
        with pytest.raises(AgentdError):
            call("model_install", model=name)
    with pytest.raises(AgentdError, match="answered 404"):
        call("model_install", model="me/none")
    with pytest.raises(AgentdError, match="No model is in use"):
        call("model_start")


@pytest.mark.parametrize(
    ("memory", "graphics", "suggested"),
    [(4, 0, ""), (8, 0, "qwen3.5-4b"), (32, 0, "qwen3.5-4b"), (16, 8, "qwen3.5-9b"), (32, 16, "gpt-oss-20b"),
     (64, 24, "qwen3.8-27b")],
)  # fmt: skip
def test_what_is_suggested_suits_the_computer(memory, graphics, suggested):
    assert models._suggest(memory * GB, graphics * GB) == suggested


def test_every_listed_model_is_free_to_use_and_has_a_source():
    for name, model in CATALOG.items():
        assert models._source(name)[1] != ("", "")
        assert model["license"] in ("Apache-2.0", "MIT")


def test_the_service_file_and_code_name_the_same_places():
    root = Path(__file__).parents[2] / "system_files" / "usr"
    unit = (root / "lib/systemd/system/zorvak-model.service").read_text()
    script = (root / "libexec/zorvak-model").read_text()
    assert "/run/zorvak-model/model.sock" in unit and "/run/zorvak-model/model.sock" in script
    assert models.LLAMA in script
