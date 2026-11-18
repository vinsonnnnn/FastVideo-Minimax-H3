"""Software settings role, distinct from financial account administration."""
import json
import time
import urllib.parse

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field


class SoftwareInput(BaseModel):
    registration_open:bool=True
    generation_paused:bool=False
    enabled_workflows:list[str]|None=None
    text_base_url:str=Field(default='',max_length=500)
    text_model:str=Field(default='',max_length=300)
    text_api_key:str=Field(default='',max_length=2000)
    clear_text_key:bool=False


class Operations:
    def __init__(self,accounts):
        self.accounts=accounts
        with accounts.connect() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS software_settings(id INTEGER PRIMARY KEY,payload TEXT NOT NULL);CREATE TABLE IF NOT EXISTS software_audit(id INTEGER PRIMARY KEY,user_id TEXT NOT NULL,action TEXT NOT NULL,created_at REAL NOT NULL);')

    def config(self):
        rows=self.accounts.rows('SELECT payload FROM software_settings WHERE id=1')
        return json.loads(rows[0]['payload']) if rows else {}

    def model(self):
        data=self.config()
        if data.get('text_base_url') and data.get('text_model'):
            return {'id':'platform-text','name':'平台文本模型','kind':'text','base_url':data['text_base_url'],'api_key':data.get('text_api_key',''),'models':[data['text_model']],'shared':True}

    def authorize(self,user):
        if user['role'] not in ('admin','software_admin'):raise HTTPException(403,'需要软件管理权限')

    def allow_generation(self,workflow):
        data=self.config()
        if data.get('generation_paused'):raise HTTPException(503,'管理员已暂停新生成任务，已有任务继续执行')
        if data.get('enabled_workflows') is not None and workflow not in data['enabled_workflows']:raise HTTPException(403,'此工作流已被管理员停用')

    def save(self,user,body,catalog):
        self.authorize(user)
        if body.enabled_workflows is not None and set(body.enabled_workflows)-{w['id'] for w in catalog}:raise HTTPException(422,'包含未注册工作流')
        if body.text_base_url:
            url=urllib.parse.urlsplit(body.text_base_url)
            if url.scheme!='https' or not url.hostname or url.username or url.query or url.fragment:raise HTTPException(422,'平台文本API须为不含账号与查询参数的HTTPS基础地址')
        value=body.model_dump();old=self.config()
        value['text_api_key']='' if body.clear_text_key else body.text_api_key or old.get('text_api_key','')
        value.pop('clear_text_key')
        with self.accounts.transaction() as db:
            db.execute('INSERT OR REPLACE INTO software_settings VALUES(1,?)',(json.dumps(value),))
            db.execute('INSERT INTO software_audit(user_id,action,created_at) VALUES(?,?,?)',(user['id'],'更新软件设置（密钥不记入审计）',time.time()))


def create_software_admin(accounts,username,password):
    user=accounts.register(username,password,admin=True)
    with accounts.transaction() as db:db.execute("UPDATE users SET role='software_admin' WHERE id=?",(user['id'],))
    return accounts.public(accounts.rows('SELECT * FROM users WHERE id=?',(user['id'],))[0])


def install(app,accounts,runtime,user):
    ops=Operations(accounts);app.state.operations=runtime.operations=ops
    @app.get('/software/admin')
    def status(request:Request):
        account=user(request);ops.authorize(account);settings=ops.config();settings.pop('text_api_key',None)
        return {'settings':settings,'text_key_configured':bool(ops.config().get('text_api_key')),'workflows':[{'id':w['id'],'category':w['category']} for w in runtime.catalog],
                'permissions':['软件设置','平台文本模型','工作流开关','GPU节点管理'],'audit':accounts.rows('SELECT a.action,a.created_at,u.username FROM software_audit a JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 30')}
    @app.put('/software/admin')
    def save(body:SoftwareInput,request:Request):
        ops.save(user(request),body,runtime.catalog);return {'success':True}
    return ops
