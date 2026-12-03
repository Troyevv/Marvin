import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / 'tests'))
from test_windows_release import PublishTests, release, REPO

mode = sys.argv[1]
directory = Path('release').resolve()
version, revision = os.environ['VERSION'], os.environ['REVISION']
notes = directory / 'release-notes.md'
history = directory / release.notes.ASSET
assert release.compose(REPO, '80' if mode == 'rehearsal' else '71', revision, version, notes)
release.verified_assets(directory, version, revision)
setup, = directory.glob('*-Setup.exe')
package, = directory.glob('*-full.nupkg')
with setup.open('rb') as stream:
    assert stream.read(2) == b'MZ'
with ZipFile(package) as bundle:
    v, = [n for n in bundle.namelist() if re.fullmatch(r'lib/[^/]+/VERSION\.txt', n)]
    prefix = v.removesuffix('VERSION.txt')
    assert bundle.read(v).decode().strip() == version
    assert bundle.read(prefix+'REVISION.txt').decode().strip() == revision
    public = base64.b64decode(bundle.read(prefix+'update-key.txt').strip(),validate=True)
    assert len(public)==32 and bundle.getinfo(prefix+'Marvin.exe').file_size > 0
    assert bundle.testzip() is None
print(version,revision)
for asset in [setup, package]:
    print(asset.name,asset.stat().st_size,release.digest(asset))
if mode == 'historical':
    assert public == base64.b64decode(os.environ['PRODUCTION_PUBLIC_KEY'].strip(), validate=True)
    print('Embedded key matches the configured public key.')
    sys.exit(0)
# Published Ed25519 test vector 1 in RFC 8032 section 7.1. Never a production key.
assert public.hex() == 'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a'
assert public != base64.b64decode(os.environ['PRODUCTION_PUBLIC_KEY'].strip(), validate=True)
seed = bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')

sign_args=[sys.executable, str(root/'packaging/update-manifest.py'), str(directory),version,revision,str(history)]
subprocess.run(sign_args,env={**os.environ,'MARVIN_SIGNING_KEY':base64.b64encode(seed).decode()},check=True)
manifest = directory/'marvin-update.json'
verifier = Ed25519PublicKey.from_public_bytes(public)
for document in [manifest,history]:
    signature=base64.b64decode(Path(str(document)+'.sig').read_bytes(),validate=True)
    verifier.verify(signature,document.read_bytes())
    print(document.name,release.digest(document),'Ed25519 OK')
assert json.loads(history.read_bytes())['manifest']==release.digest(manifest)
assert json.loads(manifest.read_bytes())['channel']=='Preview'
test=PublishTests()
test.setUp()
try:
    release.publish(REPO,version,revision,notes,directory)
    expected = {p.name for p in [setup,package,manifest,history,*directory.glob('*.sig'),*release.verified_assets(directory,version,revision)]}
    assert len(expected)==9
    assert {a['name'] for a in test.releases[version]['assets']} == expected
    assert not test.releases[version]['draft']
    assert test.attempts==[('create',version),('upload',version),('edit',version)]
    print('Simulated GitHub writes: draft, upload with digest comparison, publish; nine assets verified')
finally:
    test.doCleanups()


import base64
import hashlib
import json
import tempfile
from pathlib import Path
from zipfile import ZipFile
from cryptography.exceptions import InvalidSignature
from marvin.updates.feed import MANIFEST, signed_release
from marvin.updates.history import History
from marvin import release_notes as notes

root = directory
package, = root.glob('*-full.nupkg')
with ZipFile(package) as z:
    member, = [n for n in z.namelist() if n.endswith('/update-key.txt')]
    key = z.read(member).strip()
data = (root/MANIFEST).read_bytes()
sig = (root/(MANIFEST+'.sig')).read_bytes()
release = signed_release(data,sig,key)
assert release.filename == package.name
with tempfile.TemporaryDirectory() as tmp:
    store = History(Path(tmp),key)
    store.directory.mkdir()
    target = store.directory/(release.version+'.json')
    target.write_bytes((root/notes.ASSET).read_bytes())
    target.with_suffix('.sig').write_bytes((root/(notes.ASSET+'.sig')).read_bytes())
    h = hashlib.sha256(data).hexdigest()
    assert store.read(release.version,manifest=h,revision=release.revision)['entries']
    target.write_bytes(target.read_bytes()+b' ')
    try:
        store.read(release.version,manifest=h,revision=release.revision)
    except InvalidSignature:
        pass
    else:
        raise AssertionError('Tampered release history accepted')
try:
    signed_release(data+b' ',sig,key)
except InvalidSignature:
    pass
else:
    raise AssertionError('Tampered manifest accepted')
print('Marvin client accepted both signed documents and rejected both tampered documents.')
