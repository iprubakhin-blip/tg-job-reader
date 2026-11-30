import typer

from tgjob import __version__
from tgjob.cli import auth, db, discovery, registry, sync
from tgjob.cli.search import search

app = typer.Typer(help="Read-only public Telegram channel index.", no_args_is_help=True)
app.add_typer(auth.app, name="auth")
app.add_typer(registry.app, name="registry")
app.add_typer(sync.app, name="sync")
app.add_typer(db.app, name="db")
app.add_typer(discovery.app, name="discovery")
app.command("search")(search)


@app.command("version")
def version() -> None:
    typer.echo(__version__)


if __name__ == "__main__":
    app()
