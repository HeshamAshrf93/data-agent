"""Franco-Arabic (Arabic typed in Latin letters) -> short English glosses for the LLM.

Free models misread Franco words ("2ard" = loan was read as "card"). Instead of hoping, code looks the words up and
hands the model their meaning. General words live here; the words of a business live in its domain.yaml (`franco:`).
Only fixed dictionary meanings are emitted, so the user's text can't add instructions through this path."""
from __future__ import annotations

import re

GENERAL = {
    "how many / how much": "kam",
    "who": "meen min",
    "which / that": "elly elli ely",
    "each / every": "kol",
    "more than": "aktar akthar",
    "less than": "a2al akal",
    "above": "fo2 foo2",
    "highest": "a3la akbar",
    "total": "egmaly egmali magmoo3 magmo3",
    "average": "motawaset motwaset",
    "had to / must": "lazem lazim",
    "is supposed to": "mafrood mafrod",
    "needed": "me7tag me7taga m7tag",
    "according to": "7asab 7sab",
    "month": "shahr",
    "last (previous)": "fat fatet",
    "this (current)": "da di dah",
    "quarter": "rob3",
    "year": "sana",
    "day": "yom",
    "days": "ayam",
    "now / currently": "delwa2ty delwa2ti dlw2ty",
    "thousand": "alf alaf",
    "amount": "mablagh mabla8",
    "without": "8er gher",
    "at the same time": "nafs",
    "employee": "mowazaf mowazzaf",
    "can / is able to": "yo2dar ye2dar momken",
}
_WORD = re.compile(r"[a-z0-9']+", re.I)
_PREFIX = re.compile(r"^(?:lel|bel|fel|wel|el)(?=[a-z0-9]{3})")


def norm(word: str) -> str:
    """One form for the usual spelling differences: 3ameel = 3amil, maftoo7 = maftou7, 2orood = 2orod."""
    w = word.lower().replace("'", "").replace("ee", "i").replace("oo", "o").replace("ou", "o")
    return re.sub(r"(.)\1+", r"\1", w)


def _index(meanings: dict[str, str]) -> dict[str, str]:
    return {norm(w): meaning for meaning, words in meanings.items() for w in words.split()}


def gloss(question: str, domain_words: dict[str, str] | None = None) -> list[tuple[str, str]]:
    """[(word as typed, English meaning)] for the known Franco words, in order, once each.
    The domain wins over the general list."""
    known = {**_index(GENERAL), **_index(domain_words or {})}
    out, seen = [], set()
    for w in _WORD.findall(question):
        if w.isdigit():
            continue
        n = norm(w)
        meaning = known.get(n) or known.get(_PREFIX.sub("", n))
        if meaning and n not in seen:
            seen.add(n)
            out.append((w, meaning))
    return out


def hint(pairs: list[tuple[str, str]]) -> str:
    return "\nFranco-Arabic words in the question: " + "; ".join(f"{w} = {m}" for w, m in pairs) if pairs else ""
