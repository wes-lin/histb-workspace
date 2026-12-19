#!/usr/bin/env python3
"""Resolve registered source repositories, inspect locks, and safely fetch new checkouts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OVERRIDES = {'sdk':'HISTB_SDK_ROOT','debian':'HISTB_DEBIAN_ROOT','hisielec':'HISTB_HISIELEC_ROOT',
             'emuelec':'HISTB_EMUELEC_PROJECT','sdlpal':'HISTB_SDLPAL_ROOT','revc':'HISTB_REVC_ROOT'}

def manifest():
    return json.loads((ROOT / 'workspace.lock.json').read_text())

def repository(name):
    record = manifest()['repositories'][name]
    if name == 'linux': return repository('sdk') / 'source/kernel/linux-6.12.y'
    return Path(os.environ.get(OVERRIDES.get(name,''), ROOT / record['path'])).resolve()

def git(path,*args,check=True):
    return subprocess.run(['git','-C',str(path),*args],capture_output=True,text=True,check=check)

def status(strict=False):
    bad = False
    for name,record in manifest()['repositories'].items():
        path = repository(name)
        head = git(path,'rev-parse','--verify','HEAD',check=False)
        dirty = git(path,'status','--porcelain','--untracked-files=normal',check=False)
        actual = head.stdout.strip() if not head.returncode else None
        flags=[]
        if actual != record['revision']: flags.append('REVISION-MISMATCH')
        if not actual: flags.append('NO-COMMIT')
        if dirty.stdout.strip():flags.append('LOCAL-CHANGES')
        print(name, actual or '-', ','.join(flags) or 'OK', str(path))
        bad |= bool(flags) or bool(dirty.returncode)
    if strict and bad:raise SystemExit('Release lock verification failed; commit/publish local work and update workspace.lock.json first')

def update_lock():
    data=manifest()
    for name,record in data['repositories'].items():
        path=repository(name)
        head=git(path,'rev-parse','--verify','HEAD',check=False)
        dirty=git(path,'status','--porcelain','--untracked-files=normal',check=False)
        if head.returncode or dirty.returncode or dirty.stdout.strip():
            raise SystemExit('Cannot lock uncommitted repository: '+name)
        record['revision']=head.stdout.strip()
        remote=git(path,'remote','get-url','origin',check=False)
        record['url']=remote.stdout.strip() or None
        if not record['url']:
            raise SystemExit('Configure/publish origin before locking: '+name)
    target=ROOT/'workspace.lock.json'
    temporary=target.with_suffix('.json.new')
    temporary.write_text(json.dumps(data,indent=2)+'\n')
    temporary.replace(target)

def bootstrap(depth=0):
    for name,record in manifest()['repositories'].items():
        path=ROOT/record['path']
        if path.exists():
            if not (path/'.git').exists():
                raise SystemExit('Existing source is not an explicit Git checkout: '+str(path))
            print('Keep existing checkout:',name,path)
            continue
        # Adopt the old layout without renaming files or invalidating build paths.
        legacy=ROOT/record.get('legacy_path','__absent__')
        if legacy.is_dir():
            path.parent.mkdir(parents=True,exist_ok=True)
            path.symlink_to(os.path.relpath(legacy,path.parent),target_is_directory=True)
            continue
        if record.get('managed_separately') and (path/'.git').exists():continue
        if not record.get('url') or not record.get('revision'):
            raise SystemExit('No published URL/revision for '+name+'; provide its checkout before bootstrapping')
        if path.is_symlink():raise SystemExit('Refusing to overwrite broken source alias: '+str(path))
        path.parent.mkdir(parents=True,exist_ok=True)
        path.parent.mkdir(parents=True,exist_ok=True)
        if depth:
            # Fetch the lock's exact revision without unrelated branch history.
            # Publish the directory only after a complete checkout succeeds.
            with tempfile.TemporaryDirectory(prefix='.histb-source-',dir=path.parent) as temp:
                checkout=Path(temp)/'source'
                subprocess.run(['git','init','-q',str(checkout)],check=True)
                subprocess.run(['git','-C',str(checkout),'remote','add','origin',record['url']],check=True)
                subprocess.run(['git','-C',str(checkout),'fetch','--no-tags','--depth',str(depth),
                                'origin',record['revision']],check=True)
                subprocess.run(['git','-C',str(checkout),'checkout','--detach','FETCH_HEAD'],check=True)
                checkout.rename(path)
        else:
            subprocess.run(['git','clone','--no-checkout',record['url'],str(path)],check=True)
            subprocess.run(['git','-C',str(path),'checkout','--detach',record['revision']],check=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['path','status','verify','bootstrap','lock'])
    p.add_argument('name',nargs='?')
    p.add_argument('--depth',type=int,default=0,help='shallow history for newly bootstrapped repositories')
    a=p.parse_args()
    if a.depth<0 or (a.depth and a.action!='bootstrap'):p.error('--depth requires bootstrap and a nonnegative value')
    if a.action=='path':print(repository(a.name))
    elif a.action=='bootstrap':bootstrap(a.depth)
    elif a.action=='lock':update_lock()
    else:status(a.action=='verify')
