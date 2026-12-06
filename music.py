import aiohttp, asyncio, re

async def search(q):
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
