"""When an automation runs, as a person would say it, and when that is next."""

import calendar
import re
from datetime import datetime, timedelta

from .base import ActionError

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
PARTS = {"morning": "08:00", "noon": "12:00", "afternoon": "15:00", "evening": "19:00", "night": "22:00"}
FORMS = """every morning; every day at 07:30; every weekday at 9:00; every monday and friday at 18:00;
every 30 minutes; every 2 hours; every month on day 1 at 09:00; on 2027-03-01 at 08:00; sign-in;
file in ~/Downloads; file in ~/Downloads named *.pdf; event WORDS (such as: event Notification from Mail)"""


def parse(text: str) -> dict:
    """What starts an automation, from words such as "every weekday at 7:30"."""
    plain = " ".join(text.split())
    plain = re.sub(r"^when\s+", "", plain, flags=re.I)
    if found := re.fullmatch(r"(?:a |any )?(?:new )?file (?:arrives |appears )?in (.+?)(?: named (\S.*))?", plain, re.I):
        return {"kind": "file", "folder": found.group(1).rstrip("/") or "/", "pattern": found.group(2) or "*"}
    if found := re.fullmatch(r"event:? (.{3,200})", plain, re.I):
        return {"kind": "event", "words": found.group(1)}
    small = plain.lower()
    if re.fullmatch(r"(at )?(i |every )?sign[- ]?in", small):
        return {"kind": "sign-in"}
    if found := re.fullmatch(r"every (?:(\d+) )?(minute|hour)s?", small):
        minutes = int(found.group(1) or 1) * (60 if found.group(2) == "hour" else 1)
        if not 1 <= minutes <= 60 * 24 * 7:
            raise ActionError("Choose between every minute and every week")
        return {"kind": "every", "minutes": minutes}
    if found := re.fullmatch(r"(?:on )?(\d{4}-\d\d-\d\d)(?: at)? (.+)", small):
        try:
            return {"kind": "once", "at": datetime.fromisoformat(f"{found.group(1)} {_clock(found.group(2))}").isoformat(" ", "minutes")}
        except ValueError:
            raise ActionError(f"There is no such day: {found.group(1)}") from None
    if found := re.fullmatch(r"every month on (?:day |the )?(\d+)(?:st|nd|rd|th)?(?: at (.+))?", small):
        day = int(found.group(1))
        if not 1 <= day <= 31:
            raise ActionError("A month has days 1 to 31")
        return {"kind": "month", "day": day, "at": _clock(found.group(2) or "09:00")}
    if found := re.fullmatch(r"every (.+?)(?: at (.+))?", small):
        part = found.group(1) if found.group(1) in PARTS else ""
        days = _days("day" if part else found.group(1))
        if days and (found.group(2) or part):
            return {"kind": "days", "days": days, "at": _clock(found.group(2) or PARTS[part])}
    raise ActionError(f"I do not understand {text!r}. Say it like one of these: {' '.join(FORMS.split())}")


def _days(text: str) -> list[int]:
    found = set()
    for word in re.split(r",\s*(?:and )?| and ", text):
        name = word.strip().removesuffix("s")
        if name == "day":
            found |= set(range(7))
        elif name in ("weekday", "workday"):
            found |= set(range(5))
        elif name == "weekend":
            found |= {5, 6}
        elif matches := [n for n, day in enumerate(DAYS) if len(name) >= 3 and day.startswith(name)]:
            found.add(matches[0])
        else:
            return []
    return sorted(found)


def _clock(text: str) -> str:
    found = re.fullmatch(r"(\d{1,2})(?:[:.](\d\d))?(?::00)?\s*(am|pm)?", text.strip().lower())
    if found:
        hour, minute, half = int(found.group(1)), int(found.group(2) or 0), found.group(3)
        if half and 1 <= hour <= 12:
            hour = hour % 12 + (12 if half == "pm" else 0)
        if hour < 24 and minute < 60 and (half or found.group(2)):
            return f"{hour:02}:{minute:02}"
    raise ActionError(f"{text!r} is not a time of day; write it like 07:30 or 7 pm")


def say(trigger: dict) -> str:
    """The trigger in words, which parse understands again."""
    match trigger["kind"]:
        case "file":
            return f"file in {trigger['folder']}" + (f" named {trigger['pattern']}" if trigger["pattern"] != "*" else "")
        case "event":
            return f"event {trigger['words']}"
        case "every":
            count, unit = trigger["minutes"], "minute"
            if count % 60 == 0:
                count, unit = count // 60, "hour"
            return f"every {unit}" if count == 1 else f"every {count} {unit}s"
        case "once":
            return "on " + trigger["at"].replace(" ", " at ")
        case "month":
            return f"every month on day {trigger['day']} at {trigger['at']}"
        case "days":
            days = trigger["days"]
            names = {7: "day", 5: "weekday" if days == [0, 1, 2, 3, 4] else "", 2: "weekend" if days == [5, 6] else ""}
            return f"every {names.get(len(days)) or ' and '.join(DAYS[d] for d in days)} at {trigger['at']}"
    return "sign-in"


def next_time(trigger: dict, after: datetime) -> datetime | None:
    """The first moment after this one, in the computer's own time; None when no clock starts it."""
    match trigger["kind"]:
        case "every":
            return after + timedelta(minutes=trigger["minutes"])
        case "once":
            at = datetime.fromisoformat(trigger["at"])
            return at if at > after else None
        case "days":
            hour, minute = map(int, trigger["at"].split(":"))
            for ahead in range(8):
                day = after + timedelta(days=ahead)
                at = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if at > after and at.weekday() in trigger["days"]:
                    return at
        case "month":
            hour, minute = map(int, trigger["at"].split(":"))
            year, month = after.year, after.month
            for _ in range(2):
                # A month without a 31st runs on its last day.
                day = min(trigger["day"], calendar.monthrange(year, month)[1])
                at = datetime(year, month, day, hour, minute)
                if at > after:
                    return at
                year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None
