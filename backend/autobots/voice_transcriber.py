"""Offline speech-to-text for Telegram voice messages via Homebrew whisper.cpp + ffmpeg."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .config import ConfigManager


class VoiceTranscriber:
    """Converts Telegram voice notes locally on Apple Silicon using ffmpeg + whisper-cli."""

    def __init__(self, cfg_mgr: ConfigManager) -> None:
        self.cfg_mgr = cfg_mgr

    def find_whisper_bin(self) -> str | None:
        for cand in (
            "/opt/homebrew/bin/whisper-cli",
            "/usr/local/bin/whisper-cli",
            "/opt/homebrew/bin/whisper-cpp",
            "/usr/local/bin/whisper-cpp",
        ):
            if Path(cand).is_file():
                return cand
        return shutil.which("whisper-cli") or shutil.which("whisper-cpp")

    def find_ffmpeg_bin(self) -> str | None:
        for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
            if Path(cand).is_file():
                return cand
        return shutil.which("ffmpeg")

    def find_model_path(self) -> str | None:
        explicit = (self.cfg_mgr.config.whisper_model_path or "").strip()
        if explicit:
            p = Path(explicit).expanduser()
            if p.is_file():
                return str(p)
        wdir = self.cfg_mgr.models_dir / "whisper"
        preferred = wdir / "ggml-base.bin"
        if preferred.is_file():
            return str(preferred)
        if wdir.is_dir():
            bins = sorted(wdir.glob("*.bin"))
            if bins:
                return str(bins[0])
        return None

    def status(self) -> dict[str, Any]:
        wbin = self.find_whisper_bin()
        fbin = self.find_ffmpeg_bin()
        model = self.find_model_path()
        return {
            "whisper_found": bool(wbin),
            "whisper_path": wbin or "",
            "ffmpeg_found": bool(fbin),
            "ffmpeg_path": fbin or "",
            "model_found": bool(model),
            "model_path": model or "",
            "ready": bool(wbin and fbin and model),
        }

    async def transcribe_bytes(self, audio_bytes: bytes, suffix: str = ".ogg") -> str:
        wbin = self.find_whisper_bin()
        fbin = self.find_ffmpeg_bin()
        model = self.find_model_path()
        if not wbin or not fbin or not model:
            raise RuntimeError(
                "Offline voice transcription is not ready (requires whisper-cli, ffmpeg, and ggml-base.bin)."
            )

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            src = tdir / f"voice{suffix}"
            wav = tdir / "voice_16k.wav"
            src.write_bytes(audio_bytes)

            ff_proc = await asyncio.create_subprocess_exec(
                fbin,
                "-y",
                "-i",
                str(src),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(wav),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, ff_err = await asyncio.wait_for(ff_proc.communicate(), timeout=20.0)
            if ff_proc.returncode != 0 or not wav.is_file():
                raise RuntimeError(f"ffmpeg conversion failed: {ff_err.decode(errors='replace').strip()}")

            wh_proc = await asyncio.create_subprocess_exec(
                wbin,
                "-m",
                model,
                "-f",
                str(wav),
                "-nt",
                "--no-prints",
                "-l",
                "auto",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await asyncio.wait_for(wh_proc.communicate(), timeout=60.0)
            if wh_proc.returncode != 0:
                wh_proc = await asyncio.create_subprocess_exec(
                    wbin,
                    "-m",
                    model,
                    "-f",
                    str(wav),
                    "-nt",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out_b, err_b = await asyncio.wait_for(wh_proc.communicate(), timeout=60.0)
                if wh_proc.returncode != 0:
                    raise RuntimeError(f"whisper-cli failed: {err_b.decode(errors='replace').strip()}")

            transcript = " ".join(
                ln.strip()
                for ln in out_b.decode("utf-8", errors="replace").splitlines()
                if ln.strip() and not ln.strip().startswith("[")
            ).strip()
            return transcript
