from __future__ import annotations
import datetime as dt
import hashlib
import json
import os
import platform
import secrets
import ssl
import threading
from pathlib import Path


def default_home():
    if platform.system() == 'Windows':
        return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'SwitchDesk'
    return Path.home() / 'Library' / 'Application Support' / 'SwitchDesk' if platform.system() == 'Darwin' else Path.home() / '.local/share/switchdesk'


class Store:
    def __init__(self, home: Path):
        self.home = home
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.path = home / 'settings.json'
        self.data = {'id': secrets.token_hex(16), 'name': platform.node() or platform.system(),
                     'platform': platform.system(), 'peer': None, 'display': '', 'input': 0,
                     'alternate_input': False, 'clipboard': False,
                     'receive_dir': str(home / 'Received'), 'history': []}
        if self.path.exists():
            self.data.update(json.loads(self.path.read_text('utf-8')))
        self.save()

    def save(self):
        with self.lock:
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), 'utf-8')
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)

    def update(self, **kwargs):
        with self.lock:
            self.data.update(kwargs)
            self.save()

    def record(self, item):
        with self.lock:
            self.data['history'] = [item] + self.data['history'][:49]
            self.save()

    def identity(self):
        return {k: self.data[k] for k in ('id', 'name', 'platform')}


def ensure_certificate(home: Path):
    cert, key = home / 'device.crt', home / 'device.key'
    # The Windows host generates a fresh device key with Go's standard library.
    # Existing certificates need only the Python standard library, so the offline
    # Windows bundle does not need pip or cryptography wheels.
    if cert.exists() and key.exists():
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
        der = ssl.PEM_cert_to_DER_cert(cert.read_text('ascii'))
        return cert, key, hashlib.sha256(der).hexdigest()
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    if not cert.exists() or not key.exists():
        private = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'SwitchDesk device')])
        now = dt.datetime.now(dt.timezone.utc)
        certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                       .public_key(private.public_key()).serial_number(x509.random_serial_number())
                       .not_valid_before(now - dt.timedelta(minutes=5))
                       .not_valid_after(now + dt.timedelta(days=3650))
                       .sign(private, hashes.SHA256()))
        key.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        os.chmod(key, 0o600)
        cert.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    certificate = x509.load_pem_x509_certificate(cert.read_bytes())
    fingerprint = hashlib.sha256(certificate.public_bytes(serialization.Encoding.DER)).hexdigest()
    return cert, key, fingerprint


def safe_name(name: str):
    # The wire format always carries a single basename. Folder trees are sent as ZIP files.
    if not name or len(name) > 200 or name in ('.', '..') or any(c in name for c in '/\\\x00:'):
        raise ValueError('文件名称无效')
    if any(ord(c) < 32 for c in name) or name.endswith((' ', '.')):
        raise ValueError('文件名称无效')
    if name.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1,10)), *(f'LPT{i}' for i in range(1,10))}:
        raise ValueError('文件名称在 Windows 上不可用')
    return name


def unique_destination(directory: Path, name: str):
    name = safe_name(name)
    directory.mkdir(parents=True, exist_ok=True)
    base = directory / name
    for i in range(10000):
        candidate = base if i == 0 else base.with_name(f'{base.stem} ({i}){base.suffix}')
        try:
            # Reserve without overwriting existing files or following a symlink.
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            return candidate
        except FileExistsError:
            continue
    raise ValueError('同名文件太多，请更换文件名')
