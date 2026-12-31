"""python seed.py            -> create the Main Admin only
python seed.py --demo     -> also create demo officers and a verifier"""
import secrets
import sys

from config import load_env

load_env()
from database import SessionLocal, init_db  # noqa: E402
from models import User  # noqa: E402
from security import hash_password  # noqa: E402

init_db()
db = SessionLocal()


def add(login_id, name, role, dept=""):
    if db.query(User).filter_by(login_id=login_id).first():
        print(f"{login_id}: already exists")
        return
    pw = secrets.token_urlsafe(9)
    db.add(User(login_id=login_id, name=name, role=role, department=dept, password_hash=hash_password(pw)))
    print(f"{login_id}  password: {pw}   (shown only now)")


if not db.query(User).filter_by(role="admin").first():
    add("ADMIN", "Main Admin", "admin")
if "--demo" in sys.argv:
    add("OFF001", "Officer One", "officer", "Water Supply")
    add("OFF002", "Officer Two", "officer", "Public Works")
    add("VER001", "Verifier One", "verifier")
db.commit()
