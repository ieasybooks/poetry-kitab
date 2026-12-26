#!/usr/bin/env python3
"""OpenType-compilable Arabic Prosody (علم العروض) + 16-Meter Al-Khalil DFA Engine (v2).

Features:
  - Strictly local finite-state Arabic prosodic transcription (الكتابة العروضية -> {0,1})
    handling BOTH full-sukun typing AND Al-Diwan omitted-sukun/pre-madd typing.
  - All 16 classical Arabic meters (البحور الستة عشر) split into canonical sub-forms
    (tam vs majzu) with explicit handling of the 4 legitimate Al-Khalil overlap sets
    (kamil/rajaz, wafir/hazaj, rajaz/sari) so BOTH standalone hemistichs AND full two-hemistich
    verses (صدر + عجز) resolve with maximum accuracy.
  - Hopcroft-minimized multi-class DFA ready for 1:1 compilation into OpenType GSUB.
"""
from __future__ import annotations

import itertools
import json
import random
from collections import Counter, defaultdict, deque
from pathlib import Path

ARABIC_LETTERS = "ابتثجحخدذرزسشصضطظعغفقكلمنهوىيءآأؤإئة"
AR_SET = set(ARABIC_LETTERS)
SUN_LETTERS = set("تثدذرزسشصضطظلن")
MOON_LETTERS = AR_SET - SUN_LETTERS

VOWELS = {"\u064e", "\u064f", "\u0650"}  # fatha, damma, kasra
TANWEEN = {"\u064b", "\u064c", "\u064d"}  # fathatan, dammatan, kasratan
SHADDA = "\u0651"
SUKUN = "\u0652"
DAGGER_ALIF = "\u0670"
ALL_DIACS = VOWELS | TANWEEN | {SHADDA, SUKUN, DAGGER_ALIF}
TATWEEL = "\u0640"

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

# Sub-meter priority for single-hemistich display when a bit-string matches >1 sub-meter.
# Each sub-meter name is "<meter>" or "<meter>_tam" / "<meter>_majzu".
SUBMETER_PRIORITY = [
    "tawil",
    "tawil_sahih",
    "tawil_maqsur",
    "basit_tam",
    "basit_majzu",
    "rajaz_tam",
    "sari",
    "kamil_tam",
    "rajaz_majzu",
    "kamil_majzu",
    "hazaj",
    "wafir_tam",
    "wafir_majzu",
    "khafif_tam",
    "khafif_majzu",
    "ramal_tam",
    "ramal_majzu",
    "mutaqarib_tam",
    "mutaqarib_majzu",
    "munsarih",
    "madid",
    "mutadarik_tam",
    "mutadarik_majzu",
    "mujtath",
    "muqtadab",
    "muqtadab_mash",
    "mudari",
]


# Endings an ajuz may take besides the sadr's own. The sadr of al-Tawil ends in مفاعلن, and the ajuz may
# then end in مفاعيلن. A sadr ending in مفاعيلن needs an ajuz that ends the same way (التصريع).
# مفاعيلْ is also what مفاعيلن looks like when its last vowel is not typed, so it is never flagged.
AJUZ_ALSO_ALLOWS = {
    "tawil": {"tawil_sahih", "tawil_maqsur"},
    "tawil_sahih": {"tawil_maqsur"},
    "tawil_maqsur": {"tawil", "tawil_sahih"},
}


def common_submeters(sadr: frozenset[str], ajuz: frozenset[str]) -> frozenset[str]:
    """Sub-meters of the ajuz that can follow this sadr."""
    allowed = set(sadr)
    for sub in sadr:
        allowed |= AJUZ_ALSO_ALLOWS.get(sub, set())
    return frozenset(allowed & ajuz)


def base_meter(sub: str) -> str:
    for suffix in ("_tam", "_majzu", "_mash", "_sahih", "_maqsur"):
        if sub.endswith(suffix):
            return sub[: -len(suffix)]
    return sub


# ---------------------------------------------------------------------------
# 1. OpenType-Compilable Prosodic Transcriber (الكتابة العروضية -> {0, 1})
# ---------------------------------------------------------------------------
def tokenize_word(w: str) -> list[tuple[str, str]]:
    """Return [(letter, normalized_diac)] for Arabic letters in word `w`."""
    toks = []
    i, n = 0, len(w)
    while i < n:
        ch = w[i]
        if ch in AR_SET:
            j = i + 1
            ds = []
            while j < n and (w[j] in ALL_DIACS or w[j] == TATWEEL):
                if w[j] != TATWEEL:
                    ds.append(w[j])
                j += 1
            has_sh = SHADDA in ds
            has_dag = DAGGER_ALIF in ds
            others = [c for c in ds if c not in (SHADDA, DAGGER_ALIF)]
            v = others[-1] if others else ""
            if has_sh:
                d = SHADDA + (v if v != SUKUN else "")
            else:
                d = v
            if has_dag:
                d += DAGGER_ALIF
            toks.append((ch, d))
            i = j
        else:
            i += 1
    return toks


def is_wasl_word(toks: list[tuple[str, str]]) -> bool:
    """Does this word begin with hamzat wasl (الـ or bare initial ا + quiescent/shadda consonant)?"""
    if len(toks) < 2:
        return False
    ch0, d0 = toks[0]
    if ch0 != "ا":
        return False
    if toks[1][0] == "ل" and d0 in ("", "\u064e", "\u0650"):
        return True
    if d0 in ("", "\u0650", "\u064f", "\u064e") and len(toks) >= 3:
        ch1, d1 = toks[1]
        if ch1 in ("ا", "ى"):
            return False
        if d1 == SUKUN or SHADDA in d1:
            return True
        if d1 == "":
            ch2, d2 = toks[2]
            if ch2 in ("ا", "ى", "و", "ي") and d2 in ("", SUKUN, "\u064e", "\u064b"):
                return False
            return True
    return False


HIDDEN_ALIF_EXACT = {
    "هذا": {0: "add0"},
    "هذه": {0: "add0"},
    "هذان": {0: "add0"},
    "هذين": {0: "add0"},
    "هؤلاء": {0: "add0"},
    "هكذا": {0: "add0"},
    "ذلك": {0: "add0"},
    "ذلكم": {0: "add0"},
    "ذلكما": {0: "add0"},
    "ذلكن": {0: "add0"},
    "لكن": {0: "add0"},
    "لكني": {0: "add0"},
    "لكنك": {0: "add0"},
    "لكنه": {0: "add0"},
    "لكنها": {0: "add0"},
    "لكنهم": {0: "add0"},
    "لكننا": {0: "add0"},
    "لكنما": {0: "add0"},
    "إله": {1: "add0"},
    "إلهي": {1: "add0"},
    "إلهك": {1: "add0"},
    "إلهه": {1: "add0"},
    "إلهنا": {1: "add0"},
    "إلها": {1: "add0"},
    "إلهين": {1: "add0"},
    "الإله": {3: "add0"},
    "للإله": {3: "add0"},
    "الرحمن": {4: "add0"},
    "للرحمن": {4: "add0"},
    "رحمن": {2: "add0"},
    "السموات": {4: "add0"},
    "سموات": {2: "add0"},
    "طه": {0: "add0", 1: "add0"},
    "يس": {0: "add0"},
    "أولئك": {1: "silent", 2: "add0"},
    "أولاء": {1: "silent"},
    "أولو": {1: "silent"},
    "أولي": {1: "silent"},
    "أولات": {1: "silent"},
    "أولاتها": {1: "silent"},
    "مائة": {1: "silent"},
    "مائتان": {1: "silent"},
    "مائتين": {1: "silent"},
    "عمرو": {3: "silent"},
    "داود": {2: "add0"},
    "طاوس": {2: "add0"},
    "الله": {2: "add0"},
    "لله": {1: "add0"},
    "بالله": {3: "add0"},
    "والله": {3: "add0"},
    "فالله": {3: "add0"},
    "تالله": {3: "add0"},
}

SINGLE_PREFIXES = {"و", "ف", "ب", "ك", "ل"}

SINGLE_LAM_REL = {
    "الذي", "التي", "الذين", "اللاتي", "اللائي", "اللواتي",
    "والذي", "والتي", "والذين", "فالذي", "فالتي", "فالذين",
    "بالذي", "بالتي", "بالذين", "كالذي", "كالتي", "كالذين",
    "للذي", "للتي", "للذين",
}


def word_to_bits(
    toks: list[tuple[str, str]],
    is_first_word: bool,
    is_last_word: bool,
    next_is_wasl: bool,
) -> str:
    """Convert one tokenized Arabic word into prosodic bits {'0','1'}.
    Strictly local finite-state rules compilable 1:1 into OpenType GSUB!"""
    if not toks:
        return ""
    bare = "".join(ch for ch, _ in toks)
    n = len(toks)

    special_map: dict[int, str] = {}
    if bare in HIDDEN_ALIF_EXACT:
        special_map = HIDDEN_ALIF_EXACT[bare]
    elif n >= 4 and bare[0] in SINGLE_PREFIXES and bare[1:] in HIDDEN_ALIF_EXACT:
        special_map = {k + 1: v for k, v in HIDDEN_ALIF_EXACT[bare[1:]].items()}

    # Special case: الله / بالله / والله / فالله / تالله / لله / ولله / فلله
    if bare in ("الله", "بالله", "والله", "فالله", "تالله"):
        pref_bits = "" if bare == "الله" else "1"
        start_alif = "1" if (bare == "الله" and is_first_word) else ""
        end_d = toks[-1][1]
        if end_d in VOWELS:
            h_bits = "10" if is_last_word else "1"
        elif end_d in ("", SUKUN):
            h_bits = "0"
        else:
            h_bits = "1"
        return pref_bits + start_alif + "010" + h_bits
    if bare in ("لله", "ولله", "فلله"):
        pref_bits = "" if bare == "لله" else "1"
        end_d = toks[-1][1]
        h_bits = "10" if (end_d in VOWELS and is_last_word) else ("1" if end_d in VOWELS else "0")
        return pref_bits + "1010" + h_bits

    # Special case: وَهُوَ / فَهُوَ / لَهُوَ / وَهِيَ / فَهِيَ / لَهِيَ -> classical poetic وَهْوَ / وَهْيَ (101)
    if bare in ("وهو", "فهو", "لهو", "وهي", "فهي", "لهي"):
        if toks[2][1] in ("", SUKUN):
            return "100" if is_last_word else "101"
        return "1010" if is_last_word else "101"

    # Special case: أنا (pronoun "I") mid-line -> 11 (short alif in classical poetry)
    if bare in ("أنا", "وأنا", "فأنا") and not is_last_word:
        return ("1" if len(bare) == 4 else "") + "11"

    # Special case: الذي / التي / الذين / اللاتي ... (single written lam -> pronounced double lam)
    if bare in SINGLE_LAM_REL:
        if bare.startswith("لل"):
            prefix = "101"
            rest_start = 2
        elif bare[0] == "ا":
            prefix = "101" if is_first_word else "01"
            rest_start = 2
        else:
            prefix = "101"
            rest_start = 3
        rest = word_to_bits(toks[rest_start:], False, is_last_word, next_is_wasl)
        return prefix + rest

    bits: list[str] = []

    # Detect الـ position (with 0, 1, or 2 prefixes) or للـ
    al_idx = -1
    al_has_alif = False
    al_prefix_end = 0
    if n >= 3 and toks[0][0] == "ا" and toks[1][0] == "ل" and toks[0][1] in ("", "\u064e", "\u0650"):
        al_idx = 1
        al_has_alif = True
    elif (
        n >= 4
        and toks[0][0] in ("و", "ف", "ب", "ك", "أ")
        and toks[1][0] == "ا"
        and toks[2][0] == "ل"
        and toks[1][1] in ("", "\u064e", "\u0650")
    ):
        al_idx = 2
        al_has_alif = True
        al_prefix_end = 1
    elif (
        n >= 5
        and toks[0][0] in ("و", "ف")
        and toks[1][0] in ("ب", "ك")
        and toks[2][0] == "ا"
        and toks[3][0] == "ل"
        and toks[2][1] in ("", "\u064e", "\u0650")
    ):
        al_idx = 3
        al_has_alif = True
        al_prefix_end = 2
    elif n >= 3 and toks[0][0] == "ل" and toks[0][1] == "\u0650" and toks[1][0] == "ل" and toks[1][1] in ("", SUKUN):
        al_idx = 1
        al_has_alif = False
        al_prefix_end = 1
    elif (
        n >= 4
        and toks[0][0] in ("و", "ف")
        and toks[1][0] == "ل"
        and toks[1][1] == "\u0650"
        and toks[2][0] == "ل"
        and toks[2][1] in ("", SUKUN)
    ):
        al_idx = 2
        al_has_alif = False
        al_prefix_end = 2

    # Detect non-الـ hamzat wasl (bare initial ا at index 0, or after explicit-vowel و/ف/ل/ب/ك at index 1)
    wasl_alif_idx = -1
    if al_idx == -1:
        if n >= 3 and toks[0][0] == "ا" and is_wasl_word(toks):
            wasl_alif_idx = 0
        elif (
            n >= 4
            and toks[0][0] in ("و", "ف", "ل", "ب", "ك")
            and toks[0][1] in VOWELS
            and toks[1][0] == "ا"
            and is_wasl_word(toks[1:])
        ):
            wasl_alif_idx = 1

    def is_madd_at(j: int) -> bool:
        if j < 0 or j >= n:
            return False
        c, dj = toks[j]
        if c in ("ا", "ى"):
            if j == 0 or j == wasl_alif_idx or (al_has_alif and j == al_idx - 1):
                return False
            if c == "ا" and j == n - 1 and j > 0 and toks[j - 1][0] == "و":
                return False
            if dj == "\u064b":
                return False
            return dj in ("", SUKUN, "\u064e")
        if c in ("و", "ي"):
            if j == 0:
                return False
            if dj != "":
                return False
            if special_map.get(j) == "silent":
                return False
            if j + 1 < n:
                nc, nd = toks[j + 1]
                if c == "و" and nc == "ا" and j + 1 == n - 1 and nd == "":
                    return True
                if nc in ("ا", "ى") and nd in ("", SUKUN, "\u064e", "\u064b"):
                    return False
                if nc in ("و", "ي") and nd == "":
                    if not (
                        j + 2 < n
                        and toks[j + 2][0] in ("ا", "ى")
                        and toks[j + 2][1] in ("", SUKUN, "\u064e", "\u064b")
                    ):
                        return False
            return True
        return False

    for i, (ch, d) in enumerate(toks):
        has_dagger = DAGGER_ALIF in d
        d_clean = d.replace(DAGGER_ALIF, "")

        if special_map.get(i) == "silent":
            continue

        if i < al_prefix_end:
            bits.append("1")
            continue

        if al_has_alif and i == al_idx - 1:
            if i == 0 and is_first_word:
                bits.append("1")
            continue

        if i == al_idx:
            bits.append("0")
            continue

        if i == wasl_alif_idx:
            if i == 0 and is_first_word:
                bits.append("1")
            continue

        # Plural silent alif after و at word end
        if ch == "ا" and i == n - 1 and i > 0 and toks[i - 1][0] == "و" and d_clean == "":
            continue

        # Trailing alif/maqsura after fathatan on previous letter
        if ch in ("ا", "ى") and i == n - 1 and i > 0 and "\u064b" in toks[i - 1][1] and d_clean == "":
            continue

        # Al-Diwan fathatan written ON trailing alif or alif maqsura (داراً, حِمىً, فَتىً)
        if ch in ("ا", "ى") and d_clean == "\u064b" and i == n - 1 and i > 0:
            bits.append("1" if next_is_wasl else "0")
            continue

        # التقاء الساكنين: word-final madd letter before next word starting with hamzat wasl
        if next_is_wasl:
            if i == n - 1 and is_madd_at(i):
                continue
            if i == n - 2 and ch == "و" and toks[n - 1] == ("ا", "") and is_madd_at(i):
                continue

        # Alif madda آ -> 10
        if ch == "آ":
            bits.append("10")
            continue

        after_sun_al = (al_idx != -1 and i == al_idx + 1 and ch in SUN_LETTERS)

        # Madd alif carrying stray fatha (وَلاَ, أَلاَ) -> '0'
        if ch in ("ا", "ى") and d_clean == "\u064e" and is_madd_at(i):
            bits.append("0")
            continue

        is_final_before_wasl = next_is_wasl and (
            i == n - 1
            or (i == n - 2 and toks[n - 1][0] in ("ا", "ى") and toks[n - 1][1] == "" and "\u064b" in d_clean)
        )

        has_hidden_alif = has_dagger or (special_map.get(i) == "add0")

        emitted = ""
        if SHADDA in d_clean:
            rest = d_clean.replace(SHADDA, "")
            prefix_sh = "" if after_sun_al else "0"
            if rest in TANWEEN:
                emitted = prefix_sh + ("11" if is_final_before_wasl else "10")
            elif rest in VOWELS:
                emitted = prefix_sh + "1"
            else:
                emitted = prefix_sh + "1"
        elif d_clean in TANWEEN:
            emitted = "11" if is_final_before_wasl else "10"
        elif d_clean in VOWELS:
            emitted = "1"
        elif d_clean == SUKUN:
            emitted = "1" if is_final_before_wasl else "0"
        else:
            # Bare letter (no explicit diacritic)
            if has_hidden_alif:
                emitted = "1"
            elif is_madd_at(i):
                emitted = "0"
            elif i + 1 < n and is_madd_at(i + 1):
                emitted = "1"
            elif i + 1 == n - 1 and toks[i + 1][0] in ("ا", "ى") and toks[i + 1][1] == "\u064b":
                emitted = "1"
            elif i + 1 < n and SHADDA in toks[i + 1][1]:
                # Bare consonant immediately before a shadda letter (بَنيَّ, عَلِيٌّ) CANNOT be sakin!
                emitted = "1"
            elif i > 0 and i < n - 1 and is_madd_at(i - 1):
                # Bare non-final consonant immediately after a madd letter (لَياليَ, رَواسيَ) CANNOT be sakin!
                emitted = "1"
            elif is_final_before_wasl and ch not in ("ا", "ى"):
                emitted = "1"
            elif after_sun_al:
                emitted = "0"
            else:
                emitted = "0"

        if has_hidden_alif:
            if not (next_is_wasl and i == n - 1):
                emitted += "0"

        bits.append(emitted)

    res = "".join(bits)

    # Pronominal ha saturation (إشباع هاء الضمير): word-final هُ/هِ preceded by mutaharrik ('1')
    if (
        not is_last_word
        and not next_is_wasl
        and n >= 2
        and toks[-1][0] == "ه"
        and toks[-1][1] in ("\u064f", "\u0650")
        and len(res) >= 2
        and res[-1] == "1"
        and res[-2] == "1"
    ):
        res += "0"

    # Plural mim saturation (إشباع ميم الجمع): word-final ـهُمُ/ـكُمُ/ـتُمُ before non-wasl
    if (
        not is_last_word
        and not next_is_wasl
        and n >= 2
        and toks[-1][0] == "م"
        and toks[-1][1] == "\u064f"
        and toks[-2][0] in ("ه", "ك", "ت")
        and res.endswith("1")
    ):
        res += "0"

    # Hemistich-final vowel saturation (الإشباع في آخر الشطر)
    if is_last_word and res.endswith("1"):
        res += "0"

    return res


def hemistich_to_bits(text: str) -> str:
    raw_words = text.split()
    word_toks = [tokenize_word(w) for w in raw_words]
    word_toks = [t for t in word_toks if t]
    if not word_toks:
        return ""
    out = []
    m = len(word_toks)
    for idx, toks in enumerate(word_toks):
        next_wasl = is_wasl_word(word_toks[idx + 1]) if idx + 1 < m else False
        out.append(word_to_bits(toks, idx == 0, idx == m - 1, next_wasl))
    return "".join(out)


def hemistich_to_bits_with_end_ha(text: str) -> tuple[str, bool]:
    """Return (bits, ends_with_vocalized_ha_wasl).
    When the hemistich ends in a vocalized pronominal هُ/هِ (word len >= 2), classical Arabic
    allows EITHER saturated '10' (إشباع) OR pausal '0' (هاء الوصل الساكنة, e.g. واغِلُهُ -> واغِلُهْ).
    In OpenType GSUB, this is compiled as a single alternate end token `he_ha`!"""
    raw_words = text.split()
    word_toks = [tokenize_word(w) for w in raw_words]
    word_toks = [t for t in word_toks if t]
    if not word_toks:
        return "", False
    out = []
    m = len(word_toks)
    for idx, toks in enumerate(word_toks):
        next_wasl = is_wasl_word(word_toks[idx + 1]) if idx + 1 < m else False
        out.append(word_to_bits(toks, idx == 0, idx == m - 1, next_wasl))
    bits = "".join(out)
    last_w = word_toks[-1]
    end_ha = (
        len(last_w) >= 2
        and last_w[-1][0] == "ه"
        and last_w[-1][1] in ("\u064f", "\u0650")
        and bits.endswith("10")
    )
    return bits, end_ha


# ---------------------------------------------------------------------------
# 2. The 16 Classical Arabic Meters split into Canonical Sub-Forms (tam/majzu)
# ---------------------------------------------------------------------------
def expand_patterns(feet_choices: list[list[str]]) -> set[str]:
    return {"".join(combo) for combo in itertools.product(*feet_choices)}


def build_submeter_languages() -> dict[str, set[str]]:
    """Build canonical exact hemistich bit-string sets per (meter, form)."""
    M: dict[str, set[str]] = defaultdict(set)

    FAULUN_HASHW = ["11010", "1101"]
    MAFAILUN_TAWIL = ["1101010", "110110", "110101"]  # سالم + مقبوض + مكفوف (الكف في الطويل)
    MAFAILUN_HAZAJ = ["1101010", "110101"]

    FAILUN_HASHW = ["10110", "1110"]
    FAILUN_MUTADARIK = ["10110", "1110", "1010"]

    MUSTAF_HASHW = ["1010110", "110110", "101110"]
    MUSTAF_RAJAZ = ["1010110", "110110", "101110", "11110"]  # سالم + مخبون + مطوي + مخبول (الخبل في الرجز)
    MUSTAF_KHAFIF = ["1010110", "110110"]

    FAILATUN_HASHW = ["1011010", "111010"]

    MUFAALATUN_HASHW = ["1101110", "1101010"]
    MUTAFAILUN_HASHW = ["1110110", "1010110"]
    MAFULATU_HASHW = ["1010101", "101101", "110101"]

    # 1. الطويل
    TAWIL_HASHW = [FAULUN_HASHW, MAFAILUN_TAWIL, FAULUN_HASHW]
    M["tawil"] = expand_patterns(TAWIL_HASHW + [["110110", "11010"]])
    M["tawil_sahih"] = expand_patterns(TAWIL_HASHW + [["1101010"]])  # ends in مفاعيلن
    M["tawil_maqsur"] = expand_patterns(TAWIL_HASHW + [["110100"]])  # ends in مفاعيلْ

    # 2. المديد
    M["madid"] = expand_patterns([
        FAILATUN_HASHW,
        FAILUN_HASHW,
        ["1011010", "111010", "10110", "1110", "1010", "101100"],
    ])

    # 3. البسيط (تام vs مجزوء/مخلع)
    M["basit_tam"] = expand_patterns([
        MUSTAF_HASHW,
        FAILUN_HASHW,
        MUSTAF_HASHW,
        ["1110", "1010", "10110"],
    ])
    M["basit_majzu"] = expand_patterns([
        MUSTAF_HASHW,
        FAILUN_HASHW,
        ["1010110", "110110", "101010", "11010", "10101100"],
    ])

    # 4. الوافر (تام vs مجزوء)
    M["wafir_tam"] = expand_patterns([
        MUFAALATUN_HASHW,
        MUFAALATUN_HASHW,
        ["11010"],
    ])
    M["wafir_majzu"] = expand_patterns([
        MUFAALATUN_HASHW,
        ["1101110", "1101010"],
    ])

    # 5. الكامل (تام vs مجزوء)
    M["kamil_tam"] = expand_patterns([
        MUTAFAILUN_HASHW,
        MUTAFAILUN_HASHW,
        ["1110110", "1010110", "111010", "101010", "1110", "1010"],
    ])
    M["kamil_majzu"] = expand_patterns([
        MUTAFAILUN_HASHW,
        ["1110110", "1010110", "111011010", "101011010", "11101100", "10101100", "111010", "101010"],
    ])

    # 6. الهزج
    M["hazaj"] = expand_patterns([
        MAFAILUN_HAZAJ,
        ["1101010", "11010", "110100"],
    ])

    # 7. الرجز (تام vs مجزوء)
    M["rajaz_tam"] = expand_patterns([
        MUSTAF_RAJAZ,
        MUSTAF_RAJAZ,
        ["1010110", "110110", "101110", "101010", "11010"],
    ])
    M["rajaz_majzu"] = expand_patterns([
        MUSTAF_HASHW,
        ["1010110", "110110", "101110", "101010", "11010"],
    ])

    # 8. الرمل (تام vs مجزوء)
    M["ramal_tam"] = expand_patterns([
        FAILATUN_HASHW,
        FAILATUN_HASHW,
        ["1011010", "111010", "10110", "1110", "101100", "11100"],
    ])
    M["ramal_majzu"] = expand_patterns([
        FAILATUN_HASHW,
        ["1011010", "111010", "10110100", "1110100", "10110", "1110", "101100"],
    ])

    # 9. السريع
    M["sari"] = expand_patterns([
        MUSTAF_HASHW,
        MUSTAF_HASHW,
        ["10110", "101100", "1110", "1010", "101010", "1010100"],
    ])

    # 10. المنسرح
    M["munsarih"] = expand_patterns([
        MUSTAF_HASHW,
        MAFULATU_HASHW,
        ["101110", "101010", "1010110", "110110"],
    ])

    # 11. الخفيف (تام vs مجزوء)
    M["khafif_tam"] = expand_patterns([
        FAILATUN_HASHW,
        MUSTAF_KHAFIF,
        ["1011010", "111010", "101010", "10110", "1110", "101100"],
    ])
    M["khafif_majzu"] = expand_patterns([
        FAILATUN_HASHW,
        ["1010110", "110110", "11010", "101010"],
    ])

    # 12. المضارع
    M["mudari"] = expand_patterns([
        ["1101010", "110110", "110101"],
        ["1011010", "101101"],
    ])

    # 13. المقتضب
    M["muqtadab"] = expand_patterns([
        MAFULATU_HASHW,
        ["101110", "1010110", "110110"],
    ])
    M["muqtadab_mash"] = {"10110110", "11010110", "110110110"}

    # 14. المجتث
    M["mujtath"] = expand_patterns([
        MUSTAF_KHAFIF,
        ["1011010", "111010", "101010", "10110"],
    ])

    # 15. المتقارب (تام vs مجزوء)
    M["mutaqarib_tam"] = expand_patterns([
        FAULUN_HASHW,
        FAULUN_HASHW,
        FAULUN_HASHW,
        ["11010", "1100", "110", "10"],
    ])
    M["mutaqarib_majzu"] = expand_patterns([
        FAULUN_HASHW,
        FAULUN_HASHW,
        ["110", "10", "11010"],
    ])

    # 16. المتدارك / الخبب (تام vs مجزوء)
    M["mutadarik_tam"] = expand_patterns([
        FAILUN_MUTADARIK,
        FAILUN_MUTADARIK,
        FAILUN_MUTADARIK,
        ["10110", "1110", "1010"],
    ])
    M["mutadarik_majzu"] = expand_patterns([
        FAILUN_MUTADARIK,
        FAILUN_MUTADARIK,
        ["10110", "1110", "1010", "1011010", "111010", "101100"],
    ])

    return M


# ---------------------------------------------------------------------------
# 3. Exact Multi-Label Hopcroft DFA (Preserves EXACT overlap subsets!)
# ---------------------------------------------------------------------------
class ExactMultiMeterDFA:
    """DFA whose accept label is the EXACT frozenset of matching sub-meters!
    Because there are only ~35 distinct non-empty accept subsets across all 619 patterns,
    preserving the exact subset adds almost ZERO states while allowing 100% exact
    intersection for full two-hemistich verses (صدر + عجز) inside OpenType GSUB!"""

    def __init__(
        self,
        transitions: list[tuple[int, int]],
        accept_sets: list[frozenset[str]],
        dead_state: int,
    ):
        self.transitions = transitions
        self.accept_sets = accept_sets
        self.dead_state = dead_state
        # Map each non-empty accept subset to a compact integer ID (1..K) + display meter!
        unique_sets = sorted(
            {s for s in accept_sets if s},
            key=lambda s: (len(s), sorted(s)),
        )
        self.subset_list = unique_sets
        self.subset_to_id = {s: i + 1 for i, s in enumerate(unique_sets)}

    def best_single_meter(self, subs: frozenset[str]) -> str | None:
        if not subs:
            return None
        for sm in SUBMETER_PRIORITY:
            if sm in subs:
                return base_meter(sm)
        return base_meter(next(iter(subs)))

    def run_bits(self, bits: str) -> tuple[frozenset[str], bool, int]:
        s = 0
        for idx, b in enumerate(bits):
            s = self.transitions[s][0 if b == "0" else 1]
            if s == self.dead_state:
                return frozenset(), True, idx
        return self.accept_sets[s], False, -1

    def check_hemistich(self, text: str) -> tuple[str | None, frozenset[str], bool, int]:
        bits, end_ha = hemistich_to_bits_with_end_ha(text)
        subs, is_dead, dpos = self.run_bits(bits)
        if not subs and end_ha:
            subs2, is_dead2, dpos2 = self.run_bits(bits[:-2] + "0")
            if subs2:
                return self.best_single_meter(subs2), subs2, False, -1
        return self.best_single_meter(subs), subs, is_dead, dpos

    def check_bayt(self, sadr: str, ajuz: str) -> tuple[bool, str | None, str | None]:
        """Check a full verse (sadr + ajuz) using EXACT subset intersection!
        Returns: (is_sound, resolved_meter_or_None, broken_side_or_None ['sadr'|'ajuz'|'both'|'mismatch'])."""
        _, subs_s, _, _ = self.check_hemistich(sadr)
        _, subs_a, _, _ = self.check_hemistich(ajuz)
        if not subs_s and not subs_a:
            return False, None, "both"
        if not subs_s:
            return False, self.best_single_meter(subs_a), "sadr"
        if not subs_a:
            return False, self.best_single_meter(subs_s), "ajuz"
        common = common_submeters(subs_s, subs_a)
        if common:
            return True, self.best_single_meter(common), None
        if self.best_single_meter(subs_s) == self.best_single_meter(subs_a) == "tawil":
            return False, "tawil", "sadr"
        # Both individually match some meter, but NOT the same (meter, form)! E.g., kamil_tam vs kamil_majzu!
        return False, None, "mismatch"


def build_exact_dfa(submeter_langs: dict[str, set[str]]) -> ExactMultiMeterDFA:
    str_to_subs: dict[str, set[str]] = defaultdict(set)
    for sm, ss in submeter_langs.items():
        for s in ss:
            str_to_subs[s].add(sm)

    trie_trans: list[list[int]] = [[-1, -1]]
    trie_acc: list[frozenset[str]] = [frozenset()]
    for bits, subs in str_to_subs.items():
        cur = 0
        for ch in bits:
            bi = 0 if ch == "0" else 1
            nxt = trie_trans[cur][bi]
            if nxt == -1:
                nxt = len(trie_trans)
                trie_trans[cur][bi] = nxt
                trie_trans.append([-1, -1])
                trie_acc.append(frozenset())
            cur = nxt
        trie_acc[cur] = frozenset(subs)

    dead = len(trie_trans)
    trie_trans.append([dead, dead])
    trie_acc.append(frozenset())
    for st in range(dead):
        if trie_trans[st][0] == -1:
            trie_trans[st][0] = dead
        if trie_trans[st][1] == -1:
            trie_trans[st][1] = dead

    # Moore/Hopcroft refinement preserving EXACT accept frozensets!
    lbl_to_cid: dict[frozenset[str], int] = {}
    state_cls = [0] * len(trie_trans)
    for st, lbl in enumerate(trie_acc):
        if lbl not in lbl_to_cid:
            lbl_to_cid[lbl] = len(lbl_to_cid)
        state_cls[st] = lbl_to_cid[lbl]

    while True:
        sig_to_new: dict[tuple[int, int, int], int] = {}
        new_cls = [0] * len(trie_trans)
        for st in range(len(trie_trans)):
            sig = (state_cls[st], state_cls[trie_trans[st][0]], state_cls[trie_trans[st][1]])
            cid = sig_to_new.get(sig)
            if cid is None:
                cid = len(sig_to_new)
                sig_to_new[sig] = cid
            new_cls[st] = cid
        if len(sig_to_new) == len(set(state_cls)):
            break
        state_cls = new_cls

    old_rep = {}
    for st, c in enumerate(state_cls):
        if c not in old_rep:
            old_rep[c] = st

    start_c = state_cls[0]
    dead_c = state_cls[dead]
    c_to_id = {start_c: 0}
    order = [start_c]
    q = deque([start_c])
    while q:
        c = q.popleft()
        rep = old_rep[c]
        for bi in (0, 1):
            nc = state_cls[trie_trans[rep][bi]]
            if nc not in c_to_id:
                c_to_id[nc] = len(order)
                order.append(nc)
                q.append(nc)

    min_trans = []
    min_acc = []
    for c in order:
        rep = old_rep[c]
        min_trans.append((c_to_id[state_cls[trie_trans[rep][0]]], c_to_id[state_cls[trie_trans[rep][1]]]))
        min_acc.append(trie_acc[rep])

    return ExactMultiMeterDFA(min_trans, min_acc, c_to_id[dead_c])


def evaluate_dev():
    ROOT = Path("/home/alifadel/repositories/poetry-kitab")
    dev_poems = json.load(open(ROOT / "data/dev_poems.json", encoding="utf-8"))

    sub_langs = build_submeter_languages()
    dfa = build_exact_dfa(sub_langs)
    print(f"Exact Multi-Label Hopcroft DFA: {len(dfa.transitions):,} states, {len(dfa.subset_list)} unique accept subsets (dead={dfa.dead_state})")

    # 1. Single-hemistich & Full-bayt evaluation on dev!
    h_tot = h_acc = h_ex = 0
    b_tot = b_acc = b_ex = 0
    by_m_h = defaultdict(Counter)
    by_m_b = defaultdict(Counter)

    for p in dev_poems:
        gt = p["meter"]
        for b in p["abyat"]:
            for side in ("sadr", "ajuz"):
                m_pred, _, _, _ = dfa.check_hemistich(b[side])
                h_tot += 1
                by_m_h[gt]["tot"] += 1
                if m_pred is not None:
                    h_acc += 1
                    by_m_h[gt]["acc"] += 1
                    if m_pred == gt:
                        h_ex += 1
                        by_m_h[gt]["ex"] += 1

            ok, m_bayt, _ = dfa.check_bayt(b["sadr"], b["ajuz"])
            b_tot += 1
            by_m_b[gt]["tot"] += 1
            if ok:
                b_acc += 1
                by_m_b[gt]["acc"] += 1
                if m_bayt == gt:
                    b_ex += 1
                    by_m_b[gt]["ex"] += 1

    print(f"\nDEV SINGLE HEMISTICHS ({h_tot:,}):")
    print(f"  Sound Accepted:    {h_acc:,}/{h_tot:,} ({100*h_acc/h_tot:.2f}%)")
    print(f"  Exact Meter Match: {h_ex:,}/{h_tot:,} ({100*h_ex/h_tot:.2f}%)")
    print(f"\nDEV FULL VERSES / ABYAT ({b_tot:,}, BOTH hemistichs + same meter/form):")
    print(f"  Sound Accepted:    {b_acc:,}/{b_tot:,} ({100*b_acc/b_tot:.2f}%)")
    print(f"  Exact Meter Match: {b_ex:,}/{b_tot:,} ({100*b_ex/b_tot:.2f}%)")
    print(f"  Meter Acc (given sound): {b_ex:,}/{b_acc:,} ({100*b_ex/b_acc:.2f}%)")

    print("\nPer-meter breakdown (Single Hemistich | Full Bayt exact meter given sound):")
    for m in sorted(by_m_h, key=lambda x: -by_m_h[x]["tot"]):
        ht, ha, he = by_m_h[m]["tot"], by_m_h[m]["acc"], by_m_h[m]["ex"]
        bt, ba, be = by_m_b[m]["tot"], by_m_b[m]["acc"], by_m_b[m]["ex"]
        print(
            f"  {m:11s} ({METER_EN_TO_AR[m]:8s}): hemi_sound={100*ha/ht:5.1f}% hemi_m={100*he/ht:5.1f}% | "
            f"bayt_sound={100*ba/bt:5.1f}% bayt_m={100*be/bt:5.1f}% (m|ok={100*be/max(ba,1):5.1f}%)"
        )

    # 2. Broken detection on dev (Single Hemistich vs Full Bayt!)
    from prepare_data import corrupt_hemistich
    rng = random.Random(123)
    vocab = []
    for p in dev_poems[:100]:
        for b in p["abyat"]:
            for w in (b["sadr"] + " " + b["ajuz"]).split():
                if 2 <= sum(c in AR_SET for c in w) <= 6:
                    vocab.append(w)

    modes = ["drop_word", "insert_word", "drop_syllable", "add_syllable", "swap_word_len", "flip_sukun_vowel"]
    sample = [(p["meter"], b["sadr"], b["ajuz"]) for p in dev_poems for b in p["abyat"][:5]]
    rng.shuffle(sample)

    bt_s = bc_s = bt_b = bc_b = 0
    per_mode_s = Counter()
    per_mode_b = Counter()
    per_mode_n = Counter()
    for idx, (gt, sadr, ajuz) in enumerate(sample[:3000]):
        mode = modes[idx % len(modes)]
        side = "sadr" if (idx % 2 == 0) else "ajuz"
        orig = sadr if side == "sadr" else ajuz
        cor = corrupt_hemistich(orig, rng, vocab, mode)
        if not cor or cor == orig:
            continue
        per_mode_n[mode] += 1
        bt_s += 1
        bt_b += 1
        m_cor, _, _, _ = dfa.check_hemistich(cor)
        if m_cor is None:
            bc_s += 1
            per_mode_s[mode] += 1
        s2, a2 = (cor, ajuz) if side == "sadr" else (sadr, cor)
        ok_b, _, _ = dfa.check_bayt(s2, a2)
        if not ok_b:
            bc_b += 1
            per_mode_b[mode] += 1

    print(f"\nDEV BROKEN DETECTION ({bt_b:,} verses across 6 error modes):")
    print(f"  Single-Hemistich Caught: {bc_s:,}/{bt_s:,} ({100*bc_s/bt_s:.2f}%)")
    print(f"  Full-Bayt Caught:        {bc_b:,}/{bt_b:,} ({100*bc_b/bt_b:.2f}%)")
    for mode in modes:
        n_m = per_mode_n[mode]
        print(f"    {mode:18s}: single={100*per_mode_s[mode]/n_m:5.1f}% | bayt={100*per_mode_b[mode]/n_m:5.1f}%")
    print(f"  >>> DEV FULL-BAYT BALANCED (Sound={100*b_acc/b_tot:.2f}%, Broken={100*bc_b/bt_b:.2f}%): {50*(b_acc/b_tot + bc_b/bt_b):.2f}%")
    print(f"  >>> DEV DROP-WORD FULL-BAYT BALANCED: {50*(b_acc/b_tot + per_mode_b['drop_word']/per_mode_n['drop_word']):.2f}%")


if __name__ == "__main__":
    evaluate_dev()
