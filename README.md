# Today in YouTube History

A Dockerized web app that stores a list of YouTube channels and shows uploads made on the selected month/day across every indexed year.

## Setup

1. Create a Google Cloud project, enable **YouTube Data API v3**, and create an API key.
2. Copy `.env.example` to `.env` and add the key.
3. Run:

```bash
docker compose up --build -d
```

4. Open `http://localhost:5000`.
5. Add channels using an `@handle`, channel ID, or channel URL. The first sync can take time for channels with large archives.

## Behavior

- Channel uploads are saved in SQLite under `./data`.
- The app syncs all channels daily at 04:00 in the configured timezone.
- Use **Sync all now** to refresh immediately.
- Choose any target publication date, including a future date, to give yourself editing time. The app ignores the selected year and matches the same month/day in every indexed year.
- Quick buttons provide today, +1, +2, +3, +5, and +7 day planning views.

## Notes

- This app indexes public upload metadata only. It does not download videos.
- Keep the API key server-side and restrict it in Google Cloud for production use.
- One Gunicorn worker is intentional so only one in-process scheduler is started.

## Portainer deployment from GitHub

Use this repository as a Portainer Git repository stack. Set the Compose path to `docker-compose.yml`, then define `YOUTUBE_API_KEY` and `SECRET_KEY` in Portainer before deployment. The Compose file uses a named Docker volume for persistent SQLite data.
