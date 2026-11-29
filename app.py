import os
import re
import sqlite3
from datetime import datetime, timedelta
from urllib.parse import urlparse

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask, flash, redirect, render_template, request, url_for

APP = Flask(__name__)
APP.secret_key = os.getenv("SECRET_KEY", "change-me")
DB_PATH = os.getenv("DB_PATH", "/app/data/history.db")
API_KEY = os.getenv("YOUTUBE_API_KEY", "")
YT_API = "https://www.googleapis.com/youtube/v3"


def db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS channels (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            input_value TEXT NOT NULL,
            thumbnail TEXT,
            uploads_playlist TEXT NOT NULL,
            last_synced TEXT
        );
        CREATE TABLE IF NOT EXISTS videos (
            id TEXT PRIMARY KEY,
            channel_id TEXT NOT NULL,
            title TEXT NOT NULL,
            published_at TEXT NOT NULL,
            thumbnail TEXT,
            url TEXT NOT NULL,
            FOREIGN KEY(channel_id) REFERENCES channels(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_videos_month_day ON videos(substr(published_at,6,5));
        """)


def api_get(path, **params):
    if not API_KEY:
        raise RuntimeError("YOUTUBE_API_KEY is not configured")
    params["key"] = API_KEY
    r = requests.get(f"{YT_API}/{path}", params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def identify_channel(value):
    value = value.strip()
    channel_id = None
    handle = None
    if value.startswith("UC") and len(value) >= 20:
        channel_id = value
    elif value.startswith("@"):
        handle = value[1:]
    elif "youtube.com" in value:
        path = urlparse(value).path.strip("/")
        parts = path.split("/")
        if parts and parts[0] == "channel" and len(parts) > 1:
            channel_id = parts[1]
        elif parts and parts[0].startswith("@"):
            handle = parts[0][1:]
    if not channel_id and not handle:
        handle = re.sub(r"^@", "", value)

    params = {"part": "snippet,contentDetails"}
    if channel_id:
        params["id"] = channel_id
    else:
        params["forHandle"] = handle
    data = api_get("channels", **params)
    if not data.get("items"):
        raise ValueError("Channel not found. Use an @handle, channel ID, or channel URL.")
    item = data["items"][0]
    return {
        "id": item["id"],
        "title": item["snippet"]["title"],
        "thumbnail": item["snippet"].get("thumbnails", {}).get("default", {}).get("url"),
        "uploads_playlist": item["contentDetails"]["relatedPlaylists"]["uploads"],
    }


def sync_channel(channel_id):
    with db() as c:
        channel = c.execute("SELECT * FROM channels WHERE id=?", (channel_id,)).fetchone()
    if not channel:
        return 0
    page = None
    count = 0
    while True:
        params = {
            "part": "snippet,contentDetails",
            "playlistId": channel["uploads_playlist"],
            "maxResults": 50,
        }
        if page:
            params["pageToken"] = page
        data = api_get("playlistItems", **params)
        rows = []
        for item in data.get("items", []):
            sn = item.get("snippet", {})
            vid = item.get("contentDetails", {}).get("videoId")
            published = sn.get("publishedAt")
            title = sn.get("title")
            if not vid or not published or title in ("Deleted video", "Private video"):
                continue
            thumb = sn.get("thumbnails", {}).get("medium", {}).get("url")
            rows.append((vid, channel_id, title, published, thumb, f"https://www.youtube.com/watch?v={vid}"))
        with db() as c:
            c.executemany("""
            INSERT INTO videos(id,channel_id,title,published_at,thumbnail,url)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET title=excluded.title,
              published_at=excluded.published_at, thumbnail=excluded.thumbnail
            """, rows)
        count += len(rows)
        page = data.get("nextPageToken")
        if not page:
            break
    with db() as c:
        c.execute("UPDATE channels SET last_synced=? WHERE id=?", (datetime.utcnow().isoformat(timespec="seconds") + "Z", channel_id))
    return count


def sync_all():
    with APP.app_context():
        with db() as c:
            ids = [r["id"] for r in c.execute("SELECT id FROM channels")]
        for channel_id in ids:
            try:
                sync_channel(channel_id)
            except Exception as exc:
                APP.logger.exception("Sync failed for %s: %s", channel_id, exc)


@APP.route("/")
def index():
    selected = request.args.get("date") or datetime.now().strftime("%Y-%m-%d")
    try:
        month_day = datetime.strptime(selected, "%Y-%m-%d").strftime("%m-%d")
    except ValueError:
        selected = datetime.now().strftime("%Y-%m-%d")
        month_day = datetime.now().strftime("%m-%d")
    with db() as c:
        channels = c.execute("SELECT * FROM channels ORDER BY title").fetchall()
        videos = c.execute("""
            SELECT v.*, c.title AS channel_title
            FROM videos v JOIN channels c ON c.id=v.channel_id
            WHERE substr(v.published_at,6,5)=?
            ORDER BY v.published_at DESC, c.title, v.title
        """, (month_day,)).fetchall()
    grouped = {}
    for video in videos:
        year = video["published_at"][:4]
        grouped.setdefault(year, []).append(video)
    quick_dates = []
    base_date = datetime.now()
    for days_ahead in (0, 1, 2, 3, 5, 7):
        d = base_date + timedelta(days=days_ahead)
        quick_dates.append({
            "value": d.strftime("%Y-%m-%d"),
            "label": "Today" if days_ahead == 0 else f"+{days_ahead} day" + ("" if days_ahead == 1 else "s"),
            "display": d.strftime("%b %d"),
        })
    return render_template("index.html", channels=channels, grouped=grouped,
                           selected=selected, month_day=month_day, quick_dates=quick_dates)


@APP.post("/channels")
def add_channel():
    value = request.form.get("channel", "").strip()
    try:
        info = identify_channel(value)
        with db() as c:
            c.execute("""
            INSERT INTO channels(id,title,input_value,thumbnail,uploads_playlist)
            VALUES(?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET title=excluded.title, input_value=excluded.input_value,
              thumbnail=excluded.thumbnail, uploads_playlist=excluded.uploads_playlist
            """, (info["id"], info["title"], value, info["thumbnail"], info["uploads_playlist"]))
        count = sync_channel(info["id"])
        flash(f"Added {info['title']} and indexed {count} uploads.", "success")
    except Exception as exc:
        flash(str(exc), "error")
    return redirect(url_for("index"))


@APP.post("/channels/<channel_id>/delete")
def delete_channel(channel_id):
    with db() as c:
        c.execute("DELETE FROM videos WHERE channel_id=?", (channel_id,))
        c.execute("DELETE FROM channels WHERE id=?", (channel_id,))
    flash("Channel removed.", "success")
    return redirect(url_for("index"))


@APP.post("/sync")
def sync_now():
    sync_all()
    flash("All channels synced.", "success")
    return redirect(url_for("index"))


init_db()
if os.getenv("ENABLE_SCHEDULER", "true").lower() == "true":
    scheduler = BackgroundScheduler(timezone=os.getenv("TZ", "America/Sao_Paulo"))
    scheduler.add_job(sync_all, "cron", hour=int(os.getenv("SYNC_HOUR", "4")), minute=0)
    scheduler.start()

if __name__ == "__main__":
    APP.run(host="0.0.0.0", port=5000)
