"""Otkli • one polling process, private chats only."""
import asyncio, logging, os, secrets, sqlite3, time
from pathlib import Path
from datetime import datetime, timezone, timedelta
from html import escape as h
import aiohttp
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, BotCommand
from aiogram.exceptions import TelegramAPIError

ADMIN=7325597184
URL=os.getenv('SITE_URL','https://otkli.153-79-249-61.sslip.io').rstrip('/')
KEY=os.getenv('OTKLI_BOT_KEY','')
PRICE=[0,int(os.getenv('BASIC_STARS','184')),int(os.getenv('ULTRA_STARS','552'))]
SELL=os.getenv('ENABLE_STARS')=='1'
PLAN=['Free','Basic','Ultra']
GOAL=[0,10,50]
path=Path(os.getenv('DATA_DIR','/app/data'))
path.mkdir(exist_ok=True,parents=True)
db=sqlite3.connect(path/'otkli.sqlite',isolation_level=None)
db.row_factory=sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS content(t INTEGER PRIMARY KEY,txt TEXT,pic TEXT);
CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY,mode TEXT);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,tid INTEGER,uid TEXT,name TEXT,t INTEGER,status TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS active_task ON tasks(tid) WHERE status IN ('draft','review','retry');
CREATE TABLE IF NOT EXISTS proof(id INTEGER PRIMARY KEY,task INTEGER,txt TEXT,pic TEXT,uniqueid TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS invoices(ref TEXT PRIMARY KEY,tid INTEGER,uid TEXT,t INTEGER,amount INTEGER,created INTEGER);
CREATE TABLE IF NOT EXISTS delivery(ref TEXT PRIMARY KEY,tid INTEGER,uid TEXT,t INTEGER,status TEXT,charge TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS audience(id INTEGER PRIMARY KEY);
""")
q=db.execute
def one(*args):return q(*args).fetchone()
for t in (1,2):
    q('INSERT OR IGNORE INTO content VALUES(?,?,?)',(t,'Напишите содержательные комментарии в местах, где это разрешено. Сначала уточните площадки у поддержки. Не рассылайте одинаковый текст и не публикуйте фиктивные отзывы.',''))
def state(uid,mode=''):q('INSERT OR REPLACE INTO state VALUES(?,?)',(uid,mode))
def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=a,**({'url':b} if b.startswith('https://') else {'callback_data':b})) for a,b in row] for row in rows if row])
HOME=[('‹  Главное меню','home')]
SITE=[('↗  Открыть Otkli',URL)]
def date(ms):return datetime.fromtimestamp(ms/1000,timezone(timedelta(hours=2))).strftime('%d.%m.%Y в %H:%M')
def name(u):return u.username or ''
class Problem(Exception):pass
async def api(tid,username,op='status',**kw):
    try:
        async with http.post(URL+'/internal/telegram',headers={'Authorization':'Bearer '+KEY},json=dict(tid=tid,name=username,op=op,**kw),allow_redirects=False) as r:
            if r.status not in (200,400):raise Problem('Связь с Otkli недоступна. Администратору нужно проверить обновление сайта и ключ.')
            data=await r.json()
            if r.status==400:raise Problem(data.get('error','Проверьте профиль.'))
            return data
    except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
        raise Problem('Сайт временно недоступен. Повторите позже.')
async def profile(u,t=0):
    a=await api(u.id,name(u))
    if t and a['tier'] not in (0,t):raise Problem('У вас другой активный тариф. Сменить его можно после окончания срока.')
    return a
async def send(uid,txt,markup=None,pic=None):
    if pic:return await bot.send_photo(uid,pic,caption=txt,reply_markup=markup)
    return await bot.send_message(uid,txt,reply_markup=markup,disable_web_page_preview=True)
async def notify(uid,*args):
    try:await send(uid,*args)
    except TelegramAPIError:logging.warning('Уведомление недоступно')
async def home(uid):
    state(uid)
    await send(uid,'<b>Otkli  /  Заказы для фрилансеров</b>\n\nНайдите проект в ленте или откройте больше заказов на 7 дней.\n\n<b>Basic</b>  ·  10 комментариев\n<b>Ultra</b>  ·  50 комментариев\n\nДля начала войдите на сайт и нажмите <b>В кабинет → Связать Telegram</b>.',kb(SITE,[('Получить Basic','plan1'),('Получить Ultra','plan2')],[('Мой доступ','me'),('Поддержка','help')],[('Управление','admin')] if uid==ADMIN else [],[('⭐ Купить за звёзды','buy')]))
async def plan(uid,t):
    _,txt,pic=one('SELECT * FROM content WHERE t=?',(t,))
    await send(uid,f'<b>Otkli {PLAN[t]}  ·  7 дней</b>\n{GOAL[t]} комментариев  /  ручная проверка\n\n{h(txt)}\n\nПришлите ссылки или скриншоты. На одном снимке может быть несколько комментариев.',kb([('Сдать работу','task'+str(t))],[('⭐ Купить за '+str(PRICE[t]),'pay'+str(t))],HOME),pic)
async def admin():
    counts=[one('SELECT count(*) FROM '+x)[0] for x in ('audience',"tasks WHERE status='review'","delivery WHERE status='done'","delivery WHERE status='pending'")]
    await send(ADMIN,f'<b>Управление  /  Otkli</b>\n\nПользователи   {counts[0]}\nНа проверке   {counts[1]}\nВыдано подписок   {counts[2]}\nОжидают выдачи   {counts[3]}',kb([('Проверить заявки','queue')],*[[(f'{PLAN[t]} · Текст',f'text{t}'),('Фото',f'photo{t}'),('Убрать',f'del{t}')] for t in (1,2)],[('Повторить выдачу','retry')],HOME))
async def show_review(n,page):
    try:await review(n,page)
    except (Problem,TelegramAPIError):await notify(ADMIN,'Не удалось показать заявку. Обновите очередь.')

async def review(n,page=0):
    a=one("SELECT * FROM tasks WHERE id=? AND status='review'",(n,))
    if not a:raise Problem('Заявка уже обработана.')
    total=one('SELECT count(*) FROM proof WHERE task=?',(n,))[0]
    await send(ADMIN,f"<b>#{n}  ·  {PLAN[a['t']]}</b>  /  нужно {GOAL[a['t']]}\n@{h(a['name'])}  ·  ID сайта {a['uid']}\nМатериалов {total}")
    for p in q('SELECT * FROM proof WHERE task=? ORDER BY id LIMIT 5 OFFSET ?',(n,page*5)).fetchall():
        await send(ADMIN,h(p['txt']) or 'Скриншот',None,p['pic'])
        await asyncio.sleep(.8)
    nav=([('←',f'view:{n}:{page-1}')] if page else [])+([('Ещё →',f'view:{n}:{page+1}')] if (page+1)*5<total else [])
    await send(ADMIN,f'Заявка #{n} · страница {page+1}',kb(nav,[('✓ Одобрить',f'ok:{n}'),('Доработка',f'fix:{n}')],[('Отклонить',f'no:{n}'),('Очередь','queue')]))
async def deliver(r):
    ref,tid,uid,t,_,charge=r
    try:
        chat=await bot.get_chat(tid)
        result=await api(tid,name(chat),'grant',uid=uid,tier=t,ref=ref)
    except (Problem,TelegramAPIError) as err:
        if q("UPDATE delivery SET status='pending' WHERE ref=? AND status='new'",(ref,)).rowcount:
            await notify(ADMIN,f'Выдача отложена · {uid} · {PLAN[t]}\n{h(str(err))[:250]}\n{h(charge or ref)}')
            await notify(tid,'Заявка сохранена. Доступ пока не выдан. Проверьте прежний @username и действующий тариф. Повторная оплата не нужна. /paysupport')
        return
    if q("UPDATE delivery SET status='done' WHERE ref=? AND status IN ('new','pending')",(ref,)).rowcount:
        await notify(tid,f"🎉 <b>{PLAN[t]} активирован</b>\nДо {date(result['expiry'])} по Калининграду.",kb(SITE,HOME))
        await notify(ADMIN,f'✓ Выдан {PLAN[t]} · ID {uid}'+(' · Stars\n<code>'+h(charge)+'</code>' if charge else ' · задание'))
async def retry():
    for row in q("SELECT * FROM delivery WHERE status IN ('new','pending')").fetchall():await deliver(row)
async def worker():
    while True:
        try:await retry()
        except Exception:logging.exception('delivery')
        await asyncio.sleep(300)
def enqueue(ref,tid,uid,t,charge=None):
    q("INSERT OR IGNORE INTO delivery VALUES(?,?,?,?,'new',?)",(ref,tid,uid,t,charge))
    return one('SELECT * FROM delivery WHERE ref=?',(ref,))
async def report(uid,n):
    count=one('SELECT count(*) FROM proof WHERE task=?',(n,))[0]
    await send(uid,f'<b>Отчёт #{n}</b>  ·  материалов {count}\nОтправляйте ссылки текстом или фотографии, можно альбомом. Проверьте, что видны все комментарии. Затем нажмите «На проверку».',kb([('На проверку',f'submit:{n}')],[('Удалить черновик',f'drop:{n}')],HOME))
async def handle(u,c):
    uid=u.id
    if c=='home':return await home(uid)
    if c=='help':
        support='@bannermark'
        try:support=(await profile(u))['support']
        except Problem:pass
        return await send(uid,'<b>Помощь с доступом и оплатой</b>\nОтправьте ID Otkli и номер операции в поддержку. Не сообщайте пароли или коды входа.',kb([('Связаться','https://t.me/'+support.lstrip('@'))],HOME))
    if c=='me':
        a=await profile(u)
        return await send(uid,f"<b>{PLAN[a['tier']]}</b> · ID {a['uid']}\n@{h(name(u))}\n"+('До '+date(a['expiry'])+' по Калининграду' if a['tier'] else 'Бесплатно навсегда'),kb(SITE,HOME))
    if c in ('plan1','plan2'):return await plan(uid,int(c[-1]))
    if c=='buy':
        return await send(uid,'<b>Подписка на 7 дней</b>\n\nBasic · до 15 новых заказов в день\nUltra · вся доступная лента за неделю\n\nРазовый платёж. Автопродления нет. Повторная покупка того же тарифа добавляет 7 дней. Количество доступных проектов зависит от площадок. Помощь и возвраты — /paysupport.',kb(*[[(f'{PLAN[t]}   ·   {PRICE[t]} ⭐','pay'+str(t))] for t in (1,2)],HOME))
    if c in ('pay1','pay2'):
        t=int(c[-1]);a=await profile(u,t)
        if not SELL or not a['live']:raise Problem('Продажи пока закрыты. Доступ можно получить за задание.')
        ref=secrets.token_urlsafe(24)
        q('INSERT INTO invoices VALUES(?,?,?,?,?,?)',(ref,uid,a['uid'],t,PRICE[t],int(time.time())))
        return await bot.send_invoice(uid,title='Otkli '+PLAN[t],description='7 дней доступа. '+('До 15 новых заказов в день.' if t==1 else 'Вся лента за неделю.')+' Без автопродления. Помощь и возвраты /paysupport.',payload=ref,currency='XTR',provider_token='',prices=[LabeledPrice(label=PLAN[t],amount=PRICE[t])],start_parameter='buy')
    if c in ('task1','task2'):
        t=int(c[-1]);a=await profile(u,t)
        q("INSERT OR IGNORE INTO tasks(tid,uid,name,t,status) VALUES(?,?,?,?,'draft')",(uid,a['uid'],name(u),t))
        row=one("SELECT * FROM tasks WHERE tid=? AND status IN ('draft','review','retry')",(uid,))
        if row['status']=='review':raise Problem('Отчёт уже на проверке.')
        if row['t']!=t:raise Problem('Сначала завершите отчёт '+PLAN[row['t']]+'.')
        state(uid,'proof');return await report(uid,row['id'])
    if c.startswith(('submit:','drop:')):
        n=int(c.split(':')[1]);row=one("SELECT * FROM tasks WHERE id=? AND tid=? AND status IN ('draft','retry')",(n,uid))
        if not row:raise Problem('Этот отчёт уже закрыт или отправлен.')
        if c.startswith('drop'):
            q('DELETE FROM proof WHERE task=?',(n,));q("UPDATE tasks SET status='cancel' WHERE id=?",(n,));return await home(uid)
        await profile(u,row['t'])
        if not one('SELECT 1 FROM proof WHERE task=?',(n,)):raise Problem('Добавьте материалы.')
        if not q("UPDATE tasks SET status='review' WHERE id=? AND status IN ('draft','retry')",(n,)).rowcount:return
        state(uid);await send(uid,'✓ Отчёт отправлен. Решение придёт сюда.',kb(HOME))
        return await notify(ADMIN,f"Новая заявка #{n} · {PLAN[row['t']]}",kb([('Проверить',f'view:{n}:0')]))
    if uid!=ADMIN:return
    if c.startswith('refund:'):
        row=one("UPDATE delivery SET status='refund_check' WHERE rowid=? AND charge IS NOT NULL AND status IN ('pending','done') RETURNING *",(int(c.split(':')[1]),))
        if not row:raise Problem('Проверьте статус операции.')
        try:await bot.refund_star_payment(user_id=row['tid'],telegram_payment_charge_id=row['charge'])
        except TelegramAPIError:raise Problem('Возврат не подтверждён. Выдача приостановлена до ручной сверки.')
        q("UPDATE delivery SET status='refunded' WHERE ref=?",(row['ref'],))
        return await send(ADMIN,'Звёзды возвращены. Проверьте остаток подписки на сайте для ID '+row['uid'])
    if c=='admin':state(uid);return await admin()
    if c=='retry':await retry();return await admin()
    if c.startswith(('text','photo','del')):
        t=int(c[-1])
        if c.startswith('del'):q("UPDATE content SET pic='' WHERE t=?",(t,));return await plan(uid,t)
        state(uid,c);return await send(uid,'Пришлите '+('фотографию' if c.startswith('photo') else 'текст до 650 символов')+' для '+PLAN[t]+'.',kb([('Отмена','admin')]))
    if c=='queue':
        rows=q("SELECT * FROM tasks WHERE status='review' ORDER BY id LIMIT 15").fetchall()
        return await send(uid,'Ожидают решения' if rows else 'Очередь пуста',kb(*[[(f"#{a['id']}  {PLAN[a['t']]} · @{a['name']}",f"view:{a['id']}:0")] for a in rows],[('Назад','admin')]))
    if c.startswith('view:'):
        asyncio.create_task(show_review(*map(int,c.split(':')[1:])))
        return
    if c.startswith(('ok:','fix:','no:')):
        n=int(c.split(':')[1]);a=one("SELECT * FROM tasks WHERE id=? AND status='review'",(n,))
        if not a:raise Problem('Уже обработано.')
        if c.startswith('fix:'):
            state(uid,c);return await send(uid,'Что исправить? Пришлите причину одним сообщением.',kb([('Отмена','admin')]))
        if c.startswith('no:'):
            q("UPDATE tasks SET status='rejected' WHERE id=?",(n,));await notify(a['tid'],f'Отчёт #{n} отклонён. Уточнить причину можно в поддержке.',kb(HOME))
        else:
            q('BEGIN IMMEDIATE')
            try:
                row=enqueue('task:'+secrets.token_hex(16),a['tid'],a['uid'],a['t'])
                q("UPDATE tasks SET status='approved' WHERE id=?",(n,));q('COMMIT')
            except Exception:q('ROLLBACK');raise
            await deliver(row)
        return await handle(u,'queue')

router=Router()
router.message.filter(F.chat.type=='private')
@router.callback_query()
async def click(cb):
    if not cb.message or cb.message.chat.type!='private':return
    await cb.answer()
    try:await handle(cb.from_user,cb.data or '')
    except Problem as e:await send(cb.from_user.id,h(str(e)),kb(SITE,HOME))
def invoice(e,uid):
    row=one('SELECT * FROM invoices WHERE ref=?',(e.invoice_payload,))
    if row and row['tid']==uid and e.currency=='XTR' and e.total_amount==row['amount']:return row
@router.pre_checkout_query()
async def check_invoice(e):
    r=invoice(e,e.from_user.id)
    try:
        if not SELL or not r or time.time()-r['created']>900 or PRICE[r['t']]!=r['amount'] or one('SELECT 1 FROM delivery WHERE ref=?',('stars:'+e.invoice_payload,)):raise Problem('Откройте новый счёт через /buy.')
        a=await profile(e.from_user,r['t'])
        if not a['live'] or a['uid']!=r['uid']:raise Problem('Проверьте доступ на сайте.')
    except Problem as exc:return await e.answer(ok=False,error_message=str(exc))
    await e.answer(ok=True)
@router.message(F.successful_payment)
async def paid(m):
    p=m.successful_payment;r=invoice(p,m.from_user.id);charge=p.telegram_payment_charge_id
    if not r:
        await notify(ADMIN,'Нужна сверка платежа '+h(charge))
        return await notify(m.chat.id,'Нужна сверка. Не платите повторно. /paysupport')
    row=enqueue('stars:'+p.invoice_payload,r['tid'],r['uid'],r['t'],charge)
    if not row or row['charge']!=charge:
        await notify(ADMIN,'Дополнительный платёж · проверьте возврат '+h(charge))
        return await notify(m.chat.id,'Дополнительный платёж передан на сверку. /paysupport')
    if row['status'] in ('new','pending'):await deliver(row)
@router.message(F.refunded_payment)
async def refunded(m):
    charge=m.refunded_payment.telegram_payment_charge_id
    row=one("UPDATE delivery SET status='refunded' WHERE charge=? RETURNING uid",(charge,))
    if row:await notify(ADMIN,'Возврат Stars · проверьте срок на сайте для ID '+row[0])

@router.message()
async def message(m):
    u=m.from_user;uid=u.id
    q('INSERT OR IGNORE INTO audience VALUES(?)',(uid,))
    txt=(m.text or m.caption or '').strip()
    cmd,_,arg=txt.partition(' ');cmd=cmd.split('@')[0]
    try:
        if cmd=='/refund' and uid==ADMIN:
            row=one("SELECT rowid,uid,t FROM delivery WHERE charge=? AND status IN ('pending','done')",(arg.strip(),))
            if not row:raise Problem('Укажите /refund и ID оплаченной операции Telegram.')
            return await send(uid,f"Вернуть Stars за {PLAN[row['t']]} для ID {row['uid']}? Срок на сайте корректируется вручную.",kb([('Подтвердить возврат','refund:'+str(row['rowid']))],HOME))
        if cmd=='/start':
            state(uid)
            if arg.startswith('link_'):
                a=await api(uid,name(u),'link',code=arg[5:])
                await send(uid,'✓ Telegram привязан к Otkli · ID '+a['uid'])
            return await home(uid)
        if cmd in ('/admin','/buy','/paysupport','/help','/terms','/me','/cancel'):
            return await handle(u,{'/admin':'admin','/buy':'buy','/me':'me','/terms':'buy','/cancel':'home'}.get(cmd,'help'))
        mode=one('SELECT mode FROM state WHERE id=?',(uid,))
        mode=mode[0] if mode else ''
        pic=m.photo[-1] if m.photo else None
        if uid==ADMIN and mode.startswith(('text','photo')):
            t=int(mode[-1])
            if mode.startswith('text'):
                if not 1<=len(txt)<=650:raise Problem('Пришлите от 1 до 650 символов.')
                q('UPDATE content SET txt=? WHERE t=?',(txt,t))
            else:
                if not pic:raise Problem('Пришлите фото как изображение.')
                q('UPDATE content SET pic=? WHERE t=?',(pic.file_id,t))
            state(uid);await plan(uid,t);return await admin()
        if uid==ADMIN and mode.startswith('fix:'):
            if not txt or len(txt)>850:raise Problem('Нужен комментарий до 850 символов.')
            n=int(mode.split(':')[1]);row=one("UPDATE tasks SET status='retry' WHERE id=? AND status='review' RETURNING tid,t",(n,))
            state(uid)
            if row:
                state(row[0],'proof')
                await notify(row[0],f'Отчёт #{n} · нужна доработка\n\n'+h(txt),kb([('Дополнить','task'+str(row[1]))]))
            return await admin()
        if mode=='proof':
            row=one("SELECT id FROM tasks WHERE tid=? AND status IN ('draft','retry')",(uid,))
            if not row:return await home(uid)
            n=row[0]
            if not pic and 'https://' not in txt:raise Problem('Пришлите скриншот или ссылку с https://')
            if len(txt)>930:raise Problem('Разделите текст на части до 930 символов.')
            if one('SELECT count(*) FROM proof WHERE task=?',(n,))[0]>=80:raise Problem('Лимит 80 материалов. Обратитесь в поддержку.')
            unique=pic.file_unique_id if pic else txt
            if not q('INSERT OR IGNORE INTO proof(task,txt,pic,uniqueid) VALUES(?,?,?,?)',(n,txt,pic.file_id if pic else None,str(n)+':'+unique)).rowcount:raise Problem('Этот материал уже есть в отчёте.')
            if not m.media_group_id:return await report(uid,n)
            if not one('SELECT 1 FROM state WHERE id=? AND mode=?',(-uid,'album:'+m.media_group_id)):
                q('INSERT OR REPLACE INTO state VALUES(?,?)',(-uid,'album:'+m.media_group_id))
                return await send(uid,'Альбом принимается. Дождитесь загрузки всех фото, затем отправьте отчёт.',kb([('На проверку',f'submit:{n}')],HOME))
            return
        await home(uid)
    except Problem as e:await send(uid,h(str(e)),kb(SITE,HOME))
async def run():
    global bot,http
    if len(KEY)<40 or not URL.startswith('https://'):raise SystemExit('Проверьте SITE_URL и OTKLI_BOT_KEY')
    bot=Bot(os.environ['BOT_TOKEN'],default=DefaultBotProperties(parse_mode='HTML'))
    dp=Dispatcher();dp.include_router(router)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as http:
        await bot.set_my_commands([BotCommand(command=c,description=d) for c,d in [('start','Открыть меню'),('me','Моя подписка'),('buy','Купить за Stars'),('paysupport','Помощь с платежом'),('cancel','Вернуться в меню')]])
        await bot.set_my_short_description(short_description='Otkli · Заказы для фрилансеров, доступ Basic и Ultra, задания и подписки.')
        await bot.delete_webhook(drop_pending_updates=False)
        task=asyncio.create_task(worker())
        try:await dp.start_polling(bot,handle_as_tasks=False)
        finally:task.cancel()
if __name__=='__main__':asyncio.run(run())
