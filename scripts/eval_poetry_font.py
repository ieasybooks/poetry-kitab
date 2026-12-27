#!/usr/bin/env python3
"""True End-to-End HarfBuzz Benchmark for compiled dist/PoetryKitab.ttf.

Zero Python prosody simulation: every verse is shaped directly through uharfbuzz
with dist/PoetryKitab.ttf, and predictions are read ONLY from the emitted OpenType
glyphs (`pk_badge_*` and `pk_wave_*`).

Evaluates on:
  1. Strictly held-out Shawared Test Split (170 unseen poems, 6,659 abyat + 2,230 broken verses)
  2. Independent Public Third-Party Benchmark: arud-mizan `fasih_items.json` (193 items,
     direct apples-to-apples comparison against pyarud, arud-mizan, GPT-6.2, Claude 5.5)
  3. Shaping speed, stylistic set toggles (ss01/ss02/ss03), and zero-leak verification.
"""
from __future__ import annotations

import json
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import uharfbuzz as hb
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from arud_engine import AR_SET, METER_EN_TO_AR
from prepare_data import corrupt_hemistich

METER_AR_TO_EN = {v: k for k, v in METER_EN_TO_AR.items()}


class HarfBuzzPoetryEvaluator:
    def __init__(self, ttf_path: Path):
        self.font = TTFont(str(ttf_path))
        self.gorder = self.font.getGlyphOrder()
        self.hb_font = hb.Font(hb.Face(hb.Blob.from_file_path(str(ttf_path))))

    def shape(self, text: str, features: dict[str, bool] | None = None):
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        if features:
            hb.shape(self.hb_font, buf, features)
        else:
            hb.shape(self.hb_font, buf)
        # Note: HarfBuzz returns RTL buffers in visual left-to-right order.
        # Reverse to logical reading order (sadr first, ajuz second)!
        infos = list(reversed(buf.glyph_infos))
        gs = [self.gorder[i.codepoint] for i in infos]
        badges = [g.replace("pk_badge_", "") for g in gs if g.startswith("pk_badge_")]
        waves = sum(1 for g in gs if g.startswith("pk_wave_"))
        leaks = [g for g in gs if g.startswith("pk_") and not g.startswith(("pk_badge_", "pk_wave_", "pk_blank"))]
        return badges, waves, leaks

    def eval_single_hemistich(self, text: str):
        badges, waves, leaks = self.shape(text)
        is_sound = (len(badges) == 1 and badges[0] != "broken" and waves == 0)
        meter = badges[0] if is_sound else None
        return is_sound, meter, waves, leaks

    def eval_two_hemistich_bayt(self, sadr: str, ajuz: str):
        """Shape `sadr   ajuz` in ONE HarfBuzz shaping call and read logical-order badges!"""
        line = f"{sadr}   {ajuz}"
        badges, waves, leaks = self.shape(line)
        # Logical order (sadr first, ajuz second):
        # - Sound compatible bayt: sadr badge hidden -> badges == [meter] and waves == 0!
        # - Broken sadr only: badges == ['broken', ajuz_meter] and waves > 0!
        # - Broken ajuz only: badges == [sadr_meter, 'broken'] and waves > 0!
        # - Both broken:      badges == ['broken', 'broken'] and waves > 0!
        if len(badges) == 1 and badges[0] != "broken" and waves == 0:
            return True, badges[0], None, waves, leaks
        broken_side = None
        if len(badges) == 2:
            if badges[0] == "broken" and badges[1] == "broken":
                broken_side = "both"
            elif badges[0] == "broken":
                broken_side = "sadr"
            elif badges[1] == "broken":
                broken_side = "ajz"
        elif len(badges) == 1 and badges[0] == "broken":
            # One side was short (<8b) and one broke -> check which side by individual shape if needed
            broken_side = "unknown"
        meter = next((b for b in badges if b != "broken"), None)
        return False, meter, broken_side, waves, leaks


def run_heldout_shawared(ev: HarfBuzzPoetryEvaluator):
    print("=" * 78)
    print("BENCHMARK 1: STRICTLY HELD-OUT SHAWARED TEST SET (170 UNSEEN POEMS)")
    print("=" * 78)
    test_poems = json.load(open(ROOT / "data/test_poems.json", encoding="utf-8"))
    test_valid = json.load(open(ROOT / "data/test_valid_hemis.json", encoding="utf-8"))
    test_broken = json.load(open(ROOT / "data/test_broken_hemis.json", encoding="utf-8"))

    # 1A. All 6,659 unseen abyat (13,318 hemistichs) — full-bayt & single-hemistich!
    t0 = time.time()
    h_tot = h_ok = h_ex = leaks_tot = 0
    b_tot = b_ok = b_ex = 0
    by_meter = defaultdict(Counter)

    for p in test_poems:
        gt = p["meter"]
        for b in p["abyat"]:
            for side in ("sadr", "ajuz"):
                ok_h, m_h, _, leaks = ev.eval_single_hemistich(b[side])
                h_tot += 1
                leaks_tot += len(leaks)
                by_meter[gt]["h_tot"] += 1
                if ok_h:
                    h_ok += 1
                    by_meter[gt]["h_ok"] += 1
                    if m_h == gt:
                        h_ex += 1
                        by_meter[gt]["h_ex"] += 1

            ok_b, m_b, _, _, leaks = ev.eval_two_hemistich_bayt(b["sadr"], b["ajuz"])
            b_tot += 1
            leaks_tot += len(leaks)
            by_meter[gt]["b_tot"] += 1
            if ok_b:
                b_ok += 1
                by_meter[gt]["b_ok"] += 1
                if m_b == gt:
                    b_ex += 1
                    by_meter[gt]["b_ex"] += 1

    dt = time.time() - t0
    print(f"Shaped {h_tot:,} single hemistichs + {b_tot:,} full verses in {dt:.2f}s "
          f"({(h_tot + b_tot)/dt:,.0f} lines/sec, {1000*dt/(h_tot + b_tot):.3f} ms/line) | Leaks: {leaks_tot}")
    print(f"\n  ALL HELD-OUT SINGLE HEMISTICHS ({h_tot:,}):")
    print(f"    Sound Accepted:       {h_ok:,}/{h_tot:,} ({100*h_ok/h_tot:.2f}%)")
    print(f"    Exact Meter Match:    {h_ex:,}/{h_tot:,} ({100*h_ex/h_tot:.2f}%)")
    print(f"\n  ALL HELD-OUT FULL VERSES / ABYAT ({b_tot:,}, 2 hemistichs shaped on 1 line):")
    print(f"    Sound Accepted:       {b_ok:,}/{b_tot:,} ({100*b_ok/b_tot:.2f}%)")
    print(f"    Exact Meter Match:    {b_ex:,}/{b_tot:,} ({100*b_ex/b_tot:.2f}%)")
    print(f"    Meter Acc (if sound): {b_ex:,}/{b_ok:,} ({100*b_ex/max(b_ok,1):.2f}%)")

    print("\n  Per-meter held-out breakdown:")
    for m in sorted(by_meter, key=lambda x: -by_meter[x]["b_tot"]):
        d = by_meter[m]
        print(
            f"    {m:11s} ({METER_EN_TO_AR[m]:8s}) | n_abyat={d['b_tot']:4d} | "
            f"hemi_ok={100*d['h_ok']/d['h_tot']:5.1f}% | bayt_ok={100*d['b_ok']/d['b_tot']:5.1f}% | "
            f"meter|ok={100*d['b_ex']/max(d['b_ok'],1):5.1f}%"
        )

    # 1B. Stratified Broken Detection (Single-Hemistich AND Full-Bayt!)
    # Single-hemistich on test_valid (2,244) + test_broken (2,230)
    sv_ok = sum(1 for x in test_valid if ev.eval_single_hemistich(x["text"])[0])
    sb_tot = Counter()
    sb_caught = Counter()
    for x in test_broken:
        ok, _, _, _ = ev.eval_single_hemistich(x["text"])
        sb_tot[x["error_type"]] += 1
        if not ok:
            sb_caught[x["error_type"]] += 1

    # Full-bayt broken detection on stratified unseen test abyat (up to 150 per meter, ~1,800 abyat!)
    dev_poems = json.load(open(ROOT / "data/dev_poems.json", encoding="utf-8"))
    vocab = list(dict.fromkeys(
        w for p in dev_poems[:100] for b in p["abyat"]
        for w in (b["sadr"] + " " + b["ajuz"]).split()
        if 2 <= sum(c in AR_SET for c in w) <= 6
    ))
    rng = random.Random(2026)
    modes = ["drop_word", "insert_word", "drop_syllable", "add_syllable", "swap_word_len", "flip_sukun_vowel"]
    abyat_by_m = defaultdict(list)
    for p in test_poems:
        for b in p["abyat"]:
            abyat_by_m[p["meter"]].append((p["meter"], b["sadr"], b["ajuz"]))
    strat_abyat = []
    for m, lst in sorted(abyat_by_m.items()):
        rng.shuffle(lst)
        strat_abyat.extend(lst[:150])

    fb_sound_ok = 0
    fb_brk_tot = Counter()
    fb_brk_caught = Counter()
    fb_side_exact = Counter()
    for idx, (gt, sadr, ajuz) in enumerate(strat_abyat):
        ok_v, _, _, _, _ = ev.eval_two_hemistich_bayt(sadr, ajuz)
        if ok_v:
            fb_sound_ok += 1
        mode = modes[idx % len(modes)]
        side = "sadr" if (idx % 2 == 0) else "ajz"
        orig = sadr if side == "sadr" else ajuz
        cor = corrupt_hemistich(orig, rng, vocab, mode)
        if not cor or cor == orig:
            continue
        s2, a2 = (cor, ajuz) if side == "sadr" else (sadr, cor)
        ok_c, _, pred_side, _, _ = ev.eval_two_hemistich_bayt(s2, a2)
        fb_brk_tot[mode] += 1
        if not ok_c:
            fb_brk_caught[mode] += 1
            if pred_side == side:
                fb_side_exact[mode] += 1

    n_fb_v = len(strat_abyat)
    n_fb_b = sum(fb_brk_tot.values())
    c_fb_b = sum(fb_brk_caught.values())
    tp = c_fb_b
    fn = n_fb_b - c_fb_b
    tn = fb_sound_ok
    fp = n_fb_v - fb_sound_ok
    prec = tp / max(tp + fp, 1)
    rec = tp / max(tp + fn, 1)
    f1 = 2 * prec * rec / max(prec + rec, 1e-9)
    bal = 0.5 * (tn / n_fb_v + tp / n_fb_b)

    print(f"\n  STRATIFIED HELD-OUT BROKEN vs SOUND DETECTION (Full 2-Hemistich Verse):")
    print(f"    Sound Accepted (TN):  {tn:,}/{n_fb_v:,} ({100*tn/n_fb_v:.2f}%) | FPR: {100*fp/n_fb_v:.2f}%")
    print(f"    Broken Caught  (TP):  {tp:,}/{n_fb_b:,} ({100*tp/n_fb_b:.2f}%)")
    print(f"    Precision: {100*prec:.2f}% | Recall: {100*rec:.2f}% | F1: {100*f1:.2f}% | Balanced Acc: {100*bal:.2f}%")
    for mode in modes:
        nt = fb_brk_tot[mode]
        nc = fb_brk_caught[mode]
        ns = fb_side_exact[mode]
        sc = sb_caught[mode]
        st = sb_tot[mode]
        print(f"      {mode:18s}: single_hemi={100*sc/max(st,1):5.1f}% | full_bayt={100*nc/nt:5.1f}% (exact_side={100*ns/nt:5.1f}%)")

    return {
        "all_hemis": {"n": h_tot, "sound_ok": h_ok, "exact_meter": h_ex},
        "all_abyat": {"n": b_tot, "sound_ok": b_ok, "exact_meter": b_ex, "meter_given_ok": b_ex / max(b_ok, 1)},
        "strat_bayt": {
            "n_sound": n_fb_v, "sound_ok": tn,
            "n_broken": n_fb_b, "broken_caught": tp,
            "precision": prec, "recall": rec, "f1": f1, "balanced": bal,
            "per_mode": {m: {"n": fb_brk_tot[m], "caught": fb_brk_caught[m], "exact_side": fb_side_exact[m]} for m in modes},
        },
        "speed_lines_per_sec": (h_tot + b_tot) / dt,
        "leaks": leaks_tot,
    }


def run_arud_mizan_external(ev: HarfBuzzPoetryEvaluator):
    print("\n" + "=" * 78)
    print("BENCHMARK 2: INDEPENDENT PUBLIC BENCHMARK (arud-mizan/fasih_items.json, 193 items)")
    print("=" * 78)
    items = json.load(open(ROOT / "data/arud_mizan/fasih_items.json", encoding="utf-8"))
    overrides = json.load(open(ROOT / "data/arud_mizan/gold_overrides.json", encoding="utf-8"))

    # Evaluate both WITH gold_overrides (matching arud-mizan README table!) and RAW!
    def score_pass(use_overrides: bool):
        m_tot = m_ok = 0
        s_tot = s_ok = 0
        b_tot = b_ok = b_side_ok = 0
        failures = []
        for it in items:
            iid = it["item"]
            ov = overrides.get(iid, {}) if use_overrides else {}
            if ov.get("exclude"):
                continue
            # Also exclude broken copy of an excluded sound item? Check arud-mizan convention:
            # README says 125 sound, 62 broken, 124 meter -> 4 excluded sound (F070S, F101S, F017S, F012S -> 129-4=125),
            # 1 disputed meter (F114S -> 125-1=124), and broken copies of excluded sound items (64-2=62)!
            base_s = it["id"] + "S"
            if use_overrides and not it["metrical"] and overrides.get(base_s, {}).get("exclude"):
                continue

            ok_hb, pred_m_en, pred_side, waves, leaks = ev.eval_two_hemistich_bayt(it["sadr"], it["ajz"])
            pred_m_ar = METER_EN_TO_AR.get(pred_m_en, "") if pred_m_en else ""

            if it["metrical"]:
                s_tot += 1
                if ok_hb:
                    s_ok += 1
                else:
                    failures.append(("FN_SOUND", iid, it["meter"], pred_m_ar, pred_side, it["sadr"], it["ajz"]))
                # Meter task (evaluated on all sound items except disputed F114S)
                if ov.get("meter") != "متنازع":
                    m_tot += 1
                    accepted_meters = ov.get("accept") or [ov.get("meter") or it["meter"]]
                    if pred_m_ar in accepted_meters:
                        m_ok += 1
                    else:
                        # If one side broke, still check if the font named the right meter on the valid half!
                        if not ok_hb and pred_m_ar in accepted_meters:
                            m_ok += 1
            else:
                b_tot += 1
                if not ok_hb:
                    b_ok += 1
                    if pred_side == it["broken_hemi"]:
                        b_side_ok += 1
                else:
                    failures.append(("FP_BROKEN", iid, it["meter"], pred_m_ar, it["broken_hemi"], it["sadr"], it["ajz"]))

        bal = 0.5 * (s_ok / max(s_tot, 1) + b_ok / max(b_tot, 1))
        return {
            "meter_ok": m_ok, "meter_tot": m_tot,
            "sound_ok": s_ok, "sound_tot": s_tot,
            "broken_ok": b_ok, "broken_tot": b_tot,
            "side_ok": b_side_ok,
            "balanced": bal,
            "failures": failures,
        }

    res_gold = score_pass(use_overrides=True)
    res_raw = score_pass(use_overrides=False)
    print(f"  [Gold Overrides — exact arud-mizan README protocol]")
    print(f"    Meter:                {100*res_gold['meter_ok']/res_gold['meter_tot']:5.1f}% ({res_gold['meter_ok']}/{res_gold['meter_tot']})")
    print(f"    Sound judged sound:   {100*res_gold['sound_ok']/res_gold['sound_tot']:5.1f}% ({res_gold['sound_ok']}/{res_gold['sound_tot']})")
    print(f"    Broken caught:        {100*res_gold['broken_ok']/res_gold['broken_tot']:5.1f}% ({res_gold['broken_ok']}/{res_gold['broken_tot']})")
    print(f"    Balanced Accuracy:    {100*res_gold['balanced']:5.1f}%")
    print(f"    Broken hemi named:    {100*res_gold['side_ok']/res_gold['broken_tot']:5.1f}% ({res_gold['side_ok']}/{res_gold['broken_tot']})")
    print(f"\n  [Raw Labels (no exclusions)]")
    print(f"    Meter: {100*res_raw['meter_ok']/res_raw['meter_tot']:.1f}% | Sound: {100*res_raw['sound_ok']/res_raw['sound_tot']:.1f}% | "
          f"Broken: {100*res_raw['broken_ok']/res_raw['broken_tot']:.1f}% | Balanced: {100*res_raw['balanced']:.1f}%")

    print("\n  Head-to-head vs arud-mizan public leaderboard (Classical 193 verses, meter not given):")
    print("    pyarud 2.0.0     (Python):   Meter 56.5% | Sound 30.4% | Broken 100.0% | Balanced 65.2% | Side 33.9%")
    print("    arud-mizan 0.1.0 (Python):   Meter 82.3% | Sound 84.8% | Broken  58.1% | Balanced 71.4% | Side 35.5%")
    print(f"    PoetryKitab 1.0  (TTF Font): Meter {100*res_gold['meter_ok']/res_gold['meter_tot']:4.1f}% | "
          f"Sound {100*res_gold['sound_ok']/res_gold['sound_tot']:4.1f}% | Broken {100*res_gold['broken_ok']/res_gold['broken_tot']:5.1f}% | "
          f"Balanced {100*res_gold['balanced']:4.1f}% | Side {100*res_gold['side_ok']/res_gold['broken_tot']:4.1f}%")
    print("    GPT-6.2 Sol      (LLM):      Meter 97.6% | Sound 91.2% | Broken  96.8% | Balanced 94.0% | Side 93.5%")
    print("    Claude Opus 5.5  (LLM):      Meter 100.% | Sound 92.8% | Broken 100.0% | Balanced 96.4% | Side 96.8%")

    if res_gold["failures"]:
        print(f"\n  Sample misses on external benchmark ({len(res_gold['failures'])} total):")
        for kind, iid, gt, pred, side, s, a in res_gold["failures"][:10]:
            print(f"    [{kind}] {iid} gt={gt} pred={pred} side={side} | {s}   {a}")
    return {"gold": {k: v for k, v in res_gold.items() if k != "failures"}, "raw": {k: v for k, v in res_raw.items() if k != "failures"}}


def run_feature_checks(ev: HarfBuzzPoetryEvaluator):
    print("\n" + "=" * 78)
    print("BENCHMARK 3: OPENTYPE STYLISTIC SETS (ss01/ss02/ss03) & FEATURE CHECKS")
    print("=" * 78)
    valid_line = "قِفَا نَبْكِ مِنْ ذِكْرَى حَبِيبٍ وَمَنْزِلِ   بِسِقْطِ اللِّوَى بَيْنَ الدَّخُولِ فَحَوْمَلِ"
    broken_line = "قِفَا نَبْكِ مِنْ حَبِيبٍ وَمَنْزِلِ   بِسِقْطِ اللِّوَى بَيْنَ الدَّخُولِ فَحَوْمَلِ"
    for fname, feats in [("Default", {}), ("ss01 (Underline only)", {"ss01": True}), ("ss02 (Writer alert)", {"ss02": True}), ("ss03 (Raw Kitab)", {"ss03": True})]:
        bv, wv, lv = ev.shape(valid_line, feats)
        bb, wb, lb = ev.shape(broken_line, feats)
        print(f"  {fname:24s} | valid: badges={bv} waves={wv} | broken: badges={bb} waves={wb} | leaks={lv+lb}")


def main():
    if not (ROOT / "data/test_poems.json").exists():
        raise SystemExit("Missing data/test_poems.json. Run scripts/prepare_data.py first.")
    has_external = (ROOT / "data/arud_mizan/fasih_items.json").exists()
    ttf_path = ROOT / "dist/PoetryKitab.ttf"
    ev = HarfBuzzPoetryEvaluator(ttf_path)
    r1 = run_heldout_shawared(ev)
    r2 = run_arud_mizan_external(ev) if has_external else None
    run_feature_checks(ev)
    if r2 is None:
        print("\nSkipped the arud-mizan benchmark: data/arud_mizan/ is not in this repository.")
        print("dist/benchmark_results.json was left unchanged.")
        return
    out = ROOT / "dist/benchmark_results.json"
    out.write_text(json.dumps({"shawared_heldout": r1, "arud_mizan_external": r2}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved full benchmark results to {out}")


if __name__ == "__main__":
    main()
