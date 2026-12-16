"""Registration grants, source-aware credit accounting and operations APIs."""
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import re
import secrets
import threading
import time
from datetime import datetime

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

BONUS = 1000
DAY = 86400
DEVICE_COOKIE = 'lichtv_trial_device'
GRANT_ROLES = ('admin', 'operations_admin')
READ_ROLES = (*GRANT_ROLES, 'support')
NAMES = {'signup': '注册赠送', 'internal': '内部赠送', 'paid': '充值积分'}

SCHEMA = """
CREATE TABLE IF NOT EXISTS credit_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS credit_lots(
  reference TEXT PRIMARY KEY,user_id TEXT NOT NULL,source TEXT NOT NULL,
  remaining INTEGER NOT NULL CHECK(remaining>=0),expires_at REAL,expired INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS credit_lots_user ON credit_lots(user_id,expired,expires_at);
CREATE INDEX IF NOT EXISTS credit_lots_expiry ON credit_lots(expired,expires_at);
CREATE TABLE IF NOT EXISTS credit_spends(
  job_ref TEXT NOT NULL,lot_ref TEXT NOT NULL,amount INTEGER NOT NULL,PRIMARY KEY(job_ref,lot_ref));
CREATE TABLE IF NOT EXISTS credit_internal(name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS credit_signup(
  user_id TEXT PRIMARY KEY,device TEXT,network TEXT,eligible INTEGER NOT NULL,created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS credit_signup_device ON credit_signup(device);
CREATE INDEX IF NOT EXISTS credit_signup_network ON credit_signup(network,created_at);
CREATE TABLE IF NOT EXISTS credit_notifications(
  user_id TEXT NOT NULL,lot_ref TEXT NOT NULL,hours INTEGER NOT NULL,credits INTEGER NOT NULL,
  created_at REAL NOT NULL,read_at REAL,PRIMARY KEY(lot_ref,hours));
CREATE TABLE IF NOT EXISTS credit_audit(
  id INTEGER PRIMARY KEY,actor TEXT NOT NULL,user_id TEXT,kind TEXT NOT NULL,
  delta INTEGER NOT NULL,reason TEXT NOT NULL,ip TEXT NOT NULL,created_at REAL NOT NULL,alert INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS credit_operations(
  reference TEXT PRIMARY KEY,fingerprint TEXT NOT NULL);
"""


class Wallet:
    def __init__(self, accounts):
        self.accounts = accounts
        with accounts.transaction() as db:
            # executescript commits its transaction. The settings insert is independently atomic.
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO credit_settings VALUES('device_secret',?)", (secrets.token_hex(32),))
            self.secret = bytes.fromhex(db.execute("SELECT value FROM credit_settings WHERE key='device_secret'").fetchone()[0])

    def sign(self, value):
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def device(self, cookie):
        token, _, signature = (cookie or '').partition('.')
        if re.fullmatch('[0-9a-f]{32}', token) and re.fullmatch('[0-9a-f]{64}', signature) and hmac.compare_digest(self.sign(token), signature):
            return token
        return secrets.token_hex(16)

    def config(self):
        path = self.accounts.root / 'credit-policy.json'
        raw = json.loads(path.read_text()) if path.exists() else {}
        return {k: max(1, int(raw.get(k, v))) for k, v in {
            'signup_network_hour': 3, 'large_grant': 100_000, 'daily_grant': 250_000,
        }.items()}

    def register(self, db, user_id, normalized, device, ip, now):
        try:
            address = ipaddress.ip_address(ip or "")
            network = self.sign(str(ipaddress.ip_network((address, 24 if address.version == 4 else 64), strict=False)))
        except ValueError:
            network = None
        device = self.sign(device) if device else None
        internal = db.execute('SELECT 1 FROM credit_internal WHERE name=?', (normalized,)).fetchone()
        duplicate = device and db.execute('SELECT 1 FROM credit_signup WHERE device=? AND eligible=1', (device,)).fetchone()
        burst = network and db.execute('SELECT count(*) FROM credit_signup WHERE network=? AND created_at>?',
                                       (network, now-3600)).fetchone()[0] >= self.config()['signup_network_hour']
        eligible = not (internal or duplicate or burst)
        db.execute('INSERT INTO credit_signup VALUES(?,?,?,?,?)', (user_id, device, network, eligible, now))
        if eligible:
            self.grant(db, user_id, BONUS, 'signup', 'signup-v171:'+user_id, '注册赠送 · 5 天有效', now+5*DAY)

    def grant(self, db, user_id, amount, source, reference, reason, expires=None, actor=None):
        kind = {'signup': 'signup_bonus', 'internal': 'internal_grant', 'paid': 'topup'}[source]
        if self.accounts.record_change(db, user_id, amount, kind, reference, reason, actor):
            db.execute('INSERT INTO credit_lots(reference,user_id,source,remaining,expires_at) VALUES(?,?,?,?,?)',
                       (reference,user_id,source,amount,expires))

    def expire(self, db, user_id, now):
        rows = db.execute('SELECT * FROM credit_lots WHERE user_id=? AND expired=0 AND expires_at<=?',
                          (user_id,now)).fetchall()
        for lot in rows:
            if lot['remaining']:
                self.accounts.record_change(db,user_id,-lot['remaining'],'grant_expired',
                                            'expire:'+lot['reference'],'赠送额度到期')
            db.execute('UPDATE credit_lots SET expired=1,remaining=0 WHERE reference=?',(lot['reference'],))

    def change(self, db, user_id, delta, kind, reference, reason, actor):
        if db.execute('SELECT 1 FROM ledger WHERE reference=?',(reference,)).fetchone():
            return False
        now = time.time()
        self.expire(db,user_id,now)
        if kind == 'topup':
            self.grant(db,user_id,delta,'paid',reference,reason,actor=actor)
            return True
        if delta < 0:
            remaining = -delta
            lots = db.execute("""SELECT * FROM credit_lots WHERE user_id=? AND expired=0 AND remaining>0
                              ORDER BY source='paid',expires_at IS NULL,expires_at,reference""",(user_id,))
            for lot in lots:
                amount = min(remaining,lot['remaining'])
                db.execute('UPDATE credit_lots SET remaining=remaining-? WHERE reference=?',(amount,lot['reference']))
                if kind=='generation':
                    db.execute('INSERT INTO credit_spends VALUES(?,?,?)',(reference,lot['reference'],amount))
                remaining -= amount
                if not remaining:
                    break
        if kind=='refund' and delta>0:
            for lot in db.execute("""SELECT l.*,s.amount FROM credit_spends s JOIN credit_lots l ON l.reference=s.lot_ref
                                     WHERE s.job_ref=?""",('job:'+reference.removeprefix('refund:'),)).fetchall():
                if lot['expired']:
                    delta -= lot['amount']
                else:
                    db.execute('UPDATE credit_lots SET remaining=remaining+? WHERE reference=?',
                               (lot['amount'],lot['reference']))
            if not delta:
                reason = '任务已退款，原赠送批次已到期'
        try:
            return self.accounts.record_change(db,user_id,delta,kind,reference,reason,actor)
        except HTTPException as exc:
            if exc.status_code==402 and db.execute("SELECT 1 FROM credit_lots WHERE user_id=? AND source='signup' AND expired=1",
                                                  (user_id,)).fetchone():
                raise HTTPException(402,'赠送额度已到期，可充值继续') from None
            raise

    def reconcile(self, user_id):
        now=time.time()
        if self.accounts.rows('SELECT 1 FROM credit_lots WHERE user_id=? AND expired=0 AND expires_at<=? LIMIT 1',
                              (user_id,now)):
            with self.accounts.transaction() as db:
                self.expire(db,user_id,now)

    def sweep(self):
        now=time.time()
        with self.accounts.transaction() as db:
            for row in db.execute('SELECT DISTINCT user_id FROM credit_lots WHERE expired=0 AND expires_at<=? LIMIT 500',(now,)).fetchall():
                self.expire(db,row['user_id'],now)
            for hours in (24,2):
                db.execute("""INSERT OR IGNORE INTO credit_notifications(user_id,lot_ref,hours,credits,created_at)
                              SELECT user_id,reference,?,remaining,? FROM credit_lots
                              WHERE expired=0 AND expires_at>? AND expires_at<=? AND remaining>0""",
                           (hours,now,now,now+hours*3600))

    def view(self,user_id,total):
        lots=self.accounts.rows("""SELECT source,sum(remaining) AS credits,min(expires_at) AS next_expiry,
                                    sum(CASE WHEN expires_at IS NULL THEN remaining ELSE 0 END) AS permanent
                                    FROM credit_lots WHERE user_id=? AND remaining>0 AND expired=0 GROUP BY source""",(user_id,))
        for lot in lots:
            lot['label']=NAMES[lot['source']]
        return {'lots':lots,'historical':max(0,total-sum(lot['credits'] for lot in lots)),
                'notifications':self.accounts.rows("""SELECT n.hours,l.source,n.credits,n.created_at,l.expires_at,n.read_at
                    FROM credit_notifications n JOIN credit_lots l ON l.reference=n.lot_ref WHERE n.user_id=?
                    ORDER BY n.created_at DESC,n.hours LIMIT 50""",(user_id,))}

    def adjust(self, db, target, delta, expiry, reason, actor, ip, reference):
        self.expire(db,target,time.time())
        if delta>0:
            self.grant(db,target,delta,'internal',reference,reason,expiry,actor)
        else:
            left=-delta
            for lot in db.execute("""SELECT reference,remaining FROM credit_lots WHERE user_id=? AND source='internal'
                                      AND expired=0 AND remaining>0 ORDER BY expires_at IS NULL,expires_at""",(target,)).fetchall():
                take=min(left,lot['remaining'])
                db.execute('UPDATE credit_lots SET remaining=remaining-? WHERE reference=?',(take,lot['reference']))
                left-=take
                if not left:
                    break
            if left:
                raise HTTPException(422,'可回收的内部赠送积分不足')
            self.accounts.record_change(db,target,delta,'internal_reclaim',reference,reason,actor)
        stamp=time.time()
        config=self.config()
        daily=db.execute("""SELECT coalesce(sum(delta),0) FROM credit_audit WHERE user_id=? AND delta>0 AND created_at>=?""",
                         (target,stamp-stamp%DAY)).fetchone()[0]
        alert=delta>0 and (delta>=config['large_grant'] or daily+delta>=config['daily_grant'])
        db.execute('INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
                   (actor,target,'grant' if delta>0 else 'reclaim',delta,reason,ip,stamp,int(alert)))

    def set_balance(self, db, target, target_credits, expiry, reason, actor, ip, reference):
        self.expire(db, target, time.time())
        current = db.execute('SELECT credits FROM users WHERE id=?', (target,)).fetchone()['credits']
        delta = target_credits - current
        if delta == 0:
            return {'delta': 0, 'balance': current}
        if delta > 0:
            self.grant(db, target, delta, 'internal', reference, reason, expiry, actor)
        else:
            left = -delta
            for lot in db.execute(
                """SELECT reference,remaining FROM credit_lots
                   WHERE user_id=? AND expired=0 AND remaining>0
                   ORDER BY source='paid',expires_at IS NULL,expires_at,reference""",
                (target,),
            ).fetchall():
                take = min(left, lot['remaining'])
                db.execute('UPDATE credit_lots SET remaining=remaining-? WHERE reference=?', (take, lot['reference']))
                left -= take
                if not left:
                    break
            self.accounts.record_change(db, target, delta, 'admin_adjustment', reference, reason, actor)
        stamp = time.time()
        config = self.config()
        daily = db.execute(
            """SELECT coalesce(sum(delta),0) FROM credit_audit WHERE user_id=? AND delta>0 AND created_at>=?""",
            (target, stamp - stamp % DAY),
        ).fetchone()[0]
        alert = delta > 0 and (delta >= config['large_grant'] or daily + delta >= config['daily_grant'])
        db.execute(
            'INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert) VALUES(?,?,?,?,?,?,?,?)',
            (actor, target, 'set_credits', delta, reason, ip, stamp, int(alert)),
        )
        return {'delta': delta, 'balance': target_credits}


class CreditBatch(BaseModel):
    csv_text: str = Field(max_length=100_000)
    confirmation: str = Field(default='',max_length=64)
    idempotency_key: str = Field(default='',max_length=128)


class InternalList(BaseModel):
    accounts: list[str] = Field(min_length=1,max_length=200)


class StaffRole(BaseModel):
    role: str


def expiration(value):
    if not value:
        return None
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        if stamp.tzinfo is not None and stamp.timestamp()>time.time():
            return stamp.timestamp()
    except (ValueError,OverflowError,OSError):
        pass
    raise HTTPException(422,'有效期须为未来的 ISO 8601 时间，包含时区')


def request_ip(request):
    return request.headers.get('x-real-ip') or (request.client.host if request.client else '')


def ledger_rows(accounts, owner=None, account=None, actor=None, after=None, before=None, kind=None, limit=100,
                cursor=None):
    where=[]
    values=[]
    for condition,value in [('l.user_id=?',owner),('(u.id=? OR u.normalized=lower(?))',account),
                            ('(l.actor=? OR op.normalized=lower(?))',actor),('l.created_at>=?',after),
                            ('l.created_at<=?',before),('l.kind=?',kind),('l.id<?',cursor)]:
        if value is not None and value!='':
            where.append(condition)
            values.extend([value]*condition.count('?'))
    statement=('SELECT l.*,u.username,op.username AS operator FROM ledger l JOIN users u ON u.id=l.user_id '
               'LEFT JOIN users op ON op.id=l.actor')
    if where:
        statement+=' WHERE '+' AND '.join(where)
    statement+=' ORDER BY l.id DESC'
    if limit:
        statement+=' LIMIT ?'
        values.append(limit)
    return accounts.rows(statement,values)


def csv_response(rows):
    output=io.StringIO()
    columns=('id','user_id','username','operator','kind','delta','balance','reason','created_at')
    writer=csv.writer(output)
    writer.writerow(columns)
    for row in rows:
        fields=[]
        for column in columns:
            value=row[column]
            if isinstance(value,str) and (value.lstrip().startswith(('=','+','-','@')) or value.startswith(('\t','\r','\n'))):
                value="'"+value
            fields.append(value)
        writer.writerow(fields)
    return Response('\ufeff'+output.getvalue(),media_type='text/csv',
                    headers={'Content-Disposition':'attachment; filename="lichtv-credit-ledger.csv"'})


def install(app, accounts, user, admin, runtime, start_worker):
    wallet=accounts.wallet

    def require(request, roles):
        actor=user(request)
        if actor['role'] not in roles:
            raise HTTPException(403,'没有积分管理权限')
        return actor

    @app.get('/accounts/admin/credits/ledger')
    def list_ledger(request: Request, account: str|None=None, actor: str|None=None, kind: str|None=None,
                    after: float|None=None,before: float|None=None,cursor: int|None=None,export: bool=False):
        require(request,READ_ROLES)
        rows=ledger_rows(accounts,account=account,actor=actor,kind=kind,after=after,before=before,cursor=cursor,
                         limit=None if export else 101)
        if export:
            return csv_response(rows)
        return {'items':rows[:100],'next_cursor':rows[99]['id'] if len(rows)>100 else None}

    @app.get('/accounts/admin/credits/audit')
    def audit(request: Request, before: int|None=None):
        admin(request)
        rows=accounts.rows('SELECT a.*,u.username,op.username AS operator FROM credit_audit a '
                           'LEFT JOIN users u ON u.id=a.user_id LEFT JOIN users op ON op.id=a.actor '
                           'WHERE (? IS NULL OR a.id<?) ORDER BY a.id DESC LIMIT 101',(before,before))
        return {'items':rows[:100],'next_cursor':rows[99]['id'] if len(rows)>100 else None}

    @app.get('/accounts/admin/credits/report')
    def report(request: Request):
        require(request,GRANT_ROLES)
        funnel=accounts.rows("""SELECT count(*) AS registrations,
          count(CASE WHEN EXISTS(SELECT 1 FROM orders o WHERE o.user_id=u.id AND o.status='paid') THEN 1 END) AS paid_users
          FROM users u WHERE u.signup_seq IS NOT NULL
          AND NOT EXISTS(SELECT 1 FROM credit_internal i WHERE i.name=u.normalized)""")[0]
        grants=accounts.rows("""SELECT coalesce(sum(CASE WHEN delta>0 THEN delta ELSE 0 END),0) AS issued,
          -coalesce(sum(CASE WHEN delta<0 THEN delta ELSE 0 END),0) AS reclaimed FROM credit_audit""")[0]
        spent=accounts.rows("""SELECT coalesce(sum(s.amount),0) AS consumed FROM credit_spends s
          JOIN credit_lots l ON l.reference=s.lot_ref
          JOIN jobs j ON 'job:'||j.id=s.job_ref WHERE l.source='internal' AND j.status='done'""")[0]
        return {'funnel':funnel,'internal':grants|spent|{'estimated_cents':round(spent['consumed']*9.3)}}

    @app.post('/accounts/admin/credits/internal')
    def internal(body: InternalList,request: Request):
        actor=require(request,GRANT_ROLES)
        with accounts.transaction() as db:
            for item in body.accounts:
                name=item.strip().casefold()
                if not re.fullmatch(r'[\w\-]{3,32}',name):
                    raise HTTPException(422,'账号名单格式无效')
                target=db.execute('SELECT id,normalized FROM users WHERE id=? OR normalized=?',(name,name)).fetchone()
                db.execute('INSERT OR IGNORE INTO credit_internal VALUES(?)',(target['normalized'] if target else name,))
                db.execute("""INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert)
                              VALUES(?,?,'internal',0,?,?,?,0)""",
                           (actor['id'],target['id'] if target else None,
                            '标记内部账号 '+name,request_ip(request),time.time()))
        return {'ok':True}

    @app.post('/accounts/admin/credits/staff/{user_id}')
    def staff(user_id: str,body: StaffRole,request: Request):
        actor=admin(request)
        if body.role not in ('member','operations_admin','support'):
            raise HTTPException(422,'无效的员工权限')
        with accounts.transaction() as db:
            target=db.execute("""UPDATE users SET role=? WHERE id=? AND role IN ('member','operations_admin','support')
                                 RETURNING normalized""",(body.role,user_id)).fetchone()
            if not target:
                raise HTTPException(404,'找不到可设置权限的账号')
            if body.role!='member':
                db.execute('INSERT OR IGNORE INTO credit_internal VALUES(?)',(target['normalized'],))
            db.execute("""INSERT INTO credit_audit(actor,user_id,kind,delta,reason,ip,created_at,alert)
                          VALUES(?,?,'staff',0,?,?,?,0)""",
                       (actor['id'],user_id,body.role,request_ip(request),time.time()))
        return {'ok':True}

    @app.post('/accounts/admin/credits/batch')
    def batch(body: CreditBatch,request: Request):
        actor=require(request,GRANT_ROLES)
        raw=body.csv_text.lstrip('\ufeff')
        fingerprint=wallet.sign(actor['id']+'\n'+raw)
        reference='batch:'+actor['id']+':'+body.idempotency_key
        lines=list(csv.reader(io.StringIO(raw)))
        if lines and lines[0] in (['账号','额度','有效期','理由'],['account','credits','expires_at','reason']):
            lines.pop(0)
        if not 1<=len(lines)<=200:
            raise HTTPException(422,'每次导入 1–200 条')
        if body.confirmation and (not hmac.compare_digest(fingerprint,body.confirmation) or len(body.idempotency_key)<8):
            raise HTTPException(422,'请重新预校验后确认')
        with accounts.transaction() as db:
            if body.confirmation:
                previous=db.execute('SELECT fingerprint FROM credit_operations WHERE reference=?',(reference,)).fetchone()
                if previous:
                    if previous[0]!=fingerprint:
                        raise HTTPException(409,'重复提交标识对应不同批次')
                    return {'ok':True,'count':len(lines)}
            changes=[]
            for number,line in enumerate(lines,1):
                try:
                    name,amount,date,reason=map(str.strip,line)
                    delta=int(amount)
                    reason=reason.strip()
                    target=db.execute('SELECT id FROM users WHERE id=? OR normalized=?',(name,name.casefold())).fetchone()
                    if not target or not 1<=delta<=1_000_000 or not 4<=len(reason)<=200:
                        raise ValueError()
                    expiry=expiration(date)
                except (ValueError,HTTPException):
                    raise HTTPException(422,f'第 {number} 条账号、额度、有效期或理由无效') from None
                changes.append((target['id'],delta,expiry,reason))
            if not body.confirmation:
                total=sum(row[1] for row in changes)
                return {'count':len(changes),'credits':total,'estimated_cents':round(total*9.3),
                        'confirmation':fingerprint}
            db.execute('INSERT INTO credit_operations VALUES(?,?)',(reference,fingerprint))
            for idx,(target,delta,expiry,reason) in enumerate(changes):
                wallet.adjust(db,target,delta,expiry,reason,actor['id'],request_ip(request),f'{reference}:{idx}')
        return {'ok':True,'count':len(changes)}

    if start_worker:
        def monitor():
            import logging
            while not runtime.stop.is_set():
                try:
                    wallet.sweep()
                except Exception:
                    logging.getLogger(__name__).exception('积分到期与提醒任务失败')
                runtime.stop.wait(60)

        @app.on_event('startup')
        def start_wallet_monitor():
            threading.Thread(target=monitor,name='lichtv-credit-expiry',daemon=True).start()
