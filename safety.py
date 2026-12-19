"""The guard that stands between a spoken sentence and a broken laptop.

Anything that deletes, formats, rewrites system settings, changes accounts or
shuts the machine down is stopped here and shown to the owner for an explicit
yes. Everything else runs quietly in the background.
"""
from __future__ import annotations

import re

# Each rule: (label shown to the owner, compiled pattern).
# Patterns are matched case-insensitively against the whole command line.
RULES = [
    ("حذف ملفات أو فولدرات", r"\b(del|erase|rd|rmdir)\b"),
    ("حذف بالقوة أو تكرار", r"\brm\s+-[a-z]*[rf]"),
    ("فورمات أو تقسيم أقراص", r"\b(format|diskpart|mkfs|clean\s+all)\b"),
    ("مسح الملفات نهائيًا", r"\b(cipher\s+/w|sdelete|shred)\b"),
    ("تعديل الريجستري", r"\b(reg\s+(add|delete|import)|regedit)\b"),
    ("تعديل إعدادات الإقلاع", r"\b(bcdedit|bootrec|diskpart)\b"),
    ("إيقاف أو إعادة تشغيل الجهاز", r"\b(shutdown|restart-computer|stop-computer|logoff)\b"),
    ("إنهاء برامج أو عمليات", r"\b(taskkill|stop-process|kill)\b"),
    ("تغيير مستخدمين أو باسوردات", r"\b(net\s+user|net\s+localgroup|whoami\s+/|passwd)\b"),
    ("تعديل صلاحيات ملفات النظام", r"\b(takeown|icacls|cacls|attrib\s+-[rhs])\b"),
    ("تحميل وتشغيل كود من الإنترنت", r"(invoke-expression|iex\s|curl[^|]*\|\s*(ba)?sh|iwr[^|]*\|)"),
    ("تشغيل سكربت مخفي أو مشفّر", r"(-enc(odedcommand)?\s|-nop\b|-windowstyle\s+hidden)"),
    ("تعديل ملفات النظام", r"([a-z]:\\windows\\(system32|syswow64|winnt))"),
    ("مسح أو تعديل كل الملفات", r"(remove-item[^|]*-recurse|\*\.\*|\bdel\s+\*\s|\brd\s+/s)"),
    ("حذف من الريجستري أو الخدمات", r"\b(sc\s+(delete|config)|schtasks\s+/delete)\b"),
    ("تعطيل الأمان أو الفايروول", r"\b(netsh\s+advfirewall|set-mppreference|defender)\b"),
]

_COMPILED = [(label, re.compile(pattern, re.I)) for label, pattern in RULES]

# Commands that are fine on their own even though a keyword above appears.
SAFE_EXACT = {
    "dir", "ls", "cd", "pwd", "whoami", "date", "time", "ver", "cls", "echo",
    "ipconfig", "ping", "tasklist", "systeminfo", "where", "type", "tree",
}


def check(command: str) -> tuple[bool, str]:
    """Return (needs_confirmation, reason)."""
    text = (command or "").strip()
    if not text:
        return False, ""
    if text.lower() in SAFE_EXACT:
        return False, ""
    for label, pattern in _COMPILED:
        if pattern.search(text):
            return True, label
    return False, ""


def describe(command: str, reason: str) -> str:
    return (f"الأمر ده ممكن يكون خطير ({reason}):\n\n{command}\n\n"
            "تحب أنفّذه فعلًا؟")
