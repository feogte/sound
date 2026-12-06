import os, asyncio, sqlite3, random, time
from collections import Counter
from aiogram import BaseMiddleware
import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton

# Настройки бота
ADMIN = 8872934046
TOKEN = os.getenv('BOT_TOKEN', '')  # Токен задаётся в Bothost

db = sqlite3.connect(os.getenv('DB_PATH', 'music.db'))
db.execute('CREATE TABLE IF NOT EXISTS favorites (uid INTEGER, tid INTEGER, title TEXT, artist TEXT, genre TEXT, url TEXT, PRIMARY KEY(uid,tid))')
db.commit()
dp = Dispatcher()
tracks = {}
seen = {}
modes = {}
menu = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text='🔎 Поиск'), KeyboardButton(text='❤️ Плейлист')],[KeyboardButton(text='🌊 Моя волна')]], resize_keyboard=True)

async def search(term, limit=20):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
        async with s.get('https://itunes.apple.com/search', params={'term':term,'entity':'song','limit':limit}) as r:
            r.raise_for_status()
            data = await r.json(content_type=None)
    result=[]
    for t in data.get('results',[]):
        if t.get('trackId') and t.get('trackViewUrl'):
            item=(t['trackId'],t.get('trackName',''),t.get('artistName',''),t.get('primaryGenreName',''),t['trackViewUrl'])
            tracks[item[0]]=item
            result.append(item)
    return result

def favorites(uid):
    return db.execute('SELECT tid,title,artist,genre,url FROM favorites WHERE uid=?',(uid,)).fetchall()

async def show(m, items, saved=False):
    if not items:
        await m.answer('Ничего не найдено. Попробуй другой запрос.'); return
    for tid,title,artist,genre,url in items[:8]:
        tracks[tid]=(tid,title,artist,genre,url)
        kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🎧 Открыть трек',url=url),InlineKeyboardButton(text='Удалить' if saved else '❤️ В плейлист',callback_data=f'del:{tid}' if saved else f'fav:{tid}')]])
        await m.answer(f'{artist} — {title}\nЖанр: {genre}',reply_markup=kb)

for sql in [
    'CREATE TABLE IF NOT EXISTS users (uid INTEGER PRIMARY KEY, name TEXT, joined INTEGER, active INTEGER)',
    'CREATE TABLE IF NOT EXISTS events (uid INTEGER, kind TEXT, detail TEXT, ts INTEGER)',
    'CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)']:
    db.execute(sql)
db.commit()

def event(uid, kind, detail=''):
    db.execute('INSERT INTO events VALUES (?,?,?,?)',(uid,kind,detail,int(time.time())))
    db.commit()

class Activity(BaseMiddleware):
    async def __call__(self, handler, obj, data):
        u=obj.from_user
        if not u: return await handler(obj,data)
        chat = obj.chat if isinstance(obj, Message) else getattr(obj.message, 'chat', None)
        if not chat or chat.type != 'private': return
        now=int(time.time())
        db.execute('INSERT INTO users VALUES (?,?,?,?) ON CONFLICT(uid) DO UPDATE SET active=excluded.active,name=excluded.name',(u.id,u.full_name,now,now)); db.commit()
        maintenance=db.execute("SELECT value FROM settings WHERE key='maintenance'").fetchone()
        if u.id!=ADMIN and maintenance and maintenance[0]=='1':
            if isinstance(obj,Message): await obj.answer('🔧 Технические работы. Попробуй позже.')
            else: await obj.answer('Технические работы',show_alert=True)
            return
        return await handler(obj,data)

dp.message.outer_middleware(Activity())
dp.callback_query.outer_middleware(Activity())
admin_menu=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='📊 Статистика',callback_data='adm:stats')],[InlineKeyboardButton(text='📢 Рассылка',callback_data='adm:send')],[InlineKeyboardButton(text='🔧 Техработы',callback_data='adm:maintenance')]])
admin_state={}

@dp.message(Command('admin'),F.from_user.id==ADMIN)
async def admin(m:Message):
    admin_state.clear()
    await m.answer('⚙️ Админ-панель',reply_markup=admin_menu)

@dp.callback_query(F.data.startswith('adm:'))
async def admin_action(c:CallbackQuery):
    if c.from_user.id!=ADMIN: return await c.answer('Нет доступа',show_alert=True)
    await c.answer()
    action=c.data.split(':')[1]; m=c.message
    if action=='stats':
        now=int(time.time())
        def count(sql,args=()): return db.execute(sql,args).fetchone()[0]
        lines=[f'Всего: {count("SELECT COUNT(*) FROM users")}',f'Новые за сутки: {count("SELECT COUNT(*) FROM users WHERE joined>?",(now-86400,))}',f'Активные за сутки: {count("SELECT COUNT(*) FROM users WHERE active>?",(now-86400,))}',f'Активные за неделю: {count("SELECT COUNT(*) FROM users WHERE active>?",(now-604800,))}']
        lines += [f'{k}: {n}' for k,n in db.execute("SELECT kind,COUNT(*) FROM events WHERE kind != 'ai' GROUP BY kind")]
        await m.answer('📊 Статистика\n'+'\n'.join(lines))
    elif action=='maintenance':
        old=db.execute("SELECT value FROM settings WHERE key='maintenance'").fetchone(); val='0' if old and old[0]=='1' else '1'
        db.execute("INSERT OR REPLACE INTO settings VALUES ('maintenance',?)",(val,)); db.commit(); await m.answer('Техработы '+('включены' if val=='1' else 'выключены'))
    elif action=='send':
        admin_state.clear(); admin_state['mode']='send'; await m.answer('Отправь текст, фото или видео для рассылки.')
    elif action=='cancel':
        admin_state.clear(); await m.answer('Отменено')
    elif action=='confirm':
        source=admin_state.pop('source',None); admin_state.clear()
        if not source: return await m.answer('Нет ожидающей рассылки')
        ok=bad=0
        for (uid,) in db.execute('SELECT uid FROM users').fetchall():
            try:
                await c.bot.copy_message(uid,source[0],source[1]); ok+=1
            except Exception: bad+=1
            await asyncio.sleep(.06)
        await m.answer(f'Рассылка завершена. Доставлено: {ok}. Ошибок: {bad}.')

@dp.message(F.from_user.id==ADMIN, lambda m: bool(admin_state.get('mode')))
async def admin_input(m:Message):
    mode=admin_state.pop('mode')
    if not (m.text or m.photo or m.video):
        admin_state['mode']='send'
        return await m.answer('Поддерживаются текст, фото и видео.')
    admin_state['source']=(m.chat.id,m.message_id)
    await m.answer('Подтвердить рассылку?',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Отправить',callback_data='adm:confirm'),InlineKeyboardButton(text='Отмена',callback_data='adm:cancel')]]))

@dp.message(CommandStart())
async def start(m: Message):
    await m.answer('🎵 Novera Sound — музыкальный бот. Найди треки и собери свою медиатеку!',reply_markup=menu)

@dp.callback_query(F.data.startswith('fav:'))
async def save(c: CallbackQuery):
    t=tracks.get(int(c.data.split(':')[1]))
    if not t:
        await c.answer('Найди трек заново.',show_alert=True); return
    db.execute('INSERT OR IGNORE INTO favorites VALUES (?,?,?,?,?,?)',(c.from_user.id,*t)); db.commit()
    await c.answer('Добавлено в плейлист ❤️')

@dp.message(F.text=='🔎 Поиск')
async def ask_search(m: Message):
    modes[m.from_user.id]='search'; await m.answer('Введи название трека или исполнителя.')

@dp.message(F.text=='❤️ Плейлист')
async def fav(m: Message):
    modes.pop(m.from_user.id,None)
    await playlist_page(m,m.from_user.id,0)

async def playlist_page(m,uid,page):
    items=favorites(uid)
    page=max(0,min(page,max(0,(len(items)-1)//8)))
    if not items: return await m.answer('Плейлист пуст. Добавь треки через поиск или волну.')
    await show(m,items[page*8:page*8+8],saved=True)
    buttons=[]
    if page: buttons.append(InlineKeyboardButton(text='⬅️',callback_data=f'pl:{page-1}'))
    if (page+1)*8<len(items): buttons.append(InlineKeyboardButton(text='➡️',callback_data=f'pl:{page+1}'))
    await m.answer(f'Плейлист · страница {page+1} из {(len(items)+7)//8}',reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons]) if buttons else None)

@dp.callback_query(F.data.startswith('pl:'))
async def playlist_next(c:CallbackQuery):
    await c.answer()
    await playlist_page(c.message,c.from_user.id,int(c.data.split(':')[1]))

@dp.callback_query(F.data.startswith('del:'))
async def playlist_remove(c:CallbackQuery):
    db.execute('DELETE FROM favorites WHERE uid=? AND tid=?',(c.from_user.id,int(c.data.split(':')[1])))
    db.commit()
    await c.answer('Удалено из плейлиста')
    await c.message.edit_reply_markup(reply_markup=None)

wave_queues = {}
wave_locks = {}

def track_key(t):
    return (t[1].strip().casefold(), t[2].strip().casefold())

async def next_track(uid):
    saved = favorites(uid)
    excluded = {t[0] for t in saved}
    excluded_names = {track_key(t) for t in saved}
    history = seen.setdefault(uid, set())
    queue = wave_queues.setdefault(uid, [])
    def eligible(t):
        return t[0] not in excluded and track_key(t) not in excluded_names and t[0] not in history
    queue[:] = [t for t in queue if eligible(t)]
    if not queue:
        artists = Counter(t[2] for t in saved if t[2])
        genres = Counter(t[3] for t in saved if t[3])
        seeds = list(dict.fromkeys([x for x,_ in artists.most_common(3)] + [x for x,_ in genres.most_common(2)]))
        if not seeds:
            seeds = ['pop', 'hip hop', 'electronic', 'rock', 'indie']
        pool = {}
        for seed in seeds:
            for t in await search(seed, 50):
                if eligible(t) and (not saved or t[2] in artists or t[3] in genres):
                    pool[track_key(t)] = t
        queue.extend(pool.values())
        random.shuffle(queue)
        queue.sort(key=lambda t: artists[t[2]]*2 + genres[t[3]], reverse=True)
    if not queue:
        return None
    t = queue.pop(0)
    history.add(t[0])
    return t

def wave_card(t):
    tid,title,artist,genre,url=t
    return (f'🌊 Novera Flow\n\n🎵 {title}\n👤 {artist}\nЖанр: {genre}', InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🎧 Открыть трек',url=url)],
        [InlineKeyboardButton(text='❤️ В плейлист',callback_data=f'fav:{tid}'),InlineKeyboardButton(text='Следующий ⏭',callback_data='wave:next')]]))

@dp.message(F.text=='🌊 Моя волна')
async def wave(m: Message):
    uid=m.from_user.id; event(uid,'wave'); modes.pop(uid,None)
    async with wave_locks.setdefault(uid, asyncio.Lock()):
        wave_queues.pop(uid,None)
        seen.pop(uid,None)
        try:
            t=await next_track(uid)
            if not t: return await m.answer('Новых рекомендаций пока нет. Попробуй добавить другие треки.')
            text,kb=wave_card(t)
            await m.answer(text,reply_markup=kb)
        except (aiohttp.ClientError, asyncio.TimeoutError): await m.answer('Каталог временно недоступен.')

@dp.callback_query(F.data=='wave:next')
async def wave_next(c: CallbackQuery):
    await c.answer()
    uid=c.from_user.id
    lock=wave_locks.setdefault(uid,asyncio.Lock())
    if lock.locked(): return
    async with lock:
        try:
            t=await next_track(uid)
            if not t: return await c.message.answer('Новые треки закончились. Запусти волну заново или обнови плейлист.')
            event(uid,'wave_next')
            text,kb=wave_card(t)
            await c.message.edit_text(text,reply_markup=kb)
        except (aiohttp.ClientError, asyncio.TimeoutError): await c.message.answer('Каталог временно недоступен.')

@dp.message(F.text)
async def handle(m: Message):
    if m.text.startswith('/'):
        return
    try:
        event(m.from_user.id, 'search', m.text)
        await show(m, await search(m.text))
    except (aiohttp.ClientError, asyncio.TimeoutError):
        await m.answer('Каталог временно недоступен. Попробуй позже.')

async def main():
    if not TOKEN: raise SystemExit('Укажи переменную окружения BOT_TOKEN')
    async with Bot(TOKEN) as bot: await dp.start_polling(bot)

if __name__=='__main__': asyncio.run(main())
