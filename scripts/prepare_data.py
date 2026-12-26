#!/usr/bin/env python3
"""Prepare stratified poem-level dev/test splits from shawared + realistic broken-verse suite."""
import glob
import json
import os
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
# Poem corpus: https://github.com/ieasybooks/shawared (default: cloned next to this repository)
SHAWARED_DIR = Path(os.environ.get("SHAWARED_DIR", ROOT.parent / "shawared"))

ARABIC_LETTERS = "ابتثجحخدذرزسشصضطظعغفقكلمنهوىيءآأؤإئة"
AR_SET = set(ARABIC_LETTERS)
DIACS = set("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652")
VOWELS = ["\u064e", "\u064f", "\u0650"]
SUKUN = "\u0652"
SHADDA = "\u0651"

METER_EN_TO_AR = {
    "tawil": "الطويل",
    "madid": "المديد",
    "basit": "البسيط",
    "wafir": "الوافر",
    "kamil": "الكامل",
    "hazaj": "الهزج",
    "rajaz": "الرجز",
    "ramal": "الرمل",
    "sari": "السريع",
    "munsarih": "المنسرح",
    "khafif": "الخفيف",
    "mudari": "المضارع",
    "muqtadab": "المقتضب",
    "mujtath": "المجتث",
    "mutaqarib": "المتقارب",
    "mutadarik": "المتدارك",
}


def load_shawared():
    files = sorted(glob.glob(str(SHAWARED_DIR / "content/poems/*/poem.json")))
    if not files:
        raise SystemExit(
            f"No poems found in {SHAWARED_DIR}.\n"
            "Clone https://github.com/ieasybooks/shawared next to this repository, or set SHAWARED_DIR."
        )
    poems = []
    for f in files:
        d = json.load(open(f, encoding="utf-8"))
        meter = d.get("meter")
        if meter not in METER_EN_TO_AR:
            continue
        abyat = []
        for b in d.get("abyat", []):
            sadr = (b.get("sadr") or "").strip()
            ajuz = (b.get("ajuz") or "").strip()
            if sadr and ajuz:
                abyat.append({"n": b.get("n"), "sadr": sadr, "ajuz": ajuz})
        if abyat:
            poems.append({
                "id": d["id"],
                "poet": d.get("poet", ""),
                "meter": meter,
                "meter_ar": METER_EN_TO_AR[meter],
                "abyat": abyat,
            })
    return poems


def make_full_sukun_variant(text: str) -> str:
    """Add explicit sukun on bare non-madd consonants and explicit vowels before madd letters.
    Used to test full-tashkeel typing style alongside Al-Diwan omitted-sukun style."""
    # Parse into (char, diacs) tokens preserving spaces/punct
    out = []
    n = len(text)
    i = 0
    tokens = []
    while i < n:
        ch = text[i]
        if ch in AR_SET:
            j = i + 1
            while j < n and text[j] in DIACS:
                j += 1
            tokens.append((ch, text[i + 1 : j]))
            i = j
        else:
            tokens.append((ch, ""))
            i += 1

    # Add explicit sukun/vowels in a linguistically reasonable way for testing
    m = len(tokens)
    for idx, (ch, d) in enumerate(tokens):
        if ch not in AR_SET:
            out.append(ch)
            continue
        if d:
            # If only shadda and next is ا/ى/و/ي madd, add appropriate vowel after shadda
            if d == SHADDA and idx + 1 < m:
                nch, nd = tokens[idx + 1]
                if nch in ("ا", "ى") and not nd:
                    d = SHADDA + "\u064e"
                elif nch == "و" and not nd:
                    d = SHADDA + "\u064f"
                elif nch == "ي" and not nd:
                    d = SHADDA + "\u0650"
            out.append(ch + d)
            continue
        # Bare Arabic letter
        prev_is_ar = idx > 0 and tokens[idx - 1][0] in AR_SET
        next_ch, next_d = tokens[idx + 1] if idx + 1 < m else ("", "")
        next_is_ar = next_ch in AR_SET
        # Skip initial hamzat wasl ا and madd letters ا/ى/و/ي
        if ch in ("ا", "ى"):
            out.append(ch)
            continue
        if ch in ("و", "ي") and prev_is_ar and not next_d:
            # Likely madd letter
            out.append(ch)
            continue
        # Pre-madd vowel insertion
        if next_ch in ("ا", "ى") and not next_d:
            out.append(ch + "\u064e")
        elif next_ch == "و" and not next_d and prev_is_ar:
            out.append(ch + "\u064f")
        elif next_ch == "ي" and not next_d:
            out.append(ch + "\u0650")
        else:
            # Bare consonant -> add sukun (except sun-letter lam in ال)
            if ch == "ل" and idx > 0 and tokens[idx - 1][0] == "ا" and next_ch in "تثدذرزسشصضطظلن":
                out.append(ch)
            else:
                out.append(ch + SUKUN)
    return "".join(out)


def corrupt_hemistich(hemi: str, rng: random.Random, vocab_words: list, mode: str) -> str | None:
    """Create a realistically broken hemistich (مكسور) of the specified error type."""
    words = hemi.split()
    if len(words) < 2:
        return None

    if mode == "drop_word":
        if len(words) < 3:
            return None
        # Drop a non-tiny content word (len >= 3 Arabic letters)
        cands = [i for i, w in enumerate(words) if sum(c in AR_SET for c in w) >= 3]
        if not cands:
            cands = list(range(len(words)))
        idx = rng.choice(cands)
        new_words = words[:idx] + words[idx + 1 :]
        return " ".join(new_words)

    if mode == "insert_word":
        ins = rng.choice(vocab_words)
        pos = rng.randint(0, len(words))
        new_words = words[:pos] + [ins] + words[pos:]
        return " ".join(new_words)

    if mode == "drop_syllable":
        # Remove 2 Arabic letters (with their diacritics) from a mid-line word of length >= 4
        cands = [i for i, w in enumerate(words) if sum(c in AR_SET for c in w) >= 4]
        if not cands:
            return None
        wi = rng.choice(cands)
        w = words[wi]
        # parse letter spans
        spans = []
        i = 0
        while i < len(w):
            if w[i] in AR_SET:
                j = i + 1
                while j < len(w) and w[j] in DIACS:
                    j += 1
                spans.append((i, j))
                i = j
            else:
                i += 1
        if len(spans) < 4:
            return None
        p = rng.randint(1, len(spans) - 3)
        nw = w[: spans[p][0]] + w[spans[p + 1][1] :]
        new_words = list(words)
        new_words[wi] = nw
        return " ".join(new_words)

    if mode == "add_syllable":
        # Insert an extra syllable (e.g., "وَ" or "فَ" or "لَ") at start of a word or mid-line
        prefixes = ["وَ", "فَ", "بِ", "لَ", "قَدْ ", "مِنْ ", "في "]
        pref = rng.choice(prefixes)
        wi = rng.randint(0, len(words) - 1)
        new_words = list(words)
        new_words[wi] = pref + new_words[wi]
        return " ".join(new_words)

    if mode == "swap_word_len":
        # Replace a word with a random word having a distinctly different Arabic letter count
        wi = rng.randint(0, len(words) - 1)
        orig_len = sum(c in AR_SET for c in words[wi])
        for _ in range(30):
            cand = rng.choice(vocab_words)
            clen = sum(c in AR_SET for c in cand)
            if abs(clen - orig_len) >= 2:
                new_words = list(words)
                new_words[wi] = cand
                return " ".join(new_words)
        return None

    if mode == "flip_sukun_vowel":
        # Classic subtle prosodic break: add a fatha on a quiescent consonant or change a vowel to sukun
        # Try flipping 2 positions or 1 strong mid-word vowel/sukun
        chars = list(hemi)
        # Find vowelized consonants mid-line (not last word)
        cutoff = len(hemi) - len(words[-1]) - 1
        vowel_pos = [
            i for i in range(1, max(2, cutoff))
            if chars[i] in ("\u064e", "\u064f", "\u0650")
            and i > 0 and chars[i - 1] in AR_SET
            and chars[i - 1] not in ("ا", "و", "ي", "ى")
        ]
        if len(vowel_pos) < 2:
            return None
        # Change a short vowel to sukun (turns 1 -> 0, breaking rhythm!)
        p = rng.choice(vowel_pos)
        chars[p] = SUKUN
        return "".join(chars)

    return None


def main():
    rng = random.Random(42)
    poems = load_shawared()
    DATA.mkdir(parents=True, exist_ok=True)
    by_meter = defaultdict(list)
    for p in poems:
        by_meter[p["meter"]].append(p)

    dev_poems, test_poems = [], []
    for meter, plist in sorted(by_meter.items()):
        rng.shuffle(plist)
        if len(plist) == 1:
            # Split abyat 70/30 if only 1 poem exists for that rare meter
            p = plist[0]
            ab = list(p["abyat"])
            k = max(1, int(len(ab) * 0.7))
            dev_poems.append({**p, "abyat": ab[:k]})
            test_poems.append({**p, "abyat": ab[k:]})
        else:
            n_test = max(1, round(len(plist) * 0.30))
            test_poems.extend(plist[:n_test])
            dev_poems.extend(plist[n_test:])

    # Save dev & test poem splits
    (DATA / "dev_poems.json").write_text(json.dumps(dev_poems, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "test_poems.json").write_text(json.dumps(test_poems, ensure_ascii=False, indent=1), encoding="utf-8")

    # Build vocab from dev_poems for realistic word swaps/insertions
    vocab = []
    for p in dev_poems:
        for b in p["abyat"]:
            for w in (b["sadr"] + " " + b["ajuz"]).split():
                if 2 <= sum(c in AR_SET for c in w) <= 6:
                    vocab.append(w)
    vocab = list(dict.fromkeys(vocab))

    # Build stratified held-out test set of hemistichs + broken perturbations
    # Cap per meter at 250 hemistichs for fast balanced evaluation, keeping ALL rare meters
    test_hemis_by_meter = defaultdict(list)
    for p in test_poems:
        for b in p["abyat"]:
            test_hemis_by_meter[p["meter"]].append({
                "poem_id": p["id"],
                "meter": p["meter"],
                "meter_ar": p["meter_ar"],
                "side": "sadr",
                "text": b["sadr"],
                "full_sukun_text": make_full_sukun_variant(b["sadr"]),
            })
            test_hemis_by_meter[p["meter"]].append({
                "poem_id": p["id"],
                "meter": p["meter"],
                "meter_ar": p["meter_ar"],
                "side": "ajuz",
                "text": b["ajuz"],
                "full_sukun_text": make_full_sukun_variant(b["ajuz"]),
            })

    test_valid = []
    for meter, items in sorted(test_hemis_by_meter.items()):
        rng.shuffle(items)
        test_valid.extend(items[:250])

    # Generate balanced broken hemistichs across the 6 error modes
    modes = ["drop_word", "insert_word", "drop_syllable", "add_syllable", "swap_word_len", "flip_sukun_vowel"]
    test_broken = []
    for idx, item in enumerate(test_valid):
        mode = modes[idx % len(modes)]
        corrupted = corrupt_hemistich(item["text"], rng, vocab, mode)
        if corrupted and corrupted != item["text"]:
            test_broken.append({
                "poem_id": item["poem_id"],
                "orig_meter": item["meter"],
                "orig_meter_ar": item["meter_ar"],
                "error_type": mode,
                "orig_text": item["text"],
                "text": corrupted,
            })

    (DATA / "test_valid_hemis.json").write_text(json.dumps(test_valid, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "test_broken_hemis.json").write_text(json.dumps(test_broken, ensure_ascii=False, indent=1), encoding="utf-8")

    # Print summary
    dev_ab = sum(len(p["abyat"]) for p in dev_poems)
    test_ab = sum(len(p["abyat"]) for p in test_poems)
    print(f"Dev:  {len(dev_poems)} poems, {dev_ab:,} abyat ({dev_ab*2:,} hemistichs)")
    print(f"Test: {len(test_poems)} poems, {test_ab:,} abyat ({test_ab*2:,} hemistichs)")
    print(f"Stratified Test Hemistichs: {len(test_valid):,} valid + {len(test_broken):,} broken")
    print("Valid per meter:", Counter(x["meter"] for x in test_valid))
    print("Broken per mode:", Counter(x["error_type"] for x in test_broken))


if __name__ == "__main__":
    main()
