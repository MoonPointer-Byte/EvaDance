"""DB-clock lease + monotonic fencing. No CREATE/ALTER or automatic owner assignment.

Publication holds the control row lock, so takeover and local publication cannot
race. XMP/network calls never hold that row lock. Legacy xc_jobs writers are
blocked by separately approved database triggers and a distinct service login.
"""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
import os
import re
import threading
import uuid

CURRENT=ContextVar('xmp_sync_lease',default=None)
CURSOR=ContextVar('xmp_sync_publication_cursor',default=None)

class LeaseLost(RuntimeError):pass


def connect():
    import pymysql
    from pymysql.cursors import DictCursor
    from backend.db import mysql_settings
    base=mysql_settings()
    user=os.getenv('XMP_SYNC_MYSQL_USER','').strip()
    password=os.getenv('XMP_SYNC_MYSQL_PASSWORD','')
    if not user or not password:raise LeaseLost('未配置独立XMP同步数据库账号')
    return pymysql.connect(host=base['host'],port=base['port'],database=base['database'],
                           user=user,password=password,charset='utf8mb4',cursorclass=DictCursor,
                           autocommit=False,connect_timeout=3,read_timeout=10,write_timeout=10)

class Controller:
    def __init__(self,connection_factory=connect):self.connection_factory=connection_factory
    @contextmanager
    def transaction(self):
        c=self.connection_factory()
        try:
            with c.cursor() as cur:
                cur.execute('SET SESSION innodb_lock_wait_timeout=5')
                yield cur
            c.commit()
        except BaseException:c.rollback();raise
        finally:c.close()
    @property
    def table(self):
        name=os.getenv('XMP_CONTROL_DATABASE','eva_xmp_control')
        if not re.fullmatch(r'[A-Za-z0-9_]{1,64}',name):raise LeaseLost('控制数据库名称无效')
        return f'`{name}`.xmp_sync_control'
    def read(self,cur,lock=False):
        cur.execute(f"SELECT *,lease_until>UTC_TIMESTAMP(6) AS live FROM {self.table} WHERE resource='xmp-sync'"+(' FOR UPDATE' if lock else ''))
        r=cur.fetchone()
        if not r:raise LeaseLost('租约控制行缺失；需要管理员初始化，服务不自动创建')
        return r
    def check_owner(self,node,host):
        with self.transaction() as cur:
            r=self.read(cur)
            if r['owner_node_id']!=node or r['owner_host']!=host:raise LeaseLost('不是指定的同步主机')
            from .broker_policy import data_root
            if str(data_root().resolve())!=r['owner_data_dir']:raise LeaseLost('不是管理员指定的统一索引/配额目录')
            cur.execute('SELECT SUBSTRING_INDEX(USER(),%s,1) AS login',('@',))
            if cur.fetchone()['login']!=r['writer_login']:raise LeaseLost('需要指定的独立服务数据库账号')
            return r
    def acquire(self,node,host,ttl=120,heartbeat=True):
        self.check_owner(node,host)
        holder=f'{node}:{os.getpid()}:{uuid.uuid4().hex}'
        with self.transaction() as cur:
            r=self.read(cur,True)
            if r['owner_node_id']!=node or r['owner_host']!=host or not r['enabled'] or r['gate_revision']!=1:raise LeaseLost('同步未被管理员启用或主机已切换')
            if r['live']:raise LeaseLost('指定主机已有有效同步租约；本次不重复执行')
            token=int(r['fencing_token'])+1
            cur.execute(f"UPDATE {self.table} SET holder_id=%s,fencing_token=%s,lease_until=TIMESTAMPADD(SECOND,%s,UTC_TIMESTAMP(6)),updated_at=UTC_TIMESTAMP(6) WHERE resource='xmp-sync'",(holder,token,ttl))
        lease=Lease(self,node,host,holder,token,ttl,r['writer_login'])
        if heartbeat:lease.start_heartbeat()
        return lease

class Lease:
    def __init__(self,controller,node,host,holder,token,ttl,writer_login):
        self.controller=controller;self.node=node;self.host=host;self.holder=holder;self.token=token;self.ttl=ttl;self.writer_login=writer_login
        self.stop=threading.Event();self.lost=threading.Event();self.thread=None
    def check(self,r):
        if self.lost.is_set() or not r['enabled'] or r['gate_revision']!=1 or not r['live'] or r['holder_id']!=self.holder or int(r['fencing_token'])!=self.token or r['owner_node_id']!=self.node or r['owner_host']!=self.host or r['writer_login']!=self.writer_login:
            self.lost.set();raise LeaseLost('同步租约失效；旧执行者禁止继续请求/写入')
    def assert_valid(self):
        with self.controller.transaction() as cur:self.check(self.controller.read(cur))
    def renew(self):
        with self.controller.transaction() as cur:
            self.check(self.controller.read(cur,True))
            cur.execute(f"UPDATE {self.controller.table} SET lease_until=TIMESTAMPADD(SECOND,%s,UTC_TIMESTAMP(6)),updated_at=UTC_TIMESTAMP(6) WHERE resource='xmp-sync'",(self.ttl,))
    def start_heartbeat(self):
        def run():
            while not self.stop.wait(min(30,self.ttl/3)):
                try:self.renew()
                except Exception:self.lost.set();return
        self.thread=threading.Thread(target=run,name='eva-xmp-lease-renew',daemon=True);self.thread.start()
    @contextmanager
    def scope(self):
        marker=CURRENT.set(self)
        try:yield self
        finally:CURRENT.reset(marker)
    def publish(self,callback):
        if CURSOR.get() is not None:return callback()
        with self.controller.transaction() as cur:
            self.check(self.controller.read(cur,True))
            cur.execute(f"UPDATE {self.controller.table} SET lease_until=TIMESTAMPADD(SECOND,%s,UTC_TIMESTAMP(6)),updated_at=UTC_TIMESTAMP(6) WHERE resource='xmp-sync'",(self.ttl,))
            cur.execute('SET @eva_xmp_holder=%s,@eva_xmp_fence=%s',(self.holder,self.token))
            mark=CURSOR.set(cur)
            try:return callback()
            finally:CURSOR.reset(mark)
    def execute(self,sql,args=()):
        def write():
            cur=CURSOR.get();cur.execute(sql,args);return cur.lastrowid or 0
        return self.publish(write)
    def watermark(self,scope):
        with self.controller.transaction() as cur:
            row=self.controller.read(cur)
            self.check(row)
            return row['updated_through'] if row['sync_scope']==scope else None
    def complete(self,job_sql,args,scope,through=None,prepare=lambda:None):
        def complete_in_transaction():
            cur=CURSOR.get();cur.execute(job_sql,args)
            if cur.rowcount!=1:raise LeaseLost('同步任务完成必须精确匹配一条记录')
            prepare()
            if through:
                cur.execute(f"UPDATE {self.controller.table} SET updated_through=IF(sync_scope=%s AND updated_through IS NOT NULL,GREATEST(updated_through,%s),%s),sync_scope=%s WHERE resource='xmp-sync'",(scope,through,through,scope))
        self.publish(complete_in_transaction)
    def close(self):
        self.stop.set()
        if self.thread:self.thread.join(timeout=12)
        with self.controller.transaction() as cur:
            cur.execute(f"UPDATE {self.controller.table} SET lease_until=UTC_TIMESTAMP(6),holder_id=NULL,updated_at=UTC_TIMESTAMP(6) WHERE resource='xmp-sync' AND holder_id=%s AND fencing_token=%s",(self.holder,self.token))


def controller():
    from .broker_policy import mode
    if mode() == 'legacy':
        from .legacy_owner import LegacyController
        return LegacyController()
    return Controller()
def active():
    lease=CURRENT.get()
    if lease is None:raise LeaseLost('同步写入没有租约上下文')
    return lease

def execute(sql,args=()):return active().execute(sql,args)
def publish(callback):return active().publish(callback)
