#!/usr/bin/env python3
"""Compile PoetryKitab: a pure-OpenType Arabic prosody & broken-meter detection font.

Compiles the complete Al-Khalil 16-meter finite-state engine (arud_engine.py) 1:1 into
Kitab-Regular's OpenType GSUB + GDEF + COLR/CPAL tables — zero JavaScript required.

Outputs:
  - dist/PoetryKitab.ttf
  - dist/PoetryKitab.woff2
  - dist/build_stats.json

OpenType user controls:
  - Default: Live meter badges (all 16 classical meters) + red wavy underline & 'مكسور' on broken verses
  - ss01:    Underline only (hides all badges, keeps red wavy underline on broken hemistichs)
  - ss02:    Writer alert mode (silent on sound verses, shows red wavy underline + 'مكسور' only when broken)
  - ss03:    Raw Kitab (disables all prosody marks & badges)
  - CPAL:    Palette 0 = Light warm paper, Palette 1 = Dark mode
"""
from __future__ import annotations

import io
import itertools
import json
import math
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

import uharfbuzz as hb
from fontTools.colorLib.builder import buildCOLR, buildCPAL
from fontTools.otlLib.builder import buildCoverage, buildLookup
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib.tables._g_l_y_f import Glyph

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from arud_engine import (
    ALLAH_WORDS,
    ARABIC_LETTERS,
    HIDDEN_ALIF_EXACT,
    LONG_VOWEL_LETTERS,
    METER_EN_TO_AR,
    NO_PREFIX_SPECIAL,
    SINGLE_LAM_REL,
    SUN_LETTERS,
    base_meter,
    clashing_half,
    common_submeters,
    form_of,
    build_exact_dfa,
    build_submeter_languages,
    special_mark_limits,
)
from gsub_helpers import (
    build_chunked_chain_subtables,
    make_chain_fmt2_subtable,
    make_mult_lookup,
    make_single_lookup,
    shift_gsub_lookups,
)


def wrap_extension_lookup(subtables, flags: int = 0, markFilterSet: int | None = None):
    exts = []
    for st in subtables:
        ext = ot.ExtensionSubst()
        ext.Format = 1
        ext.ExtSubTable = st
        exts.append(ext)
    return buildLookup(exts, flags=flags, markFilterSet=markFilterSet)

FONT_VERSION = "1.100"
KITAB_SRC = ROOT / "base/Kitab-Regular.woff2"
UI_FONT_SRC = ROOT / "web/fonts/IBMPlexSansArabic-SemiBold.woff2"

assert len(ARABIC_LETTERS) == 36 and len(set(ARABIC_LETTERS)) == 36
LETTER_TO_IDX = {ch: i for i, ch in enumerate(ARABIC_LETTERS)}

METERS_LIST = list(METER_EN_TO_AR.keys())  # 16 canonical classical meters
METER_TO_IDX = {m: i for i, m in enumerate(METERS_LIST)}

IGNORE_MARKS = 0x0008
FLAG_PROSODY = 0x0002 | 0x0004 | 0x0010  # IGNORE_BASE_GLYPHS | IGNORE_LIGATURES | USE_MARK_FILTERING_SET
FLAG_MFS_ONLY = 0x0010                   # USE_MARK_FILTERING_SET (keeps bases visible!)

# Diacritic tag categories per letter (10 tags x 36 letters = 360 temporary base glyphs)
TAG_BARE = 0
TAG_FATHA = 1
TAG_DAMMA = 2
TAG_KASRA = 3
TAG_TAN_F = 4
TAG_TAN_DK = 5
TAG_SUKUN = 6
TAG_SHADDA = 7
TAG_SH_TAN = 8
TAG_DAGGER = 9
N_TAGS = 10

TAG_NAMES = ["bare", "fat", "dam", "kas", "tanf", "tandk", "suk", "sh", "shtan", "dag"]

WAVE_WIDTHS = [180, 320, 460, 620, 780, 960, 1160, 1380, 1620, 1880, 2240]


# ---------------------------------------------------------------------------
# Visual Glyph Builders (COLR v0 Waves & Centered Arabic Meter Badges)
# ---------------------------------------------------------------------------
def make_wave_glyph(width: int, y_mid: int = -740, amp: int = 50, thick: int = 58, period: int = 230) -> Glyph:
    """Build a crisp sinusoidal red wavy underline spanning [0, width] cleanly below Kitab descenders."""
    pen = TTGlyphPen(None)
    n_steps = max(4, int(round(width / (period / 6))))
    xs = [round(width * i / n_steps) for i in range(n_steps + 1)]
    pts_top, pts_bot = [], []
    for x in xs:
        y = y_mid + round(amp * math.sin(2.0 * math.pi * x / period))
        pts_top.append((x, y + thick // 2))
        pts_bot.append((x, y - thick // 2))
    pen.moveTo(pts_top[0])
    for pt in pts_top[1:]:
        pen.lineTo(pt)
    for pt in reversed(pts_bot):
        pen.lineTo(pt)
    pen.closePath()
    return pen.glyph()


def make_rounded_rect_glyph(x0: int, y0: int, x1: int, y1: int, r: int = 160) -> Glyph:
    r = min(r, (x1 - x0) // 2, (y1 - y0) // 2)
    pen = TTGlyphPen(None)
    pen.moveTo((x0 + r, y0))
    pen.lineTo((x1 - r, y0))
    pen.qCurveTo((x1, y0), (x1, y0 + r))
    pen.lineTo((x1, y1 - r))
    pen.qCurveTo((x1, y1), (x1 - r, y1))
    pen.lineTo((x0 + r, y1))
    pen.qCurveTo((x0, y1), (x0, y1 - r))
    pen.lineTo((x0, y0 + r))
    pen.qCurveTo((x0, y0), (x0 + r, y0))
    pen.closePath()
    return pen.glyph()


def build_badge_layers(ui_font: TTFont, ui_hb_font: hb.Font, text: str, target_upm: int):
    """Shape Arabic label text via uharfbuzz and build pixel-centered COLR v0 pill (bg, fg, advance)."""
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(ui_hb_font, buf)
    infos = buf.glyph_infos
    pos = buf.glyph_positions
    ui_upm = ui_font["head"].unitsPerEm
    scale = (target_upm / ui_upm) * 0.39
    gset = ui_font.getGlyphSet()
    gorder = ui_font.getGlyphOrder()

    cx, cy = 0.0, 0.0
    recs = []
    bpen = BoundsPen(gset)
    for info, p in zip(infos, pos):
        gname = gorder[info.codepoint]
        rec = DecomposingRecordingPen(gset)
        gset[gname].draw(rec)
        if rec.value:
            dx = (cx + p.x_offset) * scale
            dy = (cy + p.y_offset) * scale
            recs.append((rec, dx, dy))
            rec.replay(TransformPen(bpen, (scale, 0, 0, scale, dx, dy)))
        cx += p.x_advance
        cy += p.y_advance

    xmin, ymin, xmax, ymax = bpen.bounds
    ink_w = xmax - xmin
    ink_h = ymax - ymin

    pad_x = int(target_upm * 0.16)
    pill_h = int(target_upm * 0.56)
    pill_w = max(int(round(ink_w)) + 2 * pad_x, int(target_upm * 0.95))
    margin_l = int(target_upm * 0.08)
    margin_r = int(target_upm * 0.28)  # comfortable separation from preceding Arabic hemistich (RTL)

    px0 = margin_l
    px1 = px0 + pill_w
    pill_y0 = int(target_upm * 0.02)
    pill_y1 = pill_y0 + pill_h
    adv = px1 + margin_r

    # Center text ink precisely inside [px0..px1] and [pill_y0..pill_y1]!
    shift_x = (px0 + px1) / 2.0 - (xmin + xmax) / 2.0
    shift_y = (pill_y0 + pill_y1) / 2.0 - (ymin + ymax) / 2.0

    bg_glyph = make_rounded_rect_glyph(px0, pill_y0, px1, pill_y1, r=int(pill_h * 0.45))

    fg_pen = TTGlyphPen(None)
    for rec, dx, dy in recs:
        rec.replay(TransformPen(fg_pen, (scale, 0, 0, scale, dx + shift_x, dy + shift_y)))
    fg_glyph = fg_pen.glyph()
    return bg_glyph, fg_glyph, adv


def make_rev8_lookup(gmap: dict[str, int], mapping: dict[str, str], la_glyphs: list[str], flags: int = 0, mfs: int | None = None):
    """Build ReverseChainSingleSubst (LookupType 8) wrapped cleanly."""
    st = ot.ReverseChainSingleSubst()
    st.Format = 1
    pairs = sorted(mapping.items(), key=lambda kv: gmap[kv[0]])
    st.Coverage = buildCoverage([p[0] for p in pairs], gmap)
    st.BacktrackCoverage = []
    st.LookAheadCoverage = [buildCoverage(la_glyphs, gmap)]
    st.Substitute = [p[1] for p in pairs]
    return buildLookup([st], flags=flags, markFilterSet=mfs)


def compute_min_depths(dfa) -> list[int]:
    """Shortest bit-string length reaching each DFA state from state 0."""
    n = len(dfa.transitions)
    dist = [999] * n
    dist[0] = 0
    q = deque([0])
    while q:
        s = q.popleft()
        d = dist[s] + 1
        for nxt in dfa.transitions[s]:
            if d < dist[nxt]:
                dist[nxt] = d
                q.append(nxt)
    return dist


def compute_subset_avg_lens(submeter_langs: dict[str, set[str]], dfa) -> dict[int, float]:
    """Average bit-length of valid patterns matching each accept subset ID (used for mismatch side selection).
    The endings of a form share one average, so splitting them does not change which half is marked."""
    def whole(subs):
        return frozenset(form_of(sm) for sm in subs)

    str_to_subs: dict[str, set[str]] = defaultdict(set)
    for sm, ss in submeter_langs.items():
        for s in ss:
            str_to_subs[s].add(sm)
    lens = defaultdict(list)
    for bits, subs in str_to_subs.items():
        lens[whole(subs)].append(len(bits))
    for subs in dfa.subset_list:  # open ends join two subsets
        if whole(subs) not in lens:
            lens[whole(subs)] = [len(bits) for bits, one in str_to_subs.items() if whole(one) & whole(subs)]
    return {sid: sum(lens[whole(subs)]) / len(lens[whole(subs)]) for subs, sid in dfa.subset_to_id.items()}


def update_name_table(font: TTFont, family: str, full_name: str, ps_name: str, version_str: str):
    nt = font["name"]
    for rec in list(nt.names):
        if rec.nameID in (1, 3, 4, 6, 16):
            if rec.nameID in (1, 16):
                val = family
            elif rec.nameID == 4:
                val = full_name
            elif rec.nameID == 6:
                val = ps_name
            elif rec.nameID == 3:
                val = f"{version_str};{ps_name}"
            rec.string = val.encode(rec.getEncoding())
        elif rec.nameID == 5:
            rec.string = f"Version {version_str}".encode(rec.getEncoding())


def compile_poetry_font():
    t0 = time.time()
    print("1. Building exact 16-meter Al-Khalil Hopcroft DFA...")
    sub_langs = build_submeter_languages()
    dfa = build_exact_dfa(sub_langs)
    n_states = len(dfa.transitions)
    n_subsets = len(dfa.subset_list)
    min_depths = compute_min_depths(dfa)
    avg_lens = compute_subset_avg_lens(sub_langs, dfa)
    print(f"   DFA: {n_states} states, {n_subsets} accept subsets, dead={dfa.dead_state}")

    print("2. Loading Kitab-Regular base font + IBM Plex Sans Arabic badge contours...")
    font = TTFont(str(KITAB_SRC))
    font.flavor = None
    upm = font["head"].unitsPerEm
    ui_font = TTFont(str(UI_FONT_SRC))
    ui_font.flavor = None
    b_ui = io.BytesIO()
    ui_font.save(b_ui)
    ui_hb_font = hb.Font(hb.Face(hb.Blob(b_ui.getvalue())))

    glyf = font["glyf"]
    hmtx = font["hmtx"]
    gdef = font["GDEF"].table
    cmap = font.getBestCmap()

    # Ensure ALL existing non-mark/non-ligature glyphs have GDEF Class 1 (Base)
    # so IGNORE_BASE_GLYPHS skips space, punctuation, digits, Latin cleanly!
    cls_defs = gdef.GlyphClassDef.classDefs
    for gn in font.getGlyphOrder():
        if gn not in cls_defs or cls_defs[gn] == 0:
            cls_defs[gn] = 1

    # Capture original Kitab glyph list for width-bucket wave assignment later
    orig_kitab_base_glyphs = [gn for gn in font.getGlyphOrder() if cls_defs.get(gn) in (1, 2)]

    # Nominal Kitab glyphs for the 36 Arabic letters
    A = [cmap[ord(ch)] for ch in ARABIC_LETTERS]
    sp_g = cmap[ord(" ")]
    # Delimiter glyphs that separate hemistichs on a single line (besides 2+ spaces!)
    delim_chars = ["*", "/", "|", "\u2014", "\u2013", "\u2022", "\u2026", "\t", "\u060c", ".", ":", ";", "\u061b", "!", "?", "\u061f", "(", ")", "[", "]", "\u00ab", "\u00bb"]
    delim_glyphs = sorted({cmap[ord(c)] for c in delim_chars if ord(c) in cmap})
    tatweel_g = cmap.get(0x0640)
    dagger_g = cmap.get(0x0670)

    orig_glyph_order = list(font.getGlyphOrder())
    new_glyph_names = []
    def add_glyph(name: str, glyph: Glyph, adv: int = 0, lsb: int | None = None, gdef_class: int = 3):
        new_glyph_names.append(name)
        glyf.glyphs[name] = glyph
        if lsb is None:
            if glyph.numberOfContours != 0:
                glyph.recalcBounds(glyf)
                lsb = int(glyph.xMin)
            else:
                lsb = 0
        hmtx[name] = (adv, lsb)
        cls_defs[name] = gdef_class

    # --- Add temporary Base glyphs (GDEF Class 1) ---
    # T[tag][letter_idx]: 10 x 36 = 360 glyphs
    T = [[""] * 36 for _ in range(N_TAGS)]
    for ti in range(N_TAGS):
        for li in range(36):
            gn = f"pk_t_{TAG_NAMES[ti]}_{li}"
            T[ti][li] = gn
            add_glyph(gn, Glyph(), 0, 0, 1)

    # DONE[li]: 36 glyphs (completed Arabic letter, restored to A[li] in Pass 6)
    DONE = []
    for li in range(36):
        gn = f"pk_done_{li}"
        DONE.append(gn)
        add_glyph(gn, Glyph(), 0, 0, 1)

    # Special temporary base glyphs
    ALIF_WASL_START = "pk_alif_wasl_s"
    ALIF_WASL_MID = "pk_alif_wasl_m"
    MADD_A = "pk_madd_a"
    MADD_Y_MAQ = "pk_madd_ymaq"
    MADD_W = "pk_madd_w"
    MADD_Y = "pk_madd_y"
    SP_WORD = "pk_sp_word"
    FORCE_10 = [f"pk_f10_{li}" for li in range(36)]
    FORCE_SIL = [f"pk_fsil_{li}" for li in range(36)]
    DONE_WASL_A = "pk_done_wasl_a"
    DONE_PLURAL_A = "pk_done_pl_a"
    DONE_TAN_ALIF = "pk_done_tana"
    DONE_TAN_YMAQ = "pk_done_tany"
    for gn in [ALIF_WASL_START, ALIF_WASL_MID, MADD_A, MADD_Y_MAQ, MADD_W, MADD_Y, SP_WORD, DONE_WASL_A, DONE_PLURAL_A, DONE_TAN_ALIF, DONE_TAN_YMAQ]:
        add_glyph(gn, Glyph(), 0, 0, 1)
    for li in range(36):
        add_glyph(FORCE_10[li], Glyph(), 0, 0, 1)
        add_glyph(FORCE_SIL[li], Glyph(), 0, 0, 1)

    # --- Add invisible Prosody/DFA Mark glyphs (GDEF Class 3) ---
    Q = [f"pk_q_{s}" for s in range(n_states)]
    for gn in Q:
        add_glyph(gn, Glyph(), 0, 0, 3)

    B0, B1, B1_HA, NOOP = "pk_b0", "pk_b1", "pk_b1_ha", "pk_noop"
    HE, HE_HA, HE_WY, HE_WA, SEP = "pk_he", "pk_he_ha", "pk_he_wy", "pk_he_wa", "pk_sep"
    RES_BRK, RES_SHORT, RES_HIDE = "pk_res_brk", "pk_res_short", "pk_res_hide"
    ERR_FLAG, BLANK = "pk_err", "pk_blank"
    SUB = [""] + [f"pk_sub_{sid}" for sid in range(1, n_subsets + 1)]
    RES_M = [f"pk_res_m_{mi}" for mi in range(len(METERS_LIST))]

    for gn in [B0, B1, B1_HA, NOOP, HE, HE_HA, HE_WY, HE_WA, SEP, RES_BRK, RES_SHORT, RES_HIDE, ERR_FLAG, BLANK] + SUB[1:] + RES_M:
        add_glyph(gn, Glyph(), 0, 0, 3)

    # --- Add visual COLR v0 Waves & Badges ---
    # Make wave slightly tighter beneath Kitab kasras (-640, crisp visible squiggle)
    colr_map = {}
    WAVE_G = {}
    for w in WAVE_WIDTHS:
        g_lyr = f"pk_wave_{w}_lyr"
        g_mk = f"pk_wave_{w}"
        wg = make_wave_glyph(w, y_mid=-640, amp=52, thick=60, period=220)
        add_glyph(g_lyr, wg, 0, None, 3)
        add_glyph(g_mk, wg, 0, None, 3)
        colr_map[g_mk] = [(g_lyr, 0)]  # Palette index 0 = Crimson
        WAVE_G[w] = g_mk

    BADGE_M = {}
    for m in METERS_LIST:
        bg_g, fg_g, adv = build_badge_layers(ui_font, ui_hb_font, METER_EN_TO_AR[m], upm)
        add_glyph(f"pk_badge_{m}_bg", bg_g, adv, None, 1)
        add_glyph(f"pk_badge_{m}_fg", fg_g, adv, None, 1)
        add_glyph(f"pk_badge_{m}", fg_g, adv, None, 1)
        colr_map[f"pk_badge_{m}"] = [(f"pk_badge_{m}_bg", 2), (f"pk_badge_{m}_fg", 3)]
        BADGE_M[m] = f"pk_badge_{m}"

    bg_g, fg_g, adv = build_badge_layers(ui_font, ui_hb_font, "مكسور", upm)
    add_glyph("pk_badge_broken_bg", bg_g, adv, None, 1)
    add_glyph("pk_badge_broken_fg", fg_g, adv, None, 1)
    add_glyph("pk_badge_broken", fg_g, adv, None, 1)
    colr_map["pk_badge_broken"] = [("pk_badge_broken_bg", 1), ("pk_badge_broken_fg", 0)]

    # Finalize glyph order BEFORE building coverages!
    assert len(new_glyph_names) == len(set(new_glyph_names)), "Duplicate new glyph names!"
    full_order = orig_glyph_order + new_glyph_names
    font.setGlyphOrder(full_order)
    glyf.glyphOrder = full_order
    gmap = font.getReverseGlyphMap()

    # Build COLR v0 + CPAL (Palette 0 = Light Paper, Palette 1 = Dark Mode)
    palettes = [
        [  # Palette 0: Light warm paper
            (0.79, 0.16, 0.16, 1.0),  # 0: Crimson error wave & badge fg (#C92929)
            (0.99, 0.90, 0.90, 1.0),  # 1: Soft rose error badge bg (#FCE6E6)
            (0.89, 0.96, 0.93, 1.0),  # 2: Soft mint meter badge bg (#E3F5ED)
            (0.08, 0.42, 0.33, 1.0),  # 3: Deep emerald meter badge fg (#146B54)
        ],
        [  # Palette 1: Dark mode
            (1.00, 0.44, 0.44, 1.0),  # 0: Bright coral red (#FF7070)
            (0.32, 0.13, 0.14, 1.0),  # 1: Deep crimson badge bg (#522124)
            (0.11, 0.25, 0.21, 1.0),  # 2: Deep teal badge bg (#1C4036)
            (0.40, 0.85, 0.69, 1.0),  # 3: Bright mint badge fg (#66D9B0)
        ],
    ]
    font["CPAL"] = buildCPAL(palettes)
    font["COLR"] = buildCOLR(colr_map)

    # --- Build GDEF MarkGlyphSetsDef ---
    # MFS 0 (PROSODY_SET): Q + bits + end markers + SEP + results (used by DFA & bit post-passes!)
    mfs_prosody = Q + [B0, B1, B1_HA, HE, HE_HA, HE_WY, HE_WA, SEP, RES_BRK, RES_SHORT, RES_HIDE] + SUB[1:] + RES_M
    # MFS 1 (RESULT_SET): ONLY results + SEP (used by two-hemistich compatibility pass!)
    mfs_result = SUB[1:] + [RES_BRK, RES_SHORT, RES_HIDE, SEP] + RES_M
    # MFS 2 (PROP_SET): Q + NOOP + ERR_FLAG + RES_BRK + blockers (SEP, RES_M, RES_HIDE, RES_SHORT, SUB)
    mfs_prop = Q + [NOOP, ERR_FLAG, RES_BRK, SEP, RES_HIDE, RES_SHORT] + SUB[1:] + RES_M
    # MFS 3 (ERR_SET): ONLY ERR_FLAG (used in post-rlig calt to dedup & pick width-matched waves!)
    mfs_err = [ERR_FLAG]
    # MFS 4 (PASS0_MARKS): user diacritics + tatweel (for Pass 0 tagging while ignoring unrelated marks)
    user_mark_glyphs = [cmap[cp] for cp in (0x064B, 0x064C, 0x064D, 0x064E, 0x064F, 0x0650, 0x0651, 0x0652) if cp in cmap]
    if dagger_g:
        user_mark_glyphs.append(dagger_g)
    # MFS 5 (HE_SHIFT_SET): HE, HE_HA + user_mark_glyphs (used to shift HE/HE_HA AFTER trailing user marks)
    mfs_he_shift = [HE, HE_HA] + user_mark_glyphs
    # MFS 6 (HE_SILENT_SET): HE + NOOP (used to shift HE past trailing silent ا/ى like نَدًى, دَارًا, قَالُوا!)
    mfs_he_silent = [HE, NOOP]
    # MFS 7 (OPEN_END_SET): bits + HE + user marks (used to tell an unmarked last letter from a marked one!)
    mfs_open_end = [B0, B1, HE] + user_mark_glyphs

    mgs = ot.MarkGlyphSetsDef()
    mgs.MarkSetTableFormat = 1
    mgs.Coverage = [
        buildCoverage(mfs_prosody, gmap),      # 0: PROSODY_SET
        buildCoverage(mfs_result, gmap),       # 1: RESULT_SET
        buildCoverage(mfs_prop, gmap),         # 2: PROP_SET
        buildCoverage(mfs_err, gmap),          # 3: ERR_SET
        buildCoverage(user_mark_glyphs, gmap), # 4: USER_DIAC_SET
        buildCoverage(mfs_he_shift, gmap),     # 5: HE_SHIFT_SET
        buildCoverage(mfs_he_silent, gmap),    # 6: HE_SILENT_SET
        buildCoverage(mfs_open_end, gmap),     # 7: OPEN_END_SET
    ]
    # Keep Kitab's own mark sets after ours: its GSUB/GPOS lookups still point at them
    base = len(mgs.Coverage)
    mgs.Coverage += gdef.MarkGlyphSetsDef.Coverage
    for tag in ("GSUB", "GPOS"):
        for lk in font[tag].table.LookupList.Lookup:
            if lk.LookupFlag & 0x0010:  # USE_MARK_FILTERING_SET
                lk.MarkFilteringSet += base
    gdef.MarkGlyphSetsDef = mgs
    if gdef.Version < 0x00010002:
        gdef.Version = 0x00010002

    # -----------------------------------------------------------------------
    # Build GSUB Lookups (Prepended to ccmp before Kitab's L01!)
    # -----------------------------------------------------------------------
    print(f"3. Compiling OpenType GSUB prosody pipeline + {n_states}-state DFA...")
    lookups = []
    ccmp_main = []

    def add_helper(lk) -> int:
        idx = len(lookups)
        lookups.append(lk)
        return idx

    def add_ccmp(lk) -> int:
        idx = len(lookups)
        lookups.append(lk)
        ccmp_main.append(idx)
        return idx

    # Helper: map ANY temporary base glyph of letter li -> DONE[li] + marks!
    all_temp_to_li: dict[str, int] = {}
    for ti in range(N_TAGS):
        for li in range(36):
            all_temp_to_li[T[ti][li]] = li
    for li in range(36):
        all_temp_to_li[FORCE_10[li]] = li
        all_temp_to_li[FORCE_SIL[li]] = li
    all_temp_to_li[ALIF_WASL_START] = LETTER_TO_IDX["ا"]
    all_temp_to_li[ALIF_WASL_MID] = LETTER_TO_IDX["ا"]
    all_temp_to_li[MADD_A] = LETTER_TO_IDX["ا"]
    all_temp_to_li[MADD_Y_MAQ] = LETTER_TO_IDX["ى"]
    all_temp_to_li[MADD_W] = LETTER_TO_IDX["و"]
    all_temp_to_li[MADD_Y] = LETTER_TO_IDX["ي"]

    # Common bit-emission helper lookups (applied to ANY non-DONE temporary base glyph!)
    EMIT_PATTERNS = {
        "": [NOOP],
        "0": [B0],
        "1": [B1],
        "01": [B0, B1],
        "10": [B1, B0],
        "11": [B1, B1],
        "010": [B0, B1, B0],
        "011": [B0, B1, B1],
        "101": [B1, B0, B1],
        "100": [B1, B0, B0],
        "110": [B1, B1, B0],
        "0101": [B0, B1, B0, B1],
        "0100": [B0, B1, B0, B0],
        "b1_ha": [B1_HA],
        "he_ha": [NOOP, HE_HA],
        "he_wy": [NOOP, HE_WY],
        "he_wa": [NOOP, HE_WA],
    }
    emit_lk = {}
    for pat, mks in EMIT_PATTERNS.items():
        emit_lk[pat] = add_helper(make_mult_lookup({g: [DONE[li]] + mks for g, li in all_temp_to_li.items()}))

    # Specialized emit helpers for DONE_PLURAL_A / DONE_TAN_ALIF / DONE_TAN_YMAQ
    lk_emit_pl_a = add_helper(make_mult_lookup({T[TAG_BARE][LETTER_TO_IDX["ا"]]: [DONE_PLURAL_A, NOOP]}))
    lk_emit_tana_0 = add_helper(make_mult_lookup({T[TAG_TAN_F][LETTER_TO_IDX["ا"]]: [DONE_TAN_ALIF, B0]}))
    lk_emit_tana_1 = add_helper(make_mult_lookup({T[TAG_TAN_F][LETTER_TO_IDX["ا"]]: [DONE_TAN_ALIF, B1]}))
    lk_emit_tany_0 = add_helper(make_mult_lookup({T[TAG_TAN_F][LETTER_TO_IDX["ى"]]: [DONE_TAN_YMAQ, B0]}))
    lk_emit_tany_1 = add_helper(make_mult_lookup({T[TAG_TAN_F][LETTER_TO_IDX["ى"]]: [DONE_TAN_YMAQ, B1]}))
    lk_force_10 = add_helper(make_single_lookup({g: FORCE_10[li] for g, li in all_temp_to_li.items()}))
    lk_force_sil = add_helper(make_single_lookup({g: FORCE_SIL[li] for g, li in all_temp_to_li.items()}))

    # Sun-letter shadda stripping helper (used right after ل of الـ!)
    sun_strip_map = {}
    for ch in SUN_LETTERS:
        li = LETTER_TO_IDX[ch]
        sun_strip_map[T[TAG_SHADDA][li]] = T[TAG_FATHA][li]
        sun_strip_map[T[TAG_SH_TAN][li]] = T[TAG_TAN_DK][li]
    lk_strip_sun_sh = add_helper(make_single_lookup(sun_strip_map))

    # Helper to tag each letter A[li] -> T[tag][li]
    tag_lk = {}
    for ti in range(N_TAGS):
        tag_lk[ti] = add_helper(make_single_lookup({A[li]: T[ti][li] for li in range(36)}))
    # Upgrade existing T[tag] -> DAGGER when dagger alif follows after a vowel/shadda
    lk_to_dagger = add_helper(make_single_lookup({T[ti][li]: T[TAG_DAGGER][li] for ti in range(N_TAGS) for li in range(36)}))

    # -----------------------------------------------------------------------
    # PASS 0: Tag each nominal Arabic letter A[0..35] with its exact diacritic class!
    #   Uses FLAG_MFS_ONLY (0x0010) + MFS=4 (USER_DIAC_SET) so it sees base letters + user marks!
    # -----------------------------------------------------------------------
    g_fatha = cmap[0x064E]
    g_damma = cmap[0x064F]
    g_kasra = cmap[0x0650]
    g_tanf = cmap[0x064B]
    g_tanc = cmap[0x064C]
    g_tand = cmap[0x064D]
    g_shadda = cmap[0x0651]
    g_sukun = cmap[0x0652]

    p0_inp = {g: 1 for g in A}
    p0_la = {
        g_fatha: 1,
        g_damma: 2,
        g_kasra: 3,
        g_tanf: 4,
        g_tanc: 5,
        g_tand: 5,
        g_sukun: 6,
        g_shadda: 7,
    }
    if dagger_g:
        p0_la[dagger_g] = 8

    # Order longest lookahead first (2-mark sequences before 1-mark sequences!)
    p0_rules = {
        1: [
            # Dagger alif directly or after vowel/shadda -> TAG_DAGGER
            *(([([], [], [8], [(0, tag_lk[TAG_DAGGER])]),
                ([], [], [1, 8], [(0, tag_lk[TAG_DAGGER])]),
                ([], [], [7, 8], [(0, tag_lk[TAG_DAGGER])])]) if dagger_g else []),
            # Shadda + tanween (both Unicode orders!) -> TAG_SH_TAN
            ([], [], [7, 4], [(0, tag_lk[TAG_SH_TAN])]),
            ([], [], [7, 5], [(0, tag_lk[TAG_SH_TAN])]),
            ([], [], [4, 7], [(0, tag_lk[TAG_SH_TAN])]),
            ([], [], [5, 7], [(0, tag_lk[TAG_SH_TAN])]),
            # Shadda + vowel/sukun (both orders) or bare shadda -> TAG_SHADDA
            ([], [], [7, 1], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [7, 2], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [7, 3], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [7, 6], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [1, 7], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [2, 7], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [3, 7], [(0, tag_lk[TAG_SHADDA])]),
            ([], [], [7], [(0, tag_lk[TAG_SHADDA])]),
            # Single marks
            ([], [], [4], [(0, tag_lk[TAG_TAN_F])]),
            ([], [], [5], [(0, tag_lk[TAG_TAN_DK])]),
            ([], [], [1], [(0, tag_lk[TAG_FATHA])]),
            ([], [], [2], [(0, tag_lk[TAG_DAMMA])]),
            ([], [], [3], [(0, tag_lk[TAG_KASRA])]),
            ([], [], [6], [(0, tag_lk[TAG_SUKUN])]),
            # Fallback: bare letter
            ([], [], [], [(0, tag_lk[TAG_BARE])]),
        ]
    }
    st_p0 = make_chain_fmt2_subtable(gmap, p0_inp, {}, p0_la, p0_rules, A)
    add_ccmp(wrap_extension_lookup([st_p0], flags=FLAG_MFS_ONLY, markFilterSet=4))

    # -----------------------------------------------------------------------
    # PASS 1: Classify Spaces & Hemistich Delimiters [IGNORE_MARKS]
    #   - Single space between two Arabic letters -> SP_WORD + NOOP (word boundary inside hemistich)
    #   - Multi-space (space next to space) or delimiter char -> glyph + SEP (hemistich boundary!)
    # -----------------------------------------------------------------------
    all_T_glyphs = [T[ti][li] for ti in range(N_TAGS) for li in range(36)]
    lk_sp_to_word = add_helper(make_mult_lookup({sp_g: [SP_WORD, NOOP]}))
    lk_sp_to_sep = add_helper(make_mult_lookup({sp_g: [sp_g, SEP]}))
    lk_delim_to_sep = add_helper(make_mult_lookup({g: [g, SEP] for g in delim_glyphs}))

    # 1a: Single space preceded by Arabic AND followed by Arabic -> SP_WORD, NOOP
    #     Space preceded or followed by space -> space, SEP
    p1_bt = {g: 1 for g in all_T_glyphs}
    p1_bt[sp_g] = 2
    p1_la = {g: 1 for g in all_T_glyphs}
    p1_la[sp_g] = 2
    st_p1a = make_chain_fmt2_subtable(
        gmap, {sp_g: 1}, p1_bt, p1_la,
        {1: [
            ([1], [], [1], [(0, lk_sp_to_word)]),  # Arabic + single space + Arabic -> word space!
            ([2], [], [], [(0, lk_sp_to_sep)]),    # 2nd+ consecutive space -> hemistich sep!
            ([], [], [2], [(0, lk_sp_to_sep)]),    # 1st of 2+ consecutive spaces -> hemistich sep!
        ]},
        [sp_g]
    )
    add_ccmp(wrap_extension_lookup([st_p1a], flags=IGNORE_MARKS))
    # 1b: Explicit delimiter punctuation (*, /, |, —, •, …, \t, etc.) -> emit SEP
    if delim_glyphs:
        add_ccmp(make_mult_lookup({g: [g, SEP] for g in delim_glyphs}, flags=IGNORE_MARKS))

    # Helper class maps for ALL Arabic letters (by letter identity 1..36)
    # Note: we'll include all T[ti][li] AND ALIF_WASL_* AND FORCE_* AND MADD_* AND DONE* where needed!
    def build_letter_id_map(include_extra=True):
        m = {}
        for ti in range(N_TAGS):
            for li in range(36):
                m[T[ti][li]] = 1 + li
        if include_extra:
            for li in range(36):
                m[DONE[li]] = 1 + li
                m[FORCE_10[li]] = 1 + li
                m[FORCE_SIL[li]] = 1 + li
            m[ALIF_WASL_START] = 1 + LETTER_TO_IDX["ا"]
            m[ALIF_WASL_MID] = 1 + LETTER_TO_IDX["ا"]
            m[MADD_A] = 1 + LETTER_TO_IDX["ا"]
            m[MADD_Y_MAQ] = 1 + LETTER_TO_IDX["ى"]
            m[MADD_W] = 1 + LETTER_TO_IDX["و"]
            m[MADD_Y] = 1 + LETTER_TO_IDX["ي"]
            m[DONE_PLURAL_A] = 1 + LETTER_TO_IDX["ا"]
            m[DONE_TAN_ALIF] = 1 + LETTER_TO_IDX["ا"]
            m[DONE_TAN_YMAQ] = 1 + LETTER_TO_IDX["ى"]
        return m

    all_ar_T = set(all_T_glyphs)
    alif_li = LETTER_TO_IDX["ا"]
    lam_li = LETTER_TO_IDX["ل"]
    waw_li = LETTER_TO_IDX["و"]
    ya_li = LETTER_TO_IDX["ي"]
    ymaq_li = LETTER_TO_IDX["ى"]
    ha_li = LETTER_TO_IDX["ه"]
    mim_li = LETTER_TO_IDX["م"]

    # -----------------------------------------------------------------------
    # PASS 1b2: A last وا without marks [IGNORE_MARKS]
    #   Exact match to `last_waw_alif` in arud_engine.py! A half can end inside a word (المدوّر), so it is not always a plural.
    #   Classes of the letters before it: 1 kasra, 2 fatha, 3 shadda, 4 damma, 5 لِ, 6 bare ل, 7 the ا of الـ, 8 other, 9 لْ, 10 sukun
    # -----------------------------------------------------------------------
    wa_ctx = {}
    by_tag = {TAG_KASRA: 1, TAG_FATHA: 2, TAG_SHADDA: 3, TAG_DAMMA: 4, TAG_SUKUN: 10}
    for ti in range(N_TAGS):
        for ch, li in LETTER_TO_IDX.items():
            if ch in ("ا", "ى") and ti != TAG_SHADDA:
                wa_ctx[T[ti][li]] = 7 if ch == "ا" and ti in (TAG_BARE, TAG_FATHA, TAG_KASRA) else 8
            elif ch == "ل" and ti in (TAG_KASRA, TAG_BARE, TAG_SUKUN):
                wa_ctx[T[ti][li]] = {TAG_KASRA: 5, TAG_BARE: 6, TAG_SUKUN: 9}[ti]
            else:
                wa_ctx[T[ti][li]] = by_tag.get(ti, 8)
    wa_la = dict.fromkeys(wa_ctx, 1) | {SP_WORD: 2}
    wa_inp = {T[TAG_BARE][waw_li]: 1, T[TAG_BARE][alif_li]: 2}
    for ch, li in LETTER_TO_IDX.items():
        if ch not in LONG_VOWEL_LETTERS:
            wa_inp[T[TAG_BARE][li]] = 4 if ch == "ل" else 3
    lk_waw_fatha = add_helper(make_single_lookup({T[TAG_BARE][waw_li]: T[TAG_FATHA][waw_li]}))
    al_before = [[6, 7], [6, 5]]  # الوا, لِلوا, nearest letter first
    plural_or_alif = [[2], *([3, lam, first] for lam in (6, 9) for first in (7, 5))]
    plural_or_cut = [
        rule
        for b in (1, 2, 3, 4, 5)
        for rule in (([b], [1, 2], [1], []), ([b], [1, 2], [2], []), ([b], [1, 2], [], [(2, emit_lk["he_wa"]), (1, emit_lk[""]), (0, emit_lk[""])]))
    ]
    wa_rules = {
        1: [
            ([], [2], [1], []),  # more of the word follows
            *[([c], [2], [], [(0, lk_waw_fatha)]) for c in (1, 5, 9, 10)],
            *[([*bt, c], [2], [], []) for bt in al_before for c in range(1, 11)],
            *[(bt, [2], [], [(0, lk_waw_fatha)]) for bt in al_before],
            ([], [2], [2], []),  # not the end of the half
            *[(bt, [2], [], [(1, emit_lk["he_ha"]), (0, emit_lk[""])]) for bt in plural_or_alif],
        ],
        3: plural_or_cut,
        4: [
            ([5], [1, 2], [1], []),
            *[([5, c], [1, 2], [2], []) for c in range(1, 11)],
            *[([5, c], [1, 2], [], plural_or_cut[2][3]) for c in range(1, 11)],
            ([5], [1, 2], [], [(1, lk_waw_fatha)]),
            *plural_or_cut,
        ],
    }
    st_wa = make_chain_fmt2_subtable(gmap, wa_inp, wa_ctx, wa_la, wa_rules, [g for g, c in wa_inp.items() if c != 2])
    add_ccmp(wrap_extension_lookup([st_wa], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 1c: Word-final و/ي after a fatha is not a long vowel (لَو, عَينَي, رَمَوا) -> tag it as sukun [USER_DIAC_SET]
    #   Before hamzat wasl a long vowel is dropped, but this و/ي takes a vowel instead (لَوِ اِستَطَعنا, رَمَوُا القَومَ).
    # -----------------------------------------------------------------------
    lk_glide_suk = add_helper(make_single_lookup({T[TAG_BARE][li]: T[TAG_SUKUN][li] for li in (waw_li, ya_li)}))
    p1c_bt = {g_fatha: 1, g_shadda: 2}
    p1c_la = {g: 1 for g in all_T_glyphs}
    p1c_la[T[TAG_BARE][alif_li]] = 2
    after_fatha = ([1], [2, 1])  # nearest mark first: fatha, or shadda typed after the fatha
    st_p1c = make_chain_fmt2_subtable(
        gmap, {T[TAG_BARE][waw_li]: 1, T[TAG_BARE][ya_li]: 2}, p1c_bt, p1c_la,
        {
            1: [
                *[(bt, [], [2, c], []) for bt in after_fatha for c in (1, 2)],
                *[(bt, [], [2], [(0, lk_glide_suk)]) for bt in after_fatha],  # plural ـوا
                *[(bt, [], [1], []) for bt in after_fatha],
                *[(bt, [], [], [(0, lk_glide_suk)]) for bt in after_fatha],
            ],
            2: [
                *[(bt, [], [c], []) for bt in after_fatha for c in (1, 2)],
                *[(bt, [], [], [(0, lk_glide_suk)]) for bt in after_fatha],
            ],
        },
        [T[TAG_BARE][waw_li], T[TAG_BARE][ya_li]],
    )
    add_ccmp(wrap_extension_lookup([st_p1c], flags=FLAG_MFS_ONLY, markFilterSet=4))

    # -----------------------------------------------------------------------
    # PASS 1d: بنُ / بنةُ between two names (الفَتحُ بنُ خاقانَ): its hamzat wasl is dropped in writing too [IGNORE_MARKS]
    #   Its ب is tagged as sukun. No other word starts with بْ, so later passes read [SP_WORD, BIN_B] as [SP_WORD, DONE_WASL_A].
    # -----------------------------------------------------------------------
    BIN_B = T[TAG_SUKUN][LETTER_TO_IDX["ب"]]
    bare_b = T[TAG_BARE][LETTER_TO_IDX["ب"]]
    p1d_la = {g: 1 for g in all_T_glyphs}
    for ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA):
        p1d_la[T[ti][LETTER_TO_IDX["ن"]]] = 2
    for ti in range(N_TAGS):
        p1d_la[T[ti][LETTER_TO_IDX["ة"]]] = 3
    tag_bin = [(0, add_helper(make_single_lookup({bare_b: BIN_B})))]
    st_p1d = make_chain_fmt2_subtable(
        gmap, {bare_b: 1}, {SP_WORD: 1}, p1d_la,
        {1: [([1], [], [2, 3], tag_bin), ([1], [], [2, 1], []), ([1], [], [2, 2], []), ([1], [], [2], tag_bin)]},
        [bare_b],
    )
    add_ccmp(wrap_extension_lookup([st_p1d], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.0: Tag word-start ALIF_WASL_START / ALIF_WASL_MID! [IGNORE_MARKS]
    #   Matches `is_wasl_word(toks)` in arud_engine.py:
    #     1) word-start ا (bare/fat/kas) + ل + any Arabic letter, or a whole word ال cut off from its noun (المدوّر)
    #     2) word-start ا (bare/fat/dam/kas) + consonant (!= ا,ى) with (sukun or shadda/sh_tan) + any Arabic
    #     3) word-start ا (bare/fat/dam/kas) + bare consonant (!= ا,ى) + non-(bare/suk/fat/tanf ا/ى/و/ي) Arabic
    #   If preceded by SP_WORD -> ALIF_WASL_MID; else (hemistich start) -> ALIF_WASL_START!
    # -----------------------------------------------------------------------
    lk_to_wasl_s = add_helper(make_single_lookup({T[ti][alif_li]: ALIF_WASL_START for ti in (TAG_BARE, TAG_FATHA, TAG_DAMMA, TAG_KASRA)}))
    lk_to_wasl_m = add_helper(make_single_lookup({T[ti][alif_li]: ALIF_WASL_MID for ti in (TAG_BARE, TAG_FATHA, TAG_DAMMA, TAG_KASRA)}))

    p20_inp = {
        T[TAG_BARE][alif_li]: 1,
        T[TAG_FATHA][alif_li]: 1,
        T[TAG_KASRA][alif_li]: 1,
        T[TAG_DAMMA][alif_li]: 2,  # damma on ا only for non-الـ wasl (اُنظُر، اُكتُب)
    }
    p20_bt = {g: 1 for g in all_T_glyphs}  # 1 = preceded by Arabic letter (NOT word-start!)
    p20_bt[SP_WORD] = 2                    # 2 = preceded by word space (mid-hemistich word-start!)

    # LookAhead classes for is_wasl_word:
    #   1: any ل (non-madd, non-alif) with bare/suk/sh/shtan
    #   2: any ل with vowel/tanween/dagger (still الـ!)
    #   3: non-ل, non-ا/ى consonant with sukun / shadda / sh_tan
    #   4: non-ل, non-ا/ى consonant with BARE
    #   5: bare/suk/fat/tanf of ا/ى OR bare of و/ي (potential madd after C1 -> blocks bare-C1 wasl!)
    #   6: any other Arabic letter (valid 3rd letter of wasl word!)
    p20_la = {}
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            ch = ARABIC_LETTERS[li]
            if li == lam_li:
                p20_la[g] = 1 if ti in (TAG_BARE, TAG_SUKUN, TAG_SHADDA, TAG_SH_TAN) else 2
            elif ch in ("ا", "ى"):
                p20_la[g] = 5 if ti in (TAG_BARE, TAG_SUKUN, TAG_FATHA, TAG_TAN_F) else 6
            elif ch in ("و", "ي"):
                if ti == TAG_BARE:
                    p20_la[g] = 5
                elif ti in (TAG_SUKUN, TAG_SHADDA, TAG_SH_TAN):
                    p20_la[g] = 3
                else:
                    p20_la[g] = 6
            else:
                if ti in (TAG_SUKUN, TAG_SHADDA, TAG_SH_TAN):
                    p20_la[g] = 3
                elif ti == TAG_BARE:
                    p20_la[g] = 4
                else:
                    p20_la[g] = 6

    def wasl_rules_for(allow_al: bool):
        rs = [([1], [], [], [])]  # Ignore if preceded by Arabic letter (mid-word!)
        # 1) الـ: lam (1 or 2) + any Arabic (1..6)
        if allow_al:
            for c_l in (1, 2):
                for c3 in (1, 2, 3, 4, 5, 6):
                    rs.append(([2], [], [c_l, c3], [(0, lk_to_wasl_m)]))
                    rs.append(([], [], [c_l, c3], [(0, lk_to_wasl_s)]))
            rs.append(([2], [], [1], [(0, lk_to_wasl_m)]))
        # 2) Non-الـ with sukun/shadda C1 (class 3) + any Arabic (1..6)
        for c3 in (1, 2, 3, 4, 5, 6):
            rs.append(([2], [], [3, c3], [(0, lk_to_wasl_m)]))
            rs.append(([], [], [3, c3], [(0, lk_to_wasl_s)]))
        # 3) Non-الـ with bare C1 (class 4) + non-madd C2 (classes 1,2,3,4,6 — NOT 5!)
        for c3 in (1, 2, 3, 4, 6):
            rs.append(([2], [], [4, c3], [(0, lk_to_wasl_m)]))
            rs.append(([], [], [4, c3], [(0, lk_to_wasl_s)]))
        return rs

    st_p20 = make_chain_fmt2_subtable(
        gmap, p20_inp, p20_bt, p20_la,
        {1: wasl_rules_for(True), 2: wasl_rules_for(False)},
        list(p20_inp.keys())
    )
    add_ccmp(wrap_extension_lookup([st_p20], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.0b: A word cut in two at the end of the half (المدوّر) [IGNORE_MARKS]
    #   Exact match to `cut_after_wasl` and `is_cut_prefixed_al` in arud_engine.py!
    #   الد * دَهرِ and اِس * تِرجاعُ: only the last letter is heard (not الل * هِ).  بِال * أَنوارِ: the prefix, then a sakin ل.
    # -----------------------------------------------------------------------
    cut_inp = {ALIF_WASL_MID: 1, T[TAG_BARE][alif_li]: 2, T[TAG_KASRA][alif_li]: 3, T[TAG_DAMMA][alif_li]: 3}
    for ch, li in LETTER_TO_IDX.items():
        if ch not in LONG_VOWEL_LETTERS:
            for ti in (TAG_BARE, TAG_SUKUN):
                cut_inp[T[ti][li]] = 4 if ch == "ل" else 5 if ch in SUN_LETTERS else 6
    cut_inp[T[TAG_KASRA][LETTER_TO_IDX["ب"]]] = 7
    for ch in "وفك":
        cut_inp[T[TAG_FATHA][LETTER_TO_IDX[ch]]] = 7
    cut_bt = dict.fromkeys(all_T_glyphs, 1) | {SP_WORD: 2}
    cut_la = dict.fromkeys([*all_T_glyphs, SP_WORD], 1)

    def cut_rules(bt: list, tail: list, acts: list) -> list:
        return [(bt, tail, [1], []), (bt, tail, [], acts)]

    wasl_cut = [rule for c in (5, 6) for rule in cut_rules([2], [c], [(0, lk_to_wasl_m)])]
    st_cut = make_chain_fmt2_subtable(
        gmap, cut_inp, cut_bt, cut_la,
        {
            1: cut_rules([2], [4, 5], [(2, emit_lk["0"]), (1, emit_lk[""]), (0, emit_lk[""])]),
            2: wasl_cut,
            3: wasl_cut,
            7: [([1], [], [], []), *cut_rules([], [2, 4], [(2, emit_lk["0"]), (1, emit_lk[""]), (0, emit_lk["1"])])],
        },
        [g for g, c in cut_inp.items() if c in (1, 2, 3, 7)],
    )
    add_ccmp(wrap_extension_lookup([st_cut], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.1: Exact Special Orthographic Words (~90 words) [IGNORE_MARKS]
    #   Includes: الله/لله/بالله/والله/فالله/تالله, وهو/فهو/لهو/وهي/فهي/لهي,
    #             أنا/وأنا/فأنا (mid-line), الذي/التي/الذين/اللاتي/اللائي/اللواتي (+ prefixes),
    #             هذا/هذه/ذلك/لكن/إله/الإله/الرحمن/أولئك/أولو/أولي/مائة/عمرو/داود/طه/يس (+ prefixes)
    # -----------------------------------------------------------------------
    # To match exact full words cleanly (ensuring no Arabic letter immediately before or after!),
    # remember in OpenType we can't say "not Arabic" directly — so we first put an ignore rule
    # if preceded by Arabic OR followed by Arabic? Better: in Pass 2.1a handle exact whole-word
    # substitutions by matching with length-safe backtrack/lookahead guards!
    # Wait: even simpler! Every special word has exact length L (2..8).
    # Create a tiny word-boundary wrapper: we have ONLY ~90 special words!
    # For any special word W, if we put TWO ignore rules right before W's rule in the SAME bucket:
    #   - Backtrack = [ANY_AR], Input = [W] -> ignore!
    #   - Input = [W], LookAhead = [ANY_AR] -> ignore!
    #   - Input = [W] -> apply exact actions!
    # THAT WORKS 100% EXACTLY IN ONE SINGLE ChainContextSubst FORMAT 2 LOOKUP!!

    # Build Input/Context class map for Pass 2.1:
    #   1..36: letter identity (all T[ti][li], except ALIF_WASL_START = 37, ALIF_WASL_MID = 38)
    #   ه: 39 vowel, 40 other
    #   و: 41 vowel, 42 bare/sukun, 48 other      ي: 43 vowel, 44 bare/sukun, 49 other
    #   45 = نّ (أَنّا, not أَنا)
    p21_cls = {}
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            vowelled = ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA)
            if li == ha_li:
                p21_cls[g] = 39 if vowelled else 40
            elif li == waw_li:
                p21_cls[g] = 41 if vowelled else 42 if ti in (TAG_BARE, TAG_SUKUN) else 48
            elif li == ya_li:
                p21_cls[g] = 43 if vowelled else 44 if ti in (TAG_BARE, TAG_SUKUN) else 49
            elif ARABIC_LETTERS[li] == "ن" and ti in (TAG_SHADDA, TAG_SH_TAN):
                p21_cls[g] = 45
            else:
                p21_cls[g] = 1 + li
    p21_cls[ALIF_WASL_START] = 37
    p21_cls[ALIF_WASL_MID] = 38

    def ch_classes_p21(ch: str, pos: int = -1, word_len: int = 0) -> list[int]:
        if ch == "ا" and pos == 0:
            return [37, 38, 1 + alif_li]
        split = {"ه": [39, 40], "و": [41, 42, 48], "ي": [43, 44, 49]}
        if ch in split:
            return split[ch]
        return [1 + LETTER_TO_IDX[ch]] + ([45] if ch == "ن" else [])

    # LookAhead: 1 = any Arabic letter, 2 = SP_WORD (used to detect mid-line for أنا!)
    # Backtrack: 3 = و/ف/أ and 4 = ب/ك/ل (possible prefixes), 1 = any other Arabic letter
    p21_la = {g: 1 for g in p21_cls}
    for g in DONE:
        p21_la[g] = 1
    p21_la[SP_WORD] = 2
    p21_bt = dict(p21_la)
    for ti in range(N_TAGS):
        for ch in "وفأ":
            p21_bt[T[ti][LETTER_TO_IDX[ch]]] = 3
        for ch in "بكل":
            p21_bt[T[ti][LETTER_TO_IDX[ch]]] = 4

    p21_buckets = defaultdict(list)

    def add_exact_word_rule(word: str, acts_by_combo_fn, require_midline: bool = False):
        """Add exact whole-word rule(s) for `word` with full left/right word-boundary guards."""
        # Expand class options per character (keep combos tiny: only ا at pos 0, ه, و, ي expand)
        opts = []
        for idx, ch in enumerate(word):
            opts.append(ch_classes_p21(ch, idx, len(word)))
        for combo in itertools.product(*opts):
            c0 = combo[0]
            tail = list(combo[1:])
            acts = acts_by_combo_fn(combo)
            if acts is None:
                continue
            # Sort actions descending by SequenceIndex just in case
            acts = sorted(acts, key=lambda x: -x[0])
            # Guard 1: ignore if preceded by Arabic letter
            for cb in (1, 3, 4):
                p21_buckets[c0].append(([cb], tail, [], []))
            # Guard 2: ignore if followed by Arabic letter
            p21_buckets[c0].append(([], tail, [1], []))
            if require_midline:
                # Only match when followed by SP_WORD (i.e. NOT last word of hemistich!)
                p21_buckets[c0].append(([], tail, [2], acts))
            else:
                p21_buckets[c0].append(([], tail, [], acts))

    # 2.1a: الله and اللهم (+ prefixes!)
    for w, k in ALLAH_WORDS.items():
        def _allah_acts(combo, w=w, k=k):
            # prefixes -> "1", ا -> "1" at hemistich start else "", ل -> "0", ل -> "10", ه -> its own vowel
            # Note: hemistich-final "1" -> "10" is AUTOMATICALLY done by Pass 2.6 hemistich-end ishba!
            acts = [(j, emit_lk["1"]) for j in range(k)]
            acts.append((k, emit_lk["1"] if combo[k] == 37 else emit_lk[""]))
            acts.extend([(k + 1, emit_lk["0"]), (k + 2, emit_lk["10"])])
            silent_ha = combo[k + 3] == 40 and not w.endswith("م")
            acts.append((k + 3, emit_lk["0"] if silent_ha else emit_lk["1"]))
            return acts
        add_exact_word_rule(w, _allah_acts)

    # 2.1b: لله / ولله / فلله
    for w in ("لله", "ولله", "فلله"):
        def _lillah_acts(combo, w=w):
            off = 0 if w == "لله" else 1
            acts = [] if off == 0 else [(0, emit_lk["1"])]
            a_end = emit_lk["1"] if combo[off + 2] == 39 else emit_lk["0"]
            acts.extend([(off, emit_lk["10"]), (off + 1, emit_lk["10"]), (off + 2, a_end)])
            return acts
        add_exact_word_rule(w, _lillah_acts)

    # 2.1c: وَهُوَ / فَهُوَ / لَهُوَ / وَهِيَ / فَهِيَ / لَهِيَ -> 101 (or 100 if final bare/suk)
    for w in ("وهو", "فهو", "لهو", "وهي", "فهي", "لهي"):
        def _wahuwa_acts(combo):
            # pos 0 -> 1, pos 1 (ه) -> 0, pos 2 (و/ي) -> 1 (even if bare mid-line; final ishba handles end!)
            if combo[2] in (48, 49):
                return None  # لَهوٌ is another word
            return [(0, emit_lk["1"]), (1, emit_lk["0"]), (2, emit_lk["1"])]
        add_exact_word_rule(w, _wahuwa_acts)

    # 2.1d: أنا / وأنا / فأنا (mid-line only -> drop trailing alif: 11 / 111!)
    for w in ("أنا", "وأنا", "فأنا"):
        def _ana_acts(combo, w=w):
            if combo[-2] == 45:
                return None  # أَنّا (أنَّ + نا) is read in full
            if len(w) == 3:
                return [(0, emit_lk["1"]), (1, emit_lk["1"]), (2, emit_lk[""])]
            return [(0, emit_lk["1"]), (1, emit_lk["1"]), (2, emit_lk["1"]), (3, emit_lk[""])]
        add_exact_word_rule(w, _ana_acts, require_midline=True)

    # 2.1e: الذي / التي / الذين (+ prefixes!)
    for w in SINGLE_LAM_REL:
        def _rel_acts(combo, w=w):
            if "لل" in w[:3]:
                # (و/ف) + لِ -> 1 each, ل -> 01, rest handled by normal rules!
                lam = w.index("لل") + 1
                return [(j, emit_lk["1"]) for j in range(lam)] + [(lam, emit_lk["01"])]
            # prefixes -> 1 each, ا -> 1 at hemistich start else "", ل -> 01
            alif = w.index("ا")
            acts = [(j, emit_lk["1"]) for j in range(alif)]
            acts.append((alif, emit_lk["1"] if combo[alif] == 37 else emit_lk[""]))
            return acts + [(alif + 1, emit_lk["01"])]
        add_exact_word_rule(w, _rel_acts)

    st_p21 = build_chunked_chain_subtables(gmap, p21_cls, p21_bt, p21_la, p21_buckets)
    add_ccmp(wrap_extension_lookup(st_p21, flags=IGNORE_MARKS))

    # 2.1e2: يا joined to a word that begins with a hamzah, without its ا: يَأَيُّها, يَإِسحَقُ (not the verb يَأمُرُ)
    ya_li_inp = {T[ti][ya_li]: 1 for ti in (TAG_BARE, TAG_FATHA)}
    ya_la = dict.fromkeys(p21_la, 1)
    ya_la.pop(SP_WORD)
    for ti in range(N_TAGS):
        ya_la[T[ti][LETTER_TO_IDX["إ"]]] = 2
    for ti in (TAG_FATHA, TAG_DAMMA):
        ya_la[T[ti][LETTER_TO_IDX["أ"]]] = 2
    st_ya = make_chain_fmt2_subtable(
        gmap, ya_li_inp, dict.fromkeys(ya_la, 1), ya_la,
        {1: [([1], [], [], []), *[([], [], [2, c], [(0, lk_force_10)]) for c in (1, 2)]]},
        list(ya_li_inp),
    )
    add_ccmp(wrap_extension_lookup([st_ya], flags=IGNORE_MARKS))

    # 2.1f: Hidden alif / silent waw words. Each word is compiled once; what may stand before it is checked by Backtrack:
    #   nothing, one of و/ف/أ, one of ب/ك/ل, or both in that order (same as `split_special_prefix` in arud_engine.py)
    bad_prefixes = [[1], [3, 1], [3, 3], [3, 4], [4, 1], [4, 4], [4, 3, 1], [4, 3, 3], [4, 3, 4]]  # nearest letter first
    no_prefix = [[1], [3], [4]]

    def letter_glyphs(ch: str, first: bool) -> list[str]:
        gs = [T[ti][LETTER_TO_IDX[ch]] for ti in range(N_TAGS)]
        return gs + [ALIF_WASL_START, ALIF_WASL_MID] if ch == "ا" and first else gs

    def add_special_words(words: list[str]):
        """Words without limits on their marks: one class per letter."""
        cls, buckets = {}, defaultdict(list)
        for g, li in all_temp_to_li.items():
            if g not in FORCE_10 and g not in FORCE_SIL:
                cls[g] = 1 + li
        for w in words:
            c0, *tail = [1 + LETTER_TO_IDX[ch] for ch in w]
            if c0 not in buckets:
                buckets[c0] = [(bt, [], [], []) for bt in bad_prefixes]
            buckets[c0] += [([], tail, [1], []), ([], tail, [], special_acts(w))]
        return build_chunked_chain_subtables(gmap, cls, p21_bt, p21_la, buckets)

    def special_acts(word: str):
        acts = [(pos, lk_force_10 if act == "add0" else lk_force_sil) for pos, act in HIDDEN_ALIF_EXACT[word].items()]
        return sorted(acts, key=lambda x: -x[0])

    def add_limited_word(word: str):
        """A word whose marks tell it apart from another word (خَلِد, not خُلد): its own classes, per letter and mark."""
        tag_of = {"fatha": TAG_FATHA, "damma": TAG_DAMMA, "kasra": TAG_KASRA}
        named = {}  # letter -> the marks its limits speak about
        limits = dict(special_mark_limits(word))
        for pos, limit in limits.items():
            named.setdefault(word[pos], set()).add(tag_of[limit.removeprefix("not ")])
        cls, options = {}, {}
        for ch in dict.fromkeys(word):
            for tag in [*sorted(named.get(ch, ())), None]:
                c = len(options) + 1
                options[ch, tag] = c
                for g in letter_glyphs(ch, word[0] == ch):
                    if tag is None or g == T[tag][LETTER_TO_IDX[ch]]:
                        cls.setdefault(g, c)

        def allowed(pos: int, ch: str) -> list[int]:
            limit = limits.get(pos)
            every = {tag: c for (letter, tag), c in options.items() if letter == ch}
            if limit is None:
                return list(every.values())
            tag = tag_of[limit.removeprefix("not ")]
            return [c for t, c in every.items() if (t == tag) != limit.startswith("not ")]

        rules = defaultdict(list)
        for c0, *tail in itertools.product(*[allowed(i, ch) for i, ch in enumerate(word)]):
            if c0 not in rules:
                rules[c0] = [(bt, [], [], []) for bt in bad_prefixes]
            rules[c0] += [([], tail, [1], []), ([], tail, [], special_acts(word))]
        return make_chain_fmt2_subtable(gmap, cls, p21_bt, p21_la, rules, [g for g, c in cls.items() if c in rules])

    by_length = sorted(HIDDEN_ALIF_EXACT.keys() - NO_PREFIX_SPECIAL, key=lambda w: (-len(w), w))
    limited = [w for w in by_length if special_mark_limits(w)]
    add_ccmp(wrap_extension_lookup([add_limited_word(w) for w in limited], flags=IGNORE_MARKS))
    for w in sorted(NO_PREFIX_SPECIAL):
        c0, *tail = [1 + LETTER_TO_IDX[ch] for ch in w]
        only = {g: 1 + li for g, li in all_temp_to_li.items() if g not in FORCE_10 and g not in FORCE_SIL}
        rules = [*[(bt, [], [], []) for bt in no_prefix], ([], tail, [1], []), ([], tail, [], special_acts(w))]
        first = [g for g, c in only.items() if c == c0]
        add_ccmp(wrap_extension_lookup([make_chain_fmt2_subtable(gmap, only, p21_bt, p21_la, {c0: rules}, first)], flags=IGNORE_MARKS))
    st_p21f = add_special_words([w for w in by_length if w not in limited])
    add_ccmp(wrap_extension_lookup(st_p21f, flags=IGNORE_MARKS))
    n_special = len(HIDDEN_ALIF_EXACT) + len(SINGLE_LAM_REL) + len(ALLAH_WORDS) + 12
    print(f"   Pass 2.1 (Special Words): {n_special} words -> {len(st_p21) + len(limited) + 2 + len(st_p21f)} subtables")

    # Pass 2.1g: 55 closed-class Arabic function words when typed 100% BARE (zero user marks)!
    # Upgrades specific TAG_BARE positions -> TAG_FATHA or TAG_SHADDA so subsequent madd & التقاء الساكنين
    # rules still fire cleanly (e.g. `من البيت` -> 110, `على الأرض` -> 110, `قِفا نَبكِ من ذِكرى` works!).
    BARE_FUNC_WORDS: dict[str, dict[int, int]] = {
        # 2-letter C+sukun/wasl -> pos 0 = FATHA (10 normally, 11 before wasl!)
        "من": {0: TAG_FATHA}, "عن": {0: TAG_FATHA}, "قد": {0: TAG_FATHA},
        "لم": {0: TAG_FATHA}, "لن": {0: TAG_FATHA}, "لو": {0: TAG_FATHA, 1: TAG_SUKUN},
        "أو": {0: TAG_FATHA, 1: TAG_SUKUN}, "هل": {0: TAG_FATHA}, "بل": {0: TAG_FATHA},
        "إن": {0: TAG_FATHA}, "أن": {0: TAG_FATHA}, "هم": {0: TAG_FATHA},
        "كم": {0: TAG_FATHA}, "مذ": {0: TAG_FATHA}, "إذ": {0: TAG_FATHA},
        # 2-letter CV+CV or CV+shadda
        "هو": {0: TAG_FATHA, 1: TAG_FATHA}, "هي": {0: TAG_FATHA, 1: TAG_FATHA},
        "ثم": {0: TAG_FATHA, 1: TAG_SHADDA}, "كل": {0: TAG_FATHA, 1: TAG_SHADDA},
        # 3-letter CV+CV+madd (110, drops madd before wasl!)
        "على": {0: TAG_FATHA, 1: TAG_FATHA}, "إلى": {0: TAG_FATHA, 1: TAG_FATHA},
        "إذا": {0: TAG_FATHA}, "كما": {0: TAG_FATHA}, "بما": {0: TAG_FATHA},
        "لنا": {0: TAG_FATHA}, "بنا": {0: TAG_FATHA},
        # 3-letter CV+shadda+madd (1010, drops madd before wasl!)
        "حتى": {0: TAG_FATHA, 1: TAG_SHADDA}, "إلا": {0: TAG_FATHA, 1: TAG_SHADDA},
        "لما": {0: TAG_FATHA, 1: TAG_SHADDA}, "مما": {0: TAG_FATHA, 1: TAG_SHADDA},
        "عما": {0: TAG_FATHA, 1: TAG_SHADDA}, "منا": {0: TAG_FATHA, 1: TAG_SHADDA},
        "عنا": {0: TAG_FATHA, 1: TAG_SHADDA},
        # 3-letter CVC+CV (101)
        "بين": {0: TAG_FATHA, 2: TAG_FATHA}, "عند": {0: TAG_FATHA, 2: TAG_FATHA},
        "بعد": {0: TAG_FATHA, 2: TAG_FATHA}, "قبل": {0: TAG_FATHA, 2: TAG_FATHA},
        "تحت": {0: TAG_FATHA, 2: TAG_FATHA}, "فوق": {0: TAG_FATHA, 2: TAG_FATHA},
        "حول": {0: TAG_FATHA, 2: TAG_FATHA}, "غير": {0: TAG_FATHA, 2: TAG_FATHA},
        "مثل": {0: TAG_FATHA, 2: TAG_FATHA}, "نحو": {0: TAG_FATHA, 2: TAG_FATHA},
        "ليس": {0: TAG_FATHA, 2: TAG_FATHA}, "كان": {2: TAG_FATHA},
        "دون": {2: TAG_FATHA}, "لهم": {0: TAG_FATHA, 1: TAG_FATHA},
        "بهم": {0: TAG_FATHA, 1: TAG_FATHA}, "لها": {0: TAG_FATHA},
        "بها": {0: TAG_FATHA}, "بكم": {0: TAG_FATHA, 1: TAG_FATHA},
        "لكم": {0: TAG_FATHA, 1: TAG_FATHA},
        # 4-letter / 5-letter common prepositional phrases
        "فيها": {0: TAG_FATHA}, "منها": {0: TAG_FATHA}, "عنها": {0: TAG_FATHA},
        "فيما": {0: TAG_FATHA}, "فيهم": {0: TAG_FATHA, 2: TAG_FATHA},
        "منهم": {0: TAG_FATHA, 2: TAG_FATHA}, "عنهم": {0: TAG_FATHA, 2: TAG_FATHA},
        "عليها": {0: TAG_FATHA, 1: TAG_FATHA}, "إليها": {0: TAG_FATHA, 1: TAG_FATHA},
        "عليهم": {0: TAG_FATHA, 1: TAG_FATHA, 3: TAG_FATHA},
        "إليهم": {0: TAG_FATHA, 1: TAG_FATHA, 3: TAG_FATHA},
    }
    lk_bare_to_fat = add_helper(make_single_lookup({T[TAG_BARE][li]: T[TAG_FATHA][li] for li in range(36)}))
    lk_bare_to_sh = add_helper(make_single_lookup({T[TAG_BARE][li]: T[TAG_SHADDA][li] for li in range(36)}))
    bare_to = {TAG_FATHA: lk_bare_to_fat, TAG_SHADDA: lk_bare_to_sh, TAG_SUKUN: lk_glide_suk}
    bf_inp = {T[TAG_BARE][li]: 1 + li for li in range(36)}
    bf_ctx = {g: 1 for g in all_T_glyphs + DONE + [ALIF_WASL_START, ALIF_WASL_MID, DONE_WASL_A] + FORCE_10 + FORCE_SIL}
    bf_buckets = defaultdict(list)
    for w, pos_map in BARE_FUNC_WORDS.items():
        c0 = 1 + LETTER_TO_IDX[w[0]]
        tail = [1 + LETTER_TO_IDX[ch] for ch in w[1:]]
        acts = sorted(
            [(pos, bare_to[tgt]) for pos, tgt in pos_map.items()],
            key=lambda x: -x[0],
        )
        bf_buckets[c0].append(([1], tail, [], []))  # ignore if preceded by Arabic
        bf_buckets[c0].append(([], tail, [1], []))  # ignore if followed by Arabic
        bf_buckets[c0].append(([], tail, [], acts))
    st_bf = build_chunked_chain_subtables(gmap, bf_inp, bf_ctx, bf_ctx, bf_buckets)
    add_ccmp(wrap_extension_lookup(st_bf, flags=IGNORE_MARKS))

    # Immediately emit FORCE_SIL -> DONE + NOOP, and FORCE_10 -> DONE + 10 (or 1 if word-end before wasl)
    # Wait: only طه has FORCE_10 at word end! Handle word-end before wasl cleanly!
    lk_f10_emit_10 = add_helper(make_mult_lookup({FORCE_10[li]: [DONE[li], B1, B0] for li in range(36)}))
    lk_f10_emit_1 = add_helper(make_mult_lookup({FORCE_10[li]: [DONE[li], B1] for li in range(36)}))
    st_f10 = make_chain_fmt2_subtable(
        gmap,
        {g: 1 for g in FORCE_10},
        {},
        {SP_WORD: 1, ALIF_WASL_MID: 2},
        {1: [([], [], [1, 2], [(0, lk_f10_emit_1)]), ([], [], [], [(0, lk_f10_emit_10)])]},
        FORCE_10
    )
    add_ccmp(wrap_extension_lookup([st_f10], flags=IGNORE_MARKS))
    add_ccmp(make_mult_lookup({FORCE_SIL[li]: [DONE[li], NOOP] for li in range(36)}, flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.2: Definite Article الـ (0/1/2 prefixes + للـ) & Non-الـ Prefixed Wasl [IGNORE_MARKS]
    # -----------------------------------------------------------------------
    # The ل of الـ is sakin. A ل with its own vowel belongs to the word (والِدٌ), except before hamzat wasl (الِاسم).
    #   Pass 2.2-: الـ & للـ before hamzat wasl
    #   Pass 2.2a: Definite article الـ & للـ (with sun-letter shadda stripping!)
    #   Pass 2.2b: Non-الـ hamzat wasl (ALIF_WASL_START/MID + one or two prefixes+ا+wasl)!
    # Input classes for 2.2- and 2.2a:
    #   1: ALIF_WASL_START   2: ALIF_WASL_MID   3: ا (bare/fat/kas) mid-word   14: ا (dam)
    #   ل: 4 bare, 12 sukun, 5 kasra, 13 fatha, 6 other   7: و/ف, 15 with a vowel   8: ب/ك, 16 with a vowel
    #   9: أ, 17 with fatha   10: SUN letter with shadda
    #   11: any other Arabic letter
    p22a_cls = {}
    lam_cls = {TAG_BARE: 4, TAG_SUKUN: 12, TAG_KASRA: 5, TAG_FATHA: 13, TAG_SHADDA: 10, TAG_SH_TAN: 10}
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            ch = ARABIC_LETTERS[li]
            if li == alif_li and ti in (TAG_BARE, TAG_FATHA, TAG_KASRA, TAG_DAMMA):
                p22a_cls[g] = 14 if ti == TAG_DAMMA else 3
            elif li == lam_li:
                p22a_cls[g] = lam_cls.get(ti, 6)  # لَّ after الـ is a sun letter with shadda (اللَّيلِ, اللِّوى)!
            elif ch in ("و", "ف"):
                p22a_cls[g] = 15 if ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA) else 7
            elif ch in ("ب", "ك"):
                p22a_cls[g] = 16 if ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA) else 8
            elif ch == "أ":
                p22a_cls[g] = 17 if ti == TAG_FATHA else 9
            elif ch in SUN_LETTERS and ti in (TAG_SHADDA, TAG_SH_TAN):
                p22a_cls[g] = 10
            else:
                p22a_cls[g] = 11
    p22a_cls[ALIF_WASL_START] = 1
    p22a_cls[ALIF_WASL_MID] = 2
    p22_bt = {g: 1 for g in list(p22a_cls) + DONE + [DONE_WASL_A]}  # any Arabic letter before -> not word start!

    # LookAhead of a sakin letter with more of the word after it (`is_sakin_start` in arud_engine.py),
    # on the classes of Pass 2.0. A bare ل is an ordinary bare consonant here.
    wasl_la = dict(p20_la)
    wasl_la[T[TAG_BARE][lam_li]] = 4
    wasl_la[T[TAG_BARE][waw_li]] = wasl_la[T[TAG_BARE][ya_li]] = 7  # sakin after ا: الَاوسِ
    for g in DONE + [DONE_WASL_A]:
        wasl_la[g] = 6
    sakin_start = [[c1, c2] for c1 in (1, 3) for c2 in range(1, 8)] + [[c1, c2] for c1 in (4, 7) for c2 in (1, 2, 3, 4, 6)]

    def act_list(*bits):
        return [(pos, emit_lk[b]) for pos, b in enumerate(bits) if b is not None]

    # --- Pass 2.2-: وَالِاسمُ -> وَلِسمُ: the ل takes a kasra and both alifs are silent ---
    one_prefix_cls = (7, 15, 8, 16, 9, 17)
    prefix_pairs = [(w, b) for w in (7, 15) for b in (8, 16)] + [(17, 15), (17, 16), (13, 16)]  # وَبِـ, أَفَـ, أَبِـ, لَبِـ
    p22w = defaultdict(list)
    for c_pref in (*one_prefix_cls, 5, 13):
        p22w[c_pref].append(([1], [], [], []))
    for la in sakin_start:
        for c_alif in (3, 14):
            for cl in (4, 12, 5, 13, 6):
                p22w[1].append(([], [cl, c_alif], la, act_list("1", "1", "")))
                p22w[2].append(([], [cl, c_alif], la, act_list("", "1", "")))
                for c0, c1 in prefix_pairs:
                    p22w[c0].append(([], [c1, 3, cl, c_alif], la, act_list("1", "1", "", "1", "")))
                for c_pref in one_prefix_cls:
                    p22w[c_pref].append(([], [3, cl, c_alif], la, act_list("1", "", "1", "")))
                for c_li in (5, 13):
                    p22w[c_li].append(([], [cl, c_alif], la, act_list("1", "1", "")))
                    for c_pref in (7, 15):
                        p22w[c_pref].append(([], [c_li, cl, c_alif], la, act_list("1", "1", "1", "")))
    add_ccmp(wrap_extension_lookup(build_chunked_chain_subtables(gmap, p22a_cls, p22_bt, wasl_la, p22w), flags=IGNORE_MARKS))

    # --- Pass 2.2a: الـ and للـ ---
    # LookAhead classes: 1 = any Arabic letter, 2 = bare ا, 3 = bare و, 4 = bare ي
    p22a_la = dict(p22_bt)
    p22a_la[T[TAG_BARE][alif_li]] = 2
    p22a_la[T[TAG_BARE][waw_li]] = 3
    p22a_la[T[TAG_BARE][ya_li]] = 4
    any_la = (1, 2, 3, 4)
    p22a_buckets = defaultdict(list)

    def add_al(first: int, before_lam: list[int], bits: tuple, lam_may_be_vowelled: bool):
        """الـ after `first` + `before_lam`. `bits` are the beats of those letters."""
        n_before = 1 + len(before_lam)
        acts = act_list(*bits, "0")
        rules = p22a_buckets[first]
        for cl in (4, 12):
            inp = before_lam + [cl]
            rules.append(([], inp + [10], [], [(n_before + 1, lk_strip_sun_sh), *acts]))
            if cl == 4 and lam_may_be_vowelled:
                # A bare ل before a long vowel has a vowel of its own: والاكَ, كالوا, بالي (one letter left)
                rules.append(([], inp, [2], []))
                if first in (13, 17) and before_lam[0] != 3:
                    rules.extend(([], inp, [c], []) for c in (3, 4))  # أَكاليلُ
                rules.extend(([], inp, [3, 2, c], acts) for c in any_la)
                rules.append(([], inp, [3, 2], []))
                rules.extend(([], inp, [c1, c2], acts) for c1 in (1, 3, 4) for c2 in any_la)
            else:
                rules.extend(([], inp, [c], acts) for c in any_la)

    for c_pref in (*one_prefix_cls, 5, 13):
        p22a_buckets[c_pref].append(([1], [], [], []))  # ignore mid-word!
    # الاخِرِ: the ل took the vowel of a dropped hamzah, and the ا after it is long
    p22a_buckets[1].append(([], [4], [2], act_list("1")))
    p22a_buckets[2].append(([], [4], [2], act_list("")))
    add_al(1, [], ("1",), False)
    add_al(2, [], ("",), False)
    for c0, c1 in prefix_pairs:
        add_al(c0, [c1, 3], ("1", "1", ""), True)        # وَبِالـ, أَبِالـ, لَكَالـ
    for c_pref in one_prefix_cls:
        add_al(c_pref, [3], ("1", ""), True)             # وَالـ, بِالـ, أَالـ
    # للـ, وَللـ, with لِ or لَ. After لَ, a bare ل before a long ا belongs to the word (لَلانَ)
    p22a_buckets[13].append(([], [4], [2], []))
    for c_pref in (7, 15):
        p22a_buckets[c_pref].append(([], [13, 4], [2], []))
    for c_li in (5, 13):
        add_al(c_li, [], ("1",), False)
        for c_pref in (7, 15):
            add_al(c_pref, [c_li], ("1", "1"), False)

    st_p22a = build_chunked_chain_subtables(gmap, p22a_cls, p22_bt, p22a_la, p22a_buckets)
    add_ccmp(wrap_extension_lookup(st_p22a, flags=IGNORE_MARKS))

    # --- Pass 2.2b: Non-الـ Hamzat Wasl (standalone ALIF_WASL_* + prefixed {وَ,فَ,لَ,بِ,كَ}+ا+wasl) ---
    # 1) Standalone remaining ALIF_WASL_START -> 1, ALIF_WASL_MID -> "" (keep ALIF_WASL_MID? WAIT!!
    #    HOLD ON!! We STILL need ALIF_WASL_MID visible for التقاء الساكنين in Pass 2.3/2.4!!
    #    DON'T convert ALIF_WASL_MID to DONE yet! Wait: in Pass 2.2a, ALIF_WASL_MID WAS converted to DONE[alif]!
    #    OH!! THANK GOODNESS WE JUST CAUGHT THAT!!
    #    If Pass 2.2a converted ALIF_WASL_MID -> DONE[alif], then Pass 2.3's `LookAhead = [SP_WORD, ALIF_WASL_MID]`
    #    WOULD NEVER MATCH `في البَيتِ`!!
    #    FIX: Emit a dedicated `DONE_WASL_A` glyph (instead of `DONE[alif]`) whenever `ALIF_WASL_MID` is emitted!
    #    Then `التقاء الساكنين` simply checks `LookAhead = [SP_WORD, DONE_WASL_A]` — works for BOTH الـ AND ابن/استغفر/الله/الذي!!)
    # WAIT A SECOND!! CHECK الله AND الذي IN PASS 2.1 TOO!!
    #   When الله or الذي starts with ALIF_WASL_MID (class 38), emitting `DONE_WASL_A` for ALIF_WASL_MID
    #   means `كَسا اللَّهُ`, `في الَّذي`, `في البَيتِ`, `في اِنتِظارِ` ALL end up with `DONE_WASL_A` at index 0!!
    #   OH!! WHAT A 1000-IQ CATCH RIGHT BEFORE COMPILING!!
    # Patch emit_lk[""] so ALIF_WASL_MID ALWAYS maps to [DONE_WASL_A, NOOP] instead of [DONE[alif], NOOP]!
    lookups[emit_lk[""]].SubTable[0].mapping[ALIF_WASL_MID] = [DONE_WASL_A, NOOP]

    # Now emit remaining non-الـ ALIF_WASL_START -> 1 and ALIF_WASL_MID -> DONE_WASL_A + NOOP!
    add_ccmp(make_mult_lookup({ALIF_WASL_START: [DONE[alif_li], B1], ALIF_WASL_MID: [DONE_WASL_A, NOOP]}, flags=IGNORE_MARKS))

    # Prefixed non-الـ hamzat wasl: one or two prefixes with their vowels (وَ, بِ, وَبِ, أَفَ, لَبِ) + ا + a sakin letter
    p22b_inp = {T[TAG_FATHA][LETTER_TO_IDX["أ"]]: 4}
    for ch in ("و", "ف", "ل", "ب", "ك"):
        li = LETTER_TO_IDX[ch]
        for ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA):
            p22b_inp[T[ti][li]] = 3 if ch in ("و", "ف") else 1
    p22b_inp[T[TAG_FATHA][lam_li]] = 5
    for ti in (TAG_DAMMA, TAG_KASRA):
        p22b_inp[T[ti][lam_li]] = 6
    for ti in (TAG_BARE, TAG_FATHA, TAG_DAMMA, TAG_KASRA):
        p22b_inp[T[ti][alif_li]] = 2
    p22b_bt = {g: 1 for g in all_T_glyphs}
    for g in DONE + [DONE_WASL_A]:
        p22b_bt[g] = 1
    one_prefix = [([], [2], la, act_list("1", "")) for la in sakin_start]

    def two_prefixes(*second):
        return [([], [c, 2], la, act_list("1", "1", "")) for c in second for la in sakin_start]

    not_word_start = ([1], [], [], [])
    p22b_rules = {
        1: [not_word_start, *one_prefix],                          # ب/ك
        3: [not_word_start, *two_prefixes(1, 5, 6), *one_prefix],  # و/ف
        4: [not_word_start, *two_prefixes(1, 3)],                  # أَ
        5: [not_word_start, *two_prefixes(1), *one_prefix],        # لَ
        6: [not_word_start, *one_prefix],                          # لِ
    }
    st_p22b = make_chain_fmt2_subtable(gmap, p22b_inp, p22b_bt, wasl_la, p22b_rules, list(p22b_inp.keys()))
    add_ccmp(wrap_extension_lookup([st_p22b], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.3: Identify Genuine MADD Letters (MADD_A, MADD_Y_MAQ, MADD_W, MADD_Y) [IGNORE_MARKS]
    #   Exact match to `is_madd_at(j)` in arud_engine.py!
    # -----------------------------------------------------------------------
    lk_to_madd = add_helper(make_single_lookup({
        T[TAG_BARE][alif_li]: MADD_A,
        T[TAG_SUKUN][alif_li]: MADD_A,
        T[TAG_FATHA][alif_li]: MADD_A,
        T[TAG_BARE][ymaq_li]: MADD_Y_MAQ,
        T[TAG_SUKUN][ymaq_li]: MADD_Y_MAQ,
        T[TAG_FATHA][ymaq_li]: MADD_Y_MAQ,
        T[TAG_BARE][waw_li]: MADD_W,
        T[TAG_SUKUN][waw_li]: MADD_W,  # also support explicit sukun on madd و/ي before wasl (فِيْ الْبَيْتِ)!
        T[TAG_BARE][ya_li]: MADD_Y,
        T[TAG_SUKUN][ya_li]: MADD_Y,
    }))
    # Note: wait! Don't mark diphthongs (بَيْنَ, حَوْمَلِ) with explicit SUKUN on يْ/وْ as MADD_W/MADD_Y
    # because bare consonant BEFORE explicit sukun shouldn't happen (diphthongs have explicit fatha بَ),
    # EXCEPT `MADD_W`/`MADD_Y` triggers `is_madd_at(i-1)` (bare consonant AFTER madd -> 1, like لَياليَ!).
    # In بَينَ, ي is bare anyway; only bare و/ي (TAG_BARE) should become MADD_W/MADD_Y, matching arud_engine.py!
    # Keep TAG_BARE only for و/ي to be 100% faithful to arud_engine.py!
    lookups[lk_to_madd].SubTable[0].mapping.pop(T[TAG_SUKUN][waw_li], None)
    lookups[lk_to_madd].SubTable[0].mapping.pop(T[TAG_SUKUN][ya_li], None)

    p23_inp = {
        T[TAG_BARE][alif_li]: 1,    # bare ا (check not plural وا at word end!)
        T[TAG_SUKUN][alif_li]: 2,   # اْ / اَ -> always madd mid-word
        T[TAG_FATHA][alif_li]: 2,
        T[TAG_BARE][ymaq_li]: 2,    # ى -> always madd mid-word
        T[TAG_SUKUN][ymaq_li]: 2,
        T[TAG_FATHA][ymaq_li]: 2,
        T[TAG_BARE][waw_li]: 3,     # bare و
        T[TAG_BARE][ya_li]: 4,      # bare ي
    }
    # Backtrack classes:
    #   1: any و (T[*][waw] or DONE[waw]) -> blocks plural ا at word end!
    #   2: any TAN_F / SH_TAN letter -> blocks trailing ا/ى after fathatan (دارًا, فتًى)!
    #   3: any other Arabic letter (means j > 0, NOT word start!)
    p23_bt = {}
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            if ti in (TAG_TAN_F, TAG_SH_TAN):
                p23_bt[g] = 2  # before the و rule, for سِوًى and هَوًى
            elif li == waw_li:
                p23_bt[g] = 3 if ti in (TAG_FATHA, TAG_SHADDA) else 1  # the dual دَعَوَا ends in a long ا
            else:
                p23_bt[g] = 3
    for li in range(36):
        p23_bt[DONE[li]] = 1 if li == waw_li else 3
    p23_bt[DONE_WASL_A] = 3

    # LookAhead classes for madd detection:
    #   1: bare ا (for plural وا check + glide before ا!)
    #   2: suk/fat/tanf ا OR bare/suk/fat/tanf ى (blocks و/ي from being madd!)
    #   3: bare و or bare ي (consecutive bare glides: عُيون، يُروي -> blocks first glide unless followed by 1/2!)
    #   4: any other Arabic letter
    p23_la = {}
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            if li == alif_li and ti == TAG_BARE:
                p23_la[g] = 1
            elif (li == alif_li and ti in (TAG_SUKUN, TAG_FATHA, TAG_TAN_F)) or (li == ymaq_li and ti in (TAG_BARE, TAG_SUKUN, TAG_FATHA, TAG_TAN_F)):
                p23_la[g] = 2
            elif li in (waw_li, ya_li) and ti == TAG_BARE:
                p23_la[g] = 3
            else:
                p23_la[g] = 4
    for g in DONE + [DONE_WASL_A]:
        p23_la[g] = 4

    p23_rules = {
        # Class 1: bare ا
        1: [
            # After TAN_F (class 2) and NOT followed by Arabic (1..4) -> trailing silent ا (not madd)
            ([2], [], [1], [(0, lk_to_madd)]),
            ([2], [], [2], [(0, lk_to_madd)]),
            ([2], [], [3], [(0, lk_to_madd)]),
            ([2], [], [4], [(0, lk_to_madd)]),
            ([2], [], [], []),
            # After و (class 1) and followed by Arabic (1..4) -> IS madd (e.g. أَبواب، قَوام، نَوايا!)
            ([1], [], [1], [(0, lk_to_madd)]),
            ([1], [], [2], [(0, lk_to_madd)]),
            ([1], [], [3], [(0, lk_to_madd)]),
            ([1], [], [4], [(0, lk_to_madd)]),
            # After و (class 1) at word end (no Arabic after) -> plural silent ا (NOT madd!)
            ([1], [], [], []),
            # After any other Arabic (class 3) -> IS madd!
            ([3], [], [], [(0, lk_to_madd)]),
        ],
        # Class 2: اْ/اَ/ى (mid-word, not trailing ى after fathatan)
        2: [
            ([2], [], [1], [(0, lk_to_madd)]),
            ([2], [], [2], [(0, lk_to_madd)]),
            ([2], [], [3], [(0, lk_to_madd)]),
            ([2], [], [4], [(0, lk_to_madd)]),
            ([2], [], [], []),
            ([1], [], [], [(0, lk_to_madd)]),
            ([3], [], [], [(0, lk_to_madd)]),
        ],
        # Class 3: bare و (only mid-word: bt in 1,2,3)
        3: [
            # Plural ـوا at word end (LA = [1] NOT followed by Arabic): if LA = [1, ar] -> NOT madd (e.g. دَواوين); else IS madd!
            *([([b], [], [1, c2], []) for b in (1, 2, 3) for c2 in (1, 2, 3, 4)]),
            *([([b], [], [1], [(0, lk_to_madd)]) for b in (1, 2, 3)]),
            # Before اْ/اَ/اً/ى (class 2) -> NOT madd (e.g. دَعواً, سَوى)
            *([([b], [], [2], []) for b in (1, 2, 3)]),
            # Before bare و/ي (class 3) followed by ا/ى (1 or 2) -> IS madd (e.g. مَرويّا -> wait: و before ي+ا -> و IS madd!)
            *([([b], [], [3, c2], [(0, lk_to_madd)]) for b in (1, 2, 3) for c2 in (1, 2)]),
            # Before bare و/ي (class 3) otherwise -> NOT madd (يُروي, يَنوي!)
            *([([b], [], [3], []) for b in (1, 2, 3)]),
            # Otherwise mid-word -> IS madd!
            *([([b], [], [], [(0, lk_to_madd)]) for b in (1, 2, 3)]),
        ],
        # Class 4: bare ي (only mid-word: bt in 1,2,3)
        4: [
            # Before ا/ى (1 or 2) -> NOT madd (تَعيا, نَوايا, لَيالي)
            *([([b], [], [1], []) for b in (1, 2, 3)]),
            *([([b], [], [2], []) for b in (1, 2, 3)]),
            # Before bare و/ي (3) followed by ا/ى (1 or 2) -> IS madd
            *([([b], [], [3, c2], [(0, lk_to_madd)]) for b in (1, 2, 3) for c2 in (1, 2)]),
            # Before bare و/ي (3) otherwise -> NOT madd (عُيون, غُيوم!)
            *([([b], [], [3], []) for b in (1, 2, 3)]),
            # Otherwise mid-word -> IS madd!
            *([([b], [], [], [(0, lk_to_madd)]) for b in (1, 2, 3)]),
        ],
    }
    st_p23 = make_chain_fmt2_subtable(gmap, p23_inp, p23_bt, p23_la, p23_rules, list(p23_inp.keys()))
    add_ccmp(wrap_extension_lookup([st_p23], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.3b: A last و or ي that is not a long vowel [IGNORE_MARKS]
    #   Exact match to `is_consonant_end` and `may_be_consonant_end` in arud_engine.py!
    #   - after a sakin letter (السَّهْو, هَواي): an open end, like any unmarked last letter -> HE_HA
    #   - after an unmarked letter that follows a vowel (الوَحي, يَدي): both readings -> HE_WY
    # -----------------------------------------------------------------------
    p23b_inp = {g: 1 for g in (MADD_W, MADD_Y, T[TAG_BARE][waw_li], T[TAG_BARE][ya_li])}  # bare after a long ا
    p23b_bt = {MADD_A: 1, T[TAG_BARE][LETTER_TO_IDX["آ"]]: 1}  # 1 = sakin letter, 2 = letter with a vowel
    for ch, li in LETTER_TO_IDX.items():
        p23b_bt[T[TAG_SUKUN][li]] = 1
        if ch not in LONG_VOWEL_LETTERS:
            p23b_inp[T[TAG_BARE][li]] = 2
        if ch not in ("ا", "ى"):
            for ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA, TAG_SHADDA):
                p23b_bt[T[ti][li]] = 2
    # Any letter or word space after it: not the end of the half
    p23b_la = {g: 1 for g in [*all_temp_to_li, *DONE, DONE_WASL_A, BIN_B, SP_WORD]}
    p23b_rules = {
        1: [([1], [], [1], []), ([1], [], [], [(0, emit_lk["he_ha"])])],
        2: [([2], [1], [1], []), ([2], [1], [], [(1, emit_lk["he_wy"]), (0, emit_lk[""])])],
    }
    st_p23b = make_chain_fmt2_subtable(gmap, p23b_inp, p23b_bt, p23b_la, p23b_rules, list(p23b_inp))
    add_ccmp(wrap_extension_lookup([st_p23b], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.4: Bare Consonant Rules + Silent Plural/Tanween Alif + التقاء الساكنين [IGNORE_MARKS]
    #   Run bare-consonant lookahead checks FIRST (while IS_MADD & اً/ىً are still intact!)
    # -----------------------------------------------------------------------
    # 2.4-: no word starts with a sakin -> a BARE first letter is '1' (لأَهلِ). ا and آ have their own rules.
    any_letter = {g: 1 for g in list(all_temp_to_li) + DONE + [DONE_WASL_A]}
    first_bare = {T[TAG_BARE][li]: 1 for li in range(36) if ARABIC_LETTERS[li] not in ("ا", "آ")}
    st_first = make_chain_fmt2_subtable(
        gmap, first_bare, any_letter, any_letter,
        {1: [([1], [], [], []), ([], [], [1], [(0, emit_lk["1"])])]},
        list(first_bare),
    )
    add_ccmp(wrap_extension_lookup([st_first], flags=IGNORE_MARKS))

    # 2.4a: BARE consonant -> emit '1' if:
    #   - followed by IS_MADD (داراً, يَقولُ, فِلَسطينُ, وَما, وَلاَ)
    #   - followed by word-end Al-Diwan اً or ىً (داراً, حِمىً, فَتىً)
    #   - followed by SHADDA or SH_TAN (بَنيَّ, عَلِيٌّ)
    #   - non-word-end and preceded by IS_MADD (لَياليَ, رَواسيَ)
    #   - word-end (not ا/ى) before [SP_WORD, DONE_WASL_A] (مِن البَيتِ, عَن الدّارِ)
    #   Also SUKUN consonant at word-end before [SP_WORD, DONE_WASL_A] -> emit '1'!
    madd_set = [MADD_A, MADD_Y_MAQ, MADD_W, MADD_Y]
    p24a_inp = {}
    for li in range(36):
        ch = ARABIC_LETTERS[li]
        p24a_inp[T[TAG_BARE][li]] = 2 if ch in ("ا", "ى") else 3 if ch == "آ" else 1  # آ is always 10, except before wasl
        p24a_inp[T[TAG_SUKUN][li]] = 4 if li == waw_li else 3

    p24a_bt = {g: 1 for g in madd_set}  # 1 = preceded by IS_MADD
    p24a_bt[T[TAG_BARE][waw_li]] = 2    # 2 = preceded by و (for plural وا check on class 2!)
    p24a_bt[T[TAG_SUKUN][waw_li]] = 2   #     (رَمَوْا)
    p24a_bt[T[TAG_DAMMA][waw_li]] = 2   #     (رَمَوُا)
    p24a_bt[DONE[waw_li]] = 2           #     (رَمَوُا before hamzat wasl)
    p24a_bt[MADD_W] = 3                 # 3 = preceded by MADD_W (both madd AND و!)
    for li in range(36):
        p24a_bt[T[TAG_TAN_F][li]] = 4   # 4 = preceded by TAN_F (for trailing silent ا/ى!)
        p24a_bt[T[TAG_SH_TAN][li]] = 4

    # LookAhead classes for 2.4a:
    #   1: IS_MADD
    #   2: Al-Diwan اً or ىً (TAN_F on ا or ى)
    #   3: SHADDA or SH_TAN
    #   4: any other Arabic letter
    #   5: SP_WORD
    #   6: DONE_WASL_A
    p24a_la = {}
    for g in madd_set:
        p24a_la[g] = 1
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            if ti == TAG_TAN_F and li in (alif_li, ymaq_li):
                p24a_la[g] = 2
            elif ti in (TAG_SHADDA, TAG_SH_TAN):
                p24a_la[g] = 3
            else:
                p24a_la[g] = 4
    for g in DONE + [DONE_WASL_A]:
        p24a_la[g] = 4
    p24a_la[T[TAG_BARE][alif_li]] = 7  # bare ا (for plural ـوا)
    p24a_la[SP_WORD] = 5
    p24a_la[DONE_WASL_A] = 6  # Note: DONE_WASL_A is only at word start after SP_WORD!
    p24a_la[BIN_B] = 6        # (بْ can also be inside a word)

    ar_la_24a = (1, 2, 3, 4, 6, 7)
    p24a_rules = {
        # Class 1: BARE non-ا/ى consonant
        1: [
            ([], [], [1], [(0, emit_lk["1"])]),               # before IS_MADD
            # Before word-end اً/ىً (class 2 NOT followed by Arabic):
            *([([], [], [2, c2], []) for c2 in ar_la_24a]),
            ([], [], [2], [(0, emit_lk["1"])]),
            ([], [], [3], [(0, emit_lk["1"])]),               # before SHADDA/SH_TAN
            # Non-word-end after IS_MADD (bt=1 or 3, LA in ar_la_24a):
            *([([b], [], [ca], [(0, emit_lk["1"])]) for b in (1, 3) for ca in ar_la_24a]),
            # Word-end before [SP_WORD, DONE_WASL_A]:
            ([], [], [5, 6], [(0, emit_lk["1"])]),
        ],
        # Class 2: BARE ا or ى (only silent plural ا after و, or trailing silent ا/ى after TAN_F!)
        2: [
            # If followed by Arabic -> not word-end, leave alone!
            *([([], [], [ca], []) for ca in ar_la_24a]),
            # Word-end after MADD_W / و -> plural silent alif (DONE_PLURAL_A + NOOP)!
            ([3], [], [], [(0, lk_emit_pl_a)]),
            ([2], [], [], [(0, lk_emit_pl_a)]),
            # Word-end after TAN_F/SH_TAN -> trailing silent alif/maqsura!
            ([4], [], [], [(0, emit_lk[""])]),
        ],
        # Class 3: SUKUN consonant at word-end before [SP_WORD, DONE_WASL_A] -> '1'!
        3: [
            ([], [], [5, 6], [(0, emit_lk["1"])]),
        ],
        # Class 4: SUKUN و, also before the silent plural ا (رَمَوا القَومَ -> رَمَوُ لقَومَ)
        4: [
            ([], [], [5, 6], [(0, emit_lk["1"])]),
            ([], [], [7, 5, 6], [(0, emit_lk["1"])]),
        ],
    }
    # Note: in class 2, lk_emit_pl_a only maps bare ا, not bare ى (if ى after و at word end, it's already MADD_Y_MAQ!)
    st_p24a = make_chain_fmt2_subtable(gmap, p24a_inp, p24a_bt, p24a_la, p24a_rules, list(p24a_inp.keys()))
    add_ccmp(wrap_extension_lookup([st_p24a], flags=IGNORE_MARKS))

    # 2.4b: Al-Diwan اً/ىً at word-end + التقاء الساكنين on IS_MADD & TANWEEN before [SP_WORD, DONE_WASL_A]
    p24b_inp = {
        T[TAG_TAN_F][alif_li]: 1,
        T[TAG_TAN_F][ymaq_li]: 2,
        MADD_A: 3,
        MADD_Y_MAQ: 3,
        MADD_Y: 3,
        MADD_W: 4,
    }
    for li in range(36):
        if li not in (alif_li, ymaq_li):
            p24b_inp[T[TAG_TAN_F][li]] = 5
        p24b_inp[T[TAG_TAN_DK][li]] = 5
        p24b_inp[T[TAG_SH_TAN][li]] = 6

    p24b_bt = {g: 1 for g in all_T_glyphs + madd_set + DONE + [DONE_WASL_A]}
    p24b_la = {g: 1 for g in all_T_glyphs + madd_set + DONE}
    p24b_la[DONE_PLURAL_A] = 2
    p24b_la[SP_WORD] = 3
    p24b_la[DONE_WASL_A] = p24b_la[BIN_B] = 4
    # Also trailing silent DONE[alif/ymaq] after TAN_F (dar+an+a before wasl!)
    p24b_la[DONE[alif_li]] = 5
    p24b_la[DONE[ymaq_li]] = 5

    p24b_rules = {
        # Class 1: Al-Diwan اً (only when preceded by Arabic & at word-end!)
        1: [
            *([([1], [], [c], []) for c in (1, 4)]),  # mid-word? skip
            ([1], [], [3, 4], [(0, lk_emit_tana_1)]),  # before wasl -> 1!
            ([1], [], [], [(0, lk_emit_tana_0)]),      # normal -> 0!
        ],
        # Class 2: Al-Diwan ىً
        2: [
            *([([1], [], [c], []) for c in (1, 4)]),
            ([1], [], [3, 4], [(0, lk_emit_tany_1)]),
            ([1], [], [], [(0, lk_emit_tany_0)]),
        ],
        # Class 3: MADD_A / MADD_Y_MAQ / MADD_Y at word end before [SP_WORD, DONE_WASL_A] -> drop!
        3: [
            ([], [], [3, 4], [(0, emit_lk[""])]),
        ],
        # Class 4: MADD_W at word end (or before DONE_PLURAL_A!) before [SP_WORD, DONE_WASL_A] -> drop!
        4: [
            ([], [], [3, 4], [(0, emit_lk[""])]),
            ([], [], [2, 3, 4], [(0, emit_lk[""])]),
        ],
        # Class 5: TAN_F / TAN_DK at word end (or before trailing silent ا/ى!) before [SP_WORD, DONE_WASL_A] -> 11!
        5: [
            ([], [], [3, 4], [(0, emit_lk["11"])]),
            ([], [], [5, 3, 4], [(0, emit_lk["11"])]),
        ],
        # Class 6: SH_TAN at word end (or before trailing silent ا/ى!) before [SP_WORD, DONE_WASL_A] -> 011!
        6: [
            ([], [], [3, 4], [(0, emit_lk["011"])]),
            ([], [], [5, 3, 4], [(0, emit_lk["011"])]),
        ],
    }
    st_p24b = make_chain_fmt2_subtable(gmap, p24b_inp, p24b_bt, p24b_la, p24b_rules, list(p24b_inp.keys()))
    add_ccmp(wrap_extension_lookup([st_p24b], flags=IGNORE_MARKS))

    # -----------------------------------------------------------------------
    # PASS 2.5: Saturation Rules (هاء الضمير + ميم الجمع + همزة آخر الشطر) & Default Emission!
    # -----------------------------------------------------------------------
    # 2.5a: Word-final هُ/هِ & plural مُ [IGNORE_MARKS]
    #   - ه (DAMMA/KASRA) preceded by Arabic:
    #       - Followed by Arabic -> mid-word, skip (normal '1')
    #       - Followed by [SP_WORD, DONE_WASL_A] -> before wasl, normal '1' (skip)
    #       - Followed by SP_WORD -> mid-line word-end! Emit `b1_ha` (Pass 2.6 saturates if prev bit == 1!)
    #       - Else (hemistich end!) -> Emit `NOOP, HE_HA`!
    #   - م (DAMMA) preceded by هُ/هِ/كُ/تُ:
    #       - Followed by Arabic -> mid-word, skip
    #       - Followed by [SP_WORD, DONE_WASL_A] -> before wasl, skip
    #       - Followed by SP_WORD -> mid-line plural mim! Emit `10` (`إشباع ميم الجمع`)!
    p25a_inp = {
        T[TAG_DAMMA][ha_li]: 1,
        T[TAG_KASRA][ha_li]: 1,
        T[TAG_DAMMA][mim_li]: 2,
    }
    # Plural ـهُم/ـهِم/ـكُم/ـتُم only: the م of الحاكِمُ or حُكمُ belongs to the word
    p25a_bt = {g: 1 for g in list(all_temp_to_li) + DONE}
    for ch in ("ه", "ك", "ت"):
        p25a_bt[T[TAG_DAMMA][LETTER_TO_IDX[ch]]] = 2
    p25a_bt[T[TAG_KASRA][ha_li]] = 2
    for g in (DONE_WASL_A, DONE_PLURAL_A, DONE_TAN_ALIF, DONE_TAN_YMAQ):
        p25a_bt[g] = 1

    p25a_la = {g: 1 for g in all_temp_to_li}
    for g in DONE + [DONE_PLURAL_A, DONE_TAN_ALIF, DONE_TAN_YMAQ]:
        p25a_la[g] = 1
    p25a_la[SP_WORD] = 2
    p25a_la[DONE_WASL_A] = p25a_la[BIN_B] = 3

    p25a_rules = {
        # هُ / هِ
        1: [
            *([([], [], [c], []) for c in (1, 3)]),     # mid-word -> normal
            ([], [], [2, 3], []),                       # before wasl -> normal '1'
            ([1], [], [2], [(0, emit_lk["b1_ha"])]),    # mid-line after Arabic -> b1_ha
            ([2], [], [2], [(0, emit_lk["b1_ha"])]),
            ([1], [], [], [(0, emit_lk["he_ha"])]),     # hemistich-end after Arabic -> NOOP, HE_HA!
            ([2], [], [], [(0, emit_lk["he_ha"])]),
        ],
        # مُ (plural mim)
        2: [
            *([([], [], [c], []) for c in (1, 3)]),     # mid-word -> normal
            ([], [], [2, 3], []),                       # before wasl -> normal '1'
            ([2], [], [2], [(0, emit_lk["10"])]),       # mid-line after ه/ك/ت -> 10!
        ],
    }
    st_p25a = make_chain_fmt2_subtable(gmap, p25a_inp, p25a_bt, p25a_la, p25a_rules, list(p25a_inp.keys()))
    add_ccmp(wrap_extension_lookup([st_p25a], flags=IGNORE_MARKS))

    # 2.5b: Default unconditional emission for ALL remaining non-DONE Arabic letters!
    def_emit_map = {}
    madda_li = LETTER_TO_IDX["آ"]
    for ti in range(N_TAGS):
        for li in range(36):
            g = T[ti][li]
            if li == madda_li:
                def_emit_map[g] = [DONE[li], B1, B0]
            elif ti == TAG_DAGGER:
                def_emit_map[g] = [DONE[li], B1, B0]
            elif ti == TAG_SH_TAN:
                def_emit_map[g] = [DONE[li], B0, B1, B0]
            elif ti == TAG_SHADDA:
                def_emit_map[g] = [DONE[li], B0, B1]
            elif ti in (TAG_TAN_F, TAG_TAN_DK):
                def_emit_map[g] = [DONE[li], B1, B0]
            elif ti in (TAG_FATHA, TAG_DAMMA, TAG_KASRA):
                def_emit_map[g] = [DONE[li], B1]
            else:  # TAG_BARE, TAG_SUKUN
                def_emit_map[g] = [DONE[li], B0]
    for g, li in [(MADD_A, alif_li), (MADD_Y_MAQ, ymaq_li), (MADD_W, waw_li), (MADD_Y, ya_li)]:
        def_emit_map[g] = [DONE[li], B0]
    add_ccmp(make_mult_lookup(def_emit_map, flags=IGNORE_MARKS))

    # 2.5c: Restore ALL temporary Base glyphs back to Kitab's exact nominal glyphs A[0..35] & space!
    restore_map = {DONE[li]: A[li] for li in range(36)}
    restore_map[DONE_WASL_A] = A[alif_li]
    restore_map[DONE_PLURAL_A] = A[alif_li]
    restore_map[DONE_TAN_ALIF] = A[alif_li]
    restore_map[DONE_TAN_YMAQ] = A[ymaq_li]
    restore_map[SP_WORD] = sp_g
    add_ccmp(make_single_lookup(restore_map, flags=0))

    # -----------------------------------------------------------------------
    # PASS 2.6: Prosodic Bit-Stream Normalization [FLAG_PROSODY, MFS=0 (PROSODY_SET)]
    #   1) Collapse consecutive SEP -> single SEP (so 3 spaces or '***' emits one SEP!)
    #   2) Resolve B1_HA: preceded by B1 -> B1, B0; else -> B1!
    #   3) Prepend Q[0] to the first bit of every hemistich!
    #   4) Append HE to the last bit of every hemistich (+ hemistich-final ishba: B1 -> B1, B0, HE)!
    # -----------------------------------------------------------------------
    # 2.6a: Collapse duplicate SEP
    lk_sep_blank = add_helper(make_single_lookup({SEP: BLANK}))
    st_sep_dedup = make_chain_fmt2_subtable(
        gmap, {SEP: 1}, {SEP: 1}, {},
        {1: [([1], [], [], [(0, lk_sep_blank)])]},
        [SEP]
    )
    add_ccmp(wrap_extension_lookup([st_sep_dedup], flags=FLAG_PROSODY, markFilterSet=0))

    # 2.6b: Resolve B1_HA (إشباع هاء الضمير!)
    lk_b1ha_10 = add_helper(make_mult_lookup({B1_HA: [B1, B0]}))
    lk_b1ha_1 = add_helper(make_single_lookup({B1_HA: B1}))
    st_b1ha = make_chain_fmt2_subtable(
        gmap, {B1_HA: 1}, {B1: 1}, {},
        {1: [([1], [], [], [(0, lk_b1ha_10)]), ([], [], [], [(0, lk_b1ha_1)])]},
        [B1_HA]
    )
    add_ccmp(wrap_extension_lookup([st_b1ha], flags=FLAG_PROSODY, markFilterSet=0))

    # 2.6c: Prepend Q[0] to the first bit (B0/B1/HE_HA) of each hemistich!
    lk_prep_q0 = add_helper(make_mult_lookup({B0: [Q[0], B0], B1: [Q[0], B1], HE_HA: [Q[0], HE_HA]}))
    st_prep_q0 = make_chain_fmt2_subtable(
        gmap, {B0: 1, B1: 1, HE_HA: 1}, {B0: 1, B1: 1, Q[0]: 1}, {},
        {1: [([1], [], [], []), ([], [], [], [(0, lk_prep_q0)])]},
        [B0, B1, HE_HA]
    )
    add_ccmp(wrap_extension_lookup([st_prep_q0], flags=FLAG_PROSODY, markFilterSet=0))

    # 2.6d: Append HE to the last bit of each hemistich (+ ishba B1 -> B1, B0, HE)!
    lk_end_he = add_helper(make_mult_lookup({B0: [B0, HE], B1: [B1, B0, HE]}))
    st_end_he = make_chain_fmt2_subtable(
        gmap, {B0: 1, B1: 1}, {}, {B0: 1, B1: 1, HE_HA: 1, HE_WY: 1, HE_WA: 1},
        {1: [([], [], [1], []), ([], [], [], [(0, lk_end_he)])]},
        [B0, B1]
    )
    add_ccmp(wrap_extension_lookup([st_end_he], flags=FLAG_PROSODY, markFilterSet=0))

    # 2.6e: Shift HE / HE_HA PAST any trailing user diacritics (e.g., [HE, uni0650] -> [BLANK, uni0650, HE],
    #   or [HE, uni0651, uni0650] -> [BLANK, uni0651, uni0650, HE])!
    #   Uses FLAG_MFS_ONLY (0x0010) + MFS=5 (HE_SHIFT_SET = {HE, HE_HA} + user marks), keeping Base glyphs visible
    #   so it ONLY crosses marks belonging to the SAME final base letter!
    #   This guarantees the final letter's haraka attaches to the letter via GPOS and NEVER jumps onto the badge!
    lk_he_to_blank = add_helper(make_single_lookup({HE: BLANK, HE_HA: BLANK}))
    lk_um_append_he = add_helper(make_mult_lookup({m: [m, HE] for m in user_mark_glyphs}))
    lk_um_append_heha = add_helper(make_mult_lookup({m: [m, HE_HA] for m in user_mark_glyphs}))
    he_sh_inp = {HE: 1, HE_HA: 2}
    for m in user_mark_glyphs:
        he_sh_inp[m] = 3
    st_he_shift = make_chain_fmt2_subtable(
        gmap, he_sh_inp, {}, {},
        {
            # HE followed by 2 user marks (e.g. shadda + vowel) or 1 user mark:
            1: [
                ([], [3, 3], [], [(2, lk_um_append_he), (0, lk_he_to_blank)]),
                ([], [3], [], [(1, lk_um_append_he), (0, lk_he_to_blank)]),
            ],
            # HE_HA followed by 2 user marks or 1 user mark:
            2: [
                ([], [3, 3], [], [(2, lk_um_append_heha), (0, lk_he_to_blank)]),
                ([], [3], [], [(1, lk_um_append_heha), (0, lk_he_to_blank)]),
            ],
        },
        [HE, HE_HA]
    )
    add_ccmp(wrap_extension_lookup([st_he_shift], flags=FLAG_MFS_ONLY, markFilterSet=5))

    # 2.6f: Also shift HE past any trailing silent letter (e.g. silent ى in نَدًى, silent ا in دَارًا or قَالُوا!)
    #   Uses FLAG_MFS_ONLY (0x0010) + MFS=6 (HE_SILENT_SET = {HE, NOOP}), keeping Base glyphs visible:
    #   [HE, A[alif]/A[ymaq], NOOP] -> [BLANK, A[alif]/A[ymaq], NOOP, HE]!
    lk_noop_append_he = add_helper(make_mult_lookup({NOOP: [NOOP, HE]}))
    he_sil_inp = {HE: 1, A[alif_li]: 2, A[ymaq_li]: 2, NOOP: 3}
    st_he_sil = make_chain_fmt2_subtable(
        gmap, he_sil_inp, {}, {},
        {1: [([], [2, 3], [], [(2, lk_noop_append_he), (0, lk_he_to_blank)])]},
        [HE]
    )
    add_ccmp(wrap_extension_lookup([st_he_sil], flags=FLAG_MFS_ONLY, markFilterSet=6))

    # 2.6g: A last letter typed without any mark may be a sakin or may have lost its vowel (الأَسَد for الأَسَدِ):
    #   [A[letter], B0, HE] -> [A[letter], NOOP, HE_HA]. A typed mark sits between B0 and HE, so it never matches.
    lk_b0_to_noop = add_helper(make_single_lookup({B0: NOOP}))
    lk_he_to_heha = add_helper(make_single_lookup({HE: HE_HA}))
    st_open_end = make_chain_fmt2_subtable(
        gmap, {B0: 1, HE: 2}, {A[li]: 1 for ch, li in LETTER_TO_IDX.items() if ch not in LONG_VOWEL_LETTERS}, {},
        {1: [([1], [2], [], [(1, lk_he_to_heha), (0, lk_b0_to_noop)])]},
        [B0]
    )
    add_ccmp(wrap_extension_lookup([st_open_end], flags=FLAG_MFS_ONLY, markFilterSet=7))

    # -----------------------------------------------------------------------
    # PASS 3: Execute the 342-State Hopcroft Multi-Meter DFA in ONE Single Pass!
    #   [FLAG_PROSODY (0x0016), MFS=0 (PROSODY_SET)]
    # -----------------------------------------------------------------------
    # Create SingleSubst helpers to map {B0, B1} -> Q[target_state] (only for reachable targets!)
    to_q_lk = {}
    for target_s in range(n_states):
        to_q_lk[target_s] = add_helper(make_single_lookup({B0: Q[target_s], B1: Q[target_s]}))

    dfa_inp = {B0: 1, B1: 2}
    dfa_bt = {Q[s]: s + 1 for s in range(n_states)}
    dfa_buckets = {1: [], 2: []}
    for s in range(n_states):
        nxt0, nxt1 = dfa.transitions[s]
        dfa_buckets[1].append(([s + 1], [], [], [(0, to_q_lk[nxt0])]))
        dfa_buckets[2].append(([s + 1], [], [], [(0, to_q_lk[nxt1])]))

    st_dfa = build_chunked_chain_subtables(gmap, dfa_inp, dfa_bt, {}, dfa_buckets)
    add_ccmp(wrap_extension_lookup(st_dfa, flags=FLAG_PROSODY, markFilterSet=0))
    print(f"   Pass 3  ({n_states}-state DFA): {n_states * 2} transitions -> {len(st_dfa)} subtables")

    # -----------------------------------------------------------------------
    # PASS 3b: Terminal Evaluation at HE, HE_HA, HE_WY and HE_WA [FLAG_PROSODY, MFS=0]
    #   Maps HE / HE_HA / HE_WY / HE_WA -> SUB[sid] | RES_SHORT | RES_BRK!
    # -----------------------------------------------------------------------
    term_target_lks = {}
    def get_term_lk(target_g: str) -> int:
        if target_g not in term_target_lks:
            term_target_lks[target_g] = add_helper(make_single_lookup(dict.fromkeys((HE, HE_HA, HE_WY, HE_WA), target_g)))
        return term_target_lks[target_g]

    term_inp = {HE: 1, HE_HA: 2, HE_WY: 3, HE_WA: 4}
    term_buckets = {1: [], 2: [], 3: [], 4: []}
    for s in range(n_states):
        # 1) Normal HE
        subs = dfa.accept_sets[s]
        if subs:
            tgt = SUB[dfa.subset_to_id[subs]]
        elif s != dfa.dead_state and min_depths[s] < 8:
            tgt = RES_SHORT
        else:
            tgt = RES_BRK
        term_buckets[1].append(([s + 1], [], [], [(0, get_term_lk(tgt))]))

        # 2) Open end (HE_HA): a final هُ/هِ or an unmarked last letter, read as saturated '10' or pausal '0'!
        s10 = dfa.transitions[dfa.transitions[s][1]][0]
        if dfa.open_end_sets[s]:
            tgt_ha = SUB[dfa.subset_to_id[dfa.open_end_sets[s]]]
        elif s10 != dfa.dead_state and min_depths[s] < 6:
            tgt_ha = RES_SHORT
        else:
            tgt_ha = RES_BRK
        term_buckets[2].append(([s + 1], [], [], [(0, get_term_lk(tgt_ha))]))

        # 3) A last و or ي that may be a long vowel or not (HE_WY)
        # 4) A last وا that may be the plural or not (HE_WA)
        for cls, end_sets in ((3, dfa.waw_ya_end_sets), (4, dfa.waw_alif_end_sets)):
            if end_sets[s]:
                tgt = SUB[dfa.subset_to_id[end_sets[s]]]
            elif s10 != dfa.dead_state and min_depths[s] < 6:
                tgt = RES_SHORT
            else:
                tgt = RES_BRK
            term_buckets[cls].append(([s + 1], [], [], [(0, get_term_lk(tgt))]))

    st_term = build_chunked_chain_subtables(gmap, term_inp, dfa_bt, {}, term_buckets)
    add_ccmp(wrap_extension_lookup(st_term, flags=FLAG_PROSODY, markFilterSet=0))

    # -----------------------------------------------------------------------
    # PASS 4: Full Two-Hemistich Compatibility Resolution [FLAG_PROSODY, MFS=1 (RESULT_SET)]
    #   Sees ONLY `[res_sadr] [SEP] [res_ajuz]`!
    # -----------------------------------------------------------------------
    res_to_m_lk = {}
    for mi in range(len(METERS_LIST)):
        res_to_m_lk[mi] = add_helper(make_single_lookup({SUB[sid]: RES_M[mi] for sid in range(1, n_subsets + 1)}))
    lk_sub_to_hide = add_helper(make_single_lookup({SUB[sid]: RES_HIDE for sid in range(1, n_subsets + 1)}))
    lk_sub_to_brk = add_helper(make_single_lookup({SUB[sid]: RES_BRK for sid in range(1, n_subsets + 1)}))

    p4_inp = {SUB[sid]: sid for sid in range(1, n_subsets + 1)}
    c_sep = n_subsets + 1
    p4_inp[SEP] = c_sep

    p4_buckets = defaultdict(list)
    n_compat = n_mismatch = 0
    for sid_a in range(1, n_subsets + 1):
        subs_a = dfa.subset_list[sid_a - 1]
        for sid_b in range(1, n_subsets + 1):
            subs_b = dfa.subset_list[sid_b - 1]
            best_a = METER_TO_IDX[dfa.best_single_meter(subs_a)]
            best_b = METER_TO_IDX[dfa.best_single_meter(subs_b)]
            common = common_submeters(subs_a, subs_b)
            if common:
                # Compatible full verse! Hide redundant sadr badge, show resolved meter on ajuz!
                m_common = METER_TO_IDX[dfa.best_single_meter(common)]
                p4_buckets[sid_a].append(([], [c_sep, sid_b], [], [(2, res_to_m_lk[m_common]), (0, lk_sub_to_hide)]))
                n_compat += 1
            else:
                # Incompatible pair (e.g. kamil_tam vs kamil_majzu, or basit_tam vs sari)!
                # Determine which half is more likely the broken shortened half:
                clash = clashing_half(subs_a, subs_b)
                forms_a, forms_b = {form_of(x) for x in subs_a}, {form_of(x) for x in subs_b}
                a_has_majzu = any(x.endswith(("_majzu", "_mash", "_manhuk")) for x in forms_a)
                a_has_tam = any(not x.endswith(("_majzu", "_mash", "_manhuk")) for x in forms_a)
                b_has_tam = any(not x.endswith(("_majzu", "_mash", "_manhuk")) for x in forms_b)
                if clash:
                    # Two halves of one form that only clash over their endings
                    best_a = best_b = METER_TO_IDX[base_meter(clash[0])]
                    sadr_broken = clash[1] == "sadr"
                else:
                    sadr_broken = (a_has_majzu and not a_has_tam and b_has_tam) or (avg_lens[sid_a] + 2.0 <= avg_lens[sid_b])
                if sadr_broken:
                    # Sadr is the broken shortened half!
                    p4_buckets[sid_a].append(([], [c_sep, sid_b], [], [(2, res_to_m_lk[best_b]), (0, lk_sub_to_brk)]))
                else:
                    # Ajuz is the broken/mismatched half!
                    p4_buckets[sid_a].append(([], [c_sep, sid_b], [], [(2, lk_sub_to_brk), (0, res_to_m_lk[best_a])]))
                n_mismatch += 1

    st_p4 = build_chunked_chain_subtables(gmap, p4_inp, {}, {}, p4_buckets)
    add_ccmp(wrap_extension_lookup(st_p4, flags=FLAG_PROSODY, markFilterSet=1))
    print(f"   Pass 4  (2-Hemi Compat): {n_compat} compat + {n_mismatch} mismatch pairs -> {len(st_p4)} subtables")

    # 4b: Resolve any remaining single-hemistich SUB[sid] -> RES_M[best] and RES_SHORT -> RES_HIDE
    single_res_map = {SUB[sid]: RES_M[METER_TO_IDX[dfa.best_single_meter(dfa.subset_list[sid - 1])]] for sid in range(1, n_subsets + 1)}
    single_res_map[RES_SHORT] = RES_HIDE
    add_ccmp(make_single_lookup(single_res_map, flags=0))

    # -----------------------------------------------------------------------
    # PASS 5: Backward Error Propagation [ReverseChainSingleSubst Type 8, FLAG_PROSODY, MFS=2 (PROP_SET)]
    #   Turns EVERY Q[*] and NOOP in a broken hemistich into ERR_FLAG, stopping cleanly at SEP / RES_M / RES_HIDE!
    # -----------------------------------------------------------------------
    prop_map = {g: ERR_FLAG for g in Q + [NOOP]}
    add_ccmp(make_rev8_lookup(gmap, prop_map, [RES_BRK, ERR_FLAG], flags=FLAG_PROSODY, mfs=2))

    # -----------------------------------------------------------------------
    # PASS 6: Cleanup all remaining invisible DFA/control marks -> BLANK (except ERR_FLAG, RES_BRK, RES_M!)
    # -----------------------------------------------------------------------
    clean_marks_map = {g: BLANK for g in Q + [NOOP, SEP, RES_HIDE, B0, B1, B1_HA, HE, HE_HA, HE_WY, HE_WA]}
    add_ccmp(make_single_lookup(clean_marks_map, flags=0))

    # -----------------------------------------------------------------------
    # Prepend our ccmp pipeline BEFORE Kitab's L01!
    # -----------------------------------------------------------------------
    gsub = font["GSUB"].table
    shift = len(lookups)
    shift_gsub_lookups(gsub, shift)
    gsub.LookupList.Lookup = lookups + gsub.LookupList.Lookup

    # -----------------------------------------------------------------------
    # Append POST-RLIG visual lookups (in `calt` + `ss01` / `ss02` / `ss03`)!
    # -----------------------------------------------------------------------
    # Post 1: Deduplicate consecutive ERR_FLAG on the same base glyph (flags=0x0010, MFS=3 ERR_SET)
    #   Note: FLAG_MFS_ONLY (0x0010) keeps Base glyphs visible, so [ERR_FLAG] followed by ERR_FLAG
    #   only matches when BOTH are attached to the SAME base glyph!
    lk_err_to_blank = len(gsub.LookupList.Lookup)
    gsub.LookupList.Lookup.append(make_single_lookup({ERR_FLAG: BLANK}))

    calt_dedup_idx = len(gsub.LookupList.Lookup)
    st_dedup = make_chain_fmt2_subtable(
        gmap, {ERR_FLAG: 1}, {ERR_FLAG: 1}, {},
        {1: [([1], [], [], [(0, lk_err_to_blank)])]},
        [ERR_FLAG]
    )
    gsub.LookupList.Lookup.append(wrap_extension_lookup([st_dedup], flags=FLAG_MFS_ONLY, markFilterSet=3))

    # Post 2: Width-matched red wavy underline substitution on ERR_FLAG!
    # Pick the smallest bucket >= glyph advanceWidth so wide final letters (e.g. ب/ت/س) leave zero gaps!
    bt_bucket = {}
    for gn in orig_kitab_base_glyphs:
        aw = hmtx[gn][0]
        target_w = max(aw, WAVE_WIDTHS[0])
        best_w = next((w for w in WAVE_WIDTHS if w >= target_w), WAVE_WIDTHS[-1])
        bt_bucket[gn] = WAVE_WIDTHS.index(best_w) + 1

    wave_lk_idxs = []
    for w in WAVE_WIDTHS:
        wave_lk_idxs.append(len(gsub.LookupList.Lookup))
        gsub.LookupList.Lookup.append(make_single_lookup({ERR_FLAG: WAVE_G[w]}))

    calt_wave_idx = len(gsub.LookupList.Lookup)
    wave_rules = {1: [([i + 1], [], [], [(0, wave_lk_idxs[i])]) for i in range(len(WAVE_WIDTHS))]}
    st_wave = make_chain_fmt2_subtable(gmap, {ERR_FLAG: 1}, bt_bucket, {}, wave_rules, [ERR_FLAG])
    gsub.LookupList.Lookup.append(wrap_extension_lookup([st_wave], flags=FLAG_MFS_ONLY, markFilterSet=3))

    # Fallback: any unmatched ERR_FLAG -> BLANK
    calt_err_fallback_idx = len(gsub.LookupList.Lookup)
    gsub.LookupList.Lookup.append(make_single_lookup({ERR_FLAG: BLANK}))

    # Post 3: Replace RES_M[*] -> BADGE_M[*] and RES_BRK -> pk_badge_broken!
    badge_map = {RES_M[mi]: BADGE_M[METERS_LIST[mi]] for mi in range(len(METERS_LIST))}
    badge_map[RES_BRK] = "pk_badge_broken"
    calt_badge_idx = len(gsub.LookupList.Lookup)
    gsub.LookupList.Lookup.append(make_single_lookup(badge_map))

    # Stylistic sets (appended AFTER calt!):
    # ss01: Underline only (hide ALL badges, keep red wavy underline!)
    ss01_idx = len(gsub.LookupList.Lookup)
    gsub.LookupList.Lookup.append(make_single_lookup({g: BLANK for g in list(BADGE_M.values()) + ["pk_badge_broken"]}))

    # ss02: Writer alert mode (hide valid meter badges, keep red wavy underline + 'مكسور' badge on broken!)
    ss02_idx = len(gsub.LookupList.Lookup)
    gsub.LookupList.Lookup.append(make_single_lookup({g: BLANK for g in BADGE_M.values()}))

    # ss03: Raw Kitab mode (hide ALL badges AND ALL red wavy underlines!)
    ss03_idx = len(gsub.LookupList.Lookup)
    gsub.LookupList.Lookup.append(make_single_lookup({g: BLANK for g in list(BADGE_M.values()) + ["pk_badge_broken"] + list(WAVE_G.values())}))

    # Wire features!
    post_calt = [calt_dedup_idx, calt_wave_idx, calt_err_fallback_idx, calt_badge_idx]
    for fr in gsub.FeatureList.FeatureRecord:
        if fr.FeatureTag == "ccmp":
            fr.Feature.LookupListIndex = ccmp_main + list(fr.Feature.LookupListIndex)
        elif fr.FeatureTag == "calt":
            fr.Feature.LookupListIndex = list(fr.Feature.LookupListIndex) + post_calt

    # Add ss01, ss02, ss03 features to FeatureList and every Script/LangSys!
    def add_feature(tag: str, lk_indices: list[int]):
        feat = ot.Feature()
        feat.FeatureParams = None
        feat.LookupListIndex = list(lk_indices)
        feat.LookupCount = len(lk_indices)
        frec = ot.FeatureRecord()
        frec.FeatureTag = tag
        frec.Feature = feat
        f_idx = len(gsub.FeatureList.FeatureRecord)
        gsub.FeatureList.FeatureRecord.append(frec)
        gsub.FeatureList.FeatureCount = len(gsub.FeatureList.FeatureRecord)
        for srec in gsub.ScriptList.ScriptRecord:
            sc = srec.Script
            if sc.DefaultLangSys:
                sc.DefaultLangSys.FeatureIndex.append(f_idx)
                sc.DefaultLangSys.FeatureCount = len(sc.DefaultLangSys.FeatureIndex)
            for lrec in sc.LangSysRecord:
                lrec.LangSys.FeatureIndex.append(f_idx)
                lrec.LangSys.FeatureCount = len(lrec.LangSys.FeatureIndex)

    add_feature("ss01", [ss01_idx])
    add_feature("ss02", [ss02_idx])
    add_feature("ss03", [ss03_idx])

    # Update font metadata
    update_name_table(font, "Poetry Kitab", "Poetry Kitab Regular", "PoetryKitab-Regular", FONT_VERSION)
    font["head"].fontRevision = float(FONT_VERSION)

    # Save TTF & WOFF2!
    dist_dir = ROOT / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    ttf_path = dist_dir / "PoetryKitab.ttf"
    woff2_path = dist_dir / "PoetryKitab.woff2"

    font.save(str(ttf_path))
    font_w2 = TTFont(str(ttf_path))
    font_w2.flavor = "woff2"
    font_w2.save(str(woff2_path))

    elapsed = time.time() - t0
    stats = {
        "ttf_bytes": ttf_path.stat().st_size,
        "woff2_bytes": woff2_path.stat().st_size,
        "total_glyphs": len(font.getGlyphOrder()),
        "dfa_states": n_states,
        "accept_subsets": n_subsets,
        "total_gsub_lookups": len(gsub.LookupList.Lookup),
        "build_seconds": round(elapsed, 2),
    }
    (dist_dir / "build_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(f"\nCompiled PoetryKitab in {elapsed:.1f}s:")
    print(f"  TTF:    {ttf_path} ({stats['ttf_bytes']/1024:.1f} KB)")
    print(f"  WOFF2:  {woff2_path} ({stats['woff2_bytes']/1024:.1f} KB)")
    print(f"  Glyphs: {stats['total_glyphs']:,} | GSUB Lookups: {stats['total_gsub_lookups']}")


if __name__ == "__main__":
    compile_poetry_font()
