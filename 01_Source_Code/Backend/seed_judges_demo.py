"""Dedicated HackFusion Judges' Live Demo Database Seeder for LokSphere.

Creates an isolated, Alembic-head migrated database (`backend/demo_judges.db`)
paired with portable relative evidence paths under `backend/demo_uploads_judges/`.

Safety guarantees:
- NEVER connects to, modifies, migrates, or deletes `hackfusion.db`, `demo.db`,
  `demo_presentation.db`, or `uploads/`.
- Refuses to run in production mode (`config.is_production() == True`).
- Requires explicit `--create` flag (and `--reset` to recreate existing demo_judges.db).
- Reads account passwords from `DEMO_<ID>_PASSWORD` env vars or generates random
  local-only passwords; zero plaintext passwords are stored in code.
- Labels all sample grievances, public notes, and placeholder images as DEMO DATA.
- Anchors timestamps to current UTC time so SLA states (on-track, at-risk, breached)
  reflect reality accurately.

Usage (PowerShell):
    $env:ENV="development"
    python seed_judges_demo.py --create --reset
"""
import argparse
import hashlib
import io
import os
import secrets
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROTECTED_DBS = frozenset({
    "hackfusion.db",
    "demo.db",
    "demo_presentation.db",
})
PROTECTED_UPLOAD_DIRS = frozenset({
    "uploads",
    "demo_uploads",
    "demo_uploads_presentation",
})

DEFAULT_DB = (BACKEND_DIR / "demo_judges.db").resolve()
DEFAULT_UPLOADS = (BACKEND_DIR / "demo_uploads_judges").resolve()

DEMO_ACCOUNTS = (
    ("ADMIN", "Priya Kulkarni (Demo Admin)", "admin", ""),
    ("VER001", "Rohan Deshmukh (Demo Verifier)", "verifier", ""),
    ("OFF001", "Amit Joshi (Demo Water Officer)", "officer", "Water Supply"),
    ("OFF002", "Sneha Patil (Demo Works Officer)", "officer", "Public Works"),
)


def _demo_password(login_id: str) -> str:
    override = os.getenv(f"DEMO_{login_id}_PASSWORD", "").strip()
    return override if len(override) >= 8 else secrets.token_urlsafe(12)


def _assert_safe_paths(db_path: Path, upload_dir: Path) -> None:
    if db_path.resolve().name.lower() in PROTECTED_DBS:
        raise SystemExit(f"REFUSED: target database '{db_path.name}' is protected.")
    if upload_dir.resolve().name.lower() in PROTECTED_UPLOAD_DIRS:
        raise SystemExit(f"REFUSED: target upload directory '{upload_dir.name}' is protected.")


def _make_evidence_files(
    upload_dir: Path,
    complaint_id: int,
    label: str,
    subtitle: str,
    rgb: tuple[int, int, int],
    received_at: datetime,
    show_gps: str | None = None,
) -> tuple[str, str, str]:
    """Generate a synthetic placeholder JPEG (.orig, .jpg, .public.jpg) with relative DB path."""
    from PIL import Image, ImageDraw
    import services.evidence as ev_mod

    ref_code = f"GRV-{1000 + complaint_id}"
    folder = upload_dir / ref_code
    folder.mkdir(parents=True, exist_ok=True)
    digest_seed = hashlib.sha256(f"judges-demo:{ref_code}:{label}:{rgb}".encode()).hexdigest()
    rel_prefix = f"{ref_code}/{digest_seed[:24]}"
    abs_base = upload_dir / rel_prefix

    img = Image.new("RGB", (640, 420), rgb)
    draw = ImageDraw.Draw(img)
    # Add geometric contrast bands so 64-bit dHash is genuinely informative.
    draw.rectangle([16, 16, 624, 404], outline=(255, 255, 255), width=3)
    draw.rectangle([36, 185, 210, 325], fill=(min(rgb[0] + 45, 255), min(rgb[1] + 45, 255), min(rgb[2] + 45, 255)))
    draw.ellipse([240, 190, 410, 320], outline=(255, 255, 255), width=4)
    draw.polygon([(445, 320), (520, 195), (595, 320)], outline=(240, 248, 255), width=4)

    draw.rectangle([28, 28, 210, 58], fill=(220, 53, 69))
    draw.text((40, 35), "SYNTHETIC DEMO DATA", fill=(255, 255, 255), font_size=14)
    draw.text((36, 78), f"{ref_code}  |  {label}", fill=(255, 255, 255), font_size=22)
    draw.text((36, 118), subtitle, fill=(235, 242, 252), font_size=17)
    draw.text((36, 148), "Placeholder image for HackFusion judges' live demo.", fill=(210, 224, 240), font_size=14)

    dhash, dhash_informative = ev_mod.compute_dhash(img)
    orig_bytes = io.BytesIO()
    img.save(orig_bytes, format="JPEG", quality=86)
    raw = orig_bytes.getvalue()
    sha256 = hashlib.sha256(raw).hexdigest()
    Path(f"{abs_base}.orig").write_bytes(raw)

    def _stamped(lines: list[str]) -> Image.Image:
        out = img.copy()
        d = ImageDraw.Draw(out)
        h = 24 * len(lines) + 12
        d.rectangle([0, out.height - h, out.width, out.height], fill=(0, 0, 0))
        for idx, line in enumerate(lines):
            d.text((12, out.height - h + 6 + idx * 24), line, fill=(255, 255, 255), font_size=15)
        return out

    ist = received_at + timedelta(hours=5, minutes=30)
    head = [f"Complaint ID: {ref_code}  [DEMO DATA]", f"Server Received: {ist:%d-%m-%Y  %I:%M %p} IST"]
    _stamped(head).save(f"{abs_base}.public.jpg", format="JPEG", quality=86)
    staff_lines = head + ([f"Device GPS (unverified): {show_gps}"] if show_gps else [])
    _stamped(staff_lines).save(f"{abs_base}.jpg", format="JPEG", quality=86)
    return rel_prefix, sha256, dhash if dhash_informative else ""


def seed_judges_demo(db_path: Path = DEFAULT_DB, upload_dir: Path = DEFAULT_UPLOADS, reset: bool = False) -> dict:
    _assert_safe_paths(db_path, upload_dir)
    if db_path.exists() and not reset:
        raise SystemExit(f"Target database already exists: {db_path}. Pass --reset to recreate it.")

    _env_keys = ("ENV", "DATABASE_URL", "UPLOAD_DIR", "GEMINI_API_KEY")
    _saved_env = {k: os.environ.get(k) for k in _env_keys}
    sys.path.insert(0, str(BACKEND_DIR))

    import config
    config.load_env()
    if config.is_production():
        raise SystemExit("REFUSED: seed_judges_demo.py cannot run in production mode.")

    if reset:
        if db_path.exists():
            db_path.unlink()
        if upload_dir.exists():
            shutil.rmtree(upload_dir)

    db_url = f"sqlite:///{db_path.resolve().as_posix()}"
    os.environ["DATABASE_URL"] = db_url
    os.environ["UPLOAD_DIR"] = str(upload_dir.resolve())
    os.environ["GEMINI_API_KEY"] = ""

    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    import database
    from models import (
        Audit,
        CivicPattern,
        Complaint,
        ComplaintLink,
        DepartmentTask,
        DepartmentTaskDependency,
        DepartmentTaskHistory,
        EscalationEvent,
        Evidence,
        EvidenceClaim,
        Feedback,
        FollowUpAction,
        Notification,
        PolicyVersion,
        Report,
        SlaCycle,
        StatusHistory,
        TruthAssessment,
        User,
    )
    from security import hash_password, keyed_hash
    from services import civic_memory, evidence as ev_mod, policy_conflicts, policy_service, truth_service

    # Run official Alembic migrations all the way to head (0009_evidence_dispositions).
    alembic_cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    alembic_command.upgrade(alembic_cfg, "head")

    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    orig_engine = database.engine
    orig_root = ev_mod.ROOT
    database.engine = eng
    ev_mod.ROOT = upload_dir.resolve()
    now_dt = datetime.now(timezone.utc).replace(tzinfo=None)

    try:
        Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        db = Session()
        try:
            # 1. Create the 4 demo staff accounts using existing scrypt hashing.
            users: dict[str, User] = {}
            for lid, name, role, dept in DEMO_ACCOUNTS:
                pw = _demo_password(lid)
                u = User(
                    login_id=lid,
                    name=name,
                    role=role,
                    department=dept or None,
                    password_hash=hash_password(pw),
                    active=True,
                    reset_requested=False,
                    token_version=0,
                )
                db.add(u)
                users[lid] = u
            db.flush()
            adm, ver, off1, off2 = users["ADMIN"], users["VER001"], users["OFF001"], users["OFF002"]

            # 2. Publish baseline PolicyVersion v1 with clean escalation tiers.
            p_doc = policy_conflicts.baseline_policy_document()
            for cat_cfg in (p_doc.get("categories") or {}).values():
                if isinstance(cat_cfg, dict):
                    cat_cfg["escalation_tiers"] = [
                        {"after_pct": 80, "target_role": "admin", "action": "notify_supervisor"},
                        {"after_pct": 100, "target_role": "admin", "action": "escalate_overdue"},
                    ]
            pv = PolicyVersion(
                version_number=1,
                name="DEMO DATA — LokSphere Baseline Policy v1",
                description="Published baseline policy for HackFusion judges' live demo.",
                policy_document=p_doc,
                status="published",
                effective_from=now_dt - timedelta(days=45),
                created_at=now_dt - timedelta(days=45),
                created_by="ADMIN",
                reviewed_by="ADMIN",
                reviewed_at=now_dt - timedelta(days=45),
                published_at=now_dt - timedelta(days=45),
            )
            db.add(pv)
            db.flush()

            policy_ctx = {
                "source": "versioned",
                "policy_version_id": pv.id,
                "version_number": pv.version_number,
                "name": pv.name,
                "effective_from": policy_service.to_utc_iso(pv.effective_from),
                "policy_doc": p_doc,
            }

            def _snap(cat: str, sub: str, dept: str, sla_h: int, at: datetime) -> dict:
                return policy_service.build_complaint_snapshot(
                    policy_ctx, category=cat, subcategory=sub, department=dept, sla_hours=sla_h, captured_at=at
                )

            def _trace(cat: str, sub: str, asset: str | None = None, syms: list[str] | None = None) -> list[dict]:
                return [
                    {"agent": "classify", "out": {"category": cat, "subcategory": sub, "secondary_issues": []}},
                    {"agent": "understanding", "out": {"affected_asset": asset, "symptoms": syms or []}},
                ]

            def _ev(
                c: Complaint,
                uid: int | None,
                kind: str,
                label: str,
                subtitle: str,
                rgb: tuple[int, int, int],
                rec_at: datetime,
                lat: float | None = None,
                lon: float | None = None,
                acc: float | None = None,
                flags: list[str] | None = None,
            ) -> Evidence:
                gps_str = f"{lat:.5f}, {lon:.5f}" if lat is not None and lon is not None else None
                rel_prefix, sha, dhash = _make_evidence_files(upload_dir, c.id, label, subtitle, rgb, rec_at, show_gps=gps_str)
                ev = Evidence(
                    complaint_id=c.id,
                    user_id=uid,
                    kind=kind,
                    path=rel_prefix,
                    sha256=sha,
                    dhash=dhash or None,
                    exif_meta={"dhash_informative": bool(dhash), "demo_data": True},
                    latitude=lat,
                    longitude=lon,
                    accuracy=acc,
                    location_text=gps_str or "",
                    captured_at=rec_at - timedelta(seconds=25) if uid is not None else None,
                    received_at=rec_at,
                    flags=list(flags or []),
                )
                db.add(ev)
                if uid is not None:
                    db.add(EvidenceClaim(sha256=sha, created_at=rec_at))
                return ev

            def _code(seed_label: str) -> str:
                return keyed_hash(f"JUDGES-DEMO-{seed_label}-{secrets.token_hex(6)}")

            # Track one demo code returned in summary for easy Citizen Track test if desired.
            def _mk_complaint(**kwargs) -> Complaint:
                c = Complaint(policy_version_id=pv.id, **kwargs)
                db.add(c)
                db.flush()
                return c

            # GRV-1001: Pending Verification — FULL LIVE WORKFLOW CANDIDATE
            t1 = now_dt - timedelta(hours=6)
            c1 = _mk_complaint(
                title="[DEMO DATA] Streetlights out near Central Park gate",
                description="[DEMO DATA] Three consecutive LED streetlights near Central Park main gate have been dark for two nights, making pedestrian crossing unsafe.",
                language="en", category="electricity", subcategory="streetlight", department="Electricity",
                status="Pending Verification", created_at=t1,
                phone="9000000001", tracking_code=_code("c1"),
                area="Kothrud", street="Park Avenue", landmark="Central Park Gate", ward="Ward 7",
                latitude=19.1410, longitude=77.3110, urgency="medium",
                sla_due=t1 + timedelta(hours=24), visible=False,
                ai_trace=_trace("electricity", "streetlight", "street_lamp", ["not_working"]),
                policy_snapshot=_snap("electricity", "streetlight", "Electricity", 24, t1),
            )
            _ev(c1, None, "citizen", "CITIZEN PHOTO", "Dark streetlights near Central Park Gate", (41, 64, 102), t1)
            db.add(StatusHistory(complaint_id=c1.id, previous="", new="Submitted", actor="citizen", at=t1))
            db.add(StatusHistory(complaint_id=c1.id, previous="Submitted", new="Pending Verification", actor="system", at=t1))
            db.add(Notification(user_id=ver.id, key="n_new_verification", ref=f"GRV-{1000 + c1.id}", at=t1))

            # GRV-1002: Assigned (Public Pending) — ready for OFF002 Start Work
            t2 = now_dt - timedelta(days=2)
            c2 = _mk_complaint(
                title="[DEMO DATA] Deep pothole causing traffic hazard on Baner Road",
                description="[DEMO DATA] Wide pothole near City School crossing on Baner Road is slowing morning school buses and two-wheelers.",
                language="en", category="roads", subcategory="pothole", department="Public Works",
                status="Assigned", created_at=t2,
                phone="9000000002", tracking_code=_code("c2"),
                area="Baner", street="Baner Road", landmark="City School", ward="Ward 9",
                latitude=19.1620, longitude=77.3210, urgency="high", officer_id=off2.id,
                verification_result="genuine", sla_due=t2 + timedelta(days=7), visible=True,
                public_note="DEMO DATA: Verified by inspector and assigned to Public Works.",
                ai_trace=_trace("roads", "pothole", "pothole", ["hazardous"]),
                policy_snapshot=_snap("roads", "pothole", "Public Works", 168, t2),
            )
            db.add_all([
                StatusHistory(complaint_id=c2.id, previous="Pending Verification", new="Verified", actor="VER001", at=t2 + timedelta(hours=4)),
                StatusHistory(complaint_id=c2.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=t2 + timedelta(hours=6)),
                Report(complaint_id=c2.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Site inspection confirmed 20cm deep pothole.", at=t2 + timedelta(hours=4)),
                Notification(user_id=off2.id, key="n_assigned", ref=f"GRV-{1000 + c2.id}", at=t2 + timedelta(hours=6)),
            ])

            # GRV-1003: In Progress (SLA At Risk: ~6h left)
            t3 = now_dt - timedelta(hours=42)
            c3 = _mk_complaint(
                title="[DEMO DATA] Overflowing garbage bin at Market Square",
                description="[DEMO DATA] Commercial waste bin at Market Square entrance has overflowed onto the footpath for three days.",
                language="en", category="sanitation", subcategory="garbage", department="Sanitation",
                status="In Progress", created_at=t3,
                phone="9000000003", tracking_code=_code("c3"),
                area="Market Area", street="Main Road", landmark="Market Square", ward="Ward 2",
                latitude=19.1450, longitude=77.3050, urgency="medium", officer_id=off2.id,
                verification_result="genuine", sla_due=now_dt + timedelta(hours=6), visible=True,
                public_note="DEMO DATA: Compactor truck dispatched; cleanup in progress.",
                ai_trace=_trace("sanitation", "garbage", "garbage_pile", ["overflowing", "uncollected"]),
                policy_snapshot=_snap("sanitation", "garbage", "Sanitation", 48, t3),
            )
            _ev(c3, off2.id, "before", "BEFORE CLEANUP", "Overflowing Market Square waste bin", (120, 82, 48), now_dt - timedelta(hours=10), 19.14502, 77.30502, 11.0)
            db.add_all([
                StatusHistory(complaint_id=c3.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=t3 + timedelta(hours=6)),
                StatusHistory(complaint_id=c3.id, previous="Assigned", new="In Progress", actor="OFF002", at=now_dt - timedelta(hours=12)),
                Report(complaint_id=c3.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Confirmed overflowing waste bin.", at=t3 + timedelta(hours=4)),
                Report(complaint_id=c3.id, user_id=off2.id, kind="progress", text="[DEMO DATA] Compactor truck dispatched; manual sweeping started.", at=now_dt - timedelta(hours=8)),
            ])

            # GRV-1004: Resolution Under Verification — READY FOR VER001 LIVE APPROVE/REJECT
            t4 = now_dt - timedelta(hours=34)
            c4 = _mk_complaint(
                title="[DEMO DATA] Blocked storm drain on Station Road",
                description="[DEMO DATA] Storm water drain choked with plastic and silt causing waterlogging outside Station Road platform gate.",
                language="en", category="sanitation", subcategory="drainage", department="Sanitation",
                status="Resolution Under Verification", created_at=t4,
                phone="9000000004", tracking_code=_code("c4"),
                area="Station Area", street="Station Road", landmark="Platform Gate", ward="Ward 5",
                latitude=19.1380, longitude=77.3190, urgency="high", officer_id=off2.id,
                verification_result="genuine", sla_due=now_dt + timedelta(hours=14), visible=False,
                ai_trace=_trace("sanitation", "drainage", "storm_drain", ["blocked_choked", "overflowing"]),
                policy_snapshot=_snap("sanitation", "drainage", "Sanitation", 48, t4),
            )
            _ev(c4, off2.id, "before", "BEFORE DESILTING", "Choked storm drain at Station Road", (112, 72, 48), now_dt - timedelta(hours=20), 19.13801, 77.31901, 10.0)
            _ev(c4, off2.id, "after", "AFTER DESILTING", "Cleared storm drain flow", (14, 124, 114), now_dt - timedelta(hours=4), 19.13802, 77.31902, 9.0)
            db.add_all([
                StatusHistory(complaint_id=c4.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=t4 + timedelta(hours=4)),
                StatusHistory(complaint_id=c4.id, previous="Assigned", new="In Progress", actor="OFF002", at=t4 + timedelta(hours=10)),
                StatusHistory(complaint_id=c4.id, previous="In Progress", new="Resolution Under Verification", actor="system", at=now_dt - timedelta(hours=4)),
                Report(complaint_id=c4.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Confirmed blocked storm drain.", at=t4 + timedelta(hours=2)),
                Report(complaint_id=c4.id, user_id=off2.id, kind="progress", text="[DEMO DATA] Desilted drain channel and cleared debris.", at=now_dt - timedelta(hours=4)),
                Notification(user_id=ver.id, key="n_review_resolution", ref=f"GRV-{1000 + c4.id}", at=now_dt - timedelta(hours=4)),
            ])
            db.flush()
            truth_service.record_snapshot(db, c4, trigger="submit", actor="OFF002")

            # GRV-1005: Resolution Under Verification + SLA BREACHED (-18h) + Reopened Cycle 2
            t5 = now_dt - timedelta(days=12)
            orig_sla_5 = t5 + timedelta(hours=48)
            cycle2_open_5 = now_dt - timedelta(days=3)
            cycle2_sla_5 = now_dt - timedelta(hours=18)
            c5 = _mk_complaint(
                title="[DEMO DATA] Recurring water pipe leak at Park Gate",
                description="[DEMO DATA] Water distribution pipe near Park Gate leaked again within days after initial Cycle 1 patch.",
                language="en", category="water", subcategory="leakage", department="Water Supply",
                status="Resolution Under Verification", created_at=t5,
                phone="9000000005", tracking_code=_code("c5"),
                area="Kothrud", street="Park Road", landmark="Park Gate", ward="Ward 6",
                latitude=19.1430, longitude=77.3080, urgency="high", officer_id=off1.id,
                verification_result="genuine", reopen_count=1, relation_type="reopened",
                sla_due=orig_sla_5, active_cycle_number=2, cycle_sla_due=cycle2_sla_5, visible=False,
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking", "recurring"]),
                policy_snapshot=_snap("water", "leakage", "Water Supply", 48, t5),
            )
            _ev(c5, off1.id, "before", "CYCLE 2 BEFORE", "Reopened pipe leak at Park Gate", (100, 68, 50), now_dt - timedelta(days=2), 19.14301, 77.30801, 10.0)
            _ev(c5, off1.id, "after", "CYCLE 2 AFTER", "Replaced valve joint and tested", (16, 88, 140), now_dt - timedelta(hours=5), 19.14302, 77.30802, 9.0)
            db.add_all([
                SlaCycle(complaint_id=c5.id, cycle_number=1, opened_at=t5, sla_due=orig_sla_5, closed_at=t5 + timedelta(days=3), source="initial"),
                SlaCycle(complaint_id=c5.id, cycle_number=2, opened_at=cycle2_open_5, sla_due=cycle2_sla_5, reopen_reason="[DEMO DATA] Seepage restarted after one week.", source="reopen"),
                StatusHistory(complaint_id=c5.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=t5 + timedelta(hours=3)),
                StatusHistory(complaint_id=c5.id, previous="In Progress", new="Resolved", actor="VER001", at=t5 + timedelta(days=3)),
                StatusHistory(complaint_id=c5.id, previous="Resolved", new="Reopened", actor="citizen", reason="[DEMO DATA] Seepage restarted after one week.", at=cycle2_open_5),
                StatusHistory(complaint_id=c5.id, previous="Reopened", new="In Progress", actor="OFF001", at=now_dt - timedelta(days=2)),
                StatusHistory(complaint_id=c5.id, previous="In Progress", new="Resolution Under Verification", actor="system", at=now_dt - timedelta(hours=5)),
                Report(complaint_id=c5.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Confirmed active joint leak.", at=t5 + timedelta(hours=2)),
                Report(complaint_id=c5.id, user_id=ver.id, kind="review", result="approved", text="[DEMO DATA] Cycle 1 temporary repair approved.", at=t5 + timedelta(days=3)),
                Report(complaint_id=c5.id, kind="reopen", result="reopened", text="[DEMO DATA] Seepage restarted after one week.", at=cycle2_open_5),
                Report(complaint_id=c5.id, user_id=off1.id, kind="progress", text="[DEMO DATA] Replaced flanged valve joint and pressure-tested line.", at=now_dt - timedelta(hours=5)),
                EscalationEvent(
                    complaint_id=c5.id, cycle_number=2, dedup_key=f"demo:sla_tier:{c5.id}:c2:100",
                    trigger_type="sla_tier", tier_index=1, after_pct=100,
                    target_role="admin", action="escalate_overdue", policy_version_id=pv.id,
                    previous_owner_id=off1.id, deadline_at=cycle2_sla_5,
                    case_age_hours=round((now_dt - t5).total_seconds() / 3600, 1),
                    status="open", reason="[DEMO DATA] Cycle 2 SLA deadline breached while reopened case awaited verification.",
                    missing_role=False, created_by="system", created_at=cycle2_sla_5 + timedelta(minutes=15),
                ),
            ])
            db.flush()
            truth_service.record_snapshot(db, c5, trigger="reopen", actor="citizen")
            truth_service.record_snapshot(db, c5, trigger="submit", actor="OFF001")

            # GRV-1006: Resolved & Published (with public photos) — ANCHOR for EN/MR Civic Memory
            t6 = now_dt - timedelta(days=18)
            c6 = _mk_complaint(
                title="[DEMO DATA] Drinking water pipeline leak near Gate 2",
                description="[DEMO DATA] Clean drinking water pipeline leaking continuously near Gate 2 on MG Road.",
                language="en", category="water", subcategory="leakage", department="Water Supply",
                status="Resolved", created_at=t6,
                phone="9000000006", tracking_code=_code("c6"),
                area="Shivaji Nagar", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.1500, longitude=77.3100, urgency="high", officer_id=off1.id,
                verification_result="genuine", resolved_at=t6 + timedelta(hours=36), quality=5,
                sla_due=t6 + timedelta(hours=48), visible=True, public_photos=True,
                public_note="DEMO DATA: Pipeline joint replaced and pressure tested.",
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking"]),
                policy_snapshot=_snap("water", "leakage", "Water Supply", 48, t6),
            )
            _ev(c6, off1.id, "before", "BEFORE PIPE REPAIR", "MG Road Gate 2 pipeline leak", (105, 70, 50), t6 + timedelta(hours=10), 19.15001, 77.31001, 9.0)
            _ev(c6, off1.id, "after", "AFTER PIPE REPAIR", "Sealed drinking water joint", (13, 148, 136), t6 + timedelta(hours=28), 19.15002, 77.31002, 8.0)
            _ev(c6, ver.id, "inspection", "VERIFIER CHECK", "Site dry and pressure normal", (22, 58, 102), t6 + timedelta(hours=34), 19.15001, 77.31001, 8.0)
            db.add_all([
                StatusHistory(complaint_id=c6.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=t6 + timedelta(hours=4)),
                StatusHistory(complaint_id=c6.id, previous="In Progress", new="Resolved", actor="VER001", at=t6 + timedelta(hours=36)),
                Report(complaint_id=c6.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Verified pipeline leak.", at=t6 + timedelta(hours=3)),
                Report(complaint_id=c6.id, user_id=off1.id, kind="progress", text="[DEMO DATA] Replaced main pipeline collar and tested pressure.", at=t6 + timedelta(hours=28)),
                Report(complaint_id=c6.id, user_id=ver.id, kind="review", result="approved", text="[DEMO DATA] Clean resolution confirmed on site.", at=t6 + timedelta(hours=36)),
                Feedback(complaint_id=c6.id, rating=5, comment="[DEMO DATA] Fixed promptly and no leakage afterwards."),
            ])
            db.flush()
            truth_service.record_snapshot(db, c6, trigger="review", actor="VER001")
            truth_service.record_snapshot(db, c6, trigger="feedback", actor="citizen")

            # GRV-1007: In Progress + SLA BREACHED (-10h) + Cross-language RECURRENCE of GRV-1006
            t7 = now_dt - timedelta(hours=58)
            c7 = _mk_complaint(
                title="[DEMO DATA] पुन्हा पाणी गळती - गेट 2",
                description="[DEMO DATA] एमजी रोडवर गेट 2 जवळ पुन्हा पिण्याच्या पाण्याची गळती सुरू झाली आहे.",
                language="mr", category="water", subcategory="leakage", department="Water Supply",
                status="In Progress", created_at=t7,
                phone="9000000007", tracking_code=_code("c7"),
                area="Shivaji Nagar", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.15003, longitude=77.31003, urgency="high", officer_id=off1.id,
                verification_result="genuine", recurrence_of=c6.id, relation_type="recurrence",
                sla_due=now_dt - timedelta(hours=10), visible=True,
                public_note="DEMO DATA: Recurring seepage flagged under Civic Memory; repair crew on site.",
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking", "recurring"]),
                policy_snapshot=_snap("water", "leakage", "Water Supply", 48, t7),
            )
            db.add_all([
                ComplaintLink(
                    complaint_id=c7.id, related_complaint_id=c6.id, link_type="recurrence",
                    match_score=0.91, match_reasons=["same_category", "same_subcategory", "same_landmark", "returned_after_resolution"],
                ),
                StatusHistory(complaint_id=c7.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=t7 + timedelta(hours=6)),
                StatusHistory(complaint_id=c7.id, previous="Assigned", new="In Progress", actor="OFF001", at=t7 + timedelta(hours=14)),
                Report(complaint_id=c7.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Recurring seepage confirmed at Gate 2.", at=t7 + timedelta(hours=5)),
                Report(complaint_id=c7.id, user_id=off1.id, kind="progress", text="[DEMO DATA] Excavating secondary joint to locate recurring crack.", at=now_dt - timedelta(hours=12)),
                Notification(user_id=adm.id, key="n_needs_review", ref=f"GRV-{1000 + c7.id}", at=t7),
            ])

            # GRV-1008: Resolved with CONTRADICTORY feedback + flagged evidence (`gps_mismatch`)
            t8 = now_dt - timedelta(days=10)
            c8 = _mk_complaint(
                title="[DEMO DATA] Water leak repair with disputed citizen rating",
                description="[DEMO DATA] Drinking water valve seepage near Ward 4 library road.",
                language="en", category="water", subcategory="leakage", department="Water Supply",
                status="Resolved", created_at=t8,
                phone="9000000008", tracking_code=_code("c8"),
                area="Shivaji Nagar", street="Library Road", landmark="Central Library", ward="Ward 4",
                latitude=19.1512, longitude=77.3112, urgency="medium", officer_id=off1.id,
                verification_result="genuine", resolved_at=t8 + timedelta(hours=40), quality=5,
                sla_due=t8 + timedelta(hours=48), visible=False,
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking"]),
                policy_snapshot=_snap("water", "leakage", "Water Supply", 48, t8),
            )
            _ev(c8, off1.id, "after", "FLAGGED AFTER PHOTO", "GPS offset >200m (advisory flag)", (168, 92, 32), t8 + timedelta(hours=32), 19.15600, 77.31600, 18.0, flags=["gps_mismatch"])
            db.add_all([
                StatusHistory(complaint_id=c8.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=t8 + timedelta(hours=4)),
                StatusHistory(complaint_id=c8.id, previous="In Progress", new="Resolved", actor="VER001", at=t8 + timedelta(hours=40)),
                Report(complaint_id=c8.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Confirmed valve seepage.", at=t8 + timedelta(hours=3)),
                Report(complaint_id=c8.id, user_id=off1.id, kind="progress", text="[DEMO DATA] Sealed leaking valve flange.", at=t8 + timedelta(hours=32)),
                Report(complaint_id=c8.id, user_id=ver.id, kind="review", result="approved", text="[DEMO DATA] Approved based on submitted report.", at=t8 + timedelta(hours=40)),
                Feedback(complaint_id=c8.id, rating=1, comment="[DEMO DATA] Contradictory feedback: seepage is still active."),
            ])
            db.flush()
            truth_service.record_snapshot(db, c8, trigger="review", actor="VER001")
            truth_service.record_snapshot(db, c8, trigger="feedback", actor="citizen")

            # GRV-1009: Unreviewed SENSITIVE complaint (blocked everywhere until Admin reviews)
            t9 = now_dt - timedelta(hours=18)
            c9 = _mk_complaint(
                title="[DEMO DATA] Alleged bribe demand at municipal counter",
                description="[DEMO DATA] Synthetic whistleblower test case: alleged informal fee demanded at Counter 3.",
                language="en", category="other", subcategory="general", department="General Administration",
                status="Pending Verification", created_at=t9,
                phone="9000000009", tracking_code=_code("c9"),
                area="Ward 1", street="Civic Center Rd", landmark="Counter 3", ward="Ward 1",
                urgency="high", sensitive=True, human_reviewed=False, visible=False,
                sla_due=t9 + timedelta(hours=120),
                policy_snapshot=_snap("other", "general", "General Administration", 120, t9),
            )
            db.add(Notification(user_id=adm.id, key="n_needs_review", ref=f"GRV-{1000 + c9.id}", at=t9))

            # GRV-1010: Resolved & Published (with public photos) — Public Works showcase
            t10 = now_dt - timedelta(days=9)
            c10 = _mk_complaint(
                title="[DEMO DATA] Severe pothole resurfacing near City School",
                description="[DEMO DATA] Damaged asphalt patch near City School bus bay repaired and resurfaced with hot-mix concrete.",
                language="en", category="roads", subcategory="pothole", department="Public Works",
                status="Resolved", created_at=t10,
                phone="9000000010", tracking_code=_code("c10"),
                area="Baner", street="School Lane", landmark="City School", ward="Ward 9",
                latitude=19.1615, longitude=77.3205, urgency="medium", officer_id=off2.id,
                verification_result="genuine", resolved_at=t10 + timedelta(days=4), quality=4,
                sla_due=t10 + timedelta(days=7), visible=True, public_photos=True,
                public_note="DEMO DATA: Pothole filled and compacted with asphalt mix.",
                ai_trace=_trace("roads", "pothole", "pothole", ["damaged_surface"]),
                policy_snapshot=_snap("roads", "pothole", "Public Works", 168, t10),
            )
            _ev(c10, off2.id, "before", "BEFORE PATCHING", "Damaged asphalt near City School", (98, 72, 62), t10 + timedelta(days=2), 19.16152, 77.32052, 10.0)
            _ev(c10, off2.id, "after", "AFTER PATCHING", "Compacted asphalt resurfacing", (28, 118, 86), t10 + timedelta(days=3, hours=12), 19.16151, 77.32051, 8.0)
            db.add_all([
                StatusHistory(complaint_id=c10.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=t10 + timedelta(hours=8)),
                StatusHistory(complaint_id=c10.id, previous="In Progress", new="Resolved", actor="VER001", at=t10 + timedelta(days=4)),
                Report(complaint_id=c10.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Confirmed damaged school bus bay.", at=t10 + timedelta(hours=6)),
                Report(complaint_id=c10.id, user_id=off2.id, kind="progress", text="[DEMO DATA] Applied hot-mix patch and roller-compacted surface.", at=t10 + timedelta(days=3, hours=12)),
                Report(complaint_id=c10.id, user_id=ver.id, kind="review", result="approved", text="[DEMO DATA] Smooth surface verified.", at=t10 + timedelta(days=4)),
                Feedback(complaint_id=c10.id, rating=4, comment="[DEMO DATA] Good resurfacing work before morning buses."),
            ])
            db.flush()
            truth_service.record_snapshot(db, c10, trigger="review", actor="VER001")
            truth_service.record_snapshot(db, c10, trigger="feedback", actor="citizen")

            # GRV-1011: Pending Verification + ACTIVE DUPLICATE of GRV-1002
            t11 = now_dt - timedelta(hours=14)
            c11 = _mk_complaint(
                title="[DEMO DATA] Large pothole hazard outside City School",
                description="[DEMO DATA] Second citizen report describing the same deep pothole near City School on Baner Road.",
                language="en", category="roads", subcategory="pothole", department="Public Works",
                status="Pending Verification", created_at=t11,
                phone="9000000011", tracking_code=_code("c11"),
                area="Baner", street="Baner Road", landmark="City School", ward="Ward 9",
                latitude=19.16205, longitude=77.32105, urgency="high",
                duplicate_of=c2.id, relation_type="duplicate",
                sla_due=t11 + timedelta(days=7), visible=False,
                ai_trace=_trace("roads", "pothole", "pothole", ["hazardous"]),
                policy_snapshot=_snap("roads", "pothole", "Public Works", 168, t11),
            )
            db.add_all([
                ComplaintLink(
                    complaint_id=c11.id, related_complaint_id=c2.id, link_type="duplicate",
                    match_score=0.86, match_reasons=["same_category", "same_subcategory", "same_landmark", "nearby_gps"],
                ),
                StatusHistory(complaint_id=c11.id, previous="", new="Pending Verification", actor="system", at=t11),
                Notification(user_id=adm.id, key="n_needs_review", ref=f"GRV-{1000 + c11.id}", at=t11),
                Notification(user_id=ver.id, key="n_new_verification", ref=f"GRV-{1000 + c11.id}", at=t11),
            ])

            # GRV-1012: In Progress + SLA BREACHED (-28h) + MULTI-DEPT COORDINATION + ESCALATION
            t12 = now_dt - timedelta(hours=76)
            sla12 = now_dt - timedelta(hours=28)
            c12 = _mk_complaint(
                title="[DEMO DATA] Broken manhole cover near Bus Depot",
                description="[DEMO DATA] Cracked concrete manhole frame exposing open drain near Central Bus Depot requires joint Sanitation and Public Works repair.",
                language="en", category="sanitation", subcategory="drainage", department="Sanitation",
                status="In Progress", created_at=t12,
                phone="9000000012", tracking_code=_code("c12"),
                area="Station Area", street="Depot Road", landmark="Central Bus Depot", ward="Ward 5",
                latitude=19.1392, longitude=77.3175, urgency="high", officer_id=off2.id,
                verification_result="genuine", sla_due=sla12, visible=True,
                public_note="DEMO DATA: Joint repair coordinated between Sanitation and Public Works.",
                ai_trace=_trace("sanitation", "drainage", "manhole", ["broken", "hazard"]),
                policy_snapshot=_snap("sanitation", "drainage", "Sanitation", 48, t12),
            )
            task_san = DepartmentTask(
                complaint_id=c12.id, department="Sanitation", role="lead", status="in_progress",
                assigned_officer_id=off2.id, notes="[DEMO DATA] Clear silt around damaged collar before slab installation.",
                sla_due=now_dt - timedelta(hours=12), created_at=t12 + timedelta(hours=4),
                started_at=t12 + timedelta(hours=12), created_by="ADMIN",
            )
            task_pwd = DepartmentTask(
                complaint_id=c12.id, department="Public Works", role="supporting", status="pending",
                assigned_officer_id=off2.id, notes="[DEMO DATA] Install reinforced concrete manhole cover once desilting finishes.",
                sla_due=now_dt + timedelta(hours=12), created_at=t12 + timedelta(hours=4), created_by="ADMIN",
            )
            db.add_all([task_san, task_pwd])
            db.flush()
            db.add_all([
                DepartmentTaskDependency(task_id=task_pwd.id, depends_on_task_id=task_san.id, created_at=t12 + timedelta(hours=4), created_by="ADMIN"),
                DepartmentTaskHistory(task_id=task_san.id, complaint_id=c12.id, action="created", new_status="in_progress", new_officer_id=off2.id, actor="ADMIN", reason="[DEMO DATA] Lead task assigned.", at=t12 + timedelta(hours=4)),
                DepartmentTaskHistory(task_id=task_pwd.id, complaint_id=c12.id, action="created", new_status="pending", new_officer_id=off2.id, actor="ADMIN", reason="[DEMO DATA] Waiting for Sanitation clearing.", at=t12 + timedelta(hours=4)),
                StatusHistory(complaint_id=c12.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=t12 + timedelta(hours=4)),
                StatusHistory(complaint_id=c12.id, previous="Assigned", new="In Progress", actor="OFF002", at=t12 + timedelta(hours=12)),
                Report(complaint_id=c12.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Open manhole hazard verified; barricaded temporarily.", at=t12 + timedelta(hours=3)),
                EscalationEvent(
                    complaint_id=c12.id, cycle_number=1, dedup_key=f"demo:sla_tier:{c12.id}:c1:100",
                    trigger_type="sla_tier", tier_index=1, after_pct=100,
                    target_role="admin", action="escalate_overdue", policy_version_id=pv.id,
                    previous_owner_id=off2.id, deadline_at=sla12,
                    case_age_hours=round((now_dt - t12).total_seconds() / 3600, 1),
                    status="intervention_required", reason="[DEMO DATA] Multi-department manhole repair exceeded 48h SLA.",
                    missing_role=False, created_by="system", created_at=sla12 + timedelta(minutes=10),
                ),
            ])

            # GRV-1013: Verified + SLA BREACHED (-6h) — READY FOR ADMIN LIVE ASSIGNMENT
            t13 = now_dt - timedelta(hours=54)
            c13 = _mk_complaint(
                title="[DEMO DATA] Discolored drinking water supply in Ward 4",
                description="[DEMO DATA] Residents report muddy tap water during morning supply hours along Gandhi Road.",
                language="en", category="water", subcategory="contaminated", department="Water Supply",
                status="Verified", created_at=t13,
                phone="9000000013", tracking_code=_code("c13"),
                area="Shivaji Nagar", street="Gandhi Road", landmark="Ward 4 Tank", ward="Ward 4",
                latitude=19.1490, longitude=77.3125, urgency="high",
                verification_result="genuine", sla_due=now_dt - timedelta(hours=6), visible=False,
                ai_trace=_trace("water", "contaminated", "tap_water", ["dirty_muddy"]),
                policy_snapshot=_snap("water", "contaminated", "Water Supply", 48, t13),
            )
            db.add_all([
                StatusHistory(complaint_id=c13.id, previous="Pending Verification", new="Verified", actor="VER001", at=t13 + timedelta(hours=6)),
                Report(complaint_id=c13.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Collected sample; turbidity confirmed.", at=t13 + timedelta(hours=6)),
                Notification(user_id=adm.id, key="n_assign", ref=f"GRV-{1000 + c13.id}", at=t13 + timedelta(hours=6)),
            ])

            # GRV-1014: Resolved & Published (with public photos) + FOLLOW-UP ACTION
            t14 = now_dt - timedelta(days=5)
            c14 = _mk_complaint(
                title="[DEMO DATA] Low water pressure complaints in Shivaji Nagar",
                description="[DEMO DATA] Restored water pressure to Ward 4 east lane by clearing airlock and adjusting sluice valve.",
                language="en", category="water", subcategory="no_supply", department="Water Supply",
                status="Resolved", created_at=t14,
                phone="9000000014", tracking_code=_code("c14"),
                area="Shivaji Nagar", street="East Lane", landmark="Community Hall", ward="Ward 4",
                latitude=19.1520, longitude=77.3095, urgency="medium", officer_id=off1.id,
                verification_result="genuine", resolved_at=t14 + timedelta(hours=30), quality=4,
                sla_due=t14 + timedelta(hours=48), visible=True, public_photos=True,
                public_note="DEMO DATA: Sluice valve calibrated and morning water pressure restored.",
                ai_trace=_trace("water", "no_supply", "sluice_valve", ["low_pressure"]),
                policy_snapshot=_snap("water", "no_supply", "Water Supply", 48, t14),
            )
            _ev(c14, off1.id, "before", "BEFORE ADJUSTMENT", "Low pressure at Ward 4 East Lane", (86, 78, 120), t14 + timedelta(hours=8), 19.15201, 77.30951, 10.0)
            _ev(c14, off1.id, "after", "AFTER ADJUSTMENT", "Normal pressure restored", (18, 134, 152), t14 + timedelta(hours=24), 19.15202, 77.30952, 8.0)
            db.add_all([
                StatusHistory(complaint_id=c14.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=t14 + timedelta(hours=4)),
                StatusHistory(complaint_id=c14.id, previous="In Progress", new="Resolved", actor="VER001", at=t14 + timedelta(hours=30)),
                Report(complaint_id=c14.id, user_id=ver.id, kind="inspection", result="genuine", text="[DEMO DATA] Verified low pressure during supply window.", at=t14 + timedelta(hours=3)),
                Report(complaint_id=c14.id, user_id=off1.id, kind="progress", text="[DEMO DATA] Bled airlock and adjusted distribution sluice valve.", at=t14 + timedelta(hours=24)),
                Report(complaint_id=c14.id, user_id=ver.id, kind="review", result="approved", text="[DEMO DATA] Pressure verified normal.", at=t14 + timedelta(hours=30)),
                Feedback(complaint_id=c14.id, rating=4, comment="[DEMO DATA] Water flow is much better now."),
                FollowUpAction(
                    complaint_id=c14.id, dedup_key=f"demo:followup:{c14.id}:post_resolution",
                    trigger_type="post_resolution_check", audience="citizen", language="en",
                    message_text="[DEMO DATA] Your water pressure complaint (GRV-1014) was marked resolved. Please confirm supply remains stable.",
                    reason_key="post_resolution_check", status="approved", delivery_status="pending_channel",
                    created_by="system", reviewed_by="ADMIN",
                    created_at=t14 + timedelta(days=2), approved_at=t14 + timedelta(days=2, hours=2),
                ),
            ])
            db.flush()
            truth_service.record_snapshot(db, c14, trigger="review", actor="VER001")
            truth_service.record_snapshot(db, c14, trigger="feedback", actor="citizen")

            # Refresh Civic Memory patterns across the seeded dataset.
            patterns_count = civic_memory.refresh_patterns(db)

            # Record clean audit trail entry (zero credentials or PII).
            db.add(Audit(
                actor="system",
                action="demo_seeded",
                target="demo_judges.db",
                detail={"dataset": "HackFusion Judges Live Demo", "complaints": 14, "patterns": patterns_count, "demo_data": True},
            ))
            db.commit()

            return {
                "db_path": str(db_path.resolve()),
                "upload_dir": str(upload_dir.resolve()),
                "users": db.query(User).count(),
                "complaints": db.query(Complaint).count(),
                "evidence": db.query(Evidence).count(),
                "patterns": db.query(CivicPattern).count(),
                "links": db.query(ComplaintLink).count(),
                "truth_snapshots": db.query(TruthAssessment).count(),
                "dept_tasks": db.query(DepartmentTask).count(),
                "escalations": db.query(EscalationEvent).count(),
                "followups": db.query(FollowUpAction).count(),
                "policies": db.query(PolicyVersion).count(),
                "sla_cycles": db.query(SlaCycle).count(),
            }
        finally:
            db.close()
    finally:
        database.engine = orig_engine
        ev_mod.ROOT = orig_root
        eng.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create isolated HackFusion judges' live demo database.")
    parser.add_argument("--create", action="store_true", help="Explicit acknowledgement to create demo_judges.db.")
    parser.add_argument("--reset", action="store_true", help="Delete and recreate demo_judges.db and demo_uploads_judges.")
    args = parser.parse_args()
    if not args.create:
        parser.print_help()
        raise SystemExit("Refused: pass --create explicitly.")
    stats = seed_judges_demo(DEFAULT_DB, DEFAULT_UPLOADS, reset=args.reset)
    print(f"Created isolated judges demo DB: {stats['db_path']}")
    print(f"Uploads directory: {stats['upload_dir']}")
    print("Counts:", ", ".join(f"{k}={v}" for k, v in stats.items() if k not in ("db_path", "upload_dir")))


if __name__ == "__main__":
    main()
