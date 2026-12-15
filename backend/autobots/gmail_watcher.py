"""Read-only Gmail IMAP watcher for recruiter, interview, ATS, and OTP alerts."""

from __future__ import annotations

import asyncio
import email
import imaplib
import json
import re
from email.header import decode_header
from pathlib import Path
from typing import Any

from .config import ConfigManager, get_ssl_context

ATS_DOMAINS = (
    "greenhouse-mail.io",
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "workablemail.com",
    "workable.com",
    "myworkday.com",
    "myworkdaysite.com",
    "successfactors.eu",
    "smartrecruiters.com",
    "icims.com",
    "taleo.net",
    "kula.ai",
    "pulsifi.me",
    "briohr.com",
    "broadbean.net",
)

RECRUITER_KEYWORDS = (
    "interview",
    "shortlisted",
    "screening call",
    "schedule a call",
    "availability",
    "talent acquisition",
    "recruiter",
    "hiring manager",
    "offer",
    "assessment",
    "thank you for applying",
    "application update",
    "next steps",
)

OTP_KEYWORDS = (
    "verification code",
    "one-time passcode",
    "otp",
    "security code",
    "confirm your email",
    "verify your email",
)


def _decode_mime_header(val: str | None) -> str:
    if not val:
        return ""
    parts: list[str] = []
    for chunk, enc in decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts).strip()


def _extract_body_snippet(msg: email.message.Message, limit: int = 350) -> str:
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            if ctype == "text/plain":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    text = payload.decode(charset, errors="replace")
                    break
        if not text:
            for part in msg.walk():
                if (part.get_content_type() or "").lower() == "text/html":
                    payload = part.get_payload(decode=True)
                    if payload:
                        charset = part.get_content_charset() or "utf-8"
                        raw_html = payload.decode(charset, errors="replace")
                        text = re.sub(r"<[^>]+>", " ", raw_html)
                        break
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            raw = payload.decode(charset, errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                raw = re.sub(r"<[^>]+>", " ", raw)
            text = raw
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned[:limit]


def classify_email(sender: str, subject: str, snippet: str) -> list[str]:
    """Classify an email into relevant recruiter / interview / ats / otp tags."""
    blob = f"{sender}\n{subject}\n{snippet}".lower()
    tags: list[str] = []
    if any(dom in sender.lower() for dom in ATS_DOMAINS):
        tags.append("ats")
    if "interview" in blob or "schedule a call" in blob or "availability" in blob:
        tags.append("interview")
    if any(kw in blob for kw in RECRUITER_KEYWORDS):
        tags.append("recruiter")
    if any(kw in blob for kw in OTP_KEYWORDS) or re.search(r"\b\d{6}\b", blob):
        if any(kw in blob for kw in ("code", "otp", "verify", "passcode")):
            tags.append("otp")
    return sorted(set(tags))


class GmailWatcher:
    """Polls Gmail INBOX read-only via IMAP SSL for job & recruiter updates."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr
        self.seen_path: Path = cfg_mgr.home / "gmail_seen_uids.json"

    def _credentials(
        self, address: str | None = None, app_password: str | None = None
    ) -> tuple[str, str]:
        addr = (address or self.cfg_mgr.config.gmail_address or "").strip()
        pwd = (app_password or self.cfg_mgr.get_secret("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
        return addr, pwd

    def _load_seen(self) -> list[str]:
        if not self.seen_path.is_file():
            return []
        try:
            items = json.loads(self.seen_path.read_text(encoding="utf-8"))
            return [str(x) for x in items] if isinstance(items, list) else []
        except Exception:
            return []

    def _save_seen(self, uids: list[str]) -> None:
        trimmed = uids[-500:]
        self.seen_path.write_text(json.dumps(trimmed), encoding="utf-8")

    def _fetch_sync(
        self,
        address: str,
        app_password: str,
        query_kind: str = "recruiter",
        limit: int = 10,
        unseen_only: bool = False,
    ) -> dict[str, Any]:
        if not address or not app_password:
            return {
                "ok": False,
                "error": (
                    "Gmail IMAP not configured. Set your Gmail Address and a 16-char Google App Password "
                    "(from myaccount.google.com/apppasswords) in Autobots Settings."
                ),
                "messages": [],
            }
        ctx = get_ssl_context()
        imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, ssl_context=ctx, timeout=15)
        try:
            imap.login(address, app_password)
            imap.select("INBOX", readonly=True)
            search_term = "UNSEEN" if unseen_only else "ALL"
            typ, data = imap.uid("search", None, search_term)
            if typ != "OK" or not data or not data[0]:
                return {"ok": True, "messages": []}
            all_uids = [u.decode("utf-8", errors="ignore") for u in data[0].split()]
            recent_uids = list(reversed(all_uids[-max(limit * 4, 30):]))
            items: list[dict[str, Any]] = []
            for uid in recent_uids:
                ftyp, msg_data = imap.uid("fetch", uid, "(RFC822)")
                if ftyp != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and isinstance(part[1], (bytes, bytearray)):
                        raw_bytes = bytes(part[1])
                        break
                if not raw_bytes:
                    continue
                parsed = email.message_from_bytes(raw_bytes)
                sender = _decode_mime_header(parsed.get("From"))
                subject = _decode_mime_header(parsed.get("Subject"))
                date_str = _decode_mime_header(parsed.get("Date"))
                snippet = _extract_body_snippet(parsed)
                tags = classify_email(sender, subject, snippet)

                if query_kind == "recruiter" and not any(t in tags for t in ("recruiter", "interview", "ats")):
                    continue
                if query_kind == "otp" and "otp" not in tags:
                    continue
                items.append(
                    {
                        "uid": uid,
                        "from": sender,
                        "subject": subject,
                        "date": date_str,
                        "snippet": snippet,
                        "tags": tags,
                    }
                )
                if len(items) >= limit:
                    break
            return {"ok": True, "messages": items}
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    async def test_connection(
        self, address: str | None = None, app_password: str | None = None
    ) -> dict[str, Any]:
        addr, pwd = self._credentials(address, app_password)
        if not addr or not pwd:
            return {
                "ok": False,
                "error": "Provide both Gmail Address and 16-character Google App Password.",
            }

        def _probe() -> dict[str, Any]:
            ctx = get_ssl_context()
            imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, ssl_context=ctx, timeout=15)
            try:
                imap.login(addr, pwd)
                typ, info = imap.select("INBOX", readonly=True)
                count = int(info[0].decode()) if typ == "OK" and info and info[0] else 0
                return {"ok": True, "address": addr, "inbox_count": count}
            finally:
                try:
                    imap.logout()
                except Exception:
                    pass

        try:
            return await asyncio.to_thread(_probe)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def fetch_recent(
        self,
        query_kind: str = "recruiter",
        limit: int = 8,
        unseen_only: bool = False,
    ) -> dict[str, Any]:
        addr, pwd = self._credentials()
        try:
            return await asyncio.to_thread(
                self._fetch_sync, addr, pwd, query_kind, max(1, min(limit, 25)), unseen_only
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc), "messages": []}

    async def poll_new_recruiter_alerts(self) -> list[dict[str, Any]]:
        addr, pwd = self._credentials()
        if not addr or not pwd:
            return []
        res = await self.fetch_recent(query_kind="recruiter", limit=15, unseen_only=True)
        if not res.get("ok"):
            return []
        seen = self._load_seen()
        seen_set = set(seen)
        new_items = [m for m in res.get("messages") or [] if m["uid"] not in seen_set]
        if new_items:
            for m in new_items:
                if m["uid"] not in seen_set:
                    seen.append(m["uid"])
                    seen_set.add(m["uid"])
            self._save_seen(seen)
        return new_items
