"""Service for appending daily telemetry and AI reports to Google Docs."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from google.oauth2 import service_account
from googleapiclient.discovery import build

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/documents"]
LOCAL_TZ = ZoneInfo(os.getenv("TZ", "UTC"))


class GDocsService:
    """Handles appending formatted entries to the end of Google Docs documents."""

    def __init__(
        self,
        service_account_file: str,
        telemetry_doc_id: str | None = None,
        reports_doc_id: str | None = None,
    ) -> None:
        sa_path = Path(service_account_file)
        if not sa_path.exists():
            raise FileNotFoundError(
                f"Google Service Account key file not found: {sa_path}"
            )

        credentials = service_account.Credentials.from_service_account_file(
            str(sa_path), scopes=SCOPES
        )
        self.service = build(
            "docs", "v1", credentials=credentials, cache_discovery=False
        )
        self.telemetry_doc_id = (telemetry_doc_id or "").strip() or None
        self.reports_doc_id = (reports_doc_id or "").strip() or None

    def _get_document_text_and_end_index(self, doc_id: str) -> tuple[str, int]:
        """Fetch full document text and the ending insertion index."""
        doc = self.service.documents().get(documentId=doc_id).execute()
        content = doc.get("body", {}).get("content", [])

        chunks: list[str] = []
        end_index = 1
        for element in content:
            if "endIndex" in element:
                end_index = element["endIndex"]
            paragraph = element.get("paragraph")
            if not paragraph:
                continue
            for elem in paragraph.get("elements", []):
                text_run = elem.get("textRun")
                if text_run and "content" in text_run:
                    chunks.append(text_run["content"])

        full_text = "".join(chunks)
        insert_index = max(1, end_index - 1)
        return full_text, insert_index

    def _append_block_if_missing(
        self, doc_id: str, unique_header: str, block_text: str, label: str
    ) -> bool:
        """Append a text block to the end of the document if the header does not exist yet."""
        full_text, insert_index = self._get_document_text_and_end_index(doc_id)

        if unique_header in full_text:
            logger.info(
                "Entry '%s' already exists in %s — skipping duplicate.",
                unique_header,
                label,
            )
            return False

        prefix = "\n\n" if not full_text.endswith("\n\n") else ""
        payload = f"{prefix}{block_text.strip()}\n"

        self.service.documents().batchUpdate(
            documentId=doc_id,
            body={
                "requests": [
                    {
                        "insertText": {
                            "location": {"index": insert_index},
                            "text": payload,
                        }
                    }
                ]
            },
        ).execute()

        logger.info("Appended '%s' to Google Docs (%s).", unique_header, label)
        return True

    def append_daily_report(self, report_date: str, report_markdown: str) -> bool:
        """Append the daily AI report to the end of the biotrack_reports document."""
        if not self.reports_doc_id:
            logger.debug("GDOCS_REPORTS_DOC_ID not set — skipping report sync to Google Docs.")
            return False

        header = f"# BioTrack AI Report — {report_date}"
        cleaned_body = report_markdown.strip()

        lines = cleaned_body.splitlines()
        if lines and "BioTrack AI Report" in lines[0] and report_date in lines[0]:
            cleaned_body = "\n".join(lines[1:]).strip()

        block = f"{header}\n\n{cleaned_body}"
        return self._append_block_if_missing(
            doc_id=self.reports_doc_id,
            unique_header=f"BioTrack AI Report — {report_date}",
            block_text=block,
            label="biotrack_reports",
        )

    def append_daily_telemetry(
        self, telemetry_payload: dict[str, Any], cycling_ftp: int | None = None
    ) -> bool:
        """Format and append daily telemetry to the end of the biotrack_telemetry document."""
        if not self.telemetry_doc_id:
            logger.debug(
                "GDOCS_TELEMETRY_DOC_ID not set — skipping telemetry sync to Google Docs."
            )
            return False

        report_date = (
            telemetry_payload.get("sleep_wake_date")
            or telemetry_payload.get("date")
            or datetime.now(LOCAL_TZ).date().isoformat()
        )
        formatted_block = self.format_telemetry_block(
            telemetry_payload, cycling_ftp=cycling_ftp
        )
        return self._append_block_if_missing(
            doc_id=self.telemetry_doc_id,
            unique_header=f"Telemetry: {report_date}",
            block_text=formatted_block,
            label="biotrack_telemetry",
        )

    @staticmethod
    def _val(value: Any, suffix: str = "") -> str:
        """Return formatted value or 'null' when data is missing."""
        if value is None or value == "":
            return "null"
        return f"{value}{suffix}"

    @staticmethod
    def _format_minutes_hm(minutes: int | float | None) -> str:
        if minutes is None:
            return "null"
        total = int(round(minutes))
        return f"{total // 60}h {total % 60}m"

    @staticmethod
    def _extract_hhmm(timestamp_str: str | None) -> str:
        if not timestamp_str:
            return "null"
        time_part = timestamp_str.replace("T", " ").split(" ")[-1]
        return time_part[:5] if len(time_part) >= 5 else time_part

    @classmethod
    def _format_zones_line(cls, zones_dict: dict[str, Any] | None) -> str:
        """Format nested zones dictionary {'Z1': {'minutes': 25.5, ...}}."""
        if not zones_dict:
            return ", ".join(f"Z{z}: null" for z in range(1, 6))

        max_zone = 5
        for key in zones_dict:
            if key.startswith("Z") and key[1:].isdigit():
                max_zone = max(max_zone, int(key[1:]))

        parts: list[str] = []
        for z in range(1, max_zone + 1):
            zone_entry = zones_dict.get(f"Z{z}")
            mins = (
                zone_entry.get("minutes")
                if isinstance(zone_entry, dict)
                else zone_entry
            )
            parts.append(f"Z{z}: {cls._val(mins)}")
        return ", ".join(parts)

    @staticmethod
    def _format_target_range(target_pair: list[Any] | None) -> str:
        if (
            not isinstance(target_pair, list)
            or len(target_pair) < 2
            or target_pair[0] is None
            or target_pair[1] is None
        ):
            return "null"
        return f"{target_pair[0]}-{target_pair[1]}"

    def format_telemetry_block(
        self, payload: dict[str, Any], cycling_ftp: int | None = None
    ) -> str:
        """Build a structured telemetry block matching the biotrack_telemetry template."""
        today_data = payload.get("today_telemetry", payload)
        report_date = (
            today_data.get("sleep_wake_date")
            or today_data.get("date")
            or datetime.now(LOCAL_TZ).date().isoformat()
        )
        prev_date = today_data.get("summary_and_activities_date") or "unknown"

        sleep = today_data.get("sleep") or {}
        morning = today_data.get("morning_status") or {}
        summary = today_data.get("summary") or {}
        activities = today_data.get("activities")
        training_status = today_data.get("training_status") or {}
        body = today_data.get("body_composition") or {}

        # Sleep night dates
        sleep_start_raw = sleep.get("sleep_start_local")
        sleep_end_raw = sleep.get("sleep_end_local")
        night_start_date = (
            sleep_start_raw.replace("T", " ").split(" ")[0]
            if isinstance(sleep_start_raw, str) and len(sleep_start_raw) >= 10
            else prev_date
        )
        night_end_date = (
            sleep_end_raw.replace("T", " ").split(" ")[0]
            if isinstance(sleep_end_raw, str) and len(sleep_end_raw) >= 10
            else report_date
        )

        sleep_min = sleep.get("sleep_time_minutes")
        sleep_hm = self._format_minutes_hm(sleep_min)
        sleep_score = sleep.get("sleep_score")
        sleep_score_str = f"{sleep_score}/100" if sleep_score is not None else "null"

        hrv_val = self._val(sleep.get("avg_overnight_hrv"))
        hrv_stat = self._val(sleep.get("hrv_status"))

        # Previous day steps and activity
        steps = self._val(summary.get("steps"))
        steps_goal = self._val(summary.get("step_goal"))
        stress_avg = self._val(summary.get("average_stress_level"))
        stress_max = self._val(summary.get("max_stress_level"))

        bb_high = self._val(summary.get("body_battery_highest"))
        bb_low = self._val(summary.get("body_battery_lowest"))
        bb_charged = summary.get("body_battery_charged")
        bb_drained = summary.get("body_battery_drained")
        bb_charged_str = f"+{bb_charged}" if bb_charged is not None else "null"
        bb_drained_str = f"-{bb_drained}" if bb_drained is not None else "null"

        # Workouts (null if missing data, [] if confirmed rest day)
        if activities is None:
            activities_lines = ["workouts: null"]
        elif len(activities) == 0:
            activities_lines = ["workouts: []"]
        else:
            activities_lines = ["workouts:"]
            for idx, act in enumerate(activities, start=1):
                name = act.get("name") or act.get("type") or "Workout"
                start_hhmm = self._extract_hhmm(act.get("start_time_local"))
                dur_min = self._val(act.get("duration_minutes"), " min")
                dist_km = self._val(act.get("distance_km"), " km")
                kcal = self._val(act.get("calories"))

                avg_p = self._val(act.get("average_power_watts"), " W")
                np_p = self._val(act.get("normalized_power_watts"), " W")
                if_val = self._val(act.get("intensity_factor"))
                tss_val = self._val(act.get("tss"))
                ftp_val = self._val(cycling_ftp, " W")

                p_zones_str = self._format_zones_line(act.get("power_zones"))

                avg_hr = self._val(act.get("average_hr"), " bpm")
                max_hr = self._val(act.get("max_hr"), " bpm")
                hr_zones_str = self._format_zones_line(act.get("hr_zones"))

                te_aer = self._val(act.get("aerobic_training_effect"))
                te_anaer = self._val(act.get("anaerobic_training_effect"))
                load_val = self._val(act.get("activity_training_load"))

                activities_lines.extend(
                    [
                        f"  {idx}. {name} | start: {start_hhmm} | duration: {dur_min} | distance: {dist_km} | kcal: {kcal}",
                        f"     power: avg {avg_p}, NP {np_p}, IF {if_val}, TSS {tss_val} (FTP base: {ftp_val})",
                        f"     power_zones_min: {p_zones_str}",
                        f"     hr: avg {avg_hr}, max {max_hr}",
                        f"     hr_zones_min: {hr_zones_str}",
                        f"     training_effect: aerobic {te_aer}, anaerobic {te_anaer}, load {load_val}",
                    ]
                )

        # Fitness status and load balance
        status_date = training_status.get("date") or report_date
        vo2_cyc = self._val(training_status.get("cycling_vo2_max"))
        vo2_gen = self._val(training_status.get("generic_vo2_max"))
        tr_stat = self._val(training_status.get("training_status"))
        tr_trend = self._val(training_status.get("fitness_trend"))
        acute_load = self._val(training_status.get("acute_load"))
        chronic_load = self._val(training_status.get("chronic_load"))
        acwr_val = self._val(training_status.get("acwr"))
        acwr_stat = self._val(training_status.get("acwr_status"))

        low_aer = self._val(training_status.get("monthly_load_aerobic_low"))
        low_target = self._format_target_range(
            training_status.get("monthly_load_aerobic_low_target")
        )
        high_aer = self._val(training_status.get("monthly_load_aerobic_high"))
        high_target = self._format_target_range(
            training_status.get("monthly_load_aerobic_high_target")
        )
        anaer_load = self._val(training_status.get("monthly_load_anaerobic"))

        # Body composition
        body_date = body.get("date") or "unknown"
        weight_kg = body.get("weight_kg")
        rel_power = (
            round(cycling_ftp / weight_kg, 2)
            if (cycling_ftp and weight_kg and weight_kg > 0)
            else None
        )
        ftp_body_str = self._val(cycling_ftp, " W")

        lines = [
            f"## Telemetry: {report_date}",
            f"### Sleep & Recovery (night {night_start_date} → {night_end_date})",
            f"sleep_window: {self._extract_hhmm(sleep_start_raw)} - {self._extract_hhmm(sleep_end_raw)}",
            f"sleep_duration_min: {self._val(sleep_min)} ({sleep_hm})",
            f"deep_sleep_min: {self._val(sleep.get('deep_sleep_minutes'))}",
            f"light_sleep_min: {self._val(sleep.get('light_sleep_minutes'))}",
            f"rem_sleep_min: {self._val(sleep.get('rem_sleep_minutes'))}",
            f"awake_min: {self._val(sleep.get('awake_minutes'))}",
            f"sleep_score: {sleep_score_str}",
            f"morning_rhr_bpm: {self._val(morning.get('resting_heart_rate'))}",
            f"overnight_hrv_ms: {hrv_val} (status: {hrv_stat})",
            f"morning_body_battery: {self._val(morning.get('body_battery_highest'))}",
            f"### Previous Day — Activity & Load ({prev_date})",
            f"steps: {steps} (goal: {steps_goal})",
            f"active_calories_kcal: {self._val(summary.get('active_kilocalories'))}",
            f"bmr_kcal: {self._val(summary.get('bmr_kilocalories'))}",
            f"avg_stress: {stress_avg} (max: {stress_max})",
            f"day_body_battery: start {bb_high} -> end {bb_low} (charged: {bb_charged_str}, drained: {bb_drained_str})",
            *activities_lines,
            f"### Performance Status & Load Balance (as of {status_date})",
            f"cycling_vo2max: {vo2_cyc} (general: {vo2_gen})",
            f"training_status: {tr_stat} (trend: {tr_trend})",
            f"acute_load_7d: {acute_load}",
            f"chronic_load_28d: {chronic_load}",
            f"acwr: {acwr_val} ({acwr_stat})",
            f"4wk_balance: low_aerobic {low_aer} (target {low_target}) | high_aerobic {high_aer} (target {high_target}) | anaerobic {anaer_load}",
            f"### Latest Body Composition (measured on {body_date})",
            f"weight_kg: {self._val(weight_kg)}",
            f"relative_power_w_kg: {self._val(rel_power)} (calculated at FTP: {ftp_body_str})",
            f"body_fat_pct: {self._val(body.get('body_fat_percent'))}",
            f"muscle_mass_kg: {self._val(body.get('muscle_mass_kg'))}",
            f"bone_mass_kg: {self._val(body.get('bone_mass_kg'))}",
            f"visceral_fat: {self._val(body.get('visceral_fat'))}",
            f"body_water_pct: {self._val(body.get('body_water_percent'))}",
            f"bmi: {self._val(body.get('bmi'))}",
        ]
        return "\n".join(lines)