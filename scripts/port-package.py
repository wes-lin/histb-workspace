#!/usr/bin/env python3
"""Fingerprinted ports/runtime packages; validate every installed byte before reuse."""
import argparse,hashlib,json,os,subprocess
from pathlib import Path

def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def tree(root):
 return {str(p.relative_to(root)):sha(p) for p in sorted(root.rglob('*'))
         if p.is_file() and '.git' not in p.parts and '__pycache__' not in p.parts
         and p.name!='package.json'}

def fingerprint(repo):
 cc=Path(os.environ['CC']);runtime=Path(os.environ['HISTB_RUNTIME_PREFIX'])
 vendor=Path(os.environ['HISTB_VENDOR_LIB'])/'libMali.so'
 recipe={name:value for name,value in tree(repo).items()
         if not name.endswith('.md') and name!='.gitignore' and not name.startswith('tests/')}
 inputs={'recipe':recipe,'compiler':{'path':str(cc),'sha256':sha(cc)},
         'sysroot':os.environ['HISTB_SYSROOT'],'target':'aarch64-vendor-glibc222',
         'profile_sha256':sha(Path(os.environ['HISTB_WORKSPACE_ROOT'])/'scripts/target-env.sh'),
         'binary_cleanup_sha256':sha(Path(os.environ['HISTB_WORKSPACE_ROOT'])/'scripts/strip-host-paths.py')}
 for name,p in [('runtime',runtime/'package.json'),('mali',vendor)]:
  if p.is_file():inputs[name]=sha(p)
 # The C runtime is part of the ABI identity, not merely the compiler version.
 sysroot=Path(os.environ['HISTB_SYSROOT'])
 for libc in [sysroot/'lib64/libc.so.6',sysroot/'lib/libc.so.6']:
  if libc.is_file():inputs['libc']=sha(libc);break
 return hashlib.sha256(json.dumps(inputs,sort_keys=True).encode()).hexdigest()

def verify(package):
 meta=json.loads((package/'package.json').read_text())
 if tree(package)!=meta['files']:raise ValueError('Package content changed: '+str(package))
 return meta

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['record','current','verify']);p.add_argument('package',type=Path);p.add_argument('--repo',type=Path);a=p.parse_args()
 try:
  if a.action=='record':
   meta={'schema':1,'target':'hi3798mv200','abi':'aarch64-vendor-glibc222','input_sha256':fingerprint(a.repo),'files':tree(a.package)}
   (a.package/'package.json').write_text(json.dumps(meta,indent=2)+'\n')
  else:
   meta=verify(a.package)
   if a.action=='current' and meta['input_sha256']!=fingerprint(a.repo):raise ValueError('Build inputs changed')
 except (OSError,ValueError,KeyError) as e:raise SystemExit(str(e))
