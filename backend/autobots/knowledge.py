"""Workspace and Mate Knowledge Base manager (chunked SQLite FTS5 RAG + citations)."""

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import httpx

from .config import ConfigManager, get_ssl_context
from .db import Database, new_id, utc_now


MAX_KB_FILE_BYTES = 15 * 1024 * 1024  # 15 MB cap to keep 1 GiB cloud VMs safe
_WORD_RE = re.compile(r"[^\W_]{2,}", re.UNICODE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _safe_filename(name: str) -> str:
    base = Path(name or "document.txt").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "document.txt"


def _ocr_pdf_bytes(raw_bytes: bytes, max_pages: int = 25, dpi: int = 180) -> list[tuple[str, str]]:
    """Fallback OCR for scanned PDFs using Ghostscript + Tesseract if available."""
    gs = shutil.which("gs")
    tess = shutil.which("tesseract")
    if not gs or not tess or not raw_bytes:
        return []
    cap = max(1, min(int(max_pages), 50))
    sections: list[tuple[str, str]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="autobots_kbm_ocr_") as tmp:
            pdf_path = Path(tmp) / "input.pdf"
            pdf_path.write_bytes(raw_bytes)
            out_pat = str(Path(tmp) / "p%03d.png")
            subprocess.run(
                [
                    gs,
                    "-q",
                    "-dNOPAUSE",
                    "-dBATCH",
                    "-dFirstPage=1",
                    f"-dLastPage={cap}",
                    "-sDEVICE=pnggray",
                    f"-r{dpi}",
                    f"-sOutputFile={out_pat}",
                    str(pdf_path),
                ],
                capture_output=True,
                timeout=90,
                check=False,
            )
            for idx, img in enumerate(sorted(Path(tmp).glob("p*.png")), 1):
                try:
                    res = subprocess.run(
                        [tess, str(img), "stdout", "-l", "eng", "--psm", "3"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    txt = (res.stdout or "").strip()
                    if txt:
                        sections.append((f"p.{idx} (OCR)", txt))
                except Exception:
                    continue
    except Exception:
        return []
    return sections


def _encode_skb_id(doc_key: str) -> str:
    return "skb_" + base64.urlsafe_b64encode(doc_key.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_skb_id(doc_id: str) -> str | None:
    if not doc_id or not doc_id.startswith("skb_"):
        return None
    raw = doc_id[4:]
    pad = "=" * ((4 - len(raw) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(raw + pad).decode("utf-8")
    except Exception:
        return None


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _row_to_skb_doc(r: sqlite3.Row) -> dict[str, Any]:
    doc_key = str(r["doc_key"])
    filename = str(r["filename"])
    source = str(r["source"] or "local")
    keys = r.keys()
    enabled_val = int(r["enabled"]) if "enabled" in keys and r["enabled"] is not None else 1
    return {
        "id": _encode_skb_id(doc_key),
        "scope_type": "global",
        "scope_id": "semantic_kb",
        "title": filename,
        "filename": filename,
        "source_type": f"kb:{source}",
        "source_ref": doc_key,
        "mime_type": "application/pdf" if filename.lower().endswith(".pdf") else "text/plain",
        "char_count": int(r["total_chars"] or 0),
        "chunk_count": int(r["chunk_count"] or 0),
        "embedded_count": int(r["embedded_count"] or 0),
        "enabled": enabled_val,
        "created_at": str(r["updated_at"] or ""),
    }


def extract_sections(filename: str, raw_bytes: bytes, mime_type: str = "") -> list[tuple[str, str]]:
    """Extract (page_label, text) sections from PDF, DOCX, HTML, or plain-text bytes."""
    ext = Path(filename or "").suffix.lower()
    mime = (mime_type or "").lower()

    if ext == ".pdf" or mime == "application/pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        sections: list[tuple[str, str]] = []
        for idx, page in enumerate(reader.pages, 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                sections.append((f"p.{idx}", txt))
        if not sections and len(reader.pages) > 0:
            sections = _ocr_pdf_bytes(raw_bytes, max_pages=min(len(reader.pages), 25), dpi=180)
        return sections

    if ext == ".docx" or "wordprocessingml" in mime:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            if "word/document.xml" not in zf.namelist():
                return []
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        paragraphs: list[str] = []
        for p in root.iter():
            if p.tag.endswith("}p") or p.tag == "p":
                texts = [t.text for t in p.iter() if (t.tag.endswith("}t") or t.tag == "t") and t.text]
                line = "".join(texts).strip()
                if line:
                    paragraphs.append(line)
        joined = "\n".join(paragraphs).strip()
        return [("", joined)] if joined else []

    text = raw_bytes.decode("utf-8", errors="replace")
    if ext in (".html", ".htm") or "text/html" in mime:
        text = _HTML_TAG_RE.sub(" ", text)
        text = html.unescape(text)
        text = re.sub(r"[ \t]+", " ", text)
    text = text.strip()
    return [("", text)] if text else []


def chunk_sections(
    sections: list[tuple[str, str]],
    chunk_size: int = 900,
    overlap: int = 150,
) -> list[tuple[str, str]]:
    """Split extracted sections into overlapping (page_label, chunk_text) pairs."""
    chunks: list[tuple[str, str]] = []
    step = max(chunk_size - overlap, 200)
    for page_label, text in sections:
        cleaned = re.sub(r"\n{3,}", "\n\n", text).strip()
        if not cleaned:
            continue
        if len(cleaned) <= chunk_size:
            chunks.append((page_label, cleaned))
            continue
        start = 0
        while start < len(cleaned):
            end = start + chunk_size
            if end < len(cleaned):
                # Prefer breaking cleanly on a newline or space near chunk_size
                split_at = cleaned.rfind("\n", start + step // 2, end)
                if split_at == -1:
                    split_at = cleaned.rfind(" ", start + step // 2, end)
                if split_at > start:
                    end = split_at
            piece = cleaned[start:end].strip()
            if piece:
                chunks.append((page_label, piece))
            if end >= len(cleaned):
                break
            start = max(end - overlap, start + 1)
    return chunks


class KnowledgeManager:
    """Manages Workspace and Mate knowledge documents, FTS5 indexing, and RAG retrieval."""

    def __init__(
        self,
        cfg_mgr: ConfigManager,
        db: Database,
        google_workspace: Any = None,
    ) -> None:
        self.cfg_mgr = cfg_mgr
        self.db = db
        self.google_workspace = google_workspace

    def _storage_dir(self, scope_type: str, scope_id: str) -> Path:
        d = self.cfg_mgr.home / "knowledge" / scope_type / scope_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _semantic_kb_path(self) -> Path:
        return self.cfg_mgr.home / "knowledge_base.db"

    def _open_semantic_kb(self) -> sqlite3.Connection | None:
        db_path = self._semantic_kb_path()
        if not db_path.is_file():
            return None
        con = sqlite3.connect(str(db_path))
        con.row_factory = sqlite3.Row
        try:
            tbl = con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='kb_docs'"
            ).fetchone()
            if not tbl:
                con.close()
                return None
            try:
                con.execute("ALTER TABLE kb_docs ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1")
                con.commit()
            except sqlite3.OperationalError:
                pass
        except Exception:
            con.close()
            return None
        return con

    def _list_semantic_kb_docs(self) -> list[dict[str, Any]]:
        con = self._open_semantic_kb()
        if con is None:
            return []
        try:
            rows = con.execute("SELECT * FROM kb_docs ORDER BY updated_at DESC").fetchall()
            return [_row_to_skb_doc(r) for r in rows]
        finally:
            con.close()

    def _toggle_semantic_kb_doc(self, doc_key: str, enabled: bool) -> dict[str, Any] | None:
        con = self._open_semantic_kb()
        if con is None:
            return None
        try:
            row = con.execute("SELECT * FROM kb_docs WHERE doc_key = ?", (doc_key,)).fetchone()
            if not row:
                return None
            con.execute(
                "UPDATE kb_docs SET enabled = ? WHERE doc_key = ?",
                (1 if enabled else 0, doc_key),
            )
            con.commit()
            updated = con.execute("SELECT * FROM kb_docs WHERE doc_key = ?", (doc_key,)).fetchone()
            return _row_to_skb_doc(updated) if updated else None
        finally:
            con.close()

    def _delete_semantic_kb_doc(self, doc_key: str) -> bool:
        con = self._open_semantic_kb()
        if con is None:
            return False
        try:
            row = con.execute("SELECT doc_key FROM kb_docs WHERE doc_key = ?", (doc_key,)).fetchone()
            old_chunks = con.execute(
                "SELECT id, content, filename FROM kb_chunks WHERE doc_key = ?", (doc_key,)
            ).fetchall()
            if not row and not old_chunks:
                return False
            for oc in old_chunks:
                try:
                    con.execute(
                        "INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, content, filename) VALUES ('delete', ?, ?, ?)",
                        (oc["id"], oc["content"], oc["filename"]),
                    )
                except Exception:
                    pass
            con.execute("DELETE FROM kb_chunks WHERE doc_key = ?", (doc_key,))
            con.execute("DELETE FROM kb_docs WHERE doc_key = ?", (doc_key,))
            con.commit()
            return True
        finally:
            con.close()

    async def _embed_query_nomic(self, query: str) -> list[float] | None:
        raw = (query or "").strip()[:6000]
        if not raw:
            return None
        if not raw.startswith(("search_query:", "search_document:")):
            raw = "search_query: " + raw
        url = os.environ.get("AUTOBOTS_EMBED_URL", "http://127.0.0.1:8081/v1/embeddings").strip()
        try:
            async with httpx.AsyncClient(timeout=4.0, trust_env=False) as client:
                r = await client.post(url, json={"input": raw, "model": "nomic-embed-text-v1.5"})
                if r.status_code != 200:
                    return None
                vec = r.json()["data"][0]["embedding"]
                return [float(x) for x in vec] if vec else None
        except Exception:
            return None

    def _search_semantic_kb_sync(
        self,
        query: str,
        qvec: list[float] | None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        con = self._open_semantic_kb()
        if con is None:
            return []
        try:
            candidates: dict[int, dict[str, Any]] = {}
            tokens = list(dict.fromkeys(_WORD_RE.findall(query or "")))[:10]
            if tokens:
                fts_q = " OR ".join(f'"{t}"' for t in tokens)
                try:
                    rows = con.execute(
                        """
                        SELECT c.id, c.doc_key, c.filename, c.chunk_idx, c.content, bm25(kb_chunks_fts) AS rank
                        FROM kb_chunks_fts
                        JOIN kb_chunks c ON c.id = kb_chunks_fts.rowid
                        LEFT JOIN kb_docs d ON d.doc_key = c.doc_key
                        WHERE COALESCE(d.enabled, 1) = 1 AND kb_chunks_fts MATCH ?
                        ORDER BY rank ASC
                        LIMIT 12
                        """,
                        (fts_q,),
                    ).fetchall()
                    for idx, r in enumerate(rows):
                        candidates[int(r["id"])] = {
                            "id": int(r["id"]),
                            "doc_key": str(r["doc_key"]),
                            "filename": str(r["filename"]),
                            "chunk_idx": int(r["chunk_idx"]),
                            "content": str(r["content"] or ""),
                            "fts_score": max(0.05, 0.5 - idx * 0.03),
                            "vec_sim": 0.0,
                        }
                except Exception:
                    pass

            if qvec:
                rows = con.execute(
                    """
                    SELECT c.id, c.doc_key, c.filename, c.chunk_idx, c.content, c.embedding_json
                    FROM kb_chunks c
                    LEFT JOIN kb_docs d ON d.doc_key = c.doc_key
                    WHERE COALESCE(d.enabled, 1) = 1 AND c.embedding_json != ''
                    """
                ).fetchall()
                for r in rows:
                    try:
                        vec = json.loads(r["embedding_json"])
                        sim = _cosine(qvec, vec)
                    except Exception:
                        continue
                    rid = int(r["id"])
                    if rid in candidates:
                        candidates[rid]["vec_sim"] = sim
                    elif sim > 0.25:
                        candidates[rid] = {
                            "id": rid,
                            "doc_key": str(r["doc_key"]),
                            "filename": str(r["filename"]),
                            "chunk_idx": int(r["chunk_idx"]),
                            "content": str(r["content"] or ""),
                            "fts_score": 0.0,
                            "vec_sim": sim,
                        }

            if not candidates:
                return []

            ranked = sorted(
                candidates.values(),
                key=lambda x: x["vec_sim"] * 1.5 + x["fts_score"],
                reverse=True,
            )[: max(1, limit)]

            results: list[dict[str, Any]] = []
            for it in ranked:
                fname = it["filename"]
                plabel = f"chunk {it['chunk_idx']}"
                content = it["content"]
                results.append(
                    {
                        "chunk_id": f"skbc_{it['id']}",
                        "doc_id": _encode_skb_id(it["doc_key"]),
                        "title": fname,
                        "filename": fname,
                        "scope_type": "global",
                        "scope_id": "semantic_kb",
                        "page_label": plabel,
                        "chunk_index": it["chunk_idx"],
                        "citation": f"[Source: {fname}, {plabel}]",
                        "snippet": content[:240],
                        "content": content,
                    }
                )
            return results
        finally:
            con.close()

    async def _search_semantic_kb(self, query: str, limit: int = 6) -> list[dict[str, Any]]:
        if not self._semantic_kb_path().is_file():
            return []
        qvec = await self._embed_query_nomic(query)
        return await asyncio.to_thread(self._search_semantic_kb_sync, query, qvec, limit)

    async def ingest_bytes(
        self,
        scope_type: str,
        scope_id: str,
        filename: str,
        raw_bytes: bytes,
        title: str = "",
        source_type: str = "upload",
        source_ref: str = "",
        mime_type: str = "",
    ) -> dict[str, Any]:
        scope = "bot" if scope_type == "bot" else "workspace"
        sid = (scope_id or "global").strip()
        if len(raw_bytes) > MAX_KB_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_KB_FILE_BYTES // (1024 * 1024)} MB limit.")
        safe_name = _safe_filename(filename)
        doc_title = (title or Path(safe_name).stem or safe_name).strip()

        sections = await asyncio.to_thread(extract_sections, safe_name, raw_bytes, mime_type)
        chunks = chunk_sections(sections)
        if not chunks:
            raise ValueError(f"No readable text could be extracted from '{safe_name}'.")

        doc_id = new_id("kdoc")
        dest = self._storage_dir(scope, sid) / f"{doc_id}_{safe_name}"
        dest.write_bytes(raw_bytes)

        char_count = sum(len(c[1]) for c in chunks)
        now = utc_now()
        await self.db.execute(
            """
            INSERT INTO knowledge_docs (
                id, scope_type, scope_id, title, filename, source_type, source_ref,
                mime_type, char_count, chunk_count, enabled, storage_path, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                doc_id,
                scope,
                sid,
                doc_title,
                safe_name,
                source_type,
                source_ref,
                mime_type or "text/plain",
                char_count,
                len(chunks),
                str(dest),
                now,
            ),
        )
        for idx, (page_label, content) in enumerate(chunks):
            await self.db.execute(
                """
                INSERT INTO knowledge_chunks (id, doc_id, scope_type, scope_id, chunk_index, page_label, content)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("kchk"), doc_id, scope, sid, idx, page_label, content),
            )

        doc = await self.db.fetchone("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,))
        assert doc is not None
        return doc

    async def ingest_note(
        self,
        scope_type: str,
        scope_id: str,
        title: str,
        content: str,
    ) -> dict[str, Any]:
        clean_title = (title or "Note").strip()
        slug = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_title).strip("_") or "note"
        return await self.ingest_bytes(
            scope_type=scope_type,
            scope_id=scope_id,
            filename=f"{slug}.md",
            raw_bytes=(content or "").encode("utf-8"),
            title=clean_title,
            source_type="note",
            mime_type="text/markdown",
        )

    async def ingest_gdrive_file(
        self,
        scope_type: str,
        scope_id: str,
        file_id: str,
        title: str = "",
    ) -> dict[str, Any]:
        gws = self.google_workspace
        if not gws or not gws.is_connected():
            raise RuntimeError("Google Workspace is not connected yet.")
        fid = (file_id or "").strip()
        if not fid:
            raise ValueError("Missing Google Drive file_id.")

        meta = await gws._request(
            "GET",
            f"https://www.googleapis.com/drive/v3/files/{fid}",
            params={"fields": "id,name,mimeType,size"},
        )
        name = str(meta.get("name") or fid)
        mime = str(meta.get("mimeType") or "application/octet-stream")
        raw_size = int(meta.get("size") or 0)
        if raw_size > MAX_KB_FILE_BYTES:
            raise ValueError(f"Drive file exceeds {MAX_KB_FILE_BYTES // (1024 * 1024)} MB limit.")
        export_map = {
            "application/vnd.google-apps.document": ("text/plain", ".txt"),
            "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
            "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
        }
        token = await gws.get_access_token()
        ssl_ctx = get_ssl_context()
        async with httpx.AsyncClient(timeout=30.0, verify=ssl_ctx) as client:
            if mime in export_map:
                exp_mime, ext = export_map[mime]
                resp = await client.get(
                    f"https://www.googleapis.com/drive/v3/files/{fid}/export",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"mimeType": exp_mime},
                )
                resp.raise_for_status()
                raw_bytes = resp.content
                filename = name if name.lower().endswith(ext) else f"{name}{ext}"
                out_mime = exp_mime
            else:
                resp = await client.get(
                    f"https://www.googleapis.com/drive/v3/files/{fid}",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"alt": "media"},
                )
                resp.raise_for_status()
                raw_bytes = resp.content
                filename = name
                out_mime = mime

        if len(raw_bytes) > MAX_KB_FILE_BYTES:
            raise ValueError(f"Drive file exceeds {MAX_KB_FILE_BYTES // (1024 * 1024)} MB limit.")

        return await self.ingest_bytes(
            scope_type=scope_type,
            scope_id=scope_id,
            filename=filename,
            raw_bytes=raw_bytes,
            title=title or name,
            source_type="gdrive",
            source_ref=fid,
            mime_type=out_mime,
        )

    async def list_docs(
        self,
        scope_type: str | None = None,
        scope_id: str | None = None,
        include_global: bool = False,
    ) -> list[dict[str, Any]]:
        if scope_type == "global":
            return await asyncio.to_thread(self._list_semantic_kb_docs)
        if scope_type and scope_id:
            docs = await self.db.fetchall(
                "SELECT * FROM knowledge_docs WHERE scope_type = ? AND scope_id = ? ORDER BY created_at DESC",
                (scope_type, scope_id),
            )
        elif scope_type:
            docs = await self.db.fetchall(
                "SELECT * FROM knowledge_docs WHERE scope_type = ? ORDER BY created_at DESC",
                (scope_type,),
            )
        else:
            docs = await self.db.fetchall("SELECT * FROM knowledge_docs ORDER BY created_at DESC")
        if include_global or scope_type is None:
            gdocs = await asyncio.to_thread(self._list_semantic_kb_docs)
            combined = list(docs) + gdocs
            combined.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
            return combined
        return docs

    async def toggle_doc(self, doc_id: str, enabled: bool) -> dict[str, Any] | None:
        skb_key = _decode_skb_id(doc_id)
        if skb_key is not None:
            return await asyncio.to_thread(self._toggle_semantic_kb_doc, skb_key, enabled)
        await self.db.execute(
            "UPDATE knowledge_docs SET enabled = ? WHERE id = ?",
            (1 if enabled else 0, doc_id),
        )
        return await self.db.fetchone("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,))

    async def delete_doc(self, doc_id: str) -> bool:
        skb_key = _decode_skb_id(doc_id)
        if skb_key is not None:
            return await asyncio.to_thread(self._delete_semantic_kb_doc, skb_key)
        doc = await self.db.fetchone("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,))
        if not doc:
            return False
        sp = doc.get("storage_path") or ""
        if sp:
            try:
                Path(sp).unlink(missing_ok=True)
            except Exception:
                pass
        await self.db.execute("DELETE FROM knowledge_docs WHERE id = ?", (doc_id,))
        return True

    async def delete_scope(self, scope_type: str, scope_id: str) -> int:
        scope = "bot" if scope_type == "bot" else "workspace"
        sid = (scope_id or "").strip()
        if not sid:
            return 0
        docs = await self.db.fetchall(
            "SELECT id FROM knowledge_docs WHERE scope_type = ? AND scope_id = ?",
            (scope, sid),
        )
        count = 0
        for d in docs:
            if await self.delete_doc(d["id"]):
                count += 1
        scope_dir = self.cfg_mgr.home / "knowledge" / scope / sid
        if scope_dir.is_dir():
            try:
                if not any(scope_dir.iterdir()):
                    scope_dir.rmdir()
            except Exception:
                pass
        return count

    async def search(
        self,
        query: str,
        workspace_id: str = "",
        bot_id: str = "",
        limit: int = 6,
        include_global: bool = True,
    ) -> list[dict[str, Any]]:
        scopes: list[tuple[str, str]] = []
        if workspace_id:
            scopes.append(("workspace", workspace_id))
        if bot_id:
            scopes.append(("bot", bot_id))
        if not scopes:
            # Global fallback across all enabled docs
            scope_sql = "1=1"
            scope_params: list[Any] = []
        else:
            clauses = ["(d.scope_type = ? AND d.scope_id = ?)" for _ in scopes]
            scope_sql = "(" + " OR ".join(clauses) + ")"
            scope_params = [val for pair in scopes for val in pair]

        raw_q = (query or "").strip()
        tokens = list(dict.fromkeys(_WORD_RE.findall(raw_q)))[:12]
        rows: list[dict[str, Any]] = []
        if tokens:
            fts_query = " OR ".join(f'"{t}"' for t in tokens)
            try:
                rows = await self.db.fetchall(
                    f"""
                    SELECT
                        c.id, c.doc_id, c.scope_type, c.scope_id, c.chunk_index, c.page_label, c.content,
                        d.title, d.filename, d.source_type
                    FROM knowledge_chunks_fts f
                    JOIN knowledge_chunks c ON c.rowid = f.rowid
                    JOIN knowledge_docs d ON d.id = c.doc_id
                    WHERE d.enabled = 1 AND {scope_sql} AND knowledge_chunks_fts MATCH ?
                    ORDER BY bm25(knowledge_chunks_fts)
                    LIMIT ?
                    """,
                    (*scope_params, fts_query, limit),
                )
            except Exception:
                rows = []

        like_terms = tokens[:4] if tokens else ([raw_q[:32]] if raw_q else [])
        if not rows and like_terms:
            like_clauses = " OR ".join("c.content LIKE ? ESCAPE '\\'" for _ in like_terms)
            like_params = [f"%{_escape_like(t)}%" for t in like_terms]
            rows = await self.db.fetchall(
                f"""
                SELECT
                    c.id, c.doc_id, c.scope_type, c.scope_id, c.chunk_index, c.page_label, c.content,
                    d.title, d.filename, d.source_type
                FROM knowledge_chunks c
                JOIN knowledge_docs d ON d.id = c.doc_id
                WHERE d.enabled = 1 AND {scope_sql} AND ({like_clauses})
                ORDER BY d.created_at DESC, c.chunk_index ASC
                LIMIT ?
                """,
                (*scope_params, *like_params, limit),
            )

        results: list[dict[str, Any]] = []
        for r in rows:
            title = str(r.get("title") or r.get("filename") or "Document")
            plabel = str(r.get("page_label") or "").strip()
            cit = f"[Source: {title}, {plabel}]" if plabel else f"[Source: {title}]"
            content = str(r.get("content") or "")
            results.append(
                {
                    "chunk_id": r["id"],
                    "doc_id": r["doc_id"],
                    "title": title,
                    "filename": r.get("filename") or "",
                    "scope_type": r["scope_type"],
                    "scope_id": r["scope_id"],
                    "page_label": plabel,
                    "chunk_index": r["chunk_index"],
                    "citation": cit,
                    "snippet": content[:240],
                    "content": content,
                }
            )
        if include_global and len(results) < limit:
            remaining = max(1, limit - len(results))
            ghits = await self._search_semantic_kb(raw_q, limit=remaining)
            results.extend(ghits)
        return results[:limit]

    def format_context_block(self, hits: list[dict[str, Any]]) -> str:
        if not hits:
            return ""
        lines = [
            "## Grounded Knowledge Base",
            "Use the relevant document excerpts below when answering and cite them inline using their exact [Source: ...] tag:",
        ]
        for h in hits:
            lines.append(f"### {h['citation']} ({h['scope_type']})\n{h['content'][:1100]}")
        return "\n\n".join(lines)
