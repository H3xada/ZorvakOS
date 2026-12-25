"""Writes the smallest model llama.cpp accepts, to test everything around a model without a download.

It has 259 tokens and random numbers in it, so what it says means nothing.
"""

import random
import struct
import sys

WIDTH, HEADS, INNER = 32, 4, 64
TOKENS = ["<unk>", "<s>", "</s>", *(f"<0x{n:02X}>" for n in range(256))]
TEMPLATE = "{% for m in messages %}{{ m['role'] }}: {{ m['content'] }}\n{% endfor %}assistant:"
U32, I32, F32, TEXT, LIST = 4, 5, 6, 8, 9


def text(value: str) -> bytes:
    data = value.encode()
    return struct.pack("<Q", len(data)) + data


def field(name: str, kind: int, value: bytes) -> bytes:
    return text(name) + struct.pack("<I", kind) + value


def values(kind: int, items: list) -> bytes:
    packed = b"".join(text(i) if kind == TEXT else struct.pack("<f" if kind == F32 else "<i", i) for i in items)
    return struct.pack("<IQ", kind, len(items)) + packed


numbers = {"context_length": 131072, "embedding_length": WIDTH, "block_count": 1, "feed_forward_length": INNER,
           "attention.head_count": HEADS, "rope.dimension_count": WIDTH // HEADS}  # fmt: skip
fields = [
    field("general.architecture", TEXT, text("llama")),
    *(field(f"llama.{name}", U32, struct.pack("<I", number)) for name, number in numbers.items()),
    field("llama.attention.layer_norm_rms_epsilon", F32, struct.pack("<f", 1e-5)),
    field("tokenizer.ggml.model", TEXT, text("llama")),
    field("tokenizer.ggml.tokens", LIST, values(TEXT, TOKENS)),
    field("tokenizer.ggml.scores", LIST, values(F32, [0.0] * len(TOKENS))),
    field("tokenizer.ggml.token_type", LIST, values(I32, [2, 3, 3, *[6] * 256])),
    field("tokenizer.chat_template", TEXT, text(TEMPLATE)),
]
square, line = (WIDTH, WIDTH), (WIDTH,)
shapes = {
    "token_embd": (WIDTH, len(TOKENS)), "output_norm": line, "output": (WIDTH, len(TOKENS)),
    "blk.0.attn_norm": line, "blk.0.attn_q": square, "blk.0.attn_k": square, "blk.0.attn_v": square,
    "blk.0.attn_output": square, "blk.0.ffn_norm": line, "blk.0.ffn_gate": (WIDTH, INNER),
    "blk.0.ffn_up": (WIDTH, INNER), "blk.0.ffn_down": (INNER, WIDTH),
}  # fmt: skip

random.seed(0)
described, data = b"", b""
for name, shape in shapes.items():
    count = shape[0] * (shape[1] if len(shape) > 1 else 1)
    described += text(f"{name}.weight") + struct.pack(f"<I{len(shape)}QIQ", len(shape), *shape, 0, len(data))
    data += struct.pack(f"<{count}f", *(random.gauss(0, 0.1) for _ in range(count)))
    data += b"\0" * (-len(data) % 32)
head = struct.pack("<4sIQQ", b"GGUF", 3, len(shapes), len(fields)) + b"".join(fields) + described
with open(sys.argv[1], "wb") as file:
    file.write(head + b"\0" * (-len(head) % 32) + data)
