"""The forwarding label as an older release wrote it."""

from __future__ import annotations

import re

# An older release wrote the label without the Spanish texts.
SPANISH = (
    (re.compile(r'\(trsl\.language === "es" \? "[^"]*" : ("[^"]*")\)'), r"\1"),
    (re.compile(r"\nvar (?:WEATHER_)?ES = \{\n.*?\n\}\n", re.S), ""),
    (re.compile(r'    if \((?:raw\.indexOf\("es"\) === 0|lang === "es")\) \{\n        return [^\n]+\n    \}\n'), ""),
    (re.compile(r",\n    es: \{.*?\}(?=\n\})", re.S), ""),
)


def without_spanish(data: bytes) -> bytes:
    """Every Spanish table and every Spanish choice taken out."""

    text = data.decode("utf-8")
    for pattern, replacement in SPANISH:
        text = pattern.sub(replacement, text)
    return text.encode("utf-8")
