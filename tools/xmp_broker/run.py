"""Explicit local broker launcher, defaults to loopback:18000. Never starts production by import."""
from pathlib import Path
import argparse,json,os

def configure(values):
    required=('MYSQL_HOST','MYSQL_PORT','MYSQL_DATABASE','MYSQL_USER','MYSQL_PASSWORD','XMP_SYNC_MYSQL_USER','XMP_SYNC_MYSQL_PASSWORD','XMP_SERVICE_NODE_ID','XMP_BROKER_DATA_DIR')
    if any(values.get(k) is None or not str(values.get(k,'')).strip() for k in required):raise ValueError('独立Broker需要完整私有数据库/主机/目录配置')
    if values.get('EVA_ENV')!='production' or str(values.get('EVA_COOKIE_SECURE'))!='1':raise ValueError('Broker必须使用显式生产安全配置')
    if values['MYSQL_HOST'] not in ('127.0.0.1','localhost'):raise ValueError('指定Mac mini Broker只使用本机MySQL连接')
    if values['MYSQL_USER']==values['XMP_SYNC_MYSQL_USER'] or any(str(values[k]).lower()=='root' for k in ('MYSQL_USER','XMP_SYNC_MYSQL_USER')):raise ValueError('认证只读账号与同步账号必须分离，不能使用root')
    flag=str(values.get('XMP_SYNC_SCHEDULE_ENABLED','0'))
    if flag not in ('0','1'):raise ValueError('计划同步开关无效')
    # Never let shell/IDE/old-client DSNs override the approved private profile.
    for key in ('MYSQL_DSN','EVA_MYSQL_DSN','XMP_METADATA_BROKER_URL','EVA_UPDATER_ROOT','XMP_CLIENT_ID','XMP_CLIENT_SECRET'):os.environ.pop(key,None)
    os.environ.update({k:str(v) for k,v in values.items()})
    os.environ['XMP_SERVICE_MODE']='broker';os.environ['XMP_SYNC_SCHEDULE_ENABLED']=flag


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--config',type=Path,required=True);parser.add_argument('--port',type=int,default=18000)
    args=parser.parse_args()
    if args.port in (3306,5173,8000) or not 1024<=args.port<=65535:parser.error('请选择独立Broker端口（默认18000），不要覆盖现有业务端口')
    path=args.config.expanduser()
    if path.is_symlink() or path.stat().st_mode & 0o077:parser.error('配置文件必须为受控私有文件0600')
    values=json.loads(path.read_text())
    allowed={'MYSQL_HOST','MYSQL_PORT','MYSQL_DATABASE','MYSQL_USER','MYSQL_PASSWORD','EVA_COOKIE_SECURE','EVA_ENV','EVA_ALLOWED_ORIGINS','XMP_SERVICE_NODE_ID','XMP_CONTROL_DATABASE','XMP_SYNC_MYSQL_USER','XMP_SYNC_MYSQL_PASSWORD','XMP_BROKER_DATA_DIR','XMP_SYNC_SCHEDULE_ENABLED'}
    if set(values)-allowed:parser.error('配置包含未允许的字段')
    try:configure(values)
    except ValueError as exc:parser.error(str(exc))
    # Neutralize developer dotenv auto-loading inside shared DB helpers.
    import project_env
    project_env.load_dotenv=lambda *a,**kw:None
    import uvicorn
    uvicorn.run('backend.plugins.tools_xmp_creative.broker_app:create_app',factory=True,host='127.0.0.1',port=args.port,
                proxy_headers=True,forwarded_allow_ips='127.0.0.1',access_log=False)

if __name__=='__main__':main()
