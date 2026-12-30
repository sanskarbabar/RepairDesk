"""Serve RepairDesk over persistent HTTPS on the building Wi-Fi."""
import argparse
import ipaddress
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cheroot import wsgi
from cheroot.ssl.builtin import BuiltinSSLAdapter
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from repairdesk_app.mobile import app_for, UNIT


def credentials(address):
    directory = Path(os.environ["LOCALAPPDATA"]) / "RepairDesk" / "tls"
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    root_file = directory / "RepairDesk-CA.cer"
    root_key_file = directory / "ca-private.pem"
    pem = serialization.Encoding.PEM

    def write_key(path, key):
        path.write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))

    def builder(name, key, issuer, days):
        return (x509.CertificateBuilder().subject_name(name).issuer_name(issuer)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=days)))

    if root_file.exists() or root_key_file.exists():
        ca = x509.load_der_x509_certificate(root_file.read_bytes())
        signer = serialization.load_pem_private_key(root_key_file.read_bytes(), password=None)
    else:
        signer = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RepairDesk local Wi-Fi CA")])
        ca = (builder(name, signer, name, 3650)
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .sign(signer, hashes.SHA256()))
        write_key(root_key_file, signer)
        root_file.write_bytes(ca.public_bytes(serialization.Encoding.DER))
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(address))])
    cert = (builder(name, key, ca.subject, 180)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(signer, hashes.SHA256()))
    chain = directory / "server.pem"
    private = directory / "server-private.pem"
    chain.write_bytes(cert.public_bytes(pem) + ca.public_bytes(pem))
    write_key(private, key)
    return root_file, chain, private


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ip", required=True, type=ipaddress.IPv4Address)
    p.add_argument("--db", default="demo.sqlite")
    p.add_argument("--rooms", default="A-101,B-204,C-301")
    args = p.parse_args()
    rooms = [r.strip().upper() for r in args.rooms.split(",")]
    if not all(UNIT.fullmatch(r) for r in rooms):
        p.error("Use room numbers like B-204.")
    root, chain, key = credentials(args.ip)
    base = f"https://{args.ip}:8443"
    app = app_for(args.db, rooms, base)
    server = wsgi.Server(("0.0.0.0", 8443), app)
    server.ssl_adapter = BuiltinSSLAdapter(str(chain), str(key))
    print(f"Trust this public certificate on the phone: {root}\nQR cards (this laptop only): https://127.0.0.1:8443/cards", flush=True)
    try:
        server.start()
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":
    main()
