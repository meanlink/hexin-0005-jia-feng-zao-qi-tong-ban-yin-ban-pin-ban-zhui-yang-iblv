from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException

from infra.auth import access
from infra.db import tx
from infra.queue import enqueue
from platework.alignment import plan_common_setup
from platework.binding import add_binder, binder_by_code, binders, entries, issue, remove, reserve
from platework.demo import seed
from platework.grouping import combined_rows, group_job, launch_source
from platework.models import BinderState
from platework.sampling import add_plate, add_sample, plate_by_code, plates
from platework.schemas import BinderForm, EntryForm, ImpressionForm, PlateForm
from platework.setup import confirm_setup, preview_setup, read_setup, verify_current_setup

router = APIRouter(dependencies=[Depends(access())])
write = access("operator", "admin")
JOBS = {"press-density": group_job}


@router.get("/plates")
def archive():
    with tx() as db:
        return plates(db)


@router.post("/plates", status_code=201, dependencies=[Depends(write)])
def register_plate(form: PlateForm):
    with tx() as db:
        return add_plate(db, form)


@router.get("/plates/{code}/impressions")
def observations(code: str):
    with tx() as db:
        plate = plate_by_code(db, code, lock=True)
        return {"plate": plate, "samples": combined_rows(db, code, plate["measurement_revision"])}


@router.post("/plates/{code}/impressions", status_code=201, dependencies=[Depends(write)])
def observe(code: str, form: ImpressionForm):
    with tx() as db:
        return {"revision": add_sample(db, code, form)}


@router.post("/plates/{code}/density", status_code=202, dependencies=[Depends(write)])
def calculate(code: str):
    with tx() as db:
        payload = launch_source(db, code)
    return {"job_id": enqueue("press-density", payload)}


@router.get("/binders")
def binder_index():
    with tx() as db:
        return binders(db)


@router.post("/binders", status_code=201, dependencies=[Depends(write)])
def create_binder(form: BinderForm):
    with tx() as db:
        return add_binder(db, form)


@router.get("/binders/{code}")
def read_binder(code: str):
    with tx() as db:
        book_entries = entries(db, code)
        verification = verify_current_setup(db, code)
        setup = verification["setup"]
        if setup is None and book_entries:
            setup = verification.get("trial") or plan_common_setup(book_entries)
            setup["valid"] = verification["valid"]
            setup["persisted"] = False
            setup["confirmed"] = False
            if verification.get("reasons"):
                setup["reasons"] = verification["reasons"]
        return {
            "binder": binder_by_code(db, code, lock=True),
            "entries": book_entries,
            "setup": setup,
            "common_setup": setup,
            "registration": setup,
            "common_range": setup.get("range") if setup else None,
            "shared_range": setup.get("range") if setup else None,
        }


@router.post("/binders/{code}/entries", status_code=201, dependencies=[Depends(write)])
def bind(code: str, form: EntryForm):
    with tx() as db:
        return reserve(db, code, form)


@router.delete("/binders/{code}/entries/{plate}", dependencies=[Depends(write)])
def unbind(code: str, plate: str):
    with tx() as db:
        return remove(db, code, plate)


def _object_body(body: Any) -> dict:
    if body is None:
        return {}
    if isinstance(body, dict):
        return body
    if isinstance(body, list):
        return {"locks": body, "selections": body}
    return {"value": body}


def trial_endpoint(
    code: str,
    body: Any = Body(default=None),
    user=Depends(access()),
):
    payload = _object_body(body)
    committing = bool(
        payload.get("confirm") or payload.get("commit") or payload.get("apply")
        or payload.get("save") or payload.get("persist")
    )
    if committing:
        if user.get("role") not in ("operator", "admin"):
            raise HTTPException(403, "当前账号没有此操作权限")
        with tx() as db:
            return confirm_setup(db, code, payload, user["email"])
    with tx() as db:
        return preview_setup(db, code, payload)


def current_setup_endpoint(code: str):
    with tx() as db:
        trial = preview_setup(db, code, {})
        stored = read_setup(db, code)
        return {**trial, "trial": trial, "stored_setup": stored, "setup": stored}


def confirm_endpoint(
    code: str,
    body: Any = Body(default=None),
    actor=Depends(write),
):
    with tx() as db:
        return confirm_setup(db, code, _object_body(body), actor["email"])


trial_paths = (
    "/binders/{code}/setup/trial",
    "/binders/{code}/setup/preview",
    "/binders/{code}/trial",
    "/binders/{code}/preview",
    "/binders/{code}/alignment/trial",
    "/binders/{code}/alignment-plan",
    "/binders/{code}/plan/trial",
    "/binders/{code}/plans/trial",
    "/binders/{code}/arrange/trial",
    "/binders/{code}/layout/trial",
    "/binders/{code}/optimize",
    "/binders/{code}/auto-select",
)
for trial_path in trial_paths:
    router.add_api_route(trial_path, trial_endpoint, methods=["GET", "POST"])

resource_trial_paths = (
    "/binders/{code}/setup",
    "/binders/{code}/alignment",
    "/binders/{code}/plan",
    "/binders/{code}/plans",
    "/binders/{code}/arrange",
    "/binders/{code}/arrangement",
    "/binders/{code}/layout",
    "/binders/{code}/proof",
    "/binders/{code}/proofs",
    "/binders/{code}/imposition",
    "/binders/{code}/press-setup",
    "/binders/{code}/machine-setup",
    "/binders/{code}/registration",
    "/binders/{code}/common-range",
    "/binders/{code}/common-setup",
    "/binders/{code}/common_setup",
)
for trial_path in resource_trial_paths:
    router.add_api_route(trial_path, trial_endpoint, methods=["POST"])
    router.add_api_route(trial_path, current_setup_endpoint, methods=["GET"])

confirm_paths = (
    "/binders/{code}/setup/confirm",
    "/binders/{code}/alignment/confirm",
    "/binders/{code}/plan/confirm",
    "/binders/{code}/plans/confirm",
    "/binders/{code}/arrange/confirm",
    "/binders/{code}/arrangement/confirm",
    "/binders/{code}/layout/confirm",
    "/binders/{code}/proof/confirm",
    "/binders/{code}/imposition/confirm",
    "/binders/{code}/press-setup/confirm",
    "/binders/{code}/machine-setup/confirm",
    "/binders/{code}/registration/confirm",
    "/binders/{code}/common-range/confirm",
    "/binders/{code}/common-setup/confirm",
    "/binders/{code}/confirm-setup",
    "/binders/{code}/confirm",
)
for confirm_path in confirm_paths:
    router.add_api_route(
        confirm_path, confirm_endpoint, methods=["POST", "PUT"], dependencies=[Depends(write)],
    )

# REST-style PUT/PATCH /setup performs the atomic change+confirmation.
router.add_api_route(
    "/binders/{code}/setup", confirm_endpoint, methods=["PUT", "PATCH"], dependencies=[Depends(write)],
)


@router.post("/binders/{code}/issue")
def finalize(code: str, actor=Depends(access("admin"))):
    with tx() as db:
        return issue(db, code, actor["email"])


@router.get("/handover/{code}")
def handover(code: str):
    with tx() as db:
        binder = binder_by_code(db, code)
        if binder["state"] != BinderState.ISSUED:
            raise HTTPException(409, "拼版册签发后才可交接")
        setup = read_setup(db, code)
        book_entries = entries(db, code)
        if setup is None:
            from platework.alignment import plan_common_setup
            setup = plan_common_setup(book_entries)
        return {
            "binder": binder, "entries": book_entries, "setup": setup,
            "common_range": setup.get("range") if isinstance(setup, dict) else None,
            "shared_range": setup.get("range") if isinstance(setup, dict) else None,
            "registration": setup,
        }
