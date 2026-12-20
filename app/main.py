#!/usr/bin/env python3
"""
Discord Disk Monitor

Periodically reads disk usage for configured mount points and keeps a single,
persistent Discord message up to date (edited in place instead of re-posted).
"""

import json
import logging
import os
import shutil
import signal
import sys
import time
from datetime import datetime, timezone

import requests
import yaml

API = os.getenv("DISCORD_API_BASE", "https://discord.com/api/v10")
EMBED_TITLE = "💾 Disk Usage Report"

log = logging.getLogger("disk-monitor")


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DEFAULTS = {
    "interval_seconds": 3600,
    "bar_width": 20,
    "warn_percent": 80,
    "critical_percent": 90,
    "units": "binary",  # "binary" (GiB/TiB, 1024) or "decimal" (GB/TB, 1000)
    "title": EMBED_TITLE,
    "drives": [],
}


def load_config(path: str) -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            cfg.update(yaml.safe_load(fh) or {})
    else:
        log.info("No config file at %s; using environment settings", path)

    # Environment overrides (used by the Unraid template)
    env_map = {
        "REPORT_INTERVAL_SECONDS": ("interval_seconds", int),
        "WARN_PERCENT": ("warn_percent", float),
        "CRITICAL_PERCENT": ("critical_percent", float),
        "BAR_WIDTH": ("bar_width", int),
        "UNITS": ("units", str),
        "REPORT_TITLE": ("title", str),
    }
    for env, (key, cast) in env_map.items():
        if os.getenv(env):
            cfg[key] = cast(os.environ[env])

    cfg["token"] = os.getenv("DISCORD_BOT_TOKEN") or cfg.get("discord_bot_token")
    cfg["channel_id"] = str(os.getenv("DISCORD_CHANNEL_ID") or cfg.get("discord_channel_id") or "")

    if not cfg["drives"]:
        cfg["drives"] = discover_drives(os.getenv("DRIVES_ROOT", "/drives"))
        if not cfg["drives"]:
            sys.exit("No drives found. Map host paths under /drives (e.g. /mnt/user -> "
                     "/drives/Array) or add a 'drives:' list to config.yml.")
        log.info("Auto-discovered drives: %s", ", ".join(d["name"] for d in cfg["drives"]))
    for d in cfg["drives"]:
        if "path" not in d:
            sys.exit(f"Drive entry missing 'path': {d}")
        d.setdefault("name", d["path"])
    return cfg


def discover_drives(root: str) -> list:
    """Every directory directly under `root` is reported as a drive named after it."""
    if not os.path.isdir(root):
        return []
    return [{"name": e.name, "path": e.path}
            for e in sorted(os.scandir(root), key=lambda e: e.name.lower())
            if e.is_dir()]


# --------------------------------------------------------------------------- #
# Disk stats & formatting
# --------------------------------------------------------------------------- #
def human(n: float, units: str) -> str:
    if units == "decimal":
        step, suffixes = 1000.0, ["B", "KB", "MB", "GB", "TB", "PB"]
    else:
        step, suffixes = 1024.0, ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    for s in suffixes:
        if abs(n) < step or s == suffixes[-1]:
            return f"{n:.2f} {s}" if s != "B" else f"{int(n)} B"
        n /= step
    return f"{n:.2f}"


def bar(pct: float, width: int) -> str:
    filled = pct / 100 * width
    full = int(filled)
    partials = " ▏▎▍▌▋▊▉"
    rem = int((filled - full) * 8)
    out = "█" * full
    if full < width:
        out += partials[rem] if rem else "░"
        out += "░" * (width - full - 1)
    return out


def status_icon(pct: float, cfg: dict) -> str:
    if pct >= cfg["critical_percent"]:
        return "🔴"
    if pct >= cfg["warn_percent"]:
        return "🟡"
    return "🟢"


def collect(cfg: dict) -> list:
    results = []
    for d in cfg["drives"]:
        entry = {"name": d["name"], "path": d["path"]}
        try:
            if not os.path.isdir(d["path"]):
                raise FileNotFoundError(f"{d['path']} is not mounted")
            u = shutil.disk_usage(d["path"])
            entry.update(total=u.total, used=u.used, free=u.free,
                         pct=(u.used / u.total * 100) if u.total else 0.0)
        except Exception as e:  # noqa: BLE001
            entry["error"] = str(e)
        results.append(entry)
    return results


def build_embed(stats: list, cfg: dict) -> dict:
    units, width = cfg["units"], cfg["bar_width"]
    fields, worst = [], 0.0
    for s in stats:
        if "error" in s:
            fields.append({"name": f"⚠️ {s['name']}",
                           "value": f"```\nUnavailable: {s['error']}\n```",
                           "inline": False})
            worst = max(worst, 100.0)
            continue
        worst = max(worst, s["pct"])
        value = (
            "```\n"
            f"{bar(s['pct'], width)} {s['pct']:5.1f}%\n"
            f"Used : {human(s['used'], units):>12}\n"
            f"Free : {human(s['free'], units):>12}\n"
            f"Total: {human(s['total'], units):>12}\n"
            "```"
        )
        fields.append({"name": f"{status_icon(s['pct'], cfg)} {s['name']}",
                       "value": value, "inline": False})

    if worst >= cfg["critical_percent"]:
        color = 0xE74C3C
    elif worst >= cfg["warn_percent"]:
        color = 0xF1C40F
    else:
        color = 0x2ECC71

    ok = [s for s in stats if "error" not in s]
    tot = sum(s["total"] for s in ok)
    used = sum(s["used"] for s in ok)
    desc = (f"**{len(ok)}/{len(stats)}** drives online · "
            f"**{human(used, units)}** used of **{human(tot, units)}**"
            if tot else "No drives available")

    interval_min = cfg["interval_seconds"] // 60
    return {
        "title": cfg["title"],
        "description": desc,
        "color": color,
        "fields": fields[:25],  # Discord limit
        "footer": {"text": f"Updates every {interval_min} min · Last updated"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# --------------------------------------------------------------------------- #
# Discord REST client (no gateway connection needed)
# --------------------------------------------------------------------------- #
class Discord:
    def __init__(self, token: str, channel_id: str):
        self.channel_id = channel_id
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bot {token}",
            "Content-Type": "application/json",
            "User-Agent": "DiscordBot (disk-monitor, 1.0)",
        })

    def req(self, method: str, path: str, **kw):
        for _ in range(5):
            r = self.s.request(method, API + path, timeout=30, **kw)
            if r.status_code == 429:
                wait = float(r.json().get("retry_after", 1))
                log.warning("Rate limited, sleeping %.1fs", wait)
                time.sleep(wait)
                continue
            return r
        return r

    def me(self) -> str:
        r = self.req("GET", "/users/@me")
        r.raise_for_status()
        return r.json()["id"]

    def find_existing(self, bot_id: str, title: str):
        """Recover the message if the state file was lost."""
        r = self.req("GET", f"/channels/{self.channel_id}/messages?limit=50")
        if not r.ok:
            return None
        for m in r.json():
            if m["author"]["id"] == bot_id and any(
                    e.get("title") == title for e in m.get("embeds", [])):
                return m["id"]
        return None

    def edit(self, msg_id: str, embed: dict) -> bool:
        r = self.req("PATCH", f"/channels/{self.channel_id}/messages/{msg_id}",
                     json={"content": "", "embeds": [embed]})
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return True

    def post(self, embed: dict) -> str:
        r = self.req("POST", f"/channels/{self.channel_id}/messages",
                     json={"embeds": [embed]})
        r.raise_for_status()
        return r.json()["id"]


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #
def load_state(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(path, state):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, path)
    # Unraid convention: appdata files owned by nobody:users (99:100)
    uid, gid = os.getenv("PUID"), os.getenv("PGID")
    if uid and gid and hasattr(os, "chown"):
        try:
            os.chown(path, int(uid), int(gid))
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
def main():
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(os.getenv("CONFIG_PATH", "/config/config.yml"))
    state_path = os.getenv("STATE_PATH", "/config/state.json")
    dry_run = os.getenv("DRY_RUN", "").lower() in ("1", "true", "yes")
    run_once = os.getenv("RUN_ONCE", "").lower() in ("1", "true", "yes")

    if dry_run:
        embed = build_embed(collect(cfg), cfg)
        print(embed["title"], "-", embed["description"])
        for f in embed["fields"]:
            print(f["name"])
            print(f["value"].strip("`\n"))
        return

    if not cfg["token"] or not cfg["channel_id"]:
        sys.exit("DISCORD_BOT_TOKEN and DISCORD_CHANNEL_ID must be set.")

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    dc = Discord(cfg["token"], cfg["channel_id"])
    while True:
        try:
            bot_id = dc.me()
            break
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 401:
                sys.exit("Discord rejected the bot token (401). Check DISCORD_BOT_TOKEN.")
            log.warning("Discord login failed (%s); retrying in 60s", e)
        except requests.RequestException as e:
            log.warning("Cannot reach Discord (%s); retrying in 60s", e)
        time.sleep(60)
    state = load_state(state_path)
    if state.get("channel_id") != cfg["channel_id"]:
        state = {"channel_id": cfg["channel_id"]}

    log.info("Monitoring %d drive(s), interval %ss", len(cfg["drives"]), cfg["interval_seconds"])
    while True:
        try:
            embed = build_embed(collect(cfg), cfg)
            msg_id = state.get("message_id") or dc.find_existing(bot_id, cfg["title"])
            if msg_id and dc.edit(msg_id, embed):
                log.info("Updated message %s", msg_id)
            else:
                msg_id = dc.post(embed)
                log.info("Posted new message %s", msg_id)
            state["message_id"] = msg_id
            save_state(state_path, state)
        except Exception:  # noqa: BLE001
            log.exception("Report failed; will retry next cycle")

        if run_once:
            return
        time.sleep(cfg["interval_seconds"])


if __name__ == "__main__":
    main()
