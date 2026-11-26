"""Pure three-axis common-press setup planning.

A measured impression is treated as the centre of a tolerance cuboid.  Several
impressions can be pressed in one setup only when their cuboids have a strictly
positive intersection on every axis.  The module is deliberately free of
FastAPI/database dependencies so the selection rule can be tested directly.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from platework.models import FEATURES, SCALES

# Floating point noise below this is not considered usable adjustment margin.
MARGIN_EPS = 1e-9

FEATURE_ALIASES = {
    "depth_um": ("depth_um", "depth", "depthValue", "pressure_um", "pressure", "press_depth_um", "press_depth"),
    "lateral_mm": (
        "lateral_mm", "lateral", "lateral_shift", "shift_mm", "shift",
        "horizontal_mm", "horizontal", "translation_mm", "translate_mm", "x_mm", "x",
    ),
    "pin_mm": (
        "pin_mm", "pin", "pin_offset_mm", "pin_offset", "needle_mm",
        "needle", "needle_position_mm", "pin_position_mm", "z_mm",
    ),
}


def canonical_digest(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _first(row: Mapping[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in row and row[name] is not None:
            return row[name]
    return None


def sample_code(row: Mapping[str, Any]) -> str | None:
    value = _first(row, ("sample_code", "code", "sampleCode", "impression_code", "sample", "impression"))
    return None if value is None else str(value)


def plate_code(row: Mapping[str, Any]) -> str | None:
    value = _first(row, ("plate_code", "plateCode", "plate"))
    return None if value is None else str(value)


def normalize_sample(row: Mapping[str, Any], default_plate: str | None = None) -> dict[str, Any]:
    """Accept DB rows and the small field-name variants used by direct callers."""
    code = sample_code(row)
    pc = plate_code(row) or default_plate
    values: dict[str, float] = {}
    for feature in FEATURES:
        value = _first(row, FEATURE_ALIASES[feature])
        if value is None:
            raise ValueError(f"缺少{feature}实测值")
        values[feature] = float(value)
    return {
        "plate_code": pc,
        "sample_code": code,
        "code": code,
        "revision": row.get("revision") or row.get("measurement_revision"),
        "paper": row.get("paper"),
        "label": row.get("label"),
        **values,
    }


def normalize_groups(plates: Any) -> list[dict[str, Any]]:
    """Normalize dict, group-list, or flat sample-list inputs."""
    if isinstance(plates, Mapping):
        groups = [{"plate_code": str(code), "samples": rows} for code, rows in plates.items()]
    elif isinstance(plates, Sequence) and not isinstance(plates, (str, bytes)):
        if plates and isinstance(plates[0], Mapping) and any(
            key in plates[0] for key in ("samples", "impressions", "candidates", "rows", "items")
        ):
            groups = list(plates)
        else:
            grouped: dict[str, list[Mapping[str, Any]]] = {}
            for row in plates:
                pc = plate_code(row) or "__unknown__"
                grouped.setdefault(pc, []).append(row)
            groups = [{"plate_code": code, "samples": rows} for code, rows in grouped.items()]
    else:
        groups = []

    result: list[dict[str, Any]] = []
    for group in groups:
        pc = str(group.get("plate_code") or group.get("code") or group.get("plate") or "")
        raw_samples = group.get("samples")
        if raw_samples is None:
            for key in ("impressions", "candidates", "rows", "items"):
                if group.get(key) is not None:
                    raw_samples = group[key]
                    break
        samples = [normalize_sample(row, pc) for row in (raw_samples or [])]
        samples.sort(key=lambda item: (item.get("sample_code") or "", item.get("revision") or 0))
        result.append({"plate_code": pc, "samples": samples})
    result.sort(key=lambda group: group["plate_code"])
    return result


def normalize_locks(locks: Any) -> dict[str, dict[str, Any]]:
    """Normalize dict/list lock payloads.

    A lock without a sample code is ignored.  List entries with ``locked``
    explicitly false are also ignored, which lets a UI submit its whole
    selection table while only the checked rows constrain optimization.
    """
    if not locks:
        return {}
    result: dict[str, dict[str, Any]] = {}

    def add(pc: Any, value: Any) -> None:
        if pc is None or value is None or value is False:
            return
        pc = str(pc)
        if isinstance(value, Mapping):
            if value.get("locked") is False:
                return
            code = _first(value, ("sample_code", "code", "sampleCode"))
            if code is None:
                return
            revision = value.get("revision")
            try:
                revision = int(revision) if revision not in (None, "") else None
            except (TypeError, ValueError):
                pass
            result[pc] = {"sample_code": str(code), "revision": revision}
        else:
            result[pc] = {"sample_code": str(value), "revision": None}

    if isinstance(locks, Mapping):
        for pc, value in locks.items():
            add(pc, value)
    elif isinstance(locks, Sequence) and not isinstance(locks, (str, bytes)):
        for item in locks:
            if not isinstance(item, Mapping):
                continue
            if item.get("locked") is False:
                continue
            add(_first(item, ("plate_code", "plateCode", "plate")), item)
    return result


def bounds_for(sample: Mapping[str, Any], tolerances: Sequence[float] = SCALES) -> dict[str, dict[str, float]]:
    bounds: dict[str, dict[str, float]] = {}
    for index, feature in enumerate(FEATURES):
        tolerance = float(tolerances[index])
        value = float(sample[feature])
        bounds[feature] = {"low": value - tolerance, "high": value + tolerance, "tolerance": tolerance}
    return bounds


def _empty_ranges(tolerances: Sequence[float]) -> dict[str, dict[str, float]]:
    ranges: dict[str, dict[str, float]] = {}
    for index, feature in enumerate(FEATURES):
        tolerance = float(tolerances[index])
        ranges[feature] = {"low": -float("inf"), "high": float("inf"), "tolerance": tolerance}
    return ranges


def _intersect(ranges: Mapping[str, Mapping[str, float]], sample: Mapping[str, Any]) -> dict[str, dict[str, float]]:
    updated = {feature: dict(values) for feature, values in ranges.items()}
    sample_bounds = bounds_for(sample, [ranges[f]["tolerance"] for f in FEATURES])
    for feature in FEATURES:
        axis = updated[feature]
        candidate = sample_bounds[feature]
        axis["low"] = max(axis["low"], candidate["low"])
        axis["high"] = min(axis["high"], candidate["high"])
        axis["width"] = axis["high"] - axis["low"]
        axis["center"] = (axis["low"] + axis["high"]) / 2
        axis["margin"] = axis["width"]
        axis["clearance"] = axis["width"] / 2
    return updated


def intersection(choices: Sequence[Mapping[str, Any]], tolerances: Sequence[float] = SCALES) -> dict[str, Any] | None:
    if not choices:
        return None
    ranges = _empty_ranges(tolerances)
    for sample in choices:
        ranges = _intersect(ranges, sample)
    margins = tuple(max(0.0, ranges[feature]["width"]) for feature in FEATURES)
    if any(width <= MARGIN_EPS for width in margins):
        return None
    volume = 1.0
    normalized_volume = 1.0
    for index, feature in enumerate(FEATURES):
        width = ranges[feature]["width"]
        volume *= width
        normalized_volume *= width / float(tolerances[index])
    return {
        "ranges": ranges,
        "margins": dict(zip(FEATURES, margins, strict=True)),
        "margin_tuple": margins,
        "volume": volume,
        "overlap_volume": volume,
        "normalized_volume": normalized_volume,
    }


def _selection(sample: Mapping[str, Any], locked: bool) -> dict[str, Any]:
    return {
        "plate_code": sample.get("plate_code"),
        "sample_code": sample.get("sample_code"),
        "code": sample.get("sample_code"),
        "revision": sample.get("revision"),
        "paper": sample.get("paper"),
        "label": sample.get("label"),
        "locked": locked,
        **{feature: sample[feature] for feature in FEATURES},
        "bounds": bounds_for(sample),
    }


def _plan_for_paper(
    groups: Sequence[dict[str, Any]],
    lock_map: Mapping[str, dict[str, Any]],
    paper: str | None,
    tolerances: Sequence[float],
) -> dict[str, Any]:
    reasons: list[dict[str, str]] = []
    candidate_groups: list[dict[str, Any]] = []
    selections_by_plate: dict[str, dict[str, Any]] = {}

    for group in groups:
        pc = group["plate_code"]
        all_samples = group["samples"]
        lock = lock_map.get(pc)
        locked_sample: dict[str, Any] | None = None
        if lock:
            locked_sample = next(
                (item for item in all_samples if item.get("sample_code") == lock["sample_code"]),
                None,
            )
            if locked_sample is None:
                reasons.append({"code": "invalid_lock", "plate_code": pc,
                                "message": f"{pc} 的手选锁定样 {lock['sample_code']} 不在当前簇内"})
            elif lock.get("revision") not in (None, "") and locked_sample.get("revision") not in (None, lock["revision"]):
                reasons.append({"code": "stale_lock", "plate_code": pc,
                                "message": f"{pc} 的手选锁定样不是当前测量版次"})
            if locked_sample is not None and paper and locked_sample.get("paper") not in (None, paper):
                reasons.append({"code": "mixed_paper", "plate_code": pc,
                                "message": f"{pc} 的锁定样纸种与全册纸种不一致"})

        candidates = [locked_sample] if locked_sample else list(all_samples)
        if paper:
            candidates = [item for item in candidates if item.get("paper") in (None, paper)]
        candidates = [item for item in candidates if item is not None]
        if not candidates:
            reasons.append({"code": "missing_candidate", "plate_code": pc,
                            "message": f"{pc} 没有{paper or '可用纸种'}的当前簇内压痕"})
        candidate_groups.append({"plate_code": pc, "samples": candidates})
        if locked_sample is not None:
            selections_by_plate[pc] = _selection(locked_sample, True)

    if reasons:
        return {"feasible": False, "paper": paper, "reasons": reasons,
                "plate_codes": [group["plate_code"] for group in groups]}

    best_volume: float | None = None
    best_ranges: dict[str, dict[str, float]] | None = None
    best_choices: list[dict[str, Any]] | None = None

    def visit(index: int, chosen: list[dict[str, Any]], ranges: dict[str, dict[str, float]] | None) -> None:
        nonlocal best_volume, best_ranges, best_choices
        if index == len(candidate_groups):
            if ranges is None:
                return
            widths = [ranges[feature]["width"] for feature in FEATURES]
            if any(width <= MARGIN_EPS for width in widths):
                return
            volume = 1.0
            for feature in FEATURES:
                volume *= ranges[feature]["width"]
            if best_volume is None or volume > best_volume + MARGIN_EPS:
                best_volume = volume
                best_ranges = {feature: dict(values) for feature, values in ranges.items()}
                best_choices = [dict(item) for item in chosen]
            return

        group = candidate_groups[index]
        for sample in group["samples"]:
            next_ranges = _empty_ranges(tolerances) if ranges is None else {f: dict(v) for f, v in ranges.items()}
            next_ranges = _intersect(next_ranges, sample)
            widths = [next_ranges[feature]["width"] for feature in FEATURES]
            if any(width <= MARGIN_EPS for width in widths):
                continue
            partial_volume = 1.0
            for width in widths:
                partial_volume *= width
            # Adding another plate can only shrink the cuboid.  An equal volume
            # cannot improve on the first lexicographically found optimum.
            if best_volume is not None and partial_volume <= best_volume + MARGIN_EPS:
                continue
            chosen.append(sample)
            visit(index + 1, chosen, next_ranges)
            chosen.pop()

    visit(0, [], None)

    if best_choices is None or best_ranges is None or best_volume is None:
        return {
            "feasible": False,
            "paper": paper,
            "plate_codes": [group["plate_code"] for group in groups],
            "reasons": [{"code": "no_overlap", "message": "压深、横移、针位中至少一项没有余量"}],
        }

    selections: list[dict[str, Any]] = []
    for sample in best_choices:
        pc = sample["plate_code"]
        selections.append(_selection(sample, pc in lock_map and lock_map[pc]["sample_code"] == sample.get("sample_code")))
    margins = {feature: best_ranges[feature]["width"] for feature in FEATURES}
    normalized_volume = 1.0
    clearance_volume = 1.0
    for index, feature in enumerate(FEATURES):
        width = margins[feature]
        normalized_volume *= width / float(tolerances[index])
        clearance_volume *= width / 2.0
    return {
        "feasible": True,
        "status": "ready",
        "paper": paper,
        "plate_codes": [group["plate_code"] for group in groups],
        "selections": selections,
        "choices": selections,
        "selected": selections,
        "best": selections,
        "assignment": {item["plate_code"]: item["sample_code"] for item in selections},
        "range": best_ranges,
        "common_range": best_ranges,
        "bounds": best_ranges,
        "margins": margins,
        "margin": tuple(margins[feature] for feature in FEATURES),
        "margin_tuple": tuple(margins[feature] for feature in FEATURES),
        "margin_values": tuple(margins[feature] for feature in FEATURES),
        "volume": best_volume,
        "overlap_volume": best_volume,
        "score": best_volume,
        "normalized_volume": normalized_volume,
        "clearance_volume": clearance_volume,
        "allowance_volume": clearance_volume,
        "reasons": [],
    }


def plan_common_setup(
    plates: Any,
    locks: Any = None,
    paper: str | None = None,
    tolerances: Sequence[float] = SCALES,
    *,
    locked: Any = None,
    locked_samples: Any = None,
    paper_kind: str | None = None,
    tolerance: Sequence[float] | None = None,
    scales: Sequence[float] | None = None,
    label: int | None = None,
    cluster: int | None = None,
    **_extra: Any,
) -> dict[str, Any]:
    """Choose one current-cluster impression per plate maximizing overlap volume."""
    if locks is None:
        locks = locked if locked is not None else locked_samples
    if paper is None:
        paper = paper_kind
    if tolerance is not None:
        tolerances = tolerance
    if scales is not None:
        tolerances = scales
    cluster_label = label if label is not None else cluster
    groups = normalize_groups(plates)
    if cluster_label is not None:
        try:
            wanted = int(cluster_label)
        except (TypeError, ValueError):
            wanted = None
        if wanted is not None:
            for group in groups:
                group["samples"] = [item for item in group["samples"] if item.get("label") == wanted]
    lock_map = normalize_locks(locks)
    plate_codes = [group["plate_code"] for group in groups]
    empty = {
        "feasible": False,
        "status": "empty",
        "paper": paper,
        "plate_codes": plate_codes,
        "selections": [],
        "reasons": [{"code": "empty", "message": "请至少选择一块铜版"}],
        "volume": 0.0,
        "overlap_volume": 0.0,
    }
    if not groups or not plate_codes:
        return empty

    # A lock fixes the paper kind unless the caller explicitly chose another.
    locked_papers = set()
    samples_by_code = {
        (group["plate_code"], sample.get("sample_code")): sample
        for group in groups for sample in group["samples"]
    }
    for pc, lock in lock_map.items():
        sample = samples_by_code.get((pc, lock["sample_code"]))
        if sample and sample.get("paper") is not None:
            locked_papers.add(sample["paper"])
    if paper is None and len(locked_papers) == 1:
        paper = next(iter(locked_papers))
    if paper is not None and locked_papers and paper not in locked_papers:
        return {
            "feasible": False, "status": "mixed_paper", "paper": paper,
            "plate_codes": plate_codes, "selections": [], "volume": 0.0,
            "reasons": [{"code": "mixed_paper", "message": "手选锁定样使用了不同纸种，全册无法使用同种纸"}],
        }

    papers: list[str | None]
    if paper is not None:
        papers = [paper]
    elif any(any(s.get("paper") is not None for s in group["samples"]) for group in groups):
        # Enum/domain order is the stable tie-break: cotton before rag.
        papers = ["cotton", "rag"]
    else:
        papers = [None]

    candidates = [_plan_for_paper(groups, lock_map, candidate_paper, tolerances) for candidate_paper in papers]
    feasible = [candidate for candidate in candidates if candidate.get("feasible")]
    if not feasible:
        # Prefer returning the explicitly requested paper's detailed reasons.
        result = candidates[0]
        result["status"] = "incomplete"
        result["selections"] = []
        result["volume"] = 0.0
        result["overlap_volume"] = 0.0
        return result

    best = max(feasible, key=lambda item: item["volume"])
    tied = [item["paper"] for item in feasible if abs(item["volume"] - best["volume"]) <= MARGIN_EPS]
    if len(feasible) > 1 and len(tied) > 1:
        # max() keeps first paper order, which is deterministic.
        best = feasible[0] if abs(feasible[0]["volume"] - best["volume"]) <= MARGIN_EPS else best
    best["status"] = "ready"
    best["token"] = plan_token(best)
    best["plan_token"] = best["token"]
    return best


def plan_token(plan: Mapping[str, Any], source_digest: str = "") -> str:
    slim = {
        "paper": plan.get("paper"),
        "plate_codes": plan.get("plate_codes"),
        "selections": [
            {
                "plate_code": item.get("plate_code"),
                "sample_code": item.get("sample_code") or item.get("code"),
                "revision": item.get("revision"),
                "locked": item.get("locked"),
            }
            for item in plan.get("selections", [])
        ],
        "range": plan.get("range"),
        "volume": plan.get("volume"),
    }
    return canonical_digest({"source": source_digest or "", "plan": slim})


SETUP_RANGE_COLUMNS: dict[str, tuple[str, str]] = {
    "depth_um": ("depth_low_um", "depth_high_um"),
    "lateral_mm": ("lateral_low_mm", "lateral_high_mm"),
    "pin_mm": ("pin_low_mm", "pin_high_mm"),
}


def stored_setup_valid(setup: Mapping[str, Any] | None, choices: Sequence[Mapping[str, Any]]) -> tuple[bool, list[dict[str, str]]]:
    """Check that an already confirmed shared range still fits every entry."""
    if setup is None:
        return False, [{"code": "missing_setup", "message": "尚未确认共用机位范围"}]
    reasons: list[dict[str, str]] = []
    paper = setup.get("paper")
    if paper and any(row.get("paper") not in (None, paper) for row in choices):
        reasons.append({"code": "mixed_paper", "message": "全册纸种已不一致"})

    ranges: dict[str, tuple[float, float]] = {}
    for feature, (low_column, high_column) in SETUP_RANGE_COLUMNS.items():
        low = float(setup[low_column])
        high = float(setup[high_column])
        if high - low <= MARGIN_EPS:
            reasons.append({"code": "no_margin", "feature": feature, "message": f"{feature} 共用范围没有余量"})
        ranges[feature] = (low, high)

    for row in choices:
        code = row.get("plate_code") or plate_code(row)
        for index, feature in enumerate(FEATURES):
            if feature not in row:
                continue
            value = float(row[feature])
            tolerance = float(SCALES[index])
            low, high = ranges[feature]
            if low < value - tolerance - MARGIN_EPS or high > value + tolerance + MARGIN_EPS:
                reasons.append({
                    "code": "setup_outside_tolerance", "plate_code": str(code), "feature": feature,
                    "message": f"{code} 的{feature}机位范围已超出当前压痕公差",
                })
    return not reasons, reasons


def overlap_volume(choices: Sequence[Mapping[str, Any]], tolerances: Sequence[float] = SCALES) -> float:
    result = intersection(choices, tolerances)
    return 0.0 if result is None else float(result["volume"])


# Descriptive aliases used by different parts of the domain language.
plan_alignment = plan_common_setup
plan_setup = plan_common_setup
choose_common_setup = plan_common_setup
choose_alignment = plan_common_setup
best_overlap = plan_common_setup
optimize_setup = plan_common_setup
common_setup = plan_common_setup
select_common_impressions = plan_common_setup
choose_common_impressions = plan_common_setup
find_best_setup = plan_common_setup
solve_setup = plan_common_setup
