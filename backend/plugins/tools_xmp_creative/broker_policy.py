"""Explicit broker role. Environment configuration never creates database objects."""
from __future__ import annotations
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import HTTPException


def mode():
    value=os.getenv('XMP_SERVICE_MODE','').strip().lower()
    if not value:
        return 'client' if os.getenv('XMP_METADATA_BROKER_URL') or os.getenv('EVA_UPDATER_ROOT') else 'disabled'
    if value not in {'broker','client','disabled','legacy'}:raise RuntimeError('XMP_SERVICE_MODE must be broker/client/disabled/legacy')
    return value


def node():
    value=os.getenv('XMP_SERVICE_NODE_ID','').strip()
    if not value or len(value)>128 or not value.isascii():raise RuntimeError('指定素材主机需要稳定的XMP_SERVICE_NODE_ID')
    return value


def host():return socket.gethostname().lower().rstrip('.')


def data_root():
    path=os.getenv('XMP_BROKER_DATA_DIR','').strip()
    if path:
        selected=Path(path).expanduser()
        if not selected.is_absolute():raise RuntimeError('XMP_BROKER_DATA_DIR必须是绝对路径')
    else:
        from backend.paths import PROJECT_ROOT
        selected=PROJECT_ROOT/'data/tools/xmp-creative'
    return selected


def require_owner():
    if mode()=='legacy':
        from .legacy_owner import require_legacy_owner
        return require_legacy_owner()
    if mode()!='broker':raise HTTPException(503,'当前客户端不是管理员指定的素材服务；不会直接调用公司XMP API')
    from .sync_lease import controller
    try:controller().check_owner(node(),host())
    except Exception as exc:raise HTTPException(503,'素材服务主机/租约配置未验收，禁止调用公司API') from exc


def broker_url():
    value=os.getenv('XMP_METADATA_BROKER_URL','').strip().rstrip('/')
    u=urlsplit(value)
    if not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/'):
        raise HTTPException(503,'Broker地址必须为不含凭证和路径的HTTPS服务根地址')
    loopback=u.hostname in {'localhost','127.0.0.1','::1'}
    test_http=loopback and os.getenv('XMP_BROKER_TEST_HTTP_LOOPBACK')=='1' and os.getenv('EVA_ENV')!='production'
    if u.scheme!='https' and not(u.scheme=='http' and test_http):raise HTTPException(503,'跨主机Broker必须使用可信HTTPS；不会降级发送会话Cookie')
    ca=os.getenv('XMP_BROKER_CA_FILE','').strip()
    if ca and not Path(ca).is_file():raise HTTPException(503,'Broker CA文件不存在')
    return value,ca or True


def check_origin(origin):
    if not origin:return  # Non-browser server-to-server requests still require a valid session.
    from backend.auth.origins import configured_origins
    if origin not in configured_origins():raise HTTPException(403,'素材查询请求来源未明确授权')
