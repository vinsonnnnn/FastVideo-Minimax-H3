"""Account-owned style preferences and editable, non-generating case templates."""
import datetime
import hashlib
import json
from pathlib import Path
import secrets
import threading
import time

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid')


class StyleProfile(StrictInput):
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(min_length=1, max_length=2000)
    preview_asset_id: str | None = None


class PreferenceInput(StrictInput):
    favorites: list[str] = Field(default_factory=list, max_length=100)


class CaseInput(StrictInput):
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(default='', max_length=1000)
    category: str = Field(default='短剧', max_length=30)
    style_id: str = 'cinematic'
    script: str = Field(min_length=1, max_length=500000)
    cover_asset_id: str | None = None


class ApplyInput(StrictInput):
    idempotency_key: str = Field(min_length=8, max_length=100)
    title: str = Field(default='', max_length=120)
    idea: str = Field(default='', max_length=4000)
    style_id: str | None = None


class Library:
    def __init__(self, app, accounts, runtime):
        self.app, self.accounts, self.runtime = app, accounts, runtime
        self.services = app.state.story_services if hasattr(app.state, 'story_services') else {}
        self.lock = threading.RLock()
        with accounts.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS creative_profiles(user_id TEXT PRIMARY KEY,payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS creative_cases(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,payload TEXT NOT NULL,created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS creative_compositions(user_id TEXT NOT NULL,idem TEXT NOT NULL,fingerprint TEXT NOT NULL,run_id TEXT NOT NULL,PRIMARY KEY(user_id,idem));
                CREATE TABLE IF NOT EXISTS creative_applications(user_id TEXT NOT NULL,idem TEXT NOT NULL,fingerprint TEXT NOT NULL,
                    script_id TEXT NOT NULL,project_id TEXT NOT NULL,PRIMARY KEY(user_id,idem));
            ''')

    def preferences(self, user_id):
        rows = self.accounts.rows('SELECT payload FROM creative_profiles WHERE user_id=?', (user_id,))
        return json.loads(rows[0]['payload']) if rows else {'style_favorites': [], 'style_recent': [], 'styles': [], 'case_favorites': []}

    def update_preferences(self, user_id, edit):
        with self.accounts.transaction() as db:
            row = db.execute('SELECT payload FROM creative_profiles WHERE user_id=?', (user_id,)).fetchone()
            value = json.loads(row['payload']) if row else {'style_favorites': [], 'style_recent': [], 'styles': [], 'case_favorites': []}
            edit(value)
            db.execute('INSERT OR REPLACE INTO creative_profiles VALUES(?,?)', (user_id, json.dumps(value, ensure_ascii=False)))
        return value

    def styles(self, user_id):
        from studio_director import STYLES
        categories = {'cinematic': '写实', 'period': '国风', 'documentary': '写实', 'retro': '写实', 'commercial': '写实',
                      'anime': '动画', 'toon3d': '动画', 'watercolor': '动画', 'lineart': '动画', 'stopmotion': '动画', 'ink': '国风', 'xuanhuan': '国风', 'noir': '写实', 'scifi': '科幻'}
        items = [{**s, 'category': categories[s['id']], 'owned': False,
                  'preview_url': 'style-previews/' + ('custom.svg?v=1.1.0' if s['id']=='lineart' else s['id'] + '.webp?v=1.4.0')} for s in STYLES]
        for style in self.preferences(user_id)['styles']:
            preview = '/studio-api/canvas/assets/' + style['preview_asset_id'] + '/content' if style.get('preview_asset_id') else 'style-previews/custom.svg?v=1.1.0'
            items.append({**style, 'category': '我的', 'owned': True, 'preview_url': preview})
        return items

    def style(self, user_id, identifier):
        style = next((s for s in self.styles(user_id) if s['id'] == identifier), None)
        if not style:
            raise HTTPException(422, '风格不存在或不属于当前账号')
        return {key: style[key] for key in ('id', 'name', 'prompt')}

    def recent_style(self, user_id, identifier):
        self.update_preferences(user_id, lambda p: p.update(style_recent=([identifier] + [i for i in p['style_recent'] if i != identifier])[:20]))

    def save_style(self, user_id, body):
        if body.preview_asset_id:
            self.runtime.canvas.asset(user_id, body.preview_asset_id)
        style = {'id': 'style_' + secrets.token_hex(12), **body.model_dump()}
        def edit(p):
            if len(p['styles']) >= 50:
                raise HTTPException(422, '个人风格最多50项，请先删除不用的风格')
            p['styles'].append(style)
        self.update_preferences(user_id, edit)
        return style

    def cases(self, user_id):
        items = json.loads((Path(__file__).parent / 'lab-cases.json').read_text())['items']
        items = [{**item, 'owned': False} for item in items]
        items += [{**json.loads(r['payload']), 'id': r['id'], 'owned': True}
                  for r in self.accounts.rows('SELECT * FROM creative_cases WHERE user_id=? ORDER BY created_at DESC', (user_id,))]
        for item in items:
            item['cover_url'] = '/studio-api/canvas/assets/' + item['cover_asset_id'] + '/content' if item.get('cover_asset_id') else 'style-previews/' + (item['style_id'] if not item['style_id'].startswith('style_') else 'custom') + '.svg?v=1.1.0'
            item['source_label'] = '我的案例' if item['owned'] else 'LichTV原创示例'
        return items

    def case(self, user_id, identifier):
        item = next((c for c in self.cases(user_id) if c['id'] == identifier), None)
        if not item:
            raise HTTPException(404, '案例不存在或不属于当前账号')
        return item

    def save_case(self, user_id, body):
        self.style(user_id, body.style_id)
        if body.cover_asset_id:
            self.runtime.canvas.asset(user_id, body.cover_asset_id)
        identifier = 'case_' + secrets.token_hex(12)
        with self.accounts.transaction() as db:
            if db.execute('SELECT count(*) FROM creative_cases WHERE user_id=?', (user_id,)).fetchone()[0] >= 100:
                raise HTTPException(422, '个人案例最多100项')
            db.execute('INSERT INTO creative_cases VALUES(?,?,?,?)', (identifier, user_id, json.dumps(body.model_dump(), ensure_ascii=False), time.time()))
        return self.case(user_id, identifier)

    def compose(self,user,body):
        from studio_story import ModelChoice
        from studio_runs import RunInput
        if not body.idea.strip():raise HTTPException(422,'请先填写创作想法')
        fingerprint=hashlib.sha256(json.dumps(body.model_dump(),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        key='lab-compose:'+hashlib.sha256(body.idempotency_key.encode()).hexdigest()
        with self.lock:
            prior=self.accounts.rows('SELECT * FROM creative_compositions WHERE user_id=? AND idem=?',(user['id'],key))
            if prior:
                if prior[0]['fingerprint']!=fingerprint:raise HTTPException(409,'同一编剧标识对应不同创意')
                rows=self.accounts.rows('SELECT * FROM production_runs WHERE id=? AND user_id=?',(prior[0]['run_id'],user['id']))
                if not rows:raise HTTPException(409,'编剧记录需核对，请勿直接重复提交')
                return self.app.state.production_runs.public(rows[0])
            self.app.state.story.model(ModelChoice())
            style=self.style(user['id'],body.style_id or 'cinematic')
            runs=self.accounts.rows('SELECT * FROM production_runs WHERE user_id=? AND idem=?',(user['id'],key))
            if not runs and self.accounts.rows("SELECT 1 FROM production_runs WHERE user_id=? AND status IN ('queued','waiting','working')",(user['id'],)):
                raise HTTPException(409,'已有制作流程在执行，请先暂停后再创建AI编剧任务')
            with self.services['workspace_lock']:
                store=self.services['read_store']()
                novel=next((n for n in store['novels'] if n.get('compose_key')==key),None)
                if novel and novel.get('compose_hash')!=fingerprint:raise HTTPException(409,'同一编剧标识对应不同创意')
                if novel is None:
                    novel=self.services['make_document']('novel',body.title or ('创意 · '+body.idea.strip()[:30]),body.idea.strip(),['创意需求.txt'])
                    novel.update(source_kind='creative_brief',compose_key=key,compose_hash=fingerprint)
                    store['novels'].insert(0,novel);self.services['save_store'](store)
            result=self.app.state.production_runs.create(user,RunInput(novel_id=novel['id'],style_id=style['id'],stop_after='script',idempotency_key=key))
            with self.accounts.transaction() as db:db.execute('INSERT INTO creative_compositions VALUES(?,?,?,?)',(user['id'],key,fingerprint,result['id']))
            return result

    def apply(self, user, identifier, body):
        if not self.services:
            raise HTTPException(503, '项目工作区尚未就绪')
        fingerprint = hashlib.sha256(json.dumps({'case': identifier, **body.model_dump()}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        with self.lock:
            rows = self.accounts.rows('SELECT * FROM creative_applications WHERE user_id=? AND idem=?', (user['id'], body.idempotency_key))
            if rows:
                if rows[0]['fingerprint'] != fingerprint:
                    raise HTTPException(409, '同一套用标识对应不同内容')
                return {'project': self.runtime.canvas.project(user['id'], rows[0]['project_id']),
                        'script': self.runtime.canvas.script(user['id'], rows[0]['script_id']), 'created': False}
            if identifier == 'creative-brief':
                if not body.idea.strip():
                    raise HTTPException(422, '请先填写创作想法')
                item = {'title': body.title or body.idea.strip()[:35], 'style_id': body.style_id or 'cinematic', 'script': body.idea.strip()}
            else:
                item = self.case(user['id'], identifier)
            style = self.style(user['id'], body.style_id or item['style_id'])
            with self.services['workspace_lock']:
                store = self.services['read_store']()
                script = next((s for s in store['scripts'] if s.get('case_import_key') == body.idempotency_key), None)
                if script and script.get('case_import_hash') != fingerprint:
                    raise HTTPException(409, '同一套用标识对应不同内容')
                if script is None:
                    text = ('【本次创作要求 · 待编辑改编】\n' + body.idea + '\n\n' if body.idea and identifier != 'creative-brief' else '') + item['script']
                    if len(text) > 500000:
                        raise HTTPException(422, '案例与创作要求合计超过50万字，请缩短正文')
                    script = {'id': secrets.token_hex(16), 'title': body.title or item['title'], 'text': text, 'novel_id': None,
                              'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                              'case_import_key': body.idempotency_key, 'case_import_hash': fingerprint,
                              'source_case_id': identifier, 'source_kind': 'creative_brief' if identifier=='creative-brief' else 'editable_case_template'}
                    store['scripts'].insert(0, script)
                    self.services['save_store'](store)
            projects = self.runtime.canvas.files(user['id'], '')['canvas']['projects']
            project = next((p for p in projects if p.get('script_id') == script['id']), None)
            if project is None:
                project = self.runtime.canvas.import_script(user['id'], script['id'])['project']
                def stamp(p):
                    p.update(visual_style=style, source_case_id=identifier, storyboard_ready=False)
                project = self.app.state.story.mutate(user['id'], project['id'], stamp)
            with self.accounts.transaction() as db:
                db.execute('INSERT INTO creative_applications VALUES(?,?,?,?,?)', (user['id'], body.idempotency_key, fingerprint, script['id'], project['id']))
            return {'project': project, 'script': script, 'created': True}


def install(app, accounts, runtime, user):
    library = Library(app, accounts, runtime)
    app.state.creative_library = runtime.creative_library = library
    @app.get('/production/styles')
    def styles(request: Request):
        account = user(request)
        return {'items': library.styles(account['id']), 'preferences': library.preferences(account['id']), 'skill_id': 'visual-style-bible'}
    @app.put('/production/styles/favorites')
    def style_favorites(body: PreferenceInput, request: Request):
        account = user(request); valid = {s['id'] for s in library.styles(account['id'])}
        if set(body.favorites) - valid:
            raise HTTPException(422, '收藏包含不可用风格')
        return library.update_preferences(account['id'], lambda p: p.update(style_favorites=list(dict.fromkeys(body.favorites))))
    @app.post('/production/styles/custom')
    def add_style(body: StyleProfile, request: Request):
        return library.save_style(user(request)['id'], body)
    @app.delete('/production/styles/custom/{style_id}')
    def remove_style(style_id: str, request: Request):
        account = user(request)
        if not any(s['id'] == style_id for s in library.preferences(account['id'])['styles']):
            raise HTTPException(404, '个人风格不存在')
        if any(p.get('visual_style',{}).get('id')==style_id for p in runtime.canvas.files(account['id'],'')['canvas']['projects']) or any(c['style_id']==style_id for c in library.cases(account['id'])):
            raise HTTPException(409,'风格已被项目或案例使用，请先调整关联风格后再删除')
        return library.update_preferences(account['id'], lambda p: p.update(styles=[s for s in p['styles'] if s['id'] != style_id], style_favorites=[s for s in p['style_favorites'] if s != style_id], style_recent=[s for s in p['style_recent'] if s != style_id]))
    @app.get('/lab/cases')
    def cases(request: Request):
        account = user(request)
        return {'items': library.cases(account['id']), 'favorites': library.preferences(account['id'])['case_favorites']}
    @app.post('/lab/cases')
    def add_case(body: CaseInput, request: Request):
        return library.save_case(user(request)['id'], body)
    @app.put('/lab/favorites')
    def favorites(body: PreferenceInput, request: Request):
        account = user(request); valid = {c['id'] for c in library.cases(account['id'])}
        if set(body.favorites) - valid:
            raise HTTPException(422, '收藏包含不可用案例')
        return library.update_preferences(account['id'], lambda p: p.update(case_favorites=list(dict.fromkeys(body.favorites))))
    @app.delete('/lab/cases/{case_id}')
    def delete_case(case_id: str, request: Request):
        account = user(request)
        with accounts.transaction() as db:
            if not db.execute('DELETE FROM creative_cases WHERE id=? AND user_id=?', (case_id, account['id'])).rowcount:
                raise HTTPException(404, '个人案例不存在')
        library.update_preferences(account['id'], lambda p: p.update(case_favorites=[i for i in p['case_favorites'] if i != case_id]))
        return {'success': True}
    @app.post('/lab/cases/{case_id}/apply')
    def apply_case(case_id: str, body: ApplyInput, request: Request):
        return library.apply(user(request), case_id, body)
    @app.post('/lab/compose')
    def compose(body:ApplyInput,request:Request):
        return library.compose(user(request),body)
    @app.post('/lab/brief')
    def brief(body: ApplyInput, request: Request):
        return library.apply(user(request), 'creative-brief', body)
    return library
