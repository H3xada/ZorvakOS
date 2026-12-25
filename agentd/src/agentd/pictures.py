"""Pictures of the screen, of one window or of one spot, straight from KWin."""

import base64
import io
import os
import time

import dbus
from PIL import Image

from .hiding import blacken

RED_FIRST = {16, 17, 18}  # Qt's numbers for RGBX and RGBA; KWin uses them on some graphics chips
REMEMBERED_EDGE = 1100  # pixels of the longest side of a picture for the timeline
OPTIONS = {"include-decoration": False, "include-shadow": False}


def capture(bus, method: str, *what, **options) -> tuple[dict, bytes]:
    """The size and pixel format of a picture and its raw pixels. A window is drawn whole, also when others cover it."""
    shooter = dbus.Interface(bus.get_object("org.kde.KWin", "/org/kde/KWin/ScreenShot2"), "org.kde.KWin.ScreenShot2")
    read, write = os.pipe()
    try:
        result = shooter.get_dbus_method(method)(*what, {**OPTIONS, **options}, dbus.types.UnixFd(write), timeout=5)
    except dbus.DBusException:
        os.close(read)
        raise
    finally:
        os.close(write)
    with open(read, "rb") as source:
        raw = source.read()
    return {name: int(result[name]) for name in ("width", "height", "stride", "format")}, raw


def _picture(size: dict, raw: bytes) -> Image.Image:
    order = "RGBX" if size["format"] in RED_FIRST else "BGRX"
    return Image.frombuffer("RGB", (size["width"], size["height"]), raw, "raw", order, size["stride"], 1)


def _jpeg(picture: Image.Image, max_edge: int, quality: int = 85) -> tuple[str, int]:
    picture.thumbnail((max_edge, max_edge))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=quality)
    return base64.b64encode(out.getvalue()).decode(), picture.width


def _whole_screen() -> list[float]:
    from kwin_mcp.screenshot import query_topology

    return list(getattr(query_topology(os.environ["DBUS_SESSION_BUS_ADDRESS"]), "virtual", None) or (0, 0, 0, 0))


def remember(bus, places: list[tuple]) -> str:
    """A small picture of the whole screen for the timeline, black where passwords are."""
    size, raw = capture(bus, "CaptureWorkspace", **{"include-cursor": True})
    return _jpeg(blacken(_picture(size, raw), places, _whole_screen()), REMEMBERED_EDGE, 65)[0]


def take(windows: list[dict], count: int, seconds: float, app_name: str, area: list[int], max_edge: int) -> dict:
    """Some pictures, spread over some seconds, and how their pixels map to positions on the screen."""
    if app_name:
        wanted = app_name.lower()
        found = [w for w in windows if (w["normal"] or w["managed"]) and not (w["desktop"] or w["dock"])
                 and wanted in f'{w["app"]} {w["caption"]}'.lower()]  # fmt: skip
        if not found:
            raise ValueError(f"No open window has {app_name!r} in its name")
        window = next((w for w in found if w["active"]), found[-1])
        place, call = window["client"], ("CaptureWindow", window["id"])
    elif area:
        if len(area) != 4 or min(area[2:]) < 1:
            raise ValueError("An area is x, y, width, height")
        place, call = area, ("CaptureArea", area[0], area[1], dbus.UInt32(area[2]), dbus.UInt32(area[3]))
    else:
        place, call = _whole_screen(), ("CaptureWorkspace",)
    bus, pictures = dbus.SessionBus(), []
    started = time.monotonic()
    for number in range(count):
        time.sleep(max(0, started + number * seconds / max(1, count - 1) - time.monotonic()))
        at = round(time.monotonic() - started, 2)
        size, raw = capture(bus, *call, **{"native-resolution": bool(app_name or area), "include-cursor": True})
        image, width = _jpeg(_picture(size, raw), max_edge)
        pictures.append({"seconds": at, "image_jpeg_base64": image})
    scale = (place[2] or size["width"]) / width
    where = f"screen position = {place[0]:g} + {scale:.4g} * picture x, {place[1]:g} + {scale:.4g} * picture y"
    times = "" if count == 1 else f"Taken after {', '.join(str(p['seconds']) for p in pictures)} seconds. "
    return {"text": f"{times}To click something: {where}", "pictures": pictures}
