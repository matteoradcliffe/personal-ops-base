from __future__ import annotations

import re

from diary import MOOD_OPTIONS


_TERMS_BY_LABEL = {
    "Focused": ("focused", "concentrated"),
    "Energized": ("energized", "energetic"),
    "Excited": ("excited", "thrilled", "pumped"),
    "Happy": ("happy", "glad", "joyful", "cheerful"),
    "Calm": ("calm", "relaxed", "at peace"),
    "Okay": ("okay", "ok", "fine", "all right", "alright"),
    "Sad": ("sad", "unhappy", "heartbroken"),
    "Frustrated": ("frustrated", "annoyed", "irritated", "angry"),
    "Tired": ("tired", "exhausted", "sleepy", "worn out", "drained"),
    "Anxious": ("anxious", "worried", "nervous", "stressed", "uneasy"),
}
_LABEL_BY_TERM = {
    term: label for label, terms in _TERMS_BY_LABEL.items() for term in terms
}
_OPTION_BY_LABEL = {label: (emoji, label) for emoji, label in MOOD_OPTIONS}

_MOOD = r"\b(?:" + "|".join(map(re.escape, _LABEL_BY_TERM)) + r")\b"
_MOOD_TERM = re.compile(_MOOD)
_MODIFIER = r"(?:(?:a bit|a little|also|extremely|pretty|quite|really|so|still|very)\s+)*"
_JOIN = r"\s*(?:,\s*(?:(?:and|or|but|yet)\s+)?|(?:and|or|but|yet)\s+|/\s*)"
_FEELING_STATEMENT = re.compile(
    r"\bi(?:\s+(?:feel|am(?:\s+feeling)?)|['’]m(?:\s+feeling)?)\s+"
    rf"(?P<moods>{_MODIFIER}{_MOOD}(?:{_JOIN}{_MODIFIER}{_MOOD})*)"
)
_QUOTED_TEXT = re.compile(
    r'"[^"\n]*"|“[^”\n]*”|'
    r"‘[^\n]*?’(?!\w)|(?<!\w)'[^\n]*?'(?!\w)"
)
_SENTENCE = re.compile(r"[^.!?;\n]+[.!?;]?")
_UNCERTAIN = re.compile(
    r"\b(?:not|never|no longer|if|unless|wish|would|could|might|maybe|perhaps|hypothetically)\b"
    r"|n['’]t\b"
)


def suggest_diary_mood(transcript: str) -> tuple[str, str] | None:
    """Suggest an existing Diary mood from an explicit, consistent statement."""
    text = _QUOTED_TEXT.sub(" ", transcript.casefold())
    labels: set[str] = set()
    for sentence in _SENTENCE.findall(text):
        if sentence.endswith("?") or _UNCERTAIN.search(sentence):
            continue
        for statement in _FEELING_STATEMENT.finditer(sentence):
            labels.update(
                _LABEL_BY_TERM[match.group()] for match in _MOOD_TERM.finditer(statement["moods"])
            )
            if len(labels) > 1:
                return None
    return _OPTION_BY_LABEL[labels.pop()] if labels else None
