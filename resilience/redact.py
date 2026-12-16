"""Take anything private out of words and records before they are stored, shown or exported."""

import re

RULES = (
    (re.compile(r"\b[\w-]{23,28}\.[\w-]{6,7}\.[\w-]{27,}\b"), "[token]"),
    (re.compile(r"(?i)\b(bearer|bot|basic)\s+[\w.+/=-]{12,}"), r"\1 [secret]"),
    (re.compile(r"(?i)\b((?:[\w-]*(?:token|secret|password|passwd|api[_-]?key|cookie|authorization))[\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"), r"\1[secret]"),
    (re.compile(r"https?://\S*(?:webhook|token=|key=|code=)\S*", re.I), "[link]"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[email]"),
    (re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])"), "[address]"),
    # IPv6: five or more groups, or any with "::". A time such as 00:12:31 is neither.
    (re.compile(r"(?<![\w:])(?:(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}|(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?|::[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)(?![\w:])", re.I), "[address]"),
    (re.compile(r"(?i)\b[a-z]:\\users\\[^\\\s]+"), r"[home]"),
    (re.compile(r"/(?:home|Users)/[^/\s]+"), "[home]"),
    (re.compile(r"(?<!\d)\d{17,20}(?!\d)"), "[id]"),
    (re.compile(r"\b[A-Za-z0-9_+/-]{40,}={0,2}(?![\w])"), "[secret]"),
)
PRIVATE = re.compile(r"(?i)token|secret|password|cookie|api_?key|session|authorization")


def words(text):
    for pattern, instead in RULES:
        text = pattern.sub(instead, text)
    return text


def clean(value):
    """A copy of any JSON value with its words redacted and private-looking fields hidden."""
    if isinstance(value, str):
        return words(value)
    if isinstance(value, dict):
        return {key: "[secret]" if isinstance(key, str) and PRIVATE.search(key) and value[key] not in (None, "", True, False) else clean(value[key])
                for key in value}
    if isinstance(value, (list, tuple)):
        return [clean(one) for one in value]
    if type(value) is int and 10**16 <= value < 10**20:
        return "[id]"
    return value
