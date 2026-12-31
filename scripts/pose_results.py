#!/usr/bin/env python3
"""The pre-registered analysis of the labelled pose benchmark (spec 022, `analysis-plan.md` and its amendments).

    python scripts/compare_pose.py --labels specs/022-pose-engines/labels.csv --make --json rows.json
    python scripts/pose_results.py rows.json --out specs/022-pose-engines/results.md

Reads the rows `compare_pose.py` wrote and nothing else. Smoke-test rows (the G2 demo clips) and the AIGym reference
rows never enter a decision. Rep counts of the movements in issue #119 are left out of the rep quantities
(Amendment 1). The careful route pairs each engine with the baseline on the same clips, averages within volunteer,
then across volunteers, with a range from bootstrap draws that resample volunteers (Amendment 2).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

HOSTED_BASELINE = "movenet-lightning-4"
CLINIC_BASELINE = "yolo11m-pose"
EXACT_MARGIN = 10.0          # percentage points
ANGLE_MARGIN = 5.0           # degrees
CLINIC_SPEED = 2.0           # at most this many times the baseline's milliseconds per frame
LICENCE_EXACT = 5.0
LICENCE_ANGLE = 3.0
DRAWS = 2000
SEED = 22


def candidates(rows: Iterable[dict], tuning: Sequence[str] = ()) -> List[dict]:
    return [r for r in rows if not r.get("smoke") and not r.get("reference") and r["volunteer"] not in tuning]


def values(rows: Sequence[dict], quantity: str) -> Dict[Tuple[str, str], Dict[str, float]]:
    """(volunteer, clip) -> {engine: value} for 'exact' (0 or 100) or 'angle' (absolute end-range error)."""
    out: Dict[Tuple[str, str], Dict[str, float]] = {}
    for r in rows:
        if quantity == "exact":
            if not r.get("reps_usable") or r.get("exact") is None:
                continue
            v = 100.0 if r["exact"] else 0.0
        else:
            if r.get("angle_error") is None:
                continue
            v = float(r["angle_error"])
        out.setdefault((r["volunteer"], r["clip"]), {})[r["model"]] = v
    return out


def plain(rows: Sequence[dict], quantity: str, engine: str) -> Tuple[Optional[float], int]:
    vals = [v[engine] for v in values(rows, quantity).values() if engine in v]
    return (statistics.fmean(vals) if vals else None), len(vals)


def paired(rows: Sequence[dict], quantity: str, engine: str, baseline: str) -> Dict[str, List[float]]:
    """volunteer -> the engine's minus the baseline's value, per clip both measured."""
    out: Dict[str, List[float]] = {}
    for (vol, _clip), v in values(rows, quantity).items():
        if engine in v and baseline in v:
            out.setdefault(vol, []).append(v[engine] - v[baseline])
    return out


def volunteer_mean(diffs: Dict[str, List[float]], volunteers: Sequence[str]) -> Optional[float]:
    means = [statistics.fmean(diffs[v]) for v in volunteers if diffs.get(v)]
    return statistics.fmean(means) if means else None


def careful(rows: Sequence[dict], quantity: str, engine: str, baseline: str, draws: int = DRAWS,
            seed: int = SEED) -> Dict[str, Optional[float]]:
    """The paired difference, averaged within volunteer then across volunteers, with its bootstrap range."""
    diffs = paired(rows, quantity, engine, baseline)
    vols = sorted(diffs)
    estimate = volunteer_mean(diffs, vols)
    if estimate is None:
        return {"estimate": None, "low": None, "high": None, "volunteers": 0, "clips": 0}
    rng = random.Random(seed)
    boot = sorted(volunteer_mean(diffs, [rng.choice(vols) for _ in vols]) for _ in range(draws))
    return {"estimate": estimate, "low": boot[int(0.025 * draws)], "high": boot[int(0.975 * draws) - 1],
            "volunteers": len(vols), "clips": sum(len(d) for d in diffs.values())}


def ms_per_frame(rows: Sequence[dict], engine: str) -> Optional[float]:
    ms = [r["ms_per_frame"] for r in rows if r["model"] == engine and r.get("ms_per_frame") is not None]
    return statistics.median(ms) if ms else None


def beats(exact: dict, angle: dict) -> bool:
    """Amendment 2's margin rule: either quantity clears its margin with its range excluding zero."""
    gain = exact["estimate"] is not None and exact["estimate"] >= EXACT_MARGIN and exact["low"] > 0
    # angle is the candidate's error minus the baseline's: a reduction is negative.
    fewer = angle["estimate"] is not None and -angle["estimate"] >= ANGLE_MARGIN and angle["high"] < 0
    return gain or fewer


def decide(rows: Sequence[dict], engines: Sequence[str], draws: int = DRAWS, seed: int = SEED) -> dict:
    """The three decisions of section 1, by the rules of section 5 and Amendment 2."""
    present = [e for e in engines if any(r["model"] == e for r in rows)]
    meta = {r["model"]: r for r in rows}
    out = {}
    for place, baseline, pool in (
            ("hosted", HOSTED_BASELINE, [e for e in present if meta[e].get("browser") and e != HOSTED_BASELINE]),
            ("clinic", CLINIC_BASELINE, [e for e in present if e != CLINIC_BASELINE])):
        qualifying = []
        for e in pool:
            ex, an = (careful(rows, q, e, baseline, draws, seed) for q in ("exact", "angle"))
            if not beats(ex, an):
                continue
            if place == "clinic":
                fast, base_ms = ms_per_frame(rows, e), ms_per_frame(rows, baseline)
                if fast is None or base_ms is None or fast > CLINIC_SPEED * base_ms:
                    continue
            qualifying.append((ex["estimate"] or 0.0, -(an["estimate"] or 0.0), e))
        choice = max(qualifying)[2] if qualifying else baseline
        out[place] = {"keep" if choice == baseline else "switch": choice, "baseline": baseline,
                      "needs_phone_check": place == "hosted" and choice != baseline}
    yolo = [e for e in present if meta[e].get("licence", "").startswith("AGPL")]
    apache = [e for e in present if meta[e].get("licence") == "Apache-2.0"]

    def rank(e):
        ex, n = plain(rows, "exact", e)
        an, _ = plain(rows, "angle", e)
        return (ex if ex is not None else -1, -(an if an is not None else 1e9))
    if yolo and apache:
        best_yolo, best_apache = max(yolo, key=rank), max(apache, key=rank)
        ex = careful(rows, "exact", best_apache, best_yolo, draws, seed)["estimate"]
        an = careful(rows, "angle", best_apache, best_yolo, draws, seed)["estimate"]
        close = ex is not None and ex >= -LICENCE_EXACT and (an is None or an <= LICENCE_ANGLE)
        out["licence"] = {"best_yolo": best_yolo, "best_apache": best_apache,
                          "verdict": "choose the Apache engine, buy nothing" if close else "ask Ultralytics for a quote"}
    return out


def leave_one_out(rows: Sequence[dict], engines: Sequence[str], draws: int, seed: int) -> Dict[str, List[str]]:
    """Section 5's check: decisions that change when any one volunteer is left out."""
    full = decide(rows, engines, draws, seed)
    flips: Dict[str, List[str]] = {}
    for vol in sorted({r["volunteer"] for r in rows}):
        part = decide([r for r in rows if r["volunteer"] != vol], engines, draws, seed)
        for place in full:
            if part.get(place) != full[place]:
                flips.setdefault(place, []).append(vol)
    return flips


def fmt(x: Optional[float], unit: str = "") -> str:
    return "—" if x is None else f"{x:+.1f}{unit}"


def report(all_rows: Sequence[dict], engines: Sequence[str], tuning: Sequence[str] = (), draws: int = DRAWS,
           seed: int = SEED) -> str:
    rows = candidates(all_rows, tuning)
    present = [e for e in engines if any(r["model"] == e for r in rows)]
    decision = decide(rows, present, draws, seed)
    flips = leave_one_out(rows, present, draws, seed)
    vols = sorted({r["volunteer"] for r in rows})
    clips = sorted({r["clip"] for r in rows})
    excluded = sorted({r["clip"] for r in rows if not r.get("reps_usable")})
    lines = ["# Results: which pose engine, where (spec 022)", "",
             "Made by `scripts/pose_results.py` from `compare_pose.py`'s rows, by `analysis-plan.md` and its "
             "amendments. Every figure below is reproduced by those two commands.", "", "## Decision", ""]
    for place, label in (("hosted", "Hosted demo"), ("clinic", "Clinic computer")):
        d = decision[place]
        verdict = (f"keep **{d['keep']}**" if "keep" in d else
                   f"switch to **{d['switch']}**" + (" once it runs at 15 fps or more in Chrome on the owner's phone"
                                                     if d["needs_phone_check"] else ""))
        unsettled = f" **Unsettled:** leaving out {', '.join(flips[place])} changes it." if place in flips else ""
        lines.append(f"- **{label}:** {verdict}.{unsettled}")
    if "licence" in decision:
        lic = decision["licence"]
        lines.append(f"- **Licence:** {lic['verdict']} (best Apache-licensed: {lic['best_apache']}; best YOLO: "
                     f"{lic['best_yolo']}).{' **Unsettled.**' if 'licence' in flips else ''}")
    agree = {r["clip"]: r["raters_agree"] for r in rows if r.get("raters_agree") is not None}
    third = sorted({r["clip"] for r in rows if r.get("needs_third")})
    lines += ["", "## The units", "",
              f"**Raters first:** the two raters gave the same count on {sum(agree.values())} of {len(agree)} clips."
              + (f" Still waiting for a third count: {', '.join(third)}." if third else ""), "",
              f"{len(vols)} volunteers ({', '.join(vols)}), {len(clips)} clips."
              + (f" Tuning set left out of the decision: {', '.join(tuning)}." if tuning else "")
              + f" Rep counts of {len(excluded)} clips are left out of the rep figures (issue #119, Amendment 1); "
                "their end-range angles stay in.", "",
              "## Each engine against the baseline", "",
              "Plain: the share of clips counted exactly and the mean end-range error. Careful: the paired difference "
              "from the baseline on the same clips, averaged within volunteer then across volunteers, with the range "
              f"from {draws} bootstrap draws that resample volunteers.", ""]
    for baseline in (HOSTED_BASELINE, CLINIC_BASELINE):
        if baseline not in present:
            continue
        lines += [f"### Against {baseline}", "",
                  "| Engine | Licence | Exact (plain) | Exact, paired (range) | End-range error (plain) | "
                  "Error, paired (range) | ms per frame |", "|---|---|---|---|---|---|---|"]
        meta = {r["model"]: r for r in rows}
        for e in present:
            ex, n_ex = plain(rows, "exact", e)
            an, n_an = plain(rows, "angle", e)
            cex, can = (careful(rows, q, e, baseline, draws, seed) for q in ("exact", "angle"))
            ms = ms_per_frame(rows, e)
            lines.append(
                f"| {e} | {meta[e].get('licence', '')} | {'—' if ex is None else f'{ex:.0f}%'} (n={n_ex}) | "
                f"{fmt(cex['estimate'], ' pts')} ({fmt(cex['low'])} to {fmt(cex['high'])}) | "
                f"{'—' if an is None else f'{an:.1f}°'} (n={n_an}) | "
                f"{fmt(can['estimate'], '°')} ({fmt(can['low'])} to {fmt(can['high'])}) | "
                f"{'—' if ms is None else f'{ms:.0f}'} |")
        lines.append("")
    ref = [r for r in all_rows if r.get("reference") and r["volunteer"] not in tuning and r.get("consensus") is not None
           and r.get("reps") is not None]
    if ref:
        hit = sum(1 for r in ref if r["reps"] == r["consensus"])
        lines += [f"**Second opinion on counting** (Ultralytics AIGym, not a candidate): {hit} of {len(ref)} clips "
                  "counted exactly.", ""]
    lines += ["## Limits", "",
              "Healthy adults only, one phone, few volunteers: the ranges are wide. A goniometer reading is about "
              "±5°, so end-range differences under 5° are inside its noise. Milliseconds per frame are the model "
              "call alone on the computer that made the points: MoveNet runs on its GPU through WebGL, the others "
              "on its CPU. The hosted decision also needs the phone check above, which this run cannot make.", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts.compare_pose import DEFAULT_ENGINES
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("rows", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--tuning-volunteer", action="append", default=[],
                   help="a volunteer used to set thresholds (#119): left out of every decision")
    p.add_argument("--draws", type=int, default=DRAWS)
    p.add_argument("--seed", type=int, default=SEED)
    args = p.parse_args(argv)
    text = report(json.loads(args.rows.read_text()), DEFAULT_ENGINES, args.tuning_volunteer, args.draws, args.seed)
    if args.out:
        args.out.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
