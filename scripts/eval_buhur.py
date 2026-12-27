#!/usr/bin/env python3
"""Benchmark for the 16 buhur: which a'arid and adrub go together, and which zihafat they take.

Every verse is typed into the compiled font, and the answer is read from the badge it draws. Most verses are
made of the tafilat themselves (فَعُولُنْ مَفَاعِيلُنْ ...), so a miss is about the meter and not about reading words.

  Part 1: the example verses of the books, then again without the last vowel of each half (الأَسَد for الأَسَدِ)
  Part 2: every arud with each of its adrub, with the good (حسن) zihafat          -> accepted, right bahr
  Part 3: at-tasri, where the arud takes the ending of the darb                   -> accepted, right bahr
  Part 4: endings, lengths or buhur that do not go together in any bahr           -> marked مكسور
  Part 5: the same as part 2 with an acceptable (صالح) zihaf                       -> accepted, right bahr

A verse is put in part 4 only when no bahr can read it, even with the ugly (قبيح) zihafat, al-kharm and the
forms the books disagree on. Such verses are never scored: if a verse could be right, the font may accept it.
"""
from __future__ import annotations

import argparse
import itertools
import random
from collections import defaultdict
from pathlib import Path

import uharfbuzz as hb

from arud_engine import METER_EN_TO_AR
from eval_kitabah_arudiyyah import BeatReader, kitabah_to_bits
from eval_poetry_font import HarfBuzzPoetryEvaluator

ROOT = Path(__file__).resolve().parents[1]
METER_AR_TO_EN = {ar: en for en, ar in METER_EN_TO_AR.items()}

MIZAN = "ميزان الذهب، الهاشمي"
AHDA = "أهدى سبيل، محمود مصطفى"
ATIQ = "علم العروض والقافية، عتيق"

# Each foot is (good shapes, acceptable shapes, ugly or disputed shapes).
FAULUN = ("فَعُولُنْ فَعُولُ", "", "")
MAFAILUN_TAWIL = ("مَفَاعِيلُنْ مَفَاعِلُنْ", "", "مَفَاعِيلُ")
MAFAILUN_HAZAJ = ("مَفَاعِيلُنْ مَفَاعِيلُ", "", "مَفَاعِلُنْ")
MAFAILUN_MUDARI = ("مَفَاعِيلُ مَفَاعِلُنْ", "", "مَفَاعِيلُنْ")
FAILATUN = ("فَاعِلَاتُنْ فَعِلَاتُنْ", "فَاعِلَاتُ", "فَعِلَاتُ")
FAILUN = ("فَاعِلُنْ فَعِلُنْ", "", "")
FAILUN_MUTADARIK = ("فَاعِلُنْ فَعِلُنْ فَعْلُنْ", "", "")
MUSTAFILUN = ("مُسْتَفْعِلُنْ مُتَفْعِلُنْ", "مُفْتَعِلُنْ", "مُتَعِلُنْ")
MUSTAFILUN_RAJAZ = ("مُسْتَفْعِلُنْ مُتَفْعِلُنْ مُفْتَعِلُنْ", "", "مُتَعِلُنْ")
MUSTAFILUN_MUNSARIH = ("مُسْتَفْعِلُنْ مُفْتَعِلُنْ", "مُتَفْعِلُنْ", "مُتَعِلُنْ")
MUSTAFI_LUN = ("مُسْتَفْعِلُنْ مُتَفْعِلُنْ", "مُسْتَفْعِلُ", "مُتَفْعِلُ")
MUFAALATUN = ("مُفَاعَلَتُنْ مُفَاعَلْتُنْ", "مُفَاعَلْتُ", "مُفَاعَتُنْ")
MUTAFAILUN = ("مُتَفَاعِلُنْ مُسْتَفْعِلُنْ", "مُفَاعِلُنْ", "مُفْتَعِلُنْ")
MAFULATU = ("مَفْعُولَاتُ فَاعِلَاتُ", "", "مَعُولَاتُ فَعِلَاتُ")
MAFULATU_MUQTADAB = ("فَاعِلَاتُ مَعُولَاتُ", "", "مَفْعُولَاتُ")

# The endings: the same three grades.
E_FAULUN = ("فَعُولُنْ", "", "")
E_FAILUN = ("فَاعِلُنْ", "", "")
E_FAILUN_KHABN = ("فَاعِلُنْ فَعِلُنْ", "", "")
E_FAILAN = ("فَاعِلَانْ", "", "")
E_FAILAN_KHABN = ("فَاعِلَانْ فَعِلَانْ", "", "")
E_FAILUN_SHORT = ("فَعِلُنْ", "", "")
E_FALUN = ("فَعْلُنْ", "", "")
E_FAILATUN = ("فَاعِلَاتُنْ فَعِلَاتُنْ", "", "")
E_FAILATUN_TASHITH = ("فَاعِلَاتُنْ فَعِلَاتُنْ مَفْعُولُنْ", "", "")
E_MAFULUN = ("مَفْعُولُنْ", "", "فَعُولُنْ")
E_MAFULUN_KHABN = ("مَفْعُولُنْ فَعُولُنْ", "", "")
E_MAFULAN = ("مَفْعُولَانْ", "", "فَعُولَانْ")
E_MUTAFAILUN = ("مُتَفَاعِلُنْ مُسْتَفْعِلُنْ", "مُفَاعِلُنْ", "مُفْتَعِلُنْ")
E_MUSTAFILUN = ("مُسْتَفْعِلُنْ", "", "مُتَفْعِلُنْ مُفْتَعِلُنْ مُتَعِلُنْ")
E_MUSTAFILAN = ("مُسْتَفْعِلَانْ", "", "مُتَفْعِلَانْ مُفْتَعِلَانْ")

# bahr, form, hashw, arud, [(darb, source, [example verses])]
ADRUB = [
    ("الطويل", "تام", [FAULUN, MAFAILUN_TAWIL, FAULUN], ("مَفَاعِلُنْ", "", ""), [
        (("مَفَاعِيلُنْ", "", ""), MIZAN, [("غِنَى النَّفْسِ مَا يَكْفِيكَ مِنْ سَدِّ خَلَّةٍ", "فَإِنْ زَادَ شَيْئًا عَادَ ذَاكَ الغِنَى فَقْرَا")]),
        (("مَفَاعِلُنْ", "", ""), MIZAN, [("سَتُبْدِي لَكَ الأَيَّامُ مَا كُنْتَ جَاهِلًا", "وَيَأْتِيكَ بِالأَخْبَارِ مَنْ لَمْ تُزَوِّدِ")]),
        (E_FAULUN, MIZAN, [("وَلَا خَيْرَ فِيمَنْ لَا يُوَطِّنُ نَفْسَهُ", "عَلَى نَائِبَاتِ الدَّهْرِ حِينَ تَنُوبُ")]),
    ]),
    ("المديد", "مجزوء", [FAILATUN, FAILUN], E_FAILATUN, [
        (E_FAILATUN, MIZAN, [("إِنَّمَا الدُّنْيَا بَلَاءٌ وَكَدٌّ", "وَاكْتِئَابٌ قَدْ يَسُوقُ اكْتِئَابَا")]),
    ]),
    ("المديد", "مجزوء", [FAILATUN, FAILUN], E_FAILUN, [
        (E_FAILAN, MIZAN, [("لَا يَغُرَّنَّ امْرَأً عَيْشُهُ", "كُلُّ عَيْشٍ صَائِرٌ لِلزَّوَالْ")]),
        (E_FAILUN, MIZAN, [("اِعْلَمُوا أَنِّي لَكُمْ حَافِظٌ", "شَاهِدًا مَا كُنْتُ أَوْ غَائِبَا")]),
        (E_FALUN, MIZAN, [("إِنَّمَا الذَّلْفَاءُ يَاقُوتَةٌ", "أُخْرِجَتْ مِنْ كِيسِ دِهْقَانِ")]),
    ]),
    ("المديد", "مجزوء", [FAILATUN, FAILUN], E_FAILUN_SHORT, [
        (E_FAILUN_SHORT, MIZAN, [("لِلْفَتَى عَقْلٌ يَعِيشُ بِهِ", "حَيْثُ تَهْدِي سَاقَهُ قَدَمُهْ")]),
        (E_FALUN, MIZAN, [("رُبَّ نَارٍ بِتُّ أَرْمُقُهَا", "تَقْضَمُ الهِنْدِيَّ وَالغَارَا")]),
    ]),
    ("البسيط", "تام", [MUSTAFILUN, FAILUN, MUSTAFILUN], E_FAILUN_SHORT, [
        (E_FAILUN_SHORT, MIZAN, [("لَا تَحْقِرَنَّ صَغِيرًا فِي مُخَاصَمَةٍ", "إِنَّ البَعُوضَةَ تُدْمِي مُقْلَةَ الأَسَدِ")]),
        (E_FALUN, MIZAN, [("الخَيْرُ أَبْقَى وَإِنْ طَالَ الزَّمَانُ بِهِ", "وَالشَّرُّ أَخْبَثُ مَا أَوْعَيْتَ مِنْ زَادِ")]),
    ]),
    ("البسيط", "مجزوء", [MUSTAFILUN, FAILUN], E_MUSTAFILUN, [
        (E_MUSTAFILAN, MIZAN, [("إِنَّا ذَمَمْنَا عَلَى مَا خَيَّلَتْ", "سَعْدَ بْنَ زَيْدٍ وَعَمْرًا مِنْ تَمِيمْ")]),
        (E_MUSTAFILUN, MIZAN, [("مَاذَا وُقُوفِي عَلَى رَبْعٍ خَلَا", "مُخْلَوْلِقٍ دَارِسٍ مُسْتَعْجِمِ")]),
        (E_MAFULUN, MIZAN, [("سِيرُوا مَعًا إِنَّمَا مِيعَادُكُمْ", "يَوْمَ الثُّلَاثَاءِ بَطْنُ الوَادِي")]),
    ]),
    ("البسيط", "مجزوء", [MUSTAFILUN, FAILUN], E_MAFULUN, [
        (E_MAFULUN, MIZAN, [("مَا هَيَّجَ الشَّوْقَ مِنْ أَطْلَالٍ", "أَضْحَتْ قِفَارًا كَوَحْيِ الوَاحِي")]),
    ]),
    ("البسيط", "مخلع", [MUSTAFILUN, FAILUN], E_FAULUN, [
        (E_FAULUN, f"{AHDA} ص ٣٥", [("يُدِيرُ فِي كَفِّهِ مُدَامًا", "أَلَذَّ مِنْ غَفْلَةِ الرَّقِيبِ")]),
    ]),
    ("الوافر", "تام", [MUFAALATUN, MUFAALATUN], E_FAULUN, [
        (E_FAULUN, MIZAN, [("جِرَاحَاتُ السِّنَانِ لَهَا التِئَامٌ", "وَلَا يَلْتَامُ مَا جَرَحَ اللِّسَانُ")]),
    ]),
    ("الوافر", "مجزوء", [MUFAALATUN], ("مُفَاعَلَتُنْ مُفَاعَلْتُنْ", "", "مُفَاعَلْتُ مُفَاعَتُنْ"), [
        (("مُفَاعَلَتُنْ", "", ""), MIZAN, [("هِيَ الدُّنْيَا إِذَا كَمَلَتْ", "وَتَمَّ سُرُورُهَا خَذَلَتْ")]),
        (("مُفَاعَلْتُنْ", "", ""), MIZAN, [("أُعَاتِبُهَا وَآمُرُهَا", "فَتُغْضِبُنِي وَتَعْصِينِي")]),
    ]),
    ("الكامل", "تام", [MUTAFAILUN, MUTAFAILUN], E_MUTAFAILUN, [
        (E_MUTAFAILUN, MIZAN, [("إِنِّي لَأَجْبُنُ مِنْ فِرَاقِ أَحِبَّتِي", "وَتُحِسُّ نَفْسِي بِالحِمَامِ فَأَشْجُعُ")]),
        (("فَعِلَاتُنْ مَفْعُولُنْ", "", ""), MIZAN, [("أَمَعَ المَمَاتِ يَطِيبُ عَيْشُكَ يَا أَخِي", "هَيْهَاتَ لَيْسَ مَعَ المَمَاتِ يَطِيبُ")]),
        (E_FALUN, MIZAN, [("لِمَنِ الدِّيَارُ بِرَامَتَيْنِ فَعَاقِلٍ", "دَرَسَتْ وَغَيَّرَ رَسْمَهَا القَطْرُ")]),
    ]),
    ("الكامل", "تام", [MUTAFAILUN, MUTAFAILUN], E_FAILUN_SHORT, [
        (E_FAILUN_SHORT, MIZAN, [("وَحَلَاوَةُ الدُّنْيَا لِجَاهِلِهَا", "وَمَرَارَةُ الدُّنْيَا لِمَنْ عَقَلَا")]),
        (E_FALUN, MIZAN, [("فَكَّرْتُ فِي الدُّنْيَا وَجِدَّتِهَا", "فَإِذَا جَمِيعُ جَدِيدِهَا يَبْلَى")]),
    ]),
    ("الكامل", "مجزوء", [MUTAFAILUN], E_MUTAFAILUN, [
        (("مُتَفَاعِلَاتُنْ مُسْتَفْعِلَاتُنْ", "", "مُفَاعِلَاتُنْ مُفْتَعِلَاتُنْ"), MIZAN, [("وَإِذَا أَسَأْتَ كَمَا أَسَأْ", "تَ فَأَيْنَ فَضْلُكَ وَالمُرُوءَهْ")]),
        (("مُتَفَاعِلَانْ مُسْتَفْعِلَانْ", "", "مُفَاعِلَانْ مُفْتَعِلَانْ"), MIZAN, [("الظُّلْمُ يَصْرَعُ أَهْلَهُ", "وَالبَغْيُ مَصْرَعُهُ وَخِيمْ")]),
        (E_MUTAFAILUN, MIZAN, [("وَإِذَا افْتَقَرْتَ فَلَا تَكُنْ", "مُتَجَشِّعًا وَتَجَمَّلِ")]),
        (("فَعِلَاتُنْ مَفْعُولُنْ", "", ""), MIZAN, [("وَإِذَا هُمُو ذَكَرُوا الإِسَا", "ءَةَ أَكْثَرُوا الحَسَنَاتِ")]),
    ]),
    ("الهزج", "مجزوء", [MAFAILUN_HAZAJ], ("مَفَاعِيلُنْ", "", "مَفَاعِلُنْ"), [
        (("مَفَاعِيلُنْ", "", ""), MIZAN, [("هَزَجْنَا فِي أَغَانِيكُمْ", "وَشَاقَتْنَا مَعَانِيكُمْ")]),
        (E_FAULUN, MIZAN, [("وَمَا ظَهْرِي لِبَاغِي الضَّيْ", "مِ بِالظَّهْرِ الذَّلُولِ")]),
    ]),
    ("الرجز", "تام", [MUSTAFILUN_RAJAZ, MUSTAFILUN_RAJAZ], MUSTAFILUN_RAJAZ, [
        (MUSTAFILUN_RAJAZ, MIZAN, [("أَكْرِمْ بِهِ أَصْفَرَ رَاقَتْ صُفْرَتُهْ", "جَوَّابَ آفَاقٍ تَرَامَتْ سَفْرَتُهْ")]),
        (E_MAFULUN_KHABN, MIZAN, [("لَا خَيْرَ فِيمَنْ كَفَّ عَنَّا شَرَّهُ", "إِنْ كَانَ لَا يُرْجَى لِيَوْمِ الحَاجَهْ")]),
    ]),
    ("الرجز", "مجزوء", [MUSTAFILUN_RAJAZ], MUSTAFILUN_RAJAZ, [
        (MUSTAFILUN_RAJAZ, MIZAN, [("حَسْبِي بِعِلْمِي إِنْ نَفَعْ", "مَا الذُّلُّ إِلَّا فِي الطَّمَعْ")]),
    ]),
    ("الرمل", "تام", [FAILATUN, FAILATUN], E_FAILUN_KHABN, [
        (E_FAILATUN, MIZAN, [("إِنَّمَا الدُّنْيَا غُرُورٌ كُلُّهَا", "مِثْلُ لَمْعِ الآلِ فِي الأَرْضِ القِفَارِ")]),
        (E_FAILAN_KHABN, MIZAN, [("إِنَّمَا الدُّنْيَا غُرُورٌ كُلُّهَا", "مِثْلُ لَمْعِ الآلِ فِي الأَرْضِ القِفَارْ")]),
        (E_FAILUN_KHABN, MIZAN, [("لَا تَقُلْ أَصْلِي وَفَصْلِي دَائِبًا", "إِنَّمَا أَصْلُ الفَتَى مَا قَدْ حَصَلْ")]),
    ]),
    ("الرمل", "مجزوء", [FAILATUN], E_FAILATUN, [
        (("فَاعِلَاتَانْ فَعِلَاتَانْ", "", ""), MIZAN, [("يَا خَلِيلَيَّ ارْبَعَا وَاسْ", "تَخْبِرَا رَبْعًا بِعُسْفَانْ")]),
        (E_FAILATUN, MIZAN, [("كُلَّمَا أَبْصَرْتُ رَبْعًا", "خَالِيًا فَاضَتْ دُمُوعِي")]),
        (E_FAILUN_KHABN, MIZAN, [("قَلَّ مَنْ يَنْقَادُ لِلْحَقْ", "قِ وَمَنْ يُصْغِي لَهُ")]),
    ]),
    ("السريع", "تام", [MUSTAFILUN, MUSTAFILUN], E_FAILUN, [
        (E_FAILAN, MIZAN, [("قَدْ يُدْرِكُ المُبْطِئُ مِنْ حَظِّهِ", "وَالخَيْرُ قَدْ يَسْبِقُ جَهْدَ الحَرِيصْ")]),
        (E_FAILUN, MIZAN, [("مَنْ رُزِقَ العَقْلَ فَذُو نِعْمَةٍ", "آثَارُهَا وَاضِحَةٌ ظَاهِرَهْ")]),
        (E_FALUN, MIZAN, [("تَأَنَّ فِي الشَّيْءِ إِذَا رُمْتَهُ", "لِتُدْرِكَ الرُّشْدَ مِنَ الغَيِّ")]),
    ]),
    ("السريع", "تام", [MUSTAFILUN, MUSTAFILUN], E_FAILUN_SHORT, [
        (E_FAILUN_SHORT, MIZAN, [("سُبْحَانَ مَنْ لَا شَيْءَ يَعْدِلُهُ", "كَمْ مِنْ غَنِيٍّ عَيْشُهُ كَدِرُ")]),
        (E_FALUN, MIZAN, [("مَنْ أَصْبَحَتْ دُنْيَاهُ غَايَتَهُ", "كَيْفَ يَنَالُ الغَايَةَ القُصْوَى")]),
    ]),
    ("المنسرح", "تام", [MUSTAFILUN_MUNSARIH, MAFULATU], ("مُسْتَفْعِلُنْ مُفْتَعِلُنْ", "", "مُتَفْعِلُنْ مُتَعِلُنْ"), [
        (("مُفْتَعِلُنْ", "", ""), MIZAN, [
            ("إِنَّ ابْنَ زَيْدٍ لَا زَالَ مُسْتَعْمِلًا", "لِلْخَيْرِ يُفْشِي فِي مِصْرِهِ العُرُفَا"),
            ("لَا تَسْأَلِ المَرْءَ عَنْ خَلَائِقِهِ", "فِي وَجْهِهِ شَاهِدٌ مِنَ الخَبَرِ")]),
        (E_MAFULUN, MIZAN, [("مَا هَيَّجَ الشَّوْقَ مِنْ مُطَوَّقَةٍ", "قَامَتْ عَلَى بَانَةٍ تُغَنِّينَا")]),
    ]),
    ("الخفيف", "تام", [FAILATUN, MUSTAFI_LUN], E_FAILATUN, [
        (E_FAILATUN_TASHITH, MIZAN, [
            ("كَمْ كَرِيمٍ أَزْرَى بِهِ الدَّهْرُ يَوْمًا", "وَلَئِيمٍ تَسْعَى إِلَيْهِ الوُفُودُ"),
            ("لَيْسَ مَنْ مَاتَ فَاسْتَرَاحَ بِمَيْتٍ", "إِنَّمَا المَيْتُ مَيِّتُ الأَحْيَاءِ")]),
        (E_FAILUN_KHABN, MIZAN, [("لَيْتَ شِعْرِي هَلْ ثَمَّ هَلْ آتِيَنْهُمْ", "أَمْ يَحُولَنْ مِنْ دُونِ ذَاكَ الرَّدَى")]),
    ]),
    ("الخفيف", "تام", [FAILATUN, MUSTAFI_LUN], E_FAILUN_KHABN, [
        (E_FAILUN_KHABN, MIZAN, [("لَيْتَ شِعْرِي مَاذَا تَرَوْا فِي هَوىً", "قَادَكُمْ عَاجِلًا إِلَى رَمْسِهِ")]),
    ]),
    ("الخفيف", "مجزوء", [FAILATUN], ("مُسْتَفْعِلُنْ مُتَفْعِلُنْ", "", ""), [
        (("مُسْتَفْعِلُنْ مُتَفْعِلُنْ", "", ""), MIZAN, [("لَيْتَ شِعْرِي مَاذَا تَرَى", "أُمُّ عَمْرٍو فِي أَمْرِنَا")]),
        (E_FAULUN, MIZAN, [("كُلُّ خَطْبٍ إِنْ لَمْ تَكُو", "نُوا غَضِبْتُمْ يَسِيرُ")]),
    ]),
    ("المضارع", "مجزوء", [MAFAILUN_MUDARI], ("فَاعِلَاتُنْ", "", ""), [
        (("فَاعِلَاتُنْ", "", ""), MIZAN, [("وَقَفْنَا عَلَى الرِّجَالِ", "فَلَمْ نَلْقَ مِثْلَ زَيْدِ")]),
    ]),
    ("المقتضب", "مجزوء", [MAFULATU_MUQTADAB], ("مُفْتَعِلُنْ", "", ""), [
        (("مُفْتَعِلُنْ", "", ""), MIZAN, [("هَلْ لَدَيْكَ مِنْ فَرَجٍ", "مِنْ سِهَامِ غَيْبَتِهِمْ")]),
    ]),
    ("المجتث", "مجزوء", [MUSTAFI_LUN], E_FAILATUN, [
        (E_FAILATUN_TASHITH, MIZAN, [
            ("طُوبَى لِعَبْدٍ تَقِيٍّ", "لَمْ يَأْلُ فِي الخَيْرِ جُهْدَا"),
            ("لِمْ لَا يَعِي مَا أَقُولُ", "ذَا السَّيِّدُ المَأْمُولُ")]),
    ]),
    ("المتقارب", "تام", [FAULUN, FAULUN, FAULUN], ("فَعُولُنْ فَعَلْ", "", "فَعُولْ"), [
        (E_FAULUN, MIZAN, [("وَكُنَّا نَعُدُّكَ لِلنَّائِبَاتِ", "فَهَا نَحْنُ نَطْلُبُ مِنْكَ الأَمَانَا")]),
        (("فَعُولْ", "", ""), MIZAN, [("تَنَافَسُ فِي جَمْعِ مَالٍ حُطَامٍ", "وَكُلٌّ يَزُولُ وَكُلٌّ يَبِيدْ")]),
        (("فَعَلْ", "", ""), MIZAN, [("تَلَقَّ الأُمُورَ بِصَبْرٍ جَمِيلٍ", "وَصَدْرٍ رَحِيبٍ وَخَلِّ الحَرَجْ")]),
        (("فَعْ", "", ""), MIZAN, [("خَلِيلَيَّ عُوجَا عَلَى رَسْمِ دَارٍ", "خَلَتْ مِنْ سُلَيْمَى وَمِنْ مَيَّهْ")]),
    ]),
    ("المتقارب", "مجزوء", [FAULUN, FAULUN], ("فَعَلْ", "", ""), [
        (("فَعَلْ", "", ""), MIZAN, [("أَمِنْ دِمْنَةٍ أَقْفَرَتْ", "لِسَلْمَى بِذَاتِ الغَضَى")]),
        (("فَعْ", "", ""), MIZAN, [("تَعَفَّفْ وَلَا تَبْتَئِسْ", "فَمَا يُقْضَ يَأْتِيكَا")]),
    ]),
    ("المتدارك", "تام", [FAILUN_MUTADARIK] * 3, FAILUN_MUTADARIK, [
        (FAILUN_MUTADARIK, MIZAN, [
            ("لَمْ يَدَعْ مَنْ مَضَى لِلَّذِي قَدْ غَبَرْ", "فَضْلَ عِلْمٍ سِوَى أَخْذِهِ بِالأَثَرْ"),
            ("مَا لِي مَالٌ إِلَّا دِرْهَمْ", "أَوْ بِرْذَوْنِي ذَاكَ الأَدْهَمْ"),
            ("يَا لَيْلُ الصَّبُّ مَتَى غَدُهُ", "أَقِيَامُ السَّاعَةِ مَوْعِدُهُ")]),
    ]),
    ("المتدارك", "مجزوء", [FAILUN_MUTADARIK] * 2, ("فَاعِلُنْ فَعِلُنْ", "", "فَعْلُنْ"), [
        (("فَاعِلُنْ فَعِلُنْ", "", "فَعْلُنْ"), MIZAN, [("قِفْ عَلَى دَارِهِمْ وَابْكِيَنْ", "بَيْنَ أَطْلَالِهَا وَالدِّمَنْ")]),
        (("فَعِلَاتُنْ", "", "فَاعِلَاتُنْ"), MIZAN, [("دَارُ سُعْدَى بِشِحْرِ عُمَانِ", "قَدْ كَسَاهَا البِلَى المَلَوَانِ")]),
        (E_FAILAN, MIZAN, [("هَذِهِ دَارُهُمْ أَقْفَرَتْ", "أَمْ زَبُورٌ مَحَتْهَا الدُّهُورْ")]),
    ]),
]

# Forms with one half only. Two of their lines may also be typed side by side, both with the same ending.
SINGLE = [
    ("الرجز", "مشطور", [MUSTAFILUN_RAJAZ, MUSTAFILUN_RAJAZ], MUSTAFILUN_RAJAZ, f"{AHDA} ص ٤٩", ["الشِّعْرُ صَعْبٌ وَطَوِيلٌ سُلَّمُهْ"]),
    ("الرجز", "مشطور", [MUSTAFILUN_RAJAZ, MUSTAFILUN_RAJAZ], E_MAFULUN_KHABN, f"{AHDA} ص ٥٠", ["مَا أَكْثَرَ القُوتَ لِمَنْ يَمُوتُ"]),
    ("الرجز", "منهوك", [MUSTAFILUN_RAJAZ], MUSTAFILUN_RAJAZ, f"{AHDA} ص ٤٩", ["الحَمْدُ وَالنِّعْمَةُ لَكْ"]),
    ("السريع", "مشطور", [MUSTAFILUN, MUSTAFILUN], E_MAFULAN, f"{AHDA} ص ٥٨", ["وَمَنْزِلٍ مُسْتَوْحِشٍ رَثِّ الحَالْ"]),
    ("السريع", "مشطور", [MUSTAFILUN, MUSTAFILUN], E_MAFULUN, f"{AHDA} ص ٥٨", ["يَا صَاحِبَيْ رَحْلِي أَقِلَّا عَذْلِي"]),
    ("المنسرح", "منهوك", [MUSTAFILUN_MUNSARIH], E_MAFULAN, f"{AHDA} ص ٦٠", ["صَبْرًا بَنِي عَبْدِ الدَّارْ"]),
    ("المنسرح", "منهوك", [MUSTAFILUN_MUNSARIH], E_MAFULUN, f"{AHDA} ص ٦١", ["وَيْلُمِّ سَعْدٍ سَعْدَا"]),
]

# Pairs that only some books give, or only later poets use. They are never scored.
DISPUTED = [
    ("البسيط", [MUSTAFILUN, FAILUN], E_MAFULUN_KHABN, E_MUSTAFILUN),  # عتيق ص ٤٨-٤٩
    ("البسيط", [MUSTAFILUN, FAILUN], E_MAFULUN_KHABN, E_MAFULUN_KHABN),
    ("الرمل", [FAILATUN], E_FAILUN_KHABN, E_FAILUN_KHABN),  # أهدى سبيل ص ٥٥-٥٦
    ("الرجز", [MUSTAFILUN_RAJAZ], E_MAFULUN_KHABN, E_MAFULUN_KHABN),
    ("الرجز", [MUSTAFILUN_RAJAZ], MUSTAFILUN_RAJAZ, E_MAFULUN_KHABN),
    ("المقتضب", [("فَاعِلُنْ", "", "")], ("فَعَلْ", "", ""), ("فَعَلْ", "", "")),  # مال واحتجب، شوقي
]

KHARM = {"الطويل", "الوافر", "الهزج", "المتقارب", "المضارع"}
# al-muaqabah: a foot may not lose its last sakin when the next one loses its second
KAFF, KHABN = {"فَاعِلَاتُ", "فَعِلَاتُ", "مُسْتَفْعِلُ", "مُتَفْعِلُ"}, {"فَعِلَاتُنْ", "فَعِلَاتُ", "فَعِلُنْ", "مُتَفْعِلُنْ", "مُتَفْعِلُ", "فَعِلَانْ", "فَعِلَاتَانْ", "فَعُولُنْ"}
MUAQABAH = {"المديد", "الرمل", "الخفيف", "المجتث"}
GOOD, ACCEPTABLE, ANY = 0, 1, 2


def lengthen(bits: str) -> str:
    """A half that ends on a vowel is lengthened (الإشباع)."""
    return bits + "0" if bits.endswith("1") else bits


def beats(tafilat: tuple[str, ...]) -> str:
    return lengthen(kitabah_to_bits(" ".join(tafilat)))


def drop_last_vowel(half: str) -> str:
    return half.rstrip("\u064b\u064c\u064d\u064e\u064f\u0650")


def halves(bahr: str, hashw: list, ending: tuple, grade: int) -> list[tuple[str, ...]]:
    """Every half made of these feet, using the shapes up to this grade."""
    feet = [" ".join(foot[: grade + 1]).split() for foot in [*hashw, ending]]
    out = []
    for half in itertools.product(*feet):
        if grade < ANY and bahr in MUAQABAH and any(a in KAFF and b in KHABN for a, b in zip(half, half[1:])):
            continue
        # al-Khalil keeps the foot before فَعْ whole; al-Akhfash does not, so the other shape is not scored
        if grade < ANY and bahr == "المتقارب" and half[-1] == "فَعْ" and half[-2] != "فَعُولُنْ":
            continue
        out.append(half)
    return out


def all_pairs():
    """(bahr, form, hashw, arud, darb, kind) for every pair of endings the books give, at-tasri included."""
    for bahr, form, hashw, arud, adrub in ADRUB:
        for darb, _, _ in adrub:
            yield bahr, form, hashw, arud, darb, "pair"
            if darb != arud:
                yield bahr, form, hashw, darb, darb, "tasri"
    for bahr, form, hashw, darb, _, _ in SINGLE:
        yield bahr, form, hashw, darb, darb, "single"
    for bahr, hashw, arud, darb in DISPUTED:
        yield bahr, "", hashw, arud, darb, "disputed"


class Readings:
    """Which buhur can read a verse, by its beats alone."""

    def __init__(self, grade: int):
        self.sadr, self.ajuz, self.bahr = defaultdict(set), defaultdict(set), []
        for i, (bahr, _, hashw, arud, darb, kind) in enumerate(all_pairs()):
            self.bahr.append(bahr)
            if grade < ANY and kind == "disputed":
                continue
            for table, ending in ((self.sadr, arud), (self.ajuz, darb)):
                for half in halves(bahr, hashw, ending, grade):
                    bits = beats(half)
                    table[bits].add(i)
                    if grade == ANY and bahr in KHARM and bits.startswith("11"):
                        table[bits[1:]].add(i)

    def of(self, sadr: str | set[str], ajuz: str | set[str]) -> set[str]:
        """The buhur that read this verse. A half may come with more than one possible reading."""
        one, two = (
            set().union(*(table.get(b, set()) for b in ({half} if isinstance(half, str) else half)))
            for table, half in ((self.sadr, sadr), (self.ajuz, ajuz))
        )
        return {self.bahr[i] for i in one & two}


def pick(rng: random.Random, sadrs: list, ajuzs: list, limit: int) -> list[tuple]:
    """All pairs when they are few, else a fixed random choice of them."""
    total = len(sadrs) * len(ajuzs)
    chosen = range(total) if total <= limit else sorted(rng.sample(range(total), limit))
    return [(sadrs[n // len(ajuzs)], ajuzs[n % len(ajuzs)]) for n in chosen]


def name(ending: tuple) -> str:
    return ending[0].split()[0]


class Score:
    def __init__(self, font: Path, show: int):
        self.font, self.reader, self.show = HarfBuzzPoetryEvaluator(font), BeatReader(font), show
        self.totals: dict[str, list[int]] = {}

    def beats(self, half: str) -> set[str]:
        """The beats of a half. A pronoun ه or an unmarked letter at its end has two: lengthened or quiet."""
        buf = hb.Buffer()
        buf.add_str(half)
        buf.guess_segment_properties()
        hb.shape(self.reader.hb_font, buf)
        names = [self.reader.order[i.codepoint] for i in reversed(buf.glyph_infos)]
        bits = "".join({"pk_b0": "0", "pk_b1": "1"}.get(n, "") for n in names)
        return {bits + "10", bits + "0"} if "pk_he_ha" in names else {lengthen(bits)}

    def answer(self, sadr: str, ajuz: str | None) -> str | None:
        """The bahr the font names, or None when it marks the verse."""
        got = self.font.eval_single_hemistich(sadr) if ajuz is None else self.font.eval_two_hemistich_bayt(sadr, ajuz)
        return METER_EN_TO_AR.get(got[1], got[1]) if got[0] else None

    def group(self, part: str, title: str, cases: list[tuple[str, str | None, set[str]]]):
        """cases: (sadr, ajuz, buhur that are a right answer); an empty set means it has to be marked."""
        if not cases:
            return
        wrong = []
        for sadr, ajuz, buhur in cases:
            got = self.answer(sadr, ajuz)
            if (got in buhur) if buhur else (got is None):
                continue
            wrong.append((sadr, ajuz, got))
        total = self.totals.setdefault(part, [0, 0])
        total[0] += len(cases) - len(wrong)
        total[1] += len(cases)
        print(f"  {len(cases) - len(wrong):4d}/{len(cases):<4d} {title}")
        for sadr, ajuz, got in wrong[: self.show]:
            print(f"             {sadr}{' * ' + ajuz if ajuz else ''}  -> {got or 'مكسور'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--font", type=Path, default=ROOT / "dist/PoetryKitab.ttf")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--per-pair", type=int, default=60, help="verses to make for each pair of endings")
    ap.add_argument("--show", type=int, default=1, help="wrong answers to print per line")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    score = Score(args.font, args.show)
    possible, sound = Readings(ANY), Readings(ACCEPTABLE)

    unmarked = []
    print("PART 1: EXAMPLE VERSES OF THE BOOKS")
    for bahr, form, hashw, arud, adrub in ADRUB:
        for darb, _, verses in adrub:
            for sadr, ajuz in verses:
                got = score.beats(sadr), score.beats(ajuz)
                fits = bahr in possible.of(*got)
                title = f"{bahr} {form}: {name(arud)} / {name(darb)}" + ("" if fits else f"   (read as {sorted(got[0])} {sorted(got[1])})")
                score.group("Book verses", title, [(sadr, ajuz, {bahr} | sound.of(*got))])
                if (short := (drop_last_vowel(sadr), drop_last_vowel(ajuz))) != (sadr, ajuz):
                    unmarked.append((*short, {bahr} | sound.of(*got)))
    for bahr, form, hashw, darb, _, lines in SINGLE:
        for line in lines:
            got = score.beats(line)
            fits = {b for b, f, h, d, _, _ in SINGLE if got & {beats(x) for x in halves(b, h, d, ANY)}}
            title = f"{bahr} {form}: {name(darb)}" + ("" if bahr in fits else f"   (read as {sorted(got)})")
            score.group("Book verses", title, [(line, None, fits | {bahr})])

    score.group("Book verses, last vowel not typed", "Last vowel not typed", unmarked)

    def verses(bahr, hashw, arud, darb, grade):
        sadrs, ajuzs = halves(bahr, hashw, arud, grade), halves(bahr, hashw, darb, grade)
        if grade == ACCEPTABLE:  # only the verses that part 2 does not have
            good = set(halves(bahr, hashw, arud, GOOD)), set(halves(bahr, hashw, darb, GOOD))
            pairs = [(s, a) for s, a in pick(rng, sadrs, ajuzs, args.per_pair * 3) if not (s in good[0] and a in good[1])]
            pairs = pairs[: args.per_pair]
        else:
            pairs = pick(rng, sadrs, ajuzs, args.per_pair)
        return [(" ".join(s), " ".join(a), {bahr} | sound.of(beats(s), beats(a))) for s, a in pairs]

    for part, heading, grade, kinds in (
        ("Endings that go together", "PART 2: EVERY ARUD WITH ITS ADRUB", GOOD, ("pair",)),
        ("At-tasri", "PART 3: AT-TASRI", GOOD, ("tasri", "single")),
    ):
        print(f"\n{heading}")
        for bahr, form, hashw, arud, darb, kind in all_pairs():
            if kind in kinds:
                score.group(part, f"{bahr} {form}: {name(arud)} / {name(darb)}", verses(bahr, hashw, arud, darb, grade))

    print("\nPART 4: HALVES THAT DO NOT GO TOGETHER")
    shapes = defaultdict(dict)  # bahr -> (feet of the hashw, name of the ending) -> halves
    for bahr, form, hashw, arud, darb, kind in all_pairs():
        if kind != "disputed":
            for ending in (arud, darb):
                for half in halves(bahr, hashw, ending, GOOD):
                    shapes[bahr].setdefault((len(hashw), half[-1]), {})[half] = None

    def clashing(sadrs, ajuzs):
        pairs = pick(rng, list(sadrs), list(ajuzs), args.per_pair)
        return [(" ".join(s), " ".join(a), set()) for s, a in pairs if not possible.of(beats(s), beats(a))]

    for bahr, ends in shapes.items():
        for same, label in ((True, "Endings that clash"), (False, "Halves of different length")):
            for (n, e), sadrs in ends.items():
                for (m, f), ajuzs in ends.items():
                    if (n == m) is same:
                        score.group(label, f"{bahr}: {e} / {f}" + ("" if same else f" ({n + 1} / {m + 1} feet)"), clashing(sadrs, ajuzs))
    for one, two in itertools.permutations(shapes, 2):
        sadrs = [h for group in shapes[one].values() for h in group]
        ajuzs = [h for group in shapes[two].values() for h in group]
        score.group("Two buhur", f"{one} / {two}", clashing(sadrs, ajuzs))

    print("\nPART 5: WITH AN ACCEPTABLE ZIHAF")
    for bahr, form, hashw, arud, darb, kind in all_pairs():
        if kind == "pair":
            score.group("Acceptable zihafat", f"{bahr} {form}: {name(arud)} / {name(darb)}", verses(bahr, hashw, arud, darb, ACCEPTABLE))

    print()
    for part, (ok, total) in score.totals.items():
        print(f"{part}: {ok}/{total} ({100 * ok / total:.1f}%)")


if __name__ == "__main__":
    main()
