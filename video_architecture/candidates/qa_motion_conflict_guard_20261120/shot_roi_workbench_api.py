"""Authenticated workbench context and persistence for manual shot ROI manifests.

Candidate-only helper. It never calls a provider, creates video tasks, or changes jobs.json.
"""
from __future__ import annotations
import copy, hashlib, json, os, re, tempfile
from pathlib import Path
from .shot_roi_manifest import validate_shot_roi_manifest, ShotROIManifestError
from .action_roi_proposals import propose_motion_rois

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')
_SHA = re.compile(r'^[0-9a-f]{64}$')

class ROIWorkbenchError(ValueError):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code); self.code=code; self.status=status

def _shot_id(shot: dict, number: int) -> str:
    value = shot.get('shot_id') or shot.get('id') or ('shot_%04d' % number)
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ROIWorkbenchError('invalid_shot_identity', 409)
    return value

def _context(data_root: Path, jobs: dict, jid: str, index: int) -> dict:
    if not isinstance(jid,str) or not _ID.fullmatch(jid) or isinstance(index,bool) or not isinstance(index,int) or not 0 <= index < 100:
        raise ROIWorkbenchError('invalid_job_or_segment',400)
    parent=jobs.get(jid)
    if not isinstance(parent,dict) or parent.get('long') is not True or int(parent.get('director_quality_mode') or 0)<2:
        raise ROIWorkbenchError('director_quality_job_not_found',404)
    seg=next((x for x in parent.get('segments',[]) if isinstance(x,dict) and x.get('index')==index),None)
    if not isinstance(seg,dict) or seg.get('status')!='succeeded':
        raise ROIWorkbenchError('segment_not_ready',409)
    qa=(((parent.get('director_quality') or {}).get('segments') or {}).get(str(index)))
    if not isinstance(qa,dict): raise ROIWorkbenchError('qa_evidence_not_found',404)
    evidence=qa.get('evidence_manifest') or {}
    video_hash=str(evidence.get('video_sha256') or '').lower()
    duration=evidence.get('duration_seconds')
    if not _SHA.fullmatch(video_hash) or isinstance(duration,bool) or not isinstance(duration,(int,float)) or not 0 < float(duration) <= 3600:
        raise ROIWorkbenchError('qa_asset_identity_invalid',409)
    shots=((parent.get('storyboard') or {}).get('shots') or [])
    shot=next((x for x in shots if isinstance(x,dict) and x.get('shot_number')==index+1),None)
    if not isinstance(shot,dict): raise ROIWorkbenchError('storyboard_shot_not_found',404)
    number=int(shot.get('shot_number'))
    shot_id=_shot_id(shot,number)
    hashes=evidence.get('frame_sha256') or []
    by_time=[]
    for item in hashes:
        if isinstance(item,dict) and isinstance(item.get('time_seconds'),(int,float)) and _SHA.fullmatch(str(item.get('sha256') or '').lower()):
            by_time.append((float(item['time_seconds']),str(item['sha256']).lower()))
    frames=[]
    for f in qa.get('evidence_frames') or []:
        if not isinstance(f,dict): continue
        name=f.get('file_name'); t=f.get('time_seconds'); h=str(f.get('sha256') or '').lower()
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}\.jpg',name): continue
        if isinstance(t,bool) or not isinstance(t,(int,float)) or not _SHA.fullmatch(h): continue
        if not any(abs(float(t)-mt)<=0.005 and h==mh for mt,mh in by_time): continue
        frames.append({'file_name':name,'time_seconds':float(t),'sha256':h})
    # Deduplicate equivalent frame entries while retaining first-seen order.
    seen=set(); frames=[f for f in frames if not ((f['file_name'],f['sha256']) in seen or seen.add((f['file_name'],f['sha256'])))]
    if not frames: raise ROIWorkbenchError('no_verified_evidence_frames',409)
    plan_id=str(parent.get('director_plan_id') or '')
    fingerprint=str(parent.get('director_plan_fingerprint') or '')
    if fingerprint and not _SHA.fullmatch(fingerprint.lower()): raise ROIWorkbenchError('plan_fingerprint_invalid',409)
    return {'project_id':jid,'shot_id':shot_id,'shot_number':number,'segment_index':index,
            'plan_id':plan_id,'plan_fingerprint':fingerprint.lower(),
            'video_sha256':video_hash,'duration_seconds':float(duration),
            'frames':frames,'qa_status':str(qa.get('status') or 'unknown')}

def _manifest_path(data_root: Path, jid: str, shot_id: str, create: bool=False) -> Path:
    root=Path(data_root)/'shot_roi_manifests'
    if root.is_symlink(): raise ROIWorkbenchError('manifest_store_symlinked',409)
    if create: root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not root.exists(): return root/jid/(shot_id+'.json')
    jobdir=root/jid
    if jobdir.is_symlink(): raise ROIWorkbenchError('manifest_project_dir_symlinked',409)
    if create: jobdir.mkdir(mode=0o700,exist_ok=True)
    path=jobdir/(shot_id+'.json')
    if path.is_symlink(): raise ROIWorkbenchError('manifest_file_symlinked',409)
    return path

def _verified_frame(data_root: Path, jid: str, index: int, frame_name: str, expected_sha256: str):
    root=Path(data_root)/'director_quality_evidence'/jid/('seg_%02d' % index)
    path=root/frame_name
    try:
        if root.is_symlink() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
            raise ROIWorkbenchError('evidence_frame_unavailable',409)
        raw=path.read_bytes()
        if not raw.startswith(b'\xff\xd8\xff') or len(raw)>512*1024:
            raise ROIWorkbenchError('evidence_frame_unreadable',409)
        actual_sha=hashlib.sha256(raw).hexdigest()
        if actual_sha!=expected_sha256: raise ROIWorkbenchError('evidence_frame_hash_mismatch',409)
        from PIL import Image
        import io
        with Image.open(io.BytesIO(raw)) as im:
            if im.format!='JPEG': raise ROIWorkbenchError('evidence_frame_not_jpeg',409)
            im.verify()
        with Image.open(io.BytesIO(raw)) as im: size=[int(im.width),int(im.height)]
        return size,actual_sha
    except ROIWorkbenchError: raise
    except Exception: raise ROIWorkbenchError('evidence_frame_unreadable',409) from None

def get_roi_context(data_root: Path, jobs: dict, jid: str, index: int) -> dict:
    ctx=_context(Path(data_root),jobs,jid,index)
    path=_manifest_path(Path(data_root),jid,ctx['shot_id'])
    existing=None; digest=None
    if path.exists():
        try:
            raw=path.read_bytes(); digest=hashlib.sha256(raw).hexdigest(); existing=json.loads(raw)
        except Exception: raise ROIWorkbenchError('stored_manifest_unreadable',409) from None
    return {**ctx,'manifest_exists':existing is not None,
            'existing_manifest_sha256':digest,'existing_manifest':existing}

def save_roi_manifest(data_root: Path, jobs: dict, jid: str, index: int,
                      raw: dict, expected_previous_sha256: str='') -> dict:
    data_root=Path(data_root); ctx=_context(data_root,jobs,jid,index)
    if not isinstance(raw,dict): raise ROIWorkbenchError('manifest_object_required',400)
    try:
        normalized=validate_shot_roi_manifest(raw,expected_project_id=ctx['project_id'],
            expected_shot_id=ctx['shot_id'],expected_video_sha256=ctx['video_sha256'])
    except ShotROIManifestError as exc: raise ROIWorkbenchError(str(exc),400) from None
    if normalized['shot_number']!=ctx['shot_number'] or normalized['plan_id']!=ctx['plan_id'] or normalized['plan_fingerprint']!=ctx['plan_fingerprint']:
        raise ROIWorkbenchError('plan_or_shot_identity_mismatch',409)
    asset=normalized['asset']
    if abs(asset['video_duration_seconds']-ctx['duration_seconds'])>0.005:
        raise ROIWorkbenchError('video_duration_mismatch',409)
    frame=next((f for f in ctx['frames']
        if f['sha256']==asset['frame_sha256'] and abs(f['time_seconds']-asset['frame_timestamp_seconds'])<=0.005),None)
    if frame is None: raise ROIWorkbenchError('anchor_frame_not_in_qa_evidence',409)
    actual_size,_=_verified_frame(data_root,jid,index,frame['file_name'],frame['sha256'])
    if actual_size!=[asset['frame_width'],asset['frame_height']]: raise ROIWorkbenchError('frame_size_mismatch',409)
    path=_manifest_path(data_root,jid,ctx['shot_id'],create=True)
    old_hash=''
    if path.exists():
        try: old_hash=hashlib.sha256(path.read_bytes()).hexdigest()
        except Exception: raise ROIWorkbenchError('stored_manifest_unreadable',409) from None
    supplied=str(expected_previous_sha256 or '').lower()
    if supplied and not _SHA.fullmatch(supplied): raise ROIWorkbenchError('expected_previous_sha256_invalid',400)
    if old_hash!=supplied: raise ROIWorkbenchError('manifest_version_conflict',409)
    payload=(json.dumps(normalized,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode()
    fd,tmp=tempfile.mkstemp(prefix='.roi-',suffix='.tmp',dir=str(path.parent))
    try:
        os.fchmod(fd,0o600)
        with os.fdopen(fd,'wb') as f: f.write(payload); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
        try:
            dfd=os.open(path.parent,os.O_RDONLY); os.fsync(dfd); os.close(dfd)
        except Exception: pass
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise ROIWorkbenchError('manifest_atomic_write_failed',500) from None
    return {'ok':True,'project_id':jid,'shot_id':ctx['shot_id'],
            'manifest_sha256':hashlib.sha256(payload).hexdigest(),
            'path':'shot_roi_manifests/%s/%s.json' % (jid,ctx['shot_id'])}


def _story_action_windows(shot: dict, duration: float) -> list[tuple[float, float]]:
    rows = []
    for key in ('beat_schedule', 'action_schedule', 'action_timeline', 'action_beats'):
        value = shot.get(key)
        if isinstance(value, list):
            rows.extend(value)
    windows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            a, b = float(row.get('start_seconds')), float(row.get('end_seconds'))
        except (TypeError, ValueError):
            continue
        if 0 <= a < b <= float(duration) + 0.25:
            windows.append((max(0.0, a), min(float(duration), b)))
    if not windows:
        import re
        for text in shot.get('action_steps') or []:
            match = re.search(r'(\d+(?:\.\d+)?)\s*(?:-|–|—|至|~|～)\s*(\d+(?:\.\d+)?)\s*(?:秒|s)', str(text), re.I)
            if match:
                a, b = map(float, match.groups())
                if 0 <= a < b <= float(duration) + 0.25:
                    windows.append((max(0.0, a), min(float(duration), b)))
    return sorted(set(windows))


def get_roi_motion_proposals(data_root: Path, jobs: dict, jid: str, index: int) -> dict:
    """Build local motion-region suggestions from QA-hash-verified evidence only."""
    data_root = Path(data_root)
    ctx = _context(data_root, jobs, jid, index)
    manifest_path = _manifest_path(data_root, jid, ctx['shot_id'])
    if manifest_path.exists():
        raise ROIWorkbenchError('roi_manifest_already_exists_read_only', 409)
    # A review may carry the same verified timestamp/hash under different pass filenames.
    # Keep one byte-identical frame per timestamp before feeding the temporal analyzer.
    unique_frames = []
    seen_frames = set()
    for item in ctx['frames']:
        key = (round(float(item['time_seconds']), 3), item['sha256'])
        if key in seen_frames:
            continue
        seen_frames.add(key)
        unique_frames.append(item)
    if len(unique_frames) < 3 or len(unique_frames) > 40:
        raise ROIWorkbenchError('verified_evidence_frame_count_out_of_range', 409)
    rows = []
    frame_size = None
    for item in unique_frames:
        size, digest = _verified_frame(data_root, jid, index, item['file_name'], item['sha256'])
        if frame_size is None:
            frame_size = size
        elif size != frame_size:
            raise ROIWorkbenchError('inconsistent_verified_frame_dimensions', 409)
        root = data_root / 'director_quality_evidence' / jid / ('seg_%02d' % index)
        raw = (root / item['file_name']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ROIWorkbenchError('evidence_frame_hash_mismatch', 409)
        rows.append({'time_seconds': item['time_seconds'], 'bytes': raw, 'sha256': digest})
    shot = next(x for x in (((jobs.get(jid) or {}).get('storyboard') or {}).get('shots') or [])
                if isinstance(x, dict) and x.get('shot_number') == index + 1)
    windows = _story_action_windows(shot, ctx['duration_seconds'])
    proposal = propose_motion_rois(
        rows,
        action_windows=windows,
        expected_video_sha256=ctx['video_sha256'],
        expected_frame_size=frame_size,
    )
    if not proposal.get('available') and proposal.get('error'):
        raise ROIWorkbenchError(str(proposal['error']), 422)
    return {
        'project_id': ctx['project_id'],
        'shot_id': ctx['shot_id'],
        'shot_number': ctx['shot_number'],
        'qa_status': ctx['qa_status'],
        'method': proposal.get('method'),
        'semantic_detection': False,
        'human_confirmation_required': True,
        'proposals': proposal.get('proposals') or [],
        'diagnostics': proposal.get('diagnostics') or {},
        'note': '这些框只代表局部画面变化，不代表识别出人物、手或道具；请人工确认后再纳入标注。',
    }
