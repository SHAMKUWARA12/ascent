from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel, Field
from typing import List, Literal, Optional
from app.database import get_db
from app.auth import decode_token, get_token

router = APIRouter()


# ── Request Models ────────────────────────────────────────

class GATEDetails(BaseModel):
    gate_score: float = Field(gt=0, le=1000)
    gate_year: int = Field(ge=2018, le=2035)
    gate_air: Optional[int] = Field(default=None, ge=1)
    category: Literal["UR", "OBC", "SC", "ST", "EWS"]

class PersonalDetails(BaseModel):
    gender: Literal["Male", "Female", "Other"]
    pwd_status: bool
    domicile_state: str = Field(max_length=60)

class BranchPreferences(BaseModel):
    priorities: List[str]
    any_branch: bool = False
    strict_filter: bool = False

class LocationPreferences(BaseModel):
    preferred_region: str = Field(max_length=30)
    states_to_avoid: Optional[List[str]] = []

class Constraints(BaseModel):
    risk_appetite: Literal["Safe", "Moderate", "Ambitious"]
    mtech_goal: Literal["Industry", "Research", "Undecided"]
    fee_budget: int = Field(ge=0, le=5_000_000)
    hostel_needed: bool
    has_backlogs: bool
    btech_cgpa: Optional[float] = None


# ── Save GATE Details ─────────────────────────────────────

@router.post("/profile/gate")
async def save_gate_details(
    data: GATEDetails, token: str = Depends(get_token)
):
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    await db["students"].update_one(
        {"email": email},
        {"$set": {
            "gate_score": data.gate_score,
            "gate_year":  data.gate_year,
            "gate_air":   data.gate_air,
            "category":   data.category.upper()
        }}
    )
    return {"message": "GATE details saved successfully"}


# ── Save Personal Details ─────────────────────────────────

@router.post("/profile/personal")
async def save_personal_details(
    data: PersonalDetails, token: str = Depends(get_token)
):
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    home_state_nits = {
        "Andhra Pradesh":   "NIT Andhra Pradesh",
        "Arunachal Pradesh": "NIT Arunachal Pradesh",
        "Assam":            "NIT Silchar",
        "Bihar":            "NIT Patna",
        "Chhattisgarh":     "NIT Raipur",
        "Delhi":            "NIT Delhi",
        "Goa":              "NIT Goa",
        "Gujarat":          "NIT Surat",
        "Haryana":          "NIT Kurukshetra",
        "Himachal Pradesh": "NIT Hamirpur",
        "Jammu and Kashmir": "NIT Srinagar",
        "Jharkhand":        "NIT Jamshedpur",
        "Karnataka":        "NIT Surathkal",
        "Kerala":           "NIT Calicut",
        "Madhya Pradesh":   "NIT Bhopal",
        "Maharashtra":      "NIT Nagpur",
        "Manipur":          "NIT Manipur",
        "Meghalaya":        "NIT Meghalaya",
        "Mizoram":          "NIT Mizoram",
        "Nagaland":         "NIT Nagaland",
        "Odisha":           "NIT Rourkela",
        "Puducherry":       "NIT Puducherry",
        "Punjab":           "NIT Jalandhar",
        "Rajasthan":        "NIT Jaipur",
        "Sikkim":           "NIT Sikkim",
        "Tamil Nadu":       "NIT Trichy",
        "Telangana":        "NIT Warangal",
        "Tripura":          "NIT Agartala",
        "Uttar Pradesh":    "NIT Allahabad",
        "Uttarakhand":      "NIT Uttarakhand",
        "West Bengal":      "NIT Durgapur",
    }

    home_nit = home_state_nits.get(data.domicile_state, None)

    await db["students"].update_one(
        {"email": email},
        {"$set": {
            "gender":         data.gender,
            "pwd_status":     data.pwd_status,
            "domicile_state": data.domicile_state,
            "home_state_nit": home_nit
        }}
    )

    response = {"message": "Personal details saved successfully"}
    if home_nit:
        response["home_state_advantage"] = (
            f"Home state NIT detected: {home_nit}"
        )
    return response


# ── Save Branch Preferences ───────────────────────────────

@router.post("/profile/branches")
async def save_branch_preferences(
    data: BranchPreferences, token: str = Depends(get_token)
):
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    if len(data.priorities) > 15 or any(len(p) > 40 for p in data.priorities):
        raise HTTPException(
            status_code=400, detail="Too many or too long branch names"
        )

    await db["students"].update_one(
        {"email": email},
        {"$set": {
            "branch_priorities": data.priorities,
            "any_branch":        data.any_branch,
            "strict_filter":     data.strict_filter
        }}
    )
    return {"message": "Branch preferences saved successfully"}


# ── Save Location Preferences ─────────────────────────────

@router.post("/profile/location")
async def save_location_preferences(
    data: LocationPreferences, token: str = Depends(get_token)
):
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    if len(data.states_to_avoid or []) > 40:
        raise HTTPException(
            status_code=400, detail="Too many states to avoid"
        )

    await db["students"].update_one(
        {"email": email},
        {"$set": {
            "preferred_region": data.preferred_region,
            "states_to_avoid":  data.states_to_avoid
        }}
    )
    return {"message": "Location preferences saved successfully"}


# ── Save Constraints ──────────────────────────────────────

@router.post("/profile/constraints")
async def save_constraints(
    data: Constraints, token: str = Depends(get_token)
):
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    if data.btech_cgpa is not None and not (0 < data.btech_cgpa <= 10):
        raise HTTPException(
            status_code=400,
            detail="CGPA must be between 0 and 10"
        )

    student = await db["students"].find_one({"email": email})
    if not student:
        raise HTTPException(
            status_code=404, detail="Student not found"
        )

    update = {
        "risk_appetite":    data.risk_appetite,
        "mtech_goal":       data.mtech_goal,
        "fee_budget":       data.fee_budget,
        "hostel_needed":    data.hostel_needed,
        "has_backlogs":     data.has_backlogs,
    }
    # Only overwrite the CGPA when one was entered, so a blank field never
    # erases a CGPA the student confirmed through the CV flow.
    if data.btech_cgpa is not None:
        update["btech_cgpa"] = round(data.btech_cgpa, 2)

    # The profile is complete only when every earlier step was saved too.
    # Without a GATE score every probability is 5%.
    missing = []
    gate_score = student.get("gate_score")
    if gate_score is None or gate_score <= 0:
        missing.append("GATE details")
    if not student.get("category"):
        missing.append("category")
    if not student.get("branch_priorities") and not student.get("any_branch"):
        missing.append("branch preferences")
    if not student.get("preferred_region"):
        missing.append("location preferences")
    update["profile_complete"] = not missing

    await db["students"].update_one({"email": email}, {"$set": update})

    if missing:
        return {
            "message": "Constraints saved, but these steps are incomplete: "
                       + ", ".join(missing),
            "profile_complete": False,
            "missing_steps":    missing,
        }
    return {
        "message":          "Profile completed successfully",
        "profile_complete": True,
        "missing_steps":    [],
    }


# ── Get Full Profile ──────────────────────────────────────

@router.get("/profile")
async def get_profile(token: str = Depends(get_token)):
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one(
        {"email": email},
        {"_id": 0, "password": 0}
    )
    if not student:
        raise HTTPException(
            status_code=404, detail="Student not found"
        )
    # Older records saved the CGPA under the misspelt key "btec_cgpa"
    if student.get("btech_cgpa") is None and student.get("btec_cgpa") is not None:
        student["btech_cgpa"] = student["btec_cgpa"]
    return student


# ── CV Upload (extract only, not saved yet) ───────────────

@router.post("/profile/cv")
async def upload_cv(
    token: str = Depends(get_token), file: UploadFile = File(...)
):
    """
    Upload CV PDF and extract B.Tech branch + CGPA.
    Returns extracted data for student to CONFIRM.
    Data is NOT saved to MongoDB until student confirms
    via /profile/cv/confirm endpoint.
    """
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    student = await db["students"].find_one({"email": email})
    if not student:
        raise HTTPException(
            status_code=404, detail="Student not found"
        )

    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files accepted"
        )

    pdf_bytes = await file.read()

    if len(pdf_bytes) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=400,
            detail="File too large. Max 5MB."
        )

    if len(pdf_bytes) < 1000:
        raise HTTPException(
            status_code=400,
            detail="File too small to be a valid CV."
        )

    from app.cv_extractor import extract_cv_fields
    extracted = extract_cv_fields(pdf_bytes)

    return {
        "extraction_success":  extracted["extraction_success"],
        "btech_branch":        extracted["btech_branch"],
        "btech_cgpa":          extracted["btech_cgpa"],
        "branch_display":      extracted.get("branch_display"),
        "branch_confidence":   extracted["branch_confidence"],
        "cgpa_confidence":     extracted["cgpa_confidence"],
        "cgpa_note":           extracted.get("cgpa_note"),
        "needs_confirmation":  True,
        "error":               extracted.get("error"),
        "message": (
            "Please review and confirm the extracted details below."
            if extracted["extraction_success"]
            else (
                extracted.get("error") or
                "Could not extract automatically. "
                "Please fill in manually."
            )
        )
    }


# ── CV Confirm (actually saves to MongoDB) ────────────────

@router.post("/profile/cv/confirm")
async def confirm_cv(
    btech_branch: str,
    btech_cgpa: float,
    token: str = Depends(get_token),
    confirmed: bool = True,
    use_in_recommendations: bool = True
):
    """
    Student confirms extracted or manually entered CV data.
    confirmed=True means student verified this is their data.
    use_in_recommendations controls whether CV bonus applies.
    """
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    if not confirmed:
        raise HTTPException(
            status_code=400,
            detail="Please confirm the details are correct."
        )

    valid_branches = [
        "CS_IT", "ECE_EE", "MECHANICAL",
        "CIVIL", "CHEMICAL", "BIOTECHNOLOGY", "OTHER"
    ]
    if btech_branch not in valid_branches:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid branch. Must be one of {valid_branches}"
        )

    if not (0 < btech_cgpa <= 10):
        raise HTTPException(
            status_code=400,
            detail="CGPA must be between 0 and 10"
        )

    from app.cv_extractor import BRANCH_DISPLAY
    await db["students"].update_one(
        {"email": email},
        {"$set": {
            "btech_branch":               btech_branch,
            "btech_branch_display":       BRANCH_DISPLAY.get(
                                            btech_branch, btech_branch
                                          ),
            "btech_cgpa":                 round(btech_cgpa, 2),
            "cv_confirmed":               True,
            "cv_uploaded":                True,
            "use_cv_in_recommendations":  use_in_recommendations,
        }}
    )

    return {
        "success":                True,
        "btech_branch":           btech_branch,
        "btech_cgpa":             round(btech_cgpa, 2),
        "use_in_recommendations": use_in_recommendations,
        "message":                "Academic background saved."
    }


# ── CV Toggle ─────────────────────────────────────────────

@router.post("/profile/cv/toggle")
async def toggle_cv_in_recommendations(
    use_in_recommendations: bool,
    token: str = Depends(get_token)
):
    """Toggle CV bonus on/off without re-uploading."""
    db      = get_db()
    payload = decode_token(token)
    email   = payload.get("sub")

    await db["students"].update_one(
        {"email": email},
        {"$set": {
            "use_cv_in_recommendations": use_in_recommendations
        }}
    )

    return {
        "success":                True,
        "use_in_recommendations": use_in_recommendations,
        "message": (
            "CV background will now affect recommendations."
            if use_in_recommendations
            else "CV background excluded from recommendations."
        )
    }