import { useEffect, useState } from 'react';
import { Rocket, Square, RefreshCw, MessageSquare } from 'lucide-react';
import { api } from '../api';
import type { Bot, SwarmRun } from '../types';

export function SwarmPage({ wsTick }: { wsTick: number }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [runs, setRuns] = useState<SwarmRun[]>([]);
  const [activeRun, setActiveRun] = useState<SwarmRun | null>(null);

  const [goal, setGoal] = useState('');
  const [coordId, setCoordId] = useState('optimus');
  const [workerIds, setWorkerIds] = useState<string[]>(['wheeljack', 'perceptor', 'bumblebee']);
  const [launching, setLaunching] = useState(false);
  const [error, setError] = useState('');

  const loadRuns = async (pickId?: string) => {
    try {
      const [bRes, sRes] = await Promise.all([api.listBots(), api.listSwarms()]);
      setBots(bRes.bots);
      setRuns(sRes.runs);
      const target = pickId || activeRun?.id || sRes.runs[0]?.id;
      if (target) {
        const full = await api.getSwarm(target);
        setActiveRun(full);
      }
    } catch (err) {
      setError(`Failed to load swarms: ${err}`);
    }
  };

  useEffect(() => {
    loadRuns();
  }, [wsTick]);

  const handleLaunch = async () => {
    if (!goal.trim()) return;
    setLaunching(true);
    setError('');
    try {
      const run = await api.startSwarm({
        goal: goal.trim(),
        coordinator_bot_id: coordId,
        worker_bot_ids: workerIds.filter((id) => id !== coordId),
      });
      setGoal('');
      await loadRuns(run.id);
    } catch (err) {
      setError(`Failed to launch swarm: ${err}`);
    } finally {
      setLaunching(false);
    }
  };

  const toggleWorker = (id: string) =>
    setWorkerIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  return (
    <div className="space-y-6 max-w-7xl">
      <div>
        <h1 className="text-2xl font-bold text-white">Swarm Command Center (/swarm)</h1>
        <p className="text-sm text-slate-400 mt-1">
          Coordinate multi-agent missions across local llama.cpp &amp; Gemini workers with a shared SQLite board.
        </p>
      </div>

      {/* Launch Box */}
      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
        <textarea
          rows={3}
          value={goal}
          onChange={(e) => setGoal(e.target.value)}
          placeholder="Describe a mission for /swarm (e.g., Audit local repo security, research best practices, and draft a concise action plan)..."
          className="w-full rounded-lg bg-slate-950 border border-slate-700 p-3 text-sm text-white"
        />
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <span className="text-slate-400">Coordinator:</span>
            <select
              value={coordId}
              onChange={(e) => setCoordId(e.target.value)}
              className="rounded-lg bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-white"
            >
              {bots.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.avatar} @{b.id}
                </option>
              ))}
            </select>
            <span className="text-slate-400 ml-2">Workers:</span>
            {bots
              .filter((b) => b.id !== coordId)
              .map((b) => (
                <button
                  key={b.id}
                  onClick={() => toggleWorker(b.id)}
                  className={`px-2.5 py-1 rounded-md border ${
                    workerIds.includes(b.id)
                      ? 'bg-indigo-600/30 border-indigo-400 text-indigo-200'
                      : 'bg-slate-950 border-slate-800 text-slate-400'
                  }`}
                >
                  {b.avatar} @{b.id}
                </button>
              ))}
          </div>

          <button
            onClick={handleLaunch}
            disabled={launching || !goal.trim()}
            className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-sm font-semibold text-white flex items-center gap-2"
          >
            <Rocket className="w-4 h-4" />
            {launching ? 'Launching...' : 'Launch /swarm'}
          </button>
        </div>
        {error && <p className="text-xs text-rose-400">{error}</p>}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Run History */}
        <div className="lg:col-span-4 space-y-2">
          <div className="flex items-center justify-between text-xs text-slate-400 px-1">
            <span>Swarm Runs</span>
            <button onClick={() => loadRuns()} className="hover:text-white">
              <RefreshCw className="w-3.5 h-3.5" />
            </button>
          </div>
          {runs.map((r) => (
            <button
              key={r.id}
              onClick={() => loadRuns(r.id)}
              className={`w-full text-left p-3.5 rounded-xl border ${
                activeRun?.id === r.id
                  ? 'bg-indigo-950/40 border-indigo-500/60'
                  : 'bg-slate-900/70 border-slate-800 hover:border-slate-700'
              }`}
            >
              <div className="flex items-center justify-between text-xs">
                <span className="font-mono text-slate-400">{r.id}</span>
                <span
                  className={`px-2 py-0.5 rounded font-semibold ${
                    r.status === 'completed'
                      ? 'bg-emerald-500/20 text-emerald-300'
                      : r.status === 'running'
                        ? 'bg-amber-500/20 text-amber-300'
                        : 'bg-slate-800 text-slate-300'
                  }`}
                >
                  {r.status}
                </span>
              </div>
              <div className="text-sm text-white font-medium mt-1 line-clamp-2">{r.goal}</div>
            </button>
          ))}
        </div>

        {/* Active Board */}
        <div className="lg:col-span-8 space-y-4">
          {activeRun ? (
            <>
              <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="text-xs font-mono text-slate-400">{activeRun.id}</div>
                    <h2 className="text-lg font-bold text-white mt-0.5">{activeRun.goal}</h2>
                  </div>
                  {activeRun.status === 'running' && (
                    <button
                      onClick={() => api.stopSwarm(activeRun.id).then(() => loadRuns(activeRun.id))}
                      className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-semibold text-white flex items-center gap-1"
                    >
                      <Square className="w-3.5 h-3.5" /> Stop
                    </button>
                  )}
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {(activeRun.tasks || []).map((t) => (
                    <div key={t.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-semibold text-indigo-300">@{t.worker_bot_id}</span>
                        <span className="text-slate-400">{t.status}</span>
                      </div>
                      <div className="text-xs text-white font-medium mt-1">{t.role}</div>
                      <p className="text-[11px] text-slate-400 mt-1 line-clamp-3">{t.instruction}</p>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
                <div className="flex items-center gap-2 text-sm font-semibold text-white">
                  <MessageSquare className="w-4 h-4 text-indigo-400" /> Shared Swarm Board
                </div>
                <div className="space-y-3 max-h-[420px] overflow-y-auto pr-1">
                  {(activeRun.messages || []).map((m) => (
                    <div key={m.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3">
                      <div className="flex justify-between text-[11px] text-slate-400 mb-1">
                        <span className="font-mono text-indigo-300">@{m.sender} · {m.kind}</span>
                        <span>{new Date(m.created_at).toLocaleTimeString()}</span>
                      </div>
                      <pre className="whitespace-pre-wrap font-sans text-xs text-slate-200 leading-relaxed">
                        {m.content}
                      </pre>
                    </div>
                  ))}
                </div>
              </div>
            </>
          ) : (
            <div className="rounded-xl bg-slate-900/50 border border-slate-800 p-12 text-center text-slate-400 text-sm">
              Launch a /swarm mission to see live coordinator and worker collaboration here.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
