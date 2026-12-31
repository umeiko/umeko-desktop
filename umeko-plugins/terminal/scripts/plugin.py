"""User and Agent share each persistent PTY; attaching grants one chat access.

Remote SSH terminal launch pattern adapted from dsh-remote 1.4.1
(lib/remote-shell-child.cjs), Copyright (c) 2026 dsh-remote contributors (MIT).
"""
import base64, json, os, shlex, shutil, sys, threading, uuid
from pathlib import Path
from umeko_plugin_sdk import Plugin, PluginError
from .terminal import Terminal


def _remote_posix_cd(remote_path):
    raw = str(remote_path or '').strip()
    if not raw or raw in ('~', '~/'):
        return 'cd "$HOME"'
    if raw.startswith('~/'):
        return 'cd "$HOME"/' + shlex.quote(raw[2:])
    return 'cd ' + shlex.quote(raw)


def _remote_ssh_argv(ssh_client, host, platform, remote_path, shell_setup='', identity_file='', ssh_port=None, password_only=False):
    args = [
        *(ssh_client if isinstance(ssh_client, list) else [ssh_client]), '-tt',
        '-o', 'StrictHostKeyChecking=yes',
        '-o', 'ServerAliveInterval=15',
        '-o', 'ServerAliveCountMax=2',
    ]
    if password_only:
        # Interactive terminals prompt in their own PTY. Plugins never receive the password.
        args.extend(['-o', 'BatchMode=no', '-o', 'PubkeyAuthentication=no', '-o', 'PasswordAuthentication=yes',
                     '-o', 'PreferredAuthentications=password,keyboard-interactive', '-o', 'ControlPath=none'])
    elif identity_file:
        args.extend(['-i', str(identity_file), '-o', 'IdentitiesOnly=yes'])
    if ssh_port is not None:
        if type(ssh_port) is not int or not 1 <= ssh_port <= 65535:
            raise ValueError('SSH port must be between 1 and 65535')
        args.extend(['-o', f'Port={ssh_port}'])
    args.append(host)
    if platform == 'windows':
        escaped = str(remote_path or '').replace("'", "''")
        ps = (
            "[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false);"
            "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
            "$OutputEncoding=[Console]::OutputEncoding;"
            + (f"Set-Location -LiteralPath '{escaped}';" if escaped else "")
            + shell_setup
        )
        encoded = base64.b64encode(ps.encode('utf-16le')).decode('ascii')
        args.append(f'powershell.exe -NoLogo -NoExit -EncodedCommand {encoded}')
    else:
        script = f'{shell_setup}\n{_remote_posix_cd(remote_path)} 2>/dev/null || cd "$HOME"; exec "${{SHELL:-/bin/bash}}" -l'
        args.append('sh -c ' + shlex.quote(script))
    return args


class Terminals(Plugin):
    def __init__(self,context):
        super().__init__(context);self.terminals={};self.active='';self.visible=False;self.views=set();self.lock=threading.RLock();self.changed=threading.Event()
        self.publisher=threading.Thread(target=self.publish_loop,daemon=True);self.publisher.start()
    @staticmethod
    def workspace(value):return os.path.normcase(os.path.abspath(value)) if value else ''
    def allowed(self,terminal,target):
        return any(self.workspace(grant.get('workspace'))==self.workspace(target.get('workspace')) and (grant['token']==target['token'] or grant.get('id') and not grant['id'].startswith('pending-') and grant['id']==target.get('id')) for grant in terminal.grants)
    def get(self,identifier):
        terminal=self.terminals.get(identifier)
        if not terminal:raise PluginError('终端不存在或已经关闭，请让用户重新附加终端')
        if self.context.call_source=='agent' and not self.allowed(terminal,self.context.capture_session()):raise PluginError('此聊天没有关联该终端，请让用户在终端右键菜单中附加到当前聊天')
        return terminal
    def profiles(self):
        remote=self.context.remote_workspace
        if remote:
            return [{'id':'remote-ssh','path':'ssh','name':remote['host']}]
        if os.name=='nt':
            entries=[('powershell',shutil.which('pwsh.exe') or shutil.which('powershell.exe')),('cmd',os.environ.get('COMSPEC') or shutil.which('cmd.exe'))]
        else:
            shell=os.environ.get('SHELL','/bin/bash')
            entries=[('default',shell if Path(shell).is_file() else shutil.which('bash') or '/bin/sh'),('bash',shutil.which('bash')),('zsh',shutil.which('zsh')),('sh',shutil.which('sh'))]
        return [{'id':key,'path':value,'name':Path(value).stem} for key,value in entries if value]
    def create(self,args):
        self.context.require('process.execute')
        if self.context.call_source!='ui':raise PluginError('请由用户在终端界面创建终端')
        if len(self.terminals)>=self.context.config['maxTerminals']:raise PluginError('终端数量已达上限，请先关闭不再使用的终端')
        parent=self.terminals.get(args.get('splitFrom',''))
        target=self.context.capture_session()
        remote=self.context.remote_workspace
        env={key:value for key,value in os.environ.items() if not key.upper().endswith(('API_KEY','ACCESS_TOKEN','SECRET_KEY','PASSWORD','_AK','_SK'))}
        env.update(TERM='xterm-256color',COLORTERM='truecolor',TERM_PROGRAM='umeko',PYTHONIOENCODING='utf-8')
        identifier='terminal-ID-'+uuid.uuid4().hex[:12];group=parent.group if parent else identifier
        if sum(row.group==group for row in self.terminals.values())>=2:raise PluginError('同一分组最多上下拆分 2 个终端，请使用加号新建分组')
        if remote:
            ssh_info=self.context.workspace_ssh_target(session=target)
            ssh_client=ssh_info.get('sshClient') or shutil.which('ssh') or 'ssh'
            host=ssh_info.get('host') or remote['host']
            platform=ssh_info.get('platform') or remote.get('platform','linux')
            remote_path=ssh_info.get('remotePath') or remote['remotePath']
            ssh_command=ssh_info.get('sshCommand')
            if ssh_command:
                env['UMEKO_REAL_SSH']=ssh_client
            argv=_remote_ssh_argv(ssh_command or ssh_client,host,platform,remote_path,ssh_info.get('shellSetup',''),ssh_info.get('identityFile',''),ssh_info.get('sshPort'),ssh_info.get('passwordOnly',False))
            cwd=Path(target.get('workspace') or Path.home()).resolve()
            cwd.mkdir(parents=True,exist_ok=True)
            name=host;profile_id='remote-ssh';display_cwd=f'{host}:{remote_path}'
        else:
            profile=args.get('profile',parent.profile if parent else self.context.config['shell'])
            profiles=self.profiles();selected=next((row for row in profiles if row['id']==profile),profiles[0] if profiles else None)
            if not selected:raise PluginError('本机没有可用的终端 Shell')
            argv=[selected['path']];load=self.context.config.get('useShellProfile',True)
            if selected['id']=='powershell':
                # ConPTY transports UTF-8; Windows PowerShell otherwise encodes
                # managed/native output with the machine's legacy OEM code page.
                initialize='[Console]::InputEncoding=[System.Text.UTF8Encoding]::new($false);[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);$OutputEncoding=[Console]::OutputEncoding'
                argv+=['-NoLogo','-NoExit']+([] if load else ['-NoProfile'])+['-Command',initialize]
            elif selected['id']=='cmd':argv+=['/Q','/K','chcp 65001>nul']
            elif Path(selected['path']).name=='bash':argv+=(['-il'] if load else ['--noprofile','--norc','-i'])
            elif Path(selected['path']).name=='zsh':argv+=(['-il'] if load else ['-f','-i'])
            else:argv+=['-i']
            cwd=Path(parent.cwd if parent else target.get('workspace') or Path.home()).resolve()
            if not cwd.is_dir():raise PluginError('终端工作目录不存在')
            name=selected['name'];profile_id=selected['id'];display_cwd=str(cwd)
        try:terminal=Terminal(identifier,name,profile_id,argv,cwd,env,80,24,self.context.config['scrollback'],self.changed,group)
        except (OSError,RuntimeError) as error:raise PluginError('无法启动终端：'+str(error)) from None
        terminal.cwd=display_cwd
        self.terminals[identifier]=terminal;self.active=identifier;self.publish_list();return terminal.info()
    def listing(self):
        target=self.context.capture_session();agent=self.context.call_source=='agent'
        rows=[{**row.info(),'attached':self.allowed(row,target)} for row in self.terminals.values() if not agent or self.allowed(row,target)]
        active=self.active if any(row['id']==self.active for row in rows) else rows[0]['id'] if rows else ''
        return {'terminals':rows,'activeId':active,'profiles':self.profiles() if not agent else []}
    def publish_list(self):
        if self.visible:self.context.publish('terminal.list',{'changed':True,'activeId':self.active})
    def handle(self,method,args):
        with self.lock:
            if method=='list':
                if self.context.call_source=='ui' and args.get('ensure') and not self.terminals:self.create({})
                return self.listing()
            if method=='create':return self.create(args)
            if method=='view':
                if self.context.call_source!='ui':raise PluginError('此方法仅供终端页面使用')
                ids=args.get('ids',[])[:4];self.views=set(ids);self.visible=True
                return {'frames':[self.get(identifier).frame(reset=True) for identifier in ids if identifier in self.terminals]}
            terminal=self.get(args.get('terminalId',''))
            if method=='read':return terminal.contents(min(1000,max(1,int(args.get('lines',200)))),args.get('afterSequence',-1))
            if method in ('run','write','input'):
                if method=='input' and self.context.call_source!='ui':raise PluginError('请使用公开的 write 方法')
                text=args.get('command' if method=='run' else 'text','')
                if not isinstance(text,str) or not text or len(text)>16000:raise PluginError('终端输入需要 1–16000 字符')
                if method=='run':text=text.rstrip('\r\n').replace('\r\n','\n').replace('\n','\r')+'\r'
                if self.context.call_source=='agent':
                    target=self.context.capture_session()
                    if target['token']==self.context.session.get('token'):self.active=terminal.id
                    self.context.open_page();self.context.publish('terminal.select',{'terminalId':terminal.id},session=target)
                sequence=terminal.revision
                try:terminal.write(text)
                except OSError as error:raise PluginError(str(error)) from None
                return {'terminalId':terminal.id,'submitted':True,'afterSequence':sequence,'visible':self.visible}
            if method=='interrupt':
                terminal.write('\x03');return {'terminalId':terminal.id,'submitted':True}
            if self.context.call_source!='ui':raise PluginError('此终端操作仅供用户界面使用')
            if method=='resize':terminal.resize(min(240,max(20,int(args['columns']))),min(100,max(4,int(args['rows']))));return {'resized':True}
            if method=='unsplit':
                group=terminal.group
                for member in self.terminals.values():
                    if member.group==group:member.group=member.id
                self.active=terminal.id;self.views={terminal.id};self.publish_list()
                return {'terminalId':terminal.id,'unSplit':True}
            if method=='rename':
                name=args.get('name','').strip()
                if not name or len(name)>80:raise PluginError('终端名称需要 1–80 个字符')
                terminal.name=name;self.publish_list();return {'renamed':True}
            if method=='clear':terminal.clear();return {'frame':terminal.frame(reset=True)}
            if method=='attach':
                target=self.context.capture_session()
                self.context.require('session.write')
                if not self.allowed(terminal,target):terminal.grants.append(target)
                # The terminal knows its starting folder, not the shell's current directory.
                # Do not copy absolute paths, shell output or environment into the prompt.
                folder=terminal.cwd.replace('\\','/').rstrip('/').rsplit('/',1)[-1] or '/'
                self.context.emit({'event':'session.attach','arguments':{
                    'kind':'terminal','session':target,'terminalId':terminal.id,
                    'name':terminal.name,'initialFolder':folder}})
                return {'terminalId':terminal.id,'attached':True}
            if method=='kill':
                self.terminals.pop(terminal.id);terminal.close();self.views.discard(terminal.id)
                if self.active==terminal.id:self.active=next(iter(self.terminals),'')
                self.publish_list();return {'closed':True}
            raise PluginError('未知终端操作')
    def on_event(self,name,data):
        if name=='page.visibility':self.visible=bool(data.get('visible'));self.changed.set()
        elif name=='session.changed':
            with self.lock:
                for terminal in self.terminals.values():
                    for grant in terminal.grants:
                        if grant['token']==data.get('token'):grant['id']=data.get('id','')
    def publish_loop(self):
        while not self.context.cancelled.is_set():
            self.changed.wait(.08);self.changed.clear()
            if self.context.cancelled.is_set():break
            with self.lock:terminals=list(self.terminals.values());views=set(self.views);visible=self.visible
            for terminal in terminals:
                if (terminal.exited or not terminal.backend.isalive()) and not terminal.closed:
                    terminal.close();self.publish_list()
                    with self.lock:
                        if all(row.closed and not row.grants for row in self.terminals.values()):
                            self.context.emit({'event': 'terminal.exited', 'arguments': {}})
                if visible and terminal.id in views and terminal.revision!=terminal.last_frame:
                    try:self.context.publish('terminal.frame',terminal.frame())
                    except (ValueError,PluginError):pass
            # Batch output bursts; never repaint for every individual byte/token.
            self.context.cancelled.wait(.08)
    def close(self):
        super().close();self.changed.set()
        with self.lock:terminals=list(self.terminals.values());self.terminals.clear()
        for terminal in terminals:terminal.close()
        self.publisher.join(timeout=1)


def create_plugin(context):return Terminals(context)
