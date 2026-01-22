"""Command-line interface for fltr-mail."""

from pathlib import Path

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from fltr_mail.config import IMAPConfig
from fltr_mail.organizer import EmailOrganizer

console = Console()

app = typer.Typer(
    name="fltr",
    help="Email organization tool for catch-all domains",
    no_args_is_help=True,
)


def get_config(env_file: Path | None = None) -> IMAPConfig:
    """Load config with error handling."""
    try:
        return IMAPConfig.from_env(env_file)
    except ValueError as e:
        typer.secho(f"Configuration error: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from e


@app.command()
def organize(
    execute: bool = typer.Option(
        False, "--execute", "-x", help="Actually move emails (default is dry-run)"
    ),
    folder: str = typer.Option("INBOX", "--folder", "-f", help="Folder to organize"),
    limit: int | None = typer.Option(None, "--limit", "-n", help="Limit emails to process"),
    env_file: Path | None = typer.Option(None, "--env", "-e", help="Path to .env file"),
):
    """
    Organize emails into subfolders based on To: address.

    By default runs in dry-run mode showing what would be moved.
    Use --execute to actually move emails.
    """
    config = get_config(env_file)

    mode = "EXECUTE" if execute else "DRY RUN"
    typer.secho(f"\n{'='*60}", fg=typer.colors.BLUE)
    typer.secho(f"Email Organizer - {mode} MODE", fg=typer.colors.BLUE, bold=True)
    typer.secho(f"Domain: {config.domain}", fg=typer.colors.BLUE)
    typer.secho(f"{'='*60}\n", fg=typer.colors.BLUE)

    try:
        with EmailOrganizer(config) as organizer:
            typer.secho(f"Connected to {config.host}", fg=typer.colors.GREEN)
            typer.echo(f"Processing folder: {folder}")

            if limit:
                typer.echo(f"Limited to {limit} emails")

            typer.echo()

            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                TextColumn("[cyan]{task.fields[status]}"),
                console=console,
                transient=False,
            ) as progress:
                task = progress.add_task(
                    "[green]Processing emails...",
                    total=None,
                    status=""
                )

                def progress_callback(current: int, total: int, address: str | None, subject: str, action: str):
                    progress.update(task, total=total, completed=current)
                    if address:
                        status_text = f"{address}: {subject[:40]}"
                    else:
                        status_text = f"(skipped) {subject[:40]}"
                    progress.update(task, status=status_text)

                stats = organizer.organize(
                    source_folder=folder,
                    dry_run=not execute,
                    limit=limit,
                    callback=progress_callback,
                )

            # Print summary
            typer.echo()
            typer.secho(f"{'='*60}", fg=typer.colors.BLUE)
            typer.secho("SUMMARY", fg=typer.colors.BLUE, bold=True)
            typer.secho(f"{'='*60}", fg=typer.colors.BLUE)

            typer.echo(f"Processed: {stats.processed}")

            if execute:
                typer.echo(f"Moved: {stats.moved}")
            else:
                typer.echo(f"Would move: {sum(stats.by_address.values())}")

            typer.echo(f"Skipped (no matching To:): {stats.skipped}")
            typer.echo(f"Errors: {stats.errors}")

            if stats.by_address:
                typer.echo(f"\nBy address ({len(stats.by_address)} unique):")
                for addr, count in sorted(stats.by_address.items(), key=lambda x: -x[1]):
                    typer.echo(f"  {addr}: {count}")

            if not execute:
                typer.echo()
                typer.secho("Run with --execute to actually move emails", fg=typer.colors.YELLOW)

    except ConnectionError as e:
        typer.secho(f"Connection failed: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from e


@app.command()
def stats(
    folder: str = typer.Option("INBOX", "--folder", "-f", help="Folder to analyze"),
    env_file: Path | None = typer.Option(None, "--env", "-e", help="Path to .env file"),
):
    """Show email counts by To: address in a folder."""
    config = get_config(env_file)

    try:
        with EmailOrganizer(config) as organizer:
            typer.secho(f"Connected to {config.host}", fg=typer.colors.GREEN)
            typer.echo(f"Analyzing folder: {folder}\n")

            address_stats = organizer.get_address_stats(folder)

            if not address_stats:
                typer.echo("No emails found")
                return

            total = sum(address_stats.values())
            typer.secho(f"Total emails: {total}", bold=True)
            typer.secho(f"Unique addresses: {len(address_stats)}\n", bold=True)

            for addr, count in address_stats.items():
                pct = (count / total) * 100
                typer.echo(f"  {addr}: {count} ({pct:.1f}%)")

    except ConnectionError as e:
        typer.secho(f"Connection failed: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from e


@app.command()
def folders(
    env_file: Path | None = typer.Option(None, "--env", "-e", help="Path to .env file"),
):
    """List all folders on the mail server."""
    config = get_config(env_file)

    try:
        with EmailOrganizer(config) as organizer:
            typer.secho(f"Connected to {config.host}\n", fg=typer.colors.GREEN)

            folder_list = organizer.get_folder_list()
            typer.secho(f"Folders ({len(folder_list)}):", bold=True)

            for folder in folder_list:
                typer.echo(f"  {folder}")

    except ConnectionError as e:
        typer.secho(f"Connection failed: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from e


@app.command()
def test_connection(
    env_file: Path | None = typer.Option(None, "--env", "-e", help="Path to .env file"),
):
    """Test IMAP connection with current configuration."""
    config = get_config(env_file)

    typer.echo(f"Host: {config.host}:{config.port}")
    typer.echo(f"User: {config.username}")
    typer.echo(f"Domain: {config.domain}")
    typer.echo(f"SSL: {config.use_ssl}")
    typer.echo()

    try:
        with EmailOrganizer(config) as organizer:
            typer.secho("Connection successful!", fg=typer.colors.GREEN, bold=True)
            typer.echo(f"Found {len(organizer.existing_folders)} folders")
    except ConnectionError as e:
        typer.secho(f"Connection failed: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from e


if __name__ == "__main__":
    app()
