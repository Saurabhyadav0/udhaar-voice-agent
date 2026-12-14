"""Matching spoken customer names to the ledger.

Chrome's hi-IN speech recognition returns names in Devanagari ("रमेश"),
sometimes in Roman ("Ramesh"), and often slightly wrong ("रमेस", "Ramesh ji",
"रमेश भैया"). The shopkeeper never spells names, so we normalise both sides
to a rough Roman key and fuzzy-match on that.
"""
from difflib import SequenceMatcher
import re

# Devanagari -> rough Roman. Not a real transliteration scheme: it only needs
# "रमेश" and "Ramesh" to land on the same key.
_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh",
    "ग़": "g", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f",
}
_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
}
_MATRAS = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri",
    "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ं": "n", "ँ": "n", "ः": "h",
}
_VIRAMA = "्"
_NUKTA = "़"

# Words people add around a name when talking to a shopkeeper.
HONORIFICS = {
    "ji", "jee", "bhai", "bhaiya", "bhaiyya", "bhaisahab", "uncle", "aunty",
    "auntie", "didi", "behen", "bhabhi", "sahab", "saab", "chacha", "chachi",
    "mr", "mrs", "shri", "smt",
    "जी", "भाई", "भैया", "भइया", "अंकल", "आंटी", "दीदी", "भाभी", "साहब",
    "चाचा", "चाची", "श्री",
}


def devanagari_to_roman(text: str) -> str:
    out = []
    chars = list(text)
    i = 0
    while i < len(chars):
        c = chars[i]
        if i + 1 < len(chars) and chars[i + 1] == _NUKTA:
            c = c + _NUKTA
            i += 1
        if c in _CONS:
            out.append(_CONS[c])
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            if nxt == _VIRAMA:
                i += 1
            elif nxt in _MATRAS:
                pass
            else:
                # inherent 'a', dropped at word end (राम -> ram, not rama)
                if nxt and nxt not in " " and ("ऀ" <= nxt <= "ॿ"):
                    out.append("a")
        elif c in _MATRAS:
            out.append(_MATRAS[c])
        elif c in _VOWELS:
            out.append(_VOWELS[c])
        else:
            out.append(c)
        i += 1
    return "".join(out)


def name_key(name: str) -> str:
    """Rough phonetic key: same for 'रमेश भैया', 'Ramesh ji' and 'ramesh'."""
    s = name.strip().lower()
    words = [w for w in re.split(r"[\s,.\-]+", s) if w and w not in HONORIFICS]
    s = devanagari_to_roman(" ".join(words))
    # collapse spelling variants people and STT produce
    for a, b in (("aa", "a"), ("ee", "i"), ("oo", "u"), ("sh", "s"),
                 ("ph", "f"), ("w", "v"), ("z", "j"), ("q", "k"),
                 ("th", "t"), ("dh", "d"), ("kh", "k"), ("gh", "g"),
                 ("bh", "b"), ("chh", "ch"), ("y", "i")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z ]", "", s)
    s = re.sub(r"(.)\1+", r"\1", s)  # "rammesh" -> "ramesh"
    return re.sub(r"\s+", " ", s).strip()


def similarity(a: str, b: str) -> float:
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    score = SequenceMatcher(None, ka, kb).ratio()
    # "ramesh" said for "ramesh kumar": first-name match is strong evidence
    if ka.split()[0] == kb.split()[0]:
        score = max(score, 0.85)
    return score


def best_matches(spoken: str, names: list[str], limit: int = 3) -> list[tuple[str, float]]:
    scored = sorted(((n, similarity(spoken, n)) for n in names), key=lambda x: -x[1])
    return [(n, round(s, 2)) for n, s in scored[:limit] if s >= 0.5]
