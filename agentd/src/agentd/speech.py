"""Writes down speech with Whisper, on this computer. agent_home.py starts it.

Sound comes in on stdin, 16 kHz, 16 bits, one channel; the words go out on stdout.
"""

import os
import re
import sys

import numpy
from pywhispercpp.model import Model


def main() -> int:
    # Whisper prints notes about itself, also on stdout, which is for the words alone.
    words = os.dup(1)
    os.dup2(2, 1)
    model = Model(sys.argv[1], n_threads=max(1, min(4, (os.cpu_count() or 2) // 2)), print_progress=False,
                  print_realtime=False)  # fmt: skip
    sound = numpy.frombuffer(sys.stdin.buffer.read(), dtype=numpy.int16).astype(numpy.float32) / 32768
    if len(sound) < 16_000:  # it does not take less than a second
        sound = numpy.pad(sound, (0, 16_000 - len(sound)))
    said = " ".join(part.text.strip() for part in model.transcribe(sound, language="auto"))
    # Notes such as [Music] or (coughs) are not words of the person.
    said = re.sub(r"[\[(][^\])]*[\])]", "", said)
    with os.fdopen(words, "w", encoding="utf-8") as out:
        out.write(" ".join(said.split()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
