"""Package tampering and toolchain/runtime ABI changes must prevent binary reuse."""
import importlib.util,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('port_package',ROOT/'scripts/port-package.py')
package=importlib.util.module_from_spec(spec);spec.loader.exec_module(package)

class PackageTests(unittest.TestCase):
 def test_changed_binary_compiler_or_runtime_invalidates_receipt(self):
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp);repo=root/'repo';repo.mkdir();(repo/'build.sh').write_text('recipe')
   cc=root/'gcc';cc.write_bytes(b'compiler')
   runtime=root/'runtime';runtime.mkdir();(runtime/'package.json').write_text('runtime1')
   out=root/'package';out.mkdir();(out/'engine').write_bytes(b'engine')
   env={'CC':str(cc),'HISTB_RUNTIME_PREFIX':str(runtime),'HISTB_VENDOR_LIB':str(root),
        'HISTB_SYSROOT':str(root/'sysroot'),'HISTB_WORKSPACE_ROOT':str(ROOT)}
   with patch.dict(os.environ,env):
    fp=package.fingerprint(repo)
    (out/'package.json').write_text(json.dumps({'input_sha256':fp,'files':package.tree(out)}))
    self.assertEqual(package.verify(out)['input_sha256'],fp)
    (out/'engine').write_bytes(b'tampered')
    with self.assertRaises(ValueError):package.verify(out)
    (repo/'README.md').write_text('documentation-only change')
    self.assertEqual(fp,package.fingerprint(repo))
    cc.write_bytes(b'new compiler');self.assertNotEqual(fp,package.fingerprint(repo))
    cc.write_bytes(b'compiler');(runtime/'package.json').write_text('runtime2')
    self.assertNotEqual(fp,package.fingerprint(repo))

if __name__=='__main__':unittest.main()
