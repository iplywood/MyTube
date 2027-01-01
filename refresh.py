"""Fetch new uploads for MyTube and update the JSON files in site/data. Python standard library only.

A run started by hand, or by the page's Refresh button, always checks every channel.
A scheduled run works only when a daily check is due (see SLOTS). At 2 PM every channel is checked. At 5:30 PM only the
channels of GROUP with no upload by 2 PM that day. Each check lists the group's new videos in daily.json.

Reads the API key from the YOUTUBE_API_KEY environment variable. Nothing is written if the run fails.

  site/data/channels.json     {"groups": [name], "channels": [[channel id, name, [group indexes], latest upload]]}
  site/data/feed.json         {"updated": time, "days": [block, newest first]}
  site/data/feed/<block>.json [[video id, title, channel id, published, seconds]], 4 days per file, named by the first day
  site/data/daily.json        {"group": name, "runs": [{"slot", "cutoff", "videos": [same rows as above]}]}, newest first
  folders.json                {group name: [channel id]}, kept up to date by the Mac app. channels.json follows it.
"""
import concurrent.futures as cf, datetime as dt, json, os, pathlib, re, sys, time, urllib.error, urllib.parse, urllib.request
API = 'https://www.googleapis.com/youtube/v3/'
DATA = pathlib.Path(__file__).resolve().parent / 'site' / 'data'
KEEP, OVERLAP, MIN_SECONDS, MAX_PAGES = 24, 3, 30, 5
STOP = {'quotaExceeded', 'dailyLimitExceeded', 'keyInvalid', 'accessNotConfigured', 'ipRefererBlocked',
        'API_KEY_INVALID', 'API_KEY_SERVICE_BLOCKED', 'API_KEY_HTTP_REFERRER_BLOCKED', 'API_KEY_IP_ADDRESS_BLOCKED', 'SERVICE_DISABLED'}
units = 0
GROUP, KEEP_RUNS = 'most queued', 28
BC = dt.timezone(dt.timedelta(hours=-7))  # all year: BC no longer changes its clocks
SLOTS = (('2pm', dt.time(14)), ('530pm', dt.time(17, 30)))
LATE = dt.timedelta(hours=6)  # look back a little, in case YouTube listed an upload late

def iso(t): return t.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def at(day, clock): return dt.datetime.combine(day, clock, BC)
def parse(s): return dt.datetime.fromisoformat(s.replace('Z', '+00:00'))

def due(runs, now):
    done, out, today = {}, [], now.astimezone(BC).date()
    for r in runs: done[r['slot']] = max(done.get(r['slot'], ''), r['cutoff'])
    for slot, clock in SLOTS:
        cut = at(today, clock)
        if cut > now: cut = at(today - dt.timedelta(days=1), clock)
        if done.get(slot, '') < iso(cut): out.append((slot, cut))
    return sorted(out, key=lambda x: x[1])

def quiet(members, videos, cut):
    day = cut.astimezone(BC).date()
    active = {v[2] for v in videos if iso(at(day, dt.time(0))) <= v[3] <= iso(at(day, SLOTS[0][1]))}
    return [c for c in members if c not in active]

def pick(slot, cut, members, videos, runs):
    """The videos for one check: new up to its time, and not listed by an earlier check."""
    last = max((r['cutoff'] for r in runs if r['slot'] == slot), default=None)
    if slot != '2pm': start, members = iso(at(cut.astimezone(BC).date(), SLOTS[0][1])), quiet(members, videos, cut)
    else: start = iso(parse(last) - LATE) if last else iso(cut - dt.timedelta(days=1))
    listed, members = {v[0] for r in runs for v in r['videos']}, set(members)
    return sorted((v for v in videos if v[2] in members and start < v[3] <= iso(cut) and v[0] not in listed), key=lambda v: v[3], reverse=True)

def follow_folders(chdoc):
    """Groups and channels as in folders.json, keeping the names and dates already known."""
    f = DATA.parent.parent / 'folders.json'
    if not f.exists(): return
    groups = json.loads(f.read_text(encoding='utf-8')); known = {c[0]: c for c in chdoc['channels']}
    ids = [i for i in dict.fromkeys(i for l in groups.values() for i in l) if re.fullmatch(r'UC[\w-]{22}', i)]
    sets = [set(l) for l in groups.values()]
    chdoc['groups'] = list(groups)
    chdoc['channels'] = [[i, known[i][1] if i in known else '', [n for n, s in enumerate(sets) if i in s], known[i][3] if i in known else None] for i in ids]

def changed(yes):
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a') as f: f.write(f"changed={'yes' if yes else 'no'}\n")


def block(p):
    n = dt.date.fromisoformat(p[:10]).toordinal()
    return dt.date.fromordinal(n - n % 4).isoformat()

def reasons(e):
    """The error codes YouTube gave. Its full message is not printed, because the run log is public."""
    try:
        err = json.loads(e.read().decode('utf-8', 'ignore'))['error']
        return {x.get('reason') for k in ('errors', 'details') for x in err.get(k, []) if x.get('reason')}
    except (ValueError, KeyError, TypeError, AttributeError, OSError): return set()

def call(path, **q):
    """Returns the payload, None when YouTube has no such list. Raises when the run should stop or the channel failed."""
    global units
    req = urllib.request.Request(API + path + '?' + urllib.parse.urlencode(q), headers={'X-goog-api-key': os.environ['YOUTUBE_API_KEY'].strip()})
    for wait in (1, 4, None):
        units += 1
        try:
            with urllib.request.urlopen(req, timeout=25) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            why = reasons(e)
            if why & STOP: raise SystemExit(f'STOP: YouTube refused the request ({e.code}): {", ".join(sorted(why))}')
            if wait is None or (e.code < 500 and e.code != 429 and not any('ateLimit' in w for w in why)): raise
        except (OSError, ValueError):
            if wait is None: raise
        time.sleep(wait)

def uploads(cid, since):
    """Long-form uploads since a date. The UULF list leaves out Shorts and livestreams."""
    out, tok = [], None
    for _ in range(MAX_PAGES):
        d = call('playlistItems', part='contentDetails', playlistId='UULF' + cid[2:], maxResults=50, **({'pageToken': tok} if tok else {}))
        if not d: break
        got = [(i['contentDetails'].get('videoId'), i['contentDetails'].get('videoPublishedAt')) for i in d.get('items', [])]
        out += [v for v, p in got if v and p and p >= since]
        tok = d.get('nextPageToken')
        if not tok or any(p and p < since for _, p in got): break
    return out

def seconds(s):
    m = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', s or '')
    if not m: return None
    d, h, mi, x = (int(g or 0) for g in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + x

def window(updated):
    now = dt.datetime.now(dt.timezone.utc)
    start = max(dt.datetime.fromisoformat(updated.replace('Z', '+00:00')) - dt.timedelta(days=OVERLAP), now - dt.timedelta(days=30))
    days = {block((start + dt.timedelta(days=i)).isoformat()) for i in range((now.date() - start.date()).days + 1)}
    return start.strftime('%Y-%m-%dT%H:%M:%SZ'), sorted(days), now

def dump(x): return json.dumps(x, ensure_ascii=False, separators=(',', ':'))
def rows(l): return '[\n' + ',\n'.join(map(dump, l)) + '\n]'   # one entry per line keeps the daily commits small
def read(name): return json.loads((DATA / name).read_text(encoding='utf-8'))

def main():
    if not os.environ.get('YOUTUBE_API_KEY', '').strip(): raise SystemExit('STOP: the YOUTUBE_API_KEY secret is not set')
    meta, chdoc = read('feed.json'), read('channels.json')
    daily = read('daily.json') if (DATA / 'daily.json').exists() else {'runs': []}
    runs, todo = daily['runs'], due(daily['runs'], dt.datetime.now(dt.timezone.utc))
    if not todo and os.environ.get('GITHUB_EVENT_NAME') == 'schedule':
        changed(False); return print('Nothing is due')
    follow_folders(chdoc)
    chans = chdoc['channels']; known = {c[0] for c in chans}
    since, days, now = window(meta['updated'])
    old = {d: read(f'feed/{d}.json') for d in {*days, *meta['days']} if (DATA / f'feed/{d}.json').exists()}
    members = [c[0] for c in chans if GROUP in chdoc['groups'] and chdoc['groups'].index(GROUP) in c[2]]
    full = not todo or os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' or any(slot == '2pm' for slot, _ in todo)
    scan = [c[0] for c in chans] if full else quiet(members, [v for l in old.values() for v in l], todo[0][1])
    failed, ids = 0, []
    with cf.ThreadPoolExecutor(16) as ex:
        for j in cf.as_completed([ex.submit(uploads, c, since) for c in scan]):
            try: ids += j.result()
            except SystemExit: ex.shutdown(cancel_futures=True); raise
            except Exception: failed += 1
        if failed > max(2, len(scan) * .05): raise SystemExit(f'STOP: {failed} of {len(scan)} channels failed')
        have = {v[0] for l in old.values() for v in l}
        new = [i for i in dict.fromkeys(ids) if i not in have]
        added, titles = [], {}
        for r in ex.map(lambda b: call('videos', part='snippet,contentDetails', id=','.join(b), maxResults=50), [new[i:i+50] for i in range(0, len(new), 50)]):
            for v in (r or {}).get('items', []):
                sn, s = v['snippet'], seconds(v.get('contentDetails', {}).get('duration'))
                if sn.get('liveBroadcastContent', 'none') != 'none' or sn['channelId'] not in known or (s and s < MIN_SECONDS): continue
                titles[sn['channelId']] = sn['channelTitle']
                if sn['publishedAt'] >= since: added.append([v['id'], sn['title'], sn['channelId'], sn['publishedAt'], s])
        unnamed = [c[0] for c in chans if not c[1]]
        for r in ex.map(lambda b: call('channels', part='snippet', id=','.join(b), maxResults=50), [unnamed[i:i+50] for i in range(0, len(unnamed), 50)]):
            for c in (r or {}).get('items', []): titles[c['id']] = c['snippet']['title']

    last, files = {}, {}
    videos = list({v[0]: v for v in [v for l in old.values() for v in l] + added}.values())
    for slot, cut in todo: runs.insert(0, {'slot': slot, 'cutoff': iso(cut), 'videos': pick(slot, cut, members, videos, runs)})
    files['daily.json'] = '{"group":' + dump(GROUP) + ',"runs":' + rows(runs[:KEEP_RUNS]) + '}'
    for v in added: last[v[2]] = max(last.get(v[2], ''), v[3])
    for c in chans:
        c[1] = titles.get(c[0]) or c[1]
        if last.get(c[0], '') > (c[3] or ''): c[3] = last[c[0]]
    keep = sorted({*meta['days'], *(block(v[3]) for v in added)}, reverse=True)[:KEEP]
    for d in {block(v[3]) for v in added} & set(keep):
        l = {v[0]: v for v in old.get(d, []) + [v for v in added if block(v[3]) == d]}
        files[f'feed/{d}.json'] = rows(sorted(l.values(), key=lambda v: v[3], reverse=True))
    files['channels.json'] = '{"groups":' + dump(chdoc['groups']) + ',"channels":' + rows(chans) + '}'
    files['feed.json'] = dump({'updated': iso(now) if full else meta['updated'], 'days': keep})
    for name, s in files.items(): (DATA / name).write_text(s + '\n', encoding='utf-8')
    for f in (DATA / 'feed').glob('*.json'):
        if f.stem not in keep: f.unlink()
    changed(True)
    print(f'Checks: {", ".join(s for s, _ in todo) or "none due"}. {len(scan)} channels read. {len(added)} new videos from {len(last)} channels, {failed} channels failed, about {units} units')

if __name__ == '__main__':
    try: main()
    except SystemExit as e:
        print(f'::error::{e}')  # a note on the run, which the page reads to say what went wrong
        raise
