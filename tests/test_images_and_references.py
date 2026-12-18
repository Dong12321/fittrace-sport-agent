"""Upload bytes, identity isolation and human-facing historical citations."""
import io
import json
import sys
from pathlib import Path

from PIL import Image
from fastapi.testclient import TestClient
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'backend'))
from app.main import app, _auth_attempts
from app.store import Store
from app.presentation import readable_references


@pytest.fixture
def clients(tmp_path,monkeypatch):
    monkeypatch.setenv('SPORT_AGENT_DB',str(tmp_path/'uploads.sqlite3'))
    _auth_attempts.clear()
    owner,other=TestClient(app),TestClient(app)
    owner_user=owner.post('/api/auth/register',json={'username':'photo-owner','password':'test-only-password-123'}).json()['user']
    other.post('/api/auth/register',json={'username':'photo-other','password':'test-only-password-123'})
    return owner,other,owner_user


def photo():
    result=io.BytesIO()
    image=Image.new('RGB',(1800,800),'#256041')
    exif=Image.Exif();exif[0x010E]='private-device-metadata'
    image.save(result,format='JPEG',exif=exif)
    return result.getvalue()


def upload(client,raw=None,content_type='image/jpeg',data=None):
    return client.post('/api/equipment/upload',data={'data':json.dumps(data or {'sport':'badminton','kind':'racket','name':'本地图片球拍'})},files={'file':('equipment.jpg',photo() if raw is None else raw,content_type)})


def test_upload_preview_storage_and_private_fetch_delete(clients):
    owner,other,_=clients
    response=upload(owner)
    assert response.status_code==200,response.text
    item=response.json();url=item['image_url']
    assert url.startswith('/api/equipment-images/')
    fetched=owner.get(url)
    assert fetched.status_code==200
    assert fetched.headers['content-type']=='image/jpeg'
    assert fetched.headers['cache-control']=='private, no-store'
    with Image.open(io.BytesIO(fetched.content)) as image:
        assert max(image.size)<=1600
        assert not image.getexif()
    assert other.get(url).status_code==404
    assert TestClient(app).get(url).status_code==401
    assert other.delete('/api/equipment/'+item['id']).status_code==404
    assert owner.get(url).status_code==200
    assert owner.delete('/api/equipment/'+item['id']).status_code==200
    assert owner.get(url).status_code==404


@pytest.mark.parametrize('raw,mime,status',[(b'<svg><script>alert(1)</script></svg>','image/svg+xml',415),(b'not actually a JPEG','image/jpeg',422),(b'x'*(5*1024*1024+1),'image/png',413),(b'','image/png',422)])
def test_invalid_uploads_create_neither_equipment_nor_image(clients,raw,mime,status):
    owner,_,_=clients
    response=upload(owner,raw,mime)
    assert response.status_code==status,response.text
    assert owner.get('/api/equipment').json()==[]
    with Store().connection() as db:
        assert db.execute('SELECT COUNT(*) FROM equipment_images').fetchone()[0]==0


def test_bad_metadata_does_not_leave_uploaded_blob(clients):
    owner,_,_=clients
    response=owner.post('/api/equipment/upload',data={'data':'not-json'},files={'file':('racket.jpg',photo(),'image/jpeg')})
    assert response.status_code==422
    assert owner.get('/api/equipment').json()==[]


@pytest.mark.parametrize('format,mime',[('PNG','image/png'),('WEBP','image/webp')])
def test_transparent_png_and_webp_are_accepted(clients,format,mime):
    owner,_,_=clients
    raw=io.BytesIO()
    Image.new('RGBA',(40,30),(40,120,80,128)).save(raw,format=format)
    response=upload(owner,raw.getvalue(),mime)
    assert response.status_code==200,response.text
    fetched=owner.get(response.json()['image_url'])
    with Image.open(io.BytesIO(fetched.content)) as image:
        assert image.mode=='RGBA'
        assert image.size==(40,30)


EVIDENCE=[{'id':'BA-001::01','parent_id':'BA-001','title':'握拍基础 / 正手V形握法','text':'正文','source':'参考来源'}, {'id':'BA-001::02','parent_id':'BA-001','title':'握拍基础 / 换握练习','text':'正文','source':'参考来源'}]


@pytest.mark.parametrize('text',['正手握拍 [片段ID: BA-001::01]。','正手握拍 [BA-001::01]。','请参考【片段 ID：BA-001::01】。','参考片段ID: BA-001::01。','参考 BA-001::01 与 [BA-001::02]。'])
def test_internal_references_become_document_names(text):
    result=readable_references(text,EVIDENCE)
    assert 'BA-001' not in result
    assert '片段' not in result
    assert '《握拍基础》' in result
    assert result.count('《握拍基础》')==1


def test_unknown_references_are_not_relabelled_as_known_sources():
    result=readable_references('建议 [片段ID: BA-999::01]。',EVIDENCE)
    assert 'BA-999' not in result
    assert '《握拍基础》' not in result


def test_history_gets_readable_citations_without_altering_audit_record(clients):
    owner,_,user=clients
    db=Store(user_id=user['id'])
    raw='正手保持放松 [片段ID: BA-001::01]，练习换握 [BA-001::02]。'
    db.save_run({'run_id':'historical-citation','message':'怎么握拍','answer':raw,'evidence':EVIDENCE,'provider':'bailian','intent':'sport_qa','draft_plan':None,'trace':[{'node':'generate','output':{'evidence_ids':['BA-001::01']}}]})
    state=owner.get('/api/state').json()
    assert 'BA-001' not in state['runs'][0]['answer']
    assert state['runs'][0]['evidence'][0]['parent_title']=='握拍基础'
    assert '《握拍基础》' in owner.get('/api/runs/historical-citation').json()['answer']
    assert db.run('historical-citation')['answer']==raw
    assert owner.get('/api/admin/runs').json()[0]['trace'][0]['output']['evidence_ids']==['BA-001::01']
