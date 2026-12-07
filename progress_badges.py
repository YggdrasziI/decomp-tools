#!/usr/bin/env python3
r"""Draw the README progress badges from the objdiff report, without decomp.dev.

Outputs, one folder per game version (shield-style SVG, one per measure, all code of
the built modules; regions come from decomp.toml; the first three unless
[progress] headline_badges = false):
  progress/<version>/fuzzy.svg    fuzzy match percentage    (fuzzy_match_percent)
  progress/<version>/perfect.svg  perfectly matched code    (matched_code_percent)
  progress/<version>/linked.svg   code linked from source (complete_code_percent)
  progress/<version>/card.svg     progress card: code, data and functions, then code
                                  by region (decomp.toml [regions]) and by module
                                  ([progress] module_files), or by the report's
                                  progress categories, each as a stacked bar
                                  (fuzzy, perfect, linked) with perfect / total counts
  progress/<version>/history.csv  one line per --record, for the HEAD commit: record
                                  after committing the unit, then commit progress/;
                                  with modules kept apart, also the whole_* columns
                                  (the headline and those modules together)
  progress/<version>/<prefix>_{fuzzy,perfect,linked}.svg, whole.svg
                                  optional badges ([progress] apart_badges, whole_badge)
  progress/<version>/map.svg      optional ([progress] map = true): a treemap of all the
                                  code, one block per part (the headline by region,
                                  then the modules kept apart by group or module, the
                                  ones not built yet counted as unmatched), one tile
                                  per row of the card, filled with cells of map_cell
                                  bytes (linked, perfect, fuzzy, not matched)

Usage:
  python tools/common/progress_badges.py                      # draw from the objdiff report
  python tools/common/progress_badges.py --record             # also append the current state to history.csv
  python tools/common/progress_badges.py --version <ID>       # game version (default: first of decomp.toml)

decomp.toml `[paths] progress_report`: the report read here, when it is not
`[paths] report`. `[progress]` (all optional; without module_files or source_module
the card has no module rows):
  rows = "categories"                  # rows from the report's progress categories
                                       # (objdiff.json), then the code no category
                                       # claims; regions and modules are not read
  region_title = "Code by region"      # heading of the region rows
  section_totals = true                # the region and module headings carry their
                                       # total (counts, percentage and bar); the
                                       # apart_total row becomes the module heading
  [[progress.region_groups]]           # region rows gathered under a group row (its
  label = "Libraries"                  # sums), the members indented below it, at the
  regions = ["C library", "C++ runtime"]  # place of the first member
  region_note = "region bounds are approximate"
                                       # footnote after the counts when the card has
                                       # regions (e.g. where the bounds come from)
  module_files = "config/{version}/arm9/**/delinks.txt"
                                       # ds-decomp delinks files: the module of a source
                                       # unit is the folder of the file that lists it
  module_folders = { arm9 = "main" }   # folder -> module name, as in the gap unit names
  source_module = '^src/overlays/(\w+)/'
                                       # module of a source unit from its path (first
                                       # group), when no module file lists it
  default_module = "main"              # module of the units nothing else places
  gap_unit = '_dsd_gap@(\w+?)_\d+$'    # module of an automatic unit, from its name
  apart = 'ov\d+'                      # modules whose addresses overlap (overlays): left
                                       # out of the regions; with regions, only these get
                                       # a module row
  module_title = "Code by module"      # heading of the module rows
  headline = "main"                    # module whose units alone make the Code, Data
                                       # and Functions rows, the badges and history.csv
                                       # (default: every unit of the report)
  apart_total_label = "All overlays"   # first row of the module rows: every module
  [progress.apart_total]               # kept apart, built or not, against this many
  ULES01213 = 4695852                  # bytes of code per version (the modules not
                                       # built yet count as unmatched)
  headline_badges = false              # no fuzzy, perfect and linked badges of the
                                       # headline (default: true)
  apart_badges = "overlays"            # also the three badges of the modules kept apart
                                       # (against apart_total), files <prefix>_<badge>.svg
  whole_badge = "Whole game"           # also whole.svg: perfect code of the headline and
                                       # of the modules kept apart, against both totals
  map = true                           # also map.svg, the progress map
  map_cell = 2048                      # bytes per cell of the map (default: about
                                       # 3000 cells, a power of two)
  map_label = "BOOT.BIN"               # block of the headline code on the map
                                       # (default: its module label, else "Code")
                                       # region_groups are one tile each on the map;
                                       # with section_totals, the block headings carry
                                       # their counts when they fit
  [[progress.apart_groups]]            # module rows by group, not one per module: the
  label = "Task overlays"              # modules whose name matches `modules`, against
  modules = '\w+_task'                 # `total` bytes per version (the modules not
  total = { ULES01213 = 2440124 }      # built yet count as unmatched)
  [progress.module_labels]             # row labels, in this order first
  main = "Main"
"""

import argparse
import csv
import datetime
import json
import math
import os
import re
import subprocess
from xml.sax.saxutils import escape

import decomp_config as config

ROOT = str(config.ROOT)
GAME_TITLE = config.TITLE
DEFAULT_VERSION = config.DEFAULT_VERSION
PROGRESS = config.CONFIG.get("progress", {})

# (file name, label, report measure, color)
BADGES = [
    ("fuzzy", "Fuzzy", "fuzzy_match_percent", "#a28c64"),
    ("perfect", "Perfect", "matched_code_percent", "#3584e4"),
    ("linked", "Linked", "complete_code_percent", "#26a269"),
]


# Card colors (light, dark): bars are stacked fuzzy > perfect > linked.
CARD_COLORS = {
    "bg": ("#ffffff", "#0d1117"),
    "border": ("#d0d7de", "#30363d"),
    "text": ("#1f2328", "#e6edf3"),
    "muted": ("#656d76", "#8d96a0"),
    "track": ("#eaeef2", "#21262d"),
    "fuzzy": ("#a28c64", "#a28c64"),
    "perfect": ("#3584e4", "#3584e4"),
    "linked": ("#26a269", "#2ec27e"),
}

HISTORY_FIELDS = [
    "date", "commit", "code_fuzzy_pct", "code_matched_pct", "code_linked_pct",
    "functions_matched", "functions_total",
]


def pct(measures, key):
    return float(measures.get(key, 0.0) or 0.0)


def headline_measures(report, version):
    """Measures of the headline (`[progress] headline`): the report's own, or the
    sums over the units of that module only, in the same keys."""
    module = PROGRESS.get("headline")
    if not module:
        return report["measures"]
    sources = unit_sources(version)
    sums = dict.fromkeys(("total_code", "matched_code", "complete_code", "total_data",
                          "matched_data", "complete_data", "total_functions",
                          "matched_functions", "total_units", "complete_units"), 0)
    fuzzy = 0.0
    for unit in report.get("units", []):
        if unit_module(unit, sources) != module:
            continue
        m = unit.get("measures", {})
        for key in sums:
            sums[key] += int(m.get(key, 0) or 0)
        fuzzy += pct(m, "fuzzy_match_percent") * int(m.get("total_code", 0) or 0)
    out = dict(sums)
    for key, total in (("matched_code", "total_code"), ("complete_code", "total_code"),
                       ("matched_data", "total_data"), ("complete_data", "total_data"),
                       ("matched_functions", "total_functions")):
        out[key + "_percent"] = sums[key] / sums[total] * 100 if sums[total] else 0.0
    out["fuzzy_match_percent"] = fuzzy / sums["total_code"] if sums["total_code"] else 0.0
    return out


def git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def text_width(text):
    """Rough width of 11px Verdana text, enough to size a badge."""
    narrow = sum(1 for c in text if c in "ijlt.,: %1")
    return 7 * (len(text) - narrow) + 4 * narrow


def badge(label, value, color):
    """A flat shield: grey label on the left, colored value on the right."""
    lw = text_width(label) + 12
    vw = text_width(value) + 12
    w = lw + vw
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="20" role="img" aria-label="{escape(label)}: {escape(value)}">
<title>{escape(label)}: {escape(value)}</title>
<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>
<clipPath id="r"><rect width="{w}" height="20" rx="3" fill="#fff"/></clipPath>
<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="#555"/><rect x="{lw}" width="{vw}" height="20" fill="{color}"/><rect width="{w}" height="20" fill="url(#s)"/></g>
<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">
<text x="{lw / 2}" y="15" fill="#010101" fill-opacity=".3">{escape(label)}</text><text x="{lw / 2}" y="14">{escape(label)}</text>
<text x="{lw + vw / 2}" y="15" fill="#010101" fill-opacity=".3">{escape(value)}</text><text x="{lw + vw / 2}" y="14">{escape(value)}</text>
</g>
</svg>
"""


def write_badge(out_dir, name, label, share, color):
    with open(os.path.join(out_dir, name + ".svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write(badge(label, "{:.2f}%".format(share), color))


def draw_badges(report, out_dir, version):
    """The headline badges; with `apart_badges`, the same three for the modules kept
    apart; with `whole_badge`, one for all the code. Returns the files written."""
    m = headline_measures(report, version)
    names = []
    for name, label, key, color in BADGES if PROGRESS.get("headline_badges", True) else []:
        write_badge(out_dir, name, label, pct(m, key), color)
        names.append(name + ".svg")
    apart = apart_row(report, version)
    prefix = PROGRESS.get("apart_badges")
    if prefix and apart:
        _, total, fuzzy, perfect, linked = apart
        for (name, label, _, color), value in zip(BADGES, (fuzzy, perfect, linked)):
            write_badge(out_dir, f"{prefix}_{name}", label, value / total * 100, color)
            names.append(f"{prefix}_{name}.svg")
    whole = PROGRESS.get("whole_badge")
    sums = whole_measures(report, version)
    if whole and sums:
        total, _, perfect, _ = sums
        write_badge(out_dir, "whole", whole, perfect / total * 100 if total else 0.0, BADGES[1][3])
        names.append("whole.svg")
    return names


def whole_measures(report, version):
    """(total, fuzzy, perfect, linked) code bytes of the headline and of the modules
    kept apart together (these against `[progress.apart_total]`), or None without
    modules kept apart."""
    apart = apart_row(report, version)
    if not apart:
        return None
    m = headline_measures(report, version)
    total = int(m.get("total_code", 0) or 0)
    return (total + apart[1], pct(m, "fuzzy_match_percent") / 100 * total + apart[2],
            int(m.get("matched_code", 0) or 0) + apart[3], int(m.get("complete_code", 0) or 0) + apart[4])


def symbol_addresses(version):
    """{name: address} of the functions named in the symbol files of a version
    (`[paths] symbol_files`): splat lines `name = 0xADDR;`, or ds-decomp lines
    `name kind:function(...) addr:0xADDR` (data symbols of that format are skipped).
    The objdiff report gives section offsets, not addresses; func_<addr> names carry
    their address (function_address)."""
    addrs = {}
    for path in config.symbol_files(version):
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = (re.match(r"\s*(\S+)\s*=\s*(0x[0-9a-fA-F]+);", line)
                     or re.match(r"(\S+) kind:function\S* addr:(0x[0-9a-fA-F]+)", line))
                if m:
                    addrs.setdefault(m.group(1), int(m.group(2), 16))
    return addrs


def function_address(name, addrs):
    m = re.fullmatch(r"func_([0-9A-Fa-f]{8})", name)
    return int(m.group(1), 16) if m else addrs.get(name, 0)


def unit_sources(version):
    """{source path: module} from the module files (`[progress] module_files`):
    `<path>:` lines of ds-decomp delinks.txt files; the module is the file's folder
    name, renamed by `module_folders`."""
    pattern = PROGRESS.get("module_files")
    if not pattern:
        return {}
    renames = PROGRESS.get("module_folders", {})
    sources = {}
    for path in sorted(config.ROOT.glob(pattern.replace("{version}", version))):
        module = renames.get(path.parent.name, path.parent.name)
        with open(path, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"(\S+\.(?:c|cc|cp|cpp|s)):\s*$", line)
                if m:
                    sources[m.group(1)] = module
    return sources


def unit_module(unit, sources):
    """Module of a report unit: from its name for an automatic unit (`gap_unit`),
    else from the module file that lists its source, else from the source path
    (`source_module`); `default_module` ("other" if unset) when none says."""
    m = re.match(PROGRESS.get("gap_unit", r"_dsd_gap@(\w+?)_\d+$"), unit["name"])
    if m:
        return m.group(1)
    source = unit.get("metadata", {}).get("source_path", "")
    if source in sources:
        return sources[source]
    pattern = PROGRESS.get("source_module")
    m = re.match(pattern, source) if pattern and source else None
    if m:
        return m.group(1)
    return PROGRESS.get("default_module", "other")


def is_apart(module):
    apart = PROGRESS.get("apart")
    return bool(apart) and re.fullmatch(apart, module) is not None


def module_measures(report, version, apart_only=False, keyed=False):
    """[(label, total, fuzzy, perfect, linked)] code bytes per module (the module
    name instead of its label when `keyed`). Modules come from unit names and module
    files, not addresses: overlays share theirs."""
    if not (PROGRESS.get("module_files") or PROGRESS.get("source_module")):
        return []
    sources = unit_sources(version)
    labels = PROGRESS.get("module_labels", {})
    sums = {}
    for unit in report.get("units", []):
        module = unit_module(unit, sources)
        if apart_only and not is_apart(module):
            continue
        total = int(unit.get("measures", {}).get("total_code", 0) or 0)
        if not total:
            continue
        acc = sums.setdefault(module, [0, 0.0, 0, 0])
        for fn in unit.get("functions", []):
            size = int(fn.get("size", 0))
            score = float(fn.get("fuzzy_match_percent", 0.0) or 0.0)
            acc[1] += size * score / 100
            acc[2] += size if score == 100 else 0
        acc[0] += total
        acc[3] += total if unit.get("metadata", {}).get("complete") else 0
    order = [k for k in labels if k in sums] + sorted(k for k in sums if k not in labels)
    return [(k if keyed else labels.get(k, k), *sums[k]) for k in order]


def region_measures(report, regions, version):
    """[(label, total, fuzzy, perfect, linked)] code bytes per region, from every
    function of the report (split or not), placed by its address. Units of the
    modules kept apart (overlays) are left out: their addresses overlap."""
    if not regions:
        return []
    addrs = symbol_addresses(version)
    apart = bool(PROGRESS.get("apart"))
    sources = unit_sources(version) if apart else {}
    sums = {label: [0, 0.0, 0, 0] for label, _ in regions}
    other = [0, 0.0, 0, 0]
    for unit in report.get("units", []):
        if apart and is_apart(unit_module(unit, sources)):
            continue
        linked = bool(unit.get("metadata", {}).get("complete"))
        for fn in unit.get("functions", []):
            # The report gives the address when the objects carry it; otherwise
            # it comes from the name or the symbol files
            virtual = fn.get("metadata", {}).get("virtual_address")
            addr = int(virtual) if virtual else function_address(fn["name"], addrs)
            size = int(fn.get("size", 0))
            score = float(fn.get("fuzzy_match_percent", 0.0) or 0.0)
            acc = next((sums[label] for label, ranges in regions
                        if any(s <= addr < e for s, e in ranges)), other)
            acc[0] += size
            acc[1] += size * score / 100
            acc[2] += size if score == 100 else 0
            acc[3] += size if linked else 0
    rows = [(label, *sums[label]) for label, _ in regions]
    if other[0]:
        rows.append(("Other", *other))
    return rows


def category_measures(report):
    """[(label, total, fuzzy, perfect, linked)] code bytes per progress category of
    the report, then the code no category claims yet."""
    total = int(report["measures"].get("total_code", 0) or 0)
    rows, claimed = [], 0
    for cat in report.get("categories", []):
        m = cat.get("measures", {})
        size = int(m.get("total_code", 0) or 0)
        if not size:
            continue
        claimed += size
        rows.append((cat.get("name", cat.get("id", "?")), size, pct(m, "fuzzy_match_percent") / 100 * size,
                     int(m.get("matched_code", 0) or 0), int(m.get("complete_code", 0) or 0)))
    if total > claimed:
        rows.append(("Not attributed yet", total - claimed, 0, 0, 0))
    return rows


def linked_functions(report, version):
    module = PROGRESS.get("headline")
    sources = unit_sources(version) if module else {}
    return sum(len(u.get("functions", [])) for u in report.get("units", [])
               if u.get("metadata", {}).get("complete")
               and (not module or unit_module(u, sources) == module))


def apart_total_row(modules, version):
    """The first module row: every module kept apart against `[progress.apart_total]`
    bytes, the modules not built yet counted as unmatched; None without it."""
    total = PROGRESS.get("apart_total", {}).get(version)
    if not total or not modules:
        return None
    label = PROGRESS.get("apart_total_label", "All modules apart")
    built = [sum(row[i] for row in modules) for i in range(1, 5)]
    return (label, max(int(total), built[0]), *built[1:])


def apart_row(report, version):
    """The row of every module kept apart (apart_total_row), or None."""
    return apart_total_row(module_measures(report, version, apart_only=True), version)


def group_rows(modules, version):
    """[(label, total, fuzzy, perfect, linked)] per `[[progress.apart_groups]]`, from
    keyed module rows: each group against its own total for the version, the
    modules not built yet counted as unmatched."""
    rows = []
    for group in PROGRESS.get("apart_groups", []):
        built = [0, 0.0, 0, 0]
        for key, *values in modules:
            if re.fullmatch(group["modules"], key):
                built = [a + b for a, b in zip(built, values)]
        total = int(group.get("total", {}).get(version, 0) or 0)
        rows.append((group["label"], max(total, built[0]), *built[1:]))
    return rows


def grouped_regions(regions):
    """[(level, label, total, fuzzy, perfect, linked)]: the region rows, those of a
    `[[progress.region_groups]]` group under its sum row, at its first member."""
    groups = PROGRESS.get("region_groups", [])
    member = {name: g for g in groups for name in g["regions"]}
    by_label = {row[0]: row for row in regions}
    out, done = [], set()
    for row in regions:
        group = member.get(row[0])
        if not group:
            out.append((0, *row))
            continue
        if group["label"] in done:
            continue
        done.add(group["label"])
        rows = [by_label[name] for name in group["regions"] if name in by_label]
        sums = [sum(r[i] for r in rows) for i in range(1, 5)]
        out.append((0, group["label"], *sums))
        out.extend((1, *r) for r in rows)
    return out


def card(report, version, commit):
    """An SVG card: overall code, data and functions, then code by region; each
    bar is stacked (fuzzy, perfect, linked) with the raw counts beside it."""
    m = headline_measures(report, version)

    def num(key):
        return int(m.get(key, 0) or 0)

    overall = [
        ("Code", num("total_code"), pct(m, "fuzzy_match_percent") / 100 * num("total_code"),
         num("matched_code"), num("complete_code"), "bytes"),
        ("Data", num("total_data"), num("matched_data"), num("matched_data"),
         num("complete_data"), "bytes"),
        ("Functions", num("total_functions"), num("matched_functions"),
         num("matched_functions"), linked_functions(report, version), ""),
    ]
    by_category = PROGRESS.get("rows") == "categories"
    first = None
    if by_category:
        regions = []
        modules = [(*row, "bytes") for row in category_measures(report)]
    else:
        regions = [(*row, "bytes") for row in region_measures(report, config.regions(version), version)]
        # With regions, the module rows keep the modules apart (overlays) only
        groups = bool(PROGRESS.get("apart_groups"))
        rows = module_measures(report, version, apart_only=bool(regions), keyed=groups)
        first = apart_total_row(rows, version) if regions else None
        if groups:
            rows = group_rows(rows, version)
        modules = [(*row, "bytes") for row in ([first] if first else []) + rows]

    totals = bool(PROGRESS.get("section_totals"))
    indent = 14 if totals or PROGRESS.get("region_groups") else 0
    width, bar_x, bar_w, row_h = 760 + 2 * indent, 186 + 2 * indent, 300, 26
    y = 34
    body = [f'<text class="t b" x="16" y="{y}">{GAME_TITLE} ({escape(version)})</text>',
            f'<text class="m" x="{width - 16}" y="{y}" text-anchor="end">commit {escape(commit)}</text>']

    def bar_row(label, total, fuzzy, perfect, linked, unit, level=0, bold=False):
        nonlocal y
        y += row_h
        share = (perfect / total * 100) if total else 0.0
        b = " b" if bold else ""
        parts = [f'<text class="t{b}" x="{16 + indent * level}" y="{y}">{escape(label)}</text>',
                 f'<rect class="track" x="{bar_x}" y="{y - 11}" width="{bar_w}" height="12" rx="3"/>']
        for cls, value in (("fuzzy", fuzzy), ("perfect", perfect), ("linked", linked)):
            if value > 0 and total:
                # At least one pixel, so any progress shows.
                w = max(1.0, bar_w * value / total)
                parts.append(f'<rect class="{cls}" x="{bar_x}" y="{y - 11}" width="{w:.1f}" height="12" rx="2"/>')
        suffix = f" {unit}" if unit else ""
        parts.append(f'<text class="t{b}" x="{width - 86}" y="{y}" text-anchor="end">'
                     f'{perfect:,.0f} / {total:,}{suffix}</text>')
        parts.append(f'<text class="m{b}" x="{width - 16}" y="{y}" text-anchor="end">{share:.2f} %</text>')
        body.extend(parts)

    for row in overall:
        bar_row(*row)
    def section(title, rows, total_row):
        nonlocal y
        y += 16
        if totals and total_row:
            bar_row(title, *total_row[1:], bold=True)
            y += 4
        else:
            body.append(f'<text class="t b" x="16" y="{y + row_h - 8}">{escape(title)}</text>')
            y += row_h - 8
        for level, *row in rows:
            bar_row(*row, level=level + (1 if totals and total_row else 0))

    if regions:
        sums = ("", *[sum(r[i] for r in regions) for i in range(1, 5)], "bytes")
        section(PROGRESS.get("region_title", "Code by region"),
                [(level, *row, "bytes") for level, *row in grouped_regions([r[:5] for r in regions])], sums)
    if modules:
        head = modules[0] if first and totals else None
        section(PROGRESS.get("module_title", "Code by category" if by_category else "Code by module"),
                [(0, *row) for row in (modules[1:] if head else modules)], head)
    y += 30
    lx = 16
    for cls, text in (("linked", "linked from source"), ("perfect", "perfect match"),
                      ("fuzzy", "fuzzy match")):
        body.append(f'<rect class="{cls}" x="{lx}" y="{y - 10}" width="12" height="12" rx="2"/>')
        body.append(f'<text class="m" x="{lx + 18}" y="{y}">{text}</text>')
        lx += 18 + text_width(text) + 18
    note = "" if by_category else "; " + escape(PROGRESS.get("region_note", "region bounds are approximate"))
    body.append(f'<text class="m" x="{width - 16}" y="{y}" text-anchor="end">'
                f'counts: perfect / total{note}</text>')
    height = y + 18

    def rules(i):
        return "".join([
            f".bg{{fill:{CARD_COLORS['bg'][i]};stroke:{CARD_COLORS['border'][i]}}}",
            f".t{{fill:{CARD_COLORS['text'][i]}}}",
            f".m{{fill:{CARD_COLORS['muted'][i]}}}",
            f".track{{fill:{CARD_COLORS['track'][i]}}}",
            *(f".{k}{{fill:{CARD_COLORS[k][i]}}}" for k in ("fuzzy", "perfect", "linked")),
        ])

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Decompilation progress of {escape(version)}">
<title>Decompilation progress of {escape(version)}</title>
<style>
text{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;font-size:13px}}
.b{{font-weight:600}}
{rules(0)}
@media (prefers-color-scheme: dark){{{rules(1)}}}
</style>
<rect class="bg" x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="6"/>
{chr(10).join(body)}
</svg>
"""


def draw_card(report, out_dir, version):
    commit = git("rev-parse", "--short=7", "HEAD") or "unknown"
    with open(os.path.join(out_dir, "card.svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write(card(report, version, commit))


MAP_WIDTH, MAP_HEIGHT, MAP_HEAD, MAP_GAP, MAP_BLOCK_HEAD = 1000, 560, 64, 8, 20
MAP_CELLS = 3000  # about this many cells when `map_cell` is not set


def squarify(values, x, y, w, h):
    """Squarified treemap: one (x, y, w, h) per value, in order (values sorted
    largest first give the squarest tiles)."""
    total = sum(values)
    if not total or w <= 0 or h <= 0:
        return [(x, y, 0, 0) for _ in values]
    areas = [v * w * h / total for v in values]

    def worst(row, side):
        area = sum(row)
        return max(max(side * side * r / area ** 2, area ** 2 / (side * side * r)) for r in row)

    def place(row, x, y, w, h):
        thickness = sum(row) / min(w, h)
        offset = 0
        for area in row:
            length = area / thickness
            rects.append((x, y + offset, thickness, length) if w >= h else (x + offset, y, length, thickness))
            offset += length
        return (x + thickness, y, w - thickness, h) if w >= h else (x, y + thickness, w, h - thickness)

    rects, row = [], []
    while areas:
        if not row or worst(row + [areas[0]], min(w, h)) <= worst(row, min(w, h)):
            row.append(areas.pop(0))
            continue
        x, y, w, h = place(row, x, y, w, h)
        row = []
    if row:
        place(row, x, y, w, h)
    return rects


def cell_rows(count, w, h):
    """Cells per row for `count` cells in a w x h tile, as square as possible."""
    if not count or w <= 0 or h <= 0:
        return []
    rows = max(1, min(count, round((count * h / w) ** 0.5)))
    return [count // rows + (r < count % rows) for r in range(rows)]


def map_label_fits(label, w, h):
    return w >= text_width(label[:6]) + 10 and h >= 34


def map_tiles(rows, w, h):
    """Rows (label, total, fuzzy, perfect, linked) largest first; the smallest
    are folded into one "Other" tile until every other tile of the block can show
    its label (the "Other" tile may be too small for it: its tooltip names its
    rows). Returns the tiles."""
    rows = sorted((r for r in rows if r[1]), key=lambda r: -r[1])
    shown, folded = list(rows), []
    while len(shown) > 1:
        tiles = shown + ([fold_rows(folded)] if folded else [])
        rects = squarify([t[1] for t in tiles], 0, 0, w, h)
        if all(map_label_fits(t[0], rw, rh) for t, (_, _, rw, rh) in zip(shown, rects)):
            break
        folded.insert(0, shown.pop())
    tiles = shown + ([fold_rows(folded)] if folded else [])
    return tiles


def fold_rows(rows):
    sums = [sum(r[i] for r in rows) for i in range(1, 5)]
    names = ", ".join(r[0] for r in rows)
    return (f"Other ({len(rows)})", *sums, names)


def map_blocks(report, version):
    """[(label, rows)] of the progress map: the headline code by region (or by
    module, or by progress category), then the modules kept apart, by group or by
    module, the ones not built yet counted as unmatched."""
    if PROGRESS.get("rows") == "categories":
        return [(PROGRESS.get("map_label", "Code"), category_measures(report))]
    regions = region_measures(report, config.regions(version), version)
    labels = PROGRESS.get("module_labels", {})
    headline = PROGRESS.get("headline")
    main_label = PROGRESS.get("map_label") or labels.get(headline, headline) or "Code"
    if not regions:
        return [(main_label, module_measures(report, version))]
    groups = bool(PROGRESS.get("apart_groups"))
    modules = module_measures(report, version, apart_only=True, keyed=True)
    if PROGRESS.get("region_groups"):
        # A group is one tile, its members named in the tooltip
        rows, members = [], []
        for level, *row in grouped_regions(regions) + [(0, None)]:
            if level == 0 and members:
                rows[-1] = (*rows[-1][:5], ", ".join(members))
                members = []
            if level:
                members.append(row[0])
            elif row[0] is not None:
                rows.append(tuple(row))
        regions = rows
    blocks = [(main_label, regions)]
    if modules or PROGRESS.get("apart_total"):
        if groups:
            apart = group_rows(modules, version)
        else:
            apart = [(labels.get(k, k), *v) for k, *v in modules]
            first = apart_total_row(modules, version)
            if first and first[1] > sum(r[1] for r in apart):
                apart.append(("Not built yet", first[1] - sum(r[1] for r in apart), 0, 0, 0))
        blocks.append((PROGRESS.get("module_title", "Modules"), apart))
    return [(label, rows) for label, rows in blocks if any(r[1] for r in rows)]


def progress_map(report, version, commit):
    """An SVG treemap of all the code: one block per part (map_blocks), one tile
    per region, module or group, sized by its bytes and filled with cells of
    `map_cell` bytes: linked, then perfect, then fuzzy, then not matched."""
    blocks = map_blocks(report, version)
    total = sum(r[1] for _, rows in blocks for r in rows)
    perfect = sum(r[3] for _, rows in blocks for r in rows)
    cell = int(PROGRESS.get("map_cell", 0) or 0)
    if not cell:
        cell = 1 << max(0, round(math.log2(max(1, total / MAP_CELLS))))
    width, height = MAP_WIDTH, MAP_HEAD + MAP_HEIGHT
    title = PROGRESS.get("whole_badge") if len(blocks) > 1 else None
    share = perfect / total * 100 if total else 0.0
    body = [f'<text class="t b h" x="12" y="26">{escape(GAME_TITLE)} ({escape(version)}){" — " + escape(title) if title else ""}: '
            f'{share:.2f} % perfect ({perfect:,} / {total:,} bytes of code)</text>',
            f'<text class="m" x="{width - 12}" y="26" text-anchor="end">commit {escape(commit)}</text>']
    lx = 12
    for cls, text in (("linked", "linked from source"), ("perfect", "perfect match"),
                      ("fuzzy", "fuzzy match"), ("todo", "not matched")):
        body.append(f'<rect class="{cls}" x="{lx}" y="40" width="12" height="12" rx="2"/>')
        body.append(f'<text class="m" x="{lx + 18}" y="50">{text}</text>')
        lx += 18 + text_width(text) + 18
    body.append(f'<text class="m" x="{width - 12}" y="50" text-anchor="end">one cell = {cell:,} bytes</text>')

    def tile(row, x, y, w, h):
        label, size, fuzzy, done, linked = row[:5]
        n = max(1, round(size / cell))
        counts = []
        for value in (linked, done, fuzzy):
            k = min(n, round(value / cell))
            counts.append(max(k, 1 if value > 0 else 0, counts[-1] if counts else 0))
        tip = (f"{label}: {done:,} / {size:,} bytes perfect ({done / size * 100:.2f} %), "
               f"fuzzy {fuzzy / size * 100:.2f} %, linked {linked / size * 100:.2f} %")
        if len(row) > 5:
            tip += f"; {row[5]}"
        out = [f'<g><title>{escape(tip)}</title>']
        x0, y0, w0, h0 = x + 1, y + 1, w - 2, h - 2
        per_row = cell_rows(n, w0, h0)
        grid = []
        index = 0
        for r, k in enumerate(per_row):
            cy, ch, cw = y0 + r * h0 / len(per_row), h0 / len(per_row), w0 / k
            # One rectangle per run of cells of the same kind, then the grid lines
            start = 0
            while start < k:
                kind = next(i for i, c in enumerate(counts + [n + 1]) if index + start < c)
                end = start
                while end < k and next(i for i, c in enumerate(counts + [n + 1]) if index + end < c) == kind:
                    end += 1
                cls = ("linked", "perfect", "fuzzy", "todo")[kind]
                out.append(f'<rect class="{cls}" x="{x0 + start * cw:.1f}" y="{cy:.1f}" '
                           f'width="{(end - start) * cw:.1f}" height="{ch:.1f}"/>')
                start = end
            grid += [f"M{x0 + c * cw:.1f} {cy:.1f}v{ch:.1f}" for c in range(1, k)]
            if r:
                grid.append(f"M{x0:.1f} {cy:.1f}h{w0:.1f}")
            index += k
        if grid:
            out.append(f'<path class="grid" d="{"".join(grid)}"/>')
        out.append(f'<rect class="edge" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}"/>')
        if map_label_fits(label, w, h):
            shown = label
            while len(shown) > 1 and text_width(shown) > w - 10:
                shown = shown[:-2].rstrip() + "…"
            out.append(f'<text class="t b s l" x="{x + 5:.1f}" y="{y + 15:.1f}">{escape(shown)}</text>')
            out.append(f'<text class="t s l" x="{x + 5:.1f}" y="{y + 29:.1f}">{done / size * 100:.2f} %</text>')
        out.append("</g>")
        return out

    sizes = [sum(r[1] for r in rows) for _, rows in blocks]
    order = sorted(range(len(blocks)), key=lambda i: -sizes[i])
    rects = squarify([sizes[i] for i in order], 0, MAP_HEAD, width, MAP_HEIGHT)
    for i, (x, y, w, h) in zip(order, rects):
        label, rows = blocks[i]
        x, y, w, h = x + MAP_GAP / 2, y + MAP_GAP / 2, w - MAP_GAP, h - MAP_GAP
        done = sum(r[3] for r in rows)
        head = len(blocks) > 1
        if head:
            text = f"{label}: {done / sizes[i] * 100:.2f} %"
            counts = f"{text} ({done:,} / {sizes[i]:,} bytes)"
            if PROGRESS.get("section_totals") and text_width(counts) <= w - 4:
                text = counts
            body.append(f'<text class="t b" x="{x + 2:.1f}" y="{y + 14:.1f}"><title>{escape(label)}: '
                        f'{done:,} / {sizes[i]:,} bytes perfect</title>{escape(text)}</text>')
        top = MAP_BLOCK_HEAD if head else 0
        tiles = map_tiles(rows, w, h - top)
        for row, (tx, ty, tw, th) in zip(tiles, squarify([t[1] for t in tiles], x, y + top, w, h - top)):
            body += tile(row, tx, ty, tw, th)

    def rules(i):
        return "".join([
            f".bg{{fill:{CARD_COLORS['bg'][i]}}}",
            f".t{{fill:{CARD_COLORS['text'][i]}}}",
            f".m{{fill:{CARD_COLORS['muted'][i]}}}",
            f".todo{{fill:{CARD_COLORS['track'][i]}}}",
            f".grid,.edge{{fill:none;stroke:{CARD_COLORS['bg'][i]}}}",
            f".l{{stroke:{CARD_COLORS['bg'][i]}}}",
            *(f".{k}{{fill:{CARD_COLORS[k][i]}}}" for k in ("fuzzy", "perfect", "linked")),
        ])

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Decompilation progress map of {escape(version)}">
<title>Decompilation progress map of {escape(version)}</title>
<style>
text{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;font-size:13px}}
.b{{font-weight:600}}.h{{font-size:16px}}.s{{font-size:11px}}
.grid{{stroke-width:0.6}}.edge{{stroke-width:2}}.l{{stroke-width:3px;paint-order:stroke;stroke-linejoin:round}}
{rules(0)}
@media (prefers-color-scheme: dark){{{rules(1)}}}
</style>
<rect class="bg" x="0" y="0" width="{width}" height="{height}" rx="6"/>
{chr(10).join(body)}
</svg>
"""


def draw_map(report, out_dir, version):
    commit = git("rev-parse", "--short=7", "HEAD") or "unknown"
    with open(os.path.join(out_dir, "map.svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write(progress_map(report, version, commit))


def read_history(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def record(report, history_path, version):
    rows = read_history(history_path)
    commit = git("rev-parse", "--short=7", "HEAD")
    if commit and rows and rows[-1].get("commit") == commit:
        rows.pop()
    m = headline_measures(report, version)
    rows.append({
        "date": git("log", "-1", "--format=%cs") or datetime.date.today().isoformat(),
        "commit": commit,
        "code_fuzzy_pct": "{:.2f}".format(pct(m, "fuzzy_match_percent")),
        "code_matched_pct": "{:.2f}".format(pct(m, "matched_code_percent")),
        "code_linked_pct": "{:.2f}".format(pct(m, "complete_code_percent")),
        "functions_matched": m.get("matched_functions", 0),
        "functions_total": m.get("total_functions", 0),
    })
    whole = whole_measures(report, version)
    if whole:
        # The headline and the modules kept apart together (whole_measures)
        total, fuzzy, perfect, linked = whole
        rows[-1].update({
            "whole_code_total": total,
            "whole_fuzzy_pct": "{:.2f}".format(fuzzy / total * 100),
            "whole_matched_pct": "{:.2f}".format(perfect / total * 100),
            "whole_linked_pct": "{:.2f}".format(linked / total * 100),
        })
    # Keep the columns of older rows (game/SDK split) so no recorded value is lost.
    fields = list(HISTORY_FIELDS)
    for row in rows:
        fields += [k for k in row if k not in fields]
    with open(history_path, "w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fields})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default=DEFAULT_VERSION,
                        help="game version (default: %(default)s)")
    parser.add_argument("--report", help="objdiff report (default: `[paths] progress_report`, else `report`, of decomp.toml)")
    parser.add_argument("--out", help="badge folder (default: progress/<version>)")
    parser.add_argument("--history", help="history file (default: progress/<version>/history.csv)")
    parser.add_argument("--record", action="store_true", help="append the current state to history.csv")
    args = parser.parse_args()

    if args.report is None:
        args.report = str(config.progress_report(args.version))
    if args.out is None:
        args.out = os.path.join(ROOT, "progress", args.version)
    if args.history is None:
        args.history = os.path.join(ROOT, "progress", args.version, "history.csv")
    os.makedirs(args.out, exist_ok=True)
    with open(args.report, encoding="utf-8") as f:
        report = json.load(f)
    if args.record:
        record(report, args.history, args.version)
    names = draw_badges(report, args.out, args.version)
    draw_card(report, args.out, args.version)
    names.append("card.svg")
    if PROGRESS.get("map"):
        draw_map(report, args.out, args.version)
        names.append("map.svg")
    print("wrote", ", ".join(names), "to", args.out)


if __name__ == "__main__":
    main()
