from __future__ import annotations

from datetime import datetime
from typing import Any

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from src.config import load_config
from src.repositories.telemetry_repository import (
    DailyTelemetryRecord,
    TelemetryRepository,
)

st.set_page_config(
    page_title="BioTrack AI — Telemetry & Recovery Dashboard",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def get_repository() -> TelemetryRepository:
    """Initialize and cache the database repository connection."""
    config = load_config()
    return TelemetryRepository(config.dashboard_database_url)


@st.cache_data(ttl=300)
def fetch_records(days: int) -> list[dict[str, Any]]:
    """Fetch database records and serialize them into Streamlit cache-friendly dicts."""
    repo = get_repository()
    records: list[DailyTelemetryRecord] = repo.get_dashboard_records(days=days)

    serialized: list[dict[str, Any]] = []
    for r in records:
        raw = r.raw_telemetry or {}
        sleep_raw = raw.get("sleep") or {}
        body_raw = raw.get("body_composition") or {}
        training_status = raw.get("training_status") or {}
        activities = raw.get("activities") or []
        summary_raw = raw.get("summary") or {}

        day_tss = sum(
            float(
                act.get("tss")
                or act.get("training_stress_score")
                or act.get("estimated_tss")
                or act.get("activity_training_load")
                or 0.0
            )
            for act in activities
        )
        if day_tss == 0.0 and r.total_training_load:
            day_tss = float(r.total_training_load)

        serialized.append({
            "report_date": r.report_date.isoformat(),
            "collected_at": r.collected_at.strftime("%Y-%m-%d %H:%M"),
            "steps": r.steps,
            "step_goal": summary_raw.get("step_goal"),
            "active_kilocalories": r.active_kilocalories,
            "bmr_kilocalories": r.bmr_kilocalories,
            "resting_heart_rate": r.resting_heart_rate,
            "average_stress_level": r.average_stress_level,
            "sleep_time_minutes": r.sleep_time_minutes,
            "deep_sleep_minutes": r.deep_sleep_minutes,
            "rem_sleep_minutes": r.rem_sleep_minutes,
            "light_sleep_minutes": sleep_raw.get("light_sleep_minutes"),
            "sleep_score": r.sleep_score,
            "sleep_start_local": sleep_raw.get("sleep_start_local"),
            "sleep_end_local": sleep_raw.get("sleep_end_local"),
            "morning_body_battery": r.morning_body_battery,
            "weight_kg": r.weight_kg,
            "body_fat_percent": r.body_fat_percent,
            "muscle_mass_kg": r.muscle_mass_kg,
            "visceral_fat": body_raw.get("visceral_fat"),
            "total_training_minutes": r.total_training_minutes or 0.0,
            "total_training_load": r.total_training_load or 0.0,
            "total_tss": round(day_tss, 1),
            "cycling_vo2_max": training_status.get("cycling_vo2_max"),
            "acute_load": training_status.get("acute_load"),
            "chronic_load": training_status.get("chronic_load"),
            "acwr": training_status.get("acwr"),
            "training_status": training_status.get("training_status"),
            "aerobic_low": training_status.get("monthly_load_aerobic_low"),
            "aerobic_high": training_status.get("monthly_load_aerobic_high"),
            "anaerobic": training_status.get("monthly_load_anaerobic"),
            "activities": activities,
            "report_markdown": r.report_markdown,
        })
    return serialized


def _format_minutes(minutes: int | float | None) -> str:
    if minutes is None:
        return "—"
    total = int(round(minutes))
    return f"{total // 60}h {total % 60:02d}m"


def _latest_valid(records: list[dict[str, Any]], key: str) -> tuple[Any, Any]:
    """Return the latest and second-latest non-null values for a given metric."""
    valid = [r[key] for r in records if r.get(key) is not None]
    if not valid:
        return None, None
    if len(valid) == 1:
        return valid[-1], None
    return valid[-1], valid[-2]


def main() -> None:
    with st.sidebar:
        st.title("📈 BioTrack AI")
        st.caption("Garmin Telemetry & AI Training Reports")

        days_range = st.selectbox(
            "History range (days)",
            options=[7, 14, 30, 60, 90],
            index=1,
        )

        if st.button("🔄 Refresh database data", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

        st.divider()
        st.caption(f"Last UI refresh: {datetime.now().strftime('%H:%M:%S')}")

    try:
        records = fetch_records(days_range)
    except Exception as exc:
        st.error(f"Database connection error: {exc}")
        st.stop()

    if not records:
        st.warning("No telemetry records found for the selected time range.")
        st.stop()

    latest = records[-1]
    st.title(f"BioTrack AI — Dashboard ({latest['report_date']})")
    st.caption(f"Last record sync: {latest['collected_at']}")

    # --- TOP KPI BAR ---
    col1, col2, col3, col4, col5, col6 = st.columns(6)

    w_curr, w_prev = _latest_valid(records, "weight_kg")
    w_delta = f"{w_curr - w_prev:+.2f} kg" if (w_curr and w_prev) else None
    col1.metric(
        "Body Weight",
        f"{w_curr:.2f} kg" if w_curr else "—",
        delta=w_delta,
        delta_color="inverse",
    )

    rhr_curr, rhr_prev = _latest_valid(records, "resting_heart_rate")
    rhr_delta = f"{rhr_curr - rhr_prev:+d} bpm" if (rhr_curr and rhr_prev) else None
    col2.metric(
        "Morning RHR",
        f"{rhr_curr} bpm" if rhr_curr else "—",
        delta=rhr_delta,
        delta_color="inverse",
    )

    sleep_min = latest.get("sleep_time_minutes")
    sleep_score = latest.get("sleep_score")
    col3.metric(
        "Sleep (Last Night)",
        _format_minutes(sleep_min),
        delta=f"Score: {sleep_score}/100" if sleep_score is not None else None,
        delta_color="off",
    )

    bb_curr, bb_prev = _latest_valid(records, "morning_body_battery")
    bb_delta = f"{bb_curr - bb_prev:+d}" if (bb_curr and bb_prev) else None
    col4.metric(
        "Body Battery",
        f"{bb_curr}/100" if bb_curr is not None else "—",
        delta=bb_delta,
    )

    steps_curr = latest.get("steps")
    step_goal = latest.get("step_goal") or 6000
    col5.metric(
        "Steps (Yesterday)",
        f"{steps_curr:,}",
        delta=f"{steps_curr - step_goal:+d} vs goal ({step_goal})"
        if steps_curr is not None
        else None,
    )

    tss_curr = latest.get("total_tss", 0.0)
    train_min = latest.get("total_training_minutes", 0.0)
    col6.metric(
        "Training (Yesterday)",
        f"{tss_curr:.0f} TSS" if tss_curr > 0 else "Rest Day",
        delta=f"{train_min:.0f} min" if train_min > 0 else "0 min",
        delta_color="off",
    )

    st.divider()

    dates = [r["report_date"] for r in records]

    tab_recovery, tab_training, tab_body, tab_reports = st.tabs([
        "😴 Sleep & Recovery",
        "🚴 Training, NEAT & VO2 Max",
        "⚖️ Body Composition",
        "📝 AI Reports",
    ])

    # === TAB 1: SLEEP & RECOVERY ===
    with tab_recovery:
        c1, c2 = st.columns(2)

        with c1:
            fig_sleep = go.Figure()
            fig_sleep.add_trace(go.Bar(
                name="Deep Sleep (min)",
                x=dates,
                y=[r["deep_sleep_minutes"] or 0 for r in records],
                marker_color="#1f77b4",
            ))
            fig_sleep.add_trace(go.Bar(
                name="REM (min)",
                x=dates,
                y=[r["rem_sleep_minutes"] or 0 for r in records],
                marker_color="#9467bd",
            ))
            fig_sleep.add_trace(go.Bar(
                name="Light Sleep (min)",
                x=dates,
                y=[r["light_sleep_minutes"] or 0 for r in records],
                marker_color="#7f7f7f",
            ))
            fig_sleep.update_layout(
                title="Sleep Architecture (minutes)",
                barmode="stack",
                height=380,
                legend=dict(orientation="h", y=1.12),
                margin=dict(l=20, r=20, t=60, b=20),
            )
            st.plotly_chart(fig_sleep, use_container_width=True)

        with c2:
            fig_rhr = make_subplots(specs=[[{"secondary_y": True}]])
            fig_rhr.add_trace(
                go.Scatter(
                    name="Morning RHR (bpm)",
                    x=dates,
                    y=[r["resting_heart_rate"] for r in records],
                    mode="lines+markers",
                    line=dict(color="#d62728", width=3),
                ),
                secondary_y=False,
            )
            fig_rhr.add_trace(
                go.Scatter(
                    name="Morning Body Battery",
                    x=dates,
                    y=[r["morning_body_battery"] for r in records],
                    mode="lines+markers",
                    line=dict(color="#2ca02c", width=2, dash="dot"),
                ),
                secondary_y=True,
            )
            fig_rhr.update_layout(
                title="Resting Heart Rate (RHR) vs. Body Battery",
                height=380,
                legend=dict(orientation="h", y=1.12),
                margin=dict(l=20, r=20, t=60, b=20),
            )
            fig_rhr.update_yaxes(title_text="RHR [bpm]", secondary_y=False)
            fig_rhr.update_yaxes(
                title_text="Body Battery [0-100]", range=[0, 105], secondary_y=True
            )
            st.plotly_chart(fig_rhr, use_container_width=True)

    # === TAB 2: TRAINING, NEAT & VO2 MAX ===
    with tab_training:
        c1, c2 = st.columns(2)

        with c1:
            fig_steps = go.Figure()
            fig_steps.add_trace(go.Bar(
                name="Daily Steps",
                x=dates,
                y=[r["steps"] or 0 for r in records],
                marker_color="#17becf",
            ))
            fig_steps.add_trace(go.Scatter(
                name="Daily Goal (Garmin)",
                x=dates,
                y=[r.get("step_goal") or 6000 for r in records],
                mode="lines+markers",
                line=dict(color="#ff7f0e", width=2, dash="dash"),
                marker=dict(size=6),
            ))
            fig_steps.update_layout(
                title="Non-Exercise Activity — Daily Steps (Previous Day)",
                height=380,
                legend=dict(orientation="h", y=1.12),
                margin=dict(l=20, r=20, t=60, b=20),
            )
            st.plotly_chart(fig_steps, use_container_width=True)

        with c2:
            fig_load = make_subplots(specs=[[{"secondary_y": True}]])
            fig_load.add_trace(
                go.Bar(
                    name="Training Load (TSS / Load)",
                    x=dates,
                    y=[r["total_tss"] for r in records],
                    marker_color="#ff7f0e",
                    opacity=0.75,
                ),
                secondary_y=False,
            )
            fig_load.add_trace(
                go.Scatter(
                    name="ACWR",
                    x=dates,
                    y=[r["acwr"] for r in records],
                    mode="lines+markers",
                    line=dict(color="#1f77b4", width=3),
                ),
                secondary_y=True,
            )
            fig_load.update_layout(
                title="Training Load (TSS) & ACWR Ratio",
                height=380,
                legend=dict(orientation="h", y=1.12),
                margin=dict(l=20, r=20, t=60, b=20),
            )
            fig_load.update_yaxes(title_text="TSS / Load", secondary_y=False)
            fig_load.update_yaxes(title_text="ACWR", secondary_y=True)
            st.plotly_chart(fig_load, use_container_width=True)

        st.subheader("Current 4-Week Load Balance & Fitness")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric(
            "Cycling VO2 Max",
            f"{latest['cycling_vo2_max']}" if latest.get("cycling_vo2_max") else "—",
        )
        m2.metric(
            "Low Aerobic (4w)",
            f"{latest['aerobic_low']}" if latest.get("aerobic_low") else "—",
        )
        m3.metric(
            "High Aerobic (4w)",
            f"{latest['aerobic_high']}" if latest.get("aerobic_high") else "—",
        )
        m4.metric(
            "Anaerobic (4w)",
            f"{latest['anaerobic']}" if latest.get("anaerobic") else "—",
        )

    # === TAB 3: BODY COMPOSITION ===
    with tab_body:
        c1, c2 = st.columns(2)

        with c1:
            fig_weight = make_subplots(specs=[[{"secondary_y": True}]])
            fig_weight.add_trace(
                go.Scatter(
                    name="Body Weight (kg)",
                    x=dates,
                    y=[r["weight_kg"] for r in records],
                    mode="lines+markers",
                    connectgaps=True,
                    line=dict(color="#1f77b4", width=3),
                ),
                secondary_y=False,
            )
            fig_weight.add_trace(
                go.Scatter(
                    name="Muscle Mass (kg)",
                    x=dates,
                    y=[r["muscle_mass_kg"] for r in records],
                    mode="lines+markers",
                    connectgaps=True,
                    line=dict(color="#2ca02c", width=2, dash="dash"),
                ),
                secondary_y=True,
            )
            fig_weight.update_layout(
                title="Body Weight & Muscle Mass Trend (kg)",
                height=380,
                legend=dict(orientation="h", y=1.12),
                margin=dict(l=20, r=20, t=60, b=20),
            )
            fig_weight.update_yaxes(title_text="Body Weight [kg]", secondary_y=False)
            fig_weight.update_yaxes(title_text="Muscle Mass [kg]", secondary_y=True)
            st.plotly_chart(fig_weight, use_container_width=True)

        with c2:
            fig_fat = make_subplots(specs=[[{"secondary_y": True}]])
            fig_fat.add_trace(
                go.Scatter(
                    name="Body Fat (%)",
                    x=dates,
                    y=[r["body_fat_percent"] for r in records],
                    mode="lines+markers",
                    connectgaps=True,
                    line=dict(color="#d62728", width=3),
                ),
                secondary_y=False,
            )
            fig_fat.add_trace(
                go.Scatter(
                    name="Visceral Fat",
                    x=dates,
                    y=[r["visceral_fat"] for r in records],
                    mode="lines+markers",
                    connectgaps=True,
                    line=dict(color="#9467bd", width=2, dash="dot"),
                ),
                secondary_y=True,
            )
            fig_fat.update_layout(
                title="Body Fat (%) & Visceral Fat",
                height=380,
                legend=dict(orientation="h", y=1.12),
                margin=dict(l=20, r=20, t=60, b=20),
            )
            fig_fat.update_yaxes(title_text="Body Fat [%]", secondary_y=False)
            fig_fat.update_yaxes(title_text="Visceral Fat", secondary_y=True)
            st.plotly_chart(fig_fat, use_container_width=True)

    # === TAB 4: AI REPORTS ===
    with tab_reports:
        available_dates = [r["report_date"] for r in reversed(records)]
        selected_date = st.selectbox(
            "Select report date:",
            options=available_dates,
            index=0,
        )
        selected_record = next(
            r for r in records if r["report_date"] == selected_date
        )
        st.markdown(selected_record["report_markdown"])


if __name__ == "__main__":
    main()