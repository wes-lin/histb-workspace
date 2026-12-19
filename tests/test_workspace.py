"""Bootstrapping an existing developer checkout must not checkout/reset/fetch it."""
import importlib.util,json,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('workspace_paths',ROOT/'scripts/workspace.py')
workspace=importlib.util.module_from_spec(spec);spec.loader.exec_module(workspace)

class WorkspaceTests(unittest.TestCase):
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
