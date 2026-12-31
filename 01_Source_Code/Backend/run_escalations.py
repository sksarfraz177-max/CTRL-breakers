"""Optional manual/cron SLA escalation runner (NEVER runs automatically on server startup).

Usage (from backend/ directory, pointing DATABASE_URL to a migrated database):
  python run_escalations.py --dry-run
  python run_escalations.py
"""
import argparse
import json

from database import SessionLocal
from services import escalation_service


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate and record idempotent SLA escalations.")
    parser.add_argument("--dry-run", action="store_true", help="Inspect without writing events.")
    args = parser.parse_args()
    db = SessionLocal()
    try:
        res = escalation_service.evaluate_and_execute_escalations(
            db, actor="scheduler_cli", dry_run=args.dry_run
        )
        print(json.dumps(res, default=str, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
