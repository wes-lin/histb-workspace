#!/usr/bin/env python3
"""Download locked source archives atomically; never accept unchecked archives."""
import argparse,hashlib,os,tempfile,urllib.request
from pathlib import Path

def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def fetch(lock,cache):
 cache.mkdir(parents=True,exist_ok=True)
 for line in lock.read_text().splitlines():
  if not line or line.startswith('#'):continue
  name,sha,url=line.split('|',2)
  if Path(name).name!=name:raise ValueError('unsafe archive name')
  dest=cache/name
  if dest.exists():
   if digest(dest)!=sha:raise ValueError('Source archive checksum mismatch: '+str(dest))
   continue
  print('Fetch:',name,flush=True)
  fd,temp=tempfile.mkstemp(prefix='download-',dir=cache);os.close(fd);temp=Path(temp)
  try:
   with urllib.request.urlopen(url,timeout=60) as src,temp.open('wb') as out:
    import shutil;shutil.copyfileobj(src,out)
   if digest(temp)!=sha:raise ValueError('Downloaded archive checksum mismatch: '+name)
   temp.replace(dest)
  finally:temp.unlink(missing_ok=True)
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('lock',type=Path);p.add_argument('--cache',type=Path,required=True);a=p.parse_args();fetch(a.lock,a.cache)
