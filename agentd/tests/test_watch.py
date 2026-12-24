import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from agentd.client import ask
from agentd.watch import COREDUMP, UNIT_FAILED, News, describe

ROOT = Path(__file__).parents[2]


@pytest.fixture
def news(tmp_path):
    return News(tmp_path, "root")


def test_news_is_what_happened_since_the_last_answer(news):
    assert news.unread(("a", 1), False) == []
    news.add("Window opened: x", "window")
    news.add("Job 3 ended", "job")
    assert news.unread(("a", 1), False) == ["Window opened: x", "Job 3 ended"]
    assert news.unread(("a", 1), False) == []
    assert news.unread(("b", 1), False) == []  # a new agent starts with what happens from now on
    lines = (news.file("events.jsonl")).read_text().splitlines()
    assert [json.loads(line)["text"] for line in lines] == ["Window opened: x", "Job 3 ended"]


def test_news_keeps_to_what_matters(news):
    news.unread("a", False)
    for n in range(30):
        news.add(f"progress {n}", "change", window="w")
    news.add("Dialog opened: Update failed", "window")
    assert news.unread("a", False) == ["progress 29", "Dialog opened: Update failed"]
    news.add("progress 30", "change", window="w")
    assert news.unread("a", True) == []  # a screen action already told it
    for n in range(30):
        news.add(f"event {n}", "problem")
    told = news.unread("a", False)
    assert "event 29" in told and len(told) == 13 and "18 more" in told[0]


def test_log_entries_become_news():
    crash = {"MESSAGE_ID": COREDUMP, "COREDUMP_EXE": "/usr/bin/x", "COREDUMP_SIGNAL_NAME": "SIGSEGV",
             "__REALTIME_TIMESTAMP": "1"}  # fmt: skip
    assert describe(crash)[0] == "Program crashed: /usr/bin/x (SIGSEGV)"
    failed = {"MESSAGE_ID": UNIT_FAILED, "MESSAGE": "z.service: Failed", "__REALTIME_TIMESTAMP": "1"}
    assert describe(failed)[0] == "Service failed: z.service: Failed"
    first, second = ({"SYSLOG_IDENTIFIER": "kernel", "MESSAGE": f"usb 1-{n}: error 0x{n}f"} for n in (3, 4))
    assert describe(first)[1] == describe(second)[1]
    assert "caf" in describe({"MESSAGE": list(b"caf\xff")})[0]


def test_answers_carry_news_and_events_can_be_waited_for(server, call):
    call("status")
    call("job_start", command="sleep 0.4; exit 3")
    assert call("wait_for", kind="event", target="exit code 3", timeout=5)["happened"]
    assert "exit 3" in call("events", contains="job")[-1]["text"]
    server.service.watch.news.add("Not responding: x", "problem")
    assert ask("status", {}, "test", "mcp")[1][-1] == "Not responding: x"
    assert ask("status", {}, "test", "mcp")[1] == []


def test_only_administrators_can_read_the_screen_file(server, config, root):
    server.service.watch._save_screen("kcalc:")
    file = config.socket.parent / "screen.txt"
    assert file.read_text() == "kcalc:\n"
    assert file.stat().st_mode & 0o777 == 0o640


def test_text_is_read_from_pixels_only_where_it_changed():
    cv2 = pytest.importorskip("cv2")
    pytest.importorskip("rapidocr")
    import numpy as np

    from agentd.pixels import Reader

    reader, reads = Reader(), []
    read_place = reader._read_place
    reader._read_place = lambda picture, place: reads.append(place) or read_place(picture, place)

    def draw(*lines):
        picture = np.full((600, 900, 3), 40, np.uint8)
        for text, y in lines:
            cv2.putText(picture, text, (60, y), cv2.FONT_HERSHEY_SIMPLEX, 1, (240, 240, 240), 2, cv2.LINE_AA)
        return picture

    first = reader.read("w", draw(("New Game", 100), ("Health 84", 300)))
    assert [line.text for line in first] == ["New Game", "Health 84"]
    left, top, right, bottom = first[0].area
    assert left < 70 and top < 90 < 100 < bottom + 10 and right > 180
    assert reader.read("w", draw(("New Game", 100), ("Health 84", 300))) == first and len(reads) == 1
    second = reader.read("w", draw(("New Game", 100), ("Health 71", 300)))
    assert [line.text for line in second] == ["New Game", "Health 71"]
    assert len(reads) == 2 and reads[1][1] > 200  # only the lower line was read again


def test_reader_answers_one_line_for_each_request(tmp_path):
    pytest.importorskip("rapidocr")
    import sys

    (tmp_path / "p").write_bytes(b"\x20" * (110 * 4 * 50))
    request = {"key": "w#0", "file": str(tmp_path / "p"), "width": 100, "height": 50, "stride": 440,
               "crop": [0, 0, 100, 50], "open": []}  # fmt: skip
    bad = {**request, "file": str(tmp_path / "none")}
    done = subprocess.run([sys.executable, "-m", "agentd.pixels"], env=os.environ, capture_output=True, text=True,
                          input=f"{json.dumps(request)}\n{json.dumps(bad)}\n")  # fmt: skip
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    assert answers[0]["lines"] == [] and "FileNotFoundError" in answers[1]["error"]
