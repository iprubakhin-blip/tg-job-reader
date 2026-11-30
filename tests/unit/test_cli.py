from typer.testing import CliRunner

from tgjob.cli.main import app
from tgjob.version import __version__


def test_cli_version_and_help() -> None:
    runner = CliRunner()
    version = runner.invoke(app, ["version"])
    assert version.exit_code == 0
    assert __version__ in version.stdout
    help_result = runner.invoke(app, ["--help"])
    assert help_result.exit_code == 0
    for command in ("auth", "registry", "sync", "db", "discovery", "search"):
        assert command in help_result.stdout
    assert runner.invoke(app, ["registry", "--help"]).exit_code == 0
    assert runner.invoke(app, ["sync", "--help"]).exit_code == 0
    assert runner.invoke(app, ["db", "--help"]).exit_code == 0
