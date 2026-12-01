"""
NEPA outage data logger.

Collects, once per interval:
  - timestamp
  - ac_power        True if laptop is on AC mains (NEPA/UPS/generator)
  - battery_pct     battery percentage
  - ping_gateway_ms latency to local router/gateway (None if unreachable)
  - ping_internet_ms latency to 8.8.8.8 (None if unreachable)

Rows append to data/power_log.csv. Run until Ctrl+C.

Usage:
    python src/collect_power_log.py --interval 60
    python src/collect_power_log.py --interval 60 --out data/power_log.csv
"""

import argparse
import csv
import datetime as dt
import os
import re
import subprocess
import sys
import time

import psutil

# Windows console defaults to cp1252, which can't print emoji/symbols
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

try:
    import pandas as pd
except ImportError:  # health check degrades gracefully without pandas
    pd = None

# repo root = parent of src/
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "data", "power_log.csv")

FIELDS = [
    "timestamp",
    "ac_power",
    "battery_pct",
    "ping_gateway_ms",
    "ping_internet_ms",
]

GATEWAY = None  # auto-detected at startup; override with --gateway
INTERNET = "8.8.8.8"


def detect_gateway() -> str:
    """Find the default gateway (router) on Windows, Linux, or macOS."""
    try:
        out = subprocess.run(
            ["ipconfig"] if os.name == "nt" else ["ip", "route", "show", "default"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except (subprocess.TimeoutExpired, OSError):
        return "192.168.1.1"  # common fallback

    if os.name == "nt":
        # last "Default Gateway . . . . . . . . : x.x.x.x" with a real IP
        matches = re.findall(r"Default Gateway[^:]*:\s*([\d.]+)", out)
        ips = [m for m in matches if m and not m.startswith("0.0.0.0")]
    else:
        matches = re.findall(r"default via ([\d.]+)", out)
        ips = matches
    return ips[-1] if ips else "192.168.1.1"


def ping(host: str, timeout_s: int = 2):
    """Return latency in ms, or None if the host didn't reply."""
    # Windows: ping -n 1 -w <ms>
    cmd = ["ping", "-n", "1", "-w", str(timeout_s * 1000), host]
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout_s + 3
        ).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    m = re.search(r"time[=<](\d+)ms", out)
    return int(m.group(1)) if m else None


def read_power_state():
    """Return (ac_power: bool, battery_pct: float)."""
    bat = psutil.sensors_battery()
    if bat is None:
        # Desktop with no battery — treat mains as always-on
        return True, 100.0
    return bool(bat.power_plugged), round(bat.percent, 1)


def append_row(path: str, row: dict, write_header: bool = False) -> None:
    """Append one row, retrying briefly if another process holds the file
    (e.g. a second copy of this script, or the CSV open in Excel)."""
    last_err = None
    for attempt in range(5):
        try:
            with open(path, "a", newline="") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                if write_header:
                    w.writeheader()
                w.writerow(row)
            return
        except PermissionError as e:
            last_err = e
            time.sleep(1)
    raise PermissionError(
        f"Cannot write to {path} — the file is locked.\n"
        "Common causes:\n"
        "  • Another copy of this script is running (check Task Manager)\n"
        "  • The CSV is open in Excel / ONLYOFFICE (close it)\n"
        "Close the other program and run again."
    ) from last_err


def health_check(out_path: str, gateway: str, interval: int) -> None:
    """Pre-flight check: verifies the setup before a long collection run."""
    ok, warn, fail = [], [], []

    def check(name, status, detail):
        {"ok": ok, "warn": warn, "fail": fail}[status].append(
            f"{name}: {detail}")

    print("=" * 60)
    print("NEPA LOGGER — HEALTH CHECK")
    print("=" * 60)

    # 1. Power state readable?
    try:
        ac, pct = read_power_state()
        state = "AC mains" if ac else "ON BATTERY"
        check("Power", "ok", f"{state}, battery {pct:.0f}%")
        if not ac:
            warn.append(
                "Power: currently on battery — fine if NEPA is off right now, "
                "but plug in before a long run"
            )
    except Exception as e:
        fail.append(f"Power: cannot read battery state ({e})")

    # 2. Gateway reachable? (3 pings)
    gws = [ping(gateway) for _ in range(3)]
    gw_ok = [x for x in gws if x is not None]
    if len(gw_ok) >= 2:
        check("Router", "ok",
              f"{gateway} reachable ({min(gw_ok)}-{max(gw_ok)} ms, "
              f"{len(gw_ok)}/3 replies)")
    else:
        fail.append(f"Router: {gateway} NOT reachable — gateway ping will be "
                    "blank (check WiFi is connected)")

    # 3. Internet reachable?
    nets = [ping(INTERNET) for _ in range(3)]
    net_ok = [x for x in nets if x is not None]
    if len(net_ok) >= 2:
        check("Internet", "ok", f"8.8.8.8 reachable ({min(net_ok)}-{max(net_ok)} ms)")
    else:
        warn.append("Internet: 8.8.8.8 not reachable — offline stretches will "
                    "look like outages; keep WiFi connected")

    # 4. Any other copy of this script running? (python processes only —
    #    an editor opened with the script path must not count)
    me = os.getpid()
    others = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = (p.info["name"] or "").lower()
            cmd = " ".join(p.info["cmdline"] or [])
            if ("python" in name and "collect_power_log" in cmd
                    and p.info["pid"] != me):
                others.append(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if others:
        fail.append(f"Instances: {others} also running — STOP them first "
                    "(they cause PermissionError)")
    else:
        check("Instances", "ok", "no other logger running")

    # 5. Output file writable (not locked by Excel etc.)?
    if os.path.exists(out_path):
        try:
            with open(out_path, "a"):
                pass
            check("File", "ok", f"{out_path} is writable")
        except PermissionError:
            fail.append(f"File: {out_path} is LOCKED by another program "
                        "(Excel? ONLYOFFICE? a running logger?) — close it")
    else:
        check("File", "ok", f"{out_path} will be created")

    # 6. Existing data: rows, freshness, gaps
    if pd is None:
        warn.append("Data: pandas not installed — skipping data checks "
                    "(pip install pandas)")
    elif os.path.exists(out_path):
        try:
            d = pd.read_csv(out_path)
            d["timestamp"] = pd.to_datetime(d["timestamp"], errors="coerce",
                                            format="mixed")
            d = d.dropna(subset=["timestamp"])
            if len(d) == 0:
                warn.append("Data: file exists but is empty")
            else:
                age = dt.datetime.now() - d.timestamp.max()
                age_min = age.total_seconds() / 60
                detail = f"{len(d)} rows, last sample {age_min:.0f} min ago"
                # gap detection: samples further apart than 5x interval
                gaps = d.timestamp.diff().dt.total_seconds()
                n_gaps = int((gaps > interval * 5).sum())
                if n_gaps:
                    warn.append(f"Data: {detail}, {n_gaps} gap(s) > "
                                f"{interval * 5}s (sleep? script stopped?)")
                elif age_min > interval * 10:
                    warn.append(f"Data: {detail} — STALE, logger not running?")
                else:
                    check("Data", "ok", detail)
        except Exception as e:
            warn.append(f"Data: could not read existing CSV ({e})")

    # 7. Sleep settings (Windows only)
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP"],
                capture_output=True, text=True, timeout=10,
            ).stdout
            # 0x00000000 = never; check AC sleep setting
            ac_sleep = re.search(
                r"Current AC Power Setting Index: 0x00000000", out)
            if ac_sleep:
                check("Sleep", "ok", "sleep disabled while plugged in")
            else:
                warn.append("Sleep: may be enabled — laptop sleep PAUSES "
                            "logging. Set Sleep = Never while plugged in")
        except (subprocess.TimeoutExpired, OSError):
            warn.append("Sleep: could not verify (run 'powercfg /query "
                        "SCHEME_CURRENT SUB_SLEEP' yourself)")

    # ---- report ----
    print()
    for m in ok:
        print(f"  ✅ {m}")
    for m in warn:
        print(f"  ⚠️  {m}")
    for m in fail:
        print(f"  ❌ {m}")
    print()
    if fail:
        print("RESULT: ❌ NOT READY — fix the ❌ items above, then re-run")
        sys.exit(1)
    elif warn:
        print("RESULT: ⚠️  READY WITH WARNINGS — collection will work, "
              "but mind the ⚠️ items")
    else:
        print("RESULT: ✅ ALL CLEAR — you're good to collect!")
    sys.exit(0)


def main():
    global GATEWAY
    ap = argparse.ArgumentParser(description="Log NEPA power state")
    ap.add_argument("--interval", type=int, default=300,
                    help="seconds between samples (default 300)")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help="output CSV path")
    ap.add_argument("--gateway", default=None,
                    help="router IP to ping (default: auto-detect)")
    ap.add_argument("--health", action="store_true",
                    help="run pre-flight checks and exit (no logging)")
    args = ap.parse_args()

    GATEWAY = args.gateway or detect_gateway()

    if args.health:
        health_check(args.out, GATEWAY, args.interval)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    new_file = not os.path.exists(args.out)

    print(f"Gateway: {GATEWAY}   Internet probe: {INTERNET}")
    print(f"Logging every {args.interval}s -> {args.out}")
    print("Press Ctrl+C to stop.\n")
    print(f"{'timestamp':<20} {'AC':>4} {'bat%':>6} {'gw ms':>7} {'net ms':>7}")

    try:
        while True:
            ac_power, battery_pct = read_power_state()
            gw = ping(GATEWAY)
            net = ping(INTERNET)
            row = {
                "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
                "ac_power": int(ac_power),
                "battery_pct": battery_pct,
                "ping_gateway_ms": gw if gw is not None else "",
                "ping_internet_ms": net if net is not None else "",
            }
            append_row(args.out, row, write_header=new_file)
            new_file = False

            gw_s = str(gw) if gw is not None else "DOWN"
            net_s = str(net) if net is not None else "DOWN"
            flag = "" if ac_power else "  <-- ON BATTERY (possible outage!)"
            print(f"{row['timestamp']:<20} {int(ac_power):>4} "
                  f"{battery_pct:>6.1f} {gw_s:>7} {net_s:>7}{flag}")

            time.sleep(args.interval)
    except KeyboardInterrupt:
        print(f"\nStopped. Data saved in {args.out}")
        sys.exit(0)


if __name__ == "__main__":
    main()
