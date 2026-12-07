import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from dotenv import load_dotenv
from fastapi import Header, HTTPException, Request, status
from jose import JWTError, jwt
from passlib.context import CryptContext

load_dotenv()

# ---------- Config ----------
# The signing key comes from backend/.env (ASCENT_SECRET_KEY). If it is not
# set, a random key is made for this run only: the app still works, but every
# login is lost when the server restarts.
SECRET_KEY = os.getenv("ASCENT_SECRET_KEY")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_hex(32)
    print(
        "WARNING: ASCENT_SECRET_KEY is not set in backend/.env. "
        "Using a random key for this run; users must log in again after "
        "every restart."
    )

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

# Old clients sent the token as ?token=... (it ends up in server logs and
# browser history). Off by default; set ASCENT_ALLOW_QUERY_TOKEN=1 only
# while moving an old client over to the Authorization header.
ALLOW_QUERY_TOKEN = os.getenv("ASCENT_ALLOW_QUERY_TOKEN", "0") == "1"

# ---------- Password hashing ----------
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Used to spend the same time on an unknown email as on a known one
_DUMMY_HASH = pwd_context.hash("ascent-dummy-password")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def verify_dummy_password(plain: str) -> None:
    """Burn the same time as a real check (keeps response time equal)."""
    try:
        pwd_context.verify(plain, _DUMMY_HASH)
    except Exception:
        pass


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def get_token(
    request: Request,
    authorization: Optional[str] = Header(default=None),
) -> str:
    """FastAPI dependency: the raw JWT from "Authorization: Bearer <jwt>"."""
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    if ALLOW_QUERY_TOKEN:
        query_token = request.query_params.get("token")
        if query_token:
            return query_token
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
