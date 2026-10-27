"""Bounded, owner-scoped page-video preparation; never submits a model job.

Short polling requests survive slow CDN downloads. State is local to this backend
process; after restart a missing handle explicitly requires preparation again.
"""
from __future__ import annotations

import copy
import hashlib
import json
import secrets
import threading
import time
from pathlib import Path

from . import page_materials

_lock = threading.RLock()
_jobs = {}
MAX_ACTIVE = 2
MAX_RECORDS = 128


def _view(job):
    return copy.deepcopy({k: v for k, v in job.items() if k not in ('owner', 'root', 'fingerprint', 'created')})


def _prune(now):
    for key, job in list(_jobs.items()):
        if job['state'] != 'pending' and now - job['created'] >= page_materials.TTL:
            del _jobs[key]
    terminal = sorted((j for j in _jobs.values() if j['state'] != 'pending'), key=lambda j: j['created'])
    while len(_jobs) >= MAX_RECORDS and terminal:
        del _jobs[terminal.pop(0)['preparation_id']]


def begin(item, owner, root, ffprobe):
    if owner is None: raise ValueError('请登录 EVA 后核验页面素材')
    page_materials.validate_candidate(item)
    item = copy.deepcopy(item)
    root = str(Path(root).resolve())
    # Observation timestamps change on recapture; immutable binding must not.
    binding = copy.deepcopy(item)
    binding.pop('observed_at', None)
    if isinstance(binding.get('preview_evidence'), dict):
        binding['preview_evidence'].pop('observed_at', None)
    fingerprint = hashlib.sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    with _lock:
        _prune(time.monotonic())
        for job in _jobs.values():
            if (job['owner'], job['root'], job['fingerprint']) == (owner, root, fingerprint) and job['state'] in ('pending', 'ready'):
                return _view(job)
        if sum(j['state'] == 'pending' for j in _jobs.values()) >= MAX_ACTIVE:
            raise ValueError('当前已有两个视频正在取片核验，请等待完成后再试；未提交审核')
        token = secrets.token_hex(24)
        job = dict(preparation_id=token, owner=owner, root=root, fingerprint=fingerprint,
                   created=time.monotonic(), state='pending', phase='connecting', received_bytes=0,
                   total_bytes=0, max_seconds=page_materials.MAX_PREPARE_SECONDS, ok=True)
        _jobs[token] = job

        def progress(received, total, phase):
            with _lock:
                job.update(received_bytes=received, total_bytes=total, phase=phase)

        def run():
            try:
                record = page_materials.prepare(item, owner, root, ffprobe, progress=progress)
                with _lock: job.update(state='ready', phase='complete', item=record)
            except Exception as exc:
                # Public CDN only. Never include a request URL/query in network errors.
                message = str(exc) if isinstance(exc, ValueError) else f'视频取片核验失败（{type(exc).__name__}），未提交审核'
                with _lock: job.update(state='failed', phase='failed', error=message[:500])

        try:
            threading.Thread(target=run, name='video-page-prepare', daemon=True).start()
        except Exception:
            del _jobs[token]
            raise
        return _view(job)


def lookup(token, owner, root):
    with _lock:
        _prune(time.monotonic())
        job = _jobs.get(str(token))
        if owner is None or not job or job['owner'] != owner or job['root'] != str(Path(root).resolve()):
            raise ValueError('核验记录不存在、已过期或服务已重启，请重新核验；未提交审核')
        return _view(job)
