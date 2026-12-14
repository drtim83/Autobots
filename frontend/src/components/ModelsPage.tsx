import { useEffect, useState } from 'react';
import { Play, Square, Cpu, HardDrive, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { LlamaStatus, LocalModel } from '../types';

export function ModelsPage({ onRefreshGlobal }: { onRefreshGlobal: () => void }) {
  const [status, setStatus] = useState<LlamaStatus | null>(null);
  const [models, setModels] = useState<LocalModel[]>([]);
  const [selectedModel, setSelectedModel] = useState('');
  const [ctxSize, setCtxSize] = useState(4096);
  const [gpuLayers, setGpuLayers] = useState(99);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = async () => {
    const [st, mods] = await Promise.all([api.llamaStatus(), api.llamaModels()]);
    setStatus(st);
    setModels(mods.models);
    setCtxSize(st.ctx_size || 4096);
    setGpuLayers(st.gpu_layers ?? 99);
    if (!selectedModel) {
      const chat = mods.models.find((m) => !m.is_embedding);
      if (st.model_path) setSelectedModel(st.model_path);
      else if (chat) setSelectedModel(chat.path);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleStart = async () => {
    setBusy(true);
    setError('');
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

  return (
    <div className="space-y-6 max-w-5xl">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Local LLM Manager (llama.cpp)</h1>
          <p className="text-sm text-slate-400 mt-1">
            Start or stop <code className="text-slate-300">llama-server</code> with Metal GPU acceleration and monitor Apple Silicon RAM.
          </p>
        </div>
        <button
          onClick={load}
          className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1.5"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {status && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400">llama-server Status</div>
            <div className={`text-lg font-bold mt-1 ${status.healthy ? 'text-emerald-400' : 'text-amber-400'}`}>
              {status.healthy ? 'ONLINE' : 'STOPPED'}
            </div>
            <div className="text-[11px] font-mono text-slate-400 mt-1">
              {status.host}:{status.port} {status.pid ? `· PID ${status.pid}` : ''}
            </div>
          </div>

          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400 flex items-center gap-1">
              <Cpu className="w-3.5 h-3.5" /> llama-server RAM
            </div>
            <div className="text-lg font-bold text-white mt-1">{status.process_ram_mb} MB</div>
            <div className="text-[11px] text-slate-400 mt-1">Concurrency guard: 1 local inference at a time</div>
          </div>

          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-4">
            <div className="text-xs text-slate-400 flex items-center gap-1">
              <HardDrive className="w-3.5 h-3.5" /> System Unified Memory
            </div>
            <div className="text-lg font-bold text-white mt-1">
              {status.system_ram_available_gb} GB free / {status.system_ram_total_gb} GB
            </div>
            <div className="text-[11px] text-slate-400 mt-1">{status.system_ram_used_pct}% used</div>
          </div>
        </div>
      )}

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
                  {m.name} ({m.size_gb} GB) {m.is_embedding ? '[Embed]' : ''}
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

        {error && <p className="text-xs text-rose-400">{error}</p>}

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

      {/* Detected GGUFs */}
      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
        <h2 className="text-base font-semibold text-white">Detected Local GGUF Models ({models.length})</h2>
        <div className="space-y-2">
          {models.map((m) => (
            <div key={m.path} className="rounded-lg bg-slate-950 border border-slate-800 p-3 flex justify-between items-center text-xs">
              <div>
                <div className="font-semibold text-white">{m.name}</div>
                <div className="font-mono text-[11px] text-slate-400">{m.path}</div>
              </div>
              <span className="text-slate-300 font-mono">{m.size_gb} GB</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
