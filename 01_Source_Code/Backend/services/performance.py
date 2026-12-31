from datetime import datetime

from sqlalchemy.orm import Session

from models import Complaint, Evidence, Feedback, Report, Reward, Setting, User, now

DEFAULTS = {
    "milestones": [5, 10, 25, 50, 100],
    "milestone_rewards": [0, 500, 1500, 3000, 7000],
    "monthly_amount": 5000,
    "min_resolutions": 1,
    "weights": {"resolution": 10, "complexity": 3, "quality": 2, "sla": 10, "feedback": 2,
                "reopen": 8, "rejected": 5},
}
COMPLEXITY = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def settings(db: Session) -> dict:
    return {**DEFAULTS, **{s.key: s.value for s in db.query(Setting)}}


def period_range(period: str, at: datetime | None = None):
    at = at or now()
    first = {"month": at.month, "quarter": 3 * ((at.month - 1) // 3) + 1, "year": 1}[period]
    length = {"month": 1, "quarter": 3, "year": 12}[period]
    end = first + length
    return datetime(at.year, first, 1), datetime(at.year + (end - 1) // 12, (end - 1) % 12 + 1, 1)


def score(db: Session, officer: User, start: datetime, end: datetime, cfg: dict) -> dict:
    mine = db.query(Complaint).filter_by(officer_id=officer.id).all()
    verified = [c for c in mine if c.status == "Resolved" and not c.duplicate_of]
    done = [c for c in verified if c.resolved_at is not None and start <= c.resolved_at < end]
    ids = [c.id for c in mine]
    ratings = [f.rating for f in db.query(Feedback).filter(Feedback.complaint_id.in_([c.id for c in done]))]
    rejected = db.query(Report).filter(Report.complaint_id.in_(ids), Report.kind == "review",
                                       Report.result == "rejected", Report.at >= start, Report.at < end).count()
    reopened = db.query(Report).filter(Report.complaint_id.in_(ids), Report.kind == "reopen",
                                       Report.at >= start, Report.at < end).count()
    sla_eligible = [c for c in done if c.sla_due is not None]
    on_time = sum(c.resolved_at <= c.sla_due for c in sla_eligible)
    sla = on_time / len(sla_eligible) if sla_eligible else 0
    quality = sum(c.quality or 0 for c in done) / len(done) if done else 0
    feedback = sum(ratings) / len(ratings) if ratings else 0
    w = cfg["weights"]
    parts = {
        "resolution": w["resolution"] * len(done),
        "complexity": w["complexity"] * sum(COMPLEXITY.get(c.urgency or "medium", 2) for c in done),
        "quality": w["quality"] * sum(c.quality or 0 for c in done),
        "sla": round(w["sla"] * sla, 1) if done else 0,
        "feedback": round(w["feedback"] * sum(ratings), 1),
        "reopen": -w["reopen"] * reopened,
        "rejected": -w["rejected"] * rejected,
    }
    hours = [(c.resolved_at - c.created_at).total_seconds() / 3600 for c in done if c.created_at is not None]
    total = len(verified)
    reached = [m for m in cfg["milestones"] if total >= m]
    flagged = db.query(Evidence).filter(Evidence.complaint_id.in_([c.id for c in done]), Evidence.user_id == officer.id).all()
    return {
        "officer_id": officer.id, "login_id": officer.login_id, "name": officer.name,
        "department": officer.department, "verified": len(done), "lifetime_verified": total,
        "quality": round(quality, 2), "sla": round(100 * sla), "feedback": round(feedback, 2),
        "avg_hours": round(sum(hours) / len(hours), 1) if hours else 0, "reopened": reopened,
        "rejected": rejected, "flags": sum(bool(e.flags) for e in flagged), "parts": parts,
        "score": round(sum(parts.values()), 1), "eligible": len(done) >= cfg["min_resolutions"],
        "current_milestone": reached[-1] if reached else 0,
        "next_milestone": next((m for m in cfg["milestones"] if m > total), None),
        "milestone_rewards": sum(r for m, r in zip(cfg["milestones"], cfg["milestone_rewards"]) if total >= m),
        "monthly_rewards": sum(r.amount for r in db.query(Reward).filter_by(officer_id=officer.id)),
        "assigned": len(mine),
        "pending": sum(c.status in ("Assigned", "Reopened") for c in mine),
        "in_progress": sum(c.status == "In Progress" for c in mine),
        "completed": sum(c.status == "Resolved" for c in mine),
    }


def leaderboard(db: Session, period: str) -> list:
    cfg = settings(db)
    start, end = period_range(period)
    rows = [score(db, u, start, end, cfg) for u in db.query(User).filter_by(role="officer", active=True)]
    return sorted(rows, key=lambda r: (-r["score"], r["login_id"]))
