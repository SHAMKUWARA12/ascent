import os
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
from pymongo.errors import PyMongoError
from app.database import connect_db, close_db
from app.routes import nits
from app.routes import auth       
from app.routes import profile  
from app.routes import recommend 
from app.routes import choice_filing            

@asynccontextmanager
async def lifespan(app: FastAPI):
    await connect_db()
    yield
    await close_db()

app = FastAPI(
    title="ASCENT API",
    description="AI-Powered M.Tech Admission Prediction and Recommendation System",
    version="1.0.0",
    lifespan=lifespan
)

# Allowed browser origins, comma separated in backend/.env (ASCENT_CORS_ORIGINS)
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ASCENT_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(nits.router, prefix="/api/v1", tags=["NITs"])
app.include_router(auth.router, prefix="/api/v1", tags=["Auth"])  
app.include_router(profile.router, prefix="/api/v1", tags=["Profile"])  
app.include_router(recommend.router, prefix="/api/v1", tags=["Recommendations"])  
app.include_router(choice_filing.router, prefix="/api/v1", tags=["Choice Filing"])

@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """Return the 422 detail as one readable string.

    FastAPI's default detail is a list of objects, which the React pages
    cannot print (rendering it throws an error and blanks the page).
    """
    parts = []
    for error in exc.errors():
        where = ".".join(
            str(item) for item in error.get("loc", ())
            if item not in ("body", "query")
        )
        message = error.get("msg", "invalid value")
        parts.append(f"{where}: {message}" if where else message)
    return JSONResponse(
        status_code=422,
        content={"detail": "Please check your input. " + "; ".join(parts)},
    )


@app.exception_handler(PyMongoError)
async def database_error_handler(request: Request, exc: PyMongoError):
    """MongoDB down or slow: answer 503 with a readable message."""
    return JSONResponse(
        status_code=503,
        content={"detail": "Database is unavailable. Please try again shortly."},
    )


@app.get("/")
def root():
    return {
        "project": "ASCENT",
        "status": "running",
        "message": "AI-Powered M.Tech Admission Recommendation System"
    }

@app.get("/health")
def health():
    return {"status": "healthy"}