"""Stdlib bootstrap security tests: only synthetic releases and temporary directories."""
import copy,json,py_compile,shutil,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from tools.eva_updater.tests.test_updater import release_fixture,put
from tools.eva_updater.common import sha256,write_json,read_json,UpdateError
from tools.eva_updater.release import Release
from tools.eva_updater.pilot_bootstrap import extracted,verify_distribution,dispatch,BootstrapError

class PilotBootstrapTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(prefix='eva-boot-TEST-');self.base=Path(self.tmp.name)
  self.release=release_fixture(self.base/'release-source');self.root=self.base/'pilot';self.root.mkdir()
  put(self.root,'pilot_bootstrap.py','FLAG="TEST"\n')
  self.zip=self.root/'release/original.zip';self.zip.parent.mkdir()
  self.make_zip();self.pin=sha256(self.zip);self.save_delivery()
 def tearDown(self):self.tmp.cleanup()
 def make_zip(self):
  with zipfile.ZipFile(self.zip,'w',zipfile.ZIP_DEFLATED) as z:
   for p in self.release.root.rglob('*'):
    if p.is_file():z.write(p,'frozen/'+p.relative_to(self.release.root).as_posix())
 def save_delivery(self):write_json(self.root/'delivery-checksums.json',{p.relative_to(self.root).as_posix():sha256(p) for p in self.root.rglob('*') if p.is_file() and p.name!='delivery-checksums.json'})
 def extract(self):
  with tempfile.TemporaryDirectory(prefix='eva-loaded-TEST-') as d:
   root=extracted(self.zip,sha256(self.zip),d);return Release(root).fingerprint
 def test_pristine_zip_and_distribution_pass(self):
  verify_distribution(self.root,self.zip,self.pin);self.assertEqual(self.extract(),self.release.fingerprint)
 def test_valid_registered_python_cache_is_inert(self):
  py_compile.compile(str(self.root/'pilot_bootstrap.py'),doraise=True)
  verify_distribution(self.root,self.zip,self.pin)
 def test_legacy_known_updater_cache_is_inert(self):
  put(self.root,'upgrade/updater/__pycache__/entry.cpython-312.pyc',b'INERT-NEVER-EXECUTED')
  verify_distribution(self.root,self.zip,self.pin)
 def test_unknown_cache_module_rejected(self):
  put(self.root,'upgrade/updater/__pycache__/evil.cpython-312.pyc',b'evil')
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_pyc_outside_explicit_cache_directory_rejected(self):
  put(self.root,'upgrade/updater/entry.pyc',b'unknown')
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_unknown_executable_rejected(self):
  put(self.root,'evil.py','raise SystemExit("EVIL")')
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_unknown_non_executable_rejected(self):
  put(self.root,'extra.txt','unknown')
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_symlink_even_named_as_cache_rejected(self):
  target=put(self.base,'outside','private');cache=self.root/'__pycache__';cache.mkdir();(cache/'pilot_bootstrap.cpython-312.pyc').symlink_to(target)
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_missing_business_file_inside_zip_rejected(self):
  (self.release.package/'backend/main.py').unlink();self.make_zip()
  with self.assertRaises(BootstrapError):self.extract()
 def test_tampered_business_file_inside_zip_rejected(self):
  put(self.release.package,'backend/main.py','BAD');self.make_zip()
  with self.assertRaises(BootstrapError):self.extract()
 def test_unknown_file_even_cache_inside_zip_rejected(self):
  put(self.release.root,'updater/__pycache__/entry.cpython-312.pyc',b'injected');self.make_zip()
  with self.assertRaises(BootstrapError):self.extract()
 def test_original_zip_pin_still_rejects_recomputed_zip(self):
  with self.zip.open('ab') as f:f.write(b'TAMPER')
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_finder_metadata_only_in_registered_directory(self):
  put(self.root,'.DS_Store',b'MAC metadata');verify_distribution(self.root,self.zip,self.pin)
  put(self.root,'unknown/.DS_Store',b'invalid context')
  with self.assertRaises(BootstrapError):verify_distribution(self.root,self.zip,self.pin)
 def test_source_override_not_forwarded(self):
  with self.assertRaises(BootstrapError):dispatch('check',self.zip,self.pin,['--bundle','OTHER'])
 def test_dispatch_never_loads_outer_cached_module(self):
  put(self.root,'upgrade/updater/__pycache__/entry.cpython-312.pyc',b'POISON')
  def run(command,env):
   self.assertIn('-B',command);self.assertIn('-I',command)
   self.assertNotIn(str(self.root/'upgrade'),command[3]);self.assertEqual(env['PYTHONDONTWRITEBYTECODE'],'1')
   self.assertEqual(Path(command[3]).read_text(),'# standalone\n')
   from types import SimpleNamespace
   return SimpleNamespace(returncode=0)
  # Fixture entry is named entry.py; copy the same harmless registered code to cli.py.
  p=self.release.root/'updater/cli.py';shutil.copy2(self.release.root/'updater/entry.py',p)
  checks=read_json(self.release.root/'checksums.json');checks['updater/cli.py']=sha256(p);write_json(self.release.root/'checksums.json',checks)
  m=read_json(self.release.root/'manifest.json');m['checksums_sha256']=sha256(self.release.root/'checksums.json');write_json(self.release.root/'manifest.json',m)
  self.make_zip()
  with patch('tools.eva_updater.pilot_bootstrap.subprocess.run',run):self.assertEqual(dispatch('check',self.zip,sha256(self.zip)),0)
