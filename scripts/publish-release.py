"""Publish only complete, successful main-branch build artifacts, without rebuilding."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from release_downloads import release_notes, refresh_readmes
from release_platforms import ALL_PLATFORMS, asset_count, select_platforms, require_verified_jobs
from preview_release import checked_git_bash, checked_ora_plugin, checked_windows_installer

REPO=os.environ['GITHUB_REPOSITORY']
RUN=os.environ['RELEASE_BUILD_RUN']
TAG=os.environ['RELEASE_TAG']
assert re.fullmatch(r'\d+',RUN) and re.fullmatch(r'v\d+\.\d+\.\d+',TAG)
minimal=False
version=TAG.removeprefix('v')
assert REPO=='umeiko/umeko-desktop'
node_version=json.loads(Path(__file__).with_name('node-distributions.json').read_text(encoding='utf-8'))['version']

def gh(*args):
    return subprocess.check_output(['gh',*map(str,args)],text=True)

def api(path):
    separator='&' if '?' in path else '?'
    return json.loads(gh('api',f'repos/{REPO}/'+path+separator+'_umeko='+str(time.time_ns())))

platforms=select_platforms(os.environ.get('RELEASE_PLATFORM_MODE', 'all'), version)
run=api('actions/runs/'+RUN)
assert run['head_branch']=='main'
assert run['head_repository']['full_name']==REPO and run['event'] in ('push','workflow_dispatch')
assert run['path']=='.github/workflows/build.yml'
require_verified_jobs(api('actions/runs/'+RUN+'/jobs?filter=all&per_page=100')['jobs'],platforms)
commit=run['head_sha']
releases=api('releases')
base=Path('.release');incoming=base/'input';publish=base/'publish'
publish.mkdir(parents=True,exist_ok=True)
artifact_names = ['Umeko-'+target for target in sorted(platforms)] + ['Umeko-provider-development']
download_args = [arg for name in artifact_names for arg in ('--name', name)]
gh('run','download',RUN,'--repo',REPO,'--dir',incoming,*download_args)
seen=set();sizes=[];component_asset_count=0
for metadata in incoming.rglob('build.json'):
    report=json.loads(metadata.read_text(encoding='utf-8'))
    target=report['platform'];assert target in ALL_PLATFORMS
    if target not in platforms:continue
    assert target not in seen
    assert report['build']['commit']==commit and report['build']['version']==version
    assert report['gui']=='passed' and report['pi']=='passed'
    if tuple(map(int,version.split('.'))) >= (0,6,1):assert report.get('terminal')=='passed'
    assert report['build']['node']['version']==node_version
    seen.add(target)
    suffix='.tar.gz' if target=='linux-x64' else '.zip'
    archive=metadata.with_name(report['archive'])
    assert archive.name.startswith('Umeko-'+version+'-'+target+'-') and archive.name.endswith(suffix)
    checksum=archive.with_name(archive.name+'.sha256')
    assert archive.stat().st_size>0
    digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    assert digest==report['sha256'] and checksum.read_text().split()[0]==digest
    shutil.copy2(metadata,publish/('Umeko-'+TAG+'-'+target+'.json'))
    for file in [archive,checksum]:shutil.copy2(file,publish/file.name)
    component_files = checked_git_bash(metadata.parent, report) + checked_ora_plugin(metadata.parent, report)
    for file in component_files:
        shutil.copy2(file, publish/file.name)
    component_asset_count += len(component_files)
    sizes.append((target,archive.stat().st_size))
    if target=='windows-x64':
        installer,check = checked_windows_installer(metadata.parent, report)
        for file in (installer,check):shutil.copy2(file,publish/file.name)
        sizes.append((target+' (MSI)',installer.stat().st_size))
    if target.startswith('macos-'):
        image = report['diskImage']
        assert image['name'] == archive.name.removesuffix('.zip')+'.dmg'
        disk = metadata.with_name(image['name']); check = disk.with_name(disk.name+'.sha256')
        assert disk.stat().st_size == image['bytes'] and image['bytes'] > 0
        digest = hashlib.sha256(disk.read_bytes()).hexdigest()
        assert digest == image['sha256'] and check.read_text().split() == [digest, disk.name]
        for file in [disk,check]: shutil.copy2(file,publish/file.name)
        if target == 'macos-arm64' and tuple(map(int, version.split('.'))) >= (0, 10, 4):
            from signed_release import use_signed_packages
            zip_bytes, dmg_bytes = use_signed_packages(REPO, TAG, report, publish, releases)
            sizes[-1] = (target, zip_bytes)
            sizes.append((target+' (DMG)', dmg_bytes))
        else:
            sizes.append((target+' (DMG)',image['bytes']))
assert seen==platforms
for name in ['umeko-provider-sdk-0.2.1.zip','develop-umeko-provider.zip']:
    matches=list(incoming.rglob(name));assert len(matches)==1
    shutil.copy2(matches[0],publish/name)
files=sorted(publish.iterdir(),key=lambda p:p.name.casefold())
assert len(files)==asset_count(platforms)-1+component_asset_count
(publish/'SHA256SUMS.txt').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in files),encoding='ascii',newline='\n')
files=sorted(publish.iterdir(),key=lambda p:p.stat().st_size)
release=next((r for r in releases if r['tag_name']==TAG),None)
if release and not release['draft'] and os.environ.get('REPLACE_EXISTING_RELEASE')=='true':
    from replace_release_assets import replace_published_release
    notes = release_notes((Path(__file__).resolve().parents[1]/'docs/releases'/('v'+version+'.md')).read_text(encoding='utf-8'), REPO, TAG, [f.name for f in files], platforms=platforms) + '\n'
    notes += 'Verified CI: https://github.com/'+REPO+'/actions/runs/'+RUN+'\n\n'
    notes += ''.join(f'- {p}: {n/1048576:.2f} MiB\n' for p,n in sizes)
    published = replace_published_release(REPO,TAG,commit,files,notes,gh,api,authorized=True)
    refresh_readmes(REPO,TAG,published['assets'],api,gh,platforms=platforms)
    print('Replaced same-version release:',published['html_url'],flush=True)
    with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as out:
        out.write('Replaced ['+TAG+']('+published['html_url']+') from verified build '+RUN+f'. All {len(files)} server-side asset digests verified.\n')
    raise SystemExit(0)
if release is None or release['draft']:
    notes=base/'notes.md'
    notes.write_text(
        release_notes((Path(__file__).resolve().parents[1]/'docs/releases'/('v'+version+'.md')).read_text(encoding='utf-8'), REPO, TAG, [f.name for f in files], platforms=platforms) + '\n'
        + 'Verified CI: https://github.com/' + REPO + '/actions/runs/' + RUN + '\n\n'
        + ''.join(f'- {p}: {n/1048576:.2f} MiB\n' for p, n in sizes), encoding='utf-8')
    payload=base/'create-release.json'
    payload.write_text(json.dumps({'tag_name':TAG,'target_commitish':commit,'name':TAG,
                                  'draft':True,'prerelease':minimal,'body':notes.read_text(encoding='utf-8')}),encoding='utf-8')
    if release is None:
        release=json.loads(gh('api','--method','POST',f'repos/{REPO}/releases','--input',payload))
    else:
        assert release['target_commitish']==commit
        gh('release', 'edit', TAG, '--repo', REPO, '--notes-file', notes)
assert release['target_commitish']==commit
rid=release['id']
for file in files:
    digest='sha256:'+hashlib.sha256(file.read_bytes()).hexdigest()
    for attempt in range(3):
        actual=api('releases/'+str(rid))
        row=next((r for r in actual['assets'] if r['name']==file.name),None)
        if row and file.name=='SHA256SUMS.txt' and row['digest']!=digest:
            assert actual['draft']
            previous=gh('release','download',TAG,'--repo',REPO,'--pattern',file.name,'--output','-')
            assert previous.splitlines()==file.read_text(encoding='ascii').splitlines(),'Checksum entries changed'
            gh('api','--method','DELETE','repos/'+REPO+'/releases/assets/'+str(row['id']))
            row=None
            print('Normalized draft checksum line endings to LF',flush=True)
        if row and row['state']=='uploaded':
            assert row['digest']==digest and row['size']==file.stat().st_size,file.name
            print('Verified:',file.name,flush=True);break
        assert actual['draft'],'Never modify a published release'
        if row:
            assert row['state']=='starter' and row['size']==0
            gh('api','--method','DELETE','repos/'+REPO+'/releases/assets/'+str(row['id']))
        result=subprocess.run(['gh','release','upload',TAG,str(file),'--repo',REPO],timeout=300)
        if result.returncode:time.sleep(3)
        else:
            uploaded=next(r for r in api('releases/'+str(rid))['assets'] if r['name']==file.name)
            assert uploaded['digest']==digest and uploaded['size']==file.stat().st_size
            print('Uploaded and verified:',file.name,flush=True)
            break
    else:raise RuntimeError('Asset upload failed: '+file.name)
actual=api('releases/'+str(rid))
assert {r['name'] for r in actual['assets']}=={f.name for f in files}
for file in files:
    row=next(r for r in actual['assets'] if r['name']==file.name)
    assert row['state']=='uploaded' and row['digest']=='sha256:'+hashlib.sha256(file.read_bytes()).hexdigest()
if actual['draft']:gh('release','edit',TAG,'--repo',REPO,'--draft=false',*(['--latest=false'] if minimal else ['--latest']))
published=api('releases/'+str(rid));assert not published['draft'] and published['prerelease']==minimal
if not minimal:
    latest=api('releases/latest');assert latest['tag_name']==TAG and not latest['prerelease']
assert api('git/ref/tags/'+TAG)['object']['sha']==commit
refresh_readmes(REPO, TAG, published['assets'], api, gh, platforms=platforms)
from release_retention import prune_releases
if platforms == select_platforms('all', version) and os.environ.get('PRUNE_PATCHES') == 'true':
    prune_releases(REPO, TAG, api, gh, verified_assets={row['name']: row['digest'] for row in actual['assets']})
else:
    print('Retaining older releases',flush=True)
print('Published:',published['html_url'],flush=True)
with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as out:
    out.write('Published ['+TAG+']('+published['html_url']+') from verified build ['+RUN+'](https://github.com/'+REPO+'/actions/runs/'+RUN+f'). All {len(files)} server-side asset digests verified.\n')
