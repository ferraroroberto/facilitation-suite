"""The adoption of the fleet bind rule: what the app feeds ``src/remote_bind.py`` and what it reads back."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.webapp import bind as bind_mod
from src import remote_bind
from src.configuration.config import AppConfig, RemoteConfig


def _cfg(*, token: str = "", remote_access: bool = True, remote_feature: bool = True) -> AppConfig:
    base = AppConfig()
    return AppConfig(**{**base.__dict__, "remote": RemoteConfig(token=token), "remote_access": remote_access,
                        "features": {**base.features, "remote": remote_feature}})


@pytest.fixture
def certs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The bind rule reading and writing a temp certificate folder, never ``webapp/certificates/``."""
    folder = tmp_path / "certificates"
    real = remote_bind.resolve_bind
    monkeypatch.setattr(remote_bind, "resolve_bind", lambda *a, **kw: real(*a, **kw, cert_dir=folder, names=["192.168.1.20", "127.0.0.1"]))
    return folder


def test_no_token_stays_on_this_pc_and_says_so(certs: Path) -> None:
    bound = bind_mod.app_bind(_cfg())
    assert (bound.host, bound.state, bound.scheme) == ("127.0.0.1", remote_bind.STATE_NO_PASSWORD, "http")
    assert not certs.exists()  # nothing is made for an app nobody can sign in to


def test_a_token_listens_on_every_interface_over_a_self_signed_certificate(certs: Path) -> None:
    bound = bind_mod.app_bind(_cfg(token="t"))
    assert (bound.host, bound.state, bound.scheme) == ("0.0.0.0", remote_bind.STATE_SELF_SIGNED, "https")
    assert bound.cert == certs / "cert.pem" and bound.key == certs / "key.pem" and bound.cert.is_file()
    again = bind_mod.app_bind(_cfg(token="t"))
    assert again.state == remote_bind.STATE_SELF_SIGNED  # reused, not remade


def test_an_unreadable_pair_keeps_the_app_home_and_is_never_overwritten(certs: Path) -> None:
    bind_mod.app_bind(_cfg(token="t"))  # makes the leaf, then the pair is replaced by something that is not a certificate
    (certs / "cert.pem").write_text("not ours", encoding="utf-8")
    (certs / "key.pem").write_text("not ours", encoding="utf-8")
    bound = bind_mod.app_bind(_cfg(token="t"))
    assert bound.state == remote_bind.STATE_NO_CERT and bound.host == "127.0.0.1"  # unreadable: stay home, never overwrite
    assert (certs / "cert.pem").read_text(encoding="utf-8") == "not ours"


def test_remote_access_off_or_the_remote_block_off_means_no_sign_in_so_no_listening(certs: Path) -> None:
    assert bind_mod.app_bind(_cfg(token="t", remote_access=False)).state == remote_bind.STATE_OFF
    assert bind_mod.app_bind(_cfg(token="t", remote_feature=False)).state == remote_bind.STATE_NO_PASSWORD
    assert not certs.exists()


def test_the_child_is_handed_its_state_and_reads_it_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bind_mod.BIND_STATE_ENV, raising=False)
    assert bind_mod.running_state() == bind_mod.UNKNOWN
    env = bind_mod.child_env(remote_bind.Bind("0.0.0.0", 8449, remote_bind.STATE_TAILNET, Path("c"), Path("k")))
    monkeypatch.setenv(bind_mod.BIND_STATE_ENV, env[bind_mod.BIND_STATE_ENV])
    assert bind_mod.running_state() == remote_bind.STATE_TAILNET
    assert bind_mod.serving_scheme("http") == "https"
    monkeypatch.setenv(bind_mod.BIND_STATE_ENV, remote_bind.STATE_NO_PASSWORD)
    assert bind_mod.serving_scheme("https") == "http"
    monkeypatch.delenv(bind_mod.BIND_STATE_ENV)
    assert bind_mod.serving_scheme("https") == "https"  # unknown: the caller's own guess stands


@pytest.mark.parametrize(
    ("state", "token", "access", "needed"),
    [
        (remote_bind.STATE_NO_PASSWORD, "t", True, True),  # a link was made after the server started
        (remote_bind.STATE_NO_PASSWORD, "", True, False),
        (remote_bind.STATE_SELF_SIGNED, "", True, True),  # the link was turned off: the server still listens
        (remote_bind.STATE_TAILNET, "t", True, False),
        (remote_bind.STATE_TAILNET, "t", False, True),  # remote access was switched off
        (remote_bind.STATE_OFF, "t", True, True),
        (remote_bind.STATE_OFF, "t", False, False),
        (remote_bind.STATE_NO_CERT, "t", True, False),  # a restart cannot fix a certificate that cannot be made
        (bind_mod.UNKNOWN, "t", True, False),  # not told its state: nothing to compare
    ],
)
def test_a_restart_is_asked_for_only_when_the_config_and_the_running_server_disagree(
        state: str, token: str, access: bool, needed: bool) -> None:
    assert bind_mod.restart_needed(_cfg(token=token, remote_access=access), state) is needed


def test_the_lan_address_prefers_a_private_address_and_skips_loopback_and_link_local(monkeypatch: pytest.MonkeyPatch) -> None:
    def names(*found: str) -> None:
        monkeypatch.setattr(remote_bind, "machine_names", lambda extra=(): [*found])

    names("pc", "pc.local", "169.254.3.4", "127.0.0.1", "100.107.0.9", "192.168.1.20")
    assert bind_mod.lan_address() == "192.168.1.20"
    names("pc", "127.0.0.1", "100.107.0.9")  # only a tailnet address: still reachable by a phone on the tailnet
    assert bind_mod.lan_address() == "100.107.0.9"
    names("pc", "127.0.0.1", "169.254.3.4")
    assert bind_mod.lan_address() is None
