"""Lizenz auf eine frühere Gerätekennung: Erika lässt sie selbst neu ausstellen, ohne etwas zu verlieren."""
import base64
import io
import json
import urllib.error

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

OWN, OLD = "mac-neu", "mac-alt"


@pytest.fixture()
def dev(temp_db, tmp_path, monkeypatch):
    from app.api.routers import license as R
    from app.services import license_service as S
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(S, "_PUBLIC_KEY_B64", base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode())
    file = tmp_path / "license.json"
    monkeypatch.setattr(S, "_LICENSE_FILE", file)
    monkeypatch.setattr(S.LicenseService, "device_id", staticmethod(lambda: OWN))
    editions, asked, warned = [], [], []
    monkeypatch.setattr(R.FeatureService, "set_edition", lambda self, e: editions.append(e))
    monkeypatch.setattr(R.AuditService, "log_warn", lambda self, **k: warned.append(k["message"]))

    def lic(device, **more):
        body = {"license_key": "TEST-1", "email": "a@example.org", "plan": "family", "device_id": device, "sync_jwt": "s-" + device, "sync_url": "https://sync.example", **more}
        return {**body, "signature": base64.b64encode(key.sign(S._canonical(body))).decode()}
    box = {"answer": lambda code, device: lic(device)}

    def activate(code, device):
        asked.append((code, device))
        got = box["answer"](code, device)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(R, "_server_activate", activate)
    box.update(R=R, lic=lic, asked=asked, warned=warned, editions=editions, put=lambda d: file.write_text(json.dumps(d), encoding="utf-8"), read=lambda: json.loads(file.read_text(encoding="utf-8")))
    return box


def test_old_id_is_corrected_and_the_pairing_stays(dev):
    dev["put"]({**dev["lic"](OLD), "sync_device_token": "gekoppelt"})
    assert dev["R"].license_status()["bound_to"] == OLD
    assert dev["R"].renew_license() == "family"
    now = dev["read"]()
    assert (now["device_id"], now["license_key"], now["sync_device_token"]) == (OWN, "TEST-1", "gekoppelt")
    assert dev["R"].license_status()["bound_to"] == "" and dev["asked"] == [("TEST-1", OWN)]
    dev["R"].renew_license()
    assert len(dev["asked"]) == 1 and set(dev["editions"]) == {"family"}


@pytest.mark.parametrize("device", [OWN, ""])
def test_fitting_license_is_left_alone(dev, device):
    dev["put"](dev["lic"](device))
    assert dev["R"].renew_license() == "family" and dev["asked"] == []


@pytest.mark.parametrize("answer,word", [
    (lambda d: urllib.error.HTTPError("u", 409, "x", {}, io.BytesIO()), "Gerätelimit"), (lambda d: OSError("weg"), "OSError"), (lambda d: d["lic"](OWN, plan="plus"), "passt nicht"),
    (lambda d: d["lic"]("mac-fremd"), "passt nicht"), (lambda d: d["lic"](OWN, sync_url=""), "passt nicht"), (lambda d: {**d["lic"](OWN), "plan": "plus"}, "passt nicht")])
def test_when_it_fails_nothing_changes(dev, answer, word):
    old = {**dev["lic"](OLD), "sync_device_token": "gekoppelt"}
    dev["put"](old)
    dev["answer"] = lambda code, device: answer(dev)
    assert dev["R"].renew_license() == "family" and dev["read"]() == old
    assert word in dev["warned"][0]


def test_broken_license_is_not_exchanged(dev):
    dev["put"]({**dev["lic"](OLD), "plan": "plus"})
    assert dev["R"].renew_license() is None and dev["asked"] == [] and dev["R"].license_status()["bound_to"] == ""
