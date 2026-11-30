"""Image history, safe cancellation state and downloadable results."""
import io
import json
import re
import time
import zipfile
from datetime import datetime, timezone, timedelta
from secrets import token_hex
from urllib.parse import quote

from fastapi import HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field


class SaveImages(BaseModel):
    images: list[str] = Field(min_length=1,max_length=12)
    title: str = Field(default='独立生图',max_length=120)
    shot: str = Field(default='',max_length=40)


class Cleanup(BaseModel):
    failed: bool = True
    older_than_days: int | None = Field(default=None,ge=1,le=365)


def record_external_image(accounts, owner, body, context, images, style, started):
    identifier = token_hex(16)
    config = body.model_dump()
    context = {**context, 'image_external': True}
    if style:
        context['image_style'] = style['name']
    result = {'results': [{'type': 'image', 'url': image['url']} for image in images]}
    with accounts.transaction() as db:
        db.execute("""INSERT INTO jobs (id,user_id,idem,body_hash,workflow,seconds,cost,payload,status,
                   result,created_at,updated_at,input_json,context_json)
                   VALUES (?,?,?,?,?,0,0,'{}','done',?,?,?,?,?)""",
                   (identifier, owner, 'external-image-'+identifier, identifier, body.model,
                    json.dumps(result), started, time.time(), json.dumps(config), json.dumps(context)))
    return identifier


def install(app,accounts,runtime,user):
    def describe(row, username):
        item=accounts.job_public(row)
        config=json.loads(row.get('input_json') or '{}')
        item['parameters']={k:config[k] for k in ('prompt','aspect_ratio','megapixels','images','image','reference_strength',
                                                  'style_id','provider_id','model','size','count') if k in config}
        if 'prompt' not in item['parameters']:
            plan=json.loads(row['payload'])
            item['parameters']['prompt']=next((v for k,v in plan.get('input_values',{}).items()
                                               if k in ('prompt','positive','text') and isinstance(v,str)),'')
        context=item['context']
        item['parameters']['style_id'] = config.get('style_id')
        item['parameters']['style_name'] = context.get('image_style')
        if context.get('project_id'):
            try:
                project=runtime.canvas.project(row['user_id'],context['project_id'])
                context['project_title']=project['title']
                shot=next((n for n in project['nodes'] if context.get('scene_id') in (n.get('id'),n.get('scene_id'))),None) if context.get('scene_id') else None
                if shot:
                    context['label']=shot.get('title') or ''
                if context.get('asset_key'):
                    asset=next((a for a in project.get('production_assets', []) if a['key']==context['asset_key']),None)
                    if asset:
                        context['label']=asset['name']
                        context['asset_kind']=asset['kind']
            except HTTPException as error:
                if error.status_code!=404:
                    raise
        item['username']=username
        return item

    @app.get('/image-jobs')
    def list_items(request: Request, completed: bool = False, offset: int = 0):
        actor=user(request)
        if completed:
            records=accounts.rows("""SELECT * FROM jobs WHERE user_id=? AND hidden_at IS NULL AND
                seconds=0 AND status='done' AND json_extract(context_json,'$.video_media_id') IS NULL
                ORDER BY created_at DESC,id DESC LIMIT 100 OFFSET ?""",(actor['id'],max(0,offset)))
            return {'items':[describe(j,actor['username']) for j in records]}
        records=accounts.rows("""SELECT * FROM jobs WHERE user_id=? AND hidden_at IS NULL AND
           ((seconds=0 AND json_extract(context_json,'$.video_media_id') IS NULL) OR status IN ('preparing','submitting','running','review'))
           ORDER BY CASE WHEN status IN ('preparing','submitting','running','review','queued') THEN 0 ELSE 1 END,
           created_at DESC LIMIT 100""",(actor['id'],))
        items=[describe(j,actor['username']) for j in records]
        runtime.fleet.queue_details(items)
        return {'items':items,'concurrency':runtime.fleet.user_concurrency}

    @app.get('/image-jobs/{identifier}')
    def get_item(identifier: str, request: Request):
        actor=user(request)
        rows=accounts.rows("""SELECT * FROM jobs WHERE id=? AND user_id=? AND hidden_at IS NULL AND seconds=0
            AND json_extract(context_json,'$.video_media_id') IS NULL""",(identifier,actor['id']))
        if not rows:
            raise HTTPException(404,'原生图记录已移除或不存在')
        return describe(rows[0],actor['username'])

    @app.delete('/image-jobs/{identifier}')
    def hide(identifier: str, request: Request):
        owner=user(request)['id']
        with accounts.transaction() as db:
            result=db.execute("UPDATE jobs SET hidden_at=? WHERE id=? AND user_id=? AND seconds=0 AND json_extract(context_json,'$.video_media_id') IS NULL AND status IN ('done','failed','cancelled')",
                              (time.time(),identifier,owner))
            if not result.rowcount:
                raise HTTPException(409,'只可移除本账号已结束的生图记录')
        return {'ok':True}

    @app.post('/image-jobs/cleanup')
    def cleanup(body: Cleanup, request: Request):
        owner=user(request)['id']
        threshold=time.time()-86400*body.older_than_days if body.older_than_days else 0
        with accounts.transaction() as db:
            result=db.execute("""UPDATE jobs SET hidden_at=? WHERE user_id=? AND seconds=0 AND json_extract(context_json,'$.video_media_id') IS NULL AND hidden_at IS NULL
                AND status IN ('done','failed','cancelled') AND ((? AND status='failed') OR updated_at<?)""",
                              (time.time(),owner,body.failed,threshold))
        return {'removed':result.rowcount}

    @app.post('/image-jobs/save')
    def save(body: SaveImages, request: Request):
        owner=user(request)['id']
        assets=[runtime.canvas.reference_asset(owner,ref) for ref in dict.fromkeys(body.images)]
        if not all(assets):
            raise HTTPException(422,'仅支持保存本账号素材库或生成产物中的图片')
        return {'items':[runtime.canvas.public_asset(asset) for asset in assets]}

    @app.post('/image-jobs/download')
    def download(body: SaveImages, request: Request):
        owner=user(request)['id']
        label=re.sub(r'[^\w.-]+','-',body.title+'-'+(body.shot or '图片')).strip('.-')[:150] or 'LichTV'
        stamp=datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')
        stem=f'{label}-{stamp}'
        entries=[]
        total=0
        for ref in dict.fromkeys(body.images):
            asset=runtime.canvas.reference_asset(owner,ref)
            if not asset:
                raise HTTPException(422,'图片尚不可下载')
            raw=runtime.canvas.bytes(asset)
            if raw.startswith(b'\x89PNG'): suffix='png'
            elif raw.startswith(b'\xff\xd8\xff'): suffix='jpg'
            elif raw[:4]==b'RIFF' and raw[8:12]==b'WEBP': suffix='webp'
            else: raise HTTPException(422,'当前产出格式无法保存')
            total+=len(raw)
            if total>64*1024*1024:
                raise HTTPException(413,'单次最多下载 64 MiB，请分批保存')
            entries.append((raw,suffix))
        if len(entries)==1:
            raw,suffix=entries[0]
            kind='image/jpeg' if suffix=='jpg' else 'image/'+suffix
            return Response(raw,media_type=kind,headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(stem+'.'+suffix)})
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w') as z:
            for i,(raw,suffix) in enumerate(entries,1):
                z.writestr(f'{stem}-{i:02}.{suffix}',raw)
        return Response(archive.getvalue(),media_type='application/zip',
                        headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(stem+'.zip')})
