"""Read-only trials and atomic confirmation of common press setups."""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from platework.alignment import (
    canonical_digest,
    plan_common_setup,
    plan_token,
    stored_setup_valid,
)
from platework.binding import binder_by_code, draft_binder
from platework.models import FEATURES, PaperKind


def _body_list(body: dict[str, Any], *names: str) -> list[Any]:
    for name in names:
        value = body.get(name)
        if value:
            return value if isinstance(value, list) else [value]
    return []


def requested_plate_codes(body: dict[str, Any], saved_codes: list[str]) -> list[str]:
    explicit: list[str] = []
    explicit_key = next((key for key in ("plate_codes", "plates", "codes") if key in body and body[key] is not None), None)
    if explicit_key is not None:
        raw_value = body[explicit_key]
        raw = raw_value if isinstance(raw_value, list) else [raw_value]
        for value in raw:
            if isinstance(value, dict):
                value = value.get("plate_code") or value.get("code")
            if value and str(value) not in explicit:
                explicit.append(str(value))
        return explicit

    selection_codes: list[str] = []
    for selection_key in ("selections", "choices", "representatives", "selected"):
        selections = body.get(selection_key)
        if isinstance(selections, list):
            for item in selections:
                if isinstance(item, dict):
                    value = item.get("plate_code") or item.get("code") or item.get("plate")
                    if value and str(value) not in selection_codes:
                        selection_codes.append(str(value))
    if isinstance(body.get("assignment"), dict):
        for value in body["assignment"].keys():
            if str(value) not in selection_codes:
                selection_codes.append(str(value))
    if selection_codes:
        return selection_codes

    lock_codes: list[str] = []
    for lock_key in ("locks", "locked_samples", "locked", "pinned", "fixed"):
        locks = body.get(lock_key)
        if isinstance(locks, dict):
            items = [{"plate_code": key, **(value if isinstance(value, dict) else {"sample_code": value})}
                     for key, value in locks.items()]
        elif isinstance(locks, list):
            items = locks
        else:
            items = []
        for item in items:
            if isinstance(item, dict):
                value = item.get("plate_code") or item.get("plate") or item.get("code")
                if value and str(value) not in lock_codes:
                    lock_codes.append(str(value))

    # A locks-only request constrains the saved book, possibly adding a plate.
    merged = list(saved_codes)
    for code in lock_codes:
        if code not in merged:
            merged.append(code)
    return merged


def body_locks(body: dict[str, Any]) -> Any:
    for key in ("locks", "locked_samples", "locked", "pinned", "fixed", "choices", "representatives", "assignment"):
        if key in body and body[key] is not None:
            return body[key]
    if isinstance(body.get("selections"), list):
        return body["selections"]
    if isinstance(body.get("selected"), list):
        return body["selected"]
    return None


def load_context(db, code: str, body: dict[str, Any], *, for_update: bool = False):
    binder = binder_by_code(db, code, lock=for_update)
    saved = db.all(
        "SELECT plate_code, sample_code, revision, locked FROM binder_entries WHERE binder_code = %s ORDER BY plate_code",
        (code,),
    )
    saved_codes = [row["plate_code"] for row in saved]
    codes = requested_plate_codes(body or {}, saved_codes)

    plates: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    if codes:
        placeholders = ",".join(["%s"] * len(codes))
        suffix = " FOR UPDATE" if for_update else ""
        plates = db.all(
            f"SELECT * FROM plates WHERE code IN ({placeholders}) ORDER BY code{suffix}", tuple(codes),
        )
        found = {row["code"] for row in plates}
        missing = [item for item in codes if item not in found]
        if missing:
            raise HTTPException(404, "印版编号未登记：" + "、".join(missing))
        candidates = db.all(
            f"""SELECT p.code AS plate_code, p.measurement_revision AS revision,
                        i.code AS sample_code, i.depth_um, i.lateral_mm, i.pin_mm,
                        i.paper, g.label
                 FROM plates p
                 JOIN print_groups g
                   ON g.plate_code = p.code AND g.revision = p.measurement_revision
                 JOIN impressions i
                   ON i.plate_code = g.plate_code AND i.code = g.sample_code
                 WHERE p.code IN ({placeholders}) AND g.label >= 0
                 ORDER BY p.code, i.code""",
            tuple(codes),
        )

    groups: dict[str, list[dict[str, Any]]] = {item: [] for item in codes}
    for row in candidates:
        groups.setdefault(row["plate_code"], []).append(dict(row))

    # Saved explicit locks remain effective unless the request supplies locks.
    locks = body_locks(body or {})
    if locks is None:
        locks = [
            {"plate_code": row["plate_code"], "sample_code": row["sample_code"],
             "revision": row["revision"], "locked": True}
            for row in saved if row.get("locked")
        ]

    source = {
        "binder": code,
        "plates": [
            {
                "plate_code": plate["code"],
                "revision": plate["measurement_revision"],
                "candidates": sorted(
                    [
                        {
                            "sample_code": row["sample_code"], "label": row["label"], "paper": row["paper"],
                            **{feature: row[feature] for feature in FEATURES},
                        }
                        for row in groups.get(plate["code"], [])
                    ],
                    key=lambda item: item["sample_code"],
                ),
            }
            for plate in plates
        ],
    }
    source_digest = canonical_digest(source)
    return binder, saved, codes, plates, groups, locks, source_digest


def body_paper(body: dict[str, Any]) -> str | None:
    paper = body.get("paper") or body.get("paper_kind")
    if paper in (None, ""):
        return None
    try:
        return PaperKind(str(paper)).value
    except ValueError:
        allowed = ", ".join(item.value for item in PaperKind)
        raise HTTPException(422, f"纸种必须是 {allowed} 之一") from None


def preview_setup(db, code: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    body = body or {}
    binder, saved, codes, plates, groups, locks, source_digest = load_context(db, code, body)
    plan = plan_common_setup(
        [{"plate_code": pc, "samples": rows} for pc, rows in groups.items()],
        locks=locks,
        paper=body_paper(body),
        label=body.get("label", body.get("cluster")),
    )
    plan["binder_code"] = code
    plan["source_digest"] = source_digest
    plan["token"] = plan_token(plan, source_digest) if plan.get("feasible") else None
    plan["plan_token"] = plan["token"]
    plan["revision"] = {plate["code"]: plate["measurement_revision"] for plate in plates}
    plan["saved_entry_count"] = len(saved)
    plan["common_range"] = plan.get("range")
    plan["shared_range"] = plan.get("range")
    plan["registration"] = plan.get("range")
    plan["candidates"] = [
        {"plate_code": pc, "samples": rows} for pc, rows in groups.items()
    ]
    return plan


def _note_for(body: dict[str, Any], saved_by_plate: dict[str, dict[str, Any]], plate_code_value: str) -> str:
    notes = body.get("notes")
    if isinstance(notes, dict):
        value = notes.get(plate_code_value)
        if isinstance(value, str) and 2 <= len(value.strip()) <= 200:
            return value.strip()
    raw = body.get("note") or body.get("common_note")
    if isinstance(raw, str) and 2 <= len(raw.strip()) <= 200:
        return raw.strip()
    old = saved_by_plate.get(plate_code_value)
    if old and isinstance(old.get("note"), str) and old["note"]:
        return old["note"][:200]
    return "共用机位试排确认"


def confirm_setup(db, code: str, body: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
    body = body or {}
    draft_binder(db, code)
    _, saved, codes, plates, groups, locks, source_digest = load_context(db, code, body, for_update=True)
    if not codes:
        raise HTTPException(409, "请至少选择一块铜版后再确认共用机位")

    plan = plan_common_setup(
        [{"plate_code": pc, "samples": rows} for pc, rows in groups.items()],
        locks=locks,
        paper=body_paper(body),
        label=body.get("label", body.get("cluster")),
    )
    current_token = plan_token(plan, source_digest)
    supplied_token = body.get("plan_token") or body.get("token") or body.get("digest")

    if supplied_token and supplied_token != current_token:
        fresh = preview_setup(db, code, {**body, "plan_token": None, "token": None})
        raise HTTPException(409, {
            "code": "stale_plan",
            "reason": "stale",
            "message": "过期方案已退回重算；请按新方案再次确认",
            "trial": fresh,
            "current": fresh,
            "plan": fresh,
            "fresh_plan": fresh,
        })

    if not plan.get("feasible"):
        trial = {**plan, "source_digest": source_digest, "token": None, "plan_token": None,
                 "binder_code": code}
        raise HTTPException(409, {
            "code": "incomplete_setup",
            "reason": "infeasible",
            "message": "凑不齐三项都有余量的共用机位，原册代表保留未动",
            "trial": trial,
            "current": trial,
            "plan": trial,
            "fresh_plan": trial,
        })

    expected_token = current_token
    plan["source_digest"] = source_digest
    plan["token"] = expected_token
    plan["plan_token"] = expected_token

    saved_by_plate = {row["plate_code"]: row for row in saved}
    requested_set = set(codes)
    # Full-book switch: clear the book and insert the complete feasible set in
    # one transaction.  Any failure rolls this back, leaving the old binder.
    db.execute("DELETE FROM binder_entries WHERE binder_code = %s", (code,))
    for selection in plan["selections"]:
        pc = selection["plate_code"]
        note = _note_for(body, saved_by_plate, pc)
        db.execute(
            """INSERT INTO binder_entries(binder_code, plate_code, sample_code, revision, note, locked)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (code, pc, selection["sample_code"], selection["revision"], note, bool(selection.get("locked"))),
        )

    axis = plan["range"]
    db.execute(
        """INSERT INTO binder_setups(
               binder_code, paper,
               depth_low_um, depth_high_um,
               lateral_low_mm, lateral_high_mm,
               pin_low_mm, pin_high_mm,
               overlap_volume, plan_token, source_digest, plan_json, confirmed_by, confirmed_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CURRENT_TIMESTAMP)
           ON CONFLICT (binder_code) DO UPDATE SET
               paper=EXCLUDED.paper,
               depth_low_um=EXCLUDED.depth_low_um, depth_high_um=EXCLUDED.depth_high_um,
               lateral_low_mm=EXCLUDED.lateral_low_mm, lateral_high_mm=EXCLUDED.lateral_high_mm,
               pin_low_mm=EXCLUDED.pin_low_mm, pin_high_mm=EXCLUDED.pin_high_mm,
               overlap_volume=EXCLUDED.overlap_volume, plan_token=EXCLUDED.plan_token,
               source_digest=EXCLUDED.source_digest, plan_json=EXCLUDED.plan_json,
               confirmed_by=EXCLUDED.confirmed_by, confirmed_at=CURRENT_TIMESTAMP""",
            (
                code, plan.get("paper"),
                axis["depth_um"]["low"], axis["depth_um"]["high"],
                axis["lateral_mm"]["low"], axis["lateral_mm"]["high"],
                axis["pin_mm"]["low"], axis["pin_mm"]["high"],
                plan["volume"], expected_token, source_digest,
                json.dumps(plan, ensure_ascii=False, default=str), actor,
            ),
        )
    return read_setup_bundle(db, code)


def read_setup(db, code: str) -> dict[str, Any] | None:
    row = db.one("SELECT * FROM binder_setups WHERE binder_code = %s", (code,))
    if not row:
        return None
    result = dict(row)
    result["persisted"] = True
    result["confirmed"] = True
    result["range"] = {
        "depth_um": {"low": row["depth_low_um"], "high": row["depth_high_um"],
                     "center": (row["depth_low_um"] + row["depth_high_um"]) / 2,
                     "width": row["depth_high_um"] - row["depth_low_um"]},
        "lateral_mm": {"low": row["lateral_low_mm"], "high": row["lateral_high_mm"],
                       "center": (row["lateral_low_mm"] + row["lateral_high_mm"]) / 2,
                       "width": row["lateral_high_mm"] - row["lateral_low_mm"]},
        "pin_mm": {"low": row["pin_low_mm"], "high": row["pin_high_mm"],
                   "center": (row["pin_low_mm"] + row["pin_high_mm"]) / 2,
                   "width": row["pin_high_mm"] - row["pin_low_mm"]},
    }
    result["common_range"] = result["range"]
    result["shared_range"] = result["range"]
    result["margins"] = {feature: result["range"][feature]["width"] for feature in FEATURES}
    result["overlap_volume"] = row["overlap_volume"]
    result["volume"] = row["overlap_volume"]
    if row.get("plan_json"):
        try:
            result["plan"] = json.loads(row["plan_json"])
        except (TypeError, ValueError):
            result["plan"] = None
    return result


def read_setup_bundle(db, code: str) -> dict[str, Any]:
    # Imported here to avoid a module import cycle at startup.
    from platework.binding import binder_by_code, entries

    setup = read_setup(db, code)
    book_entries = entries(db, code)
    return {
        "binder": binder_by_code(db, code),
        "entries": book_entries,
        "setup": setup,
        "common_setup": setup,
        "registration": setup,
        "common_range": setup["range"] if setup else None,
        "shared_range": setup["range"] if setup else None,
        "entry_count": len(book_entries),
    }


def verify_current_setup(db, code: str) -> dict[str, Any]:
    """Return stored setup plus its validity against current binder entries."""
    from platework.binding import entries

    setup = read_setup(db, code)
    current_entries = entries(db, code)
    reasons: list[dict[str, str]] = []
    if current_entries:
        codes = sorted({row["plate_code"] for row in current_entries})
        placeholders = ",".join(["%s"] * len(codes))
        plates = {
            row["code"]: row
            for row in db.all(f"SELECT code, measurement_revision FROM plates WHERE code IN ({placeholders})", tuple(codes))
        }
        for row in current_entries:
            plate = plates.get(row["plate_code"])
            if plate is None:
                reasons.append({"code": "missing_plate", "plate_code": row["plate_code"],
                                "message": f"{row['plate_code']} 已不存在"})
            elif row["revision"] != plate["measurement_revision"]:
                reasons.append({"code": "stale_revision", "plate_code": row["plate_code"],
                                "message": f"{row['plate_code']} 有新取样，机位方案已过期"})

    if setup is None:
        plan = plan_common_setup(current_entries)
        valid = not reasons and bool(plan.get("feasible"))
        return {"setup": None, "valid": valid, "required": False,
                "reasons": reasons or plan.get("reasons", []), "trial": plan}
    geometric_valid, geometry_reasons = stored_setup_valid(setup, current_entries)
    reasons.extend(geometry_reasons)
    setup["valid"] = not reasons and geometric_valid
    setup["reasons"] = reasons
    return {"setup": setup, "valid": setup["valid"], "required": True, "reasons": reasons}
