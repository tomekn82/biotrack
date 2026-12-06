import logging
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    create_engine,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class DailyTelemetryRecord(Base):
    """Daily telemetry, body composition, and generated AI report record."""

    __tablename__ = "daily_telemetry"

    report_date: Mapped[date] = mapped_column(Date, primary_key=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    # Previous day summary
    steps: Mapped[int | None] = mapped_column(Integer)
    active_kilocalories: Mapped[int | None] = mapped_column(Integer)
    bmr_kilocalories: Mapped[int | None] = mapped_column(Integer)
    resting_heart_rate: Mapped[int | None] = mapped_column(Integer)
    average_stress_level: Mapped[int | None] = mapped_column(Integer)

    # Sleep and morning status
    sleep_time_minutes: Mapped[int | None] = mapped_column(Integer)
    deep_sleep_minutes: Mapped[int | None] = mapped_column(Integer)
    rem_sleep_minutes: Mapped[int | None] = mapped_column(Integer)
    sleep_score: Mapped[int | None] = mapped_column(Integer)
    avg_overnight_hrv: Mapped[float | None] = mapped_column(Float)
    hrv_status: Mapped[str | None] = mapped_column(String(32))
    morning_body_battery: Mapped[int | None] = mapped_column(Integer)

    # Body composition (smart scale -> Garmin)
    weight_kg: Mapped[float | None] = mapped_column(Float)
    body_fat_percent: Mapped[float | None] = mapped_column(Float)
    muscle_mass_kg: Mapped[float | None] = mapped_column(Float)

    # Previous day training load
    total_training_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    total_training_load: Mapped[float] = mapped_column(Float, default=0.0)

    # Full raw JSON payload and generated Markdown report
    raw_telemetry: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    report_markdown: Mapped[str] = mapped_column(Text, nullable=False)


class TelemetryRepository:
    """Repository abstracting storage and retrieval of telemetry history
    (PostgreSQL/SQLite)."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        if database_url.startswith("sqlite:///"):
            db_file = Path(database_url.removeprefix("sqlite:///"))
            db_file.parent.mkdir(parents=True, exist_ok=True)

        self._engine: Engine = create_engine(database_url, pool_pre_ping=True)
        Base.metadata.create_all(self._engine)
        logger.info("Database connection initialized.")

    def upsert_daily_record(
        self,
        report_date: date,
        telemetry: dict[str, Any],
        report_markdown: str,
    ) -> None:
        """Insert or update a daily telemetry and report record."""
        summary = telemetry.get("summary") or {}
        sleep = telemetry.get("sleep") or {}
        morning = telemetry.get("morning_status") or {}
        body = telemetry.get("body_composition") or {}
        activities = telemetry.get("activities") or []

        total_minutes = round(
            sum(float(a.get("duration_minutes") or 0) for a in activities), 1
        )
        total_load = round(
            sum(float(a.get("activity_training_load") or 0) for a in activities), 1
        )

        record = DailyTelemetryRecord(
            report_date=report_date,
            collected_at=datetime.fromisoformat(telemetry["collected_at"]),
            steps=summary.get("steps"),
            active_kilocalories=summary.get("active_kilocalories"),
            bmr_kilocalories=summary.get("bmr_kilocalories"),
            resting_heart_rate=morning.get("resting_heart_rate")
            or summary.get("resting_heart_rate"),
            average_stress_level=summary.get("average_stress_level"),
            sleep_time_minutes=sleep.get("sleep_time_minutes"),
            deep_sleep_minutes=sleep.get("deep_sleep_minutes"),
            rem_sleep_minutes=sleep.get("rem_sleep_minutes"),
            sleep_score=sleep.get("sleep_score"),
            avg_overnight_hrv=sleep.get("avg_overnight_hrv"),
            hrv_status=sleep.get("hrv_status"),
            morning_body_battery=morning.get("body_battery_most_recent"),
            weight_kg=body.get("weight_kg"),
            body_fat_percent=body.get("body_fat_percent"),
            muscle_mass_kg=body.get("muscle_mass_kg"),
            total_training_minutes=total_minutes,
            total_training_load=total_load,
            raw_telemetry=telemetry,
            report_markdown=report_markdown,
        )

        with Session(self._engine) as session:
            session.merge(record)
            session.commit()
            logger.info("Saved database record for date: %s", report_date.isoformat())

    def get_recent_trends(
        self, reference_date: date, days: int = 7
    ) -> list[dict[str, Any]]:
        """Fetch summarized metrics from the last N days prior to reference_date,
        clearly separating the report date from previous-day activity metrics."""
        start_date = reference_date - timedelta(days=days)
        stmt = (
            select(DailyTelemetryRecord)
            .where(
                DailyTelemetryRecord.report_date >= start_date,
                DailyTelemetryRecord.report_date < reference_date,
            )
            .order_by(DailyTelemetryRecord.report_date.asc())
        )

        with Session(self._engine) as session:
            rows = session.scalars(stmt).all()

        return [
            {
                "report_date": r.report_date.isoformat(),
                "morning_rhr": r.resting_heart_rate,
                "sleep_min": r.sleep_time_minutes,
                "sleep_score": r.sleep_score,
                "hrv": r.avg_overnight_hrv,
                "weight_kg": r.weight_kg,
                "body_fat_percent": r.body_fat_percent,
                "previous_day_date": (r.report_date - timedelta(days=1)).isoformat(),
                "previous_day_steps": r.steps,
                "previous_day_active_kcal": r.active_kilocalories,
                "previous_day_training_min": r.total_training_minutes,
                "previous_day_training_load": r.total_training_load,
            }
            for r in rows
        ]

    def get_weekly_summary(
        self, end_date: date, days: int = 7
    ) -> dict[str, Any]:
        """Aggregate metrics and a daily timeline over the last N days (inclusive of
        end_date) for weekly macrocycle reporting."""
        start_date = end_date - timedelta(days=days - 1)
        stmt = (
            select(DailyTelemetryRecord)
            .where(
                DailyTelemetryRecord.report_date >= start_date,
                DailyTelemetryRecord.report_date <= end_date,
            )
            .order_by(DailyTelemetryRecord.report_date.asc())
        )

        with Session(self._engine) as session:
            rows = session.scalars(stmt).all()

        def _avg(values: list[float | int]) -> float | None:
            return round(statistics.mean(values), 1) if values else None

        sleep_mins = [
            r.sleep_time_minutes for r in rows if r.sleep_time_minutes is not None
        ]
        deep_mins = [
            r.deep_sleep_minutes for r in rows if r.deep_sleep_minutes is not None
        ]
        rem_mins = [
            r.rem_sleep_minutes for r in rows if r.rem_sleep_minutes is not None
        ]
        sleep_scores = [r.sleep_score for r in rows if r.sleep_score is not None]
        rhrs = [r.resting_heart_rate for r in rows if r.resting_heart_rate is not None]
        hrvs = [r.avg_overnight_hrv for r in rows if r.avg_overnight_hrv is not None]
        body_batteries = [
            r.morning_body_battery for r in rows if r.morning_body_battery is not None
        ]
        steps_list = [r.steps for r in rows if r.steps is not None]
        active_kcals = [
            r.active_kilocalories for r in rows if r.active_kilocalories is not None
        ]
        weights = [
            (r.report_date.isoformat(), r.weight_kg, r.body_fat_percent)
            for r in rows
            if r.weight_kg is not None
        ]

        weight_delta_kg: float | None = None
        if len(weights) >= 2:
            weight_delta_kg = round(weights[-1][1] - weights[0][1], 2)

        total_weekly_tss = 0.0
        latest_training_status: dict[str, Any] | None = None
        daily_breakdown: list[dict[str, Any]] = []

        for r in rows:
            raw = r.raw_telemetry or {}
            raw_sleep = raw.get("sleep") or {}
            raw_activities = raw.get("activities") or []

            if raw.get("training_status"):
                latest_training_status = raw["training_status"]

            day_tss = 0.0
            activities_summary: list[dict[str, Any]] = []
            for act in raw_activities:
                act_tss = (
                    act.get("tss")
                    or act.get("training_stress_score")
                    or act.get("estimated_tss")
                )
                if act_tss is not None:
                    day_tss += float(act_tss)

                activities_summary.append({
                    "name": act.get("name"),
                    "duration_minutes": act.get("duration_minutes"),
                    "normalized_power_watts": act.get("normalized_power_watts"),
                    "intensity_factor": act.get("intensity_factor"),
                    "tss": round(float(act_tss), 1) if act_tss is not None else None,
                    "hr_zones": act.get("hr_zones"),
                    "power_zones": act.get("power_zones"),
                })

            day_tss_rounded = round(day_tss, 1)
            total_weekly_tss += day_tss_rounded

            daily_breakdown.append({
                "report_date": r.report_date.isoformat(),
                "sleep_start_local": raw_sleep.get("sleep_start_local"),
                "sleep_end_local": raw_sleep.get("sleep_end_local"),
                "sleep_min": r.sleep_time_minutes,
                "deep_min": r.deep_sleep_minutes,
                "rem_min": r.rem_sleep_minutes,
                "sleep_score": r.sleep_score,
                "morning_rhr": r.resting_heart_rate,
                "hrv": r.avg_overnight_hrv,
                "morning_body_battery": r.morning_body_battery,
                "weight_kg": r.weight_kg,
                "previous_day_date": (r.report_date - timedelta(days=1)).isoformat(),
                "previous_day_steps": r.steps,
                "previous_day_active_kcal": r.active_kilocalories,
                "previous_day_stress_avg": r.average_stress_level,
                "previous_day_training_min": r.total_training_minutes,
                "previous_day_training_load": r.total_training_load,
                "previous_day_tss": day_tss_rounded,
                "previous_day_activities": activities_summary,
            })

        return {
            "period_start": start_date.isoformat(),
            "period_end": end_date.isoformat(),
            "recorded_days_count": len(rows),
            "aggregates": {
                "total_training_minutes": round(
                    sum(r.total_training_minutes or 0.0 for r in rows), 1
                ),
                "total_training_load": round(
                    sum(r.total_training_load or 0.0 for r in rows), 1
                ),
                "total_tss": round(total_weekly_tss, 1),
                "training_sessions_days": sum(
                    1 for r in rows if (r.total_training_minutes or 0) > 0
                ),
                "total_steps": sum(steps_list) if steps_list else 0,
                "avg_daily_steps": (
                    round(statistics.mean(steps_list)) if steps_list else None
                ),
                "total_active_kcal": sum(active_kcals) if active_kcals else 0,
                "avg_daily_active_kcal": _avg(active_kcals),
                "avg_sleep_minutes": _avg(sleep_mins),
                "avg_deep_sleep_minutes": _avg(deep_mins),
                "avg_rem_sleep_minutes": _avg(rem_mins),
                "avg_sleep_score": _avg(sleep_scores),
                "avg_rhr": _avg(rhrs),
                "min_rhr": min(rhrs) if rhrs else None,
                "max_rhr": max(rhrs) if rhrs else None,
                "avg_hrv": _avg(hrvs),
                "avg_morning_body_battery": _avg(body_batteries),
                "latest_weight_kg": weights[-1][1] if weights else None,
                "latest_body_fat_percent": weights[-1][2] if weights else None,
                "weight_delta_kg": weight_delta_kg,
                "latest_training_status": latest_training_status,
            },
            "daily_breakdown": daily_breakdown,
        }

    def get_dashboard_records(
        self, days: int = 30, end_date: date | None = None
    ) -> list[DailyTelemetryRecord]:
        """Fetch full records from the last N days (ascending by date)
        for the visualization dashboard."""
        reference_end = end_date or date.today()
        start_date = reference_end - timedelta(days=days - 1)
        stmt = (
            select(DailyTelemetryRecord)
            .where(
                DailyTelemetryRecord.report_date >= start_date,
                DailyTelemetryRecord.report_date <= reference_end,
            )
            .order_by(DailyTelemetryRecord.report_date.asc())
        )

        with Session(self._engine) as session:
            return list(session.scalars(stmt).all())