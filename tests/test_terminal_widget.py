"""Real PTY sharing, Unicode/VT output, chat grants and process cleanup."""
import importlib.util, json, os, signal, subprocess, sys, tempfile, time, types, unittest
from pathlib import Path

if __package__:
    from .process_fixture import ProcessDirectory
else:
    from process_fixture import ProcessDirectory

ROOT=Path(__file__).resolve().parents[1];PACKAGE=ROOT/'umeko-plugins/terminal'
sys.path.insert(0,str(ROOT/'plugin-runtime'));sys.path.insert(0,str(PACKAGE/'vendor'))
from umeko_plugin_sdk import Context, PluginError
from umeko_plugin_sdk.packages import validate
namespace=types.ModuleType('_umeko_terminal_test');namespace.__path__=[str(PACKAGE/'scripts')];sys.modules[namespace.__name__]=namespace
spec=importlib.util.spec_from_file_location(namespace.__name__+'.plugin',PACKAGE/'scripts/plugin.py');module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.temp=ProcessDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name);workspace=self.path/'中文工作区';workspace.mkdir()
        self.a={'token':'chat-a','id':'session-a','workspace':str(workspace),'language':'zh'}
        self.b={'token':'chat-b','id':'session-b','workspace':str(workspace),'language':'en'}
        self.events=[];manifest,config,_=validate(PACKAGE);config['useShellProfile']=False
        state=self.path/'state';state.mkdir();self.context=Context(PACKAGE,state,config,self.a,manifest['permissions'],emit=self.events.append,lifecycle='application')
        self.plugin=module.create_plugin(self.context);self.addCleanup(self.plugin.close)
    def call(self,method,args=None,source='ui',session=None):
        self.context.call_source=source;self.context.request_session=session or self.a;self.context.request_id='fixture-request'
        try:return self.plugin.handle(method,args or {})
        finally:self.context.call_source='';self.context.request_session={};self.context.request_id=''
    def create(self,**args):return self.call('create',args)['id']
    def wait_text(self,identifier,text):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            output=self.call('read',{'terminalId':identifier,'lines':300})
            if text in output.get('text',''):return output
            time.sleep(.03)
        self.fail('Expected terminal output did not arrive: '+text+'\n'+output.get('text',''))
    def command(self,windows,posix):return windows if os.name=='nt' else posix

    def test_real_terminal_parses_unicode_colors_resize_and_preserves_same_environment(self):
        identifier=self.create();terminal=self.plugin.terminals[identifier];pid=terminal.backend.pid
        self.call('run',{'terminalId':identifier,'command':self.command("$env:UMEKO_TERMINAL_FIXTURE='same-process'; [Console]::Write(([char]27)+'[31mVT_RED'+([char]27)+'[0m'); [Console]::WriteLine('中文输出')",r"export UMEKO_TERMINAL_FIXTURE=same-process; printf '\033[31mVT_RED\033[0m中文输出\n'")})
        self.wait_text(identifier,'VT_RED中文输出')
        frame=self.call('view',{'ids':[identifier]})['frames'][0]
        self.assertTrue(any(run[2]=='red' and 'VT_RED' in run[1] for row in frame['screen'] for run in row['runs']))
        colors="[Console]::Write(([char]27)+'[38;5;33mVT_256'+([char]27)+'[38;2;12;34;56mVT_RGB'+([char]27)+'[0m')"
        self.call('run',{'terminalId':identifier,'command':self.command(colors,r"printf '\033[38;5;33mVT_256\033[38;2;12;34;56mVT_RGB\033[0m'")})
        self.wait_text(identifier,'VT_256VT_RGB')
        frame=self.call('view',{'ids':[identifier]})['frames'][0]
        self.assertTrue(any(run[2]=='0087ff' and 'VT_256' in run[1] for row in frame['screen'] for run in row['runs']))
        self.assertTrue(any(run[2]=='0c2238' and 'VT_RGB' in run[1] for row in frame['screen'] for run in row['runs']))
        self.call('resize',{'terminalId':identifier,'columns':100,'rows':30})
        self.assertEqual(terminal.screen.columns,100);self.assertEqual(terminal.screen.lines,30)
        self.call('attach',{'terminalId':identifier})
        self.call('run',{'terminalId':identifier,'command':self.command("Write-Output ('AGENT_'+$env:UMEKO_TERMINAL_FIXTURE)","printf 'AGENT_%s\n' \"$UMEKO_TERMINAL_FIXTURE\"")},source='agent')
        self.wait_text(identifier,'AGENT_same-process');self.assertEqual(terminal.backend.pid,pid)
        text=self.call('read',{'terminalId':identifier},source='agent')['text'];self.assertNotIn('\x1b',text)

    def test_attachment_metadata_and_grants_are_scoped_to_each_chat_and_split_terminal(self):
        identifier=self.create()
        self.assertEqual(self.call('list',source='agent')['terminals'],[])
        with self.assertRaisesRegex(PluginError,'没有关联'):self.call('read',{'terminalId':identifier},source='agent')
        attached=self.call('attach',{'terminalId':identifier})
        self.assertEqual(attached, {'terminalId':identifier,'attached':True})
        self.assertEqual(self.events[-1]['event'], 'session.attach')
        chip = self.events[-1]['arguments']
        self.assertEqual(chip['session']['token'], 'chat-a')
        self.assertEqual(chip['kind'], 'terminal')
        self.assertEqual(chip['name'], self.plugin.terminals[identifier].name)
        self.assertEqual(chip['initialFolder'], '中文工作区')
        self.assertTrue(self.call('read',{'terminalId':identifier},source='agent')['changed'])
        with self.assertRaises(PluginError):self.call('run',{'terminalId':identifier,'command':'echo denied'},source='agent',session=self.b)
        english=self.call('attach',{'terminalId':identifier},session=self.b)
        self.assertEqual(english, attached)
        self.assertEqual(self.events[-1]['arguments']['session']['token'], 'chat-b')
        split=self.create(splitFrom=identifier)
        self.assertEqual(self.plugin.terminals[split].group,self.plugin.terminals[identifier].group)
        with self.assertRaises(PluginError):self.call('read',{'terminalId':split},source='agent')
        self.call('rename',{'terminalId':split,'name':'第二终端'});self.assertEqual(self.plugin.terminals[split].name,'第二终端')
        terminal=self.plugin.terminals[split];self.call('kill',{'terminalId':split});self.assertFalse(terminal.backend.isalive());self.assertFalse(terminal.reader.is_alive())

    def test_interrupt_and_panel_close_keep_the_shared_shell_alive(self):
        if os.name=='nt':
            import ctypes
            # Reproduce launcher/CI process groups which disable Ctrl+C and
            # pass that flag down even into a fresh ConPTY session.
            ctypes.windll.kernel32.SetConsoleCtrlHandler(None,True)
            self.addCleanup(lambda:ctypes.windll.kernel32.SetConsoleCtrlHandler(None,False))
        identifier=self.create();terminal=self.plugin.terminals[identifier];pid=terminal.backend.pid;self.call('attach',{'terminalId':identifier})
        wait_for_idle=(os.name=='nt' and terminal.profile=='powershell' and terminal.name.lower()=='pwsh')
        # In PowerShell 7 the prompt can be painted before PSReadLine is ready.
        # Arm the one-shot idle notification in the same pipeline as the sleep.
        windows_command=("Register-EngineEvent -SourceIdentifier PowerShell.OnIdle -MaxTriggerCount 1 -Action "
            "{ [Console]::WriteLine(); [Console]::WriteLine(('READY_'+'AFTER_CTRL_C')) } | Out-Null; "
            "Write-Output ('WAIT_'+'STARTED'); Start-Sleep -Seconds 30; Write-Output ('UNINTERRUPTED_'+'SLEEP')")
        if not wait_for_idle:
            windows_command="Write-Output ('WAIT_'+'STARTED'); Start-Sleep -Seconds 30"
        self.call('run',{'terminalId':identifier,'command':self.command(windows_command,"printf 'WAIT_%s\n' STARTED; sleep 30")},source='agent')
        self.wait_text(identifier,'WAIT_STARTED')
        self.call('interrupt',{'terminalId':identifier},source='agent')
        if wait_for_idle:
            ready=self.wait_text(identifier,'READY_AFTER_CTRL_C')
            self.assertNotIn('UNINTERRUPTED_SLEEP',ready['text'])
        else:
            until=time.monotonic()+8
            while time.monotonic()<until:
                output=self.call('read',{'terminalId':identifier})['text'].rsplit('WAIT_STARTED',1)[-1].strip()
                if output.endswith(('>','$','#','%')):break
                time.sleep(.03)
            else:self.fail('Ctrl+C did not return the shared shell prompt')
        self.call('run',{'terminalId':identifier,'command':self.command("Write-Output ('AFTER_'+'INTERRUPT')","printf 'AFTER_%s\n' INTERRUPT")},source='agent')
        self.wait_text(identifier,'AFTER_INTERRUPT')
        self.assertEqual(terminal.backend.pid,pid)
        self.plugin.on_event('page.visibility',{'visible':False});self.assertTrue(terminal.backend.isalive())
        self.plugin.on_event('session.changed',self.b);self.assertTrue(terminal.backend.isalive())
        self.plugin.close();self.assertFalse(terminal.backend.isalive());self.assertFalse(terminal.reader.is_alive())

    def test_unsplit_preserves_live_shells_and_chat_grants_after_the_original_terminal_closed(self):
        original=self.create();left=self.create(splitFrom=original)
        self.call('kill',{'terminalId':original});right=self.create(splitFrom=left)
        self.call('attach',{'terminalId':left})
        before={identifier:self.plugin.terminals[identifier].backend.pid for identifier in (left,right)}
        self.call('unsplit',{'terminalId':left})
        for identifier in (left,right):
            terminal=self.plugin.terminals[identifier]
            self.assertEqual(terminal.group,identifier);self.assertEqual(terminal.backend.pid,before[identifier]);self.assertTrue(terminal.backend.isalive())
        self.assertTrue(self.call('read',{'terminalId':left},source='agent')['changed'])
        with self.assertRaises(PluginError):self.call('read',{'terminalId':right},source='agent')

    @unittest.skipIf(os.name=='nt','POSIX signal and PTY shutdown behavior')
    def test_close_terminates_an_idle_shell_which_ignores_sighup(self):
        identifier=self.create();terminal=self.plugin.terminals[identifier]
        self.call('run',{'terminalId':identifier,'command':"trap '' HUP; printf 'HUP_%s\\n' IGNORED"})
        self.wait_text(identifier,'HUP_IGNORED')
        # No more output is forthcoming. Closing must still reach the forced
        # termination path while the terminal reader waits for PTY output.
        self.call('kill',{'terminalId':identifier})
        self.assertFalse(terminal.backend.isalive());self.assertFalse(terminal.reader.is_alive())

    def test_bounded_scrollback_and_read_cursor_do_not_return_unbounded_output(self):
        self.context.config['scrollback']=100;identifier=self.create();terminal=self.plugin.terminals[identifier]
        with terminal.lock:
            terminal.stream.feed(''.join('line-%04d\r\n'%index for index in range(500)));terminal.revision+=1
            # Keep synthetic buffer input and its assertion atomic: ConPTY's
            # asynchronous shell startup may otherwise clear the screen here.
            value=self.call('read',{'terminalId':identifier,'lines':20})
            self.assertTrue(value['truncated']);self.assertIn('line-0499',value['text'])
        self.assertLessEqual(len(terminal.screen.history.top),100)
        with terminal.lock:
            stable=terminal.contents(20)
            unchanged=terminal.contents(20,stable['sequence'])
        self.assertFalse(unchanged['changed'])
        frame=terminal.frame(reset=True);self.assertLess(len(json.dumps(frame,ensure_ascii=True)),400000)


class PosixTerminalProcessTests(unittest.TestCase):
    def test_real_terminal_in_an_independent_worker_process(self):
        # The application runs this plugin in a separate Python worker. The
        # full unit suite also loads Qt and its native threads; calling forkpty
        # in that shared process can deadlock before the shell is exec'd.
        # A timed-out forkpty worker can retain inherited pipes or be stuck
        # during shutdown on macOS. Keep its diagnostics in a regular file,
        # own its process group, and bound the wait after killing it too.
        with tempfile.TemporaryDirectory(prefix='umeko-pty-worker-') as directory:
            output=Path(directory)/'worker.log'
            with output.open('wb') as stream:
                process=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--pty-worker-tests'],
                    stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,
                    env=dict(os.environ,PYTHONUTF8='1',PYTHONUNBUFFERED='1',PYTHONDONTWRITEBYTECODE='1'))
                try:
                    code=process.wait(timeout=90)
                except subprocess.TimeoutExpired:
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    try:process.wait(timeout=5)
                    except subprocess.TimeoutExpired:pass
                    self.fail('Independent terminal worker timed out:\n'+output.read_text(encoding='utf-8',errors='replace')[-16000:])
            self.assertEqual(code,0,output.read_text(encoding='utf-8',errors='replace')[-16000:])


def load_tests(loader, tests, pattern):
    if os.name=='nt' or '--pty-worker-tests' in sys.argv:
        return loader.loadTestsFromTestCase(TerminalTests)
    return loader.loadTestsFromTestCase(PosixTerminalProcessTests)


if __name__=='__main__':
    import faulthandler
    faulthandler.enable()
    faulthandler.dump_traceback_later(20,repeat=True)
    try:unittest.main(argv=[sys.argv[0]])
    finally:faulthandler.cancel_dump_traceback_later()
