"""Work-data guard for anything about to leave the machine.

Runs on the exact text a cloud backend would receive. If it finds anything
that looks like work or site data it names what it found and nothing is
sent; there is no override. Edit the question and ask again, or ask locally.

    IP addresses, MAC addresses, internal host names, serial-like codes,
    e-mail addresses, and every term in [ask] work_terms (empty by default;
    add your employer, client and site names there).
"""
import ipaddress
import re

PATTERNS = [
    ("MAC address", re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")),
    ("IP address", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b")),
    ("e-mail address", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("internal host name", re.compile(
        r"\b[\w-]+(?:\.[\w-]+)*\.(?:local|lan|corp|internal|intranet|intra|domain|ad)\b",
        re.I)),
    # 7+ characters of capitals and digits with at least one of each,
    # e.g. 5CD1234XYZ, SN-ABC1234, the shape of serials and asset tags
    ("serial-like code", re.compile(
        r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{6,}\b")),
]


_V6_CANDIDATE = re.compile(r"[0-9A-Fa-f:]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*")


def _has_ipv6(text: str) -> bool:
    """Real IPv6 only: '12:30:45' looks similar but is not an address."""
    for m in _V6_CANDIDATE.finditer(text):
        try:
            ipaddress.IPv6Address(m.group().strip(":") if m.group().count("::") == 0
                                  else m.group())
            return True
        except ValueError:
            continue
    return False


def findings(text: str, work_terms=()) -> list[str]:
    """What kinds of sensitive data `text` contains (empty = safe to send)."""
    kinds = []
    for kind, rx in PATTERNS:
        if kind not in kinds and rx.search(text):
            kinds.append(kind)
    if "IP address" not in kinds and _has_ipv6(text):
        kinds.append("IP address")
    for term in work_terms:
        term = term.strip()
        if term and re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I):
            kinds.append(f"work term '{term}'")
    return kinds
