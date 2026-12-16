"""Email + password accounts with bcrypt hashes and signed bearer tokens."""
import time

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException

from core import config
from storage.models import User
from storage.postgres_client import SessionLocal

_DUMMY_HASH = bcrypt.hashpw(b"timing-equalizer", bcrypt.gensalt(rounds=10))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=11)).decode()


def verify_password(password: str, password_hash: str = None) -> bool:
    """Always runs one bcrypt comparison, so unknown emails take as long as wrong passwords."""
    target = password_hash.encode() if password_hash else _DUMMY_HASH
    ok = bcrypt.checkpw(password.encode("utf-8")[:72], target)
    return ok and password_hash is not None


def create_token(user_id: str) -> str:
    now = int(time.time())
    return jwt.encode({"sub": user_id, "iat": now, "exp": now + config.JWT_TTL_SECONDS}, config.JWT_SECRET, algorithm="HS256")


def user_id_from_token(token: str) -> str:
    try:
        return jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])["sub"]
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")


def current_user(authorization: str = Header(default="")) -> User:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    user_id = user_id_from_token(token)
    session = SessionLocal()
    try:
        user = session.get(User, user_id)
    finally:
        session.close()
    if not user:
        raise HTTPException(status_code=401, detail="Your account no longer exists. Please sign up again.")
    return user


def public_user(user: User) -> dict:
    return {"id": user.id, "email": user.email, "display_name": user.display_name, "created_at": user.created_at.isoformat()}


CurrentUser = Depends(current_user)
