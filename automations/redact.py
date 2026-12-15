"""Secrets out before anything leaves the phone (owner, 2026-12-10: "redaction
for some things from the outset, e.g. PIN codes, API keys, passwords").

redact(text) blanks what has the shape of a secret, on the phone itself, with
no assistant involved: one-time codes and PINs, passwords, API keys and
tokens (also a link's secret parameters: ?token=, signature=, pwd=...), card
numbers (Luhn-checked) and CVVs, IBANs, and labelled bank account and Israeli ID
numbers (ID numbers checksum-checked). Applied to every message
before it's stored for, or sent to, an assistant: the secretary's triage, the
group and school digests, the urgency check and the chat memory. The
notification on the phone keeps the real text.

Not touched: amounts, times, dates, addresses and phone numbers (reminders,
the calendar and the big-payment check need them). A secret written without
a label ("it's 1590") can't be told from any other number, so it goes through.
"""

from __future__ import annotations

import re

# A label, then (within a few words) the digits: "code: 482913", "Your PIN is 1590", "קוד אימות 4829".
CODE_LABEL = (r"(?:one[- ]time |verification |security |login |sign[- ]in |access |confirmation |auth(?:entication)? )?"
              r"(?:code|otp|passcode|pin(?: code)?|tac|[הובלש]{0,2}קוד(?: ה?אימות| ה?סודי| ה?גישה)?|סיסמה חד[- ]פעמית)")
CODE = re.compile(rf"(?i)(\b{CODE_LABEL}\b[^\d\n]{{0,25}}?)(?<![\w.,:/-])(\d[\d -]{{2,10}}\d)(?![\d.,:/]\d|[^\W\d_])")
CODE_AFTER = re.compile(rf"(?i)(?<![\w.,:/-])(\d{{4,8}})(?![\w])(?=[^\d\n]{{0,25}}\b(?:is )?(?:your |the )?{CODE_LABEL}\b)")
G_CODE = re.compile(r"\bG-\d{6}\b")                      # Google's "G-123456 is your verification code"

HE = r"[הובלשמכ]{0,2}"                                   # Hebrew prefixes: "הסיסמה", "לחשבון"
PASSWORD = re.compile(r"(?i)(\b(?:password|passwd|pwd|pw|pass ?code|" + HE + r"סיסמ[הא]|" + HE + r"סיסמת \w+)"
                      r"\s*(?:is|:|=|הוא|היא)\s*)(\S{4,})")


def _password(m: re.Match) -> str:
    """Only what looks like a password: a digit or a symbol inside it (not just a full stop at its end)."""
    word = m.group(2).rstrip(".,;:)\"'")         # "!" and "?" are often part of one
    return m.group(1) + "[password]" + m.group(2)[len(word):] if re.search(r"[\d_\W]", word) else m.group()

KEYS = re.compile(r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
                  r"AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|"
                  r"glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{30,}|npm_[A-Za-z0-9]{30,}|"
                  r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|"
                  r"-----BEGIN [A-Z ]*PRIVATE KEY-----)")
# A long random-looking token (letters and digits mixed, 32+), outside links.
TOKEN = re.compile(r"(?<![/=?&#.\w-])(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}(?![\w-])")
URL = re.compile(r"https?://\S+|www\.\S+")
# Inside a link, the value of a parameter named like a secret: a sign-in link's ?token=..., a
# signed download's X-Amz-Signature=..., a meeting's pwd=... (the link itself stays readable).
URL_SECRET = re.compile(r"(?i)([?&#;](?:(?:[\w.-]*[_.-])?(?:token|otp|passcode|password|passwd|pwd|secret|signature|sig|"
                        r"api[_-]?key|key|auth|credential|session|sessionid|jwt|ticket|magic)|code|sid)=)([^&#\s]{4,})")
# A card's CVV/CVC: three or four digits after the label ("CVV 123", "CVC: 4321").
CVV = re.compile(r"(?i)(\b(?:cvv2?|cvc2?|csc)\b[^\d\n]{0,15}?)(?<!\d)(\d{3,4})(?!\d)")

CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
CARD_LABEL = re.compile(r"(?i)(\b(?:card|credit card|debit card|visa|mastercard|amex|" + HE + r"כרטיס(?: ה?אשראי)?)\b"
                        r"[^\d\n]{0,20}?)((?:\d[ -]?){12,18}\d)(?![\d-])")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")
ACCOUNT = re.compile(r"(?i)(\b(?:account|acct|a/c|bank account|" + HE + r"חשבון(?: ה?בנק)?|" + HE + r"ח-ן|" + HE
                     + r"ח\"ן|" + HE + r"ח״ן|מס' חשבון)\b[^\d\n]{0,20}?)(\d[\d -]{4,20}\d)")
ID = re.compile(r"(?i)(\b(?:ID|id number|identity number|teudat zehut|" + HE + r"ת\"ז|" + HE + r"ת״ז|" + HE
                + r"ת\.ז\.?|" + HE + r"תעודת ה?זהות|מספר ה?זהות)\b[^\d\n]{0,15}?)(\d{5,9})\b")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _israeli_id(digits: str) -> bool:
    digits = digits.zfill(9)
    total = sum((lambda x: x - 9 if x > 9 else x)(int(c) * (1 + i % 2)) for i, c in enumerate(digits))
    return len(digits) == 9 and total % 10 == 0


def _outside_urls(text: str, pattern: re.Pattern, repl) -> str:
    """Apply a substitution to the parts of `text` that aren't links."""
    out, last = [], 0
    for m in URL.finditer(text):
        out.append(pattern.sub(repl, text[last:m.start()]))
        out.append(m.group())
        last = m.end()
    out.append(pattern.sub(repl, text[last:]))
    return "".join(out)


def redact(text: str) -> str:
    """`text` with anything shaped like a secret replaced by [code], [password], [key],
    [card], [iban], [account] or [id]."""
    if not text:
        return text
    t = KEYS.sub("[key]", text)
    t = URL.sub(lambda m: URL_SECRET.sub(lambda p: p.group(1) + "[key]", m.group()), t)
    t = _outside_urls(t, TOKEN, "[key]")
    t = PASSWORD.sub(_password, t)
    t = _outside_urls(t, IBAN, lambda m: "[iban]" if sum(c.isdigit() for c in m.group()) >= 10 else m.group())

    def card(m):
        digits = re.sub(r"\D", "", m.group())
        return "[card]" if 13 <= len(digits) <= 19 and _luhn(digits) else m.group()
    t = CARD_LABEL.sub(lambda m: m.group(1) + "[card]", t)
    t = CVV.sub(lambda m: m.group(1) + "[code]", t)
    t = _outside_urls(t, CARD, card)
    t = ACCOUNT.sub(lambda m: m.group(1) + "[account]", t)
    t = ID.sub(lambda m: m.group(1) + "[id]" if _israeli_id(m.group(2)) else m.group(), t)
    t = G_CODE.sub("[code]", t)
    t = CODE.sub(lambda m: m.group(1) + "[code]" if len(re.sub(r"\D", "", m.group(2))) <= 10 else m.group(), t)
    t = CODE_AFTER.sub("[code]", t)
    return t
