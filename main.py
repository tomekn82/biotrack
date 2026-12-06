import argparse
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from src.config import AppConfig, load_config
from src.repositories.telemetry_repository import TelemetryRepository
from src.services.email_service import EmailService
from src.services.garmin_service import GarminService
from src.services.gdocs_service import GDocsService
from src.services.gemini_service import GeminiService

logger = logging.getLogger(__name__)


def setup_logging() -> None:
    log_dir = Path("logs")
    log_dir.mkdir(exist_ok=True)

    log_format = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    logging.basicConfig(
        level=logging.INFO,
        format=log_format,
        datefmt=date_format,
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_dir / "biotrack.log", encoding="utf-8"),
        ],
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="BioTrack AI — physiological & nutrition telemetry assistant."
    )
    parser.add_argument(
        "--weekly",
        action="store_true",
        help="Generate a weekly summary based on stored database records.",
    )
    parser.add_argument(
        "--sync-only",
        action="store_true",
        help="Fetch and store Garmin Connect telemetry without generating an AI report.",
    )
    return parser.parse_args()


def save_report_markdown(
    report_content: str, report_date: date, is_weekly: bool = False
) -> Path:
    """Save the generated report as a Markdown file inside the reports/ directory."""
    if is_weekly:
        reports_dir = Path("reports") / "weekly"
        filename = f"{report_date.isoformat()}_weekly.md"
    else:
        reports_dir = Path("reports")
        filename = f"{report_date.isoformat()}.md"

    reports_dir.mkdir(parents=True, exist_ok=True)
    output_path = reports_dir / filename
    output_path.write_text(report_content + "\n", encoding="utf-8")
    return output_path


def sync_to_google_docs(
    config: AppConfig,
    report_date: date,
    daily_telemetry: dict[str, Any],
    report_markdown: str,
) -> None:
    """Append daily telemetry and the generated report to Google Docs."""
    if not config.google_service_account_file:
        logger.debug(
            "GOOGLE_SERVICE_ACCOUNT_FILE not set — skipping Google Docs sync."
        )
        return

    if not config.gdocs_telemetry_doc_id and not config.gdocs_reports_doc_id:
        logger.debug(
            "Google Docs document IDs not set — skipping Google Docs sync."
        )
        return

    try:
        gdocs = GDocsService(
            service_account_file=config.google_service_account_file,
            telemetry_doc_id=config.gdocs_telemetry_doc_id,
            reports_doc_id=config.gdocs_reports_doc_id,
        )
        gdocs.append_daily_telemetry(
            telemetry_payload=daily_telemetry,
            cycling_ftp=config.cycling_ftp,
        )
        gdocs.append_daily_report(
            report_date=report_date.isoformat(),
            report_markdown=report_markdown,
        )
    except Exception:
        logger.exception(
            "Failed to sync data with Google Docs for date %s.",
            report_date.isoformat(),
        )


def run_daily_pipeline(
    config: AppConfig, today: date, sync_only: bool = False
) -> None:
    garmin = GarminService(
        email=config.garmin_email,
        password=config.garmin_password,
        token_dir=config.garmin_token_dir,
        cycling_ftp=config.cycling_ftp,
    )
    garmin.authenticate()

    yesterday = today - timedelta(days=1)
    daily_telemetry = garmin.collect_full_daily_telemetry(
        target_date=yesterday,
        sleep_date=today,
    )

    repo = TelemetryRepository(config.database_url)
    placeholder_markdown = (
        f"# BioTrack AI Report — {today.isoformat()}\n\n"
        "_Telemetry synchronized; AI report has not been generated yet._"
    )
    repo.upsert_daily_record(
        report_date=today,
        telemetry=daily_telemetry,
        report_markdown=placeholder_markdown,
    )
    logger.info(
        "Synchronized Garmin Connect telemetry in database for date: %s.",
        today.isoformat(),
    )

    if sync_only:
        logger.info("--sync-only mode active — skipping AI report generation and email.")
        return

    recent_trends = repo.get_recent_trends(reference_date=today, days=7)

    gemini = GeminiService(
        api_key=config.gemini_api_key,
        user_profile=config.user_profile,
        model_name=config.gemini_model,
        fallback_model_name=config.gemini_fallback_model,
    )
    report = gemini.analyze_daily_telemetry(
        daily_telemetry, recent_trends=recent_trends
    )

    report_header = f"# BioTrack AI Report — {today.isoformat()}\n\n"
    full_markdown = report_header + report
    saved_path = save_report_markdown(full_markdown, report_date=today, is_weekly=False)
    repo.upsert_daily_record(
        report_date=today,
        telemetry=daily_telemetry,
        report_markdown=full_markdown,
    )
    logger.info("Saved daily report to %s and database.", saved_path)

    email_service = EmailService(
        smtp_host=config.smtp_host,
        smtp_port=config.smtp_port,
        smtp_user=config.smtp_user,
        smtp_password=config.smtp_password,
        email_to=config.email_to,
    )
    email_service.send_daily_report(
        report_date=today.isoformat(),
        report_markdown=full_markdown,
    )

    sync_to_google_docs(
        config=config,
        report_date=today,
        daily_telemetry=daily_telemetry,
        report_markdown=full_markdown,
    )


def run_weekly_pipeline(config: AppConfig, today: date) -> None:
    repo = TelemetryRepository(config.database_url)
    weekly_data = repo.get_weekly_summary(end_date=today, days=7)

    if weekly_data["recorded_days_count"] == 0:
        logger.warning(
            "No database records found for the last 7 days (up to %s). Aborting.",
            today.isoformat(),
        )
        return

    gemini = GeminiService(
        api_key=config.gemini_api_key,
        user_profile=config.user_profile,
        model_name=config.gemini_model,
        fallback_model_name=config.gemini_fallback_model,
    )
    report = gemini.analyze_weekly_telemetry(weekly_data)

    period_start = weekly_data["period_start"]
    period_end = weekly_data["period_end"]
    report_header = (
        f"# BioTrack AI Weekly Summary — {period_start} – {period_end}\n\n"
    )
    full_markdown = report_header + report
    saved_path = save_report_markdown(full_markdown, report_date=today, is_weekly=True)
    logger.info("Saved weekly summary to: %s", saved_path)

    email_service = EmailService(
        smtp_host=config.smtp_host,
        smtp_port=config.smtp_port,
        smtp_user=config.smtp_user,
        smtp_password=config.smtp_password,
        email_to=config.email_to,
    )
    email_service.send_weekly_report(
        period_start=period_start,
        period_end=period_end,
        report_markdown=full_markdown,
    )


def main() -> None:
    setup_logging()
    args = parse_args()
    config = load_config()
    today = date.today()

    if args.weekly:
        run_weekly_pipeline(config, today)
    else:
        run_daily_pipeline(config, today, sync_only=args.sync_only)


if __name__ == "__main__":
    main()