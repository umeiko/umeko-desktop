"""JSONL worker; importing packages and managing ZIPs never activates plugin code."""
from __future__ import annotations
import contextlib, copy, hashlib, importlib.util, json, os, queue, signal, sys, threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from umeko_plugin_sdk import Context, Plugin, PluginError
from umeko_plugin_sdk.packages import export_package, install, install_directory, inspect_directory, validate, validate_config
OUTPUT=sys.stdout
sys.stdout=sys.stderr
LOCK=threading.Lock()
MAX=2*1024*1024

def emit(value):
    raw=json.dumps(value,ensure_ascii=True,allow_nan=False)
    if len(raw)>MAX:raise PluginError('插件返回内容过大')
    with LOCK:OUTPUT.write(raw+'\n');OUTPUT.flush()

def idle(plugin, identifier):
    """Only acknowledge known resources on the serialized command thread."""
    if identifier == 'terminal':
        with plugin.lock:
            # Keep exited scrollback through the idle grace period and for
            # as long as an attached chat can still read it.
            return not plugin.visible and all(
                terminal.closed and not terminal.grants for terminal in plugin.terminals.values())
    if identifier == 'change-review':
        # A turn can retain unpersisted diffs even after capture finishes.
        return not (plugin.active or plugin.temporary or plugin.latest or plugin.restore_plans)
    return False


def main():
    plugin=None;context=None;m={};schema={}
    inbox: queue.Queue = queue.Queue()
    def shutdown(*_):
        if context:context.close()
        if plugin:
            with contextlib.suppress(Exception):plugin.close()
        raise SystemExit(0)
    signal.signal(signal.SIGTERM,shutdown)
    def reader():
        try:
            while True:
                raw=sys.stdin.readline(MAX+1)
                if not raw:break
                if len(raw)<=MAX:
                    try:
                        parsed=json.loads(raw)
                        if isinstance(parsed,dict) and parsed.get('operation')=='event':
                            ev_args=parsed.get('arguments',{})
                            if isinstance(ev_args,dict) and ev_args.get('name')=='host.response' and context is not None:
                                if context._deliver_sync_response(ev_args.get('data',{})):
                                    emit({'type':'response','id':parsed.get('id'),'ok':True,'result':{'received':True}})
                                    continue
                    except ValueError:
                        pass
                inbox.put(raw)
        finally:
            inbox.put(None)
    threading.Thread(target=reader,daemon=True,name='umeko-plugin-stdin').start()
    while True:
        raw=inbox.get()
        if raw is None:break
        request={}
        try:
            if len(raw)>MAX:raise PluginError('插件请求过大')
            request=json.loads(raw);op=request.get('operation');args=request.get('arguments',{})
            if op=='install': result=install(args['archive'],args['destination'],args.get('reserved',[]),args.get('configs'),bool(args.get('replace',False)))
            elif op=='export': result=export_package(args['source'],args['destination'])
            elif op=='inspect_directory': result={'manifest':inspect_directory(args['path'])}
            elif op=='install_directory': result=install_directory(args['path'],args['destination'],args.get('reserved',[]),args.get('configs'),args.get('expected'),bool(args.get('replace')))
            elif op=='config':
                _,_,schema=validate(args['path'],ignore_junk=True);validate_config(args['config'],schema);result={'config':args['config']}
            elif op=='initialize':
                folder=Path(args['path']).resolve();m,defaults,schema=validate(folder,ignore_junk=True)
                config=args.get('config',defaults);validate_config(config,schema)
                session=copy.deepcopy(args['session'])
                if 'session.read' not in m.get('permissions',[]):session.pop('messages',None)
                state=Path(args['stateDir']);state.mkdir(parents=True,exist_ok=True)
                context=Context(folder,state,config,session,m.get('permissions',[]),m.get('executables',{}),
                    lambda event:emit({'type':'event',**event}),lifecycle=m.get('lifecycle','session'),
                    host_capabilities=copy.deepcopy(args.get('hostCapabilities',{})),
                    runtimes=copy.deepcopy(args.get('runtimes',{})))
                vendor=folder/'vendor'
                if vendor.is_dir():sys.path.insert(0,str(vendor))
                entry,_,factory=m['entrypoint'].partition(':')
                namespace='_umeko_desktop_plugin_'+hashlib.sha256(str(folder).encode()).hexdigest()[:20]
                import types
                package=types.ModuleType(namespace);package.__path__=[str((folder/entry).parent)];sys.modules[namespace]=package
                spec=importlib.util.spec_from_file_location(namespace+'.entry',folder/entry)
                module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
                plugin=getattr(module,factory)(context)
                if not isinstance(plugin,Plugin):raise PluginError('插件必须继承 umeko_plugin_sdk.Plugin')
                result={'ready':True}
            elif op=='idle':
                result=idle(plugin,m.get('id'))
            elif op=='configure':
                if plugin is None or m.get('liveConfig') is not True:raise PluginError('插件不支持动态配置')
                config=args.get('config');validate_config(config,schema)
                context.config=copy.deepcopy(config)
                plugin.on_event('config.changed',copy.deepcopy(config))
                result={'configured':True}
            elif op in ('call','agentCall'):
                if plugin is None:raise PluginError('插件尚未启动')
                if op=='agentCall':
                    method=m.get('agent',{}).get('methods',{}).get(args['method'])
                    if method is None:raise PluginError('该方法未在 Widget 的 Agent 接口中公开')
                    validate_config(args.get('arguments',{}),method['parameters'])
                context.request_id=str(request.get('id',''));context.call_source='agent' if op=='agentCall' else 'ui'
                context.request_session=copy.deepcopy(args.get('session',context.session))
                if 'session.read' not in context.permissions:context.request_session.pop('messages',None)
                try:result=plugin.handle(args['method'],args.get('arguments',{}))
                finally:context.request_id='';context.call_source='';context.request_session={}
            elif op=='session':
                if context:
                    session=copy.deepcopy(args['session'])
                    if 'session.read' not in context.permissions:session.pop('messages',None)
                    context.session=session
                    plugin.on_event('session.changed',copy.deepcopy(session))
                result={'updated':True}
            elif op=='event':
                if plugin is None:raise PluginError('插件尚未启动')
                data=args.get('data',{})
                context._dispatch_host_event(args['name'],data)
                plugin.on_event(args['name'],data);result={'received':True}
            else:raise PluginError('未知插件请求')
            emit({'type':'response','id':request.get('id'),'ok':True,'result':result})
        except Exception as error:
            op_name=request.get('operation','') if isinstance(request,dict) else ''
            if isinstance(error,(PluginError,ValueError)):
                message=str(error)[:1000]
            elif isinstance(error,SyntaxError):
                location=f' (line {error.lineno})' if getattr(error,'lineno',None) else ''
                detail=getattr(error,'msg',None) or str(error)
                message=f'SyntaxError{location}: {detail}'[:1000]
            elif op_name=='initialize':
                message=f'{type(error).__name__}: {error}'[:1000]
            else:
                message='插件运行失败，请检查插件日志和依赖'
            emit({'type':'response','id':request.get('id'),'ok':False,'error':message})
    if context:context.close()
    if plugin:
        with contextlib.suppress(Exception):plugin.close()

if __name__=='__main__':main()
