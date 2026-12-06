import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

logger = logging.getLogger(__name__)


class GarminService:
    """Service responsible for authenticating with Garmin Connect
    and fetching physiological telemetry data."""

    def __init__(
        self,
        email: str,
        password: str,
        token_dir: str | Path = ".garminconnect",
        cycling_ftp: int | None = None,
    ) -> None:
        self._email = email
        self._password = password
        self._token_dir = Path(token_dir)
        self._cycling_ftp = cycling_ftp
        self._client: Garmin | None = None

    def authenticate(self) -> None:
        """
        Authenticate the client with Garmin Connect.
        Attempts to restore a saved session from disk; if missing or expired,
        performs a full credential login and persists new session tokens.
        """
        if self._token_dir.exists() and any(self._token_dir.iterdir()):
            try:
                logger.info(
                    "Attempting to load saved Garmin session from: %s", self._token_dir
                )
                garmin = Garmin()
                garmin.login(tokenstore=str(self._token_dir))
                self._client = garmin
                logger.info("Successfully authenticated using saved tokens.")
                return
            except Exception as exc:
                logger.warning(
                    "Failed to restore session from tokens (%s). "
                    "Re-authentication required.",
                    exc,
                )

        self._login_with_credentials()

    def _login_with_credentials(self) -> None:
        """Perform full email/password login (supporting 2FA) and save tokens."""
        try:
            logger.info("Logging in to Garmin Connect using credentials...")
            garmin = Garmin(email=self._email, password=self._password)
            garmin.login()

            self._token_dir.mkdir(parents=True, exist_ok=True)
            garmin.client.dump(str(self._token_dir))
            self._client = garmin
            logger.info(
                "Successfully logged in and saved session tokens to: %s", self._token_dir
            )
        except (
            GarminConnectAuthenticationError,
            GarminConnectConnectionError,
            GarminConnectTooManyRequestsError,
        ) as exc:
            logger.error("Critical error during Garmin Connect authentication: %s", exc)
            raise

    @property
    def client(self) -> Garmin:
        """Return the initialized Garmin client or raise if not authenticated."""
        if self._client is None:
            raise RuntimeError(
                "Garmin client is not authenticated. "
                "Call authenticate() first."
            )
        return self._client

    def get_daily_summary(self, target_date: date | None = None) -> dict[str, Any]:
        """Fetch daily summary metrics (steps, calories, resting HR, stress,
        Body Battery)."""
        date_str = self._format_date(target_date)
        raw_stats = self.client.get_user_summary(date_str)

        return {
            "date": date_str,
            "steps": raw_stats.get("totalSteps"),
            "step_goal": raw_stats.get("dailyStepGoal"),
            "active_kilocalories": raw_stats.get("activeKilocalories"),
            "bmr_kilocalories": raw_stats.get("bmrKilocalories"),
            "resting_heart_rate": raw_stats.get("restingHeartRate"),
            "min_heart_rate": raw_stats.get("minHeartRate"),
            "max_heart_rate": raw_stats.get("maxHeartRate"),
            "average_stress_level": raw_stats.get("averageStressLevel"),
            "max_stress_level": raw_stats.get("maxStressLevel"),
            "body_battery_charged": raw_stats.get("bodyBatteryChargedValue"),
            "body_battery_drained": raw_stats.get("bodyBatteryDrainedValue"),
            "body_battery_highest": raw_stats.get("bodyBatteryHighestValue"),
            "body_battery_lowest": raw_stats.get("bodyBatteryLowestValue"),
            "body_battery_most_recent": raw_stats.get("bodyBatteryMostRecentValue"),
        }

    def get_sleep_metrics(self, target_date: date | None = None) -> dict[str, Any]:
        """Fetch detailed sleep metrics, timestamps, sleep stages, and overnight HRV."""
        date_str = self._format_date(target_date)
        raw_sleep = self.client.get_sleep_data(date_str)
        daily_sleep = raw_sleep.get("dailySleepDTO", {})

        def _sec_to_min(seconds: int | None) -> int | None:
            return round(seconds / 60) if seconds is not None else None

        sleep_time_minutes = _sec_to_min(daily_sleep.get("sleepTimeSeconds"))
        deep_sleep_minutes = _sec_to_min(daily_sleep.get("deepSleepSeconds"))
        light_sleep_minutes = _sec_to_min(daily_sleep.get("lightSleepSeconds"))
        rem_sleep_minutes = _sec_to_min(daily_sleep.get("remSleepSeconds"))

        # Sanity check: Garmin occasionally returns erroneous sleepTimeSeconds (e.g. >15h)
        if sleep_time_minutes is not None and sleep_time_minutes > 900:
            phases_sum = sum(
                m
                for m in (deep_sleep_minutes, light_sleep_minutes, rem_sleep_minutes)
                if m is not None
            )
            if 0 < phases_sum <= 900:
                logger.warning(
                    "Detected sleep_time_minutes=%s artifact for %s — "
                    "replacing with sum of sleep stages: %s min",
                    sleep_time_minutes,
                    date_str,
                    phases_sum,
                )
                sleep_time_minutes = phases_sum
            else:
                logger.warning(
                    "Detected unrealistic sleep_time_minutes=%s for %s — setting None",
                    sleep_time_minutes,
                    date_str,
                )
                sleep_time_minutes = None

        return {
            "date": date_str,
            "sleep_start_local": self._format_local_timestamp_ms(
                daily_sleep.get("sleepStartTimestampLocal")
            ),
            "sleep_end_local": self._format_local_timestamp_ms(
                daily_sleep.get("sleepEndTimestampLocal")
            ),
            "sleep_time_minutes": sleep_time_minutes,
            "deep_sleep_minutes": deep_sleep_minutes,
            "light_sleep_minutes": light_sleep_minutes,
            "rem_sleep_minutes": rem_sleep_minutes,
            "awake_minutes": _sec_to_min(daily_sleep.get("awakeSleepSeconds")),
            "sleep_score": daily_sleep.get("sleepScores", {})
            .get("overall", {})
            .get("value"),
            "avg_overnight_hrv": raw_sleep.get("avgOvernightHrv"),
            "hrv_status": raw_sleep.get("hrvStatus"),
        }

    @staticmethod
    def _parse_zones(
        raw_zones: list[dict[str, Any]] | None, boundary_key: str
    ) -> dict[str, dict[str, float | int]] | None:
        """Convert Garmin time-in-zones list into a Z1..Zn dictionary (minutes and %)."""
        if not raw_zones:
            return None

        total_secs = sum(float(z.get("secsInZone") or 0.0) for z in raw_zones)
        if total_secs <= 0:
            return None

        parsed: dict[str, dict[str, float | int]] = {}
        for z in sorted(raw_zones, key=lambda item: item.get("zoneNumber", 0)):
            zone_num = z.get("zoneNumber")
            secs = float(z.get("secsInZone") or 0.0)
            if zone_num is None or secs <= 0:
                continue

            entry: dict[str, float | int] = {
                "minutes": round(secs / 60, 1),
                "percent": round((secs / total_secs) * 100, 1),
            }
            if z.get("zoneLowBoundary") is not None:
                entry[boundary_key] = z["zoneLowBoundary"]
            parsed[f"Z{zone_num}"] = entry

        return parsed or None

    def _get_activity_zones(
        self, activity_id: int
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Fetch time spent in heart rate and power zones for a single activity."""
        hr_zones: dict[str, Any] | None = None
        power_zones: dict[str, Any] | None = None

        try:
            raw_hr = self.client.get_activity_hr_in_timezones(activity_id)
            hr_zones = self._parse_zones(raw_hr, boundary_key="low_bpm")
        except Exception as exc:
            logger.debug("No HR zones for activity %s: %s", activity_id, exc)

        try:
            raw_power = self.client.get_activity_power_in_timezones(activity_id)
            power_zones = self._parse_zones(raw_power, boundary_key="low_watts")
        except Exception as exc:
            logger.debug("No power zones for activity %s: %s", activity_id, exc)

        return hr_zones, power_zones

    def get_activities_for_date(
        self, target_date: date | None = None
    ) -> list[dict[str, Any]]:
        """Fetch training activities recorded on a given date along with HR/power
        zones and calculated IF/TSS."""
        date_str = self._format_date(target_date)
        raw_activities = self.client.get_activities_by_date(date_str, date_str)

        def _round_optional(value: float | None, digits: int = 1) -> float | None:
            return round(value, digits) if value is not None else None

        parsed_activities: list[dict[str, Any]] = []
        for act in raw_activities:
            activity_id = act.get("activityId")
            duration_sec = float(act.get("duration") or 0.0)
            avg_power = act.get("avgPower")
            norm_power = act.get("normPower")
            garmin_tss = act.get("trainingStressScore")

            intensity_factor: float | None = None
            tss: float | None = _round_optional(garmin_tss, 1)
            tss_source: str | None = "garmin" if tss is not None else None

            if norm_power is not None and self._cycling_ftp:
                intensity_factor = round(norm_power / self._cycling_ftp, 2)
                if tss is None and duration_sec > 0:
                    raw_if = norm_power / self._cycling_ftp
                    tss = round(
                        (duration_sec * norm_power * raw_if)
                        / (self._cycling_ftp * 3600)
                        * 100,
                        1,
                    )
                    tss_source = "calculated_from_ftp"

            hr_zones, power_zones = (
                self._get_activity_zones(activity_id)
                if activity_id is not None
                else (None, None)
            )

            parsed_activities.append({
                "activity_id": activity_id,
                "name": act.get("activityName"),
                "type": act.get("activityType", {}).get("typeKey"),
                "start_time_local": act.get("startTimeLocal"),
                "duration_minutes": round(duration_sec / 60, 1),
                "distance_km": round(act.get("distance", 0) / 1000, 2),
                "calories": act.get("calories"),
                "average_hr": act.get("averageHR"),
                "max_hr": act.get("maxHR"),
                "average_power_watts": _round_optional(avg_power, 1),
                "normalized_power_watts": _round_optional(norm_power, 1),
                "intensity_factor": intensity_factor,
                "tss": tss,
                "tss_source": tss_source,
                "activity_training_load": _round_optional(
                    act.get("activityTrainingLoad"), 1
                ),
                "aerobic_training_effect": _round_optional(
                    act.get("aerobicTrainingEffect"), 1
                ),
                "anaerobic_training_effect": _round_optional(
                    act.get("anaerobicTrainingEffect"), 1
                ),
                "hr_zones": hr_zones,
                "power_zones": power_zones,
            })
        return parsed_activities

    def get_training_status_and_vo2max(
        self, target_date: date | None = None
    ) -> dict[str, Any] | None:
        """Fetch current VO2 Max, training status, ACWR, and training load balance."""
        date_str = self._format_date(target_date)
        try:
            raw_status = self.client.get_training_status(date_str)
        except Exception as exc:
            logger.warning("Failed to fetch training status: %s", exc)
            return None

        if not raw_status:
            return None

        vo2_block = raw_status.get("mostRecentVO2Max") or {}
        cycling_vo2 = (vo2_block.get("cycling") or {}).get("vo2MaxPreciseValue")
        generic_vo2 = (vo2_block.get("generic") or {}).get("vo2MaxPreciseValue")

        # Extract metrics from the primary training device
        status_map = (
            raw_status.get("mostRecentTrainingStatus") or {}
        ).get("latestTrainingStatusData") or {}
        primary_status: dict[str, Any] = next(iter(status_map.values()), {})
        acute_dto = primary_status.get("acuteTrainingLoadDTO") or {}

        balance_map = (
            raw_status.get("mostRecentTrainingLoadBalance") or {}
        ).get("metricsTrainingLoadBalanceDTOMap") or {}
        primary_balance: dict[str, Any] = next(iter(balance_map.values()), {})

        def _round_opt(val: float | int | None, digits: int = 1) -> float | None:
            return round(float(val), digits) if val is not None else None

        return {
            "cycling_vo2_max": cycling_vo2,
            "generic_vo2_max": generic_vo2,
            "training_status": primary_status.get("trainingStatusFeedbackPhrase"),
            "fitness_trend": primary_status.get("fitnessTrend"),
            "acute_load": acute_dto.get("dailyTrainingLoadAcute"),
            "chronic_load": acute_dto.get("dailyTrainingLoadChronic"),
            "acwr": acute_dto.get("dailyAcuteChronicWorkloadRatio"),
            "acwr_status": acute_dto.get("acwrStatus"),
            "monthly_load_aerobic_low": _round_opt(
                primary_balance.get("monthlyLoadAerobicLow")
            ),
            "monthly_load_aerobic_low_target": [
                primary_balance.get("monthlyLoadAerobicLowTargetMin"),
                primary_balance.get("monthlyLoadAerobicLowTargetMax"),
            ],
            "monthly_load_aerobic_high": _round_opt(
                primary_balance.get("monthlyLoadAerobicHigh")
            ),
            "monthly_load_aerobic_high_target": [
                primary_balance.get("monthlyLoadAerobicHighTargetMin"),
                primary_balance.get("monthlyLoadAerobicHighTargetMax"),
            ],
            "monthly_load_anaerobic": _round_opt(
                primary_balance.get("monthlyLoadAnaerobic")
            ),
            "monthly_load_balance_feedback": primary_balance.get(
                "trainingBalanceFeedbackPhrase"
            ),
        }

    def get_latest_body_composition(
        self, reference_date: date | None = None, lookback_days: int = 7
    ) -> dict[str, Any] | None:
        """Fetch the most recent body weight and composition entry within the last N days."""
        end_date = reference_date or date.today()
        start_date = end_date - timedelta(days=lookback_days)

        raw_body = self.client.get_body_composition(
            start_date.isoformat(), end_date.isoformat()
        )
        entries = raw_body.get("dateWeightList", [])
        if not entries:
            return None

        latest = max(
            entries,
            key=lambda item: (
                item.get("calendarDate") or "",
                item.get("timestampGMT") or 0,
            ),
        )
        weight_grams = latest.get("weight")
        muscle_grams = latest.get("muscleMass")
        bone_grams = latest.get("boneMass")
        raw_metabolic_age = latest.get("metabolicAge")

        valid_metabolic_age = (
            int(raw_metabolic_age)
            if isinstance(raw_metabolic_age, (int, float))
            and 10 <= raw_metabolic_age <= 120
            else None
        )

        def _positive_or_none(val: float | int | None) -> float | int | None:
            return val if (val is not None and val > 0) else None

        raw_bmi = _positive_or_none(latest.get("bmi"))
        raw_fat = _positive_or_none(latest.get("bodyFat"))
        raw_water = _positive_or_none(latest.get("bodyWater"))
        valid_muscle = _positive_or_none(muscle_grams)
        valid_bone = _positive_or_none(bone_grams)

        return {
            "date": latest.get("calendarDate"),
            "weight_kg": (
                round(weight_grams / 1000, 2)
                if (weight_grams and weight_grams > 0)
                else None
            ),
            "bmi": round(raw_bmi, 1) if raw_bmi is not None else None,
            "body_fat_percent": round(raw_fat, 1) if raw_fat is not None else None,
            "body_water_percent": round(raw_water, 1) if raw_water is not None else None,
            "muscle_mass_kg": (
                round(valid_muscle / 1000, 2) if valid_muscle is not None else None
            ),
            "bone_mass_kg": (
                round(valid_bone / 1000, 2) if valid_bone is not None else None
            ),
            "visceral_fat": _positive_or_none(latest.get("visceralFat")),
            "metabolic_age": valid_metabolic_age,
        }

    def collect_full_daily_telemetry(
        self,
        target_date: date | None = None,
        sleep_date: date | None = None,
    ) -> dict[str, Any]:
        """Aggregate full-day summary and activities from target_date together with
        sleep and morning readiness metrics from the night ending on sleep_date."""
        activity_date = target_date or (date.today() - timedelta(days=1))
        night_date = sleep_date or (activity_date + timedelta(days=1))
        morning_summary = self.get_daily_summary(night_date)

        return {
            "collected_at": datetime.now().isoformat(timespec="seconds"),
            "summary_and_activities_date": activity_date.isoformat(),
            "sleep_wake_date": night_date.isoformat(),
            "summary": self.get_daily_summary(activity_date),
            "sleep": self.get_sleep_metrics(night_date),
            "morning_status": {
                "date": night_date.isoformat(),
                "resting_heart_rate": morning_summary.get("resting_heart_rate"),
                "body_battery_highest": morning_summary.get("body_battery_highest"),
                "body_battery_most_recent": morning_summary.get(
                    "body_battery_most_recent"
                ),
            },
            "training_status": self.get_training_status_and_vo2max(night_date),
            "body_composition": self.get_latest_body_composition(night_date),
            "activities": self.get_activities_for_date(activity_date),
        }

    @staticmethod
    def _format_date(target_date: date | None) -> str:
        """Convert a date object into the YYYY-MM-DD string required by Garmin API."""
        return (target_date or date.today()).isoformat()

    @staticmethod
    def _format_local_timestamp_ms(timestamp_ms: int | None) -> str | None:
        """Convert Garmin's local millisecond timestamp into YYYY-MM-DD HH:MM."""
        if timestamp_ms is None:
            return None
        dt = datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
        return dt.strftime("%Y-%m-%d %H:%M")