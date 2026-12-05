"""Declarative profiles and request validation for the partner API."""
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from studio_partner_store import PartnerError, encoded

PURPOSES = ('character', 'scene', 'first_frame', 'last_frame', 'other')


class ReferencePolicy(BaseModel):
    min: int = Field(ge=0, le=9)
    max: int = Field(ge=0, le=9)
    roles: list[str]

    @model_validator(mode='after')
    def validate_counts(self):
        if self.min>self.max or len(self.roles)>self.max:
            raise ValueError('invalid reference policy')
        return self


class Profile(BaseModel):
    name: str
    enabled: bool = True
    executor: str
    text_workflow: str | None = None
    reference_workflow: str | None = None
    reference: ReferencePolicy
    durations: list[int] = Field(min_length=1)
    aspect_ratios: list[str] = Field(min_length=1)
    resolutions: dict[str,float] = Field(min_length=1)
    defaults: dict[str, int | str]
    timeout_seconds: int = Field(gt=0)
    max_concurrency: int = Field(gt=0)
    workflow_params_schema: dict

    @model_validator(mode='after')
    def validate_profile(self):
        if self.reference.min==0 and not self.text_workflow or self.reference.max and not self.reference_workflow:
            raise ValueError('profile needs an executor workflow for each allowed input')
        for name, allowed in (('duration',self.durations),('aspect_ratio',self.aspect_ratios),
                              ('resolution',self.resolutions)):
            if self.defaults.get(name) not in allowed:
                raise ValueError(f'invalid default for {name}')
        if any(not 1<=x<=15 for x in self.durations):
            raise ValueError('invalid duration')
        check_schema(self.workflow_params_schema)
        return self


class Settings(BaseModel):
    environment: str = Field(pattern=r'^(test|prod)$')
    public_base_url: str
    signing_secret: str = Field(pattern=r'^[a-fA-F0-9]{64}$')
    read_qps: int = Field(30,gt=0)
    write_qps: int = Field(10,gt=0)
    poll_after_seconds: int = Field(5,gt=0)
    queue_limit: int = Field(500,gt=0)
    result_ttl_seconds: int = Field(86400,gt=0)
    retention_days: int = Field(30,gt=0)
    job_retention_days: int = Field(180,gt=0)
    asset_metadata_grace_days: int = Field(7,ge=0)
    idempotency_seconds: int = Field(86400,gt=0)
    content_blocklist: list[str] = Field(default_factory=list)
    workflows: dict[str,Profile] = Field(min_length=1)

    @model_validator(mode='after')
    def validate_origin(self):
        url=urlsplit(self.public_base_url)
        loopback=url.hostname in ('127.0.0.1','localhost','::1')
        if not url.hostname or url.username or url.password or url.query or url.fragment or (
            url.scheme!='https' and not (self.environment=='test' and loopback and url.scheme=='http')
        ):
            raise ValueError('public_base_url must be an HTTPS origin or a test loopback')
        self.public_base_url=self.public_base_url.rstrip('/')
        if self.job_retention_days<=self.retention_days or self.idempotency_seconds>self.job_retention_days*86400:
            raise ValueError('job retention must cover artifact and idempotency retention')
        if self.environment=='prod' and not any(term.strip() for term in self.content_blocklist):
            raise ValueError('production requires an approved content_blocklist')
        return self

    @property
    def secret(self):
        return bytes.fromhex(self.signing_secret)


class JobInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    workflow_type: str = Field(min_length=1,max_length=32)
    prompt: str = Field(min_length=1,max_length=2000)
    negative_prompt: str | None = Field(default=None,max_length=500)
    reference_asset_ids: list[str] = Field(default_factory=list,max_length=256)
    duration: StrictInt
    aspect_ratio: str = Field(max_length=15)
    resolution: str | None = Field(default=None,max_length=20)
    seed: StrictInt | None = Field(default=None,ge=0,le=2147483647)
    workflow_params: dict[str,Any] = Field(default_factory=dict)
    callback_url: str | None = Field(default=None,max_length=512)
    metadata: dict[str,Any] = Field(default_factory=dict,max_length=20)

    @field_validator('metadata')
    @classmethod
    def metadata_size(cls,value):
        if len(encoded(value).encode())>1024:
            raise ValueError('max_bytes=1024')
        return value


def load_settings(root):
    path=Path(root)/'partner-video.json'
    return Settings.model_validate_json(path.read_text()) if path.exists() else None


def canonical(value):
    if isinstance(value,str):
        return value.strip()
    if isinstance(value,dict):
        return {k:canonical(v) for k,v in value.items()}
    if isinstance(value,list):
        return [canonical(v) for v in value]
    return value


SCHEMA_TYPES={'object':dict,'array':list,'string':str,'integer':int}
SCHEMA_FIELDS={'type','properties','additionalProperties','required','items','maxItems','enum',
               'maxLength','minLength','pattern','minimum','maximum'}


def check_schema(schema):
    if not isinstance(schema,dict) or schema.get('type') not in SCHEMA_TYPES or set(schema)-SCHEMA_FIELDS:
        raise ValueError('unsupported workflow parameter schema')
    for child in schema.get('properties', {}).values():
        check_schema(child)
    if 'items' in schema:
        check_schema(schema['items'])
    if 'pattern' in schema:
        re.compile(schema['pattern'])


def validate_params(schema, value, path='workflow_params'):
    def reject(reason):
        raise PartnerError('INVALID_ARGUMENT',path,reason)
    if type(value) is not SCHEMA_TYPES[schema['type']]:
        reject('expected '+schema['type'])
    if 'enum' in schema and value not in schema['enum']:
        reject('allowed: '+', '.join(map(str,schema['enum'])))
    if isinstance(value,dict):
        properties=schema.get('properties',{})
        for field in schema.get('required',[]):
            if field not in value:
                raise PartnerError('INVALID_ARGUMENT',path+'.'+field,'required')
        for field,item in value.items():
            if field in properties:
                validate_params(properties[field],item,path+'.'+field)
            elif not schema.get('additionalProperties',True):
                raise PartnerError('INVALID_ARGUMENT',path+'.'+field,'unknown field')
    if isinstance(value,list):
        if len(value)>schema.get('maxItems',len(value)):
            reject(f"max_items={schema['maxItems']}")
        for index,item in enumerate(value):
            validate_params(schema['items'],item,f'{path}.{index}')
    if isinstance(value,str):
        if not schema.get('minLength',0)<=len(value)<=schema.get('maxLength',len(value)):
            reject('length out of range')
        if 'pattern' in schema and not re.fullmatch(schema['pattern'],value):
            reject('invalid format')
    if type(value) is int and not schema.get('minimum',value)<=value<=schema.get('maximum',value):
        reject('value out of range')


def callback_origin(url):
    value=urlsplit(url)
    if (value.scheme!='https' or not value.hostname or value.username or value.password
            or value.fragment or value.port not in (None,443) or len(url)>512
            or any(ord(char)<33 or char=='\\' for char in url)):
        raise ValueError('callback must be an HTTPS URL on port 443')
    return value
