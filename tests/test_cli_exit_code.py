"""main() must propagate the exit code of a structured refusal.

A refusal is ``emit({"ok": false, "reason": …})`` + ``raise typer.Exit(1)``. With
``standalone_mode=False`` click *returns* that code instead of raising, and main() used to
throw it away — so refused deposits / rejected orders exited 0 and wrappers that trust the
exit status (the ClawCreek wallet gateway) booked them as successes.
"""
import sys

import typer

from poly import cli


def _app_that_exits(code: int) -> typer.Typer:
    app = typer.Typer()

    @app.command()
    def refuse() -> None:
        print('{"ok": false, "reason": "insufficient_gas"}')
        raise typer.Exit(code)

    @app.command()
    def fine() -> None:
        print('{"ok": true}')

    return app


def test_main_propagates_typer_exit_code(monkeypatch, capsys):
    monkeypatch.setattr(cli, "app", _app_that_exits(1))
    monkeypatch.setattr(sys, "argv", ["poly", "refuse"])
    assert cli.main() == 1
    assert '"insufficient_gas"' in capsys.readouterr().out


def test_main_propagates_other_codes_and_zero(monkeypatch):
    monkeypatch.setattr(cli, "app", _app_that_exits(3))
    monkeypatch.setattr(sys, "argv", ["poly", "refuse"])
    assert cli.main() == 3
    monkeypatch.setattr(sys, "argv", ["poly", "fine"])
    assert cli.main() == 0


def test_real_help_still_returns_zero(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["poly", "-o", "json", "buy", "--help"])
    assert cli.main() == 0
