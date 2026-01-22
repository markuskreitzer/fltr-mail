"""Core email organization logic."""

import imaplib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from email import message_from_bytes
from email.header import decode_header

from fltr_mail.config import IMAPConfig


@dataclass
class OrganizeStats:
    """Statistics from an organization run."""

    processed: int = 0
    moved: int = 0
    skipped: int = 0
    errors: int = 0
    by_address: dict[str, int] = field(default_factory=lambda: defaultdict(int))


class EmailOrganizer:
    """Organizes emails into subfolders based on To: address."""

    def __init__(self, config: IMAPConfig):
        self.config = config
        self.conn: imaplib.IMAP4_SSL | imaplib.IMAP4 | None = None
        self.folder_delimiter = "/"
        self.existing_folders: set[str] = set()

    def connect(self) -> bool:
        """Establish connection to IMAP server."""
        try:
            if self.config.use_ssl:
                self.conn = imaplib.IMAP4_SSL(self.config.host, self.config.port)
            else:
                self.conn = imaplib.IMAP4(self.config.host, self.config.port)

            self.conn.login(self.config.username, self.config.password)
            self._detect_delimiter()
            self._cache_folders()
            return True
        except imaplib.IMAP4.error as e:
            raise ConnectionError(f"IMAP error: {e}") from e
        except Exception as e:
            raise ConnectionError(f"Connection failed: {e}") from e

    def disconnect(self):
        """Close connection."""
        if self.conn:
            try:
                self.conn.logout()
            except Exception:
                pass
            self.conn = None

    def _detect_delimiter(self):
        """Detect the folder hierarchy delimiter used by the server."""
        status, data = self.conn.list('""', "*")
        if status == "OK" and data and data[0]:
            match = re.search(rb'\(.*?\)\s+"(.)"', data[0])
            if match:
                self.folder_delimiter = match.group(1).decode()

    def _cache_folders(self):
        """Cache list of existing folders."""
        status, data = self.conn.list('""', "*")
        if status == "OK":
            for item in data:
                if item:
                    match = re.search(rb'"([^"]+)"$', item)
                    if match:
                        folder = match.group(1).decode()
                        self.existing_folders.add(folder)

    def _decode_header_value(self, value: str) -> str:
        """Decode an email header value that might be encoded."""
        if not value:
            return ""

        decoded_parts = []
        for part, encoding in decode_header(value):
            if isinstance(part, bytes):
                try:
                    decoded_parts.append(part.decode(encoding or "utf-8", errors="replace"))
                except Exception:
                    decoded_parts.append(part.decode("utf-8", errors="replace"))
            else:
                decoded_parts.append(part)

        return " ".join(decoded_parts)

    def _extract_local_part(self, to_header: str) -> str | None:
        """Extract the local part of an email address matching our domain."""
        if not to_header:
            return None

        decoded = self._decode_header_value(to_header)
        email_pattern = rf"[\w\.\-\+]+@{re.escape(self.config.domain)}"
        matches = re.findall(email_pattern, decoded, re.IGNORECASE)

        if matches:
            return matches[0].split("@")[0].lower()
        return None

    def _normalize_folder_name(self, name: str) -> str:
        """Normalize a string to be a valid folder name."""
        name = re.sub(r'[/\\"\'\*\?\<\>\|:]', "-", name)
        name = name.strip(" .")
        name = name[:50]
        return name or "unknown"

    def _get_subfolder_path(self, base_folder: str, subfolder: str) -> str:
        """Construct full folder path."""
        return f"{base_folder}{self.folder_delimiter}{subfolder}"

    def _create_folder(self, folder_path: str, dry_run: bool = True) -> bool:
        """Create a folder if it doesn't exist."""
        if folder_path in self.existing_folders:
            return True

        if dry_run:
            self.existing_folders.add(folder_path)
            return True

        try:
            status, _ = self.conn.create(f'"{folder_path}"')
            if status == "OK":
                self.existing_folders.add(folder_path)
                return True
            return False
        except imaplib.IMAP4.error as e:
            if "ALREADYEXISTS" in str(e).upper():
                self.existing_folders.add(folder_path)
                return True
            return False

    def _move_email(self, uid: bytes, dest_folder: str) -> bool:
        """Move an email to a destination folder."""
        try:
            status, _ = self.conn.uid("COPY", uid, f'"{dest_folder}"')
            if status != "OK":
                return False
            self.conn.uid("STORE", uid, "+FLAGS", "\\Deleted")
            return True
        except imaplib.IMAP4.error:
            return False

    def get_folder_list(self) -> list[str]:
        """Return list of all folders."""
        return sorted(self.existing_folders)

    def get_address_stats(self, folder: str = "INBOX") -> dict[str, int]:
        """Get count of emails by To: address in a folder."""
        stats: dict[str, int] = defaultdict(int)

        try:
            status, data = self.conn.select(f'"{folder}"', readonly=True)
            if status != "OK":
                return stats
        except imaplib.IMAP4.error:
            return stats

        status, data = self.conn.uid("SEARCH", None, "ALL")
        if status != "OK":
            return stats

        uids = data[0].split()

        for uid in uids:
            status, data = self.conn.uid(
                "FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (TO)])"
            )
            if status != "OK" or not data or not data[0]:
                continue

            raw_headers = data[0][1]
            msg = message_from_bytes(raw_headers)
            to_header = msg.get("To", "")
            local_part = self._extract_local_part(to_header)

            if local_part:
                stats[local_part] += 1
            else:
                stats["(no match)"] += 1

        return dict(sorted(stats.items(), key=lambda x: -x[1]))

    def organize(
        self,
        source_folder: str = "INBOX",
        dry_run: bool = True,
        limit: int | None = None,
        callback: callable = None,
    ) -> OrganizeStats:
        """
        Organize emails in a folder into subfolders based on To: address.

        Args:
            source_folder: Folder to organize
            dry_run: If True, don't actually move emails
            limit: Max number of emails to process
            callback: Optional callback(current, total, local_part, subject, action) for progress
        """
        stats = OrganizeStats()

        try:
            status, data = self.conn.select(f'"{source_folder}"')
            if status != "OK":
                return stats
        except imaplib.IMAP4.error:
            return stats

        status, data = self.conn.uid("SEARCH", None, "ALL")
        if status != "OK":
            return stats

        uids = data[0].split()
        if limit:
            uids = uids[:limit]

        total = len(uids)

        for uid in uids:
            stats.processed += 1

            status, data = self.conn.uid(
                "FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (TO FROM SUBJECT DATE)])"
            )
            if status != "OK" or not data or not data[0]:
                stats.errors += 1
                continue

            raw_headers = data[0][1]
            msg = message_from_bytes(raw_headers)

            to_header = msg.get("To", "")
            subject = self._decode_header_value(msg.get("Subject", "(no subject)"))

            local_part = self._extract_local_part(to_header)

            if not local_part:
                stats.skipped += 1
                if callback:
                    callback(stats.processed, total, None, subject[:60], "skipped")
                continue

            folder_name = self._normalize_folder_name(local_part)
            dest_folder = self._get_subfolder_path(source_folder, folder_name)

            if not self._create_folder(dest_folder, dry_run):
                stats.errors += 1
                if callback:
                    callback(stats.processed, total, local_part, subject[:60], "error")
                continue

            if not dry_run:
                if self._move_email(uid, dest_folder):
                    stats.moved += 1
                    action = "moved"
                else:
                    stats.errors += 1
                    action = "error"
            else:
                action = "would_move"

            stats.by_address[local_part] += 1

            if callback:
                callback(stats.processed, total, local_part, subject[:60], action)

        if not dry_run and stats.moved > 0:
            self.conn.expunge()

        return stats

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()
