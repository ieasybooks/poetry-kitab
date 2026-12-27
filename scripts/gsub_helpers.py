"""Small GSUB table builders used by build_poetry_font.py.

Copied unchanged from Tashkeel Kitab's scripts/build_font.py (same authors, MIT) so
this repository builds on its own, without a second checkout.
"""
from __future__ import annotations

from collections import defaultdict

from fontTools.otlLib.builder import buildCoverage, buildLookup
from fontTools.ttLib.tables import otTables as ot


def shift_gsub_lookups(gsub_table, offset: int):
    for fr in gsub_table.FeatureList.FeatureRecord:
        fr.Feature.LookupListIndex = [idx + offset for idx in fr.Feature.LookupListIndex]
    for lk in gsub_table.LookupList.Lookup:
        for st in lk.SubTable:
            inner = st.ExtSubTable if hasattr(st, "ExtSubTable") else st
            if getattr(inner, "SubstLookupRecord", None):
                for rec in inner.SubstLookupRecord:
                    rec.LookupListIndex += offset
            if getattr(inner, "SubRuleSet", None):
                for rs in inner.SubRuleSet:
                    if rs:
                        for r in rs.SubRule:
                            for rec in r.SubstLookupRecord:
                                rec.LookupListIndex += offset
            if getattr(inner, "SubClassSet", None):
                for cs in inner.SubClassSet:
                    if cs:
                        for r in cs.SubClassRule:
                            for rec in r.SubstLookupRecord:
                                rec.LookupListIndex += offset
            if getattr(inner, "ChainSubRuleSet", None):
                for rs in inner.ChainSubRuleSet:
                    if rs:
                        for r in rs.ChainSubRule:
                            for rec in r.SubstLookupRecord:
                                rec.LookupListIndex += offset
            if getattr(inner, "ChainSubClassSet", None):
                for cs in inner.ChainSubClassSet:
                    if cs:
                        for r in cs.ChainSubClassRule:
                            for rec in r.SubstLookupRecord:
                                rec.LookupListIndex += offset


def make_single_lookup(mapping: dict, flags: int = 0):
    st = ot.SingleSubst()
    st.mapping = mapping
    return buildLookup([st], flags=flags)


def make_mult_lookup(mapping: dict, flags: int = 0):
    st = ot.MultipleSubst()
    st.Format = 1
    st.mapping = mapping
    return buildLookup([st], flags=flags)


def make_class_def(class_map: dict):
    cd = ot.ClassDef()
    cd.classDefs = class_map
    return cd


def make_chain_fmt2_subtable(
    gmap: dict,
    input_class_map: dict,
    backtrack_class_map: dict,
    lookahead_class_map: dict,
    rules_by_first_class: dict,
    coverage_glyphs: list,
):
    st = ot.ChainContextSubst()
    st.Format = 2
    st.Coverage = buildCoverage(sorted(set(coverage_glyphs), key=gmap.__getitem__), gmap)
    st.BacktrackClassDef = make_class_def(backtrack_class_map)
    st.InputClassDef = make_class_def(input_class_map)
    st.LookAheadClassDef = make_class_def(lookahead_class_map)

    max_cls = max(rules_by_first_class.keys()) if rules_by_first_class else 0
    class_sets = [None] * (max_cls + 1)
    for cls_id, rule_list in rules_by_first_class.items():
        cs = ot.ChainSubClassSet()
        cs.ChainSubClassRule = []
        for bt, inp_tail, la, actions in rule_list:
            r = ot.ChainSubClassRule()
            r.Backtrack = list(bt)
            r.Input = list(inp_tail)
            r.LookAhead = list(la)
            recs = []
            for seq_idx, lk_idx in sorted(actions, reverse=True):
                rec = ot.SubstLookupRecord()
                rec.SequenceIndex = seq_idx
                rec.LookupListIndex = lk_idx
                recs.append(rec)
            r.SubstLookupRecord = recs
            cs.ChainSubClassRule.append(r)
        cs.ChainSubClassRuleCount = len(cs.ChainSubClassRule)
        class_sets[cls_id] = cs

    st.ChainSubClassSet = class_sets
    st.ChainSubClassSetCount = len(class_sets)
    return st


def build_chunked_chain_subtables(
    gmap: dict,
    input_class_map: dict,
    backtrack_class_map: dict,
    lookahead_class_map: dict,
    rules_by_first_class: dict,
    max_bytes_est: int = 44000,
):
    cls_to_glyphs = defaultdict(list)
    for g, cid in input_class_map.items():
        cls_to_glyphs[cid].append(g)

    def rule_bytes(rule):
        bt, inp_tail, la, acts = rule
        return 10 + 2 * (len(bt) + len(inp_tail) + len(la)) + 4 * len(acts)

    base_overhead = 2200
    subtables = []
    cur_buckets = defaultdict(list)
    cur_cov = []
    cur_bytes = base_overhead

    def flush():
        nonlocal cur_buckets, cur_cov, cur_bytes
        if not cur_buckets:
            return
        subtables.append(
            make_chain_fmt2_subtable(
                gmap,
                input_class_map,
                backtrack_class_map,
                lookahead_class_map,
                cur_buckets,
                cur_cov,
            )
        )
        cur_buckets = defaultdict(list)
        cur_cov = []
        cur_bytes = base_overhead

    for cls_id in sorted(rules_by_first_class.keys()):
        for r in rules_by_first_class[cls_id]:
            rb = rule_bytes(r)
            if cur_bytes + rb > max_bytes_est and cur_buckets:
                flush()
            if cls_id not in cur_buckets:
                cur_cov.extend(cls_to_glyphs[cls_id])
                cur_bytes += 4
            cur_buckets[cls_id].append(r)
            cur_bytes += rb
    flush()
    return subtables
