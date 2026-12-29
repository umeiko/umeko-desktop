"""The existing desktop tool's session-bound Widget RPC and push channel."""
from __future__ import annotations
import copy, hashlib, json, os, re, time
from collections import OrderedDict, deque
from pathlib import Path
from .pi_sessions import is_stopping
from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from .workbench import allowed_widget


WIDGET_REPLY_WAIT_MS = 10_000


class WidgetChannel(QObject):
    def __init__(self, manager):
        super().__init__(manager)
        self.m=manager;self.b=manager.b;self.calls=OrderedDict();self.management={}
        self.call_replies = {}
        self.states=OrderedDict();self.current={'token':'','key':'','snapshot':{},'messages':[],'sequence':0};self.rates={}
        self._flush_timer=QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(0)
        self._flush_timer.timeout.connect(self.flush)
        manager.response.connect(self.response);manager.managed.connect(self.managed)
        manager.sessionChanged.connect(self.bind)
        pool=getattr(self.b,'_pool',None)
        if pool:pool.event.connect(self.pi_event)

    @property
    def token(self):return self.current['token']
    @property
    def key(self):return self.current['key']
    @property
    def messages(self):return self.current['messages']
    @property
    def sequence(self):return self.current['sequence']

    @staticmethod
    def workspace(value):return os.path.normcase(os.path.abspath(value)) if value else ''

    def snapshot(self,record):
        remote_ws = self.b._remote_project_for_workspace(record.workspace) if hasattr(self.b, '_remote_project_for_workspace') else None
        return {'token':record.key,'id':record.id,'workspace':record.workspace,'title':record.title,'busy':record.busy,
            'messages':[{'role':row.get('role',''),'text':row.get('text','')[:2000]} for row in getattr(record,'messages',[])[-8:]],
            **({'remoteWorkspace':remote_ws} if remote_ws else {})}

    def log_path(self,state=None):
        state=state or self.current
        return self.m.root/'messages'/(hashlib.sha256(state['key'].encode()).hexdigest()+'.json')

    def remember(self,record):
        snapshot=self.snapshot(record);key=record.id or 'draft:'+record.key
        state=self.states.get(record.key)
        if state is None:
            state=next((value for value in self.states.values() if value['key']==key and self.workspace(value['snapshot'].get('workspace'))==self.workspace(record.workspace)),None)
        if state is None:
            state={'token':record.key,'key':key,'snapshot':snapshot,'messages':[],'sequence':0}
            try:
                path=self.log_path(state)
                if path.stat().st_size<=2*1024*1024:
                    value=json.loads(path.read_text(encoding='utf-8'));rows=value['messages'];sequence=value['sequence']
                    if not isinstance(rows,list) or type(sequence) is not int or any(not isinstance(row,dict) or type(row.get('sequence')) is not int or not isinstance(row.get('widgetId'),str) for row in rows):raise ValueError('Invalid Widget message history')
                    for row in rows:
                        if row.get('delivery') in ('pending','sending','queued'):row['delivery']='interrupted'
                    state['messages']=rows;state['sequence']=sequence
            except (OSError,ValueError,KeyError,TypeError):pass
        changed=state['key']!=key
        if self.workspace(state['snapshot'].get('workspace'))!=self.workspace(record.workspace):
            for row in state['messages']:
                if row['delivery'] in ('pending','sending','queued'):row.update(delivery='cancelled',error='目标聊天的工作目录已改变')
            changed=True
        if state['token']!=record.key:
            for row in state['messages']:
                if row['delivery'] in ('sending','queued'):row['delivery']='interrupted'
            changed=True
        state.update(token=record.key,key=key,snapshot=snapshot)
        self.states[record.key]=state;self.states.move_to_end(record.key)
        while len(self.states)>128:
            candidate=next((token for token,value in self.states.items() if value is not self.current and value is not state and not any(row['delivery'] in ('pending','sending','queued') for row in value['messages']) and not any(item['token']==token and item['status']=='running' for item in self.calls.values())),None)
            if candidate is None:break
            self.states.pop(candidate)
        if changed:self.save(state)
        return state

    def bind(self):
        if self.m.closed:return
        self.current=self.remember(self.b._view)
        self._flush_timer.start()

    def save(self,state=None):
        state=state or self.current
        try:
            path=self.log_path(state);path.parent.mkdir(parents=True,exist_ok=True)
            state['messages']=state['messages'][-100:]
            while state['messages'] and len(json.dumps(state['messages'],ensure_ascii=False).encode('utf-8'))>1024*1024:state['messages'].pop(0)
            temporary=path.with_suffix('.tmp');temporary.write_text(json.dumps({'sequence':state['sequence'],'messages':state['messages']},ensure_ascii=False),encoding='utf-8');temporary.replace(path)
        except OSError:self.b.toast.emit('Widget 消息记录保存失败')

    def require(self, identifier, active=False, caller=None):
        if identifier not in self.m.entries:raise ValueError('Widget ID 不存在')
        if active and (not self.m.enabled(identifier) or not (
                self.m.session_enabled_for(identifier, caller) if caller and caller is not self.b._view
                else self.m.session_enabled(identifier))):raise ValueError('请先在当前会话激活该 Widget')
        return self.m.entries[identifier]

    def document(self,identifier):
        entry=self.require(identifier);root=self.m.path(identifier).resolve()
        name=entry.get('agent',{}).get('document','');path=(root/name).resolve()
        if not name or not path.is_relative_to(root) or not path.is_file() or path.stat().st_size>65536:raise ValueError('Widget 缺少可读取的 Agent 使用文档，请更新插件包')
        return path

    def direct_tools(self, caller):
        target = caller or self.b._view
        by_widget = {}
        for tool in self.m.widget_tools.active(target):
            identifier = tool['widget']
            if self.m.application(identifier) or target is self.b._view:
                by_widget.setdefault(identifier, []).append(tool['name'])
        return by_widget

    def list(self,active_only=False,caller=None):
        rows=[]
        direct = self.direct_tools(caller)
        for entry in self.m.rows:
            identifier=entry['id'];application=self.m.application(identifier)
            if not allowed_widget(caller or self.b._view, identifier):continue
            active=entry['enabled'] and (application or entry['sessionEnabled'] and (caller is None or caller is self.b._view))
            if active_only and not active:continue
            try:document=str(self.document(identifier))
            except ValueError:document=''
            rows.append({'id':identifier,'name':entry['name'],'version':entry['version'],'summary':entry.get('summary',''),
                'builtin':bool(entry.get('builtin')),'lifecycle':entry['lifecycle'],'enabled':entry['enabled'],'active':active,'open':self.m._page==identifier and (caller is None or caller is self.b._view),'running':entry['running'],'starting':entry['starting'],
                'hotReload':entry.get('hotReload',False),'uiRevision':entry.get('uiRevision',0),'reloadError':entry.get('reloadError',''),'pageType':entry.get('pageType','qml'),
                'document':document,'methods':list(entry.get('agent',{}).get('methods',{})),
                'directTools':direct.get(identifier, [])})
        return rows

    def _validate_agent_output_path(self, raw_path, target, *, require_zip=False):
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError('path 必须是本机绝对路径')
        text = raw_path.strip()
        if text.startswith('\\\\') or text.startswith('//'):
            raise ValueError('不支持网络共享路径（UNC）')
        path = Path(text).expanduser()
        if path.drive.startswith('\\\\') or path.drive.startswith('//'):
            raise ValueError('不支持网络共享路径（UNC）')
        if not path.is_absolute():
            raise ValueError('path 必须是本机绝对路径')
        if require_zip and path.suffix.lower() != '.zip':
            raise ValueError('导出目标路径必须以 .zip 结尾')
        try:
            resolved = self.m._resolve_output_path(path)
            app_root = self.b.root.resolve(strict=True)
            store_root = self.b.store.directory.resolve()
        except OSError as error:
            raise ValueError('无法校验目标路径安全性') from error
        for protected in (app_root, store_root):
            if resolved == protected or resolved.is_relative_to(protected):
                raise ValueError('不能写入应用安装目录或配置目录内部')
        sandbox = getattr(self.b, 'windowsSandbox', None)
        if sandbox is not None and sandbox.state.get('enabled'):
            ws = getattr(target, 'workspace', '') or ''
            if not ws:
                raise ValueError('Windows 沙箱模式下需要有效工作区才能导出或创建脚手架')
            try:
                ws_root = Path(ws).resolve(strict=True)
            except OSError as error:
                raise ValueError('当前会话工作区不可用') from error
            if resolved != ws_root and not resolved.is_relative_to(ws_root):
                raise ValueError('Windows 沙箱模式下，路径必须位于当前会话工作区内')
        return path

    def sdk_path(self):
        for relative in ('desktop-plugin-resources/umeko-plugin-sdk.zip','build/desktop-plugin-resources/umeko-plugin-sdk.zip'):
            path=self.b.root/relative
            if path.is_file():return path.resolve()
        raise ValueError('Widget SDK 资源缺失，请重新构建插件开发资源')

    def execute(self,operation,args,caller,control,*,reply=None):
        target=caller or self.b._view
        name=operation.removeprefix('widgets.')
        identifier=args.get('id','')
        if getattr(target, 'workbench', None) and (
                (identifier and not allowed_widget(target, identifier))
                or name not in ('list','status','docs','messages','result','call','activate','open','close','resource')):
            raise ValueError('该工作台未开放此 Widget 操作')
        if target is not self.b._view and name not in ('list','resource','messages','result','status') and not (name in ('docs','call') and self.m.application(identifier)):
            raise ValueError('会话级 Widget 接口绑定当前显示的主会话，请切回该会话后调用')
        state=self.remember(target)
        if name=='list':return {'widgets':self.list(bool(args.get('activeOnly',False)),target),'sessionId':target.id}
        if name=='status':
            if identifier:
                return {'widget':self.m.reload_status(identifier)}
            return {'widgets':[self.m.reload_status(k) for k in sorted(self.m.entries) if allowed_widget(target, k)]}
        if name=='resource':return {'path':str(self.sdk_path())}
        if name=='docs':
            entry=self.require(identifier);path=self.document(identifier)
            return {'id':identifier,'summary':entry['summary'],'lifecycle':entry.get('lifecycle','session'),'document':{'path':str(path),'text':path.read_text(encoding='utf-8-sig')},
                    'methods':entry.get('agent',{}).get('methods',{}),
                    'directTools':self.direct_tools(target).get(identifier, []),
                    'callOperation':'widgets.call','resultOperation':'widgets.result','updatesOperation':'widgets.messages'}
        if name=='messages':
            if identifier:self.require(identifier)
            after=args.get('after',0);limit=args.get('limit',50)
            if type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=100:raise ValueError('after >= 0；limit 必须为 1–100')
            rows=[row for row in state['messages'] if row['sequence']>after and (not identifier or row['widgetId']==identifier)]
            page=rows[:limit]
            return {'updates':copy.deepcopy(page),'nextCursor':page[-1]['sequence'] if page else max(after,state['sequence']),'hasMore':len(rows)>limit,
                    'historyTruncated':bool(state['messages'] and after<state['messages'][0]['sequence']-1)}
        if name=='result':
            request=args.get('requestId');item=self.calls.get(request)
            same_chat=item and item['session'].get('id') and not item['session']['id'].startswith('pending-') and item['session']['id']==target.id and self.workspace(item['session'].get('workspace'))==self.workspace(target.workspace)
            if not item or item['token']!=target.key and not same_chat:raise ValueError('该 Widget 请求不存在或不属于当前会话')
            return self.call_result(request, state)
        if name=='import':
            path=Path(args.get('path','')).expanduser()
            if not path.is_file():raise ValueError('请选择存在的 Widget ZIP')
            token=self.m.importZip(QUrl.fromLocalFile(str(path.resolve())).toString())
        elif name=='config':
            self.require(identifier);config=args.get('config')
            if not isinstance(config,dict):raise ValueError('config 必须为 JSON 对象')
            token=self.m.saveConfig(identifier,json.dumps(config,ensure_ascii=False))
        elif name=='call':
            entry=self.require(identifier,True,target);method=args.get('method');arguments=args.get('arguments',{});timeout=args.get('timeoutMs',20000)
            if not isinstance(arguments,dict) or len(json.dumps(arguments))>65536:raise ValueError('arguments 必须为最多 64 KiB 的 JSON 对象')
            if method not in entry.get('agent',{}).get('methods',{}):raise ValueError('该方法未在 Widget 的 Agent 接口中公开，请先调用 widgets.docs')
            global_tools = [t for t in self.m.widget_tools.declarations(identifier)
                            if t['scope'] == 'global' and t['method'] == method]
            if global_tools and not any(t in global_tools for t in self.m.widget_tools.active(target)):
                raise ValueError('当前会话没有该 Widget 工具的权限。')
            if type(timeout) is not int or not 1000<=timeout<=120000:raise ValueError('timeoutMs 必须为 1000–120000')
            while len(self.calls)>=64:
                old=next((key for key,value in self.calls.items() if value['status']!='running'),None)
                if old is None:raise ValueError('Widget 待完成请求过多，请稍后重试')
                self.calls.pop(old)
            snapshot=self.snapshot(target)
            token=self.m.call_for(identifier,method,json.dumps(arguments,ensure_ascii=False),agent=True,timeout_ms=timeout,session=snapshot)
            if not token:raise ValueError('Widget 当前无法接受调用')
            job=control._new_job(operation,'running')
            control.jobs[job]['widgetSession']=target.key
            control.jobs[job]['widgetSessionId']=target.id;control.jobs[job]['widgetWorkspace']=target.workspace
            self.calls[token]={'id':identifier,'method':method,'token':target.key,'session':{key:snapshot[key] for key in ('token','id','workspace')},'status':'running','jobId':job,'control':control}
            accepted = {'status':'accepted','requestId':token,'jobId':job,'resultOperation':'widgets.result'}
            if reply is None:
                return accepted
            wait_ms = min(WIDGET_REPLY_WAIT_MS, timeout)
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.call_replies[token] = (reply, accepted, state, timer)
            timer.timeout.connect(lambda: self.finish_call_reply(token))
            timer.start(wait_ms)
            return None
        elif name in ('enable','activate'):
            self.require(identifier);value=args.get('enabled')
            if type(value) is not bool:raise ValueError('enabled 必须是布尔值')
            if name=='enable':self.m.setEnabled(identifier,value)
            else:self.m.setSessionEnabled(identifier,value)
            actual=self.m.enabled(identifier) if name=='enable' else self.m.session_enabled(identifier)
            if actual!=value:raise ValueError(self.m.status or 'Widget 设置未能保存')
            return {'status':'applied','id':identifier,'enabled':value}
        elif name=='open':
            self.require(identifier,True)
            if not self.m.openPage(identifier):raise ValueError('该 Widget 没有可打开的页面')
            return {'status':'applied','id':identifier}
        elif name=='close':self.m.closePage();return {'status':'applied'}
        elif name=='uninstall':
            self.require(identifier)
            if not self.m.uninstall(identifier):raise ValueError('不能卸载内置 Widget，或当前正在管理插件')
            return {'status':'applied'}
        elif name=='hotReload':
            self.require(identifier);value=args.get('enabled')
            if type(value) is not bool:raise ValueError('enabled 必须是布尔值')
            if not self.m.setHotReload(identifier,value):raise ValueError(self.m.status or '内置 Widget 不支持热重载')
            return {'status':'applied','id':identifier,'hotReload':self.m.hot_reload_enabled(identifier),'packageDir':str(self.m.path(identifier))}
        elif name=='reload':
            self.require(identifier);mode=args.get('mode','auto')
            result=self.m.reload_widget(identifier,mode=mode)
            if not result.get('ok'):raise ValueError(result.get('error','Widget 重载失败'))
            return {'status':'applied',**result}
        elif name=='export':
            self.require(identifier)
            path=self._validate_agent_output_path(args.get('path',''),target,require_zip=True)
            exported=self.m.export_package(identifier,path,overwrite=False)
            return {'status':'applied','id':identifier,'version':exported['manifest']['version'],'path':exported['path'],'files':exported['files'],'size':exported['size']}
        elif name=='scaffold':
            path=self._validate_agent_output_path(args.get('path',''),target,require_zip=False)
            if self.m.is_builtin(identifier):raise ValueError('不能使用内置 Widget ID')
            import sys
            sdk=str(self.b.root/'plugin-runtime')
            if sdk not in sys.path:sys.path.insert(0,sdk)
            from umeko_plugin_sdk.packages import scaffold_widget
            created=scaffold_widget(path,identifier,name=args.get('name',''),ui=args.get('ui','qml'),lifecycle=args.get('lifecycle','session'))
            return {'status':'applied','id':created['manifest']['id'],'version':created['manifest']['version'],'path':created['path']}
        elif name=='exportSdk':
            path=Path(args.get('path','')).expanduser()
            if not path.is_absolute():raise ValueError('path 必须是本机绝对路径')
            if not self.m.exportSdk(QUrl.fromLocalFile(str(path)).toString()):raise ValueError('无法导出 Widget SDK')
            return {'status':'applied','path':str(path)}
        else:raise ValueError('未知 Widget 操作')
        if not token:raise ValueError('Widget 管理正在进行，请稍后重试')
        job=control._new_job(operation,'running');control.jobs[job].update(widgetSession=target.key,widgetSessionId=target.id,widgetWorkspace=target.workspace);self.management[token]=(control,job)
        return {'status':'accepted','jobId':job}

    def call_result(self, request, state):
        item = self.calls[request]
        fields = {key: value for key, value in item.items() if key not in ('token', 'control', 'session')}
        updates = [row for row in state['messages'] if row['requestId'] == request and row['widgetId'] == item['id']]
        return copy.deepcopy({**fields, 'requestId': request, 'updates': updates})

    def take_call_reply(self, request):
        pending = self.call_replies.pop(request, None)
        if pending is not None:
            _, _, _, timer = pending
            timer.stop()
            timer.deleteLater()
        return pending

    def finish_call_reply(self, request):
        pending = self.take_call_reply(request)
        if pending is not None:
            reply, accepted, state, _ = pending
            # The first callback dispatched by Qt consumes the pending reply.
            ready = self.calls[request]['status'] != 'running'
            reply(self.call_result(request, state) if ready else accepted)

    def discard_call_replies(self, session_key=None):
        for request in list(self.call_replies):
            if session_key is None or self.calls[request]['token'] == session_key:
                self.take_call_reply(request)

    def response(self,request,value):
        item=self.calls.get(request)
        if not item or item['status']!='running':return
        if len(json.dumps(value,ensure_ascii=False).encode('utf-8'))>524288:value={'ok':False,'error':'Widget 返回超过 512 KiB，请通过工作区文件提供大型结果'}
        item.update(status='completed' if value.get('ok') else 'failed',result=copy.deepcopy(value))
        item['control']._finish(item['jobId'],copy.deepcopy(value))
        self.finish_call_reply(request)

    def managed(self,token,value):
        pending=self.management.pop(token,None)
        if pending:pending[0]._finish(pending[1],value)

    def notify(self,identifier,args):
        if self.m.closed:return
        if identifier not in self.m.entries or not self.m.enabled(identifier):return
        if not self.m.application(identifier) and not self.m.session_enabled(identifier):return
        message=args.get('message');event_id=args.get('id');request=args.get('requestId','');data=args.get('data',{});wake=args.get('wake',True)
        if not isinstance(message,str) or not message.strip() or len(message)>8000 or not isinstance(event_id,str) or not re.fullmatch('[a-f0-9]{32}',event_id) or not isinstance(data,dict) or type(wake) is not bool:return
        if not isinstance(request,str) or len(request)>64 or len(json.dumps(args,ensure_ascii=False).encode('utf-8'))>32768:return
        application=self.m.application(identifier);call=self.calls.get(request) if request else None
        if request:
            if call and call['id']!=identifier:return
            if not call and request not in self.m.workers.get(identifier,{}).get('pending',set()):return
        target=args.get('session')
        if call:
            if target is not None and (not isinstance(target,dict) or target.get('token')!=call['token']):
                self.reject(identifier,event_id,request,'通知的目标聊天与原请求不一致');return
            target=call['session']
        elif target is None:
            if application:self.reject(identifier,event_id,request,'应用级通知必须指定已捕获的目标聊天');return
            target=self.m._session
        if not isinstance(target,dict) or not isinstance(target.get('token'),str):return
        state=self.states.get(target['token'])
        if not state or self.workspace(target.get('workspace'))!=self.workspace(state['snapshot'].get('workspace')):
            self.reject(identifier,event_id,request,'目标聊天引用已失效或工作目录已改变');return
        if not application and state is not self.current:return
        if not allowed_widget(self.record_for(state), identifier):
            self.reject(identifier,event_id,request,'目标工作台未启用此 Widget');return
        if any(row['id']==event_id for row in state['messages']):return
        now=time.monotonic();rate=self.rates.setdefault(identifier,deque())
        while rate and now-rate[0]>60:rate.popleft()
        if len(rate)>=60:return
        rate.append(now);state['sequence']+=1
        row={'id':event_id,'sequence':state['sequence'],'widgetId':identifier,'name':self.m.entries[identifier]['name'],'requestId':request,
            'sessionId':state['snapshot'].get('id',''),'session':{key:target.get(key,'') for key in ('token','id','workspace')},
            'message':message,'data':copy.deepcopy(data),'wake':wake,'timestamp':int(time.time()*1000),'delivery':'pending'}
        state['messages'].append(row);self.save(state);self.flush()

    def reject(self,identifier,event_id,request,error):
        data={'id':event_id,'requestId':request,'delivery':'failed','error':error}
        if identifier in self.m.workers:self.m.send(identifier,{'id':'delivery-'+event_id,'operation':'event','arguments':{'name':'agent.delivery','data':data}})

    def stop_notifications(self,identifier):
        seen=set()
        for state in self.states.values():
            if id(state) in seen:continue
            seen.add(id(state));changed=False
            for row in state['messages']:
                if row['widgetId']==identifier and row['delivery']=='pending':row.update(delivery='cancelled',error='插件已停止');changed=True
            if changed:self.save(state)

    def record_for(self,state):
        snapshot=state['snapshot'];view=self.b._view
        if view.key==state['token']:record=view
        else:
            pool=getattr(self.b,'_pool',None)
            record=pool.records.get(state['token']) if pool else None
            if not record and pool and snapshot.get('id'):record=pool.find(snapshot['id'])
        if record and self.workspace(record.workspace)==self.workspace(snapshot.get('workspace')):return record
        return None

    def flush(self):
        if self.m.closed:return
        seen=set()
        for state in list(self.states.values()):
            if id(state) in seen:continue
            seen.add(id(state));self.flush_state(state)

    def flush_state(self,state):
        record=self.record_for(state)
        if record is None or is_stopping(record):return
        for row in state['messages']:
            if row['delivery']!='pending':continue
            identifier=row['widgetId']
            if (identifier not in self.m.entries or not self.m.enabled(identifier) or not allowed_widget(record, identifier)
                    or not self.m.application(identifier) and (state is not self.current or not self.m.session_enabled(identifier))):
                self.receipt(row,'cancelled',state=state);continue
            if record.busy and (not getattr(record,'ready',False) or getattr(record,'phase','')!='running'):return
            if not getattr(record,'ready',False) and not row['wake'] and not getattr(record,'cancelled',False):continue
            if not hasattr(self.b,'_write_pi'):continue
            self.receipt(row,'sending',state=state)
            payload={'type':'widget-notify','notification':{key:value for key,value in row.items() if key!='delivery'}}
            try:
                if not record.busy and (row['wake'] or getattr(record,'cancelled',False)):
                    if not self.b._command_pi('widget-notify',record,notification=payload['notification']):
                        self.receipt(row,'failed',state=state)
                elif getattr(record,'ready',False):
                    self.b._write_pi(payload,record)
                else:
                    row['delivery']='pending'
            except (OSError, RuntimeError, ValueError) as error:
                self.receipt(row, 'failed', str(error), state)

    def receipt(self,row,status,error='',state=None):
        state=state or self.current
        row['delivery']=status
        if error:row['error']=str(error)[:1000]
        self.save(state);data={'id':row['id'],'requestId':row['requestId'],'sessionId':state['snapshot'].get('id',''),'delivery':status,**({'error':error} if error else {})}
        identifier=row['widgetId'];worker=self.m.workers.get(identifier)
        if worker and (self.m.application(identifier) or worker['token']==state['token']):self.m.send(identifier,{'id':'delivery-'+row['id'],'operation':'event','arguments':{'name':'agent.delivery','data':data}})
        if self.m._page==identifier and state is self.current:self.m.event.emit('agent.delivery',data)

    def pi_event(self,record,event):
        if self.m.closed:return
        if event.get('type') == 'exit':
            self.discard_call_replies(record.key)
        self.m.review_event(record,event)
        state=self.states.get(record.key)
        if not state or record.key!=state['token']:return
        if event.get('type') in ('ready','session','state'):state=self.remember(record)
        if event.get('type')=='widget_delivery':
            row=next((row for row in state['messages'] if row['id']==event.get('id')),None)
            if row and (state is self.current or self.m.application(row['widgetId'])):
                if event.get('status') == 'cancelled' and is_stopping(record):
                    self.receipt(row, 'pending', state=state)
                else:
                    self.receipt(row,event.get('status','failed'),event.get('error',''),state)
        elif event.get('type') in ('ready','done'):self._flush_timer.start()
        elif event.get('type')=='exit':
            self._flush_timer.start()
            for row in state['messages']:
                if row['delivery'] in ('sending','queued'):self.receipt(row,'failed','Agent 进程已退出',state)
