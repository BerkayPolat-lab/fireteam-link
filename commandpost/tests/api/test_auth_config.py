"""Credential provisioning, executable service setup and strict input boundaries."""

import dataclasses
import getpass
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from pydantic import ValidationError

from fireteam_link.api import __main__ as cli
from fireteam_link.api.app import ApiConfig
from fireteam_link.api.auth import Credential
from fireteam_link.api.models import MessageIn, Polygon
from fireteam_link.state import retention
from tests.api.conftest import PASSPHRASE, Rig

pytestmark = [pytest.mark.phase8, pytest.mark.req("P8-R07")]


@pytest.mark.decision("0018")
def test_credential_round_trip_and_permissions(tmp_path: Path) -> None:
    credential = Credential.create(PASSPHRASE)
    path = tmp_path / "operator.toml"
    path.write_text(credential.toml())
    path.chmod(0o600)
    loaded = Credential.load(path)
    assert loaded.verify(PASSPHRASE)
    assert not loaded.verify("wrong")
    assert PASSPHRASE not in path.read_text()
    path.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        Credential.load(path)
    path.chmod(0o600)
    path.write_text(credential.toml().replace("16384", "16"))
    with pytest.raises(ValueError, match="parameters"):
        Credential.load(path)
    path.write_text(
        credential.toml().replace(credential.toml().split('salt = "')[1].split('"')[0], "YQ==")
    )
    with pytest.raises(ValueError, match="length"):
        Credential.load(path)


@pytest.mark.decision("0018")
def test_provisioning_prompts_without_exposing_or_overwriting_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "operator.toml"
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: PASSPHRASE)
    assert cli.main(["--operator-config", str(target), "--set-passphrase"]) == 0
    assert os.stat(target).st_mode & 0o777 == 0o600
    assert Credential.load(target).verify(PASSPHRASE)
    with pytest.raises(FileExistsError):
        cli.main(["--operator-config", str(target), "--set-passphrase"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: "")
    with pytest.raises(SystemExit):
        cli.main(["--operator-config", str(tmp_path / "bad.toml"), "--set-passphrase"])


def test_cli_wires_explicit_origins_and_broker_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "operator.toml"
    config.write_text(Credential.create(PASSPHRASE).toml())
    config.chmod(0o600)
    password = tmp_path / "broker-secret"
    password.write_text("test-only-broker-secret\n")
    seen: list[ApiConfig] = []
    monkeypatch.setattr(cli, "create_app", lambda value: seen.append(value))
    monkeypatch.setattr(uvicorn, "run", lambda *_args, **_kwargs: None)
    assert (
        cli.main(
            [
                "--operator-config",
                str(config),
                "--db",
                str(tmp_path / "api.db"),
                "--origin",
                "http://localhost:8080",
                "--mqtt-password-file",
                str(password),
            ]
        )
        == 0
    )
    assert seen[0].origins == ("http://localhost:8080",)
    assert seen[0].mqtt.password == "test-only-broker-secret"


@pytest.mark.parametrize(
    "origin", ["*", "http://host/", "file:///x", "http://user:pass@host", "http://host/path"]
)
def test_invalid_config_fails_early(rig: Rig, origin: str) -> None:
    config = rig.app.state.runtime.config
    with pytest.raises(ValueError, match="origin"):
        dataclasses.replace(config, origins=(origin,))
    with pytest.raises(ValueError, match="positive"):
        dataclasses.replace(config, poll_s=0)
    with pytest.raises(ValueError, match="origin"):
        dataclasses.replace(config, origins=())


@pytest.mark.req("P8-R04")
@pytest.mark.parametrize("recipients", [[], [1, 1], [True], [0], [254], "everyone"])
def test_recipient_shapes_are_strict(recipients: Any) -> None:
    with pytest.raises(ValidationError):
        MessageIn(client_ref="course-invalid-0001", text="Hello", recipients=recipients)


@pytest.mark.req("P8-R04")
def test_polygon_vertex_count_and_finite_numbers_are_checked() -> None:
    with pytest.raises(ValidationError):
        Polygon(type="Polygon", coordinates=[[[0.0, 0.0]] * 3])
    with pytest.raises(ValidationError):
        Polygon(type="Polygon", coordinates=[[[float("nan"), 0.0]] * 4])


@pytest.mark.req("P8-R06")
def test_retention_command_uses_state_owner(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    assert retention.main(["--db", str(rig.path)]) == 0
    assert capsys.readouterr().out.strip() == "0"


def test_api_module_is_executable() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "fireteam_link.api", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--set-passphrase" in result.stdout
