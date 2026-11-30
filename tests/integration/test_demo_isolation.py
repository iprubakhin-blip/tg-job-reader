"""Demo/gateway startup must not depend on the Telethon `reader` extra."""

import subprocess
import sys
import textwrap


def _run_without_telethon(code: str) -> subprocess.CompletedProcess[str]:
    # `sys.modules[name] = None` makes `import name` raise ImportError, exactly like an
    # environment where the optional `reader` extra was never installed.
    prelude = textwrap.dedent(
        """
        import sys
        sys.modules["telethon"] = None
        sys.modules["qrcode"] = None
        """
    )
    # Test-only: interpreter path and the code string are both literals defined in this file.
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", prelude + textwrap.dedent(code)],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_reader_app_imports_without_telethon() -> None:
    result = _run_without_telethon(
        """
        import tgjob.reader_api.app
        assert not any(m.startswith("tgjob.telegram.client") for m in sys.modules)
        assert not any(m.startswith("tgjob.telegram.auth") for m in sys.modules)
        """
    )
    assert result.returncode == 0, result.stderr


def test_demo_reader_app_builds_with_fake_reader_without_telethon() -> None:
    result = _run_without_telethon(
        """
        from tgjob.reader_api.app import create_app
        from tgjob.settings import ReaderSettings

        app = create_app(
            ReaderSettings(
                app_env="demo",
                database_url="sqlite+aiosqlite:///:memory:",
                reader_internal_token="demo-reader",
                cursor_signing_secret="demo-cursor",
                _env_file=None,
            )
        )
        assert type(app.state.reader).__name__ == "FakePublicTelegramReader"
        assert not any(m.startswith("telethon") for m in sys.modules if sys.modules[m])
        """
    )
    assert result.returncode == 0, result.stderr


def test_production_path_requires_telethon_only_at_runtime() -> None:
    result = _run_without_telethon(
        """
        import tgjob.reader_api.app as app
        from tgjob.settings import ReaderSettings

        try:
            app.create_app(
                ReaderSettings(
                    app_env="test",
                    database_url="sqlite+aiosqlite:///:memory:",
                    _env_file=None,
                )
            )
        except ImportError:
            raise SystemExit(0)
        raise SystemExit("non-demo path must use the Telethon adapter")
        """
    )
    assert result.returncode == 0, result.stderr + result.stdout
