import re
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from app.database import get_db
from app.auth import (
    hash_password, verify_password, verify_dummy_password,
    create_access_token, decode_token, get_token,
)

router = APIRouter()

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ALLOWED_PAPERS = ("CS", "DA")

# Login throttle: at most MAX_FAILS wrong passwords per (IP, email) in
# WINDOW_SECONDS. Kept in memory, so it resets when the server restarts.
MAX_FAILS = 8
WINDOW_SECONDS = 15 * 60
_failed_logins = {}


def _throttle_key(request: Request, email: str) -> str:
    host = request.client.host if request.client else "-"
    return f"{host}|{email}"


def _recent_failures(key: str) -> list:
    now = time.time()
    recent = [t for t in _failed_logins.get(key, []) if now - t < WINDOW_SECONDS]
    if recent:
        _failed_logins[key] = recent
    else:
        _failed_logins.pop(key, None)
    return recent


def _email_filter(email: str) -> dict:
    """Case-insensitive exact match (older accounts keep the case typed)."""
    return {"email": {"$regex": "^" + re.escape(email) + "$", "$options": "i"}}


def _bad_request(message: str):
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)

# ---------- Request models ----------

class SignupRequest(BaseModel):
    full_name: str
    email: str
    password: str
    gate_paper: str  # CS or DA

class LoginRequest(BaseModel):
    email: str
    password: str

# ---------- Signup ----------

@router.post("/auth/signup")
async def signup(data: SignupRequest):
    db = get_db()

    # Check if email already exists
    full_name = data.full_name.strip()
    email     = data.email.strip().lower()
    paper     = data.gate_paper.strip().upper()

    if not (1 <= len(full_name) <= 80):
        raise _bad_request("Name must be 1 to 80 characters.")
    if len(email) > 254 or not EMAIL_PATTERN.match(email):
        raise _bad_request("Enter a valid email address.")
    if paper not in ALLOWED_PAPERS:
        raise _bad_request("GATE paper must be CS or DA.")
    # bcrypt only reads the first 72 bytes
    if not (8 <= len(data.password) and len(data.password.encode("utf-8")) <= 72):
        raise _bad_request("Password must be 8 to 72 characters.")
    if not (re.search(r"[A-Za-z]", data.password)
            and re.search(r"[0-9]", data.password)):
        raise _bad_request("Password must contain a letter and a digit.")

    # Check if email already exists
    existing = await db["students"].find_one(_email_filter(email))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered"
        )

    # Create student document
    student = {
        "full_name": full_name,
        "email": email,
        "password": hash_password(data.password),
        "gate_paper": paper,
        "profile_complete": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    result = await db["students"].insert_one(student)

    # Generate token
    token = create_access_token({
        "sub": email,
        "name": full_name
    })

    return {
        "message": "Account created successfully",
        "token": token,
        "student": {
            "full_name": full_name,
            "email": email,
            "gate_paper": paper,
            "profile_complete": False
        }
    }

# ---------- Login ----------

@router.post("/auth/login")
async def login(data: LoginRequest, request: Request):
    db = get_db()

    email = data.email.strip().lower()
    key   = _throttle_key(request, email)
    if len(_recent_failures(key)) >= MAX_FAILS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Try again in 15 minutes."
        )

    # Find student
    student = await db["students"].find_one(_email_filter(email))

    # One message for "no such email" and "wrong password", so the form
    # does not reveal which emails have an account
    if student is None:
        verify_dummy_password(data.password)
        valid = False
    else:
        valid = verify_password(data.password, student["password"])

    if not valid:
        _failed_logins.setdefault(key, []).append(time.time())
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )
    _failed_logins.pop(key, None)

    # Generate token
    token = create_access_token({
        "sub": student["email"],
        "name": student["full_name"]
    })

    return {
        "message": "Login successful",
        "token": token,
        "student": {
            "full_name": student["full_name"],
            "email": student["email"],
            "gate_paper": student["gate_paper"],
            "profile_complete": student.get("profile_complete", False)
        }
    }

# ---------- Get current student ----------

@router.get("/auth/me")
async def get_me(token: str = Depends(get_token)):
    db = get_db()

    payload = decode_token(token)
    email = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email},
        {"_id": 0, "password": 0}
    )

    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found"
        )

    return student