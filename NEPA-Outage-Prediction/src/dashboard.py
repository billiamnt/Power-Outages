"""NEPA Outage Dashboard - Streamlit app.

Run:
    streamlit run src/dashboard.py

Shows: average hours of light, day-by-day % change, and a daily bar chart.
"""
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
from power_data import load_all, MIN_COVERAGE   # noqa: E402

st.set_page_config(page_title="NEPA Outage Dashboard",
                   page_icon="⚡", layout="wide")

st.title("⚡ NEPA Outage Dashboard")
st.caption("Power availability, day by day — from the script logger "
           "+ your manual logs")


@st.cache_data(ttl=60)
def get_data():
    return load_all()


raw, timeline, daily = get_data()

if not len(daily):
    st.warning("No data yet. Run `python src/collect_power_log.py "
               "--interval 300` and/or fill `data/manual_log.csv`.")
    st.stop()

# ---------------------------------------------------------------- KPI row
usable = daily[daily.usable & daily.light_hours_est.notna()]
avg_light = usable.light_hours_est.mean() if len(usable) else float("nan")
avg_outage = usable.outage_hours.mean() if len(usable) else float("nan")
latest = usable.iloc[-1] if len(usable) else None
last_day = usable.index[-1] if len(usable) else None
prev_day = usable.index[-2] if len(usable) > 1 else None

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("☀️ Avg hours of light / day",
          f"{avg_light:.1f} h" if pd.notna(avg_light) else "—",
          help=f"Average over {len(usable)} well-observed days "
               f"(coverage >= {MIN_COVERAGE:.0%})")
c2.metric("🔌 Avg hours off / day",
          f"{avg_outage:.1f} h" if pd.notna(avg_outage) else "—")
if latest is not None:
    delta = None
    # use ["pct_change"] - latest.pct_change would hit the pandas METHOD
    prev_val = latest["pct_change"]
    if prev_day is not None and pd.notna(prev_val):
        delta = f"{prev_val:+.1f}% vs prev day"
    c3.metric(f"📅 Light on {last_day:%b %d}",
              f"{latest.light_hours_est:.1f} h", delta=delta)
else:
    c3.metric("📅 Latest day", "—")
c4.metric("📊 Days collected", f"{len(daily)}",
          f"{int(daily.usable.sum())} usable")
pct_off = (daily.loc[daily.usable, "outage_min"].sum()
           / max(daily.loc[daily.usable, "observed_min"].sum(), 1) * 100)
c5.metric("🕳️ Time with no light", f"{pct_off:.0f}%",
          help="Share of observed minutes that were an outage")

st.divider()

# ------------------------------------------------- chart 1: daily light hours
st.subheader("☀️ Hours of light every day")

# extrapolated for usable days, raw observed hours for thin days
plot_df = daily.reset_index().rename(columns={"index": "day"})
plot_df["day"] = pd.to_datetime(plot_df["day"])
plot_df["which"] = plot_df.usable.map(
    {True: "estimated full day", False: "partial day (thin data)"})
plot_df["hours"] = plot_df.light_hours_est.fillna(plot_df.light_hours)

fig = go.Figure()
for label, sub in plot_df.groupby("which"):
    fig.add_trace(go.Bar(
        x=sub.day, y=sub.hours, name=label,
        marker_color="#f0a500" if label.startswith("estimated") else "#bdbdbd",
        hovertemplate="%{x|%b %d}<br>%{y:.1f} h of light<extra>" + label
                      + "</extra>",
    ))
if pd.notna(avg_light):
    fig.add_hline(y=avg_light, line_dash="dash", line_color="crimson",
                  annotation_text=f"avg {avg_light:.1f} h",
                  annotation_position="right")
fig.update_layout(
    barmode="overlay", height=420,
    yaxis_title="Hours with power", xaxis_title=None,
    legend_orientation="h", legend_y=1.12,
    yaxis_range=[0, 24],
)
st.plotly_chart(fig, use_container_width=True)

# ------------------------------------- chart 2: day-by-day % change
st.subheader("📈 Day-by-day % change in light hours")

chg = daily[daily["pct_change"].notna()].copy()
if len(chg):
    chg = chg.reset_index()
    chg["day"] = pd.to_datetime(chg["index"])
    chg["dir"] = chg["pct_change"].map(lambda v: "more light" if v >= 0
                                       else "less light")
    fig2 = px.bar(chg, x="day", y="pct_change", color="dir",
                  color_discrete_map={"more light": "#2e9e5b",
                                      "less light": "#d64545"},
                  labels={"pct_change": "% change vs previous day"})
    fig2.update_traces(hovertemplate="%{x|%b %d}<br>%{y:+.1f}%"
                                     "<extra>%{fullData.name}</extra>")
    fig2.add_hline(y=0, line_color="white", line_width=1)
    fig2.update_layout(height=380, legend_orientation="h", legend_y=1.12,
                       yaxis_ticksuffix="%")
    st.plotly_chart(fig2, use_container_width=True)
else:
    st.info("Need at least 2 well-observed days to compute % change.")

# --------------------------------------------- chart 3: power timeline
st.subheader("⏱️ Power timeline (minute by minute)")
if len(timeline):
    cutoff = timeline.index.max() - pd.Timedelta(days=14)
    tl = timeline.loc[timeline.index >= cutoff]
    fig3 = go.Figure()
    fig3.add_trace(go.Scatter(
        x=tl.index, y=tl.values, mode="lines", name="power",
        line=dict(color="#f0a500", width=1),
        fill="tozeroy", fillcolor="rgba(240,165,0,0.25)",
        hovertemplate="%{x|%b %d %H:%M}<br>%{y}<extra></extra>",
    ))
    fig3.update_layout(height=300, yaxis_title="",
                       xaxis_title=None, showlegend=False,
                       yaxis_range=[-0.05, 1.05],
                       yaxis=dict(tickvals=[0, 1],
                                  ticktext=["OFF", "ON"]))
    st.plotly_chart(fig3, use_container_width=True)
st.caption(f"Timeline spans {timeline.index.min():%b %d %H:%M} → "
           f"{timeline.index.max():%b %d %H:%M} | "
           f"{timeline.notna().mean():.1%} observed | "
           f"grey bars = days too thin to trust (< {MIN_COVERAGE:.0%} "
           f"coverage)")

# --------------------------------------------- data table + freshness
with st.expander("📄 Daily data table"):
    show = daily.copy()
    show.index.name = "day"
    st.dataframe(
        show.round(2).style.format({
            "coverage": "{:.0%}", "light_hours": "{:.1f}",
            "light_hours_est": "{:.1f}", "outage_hours": "{:.1f}",
            "pct_change": "{:+.1f}%",
        }),
        use_container_width=True)

if len(raw):
    age = pd.Timestamp.now() - raw.timestamp.max()
    st.caption(f"🕐 Last script sample: {raw.timestamp.max():%Y-%m-%d %H:%M} "
               f"({age.total_seconds() / 3600:.1f} h ago)")
    if age > pd.Timedelta(hours=2):
        st.warning("The script logger looks stopped — data is going stale. "
                   "Start it with:  "
                   "`python src/collect_power_log.py --interval 300`")
