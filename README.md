# BioTrack AI

Automated physiological telemetry pipeline, AI recovery/nutrition analyst, and interactive Streamlit dashboard built on top of **Garmin Connect** and the **Google Gemini API**.

## Overview

BioTrack AI ingests daily biometric and training telemetry from Garmin Connect, persists normalized records in PostgreSQL or SQLite, analyzes multi-day recovery and training load trends with Gemini, and delivers structured daily and weekly coaching reports via Markdown files, HTML email, and Google Docs.

### Key Capabilities

- **Garmin Connect Ingestion (`garmin_service.py`)**: Collects previous-day activity summaries, cycling power/HR zone distributions, Intensity Factor (IF) and Training Stress Score (TSS), overnight sleep architecture, HRV, morning resting heart rate, Body Battery, training status (VO2 Max, ACWR, 4-week load balance), and smart-scale body composition.
- **Resilient AI Analysis (`gemini_service.py`)**: Sends structured daily telemetry along with a 7-day rolling context window to Google Gemini, featuring explicit HTTP timeouts, exponential backoff retries on transient `429`/`5xx` errors, and automatic fallback to a secondary model.
- **Macrocycle Reporting (`--weekly`)**: Aggregates 7-day trends and cause-and-effect patterns (sleep onset vs. REM/RHR, NEAT, training volume, and body weight trajectory).
- **Multi-Channel Delivery**: Saves reports locally in `reports/`, sends styled HTML emails via SMTP (`email_service.py`), and appends idempotent structured logs to Google Docs (`gdocs_service.py`) for downstream knowledge bases (e.g., NotebookLM).
- **Interactive Dashboard (`dashboard.py`)**: Streamlit + Plotly web UI visualizing sleep stages, RHR vs. Body Battery, daily steps, TSS/ACWR trends, body composition, and historical AI reports.

## Architecture

```mermaid
flowchart LR
    GC[Garmin Connect API] --> W[Worker CLI<br/>main.py]
    P[Athlete Profile<br/>profile.md] --> W
    W --> DB[(PostgreSQL / SQLite)]
    W <--> GEM[Google Gemini API<br/>Primary + Fallback]
    W --> MD[Markdown Reports<br/>reports/]
    W --> SMTP[HTML Email<br/>SMTP]
    W --> GDOCS[Google Docs API]
    DB --> UI[Streamlit Dashboard<br/>dashboard.py]
```

## Tech Stack

- **Language & Runtime**: Python 3.13, Docker & Docker Compose
- **Data & Persistence**: SQLAlchemy 2.0, PostgreSQL / SQLite
- **AI & Integrations**: `google-genai`, `garminconnect`, `google-api-python-client`, SMTP (`markdown`)
- **Visualization**: Streamlit, Plotly

## Project Structure

```text
biotrack-ai/
├── main.py                              # CLI entrypoint (--sync-only, --weekly, daily pipeline)
├── dashboard.py                         # Streamlit & Plotly visualization app
├── docker-compose.yml                   # Dashboard service + on-demand worker profile
├── Dockerfile                           # Non-root Python 3.13 container image
├── requirements.txt                     # Python dependencies
├── .env.example                         # Environment configuration template
├── profile.example.md                   # Athlete physiological context template
└── src/
    ├── config.py                        # Environment & profile loader/validator
    ├── repositories/
    │   └── telemetry_repository.py      # SQLAlchemy models & trend aggregations
    └── services/
        ├── garmin_service.py            # Garmin auth, token persistence & metric parsing
        ├── gemini_service.py            # Gemini prompts, retry logic & model fallback
        ├── email_service.py             # Markdown-to-HTML SMTP delivery
        └── gdocs_service.py             # Idempotent Google Docs appender
```

## Quick Start

### 1. Clone & Configure

```bash
git clone https://github.com/tomekn82/biotrack-ai.git
cd biotrack-ai

cp .env.example .env
cp profile.example.md profile.md
```

Edit `.env` with your Garmin Connect credentials, `GEMINI_API_KEY`, `CYCLING_FTP`, and database URL, then customize `profile.md` with your physiological parameters and goals.

### 2. Run with Docker Compose

Build the image and start the Streamlit dashboard (available at `http://localhost:8501`):

```bash
docker compose up -d --build dashboard
```

Run the telemetry & AI report worker on demand (or schedule it via `cron` / systemd timer):

```bash
# Full daily pipeline (sync + AI analysis + notifications)
docker compose run --rm worker

# Sync telemetry to database only (skip AI generation)
docker compose run --rm worker --sync-only

# Generate a 7-day macrocycle summary
docker compose run --rm worker --weekly
```

> **Note on Garmin 2FA:** If your Garmin account uses two-factor authentication, run the first login interactively (`docker compose run --rm -it worker --sync-only`) so session tokens are persisted inside `.garminconnect/` for subsequent unattended runs.

## Disclaimer & License

This project is shared *as-is* for educational and portfolio purposes. AI-generated training and nutrition recommendations are informational only and do not constitute medical advice.

Licensed under the [MIT License](LICENSE).