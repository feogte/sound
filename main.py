import os
ADMIN_ID = 8872934046
BOT_TOKEN = (os.getenv("TELEGRAM_TOKEN", "").strip() or os.getenv("BOT_TOKEN", "").strip())
if not BOT_TOKEN:
    raise RuntimeError('BOT_TOKEN is missing: set it in Bothost environment variables')
if any(ch.isspace() for ch in BOT_TOKEN):
    raise RuntimeError('BOT_TOKEN contains whitespace: paste only the token from BotFather')
APP_URL = 'https://bot-1796584212-5130-fegote.bothost.tech'
DB_PATH = os.getenv('DB_PATH', 'novera.db')
import asyncio, json, sqlite3, hashlib, hmac, time, random, logging
logging.basicConfig(level=logging.INFO)
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo, ReplyKeyboardRemove
from music import search, catalog_worker
from pathlib import Path

def db():
    c=sqlite3.connect(DB_PATH);c.row_factory=sqlite3.Row;return c
with db() as c:
    c.executescript('CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, seen INTEGER); CREATE TABLE IF NOT EXISTS saved(uid INTEGER, id TEXT, data TEXT, PRIMARY KEY(uid,id)); CREATE TABLE IF NOT EXISTS history(uid INTEGER,id TEXT,data TEXT,seen INTEGER,PRIMARY KEY(uid,id)); CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);')
def maintenance():
    with db() as c:r=c.execute("SELECT value FROM settings WHERE key='maintenance'").fetchone()
    return bool(r and r[0]=='1')
def touch(uid):
    with db() as c:c.execute('INSERT OR REPLACE INTO users VALUES (?,?)',(uid,int(time.time())))
def auth(req):
    p=dict(parse_qsl(req.headers.get('X-Telegram-Init-Data',''),keep_blank_values=True)); sig=p.pop('hash','')
    key=hmac.new(b'WebAppData',BOT_TOKEN.encode(),hashlib.sha256).digest()
    check=hmac.new(key,'\n'.join(f'{k}={v}' for k,v in sorted(p.items())).encode(),hashlib.sha256).hexdigest()
    try:
        if not BOT_TOKEN or not hmac.compare_digest(sig,check) or abs(time.time()-int(p['auth_date']))>86400:raise ValueError()
        uid=int(json.loads(p['user'])['id'])
    except Exception:raise HTTPException(401,'Открой приложение через Telegram')
    touch(uid)
    if maintenance() and uid!=ADMIN_ID:raise HTTPException(503,'Технические работы')
    return uid
bot=Bot(BOT_TOKEN) if BOT_TOKEN else None
dp=Dispatcher(); pending={}
def menu():
    rows=[]
    if APP_URL.startswith('https://'):
        rows.append([InlineKeyboardButton(text='🎧 Открыть Novera Sound',web_app=WebAppInfo(url=APP_URL))])
    rows.append([InlineKeyboardButton(text='Как пользоваться',callback_data='help_music')])
    return InlineKeyboardMarkup(inline_keyboard=rows)
@dp.message(Command('start'))
async def start(m:Message):
    touch(m.from_user.id)
    if maintenance() and m.from_user.id!=ADMIN_ID:return await m.answer('🔧 Сейчас идут технические работы. Загляни позже.')
    await m.answer('🎧 NOVERA SOUND\n\nТвоя музыка — твои правила.\n\n🔎 Найди любимого исполнителя\n🌊 Открой новую музыку в Моей волне\n♡ Собери собственный плейлист\n\nВся музыка в одном приложении.',reply_markup=ReplyKeyboardRemove())
    await m.answer('Готов слушать? Открывай приложение.',reply_markup=menu())
@dp.callback_query(F.data=='help_music')
async def help_music(q):
    await q.answer()
    await q.message.answer('🔎 Поиск — введи название песни или исполнителя.\n🌊 Волна — новые песни по твоим предпочтениям.\n♡ Медиатека — сохранённые песни.\nПлеер находится внизу приложения.',reply_markup=menu())
@dp.message(Command('admin'))
async def admin(m:Message):
    if m.from_user.id!=ADMIN_ID:return
    pending.pop(ADMIN_ID,None)
    await m.answer('Админ-панель',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=k)] for t,k in [('Статистика','stats'),('Рассылка','broadcast'),('Технические работы','maint')]]))
@dp.callback_query(F.data.in_({'stats','broadcast','maint','confirm','cancel'}))
async def controls(q):
    if q.from_user.id!=ADMIN_ID:return await q.answer('Нет доступа')
    await q.answer()
    if q.data=='stats':
        with db() as c:
            total=c.execute('SELECT count(*) FROM users').fetchone()[0]; active=c.execute('SELECT count(*) FROM users WHERE seen>?',(time.time()-86400,)).fetchone()[0]; saved=c.execute('SELECT count(*) FROM saved').fetchone()[0]
        await q.message.answer(f'Пользователей: {total}\nАктивных за сутки: {active}\nСохранённых треков: {saved}')
    elif q.data=='maint':
        value='0' if maintenance() else '1'
        with db() as c:c.execute("INSERT OR REPLACE INTO settings VALUES ('maintenance',?)",(value,))
        await q.message.answer('Техработы '+('включены' if value=='1' else 'выключены'))
    elif q.data=='broadcast':pending[ADMIN_ID]='waiting';await q.message.answer('Пришли сообщение для рассылки')
    elif q.data=='cancel':pending.pop(ADMIN_ID,None);await q.message.answer('Отменено')
    elif q.data=='confirm':
        item=pending.pop(ADMIN_ID,None)
        if not isinstance(item,tuple):return
        with db() as c:ids=[r[0] for r in c.execute('SELECT id FROM users')]
        ok=bad=0
        for uid in ids:
            try:await bot.copy_message(uid,*item);ok+=1
            except Exception:bad+=1
            await asyncio.sleep(.08)
        await q.message.answer(f'Доставлено: {ok}; ошибок: {bad}')
@dp.message(F.from_user.id==ADMIN_ID)
async def capture(m):
    if pending.get(ADMIN_ID)!='waiting':return
    pending[ADMIN_ID]=(m.chat.id,m.message_id)
    await m.answer('Подтвердить рассылку?',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='Отправить',callback_data='confirm'),InlineKeyboardButton(text='Отмена',callback_data='cancel')]]))
@asynccontextmanager
async def lifespan(app):
    try:
        me = await bot.get_me()
        logging.info('Telegram bot authenticated: @%s', me.username)
        await bot.delete_webhook(drop_pending_updates=False)
        task = asyncio.create_task(dp.start_polling(bot, handle_signals=False, close_bot_session=False))
        def report_polling(t):
            if not t.cancelled() and t.exception():
                logging.error('Telegram polling failed: %s', type(t.exception()).__name__)
        task.add_done_callback(report_polling)
        catalog_task = asyncio.create_task(catalog_worker())
        try:
            yield
        finally:
            task.cancel()
            catalog_task.cancel()
            await asyncio.gather(task, catalog_task, return_exceptions=True)
    finally:
        await bot.session.close()
app=FastAPI(lifespan=lifespan)
@app.get('/api/search')
async def find(request:Request,q:str):
    auth(request);return await search(q[:100])
def tracks(uid,table):
    with db() as c:return [json.loads(r[0]) for r in c.execute(f'SELECT data FROM {table} WHERE uid=?',(uid,))]
@app.get('/api/library')
async def library(request:Request):return tracks(auth(request),'saved')
@app.post('/api/library')
async def save(request:Request):
    uid=auth(request);t=await request.json()
    with db() as c:c.execute('INSERT OR REPLACE INTO saved VALUES (?,?,?)',(uid,t['id'],json.dumps(t)))
    return {'ok':True}
@app.delete('/api/library/{tid:path}')
async def remove(request:Request,tid:str):
    with db() as c:c.execute('DELETE FROM saved WHERE uid=? AND id=?',(auth(request),tid))
    return {'ok':True}
@app.post('/api/history')
async def history(request:Request):
    uid=auth(request);t=await request.json()
    with db() as c:c.execute('INSERT OR REPLACE INTO history VALUES (?,?,?,?)',(uid,t['id'],json.dumps(t),int(time.time())))
    return {'ok':True}
@app.get('/api/wave')
async def wave(request:Request):
    uid=auth(request);saved=tracks(uid,'saved');hist=tracks(uid,'history');excluded={t['id'] for t in saved+hist};names={(t['title'].casefold(),t['artist'].casefold()) for t in saved+hist}
    seeds=[t['artist'] for t in saved if t['artist']!='Unknown']; random.shuffle(seeds)
    groups=await asyncio.gather(*(search(q) for q in list(dict.fromkeys(seeds))[:2]+['music']))
    result=[]
    for t in sum(groups,[]):
        key=(t['title'].casefold(),t['artist'].casefold())
        if t['id'] not in excluded and key not in names:result.append(t);names.add(key)
    return result
app.mount('/',StaticFiles(directory=Path(__file__).parent/'web',html=True),name='web')
if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='0.0.0.0',port=int(os.getenv('PORT','3000')))