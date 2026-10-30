"""Explicit page-only fallback: public CDN bytes, no company API or browser credentials.

A receipt binds the visible row, owner and downloaded bytes for a short time.
It does NOT attest company namespace / folder ACL and is never auto-skip evidence.
"""
from __future__ import annotations
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from .material_identity import asset_key, canonical_url

CDN = 'xmp-material-cns.mobvista.com'
MAX_BYTES = 1024 ** 3
MAX_PREPARE_SECONDS = 1800
TTL = 7200
CACHE_TTL = 7 * 86400


def validate_candidate(item):
    url = canonical_url(item.get('video_url'))
    parsed = urlsplit(url or '')
    if parsed.scheme != 'https' or parsed.hostname != CDN or parsed.port not in (None, 443):
        raise ValueError('页面取片仅支持已验证的 XMP CDN HTTPS 地址；请使用官方元数据查询')
    if not re.fullmatch(r'/video/[a-fA-F0-9]{2}/[a-fA-F0-9]{32}\.(mp4|mov|mkv|webm|m4v|avi)', parsed.path):
        raise ValueError('视频地址不符合已知 XMP CDN 路径，不能推测提交')
    source = urlsplit(str(item.get('source_page_url') or ''))
    if source.scheme != 'https' or source.hostname != 'xmp.mobvista.com':
        raise ValueError('缺少 XMP 页面来源，请重新抓取选中行')
    lid = str(item.get('local_id') or '')
    name = str(item.get('original_filename') or '').strip()
    if not re.fullmatch(r'[1-9][0-9]{0,19}', lid) or not name or len(name) > 500:
        raise ValueError('页面素材缺少 Local ID 或原始文件名')
    expected = None
    if item.get('url_source') == 'cover_candidate':
        cover = urlsplit(str(item.get('cover_url') or ''))
        match = re.fullmatch(r'/video_cover(?:_multi)?/([a-fA-F0-9]{32})/[^/]+', cover.path)
        if cover.scheme != 'https' or cover.hostname != CDN or not match:
            raise ValueError('封面来源无法核验')
        expected = match[1].lower()
        if parsed.path.split('/')[-1].split('.')[0].lower() != expected or parsed.path.split('/')[2].lower() != expected[:2]:
            raise ValueError('封面和视频候选路径不一致')
    elif item.get('url_source') == 'preview_player':
        evidence = item.get('preview_evidence') or {}
        if (evidence.get('local_id') != lid or canonical_url(evidence.get('video_src')) != url
                or evidence.get('source_page_url') != item.get('source_page_url')
                or evidence.get('binding') not in ('fresh_drawer_local_id_current_src','fresh_drawer_local_id_src')):
            raise ValueError('预览播放器与 Local ID 的页面证据缺失，请重新抓取')
    elif item.get('url_source') != 'row_url':
        raise ValueError('缺少行内视频地址来源')
    return url, lid, name, expected


def check_link(item, *, session=None):
    """Reachability only. Even HTTP 200 plus video MIME is NOT content identity."""
    url, _, _, _ = validate_candidate(item)
    if session is None:
        from backend.integrations.direct_session import direct_session
        session = direct_session()
    with session.head(url, allow_redirects=False, timeout=(10, 15)) as response:
        status, headers = response.status_code, {k.lower():v for k,v in response.headers.items()}
    sampled = 0
    if status in (405, 501):
        with session.get(url, headers={'Range':'bytes=0-1023'}, stream=True,
                         allow_redirects=False, timeout=(10, 15)) as response:
            status, headers = response.status_code, {k.lower():v for k,v in response.headers.items()}
            # Server ignoring Range cannot cause a full download: consume at most 1024 bytes.
            if status in (200, 206): sampled = len(next(response.iter_content(1024), b''))
    content_type = str(headers.get('content-type', '')).lower()
    accessible = status in (200, 206) and not any(x in content_type for x in ('html', 'json'))
    return dict(accessible=accessible, http_status=status, sampled_bytes=sampled,
                content_identity_verified=False, url_source=item.get('url_source'),
                content_length=headers.get('content-length'), etag=headers.get('etag'),
                note='仅检查地址可访问；未证明视频内容身份，未调用模型')


def retain_cache(folder):
    """Startup retention only; reuse still verifies SHA256 and fresh CDN validators."""
    try:
        folder=Path(folder)
        if folder.is_symlink() or not re.fullmatch(r'page_material_[a-f0-9]{48}',folder.name): return False
        path=folder/'receipt.json'
        if path.is_symlink(): return False
        receipt=json.loads(path.read_text())
        video=folder/receipt['filename']
        return (0<=time.time()-receipt['created']<CACHE_TTL and not video.is_symlink()
                and video.parent.resolve()==folder.resolve() and video.is_file())
    except (ValueError,KeyError,TypeError,OSError): return False


def reuse_cached(item, owner, root, *, session=None):
    """Same owner + exact row + strong remote MD5 ETag + intact local SHA256.

    This reuses bytes, not review outcomes, and never upgrades page evidence to official.
    Old receipts may outlive submission TTL, but are never accepted without fresh checks.
    """
    url, lid, name, expected = validate_candidate(item)
    candidates = []
    for path in Path(root).glob('page_material_*/receipt.json'):
        if path.is_symlink() or path.parent.is_symlink(): continue
        try:
            receipt=json.loads(path.read_text());record=receipt['record']
            if receipt['owner']!=owner or not 0<=time.time()-receipt['created']<CACHE_TTL: continue
            if any(record.get(k)!=v for k,v in [('local_id',lid),('original_filename',name),('video_url',url)]): continue
            video=path.parent/receipt['filename']
            if video.is_symlink() or video.parent.resolve()!=path.parent.resolve() or not video.is_file(): continue
            if expected and record.get('md5_file_id')!=expected: continue
            candidates.append((receipt,video))
        except (ValueError, KeyError, TypeError, OSError): continue
    if not candidates: return None
    live=check_link(item,session=session)
    etag=str(live.get('etag') or '').strip('"').lower()
    for receipt,video in candidates:
        if not live['accessible'] or etag!=receipt['record'].get('md5_file_id') or not re.fullmatch('[a-f0-9]{32}',etag): continue
        if str(video.stat().st_size)!=str(live.get('content_length')): continue
        with video.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=receipt['sha256']: continue
        token=secrets.token_hex(24);folder=Path(root)/('page_material_'+token)
        folder.mkdir(mode=0o700)
        try:
            shutil.copy2(video,folder/video.name)
            record=dict(receipt['record'],page_receipt=token,url_source=item['url_source'],
                        preview_evidence=item.get('preview_evidence'),cache_reused=True,
                        folder_name=item.get('folder_name') or receipt['record'].get('folder_name'))
            updated=dict(receipt,record=record,created=time.time(),cache_origin=receipt['record']['page_receipt'])
            target=folder/'receipt.json';target.write_text(json.dumps(updated,ensure_ascii=False));target.chmod(0o600)
            return record
        except Exception:
            shutil.rmtree(folder,ignore_errors=True);raise
    return None


def prepare(item, owner, root, ffprobe, *, session=None, progress=None):
    if owner is None: raise ValueError('请登录 EVA 后核验页面素材')
    url, lid, name, expected = validate_candidate(item)
    if session is None:
        from backend.integrations.direct_session import direct_session
        session = direct_session()
    cached = reuse_cached(item, owner, root, session=session)
    if cached:
        if progress: progress(0, 0, 'cache_reused')
        return cached
    token = secrets.token_hex(24)
    folder = Path(root) / ('page_material_' + token)
    folder.mkdir(parents=True, mode=0o700)
    video = folder / ('video' + Path(urlsplit(url).path).suffix)
    md5, sha, size, started = hashlib.md5(), hashlib.sha256(), 0, time.monotonic()
    try:
        # Redirects and browser cookies are deliberately absent: this is only public CDN access.
        with session.get(url, stream=True, allow_redirects=False, timeout=(10, 30)) as response:
            if response.status_code != 200: raise ValueError(f'候选视频下载失败 HTTP {response.status_code}；未提交审核')
            ct = response.headers.get('Content-Type', '').lower()
            if 'html' in ct or 'json' in ct: raise ValueError('候选地址返回网页或错误信息，不是视频')
            try: total = int(response.headers.get('Content-Length') or 0)
            except (TypeError, ValueError): total = 0
            if total > MAX_BYTES: raise ValueError('视频超过 1 GB 取片上限，请改用本地视频上传')
            if progress: progress(0, total, 'downloading')
            with video.open('xb') as stream:
                for chunk in response.iter_content(256 * 1024):
                    if not chunk: continue
                    size += len(chunk)
                    if size > MAX_BYTES or time.monotonic() - started > MAX_PREPARE_SECONDS: raise ValueError('取片超过 1 GB 或 30 分钟限制，请改用本地视频上传')
                    md5.update(chunk); sha.update(chunk); stream.write(chunk)
                    if progress: progress(size, total, 'downloading')
        if size < 1024: raise ValueError('视频内容过小，不能开审')
        if progress: progress(size, size, 'checking')
        if expected and md5.hexdigest() != expected:
            raise ValueError('实际视频 MD5 与封面路径不一致，不能确认对应素材；请使用官方元数据查询')
        probe = subprocess.run([str(ffprobe), '-v', 'error', '-show_entries', 'stream=codec_type:format=duration', '-of', 'json', str(video)], capture_output=True, text=True, timeout=30, check=True)
        info = json.loads(probe.stdout)
        if not any(s.get('codec_type') == 'video' for s in info.get('streams', [])) or float(info.get('format', {}).get('duration') or 0) <= 0:
            raise ValueError('下载内容无法解析为有效视频')
        record = dict(platform='xmp', local_id=lid, material_id=None, original_filename=name,
                      video_url=url, md5_file_id=md5.hexdigest(), metadata_scope=f'page-only:{owner}',
                      metadata_source='xmp_page_verified', identity_status='page_observed',
                      url_source=item['url_source'], source_page_url=item['source_page_url'],
                      cover_url=item.get('cover_url'), preview_evidence=item.get('preview_evidence'), folder_name=item.get('folder_name'), url_status='ready', page_receipt=token,
                      identity_note='当前页面关联；视频字节已核验，未获得公司命名空间确认，不自动跳过历史')
        record['asset_key'] = asset_key(record)
        receipt = dict(owner=owner, created=time.time(), sha256=sha.hexdigest(), filename=video.name, record=record)
        (folder / 'receipt.json').write_text(json.dumps(receipt, ensure_ascii=False))
        (folder / 'receipt.json').chmod(0o600)
        return record
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)  # only this newly created attempt
        raise


def validate_receipts(items, owner, root):
    verified, prepared = [], {}
    for item in items:
        token = str(item.get('page_receipt') or '')
        if not re.fullmatch(r'[a-f0-9]{48}', token): raise ValueError('页面素材核验凭证缺失，请重新核验')
        folder = Path(root) / ('page_material_' + token)
        try:
            receipt = json.loads((folder / 'receipt.json').read_text())
            record = receipt['record']
            if owner is None or receipt['owner'] != owner or not 0 <= time.time() - receipt['created'] < TTL: raise ValueError()
            for field in ('local_id', 'original_filename', 'video_url', 'md5_file_id', 'metadata_scope', 'asset_key'):
                if item.get(field) != record[field]: raise ValueError()
            video = folder / receipt['filename']
            if video.is_symlink() or video.parent.resolve() != folder.resolve(): raise ValueError()
            with video.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != receipt['sha256']: raise ValueError()
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError('页面素材核验已过期或内容变化，请重新核验后确认') from None
        verified.append(record)
        prepared[canonical_url(record['video_url'])] = str(video.resolve())
    return verified, prepared
