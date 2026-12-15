"""Full Google Workspace OAuth 2.0 PKCE client & REST helpers (Gmail, Calendar, Drive, Docs, Sheets, Slides)."""

from __future__ import annotations

import base64
import email.message
import hashlib
import html
import json
import os
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from .config import ConfigManager, get_ssl_context


GOOGLE_WORKSPACE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/presentations.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]


def _extract_email_body(payload: dict[str, Any]) -> str:
    """Recursively extract readable text/plain (fallback text/html) from a Gmail API payload."""
    mime = (payload.get("mimeType") or "").lower()
    body_data = (payload.get("body") or {}).get("data") or ""
    if mime == "text/plain" and body_data:
        raw = base64.urlsafe_b64decode(body_data + "===").decode("utf-8", errors="replace")
        return raw.strip()
    for part in payload.get("parts") or []:
        txt = _extract_email_body(part)
        if txt:
            return txt
    if mime == "text/html" and body_data:
        raw_html = base64.urlsafe_b64decode(body_data + "===").decode("utf-8", errors="replace")
        txt = html.unescape(re.sub(r"<[^>]+>", " ", raw_html))
        return re.sub(r"\s+", " ", txt).strip()
    return ""


def _read_doc_elements(elements: list[dict[str, Any]]) -> str:
    """Flatten Google Docs structural body elements into plain text."""
    lines: list[str] = []
    for el in elements:
        para = el.get("paragraph")
        if para:
            txt = "".join(
                (pe.get("textRun") or {}).get("content", "")
                for pe in (para.get("elements") or [])
            )
            if txt:
                lines.append(txt.rstrip("\n"))
            continue
        table = el.get("table")
        if table:
            for row in table.get("tableRows") or []:
                cells = [
                    _read_doc_elements(cell.get("content") or []).replace("\n", " ")
                    for cell in (row.get("tableCells") or [])
                ]
                lines.append(" | ".join(cells))
    return "\n".join(lines).strip()


class GoogleWorkspaceClient:
    """Manages OAuth 2.0 PKCE credentials and calls Google Workspace REST APIs via httpx."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr
        self.secret_path: Path = cfg_mgr.home / "google_client_secret.json"
        self.token_path: Path = cfg_mgr.home / "google_token.json"
        self._pending_oauth: dict[str, tuple[str, str]] = {}

    def _parse_client_secret(self) -> dict[str, str]:
        if not self.secret_path.is_file():
            raise RuntimeError(
                "Google OAuth client secret not found. Place client_secret_*.json in ~/Downloads or configure Setup first."
            )
        raw = json.loads(self.secret_path.read_text(encoding="utf-8"))
        block = raw.get("installed") or raw.get("web") or raw
        cid = str(block.get("client_id") or "").strip()
        csec = str(block.get("client_secret") or "").strip()
        if not cid or not csec:
            raise RuntimeError("Invalid Google OAuth client secret JSON (missing client_id / client_secret).")
        return {
            "client_id": cid,
            "client_secret": csec,
            "token_uri": str(block.get("token_uri") or "https://oauth2.googleapis.com/token"),
            "auth_uri": str(block.get("auth_uri") or "https://accounts.google.com/o/oauth2/v2/auth"),
        }

    def import_secret_from_downloads(self, explicit_path: str | None = None) -> dict[str, Any]:
        """Import a Google OAuth client_secret*.json file from Downloads or explicit path."""
        candidates: list[Path] = []
        if explicit_path:
            p = Path(explicit_path).expanduser().resolve()
            if p.is_file():
                candidates.append(p)
        else:
            dl = Path.home() / "Downloads"
            if dl.is_dir():
                candidates.extend(
                    sorted(dl.glob("client_secret*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
                )
        for cand in candidates:
            try:
                raw = json.loads(cand.read_text(encoding="utf-8"))
                block = raw.get("installed") or raw.get("web") or raw
                if block.get("client_id") and block.get("client_secret"):
                    self.secret_path.parent.mkdir(parents=True, exist_ok=True)
                    self.secret_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
                    os.chmod(self.secret_path, 0o600)
                    return {"ok": True, "path": str(self.secret_path), "source": str(cand)}
            except Exception:
                continue
        return {"ok": False, "error": "No valid client_secret_*.json found."}

    def _load_token(self) -> dict[str, Any]:
        if not self.token_path.is_file():
            return {}
        try:
            data = json.loads(self.token_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_token(self, data: dict[str, Any]) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.chmod(self.token_path, 0o600)

    def is_connected(self) -> bool:
        tok = self._load_token()
        if not tok:
            return False
        if tok.get("refresh_token"):
            return True
        return bool(tok.get("access_token")) and float(tok.get("expires_at") or 0) > time.time() + 15

    def status(self) -> dict[str, Any]:
        if not self.secret_path.is_file():
            self.import_secret_from_downloads()
        tok = self._load_token()
        cfg = self.cfg_mgr.config
        return {
            "client_secret_found": self.secret_path.is_file(),
            "connected": self.is_connected(),
            "email": str(tok.get("email") or ""),
            "scopes": list(tok.get("scopes") or GOOGLE_WORKSPACE_SCOPES),
            "oauth_start_url": f"http://{cfg.host}:{cfg.port}/api/google/oauth/start",
        }

    def build_auth_url(self, redirect_uri: str) -> str:
        """Generate an OAuth 2.0 + PKCE authorization URL."""
        sec = self._parse_client_secret()
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        state = secrets.token_urlsafe(24)
        self._pending_oauth[state] = (verifier, redirect_uri)
        params = {
            "client_id": sec["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(GOOGLE_WORKSPACE_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
        }
        return f"{sec['auth_uri']}?{urllib.parse.urlencode(params)}"

    async def exchange_code(self, code: str, state: str) -> dict[str, Any]:
        """Exchange authorization code for access + refresh tokens and persist securely."""
        pending = self._pending_oauth.pop(state, None)
        if not pending:
            raise RuntimeError("Invalid or expired OAuth state parameter. Restart OAuth sign-in.")
        verifier, redirect_uri = pending
        sec = self._parse_client_secret()

        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=20.0, verify=ssl_ctx, trust_env=False) as client:
            resp = await client.post(
                sec["token_uri"],
                data={
                    "code": code,
                    "client_id": sec["client_id"],
                    "client_secret": sec["client_secret"],
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": verifier,
                },
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Google OAuth token exchange failed ({resp.status_code}): {resp.text[:400]}")
            tok_data = resp.json()

            access_token = str(tok_data.get("access_token") or "")
            email_addr = ""
            if access_token:
                u_resp = await client.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if u_resp.status_code == 200:
                    email_addr = str(u_resp.json().get("email") or "")

        saved = {
            "access_token": access_token,
            "refresh_token": str(tok_data.get("refresh_token") or ""),
            "expires_at": time.time() + float(tok_data.get("expires_in") or 3600),
            "token_type": str(tok_data.get("token_type") or "Bearer"),
            "scopes": str(tok_data.get("scope") or "").split() or GOOGLE_WORKSPACE_SCOPES,
            "email": email_addr,
        }
        self._save_token(saved)
        return self.status()

    async def get_access_token(self) -> str:
        """Return a valid Bearer token, refreshing automatically when near expiry."""
        tok = self._load_token()
        if not tok:
            raise RuntimeError(
                "Google Workspace is not connected yet. Open http://127.0.0.1:8787/api/google/oauth/start to sign in."
            )
        access = str(tok.get("access_token") or "")
        expires_at = float(tok.get("expires_at") or 0)
        if access and expires_at - 60 > time.time():
            return access

        refresh = str(tok.get("refresh_token") or "")
        if not refresh:
            raise RuntimeError(
                "Google Workspace token expired and no refresh_token is stored. Re-authorize at http://127.0.0.1:8787/api/google/oauth/start."
            )
        sec = self._parse_client_secret()
        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=20.0, verify=ssl_ctx, trust_env=False) as client:
            resp = await client.post(
                sec["token_uri"],
                data={
                    "client_id": sec["client_id"],
                    "client_secret": sec["client_secret"],
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                },
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Failed to refresh Google OAuth token ({resp.status_code}): {resp.text[:300]}")
            refreshed = resp.json()

        new_access = str(refreshed.get("access_token") or "")
        tok["access_token"] = new_access
        tok["expires_at"] = time.time() + float(refreshed.get("expires_in") or 3600)
        if refreshed.get("refresh_token"):
            tok["refresh_token"] = str(refreshed["refresh_token"])
        self._save_token(tok)
        return new_access

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        raw_text: bool = False,
    ) -> Any:
        token = await self.get_access_token()
        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=25.0, verify=ssl_ctx, trust_env=False) as client:
            resp = await client.request(
                method,
                url,
                params=params,
                json=json_body,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Google API error ({resp.status_code}): {resp.text[:500]}")
            return resp.text if raw_text else (resp.json() if resp.content else {})

    # ── Gmail ─────────────────────────────────────────────────────────────

    async def gmail_search(self, query: str = "in:inbox", max_results: int = 8) -> list[dict[str, Any]]:
        limit = max(1, min(int(max_results or 8), 25))
        data = await self._request(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            params={"q": query or "in:inbox", "maxResults": limit},
        )
        items: list[dict[str, Any]] = []
        for m in (data.get("messages") or [])[:limit]:
            mid = m.get("id")
            if not mid:
                continue
            detail = await self._request(
                "GET",
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
            )
            hdrs = {
                h["name"].lower(): h["value"]
                for h in ((detail.get("payload") or {}).get("headers") or [])
            }
            items.append(
                {
                    "id": mid,
                    "from": hdrs.get("from", ""),
                    "subject": hdrs.get("subject", "(no subject)"),
                    "date": hdrs.get("date", ""),
                    "snippet": html.unescape(detail.get("snippet", "")),
                }
            )
        return items

    async def gmail_read(self, message_id: str) -> dict[str, Any]:
        detail = await self._request(
            "GET",
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}",
            params={"format": "full"},
        )
        payload = detail.get("payload") or {}
        hdrs = {h["name"].lower(): h["value"] for h in (payload.get("headers") or [])}
        body = _extract_email_body(payload) or html.unescape(detail.get("snippet", ""))
        return {
            "id": message_id,
            "from": hdrs.get("from", ""),
            "to": hdrs.get("to", ""),
            "subject": hdrs.get("subject", "(no subject)"),
            "date": hdrs.get("date", ""),
            "body": body[:10000],
        }

    def _build_raw_mime(self, to: str, subject: str, body: str) -> str:
        msg = email.message.EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

    async def gmail_create_draft(self, to: str, subject: str, body: str) -> dict[str, Any]:
        raw = self._build_raw_mime(to, subject, body)
        return await self._request(
            "POST",
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
            json_body={"message": {"raw": raw}},
        )

    async def gmail_send(self, to: str, subject: str, body: str) -> dict[str, Any]:
        raw = self._build_raw_mime(to, subject, body)
        return await self._request(
            "POST",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            json_body={"raw": raw},
        )

    # ── Google Calendar ───────────────────────────────────────────────────

    async def calendar_list_events(self, days: int = 7, max_results: int = 15) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        time_min = now.isoformat().replace("+00:00", "Z")
        time_max = (now + timedelta(days=max(1, min(int(days or 7), 60)))).isoformat().replace("+00:00", "Z")
        data = await self._request(
            "GET",
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            params={
                "timeMin": time_min,
                "timeMax": time_max,
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": max(1, min(int(max_results or 15), 50)),
            },
        )
        events: list[dict[str, Any]] = []
        for ev in data.get("items") or []:
            start = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
            end = (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or ""
            events.append(
                {
                    "id": ev.get("id", ""),
                    "summary": ev.get("summary") or "(No title)",
                    "start": start,
                    "end": end,
                    "location": ev.get("location") or "",
                    "link": ev.get("htmlLink") or "",
                }
            )
        return events

    async def calendar_create_event(
        self,
        summary: str,
        start_iso: str,
        end_iso: str,
        description: str = "",
        location: str = "",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "summary": summary,
            "start": {"dateTime": start_iso} if "T" in start_iso else {"date": start_iso},
            "end": {"dateTime": end_iso} if "T" in end_iso else {"date": end_iso},
        }
        if description:
            body["description"] = description
        if location:
            body["location"] = location
        return await self._request(
            "POST",
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            json_body=body,
        )

    # ── Google Drive ──────────────────────────────────────────────────────

    async def drive_search(self, query: str = "", max_results: int = 10) -> list[dict[str, Any]]:
        q_clauses = ["trashed = false"]
        if query.strip():
            safe = query.strip().replace("'", "\\'")
            q_clauses.append(f"name contains '{safe}'")
        data = await self._request(
            "GET",
            "https://www.googleapis.com/drive/v3/files",
            params={
                "q": " and ".join(q_clauses),
                "pageSize": max(1, min(int(max_results or 10), 25)),
                "orderBy": "modifiedTime desc",
                "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
            },
        )
        return list(data.get("files") or [])

    async def drive_read_file(self, file_id: str, max_chars: int = 8000) -> str:
        meta = await self._request(
            "GET",
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            params={"fields": "id,name,mimeType"},
        )
        mime = str(meta.get("mimeType") or "")
        export_map = {
            "application/vnd.google-apps.document": "text/plain",
            "application/vnd.google-apps.spreadsheet": "text/csv",
            "application/vnd.google-apps.presentation": "text/plain",
        }
        if mime in export_map:
            text = await self._request(
                "GET",
                f"https://www.googleapis.com/drive/v3/files/{file_id}/export",
                params={"mimeType": export_map[mime]},
                raw_text=True,
            )
            return f"File: {meta.get('name', file_id)} ({mime})\n\n{text[:max_chars]}"
        text = await self._request(
            "GET",
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            params={"alt": "media"},
            raw_text=True,
        )
        return f"File: {meta.get('name', file_id)} ({mime})\n\n{text[:max_chars]}"

    # ── Google Docs ───────────────────────────────────────────────────────

    async def docs_read(self, document_id: str, max_chars: int = 8000) -> str:
        doc = await self._request("GET", f"https://docs.googleapis.com/v1/documents/{document_id}")
        title = doc.get("title") or document_id
        text = _read_doc_elements(((doc.get("body") or {}).get("content")) or [])
        return f"Doc: {title}\n\n{text[:max_chars]}"

    async def docs_create(self, title: str, body: str = "") -> dict[str, Any]:
        doc = await self._request(
            "POST",
            "https://docs.googleapis.com/v1/documents",
            json_body={"title": title},
        )
        doc_id = str(doc.get("documentId") or "")
        if doc_id and body:
            await self.docs_append(doc_id, body)
        return {"documentId": doc_id, "title": doc.get("title", title)}

    async def docs_append(self, document_id: str, text: str) -> dict[str, Any]:
        doc = await self._request("GET", f"https://docs.googleapis.com/v1/documents/{document_id}")
        elements = ((doc.get("body") or {}).get("content")) or []
        end_index = max(1, int((elements[-1].get("endIndex") or 2)) - 1) if elements else 1
        return await self._request(
            "POST",
            f"https://docs.googleapis.com/v1/documents/{document_id}:batchUpdate",
            json_body={
                "requests": [
                    {
                        "insertText": {
                            "location": {"index": end_index},
                            "text": ("\n" if end_index > 1 and not text.startswith("\n") else "") + text,
                        }
                    }
                ]
            },
        )

    # ── Google Sheets ─────────────────────────────────────────────────────

    async def sheets_read(self, spreadsheet_id: str, range_name: str = "A1:Z50") -> str:
        safe_range = urllib.parse.quote(range_name or "A1:Z50", safe="")
        data = await self._request(
            "GET",
            f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/{safe_range}",
        )
        rows = data.get("values") or []
        if not rows:
            return "(Empty range)"
        return "\n".join(" | ".join(str(c) for c in row) for row in rows[:60])[:8000]

    async def sheets_append_row(
        self, spreadsheet_id: str, range_name: str, values: list[str]
    ) -> dict[str, Any]:
        safe_range = urllib.parse.quote(range_name or "A1", safe="")
        return await self._request(
            "POST",
            f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/{safe_range}:append",
            params={"valueInputOption": "USER_ENTERED"},
            json_body={"values": [values]},
        )

    # ── Google Slides ─────────────────────────────────────────────────────

    async def slides_read(self, presentation_id: str, max_chars: int = 8000) -> str:
        pres = await self._request(
            "GET", f"https://slides.googleapis.com/v1/presentations/{presentation_id}"
        )
        title = pres.get("title") or presentation_id
        out_lines = [f"Presentation: {title}"]
        for idx, slide in enumerate(pres.get("slides") or [], 1):
            slide_chunks: list[str] = []
            for pe in slide.get("pageElements") or []:
                shape = pe.get("shape") or {}
                for te in ((shape.get("text") or {}).get("textElements")) or []:
                    content = ((te.get("textRun") or {}).get("content")) or ""
                    if content.strip():
                        slide_chunks.append(content.strip())
            if slide_chunks:
                out_lines.append(f"Slide {idx}: " + " / ".join(slide_chunks))
        return "\n".join(out_lines)[:max_chars]
