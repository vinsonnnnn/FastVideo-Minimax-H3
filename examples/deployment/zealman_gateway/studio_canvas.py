"""Account-owned storage and asset handoff for the installed H3 canvas."""
import hashlib
import http.client
import io
import ipaddress
import json
import logging
from pathlib import Path
import re
import secrets
import socket
import ssl
import time
import urllib.parse
import urllib.request

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from PIL import Image, ImageOps

CANVAS_KEYS = {'canvas', 'config', 'history', 'queue', 'queueHeld', 'active', 'media', 'cast', 'params', 'theme'}
TEXT_WORKFLOW = 'API-U03-minimax_h3_light2v-文生视频加速版API-V2'
REFERENCE_WORKFLOW = 'API-U00-闹闹版_s'
MAX_IMAGE = 20 * 1024 * 1024
LOG = logging.getLogger(__name__)


def parts(text):
    text = str(text).replace('\r\n', '\n').strip()
    headings = list(re.finditer(r'(?m)^\s*(?:第[零一二三四五六七八九十百千万\d]+场|场景\s*\d+|镜头\s*\d+|SCENE\s+\d+)[^\n]*', text, re.I))
    if headings:
        bounds = [0, *(heading.start() for heading in headings[1:]), len(text)]
        return [text[start:end].strip() for start, end in zip(bounds, bounds[1:])]
    scenes, current = [], []
    for paragraph in re.split(r'\n\s*\n', text):
        if not paragraph.strip():
            continue
        if current and sum(map(len,current))+len(paragraph)>240:
            scenes.append('\n\n'.join(current));current=[]
        current.append(paragraph.strip())
    return [*scenes, '\n\n'.join(current)] if current else scenes


class VersionLabel(BaseModel):
    title: str = Field(min_length=1,max_length=120)
    note: str = Field(default='',max_length=2000)
    pinned: bool = False


class ManualVersion(VersionLabel):
    project_id: str


class Canvas:
    def __init__(self, accounts, runtime):
        self.accounts, self.runtime = accounts, runtime
        with accounts.transaction() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS canvas_files(user_id TEXT NOT NULL,name TEXT NOT NULL,payload TEXT NOT NULL,updated_at REAL NOT NULL,PRIMARY KEY(user_id,name));
                CREATE TABLE IF NOT EXISTS api_applications(
                    id TEXT PRIMARY KEY,user_id TEXT NOT NULL,project_id TEXT,purpose TEXT NOT NULL,
                    status TEXT NOT NULL,quota INTEGER,review_note TEXT,created_at REAL NOT NULL,updated_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS api_applications_owner ON api_applications(user_id,created_at);
                CREATE TABLE IF NOT EXISTS canvas_versions(
                    id TEXT PRIMARY KEY,user_id TEXT NOT NULL,payload TEXT NOT NULL,
                    reason TEXT NOT NULL,created_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS canvas_versions_owner ON canvas_versions(user_id,created_at);
                CREATE TABLE IF NOT EXISTS canvas_version_meta(
                    version_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                    title TEXT NOT NULL, note TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS canvas_assets(
                    id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL,
                    uri TEXT NOT NULL,local_file TEXT,input_name TEXT,source_key TEXT NOT NULL,
                    created_at REAL NOT NULL,UNIQUE(user_id,source_key));
                CREATE INDEX IF NOT EXISTS canvas_assets_user_created ON canvas_assets(user_id,created_at DESC);
                CREATE TABLE IF NOT EXISTS canvas_asset_links(
                    user_id TEXT NOT NULL,asset_id TEXT NOT NULL,script_id TEXT NOT NULL DEFAULT '',
                    project_id TEXT NOT NULL DEFAULT '',scene_id TEXT NOT NULL DEFAULT '',
                    UNIQUE(user_id,asset_id,project_id,scene_id));
            ''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(jobs)')}
            if 'context_json' not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN context_json TEXT NOT NULL DEFAULT '{}'")

    def folder(self, user_id):
        path = self.accounts.root / 'users' / user_id
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path

    def files(self, user_id, origin, with_revision=False):
        defaults = {'canvas': {'projects': []}, 'config': {'apiUrl': origin, 'workflowId': REFERENCE_WORKFLOW,
                     'mirrorHosts': [{'id': 'host-self', 'url': origin, 'name': 'LichTV GPU资源池', 'enabled': True}], 'autodlKeys': [], 'autodlToken': ''},
                    'history': [], 'queue': [], 'queueHeld': [], 'active': {},
                    'media': {'images': [None]*9, 'audios': [None]*3, 'videos': [None]},
                    'cast': {'projects': {}}, 'params': {'prompt': ''}, 'theme': 'dark'}
        revision = '0'
        for row in self.accounts.rows('SELECT * FROM canvas_files WHERE user_id=?', (user_id,)):
            defaults[row['name']] = json.loads(row['payload'])
            if row['name'] == 'canvas':
                revision = repr(row['updated_at'])
        # Compute settings from this authenticated site, never browser-supplied
        # mirror addresses or credentials retained from an older account.
        defaults['config'].update(apiUrl=origin, mirrorHosts=[{'id':'host-self','url':origin,'name':'LichTV 5090','enabled':True}], autodlKeys=[],autodlToken='')
        return (defaults, revision) if with_revision else defaults

    def snapshot(self, db, user_id, payload, reason):
        if not payload or not json.loads(payload).get('projects'):
            return
        latest = db.execute("SELECT payload,created_at FROM canvas_versions WHERE user_id=? AND reason!='manual' ORDER BY created_at DESC LIMIT 1", (user_id,)).fetchone()
        if latest and (latest['payload'] == payload or reason == 'autosave' and time.time() - latest['created_at'] < 60):
            return
        db.execute('INSERT INTO canvas_versions VALUES(?,?,?,?,?)', (secrets.token_hex(16), user_id, payload, reason, time.time()))
        db.execute("DELETE FROM canvas_versions WHERE user_id=? AND reason!='manual' AND id NOT IN (SELECT id FROM canvas_versions WHERE user_id=? AND reason!='manual' ORDER BY created_at DESC LIMIT 8)", (user_id, user_id))

    def restore_copy(self, user_id, project):
        if not isinstance(project, dict) or not isinstance(project.get('title'), str) or not isinstance(project.get('nodes'), list):
            raise HTTPException(422, '恢复副本格式不正确')
        if len(project['nodes']) > 500 or any(not isinstance(n, dict) or not isinstance(n.get('id'), str) for n in project['nodes']):
            raise HTTPException(422, '镜头格式不正确或超过500个')
        with self.accounts.transaction() as db:
            row = db.execute("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'", (user_id,)).fetchone()
            store = json.loads(row['payload']) if row else {'projects': []}
            if len(store['projects']) >= 200:
                raise HTTPException(422, '项目已达200个，请整理后恢复')
            project = {**project, 'id': secrets.token_hex(16), 'title': project['title'][:110]+' · 恢复副本',
                       'updatedAt': int(time.time()*1000)}
            for node in project['nodes']:
                if node.get('status') in ('running','queued','submitting'):
                    node['status'] = 'idle'
            store['projects'].insert(0, project)
            store['activeId'] = project['id']
            raw = json.dumps(store, ensure_ascii=False)
            if len(raw.encode()) > 16*1024*1024:
                raise HTTPException(413, '恢复后项目数据超过16MiB')
            db.execute("INSERT INTO canvas_files VALUES(?,'canvas',?,?) ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at",
                       (user_id, raw, time.time()))
        return project

    def put(self, user_id, name, value, expected_revision=None):
        if name not in CANVAS_KEYS:
            raise HTTPException(404, '画布存储项不存在')
        raw = json.dumps(value, ensure_ascii=False)
        if len(raw.encode()) > 16 * 1024 * 1024:
            raise HTTPException(413, '画布数据过大，请拆分项目')
        if name == 'canvas':
            if not isinstance(value, dict) or not isinstance(value.get('projects'), list) or len(value['projects']) > 200:
                raise HTTPException(422, '画布项目格式不正确')
            for project in value['projects']:
                if not isinstance(project, dict) or not isinstance(project.get('id'), str) or not isinstance(project.get('nodes'), list) or len(project['nodes']) > 500:
                    raise HTTPException(422, '画布镜头格式不正确或超过500个')
        if name == 'config':
            if not isinstance(value, dict):
                raise HTTPException(422, '画布设置格式不正确')
            value = {key: item for key,item in value.items() if key not in ('autodlKeys','autodlToken','mirrorHosts','apiUrl')}
            raw = json.dumps(value, ensure_ascii=False)
        with self.accounts.transaction() as db:
            if name=='canvas':
                previous=db.execute("SELECT payload,updated_at FROM canvas_files WHERE user_id=? AND name='canvas'",(user_id,)).fetchone()
                revision = repr(previous['updated_at']) if previous else '0'
                if expected_revision is not None and expected_revision != revision:
                    raise HTTPException(409, '云端画布已有更新，请将本地草稿恢复为副本')
                if previous and previous['payload'] != raw:
                    self.snapshot(db, user_id, previous['payload'], 'autosave')
                known={p['id']:p for p in json.loads(previous['payload'])['projects']} if previous else {}
                for project in value['projects']:
                    current=known.get(project['id'],{})
                    if 'production_assets' in current:
                        from studio_story import sync_references
                        project['production_assets']=current['production_assets']
                        for key in ('storyboard_ready','storyboard_versions','visual_style','director_skill','director_jsonl','storyboard_settings',
                                    'asset_skill','asset_custom_skill_used','asset_extraction','director_custom_skill_used','storyboard_source'):
                            if key in current:project[key]=current[key]
                        for node in project['nodes']:
                            if 'asset_keys' in node and not node.get('reference_lock'):
                                sync_references(node,current['production_assets'],self,user_id)
                    previous_nodes={node['id']:node for node in current.get('nodes',[]) if isinstance(node,dict) and 'id' in node}
                    for node in project['nodes']:
                        if not isinstance(node,dict):
                            continue
                        old=previous_nodes.get(node.get('id'),{})
                        if old.get('reference_lock') is True and node.get('reference_lock') is True:
                            for key in ('images','continuity','continuity_frame'):
                                if key in old:
                                    node[key]=old[key]
                                else:
                                    node.pop(key,None)
                raw=json.dumps(value,ensure_ascii=False)
                if len(raw.encode())>16*1024*1024:raise HTTPException(413,'画布数据过大，请拆分项目')
            stamp = time.time()
            db.execute('INSERT INTO canvas_files VALUES(?,?,?,?) ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at',
                       (user_id, name, raw, stamp))
        return {'success': True, 'revision': repr(stamp)} if name == 'canvas' else {'success': True}

    def script(self, user_id, script_id):
        path = self.folder(user_id) / 'workspace.json'
        store = json.loads(path.read_text()) if path.exists() else {}
        item = next((item for item in store.get('scripts', []) if item['id'] == script_id), None)
        if not item:
            raise HTTPException(404, '剧本不存在')
        return item

    def project(self, user_id, project_id):
        store = self.files(user_id, '')['canvas']
        project = next((item for item in store['projects'] if item['id'] == project_id), None)
        if not project:
            raise HTTPException(404, '画布项目不存在')
        return project

    def import_script(self, user_id, script_id):
        from studio_story import link_script_drafts

        script = self.script(user_id, script_id)
        scenes = parts(script['text'])
        if not scenes or len(scenes) > 200:
            raise HTTPException(422, '请填写剧本正文；单次导入最多200个场景')
        with self.accounts.transaction() as db:
            row = db.execute("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'", (user_id,)).fetchone()
            store = json.loads(row['payload']) if row else {'projects': []}
            project = next((item for item in store['projects'] if item.get('script_id') == script_id), None)
            if not project:
                project = {'id':secrets.token_hex(16),'title':script['title'],'script_id':script_id,'updatedAt':int(time.time()*1000),
                           'view':{'x':24,'y':24,'scale':.65},'apiMode':'node','nodes':[],'edges':[]}
                if script.get('visual_style'):project['visual_style']=script['visual_style']
                store['projects'].insert(0,project)
            if project.get('storyboard_ready'):
                return {'project':project,'added':0,'scene_count':len(project['nodes'])}
            by_scene = {node.get('scene_id'):node for node in project['nodes']}
            added = 0
            for index, text in enumerate(scenes):
                scene_id = hashlib.sha256(f'{script_id}:{index}'.encode()).hexdigest()[:24]
                if scene_id in by_scene:
                    node = by_scene[scene_id]
                    if node.get('prompt') == node.get('source_prompt'):
                        node['prompt'] = text
                    node['source_prompt'] = text
                    continue
                project['nodes'].append({'id':'scene_'+scene_id,'scene_id':scene_id,'source_prompt':text,'prompt':text,'type':'api',
                    'x':40+(index%2)*1220,'y':40+(index//2)*800,'status':'idle','folderName':str(index+1),
                    'images':[None]*9,'audios':[None]*3,'videos':[None],
                    'api':{'workflowId':TEXT_WORKFLOW,'hostId':'host-self','duration':5,'megapixels':.4,'aspectRatio':'16:9 (Widescreen)'}})
                added += 1
            link_script_drafts(project, self, user_id)
            project['updatedAt'] = int(time.time()*1000)
            store['activeId'] = project['id']
            db.execute("INSERT INTO canvas_files VALUES(?,'canvas',?,?) ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at",
                       (user_id,json.dumps(store,ensure_ascii=False),time.time()))
        return {'project':project,'added':added,'scene_count':len(project['nodes'])}

    def asset(self, user_id, identifier):
        match = re.fullmatch(r'asset_([0-9a-f]{32})\.png', identifier or '')
        if match:
            identifier = match[1]
        rows = self.accounts.rows('SELECT * FROM canvas_assets WHERE id=? AND user_id=?', (identifier,user_id))
        if not rows:
            raise HTTPException(404, '图片素材不存在')
        return rows[0]

    @staticmethod
    def public_asset(asset):
        return {'id':asset['id'],'name':asset['name'],'originalName':asset['name'],'kind':asset['kind'],'type':asset['kind'],
                'url':'/studio-api/canvas/assets/'+asset['id']+'/content','localPath':'asset_'+asset['id']+'.png',
                'group':'我的图片素材','mtime':asset['created_at']*1000,'size':0}

    def register(self, user_id, name, uri, source, local_file=None, input_name=None):
        existing = self.accounts.rows('SELECT * FROM canvas_assets WHERE user_id=? AND source_key=?', (user_id, source))
        if existing:
            return existing[0]
        with self.accounts.transaction() as db:
            db.execute('INSERT OR IGNORE INTO canvas_assets VALUES(?,?,?,?,?,?,?,?,?)',
                       (secrets.token_hex(16),user_id,name[:180],'image',uri,local_file,input_name,source,time.time()))
            return dict(db.execute('SELECT * FROM canvas_assets WHERE user_id=? AND source_key=?',(user_id,source)).fetchone())

    def upload(self, user_id, name, content):
        if len(content) > MAX_IMAGE:
            raise HTTPException(413, '参考图不能超过20MiB')
        try:
            with Image.open(io.BytesIO(content)) as image:
                if image.width*image.height > 20_000_000:
                    raise ValueError()
                image.verify()
            with Image.open(io.BytesIO(content)) as image:
                normalized=ImageOps.exif_transpose(image).convert('RGBA' if 'A' in image.getbands() else 'RGB')
                output=io.BytesIO();normalized.save(output,format='PNG')
                if output.tell() > MAX_IMAGE:
                    raise ValueError()
        except Exception:
            raise HTTPException(422,'请上传20MiB以内、2000万像素以内的有效PNG/JPG/WebP图片') from None
        folder=self.folder(user_id)/'canvas-assets';folder.mkdir(exist_ok=True,mode=0o700)
        token=secrets.token_hex(16);path=folder/(token+'.png');path.write_bytes(output.getvalue());path.chmod(0o600)
        asset=self.register(user_id,Path(name or '参考图.png').stem+'.png','', 'upload:'+token,str(path))
        return {**self.public_asset(asset),'name':'asset_'+asset['id']+'.png','display_name':asset['name'],'subfolder':'','type':'input','success':True,'asset_id':asset['id']}

    def remote_image(self, url):
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.fragment:
            raise HTTPException(400,'图片源必须是公开HTTPS地址')
        try:
            addresses=socket.getaddrinfo(parsed.hostname,parsed.port or 443,type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
                raise ValueError()
        except (ValueError,OSError):
            raise HTTPException(400,'图片地址不能指向内网或云元数据') from None
        address=addresses[0][4][0];hostname=parsed.hostname
        context=ssl.create_default_context();context.set_alpn_protocols(['http/1.1'])
        class PinnedHTTPS(http.client.HTTPSConnection):
            def connect(connection):
                connection.sock=context.wrap_socket(socket.create_connection((address,parsed.port or 443),timeout=30),server_hostname=hostname)
        connection=PinnedHTTPS(hostname,parsed.port or 443,timeout=30,context=context)
        try:
            connection.request('GET',parsed.path+('?' + parsed.query if parsed.query else ''),headers={'Accept':'image/*'})
            response=connection.getresponse()
            if response.status!=200:
                raise HTTPException(502,'图片源不可读取，请重新生成或上传')
            content=response.read(MAX_IMAGE+1)
            if len(content)>MAX_IMAGE:
                raise HTTPException(413,'图片超过20MiB')
            return content
        finally:
            connection.close()

    def bytes(self, asset):
        if asset.get('local_file'):
            return Path(asset['local_file']).read_bytes()
        if asset.get('source_key','').startswith('media:'):
            rows=self.accounts.rows('SELECT * FROM media WHERE id=? AND user_id=?',(asset['source_key'].split(':',1)[1],asset['user_id']))
            if not rows:raise HTTPException(404,'来源图片不存在')
            with self.runtime.open_media(rows[0]) as response:content=response.read(MAX_IMAGE+1)
            if len(content)>MAX_IMAGE:raise HTTPException(413,'图片超过20MiB')
            return content
        uri=asset['uri']
        if uri.startswith('https://'):
            return self.remote_image(uri)
        if not uri.startswith(('/output/','/api/comfy/view')):
            raise HTTPException(404,'图片源不存在')
        with urllib.request.urlopen(self.runtime.panel+uri,timeout=60) as response:
            content=response.read(MAX_IMAGE+1)
        if len(content)>MAX_IMAGE:
            raise HTTPException(413,'图片超过20MiB')
        return content

    def reference_asset(self, user_id, reference):
        if not reference:
            return ''
        reference=str(reference)
        parsed=urllib.parse.urlsplit(reference)
        path=parsed.path.removeprefix('/lichtv')
        identifier=path.removeprefix('/studio-api/canvas/assets/').removesuffix('/content') if path.startswith('/studio-api/canvas/assets/') else reference
        if path=='/api/comfy/view':
            filename=urllib.parse.parse_qs(parsed.query).get('filename',[''])[0]
            if re.fullmatch(r'asset_[0-9a-f]{32}\.png',filename):
                identifier=filename
        try:
            asset=self.asset(user_id,identifier)
        except HTTPException:
            media_id=path.removeprefix('/studio-api/accounts/media/') if path.startswith('/studio-api/accounts/media/') else None
            if media_id:
                rows=self.accounts.rows("SELECT * FROM media WHERE id=? AND user_id=? AND kind='output'",(media_id,user_id))
                if rows:asset=self.register(user_id,'生成图片.png',rows[0]['path'],'media:'+media_id)
                else:raise HTTPException(403,'参考图不属于当前账号') from None
            else:
                cached=self.accounts.rows('SELECT a.* FROM canvas_assets a LEFT JOIN gpu_uploads g ON g.asset_id=a.id WHERE a.user_id=? AND (a.input_name=? OR g.input_name=?) LIMIT 1',(user_id,reference,reference))
                if cached:return cached[0]
                if self.accounts.rows("SELECT 1 FROM media WHERE user_id=? AND path=? AND kind='input'",(user_id,reference)):return None
                raise HTTPException(403,'参考图不属于当前账号，请重新上传或选择我的素材') from None
        return asset

    def authorized_reference(self,user_id,reference):
        if not reference:return ''
        asset=self.reference_asset(user_id,reference)
        return self.public_asset(asset)['url'] if asset else reference

    def resolve_reference(self,user_id,reference):
        if not reference:return ''
        asset=self.reference_asset(user_id,reference)
        if asset is None:return reference
        if asset.get('input_name'):
            return asset['input_name']
        content=self.bytes(asset)
        # Revalidate decoded bytes even for generated/provider-returned images.
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
        filename='lichtv_'+user_id+'_'+asset['id']+'.png';boundary='LichTV'+secrets.token_hex(12)
        body=f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: image/png\r\n\r\n'.encode()+content+f'\r\n--{boundary}--\r\n'.encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.runtime.panel+'/api/comfy/upload/file',data=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary}),timeout=120) as response:
                result=json.load(response)
            name=(result.get('subfolder','').strip('/')+'/'+result['name']).lstrip('/')
        except Exception:
            raise HTTPException(502,'参考图已保存；5090暂不可用，尚未扣费，请连接恢复后再生成') from None
        with self.accounts.transaction() as db:
            db.execute('UPDATE canvas_assets SET input_name=? WHERE id=? AND user_id=?',(name,asset['id'],user_id))
            db.execute("INSERT OR IGNORE INTO media VALUES(?,?,?,'input',NULL)",(secrets.token_hex(16),user_id,name))
        return name

    def validate_context(self, user_id, context):
        if context.get('script_id'):
            self.script(user_id,context['script_id'])
        if context.get('project_id'):
            project=self.project(user_id,context['project_id'])
            if context.get('asset_key') and not any(item['key']==context['asset_key'] for item in project.get('production_assets',[])):
                raise HTTPException(404,'资产不属于当前项目')
            if context.get('asset_key') and not any(a['key']==context['asset_key'] for a in project.get('production_assets',[])):
                raise HTTPException(404,'资产不属于当前项目')
            if context.get('scene_id') and not any(node.get('id')==context['scene_id'] or node.get('scene_id')==context['scene_id'] for node in project['nodes']):
                raise HTTPException(404,'镜头不属于当前项目')

    def published(self, job, result):
        context=json.loads(job.get('context_json') or '{}')
        def walk(value):
            if isinstance(value,list):
                for item in value:walk(item)
            elif isinstance(value,dict):
                url=value.get('url','')
                if value.get('type')=='image' and url.startswith('/studio-api/accounts/media/'):
                    media_id=url.rsplit('/',1)[-1]
                    media=self.accounts.rows('SELECT * FROM media WHERE id=? AND user_id=?',(media_id,job['user_id']))
                    if media:
                        asset=self.register(job['user_id'],value.get('raw',{}).get('filename') or '生成图片.png',media[0]['path'],'media:'+media_id)
                        self.link(job['user_id'],asset,context)
                        if job['workflow'].startswith('API-T4') and context.get('asset_view')=='turnaround':
                            self.link_turnaround_views(job['user_id'],asset,context)
                for item in value.values():
                    if isinstance(item,(dict,list)):walk(item)
        walk(result)

    def link_turnaround_views(self, owner, asset, context):
        views = ('closeup', 'front', 'side', 'back')
        keys = {view: f"turnaround:{asset['id']}:{view}" for view in views}
        existing = {
            row['source_key']: row
            for row in self.accounts.rows(
                'SELECT * FROM canvas_assets WHERE user_id=? AND source_key IN (?,?,?,?)',
                (owner, *keys.values()),
            )
        }
        if len(existing) == len(views):
            for view in views:
                self.link(owner, existing[keys[view]], {**context, 'asset_view': view})
            return
        if context.get('project_id') and context.get('asset_key'):
            rows = self.accounts.rows("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'", (owner,))
            if rows:
                store = json.loads(rows[0]['payload'])
                project = next((p for p in store.get('projects', []) if p.get('id') == context['project_id']), None)
                spec = next(
                    (a for a in (project or {}).get('production_assets', []) if a.get('key') == context['asset_key']),
                    None,
                )
                if spec and all((spec.get('view_images') or {}).get(v) for v in views):
                    return
        try:
            with Image.open(io.BytesIO(self.bytes(asset))) as image:
                width, height = image.size
                if width < 480 or width / height < 1.3:
                    return
                folder = self.folder(owner) / 'canvas-assets'
                folder.mkdir(exist_ok=True, mode=0o700)
                for index, view in enumerate(views):
                    source_key = keys[view]
                    view_asset = existing.get(source_key)
                    if view_asset is None:
                        output = io.BytesIO()
                        box = (width * index // 4, 0, width * (index + 1) // 4, height)
                        image.crop(box).save(output, format='PNG')
                        token = hashlib.sha256(f'{owner}:{source_key}'.encode()).hexdigest()[:32]
                        path = folder / (token + '.png')
                        path.write_bytes(output.getvalue())
                        path.chmod(0o600)
                        view_asset = self.register(owner, '角色设定-' + view + '.png', '', source_key, str(path))
                    self.link(owner, view_asset, {**context, 'asset_view': view})
        except (OSError, HTTPException, ValueError) as error:
            LOG.warning('T4 view extraction failed for asset %s (%s)', asset['id'], type(error).__name__)

    def link(self, user_id, asset, context):
        if not context.get('project_id'):
            return
        scene_id = ('asset:' + context['asset_key']) if context.get('asset_key') else context.get('scene_id') or ''
        if self.accounts.rows(
            'SELECT 1 FROM canvas_asset_links WHERE user_id=? AND asset_id=? AND project_id=? AND scene_id=?',
            (user_id, asset['id'], context['project_id'], scene_id),
        ):
            return
        with self.accounts.transaction() as db:
            inserted=db.execute('INSERT OR IGNORE INTO canvas_asset_links VALUES(?,?,?,?,?)',(user_id,asset['id'],context.get('script_id') or '',context['project_id'],scene_id))
            if inserted.rowcount==0:return
            row=db.execute("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'",(user_id,)).fetchone()
            store=json.loads(row['payload']) if row else {'projects':[]}
            project=next((item for item in store['projects'] if item['id']==context['project_id']),None)
            if project and context.get('asset_key'):
                from studio_story import sync_references
                spec=next((item for item in project.get('production_assets',[]) if item['key']==context['asset_key']),None)
                if spec:
                    if asset['id'] not in spec.setdefault('image_ids',[]):spec['image_ids'].append(asset['id'])
                    if context.get('asset_view'):spec.setdefault('view_images',{})[context['asset_view']]=asset['id']
                    for shot in project['nodes']:
                        if context['asset_key'] in shot.get('asset_keys',[]):sync_references(shot,project.get('production_assets',[]),self,user_id)
                    project['updatedAt']=int(time.time()*1000)
                    db.execute("UPDATE canvas_files SET payload=?,updated_at=? WHERE user_id=? AND name='canvas'",(json.dumps(store,ensure_ascii=False),time.time(),user_id))
                return
            if project:
                node=next((node for node in project['nodes'] if node.get('id')==context.get('scene_id') or node.get('scene_id')==context.get('scene_id')),None)
                if node:
                    images=node.setdefault('images',[None]*9)
                    entry={'id':asset['id'],'path':self.public_asset(asset)['url'],'name':asset['name']}
                    if not any(item and item.get('id')==asset['id'] for item in images):
                        index=next((index for index,item in enumerate(images) if not item),None)
                        if index is not None:images[index]=entry
                    if node.get('api',{}).get('workflowId','').startswith('API-U03'):
                        node['api']['workflowId']=REFERENCE_WORKFLOW
                    project['updatedAt']=int(time.time()*1000)
                    db.execute("UPDATE canvas_files SET payload=?,updated_at=? WHERE user_id=? AND name='canvas'",(json.dumps(store,ensure_ascii=False),time.time(),user_id))

    def register_image(self,user_id,uri,name,context=None):
        local=None
        if uri.startswith('/studio-api/images/'):
            filename=uri.rsplit('/',1)[-1]
            if not re.fullmatch(r'[0-9a-f]{32}\.png',filename):raise HTTPException(400,'图片地址不正确')
            path=self.folder(user_id)/'images'/filename
            if not path.is_file():raise HTTPException(404,'图片不存在')
            local=str(path)
        elif not uri.startswith('https://'):
            raise HTTPException(400,'图片地址不正确')
        asset=self.register(user_id,name,uri,'image:'+uri,local_file=local)
        if context:self.link(user_id,asset,context)
        return self.public_asset(asset)

    def assets(self, user_id, script_id=None):
        # Backfill only the caller's verified image results, never global panel output.
        for job in self.accounts.rows("SELECT * FROM jobs WHERE user_id=? AND status='done' AND result IS NOT NULL ORDER BY created_at DESC LIMIT 200",(user_id,)):
            self.published(job,json.loads(job['result']))
        items=[self.public_asset(item) for item in self.accounts.rows('SELECT * FROM canvas_assets WHERE user_id=? ORDER BY created_at DESC LIMIT 500',(user_id,))]
        links_by_asset = {}
        if items:
            ids = [item['id'] for item in items]
            placeholders = ','.join('?' * len(ids))
            for link in self.accounts.rows(
                f'SELECT * FROM canvas_asset_links WHERE user_id=? AND asset_id IN ({placeholders})',
                (user_id, *ids),
            ):
                links_by_asset.setdefault(link['asset_id'], []).append(link)
        for item in items:
            item['links'] = links_by_asset.get(item['id'], [])
        return [item for item in items if not script_id or any(link['script_id']==script_id for link in item['links'])]


class ScriptImport(BaseModel):
    script_id: str = Field(min_length=1,max_length=80)


class AssetBind(BaseModel):
    asset_id:str
    project_id:str
    scene_id:str


class APIApplication(BaseModel):
    project_id: str | None = None
    purpose: str = Field(min_length=1, max_length=1000)


class APIApplicationReview(BaseModel):
    approved: bool
    quota: int | None = Field(default=None, ge=1, le=100000)
    note: str = Field(default='', max_length=500)


class ImageJobs(BaseModel):
    model_config=ConfigDict(extra='forbid')
    project_id: str
    workflow_id: str='API-B18-Qwenimage2.1'
    scene_ids: list[str]=Field(min_length=1,max_length=20)
    idempotency_key: str=Field(min_length=8,max_length=100)


def install(app,accounts,runtime,user):
    canvas=Canvas(accounts,runtime);runtime.canvas=canvas;app.state.canvas=canvas

    @app.get('/developer/applications')
    def applications(request: Request):
        account = user(request)
        return {'items': accounts.rows('SELECT id,project_id,purpose,status,quota,review_note,created_at FROM api_applications WHERE user_id=? ORDER BY created_at DESC LIMIT 30', (account['id'],))}

    @app.post('/developer/applications')
    def apply_for_api(body: APIApplication, request: Request):
        account = user(request)
        if not body.purpose.strip():
            raise HTTPException(422, '请填写接口用途')
        if body.project_id:
            canvas.project(account['id'], body.project_id)
        with accounts.transaction() as db:
            if db.execute("SELECT 1 FROM api_applications WHERE user_id=? AND status='pending'", (account['id'],)).fetchone():
                raise HTTPException(409, '已有待审核申请')
            identifier, stamp = secrets.token_hex(16), time.time()
            db.execute("INSERT INTO api_applications VALUES(?,?,?,?,'pending',NULL,NULL,?,?)",
                       (identifier, account['id'], body.project_id, body.purpose.strip(), stamp, stamp))
        return {'id': identifier, 'status': 'pending'}

    @app.get('/developer/review')
    def api_review_list(request: Request):
        runtime.operations.authorize(user(request))
        rows = accounts.rows('SELECT a.id,a.project_id,a.purpose,a.created_at,u.username FROM api_applications a JOIN users u ON u.id=a.user_id WHERE a.status=? ORDER BY a.created_at LIMIT 100', ('pending',))
        return {'items': rows}

    @app.put('/developer/review/{application_id}')
    def api_review(application_id: str, body: APIApplicationReview, request: Request):
        actor = user(request)
        runtime.operations.authorize(actor)
        with accounts.transaction() as db:
            status = 'approved' if body.approved else 'rejected'
            now = time.time()
            if not db.execute("UPDATE api_applications SET status=?,quota=?,review_note=?,updated_at=? WHERE id=? AND status='pending'",
                              (status, body.quota if body.approved else None, body.note.strip(), now, application_id)).rowcount:
                raise HTTPException(409, '申请已处理或不存在')
            db.execute('INSERT INTO software_audit(user_id,action,created_at) VALUES(?,?,?)',
                       (actor['id'], '审核 API 接入申请 '+application_id+' '+status, now))
        return {'success': True}

    def version_project(owner, version_id, project_id):
        rows = accounts.rows('SELECT payload FROM canvas_versions WHERE id=? AND user_id=?',(version_id,owner))
        if rows:
            project = next((item for item in json.loads(rows[0]['payload'])['projects'] if item['id']==project_id), None)
            if project:
                return project
        raise HTTPException(404,'历史版本不存在')

    def version_changes(previous, current):
        before={node['id']:node for node in previous.get('nodes',[]) if node.get('id')}
        after={node['id']:node for node in current.get('nodes',[]) if node.get('id')}
        def card(node):
            return {k:node.get(k) for k in ('title','prompt','images','api','continuity','asset_keys')}
        changes=[]
        for key in dict.fromkeys([*after,*before]):
            a,b=before.get(key),after.get(key)
            if a is None or b is None or card(a)!=card(b):
                item=b or a
                changes.append({'title':item.get('title') or '镜头 '+str(item.get('folderName') or key[:6]),
                                'kind':'新增' if a is None else '移除' if b is None else '修改'})
        return changes

    @app.get('/canvas/versions')
    def versions(request:Request):
        owner=user(request)['id']
        rows = accounts.rows("""SELECT v.id,v.reason,v.created_at,v.payload,m.title,m.note,m.pinned
            FROM canvas_versions v LEFT JOIN canvas_version_meta m ON m.version_id=v.id
            WHERE v.user_id=? ORDER BY coalesce(m.pinned,0) DESC,v.created_at DESC LIMIT 200""",(owner,))
        for row in rows:
            row['projects'] = [{'id': p['id'], 'title': p.get('title') or '未命名项目',
                                'shots':len(p.get('nodes',[]))} for p in json.loads(row.pop('payload'))['projects']]
        return {'items': rows}

    @app.post('/canvas/versions')
    def create_manual_version(body: ManualVersion,request:Request):
        owner=user(request)['id']
        project=canvas.project(owner,body.project_id)
        version=secrets.token_hex(16)
        with accounts.transaction() as db:
            db.execute('INSERT INTO canvas_versions VALUES(?,?,?,?,?)',
                       (version,owner,json.dumps({'projects':[project]},ensure_ascii=False),'manual',time.time()))
            db.execute('INSERT INTO canvas_version_meta VALUES(?,?,?,?,?)',(version,owner,body.title,body.note,int(body.pinned)))
        return {'id':version}

    @app.put('/canvas/versions/{version_id}')
    def edit_manual_version(version_id: str, body: VersionLabel,request:Request):
        owner=user(request)['id']
        with accounts.transaction() as db:
            updated=db.execute('UPDATE canvas_version_meta SET title=?,note=?,pinned=? WHERE user_id=? AND version_id=?',
                               (body.title,body.note,int(body.pinned),owner,version_id))
            if not updated.rowcount:
                raise HTTPException(404,'手动版本不存在')
        return {'ok':True}

    @app.delete('/canvas/versions/{version_id}')
    def delete_manual_version(version_id: str,request:Request):
        owner=user(request)['id']
        with accounts.transaction() as db:
            deleted=db.execute('DELETE FROM canvas_version_meta WHERE user_id=? AND version_id=?',(owner,version_id))
            if not deleted.rowcount:
                raise HTTPException(404,'手动版本不存在')
            db.execute('DELETE FROM canvas_versions WHERE user_id=? AND id=?',(owner,version_id))
        return {'ok':True}

    @app.get('/canvas/versions/{version_id}/compare')
    def compare_version(version_id:str, project_id:str, request:Request):
        owner=user(request)['id']
        previous=version_project(owner,version_id,project_id)
        current=canvas.project(owner,project_id)
        return {'changes':version_changes(previous,current)}

    @app.post('/canvas/checkpoint')
    def checkpoint(request:Request):
        account = user(request)
        with accounts.transaction() as db:
            row = db.execute("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'", (account['id'],)).fetchone()
            if row:
                canvas.snapshot(db, account['id'], row['payload'], 'checkpoint')
        return {'success': True}

    @app.post('/canvas/restore-copy')
    async def restore_copy(request:Request):
        account = user(request)
        raw = await request.body()
        if len(raw) > 16*1024*1024:
            raise HTTPException(413, '草稿过大')
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise HTTPException(422, '草稿格式不正确') from None
        if not isinstance(body, dict):
            raise HTTPException(422, '草稿格式不正确')
        if body.get('version_id'):
            result = accounts.rows('SELECT payload FROM canvas_versions WHERE id=? AND user_id=?', (body['version_id'], account['id']))
            if not result:
                raise HTTPException(404, '历史版本不存在')
            project = next((p for p in json.loads(result[0]['payload'])['projects'] if p['id'] == body.get('project_id')), None)
            if project is None:
                raise HTTPException(404, '历史项目不存在')
        else:
            project = body.get('project')
        return {'project': canvas.restore_copy(account['id'], project)}

    @app.post('/canvas/import-script')
    def import_script(body:ScriptImport,request:Request):
        return canvas.import_script(user(request)['id'],body.script_id)

    @app.get('/canvas/assets')
    def assets(request:Request,script_id:str|None=None):
        account=user(request)
        if script_id:canvas.script(account['id'],script_id)
        return {'items':canvas.assets(account['id'],script_id)}

    @app.get('/canvas/assets/{asset_id}/content')
    def content(asset_id:str,request:Request):
        asset=canvas.asset(user(request)['id'],asset_id)
        if asset.get('local_file'):return FileResponse(asset['local_file'],media_type='image/png')
        raw=canvas.bytes(asset)
        return Response(raw,media_type='image/png' if raw.startswith(b'\x89PNG') else 'image/jpeg')

    @app.post('/canvas/bind')
    def bind(body:AssetBind,request:Request):
        account=user(request);asset=canvas.asset(account['id'],body.asset_id)
        project=canvas.project(account['id'],body.project_id)
        node=next((node for node in project['nodes'] if node['id']==body.scene_id),None)
        if not node:raise HTTPException(404,'镜头不存在')
        if sum(bool(item) for item in node.get('images',[]))>=9:raise HTTPException(422,'该镜头已有9张参考图')
        context={'project_id':project['id'],'script_id':project.get('script_id'),'scene_id':node['id']}
        canvas.link(account['id'],asset,context)
        return {'success':True,'project_id':project['id']}

    @app.post('/canvas/image-jobs')
    def image_jobs(body:ImageJobs,request:Request):
        from studio_accounts import Generation
        account=user(request);project=canvas.project(account['id'],body.project_id)
        plan=next((item for item in runtime.catalog if item['id']==body.workflow_id and not item.get('duration_key')),None)
        if not plan:raise HTTPException(422,'请选择已开放的图像工作流')
        results=[]
        for scene_id in dict.fromkeys(body.scene_ids):
            node=next((node for node in project['nodes'] if node['id']==scene_id),None)
            if not node:raise HTTPException(404,'镜头不属于当前项目')
            model=Generation(workflow_id=body.workflow_id,prompt=node.get('prompt','')[:18000]+'\n电影分镜静帧，保持角色和场景细节，无字幕，无水印。',
                             idempotency_key='image:'+hashlib.sha256((body.idempotency_key+':'+scene_id).encode()).hexdigest(),script_id=project.get('script_id'),project_id=project['id'],scene_id=node['id'])
            payload,seconds=runtime.prepare(model,account)
            results.append(accounts.create_job(account,model.model_dump(),payload,seconds))
        runtime.wake.set()
        return {'items':results}
    return canvas
