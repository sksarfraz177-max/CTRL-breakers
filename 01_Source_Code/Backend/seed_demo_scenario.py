"""Safe, deterministic synthetic demo scenario seeder for HackFusion 4.0.

Usage (PowerShell):
    $env:ENV="development"
    python seed_demo_scenario.py --demo --reset

Safety guarantees:
- NEVER connects to, creates, or modifies backend/hackfusion.db or backend/uploads/.
- Requires explicit --demo flag (and --reset to overwrite an existing demo.db).
- Refuses to run when config.is_production() is True.
- Uses ONLY synthetic citizen data, synthetic passwords, and generated placeholder images.
"""
import argparse
import hashlib
import io
import os
import secrets
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
REAL_DB_PATH = (BACKEND_DIR / "hackfusion.db").resolve()
REAL_UPLOAD_DIR = (BACKEND_DIR / "uploads").resolve()
DEFAULT_DEMO_DB = (BACKEND_DIR / "demo.db").resolve()
DEFAULT_DEMO_UPLOADS = (BACKEND_DIR / "demo_uploads").resolve()

# Fixed deterministic anchor timestamp for repeatable demo runs.
_BASE_DT = datetime(2026, 12, 10, 10, 0, 0)

DEMO_ACCOUNTS = (
    ("ADMIN", "Priya Kulkarni (Demo Admin)", "admin", ""),
    ("VER001", "Rohan Deshmukh (Demo Verifier)", "verifier", ""),
    ("OFF001", "Amit Joshi (Demo Water Officer)", "officer", "Water Supply"),
    ("OFF002", "Sneha Patil (Demo Works Officer)", "officer", "Public Works"),
)


def _demo_password(login_id: str) -> str:
    """Read optional DEMO_<ID>_PASSWORD env var or generate a random local-only password."""
    override = os.getenv(f"DEMO_{login_id}_PASSWORD", "").strip()
    return override if len(override) >= 8 else secrets.token_urlsafe(12)


def _assert_safe_paths(db_path: Path, upload_dir: Path) -> None:
    resolved_db = db_path.resolve()
    resolved_up = upload_dir.resolve()
    if resolved_db == REAL_DB_PATH or resolved_db.name.lower() == "hackfusion.db":
        raise SystemExit("REFUSED: target database path points to the real hackfusion.db.")
    if resolved_up == REAL_UPLOAD_DIR or resolved_up.name.lower() == "uploads":
        raise SystemExit("REFUSED: target upload directory points to the real uploads/ directory.")


def _make_synthetic_evidence(upload_dir: Path, complaint_id: int, label: str, rgb: tuple[int, int, int], received_at: datetime, show_gps: str | None = None):
    """Generate a synthetic placeholder JPEG (.orig, .jpg, .public.jpg) with no real photo."""
    from PIL import Image, ImageDraw

    ref_code = f"GRV-{1000 + complaint_id}"
    folder = upload_dir / ref_code
    folder.mkdir(parents=True, exist_ok=True)
    digest_seed = hashlib.sha256(f"{ref_code}:{label}:{rgb}".encode()).hexdigest()
    base = folder / digest_seed[:24]

    img = Image.new("RGB", (640, 420), rgb)
    draw = ImageDraw.Draw(img)
    draw.rectangle([16, 16, 624, 404], outline=(255, 255, 255), width=3)
    draw.text((36, 40), "LOKSPHERE SYNTHETIC DEMO EVIDENCE", fill=(255, 255, 255), font_size=22)
    draw.text((36, 90), f"{ref_code}  |  {label}", fill=(255, 255, 255), font_size=20)
    draw.text((36, 140), "Not a real photograph. Synthetic placeholder only.", fill=(230, 238, 248), font_size=16)

    orig_bytes = io.BytesIO()
    img.save(orig_bytes, format="JPEG", quality=85)
    raw = orig_bytes.getvalue()
    sha256 = hashlib.sha256(raw).hexdigest()

    Path(f"{base}.orig").write_bytes(raw)

    def _stamped(lines: list[str]) -> Image.Image:
        out = img.copy()
        d = ImageDraw.Draw(out)
        h = 24 * len(lines) + 12
        d.rectangle([0, out.height - h, out.width, out.height], fill=(0, 0, 0))
        for idx, line in enumerate(lines):
            d.text((10, out.height - h + 6 + idx * 24), line, fill=(255, 255, 255), font_size=16)
        return out

    ist = received_at + timedelta(hours=5, minutes=30)
    head = [f"Complaint ID: {ref_code}", f"Server Received: {ist:%d-%m-%Y   %I:%M %p} IST"]
    _stamped(head).save(f"{base}.public.jpg", format="JPEG", quality=85)
    staff_lines = head + ([f"Device GPS (unverified): {show_gps}"] if show_gps else [])
    _stamped(staff_lines).save(f"{base}.jpg", format="JPEG", quality=85)
    return str(base), sha256


def seed_demo(db_path: Path = DEFAULT_DEMO_DB, upload_dir: Path = DEFAULT_DEMO_UPLOADS, reset: bool = False) -> dict:
    _assert_safe_paths(db_path, upload_dir)
    if db_path.exists() and not reset:
        raise SystemExit(f"Demo database already exists at {db_path}. Re-run with --demo --reset to recreate it.")

    # Force isolated env vars before importing database/config modules, restoring them on exit.
    _env_keys = ("ENV", "DATABASE_URL", "UPLOAD_DIR", "GEMINI_API_KEY", "SECRET_KEY")
    _saved_env = {k: os.environ.get(k) for k in _env_keys}
    os.environ.setdefault("ENV", "development")
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.resolve().as_posix()}"
    os.environ["UPLOAD_DIR"] = str(upload_dir.resolve())
    os.environ["GEMINI_API_KEY"] = ""
    os.environ.setdefault("SECRET_KEY", "demo-local-only-secret-key-not-for-production-2026")

    def _restore_env() -> None:
        for k, v in _saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    sys.path.insert(0, str(BACKEND_DIR))
    import config

    try:
        config.load_env()
        if config.is_production():
            raise SystemExit("REFUSED: seed_demo_scenario.py cannot run in production mode.")
    except BaseException:
        _restore_env()
        raise

    if reset:
        if db_path.exists():
            db_path.unlink()
        if upload_dir.exists():
            shutil.rmtree(upload_dir)

    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    import database
    from models import (
        Audit,
        CivicPattern,
        Complaint,
        ComplaintLink,
        Evidence,
        EvidenceClaim,
        Feedback,
        Notification,
        Report,
        StatusHistory,
        TruthAssessment,
        User,
    )
    from security import hash_password, keyed_hash
    from services import civic_memory, truth_service

    eng = create_engine(f"sqlite:///{db_path.resolve().as_posix()}", connect_args={"check_same_thread": False})
    event.listen(eng, "connect", database._enable_sqlite_foreign_keys)
    orig_engine = database.engine
    database.engine = eng
    try:
        database.init_db()
        Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        db = Session()
        try:
            users: dict[str, User] = {}
            generated_credentials: list[tuple[str, str, str, str]] = []
            for lid, name, role, dept in DEMO_ACCOUNTS:
                pw = _demo_password(lid)
                u = User(login_id=lid, name=name, role=role, department=dept or None, password_hash=hash_password(pw), active=True)
                db.add(u)
                users[lid] = u
                generated_credentials.append((lid, role, dept, pw))
            db.flush()

            adm, ver, off1, off2 = users["ADMIN"], users["VER001"], users["OFF001"], users["OFF002"]

            def _add_ev(c: Complaint, uid: int | None, kind: str, label: str, rgb: tuple[int, int, int], rec_at: datetime, lat=None, lon=None, acc=None, flags=None):
                gps_str = f"{lat:.5f}, {lon:.5f}" if lat is not None and lon is not None else None
                path_prefix, sha = _make_synthetic_evidence(upload_dir, c.id, label, rgb, rec_at, show_gps=gps_str)
                ev = Evidence(
                    complaint_id=c.id,
                    user_id=uid,
                    kind=kind,
                    path=path_prefix,
                    sha256=sha,
                    latitude=lat,
                    longitude=lon,
                    accuracy=acc,
                    location_text=gps_str or "",
                    captured_at=rec_at - timedelta(seconds=20) if uid is not None else None,
                    received_at=rec_at,
                    flags=list(flags or []),
                )
                db.add(ev)
                if uid is not None:
                    db.add(EvidenceClaim(sha256=sha, created_at=rec_at))
                return ev

            def _trace(cat: str, sub: str, asset: str | None = None, syms: list[str] | None = None):
                return [
                    {"agent": "classify", "out": {"category": cat, "subcategory": sub, "secondary_issues": []}},
                    {"agent": "understanding", "out": {"affected_asset": asset, "symptoms": syms or []}},
                ]

            def _code(seed_label: str) -> str:
                return keyed_hash(f"DEMO-{seed_label}-{secrets.token_hex(4)}")

            # 1. Normal pending complaint (GRV-1001)
            c1 = Complaint(
                title="Streetlights dark near Central Park",
                description="Three consecutive streetlights are not working near Central Park gate.",
                language="en", category="electricity", subcategory="streetlight", department="Electricity",
                status="Pending Verification", created_at=_BASE_DT - timedelta(days=1),
                phone="9000000001", tracking_code=_code("c1"),
                area="Kothrud", street="Park Avenue", landmark="Central Park", ward="Ward 7",
                latitude=19.1410, longitude=77.3110, urgency="medium",
                sla_due=_BASE_DT + timedelta(hours=24), visible=False,
                ai_trace=_trace("electricity", "streetlight", "street_lamp", ["not_working"]),
            )
            db.add(c1); db.flush()
            _add_ev(c1, None, "citizen", "CITIZEN PHOTO", (45, 70, 110), _BASE_DT - timedelta(days=1))
            db.add(StatusHistory(complaint_id=c1.id, previous="", new="Pending Verification", actor="citizen", at=_BASE_DT - timedelta(days=1)))
            db.add(Notification(user_id=ver.id, key="n_new_verification", ref=f"GRV-{1000 + c1.id}"))

            # 2. Assigned officer complaint (GRV-1002)
            c2 = Complaint(
                title="Large pothole on Baner Road",
                description="Deep pothole on Baner Road near City School causing traffic slowdown.",
                language="en", category="roads", subcategory="pothole", department="Public Works",
                status="Assigned", created_at=_BASE_DT - timedelta(days=4),
                phone="9000000002", tracking_code=_code("c2"),
                area="Baner", street="Baner Road", landmark="City School", ward="Ward 9",
                latitude=19.1620, longitude=77.3210, urgency="medium", officer_id=off2.id,
                verification_result="genuine", sla_due=_BASE_DT + timedelta(days=3), visible=False,
                ai_trace=_trace("roads", "pothole", "pothole", []),
            )
            db.add(c2); db.flush()
            db.add_all([
                StatusHistory(complaint_id=c2.id, previous="Pending Verification", new="Verified", actor="VER001", at=_BASE_DT - timedelta(days=3)),
                StatusHistory(complaint_id=c2.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=_BASE_DT - timedelta(days=2)),
                Report(complaint_id=c2.id, user_id=ver.id, kind="inspection", result="genuine", text="Verified pothole on site.", at=_BASE_DT - timedelta(days=3)),
                Notification(user_id=off2.id, key="n_assigned", ref=f"GRV-{1000 + c2.id}"),
            ])

            # 3. Complaint with progress & evidence (GRV-1003)
            c3 = Complaint(
                title="Overflowing garbage bin near Market",
                description="Garbage pile not collected near Market Square dustbin for three days.",
                language="en", category="sanitation", subcategory="garbage", department="Sanitation",
                status="In Progress", created_at=_BASE_DT - timedelta(days=3),
                phone="9000000003", tracking_code=_code("c3"),
                area="Market Area", street="Main Road", landmark="Market Square", ward="Ward 2",
                latitude=19.1450, longitude=77.3050, urgency="medium", officer_id=off2.id,
                verification_result="genuine", sla_due=_BASE_DT + timedelta(hours=18), visible=False,
                ai_trace=_trace("sanitation", "garbage", "garbage_pile", ["uncollected"]),
            )
            db.add(c3); db.flush()
            _add_ev(c3, off2.id, "before", "BEFORE CLEANUP", (120, 82, 48), _BASE_DT - timedelta(days=1), 19.14502, 77.30502, 12.0)
            db.add_all([
                StatusHistory(complaint_id=c3.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=_BASE_DT - timedelta(days=2)),
                StatusHistory(complaint_id=c3.id, previous="Assigned", new="In Progress", actor="OFF002", at=_BASE_DT - timedelta(days=1)),
                Report(complaint_id=c3.id, user_id=ver.id, kind="inspection", result="genuine", text="Confirmed overflowing bin.", at=_BASE_DT - timedelta(days=2)),
                Report(complaint_id=c3.id, user_id=off2.id, kind="progress", text="Garbage truck dispatched to clear the waste pile.", at=_BASE_DT - timedelta(hours=12)),
            ])

            # 4. Resolution awaiting independent verification (GRV-1004)
            c4 = Complaint(
                title="Drainage blockage on Station Road",
                description="Storm drain choked with silt causing water overflow on Station Road.",
                language="en", category="sanitation", subcategory="drainage", department="Sanitation",
                status="Resolution Under Verification", created_at=_BASE_DT - timedelta(days=5),
                phone="9000000004", tracking_code=_code("c4"),
                area="Station Area", street="Station Road", landmark="Platform Gate", ward="Ward 5",
                latitude=19.1380, longitude=77.3190, urgency="high", officer_id=off2.id,
                verification_result="genuine", sla_due=_BASE_DT + timedelta(hours=10), visible=False,
                ai_trace=_trace("sanitation", "drainage", "storm_drain", ["blocked_choked", "overflowing"]),
            )
            db.add(c4); db.flush()
            _add_ev(c4, off2.id, "before", "BEFORE DESILTING", (110, 74, 52), _BASE_DT - timedelta(days=3), 19.13801, 77.31901, 10.0)
            _add_ev(c4, off2.id, "after", "AFTER DESILTING", (13, 120, 110), _BASE_DT - timedelta(days=1), 19.13802, 77.31902, 10.0)
            db.add_all([
                StatusHistory(complaint_id=c4.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF002", at=_BASE_DT - timedelta(days=4)),
                StatusHistory(complaint_id=c4.id, previous="Assigned", new="In Progress", actor="OFF002", at=_BASE_DT - timedelta(days=3)),
                StatusHistory(complaint_id=c4.id, previous="In Progress", new="Resolution Under Verification", actor="system", at=_BASE_DT - timedelta(days=1)),
                Report(complaint_id=c4.id, user_id=ver.id, kind="inspection", result="genuine", text="Confirmed blocked drain.", at=_BASE_DT - timedelta(days=4)),
                Report(complaint_id=c4.id, user_id=off2.id, kind="progress", text="Completed drainage desilting and cleared blockage.", at=_BASE_DT - timedelta(days=1)),
                Notification(user_id=ver.id, key="n_review_resolution", ref=f"GRV-{1000 + c4.id}"),
            ])
            db.flush()
            truth_service.record_snapshot(db, c4, trigger="submit", actor="OFF002")

            # 5. Previously reopened complaint — Cycle 2 (GRV-1005)
            c5 = Complaint(
                title="Recurring water pipe leak at Park Gate",
                description="Water pipe near Park Gate started leaking again after earlier patch.",
                language="en", category="water", subcategory="leakage", department="Water Supply",
                status="Resolution Under Verification", created_at=_BASE_DT - timedelta(days=20),
                phone="9000000005", tracking_code=_code("c5"),
                area="Kothrud", street="Park Road", landmark="Park Gate", ward="Ward 6",
                latitude=19.1430, longitude=77.3080, urgency="medium", officer_id=off1.id,
                verification_result="genuine", reopen_count=1, relation_type="reopened",
                sla_due=_BASE_DT + timedelta(hours=18), visible=False,
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking"]),
            )
            db.add(c5); db.flush()
            db.add_all([
                StatusHistory(complaint_id=c5.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=_BASE_DT - timedelta(days=19)),
                StatusHistory(complaint_id=c5.id, previous="In Progress", new="Resolved", actor="VER001", at=_BASE_DT - timedelta(days=15)),
                Report(complaint_id=c5.id, user_id=ver.id, kind="inspection", result="genuine", text="Confirmed leak at Park Gate.", at=_BASE_DT - timedelta(days=19)),
                Report(complaint_id=c5.id, user_id=ver.id, kind="review", result="approved", text="Cycle 1 patch approved.", at=_BASE_DT - timedelta(days=15)),
                StatusHistory(complaint_id=c5.id, previous="Resolved", new="Reopened", actor="citizen", reason="Pipe leaked again next week.", at=_BASE_DT - timedelta(days=10)),
                Report(complaint_id=c5.id, kind="reopen", result="reopened", text="Pipe leaked again next week.", at=_BASE_DT - timedelta(days=10)),
                StatusHistory(complaint_id=c5.id, previous="Reopened", new="Assigned", actor="ADMIN", reason="OFF001", at=_BASE_DT - timedelta(days=4)),
                StatusHistory(complaint_id=c5.id, previous="Assigned", new="In Progress", actor="OFF001", at=_BASE_DT - timedelta(days=3)),
                StatusHistory(complaint_id=c5.id, previous="In Progress", new="Resolution Under Verification", actor="system", at=_BASE_DT - timedelta(days=1)),
                Report(complaint_id=c5.id, user_id=off1.id, kind="progress", text="Replaced water pipe valve joint and pressure tested.", at=_BASE_DT - timedelta(days=1)),
            ])
            _add_ev(c5, off1.id, "before", "CYCLE 2 BEFORE", (100, 68, 50), _BASE_DT - timedelta(days=3), 19.14301, 77.30801, 10.0)
            _add_ev(c5, off1.id, "after", "CYCLE 2 AFTER", (15, 76, 129), _BASE_DT - timedelta(days=1), 19.14302, 77.30802, 10.0)
            db.flush()
            truth_service.record_snapshot(db, c5, trigger="reopen", actor="citizen")
            truth_service.record_snapshot(db, c5, trigger="submit", actor="OFF001")

            # 6. Contradictory citizen feedback (GRV-1006)
            c6 = Complaint(
                title="Water leak with disputed resolution",
                description="Drinking water pipe leaking near Gate 2 on MG Road.",
                language="en", category="water", subcategory="leakage", department="Water Supply",
                status="Resolved", created_at=_BASE_DT - timedelta(days=14),
                phone="9000000006", tracking_code=_code("c6"),
                area="Shivaji Nagar", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.1500, longitude=77.3100, urgency="medium", officer_id=off1.id,
                verification_result="genuine", resolved_at=_BASE_DT - timedelta(days=6), quality=5,
                sla_due=_BASE_DT - timedelta(days=12), visible=False,
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking"]),
            )
            db.add(c6); db.flush()
            _add_ev(c6, off1.id, "after", "FLAGGED AFTER PHOTO", (165, 92, 32), _BASE_DT - timedelta(days=7), 19.15450, 77.31450, 15.0, flags=["gps_mismatch"])
            db.add_all([
                StatusHistory(complaint_id=c6.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=_BASE_DT - timedelta(days=13)),
                StatusHistory(complaint_id=c6.id, previous="In Progress", new="Resolved", actor="VER001", at=_BASE_DT - timedelta(days=6)),
                Report(complaint_id=c6.id, user_id=ver.id, kind="inspection", result="genuine", text="Confirmed leak at Gate 2.", at=_BASE_DT - timedelta(days=13)),
                Report(complaint_id=c6.id, user_id=off1.id, kind="progress", text="Sealed water pipe joint.", at=_BASE_DT - timedelta(days=7)),
                Report(complaint_id=c6.id, user_id=ver.id, kind="review", result="approved", text="Approved repair.", at=_BASE_DT - timedelta(days=6)),
                Feedback(complaint_id=c6.id, rating=1, comment="Synthetic feedback: leak still active."),
            ])
            db.flush()
            truth_service.record_snapshot(db, c6, trigger="review", actor="VER001")
            truth_service.record_snapshot(db, c6, trigger="feedback", actor="citizen")

            # 7. Unreviewed sensitive complaint (GRV-1007) — MUST remain blocked everywhere!
            c7 = Complaint(
                title="Synthetic bribe allegation (demo)",
                description="Synthetic test case: alleged bribe demanded at municipal counter.",
                language="en", category="other", subcategory="general", department="General Administration",
                status="Pending Verification", created_at=_BASE_DT - timedelta(days=1),
                phone="9000000007", tracking_code=_code("c7"),
                area="Ward 1", street="Civic Center Rd", landmark="Counter 3", ward="Ward 1",
                urgency="high", sensitive=True, human_reviewed=False, visible=False,
                sla_due=_BASE_DT + timedelta(days=4),
            )
            db.add(c7); db.flush()
            db.add(Notification(user_id=adm.id, key="n_needs_review", ref=f"GRV-{1000 + c7.id}"))

            # 8. Resolved & publicly published complaint (GRV-1008) — anchors EN/MR Civic Memory pattern
            c8 = Complaint(
                title="Main water pipeline repaired at Gate 2",
                description="Clean drinking water pipeline leaking continuously near Gate 2 on MG Road.",
                language="en", category="water", subcategory="leakage", department="Water Supply",
                status="Resolved", created_at=_BASE_DT - timedelta(days=35),
                phone="9000000008", tracking_code=_code("c8"),
                area="Shivaji Nagar", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.1500, longitude=77.3100, urgency="high", officer_id=off1.id,
                verification_result="genuine", resolved_at=_BASE_DT - timedelta(days=32), quality=4,
                sla_due=_BASE_DT - timedelta(days=31), visible=True, public_photos=True,
                public_note="Pipeline joint replaced and pressure tested.",
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking"]),
            )
            db.add(c8); db.flush()
            _add_ev(c8, off1.id, "before", "BEFORE PIPE REPAIR", (105, 70, 50), _BASE_DT - timedelta(days=34), 19.15001, 77.31001, 9.0)
            _add_ev(c8, off1.id, "after", "AFTER PIPE REPAIR", (13, 148, 136), _BASE_DT - timedelta(days=33), 19.15002, 77.31002, 9.0)
            _add_ev(c8, ver.id, "inspection", "VERIFIER SITE CHECK", (15, 45, 89), _BASE_DT - timedelta(days=32), 19.15001, 77.31001, 8.0)
            db.add_all([
                StatusHistory(complaint_id=c8.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=_BASE_DT - timedelta(days=34)),
                StatusHistory(complaint_id=c8.id, previous="In Progress", new="Resolved", actor="VER001", at=_BASE_DT - timedelta(days=32)),
                Report(complaint_id=c8.id, user_id=ver.id, kind="inspection", result="genuine", text="Verified pipeline leak.", at=_BASE_DT - timedelta(days=34)),
                Report(complaint_id=c8.id, user_id=off1.id, kind="progress", text="Replaced water pipeline joint and tested leakage.", at=_BASE_DT - timedelta(days=33)),
                Report(complaint_id=c8.id, user_id=ver.id, kind="review", result="approved", text="Work verified cleanly.", at=_BASE_DT - timedelta(days=32)),
                Feedback(complaint_id=c8.id, rating=5, comment="Synthetic feedback: resolved quickly."),
                Audit(actor="ADMIN", action="visibility", target=f"GRV-{1000 + c8.id}", detail={"visible": True, "photos": True}),
            ])
            db.flush()
            truth_service.record_snapshot(db, c8, trigger="review", actor="VER001")
            truth_service.record_snapshot(db, c8, trigger="feedback", actor="citizen")

            # 9. Cross-language recurrence (Marathi matching English GRV-1008) — GRV-1009
            c9 = Complaint(
                title="पुन्हा पाणी गळती - गेट 2",
                description="एमजी रोडवर गेट 2 जवळ पुन्हा पाणी गळत आहे.",
                language="mr", category="water", subcategory="leakage", department="Water Supply",
                status="In Progress", created_at=_BASE_DT - timedelta(days=2),
                phone="9000000009", tracking_code=_code("c9"),
                area="Shivaji Nagar", street="MG Road", landmark="Gate 2", ward="Ward 4",
                latitude=19.15003, longitude=77.31003, urgency="medium", officer_id=off1.id,
                verification_result="genuine", recurrence_of=c8.id, relation_type="recurrence",
                sla_due=_BASE_DT + timedelta(hours=24), visible=True,
                ai_trace=_trace("water", "leakage", "water_pipe", ["leaking"]),
            )
            db.add(c9); db.flush()
            db.add_all([
                ComplaintLink(complaint_id=c9.id, related_complaint_id=c8.id, link_type="recurrence", match_score=0.91, match_reasons=["same_category", "same_subcategory", "same_landmark", "returned_after_resolution"]),
                StatusHistory(complaint_id=c9.id, previous="Verified", new="Assigned", actor="ADMIN", reason="OFF001", at=_BASE_DT - timedelta(days=1)),
                StatusHistory(complaint_id=c9.id, previous="Assigned", new="In Progress", actor="OFF001", at=_BASE_DT - timedelta(hours=12)),
                Report(complaint_id=c9.id, user_id=ver.id, kind="inspection", result="genuine", text="Recurring seepage confirmed.", at=_BASE_DT - timedelta(days=1)),
                Notification(user_id=off1.id, key="n_assigned", ref=f"GRV-{1000 + c9.id}"),
            ])

            patterns_count = civic_memory.refresh_patterns(db)
            db.add(Audit(actor="system", action="demo_seeded", target="demo.db", detail={"complaints": 9, "patterns": patterns_count}))
            db.commit()

            return {
                "db_path": str(db_path.resolve()),
                "upload_dir": str(upload_dir.resolve()),
                "users": db.query(User).count(),
                "complaints": db.query(Complaint).count(),
                "patterns": db.query(CivicPattern).count(),
                "truth_snapshots": db.query(TruthAssessment).count(),
                "evidence": db.query(Evidence).count(),
                "credentials": generated_credentials,
            }
        finally:
            db.close()
    finally:
        database.engine = orig_engine
        eng.dispose()
        _restore_env()


def main():
    parser = argparse.ArgumentParser(description="Seed an isolated synthetic demo database (never touches hackfusion.db).")
    parser.add_argument("--demo", action="store_true", help="Required explicit acknowledgement to create synthetic demo data.")
    parser.add_argument("--reset", action="store_true", help="Delete and recreate the demo database and demo_uploads directory.")
    args = parser.parse_args()
    if not args.demo:
        parser.print_help()
        raise SystemExit("Refused: pass --demo explicitly to seed synthetic demo data.")

    stats = seed_demo(DEFAULT_DEMO_DB, DEFAULT_DEMO_UPLOADS, reset=args.reset)
    print(f"Seeded isolated demo database: {stats['db_path']}")
    print(f"Uploads: {stats['upload_dir']}")
    print(f"Counts: users={stats['users']}, complaints={stats['complaints']}, patterns={stats['patterns']}, truth_snapshots={stats['truth_snapshots']}, evidence={stats['evidence']}")
    print("\nGenerated local demo credentials (shown once — save locally):")
    for lid, role, dept, pw in stats["credentials"]:
        print(f"  {lid:<7} | {role:<8} | {dept or 'All':<15} | password: {pw}")


if __name__ == "__main__":
    main()
