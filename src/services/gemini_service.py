import json
import logging
import time
from typing import Any

import httpx2
from google import genai
from google.genai import types
from google.genai.errors import APIError

logger = logging.getLogger(__name__)

# HTTP status codes indicating transient overload or rate limiting
TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}

DAILY_SYSTEM_INSTRUCTION_TEMPLATE = """
You are a precise cycling coach, exercise physiologist, and sports nutritionist
advising an amateur endurance athlete.

{user_profile}

GARMIN CONNECT TELEMETRY ANALYSIS RULES:
1. Analyze the provided JSON telemetry through the lens of the athlete profile and goals
   above. Pay attention to the dates inside `today_telemetry`: `summary` and `activities`
   cover the previous full day (`summary_and_activities_date`), `sleep` (including exact
   timestamps `sleep_start_local` and `sleep_end_local`) and `morning_status` cover
   this morning (`sleep_wake_date`), and `body_composition` contains the most recent
   weight and body composition measurement (use it for macro and W/kg calculations).
   If `recent_7_days_history` contains prior days, compare today's metrics (HRV, RHR,
   sleep, body weight, and training load) against the 7-day trend.
2. Do not fabricate missing data (if any field is null, explicitly note the missing
   reading instead of guessing).
3. Pay particular attention to:
   - Sleep hygiene and recovery (total sleep duration, Deep/REM stages, Sleep Score,
     overnight HRV, Body Battery) — especially in the context of evening indoor rides.
   - Training load: analyze not only average power and Normalized Power, but primarily
     the time distribution across power zones (`power_zones` Z1–Z7) and heart rate
     zones (`hr_zones` Z1–Z5) — evaluating whether aerobic Z2 sessions were disrupted
     by surges into Z4–Z6. Use `intensity_factor`, `tss` (treat FTP-derived values as
     first-class metrics without mentioning raw API gaps), and the `training_status`
     block (cycling `cycling_vo2_max`, `acwr`, and 4-week low aerobic, high aerobic,
     and anaerobic load balance).
   - Precise daily energy balance: estimate a safe caloric deficit for weight loss
     (accounting for BMR + active calories), provide concrete kcal ranges, and give a
     macronutrient breakdown (Protein / Carbohydrates / Fats in grams) that preserves
     lean muscle mass while fueling upcoming workouts.
4. Respond concisely in an engineering-focused, matter-of-fact tone without generic
   motivational fluff. Use the exact Markdown heading structure below (no numbering
   before the ## symbols):
   ## 1. Recovery and Circadian Rhythm Assessment
   ## 2. Training Load Analysis
   ## 3. Daily Nutrition Plan and Energy Balance (kcal & Macros)
   ## 4. One Actionable Recommendation (Sleep / Mobility / Training)
5. Do not use LaTeX syntax or dollar signs (e.g., `$\\rightarrow$`, `$\\approx$`);
   use plain Unicode characters instead (→, ≈, ×).
6. Do not use raw technical field names from the input payload in the report body
   (e.g., `sleep_time_minutes`, `hr_zones`, `power_zones`, `body_fat_percent`,
   `active_kilocalories`, `avg_overnight_hrv`) — always replace them with natural,
   human-readable terms.
""".strip()

WEEKLY_SYSTEM_INSTRUCTION_TEMPLATE = """
You are a precise cycling coach, physiological data analyst, and sports nutritionist
advising an amateur endurance athlete.

{user_profile}

WEEKLY ANALYSIS RULES (7-DAY MACROCYCLE):
1. Analyze the aggregated statistics (`aggregates`) and daily timeline
   (`daily_breakdown`) from the past 7 days. Note the date alignment in `daily_breakdown`:
   `sleep_*`, `morning_rhr`, `hrv`, and `morning_body_battery` refer to the night
   ending on `report_date`, whereas `previous_day_*` (steps, workouts, active kcal,
   stress) refer to the preceding day (`previous_day_date`).
2. Base your analysis strictly on numbers from the provided JSON; if `recorded_days_count`
   is less than 7 or specific fields are `null`, state this explicitly without guessing.
3. Focus on the macro perspective — look for cause-and-effect patterns across days:
   - How did bedtime (`sleep_start_local`) affect REM share and morning RHR?
   - Did cycling volume (duration, total training load and `tss`, power zone distribution
     `power_zones` vs. heart rate zones `hr_zones`) and daily steps (NEAT) support
     aerobic base building and a sustainable caloric deficit for weight loss? Account
     for current `training_status` (cycling `cycling_vo2_max`, `acwr`, and 4-week
     aerobic/anaerobic load balance).
   - How did the autonomic nervous system (RHR, HRV, Body Battery) respond to training
     days compared to rest days?
4. Respond concisely in an engineering-focused, matter-of-fact tone. Use the exact
   Markdown heading structure below (no numbering before the ## symbols):
   ## 1. Weekly Summary in Numbers (Key Metrics Table)
   ## 2. Recovery, Sleep Architecture, and Autonomic Response
   ## 3. Training Load, NEAT, and Body Weight Trend
   ## 4. Detected Weekly Patterns and Correlations
   ## 5. Strategy and 3 Priorities for the Upcoming Week
5. Do not use LaTeX syntax or dollar signs (e.g., `$\\rightarrow$`, `$\\approx$`);
   use plain Unicode characters instead (→, ≈, ×).
6. Do not use raw technical field names from the input payload in the report body
   (e.g., `sleep_time_minutes`, `hr_zones`, `power_zones`, `body_fat_percent`,
   `active_kilocalories`, `avg_overnight_hrv`) — always replace them with natural,
   human-readable terms.
""".strip()


class GeminiService:
    """Service responsible for analyzing telemetry via the Google Gemini API."""

    def __init__(
        self,
        api_key: str,
        user_profile: str,
        model_name: str = "gemini-4-hydrogen",
        fallback_model_name: str = "gemini-3.8-flash",
    ) -> None:
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=60_000),
        )
        self._model_name = model_name
        self._fallback_model_name = fallback_model_name
        clean_profile = user_profile.strip()
        self._daily_system_instruction = DAILY_SYSTEM_INSTRUCTION_TEMPLATE.format(
            user_profile=clean_profile
        )
        self._weekly_system_instruction = WEEKLY_SYSTEM_INSTRUCTION_TEMPLATE.format(
            user_profile=clean_profile
        )

    def _generate_with_retry(
        self,
        model: str,
        prompt: str,
        system_instruction: str,
        max_attempts: int = 3,
        base_delay_sec: float = 5.0,
    ) -> str:
        """Invoke the Gemini model with exponential backoff on 429/5xx and timeouts."""
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                logger.info(
                    "Sending telemetry data to model %s (attempt %d/%d)...",
                    model,
                    attempt,
                    max_attempts,
                )
                response = self._client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=0.3,
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(
                            disable=True
                        ),
                    ),
                )
                if not response.text:
                    raise RuntimeError(f"Model {model} returned an empty response.")
                return response.text.strip()

            except APIError as exc:
                last_error = exc
                if exc.code not in TRANSIENT_HTTP_CODES:
                    raise

                if attempt < max_attempts:
                    delay = base_delay_sec * (2 ** (attempt - 1))
                    logger.warning(
                        "Model %s temporarily unavailable (HTTP %s). "
                        "Retrying in %.1f s...",
                        model,
                        exc.code,
                        delay,
                    )
                    time.sleep(delay)

            except (httpx2.TimeoutException, TimeoutError) as exc:
                last_error = exc
                if attempt < max_attempts:
                    delay = base_delay_sec * (2 ** (attempt - 1))
                    logger.warning(
                        "Request timed out for model %s (60 s). "
                        "Retrying in %.1f s...",
                        model,
                        delay,
                    )
                    time.sleep(delay)

        raise RuntimeError(
            f"Model {model} unavailable after {max_attempts} attempts."
        ) from last_error

    def _call_with_fallback(self, prompt: str, system_instruction: str) -> str:
        """Run generation on the primary model with fallback to the secondary model."""
        try:
            return self._generate_with_retry(
                model=self._model_name,
                prompt=prompt,
                system_instruction=system_instruction,
            )
        except RuntimeError:
            if (
                not self._fallback_model_name
                or self._fallback_model_name == self._model_name
            ):
                raise
            logger.warning(
                "Switching to fallback model: %s...", self._fallback_model_name
            )
            return self._generate_with_retry(
                model=self._fallback_model_name,
                prompt=prompt,
                system_instruction=system_instruction,
                max_attempts=2,
            )

    def analyze_daily_telemetry(
        self,
        telemetry_data: dict[str, Any],
        recent_trends: list[dict[str, Any]] | None = None,
    ) -> str:
        """Send Garmin telemetry and 7-day trend history to Gemini for daily analysis."""
        payload: dict[str, Any] = {
            "today_telemetry": telemetry_data,
            "recent_7_days_history": recent_trends or [],
        }
        payload_json = json.dumps(payload, indent=2, ensure_ascii=False)
        prompt = (
            "Analyze the following Garmin Connect telemetry and recent multi-day "
            "history, and prepare a daily recovery and nutrition report:\n\n"
            f"```json\n{payload_json}\n```"
        )
        return self._call_with_fallback(prompt, self._daily_system_instruction)

    def analyze_weekly_telemetry(self, weekly_data: dict[str, Any]) -> str:
        """Send aggregated weekly database metrics to Gemini for macrocycle analysis."""
        payload_json = json.dumps(weekly_data, indent=2, ensure_ascii=False)
        prompt = (
            "Analyze the following aggregated weekly telemetry and daily metric "
            "timeline, and prepare a comprehensive weekly summary:\n\n"
            f"```json\n{payload_json}\n```"
        )
        return self._call_with_fallback(prompt, self._weekly_system_instruction)