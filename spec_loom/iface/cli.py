"""Command line entry points for Spec Loom."""

from __future__ import annotations

import os
from pathlib import Path

import typer
import uvicorn

from spec_loom import __version__
from spec_loom.adapters.db import Store
from spec_loom.app.service import SpecService
from spec_loom.iface.web import create_app

app = typer.Typer(help="Turn a rough requirement into an executable specification.")


def data_root(value: str | None = None) -> Path:
    return Path(value or os.environ.get("SPEC_LOOM_DATA_DIR", Path.home() / ".spec-loom"))


def build_store(value: str | None = None) -> Store:
    store = Store(data_root(value) / "spec_loom.db")
    store.init()
    return store


@app.command()
def version() -> None:
    """Print the installed version."""
    typer.echo(__version__)


@app.command()
def init(data_dir: str | None = typer.Option(None, help="Directory for the SQLite database.")) -> None:
    """Create the database and schema."""
    store = build_store(data_dir)
    typer.echo(f"initialized {store.db_path}")


@app.command()
def sample(data_dir: str | None = typer.Option(None, help="Directory for the SQLite database.")) -> None:
    """Create a sample requirement with six answers and a rules preview."""
    service = SpecService(build_store(data_dir))
    requirement = service.sample()
    typer.echo(f"sample {requirement.id} {requirement.title} v{requirement.spec_version}")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host."),
    port: int = typer.Option(8770, help="Bind port."),
    data_dir: str | None = typer.Option(None, help="Directory for the SQLite database."),
) -> None:
    """Start the web workbench."""
    web_app = create_app(store=build_store(data_dir))
    uvicorn.run(web_app, host=host, port=port)


if __name__ == "__main__":
    app()
