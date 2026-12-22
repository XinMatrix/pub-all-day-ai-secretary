"""Generate a LAN-only server certificate and the APK's public assets."""
import datetime as dt
import ipaddress
import sys
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as enc
from cryptography.hazmat.primitives.asymmetric import rsa


def init(root, host):
    ip = ipaddress.IPv4Address(host)
    if not ip.is_private or ip.is_loopback:
        raise ValueError("Choose a private LAN IPv4 address")
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    keyfile = root / "server.key"
    if keyfile.exists():
        if (assets / "host").read_text() != host:
            raise ValueError("Address changed. Use a new working directory and rebuild.")
        return
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=90))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), critical=False)
            .sign(key, hashes.SHA256()))
    keyfile.write_bytes(key.private_bytes(enc.Encoding.PEM, enc.PrivateFormat.PKCS8, enc.NoEncryption()))
    (root / "server.pem").write_bytes(cert.public_bytes(enc.Encoding.PEM))
    (assets / "peer.der").write_bytes(cert.public_bytes(enc.Encoding.DER))
    (assets / "host").write_text(host, encoding="ascii")


if __name__ == "__main__":
    init(Path(sys.argv[1]), sys.argv[2])
