import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class AppConfig:
    """Application configuration loaded from environment variables and files."""

    garmin_email: str
    garmin_password: str
    garmin_token_dir: Path
    gemini_api_key: str
    gemini_model: str
    gemini_fallback_model: str
    user_profile: str
    database_url: str
    dashboard_database_url: str
    cycling_ftp: int | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_to: str | None = None
    google_service_account_file: str | None = None
    gdocs_reports_doc_id: str | None = None
    gdocs_telemetry_doc_id: str | None = None


def load_config() -> AppConfig:
    """Load and validate configuration from the .env file and athlete profile."""
    load_dotenv()

    email = os.getenv("GARMIN_EMAIL", "").strip()
    password = os.getenv("GARMIN_PASSWORD", "").strip()
    token_dir = Path(os.getenv("GARMIN_TOKEN_DIR", ".garminconnect")).expanduser()
    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()
    gemini_fallback_model = os.getenv(
        "GEMINI_FALLBACK_MODEL", "gemini-3.8-flash"
    ).strip()
    profile_path = Path(os.getenv("USER_PROFILE_PATH", "profile.md")).expanduser()

    if not email or not password:
        raise ValueError(
            "Missing required GARMIN_EMAIL or GARMIN_PASSWORD variables in .env."
        )

    if not gemini_api_key:
        raise ValueError("Missing required GEMINI_API_KEY variable in .env.")

    if not profile_path.exists():
        raise FileNotFoundError(
            f"Athlete profile file not found: {profile_path}. "
            "Copy profile.example.md to profile.md and fill in your details."
        )

    user_profile = profile_path.read_text(encoding="utf-8").strip()
    if not user_profile:
        raise ValueError(f"Athlete profile file {profile_path} is empty.")

    ftp_raw = os.getenv("CYCLING_FTP", "").strip()
    cycling_ftp = int(ftp_raw) if ftp_raw.isdigit() and int(ftp_raw) > 0 else None

    smtp_host = os.getenv("SMTP_HOST", "").strip() or None
    smtp_port_raw = os.getenv("SMTP_PORT", "587").strip()
    smtp_port = int(smtp_port_raw) if smtp_port_raw.isdigit() else 587
    smtp_user = os.getenv("SMTP_USER", "").strip() or None
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip() or None
    email_to = os.getenv("EMAIL_TO", "").strip() or None

    google_service_account_file = (
        os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip() or None
    )
    gdocs_reports_doc_id = os.getenv("GDOCS_REPORTS_DOC_ID", "").strip() or None
    gdocs_telemetry_doc_id = os.getenv("GDOCS_TELEMETRY_DOC_ID", "").strip() or None

    database_url = os.getenv("DATABASE_URL", "sqlite:///data/biotrack.db").strip()
    dashboard_database_url = (
        os.getenv("DASHBOARD_DATABASE_URL", "").strip() or database_url
    )

    return AppConfig(
        garmin_email=email,
        garmin_password=password,
        garmin_token_dir=token_dir,
        gemini_api_key=gemini_api_key,
        gemini_model=gemini_model,
        gemini_fallback_model=gemini_fallback_model,
        user_profile=user_profile,
        database_url=database_url,
        dashboard_database_url=dashboard_database_url,
        cycling_ftp=cycling_ftp,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_user=smtp_user,
        smtp_password=smtp_password,
        email_to=email_to,
        google_service_account_file=google_service_account_file,
        gdocs_reports_doc_id=gdocs_reports_doc_id,
        gdocs_telemetry_doc_id=gdocs_telemetry_doc_id,
    )