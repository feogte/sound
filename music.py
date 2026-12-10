import aiohttp, asyncio, re

async def legacy_search(q):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
        async def archive():
            safe=re.sub(r'[^\w\s-]', ' ', q)[:100]
            params={'q':f'mediatype:audio AND (licenseurl:*creativecommons.org/licenses/by/* OR licenseurl:*creativecommons.org/publicdomain/zero/*) AND ({safe or "music"})','fl[]':['identifier','title','creator','licenseurl'],'rows':25,'output':'json'}
            async with s.get('https://archive.org/advancedsearch.php',params=params) as r:
                docs=(await r.json())['response']['docs']
            async def item(d):
                ident=d['identifier']; lic=str(d.get('licenseurl',''))
                if not re.search(r'creativecommons.org/(licenses/by/|publicdomain/zero/)',lic): return None
                async with s.get('https://archive.org/metadata/'+ident) as r: m=await r.json()
                f=next((f for f in m.get('files',[]) if f.get('name','').lower().endswith('.mp3')),None)
                if not f:return None
                from urllib.parse import quote
                return dict(id='ia:'+ident,title=str(d.get('title',ident)),artist=str(d.get('creator','Unknown')),genre='Music',url='https://archive.org/download/'+quote(ident)+'/'+quote(f['name']),source='https://archive.org/details/'+quote(ident),license=lic)
            return [x for x in await asyncio.gather(*(item(d) for d in docs),return_exceptions=True) if isinstance(x,dict)]
        async def openverse():
            async with s.get('https://api.openverse.org/v1/audio/',params={'q':q or 'music','license':'by,cc0','page_size':20,'category':'music'}) as r:
                data=await r.json()
            return [dict(id='ov:'+x['id'],title=x.get('title') or 'Untitled',artist=x.get('creator') or 'Unknown',genre='Music',url=x['url'],source=x.get('foreign_landing_url'),license=x.get('license_url')) for x in data.get('results',[]) if x.get('url') and x.get('license') in ('by','cc0')]
        results=await asyncio.gather(archive(),openverse(),return_exceptions=True)
        out=[]; seen=set()
        for group in results:
            if not isinstance(group,list):continue
            for t in group:
                key=(t['title'].casefold(),t['artist'].casefold())
                if key not in seen:out.append(t);seen.add(key)
        return out


async def audius_search(q):
    import os
    base = 'https://api.audius.co/v1'
    key = os.getenv('AUDIUS_API_KEY', '').strip()
    headers = {'x-api-key': key} if key else {}
    trending = not q.strip() or q.strip().lower() == 'music'
    params = {'limit': 40}
    if not trending:
        params['query'] = q
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12), headers=headers) as s:
        async with s.get(base + ('/tracks/trending' if trending else '/tracks/search'), params=params) as r:
            r.raise_for_status()
            data = await r.json()
    out = []
    for t in data.get('data', []):
        if not t.get('id') or t.get('is_streamable') is False or t.get('is_available') is False or t.get('stream_conditions') or t.get('is_premium') or t.get('is_unlisted'):
            continue
        tid = str(t['id'])
        user = t.get('user') or {}
        art = t.get('artwork') or {}
        permalink = t.get('permalink') or ''
        out.append(dict(id='audius:'+tid, title=t.get('title') or 'Untitled', artist=user.get('name') or 'Unknown', genre=t.get('genre') or 'Music', url=base+'/tracks/'+tid+'/stream', source='https://audius.co'+permalink if permalink.startswith('/') else 'https://audius.co', artwork=art.get('150x150') or art.get('480x480'), provider='Audius'))
    return out

async def jamendo_search(q):
    import os
    client_id = os.getenv('JAMENDO_CLIENT_ID', '').strip()
    if not client_id:
        return []
    params = {'client_id': client_id, 'format': 'json', 'limit': 30,
              'audioformat': 'mp32', 'include': 'musicinfo', 'search': q}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
        async with s.get('https://api.jamendo.com/v3.0/tracks/', params=params) as r:
            r.raise_for_status()
            data = await r.json()
    return [dict(id='jamendo:'+str(t['id']), title=t['name'],
                 artist=t['artist_name'], genre='Music', url=t['audio'],
                 source=t.get('shareurl'), artwork=t.get('image'),
                 license=t.get('license_ccurl'), provider='Jamendo')
            for t in data.get('results', [])
            if t.get('audio') and t.get('id') and
            re.search(r'creativecommons.org/(licenses/by/|publicdomain/zero/)', t.get('license_ccurl') or '')]


async def commons_search(q):
    import html
    from urllib.parse import quote
    params = {'action':'query','format':'json','generator':'search',
              'gsrnamespace':6,'gsrlimit':30,'gsrsearch':(q or 'music')+' filetype:audio',
              'prop':'imageinfo','iiprop':'url|mime|extmetadata'}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),
            headers={'User-Agent':'NoveraSound/1.0 (https://github.com/feogte/sound)'}) as s:
        async with s.get('https://commons.wikimedia.org/w/api.php',params=params) as r:
            r.raise_for_status()
            data=await r.json()
    out=[]
    for p in data.get('query',{}).get('pages',{}).values():
        info=(p.get('imageinfo') or [{}])[0]
        meta=info.get('extmetadata',{})
        def val(k):
            return html.unescape(re.sub(r'<[^>]+>','',meta.get(k,{}).get('value',''))).strip()
        lic=val('LicenseShortName').lower()
        if not (lic.startswith('cc by ') or lic in ('cc0','public domain')): continue
        if not info.get('url') or info.get('mime') not in ('audio/mpeg','audio/ogg','audio/flac','audio/wav','application/ogg'): continue
        title=p.get('title','').removeprefix('File:').rsplit('.',1)[0]
        out.append(dict(id='commons:'+str(p['pageid']),title=title,artist=val('Artist') or 'Unknown',genre='Music',url=info['url'],source=info.get('descriptionurl'),license=val('LicenseUrl') or lic,provider='Wikimedia Commons'))
    return out

async def ccmixter_search(q):
    params={'f':'json','search':q or 'music','limit':30,'datasource':'uploads'}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
        async with s.get('https://ccmixter.org/api/query',params=params) as r:
            r.raise_for_status()
            data=await r.json(content_type=None)
    out=[]
    if not isinstance(data,list): return out
    for t in data:
        lic=t.get('license_url') or ''
        if not re.search(r'creativecommons\.org/(licenses/by/|publicdomain/zero/)',lic): continue
        for f in t.get('files',[]):
            url=f.get('download_url') or f.get('file_url') or ''
            if not url.startswith('https://') or not (str(f.get('file_name','')).lower().endswith('.mp3') or url.lower().split('?')[0].endswith('.mp3')): continue
            if not t.get('upload_id'): continue
            out.append(dict(id='ccmixter:'+str(t['upload_id']),title=t.get('upload_name') or 'Untitled',artist=t.get('user_real_name') or t.get('user_name') or 'Unknown',genre='Music',url=url,source=t.get('file_page_url') or t.get('upload_page_url'),license=lic,provider='ccMixter'))
            break
    return out


async def own_catalog_search(q):
    import os, json, unicodedata
    from pathlib import Path
    path = Path(os.getenv('CATALOG_PATH', '/app/data/catalog.json'))
    def load():
        if not path.is_file():
            return []
        return json.loads(path.read_text(encoding='utf-8'))
    data = await asyncio.to_thread(load)
    def norm(s):
        return unicodedata.normalize('NFKC', str(s)).casefold().replace('ё','е')
    terms = norm(q).split() if norm(q).strip() != 'music' else []
    out = []
    for t in data:
        if not isinstance(t, dict) or not all(t.get(k) for k in ('id','title','artist','url','license','source')):
            continue
        if not str(t['url']).startswith('https://'):
            continue
        hay = norm(' '.join(str(t.get(k,'')) for k in ('title','artist','genre','aliases')))
        if all(term in hay for term in terms):
            out.append(dict(t, id='novera:'+str(t['id']), provider='Novera Sound', genre=t.get('genre') or 'Music'))
    return out[:100]

async def search(q):
    import logging
    groups = await asyncio.gather(own_catalog_search(q), audius_search(q), legacy_search(q),
                                  jamendo_search(q), commons_search(q), ccmixter_search(q), return_exceptions=True)
    valid = []
    for group in groups:
        if isinstance(group, list):
            valid.append(group)
        else:
            logging.warning('Music provider failed: %s', type(group).__name__)
    out, seen = [], set()
    for i in range(max((len(g) for g in valid), default=0)):
        for group in valid:
            if i >= len(group):
                continue
            t = group[i]
            key = tuple(re.sub(r'[^\w]+', '', str(t.get(k, '')).casefold())
                        for k in ('title', 'artist'))
            if key not in seen and t.get('url'):
                seen.add(key)
                out.append(t)
    return out


async def catalog_worker():
    import os, json, logging
    from pathlib import Path
    path = Path(os.getenv('CATALOG_PATH', '/app/data/catalog.json'))
    artists = ['Scally Milano','9mice','Kai Angel','OG Buda','Boulevard Depo',
               'FRIENDLY THUG 52 NGG','Big Baby Tape','Kizaru','MAYOT','Heronwater',
               'Платина','ЛСП','Баста','Мияги','Макан','Скриптонит','ATL',
               'Oxxxymiron','Хаски','Три дня дождя','Кишлак','Триагрутрика',
               'Travis Scott','Playboi Carti','Eminem','Drake','Kendrick Lamar']
    while True:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
            indexed = {str(t['id']):t for t in data if isinstance(t,dict) and t.get('id')}
            for artist in artists:
                groups = await asyncio.gather(legacy_search(artist), jamendo_search(artist),
                    commons_search(artist), ccmixter_search(artist), return_exceptions=True)
                for group in groups:
                    if not isinstance(group,list):
                        continue
                    for t in group:
                        if not all(t.get(k) for k in ('id','title','artist','url','license','source')):
                            continue
                        if not str(t['url']).startswith('https://'):
                            continue
                        if artist.casefold() not in str(t['artist']).casefold():
                            continue
                        indexed[str(t['id'])] = t
                tmp = path.with_suffix('.tmp')
                tmp.write_text(json.dumps(list(indexed.values()),ensure_ascii=False),encoding='utf-8')
                tmp.replace(path)
                await asyncio.sleep(5)
            logging.info('Novera catalog: %d licensed tracks',len(indexed))
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception('Catalog refresh failed')
        await asyncio.sleep(21600)
