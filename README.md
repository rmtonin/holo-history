# Holo History
Dockerized YouTube history browser. Deploy with Portainer from GitHub using `docker-compose.yml`. Add `YOUTUBE_API_KEY` and `SECRET_KEY` as Portainer environment variables. Open port 5000 on the Docker host.

## Version

Current release: **v1.1.2**

### v1.0.4
- Removed the duplicate year heading.
- Added compact horizontal video sequences with vertical dividers.
- Refined styling, spacing, navigation states, and subtle visual accents.

### v1.0.5
- Streamer groups now flow left-to-right and wrap to the next line.
- Removed horizontal scrolling.
- Each streamer stays visually attached to up to three video results.
- Compact dividers separate adjacent streamer and video groups.

### v1.0.6
- Added a custom Holo History favicon.
- Added PNG and Apple touch icon variants for broader browser and device support.

### v1.1.0
- Added Community Clips tab using Holodex.
- Add `HOLODEX_API_KEY` in Portainer.

### v1.1.1
- Fetches current YouTube view counts for discovered community clips.
- Shows only the top three clips by view count for each talent/streamer in each year.
- Displays the cached view count beneath every community clip.

### v1.1.2
- Simplified Community Clips to the top 20 clips by views for each year.
- Removed streamer grouping from the clips tab.
- Each clip now shows its related Hololive talent, clipper, view count, and rank.
