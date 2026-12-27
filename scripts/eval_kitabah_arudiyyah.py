#!/usr/bin/env python3
"""Benchmark for al-kitabah al-arudiyyah (الكتابة العروضية): words as 1 (mutaharrik) and 0 (sakin).

This is the step before any meter: what is pronounced is counted, what is not pronounced is not
(ما ينطق يكتب، وما لا ينطق لا يكتب). The meter is ignored here.

Every case gives a normal spelling and its kitabah arudiyyah. The expected beats are read off the kitabah
arudiyyah alone: a letter with a vowel is 1, any other letter is 0. The actual beats are read from the
glyphs the compiled font writes just before it looks for a meter.

  Part 1: the rules and examples of the prosody and grammar books
  Part 2: made-up words on fixed patterns, so no word can be fixed one by one (--seed changes them)

Each case is shaped fully marked (وَالِدٌ) and lightly marked (والِدٌ), as printed diwans do.
ٱ stands for hamzat wasl in the tables below and is typed as a plain ا.
"""
from __future__ import annotations

import argparse
import io
import random
from pathlib import Path

import uharfbuzz as hb
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]

FATHA, DAMMA, KASRA, SUKUN, SHADDA = "\u064e", "\u064f", "\u0650", "\u0652", "\u0651"
SHORT_VOWELS = {FATHA, DAMMA, KASRA}
MARKS = SHORT_VOWELS | {SUKUN, SHADDA, "\u064b", "\u064c", "\u064d"}
SHAMSIYYAH = "تثدذرزسشصضطظلن"
QAMARIYYAH = "بجحخعغفقكم"

ATIQ = "علم العروض والقافية، عتيق"
# (rule, source, [(normal spelling, kitabah arudiyyah)])
BOOK_RULES = [
    ("المتحرك والساكن وحروف المد", f"{ATIQ} ص ١٨-١٩؛ أهدى سبيل ص ١٣-١٥", [
        ("لَمْ", "لَم"), ("نَعَمْ", "نَعَم"), ("قَامَ", "قَامَ"), ("سَوْفَ", "سَوفَ"), ("بَيْنَ", "بَينَ"),
        ("ذَهَبُوا", "ذَهَبُو"), ("كِتَابٌ", "كِتَابُن"), ("كَرِيمٌ", "كَرِيمُن"), ("سَاجِدٌ", "سَاجِدُن"),
        ("رَاكِبٌ", "رَاكِبُن"), ("وَالِدٌ", "وَالِدُن"), ("وَالِدَاتٌ", "وَالِدَاتُن"), ("بَالِغٌ", "بَالِغُن"),
        ("كَالِحٌ", "كَالِحُن"), ("فَالِقٌ", "فَالِقُن"), ("بَالُكَ", "بَالُكَ"), ("بَالِي", "بَالِي"),
    ]),
    ("الحرف المشدد حرفان", f"{ATIQ} ص ١٤؛ الدماميني ص ١٢", [
        ("رَقَّ", "رَققَ"), ("عَدَّ", "عَددَ"), ("هَزَّ", "هَززَ"), ("مُحَمَّدٌ", "مُحَممَدُن"),
        ("أَنَّا", "أَننَا"), ("وَأَنَّا", "وَأَننَا"),
    ]),
    ("التنوين نون ساكنة", f"{ATIQ} ص ١٤", [
        ("جَبَلٌ", "جَبَلُن"), ("شَجَرٍ", "شَجَرِن"), ("أَسَدًا", "أَسَدَن"), ("فَتًى", "فَتَن"), ("لَهْوٍ", "لَهوِن"),
        ("سِوًى", "سِوَن"), ("هَوًى", "هَوَن"), ("قُوًى", "قُوَن"), ("دَلْوًا", "دَلوَن"),
    ]),
    ("ألف تنطق ولا تكتب", f"{ATIQ} ص ١٤", [
        ("هَذَا", "هَاذَا"), ("هَذَانِ", "هَاذَانِ"), ("هَذَيْنِ", "هَاذَينِ"), ("هَؤُلَاءِ", "هَاؤُلَاءِ"),
        ("ذَلِكَ", "ذَالِكَ"), ("لَكِنْ", "لَاكِن"), ("لَكِنَّ", "لَاكِننَ"), ("هَذِي", "هَاذِي"),
        ("وَهَذَا", "وَهَاذَا"), ("أَهَذَا", "أَهَاذَا"), ("كَذَلِكَ", "كَذَالِكَ"), ("وَكَذَلِكَ", "وَكَذَالِكَ"),
        ("لَكِنَّنِي", "لَاكِننَنِي"), ("وَلَكِنَّهُمْ", "وَلَاكِننَهُم"),
        ("قَالَ ٱللَّهُ", "قَالَ للَاهُ"), ("وَٱللَّهِ", "وَللَاهِ"),
    ]),
    ("واو تنطق ولا تكتب", f"{ATIQ} ص ١٤", [
        ("دَاوُدٌ", "دَاوُودُن"), ("طَاوُسٌ", "طَاوُوسُن"), ("نَاوُسٌ", "نَاوُوسُن"),
    ]),
    ("إشباع هاء الضمير دون كاف الخطاب", f"{ATIQ} ص ١٤-١٥؛ وفي هاء هذه: الداني ص ١٢٦، أهدى سبيل ص ٧٤", [
        ("لَهُ", "لَهُو"), ("بِهِ", "بِهِي"), ("هَذِهِ", "هَاذِهِي"), ("بِكَ", "بِكَ"), ("إِلَيْكَ", "إِلَيكَ"),
    ]),
    ("صلة ميم الجمع دون الميم الأصلية", "الدماميني ص ١٢", [
        ("لَهُمُ", "لَهُمُو"), ("لَكُمُ", "لَكُمُو"), ("وَٱلْحَاكِمُ", "وَلحَاكِمُ"), ("وَٱلْخَاتِمُ", "وَلخَاتِمُ"),
    ]),
    ("همزة الوصل تسقط في الأفعال ومصادرها", f"{ATIQ} ص ١٥", [
        ("فَٱنْطَلَقَ", "فَنطَلَقَ"), ("فَٱسْتَغْفَرَ", "فَستَغفَرَ"), ("فَٱنْطِلَاقٌ", "فَنطِلَاقُن"),
        ("فَٱسْمَعْ", "فَسمَع"), ("وَٱكْتُبْ", "وَكتُب"), ("بِٱنْطِلَاقٍ", "بِنطِلَاقِن"),
        ("وَبِٱنْطِلَاقٍ", "وَبِنطِلَاقِن"), ("وَلِٱسْتِغْفَارٍ", "وَلِستِغفَارِن"),
    ]),
    ("همزة الوصل تسقط في الأسماء", f"{ATIQ} ص ١٥", [
        ("بِٱسْمِكَ", "بِسمِكَ"), ("وَٱبْنٌ", "وَبنُن"), ("وَٱثْنَانِ", "وَثنَانِ"), ("وَٱمْرَأَةٌ", "وَمرَأَتُن"),
        ("وَبِٱسْمِكَ", "وَبِسمِكَ"),
    ]),
    ("ابن بين علمين: تسقط ألفه خطا ولفظا", "شرح الشافية لركن الدين ٢/ ١٠٣٢", [
        ("زَيْدُ بْنُ عَمْرٍو", "زَيدُ بنُ عَمرِن"), ("كَعْبِ بْنِ سَعْدٍ", "كَعبِ بنِ سَعدِن"),
        ("عِيسَى بْنُ مَرْيَمَ", "عِيسَ بنُ مَريَمَ"), ("هِنْدُ بْنَةُ زَيْدٍ", "هِندُ بنَةُ زَيدِن"),
    ]),
    ("الرسم القديم: أعلام حذفت ألفها", "المساعد ٤/ ٣٧١، وعمدة الكتاب للنحاس ص ١٧٥-١٧٦", [
        ("إِبْرَهِيمُ", "إِبرَاهِيمُ"), ("إِسْمَعِيلُ", "إِسمَاعِيلُ"), ("إِسْحَقُ", "إِسحَاقُ"), ("هَرُونُ", "هَارُونُ"),
        ("وَسُلَيْمَنُ", "وَسُلَيمَانُ"), ("عُثْمَنُ", "عُثمَانُ"), ("لِمُعَوِيَةَ", "لِمُعَاوِيَةَ"), ("سُفْيَنُ", "سُفيَانُ"),
        ("مَرْوَنُ", "مَروَانُ"), ("خَلِدٌ", "خَالِدُن"), ("صَلِحٌ", "صَالِحُن"), ("ٱلْحَرِثُ", "لحَارِثُ"),
    ]),
    ("الرسم القديم: أعداد وكلمات حذفت ألفها", "المساعد ٤/ ٣٦٩-٣٧٣", [
        ("ثَلَثَةٌ", "ثَلَاثَتُن"), ("ثَلَثُونَ", "ثَلَاثُونَ"), ("وَثَمَنِيَةٌ", "وَثَمَانِيَتُن"), ("ثَمَنِينَ", "ثَمَانِينَ"),
        ("ٱلْمَلَئِكَةُ", "لمَلَائِكَتُ"), ("ٱلصَّلِحَاتُ", "صصَالِحَاتُ"), ("ٱلظَّلِمِينَ", "ظظَالِمِينَ"),
        ("يَأَيُّهَا", "يَاأَييُهَا"), ("يَإِبْرَهِيمُ", "يَاإِبرَاهِيمُ"), ("يَٱبْنَ", "يَبنَ"), ("هَأَنْتُمْ", "هَاأَنتُم"),
    ]),
    ("الرسم القديم: واو واحدة مكان واوين", "درة الغواص ص ٢٥٠", [
        ("رُؤُسٌ", "رُؤُوسُن"), ("رُؤُسَهُمْ", "رُؤُوسَهُم"), ("مَسْؤُلٌ", "مَسؤُولُن"), ("مَشْؤُمٌ", "مَشؤُومُن"),
    ]),
    ("كلمات تشبه الرسم القديم ولا ألف فيها", "إتمام الدراية للسيوطي ص ١٠٨", [
        ("مَلِكٌ", "مَلِكُن"), ("ٱلْحَرْثُ", "لحَرثُ"), ("صُلْحٌ", "صُلحُن"), ("ٱلْخُلْدُ", "لخُلدُ"), ("ثُلُثَيْنِ", "ثُلُثَينِ"),
        ("سَفِينٌ", "سَفِينُن"), ("قَسَمٌ", "قَسَمُن"), ("ثَمَنَيْنِ", "ثَمَنَينِ"), ("يَأْمُرُ", "يَأمُرُ"), ("ٱلثُّلُثُ", "ثثُلُثُ"),
        ("أَصْلِحْ", "أَصلِح"), ("أَرْؤُسٌ", "أَرؤُسُن"),
    ]),
    ("المدة: همزة بعدها ألف", "شرح المقدمة المحسبة ٢/ ٤٦٠", [
        ("آدَمُ", "ءَادَمُ"), ("مِرْآةٌ", "مِرءَاتُن"), ("سَوْآتِهِمْ", "سَوءَاتِهِم"),
    ]),
    ("نقل حركة الهمزة إلى لام أل", "ألفية ابن مالك: ومع الاخر", [
        ("ٱلَاخِرِ", "لَاخِرِ"), ("ٱلَارْضِ", "لَرضِ"),
    ]),
    ("أل القمرية: تسقط الألف وحدها", f"{ATIQ} ص ١٥-١٦", [
        ("طَلَعَ ٱلْقَمَرُ", "طَلَعَ لقَمَرُ"), ("وَتَفَتَّحَ ٱلْوَرْدُ", "وَتَفَتتَحَ لوَردُ"), ("وَٱلْقَمَرُ", "وَلقَمَرُ"),
        ("بِٱلْوَرْدِ", "بِلوَردِ"), ("وَبِٱلْوَرْدِ", "وَبِلوَردِ"), ("لِلْقَمَرِ", "لِلقَمَرِ"), ("لَلْقَمَرُ", "لَلقَمَرُ"),
    ]),
    ("أل الشمسية: تقلب اللام من جنس ما بعدها", f"{ATIQ} ص ١٦", [
        ("تُشْرِقُ ٱلشَّمْسُ", "تُشرِقُ ششَمسُ"), ("وَيَفِيضُ ٱلنَّهْرُ", "وَيَفِيضُ ننَهرُ"), ("وَٱلشَّمْسُ", "وَششَمسُ"),
        ("بِٱلنَّهْرِ", "بِننَهرِ"), ("وَبِٱلنَّهْرِ", "وَبِننَهرِ"), ("لِلنَّهْرِ", "لِننَهرِ"), ("لَلنَّهْرُ", "لَننَهرُ"),
        ("وَٱللَّيْلِ", "وَللَيلِ"), ("وَٱلَّذِي", "وَللَذِي"), ("وَبِٱلَّذِي", "وَبِللَذِي"), ("وَٱللَّاتِي", "وَللَاتِي"),
    ]),
    ("أل آخر الشطر في البيت المدور", "ميزان الذهب، الهاشمي (المدور)", [
        ("أَدِيمَ ٱلْ", "أَدِيمَ ل"), ("إِنَّ ٱلْ", "إِننَ ل"), ("مِنْهُ ٱلْ", "مِنهُ ل"), ("فِي ٱلْ", "فِ ل"),
    ]),
    ("أل قبل همزة الوصل: تكسر اللام", "شرح المفصل لابن يعيش ٥/ ٢٩٣", [
        ("وَٱلِٱسْمُ", "وَلِسمُ"), ("بِٱلِٱسْمِ", "بِلِسمِ"), ("كَتَبَ ٱلِٱسْمَ", "كَتَبَ لِسمَ"),
        ("وَٱلِٱبْنُ", "وَلِبنُ"), ("وَٱلِٱنْطِلَاقُ", "وَلِنطِلَاقُ"), ("وَٱلِٱسْتِغْفَارُ", "وَلِستِغفَارُ"),
    ]),
    ("حروف تكتب ولا تنطق", f"{ATIQ} ص ١٦؛ الدماميني ص ١٢", [
        ("عَمْرٌو", "عَمرُن"), ("لِعَمْرٍو", "لِعَمرِن"), ("فَعَلُوا", "فَعَلُو"), ("مِائَةٌ", "مِئَتُن"), ("أُولَئِكَ", "أُلَائِكَ"),
    ]),
    ("حرف المد يسقط قبل الساكن", f"{ATIQ} ص ١٦", [
        ("فِي ٱلْبَيْتِ", "فِ لبَيتِ"), ("إِلَى ٱلْجَامِعَةِ", "إِلَ لجَامِعَةِ"), ("عَلَى ٱلْجَبَلِ", "عَلَ لجَبَلِ"),
        ("وَٱلنَّادِي ٱلْكَبِيرُ", "وَننَادِ لكَبِيرُ"), ("وَٱلْفَتَى ٱلْغَرِيبُ", "وَلفَتَ لغَرِيبُ"),
        ("ٱقْتُلُوا ٱلرَّجُلَ", "قتُلُ ررَجُلَ"), ("فِي بَيْتٍ", "فِي بَيتِن"), ("عَلَى جَبَلٍ", "عَلَى جَبَلِن"),
    ]),
    ("الواو والياء بعد الفتح تتحركان قبل الساكن", "تمهيد القواعد ٩/ ٤٦٦٨؛ شرح المفصل ٥/ ٢٩٣", [
        ("لَوْ ٱسْتَطَعْنَا", "لَوِ ستَطَعنَا"), ("وَٱشْتَرَوْا ٱلضَّلَالَةَ", "وَشتَرَوُ ضضَلَالَةَ"),
        ("رَمَوْا ٱلْقَوْمَ", "رَمَوُ لقَومَ"), ("ٱخْشَيْ ٱللَّهَ", "خشَيِ للَاهَ"),
    ]),
]

# The last word of a half: (as typed, every way it may be read). A last letter without a mark may have lost its vowel.
MULHAQ = "الكناش ١/ ٢١٨؛ شرح المفصل لابن يعيش ٢/ ٢٠٦-٢٠٧"
MUDAWWAR = "أهدى سبيل، محمود مصطفى ص ٨٧؛ العمدة ١/ ١٧٧"
END_OF_HALF = [
    ("آخر الشطر: حرف بلا حركة", f"{ATIQ} ص ١٤٢-١٤٣", [
        ("ٱلْأَسَدِ", ["لأَسَدِي"]), ("ٱلْأَسَد", ["لأَسَد", "لأَسَدِي"]), ("مَالَهُ", ["مَالَهُو", "مَالَه"]),
    ]),
    ("آخر الشطر: واو أو ياء قبلها ساكن كالصحيح", MULHAQ, [
        ("دَلْوِ", ["دَلوِي"]), ("ٱلسَّهْو", ["سسَهو", "سسَهوِي"]), ("ظَبْي", ["ظَبي", "ظَبيِي"]), ("هَوَاي", ["هَوَاي", "هَوَايَا"]),
        ("ٱلسَّهو", ["سسَهُو", "سسَهو", "سسَهوِي"]), ("ٱلوَحي", ["لوَحِي", "لوَحي", "لوَحيِي"]), ("يَدي", ["يَدِي", "يَدي", "يَديِي"]),
    ]),
    ("آخر الشطر داخل الكلمة: وا (المدور)", MUDAWWAR, [
        ("ٱلْهَوا", ["لهَوَا", "لهَو"]), ("ٱلطِّوا", ["ططِوَا", "ططِو"]), ("كَٱلْعَوا", ["كَلعَوَا", "كَلعَو"]), ("ٱلْوا", ["لوَا"]), ("لِلْوا", ["لِلوَا"]),
        ("ٱلسَّلوا", ["سسَلوَا", "سسَلُو"]), ("سِوا", ["سِوَا"]), ("أَنْوا", ["أَنوَا"]),
        ("كَانوا", ["كَانُو"]), ("قَالُوا", ["قَالُو"]), ("كَتَبُوا", ["كَتَبُو"]), ("رَمَوْا", ["رَمَو"]),
    ]),
    ("آخر الشطر داخل الكلمة: أل وهمزة الوصل (المدور)", MUDAWWAR, [
        ("بِٱلْ", ["بِل"]), ("وَٱلْ", ["وَل"]), ("ٱلدْ", ["د"]), ("ٱنْ", ["ن"]), ("بِٱل", ["بِل", "بِلِي"]), ("ٱلد", ["د", "دَا"]), ("ٱِس", ["س", "سِي"]),
    ]),
    ("آخر الشطر: واو أو ياء مد", MULHAQ, [
        ("يَدْعُو", ["يَدعُو"]), ("قَلْبِي", ["قَلبِي"]), ("ٱلْقَاضِي", ["لقَاضِي"]), ("ٱلَّذي", ["للَذِي"]), ("هَذي", ["هَاذِي"]),
    ]),
]

# ف ع ل stand for any three letters. Before a slash, م or ش picks a qamariyyah or a shamsiyyah letter for ف,
# and * tries every pair of letters for ف and ع.
PATTERNS = [
    ("*/فَاعِلٌ", "فَاعِلُن"), ("مَفْعُولٌ", "مَفعُولُن"), ("فَعِيلٌ", "فَعِيلُن"), ("فَعَّلَ", "فَععَلَ"), ("تَفَاعُلٌ", "تَفَاعُلُن"),
    ("*/وَفَاعِلٌ", "وَفَاعِلُن"), ("بِفَاعِلٍ", "بِفَاعِلِن"), ("فَعَلُوا", "فَعَلُو"),
    ("م/وَٱلْفَاعِلُ", "وَلفَاعِلُ"), ("ش/وَٱلفَّاعِلُ", "وَففَاعِلُ"), ("م/فَبِٱلْفَعِيلِ", "فَبِلفَعِيلِ"), ("ش/فَبِٱلفَّعِيلِ", "فَبِففَعِيلِ"),
    ("م/لِلْفَاعِلِ", "لِلفَاعِلِ"), ("ش/لِلفَّاعِلِ", "لِففَاعِلِ"), ("م/لَلْفَاعِلُ", "لَلفَاعِلُ"), ("ش/لَلفَّاعِلُ", "لَففَاعِلُ"),
    ("بِٱفْتِعَالٍ", "بِفتِعَالِن"), ("وَبِٱفْتِعَالٍ", "وَبِفتِعَالِن"), ("وَلِٱسْتِفْعَالٍ", "وَلِستِفعَالِن"),
    ("وَٱلِٱفْتِعَالُ", "وَلِفتِعَالُ"), ("بِٱلِٱسْتِفْعَالِ", "بِلِستِفعَالِ"),
    ("م/فَعَلُوا ٱلْفَعِيلَ", "فَعَلُ لفَعِيلَ"), ("م/فَعَّلَوْا ٱلْفَعِيلَ", "فَععَلَوُ لفَعِيلَ"),
]
FRAME = "مَرَّ"  # a neutral word on each side keeps the case away from both ends of the line
FRAME_BEATS = "101"


def kitabah_to_bits(text: str) -> str:
    """1 for a letter that carries a vowel, 0 for any other letter."""
    letters = [i for i, ch in enumerate(text) if ch not in MARKS and ch != " "]
    return "".join("1" if text[i + 1 : i + 2] in SHORT_VOWELS else "0" for i in letters)


def light_marking(text: str) -> str:
    """Drop the sukun, and the vowel before the long letter that already shows it (قَالَ -> قالَ)."""
    out = []
    for i, ch in enumerate(text):
        nxt, after = text[i + 1 : i + 2], text[i + 2 : i + 3]
        bare_next = after not in MARKS or not after
        long_vowel = bare_next and ((ch == FATHA and nxt in ("ا", "ى")) or (ch == DAMMA and nxt == "و") or (ch == KASRA and nxt == "ي"))
        if ch == SUKUN or (long_vowel and nxt):
            continue
        out.append(ch)
    return "".join(out)


class BeatReader:
    """Shapes with the compiled font, stopped right before the step that turns beats into a meter."""

    def __init__(self, ttf_path: Path):
        font = TTFont(str(ttf_path))
        gsub = font["GSUB"].table
        meter = [i for i, lk in enumerate(gsub.LookupList.Lookup) if self._is_meter_step(lk)]
        if len(meter) != 1:
            raise SystemExit(f"Expected one meter lookup in {ttf_path}, found {len(meter)}")
        for rec in gsub.FeatureList.FeatureRecord:
            if rec.FeatureTag in ("ccmp", "calt"):
                rec.Feature.LookupListIndex = [i for i in rec.Feature.LookupListIndex if i < meter[0]]
                rec.Feature.LookupCount = len(rec.Feature.LookupListIndex)
        data = io.BytesIO()
        font.save(data)
        self.order = font.getGlyphOrder()
        self.hb_font = hb.Font(hb.Face(data.getvalue()))

    @staticmethod
    def _is_meter_step(lookup) -> bool:
        for st in lookup.SubTable:
            st = getattr(st, "ExtSubTable", st)
            if st.LookupType == 6 and st.Format == 2 and set(st.Coverage.glyphs) == {"pk_b0", "pk_b1"}:
                if any(g.startswith("pk_q") for g in st.BacktrackClassDef.classDefs) and len(st.BacktrackClassDef.classDefs) > 50:
                    return True
        return False

    def glyphs(self, text: str) -> list[str]:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hb_font, buf)
        return [self.order[i.codepoint] for i in reversed(buf.glyph_infos)]

    def line(self, text: str) -> str:
        return "".join({"pk_b0": "0", "pk_b1": "1"}.get(n, "") for n in self.glyphs(text))

    def half(self, text: str) -> set[str]:
        """Every way the font may read a whole half: its last letter can be open."""
        names, beats = self.glyphs(text), self.line(text)
        ends = ("10", "0") if "pk_he_ha" in names else ("10", "010", "00") if "pk_he_wy" in names else ("10", "010") if "pk_he_wa" in names else ("",)
        return {beats + end for end in ends}

    def inside(self, text: str) -> str:
        beats = self.line(f"{FRAME} {text} {FRAME}")
        return beats[len(FRAME_BEATS) : -len(FRAME_BEATS + "0")]


def check(reader: BeatReader, normal: str, kitabah: str) -> list[tuple[str, str, str]]:
    """Return (typed text, expected, actual) for each marking style that is read wrongly."""
    want, wrong = kitabah_to_bits(kitabah), []
    for typed in dict.fromkeys((normal, light_marking(normal))):
        typed = typed.replace("ٱ", "ا")
        got = reader.inside(typed)
        if got != want:
            wrong.append((typed, want, got))
    return wrong


def made_up_cases(rng: random.Random, per_pattern: int):
    for normal, kitabah in PATTERNS:
        kind, _, shape = normal.rpartition("/")
        first = {"م": QAMARIYYAH, "ش": SHAMSIYYAH}.get(kind, QAMARIYYAH + SHAMSIYYAH)
        if kind == "*":
            pairs = [(f, a) for f in "و" + first for a in QAMARIYYAH + SHAMSIYYAH]
        else:
            pairs = [(rng.choice(first), rng.choice(QAMARIYYAH + SHAMSIYYAH)) for _ in range(per_pattern)]
        cases = []
        for fa, ayn in pairs:
            root = {"ف": fa, "ع": ayn, "ل": rng.choice(QAMARIYYAH + SHAMSIYYAH)}
            cases.append((fill(shape, root), fill(kitabah, root)))
        yield shape, cases


def fill(shape: str, root: dict[str, str]) -> str:
    """Put a root into a pattern. Only the letters of الفعل are replaced, not the ل of أل or a prefix."""
    slots = root_slots(shape)
    return "".join(root[slots[i]] if i in slots else ch for i, ch in enumerate(shape))


def root_slots(shape: str) -> dict[int, str]:
    slots: dict[int, str] = {}
    base = 0
    for word in shape.split(" "):
        ayn = word.index("ع")
        fa = [i for i in range(ayn) if word[i] == "ف"]
        # a doubled ف (وَففَاعِلُ) is one root letter; a leading فَ followed by بِ is a prefix
        fa = [i for i in fa if not (i == 0 and "بِ" in word[:4])]
        for i in fa:
            slots[base + i] = "ف"
        for i, ch in enumerate(word):
            if ch == "ع":
                slots[base + i] = "ع"
        lam = max(i for i, ch in enumerate(word) if ch == "ل")
        slots[base + lam] = "ل"
        base += len(word) + 1
    return slots


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--font", type=Path, default=ROOT / "dist/PoetryKitab.ttf")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--per-pattern", type=int, default=300)
    ap.add_argument("--show", type=int, default=3, help="wrong readings to print per rule")
    args = ap.parse_args()
    reader = BeatReader(args.font)

    def report(title: str, cases) -> tuple[int, int]:
        wrong = [w for w in (check(reader, n, a) for n, a in cases) if w]
        print(f"  {len(cases) - len(wrong):4d}/{len(cases):<4d} {title}")
        for typed, want, got in [x for w in wrong for x in w[:1]][: args.show]:
            print(f"             {typed}  should be {want}, font reads {got}")
        return len(cases) - len(wrong), len(cases)

    print("PART 1: RULES AND EXAMPLES FROM THE BOOKS")
    part1 = [report(rule, cases) for rule, _, cases in BOOK_RULES]
    for rule, _, cases in END_OF_HALF:
        wrong = []
        for typed, readings in cases:
            typed, want = typed.replace("ٱ", "ا"), {FRAME_BEATS + kitabah_to_bits(k) for k in readings}
            if (got := reader.half(f"{FRAME} {typed}")) != want:
                wrong.append(f"             {typed}  should be {sorted(want)}, font reads {sorted(got)}")
        print(f"  {len(cases) - len(wrong):4d}/{len(cases):<4d} {rule}", *wrong[: args.show], sep="\n" if wrong else "")
        part1.append((len(cases) - len(wrong), len(cases)))
    print("\nPART 2: MADE-UP WORDS")
    rng = random.Random(args.seed)
    part2 = [report(shape.replace("ٱ", "ا"), list(dict.fromkeys(cases))) for shape, cases in made_up_cases(rng, args.per_pattern)]
    for name, part in (("Books", part1), ("Made-up words", part2)):
        ok, total = sum(p[0] for p in part), sum(p[1] for p in part)
        print(f"\n{name}: {ok}/{total} read correctly ({100 * ok / total:.1f}%)", end="")
    print()


if __name__ == "__main__":
    main()
