import os, re, sqlite3
from datetime import datetime, timedelta
from urllib.parse import urlparse
import requests
from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask, flash, redirect, render_template, request, url_for

APP = Flask(__name__)
APP.secret_key = os.getenv('SECRET_KEY', 'change-me')
DB_PATH = os.getenv('DB_PATH', '/app/data/history.db')
API_KEY = os.getenv('YOUTUBE_API_KEY', '')
HOLODEX_API_KEY = os.getenv('HOLODEX_API_KEY', '')
HOLODEX_API = 'https://holodex.net/api/v2'
YT_API = 'https://www.googleapis.com/youtube/v3'

def db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH); conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS channels(id TEXT PRIMARY KEY,title TEXT NOT NULL,input_value TEXT NOT NULL,thumbnail TEXT,uploads_playlist TEXT NOT NULL,last_synced TEXT);
        CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY,channel_id TEXT NOT NULL,title TEXT NOT NULL,published_at TEXT NOT NULL,thumbnail TEXT,url TEXT NOT NULL,FOREIGN KEY(channel_id) REFERENCES channels(id));
        CREATE INDEX IF NOT EXISTS idx_videos_month_day ON videos(substr(published_at,6,5));
        CREATE TABLE IF NOT EXISTS community_clips(id TEXT PRIMARY KEY,title TEXT NOT NULL,published_at TEXT NOT NULL,thumbnail TEXT,url TEXT NOT NULL,clipper_name TEXT,talent_name TEXT,language TEXT);
        CREATE INDEX IF NOT EXISTS idx_clips_month_day ON community_clips(substr(published_at,6,5));
        CREATE TABLE IF NOT EXISTS clip_searches(month_day TEXT PRIMARY KEY,last_searched TEXT NOT NULL);''')
        columns = {row['name'] for row in c.execute('PRAGMA table_info(community_clips)')}
        if 'view_count' not in columns:
            c.execute('ALTER TABLE community_clips ADD COLUMN view_count INTEGER NOT NULL DEFAULT 0')

def api_get(path, **params):
    if not API_KEY: raise RuntimeError('YOUTUBE_API_KEY is not configured')
    params['key'] = API_KEY
    r = requests.get(f'{YT_API}/{path}', params=params, timeout=30); r.raise_for_status(); return r.json()

def identify_channel(value):
    value=value.strip(); channel_id=None; handle=None
    if value.startswith('UC') and len(value)>=20: channel_id=value
    elif value.startswith('@'): handle=value[1:]
    elif 'youtube.com' in value:
        parts=urlparse(value).path.strip('/').split('/')
        if parts and parts[0]=='channel' and len(parts)>1: channel_id=parts[1]
        elif parts and parts[0].startswith('@'): handle=parts[0][1:]
    if not channel_id and not handle: handle=re.sub(r'^@','',value)
    params={'part':'snippet,contentDetails'}
    params['id' if channel_id else 'forHandle']=channel_id or handle
    data=api_get('channels',**params)
    if not data.get('items'): raise ValueError('Channel not found. Use an @handle, channel ID, or channel URL.')
    item=data['items'][0]
    return {'id':item['id'],'title':item['snippet']['title'],'thumbnail':item['snippet'].get('thumbnails',{}).get('default',{}).get('url'),'uploads_playlist':item['contentDetails']['relatedPlaylists']['uploads']}

def sync_channel(channel_id):
    with db() as c: channel=c.execute('SELECT * FROM channels WHERE id=?',(channel_id,)).fetchone()
    if not channel: return 0
    page=None; count=0
    while True:
        params={'part':'snippet,contentDetails','playlistId':channel['uploads_playlist'],'maxResults':50}
        if page: params['pageToken']=page
        data=api_get('playlistItems',**params); rows=[]
        for item in data.get('items',[]):
            sn=item.get('snippet',{}); vid=item.get('contentDetails',{}).get('videoId'); published=sn.get('publishedAt'); title=sn.get('title')
            if not vid or not published or title in ('Deleted video','Private video'): continue
            thumb=sn.get('thumbnails',{}).get('medium',{}).get('url')
            rows.append((vid,channel_id,title,published,thumb,f'https://www.youtube.com/watch?v={vid}'))
        with db() as c:
            c.executemany('''INSERT INTO videos(id,channel_id,title,published_at,thumbnail,url) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,published_at=excluded.published_at,thumbnail=excluded.thumbnail''',rows)
        count += len(rows); page=data.get('nextPageToken')
        if not page: break
    with db() as c: c.execute('UPDATE channels SET last_synced=? WHERE id=?',(datetime.utcnow().isoformat(timespec='seconds')+'Z',channel_id))
    return count

def youtube_view_counts(video_ids):
    counts = {}
    if not API_KEY:
        return counts
    for start in range(0, len(video_ids), 50):
        batch = video_ids[start:start + 50]
        if not batch: continue
        data = api_get('videos', part='statistics', id=','.join(batch), maxResults=50)
        for item in data.get('items', []):
            counts[item['id']] = int(item.get('statistics', {}).get('viewCount', 0))
    return counts

def sync_community_clips(month_day):
    if not HOLODEX_API_KEY:
        raise RuntimeError('HOLODEX_API_KEY is not configured')
    month, day = map(int, month_day.split('-'))
    headers = {'X-APIKEY': HOLODEX_API_KEY}
    total = 0
    discovered_ids = []
    for year in range(2017, datetime.now().year + 1):
        try: start = datetime(year, month, day)
        except ValueError: continue
        end = start + timedelta(days=1); offset = 0
        while True:
            params = {'org':'Hololive','type':'clip','from':start.isoformat()+'Z','to':end.isoformat()+'Z','limit':50,'offset':offset,'order':'asc','sort':'available_at','include':'mentions'}
            r=requests.get(f'{HOLODEX_API}/videos',params=params,headers=headers,timeout=30); r.raise_for_status()
            payload=r.json(); items=payload.get('items',[]) if isinstance(payload,dict) else payload
            if not items: break
            rows=[]
            for item in items:
                vid=item.get('id'); published=item.get('available_at') or item.get('published_at'); channel=item.get('channel') or {}; mentions=item.get('mentions') or []
                if not vid or not published: continue
                talent=', '.join((m.get('english_name') or m.get('name') or '') for m in mentions if isinstance(m,dict))
                rows.append((vid,item.get('title') or 'Untitled clip',published,f'https://i.ytimg.com/vi/{vid}/mqdefault.jpg',f'https://www.youtube.com/watch?v={vid}',channel.get('english_name') or channel.get('name') or 'Unknown clipper',talent,item.get('lang') or ''))
            sql="INSERT INTO community_clips(id,title,published_at,thumbnail,url,clipper_name,talent_name,language) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,published_at=excluded.published_at,thumbnail=excluded.thumbnail,clipper_name=excluded.clipper_name,talent_name=excluded.talent_name,language=excluded.language"
            with db() as c: c.executemany(sql,rows)
            total += len(rows)
            discovered_ids.extend(row[0] for row in rows)
            if len(items)<50: break
            offset += 50
    counts = youtube_view_counts(list(dict.fromkeys(discovered_ids)))
    if counts:
        with db() as c:
            c.executemany('UPDATE community_clips SET view_count=? WHERE id=?', [(count, vid) for vid, count in counts.items()])
    with db() as c: c.execute('INSERT INTO clip_searches(month_day,last_searched) VALUES(?,?) ON CONFLICT(month_day) DO UPDATE SET last_searched=excluded.last_searched',(month_day,datetime.utcnow().isoformat(timespec='seconds')+'Z'))
    return total

def sync_all():
    with APP.app_context():
        with db() as c: ids=[r['id'] for r in c.execute('SELECT id FROM channels')]
        for channel_id in ids:
            try: sync_channel(channel_id)
            except Exception as exc: APP.logger.exception('Sync failed for %s: %s',channel_id,exc)

@APP.route('/')
def index():
    selected=request.args.get('date') or datetime.now().strftime('%Y-%m-%d'); active_channel=request.args.get('channel','all'); active_tab=request.args.get('tab','streams')
    try: month_day=datetime.strptime(selected,'%Y-%m-%d').strftime('%m-%d')
    except ValueError: selected=datetime.now().strftime('%Y-%m-%d'); month_day=datetime.now().strftime('%m-%d')
    with db() as c:
        channels=c.execute('SELECT * FROM channels ORDER BY title COLLATE NOCASE').fetchall()
        if active_tab=='clips':
            videos=c.execute('SELECT * FROM community_clips WHERE substr(published_at,6,5)=? ORDER BY published_at DESC,clipper_name COLLATE NOCASE,title',(month_day,)).fetchall(); search_info=c.execute('SELECT last_searched FROM clip_searches WHERE month_day=?',(month_day,)).fetchone()
        else:
            sql='SELECT v.*,c.title AS channel_title,c.thumbnail AS channel_avatar FROM videos v JOIN channels c ON c.id=v.channel_id WHERE substr(v.published_at,6,5)=?'; args=[month_day]
            if active_channel!='all': sql+=' AND v.channel_id=?'; args.append(active_channel)
            videos=c.execute(sql+' ORDER BY v.published_at DESC,c.title COLLATE NOCASE,v.title',args).fetchall(); search_info=None
    grouped={}
    for video in videos:
        day=video['published_at'][:10]; streamer=(video['talent_name'] or video['clipper_name'] or 'Community clips') if active_tab=='clips' else video['channel_title']; grouped.setdefault(day,{}).setdefault(streamer,[]).append(video)
    clip_years = {}
    if active_tab == 'clips':
        for video in videos:
            year = video['published_at'][:4]
            clip_years.setdefault(year, []).append(video)
        for year, clips in list(clip_years.items()):
            clip_years[year] = sorted(clips, key=lambda clip: (clip['view_count'], clip['published_at']), reverse=True)[:20]
        total_results = sum(len(clips) for clips in clip_years.values())
    else:
        total_results = len(videos)
    quick_dates=[]; base=datetime.now()
    for n in (0,1,2,3,5,7):
        d=base+timedelta(days=n); quick_dates.append({'value':d.strftime('%Y-%m-%d'),'label':'Today' if n==0 else f'+{n} day'+('' if n==1 else 's'),'display':d.strftime('%b %d')})
    return render_template('index.html',channels=channels,grouped=grouped,selected=selected,month_day=month_day,quick_dates=quick_dates,active_channel=active_channel,total_results=total_results,active_tab=active_tab,search_info=search_info,holodex_ready=bool(HOLODEX_API_KEY),clip_years=clip_years)

@APP.post('/clips/sync')
def sync_clips():
    selected=request.form.get('date') or datetime.now().strftime('%Y-%m-%d')
    try: month_day=datetime.strptime(selected,'%Y-%m-%d').strftime('%m-%d')
    except ValueError: flash('Invalid date.','error'); return redirect(url_for('index',tab='clips'))
    try: flash(f'Community clip search completed. {sync_community_clips(month_day)} records processed.','success')
    except Exception as exc: flash(f'Community clip search failed: {exc}','error')
    return redirect(url_for('index',date=selected,tab='clips'))

@APP.post('/channels')
def add_channel():
    value=request.form.get('channel','').strip()
    try:
        info=identify_channel(value)
        with db() as c: c.execute('''INSERT INTO channels(id,title,input_value,thumbnail,uploads_playlist) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,input_value=excluded.input_value,thumbnail=excluded.thumbnail,uploads_playlist=excluded.uploads_playlist''',(info['id'],info['title'],value,info['thumbnail'],info['uploads_playlist']))
        flash(f"Added {info['title']} and indexed {sync_channel(info['id'])} uploads.",'success')
    except Exception as exc: flash(str(exc),'error')
    return redirect(url_for('index'))

@APP.post('/channels/<channel_id>/delete')
def delete_channel(channel_id):
    with db() as c: c.execute('DELETE FROM videos WHERE channel_id=?',(channel_id,)); c.execute('DELETE FROM channels WHERE id=?',(channel_id,))
    flash('Channel removed.','success'); return redirect(url_for('index'))

@APP.post('/sync')
def sync_now():
    sync_all(); flash('All channels synced.','success'); return redirect(url_for('index'))

init_db()
if os.getenv('ENABLE_SCHEDULER','true').lower()=='true':
    scheduler=BackgroundScheduler(timezone=os.getenv('TZ','America/Sao_Paulo')); scheduler.add_job(sync_all,'cron',hour=int(os.getenv('SYNC_HOUR','4')),minute=0); scheduler.start()
if __name__=='__main__': APP.run(host='0.0.0.0',port=5000)
