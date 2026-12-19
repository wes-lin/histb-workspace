"""Bootstrapping an existing developer checkout must not checkout/reset/fetch it."""
import importlib.util,json,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('workspace_paths',ROOT/'scripts/workspace.py')
workspace=importlib.util.module_from_spec(spec);spec.loader.exec_module(workspace)

class WorkspaceTests(unittest.TestCase):
 def test_shallow_bootstrap_checks_out_the_locked_commit_not_remote_head(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);origin=root/'origin';origin.mkdir()
   def git(*args):return subprocess.run(['git','-C',str(origin),*args],check=True,capture_output=True,text=True)
   git('init','-q')
   source=origin/'source.c';source.write_text('locked source')
   git('add','source.c');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','locked')
   locked=git('rev-parse','HEAD').stdout.strip()
   source.write_text('newer source')
   git('add','source.c');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','newer')
   (root/'workspace.lock.json').write_text(json.dumps({'repositories':{'sdk':{
    'path':'sources/sdk','url':str(origin),'revision':locked}}}))
   with patch.object(workspace,'ROOT',root):workspace.bootstrap(depth=1)
   checkout=root/'sources/sdk'
   self.assertEqual((checkout/'source.c').read_text(),'locked source')
   self.assertEqual(subprocess.check_output(['git','-C',str(checkout),'rev-parse','--is-shallow-repository'],text=True).strip(),'true')

 def test_failed_shallow_fetch_does_not_publish_a_partial_checkout(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);origin=root/'origin';origin.mkdir()
   subprocess.run(['git','init','-q',str(origin)],check=True)
   (root/'workspace.lock.json').write_text(json.dumps({'repositories':{'sdk':{
    'path':'sources/sdk','url':str(origin),'revision':'f'*40}}}))
   with patch.object(workspace,'ROOT',root),self.assertRaises(subprocess.CalledProcessError):workspace.bootstrap(depth=1)
   self.assertFalse((root/'sources/sdk').exists())
   self.assertEqual(list((root/'sources').iterdir()),[])

 def test_bootstrap_retains_dirty_checkout_and_head(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);repo=root/'sources/sdk';repo.mkdir(parents=True)
   subprocess.run(['git','init','-q',str(repo)],check=True)
   source=repo/'local-driver.c';source.write_text('uncommitted developer work')
   head=(repo/'.git/HEAD').read_bytes()
   (root/'workspace.lock.json').write_text(json.dumps({'repositories':{'sdk':{
    'path':'sources/sdk','url':'https://invalid.example/sdk.git','revision':'0'*40}}}))
   with patch.object(workspace,'ROOT',root),patch.object(workspace.subprocess,'run',side_effect=AssertionError('existing checkout must not invoke git/network')):
    workspace.bootstrap()
   self.assertEqual(source.read_text(),'uncommitted developer work')
   self.assertEqual((repo/'.git/HEAD').read_bytes(),head)

if __name__=='__main__':unittest.main()
