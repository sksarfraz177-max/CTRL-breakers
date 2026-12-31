"""Phase 2C: Backend Policy Management lifecycle, scheduling, conflict gating, and snapshots.

Guarantees:
- Strict lifecycle: draft -> in_review -> published -> superseded, in_review -> draft,
  draft -> archived, and immutable rollback by creating a NEW version.
- Published/superseded content is never modified.
- Critical conflicts always block publish/rollback; High conflicts require server-stamped
  acknowledgements (admin identity, code, path, reason, timestamp) stored in audit_log.
- Future effective_from policies never activate early and never supersede the current
  active policy at scheduling time.
- Concurrent publish races are serialized (in-process lock + atomic conditional UPDATE
  + Postgres FOR UPDATE where available) so duplicate active immediate versions cannot exist.
- Falls back seamlessly to Setting("category_sla") and immutable catalog.py when no
  versioned policy is published (Option A: legacy SLA endpoint is fallback-only).
"""
import copy
from datetime import datetime, timezone
import threading
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from catalog import CATEGORIES
from models import PolicyVersion, Setting, now
from security import audit
from services import policy_conflicts, policy_diff

_PUBLISH_LOCK = threading.Lock()
_DEFAULT_FALLBACK_SLA = int(CATEGORIES["other"]["sla"])
_DEFAULT_FALLBACK_DEPT = CATEGORIES["other"]["dept"]


def to_utc_naive(dt: datetime | None) -> datetime | None:
    """Normalize any datetime to naive UTC (matching models.now() SQLite convention)."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def to_utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat()


def _legacy_sla_overrides(db: Session) -> dict[str, int]:
    row = db.get(Setting, "category_sla")
    raw = row.value if row and isinstance(row.value, dict) else {}
    out: dict[str, int] = {}
    for k, v in raw.items():
        if k in CATEGORIES and isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 2160:
            out[k] = v
    return out


def _effective_expr():
    return func.coalesce(PolicyVersion.effective_from, PolicyVersion.published_at)


def get_active_policy(db: Session, at: datetime | None = None) -> PolicyVersion | None:
    """Return the deterministically selected active published PolicyVersion at time `at`."""
    ref_dt = to_utc_naive(at) if at is not None else now()
    eff = _effective_expr()
    return (
        db.query(PolicyVersion)
        .filter(PolicyVersion.status == "published", eff <= ref_dt)
        .order_by(eff.desc(), PolicyVersion.version_number.desc(), PolicyVersion.id.desc())
        .first()
    )


def resolve_effective_policy(db: Session, at: datetime | None = None, *, deepcopy_doc: bool = True) -> dict[str, Any]:
    """Return effective policy context (versioned if active, else catalog + legacy SLA overrides).

    Read-only callers (e.g. /api/ai/understand) may pass `deepcopy_doc=False` to avoid
    unnecessary deep-copy overhead on every preview request.
    """
    active = get_active_policy(db, at=at)
    if active is not None:
        return {
            "source": "versioned",
            "policy_version_id": active.id,
            "version_number": active.version_number,
            "name": active.name,
            "effective_from": to_utc_iso(active.effective_from or active.published_at),
            "policy_doc": copy.deepcopy(active.policy_document) if deepcopy_doc else active.policy_document,
        }
    overrides = _legacy_sla_overrides(db)
    return {
        "source": "baseline_fallback",
        "policy_version_id": None,
        "version_number": None,
        "name": "Catalog Baseline",
        "effective_from": None,
        "policy_doc": policy_conflicts.baseline_policy_document(overrides),
    }


def extract_sla_map(policy_doc: dict[str, Any]) -> dict[str, int]:
    cats = policy_doc.get("categories") if isinstance(policy_doc, dict) else {}
    if not isinstance(cats, dict):
        return {k: int(v["sla"]) for k, v in CATEGORIES.items()}
    out: dict[str, int] = {}
    for k, info in cats.items():
        if isinstance(info, dict) and info.get("enabled", True) is not False:
            sla = info.get("sla_hours")
            if isinstance(sla, int) and not isinstance(sla, bool) and 1 <= sla <= 2160:
                out[k] = sla
    return out


def extract_department_map(policy_doc: dict[str, Any]) -> dict[str, str]:
    cats = policy_doc.get("categories") if isinstance(policy_doc, dict) else {}
    if not isinstance(cats, dict):
        return {k: v["dept"] for k, v in CATEGORIES.items()}
    out: dict[str, str] = {}
    for k, info in cats.items():
        if isinstance(info, dict) and info.get("enabled", True) is not False:
            dept = info.get("department")
            if isinstance(dept, str) and dept.strip():
                out[k] = dept.strip()
    return out


def extract_category_taxonomy(policy_doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return enabled category -> {department, sla, subcategories} from a policy doc."""
    cats = policy_doc.get("categories") if isinstance(policy_doc, dict) else {}
    if not isinstance(cats, dict):
        return {
            k: {"department": v["dept"], "sla": int(v["sla"]), "subcategories": list(v["subs"])}
            for k, v in CATEGORIES.items()
        }
    out: dict[str, dict[str, Any]] = {}
    for k, info in cats.items():
        if not isinstance(info, dict) or info.get("enabled", True) is False:
            continue
        subs_raw = info.get("subcategories") if isinstance(info.get("subcategories"), dict) else {}
        subs = [sk for sk, sv in subs_raw.items() if isinstance(sv, dict) and sv.get("enabled", True) is not False]
        sla = info.get("sla_hours")
        sla_int = sla if isinstance(sla, int) and not isinstance(sla, bool) and 1 <= sla <= 2160 else _DEFAULT_FALLBACK_SLA
        dept = info.get("department")
        dept_str = dept.strip() if isinstance(dept, str) and dept.strip() else _DEFAULT_FALLBACK_DEPT
        out[k] = {
            "department": dept_str,
            "sla": sla_int,
            "subcategories": subs or ["general"],
            "custom_fields": extract_custom_fields_for_entry(info),
        }
    return out


def extract_custom_fields_for_entry(cat_info: dict[str, Any]) -> list[dict[str, Any]]:
    """Return normalized, safe dynamic intake field definitions for a single policy category."""
    raw = cat_info.get("custom_fields") if isinstance(cat_info, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cf in raw:
        if not isinstance(cf, dict):
            continue
        fkey = cf.get("key")
        ftype = cf.get("type")
        label = cf.get("label")
        if not (isinstance(fkey, str) and fkey.strip() and fkey not in seen):
            continue
        if ftype not in ("text", "number", "select", "boolean", "date"):
            continue
        if not (isinstance(label, str) and label.strip()):
            continue
        seen.add(fkey)
        item: dict[str, Any] = {
            "key": fkey.strip(),
            "type": ftype,
            "label": label.strip(),
            "required": bool(cf.get("required", False)),
        }
        for lk in ("label_hi", "label_mr"):
            if isinstance(cf.get(lk), str) and cf.get(lk).strip():
                item[lk] = cf[lk].strip()
        if ftype == "select" and isinstance(cf.get("options"), list):
            item["options"] = [o.strip() for o in cf["options"] if isinstance(o, str) and o.strip()]
        if ftype == "number":
            for nk in ("min", "max"):
                nv = cf.get(nk)
                if isinstance(nv, (int, float)) and not isinstance(nv, bool):
                    item[nk] = nv
        sw = cf.get("show_when")
        if isinstance(sw, dict) and isinstance(sw.get("field"), str) and "equals" in sw:
            item["show_when"] = {"field": sw["field"].strip(), "equals": sw["equals"]}
        out.append(item)
    return out


def validate_custom_fields(
    schema_fields: list[dict[str, Any]],
    submitted: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate submitted custom intake field values against active policy schema.

    Returns (validated_values, errors). Errors are concise machine codes (`missing:<key>` or `invalid:<key>`).
    """
    if not schema_fields:
        return {}, []
    raw_vals = submitted if isinstance(submitted, dict) else {}
    cleaned: dict[str, Any] = {}
    errors: list[str] = []

    # First pass: parse valid typed values so `show_when` conditions evaluate deterministically.
    for f in schema_fields:
        key = f["key"]
        if key not in raw_vals or raw_vals[key] is None or raw_vals[key] == "":
            continue
        val = raw_vals[key]
        ftype = f["type"]
        if ftype == "text":
            if not isinstance(val, str):
                errors.append(f"invalid:{key}")
                continue
            s = val.strip()[:500]
            if s:
                cleaned[key] = s
        elif ftype == "number":
            if isinstance(val, bool):
                errors.append(f"invalid:{key}")
                continue
            try:
                num = float(val)
            except (TypeError, ValueError):
                errors.append(f"invalid:{key}")
                continue
            if ("min" in f and num < f["min"]) or ("max" in f and num > f["max"]):
                errors.append(f"invalid:{key}")
                continue
            cleaned[key] = int(num) if num.is_integer() else round(num, 4)
        elif ftype == "select":
            opts = f.get("options") or []
            if not isinstance(val, str) or val.strip() not in opts:
                errors.append(f"invalid:{key}")
                continue
            cleaned[key] = val.strip()
        elif ftype == "boolean":
            if isinstance(val, bool):
                cleaned[key] = val
            elif isinstance(val, str) and val.lower() in ("true", "false"):
                cleaned[key] = val.lower() == "true"
            else:
                errors.append(f"invalid:{key}")
        elif ftype == "date":
            if not isinstance(val, str) or len(val.strip()) < 8:
                errors.append(f"invalid:{key}")
                continue
            try:
                from datetime import date as _date
                _date.fromisoformat(val.strip()[:10])
                cleaned[key] = val.strip()[:10]
            except ValueError:
                errors.append(f"invalid:{key}")

    # Second pass: enforce required fields respecting optional `show_when` conditional visibility.
    for f in schema_fields:
        key = f["key"]
        sw = f.get("show_when")
        if isinstance(sw, dict):
            target = sw.get("field")
            expected = sw.get("equals")
            if cleaned.get(target) != expected:
                cleaned.pop(key, None)
                continue
        if f.get("required") and key not in cleaned and f"invalid:{key}" not in errors:
            errors.append(f"missing:{key}")

    return cleaned, errors


def build_complaint_snapshot(
    policy_ctx: dict[str, Any],
    *,
    category: str,
    subcategory: str,
    department: str,
    sla_hours: int,
    custom_field_values: dict[str, Any] | None = None,
    captured_at: datetime | None = None,
) -> dict[str, Any]:
    """Create immutable privacy-safe policy metadata snapshot stored on Complaint."""
    ts = to_utc_naive(captured_at) or now()
    p_doc = policy_ctx.get("policy_doc")
    tiers_snapshot: list[dict[str, Any]] = []
    if isinstance(p_doc, dict) and isinstance(p_doc.get("categories"), dict):
        cat_info = p_doc["categories"].get(category)
        if isinstance(cat_info, dict) and isinstance(cat_info.get("escalation_tiers"), list):
            tiers_snapshot = copy.deepcopy(cat_info["escalation_tiers"])
    snap = {
        "source": policy_ctx.get("source", "baseline_fallback"),
        "version_number": policy_ctx.get("version_number"),
        "policy_name": policy_ctx.get("name"),
        "effective_from": policy_ctx.get("effective_from"),
        "category": category,
        "subcategory": subcategory,
        "department": department,
        "sla_hours": int(sla_hours),
        "escalation_tiers": tiers_snapshot,
        "captured_at": to_utc_iso(ts),
    }
    if custom_field_values:
        snap["custom_fields"] = dict(custom_field_values)
    return snap


def serialize_policy(pv: PolicyVersion, *, include_document: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": pv.id,
        "version_number": pv.version_number,
        "name": pv.name,
        "description": pv.description,
        "status": pv.status,
        "effective_from": to_utc_iso(pv.effective_from),
        "created_at": to_utc_iso(pv.created_at),
        "updated_at": to_utc_iso(pv.updated_at),
        "created_by": pv.created_by,
        "reviewed_by": pv.reviewed_by,
        "reviewed_at": to_utc_iso(pv.reviewed_at),
        "published_at": to_utc_iso(pv.published_at),
        "rollback_reason": pv.rollback_reason,
    }
    if include_document:
        out["policy_document"] = copy.deepcopy(pv.policy_document)
    return out


def _get_or_404(db: Session, policy_id: int) -> PolicyVersion:
    pv = db.get(PolicyVersion, policy_id)
    if not pv:
        raise HTTPException(404, "not_found")
    return pv


def _next_version_number(db: Session) -> int:
    curr = db.query(func.max(PolicyVersion.version_number)).scalar()
    return int(curr or 0) + 1


def _build_server_acks(
    raw_acks: list[dict[str, Any]] | None,
    admin_login: str,
    ts: datetime,
) -> list[dict[str, str]]:
    """Stamp acknowledgements with server-verified admin identity and UTC timestamp."""
    out: list[dict[str, str]] = []
    if not raw_acks:
        return out
    ts_iso = to_utc_iso(ts) or datetime.now(timezone.utc).isoformat()
    for item in raw_acks:
        code = str(item.get("code") or "").strip()
        path = str(item.get("path") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if code and path and len(reason) >= 5:
            out.append({
                "code": code,
                "path": path,
                "admin_id": admin_login,
                "reason": reason,
                "acknowledged_at": ts_iso,
            })
    return out


def _lock_dialect_policy_table(db: Session) -> None:
    if db.get_bind().dialect.name != "sqlite":
        db.query(PolicyVersion.id).filter(PolicyVersion.status == "published").with_for_update().all()


def _supersede_previous_immediate(db: Session, published_id: int, published_ver: int, eff_dt: datetime, ts: datetime) -> list[int]:
    """Supersede only previously active immediate published policies (never future-scheduled ones)."""
    eff = _effective_expr()
    prior = (
        db.query(PolicyVersion)
        .filter(
            PolicyVersion.id != published_id,
            PolicyVersion.status == "published",
            eff <= ts,
        )
        .all()
    )
    superseded_ids: list[int] = []
    for row in prior:
        row_eff = to_utc_naive(row.effective_from or row.published_at)
        if row_eff is not None and (row_eff < eff_dt or (row_eff == eff_dt and row.version_number < published_ver)):
            superseded_ids.append(row.id)
    if superseded_ids:
        db.query(PolicyVersion).filter(
            PolicyVersion.id.in_(superseded_ids),
            PolicyVersion.status == "published",
        ).update({"status": "superseded", "updated_at": ts}, synchronize_session=False)
    return superseded_ids


def _check_and_block_conflicts(
    db: Session,
    policy_doc: dict[str, Any],
    server_acks: list[dict[str, str]],
) -> dict[str, Any]:
    overrides = _legacy_sla_overrides(db) if get_active_policy(db) is None else None
    result = policy_conflicts.detect_conflicts(
        policy_doc,
        db=db,
        sla_overrides=overrides,
        acknowledgements=server_acks,
    )
    if not result["summary"]["can_publish"]:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "policy_conflicts_blocking",
                "summary": result["summary"],
                "conflicts": result["conflicts"],
            },
        )
    return result


def _audit_acknowledged(db: Session, admin_login: str, target: str, policy_id: int, version_number: int, report: dict[str, Any]) -> None:
    for c in report["conflicts"]:
        if c.get("acknowledged") and isinstance(c.get("acknowledgement"), dict):
            ack = c["acknowledgement"]
            audit(
                db,
                admin_login,
                "policy_conflict_acknowledged",
                target,
                policy_id=policy_id,
                version_number=version_number,
                conflict_code=c["code"],
                conflict_path=c["path"],
                admin_id=ack["admin_id"],
                reason=ack["reason"],
                acknowledged_at=ack["acknowledged_at"],
            )


def create_draft(
    db: Session,
    *,
    name: str,
    description: str | None,
    policy_document: dict[str, Any] | None,
    admin_login: str,
    base_policy_id: int | None = None,
) -> PolicyVersion:
    if policy_document is not None:
        doc = copy.deepcopy(policy_document)
    elif base_policy_id is not None:
        base_pv = _get_or_404(db, base_policy_id)
        doc = copy.deepcopy(base_pv.policy_document)
    else:
        doc = resolve_effective_policy(db)["policy_doc"]

    ts = now()
    for _ in range(3):
        ver = _next_version_number(db)
        pv = PolicyVersion(
            version_number=ver,
            name=name.strip(),
            description=(description.strip() if isinstance(description, str) and description.strip() else None),
            policy_document=doc,
            status="draft",
            created_at=ts,
            updated_at=ts,
            created_by=admin_login,
        )
        db.add(pv)
        try:
            db.flush()
            audit(db, admin_login, "policy_draft_created", f"POL-{ver}", policy_id=pv.id, version_number=ver)
            db.commit()
            db.refresh(pv)
            return pv
        except IntegrityError:
            db.rollback()
            continue
        except OperationalError:
            db.rollback()
            raise HTTPException(503, "database_error")
    raise HTTPException(503, "database_error")


def update_draft(
    db: Session,
    policy_id: int,
    *,
    admin_login: str,
    name: str | None = None,
    description: str | None = None,
    policy_document: dict[str, Any] | None = None,
) -> PolicyVersion:
    pv = _get_or_404(db, policy_id)
    if pv.status != "draft":
        raise HTTPException(409, "invalid_status")
    changed: list[str] = []
    if name is not None:
        pv.name = name.strip()
        changed.append("name")
    if description is not None:
        pv.description = description.strip() or None
        changed.append("description")
    if policy_document is not None:
        pv.policy_document = copy.deepcopy(policy_document)
        changed.append("policy_document")
    pv.updated_at = now()
    audit(db, admin_login, "policy_draft_updated", f"POL-{pv.version_number}", policy_id=pv.id, fields=changed)
    try:
        db.commit()
        db.refresh(pv)
        return pv
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


def submit_for_review(db: Session, policy_id: int, *, admin_login: str) -> PolicyVersion:
    pv = _get_or_404(db, policy_id)
    if pv.status != "draft":
        raise HTTPException(409, "invalid_status")
    ts = now()
    db.rollback()
    try:
        updated = (
            db.query(PolicyVersion)
            .filter(PolicyVersion.id == policy_id, PolicyVersion.status == "draft")
            .update(
                {"status": "in_review", "reviewed_by": admin_login, "reviewed_at": ts, "updated_at": ts},
                synchronize_session=False,
            )
        )
        if updated != 1:
            db.rollback()
            raise HTTPException(409, "invalid_status")
        fresh = _get_or_404(db, policy_id)
        audit(db, admin_login, "policy_submitted_review", f"POL-{fresh.version_number}", policy_id=fresh.id)
        db.commit()
        db.refresh(fresh)
        return fresh
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


def return_to_draft(db: Session, policy_id: int, *, admin_login: str, reason: str) -> PolicyVersion:
    pv = _get_or_404(db, policy_id)
    if pv.status != "in_review":
        raise HTTPException(409, "invalid_status")
    ts = now()
    db.rollback()
    try:
        updated = (
            db.query(PolicyVersion)
            .filter(PolicyVersion.id == policy_id, PolicyVersion.status == "in_review")
            .update({"status": "draft", "updated_at": ts}, synchronize_session=False)
        )
        if updated != 1:
            db.rollback()
            raise HTTPException(409, "invalid_status")
        fresh = _get_or_404(db, policy_id)
        audit(db, admin_login, "policy_returned_draft", f"POL-{fresh.version_number}", policy_id=fresh.id, reason=reason.strip())
        db.commit()
        db.refresh(fresh)
        return fresh
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


def archive_draft(db: Session, policy_id: int, *, admin_login: str, reason: str | None = None) -> PolicyVersion:
    pv = _get_or_404(db, policy_id)
    if pv.status != "draft":
        raise HTTPException(409, "invalid_status")
    ts = now()
    db.rollback()
    try:
        updated = (
            db.query(PolicyVersion)
            .filter(PolicyVersion.id == policy_id, PolicyVersion.status == "draft")
            .update({"status": "archived", "updated_at": ts}, synchronize_session=False)
        )
        if updated != 1:
            db.rollback()
            raise HTTPException(409, "invalid_status")
        fresh = _get_or_404(db, policy_id)
        audit(
            db,
            admin_login,
            "policy_archived",
            f"POL-{fresh.version_number}",
            policy_id=fresh.id,
            reason=(reason.strip() if reason else None),
        )
        db.commit()
        db.refresh(fresh)
        return fresh
    except OperationalError:
        db.rollback()
        raise HTTPException(503, "database_error")


def publish_policy(
    db: Session,
    policy_id: int,
    *,
    admin_login: str,
    effective_from: datetime | None = None,
    acknowledgements: list[dict[str, Any]] | None = None,
) -> tuple[PolicyVersion, dict[str, Any], list[int]]:
    """Atomically publish an `in_review` PolicyVersion with conflict gate and scheduling safety."""
    with _PUBLISH_LOCK:
        pv = _get_or_404(db, policy_id)
        if pv.status != "in_review":
            raise HTTPException(409, "invalid_status")
        ts = now()
        eff_dt = to_utc_naive(effective_from) if effective_from is not None else ts
        is_future = eff_dt > ts
        server_acks = _build_server_acks(acknowledgements, admin_login, ts)
        report = _check_and_block_conflicts(db, pv.policy_document, server_acks)
        # Release read snapshot before conditional write UPDATE on SQLite.
        db.rollback()
        try:
            _lock_dialect_policy_table(db)
            updated = (
                db.query(PolicyVersion)
                .filter(PolicyVersion.id == policy_id, PolicyVersion.status == "in_review")
                .update(
                    {
                        "status": "published",
                        "effective_from": eff_dt,
                        "published_at": ts,
                        "updated_at": ts,
                    },
                    synchronize_session=False,
                )
            )
            if updated != 1:
                db.rollback()
                raise HTTPException(409, "invalid_status")
            fresh = _get_or_404(db, policy_id)
            superseded_ids: list[int] = []
            if not is_future:
                superseded_ids = _supersede_previous_immediate(db, fresh.id, fresh.version_number, eff_dt, ts)
            _audit_acknowledged(db, admin_login, f"POL-{fresh.version_number}", fresh.id, fresh.version_number, report)
            audit(
                db,
                admin_login,
                "policy_published",
                f"POL-{fresh.version_number}",
                policy_id=fresh.id,
                version_number=fresh.version_number,
                effective_from=to_utc_iso(eff_dt),
                scheduled_future=is_future,
                superseded_ids=superseded_ids,
                acknowledged_count=sum(1 for c in report["conflicts"] if c.get("acknowledged")),
            )
            db.commit()
            db.refresh(fresh)
            return fresh, report, superseded_ids
        except HTTPException:
            db.rollback()
            raise
        except OperationalError:
            db.rollback()
            raise HTTPException(503, "database_error")


def rollback_policy(
    db: Session,
    target_policy_id: int,
    *,
    admin_login: str,
    reason: str,
    effective_from: datetime | None = None,
    acknowledgements: list[dict[str, Any]] | None = None,
) -> tuple[PolicyVersion, dict[str, Any], list[int]]:
    """Roll back by creating a NEW immutable published version copied from an earlier version."""
    with _PUBLISH_LOCK:
        target = _get_or_404(db, target_policy_id)
        if target.status not in ("published", "superseded"):
            raise HTTPException(409, "invalid_status")
        ts = now()
        eff_dt = to_utc_naive(effective_from) if effective_from is not None else ts
        is_future = eff_dt > ts
        cloned_doc = copy.deepcopy(target.policy_document)
        target_ver = target.version_number
        target_name = target.name
        server_acks = _build_server_acks(acknowledgements, admin_login, ts)
        report = _check_and_block_conflicts(db, cloned_doc, server_acks)
        db.rollback()
        try:
            _lock_dialect_policy_table(db)
            new_ver = _next_version_number(db)
            new_pv = PolicyVersion(
                version_number=new_ver,
                name=f"Rollback to v{target_ver}: {target_name}"[:120],
                description=f"Rollback from policy version {target_ver}.",
                policy_document=cloned_doc,
                status="published",
                effective_from=eff_dt,
                created_at=ts,
                updated_at=ts,
                created_by=admin_login,
                reviewed_by=admin_login,
                reviewed_at=ts,
                published_at=ts,
                rollback_reason=reason.strip(),
            )
            db.add(new_pv)
            db.flush()
            superseded_ids: list[int] = []
            if not is_future:
                superseded_ids = _supersede_previous_immediate(db, new_pv.id, new_ver, eff_dt, ts)
            _audit_acknowledged(db, admin_login, f"POL-{new_ver}", new_pv.id, new_ver, report)
            audit(
                db,
                admin_login,
                "policy_rolled_back",
                f"POL-{new_ver}",
                policy_id=new_pv.id,
                version_number=new_ver,
                rollback_from_id=target_policy_id,
                rollback_from_version=target_ver,
                effective_from=to_utc_iso(eff_dt),
                scheduled_future=is_future,
                superseded_ids=superseded_ids,
                reason=reason.strip(),
            )
            db.commit()
            db.refresh(new_pv)
            return new_pv, report, superseded_ids
        except IntegrityError:
            db.rollback()
            raise HTTPException(503, "database_error")
        except OperationalError:
            db.rollback()
            raise HTTPException(503, "database_error")


def get_policy_conflicts(db: Session, policy_id: int) -> dict[str, Any]:
    pv = _get_or_404(db, policy_id)
    overrides = _legacy_sla_overrides(db) if get_active_policy(db) is None else None
    result = policy_conflicts.detect_conflicts(pv, db=db, sla_overrides=overrides)
    return {"policy_id": pv.id, "version_number": pv.version_number, **result}


def get_policy_diff(db: Session, policy_id: int, against_id: int | None = None) -> dict[str, Any]:
    pv = _get_or_404(db, policy_id)
    if against_id is not None:
        base_pv = _get_or_404(db, against_id)
        base_doc = base_pv.policy_document
        compared_against: dict[str, Any] = {
            "source": "versioned",
            "policy_id": base_pv.id,
            "version_number": base_pv.version_number,
        }
    else:
        ctx = resolve_effective_policy(db)
        base_doc = ctx["policy_doc"]
        compared_against = {
            "source": ctx["source"],
            "policy_id": ctx["policy_version_id"],
            "version_number": ctx["version_number"],
        }
    return {
        "policy_id": pv.id,
        "version_number": pv.version_number,
        "compared_against": compared_against,
        "diff": policy_diff.diff_policies(base_doc, pv.policy_document),
        "impact": policy_diff.analyze_impact(db, base_doc, pv.policy_document),
    }
