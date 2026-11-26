"""Software settings role, distinct from financial account administration."""
import json
import time
import urllib.parse
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field


TEXT_PRESETS = {
    'platform-deepseek': ('DeepSeek', 'https://api.deepseek.com', 'deepseek-flash'),
    'platform-kimi': ('Kimi', 'https://api.moonshot.cn/v1', 'kimi-k3.1-pro'),
}


class TextPresetInput(BaseModel):
    model: str = Field(min_length=1,max_length=150,pattern=r'^[a-zA-Z0-9_.-]+$')
    api_key: str = Field(default='',max_length=2000)
    extra_api_keys: list[str] | None = Field(default=None,max_length=8)
    clear: bool = False


class TextPresetDefault(BaseModel):
    provider_id: Literal['platform-deepseek', 'platform-kimi']


class WorkflowLabel(BaseModel):
    id: str = Field(min_length=1,max_length=200)
    title: str = Field(default='',max_length=120)
    group: str = Field(default='',max_length=40)
    description: str = Field(default='',max_length=600)


class WorkflowImport(BaseModel):
    items: list[WorkflowLabel] = Field(min_length=1,max_length=100)
    enable: bool = False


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

    def preset_config(self):
        row=self.accounts.rows('SELECT payload FROM software_settings WHERE id=2')
        return json.loads(row[0]['payload']) if row else {}

    def presets(self, configured_only=True):
        data=self.preset_config()
        result=[]
        preferred = data.get('default_provider')
        for identifier in sorted(TEXT_PRESETS, key=lambda item: item != preferred):
            name,base_url,default_model = TEXT_PRESETS[identifier]
            value=data.get(identifier,{})
            key=value.get('api_key','')
            if key or not configured_only:
                result.append({'id':identifier,'name':name,'kind':'text','base_url':base_url,'api_key':key,
                               'models':list(dict.fromkeys([value.get('model',default_model),
                                                          *(['deepseek-flash','deepseek-v4-pro'] if identifier=='platform-deepseek' else [])])),
                               'api_keys':value.get('extra_api_keys',[]),'shared':True})
        return result

    def models(self):
        data=self.config()
        custom=[]
        if data.get('text_base_url') and data.get('text_model'):
            custom.append({'id':'platform-text','name':'平台文本模型','kind':'text','base_url':data['text_base_url'],
                           'api_key':data.get('text_api_key',''),'models':[data['text_model']],'shared':True})
        return custom+self.presets()

    def model(self):
        return next(iter(self.models()),None)

    def save_preset(self,user,identifier,body):
        self.authorize(user)
        if identifier not in TEXT_PRESETS:
            raise HTTPException(404,'文本模型预设不存在')
        with self.accounts.transaction() as db:
            row=db.execute('SELECT payload FROM software_settings WHERE id=2').fetchone()
            current=json.loads(row['payload']) if row else {}
            key='' if body.clear else body.api_key.strip() or current.get(identifier,{}).get('api_key','')
            extra = current.get(identifier,{}).get('extra_api_keys',[]) if body.extra_api_keys is None else body.extra_api_keys
            if any(len(item)>2000 or '\n' in item for item in extra):
                raise HTTPException(422,'密钥格式不正确，请每行填一个')
            current[identifier]={'model':body.model,'api_key':key,
                                 'extra_api_keys':[] if body.clear else list(dict.fromkeys(k.strip() for k in extra if k.strip()))}
            db.execute('INSERT OR REPLACE INTO software_settings VALUES(2,?)',(json.dumps(current),))
            db.execute('INSERT INTO software_audit(user_id,action,created_at) VALUES(?,?,?)',
                       (user['id'],'更新 '+TEXT_PRESETS[identifier][0]+' 文本模型配置',time.time()))

    def set_default_preset(self, user, identifier):
        self.authorize(user)
        with self.accounts.transaction() as db:
            row = db.execute('SELECT payload FROM software_settings WHERE id=2').fetchone()
            current = json.loads(row['payload']) if row else {}
            if not current.get(identifier,{}).get('api_key'):
                raise HTTPException(422, '请先为该模型配置密钥')
            current['default_provider'] = identifier
            db.execute('UPDATE software_settings SET payload=? WHERE id=2', (json.dumps(current),))
            db.execute('INSERT INTO software_audit(user_id,action,created_at) VALUES(?,?,?)',
                       (user['id'],'设置文本预设默认模型 '+TEXT_PRESETS[identifier][0],time.time()))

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
        if 'workflow_labels' in old:value['workflow_labels']=old['workflow_labels']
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
    @app.get('/software/text-presets')
    def presets(request: Request):
        ops.authorize(user(request))
        return {'items':[{k:v for k,v in item.items() if k not in ('api_key','api_keys')} | {'configured':bool(item['api_key']),'extra_key_count':len(item.get('api_keys',[]))}
                         for item in ops.presets(configured_only=False)]}

    @app.put('/software/text-presets/{identifier}')
    def save_preset(identifier: str,body: TextPresetInput,request: Request):
        ops.save_preset(user(request),identifier,body)
        return {'success':True}

    @app.put('/software/text-preset-default')
    def preset_default(body: TextPresetDefault, request: Request):
        ops.set_default_preset(user(request), body.provider_id)
        return {'success':True}

    @app.post('/software/workflows/import')
    def import_workflows(body: WorkflowImport, request: Request):
        account=user(request)
        ops.authorize(account)
        ids={item.id for item in body.items}
        if len(ids)!=len(body.items) or ids-{item['id'] for item in runtime.catalog}:
            raise HTTPException(422,'请提供不重复的已安装工作流 ID')
        with accounts.transaction() as db:
            row=db.execute('SELECT payload FROM software_settings WHERE id=1').fetchone()
            settings=json.loads(row[0]) if row else {}
            settings.setdefault('workflow_labels',{}).update({item.id:item.model_dump(exclude={'id'}) for item in body.items})
            if body.enable and settings.get('enabled_workflows') is not None:
                settings['enabled_workflows']=sorted(set(settings['enabled_workflows']) | ids)
            db.execute('INSERT OR REPLACE INTO software_settings VALUES(1,?)',(json.dumps(settings),))
            db.execute('INSERT INTO software_audit(user_id,action,created_at) VALUES(?,?,?)',
                       (account['id'],f'导入 {len(ids)} 条已安装工作流的显示配置',time.time()))
        return {'count':len(ids)}

    @app.put('/software/admin')
    def save(body:SoftwareInput,request:Request):
        ops.save(user(request),body,runtime.catalog);return {'success':True}
    return ops
