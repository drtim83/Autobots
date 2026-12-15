"""Multi-account Microsoft Graph OAuth 2.0 PKCE client + macOS Outlook/Mail fallback."""

from __future__ import annotations

import asyncio
import base64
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


MICROSOFT_SCOPES = [
    "offline_access",
    "User.Read",
    "Mail.ReadWrite",
    "Mail.Send",
    "Calendars.ReadWrite",
]


def _normalize_account(account: str) -> str:
    val = (account or "outlook").strip().lower()
    if "utp" in val:
        return "utp"
    if val in ("all", "*"):
        return "all"
    return re.sub(r"[^a-z0-9_-]+", "_", val) or "outlook"


class MicrosoftWorkspaceClient:
    """Connects Outlook & UTP (@utp.edu.my) via Microsoft Graph OAuth or Mac desktop fallback."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr
        self.client_cfg_path: Path = cfg_mgr.home / "ms_client_config.json"
        self.tokens_path: Path = cfg_mgr.home / "ms_tokens.json"
        self._pending_oauth: dict[str, tuple[str, str, str]] = {}

    def _load_client_cfg(self) -> dict[str, str]:
        if not self.client_cfg_path.is_file():
            return {}
        try:
            raw = json.loads(self.client_cfg_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
            return {
                "client_id": str(raw.get("client_id") or "").strip(),
                "client_secret": str(raw.get("client_secret") or "").strip(),
                "tenant": str(raw.get("tenant") or "common").strip() or "common",
            }
        except Exception:
            return {}

    def save_client_config(
        self, client_id: str, client_secret: str = "", tenant: str = "common"
    ) -> dict[str, Any]:
        cid = (client_id or "").strip()
        if not cid:
            raise ValueError("Missing Azure Application (client) ID.")
        payload = {
            "client_id": cid,
            "client_secret": (client_secret or "").strip(),
            "tenant": (tenant or "common").strip() or "common",
        }
        self.client_cfg_path.parent.mkdir(parents=True, exist_ok=True)
        self.client_cfg_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.chmod(self.client_cfg_path, 0o600)
        return self.status()

    def _load_tokens(self) -> dict[str, Any]:
        if not self.tokens_path.is_file():
            return {"accounts": {}}
        try:
            raw = json.loads(self.tokens_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("accounts"), dict):
                return raw
        except Exception:
            pass
        return {"accounts": {}}

    def _save_tokens(self, data: dict[str, Any]) -> None:
        self.tokens_path.parent.mkdir(parents=True, exist_ok=True)
        self.tokens_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.chmod(self.tokens_path, 0o600)

    def _account_connected(self, tok: dict[str, Any]) -> bool:
        if not tok:
            return False
        if tok.get("refresh_token"):
            return True
        return bool(tok.get("access_token")) and float(tok.get("expires_at") or 0) > time.time() + 15

    def connected_accounts(self) -> list[str]:
        accts = self._load_tokens().get("accounts") or {}
        return [k for k, v in accts.items() if self._account_connected(v)]

    def status(self) -> dict[str, Any]:
        ccfg = self._load_client_cfg()
        accts_raw = self._load_tokens().get("accounts") or {}
        accounts = {
            k: {
                "email": str(v.get("email") or ""),
                "connected": self._account_connected(v),
            }
            for k, v in accts_raw.items()
        }
        cfg = self.cfg_mgr.config
        base = f"http://{cfg.host}:{cfg.port}/api/microsoft/oauth/start"
        return {
            "client_configured": bool(ccfg.get("client_id")),
            "tenant": ccfg.get("tenant") or "common",
            "accounts": accounts,
            "desktop_outlook_installed": Path("/Applications/Microsoft Outlook.app").is_dir(),
            "oauth_urls": {
                "outlook": f"{base}?account=outlook",
                "utp": f"{base}?account=utp",
            },
        }

    def build_auth_url(self, redirect_uri: str, account: str = "outlook") -> str:
        """Build Microsoft identity platform OAuth 2.0 PKCE authorization URL."""
        ccfg = self._load_client_cfg()
        cid = ccfg.get("client_id")
        if not cid:
            raise RuntimeError(
                "Azure client_id is not configured yet. Configure it via /api/microsoft/config first."
            )
        acct = _normalize_account(account)
        if acct == "all":
            acct = "outlook"
        tenant = ccfg.get("tenant") or "common"
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .decode("ascii")
            .rstrip("=")
        )
        state = secrets.token_urlsafe(24)
        self._pending_oauth[state] = (verifier, redirect_uri, acct)
        params = {
            "client_id": cid,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "response_mode": "query",
            "scope": " ".join(MICROSOFT_SCOPES),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?{urllib.parse.urlencode(params)}"

    async def exchange_code(self, code: str, state: str) -> dict[str, Any]:
        """Exchange OAuth code + PKCE verifier for Graph tokens and store under accounts[label]."""
        pending = self._pending_oauth.pop(state, None)
        if not pending:
            raise RuntimeError("Invalid or expired Microsoft OAuth state. Restart sign-in.")
        verifier, redirect_uri, acct = pending
        ccfg = self._load_client_cfg()
        cid = ccfg.get("client_id")
        if not cid:
            raise RuntimeError("Azure client_id missing from ms_client_config.json.")
        tenant = ccfg.get("tenant") or "common"

        form: dict[str, str] = {
            "client_id": cid,
            "scope": " ".join(MICROSOFT_SCOPES),
            "code": code,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        }
        if ccfg.get("client_secret"):
            form["client_secret"] = ccfg["client_secret"]

        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=20.0, verify=ssl_ctx, trust_env=False) as client:
            resp = await client.post(
                f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                data=form,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Microsoft token exchange failed ({resp.status_code}): {resp.text[:400]}")
            tok_data = resp.json()
            access_token = str(tok_data.get("access_token") or "")
            email_addr = ""
            if access_token:
                me_resp = await client.get(
                    "https://graph.microsoft.com/v1.0/me",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if me_resp.status_code == 200:
                    me = me_resp.json()
                    email_addr = str(me.get("mail") or me.get("userPrincipalName") or "")

        if "utp.edu.my" in email_addr.lower() and acct == "outlook":
            acct = "utp"

        all_toks = self._load_tokens()
        all_toks.setdefault("accounts", {})[acct] = {
            "email": email_addr,
            "access_token": access_token,
            "refresh_token": str(tok_data.get("refresh_token") or ""),
            "expires_at": time.time() + float(tok_data.get("expires_in") or 3600),
            "scopes": str(tok_data.get("scope") or "").split() or MICROSOFT_SCOPES,
        }
        self._save_tokens(all_toks)
        return {"account": acct, "email": email_addr, "status": self.status()}

    async def get_access_token(self, account: str) -> str:
        """Return valid Graph access token for account, refreshing automatically when expired."""
        acct = _normalize_account(account)
        all_toks = self._load_tokens()
        tok = (all_toks.get("accounts") or {}).get(acct)
        if not tok:
            raise RuntimeError(f"Microsoft account '{acct}' is not connected via Graph OAuth.")
        access = str(tok.get("access_token") or "")
        expires_at = float(tok.get("expires_at") or 0)
        if access and expires_at - 60 > time.time():
            return access

        refresh = str(tok.get("refresh_token") or "")
        if not refresh:
            raise RuntimeError(f"Microsoft token for '{acct}' expired with no refresh_token.")
        ccfg = self._load_client_cfg()
        cid = ccfg.get("client_id")
        if not cid:
            raise RuntimeError("Azure client_id missing from ms_client_config.json.")
        tenant = ccfg.get("tenant") or "common"

        form: dict[str, str] = {
            "client_id": cid,
            "refresh_token": refresh,
            "grant_type": "refresh_token",
            "scope": " ".join(MICROSOFT_SCOPES),
        }
        if ccfg.get("client_secret"):
            form["client_secret"] = ccfg["client_secret"]

        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=20.0, verify=ssl_ctx, trust_env=False) as client:
            resp = await client.post(
                f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                data=form,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Microsoft refresh failed for '{acct}' ({resp.status_code}): {resp.text[:300]}")
            refreshed = resp.json()

        tok["access_token"] = str(refreshed.get("access_token") or "")
        tok["expires_at"] = time.time() + float(refreshed.get("expires_in") or 3600)
        if refreshed.get("refresh_token"):
            tok["refresh_token"] = str(refreshed["refresh_token"])
        all_toks["accounts"][acct] = tok
        self._save_tokens(all_toks)
        return tok["access_token"]

    async def _graph_req(
        self,
        account: str,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        token = await self.get_access_token(account)
        headers = {"Authorization": f"Bearer {token}", **(extra_headers or {})}
        url = path if path.startswith("https://") else f"https://graph.microsoft.com/v1.0{path}"
        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=25.0, verify=ssl_ctx, trust_env=False) as client:
            resp = await client.request(method, url, params=params, json=json_body, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"Microsoft Graph error ({resp.status_code}): {resp.text[:500]}")
            return resp.json() if resp.content else {}

    # ── Microsoft Graph Mail & Calendar ───────────────────────────────────

    async def graph_mail_list(
        self, account: str, query: str = "", limit: int = 8
    ) -> list[dict[str, Any]]:
        top = max(1, min(int(limit or 8), 25))
        params: dict[str, Any] = {
            "$top": top,
            "$select": "id,subject,from,receivedDateTime,bodyPreview,isRead",
        }
        headers: dict[str, str] = {}
        if query.strip():
            safe_q = query.strip().replace('"', "")
            params["$search"] = f'"{safe_q}"'
            headers["ConsistencyLevel"] = "eventual"
        else:
            params["$orderby"] = "receivedDateTime desc"

        data = await self._graph_req(
            account, "GET", "/me/messages", params=params, extra_headers=headers
        )
        out: list[dict[str, Any]] = []
        for m in data.get("value") or []:
            sender = ((m.get("from") or {}).get("emailAddress") or {})
            from_str = sender.get("address") or sender.get("name") or ""
            out.append(
                {
                    "id": m.get("id", ""),
                    "account": account,
                    "subject": m.get("subject") or "(no subject)",
                    "from": from_str,
                    "date": m.get("receivedDateTime") or "",
                    "snippet": m.get("bodyPreview") or "",
                }
            )
        return out

    async def graph_mail_read(self, account: str, message_id: str) -> dict[str, Any]:
        m = await self._graph_req(
            account,
            "GET",
            f"/me/messages/{message_id}",
            params={"$select": "id,subject,from,toRecipients,receivedDateTime,body"},
        )
        body_obj = m.get("body") or {}
        content = str(body_obj.get("content") or "")
        if (body_obj.get("contentType") or "").lower() == "html":
            content = html.unescape(re.sub(r"<[^>]+>", " ", content))
            content = re.sub(r"\s+", " ", content).strip()
        sender = ((m.get("from") or {}).get("emailAddress") or {})
        return {
            "id": m.get("id", message_id),
            "account": account,
            "subject": m.get("subject") or "(no subject)",
            "from": sender.get("address") or sender.get("name") or "",
            "date": m.get("receivedDateTime") or "",
            "body": content[:10000],
        }

    async def graph_mail_draft(
        self, account: str, to: str, subject: str, body: str
    ) -> dict[str, Any]:
        return await self._graph_req(
            account,
            "POST",
            "/me/messages",
            json_body={
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": to}}],
            },
        )

    async def graph_mail_send(
        self, account: str, to: str, subject: str, body: str
    ) -> dict[str, Any]:
        return await self._graph_req(
            account,
            "POST",
            "/me/sendMail",
            json_body={
                "message": {
                    "subject": subject,
                    "body": {"contentType": "Text", "content": body},
                    "toRecipients": [{"emailAddress": {"address": to}}],
                },
                "saveToSentItems": True,
            },
        )

    async def graph_calendar_agenda(
        self, account: str, days: int = 7, limit: int = 15
    ) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        end = now + timedelta(days=max(1, min(int(days or 7), 60)))
        data = await self._graph_req(
            account,
            "GET",
            "/me/calendarView",
            params={
                "startDateTime": now.isoformat().replace("+00:00", "Z"),
                "endDateTime": end.isoformat().replace("+00:00", "Z"),
                "$top": max(1, min(int(limit or 15), 50)),
                "$orderby": "start/dateTime",
                "$select": "id,subject,start,end,location",
            },
        )
        events: list[dict[str, Any]] = []
        for ev in data.get("value") or []:
            events.append(
                {
                    "id": ev.get("id", ""),
                    "account": account,
                    "summary": ev.get("subject") or "(No title)",
                    "start": (ev.get("start") or {}).get("dateTime") or "",
                    "end": (ev.get("end") or {}).get("dateTime") or "",
                    "location": ((ev.get("location") or {}).get("displayName") or ""),
                }
            )
        return events

    async def graph_calendar_create(
        self,
        account: str,
        summary: str,
        start_iso: str,
        end_iso: str,
        body: str = "",
        location: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "subject": summary,
            "start": {"dateTime": start_iso, "timeZone": "Asia/Kuala_Lumpur"},
            "end": {"dateTime": end_iso, "timeZone": "Asia/Kuala_Lumpur"},
            "body": {"contentType": "Text", "content": body},
        }
        if location:
            payload["location"] = {"displayName": location}
        return await self._graph_req(account, "POST", "/me/events", json_body=payload)

    # ── macOS Desktop Fallback (Outlook App / Apple Mail) ─────────────────

    async def _run_osascript(self, script: str, timeout: float = 15.0) -> tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            "osascript",
            "-e",
            script,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return 124, "", "osascript timed out (app may be busy or prompting for Automation permission)."
        return (
            proc.returncode or 0,
            out_b.decode(errors="replace").strip(),
            err_b.decode(errors="replace").strip(),
        )

    async def desktop_mail_list(
        self, account: str = "all", query: str = "", limit: int = 8
    ) -> str:
        lim = max(1, min(int(limit or 8), 20))
        acct_filter = "" if account in ("all", "") else _normalize_account(account)
        q_low = (query or "").replace('"', '\\"')
        script = f'''
tell application "Microsoft Outlook"
    set outList to {{}}
    set msgs to messages of inbox
    set maxCount to {lim}
    repeat with m in msgs
        try
            set acctName to ""
            try
                set acctName to (name of account of m) as text
            end try
            set subj to (subject of m) as text
            set snd to ""
            try
                set snd to (address of sender of m) as text
            end try
            set dt to (time received of m) as text
            set okAcct to ("{acct_filter}" is "" or (acctName contains "{acct_filter}" or snd contains "{acct_filter}"))
            set okQuery to ("{q_low}" is "" or (subj contains "{q_low}" or snd contains "{q_low}"))
            if okAcct and okQuery then
                set end of outList to ("[" & acctName & "] " & subj & " — " & snd & " (" & dt & ")")
                if (count of outList) >= maxCount then exit repeat
            end if
        end try
    end repeat
    if (count of outList) = 0 then return "NO_MESSAGES"
    set AppleScript's text item delimiters to linefeed
    return outList as text
end tell
'''
        rc, out, err = await self._run_osascript(script)
        if rc == 0 and out:
            if out == "NO_MESSAGES":
                return f"No desktop Outlook messages matched (account={account})."
            return f"Desktop Outlook Inbox:\n{out}"

        # Try Apple Mail if Outlook desktop failed or is in New Outlook mode
        mail_script = f'''
if application "Mail" is running then
    tell application "Mail"
        set outList to {{}}
        repeat with m in (messages 1 thru {lim} of inbox)
            try
                set subj to subject of m
                set snd to sender of m
                set end of outList to (subj & " — " & snd)
            end try
        end repeat
        if (count of outList) = 0 then return "NO_MAIL"
        set AppleScript's text item delimiters to linefeed
        return outList as text
    end tell
else
    return "MAIL_NOT_RUNNING"
end if
'''
        mrc, mout, _ = await self._run_osascript(mail_script, timeout=10.0)
        if mrc == 0 and mout and mout not in ("MAIL_NOT_RUNNING", "NO_MAIL"):
            return f"Apple Mail Inbox:\n{mout}"

        return (
            "Microsoft Outlook is running in New Outlook mode (which blocks AppleScript) and Microsoft Graph "
            f"OAuth is not connected yet ({err or 'Desktop bridge unavailable'}). "
            f"Either connect Graph OAuth at http://127.0.0.1:8787/api/microsoft/oauth/start?account={acct_filter or 'outlook'}, "
            "or switch Outlook menu -> Legacy Outlook for instant Mac bridge access."
        )

    async def desktop_mail_draft(self, to: str, subject: str, body: str) -> str:
        safe_to = to.replace('"', '\\"')
        safe_sub = subject.replace('"', '\\"')
        safe_body = body.replace('"', '\\"')
        script = f'''
tell application "Microsoft Outlook"
    set newMsg to make new outgoing message with properties {{subject:"{safe_sub}", content:"{safe_body}"}}
    make new recipient at newMsg with properties {{email address:{{address:"{safe_to}"}}}}
    open newMsg
    activate
end tell
'''
        rc, _, err = await self._run_osascript(script)
        if rc == 0:
            return f"Opened draft in Microsoft Outlook to {to}: {subject}"
        return (
            f"Could not create desktop Outlook draft ({err}). "
            "Connect Microsoft Graph OAuth to create cloud drafts across Outlook & UTP."
        )

    async def desktop_calendar_agenda(self, days: int = 7) -> str:
        script = f'''
tell application "Microsoft Outlook"
    set nowDate to (current date)
    set endDate to nowDate + ({max(1, min(int(days or 7), 30))} * days)
    set evs to (every calendar event whose start time >= nowDate and start time <= endDate)
    set outList to {{}}
    repeat with e in evs
        try
            set end of outList to ((subject of e) & " — " & ((start time of e) as text))
            if (count of outList) >= 15 then exit repeat
        end try
    end repeat
    if (count of outList) = 0 then return "NO_EVENTS"
    set AppleScript's text item delimiters to linefeed
    return outList as text
end tell
'''
        rc, out, err = await self._run_osascript(script)
        if rc == 0 and out:
            if out == "NO_EVENTS":
                return f"No desktop Outlook calendar events in the next {days} days."
            return f"Desktop Outlook Calendar:\n{out}"
        return (
            f"Desktop Outlook calendar unavailable ({err or 'New Outlook blocks AppleScript'}). "
            "Connect Microsoft Graph OAuth at http://127.0.0.1:8787/api/microsoft/oauth/start"
        )

    # ── Unified Routing (Graph First, Desktop Fallback) ───────────────────

    def _pick_accounts(self, account: str) -> list[str]:
        acct = _normalize_account(account)
        connected = self.connected_accounts()
        if acct == "all":
            return connected
        return [acct] if acct in connected else []

    async def mail_list(
        self, account: str = "all", query: str = "", limit: int = 8
    ) -> str:
        targets = self._pick_accounts(account)
        if targets:
            sections: list[str] = []
            for acct in targets:
                items = await self.graph_mail_list(acct, query=query, limit=limit)
                if not items:
                    sections.append(f"[{acct}] No messages matched.")
                else:
                    lines = [f"[{acct}] ({len(items)} messages):"]
                    for i, m in enumerate(items, 1):
                        lines.append(
                            f"{i}. [{m['id']}] {m['subject']}\n   From: {m['from']} ({m['date']})\n   {m['snippet'][:160]}"
                        )
                    sections.append("\n".join(lines))
            return "\n\n".join(sections)
        return await self.desktop_mail_list(account=account, query=query, limit=limit)

    async def mail_read(self, account: str, message_id: str) -> str:
        targets = self._pick_accounts(account)
        if not targets:
            raise RuntimeError(
                f"Reading full message IDs requires Microsoft Graph OAuth for '{account}'. "
                f"Connect at http://127.0.0.1:8787/api/microsoft/oauth/start?account={_normalize_account(account)}"
            )
        m = await self.graph_mail_read(targets[0], message_id)
        return f"[{m['account']}] From: {m['from']}\nSubject: {m['subject']}\nDate: {m['date']}\n\n{m['body']}"

    async def mail_draft(
        self, account: str, to: str, subject: str, body: str
    ) -> str:
        targets = self._pick_accounts(account)
        if targets:
            res = await self.graph_mail_draft(targets[0], to=to, subject=subject, body=body)
            return f"Created [{targets[0]}] draft ID: {res.get('id', '')}"
        return await self.desktop_mail_draft(to=to, subject=subject, body=body)

    async def mail_send(
        self, account: str, to: str, subject: str, body: str
    ) -> str:
        targets = self._pick_accounts(account)
        if not targets:
            raise RuntimeError(
                f"Sending mail requires Microsoft Graph OAuth for '{account}'. "
                f"Connect at http://127.0.0.1:8787/api/microsoft/oauth/start?account={_normalize_account(account)}"
            )
        await self.graph_mail_send(targets[0], to=to, subject=subject, body=body)
        return f"Sent [{targets[0]}] email to {to}: {subject}"

    async def calendar_agenda(self, account: str = "all", days: int = 7) -> str:
        targets = self._pick_accounts(account)
        if targets:
            sections: list[str] = []
            for acct in targets:
                evs = await self.graph_calendar_agenda(acct, days=days)
                if not evs:
                    sections.append(f"[{acct}] No events in next {days} day(s).")
                else:
                    lines = [f"[{acct}] Calendar:"]
                    for ev in evs:
                        loc = f" ({ev['location']})" if ev["location"] else ""
                        lines.append(f"• {ev['summary']} — {ev['start']}{loc}")
                    sections.append("\n".join(lines))
            return "\n\n".join(sections)
        return await self.desktop_calendar_agenda(days=days)

    async def calendar_create(
        self,
        account: str,
        summary: str,
        start_iso: str,
        end_iso: str,
        body: str = "",
        location: str = "",
    ) -> str:
        targets = self._pick_accounts(account)
        if not targets:
            raise RuntimeError(
                f"Creating Microsoft Calendar events requires Microsoft Graph OAuth for '{account}'. "
                f"Connect at http://127.0.0.1:8787/api/microsoft/oauth/start?account={_normalize_account(account)}"
            )
        res = await self.graph_calendar_create(
            targets[0],
            summary=summary,
            start_iso=start_iso,
            end_iso=end_iso,
            body=body,
            location=location,
        )
        return f"Created [{targets[0]}] event '{summary}' (ID: {res.get('id', '')})."
