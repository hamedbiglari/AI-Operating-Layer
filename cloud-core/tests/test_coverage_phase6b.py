import json
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as NS
from unittest.mock import MagicMock
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy import MetaData, Table, Column, String, ForeignKeyConstraint
from app.services import support_channel_service as support
from app.services import knowledge_web_search_service as search
from app.services import account_backup_service as backup
from app.services import knowledge_component_audit_service as audit
from app.services import email_campaign_service as email

@pytest.mark.parametrize('text,limit', [('a b c d',3), ('😀x',1), ('abc\ndef',4), ('',4)])
def test_split_preserves_text(text,limit):
    parts=support._split_text(text,limit)
    assert ''.join(parts)==text
    assert all(len(p.encode('utf-16-le'))//2 <= limit or len(p)==1 for p in parts)

@pytest.mark.parametrize('provider', ['telegram','whatsapp'])
def test_no_media_reference(monkeypatch,provider):
    monkeypatch.setattr(support,provider+'_media_reference',lambda m:None)
    secret=MagicMock(side_effect=AssertionError('unexpected credential lookup'))
    monkeypatch.setattr(support,'_secret',secret)
    assert getattr(support,'download_'+provider+'_media')({}) is None
    secret.assert_not_called()

@pytest.mark.parametrize('metadata', [{'ok':False}, {'ok':True,'result':{'file_path':'../bad'}}, {'ok':True,'result':{'file_path':'a/b.pdf'}}])
def test_telegram_metadata(monkeypatch,metadata):
    monkeypatch.setattr(support,'telegram_media_reference',lambda m:{'file_id':'fake','filename':'telegram-file-1','content_type':'application/octet-stream'})
    monkeypatch.setattr(support,'_secret',lambda k:'test-only')
    monkeypatch.setattr(support,'_provider_get_json',lambda *a,**k:metadata)
    download=MagicMock(return_value=(b'abc','application/pdf'))
    monkeypatch.setattr(support,'_download_provider_bytes',download)
    if metadata.get('result',{}).get('file_path')=='a/b.pdf':
        assert support.download_telegram_media({})=={'data':b'abc','filename':'b.pdf','content_type':'application/pdf'}
        download.assert_called_once()
    else:
        with pytest.raises(support.ChannelDeliveryError): support.download_telegram_media({})
        download.assert_not_called()

@pytest.mark.parametrize('url,expected',[(' https://[bad ','https://[bad'),('https://example.com:bad/a','https://example.com:bad/a'),('HTTPS://EXAMPLE.COM:443/a?q=1#x','https://example.com/a?q=1')])
def test_normalize_url(url,expected):
    assert search.normalize_url(url)==expected

@pytest.mark.parametrize('mode,supplied,gap,expected',[('saved_keywords',[],None,['Saffron']),('gap_auto',[],NS(description='safety'),['Saffron safety']),('manual',['  ','A  B','a b'],None,['A B']),('gap_auto',[],None,None),('manual',[],None,None)])
def test_queries(mode,supplied,gap,expected):
    db=MagicMock(); db.scalars.return_value.all.return_value=[]
    args=dict(mode=mode,knowledge=NS(id=uuid4(),organization_id=uuid4(),canonical_name='Saffron'),gap=gap,supplied=supplied)
    if expected is None:
        with pytest.raises(HTTPException) as exc: search._queries_for_run(db,**args)
        assert exc.value.status_code==422
    else: assert search._queries_for_run(db,**args)==expected
    db.commit.assert_not_called()

@pytest.mark.parametrize('scenario',['invalid','missing','paused','expired','valid'])
def test_schedule_stop(scenario):
    db=MagicMock(); run=NS(refresh_options={'schedule_id':'bad' if scenario=='invalid' else str(uuid4())},organization_id=uuid4(),owner_user_id=uuid4(),knowledge_object_id=uuid4())
    schedule=NS(status='paused' if scenario=='paused' else 'active',auto_process_authorized=True,authorization_expires_at=datetime.now(timezone.utc)+timedelta(days=1 if scenario=='valid' else -1),next_run_at=datetime.now(timezone.utc))
    db.execute.return_value.scalar_one_or_none.return_value=None if scenario=='missing' else schedule
    result=search._scheduled_run_stop_reason(db,run)
    assert (result is None)==(scenario=='valid')
    if scenario=='expired':
        assert schedule.status=='paused' and schedule.next_run_at is None
        db.commit.assert_called_once()
    else: db.commit.assert_not_called()

@pytest.mark.parametrize('foreign',[True,False])
def test_backup_composite_null_reference(foreign):
    md=MetaData(); Table('organizations',md,Column('id',String,primary_key=True),Column('organization_id',String,primary_key=True))
    child=Table('child',md,Column('org',String),Column('scope',String),ForeignKeyConstraint(['org','scope'],['organizations.id','organizations.organization_id']))
    org=uuid4(); db=MagicMock()
    row={'org':str(uuid4() if foreign else org),'scope':None}
    result=backup._restore_references_safe(db,child,row,archive_rows={},accepted_rows={},user_id=uuid4(),organization_id=org,require_account_parent=False)
    assert result==(True,False)
    db.execute.assert_not_called()

@pytest.mark.parametrize('text,quote,mode',[('', 'x',None),('abc','z',None),('ABC  DEF','abc def','normalized_case_whitespace_nfc'),('abc','bc','exact')])
def test_span(text,quote,mode):
    result=audit._span(text,quote)
    if mode is None: assert result is None
    else: assert result['match_mode']==mode

@pytest.mark.parametrize('patch',[{'verdict':'bad'},{'confidence':True},{'confidence':2},{'findings':None},{'findings':[1]},{'findings':[{'fact':'x','assessment':'bad'}]},{'findings':[{'fact':'x','assessment':'missing','evidence_quote':'absent'}]}])
def test_semantic_invalid(patch):
    data={'verdict':'represented','reason':'Evidence checked','confidence':0.8,'findings':[]}; data.update(patch)
    assert audit._parse_semantic_review(json.dumps(data),component_text='actual evidence') is None

def test_semantic_fenced():
    data={'verdict':'represented','reason':' checked ','confidence':1,'findings':[{'fact':' fact ','assessment':'represented','evidence_quote':'actual'}]}
    result=audit._parse_semantic_review('```json\n'+json.dumps(data)+'\n```',component_text='actual evidence')
    assert result['reason']=='checked' and result['findings'][0]['source_span']['start_char']==0

@pytest.mark.parametrize('raw',[None,'x'*40001,'[]','not json'])
def test_semantic_invalid_document(raw):
    assert audit._parse_semantic_review(raw,component_text='x') is None

def test_campaign_defaults():
    result=email.campaign_data(None,'welcome')
    assert result['campaign_key']=='welcome' and result['enabled'] is True
    result['enabled']=False
    assert email.campaign_data(None,'welcome')['enabled'] is True

def test_save_missing_campaign(monkeypatch):
    db=MagicMock(); actor=NS(id=uuid4())
    monkeypatch.setattr(email,'ensure_default_campaigns',lambda db:None)
    monkeypatch.setattr(email,'_campaign_row',lambda db,key:None)
    row=email.save_campaign(db,key='welcome',values={'enabled':False,'unknown':'ignored'},actor=actor)
    assert row.enabled is False and row.updated_by_user_id==actor.id and not hasattr(row,'unknown')
    db.add.assert_called_once_with(row); db.flush.assert_called_once(); db.commit.assert_not_called()

@pytest.mark.parametrize('scenario,status',[('disabled',409),('inactive',409),('no_consent',403),('no_url',503),('no_coupon',409),('profile_complete',409)])
def test_campaign_rejections(monkeypatch,scenario,status):
    db=MagicMock(); key='profile_completion' if scenario=='profile_complete' else 'inactive_90d'
    now=datetime.now(timezone.utc)
    user=NS(status=email.UserStatus.ACTIVE,deleted_at=now if scenario=='inactive' else None,marketing_optin_at=None if scenario=='no_consent' else now,marketing_optout_at=None,profile_completed_at=now)
    config=dict(email._DEFAULTS[key]); config['enabled']=scenario!='disabled'
    monkeypatch.setattr(email,'ensure_default_campaigns',lambda db:None)
    monkeypatch.setattr(email,'_campaign_row',lambda db,key:None)
    monkeypatch.setattr(email,'campaign_data',lambda row,key:config)
    monkeypatch.setattr(email,'_base_url',lambda:'' if scenario=='no_url' else 'https://example.invalid')
    monkeypatch.setattr(email.coupon_service,'campaign_coupon_available',lambda *a:False)
    with pytest.raises(HTTPException) as exc: email._render_campaign(db,user,key,'en')
    assert exc.value.status_code==status
    db.add.assert_not_called(); db.commit.assert_not_called()
