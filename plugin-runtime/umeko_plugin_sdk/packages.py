"""Validate/import inert plugin ZIPs before any Python or QML is activated."""
import hashlib, html, json, os, re, shutil, stat, tempfile, time, zipfile
import math
import uuid
from pathlib import Path, PurePosixPath
from . import PluginError
MAX_BYTES=128*1024*1024
MAX_FILES=2048
EXPORT_EXCLUDED_DIRS=frozenset({'__pycache__','.git','.venv','venv','.mypy_cache','.pytest_cache'})
EXPORT_EXCLUDED_FILES=frozenset({'.DS_Store','Thumbs.db','.env'})
QML_CACHE_SUFFIXES=('.qmlc','.jsc','.mjsc')
EXPORT_EXCLUDED_SUFFIXES=frozenset({'.pyc','.pyo','.tmp','.swp','.swx',*QML_CACHE_SUFFIXES})
PERMISSIONS={'workspace.read','workspace.write','session.read','session.write','sessions.manage','process.execute','git.read','git.write','pi.read','pi.manage','pi.observe','skills.read','skills.manage','tasks.read','tasks.manage'}
PERMISSIONS.add('workflows.run')
BUILTIN_ICONS={row['id'] for row in json.loads(Path(__file__).with_name('icons.json').read_text(encoding='utf-8'))}
SEMVER=r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?'

def relative(value):
    if not isinstance(value,str) or not value or '\0' in value or '\\' in value or ':' in value or value.startswith('/'):
        raise PluginError('插件路径必须是安全的相对路径')
    parts=value.rstrip('/').split('/')
    if any(x in ('','..') or x.endswith(('.', ' ')) or re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',x,re.I) for x in parts):
        raise PluginError('插件路径包含不支持的目录段')
    return '/'.join(x for x in parts if x!='.')

def _is_link_or_junction(path):
    """Return true for symbolic links and Windows junctions."""
    path = Path(path)
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, 'is_junction', None)
        if callable(is_junction) and is_junction():
            return True
        if os.name == 'nt':
            tag = getattr(os.lstat(path), "st_reparse_tag", None)
            return tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)
    except OSError:
        # A path which cannot be inspected is unsafe to import.
        return True
    return False

def validate_config(value, schema):
    if not isinstance(value,dict): raise PluginError('插件配置必须是 JSON 对象')
    def visit(v,s):
        types={'object':dict,'array':list,'string':str,'boolean':bool,'integer':int,'number':(int,float)}
        if s.get('type') not in types or not isinstance(v,types[s['type']]) or (s['type'] in ('integer','number') and isinstance(v,bool)): raise PluginError('插件配置类型无效')
        if 'enum' in s and v not in s['enum']: raise PluginError('插件配置选项无效')
        if isinstance(v,str) and len(v)>s.get('maxLength',65536):raise PluginError('字符串超过允许长度')
        if type(v) in (int,float) and (not math.isfinite(v) or v<s.get('minimum',-math.inf) or v>s.get('maximum',math.inf)):raise PluginError('数值超过允许范围')
        if isinstance(v,list) and len(v)>s.get('maxItems',10000):raise PluginError('列表超过允许长度')
        if isinstance(v,dict):
            if any(k not in v for k in s.get('required',[])):raise PluginError('插件缺少必需配置项')
            props=s.get('properties',{})
            if s.get('additionalProperties') is False and any(k not in props for k in v): raise PluginError('插件包含未知配置项')
            for k,x in v.items():
                if k in props:visit(x,props[k])
        if isinstance(v,list) and 'items' in s:
            for x in v:visit(x,s['items'])
    visit(value,schema)

def validate_schema(schema, depth=0):
    if depth>12 or not isinstance(schema,dict) or schema.get('type') not in ('object','array','string','boolean','integer','number'):
        raise PluginError('公开方法 parameters 必须使用支持的 JSON schema')
    if set(schema)-{'type','properties','required','additionalProperties','items','enum','description','maxLength','maxItems','minimum','maximum'}:
        raise PluginError('公开方法使用了不支持的 schema 约束')
    if 'properties' in schema:
        if not isinstance(schema['properties'],dict) or len(schema['properties'])>64:raise PluginError('公开方法属性清单无效')
        for child in schema['properties'].values():validate_schema(child,depth+1)
    if 'required' in schema and (not isinstance(schema['required'],list) or any(not isinstance(k,str) or k not in schema.get('properties',{}) for k in schema['required'])):raise PluginError('公开方法 required 无效')
    if 'additionalProperties' in schema and type(schema['additionalProperties']) is not bool:raise PluginError('additionalProperties 必须是布尔值')
    if 'items' in schema:validate_schema(schema['items'],depth+1)
    for key in ('maxLength','maxItems'):
        if key in schema and (type(schema[key]) is not int or not 0<=schema[key]<=65536):raise PluginError(key+' 无效')
    for key in ('minimum','maximum'):
        if key in schema and (type(schema[key]) not in (int,float) or not math.isfinite(schema[key])):raise PluginError(key+' 无效')

def validate(folder, *, ignore_junk=False):
    # Validate the complete tree before opening any declared file.  This also
    # catches a junction/reparse point which could otherwise redirect a
    # manifest lookup after the initial directory check.
    root = _check_directory_limits(folder, ignore_junk=ignore_junk)
    def file(name):
        p=root/relative(name)
        if _is_link_or_junction(p) or not p.resolve().is_relative_to(root) or not p.is_file():raise PluginError('插件缺少文件或使用了符号链接：'+str(name))
        return p
    p=file('manifest.json')
    if p.stat().st_size>65536:raise PluginError('插件清单过大')
    m=json.loads(p.read_text(encoding='utf-8-sig'))
    if not isinstance(m,dict) or m.get('kind')!='umeko-plugin' or m.get('apiVersion')!=1:raise PluginError('不是兼容的 Umeko 插件包')
    if not isinstance(m.get('id'),str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}',m['id']):raise PluginError('插件 ID 无效')
    if not isinstance(m.get('version'),str) or not re.fullmatch(SEMVER,m['version']):raise PluginError('插件版本无效')
    for key in ('name','description'):
        if not isinstance(m.get(key,''),str) or len(m.get(key,''))>8000:raise PluginError('插件文案无效')
    if not m.get('name','').strip():raise PluginError('插件名称不能为空')
    icon=m.get('icon','puzzle')
    if isinstance(icon,str):
        if icon not in BUILTIN_ICONS:raise PluginError('未知内置 Widget 图标：'+icon+'；可选名称见 SDK 的 icons.json')
    elif isinstance(icon,dict) and set(icon)=={'path'}:
        image=file(icon['path'])
        if image.suffix.lower() not in ('.svg','.png','.webp','.jpg','.jpeg') or image.stat().st_size>512*1024:raise PluginError('Widget 自定义图标须为 SVG/PNG/WebP/JPEG，最多 512 KiB')
    else:raise PluginError('icon 应为内置图标名称，或 {"path":"assets/icon.svg"}')
    m['icon']=icon
    lifecycle=m.get('lifecycle','session')
    if lifecycle not in ('session','application'):raise PluginError('lifecycle 必须为 session 或 application')
    m['lifecycle']=lifecycle
    if not isinstance(m.get('summary'),str) or not m['summary'].strip() or len(m['summary'])>20 or '\n' in m['summary'] or '\r' in m['summary']:
        raise PluginError('Widget 插件必须提供 20 字以内的单行 summary 简介')
    perms=m.get('permissions',[])
    if not isinstance(perms,list) or any(x not in PERMISSIONS for x in perms):raise PluginError('插件权限清单无效')
    entry,sep,factory=m.get('entrypoint','').partition(':')
    if not sep or not factory.isidentifier() or not entry.endswith('.py'):raise PluginError('插件 entrypoint 无效')
    file(entry)
    for key in ('builtin','enabled','sessionEnabled','hasPage','path','readmeText','configText'):m.pop(key,None)
    if m.get('page'):file(m['page'])
    if m.get('settingsPage'):file(m['settingsPage'])
    if 'liveConfig' in m and type(m['liveConfig']) is not bool:raise PluginError('liveConfig 必须为 boolean')
    m['readme']=m.get('readme','README.md')
    with file(m['readme']).open(encoding='utf-8') as document:document.read(65536)
    agent=m.get('agent')
    if not isinstance(agent,dict) or not isinstance(agent.get('document'),str):raise PluginError('Widget 插件必须提供 agent.document 完整使用文档')
    document=file(agent['document'])
    if not document.name.lower().endswith('.md') or document.stat().st_size>65536 or not document.read_text(encoding='utf-8-sig').strip():raise PluginError('Agent 使用文档必须是非空 Markdown，最多 64 KiB')
    if 'prompt' in agent and (not isinstance(agent['prompt'],str) or len(agent['prompt'].encode('utf-8'))>8192):
        raise PluginError('agent.prompt 必须是文本，最多 8 KiB；不需要注入时可省略')
    methods=agent.get('methods',{})
    if not isinstance(methods,dict) or len(methods)>64:raise PluginError('Widget 公开方法清单无效')
    for name,spec in methods.items():
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,63}',name) or not isinstance(spec,dict):raise PluginError('Widget 公开方法名称无效')
        if not isinstance(spec.get('description'),str) or not spec['description'].strip() or len(spec['description'])>500:raise PluginError('公开方法必须提供 description')
        validate_schema(spec.get('parameters'))
        if spec['parameters'].get('type')!='object':raise PluginError('公开方法参数必须为 JSON 对象')
    declared_tools=agent.get('tools',{})
    if not isinstance(declared_tools, dict):
        raise PluginError('Widget 工具清单无效')
    for name, declaration in declared_tools.items():
        timer_tool = m['id'] == 'scheduled-tasks' and name == 'scheduled_task'
        if (len(name)>64 or not (timer_tool or re.fullmatch(r'(?:widget_|send_to_)[a-z0-9_]+',name)) or name=='send_to_user'
                or not isinstance(declaration,dict) or set(declaration)!={'method','scope'}
                or not isinstance(declaration['method'],str) or declaration['method'] not in methods
                or declaration['scope'] not in ('session','global','binding','channel','private')
                or timer_tool and declaration['scope'] != 'session'):
            raise PluginError('Widget 工具需要引用公开方法并声明作用范围')
        if declaration['scope'] == 'global' and lifecycle != 'application':
            raise PluginError('全局工具需要应用级 Widget')
        if declaration['scope'] not in ('session','global') and (lifecycle != 'application' or 'sessions.manage' not in perms):
            raise PluginError('绑定工具需要支持会话管理的应用级 Widget')
    m['config']=m.get('config','config.json');m['configSchema']=m.get('configSchema','config.schema.json')
    if file(m['config']).stat().st_size>65536 or file(m['configSchema']).stat().st_size>65536:raise PluginError('插件配置或 schema 超过 64 KiB')
    defaults=json.loads(file(m['config']).read_text(encoding='utf-8-sig'))
    schema=json.loads(file(m['configSchema']).read_text(encoding='utf-8-sig'))
    validate_config(defaults,schema)
    for name,spec in m.get('executables',{}).items():
        if not isinstance(spec,dict) or not isinstance(name,str):raise PluginError('可执行文件清单无效')
        for target,path in spec.items():
            if target=='runtime':
                if set(spec)!={'runtime'} or path!='node':raise PluginError('Only the host node runtime is supported')
            elif target=='system':
                if not isinstance(path,str) or not re.fullmatch('[A-Za-z0-9_.-]+',path):raise PluginError('系统可执行文件名无效')
            else:file(path)
    return m,defaults,schema

def _unpack(archive, stage):
    """Extract inert files with the same limits for inspection and installation."""
    with zipfile.ZipFile(archive) as stream:
        entries=stream.infolist()
        if len(entries)>MAX_FILES or sum(i.file_size for i in entries)>MAX_BYTES:raise PluginError('插件包超过 128 MiB 或 2048 个文件的限制')
        normalized=[];seen={}
        for info in entries:
            name=relative(info.orig_filename)
            mode=stat.S_IFMT(info.external_attr>>16)
            if mode not in (0,stat.S_IFREG,stat.S_IFDIR):raise PluginError('插件不支持链接或特殊文件')
            key=name.casefold()
            if key in seen:raise PluginError('插件包存在重复或大小写冲突的路径')
            seen[key]=info.is_dir();normalized.append((info,name))
        roots=[name for info,name in normalized if not info.is_dir() and name.endswith('manifest.json') and PurePosixPath(name).name=='manifest.json']
        prefix='' if 'manifest.json' in roots else roots[0].split('/')[0]+'/' if len(roots)==1 and roots[0].count('/')==1 else None
        if prefix is None:raise PluginError('ZIP 根目录必须有一个 manifest.json')
        extracted_total=0
        for info,name in normalized:
            if info.is_dir():continue
            if prefix and not name.startswith(prefix):raise PluginError('ZIP 包含插件目录外的文件')
            if name.casefold().endswith(QML_CACHE_SUFFIXES):continue
            target=stage/relative(name[len(prefix):])
            target.parent.mkdir(parents=True,exist_ok=True)
            with stream.open(info) as source,target.open('xb') as output:
                while True:
                    chunk=source.read(65536)
                    if not chunk:break
                    extracted_total+=len(chunk)
                    if extracted_total>MAX_BYTES:raise PluginError('插件包超过 128 MiB 或 2048 个文件的限制')
                    output.write(chunk)
            if os.name!='nt' and info.external_attr>>16 & 0o111:target.chmod(0o755)

def inspect_archive(archive, temporary_root=None):
    """Validate a ZIP without installing or executing any of its code."""
    with tempfile.TemporaryDirectory(prefix='.inspect-',dir=temporary_root) as temporary:
        stage=Path(temporary)/'package';stage.mkdir()
        _unpack(archive,stage)
        return validate(stage)[0]

def _is_excluded_export_dir(name):
    return name in EXPORT_EXCLUDED_DIRS or name.casefold() in {d.casefold() for d in EXPORT_EXCLUDED_DIRS}

def _is_excluded_export_file(name):
    lower = name.casefold()
    if name in EXPORT_EXCLUDED_FILES or lower in {f.casefold() for f in EXPORT_EXCLUDED_FILES}:
        return True
    if lower.startswith('.env.'):
        return True
    return any(lower.endswith(suffix) for suffix in EXPORT_EXCLUDED_SUFFIXES)


def _reject_unc_and_link_ancestors(raw_path):
    text = str(raw_path)
    if text.startswith('\\\\') or text.startswith('//'):
        raise PluginError('目标路径不支持网络共享路径（UNC）')
    path = Path(raw_path)
    if path.drive.startswith('\\\\') or path.drive.startswith('//'):
        raise PluginError('目标路径不支持网络共享路径（UNC）')
    for ancestor in (path, *path.parents):
        if os.path.lexists(ancestor) and _is_link_or_junction(ancestor):
            raise PluginError('目标路径或其上级目录不能包含符号链接或目录联接')
    return path

def _check_directory_limits(folder, *, ignore_junk=False):
    """Check a checked-out package without following links or executing code."""
    original = Path(folder)
    if _is_link_or_junction(original):
        raise PluginError('插件目录不存在或不是安全目录')
    root = original.resolve()
    if not root.is_dir() or _is_link_or_junction(root):
        raise PluginError('插件目录不存在或不是安全目录')
    total = 0
    files = 0
    seen = set()
    for current, dirs, names in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        if _is_link_or_junction(current_path):
            raise PluginError('插件不支持符号链接或目录联接')
        for name in dirs + names:
            path = current_path / name
            if _is_link_or_junction(path):
                raise PluginError('插件不支持符号链接或目录联接')
        if ignore_junk:
            dirs[:] = [name for name in dirs if not _is_excluded_export_dir(name)]
            names = [name for name in names if not _is_excluded_export_file(name)]
        for name in dirs + names:
            path = current_path / name
            rel = relative(path.relative_to(root).as_posix())
            key = rel.casefold()
            if key in seen:
                raise PluginError('插件包存在重复或大小写冲突的路径')
            seen.add(key)
        for name in names:
            path = current_path / name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise PluginError('插件不支持符号链接或特殊文件')
            files += 1
            if files > MAX_FILES:
                raise PluginError('插件包超过 128 MiB 或 2048 个文件的限制')
            try:
                total += path.stat().st_size
            except OSError as error:
                raise PluginError('无法读取插件文件') from error
            if total > MAX_BYTES:
                raise PluginError('插件包超过 128 MiB 或 2048 个文件的限制')
    return root

def _tree_digest(root):
    """Hash sorted relative file names, sizes, and bytes for TOCTOU checks."""
    root = Path(root)
    digest = hashlib.sha256()
    files = []
    for path in root.rglob('*'):
        rel = path.relative_to(root)
        if any(part.casefold() == '.git' for part in rel.parts):
            continue
        if path.is_file():
            files.append((rel.as_posix(), path))
    for name, path in sorted(files, key=lambda item: item[0]):
        data = path.read_bytes()
        digest.update(name.encode('utf-8'))
        digest.update(b'\0')
        digest.update(str(len(data)).encode('ascii'))
        digest.update(b'\0')
        digest.update(data)
    return digest.hexdigest()

def inspect_directory(folder):
    """Validate an extracted plugin directory without importing its code."""
    manifest = validate(folder)[0]
    manifest['digest'] = _tree_digest(folder)
    return manifest

def _rename_with_retry(source, destination, attempts=5, delay=0.05):
    """Retry transient Windows AV/indexer locks around atomic directory moves."""
    for attempt in range(max(1, attempts)):
        try:
            Path(source).rename(destination)
            return
        except OSError as error:
            winerror = getattr(error, 'winerror', None)
            transient = winerror in (5, 32) or (os.name == 'nt' and isinstance(error, PermissionError))
            if not transient or attempt + 1 >= max(1, attempts):
                raise
            if delay:
                time.sleep(delay)

def install_directory(source, destination, reserved=(), current_configs=None, expected=None, replace=False):
    """Atomically install an already extracted, inert plugin directory."""
    source = Path(source)
    destination = Path(destination)
    m, config, schema = validate(source)
    if expected:
        for key in ('id', 'version', 'name', 'description', 'permissions'):
            actual = list(m.get(key, [])) if key == 'permissions' else m.get(key, '')
            wanted = list(expected.get(key, [])) if key == 'permissions' else expected.get(key)
            if actual != wanted:
                raise PluginError('插件内容在确认前发生变化，请重新检查')
        if expected.get('digest') and _tree_digest(source) != expected['digest']:
            raise PluginError('插件内容在确认前发生变化，请重新检查')
    if m['id'] in reserved:
        raise PluginError('不能覆盖内置官方插件')
    if current_configs and m['id'] in current_configs:
        config = current_configs[m['id']]
        validate_config(config, schema)
    target = destination / m['id'] / m['version']
    for path in (destination, target.parent, target):
        if os.path.lexists(path) and _is_link_or_junction(path):
            raise PluginError('插件不支持符号链接或目录联接')
    if target.exists() and not replace:
        raise PluginError('该插件版本已安装；请先卸载或使用新版本号')
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.staging-', dir=str(target.parent)))
    try:
        shutil.copytree(source, temporary / 'package', symlinks=True,
                        ignore=lambda _, names: [n for n in names if n.casefold() == '.git'])
        copied, _, _ = validate(temporary / 'package')
        if expected:
            for key in ('id', 'version', 'name', 'description', 'permissions'):
                actual = list(copied.get(key, [])) if key == 'permissions' else copied.get(key, '')
                wanted = list(expected.get(key, [])) if key == 'permissions' else expected.get(key)
                if actual != wanted:
                    raise PluginError('插件内容在确认前发生变化，请重新检查')
            if expected.get('digest') and _tree_digest(temporary / 'package') != expected['digest']:
                raise PluginError('插件内容在确认前发生变化，请重新检查')
        # Check the complete copy first. Only discard generated bytecode in
        # staging, never in the developer's editable source directory.
        for path in (temporary / 'package').rglob('*'):
            if path.name.casefold().endswith(QML_CACHE_SUFFIXES) and path.is_file():
                path.unlink()
        backup = None
        if target.exists():
            backup = target.parent / ('.backup-' + uuid.uuid4().hex)
            _rename_with_retry(target, backup)
        try:
            _rename_with_retry(temporary / 'package', target)
        except Exception:
            if backup is not None and not target.exists():
                _rename_with_retry(backup, target)
            raise
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    else:
        shutil.rmtree(temporary, ignore_errors=True)
    return {'manifest': m, 'config': config, 'path': str(target)}

def install(archive, destination, reserved=(), current_configs=None, replace=False):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.staging-',dir=destination) as temporary:
        stage=Path(temporary)/'package';stage.mkdir()
        _unpack(archive,stage)
        m,config,schema=validate(stage)
        if m['id'] in reserved:raise PluginError('不能覆盖内置官方插件')
        if current_configs and m['id'] in current_configs:
            config=current_configs[m['id']];validate_config(config,schema)
        target=destination/m['id']/m['version']
        for path in (destination, target.parent, target):
            if os.path.lexists(path) and _is_link_or_junction(path):
                raise PluginError('插件不支持符号链接或目录联接')
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() and not replace:
            raise PluginError('该插件版本已安装；请先卸载或使用新版本号')
        backup = None
        if target.exists():
            backup = target.parent / ('.backup-' + uuid.uuid4().hex)
            _rename_with_retry(target, backup)
        try:
            _rename_with_retry(stage, target)
        except Exception:
            if backup is not None and not target.exists():
                _rename_with_retry(backup, target)
            raise
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
        return {'manifest':m,'config':config,'path':str(target)}

def export_package(source_dir, destination_zip, *, overwrite=True):
    """Pack a validated custom Widget folder into a normalized, re-importable ZIP.

    Skips transient artifacts (__pycache__, *.pyc, *.pyo, .env*, swap files,
    .git, .DS_Store, etc.) and strictly rejects UNC paths, symbolic links, or
    Windows directory junctions.
    """
    source = Path(source_dir)
    destination = _reject_unc_and_link_ancestors(destination_zip)
    if _is_link_or_junction(source):
        raise PluginError('插件目录不存在或不是安全目录')
    root = source.resolve()
    if not root.is_dir() or _is_link_or_junction(root):
        raise PluginError('插件目录不存在或不是安全目录')
    if os.path.lexists(destination):
        if destination.is_dir():
            raise PluginError('导出目标路径不能是已存在的目录')
        if not overwrite:
            raise PluginError('目标 ZIP 文件已存在，拒绝覆盖')
    dest_parent = destination.parent
    dest_parent.mkdir(parents=True, exist_ok=True)
    if _is_link_or_junction(dest_parent):
        raise PluginError('导出目标目录不能是符号链接')
    resolved_dest = dest_parent.resolve() / destination.name
    if resolved_dest.is_relative_to(root):
        raise PluginError('不能将插件导出到插件目录内部')
    if not overwrite and os.path.lexists(resolved_dest):
        raise PluginError('目标 ZIP 文件已存在，拒绝覆盖')
    manifest, _, _ = validate(root, ignore_junk=True)
    files = []
    seen = set()
    total = 0
    for current, dirs, names in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        if _is_link_or_junction(current_path):
            raise PluginError('插件不支持符号链接或目录联接')
        for entry_name in dirs + names:
            entry_path = current_path / entry_name
            if _is_link_or_junction(entry_path):
                raise PluginError('插件不支持符号链接或目录联接')
        dirs[:] = sorted(name for name in dirs if not _is_excluded_export_dir(name))
        for entry_name in sorted(names):
            if _is_excluded_export_file(entry_name):
                continue
            entry_path = current_path / entry_name
            if not stat.S_ISREG(entry_path.lstat().st_mode):
                raise PluginError('插件不支持符号链接或特殊文件')
            resolved_entry = entry_path.resolve()
            if not resolved_entry.is_relative_to(root):
                raise PluginError('插件不支持符号链接或目录联接')
            rel = relative(entry_path.relative_to(root).as_posix())
            key = rel.casefold()
            if key in seen:
                raise PluginError('插件包存在重复或大小写冲突的路径')
            seen.add(key)
            size = entry_path.stat().st_size
            total += size
            if len(files) + 1 > MAX_FILES or total > MAX_BYTES:
                raise PluginError('插件包超过 128 MiB 或 2048 个文件的限制')
            files.append((entry_path, rel))
    fd, temp_name = tempfile.mkstemp(prefix='.export-', suffix='.zip', dir=str(dest_parent))
    os.close(fd)
    temp_zip = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_zip, 'w', zipfile.ZIP_DEFLATED) as stream:
            for file_path, arcname in files:
                stream.write(file_path, arcname)
        verified = inspect_archive(temp_zip, temporary_root=dest_parent)
        if verified['id'] != manifest['id'] or verified['version'] != manifest['version']:
            raise PluginError('导出的插件包校验不一致')
        temp_zip.replace(resolved_dest)
    except Exception:
        temp_zip.unlink(missing_ok=True)
        raise
    return {
        'manifest': verified,
        'path': str(resolved_dest),
        'files': len(files),
        'size': resolved_dest.stat().st_size,
    }

def scaffold_widget(folder, identifier, *, name='', summary='', ui='qml', lifecycle='session'):
    """Create a live-editable custom Widget starter folder and validate it."""
    if not isinstance(identifier, str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identifier):
        raise PluginError('插件 ID 无效')
    if ui not in ('qml', 'html'):
        raise PluginError('ui 必须为 qml 或 html')
    if lifecycle not in ('session', 'application'):
        raise PluginError('lifecycle 必须为 session 或 application')
    if not isinstance(name, str) or (name != '' and not name.strip()):
        raise PluginError('插件名称不能为空白')
    target = _reject_unc_and_link_ancestors(folder)
    if os.path.lexists(target) and not target.is_dir():
        raise PluginError('目标路径已存在且不是目录')
    if target.exists() and any(target.iterdir()):
        raise PluginError('目标目录非空，请选择空目录或新目录')
    display_name = (name.strip() if name else identifier.replace('-', ' ').title())[:80]
    short_summary = (summary.strip() if isinstance(summary, str) and summary.strip() else (display_name[:16] + ' 自定义面板'))[:20]
    page_entry = 'qml/Main.qml' if ui == 'qml' else 'web/index.html'
    manifest = {
        'kind': 'umeko-plugin',
        'apiVersion': 1,
        'id': identifier,
        'version': '0.1.0',
        'name': display_name,
        'description': f'{display_name} — 支持实时热重载的自定义桌面 Widget。',
        'summary': short_summary,
        'author': 'Custom',
        'icon': 'bulb',
        'lifecycle': lifecycle,
        'entrypoint': 'scripts/plugin.py:create_plugin',
        'page': page_entry,
        'readme': 'README.md',
        'config': 'config.json',
        'configSchema': 'config.schema.json',
        'liveConfig': True,
        'permissions': ['workspace.read'],
        'agent': {
            'document': 'AGENT.md',
            'methods': {
                'ping': {
                    'description': 'Return widget status, greeting, and current workspace info.',
                    'parameters': {
                        'type': 'object',
                        'properties': {'note': {'type': 'string', 'maxLength': 200}},
                        'additionalProperties': False,
                    },
                },
            },
        },
    }
    files = {
        'manifest.json': json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
        'config.json': json.dumps({'greeting': 'Hello from ' + display_name}, ensure_ascii=False, indent=2) + '\n',
        'config.schema.json': json.dumps({
            'type': 'object',
            'properties': {'greeting': {'type': 'string', 'maxLength': 200}},
            'additionalProperties': False,
        }, ensure_ascii=False, indent=2) + '\n',
        'README.md': f'# {display_name}\n\n自定义可热重载 Umeko Widget。编辑 UI 或 `scripts/plugin.py` 保存后即可实时生效。\n',
        'AGENT.md': f'# {display_name}\n\n公开方法：\n- `ping`: 返回当前状态、问候语与工作区摘要，可选参数 `note`。\n',
        'scripts/plugin.py': (
            'from umeko_plugin_sdk import Plugin\n\n\n'
            'class StarterWidget(Plugin):\n'
            '    def handle(self, method, arguments):\n'
            '        if method == "ping":\n'
            '            return {\n'
            '                "greeting": self.context.config.get("greeting", "Hello"),\n'
            '                "note": str(arguments.get("note", "")),\n'
            '                "workspace": str(self.context.workspace),\n'
            '            }\n'
            '        return super().handle(method, arguments)\n\n\n'
            'def create_plugin(context):\n'
            '    return StarterWidget(context)\n'
        ),
    }
    if ui == 'qml':
        files['qml/style.js'] = (
            'function subtitle(greeting, revision) {\n'
            '    return greeting + "  ·  rev " + revision\n'
            '}\n'
        )
        files['qml/StatCard.qml'] = (
            'import QtQuick\n'
            'import QtQuick.Layouts\n'
            'Rectangle {\n'
            '    property var colors: ({})\n'
            '    property string label: ""\n'
            '    property string value: ""\n'
            '    radius: 10\n'
            '    color: colors.bg || "#f5f5f5"\n'
            '    border.color: colors.line || "#ddd"\n'
            '    implicitHeight: content.implicitHeight + 20\n'
            '    ColumnLayout {\n'
            '        id: content\n'
            '        anchors { fill: parent; margins: 10 }\n'
            '        spacing: 4\n'
            '        Text { text: label; color: colors.muted || "#666"; font.pixelSize: 11 }\n'
            '        Text { text: value; color: colors.ink || "#111"; font.pixelSize: 13; font.bold: true; wrapMode: Text.Wrap; Layout.fillWidth: true }\n'
            '    }\n'
            '}\n'
        )
        files['qml/Main.qml'] = (
            'import QtQuick\n'
            'import QtQuick.Controls\n'
            'import QtQuick.Layouts\n'
            'import "style.js" as Style\n'
            'Rectangle {\n'
            '    id: root\n'
            '    required property var sdk\n'
            '    color: sdk.colors.surface\n'
            '    property string replyText: ""\n'
            '    property string pendingId: ""\n'
            '    function refresh() { pendingId = sdk.call("ping", {note: "ui"}) }\n'
            '    Component.onCompleted: refresh()\n'
            '    Connections {\n'
            '        target: sdk\n'
            '        function onResponse(id, value) {\n'
            '            if (id !== root.pendingId) return\n'
            '            root.replyText = value.ok ? (value.result.greeting + " (" + value.result.workspace + ")") : (value.error || "Error")\n'
            '        }\n'
            '    }\n'
            '    ColumnLayout {\n'
            '        anchors { fill: parent; margins: 16 }\n'
            '        spacing: 12\n'
            '        Text {\n'
            '            text: Style.subtitle(root.sdk.config.greeting || "Widget", root.sdk.uiRevision || 0)\n'
            '            color: root.sdk.colors.ink\n'
            '            font.family: root.sdk.theme ? root.sdk.theme.fontFamily : ""\n'
            '            font.pixelSize: root.sdk.theme ? root.sdk.theme.font(15) : 15\n'
            '            font.bold: true\n'
            '            wrapMode: Text.Wrap\n'
            '            Layout.fillWidth: true\n'
            '        }\n'
            '        StatCard {\n'
            '            Layout.fillWidth: true\n'
            '            colors: root.sdk.colors\n'
            '            label: root.sdk.language === "en" ? "Backend Status" : "后端响应"\n'
            '            value: root.replyText || (root.sdk.language === "en" ? "Loading…" : "正在加载…")\n'
            '        }\n'
            '        Button {\n'
            '            text: root.sdk.language === "en" ? "Ping Backend" : "测试后端"\n'
            '            onClicked: root.refresh()\n'
            '        }\n'
            '        Item { Layout.fillHeight: true }\n'
            '    }\n'
            '}\n'
        )
    else:
        files['web/style.css'] = (
            'body {\n'
            '  margin: 0;\n'
            '  padding: 16px;\n'
            '  font-family: var(--umeko-font, system-ui, sans-serif);\n'
            '  background: var(--umeko-surface, #ffffff);\n'
            '  color: var(--umeko-ink, #111111);\n'
            '}\n'
            '.card {\n'
            '  background: var(--umeko-bg, #f6f7f9);\n'
            '  border: 1px solid var(--umeko-line, #dddddd);\n'
            '  border-radius: 10px;\n'
            '  padding: 12px;\n'
            '  margin-top: 12px;\n'
            '}\n'
            'button {\n'
            '  margin-top: 12px;\n'
            '  padding: 6px 12px;\n'
            '  border-radius: 8px;\n'
            '  border: 1px solid var(--umeko-line, #cccccc);\n'
            '  background: var(--umeko-accent-bg, #eef4ff);\n'
            '  color: var(--umeko-ink, #111111);\n'
            '  cursor: pointer;\n'
            '}\n'
        )
        files['web/app.js'] = (
            'async function refresh() {\n'
            '  const out = document.getElementById("status");\n'
            '  if (!window.umeko) { out.textContent = "Bridge unavailable"; return; }\n'
            '  const res = await window.umeko.call("ping", { note: "web" });\n'
            '  out.textContent = res.ok ? (res.result.greeting + " (" + res.result.workspace + ")") : (res.error || "Error");\n'
            '}\n'
            'document.getElementById("pingBtn").addEventListener("click", refresh);\n'
            'refresh();\n'
        )
        files['web/index.html'] = (
            '<!doctype html>\n'
            '<html lang="en">\n'
            '<head>\n'
            '  <meta charset="utf-8">\n'
            '  <link rel="stylesheet" href="style.css">\n'
            '  <script src="../_umeko/sdk.js"></script>\n'
            '</head>\n'
            '<body>\n'
            f'  <h3>{html.escape(display_name)}</h3>\n'
            '  <div class="card"><div id="status">Loading…</div></div>\n'
            '  <button id="pingBtn">Ping Backend</button>\n'
            '  <script src="app.js"></script>\n'
            '</body>\n'
            '</html>\n'
        )
    for rel_path, content in files.items():
        file_path = target / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding='utf-8')
    validated = validate(target)[0]
    return {'path': str(target.resolve()), 'manifest': validated}
