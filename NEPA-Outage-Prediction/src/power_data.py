"""Shared data layer for the NEPA outage project.

Used by both notebooks/01_eda.ipynb (inline copy) and src/dashboard.py so
the numbers you see everywhere come from the same cleaning + merge rules.

Hybrid collection:
  * data/power_log.csv  - script samples (timestamp, ac_power, battery, pings)
  * data/manual_log.csv - your manual windows (start_time, end_time, state)
    where state 1 = outage (power OFF), 0 = power available (ON)

They are merged into ONE minute-level timeline:
  NaN = nobody observing, 0.0 = power ON, 1.0 = power OFF
Manual fills unknown minutes; script samples overwrite with precise values.
"""
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SCRIPT_LOG = DATA_DIR / "power_log.csv"
MANUAL_LOG = DATA_DIR / "manual_log.csv"

# How a script sample counts as "power off" (same knob as the notebook):
#   'ac_and_net' = AC lost AND router unreachable (strict, recommended)
#   'ac_only'    = AC lost (false-positives if you simply unplug the laptop)
#   'net_only'   = router unreachable (use if the socket is behind inverter)
POWER_OFF_RULE = "ac_and_net"

# A day is usable if >= this fraction of expected samples exists
MIN_COVERAGE = 0.5


def load_script_log(path: Path = SCRIPT_LOG) -> pd.DataFrame:
    """Load + clean power_log.csv (bad rows, dupes, mixed date formats)."""
    if not path.exists():
        return pd.DataFrame(columns=["timestamp", "ac_power", "battery_pct",
                                     "ping_gateway_ms", "ping_internet_ms",
                                     "power_off"])
    raw = pd.read_csv(path)
    raw["timestamp"] = pd.to_datetime(raw["timestamp"], errors="coerce",
                                      format="mixed")
    raw = raw.dropna(subset=["timestamp"]).sort_values("timestamp")
    raw = raw.drop_duplicates("timestamp").reset_index(drop=True)

    ac_off = raw["ac_power"].eq(0)
    net_off = raw["ping_gateway_ms"].isna()
    rules = {"ac_and_net": ac_off & net_off, "ac_only": ac_off,
             "net_only": net_off}
    raw["power_off"] = rules[POWER_OFF_RULE].astype(int)
    return raw


def detect_interval_min(raw: pd.DataFrame) -> float:
    """Median gap between samples = sampling interval in minutes."""
    if len(raw) > 10:
        return raw.timestamp.diff().dt.total_seconds().median() / 60
    return 5.0


def load_manual_windows(path: Path = MANUAL_LOG) -> list[dict]:
    """Load manual_log.csv -> list of {start_time, end_time, state}."""
    if not path.exists():
        return []
    man = pd.read_csv(path)
    if "notes" in man.columns:
        man = man[~man["notes"].fillna("").str.contains("example", case=False)]
    if not len(man):
        return []
    man["start_time"] = pd.to_datetime(man["start_time"], errors="coerce",
                                       format="mixed")
    man["end_time"] = pd.to_datetime(man["end_time"], errors="coerce",
                                     format="mixed")
    man = man.dropna(subset=["start_time"])
    last_seen = (load_script_log().timestamp.max()
                 if SCRIPT_LOG.exists() else pd.Timestamp.now())
    man["end_time"] = man["end_time"].fillna(last_seen)
    if "state" not in man.columns:
        man["state"] = 1          # old format = outage rows only
    man["state"] = man["state"].fillna(1).astype(int)
    return man[["start_time", "end_time", "state"]].to_dict("records")


def build_timeline(raw: pd.DataFrame,
                   manual_events: list[dict],
                   interval_min: float = 5.0) -> pd.Series:
    """Merge both sources into one minute-level timeline (NaN/0/1)."""
    starts, ends = [], []
    if len(raw):
        starts.append(raw.timestamp.min())
        ends.append(raw.timestamp.max())
    for e in manual_events:
        starts.append(e["start_time"])
        ends.append(e["end_time"])
    if not starts:
        return pd.Series(dtype=float)

    idx = pd.date_range(min(starts).floor("min"), max(ends).ceil("min"),
                        freq="min")
    timeline = pd.Series(np.nan, index=idx, dtype=float)

    # 1) manual windows fill unknown minutes with their recorded state
    for e in manual_events:
        seg = timeline.loc[e["start_time"].floor("min"):
                           e["end_time"].ceil("min")]
        timeline.loc[seg.index] = seg.fillna(float(e["state"]))

    # 2) script samples overwrite (each sample stands for up to 3x interval)
    if len(raw):
        cover = max(int(interval_min * 3), 3)
        script = (raw.assign(minute=raw.timestamp.dt.floor("min"))
                      .groupby("minute")["power_off"].max())
        for minute, off in script.items():
            if minute not in timeline.index:
                continue
            seg = timeline.loc[minute:
                               minute + pd.Timedelta(minutes=cover)]
            timeline.loc[seg.index] = seg.where(seg.notna(), float(off))
            timeline.loc[minute] = float(off)
    return timeline


def daily_summary(timeline: pd.Series,
                  min_coverage: float = MIN_COVERAGE) -> pd.DataFrame:
    """Per-day coverage, outage minutes and LIGHT hours (power available)."""
    if not len(timeline):
        return pd.DataFrame()
    day = timeline.index.normalize()
    daily = pd.DataFrame({
        "observed_min": timeline.notna().groupby(day).sum(),
        "outage_min": (timeline == 1.0).groupby(day).sum(),
    })
    daily["coverage"] = daily.observed_min / 1440
    # light hours we actually observed
    daily["light_hours"] = ((daily.observed_min - daily.outage_min) / 60)
    # extrapolated to a full day (only honest when well observed)
    frac_on = 1 - daily.outage_min / daily.observed_min.clip(lower=1)
    daily["light_hours_est"] = (frac_on * 24).where(daily.coverage
                                                    >= min_coverage)
    daily["outage_hours"] = daily.outage_min / 60
    daily["usable"] = daily.coverage >= min_coverage
    # day-over-day % change of light hours.
    # fill_method=None so gaps (e.g. a day with no data) stay NaN
    # instead of silently comparing against the previous known value.
    daily["pct_change"] = daily.light_hours_est.pct_change(fill_method=None) * 100
    return daily


def load_all() -> tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
    """One-stop loader -> (script samples, timeline, daily summary)."""
    raw = load_script_log()
    interval_min = detect_interval_min(raw)
    manual = load_manual_windows()
    timeline = build_timeline(raw, manual, interval_min)
    daily = daily_summary(timeline)
    return raw, timeline, daily


if __name__ == "__main__":
    raw, timeline, daily = load_all()
    print(f"script samples : {len(raw)}")
    print(f"manual windows : {len(load_manual_windows())}")
    print(f"timeline       : {len(timeline):,} min | "
          f"observed {timeline.notna().mean():.1%}")
    if len(daily):
        print(f"days           : {len(daily)} | "
              f"usable {int(daily.usable.sum())}")
        print(daily[["coverage", "light_hours_est", "outage_hours",
                     "pct_change"]].round(2).to_string())
