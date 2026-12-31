"""Deterministic synthetic pre-Alembic SQLite fixtures for migration tests.

Always creates isolated databases inside pytest's ``tmp_path``; never reads or
modifies project databases (``demo.db``, ``hackfusion.db``, ``demo_judges*.db``).
"""
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _baseline_alembic_cfg(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def create_synthetic_baseline_db(
    db_path: Path,
    *,
    profile: str = "standard",
    drop_alembic_version: bool = True,
) -> dict[str, int]:
    """Create a deterministic 16-table baseline database matching ``0001_baseline``.

    Args:
        db_path: Destination SQLite path (should reside in pytest ``tmp_path``).
        profile: ``"standard"`` (11 complaints, richer demo-like mix) or
            ``"linked"`` (5 complaints with duplicate/recurrence self-refs and
            complaint links, representing a legacy live dataset profile).
        drop_alembic_version: When ``True``, removes ``alembic_version`` so the
            file authentically represents a pre-Alembic legacy 16-table DB.

    Returns:
        Summary row counts (including ``complaint_count``).
    """
    if db_path.exists():
        db_path.unlink()

    cfg = _baseline_alembic_cfg(db_path)
    command.upgrade(cfg, "0001_baseline")

    ts = datetime(2026, 12, 1, 9, 0, 0).isoformat(sep=" ")
    ts_later = datetime(2026, 12, 2, 14, 30, 0).isoformat(sep=" ")

    con = sqlite3.connect(str(db_path))
    try:
        con.execute("PRAGMA foreign_keys=ON")

        users = [
            (1, "SYN_ADMIN", "Synthetic Admin", "admin", None, "hash$admin", "en", 1, 0, 0),
            (2, "SYN_OFF1", "Synthetic Water Officer", "officer", "Water Supply", "hash$off1", "en", 1, 0, 0),
            (3, "SYN_OFF2", "Synthetic Roads Officer", "officer", "Roads", "hash$off2", "mr", 1, 0, 0),
            (4, "SYN_VER1", "Synthetic Verifier", "verifier", None, "hash$ver1", "hi", 1, 0, 0),
        ]
        con.executemany(
            "INSERT INTO users (id, login_id, name, role, department, password_hash, language, active, reset_requested, token_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            users,
        )

        con.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?)",
            [
                ("sla_overrides", json.dumps({"water": 48})),
                ("demo_fixture", json.dumps({"profile": profile})),
            ],
        )

        con.executemany(
            "INSERT INTO audit_log (id, actor, action, target, detail, at) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (1, "SYN_ADMIN", "seed", "SYSTEM", json.dumps({"profile": profile}), ts),
                (2, "SYN_VER1", "inspect", "GRV-1001", json.dumps({"result": "genuine"}), ts_later),
            ],
        )

        con.execute(
            "INSERT INTO civic_patterns ("
            "id, location_key, area_label, ward, street, landmark, category, subcategory, department, "
            "complaint_count, open_count, resolved_count, recurred_after_resolution_count, reopen_count, "
            "sla_breach_count, avg_quality, avg_feedback, risk_level, risk_score, confidence, estimate_type, "
            "first_seen_at, last_seen_at, last_resolved_at, recommended_action_key, evidence_refs, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1, "ward4:mg_road:water", "Shivaji Nagar", "Ward 4", "MG Road", "Gate 2",
                "water", "leakage", "Water Supply",
                2, 1, 1, 1, 0, 0, 4.0, 4.0, "medium", 0.55, 0.72, "heuristic",
                ts, ts_later, ts_later, "inspect_pipeline", json.dumps(["GRV-1001", "GRV-1002"]), ts_later,
            ),
        )

        if profile == "standard":
            complaint_specs = [
                (1, "Water pipe leak Gate 2", "Water leaking on MG Road near Gate 2", "en", "water", "leakage", "Water Supply", "Resolved", "9000000001", 2, None, None, None, 4, 1),
                (2, "Recurring leak Gate 2", "Same water pipe leaking again at Gate 2", "en", "water", "leakage", "Water Supply", "In Progress", "9000000002", 2, None, 1, "recurrence", None, 0),
                (3, "Pothole near bus stand", "Large pothole causing traffic slowdown", "en", "roads", "pothole", "Roads", "Assigned", "9000000003", 3, None, None, None, None, 0),
                (4, "Duplicate pothole report", "Deep pothole near bus stand junction", "hi", "roads", "pothole", "Roads", "Pending Verification", "9000000004", None, 3, None, "duplicate", None, 0),
                (5, "Streetlight outage Lane 5", "Streetlight not working for three nights", "mr", "electricity", "streetlight", "Electricity", "Pending Verification", "9000000005", None, None, None, None, None, 0),
                (6, "Garbage pile Market Sq", "Garbage uncollected behind market square", "en", "sanitation", "garbage", "Sanitation", "Verified", "9000000006", None, None, None, None, None, 0),
                (7, "Open drain near school", "Storm drain cover missing near school", "en", "drainage", "open_drain", "Drainage", "In Progress", "9000000007", 3, None, None, None, None, 0),
                (8, "Low water pressure Ward 2", "Morning water supply pressure is very low", "mr", "water", "low_pressure", "Water Supply", "Pending Verification", "9000000008", None, None, None, None, None, 0),
                (9, "Broken footpath slab", "Cracked footpath slab outside library", "en", "roads", "footpath", "Roads", "Resolved", "9000000009", 3, None, None, None, 5, 1),
                (10, "Overflowing sewer manhole", "Sewer overflowing on Station Road", "hi", "drainage", "sewer", "Drainage", "Disputed", "9000000010", None, None, None, None, None, 0),
                (11, "Damaged park bench", "Public park bench broken near east gate", "en", "parks", "bench", "Parks", "Pending Verification", "9000000011", None, None, None, None, None, 0),
            ]
        elif profile == "linked":
            complaint_specs = [
                (1, "Primary water main leak", "Main pipeline burst near depot", "en", "water", "leakage", "Water Supply", "Resolved", "9100000001", 2, None, None, None, 4, 1),
                (2, "Duplicate water burst", "Depot pipeline bursting onto lane", "hi", "water", "leakage", "Water Supply", "Assigned", "9100000002", 2, 1, None, "duplicate", None, 0),
                (3, "Repeat water seepage", "Seepage returned near depot gate", "mr", "water", "leakage", "Water Supply", "In Progress", "9100000003", 2, None, 1, "recurrence", None, 0),
                (4, "Road cave-in Depot Rd", "Asphalt collapsed after water leak", "en", "roads", "pothole", "Roads", "Pending Verification", "9100000004", None, None, None, None, None, 0),
                (5, "Uncollected debris", "Repair debris left on footpath", "en", "sanitation", "garbage", "Sanitation", "Verified", "9100000005", None, None, None, None, None, 0),
            ]
        else:
            raise ValueError(f"Unknown synthetic profile: {profile!r}")

        for cid, title, desc, lang, cat, sub, dept, status, phone, off_id, dup_of, rec_of, rel, qual, vis in complaint_specs:
            con.execute(
                "INSERT INTO complaints ("
                "id, title, description, language, category, subcategory, department, status, created_at, phone, "
                "tracking_code, area, street, landmark, ward, address, latitude, longitude, urgency, sensitive, "
                "human_reviewed, duplicate_of, recurrence_of, relation_type, verification_result, officer_id, "
                "sla_due, resolved_at, quality, reopen_count, visible, public_note, public_photos, ai_trace"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cid, title, desc, lang, cat, sub, dept, status, ts, phone,
                    f"trkhash-{profile}-{cid}", "Shivaji Nagar", "MG Road", "Gate 2", "Ward 4",
                    f"Synthetic Address {cid}", 19.15 + cid * 0.001, 77.31 + cid * 0.001, "medium", 0,
                    None, dup_of, rec_of, rel, "genuine" if off_id is not None else None, off_id,
                    ts_later, ts_later if status == "Resolved" else None, qual, 0, vis,
                    "Synthetic resolved note" if vis else None, 0, json.dumps({"source": "synthetic"}),
                ),
            )

        con.execute(
            "INSERT INTO complaint_links (id, complaint_id, related_complaint_id, link_type, match_score, match_reasons, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (1, 2, 1, "recurrence" if profile == "standard" else "duplicate", 0.88, json.dumps(["same_location"]), ts_later),
        )

        sha_1 = "a" * 64 if profile == "standard" else "b" * 64
        con.execute("INSERT INTO evidence_claims (sha256, created_at) VALUES (?, ?)", (sha_1, ts_later))
        con.execute(
            "INSERT INTO evidence (id, complaint_id, user_id, kind, path, sha256, latitude, longitude, accuracy, location_text, captured_at, received_at, flags) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (1, 1, 2, "after", f"synthetic/{profile}/after_1.jpg", sha_1, 19.151, 77.311, 12.0, "Gate 2", ts_later, ts_later, json.dumps([])),
        )

        con.execute(
            "INSERT INTO feedback (id, complaint_id, rating, comment, at) VALUES (?, ?, ?, ?, ?)",
            (1, 1, 4, "Synthetic citizen feedback", ts_later),
        )

        con.execute(
            "INSERT INTO notifications (id, user_id, key, ref, read, at) VALUES (?, ?, ?, ?, ?, ?)",
            (1, 2, "n_assigned", "GRV-1002", 0, ts_later),
        )

        con.execute(
            "INSERT INTO otp_codes (id, phone, code_hash, created_at, attempts, used) VALUES (?, ?, ?, ?, ?, ?)",
            (1, "9000000001", "otphash", ts, 1, 1),
        )

        con.execute(
            "INSERT INTO otp_tokens (id, jti_hash, phone, purpose, expires_at, consumed, consumed_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (1, f"jtihash-{profile}", "9000000001", "submit", ts_later, 1, ts_later, ts),
        )

        con.execute(
            "INSERT INTO reports (id, complaint_id, user_id, kind, result, text, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (1, 1, 4, "inspection", "genuine", "Synthetic inspection note", ts_later),
        )

        con.execute(
            "INSERT INTO rewards (id, month, officer_id, amount, snapshot, at) VALUES (?, ?, ?, ?, ?, ?)",
            (1, "2026-12", 2, 1000, json.dumps({"verified": 1}), ts_later),
        )

        con.execute(
            "INSERT INTO status_history (id, complaint_id, previous, new, actor, reason, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (1, 1, "Pending Verification", "Resolved", "SYN_ADMIN", "Synthetic resolution", ts_later),
        )

        con.execute(
            "INSERT INTO truth_assessments (id, complaint_id, cycle_number, trigger, assessment_status, basis_level, contradiction_codes, recommended_action_key, snapshot, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (1, 1, 1, "submit", "supported", "medium", json.dumps([]), "none", json.dumps({"synthetic": True}), ts_later),
        )

        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        if drop_alembic_version:
            con.execute("DROP TABLE alembic_version")
        con.commit()
        return {"complaint_count": len(complaint_specs), "user_count": len(users)}
    finally:
        con.close()
