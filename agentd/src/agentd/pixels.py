"""Reads text off the pixels of a window, for programs that describe nothing themselves.

Runs as its own program, because its libraries need an older Python than the
rest. Reads one JSON request per line on stdin: a file with the raw picture
that screen_watcher.py took. Only what changed since the last picture of the
same window is read again. Nothing leaves the computer.
"""

import json
import os
import sys
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

SCALE = 4  # changes are looked for in a picture this much smaller
DIFFERENT = 14  # of 255
MARGIN = 14
SURE = 0.6
MOST_PLACES = 6  # beyond this, one large place is read faster than many small ones


@dataclass
class Line:
    text: str
    area: tuple[int, int, int, int]  # left, top, right, bottom


@dataclass
class Seen:
    small: np.ndarray
    lines: list[Line] = field(default_factory=list)


def _touch(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def changed_places(before: np.ndarray, now: np.ndarray, width: int, height: int) -> list[tuple[int, int, int, int]]:
    different = (cv2.absdiff(before, now) > DIFFERENT).astype(np.uint8)
    if not different.any():
        return []
    joined = cv2.dilate(different, np.ones((5, 15), np.uint8))
    count, _, boxes, _ = cv2.connectedComponentsWithStats(joined)
    places = [(int(x) * SCALE, int(y) * SCALE, int(x + w) * SCALE, int(y + h) * SCALE) for x, y, w, h, _ in boxes[1:]]
    covered = sum((r - x) * (b - y) for x, y, r, b in places)
    if covered > width * height / 2:
        return [(0, 0, width, height)]
    if count - 1 > MOST_PLACES:
        return [(min(p[0] for p in places), min(p[1] for p in places),
                 max(p[2] for p in places), max(p[3] for p in places))]  # fmt: skip
    return places


class Reader:
    def __init__(self):
        from rapidocr import RapidOCR

        # Half the processor at most: the program being read needs the rest.
        threads = max(1, (os.cpu_count() or 2) // 2)
        self._read = RapidOCR(params={
            "Global.log_level": "critical",
            # Text on a screen is sharp, so nothing is gained by enlarging small places first.
            "Det.limit_type": "min",
            "Det.limit_side_len": 32,
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        })  # fmt: skip
        self._seen: dict[str, Seen] = {}

    def read(self, key: str, picture: np.ndarray) -> list[Line]:
        """The lines of text in a BGR picture; key says which window it is of."""
        height, width = picture.shape[:2]
        small = cv2.resize(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), (max(1, width // SCALE), max(1, height // SCALE)),
                           interpolation=cv2.INTER_AREA)  # fmt: skip
        seen = self._seen.get(key)
        if seen is None or seen.small.shape != small.shape:
            places, lines = [(0, 0, width, height)], []
        else:
            places, lines = changed_places(seen.small, small, width, height), seen.lines
        for place in places:
            # A line that changed in part is read again as a whole.
            for line in lines:
                if _touch(line.area, place):
                    place = (min(place[0], line.area[0]), min(place[1], line.area[1]),
                             max(place[2], line.area[2]), max(place[3], line.area[3]))  # fmt: skip
            place = (max(0, place[0] - MARGIN), max(0, place[1] - MARGIN),
                     min(width, place[2] + MARGIN), min(height, place[3] + MARGIN))  # fmt: skip
            lines = [line for line in lines if not _touch(line.area, place)]
            lines += self._read_place(picture, place)
        self._seen[key] = Seen(small, lines)
        return sorted(lines, key=lambda line: (line.area[1] // 12, line.area[0]))

    def _read_place(self, picture: np.ndarray, place: tuple[int, int, int, int]) -> list[Line]:
        left, top, right, bottom = place
        if right - left < 8 or bottom - top < 8:
            return []
        found = self._read(picture[top:bottom, left:right], use_cls=False)
        lines = []
        for text, sure, corners in zip(found.txts or (), found.scores or (), found.boxes if found.txts else ()):
            if sure >= SURE and text.strip():
                (x1, y1), (x2, y2) = np.min(corners, axis=0), np.max(corners, axis=0)
                lines.append(Line(text.strip(), (int(x1) + left, int(y1) + top, int(x2) + left, int(y2) + top)))
        return lines

    def keep_only(self, keys: list[str]) -> None:
        self._seen = {key: seen for key, seen in self._seen.items() if key in keys}


def load(request: dict) -> np.ndarray:
    raw = np.fromfile(request["file"], np.uint8)
    height, width, stride = request["height"], request["width"], request["stride"]
    picture = raw[: stride * height].reshape(height, stride)[:, : width * 4].reshape(height, width, 4)[:, :, :3]
    left, top, across, down = request["crop"]
    return np.ascontiguousarray(picture[max(0, top) : top + down, max(0, left) : left + across])


def main() -> None:
    answers = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    os.nice(10)
    reader = Reader()
    for text in sys.stdin:
        request = json.loads(text)
        started = time.monotonic()
        try:
            reader.keep_only([*request["open"], request["key"]])
            answer = {"lines": [[line.text, *line.area] for line in reader.read(request["key"], load(request))]}
        except Exception as error:
            answer = {"error": f"{type(error).__name__}: {error}"}
        answers.write(json.dumps({"key": request["key"], "took": time.monotonic() - started, **answer}) + "\n")


if __name__ == "__main__":
    main()
