import { useEffect, useState } from 'react';
import { Database, Clock, Plus, Trash2, Play, Search } from 'lucide-react';
import { api } from '../api';
import type { Bot, CronJob, MemoryItem } from '../types';

export function MemoryCronPage() {
  const [bots, setBots] = useState<Bot[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [jobs, setJobs] = useState<CronJob[]>([]);

  const [memQuery, setMemQuery] = useState('');
  const [memBot, setMemBot] = useState('shared');
  const [memContent, setMemContent] = useState('');
  const [memTags, setMemTags] = useState('');

  const [cronBot, setCronBot] = useState('bumblebee');
  const [cronName, setCronName] = useState('');
  const [cronExpr, setCronExpr] = useState('0 9 * * *');
  const [cronPrompt, setCronPrompt] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const load = async () => {
    try {
      const [bRes, mRes, cRes] = await Promise.all([
        api.listBots(),
        api.listMemories(undefined, memQuery),
        api.listCron(),
      ]);
      setBots(bRes.bots);
      setMemories(mRes.memories);
      setJobs(cRes.jobs);
    } catch (err) {
      setError(`Failed to load: ${err}`);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleAddMemory = async () => {
    if (!memContent.trim()) return;
    setError('');
    try {
      await api.addMemory({ bot_id: memBot, content: memContent.trim(), tags: memTags, importance: 7 });
      setMemContent('');
      setMemTags('');
      setNotice('Memory saved.');
      await load();
    } catch (err) {
      setError(`Failed to save memory: ${err}`);
    }
  };

  const handleAddCron = async () => {
    if (!cronName.trim() || !cronPrompt.trim()) return;
    setError('');
    try {
      await api.createCron({ bot_id: cronBot, name: cronName, cron_expr: cronExpr, prompt: cronPrompt });
      setCronName('');
      setCronPrompt('');
      setNotice('Cron job scheduled.');
      await load();
    } catch (err) {
      setError(`Cron error: ${err}`);
    }
  };

  const handleRunCron = async (id: string) => {
    setError('');
    setNotice('Running cron job...');
    try {
      await api.runCron(id);
      setNotice('Cron job completed.');
      await load();
    } catch (err) {
      setNotice('');
      setError(`Cron run failed: ${err}`);
    }
  };

  return (
    <div className="space-y-6 max-w-6xl">
      <div>
        <h1 className="text-2xl font-bold text-white">Persistent Memory (FTS5) &amp; Cron Scheduler</h1>
        <p className="text-sm text-slate-400 mt-1">
          Hermes-inspired SQLite FTS5 memory recall and automated scheduled bot tasks.
        </p>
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

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Memory */}
        <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
          <div className="flex items-center gap-2 font-semibold text-white">
            <Database className="w-4 h-4 text-indigo-400" /> Persistent Memories ({memories.length})
          </div>
          <div className="flex gap-2">
            <input
              value={memQuery}
              onChange={(e) => setMemQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && load()}
              placeholder="Search FTS5 memories..."
              className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs text-white"
            />
            <button
              onClick={load}
              className="px-3 py-1.5 rounded-lg bg-slate-800 text-xs text-slate-200 flex items-center gap-1"
            >
              <Search className="w-3.5 h-3.5" /> Search
            </button>
          </div>

          <div className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-2">
            <div className="flex gap-2">
              <select
                value={memBot}
                onChange={(e) => setMemBot(e.target.value)}
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1 text-xs text-white"
              >
                <option value="shared">shared (all bots)</option>
                {bots.map((b) => (
                  <option key={b.id} value={b.id}>@{b.id}</option>
                ))}
              </select>
              <input
                value={memTags}
                onChange={(e) => setMemTags(e.target.value)}
                placeholder="tags (comma-separated)"
                className="flex-1 rounded bg-slate-900 border border-slate-700 px-2 py-1 text-xs text-white"
              />
            </div>
            <div className="flex gap-2">
              <input
                value={memContent}
                onChange={(e) => setMemContent(e.target.value)}
                placeholder="Add a durable memory..."
                className="flex-1 rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white"
              />
              <button
                onClick={handleAddMemory}
                className="px-3 py-1.5 rounded bg-indigo-600 text-xs font-semibold text-white flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" /> Add
              </button>
            </div>
          </div>

          <div className="space-y-2 max-h-80 overflow-y-auto">
            {memories.map((m) => (
              <div key={m.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3 flex justify-between gap-3">
                <div className="text-xs">
                  <div className="text-[11px] font-mono text-indigo-300">
                    @{m.bot_id} {m.tags ? `· ${m.tags}` : ''}
                  </div>
                  <div className="text-slate-200 mt-1">{m.content}</div>
                </div>
                <button
                  onClick={() => api.deleteMemory(m.id).then(load)}
                  className="text-rose-400 hover:text-rose-300 shrink-0"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        </div>

        {/* Cron */}
        <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
          <div className="flex items-center gap-2 font-semibold text-white">
            <Clock className="w-4 h-4 text-emerald-400" /> Scheduled Cron Jobs ({jobs.length})
          </div>

          <div className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-2">
            <div className="grid grid-cols-3 gap-2">
              <select
                value={cronBot}
                onChange={(e) => setCronBot(e.target.value)}
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs text-white"
              >
                {bots.map((b) => (
                  <option key={b.id} value={b.id}>@{b.id}</option>
                ))}
              </select>
              <input
                value={cronName}
                onChange={(e) => setCronName(e.target.value)}
                placeholder="Job name"
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs text-white"
              />
              <input
                value={cronExpr}
                onChange={(e) => setCronExpr(e.target.value)}
                placeholder="0 9 * * *"
                className="rounded bg-slate-900 border border-slate-700 px-2 py-1.5 text-xs font-mono text-white"
              />
            </div>
            <div className="flex gap-2">
              <input
                value={cronPrompt}
                onChange={(e) => setCronPrompt(e.target.value)}
                placeholder="Instruction prompt when triggered..."
                className="flex-1 rounded bg-slate-900 border border-slate-700 px-2.5 py-1.5 text-xs text-white"
              />
              <button
                onClick={handleAddCron}
                className="px-3 py-1.5 rounded bg-emerald-600 text-xs font-semibold text-white flex items-center gap-1"
              >
                <Plus className="w-3.5 h-3.5" /> Schedule
              </button>
            </div>
          </div>

          <div className="space-y-2 max-h-80 overflow-y-auto">
            {jobs.map((j) => (
              <div key={j.id} className="rounded-lg bg-slate-950 border border-slate-800 p-3 space-y-1.5">
                <div className="flex justify-between items-center text-xs">
                  <span className="font-semibold text-white">
                    {j.name} <span className="font-mono text-indigo-300">(@{j.bot_id})</span>
                  </span>
                  <span className="font-mono text-slate-400">{j.cron_expr}</span>
                </div>
                <p className="text-xs text-slate-400">{j.prompt}</p>
                <div className="flex items-center gap-2 pt-1">
                  <button
                    onClick={() => handleRunCron(j.id)}
                    className="text-xs px-2 py-1 rounded bg-indigo-600/30 text-indigo-200 flex items-center gap-1"
                  >
                    <Play className="w-3 h-3" /> Run Now
                  </button>
                  <button
                    onClick={() => api.toggleCron(j.id, !j.enabled).then(load)}
                    className="text-xs px-2 py-1 rounded bg-slate-800 text-slate-300"
                  >
                    {j.enabled ? 'Pause' : 'Resume'}
                  </button>
                  <button
                    onClick={() => api.deleteCron(j.id).then(load)}
                    className="text-xs text-rose-400 ml-auto"
                  >
                    Delete
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
