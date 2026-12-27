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

LONG_VOWEL_LETTERS = set("اوىيآ")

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
    "basit_tam",
    "basit_majzu",
    "rajaz_tam",
    "sari",
    "kamil_tam",
    "rajaz_majzu",
    "mujtath",  # before the short al-Kamil: the same beats come from a good zihaf here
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
    "muqtadab",
    "muqtadab_mash",
    "munsarih_manhuk",
    "mudari",
]


# A sub-meter is written "<form>:<ending>", e.g. "basit_tam:makhbun".
# For each form: the endings its arud may take, and the adrub each of them goes with (ميزان الذهب، الهاشمي).
# Besides these, both halves may always end the same way (التصريع), whatever the ending is.
AARID = {
    "tawil": {"maqbud": "maqbud sahih mahdhuf maqsur"},
    "madid": {"mahdhuf": "maqsur mahdhuf abtar", "makhbun": "makhbun abtar"},
    "basit_tam": {"makhbun": "makhbun maqtu"},
    "basit_majzu": {"sahih": "sahih mudhayyal maqtu", "maqtu": "maqtu sahih"},
    "kamil_tam": {"sahih": "sahih maqtu mudmar", "ahadhdh": "ahadhdh mudmar"},
    "kamil_majzu": {"sahih": "sahih muraffal mudhayyal maqtu"},
    "hazaj": {"sahih": "sahih mahdhuf maqsur"},
    "rajaz_tam": {"sahih": "sahih maqtu"},
    "rajaz_majzu": {"sahih": "sahih maqtu", "maqtu": "sahih"},  # maqtu/sahih: al-musammat (مثلث قطرب)
    "ramal_tam": {"mahdhuf": "sahih maqsur mahdhuf", "sahih": "mahdhuf", "maqsur": "mahdhuf"},  # last two: al-muwashshah
    "ramal_majzu": {"sahih": "sahih musabbagh mahdhuf maqsur"},
    "sari": {"makshuf": "makshuf mawquf aslam", "makhbul": "makhbul aslam"},
    "munsarih": {"sahih": "matwi maqtu", "matwi": "matwi maqtu"},
    "khafif_tam": {"sahih": "sahih mushaath mahdhuf maqsur", "mushaath": "sahih"},
    "khafif_majzu": {"sahih": "sahih maqtu"},
    "mutaqarib_tam": {"sahih": "sahih abtar"},
    "mutaqarib_majzu": {"mahdhuf": "mahdhuf abtar"},
    "mutadarik_majzu": {"sahih": "sahih muraffal mudhayyal"},
}
NO_TASRI = {"munsarih:sahih"}  # the darb of al-Munsarih is never مستفعلن


def form_of(sub: str) -> str:
    return sub.partition(":")[0]


def common_submeters(sadr: frozenset[str], ajuz: frozenset[str]) -> frozenset[str]:
    """Sub-meters of the ajuz that can follow this sadr."""
    allowed = set(sadr) - NO_TASRI
    for sub in sadr:
        form, _, arud = sub.partition(":")
        allowed |= {f"{form}:{darb}" for darb in AARID.get(form, {}).get(arud, "").split()}
    return frozenset(allowed & ajuz)


def clashing_half(sadr: frozenset[str], ajuz: frozenset[str]) -> tuple[str, str] | None:
    """(form, half at fault) for two halves of one form whose endings do not go together.
    The sadr is at fault when the form has no arud with its ending; otherwise the ajuz is."""
    shared = {form_of(sub) for sub in sadr} & {form_of(sub) for sub in ajuz}
    for form in SUBMETER_PRIORITY:
        if form in shared:
            is_arud = any(form_of(sub) == form and sub.partition(":")[2] in AARID.get(form, {}) for sub in sadr)
            return form, "ajuz" if is_arud and form != "tawil" else "sadr"
    return None


def base_meter(sub: str) -> str:
    form = form_of(sub)
    for suffix in ("_tam", "_majzu", "_mash", "_manhuk"):
        if form.endswith(suffix):
            return form[: -len(suffix)]
    return form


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


def is_sakin_start(toks: list[tuple[str, str]], i: int) -> bool:
    """Is letter `i` sakin, with more of the word after it? An ا right before it is hamzat wasl, never a long ا."""
    if i + 1 >= len(toks) or toks[i][0] in ("ا", "ى"):
        return False
    d = toks[i][1]
    if d == SUKUN or SHADDA in d:
        return True
    if d == "":
        ch2, d2 = toks[i + 1]
        if ch2 in ("ا", "ى"):
            return d2 not in ("", SUKUN, "\u064e", "\u064b")
        return not (ch2 in ("و", "ي") and d2 == "")
    return False


def is_wasl_word(toks: list[tuple[str, str]]) -> bool:
    """Does this word begin with hamzat wasl (الـ or bare initial ا + quiescent/shadda consonant)?"""
    if len(toks) < 2:
        return False
    ch0, d0 = toks[0]
    if ch0 != "ا":
        return False
    if toks[1][0] == "ل" and d0 in ("", "\u064e", "\u0650"):
        return True
    return d0 in ("", "\u0650", "\u064f", "\u064e") and is_sakin_start(toks, 1)


def is_bin_between_names(toks: list[tuple[str, str]]) -> bool:
    """بنُ or بنةُ between two names (الفَتحُ بنُ خاقانَ): its hamzat wasl is dropped in writing too, so its ب is sakin."""
    return (
        "".join(ch for ch, _ in toks) in ("بن", "بنة")
        and toks[0][1] in ("", SUKUN)
        and toks[1][1] in VOWELS
    )


def starts_with_sakin(toks: list[tuple[str, str]]) -> bool:
    """After another word, is the first letter pronounced a sakin?"""
    return is_wasl_word(toks) or is_bin_between_names(toks)


# Letters that are pronounced but not written ("add0"), or written but not pronounced ("silent").
# Each word is listed once: `split_special_prefix` accepts the prefixes.
HIDDEN_ALIF_EXACT = {
    "هذا": {0: "add0"},
    "هذه": {0: "add0"},
    "هذان": {0: "add0"},
    "هذين": {0: "add0"},
    "هذي": {0: "add0"},
    "هؤلاء": {0: "add0"},
    "هؤلا": {0: "add0"},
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
    "لكنهما": {0: "add0"},
    "لكنهن": {0: "add0"},
    "لكنني": {0: "add0"},
    "لكنكم": {0: "add0"},
    "لكنكما": {0: "add0"},
    "لكنكن": {0: "add0"},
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
    "أولئكم": {1: "silent", 2: "add0"},
    "أولاء": {1: "silent"},
    "أولو": {1: "silent"},
    "أولي": {1: "silent"},
    "أولات": {1: "silent"},
    "أولاتها": {1: "silent"},
    "مائة": {1: "silent"},
    "مائتا": {1: "silent"},
    "مائتي": {1: "silent"},
    "مائتان": {1: "silent"},
    "مائتين": {1: "silent"},
    "عمرو": {3: "silent"},
    "داود": {2: "add0"},
    "طاوس": {2: "add0"},
    "ناوس": {2: "add0"},
    # Old spelling: an ا dropped from a well-known name (إسحق). Names that would look like another word (ملك) are left out.
    "إبرهيم": {2: "add0"},
    "إسمعيل": {2: "add0"},
    "إسحق": {2: "add0"},
    "إسرئيل": {2: "add0"},
    "هرون": {0: "add0"},
    "سليمن": {3: "add0"},
    "عثمن": {2: "add0"},
    "معوية": {1: "add0"},
    "غطفن": {2: "add0"},
    "سفين": {2: "add0"},
    "مرون": {2: "add0"},
    "خلد": {0: "add0"},
    "صلح": {0: "add0"},
    "الحرث": {2: "add0"},
    "القسم": {2: "add0"},
    # Old spelling: numbers and other words
    "ثلث": {1: "add0"},
    "ثلاثمائة": {5: "silent"},
    "ثلثمائة": {1: "add0", 4: "silent"},
    "أربعمائة": {5: "silent"},
    "خمسمائة": {4: "silent"},
    "ستمائة": {3: "silent"},
    "سبعمائة": {4: "silent"},
    "ثمانمائة": {5: "silent"},
    "تسعمائة": {4: "silent"},
    "يابن": {1: "silent"},
    "يابنة": {1: "silent"},
    "هأنت": {0: "add0"},
    "هأنتم": {0: "add0"},
    "هأنتما": {0: "add0"},
    "هأنذا": {0: "add0"},
    "رؤسهم": {1: "add0"},
    "رؤسنا": {1: "add0"},
    "رؤسكم": {1: "add0"},
    "رؤسها": {1: "add0"},
    "رؤسه": {1: "add0"},
}

# Old spellings that also come with الـ and للـ
_WITH_AL = {
    "ثلثة": 1, "ثلثون": 1, "ثلثين": 1, "ثمنية": 1, "ثمنون": 1, "ثمنين": 1, "ملئكة": 1,
    "رؤس": 1, "شؤن": 1, "مؤنة": 1, "مسؤل": 2, "مشؤم": 2,
}  # fmt: skip
_ONLY_WITH_AL = {"صلحات": 0, "صلحين": 0, "صلحون": 0, "ظلمين": 0, "ظلمون": 0, "كفرين": 0, "كفرون": 0, "خسرين": 0, "خسرون": 0}
for _word, _pos in _WITH_AL.items():
    HIDDEN_ALIF_EXACT[_word] = {_pos: "add0"}
for _word, _pos in (_WITH_AL | _ONLY_WITH_AL).items():
    for _al in ("ال", "لل"):
        HIDDEN_ALIF_EXACT[_al + _word] = {_pos + 2: "add0"}

# Words that never take a prefix here
NO_PREFIX_SPECIAL = {"يس", "طه"}


def split_special_prefix(bare: str) -> int:
    """Length of the prefix before a word of HIDDEN_ALIF_EXACT, or -1.
    A prefix is one of و ف أ, then one of ب ك ل, and either may be missing (كَذَلِكَ, وَكَذَلِكَ, أَهَذا)."""
    if bare in HIDDEN_ALIF_EXACT:
        return 0
    for k in (1, 2):
        base, pref = bare[k:], bare[:k]
        if base in HIDDEN_ALIF_EXACT and base not in NO_PREFIX_SPECIAL:
            if (k == 1 and pref in "وفأبكل") or (k == 2 and pref[0] in "وفأ" and pref[1] in "بكل"):
                return k
    return -1


def special_mark_limits(base: str) -> list[tuple[int, str]]:
    """(position, limit) pairs a special word's marks must respect, so another word with the same letters is left alone."""
    if base.startswith("لكن"):
        return [(0, "not kasra"), (1, "not damma")]  # لَكِنَّ, not لَكُنَّ or أَلِكني
    if base.startswith("أول"):
        return [(0, "not fatha")]  # أُولي, not أَولي
    al = 2 if base[:2] in ("ال", "لل") else 0
    word = base[al:]
    if base in ("هذي", "ثلث") or word == "مؤنة":
        return [(al, "fatha")]  # أَهَذي, not أَهذي (I rave); ثَلَث, not ثُلُث; مَؤُنة, not مُؤنة
    if word in ("ثلثين", "ثمنين"):
        return [(al + 2, "not fatha")]  # ثَلَثينَ, not ثُلُثَينِ; ثَمَنينَ, not ثَمَنَينِ
    if base in ("سفين", "مرون"):
        return [(2, "fatha")]  # سُفيَن, not سَفين
    if base in ("خلد", "صلح"):
        return [(0, "fatha"), (1, "kasra")]  # خَلِد, not خُلد; صَلِح, not أَصلِح
    if base.startswith("رؤس"):
        return [(0, "damma")]  # رُؤُس, not أَرؤُس
    if base in ("الحرث", "القسم") or word in _ONLY_WITH_AL:
        return [(al + 1, "kasra")]  # الحَرِث, not الحَرث
    return []


def marks_fit(base: str, toks: list[tuple[str, str]]) -> bool:
    mark = {"fatha": "\u064e", "damma": "\u064f", "kasra": "\u0650"}
    for pos, limit in special_mark_limits(base):
        name = limit.removeprefix("not ")
        if (mark[name] in toks[pos][1]) != (name == limit):
            return False
    return True


# لفظ الجلالة with a written ا, and its prefixes
ALLAH_PREFIXES = ("", "ب", "و", "ف", "ت", "ك", "وب", "فب", "أب", "وت", "فت", "وو", "فو", "وك", "فك")
ALLAH_WORDS = {p + w: len(p) for w in ("اللهم", "الله") for p in ALLAH_PREFIXES if not (w == "اللهم" and p)}

# الذي and its sisters are written with one ل but pronounced with two. اللاتي and اللواتي are written with both.
# Longest first, so that الذي does not hide الذين.
SINGLE_LAM_REL = tuple(
    sorted(
        [p + w for w in ("الذي", "التي", "الذين") for p in ("", "و", "ف", "ب", "ك", "أ", "وب", "وك", "فب", "فك")]
        + [p + w for w in ("للذي", "للتي", "للذين") for p in ("", "و", "ف")],
        key=lambda w: (-len(w), w),
    )
)


def is_ya_before_hamzah(toks: list[tuple[str, str]]) -> bool:
    """يا joined to a word that begins with a hamzah, without its ا: يَأَيُّها, يَإِسحَقُ (but not the verb يَأمُرُ)."""
    if len(toks) < 3 or toks[0] not in (("ي", ""), ("ي", "\u064e")):
        return False
    return toks[1][0] == "إ" or toks[1] in (("أ", "\u064e"), ("أ", "\u064f"))


def is_prefix_pair(toks: list[tuple[str, str]], after_waw: str) -> bool:
    """Are the first two letters both prefixes: وَبِـ, فَكَـ, or with their vowels typed أَفَـ, أَبِـ, لَبِـ, لَكَـ?"""
    (c0, d0), (c1, d1) = toks[:2]
    if c0 in "وف":
        return c1 in after_waw
    return d0 == "\u064e" and d1 in VOWELS and ((c0 == "أ" and c1 in "وفبك") or (c0 == "ل" and c1 in "بك"))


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
    pref_len = split_special_prefix(bare)
    if pref_len >= 0 and marks_fit(bare[pref_len:], toks[pref_len:]):
        special_map = {k + pref_len: v for k, v in HIDDEN_ALIF_EXACT[bare[pref_len:]].items()}
    elif is_ya_before_hamzah(toks):
        rest = HIDDEN_ALIF_EXACT.get(bare[1:], {}) if marks_fit(bare[1:], toks[1:]) else {}
        special_map = {0: "add0"} | {k + 1: v for k, v in rest.items()}

    # Special case: الله with its prefixes, اللهم, لله / ولله / فلله
    if bare in ALLAH_WORDS:
        k = ALLAH_WORDS[bare]
        start = "1" * k + ("1" if k == 0 and is_first_word else "") + "010"
        if bare.endswith("م"):
            return start + "1" + word_to_bits(toks[-1:], False, is_last_word, next_is_wasl)
        end_d = toks[-1][1]
        if end_d in ("", SUKUN):
            return start + "0"
        return start + ("10" if is_last_word else "1")
    if bare in ("لله", "ولله", "فلله"):
        pref_bits = "" if bare == "لله" else "1"
        end_d = toks[-1][1]
        h_bits = "10" if (end_d in VOWELS and is_last_word) else ("1" if end_d in VOWELS else "0")
        return pref_bits + "1010" + h_bits

    # Special case: وَهُوَ / فَهُوَ / لَهُوَ / وَهِيَ / فَهِيَ / لَهِيَ -> classical poetic وَهْوَ / وَهْيَ (101)
    # They never end in tanween, unlike لَهوٌ
    if bare in ("وهو", "فهو", "لهو", "وهي", "فهي", "لهي") and toks[2][1] in ("", SUKUN, *VOWELS):
        if toks[2][1] in ("", SUKUN):
            return "100" if is_last_word else "101"
        return "1010" if is_last_word else "101"

    # الـ cut off from its word at the end of a half (المدوّر: أَديمِ ال * أَرضِ): only its sakin ل is heard
    if bare == "ال" and not is_first_word and toks[0][1] in ("", "\u064e", "\u0650") and toks[1][1] in ("", SUKUN):
        return "0"

    # Special case: أنا (pronoun "I") mid-line -> 11 (short alif in classical poetry)
    # أَنّا (أنَّ + نا) has a shadda and is read in full
    if bare in ("أنا", "وأنا", "فأنا") and not is_last_word and SHADDA not in toks[-2][1]:
        return ("1" if len(bare) == 4 else "") + "11"

    # Special case: الذي / التي / الذين / اللاتي ... (single written lam -> pronounced double lam)
    if bare in SINGLE_LAM_REL:
        if "لل" in bare[:3]:
            rest_start = bare.index("لل") + 2
            prefix = "1" * (rest_start - 1) + "01"
        else:
            alif = bare.index("ا")
            rest_start = alif + 2
            prefix = "1" * alif + ("1" if alif == 0 and is_first_word else "") + "01"
        rest = word_to_bits(toks[rest_start:], False, is_last_word, next_is_wasl)
        return prefix + rest

    bits: list[str] = []

    # الـ after 0, 1 or 2 prefixes, or للـ. Its ل is sakin, so a ل with its own vowel belongs to the word (والِدٌ).
    # The one exception is الـ before hamzat wasl: the ل takes a kasra and both alifs are silent (وَالِاسمُ).
    al_idx = -1
    al_has_alif = False
    al_prefix_end = 0
    al_before_wasl = False
    for k in (0, 1, 2):
        if n < k + 3:
            break
        pref = bare[:k]
        if not (k == 0 or (k == 1 and pref in "وفبكأ") or (k == 2 and is_prefix_pair(toks, "بك"))):
            continue
        if bare[k : k + 2] != "ال" or toks[k][1] not in ("", "\u064e", "\u0650"):
            continue
        lam_d = toks[k + 1][1]
        rest = toks[k + 2 :]
        if SHADDA in lam_d:
            break
        if rest[0][0] == "ا" and is_sakin_start(rest, 1):
            al_before_wasl = True
        elif lam_d not in ("", SUKUN):
            break
        elif k == 0 and lam_d == "" and rest[0] == ("ا", ""):
            break  # الاخِرِ: the ل took the vowel of a dropped hamzah, and the ا after it is long
        elif k > 0 and lam_d == "" and SHADDA not in rest[0][1]:
            if len(rest) == 1 or rest[0] == ("ا", "") or rest == [("و", ""), ("ا", "")]:
                break  # بالي, والاكَ, كالوا: this ل comes before a long vowel, so it has a vowel of its own
            if k == 2 and pref[0] in "أل" and rest[0] in (("و", ""), ("ي", "")):
                break  # أَكاليلُ
        al_idx, al_has_alif, al_prefix_end = k + 1, True, k
        break
    if al_idx == -1:
        for k in (0, 1):
            if n < k + 3 or (k == 1 and bare[0] not in "وف"):
                continue
            if bare[k : k + 2] != "لل" or toks[k][1] not in ("\u0650", "\u064e"):
                continue
            rest = toks[k + 2 :]
            if SHADDA not in toks[k + 1][1] and rest[0][0] == "ا" and is_sakin_start(rest, 1):
                al_before_wasl = True
            elif toks[k + 1][1] not in ("", SUKUN):
                continue
            elif toks[k][1] == "\u064e" and toks[k + 1][1] == "" and rest[0] == ("ا", ""):
                continue  # لَلانَ: the second ل comes before a long ا
            al_idx, al_prefix_end = k + 1, k + 1
            break

    # Hamzat wasl without الـ: bare initial ا, or ا after one or two prefixes that carry their vowels
    wasl_alif_idx = -1
    if al_idx == -1:
        if n >= 3 and toks[0][0] == "ا" and is_wasl_word(toks):
            wasl_alif_idx = 0
        else:
            for k in (1, 2):
                if n < k + 3 or toks[k][0] != "ا" or any(d not in VOWELS for _, d in toks[:k]):
                    continue
                if (k == 1 and bare[0] in "وفلبك") or (k == 2 and is_prefix_pair(toks, "لبك")):
                    if toks[k][1] in ("", *VOWELS) and is_sakin_start(toks, k + 1):
                        wasl_alif_idx = k

    def is_silent_after_waw(j: int) -> bool:
        """The ا after the plural و (قالوا, رَمَوْا, رَمَوُا), unlike the long ا of the dual دَعَوَا."""
        return j > 0 and toks[j - 1][0] == "و" and toks[j - 1][1] in ("", SUKUN, "\u064f")

    def is_madd_at(j: int) -> bool:
        if j < 0 or j >= n:
            return False
        c, dj = toks[j]
        if c in ("ا", "ى"):
            if j == 0 or special_map.get(j) == "silent" or j == wasl_alif_idx or (al_has_alif and j == al_idx - 1) or (al_before_wasl and j == al_idx + 1):
                return False
            if c == "ا" and j == n - 1 and is_silent_after_waw(j):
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
            bits.append("1" if al_before_wasl else "0")
            continue

        if al_before_wasl and i == al_idx + 1:
            continue

        if i == wasl_alif_idx:
            if i == 0 and is_first_word:
                bits.append("1")
            continue

        # Plural silent alif after و at word end
        if ch == "ا" and i == n - 1 and d_clean == "" and is_silent_after_waw(i):
            continue

        # Trailing alif/maqsura after fathatan on previous letter
        if ch in ("ا", "ى") and i == n - 1 and i > 0 and "\u064b" in toks[i - 1][1] and d_clean == "":
            continue

        # Al-Diwan fathatan written ON trailing alif or alif maqsura (داراً, حِمىً, فَتىً)
        if ch in ("ا", "ى") and d_clean == "\u064b" and i == n - 1 and i > 0:
            bits.append("1" if next_is_wasl else "0")
            continue

        # التقاء الساكنين: word-final madd letter before next word starting with hamzat wasl
        # After a fatha or ا, و and ي are not long vowels: they take a vowel instead (لَوِ اِستَطَعنا, رَمَوُا القَومَ, عَصايَ الَّتي)
        if next_is_wasl:
            after_fatha = i > 0 and ("\u064e" in toks[i - 1][1] or toks[i - 1][0] == "ا")
            if ch in ("و", "ي") and after_fatha and d in ("", SUKUN):
                if i == n - 1 or (i == n - 2 and ch == "و" and toks[n - 1] == ("ا", "")):
                    bits.append("1")
                    continue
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
            elif i == 0 and n > 1 and (is_first_word or not is_bin_between_names(toks)):
                # No word starts with a sakin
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

    # Plural mim saturation (إشباع ميم الجمع): word-final ـهُمُ/ـهِمُ/ـكُمُ/ـتُمُ before non-wasl (not الحاكِمُ, حُكمُ)
    if (
        not is_last_word
        and not next_is_wasl
        and n >= 2
        and toks[-1][0] == "م"
        and toks[-1][1] == "\u064f"
        and (toks[-2] in (("ه", "\u064f"), ("ك", "\u064f"), ("ت", "\u064f"), ("ه", "\u0650")))
        and res.endswith("1")
    ):
        res += "0"

    # Hemistich-final vowel saturation (الإشباع في آخر الشطر)
    if is_last_word and res.endswith("1"):
        res += "0"

    return res


def is_vowelled(tok: tuple[str, str]) -> bool:
    return tok[1] in VOWELS and tok[0] not in ("ا", "ى")


def is_shadda(tok: tuple[str, str]) -> bool:
    return SHADDA in tok[1] and tok[1].replace(SHADDA, "") in ("", SUKUN, *VOWELS)


def last_waw_alif(toks: list[tuple[str, str]]) -> str:
    """What a last وا without marks may be. A half can end inside a word (المدوّر: الهَوا * نِ), so it is not always a plural.
      - "alif": a و with its own vowel, then a long ا. After a kasra, a sukun or ال it cannot be a plural (سِوا, الوا * جِدُ)
      - "plural or alif": after a fatha (دَعَوا, الهَوا * نِ)
      - "plural or cut": after an unmarked letter, which has a lost damma or is sakin (كَتَبوا, السَّلوا * نِ)
      - "plural": anything else (كانوا, قالُوا)"""
    if len(toks) < 3 or toks[-2:] != [("و", ""), ("ا", "")]:
        return ""
    before = toks[-3]
    if before[0] not in ("ا", "ى") and before[1] in ("\u0650", SUKUN):
        return "alif"
    if len(toks) == 4 and before == ("ل", "") and (toks[0] == ("ل", "\u0650") or (toks[0][0] == "ا" and toks[0][1] in ("", "\u064e", "\u0650"))):
        return "alif"
    after_al = (
        len(toks) >= 5
        and toks[-4] in (("ل", ""), ("ل", SUKUN))
        and (toks[-5] == ("ل", "\u0650") or (toks[-5][0] == "ا" and toks[-5][1] in ("", "\u064e", "\u0650")))
    )
    if (is_vowelled(before) and before[1] == "\u064e") or (is_shadda(before) and after_al):
        return "plural or alif"
    if len(toks) >= 4 and before[1] == "" and before[0] not in LONG_VOWEL_LETTERS and (is_vowelled(toks[-4]) or is_shadda(toks[-4])):
        return "plural or cut"
    return "plural"


def cut_after_wasl(toks: list[tuple[str, str]]) -> bool:
    """The first letters of a word cut at the end of a half, where only the last one is heard: الد * دَهرِ, اِس * تِرجاعُ.
    الل is left out: in الل * هِ its second ل has a long vowel."""
    if toks[-1][1] not in ("", SUKUN) or toks[0][0] != "ا":
        return False
    if len(toks) == 2:
        return toks[0][1] in ("", "\u064f", "\u0650") and toks[1][0] not in LONG_VOWEL_LETTERS | {"ل"}
    return len(toks) == 3 and toks[0][1] in ("", "\u064e", "\u0650") and toks[1] in (("ل", ""), ("ل", SUKUN)) and toks[2][0] in SUN_LETTERS - {"ل"}


def is_cut_prefixed_al(toks: list[tuple[str, str]]) -> bool:
    """وَال, فَال, كَال, بِال at the end of a half: the noun comes in the next one (بِال * أَنوارِ)."""
    prefix = toks[0] == ("ب", "\u0650") or (toks[0][0] in "وفك" and toks[0][1] == "\u064e")
    return len(toks) == 3 and prefix and toks[1] == ("ا", "") and toks[2] in (("ل", ""), ("ل", SUKUN))


def hemistich_to_bits(text: str) -> str:
    raw_words = text.split()
    word_toks = [tokenize_word(w) for w in raw_words]
    word_toks = [t for t in word_toks if t]
    if not word_toks:
        return ""
    for toks in word_toks:
        if last_waw_alif(toks) == "alif":
            toks[-2] = ("و", "\u064e")
    out = []
    m = len(word_toks)
    cut = m > 1 and cut_after_wasl(word_toks[-1])
    for idx, toks in enumerate(word_toks):
        if idx == m - 1 and (cut or is_cut_prefixed_al(toks)):
            out.append("0" if cut else "10")
            continue
        next_wasl = idx + 1 < m and (starts_with_sakin(word_toks[idx + 1]) or (cut and idx == m - 2))
        out.append(word_to_bits(toks, idx == 0, idx == m - 1, next_wasl))
    return "".join(out)


def is_consonant_end(toks: list[tuple[str, str]]) -> bool:
    """A last و or ي typed without a mark, after a sakin letter: السَّهْو, ظَبْي, هَواي.
    It is no long vowel there but a letter that takes a vowel, like any other (الكناش ١/٢١٨، شرح المفصل ٢/٢٠٦)."""
    return len(toks) >= 3 and toks[-1] in (("و", ""), ("ي", "")) and (toks[-2][1] == SUKUN or toks[-2] in (("ا", ""), ("آ", "")))


def may_be_consonant_end(toks: list[tuple[str, str]]) -> bool:
    """The same, but the letter before it has no mark either. The spelling then fits two words:
    الوَحي is الوَحْيُ, while يَدي is يَدِي."""
    if len(toks) < 3 or toks[-1] not in (("و", ""), ("ي", "")):
        return False
    (_, d0), (c1, d1) = toks[-3:-1]
    if d1 != "" or c1 in LONG_VOWEL_LETTERS or toks[-3][0] in ("ا", "ى"):
        return False
    bare = "".join(ch for ch, _ in toks)
    if bare in SINGLE_LAM_REL or split_special_prefix(bare) >= 0 or bare in ("وهو", "فهو", "لهو", "وهي", "فهي", "لهي"):
        return False
    return d0 in VOWELS or (SHADDA in d0 and d0.replace(SHADDA, "") in ("", *VOWELS))


def hemistich_readings(text: str) -> list[str]:
    """Every way the end of a half may be read, as bits. Most halves have one. An open end has more:
      - a vocalized pronominal هُ/هِ (word len >= 2): lengthened '10' or pausal '0', e.g. واغِلُهُ -> واغِلُهْ
      - a last letter typed without any mark: the same two, e.g. الأَسَد for الأَسَدِ or الأَسَدْ
      - a last و or ي that may be a long vowel or a letter with a lost vowel, e.g. الوَحي
      - a last وا that may be the plural or belong to a word cut in two, e.g. الهَوا * نِ
    In OpenType GSUB, these are compiled as the end tokens `he_ha`, `he_wy` and `he_wa`."""
    bits = hemistich_to_bits(text)
    words = [t for t in map(tokenize_word, text.split()) if t]
    if not words or len(words[-1]) < 2:
        return [bits]
    last = words[-1]
    ch, d = last[-1]
    if ch == "ه" and d in ("\u064f", "\u0650") and bits.endswith("10"):
        return [bits, bits[:-2] + "0"]
    if d == "" and bits.endswith("0") and (ch not in LONG_VOWEL_LETTERS or is_consonant_end(last)):
        return [bits[:-1] + "10", bits]
    waw_alif = last_waw_alif(last)
    if waw_alif == "plural or alif":
        return [bits, bits[:-1] + "10"]
    if waw_alif == "plural or cut" and bits.endswith("10"):
        return [bits, bits[:-2] + "010"]
    if may_be_consonant_end(last) and bits.endswith("110"):
        stem = bits[:-2]
        return [bits, stem + "010", stem + "00"]
    return [bits]


# ---------------------------------------------------------------------------
# 2. The 16 Classical Arabic Meters split into Canonical Sub-Forms (tam/majzu)
# ---------------------------------------------------------------------------
def expand_patterns(feet_choices: list[list[str]]) -> set[str]:
    return {"".join(combo) for combo in itertools.product(*feet_choices)}


def expand_with_muaqabah(feet_choices: list[list[str]]) -> set[str]:
    """Like expand_patterns, but a foot that lost its last sakin (الكف) is never followed by one that lost its
    second (الخبن). In the meters of al-muaqabah the first ends on a vowel and the second begins with two."""
    return {
        "".join(combo)
        for combo in itertools.product(*feet_choices)
        if not any(a.endswith("1") and b.startswith("11") for a, b in zip(combo, combo[1:]))
    }


def build_submeter_languages() -> dict[str, set[str]]:
    """Build canonical exact hemistich bit-string sets per (meter, form, ending)."""
    M: dict[str, set[str]] = defaultdict(set)

    FAULUN_HASHW = ["11010", "1101"]
    MAFAILUN_TAWIL = ["1101010", "110110", "110101"]  # سالم + مقبوض + مكفوف (الكف في الطويل)
    MAFAILUN_HAZAJ = ["1101010", "110101"]

    FAILUN_HASHW = ["10110", "1110"]
    FAILUN_MUTADARIK = ["10110", "1110", "1010"]

    MUSTAF_HASHW = ["1010110", "110110", "101110"]
    MUSTAF_RAJAZ = ["1010110", "110110", "101110", "11110"]  # سالم + مخبون + مطوي + مخبول (الخبل في الرجز)
    MUSTAF_KHAFIF = ["1010110", "110110", "101011"]  # سالم + مخبون + مكفوف (الكف صالح: العقد الفريد ٦/٣١٩، ٣٢١)

    FAILATUN_HASHW = ["1011010", "111010"]
    FAILATUN_KAFF = [*FAILATUN_HASHW, "101101"]  # سالم + مخبون + مكفوف (الكف صالح: أهدى سبيل ص ٣٢)

    MUFAALATUN_HASHW = ["1101110", "1101010", "110101"]  # سالم + معصوب + منقوص (النقص صالح: العقد الفريد ٦/٣٠٠)
    MUTAFAILUN_HASHW = ["1110110", "1010110", "110110"]  # سالم + مضمر + موقوص (الوقص صالح: أهدى سبيل ص ٤٣)
    MAFULATU_HASHW = ["1010101", "101101", "110101"]

    def add(form: str, hashw: list[list[str]], endings: dict[str, list[str]], expand=expand_patterns):
        for name, shapes in endings.items():
            M[f"{form}:{name}"] = expand([*hashw, shapes])

    # 1. الطويل
    add("tawil", [FAULUN_HASHW, MAFAILUN_TAWIL, FAULUN_HASHW], {
        "maqbud": ["110110"], "sahih": ["1101010"], "mahdhuf": ["11010"], "maqsur": ["110100"],
    })

    # 2. المديد
    add("madid", [FAILATUN_KAFF, FAILUN_HASHW], {
        "sahih": ["1011010", "111010"], "mahdhuf": ["10110"], "makhbun": ["1110"], "abtar": ["1010"], "maqsur": ["101100"],
    }, expand_with_muaqabah)

    # 3. البسيط (تام vs مجزوء/مخلع)
    add("basit_tam", [MUSTAF_HASHW, FAILUN_HASHW, MUSTAF_HASHW], {
        "makhbun": ["1110"], "maqtu": ["1010"], "sahih": ["10110"],
    })
    add("basit_majzu", [MUSTAF_HASHW, FAILUN_HASHW], {
        "sahih": ["1010110", "110110"], "maqtu": ["101010", "11010"], "mudhayyal": ["10101100"],
    })

    # 4. الوافر (تام vs مجزوء)
    add("wafir_tam", [MUFAALATUN_HASHW, MUFAALATUN_HASHW], {"maqtuf": ["11010"]})
    add("wafir_majzu", [MUFAALATUN_HASHW], {"sahih": ["1101110", "1101010"]})

    # 5. الكامل (تام vs مجزوء)
    add("kamil_tam", [MUTAFAILUN_HASHW, MUTAFAILUN_HASHW], {
        "sahih": MUTAFAILUN_HASHW, "maqtu": ["111010", "101010"], "ahadhdh": ["1110"], "mudmar": ["1010"],
    })
    add("kamil_majzu", [MUTAFAILUN_HASHW], {
        "sahih": MUTAFAILUN_HASHW, "muraffal": ["111011010", "101011010"],
        "mudhayyal": ["11101100", "10101100"], "maqtu": ["111010", "101010"],
    })

    # 6. الهزج
    add("hazaj", [MAFAILUN_HAZAJ], {"sahih": ["1101010"], "mahdhuf": ["11010"], "maqsur": ["110100"]})

    # 7. الرجز (تام vs مجزوء)
    MUSTAF_ENDINGS = {"sahih": ["1010110", "110110", "101110"], "maqtu": ["101010", "11010"]}
    add("rajaz_tam", [MUSTAF_RAJAZ, MUSTAF_RAJAZ], MUSTAF_ENDINGS)
    add("rajaz_majzu", [MUSTAF_HASHW], MUSTAF_ENDINGS)

    # 8. الرمل (تام vs مجزوء)، والكف فيه صالح: العقد الفريد ٦/٣١١
    add("ramal_tam", [FAILATUN_KAFF, FAILATUN_KAFF], {
        "sahih": ["1011010", "111010"], "mahdhuf": ["10110", "1110"], "maqsur": ["101100", "11100"],
    }, expand_with_muaqabah)
    add("ramal_majzu", [FAILATUN_KAFF], {
        "sahih": ["1011010", "111010"], "musabbagh": ["10110100", "1110100"], "mahdhuf": ["10110", "1110"], "maqsur": ["101100"],
    }, expand_with_muaqabah)

    # 9. السريع (the last two are المشطور)
    add("sari", [MUSTAF_HASHW, MUSTAF_HASHW], {
        "makshuf": ["10110"], "mawquf": ["101100"], "makhbul": ["1110"], "aslam": ["1010"],
        "mashtur_makshuf": ["101010"], "mashtur_mawquf": ["1010100"],
    })

    # 10. المنسرح
    add("munsarih", [MUSTAF_HASHW, MAFULATU_HASHW], {
        "matwi": ["101110"], "maqtu": ["101010"], "sahih": ["1010110", "110110"],
    })

    # المنهوك: two feet, and no الطي in the second (أهدى سبيل ص ٦٠-٦١)
    add("munsarih_manhuk", [MUSTAF_HASHW], {"mawquf": ["1010100"], "makshuf": ["101010"]})

    # 11. الخفيف (تام vs مجزوء)
    add("khafif_tam", [FAILATUN_KAFF, MUSTAF_KHAFIF], {
        "sahih": ["1011010", "111010"], "mushaath": ["101010"], "mahdhuf": ["10110", "1110"], "maqsur": ["101100"],
    }, expand_with_muaqabah)
    add("khafif_majzu", [FAILATUN_KAFF], {"sahih": ["1010110", "110110"], "maqtu": ["11010", "101010"]}, expand_with_muaqabah)

    # 12. المضارع
    add("mudari", [["1101010", "110110", "110101"]], {"sahih": ["1011010", "101101"]})

    # 13. المقتضب
    add("muqtadab", [MAFULATU_HASHW], {"matwi": ["101110"]})  # الطي is required (أهدى سبيل ص ٦٦)
    M["muqtadab_mash:mahdhuf"] = {"10110110"}  # فاعلن فعل: مال واحتجب

    # 14. المجتث
    add("mujtath", [MUSTAF_KHAFIF], {"sahih": ["1011010", "111010", "101010"], "mahdhuf": ["10110"]}, expand_with_muaqabah)

    # 15. المتقارب (تام vs مجزوء)
    add("mutaqarib_tam", [FAULUN_HASHW] * 3, {"sahih": ["11010", "1100", "110"], "abtar": ["10"]})
    add("mutaqarib_majzu", [FAULUN_HASHW] * 2, {"mahdhuf": ["110"], "abtar": ["10"], "sahih": ["11010"]})

    # 16. المتدارك / الخبب (تام vs مجزوء)
    add("mutadarik_tam", [FAILUN_MUTADARIK] * 3, {"sahih": ["10110", "1110", "1010"]})
    add("mutadarik_majzu", [FAILUN_MUTADARIK] * 2, {
        "sahih": ["10110", "1110", "1010"], "muraffal": ["1011010", "111010"], "mudhayyal": ["101100"],
    })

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
        # What a half with an open end is accepted as, by the state before its last letter
        self.open_end_sets = [accept_sets[transitions[one][0]] | accept_sets[zero] for zero, one in transitions]
        # The same for a last و or ي with an unmarked letter before it (الوَحي), by the state before that letter
        self.waw_ya_end_sets = [accept_sets[transitions[one][0]] | self.open_end_sets[zero] for zero, one in transitions]
        # The same for a last وا that is the plural or the middle of a word (كَتَبوا, السَّلوا * نِ)
        self.waw_alif_end_sets = [accept_sets[transitions[one][0]] | accept_sets[transitions[transitions[zero][1]][0]] for zero, one in transitions]
        # Map each non-empty accept subset to a compact integer ID (1..K) + display meter!
        unique_sets = sorted(
            {s for s in [*accept_sets, *self.open_end_sets, *self.waw_ya_end_sets, *self.waw_alif_end_sets] if s},
            key=lambda s: (len(s), sorted(s)),
        )
        self.subset_list = unique_sets
        self.subset_to_id = {s: i + 1 for i, s in enumerate(unique_sets)}

    def best_single_meter(self, subs: frozenset[str]) -> str | None:
        if not subs:
            return None
        for sm in SUBMETER_PRIORITY:
            if any(form_of(sub) == sm for sub in subs):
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
        readings = hemistich_readings(text)
        found = frozenset().union(*(self.run_bits(bits)[0] for bits in readings))
        if found:
            return self.best_single_meter(found), found, False, -1
        _, is_dead, dpos = self.run_bits(readings[0])
        return None, found, is_dead, dpos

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
        clash = clashing_half(subs_s, subs_a)
        if clash:
            return False, base_meter(clash[0]), clash[1]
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
    ROOT = Path(__file__).resolve().parents[1]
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
