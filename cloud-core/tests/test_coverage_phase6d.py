"""Phase 6D: targeted offline regression tests; no external provider calls."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import MagicMock
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy import MetaData, Table, Column, String, ForeignKey
from app.services import support_channel_service as support
from app.services import knowledge_web_search_service as search
from app.services import account_backup_service as backup
from app.services import knowledge_component_audit_service as audit
from app.services import email_campaign_service as email

@pytest.mark.parametrize('kind', ['organization','user_nullable','user_required','accepted','waiting','missing','existing'])
def test_backup_reference_ownership(monkeypatch, kind):
    md=MetaData(); org=uuid4(); user=uuid4(); foreign=uuid4()
    name='organizations' if kind=='organization' else 'users' if kind.startswith('user') else 'parent'
    Table(name,md,Column('id',String,primary_key=True))
    child=Table('child',md,Column('parent_id',String,ForeignKey(name+'.id'),nullable=kind!='user_required'))
    row={'parent_id':str(foreign)}; parent={'id':str(foreign)}
    exists=MagicMock(return_value=kind=='existing')
    monkeypatch.setattr(backup,'_restore_parent_exists',exists)
    result=backup._restore_references_safe(MagicMock(),child,row,archive_rows={name:[parent]} if kind=='waiting' else {},accepted_rows={name:[parent]} if kind=='accepted' else {},user_id=user,organization_id=org,require_account_parent=False)
    assert result=={'organization':(False,False),'user_nullable':(True,False),'user_required':(False,False),'accepted':(True,False),'waiting':(False,True),'missing':(False,False),'existing':(True,False)}[kind]
    assert row['parent_id']==(None if kind=='user_nullable' else str(foreign))
    assert exists.call_count==int(kind in ('missing','existing'))

@pytest.mark.parametrize('scenario', ['missing','no_prompt','malformed','empty','mismatch','valid'])
def test_manifest_integrity(scenario):
    db=MagicMock(); record=NS(job_key='job',item_key='item',organization_id=uuid4(),knowledge_object_id=uuid4())
    item=NS(source_id=uuid4(),document_id=uuid4(),prompt=None)
    envelope={'source_id':str(item.source_id),'document_id':str(item.document_id),'source_excerpts':[{'text':'evidence'},None]}
    if scenario=='empty': envelope['source_excerpts']=[]
    if scenario=='mismatch': envelope['source_id']=str(uuid4())
    if scenario!='no_prompt': item.prompt=audit._PROMPT_JSON_MARKER+('{' if scenario=='malformed' else json.dumps(envelope))
    db.execute.return_value.first.return_value=None if scenario=='missing' else (item,object())
    found,segments,error=audit._manifest(db,record=record)
    assert found is (None if scenario=='missing' else item)
    if scenario=='valid':
        assert error is None and segments==[{'text':'evidence','source_id':str(item.source_id),'document_id':str(item.document_id)}]
    else:
        assert error and segments==[]
    db.commit.assert_not_called()

@pytest.mark.parametrize('scenario',['missing','existing','new'])
def test_reply_outbox_idempotency(scenario):
    db=MagicMock(); ticket=NS(channel_link_id=uuid4(),organization_id=uuid4(),user_id=uuid4()); message=NS(id=uuid4())
    link=NS(id=ticket.channel_link_id,organization_id=ticket.organization_id,channel='telegram')
    db.scalar.side_effect=[None] if scenario=='missing' else [link,uuid4() if scenario=='existing' else None]
    assert support.enqueue_admin_reply(db,ticket,message)==(scenario!='missing')
    if scenario=='new':
        row=db.add.call_args.args[0]; assert row.message_id==message.id and row.link_id==link.id and row.status=='pending' and row.organization_id==ticket.organization_id
    else: db.add.assert_not_called()
    db.commit.assert_not_called()

@pytest.mark.parametrize('multipart',[False,True])
@pytest.mark.parametrize('scenario',['oversize','timeout','http_close'])
def test_provider_transport_errors(monkeypatch,multipart,scenario):
    opener=MagicMock(); monkeypatch.setattr(support.urllib.request,'build_opener',lambda *a:opener)
    if scenario=='oversize': opener.open.return_value.__enter__.return_value.read.return_value=b'x'*1000001
    elif scenario=='timeout': opener.open.side_effect=TimeoutError()
    else:
        err=support.urllib.error.HTTPError('https://example.invalid',403,'Forbidden',{},None); err.close=MagicMock(side_effect=OSError()); opener.open.side_effect=err
    with pytest.raises(support.ChannelDeliveryError) as exc:
        if multipart: support._request_multipart_json('https://example.invalid',fields={},file_field='file',filename='a.txt',content_type='text/plain',data=b'x')
        else: support._request_json('https://example.invalid',{'text':'test'})
    assert exc.value.blocked==(scenario!='timeout')
    assert {'oversize':'oversized','timeout':'timed out','http_close':'403'}[scenario] in str(exc.value)

@pytest.mark.parametrize('state',['completed','paused','blocked','failed'])
def test_linked_update_state(state):
    db=MagicMock(); search.mark_linked_update_state(db,organization_id=uuid4(),job_id=uuid4(),state=state)
    assert db.execute.call_count==int(state!='completed')
    assert db.flush.call_count==int(state!='completed')
    db.commit.assert_not_called()

@pytest.mark.parametrize('scenario',['duplicate','fa','unknown'])
def test_profile_lifecycle(monkeypatch,scenario):
    db=MagicMock(); user=NS(id=uuid4(),organization_id=uuid4()); db.scalars.return_value.all.return_value=[user]
    db.scalar.side_effect=[uuid4()] if scenario=='duplicate' else [None,'fa' if scenario=='fa' else 'xx']
    monkeypatch.setattr(email,'ensure_default_campaigns',lambda db:None)
    monkeypatch.setattr(email,'list_campaigns',lambda db:[{'campaign_key':'profile_completion','enabled':True,'delay_minutes':1},{'campaign_key':'inactive_90d','enabled':False}])
    render=MagicMock(); monkeypatch.setattr(email,'_render_campaign',render)
    result=email.schedule_due_lifecycle_emails(db)
    assert result=={'welcome':0,'profile_completion':int(scenario!='duplicate'),'inactive_90d':0}
    if scenario=='duplicate': render.assert_not_called()
    else: render.assert_called_once_with(db,user,'profile_completion','fa' if scenario=='fa' else 'en')
    db.commit.assert_called_once()
