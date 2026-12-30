"""The time a message gives, for its card's snooze (owner, 2026-12-30: "I ask them something, and they say a time.
The snooze is after that time, and probably around that time would be more useful").

The assistant that already reads the message says which time it gives ("when" in its answer: PROMPT), and quotes the
words. read() checks that answer against the message before anything uses it: the words must really be there, and
the hour, the day and "in half an hour" must agree with them. Whatever doesn't hold up is dropped, and the card
keeps the ⏰ times it had before: never a confident wrong time.

What the card's first ⏰ is then (back()):
- from: it's no use before then ("call me at 8", "after 4", "I'll know by 6"): at that time, never earlier;
- starts: something begins then (a call, a meeting): 15 minutes before, else 5;
- ready: something must be done, or the owner must be somewhere, by then: an hour before, else 15 or 5 minutes.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from . import quiet

KINDS = ("from", "starts", "ready")
OFF = "off"                              # the message calls off a time given before
LEADS = {"from": (timedelta(0),),
         "starts": (timedelta(minutes=15), timedelta(minutes=5)),
         "ready": (timedelta(hours=1), timedelta(minutes=15), timedelta(minutes=5))}
ROOM = timedelta(minutes=2)              # a ⏰ sooner than this isn't worth a tap
AHEAD = timedelta(days=60)
SLACK = timedelta(minutes=10)            # "in half an hour": counted from the message, or from a few minutes later

# One field of a bigger prompt (secretary.py, groups.py, mail_review.py): it goes in through a {placeholder}, so
# its own braces are single.
PROMPT = """<the time the message gives, so the owner can have its card back at about that time; null when it gives
  none, or when you can't tell which day or hour it means (then null, never a guess):
  {"at": "YYYY-MM-DDTHH:MM", "kind": "from" | "starts" | "ready" | "off",
   "words": "<the words that give the time, copied exactly as written, with the day when it says one, e.g. 'tomorrow
   after 4', 'ב-8 בערב'>"}
  kind: from = there's no point before then ("call me at 8", "I'm free after 4", "I'll know by 6", "back in half an
  hour"); starts = something begins then (a call, an online meeting, a visit to the owner's home); ready = the owner
  must have done something, or be somewhere, by then ("send it by 5", "meet me there at 7"); off = it calls off a
  time given before in this conversation ("at" and "words" empty).
  at: count from when the message was sent, not from now. Read an answer together with the question before it: "after
  4" in answer to "when are you free tomorrow?" is tomorrow 16:00; when the message only agrees ("yes, perfect") to a
  time offered earlier in the conversation, take "words" from there. A bare hour ("8", "ב-8", "אחרי 4") is the next
  one that makes sense for people's waking hours: "call me at 8" sent at 17:00 is 20:00, sent at 22:00 it's 08:00 the
  next day. With a part of the day and no hour: morning 09:00, noon 12:00, afternoon 15:00, evening 19:00, night
  21:00; a day alone: 09:00, and only for "from". After Shabbat: Saturday 20:00.
  Of a range, its start. Of several times, the one the owner needs first of those still ahead; one that replaces
  another ("not 5, 6") wins. Null for a time already over, and for one that's only part of what it tells about:
  opening hours, a timetable, an advert, a news story, when a photo was taken>"""

_MARKS = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_HE = "\u05d0-\u05ea"
_PRE = f"(?<![{_HE}])[ובלמהכש]{{0,3}}[-־]?"        # a Hebrew word's prefixes: "ב-8", "ובשמונה", "מחמש"
_END = f"(?![{_HE}])"


def _he(words: str) -> str:
    return f"{_PRE}(?:{words}){_END}"


NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "eleven": 11, "twelve": 12, "אחת עשרה": 11, "אחת-עשרה": 11, "שתים עשרה": 12, "שתיים עשרה": 12,
           "שתים-עשרה": 12, "שתיים": 2, "שתים": 2, "שלוש": 3, "ארבע": 4, "חמש": 5, "שש": 6, "שבע": 7, "שמונה": 8,
           "תשע": 9, "עשר": 10}
_EN_NUMBER = re.compile(r"\b(" + "|".join(k for k in NUMBERS if k.isascii()) + r")\b")
_HE_NUMBER = re.compile(_PRE + "(" + "|".join(sorted((k for k in NUMBERS if not k.isascii()), key=len, reverse=True))
                        + ")" + _END)
_ONE = re.compile(rf"\b(?:at|by|after|before|until|till|around|about) one\b|(?<![{_HE}])(?:[בלמ]|אחרי |עד )אחת{_END}")

_DAYS_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAYS_HE = ("שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון")
_WEEKDAY = re.compile(r"\b(" + "|".join(_DAYS_EN) + r")\b|\b(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b"
                      + rf"|(?<![{_HE}])(?:[ובלמה]{{0,2}}יום |ב)({'|'.join(_DAYS_HE)}){_END}|(?<![{_HE}])(שבת){_END}"
                      + rf"|(?<![{_HE}])({'|'.join(_DAYS_HE)}) (?:הבא|הקרוב){_END}")
_SHABBAT = re.compile(r"\bshabb(?:at|os|es)\b|מוצ[\"״']?ש")
_BEFORE_SHABBAT = re.compile(r"\b(?:before|erev) shabb(?:at|os|es)\b|(?:לפני|ערב) (?:ה)?שבת")
_AFTER_TOMORROW = re.compile(r"\bday after tomorrow\b|" + _he("מחרתיים"))
_TOMORROW = re.compile(r"\b(?:tomorrow|tmrw|tmr|tomorow)\b|" + _he("מחר"))
_TONIGHT = re.compile(r"\btonight\b|" + _he("הלילה|הערב"))
_TODAY = re.compile(r"\btoday\b|\bthis (?:morning|afternoon|evening)\b|" + _he("היום"))
_DATE = re.compile(r"(?<![\d:./])(\d{1,2})([/.])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?![\d:/])|(\d{4})-(\d\d)-(\d\d)")
_MONTH = (r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|"
          rf"[בל]?(?:ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר)")
_DAY_OF_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)\b|\b(\d{{1,2}})(?: of)? (?:{_MONTH})|\b(?:{_MONTH}) (\d{{1,2}})\b(?!:)")

_AFTER_SHABBAT = re.compile(r"\b(?:after|once) (?:shabbat|shabbos|shabbes) ?(?:is out|ends|goes out)?|\bmotz(?:a)?e?i? shabb(?:at|os)\b"
                            r"|אחרי שבת|אחרי השבת|צאת (?:ה)?שבת|מוצאי שבת|מוצ[\"״']?ש")
# A part of the day: its words, the hours it can mean, and the one taken when no hour is said. In this order.
_PARTS = ((re.compile(r"\bafternoon\b|אחרי הצהריים|אחרי צהריים|אחה[\"״']?צ"), range(12, 19), 15),
          (re.compile(r"\bmidnight\b|" + _he("חצות")), (23, 0), None),
          (re.compile(r"\b(?:noon|midday|lunch ?time)\b|צהריים|צהרים"), range(11, 16), 12),
          (re.compile(r"\bmorning\b|" + _he("בוקר")), range(4, 13), 9),
          (re.compile(r"\bevening\b|" + _he("ערב")), range(16, 24), 19),
          (re.compile(r"\b(?:to)?night\b|" + _he("לילה")), (*range(18, 24), *range(0, 5)), 21))
_NIGHT = re.compile(r"\b(?:to|mid)?night\b|\bearly\b|\d ?a\.?m\b|לילה|חצות|לפנות בוקר")
_CLOCK = re.compile(r"(?<![\d:./])(\d{1,2})(?:[:.](\d{2}))? ?(?:([ap])\.?m\b\.?)?(?![\d:/%])")
_MILITARY = re.compile(r"(?<![\d:./])([01]\d|2[0-3])([0-5]\d)(?![\d:./])")
_PAST_THE_HOUR = re.compile(r"\bhalf\b|\bquarter\b|\bpast\b|\bto\b|וחצי|רבע|דקות|דק|ועשר|ועשרים|ו-?\d")

_UNIT = r"(?:minutes?|mins?|hours?|hrs?)\b|דקות|דקה|דק['׳]?|שעות"
_COUNTED = re.compile(rf"(?<![\d:.])(\d{{1,3}}|{'|'.join(NUMBERS)}|a couple of) ?-?(?P<unit>{_UNIT})(?P<half> and a half| וחצי)?")
_SPANS = ((re.compile(r"\bhour and a half\b|שעה וחצי"), 90), (re.compile(r"שעתיים וחצי"), 150),
          (re.compile(r"\bhalf (?:an )?hour\b|חצי שעה"), 30), (re.compile(r"\bquarter of an hour\b|רבע שעה"), 15),
          (re.compile(r"שעתיים"), 120), (re.compile(r"\b(?:an|one|1) hour\b|(?:בעוד|עוד|תוך) שעה"), 60))


def _plain(text: str) -> str:
    return " ".join(_MARKS.sub("", text or "").casefold().replace("’", "'").split())


def span(words: str) -> timedelta | None:
    """How long "in 20 minutes", "half an hour", "בעוד שעתיים" is; None for anything else."""
    for pattern, minutes in _SPANS:
        if pattern.search(words):
            return timedelta(minutes=minutes)
    m = _COUNTED.search(words)
    if not m:
        return None
    n = 2 if m[1] == "a couple of" else NUMBERS.get(m[1]) or int(m[1] if m[1].isdigit() else 0)
    minutes = n * 60 + (30 if m["half"] else 0) if m["unit"].startswith(("h", "שע")) else n
    return timedelta(minutes=minutes) if 0 < minutes <= 24 * 60 else None


def _without_dates(words: str, at: datetime) -> str | None:
    """The words with any date taken out; None when one isn't the day of `at`."""
    out = words
    for m in _DATE.finditer(words):
        if m[5]:
            right = (int(m[5]), int(m[6]), int(m[7])) == (at.year, at.month, at.day)
        else:
            right = (int(m[1]), int(m[3])) == (at.day, at.month)
            if not right and m[2] == "." and not m[4] and len(m[3]) == 2 and int(m[3]) < 60:
                continue                                  # "8.30" is a time
        if not right:
            return None
        out = out.replace(m[0], " ")
    for m in _DAY_OF_MONTH.finditer(out):
        if int(m[1] or m[2] or m[3]) != at.day:
            return None
    return _DAY_OF_MONTH.sub(" ", out)


def _hours(words: str) -> list[tuple[int, int | None, str, bool]]:
    """The hours the words name: (hour, minutes if said, "a"/"p" if said, surely on the 24-hour clock)."""
    out = [(int(m[1]), int(m[2]), "", True) for m in _MILITARY.finditer(words)]
    for m in _CLOCK.finditer(_MILITARY.sub(" ", words)):
        h, minute = int(m[1]), int(m[2]) if m[2] else None
        if h <= 24 and (minute is None or minute < 60):
            out.append((h, minute, m[3] or "", len(m[1]) == 2 and (m[1][0] == "0" or h > 12) or h == 0))
    if not out:
        out = [(NUMBERS[m[1]], None, "", False) for p in (_EN_NUMBER, _HE_NUMBER) for m in p.finditer(words)]
        out += [(1, None, "", False)] if _ONE.search(words) else []
    return out


def _agrees(words: str, hours, at: datetime) -> bool:
    """Whether one of the hours named is the hour of `at`."""
    for h, minute, half, sure in hours:
        def same(hour: int) -> bool:
            if half:
                return hour == h % 12 + (12 if half == "p" else 0)
            return hour == h % 24 if sure else hour % 12 == h % 12
        if minute is not None:
            if same(at.hour) and at.minute == minute:
                return True
        elif at.minute == 0:
            if same(at.hour):
                return True
        elif _PAST_THE_HOUR.search(words) and (same(at.hour) or at.minute >= 30 and same((at.hour + 1) % 24)):
            return True                                   # "half past 8", "רבע ל-9"
    return False


def _day_agrees(words: str, at: datetime, sent: datetime) -> bool:
    """Whether the day the words name (if any) is the day of `at`."""
    days = (at.date() - sent.date()).days
    small = sent.hour < 4                                 # sent after midnight: "tomorrow" may be the day that's begun
    if _AFTER_TOMORROW.search(words):
        return days == 2 or small and days == 1
    if _TOMORROW.search(words):
        return days == 1 or small and days == 0
    if _TONIGHT.search(words):
        return days == 0 or days == 1 and at.hour < 5
    if _TODAY.search(words):
        return days == 0
    if _BEFORE_SHABBAT.search(words) or _SHABBAT.search(words):
        return at.weekday() == (4 if _BEFORE_SHABBAT.search(words) else 5) and days <= 14
    if named := _WEEKDAY.search(words):
        day = next(i for i in range(7) if named[1] == _DAYS_EN[i] or (named[2] or "-")[:3] == _DAYS_EN[i][:3]
                   or _DAYS_HE[i] in (named[3], named[4], named[5]))
        return at.weekday() == day and days <= 14
    return True


def _names_a_day(text: str) -> bool:
    return any(p.search(text) for p in (_AFTER_TOMORROW, _TOMORROW, _TONIGHT, _TODAY, _WEEKDAY, _SHABBAT, _DATE,
                                            _DAY_OF_MONTH))


def read(d, text: str, sent: datetime | None, around: str = "") -> dict | None:
    """The assistant's "when" for a message, checked: {"at": "YYYY-MM-DDTHH:MM", "kind": …}, {"kind": "off"}, or
    None when there's none or it doesn't hold up. `sent`: when the message came. `around`: what else the
    assistant saw of the conversation (the owner's question, the history)."""
    if not isinstance(d, dict) or sent is None:
        return None
    kind = d.get("kind")
    if kind == OFF:
        return {"kind": OFF}
    words, own = _plain(str(d.get("words") or "")).strip(" .,;!?'\"()"), _plain(text)
    if kind not in KINDS or not words or len(words) > 120:
        return None
    try:
        at = datetime.fromisoformat(str(d.get("at"))).replace(second=0, microsecond=0)
    except ValueError:
        return None
    if at.tzinfo:
        at = at.astimezone().replace(tzinfo=None)
    mine = words in own
    if not mine and words not in _plain(around):
        return None
    sent = sent.replace(second=0, microsecond=0)

    if (long := span(words)) is not None:                 # "in 20 minutes": worked out here, from when it was sent
        if not mine or abs(at - (sent + long)) > SLACK:
            return None
        return _out(sent + long, kind)
    if _AFTER_SHABBAT.search(words) and not _hours(words):
        saturday = datetime.combine(sent.date() + timedelta(days=(5 - sent.weekday()) % 7), time(12, 0))
        out = quiet.after(saturday)
        if out == saturday:                               # no [quiet] shabbat here: only the assistant's word for it
            out = at if at.date() == saturday.date() and at.hour >= 17 else None
        return _out(out, "from") if out and sent < out else None

    bare = _without_dates(words, at)
    if bare is None or not _day_agrees(words, at, sent):
        return None
    hours = _hours(bare)
    part = next((p for p in _PARTS if p[0].search(words)), None)
    if part and at.hour not in part[1]:
        return None
    if hours:
        if not _agrees(bare, hours, at):
            return None
        early = _NIGHT.search(words) or any(h[3] or h[2] == "a" for h in hours)
        if at.hour < 6 and not early:                     # "at 2" is hardly ever 02:00
            return None
    elif part:                                            # "tomorrow morning"
        if part[2] is not None:
            at = datetime.combine(at.date(), time(part[2], 0))
    elif _names_a_day(words) and kind == "from":          # "I'll tell you on Sunday"
        at = datetime.combine(at.date(), time(9, 0))
    else:
        return None
    if not _names_a_day(f"{own}\n{_plain(around)}"):      # no day anywhere: the next time that hour comes round
        if at - sent > timedelta(hours=24):
            return None
        if at.date() != sent.date() and any(
                sent < t and _agrees(bare, hours, t)
                for h in range(6, 23) if (t := datetime.combine(sent.date(), time(h, at.minute)))):
            return None
    return _out(at, kind) if sent < at <= sent + AHEAD else None


def _out(at: datetime, kind: str) -> dict:
    return {"at": at.isoformat(timespec="minutes"), "kind": kind}


def moment(said: dict | None) -> datetime | None:
    try:
        return datetime.fromisoformat((said or {})["at"])
    except (KeyError, TypeError, ValueError):
        return None


def bounds(said: dict) -> tuple[datetime | None, bool]:
    """(deadline, starts) for the card's other ⏰ times (reminders.buttons): a "from" is no deadline."""
    return moment(said) if said["kind"] != "from" else None, said["kind"] == "starts"


def ahead(said: dict | None, now: datetime) -> bool:
    at = moment(said)
    return at is not None and at > now


def times(said: dict | None) -> list[datetime]:
    """Every time a card about this may come back at, the best first. One in a quiet time moves to just after it
    when the time is a "from"; before something that starts or is due, that would be too late, so it goes."""
    at = moment(said)
    if at is None:
        return []
    out = [at - lead for lead in LEADS.get(said.get("kind"), ())]
    # quiet.after() holds back all of Friday afternoon. A time someone gave there, before Shabbat is in, is kept:
    # the button names it, so tapping it is the owner's own choice.
    return [quiet.after(t) if quiet.active(t) else t for t in out if said["kind"] == "from" or not quiet.active(t)]


def back(said: dict | None, now: datetime) -> datetime | None:
    """When the card should come back: around the time the message gives, or just before it. None when that's gone."""
    at = moment(said)
    if at is None or at <= now:
        return None
    return next((t for t in times(said) if t >= now + ROOM), None)


def label(t: datetime, now: datetime) -> str:
    """The time as a button says it: "At 20:00", "Thu 15:45", "14 Jan 09:00"."""
    days = (t.date() - now.date()).days
    return f"At {t:%H:%M}" if days == 0 else f"{t:%a %H:%M}" if days < 7 else f"{t.day} {t:%b %H:%M}"


def of_event(event: dict | None, now: datetime) -> dict | None:
    """An event a message gives, in the next day: an hour before when there's somewhere to be, else just before."""
    try:
        start = datetime.fromisoformat((event or {})["start"])
    except (KeyError, TypeError, ValueError):
        return None
    if start.tzinfo:
        start = start.astimezone().replace(tzinfo=None)
    if start.time() == time.min or not now < start <= now + timedelta(days=1):
        return None
    return _out(start, "ready" if event.get("location") else "starts")
