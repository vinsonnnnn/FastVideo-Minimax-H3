"""Local operator commands for the partner video API."""
import argparse
import json
import os
import secrets
import time
from contextlib import closing
from pathlib import Path

from studio_accounts import Accounts, password_hash
from studio_partner_config import Settings, callback_origin, load_settings
from studio_partner_runner import signing_key
from studio_partner_store import SCHEMA, audit, digest, encoded, finish, token


def initialize(root, args):
    settings=json.loads(Path(__file__).with_name('partner-video.example.json').read_text())
    settings.update(environment=args.environment,public_base_url=args.base_url,signing_secret=secrets.token_hex(32),
                    content_blocklist=args.block_term)
    config=Settings.model_validate(settings)
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd=os.open(root/'partner-video.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as file:
        file.write(config.model_dump_json(indent=2)+'\n')


def provision(accounts, args, settings):
    now=time.time()
    if args.command=='create-tenant':
        owner=secrets.token_hex(16)
        tenant=token('tenant')
        name='partner-'+owner[:16]
        with accounts.transaction() as db:
            db.execute('INSERT INTO users(id,username,normalized,password,role,created_at) VALUES(?,?,?,?,?,?)',
                       (owner,name,name,password_hash(secrets.token_urlsafe(40)),'member',now))
            db.execute('INSERT INTO partner_tenants(id,owner_id,name,quota_monthly,created_at) VALUES(?,?,?,?,?)',
                       (tenant,owner,args.name,args.quota,now))
            audit(db,tenant,'create_tenant')
        return {'tenant_id':tenant}
    if args.command=='set-price':
        profile=settings.workflows.get(args.workflow)
        if not profile or args.duration not in profile.durations or args.resolution not in profile.resolutions:
            raise ValueError('price combination is outside configured capabilities')
        with accounts.transaction() as db:
            db.execute('INSERT INTO partner_prices VALUES(?,?,?,?,?)',
                       (args.workflow,args.duration,args.resolution,args.credits,now))
            audit(db,None,'set_price:'+args.workflow)
        return {'ok':True}
    if args.command=='metrics':
        return metrics(accounts)
    tenant=args.tenant
    with accounts.transaction() as db:
        if not db.execute('SELECT 1 FROM partner_tenants WHERE id=?',(tenant,)).fetchone():
            raise ValueError('unknown tenant')
        if args.command=='cancel-queued':
            if args.workflow not in settings.workflows:
                raise ValueError('unknown workflow code')
            jobs=db.execute("SELECT * FROM partner_jobs WHERE tenant_id=? AND workflow_type=? AND status='queued'",
                            (tenant,args.workflow)).fetchall()
            total=sum(bool(finish(db,job,'cancelled',now)) for job in jobs)
            audit(db,tenant,'cancel_queued:'+args.workflow+':'+str(total))
            return {'cancelled':total}
        if args.command=='issue-key':
            if set(args.workflows)-settings.workflows.keys():
                raise ValueError('unknown workflow code')
            api_key=f'lct_{settings.environment}_'+secrets.token_urlsafe(32)
            identifier=token('key')
            db.execute('INSERT INTO partner_keys VALUES(?,?,?,?,?,?,NULL,?)',
                       (identifier,tenant,api_key[:18],digest(api_key),settings.environment,encoded(args.workflows),now))
            audit(db,tenant,'issue_key:'+identifier)
            return {'id':identifier,'api_key':api_key}
        if args.command=='revoke-key':
            if not db.execute('UPDATE partner_keys SET revoked_at=? WHERE tenant_id=? AND id=? AND revoked_at IS NULL',
                              (now,tenant,args.key_id)).rowcount:
                raise ValueError('unknown or already revoked key')
        elif args.command=='set-quota':
            db.execute('UPDATE partner_tenants SET quota_monthly=? WHERE id=?',(args.quota,tenant))
        elif args.command=='set-status':
            db.execute('UPDATE partner_tenants SET status=? WHERE id=?',(args.status,tenant))
        elif args.command=='add-callback':
            callback_origin(args.url)
            db.execute('INSERT OR IGNORE INTO partner_callbacks VALUES(?,?)',(tenant,args.url))
            audit(db,tenant,'add_callback')
            return {'signing_secret':signing_key(settings,tenant)}
        elif args.command=='remove-callback':
            db.execute('DELETE FROM partner_callbacks WHERE tenant_id=? AND url=?',(tenant,args.url))
        audit(db,tenant,args.command)
    return {'ok':True}


def metrics(accounts):
    lines=[]
    for row in accounts.rows('''SELECT workflow_type,status,count(*) AS total FROM partner_jobs
                                GROUP BY workflow_type,status ORDER BY workflow_type,status'''):
        label='workflow='+json.dumps(row['workflow_type'])+',status='+json.dumps(row['status'])
        lines.append('lichtv_partner_jobs{'+label+'} '+str(row['total']))
    for row in accounts.rows('SELECT status,count(*) AS total FROM partner_deliveries GROUP BY status'):
        lines.append('lichtv_partner_webhooks{status='+json.dumps(row['status'])+'} '+str(row['total']))
    return '\n'.join(lines)


def nonnegative(value):
    number=int(value)
    if number<0:
        raise argparse.ArgumentTypeError('value must not be negative')
    return number


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,required=True)
    actions=parser.add_subparsers(dest='command',required=True)
    init=actions.add_parser('init')
    init.add_argument('--environment',choices=['test','prod'],default='test')
    init.add_argument('--base-url',required=True)
    init.add_argument('--block-term',action='append',default=[])
    tenant=actions.add_parser('create-tenant')
    tenant.add_argument('name')
    tenant.add_argument('--quota',type=nonnegative,required=True)
    price=actions.add_parser('set-price')
    price.add_argument('workflow')
    price.add_argument('duration',type=int)
    price.add_argument('resolution')
    price.add_argument('credits',type=nonnegative)
    actions.add_parser('metrics')
    cancel=actions.add_parser('cancel-queued')
    cancel.add_argument('tenant')
    cancel.add_argument('workflow')
    for name in ('issue-key','revoke-key','set-quota','set-status','add-callback','remove-callback'):
        command=actions.add_parser(name)
        command.add_argument('tenant')
        if name=='issue-key':
            command.add_argument('workflows',nargs='*')
        elif name=='revoke-key':
            command.add_argument('key_id')
        elif name=='set-quota':
            command.add_argument('quota',type=nonnegative)
        elif name=='set-status':
            command.add_argument('status',choices=['active','suspended'])
        else:
            command.add_argument('url')
    args=parser.parse_args()
    os.umask(0o077)
    if args.command=='init':
        initialize(args.data_dir,args)
        return
    settings=load_settings(args.data_dir)
    if settings is None:
        parser.error('run init first')
    accounts=Accounts(args.data_dir)
    with closing(accounts.connect()) as db:
        db.executescript(SCHEMA)
    try:
        result=provision(accounts,args,settings)
    except (ValueError,OSError) as error:
        parser.exit(2,str(error)+'\n')
    print(result if isinstance(result,str) else json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()
