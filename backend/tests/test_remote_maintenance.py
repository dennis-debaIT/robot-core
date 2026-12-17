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


def test_status_and_toggle(monkeypatch):
    from app.modules.remote import router as _r  # noqa: F401
    import importlib
    router = importlib.import_module("app.modules.remote.router")
    st = router.remote_status()
    assert st["enabled"] is True and {t["id"] for t in st["targets"]} == {"ssh", "web", "devtools"}
    assert router.set_remote({"enabled": False})["enabled"] is False
    assert router.set_remote({"enabled": True})["enabled"] is True
