# ⚡ NEPA Outage Prediction (Nigeria)

> A machine learning project that predicts **when the power utility (NEPA/DisCo) will cut electricity** in your area — built from **zero data, collected by me.**

## 🎯 The Problem

NEPA outages in Nigeria are frequent but seemingly random. Can we predict them?
This project answers one question:

> **"Will NEPA supply fail tomorrow in my area?"** (classification)

## 📊 The Data (collected from scratch!)

No public dataset exists for Nigerian residential outage history — so I built
my own collection pipeline:

| Signal | How it's measured |
|---|---|
| Mains power state | Laptop AC/battery switch (via `psutil`) |
| Connectivity | Ping latency to gateway + 8.8.8.8 |
| Timestamp | Sampled every 60 seconds |

- **Collection script:** `src/collect_power_log.py`
- **Raw data lands in:** `data/power_log.csv`

### ⚠️ Measurement caveats (important for honesty)
- If the laptop socket is backed by an **inverter/generator**, AC state won't
  drop during an outage → ping signals become the useful ones
- The laptop must **not sleep** during collection (see README of the repo root)

## 🗓️ Project Plan

- [x] Week 1: Set up logging pipeline, start collecting
- [ ] Week 2–3: Collect + clean data, EDA
- [ ] Week 4: Train classifier (Logistic Regression → Random Forest → XGBoost)
- [ ] Week 5: Polish repo + write-up

## 🧪 Models

1. Baseline: Logistic Regression
2. Random Forest
3. XGBoost

**Target:** `outage_next_day` (0/1)

## 📈 Results

*(to be filled after data collection)*

## 🛠️ Usage

```bash
pip install -r requirements.txt

# start collecting (runs until Ctrl+C) — health check first
python src/collect_power_log.py --health --interval 300
python src/collect_power_log.py --interval 300

# explore
jupyter notebook notebooks/

# dashboard: avg light hours, day-by-day % change, daily charts
streamlit run src/dashboard.py
```

### 📊 Dashboard

`streamlit run src/dashboard.py` opens a live dashboard with:

| Widget | What it tells you |
|---|---|
| ☀️ Avg hours of light / day | mean power-on hours over well-observed days |
| 📅 Light on `<date>` | that day's hours + **% change vs previous day** |
| 🕳️ Time with no light | share of observed minutes spent in outage |
| Bar chart | hours of light **every day** (avg line drawn, thin days greyed) |
| % change chart | green = more light than yesterday, red = less |
| Timeline | minute-by-minute ON/OFF for the last 14 days |

Data layer is shared in `src/power_data.py`, so dashboard and notebook always
agree. The app caches for 60 s — restart it (or wait a minute) after new
samples land.
