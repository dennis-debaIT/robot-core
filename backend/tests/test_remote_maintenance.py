"""Fernwartungs-Agent (app/modules/remote)."""
import base64
import datetime
import hashlib
from types import SimpleNamespace

import pytest

from app.modules.remote import agent, normalize_config


def _self_signed() -> tuple[bytes, str]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    spki = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return cert.public_bytes(serialization.Encoding.DER), base64.b64encode(hashlib.sha256(spki).digest()).decode()


def _fake_ws(der):
    sslobj = SimpleNamespace(getpeercert=lambda binary_form=False: der)
    return SimpleNamespace(transport=SimpleNamespace(get_extra_info=lambda k: sslobj))


def test_pin_accepts_only_known_server_key(monkeypatch):
    der, pin = _self_signed()
    assert agent.spki_pin(der) == pin
    monkeypatch.setattr(agent, "SERVER_PINS", (pin,))
    agent._check_pin(_fake_ws(der))                     # passt
    other, _ = _self_signed()
    with pytest.raises(agent.PinError):
        agent._check_pin(_fake_ws(other))               # fremder Server
    with pytest.raises(agent.PinError):
        agent._check_pin(_fake_ws(None))


def test_targets_are_fixed_and_local():
    assert set(agent.TARGETS) == {"ssh", "web", "devtools"}
    assert all(host == "127.0.0.1" for host, _, _ in agent.TARGETS.values())


def test_enabled_by_default():
    assert normalize_config({})["enabled"] is True
    assert normalize_config({"enabled": False})["enabled"] is False


def test_secret_is_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "_SECRET_FILE", tmp_path / "remote_secret")
    s1 = agent._secret()
    assert len(s1) >= 32 and agent._secret() == s1


def test_status_and_toggle(temp_db):
    from app.modules.remote import router as _r  # noqa: F401
    import importlib
    router = importlib.import_module("app.modules.remote.router")
    st = router.remote_status()
    assert st["enabled"] is True and {t["id"] for t in st["targets"]} == {"ssh", "web", "devtools"}
    assert router.set_remote({"enabled": False})["enabled"] is False
    assert router.set_remote({"enabled": True})["enabled"] is True


def _req(host: str, proof: str | None):
    from starlette.requests import Request
    headers = [(b"x-erika-remote", proof.encode())] if proof is not None else []
    return Request({"type": "http", "method": "GET", "path": "/admin/pin/status", "headers": headers,
                    "client": (host, 1234), "query_string": b""})


def test_remote_proof_skips_pin_only_with_proof_over_loopback(tmp_path, monkeypatch):
    from app.api import admin_auth
    monkeypatch.setattr(agent, "_SECRET_FILE", tmp_path / "remote_secret")
    monkeypatch.setattr(agent, "_enabled", lambda: True)
    assert agent.remote_proof() == ""                       # ohne Geheimnis kein Nachweis
    assert not admin_auth.is_remote_maintenance(_req("127.0.0.1", ""))
    secret = agent._secret()
    proof = hashlib.sha256(secret.encode()).hexdigest()
    assert agent.remote_proof() == proof
    assert admin_auth.is_remote_maintenance(_req("127.0.0.1", proof))
    assert not admin_auth.is_remote_maintenance(_req("127.0.0.1", None))          # Kiosk-Bildschirm
    assert not admin_auth.is_remote_maintenance(_req("127.0.0.1", "0" * 64))      # falscher Nachweis
    assert not admin_auth.is_remote_maintenance(_req("192.168.1.50", proof))      # nicht über den Tunnel
    monkeypatch.setattr(agent, "_enabled", lambda: False)
    assert not admin_auth.is_remote_maintenance(_req("127.0.0.1", proof))         # Fernwartung aus


def test_pin_status_reports_remote_session(tmp_path, monkeypatch, temp_db):
    from app.api.routers import admin_pin
    monkeypatch.setattr(agent, "_SECRET_FILE", tmp_path / "remote_secret")
    monkeypatch.setattr(agent, "_enabled", lambda: True)
    proof = hashlib.sha256(agent._secret().encode()).hexdigest()
    assert admin_pin.pin_status(_req("127.0.0.1", proof))["session"] is True
    st = admin_pin.pin_status(_req("127.0.0.1", None))
    assert st["session"] is False and st["remote"] is False
