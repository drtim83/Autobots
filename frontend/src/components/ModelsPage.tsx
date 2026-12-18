import { useEffect, useState } from 'react';
import {
  Play,
  Square,
  Cpu,
  HardDrive,
  RefreshCw,
  Trash2,
  Download,
  Search,
  XCircle,
  CheckCircle2,
} from 'lucide-react';
import { api } from '../api';
import type { DownloadState, LlamaStatus, LocalModel } from '../types';

interface HfFile {
  filename: string;
  size_gb: number;
  ram_hint: string;
  url: string;
  installed: boolean;
}

const HF_SUGGESTIONS = [
  'Qwen/Qwen2.5-3B-Instruct-GGUF',
  'Qwen/Qwen2.5-1.5B-Instruct-GGUF',
  'bartowski/Llama-3.2-3B-Instruct-GGUF',
];

export function ModelsPage({
  downloads,
  onRefreshGlobal,
}: {
  downloads: Record<string, DownloadState>;
  onRefreshGlobal: () => void;
}) {
  const [status, setStatus] = useState<LlamaStatus | null>(null);
  const [models, setModels] = useState<LocalModel[]>([]);
  const [serverDownloads, setServerDownloads] = useState<Record<string, DownloadState>>({});
  const [selectedModel, setSelectedModel] = useState('');
  const [ctxSize, setCtxSize] = useState(4096);
  const [gpuLayers, setGpuLayers] = useState(99);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Hugging Face state
  const [hfQuery, setHfQuery] = useState('');
  const [hfLoading, setHfLoading] = useState(false);
  const [hfRepoId, setHfRepoId] = useState('');
  const [hfFiles, setHfFiles] = useState<HfFile[]>([]);

  const load = async () => {
    const [st, mods] = await Promise.all([api.llamaStatus(), api.llamaModels()]);
    setStatus(st);
    setModels(mods.models);
    if (mods.downloads) setServerDownloads(mods.downloads);
    setCtxSize(st.ctx_size || 4096);
    setGpuLayers(st.gpu_layers ?? 99);
    setSelectedModel((prev) => {
      if (prev && mods.models.some((m) => m.path === prev)) return prev;
      if (st.model_path && mods.models.some((m) => m.path === st.model_path)) return st.model_path;
      const chat = mods.models.find((m) => !m.is_embedding);
      return chat ? chat.path : mods.models[0]?.path || '';
    });
  };

  useEffect(() => {
    load();
  }, []);

  const mergedDownloads = { ...serverDownloads, ...downloads };
  const completedKeys = Object.values(mergedDownloads)
    .filter((d) => d.status === 'completed')
    .map((d) => d.id)
    .sort()
    .join(',');

  useEffect(() => {
    if (completedKeys) {
      load();
      onRefreshGlobal();
      if (hfRepoId) {
        api.inspectHfModels(hfRepoId).then((r) => setHfFiles(r.files)).catch(() => {});
      }
    }
  }, [completedKeys]);

  const handleStart = async () => {
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const st = await api.llamaStart({
        model_path: selectedModel || undefined,
        ctx_size: ctxSize,
        gpu_layers: gpuLayers,
      });
      setStatus(st);
      onRefreshGlobal();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    setError('');
    try {
      const st = await api.llamaStop();
      setStatus(st);
      onRefreshGlobal();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteModel = async (m: LocalModel) => {
    if (!window.confirm(`Delete local LLM "${m.name}" (${m.size_gb} GB) from disk?`)) return;
    setError('');
    setNotice('');
    try {
      const res = await api.deleteLlamaModel(m.path);
      setNotice(`Deleted ${res.deleted} (freed ${res.freed_mb} MB).`);
      await load();
      onRefreshGlobal();
    } catch (err) {
      setError(`Delete failed: ${err}`);
    }
  };

  const handleInspectHf = async (queryOverride?: string) => {
    const q = (queryOverride ?? hfQuery).trim();
    if (!q) return;
    if (queryOverride) setHfQuery(queryOverride);
    setHfLoading(true);
    setError('');
    try {
      const res = await api.inspectHfModels(q);
      setHfRepoId(res.repo_id);
      setHfFiles(res.files);
      if (res.files.length === 0) {
        setNotice(`No runnable .gguf files found in ${res.repo_id}.`);
      }
    } catch (err) {
      setHfFiles([]);
      setError(`Hugging Face inspect failed: ${err}`);
    } finally {
      setHfLoading(false);
    }
  };

  const handleDownloadHf = async (f: HfFile) => {
    setError('');
    try {
      await api.downloadHfModel(f.url, f.filename);
      await load();
    } catch (err) {
      setError(`Download failed: ${err}`);
    }
  };

  const activeDownloads = Object.values(mergedDownloads).filter(
    (d) => d.status === 'downloading' || d.status === 'starting',
  );

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Local LLM Manager (llama.cpp)</h1>
          <p className="text-sm text-slate-400 mt-1">
            Start, stop, delete, or download GGUF models from Hugging Face with Metal GPU acceleration.
          </p>
        </div>
        <button
          onClick={load}
          className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {notice && (
        <div className="rounded-lg bg-emerald-950/50 border border-emerald-500/30 px-4 py-2 text-xs text-emerald-200">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-lg bg-rose-950/50 border border-rose-500/30 px-4 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {status && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400">llama-server Status</div>
            <div className={`text-lg font-bold mt-1 ${status.healthy ? 'text-emerald-400' : 'text-amber-400'}`}>
              {status.healthy ? (status.relayed_from_mac ? 'ONLINE (Mac Relay)' : 'ONLINE') : 'STOPPED'}
            </div>
            <div className="text-[11px] font-mono text-slate-400 mt-1 truncate" title={status.active_model_name || ''}>
              {status.host}:{status.port} {status.pid ? `· PID ${status.pid}` : status.active_model_name ? `· ${status.active_model_name}` : ''}
            </div>
            {status.mac?.embed_healthy && (
              <div className="text-[11px] font-mono text-emerald-400/90 mt-1 truncate">
                Embed :8081 ONLINE · nomic-v1.5
              </div>
            )}
          </div>

          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400 flex items-center gap-1">
              <Cpu className="w-3.5 h-3.5" /> llama-server RAM
            </div>
            <div className="text-lg font-bold text-white mt-1">
              {status.mac?.online && status.mac?.llama_ram_mb
                ? `${status.mac.llama_ram_mb} MB`
                : status.relayed_from_mac
                  ? 'Mac GPU (Relay)'
                  : `${status.process_ram_mb} MB`}
            </div>
            <div className="text-[11px] text-slate-400 mt-1">
              {status.mac?.online
                ? `Mac GPU · Embed ${status.mac.embed_ram_mb || 0} MB`
                : 'Concurrency guard: 1 local inference at a time'}
            </div>
          </div>

          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400 flex items-center gap-1">
              <HardDrive className="w-3.5 h-3.5" /> Azure Cloud VM Memory
            </div>
            <div className="text-lg font-bold text-white mt-1">
              {status.system_ram_available_gb} GB free / {status.system_ram_total_gb} GB
            </div>
            <div className="text-[11px] text-slate-400 mt-1">{status.system_ram_used_pct}% used</div>
          </div>

          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400 flex items-center gap-1">
              <HardDrive className="w-3.5 h-3.5" /> MacBook ({status.mac?.chip || 'Relay'})
            </div>
            <div className={`text-lg font-bold mt-1 ${status.mac?.online ? 'text-white' : 'text-amber-400'}`}>
              {status.mac?.online ? `${status.mac.ram_available_gb} GB free / ${status.mac.ram_total_gb} GB` : 'OFFLINE'}
            </div>
            <div className="text-[11px] text-slate-400 mt-1 truncate" title={status.mac?.disk_summary || ''}>
              {status.mac?.online
                ? `${status.mac.ram_used_pct}% used · ${status.mac.disk_summary}${status.mac.battery_short ? ` · ${status.mac.battery_short}` : ''}`
                : 'Start browser bridge / tunnel on Mac'}
            </div>
          </div>
        </div>
      )}

      {/* Server Launch Controls */}
      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
        <h2 className="text-base font-semibold text-white">Server Launch Controls</h2>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <div className="md:col-span-2">
            <label className="text-xs text-slate-400">GGUF Model</label>
            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-white"
            >
              {models.map((m) => (
                <option key={m.path} value={m.path}>
                  {m.name} {m.size_gb > 0 ? `(${m.size_gb} GB)` : ''} {m.is_embedding ? '[Embed]' : ''}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs text-slate-400">Context Size (-c)</label>
            <input
              type="number"
              value={ctxSize}
              onChange={(e) => setCtxSize(parseInt(e.target.value || '4096', 10))}
              className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">GPU Layers (-ngl)</label>
            <input
              type="number"
              value={gpuLayers}
              onChange={(e) => setGpuLayers(parseInt(e.target.value || '99', 10))}
              className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-white"
            />
          </div>
        </div>

        <div className="flex gap-3">
          <button
            onClick={handleStart}
            disabled={busy || models.length === 0}
            className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-xs font-semibold text-white flex items-center gap-1.5"
          >
            <Play className="w-3.5 h-3.5" /> {busy ? 'Starting...' : 'Start llama-server'}
          </button>
          <button
            onClick={handleStop}
            disabled={busy || !status?.running}
            className="px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-500 disabled:opacity-40 text-xs font-semibold text-white flex items-center gap-1.5"
          >
            <Square className="w-3.5 h-3.5" /> Stop Server
          </button>
        </div>
      </div>

      {/* Add Local LLM via Hugging Face */}
      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
        <div>
          <h2 className="text-base font-semibold text-white">Add Local LLM from Hugging Face</h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Enter a Hugging Face repo ID (e.g. <code className="text-slate-300">Qwen/Qwen2.5-3B-Instruct-GGUF</code>), repo URL, or direct <code className="text-slate-300">.gguf</code> URL. Downloads into <code className="text-slate-300">~/.autobots/models/</code>.
          </p>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {HF_SUGGESTIONS.map((s) => (
            <button
              key={s}
              onClick={() => handleInspectHf(s)}
              className="text-[11px] px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-indigo-300 font-mono"
            >
              {s}
            </button>
          ))}
        </div>

        <div className="flex gap-2">
          <input
            value={hfQuery}
            onChange={(e) => setHfQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleInspectHf()}
            placeholder="owner/repo or https://huggingface.co/owner/repo"
            className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs font-mono text-white"
          />
          <button
            onClick={() => handleInspectHf()}
            disabled={hfLoading || !hfQuery.trim()}
            className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-xs font-semibold text-white flex items-center gap-1.5"
          >
            <Search className="w-3.5 h-3.5" /> {hfLoading ? 'Scanning...' : 'Inspect Repo'}
          </button>
        </div>

        {activeDownloads.length > 0 && (
          <div className="space-y-2">
            {activeDownloads.map((dl) => (
              <div key={dl.id} className="rounded-lg bg-slate-950 border border-indigo-500/40 p-3 space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-mono text-white">{dl.filename}</span>
                  <div className="flex items-center gap-2">
                    <span className="text-indigo-300 font-mono">{dl.percent}%</span>
                    <button
                      onClick={() => api.cancelDownload(dl.id)}
                      className="text-rose-400 hover:text-rose-300 flex items-center gap-1"
                    >
                      <XCircle className="w-3.5 h-3.5" /> Cancel
                    </button>
                  </div>
                </div>
                <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                  <div className="h-full bg-indigo-500 transition-all" style={{ width: `${dl.percent}%` }} />
                </div>
              </div>
            ))}
          </div>
        )}

        {hfFiles.length > 0 && (
          <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
            <div className="text-xs font-semibold text-slate-300">
              GGUF Files in <span className="font-mono text-indigo-300">{hfRepoId}</span> ({hfFiles.length})
            </div>
            {hfFiles.map((f) => {
              const dl = Object.values(mergedDownloads).find((d) => d.filename === f.filename);
              const isBusy = dl && (dl.status === 'downloading' || dl.status === 'starting');
              return (
                <div
                  key={f.url}
                  className="rounded-lg bg-slate-950 border border-slate-800 p-3 flex flex-wrap items-center justify-between gap-3 text-xs"
                >
                  <div>
                    <div className="font-mono font-semibold text-white">{f.filename}</div>
                    <div className="text-[11px] text-slate-400 mt-0.5">
                      {f.size_gb} GB ·{' '}
                      <span
                        className={
                          f.ram_hint.includes('8 GB M2')
                            ? 'text-emerald-300'
                            : f.ram_hint.includes('Tight')
                              ? 'text-amber-300'
                              : 'text-rose-300'
                        }
                      >
                        {f.ram_hint}
                      </span>
                    </div>
                  </div>
                  {f.installed ? (
                    <span className="text-emerald-400 font-semibold flex items-center gap-1">
                      <CheckCircle2 className="w-3.5 h-3.5" /> Installed
                    </span>
                  ) : isBusy ? (
                    <span className="text-indigo-300 font-mono">{dl.percent}%</span>
                  ) : (
                    <button
                      onClick={() => handleDownloadHf(f)}
                      className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold flex items-center gap-1"
                    >
                      <Download className="w-3.5 h-3.5" /> Download
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Detected GGUFs with Delete */}
      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
        <h2 className="text-base font-semibold text-white">Detected Local GGUF Models ({models.length})</h2>
        {models.length === 0 ? (
          <p className="text-xs text-slate-400">No local GGUF models detected yet. Download one from Hugging Face above.</p>
        ) : (
          <div className="space-y-2">
            {models.map((m) => (
              <div
                key={m.path}
                className="rounded-lg bg-slate-950 border border-slate-800 p-3 flex justify-between items-center gap-3 text-xs"
              >
                <div className="min-w-0">
                  <div className="font-semibold text-white">
                    {m.name}{' '}
                    {m.is_embedding && (
                      <span className="ml-1.5 text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                        Embedding
                      </span>
                    )}
                  </div>
                  <div className="font-mono text-[11px] text-slate-400 truncate">{m.path}</div>
                </div>
                <div className="flex items-center gap-3 shrink-0">
                  <span className="text-slate-300 font-mono">{m.size_gb} GB</span>
                  <button
                    onClick={() => handleDeleteModel(m)}
                    title={`Delete ${m.name}`}
                    className="px-2.5 py-1.5 rounded-lg bg-rose-950/70 hover:bg-rose-900 text-rose-200 border border-rose-500/30 flex items-center gap-1"
                  >
                    <Trash2 className="w-3.5 h-3.5" /> Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
