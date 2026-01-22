"""Configuration management for fltr-mail."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass
class IMAPConfig:
    """IMAP connection configuration."""

    host: str
    port: int
    username: str
    password: str
    domain: str
    use_ssl: bool = True

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "IMAPConfig":
        """
        Load configuration from environment variables or .env file.

        Looks for .env in current directory if env_file not specified.
        Environment variables take precedence over .env file.
        """
        # Load .env file if it exists
        if env_file:
            load_dotenv(env_file)
        else:
            # Try current directory and parent directories
            for path in [Path.cwd(), Path.cwd().parent]:
                env_path = path / ".env"
                if env_path.exists():
                    load_dotenv(env_path)
                    break

        host = os.getenv("IMAP_HOST")
        port = os.getenv("IMAP_PORT", "993")
        username = os.getenv("IMAP_USER")
        password = os.getenv("IMAP_PASS")
        domain = os.getenv("MAIL_DOMAIN", "example.com")
        use_ssl = os.getenv("IMAP_SSL", "true").lower() in ("true", "1", "yes")

        if not host:
            raise ValueError("IMAP_HOST environment variable is required")
        if not username:
            raise ValueError("IMAP_USER environment variable is required")
        if not password:
            raise ValueError("IMAP_PASS environment variable is required")

        return cls(
            host=host,
            port=int(port),
            username=username,
            password=password,
            domain=domain,
            use_ssl=use_ssl,
        )
