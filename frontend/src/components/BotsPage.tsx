import { useEffect, useState } from 'react';
import { Plus, Save, Copy, Trash2, Bot as BotIcon, FileText } from 'lucide-react';
import { api } from '../api';
import type { Bot, SkillItem, ToolItem } from '../types';

const MD_TABS = ['SOUL.md', 'IDENTITY.md', 'USER.md', 'HEARTBEAT.md', 'TOOLS.md'];

const TEMPLATES = [
  { label: 'Blank Assistant', role: 'General Purpose Assistant', avatar: '🤖', policy: 'auto', tools: ['memory_recall', 'memory_store', 'web_search'] },
  { label: 'Local Privacy Bot ($0)', role: 'Offline Local Assistant', avatar: '⚡', policy: 'local', tools: ['memory_recall', 'memory_store', 'file_read'] },
  { label: 'Coding Specialist', role: 'Software Architect & Debugger', avatar: '🔧', policy: 'gemini', tools: ['file_read', 'file_write', 'file_edit', 'file_search', 'shell_exec'] },
  { label: 'Research Analyst', role: 'Deep Web & Document Analyst', avatar: '🔬', policy: 'gemini', tools: ['web_search', 'web_fetch', 'memory_recall', 'memory_store'] },
];

export function BotsPage({ onChanged }: { onChanged: () => void }) {
  const [bots, setBots] = useState<Bot[]>([]);
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [activeMd, setActiveMd] = useState<string>('SOUL.md');
  const [mdDraft, setMdDraft] = useState<string>('');
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');

  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState('General AI Assistant');
  const [newAvatar, setNewAvatar] = useState('🤖');
  const [newPolicy, setNewPolicy] = useState<'auto' | 'local' | 'gemini' | 'fallback'>('auto');
  const [newTools, setNewTools] = useState<string[]>(['memory_recall', 'memory_store']);

  const load = async () => {
    const [bRes, lRes] = await Promise.all([api.listBots(), api.library()]);
    setBots(bRes.bots);
    setTools(lRes.tools);
    setSkills(lRes.skills);
    if (!selectedId && bRes.bots.length) {
      setSelectedId(bRes.bots[0].id);
      setMdDraft(bRes.bots[0].files['SOUL.md'] || '');
    } else if (selectedId) {
      const cur = bRes.bots.find((b) => b.id === selectedId);
      if (cur) setMdDraft(cur.files[activeMd] || '');
    }
  };

  useEffect(() => {
    load();
  }, []);

  const selected = bots.find((b) => b.id === selectedId) || null;

  const selectBot = (b: Bot) => {
    setSelectedId(b.id);
    setMdDraft(b.files[activeMd] || '');
    setNotice('');
  };

  const switchTab = (tab: string) => {
    setActiveMd(tab);
    if (selected) setMdDraft(selected.files[tab] || '');
  };

  const saveMeta = async (patch: Record<string, unknown>) => {
    if (!selected) return;
    setSaving(true);
    try {
      await api.updateBot(selected.id, patch);
      await load();
      onChanged();
      setNotice('Saved bot configuration.');
    } catch (err) {
      setNotice(`Error saving: ${err}`);
    } finally {
      setSaving(false);
    }
  };

  const saveMarkdown = async () => {
    if (!selected) return;
    setSaving(true);
    try {
      await api.updateBotFile(selected.id, activeMd, mdDraft);
      await load();
      setNotice(`Saved ${activeMd}.`);
    } catch (err) {
      setNotice(`Error saving ${activeMd}: ${err}`);
    } finally {
      setSaving(false);
    }
  };

  const handleCreate = async () => {
    if (!newName.trim()) return;
    try {
      const created = await api.createBot({
        name: newName.trim(),
        role: newRole.trim(),
        avatar: newAvatar,
        model_policy: newPolicy,
        enabled_tools: newTools,
      });
      setShowCreate(false);
      setNewName('');
      await load();
      onChanged();
      setSelectedId(created.id);
      setMdDraft(created.files[activeMd] || '');
    } catch (err) {
      setNotice(`Create failed: ${err}`);
    }
  };

  const handleDuplicate = async () => {
    if (!selected) return;
    const name = window.prompt('Name for duplicated bot:', `${selected.name} Copy`);
    if (!name) return;
    try {
      const dup = await api.duplicateBot(selected.id, name);
      await load();
      onChanged();
      setSelectedId(dup.id);
    } catch (err) {
      setNotice(`Duplicate failed: ${err}`);
    }
  };

  const handleDelete = async () => {
    if (!selected) return;
    if (!window.confirm(`Delete bot @${selected.id} and its workspace?`)) return;
    try {
      await api.deleteBot(selected.id);
      setSelectedId('');
      await load();
      onChanged();
    } catch (err) {
      setNotice(`Delete failed: ${err}`);
    }
  };

  const toggleArr = (arr: string[], item: string) =>
    arr.includes(item) ? arr.filter((x) => x !== item) : [...arr, item];

  return (
    <div className="space-y-6 max-w-7xl">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Bot Fleet Manager</h1>
          <p className="text-sm text-slate-400 mt-1">
            Create, edit, duplicate, or delete specialist Autobots with OpenClaw-style Markdown workspaces.
          </p>
        </div>
        <button
          onClick={() => setShowCreate(true)}
          className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-sm font-semibold text-white flex items-center gap-2"
        >
          <Plus className="w-4 h-4" /> Create Bot
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Roster */}
        <div className="lg:col-span-4 space-y-2.5">
          {bots.map((b) => (
            <button
              key={b.id}
              onClick={() => selectBot(b)}
              className={`w-full text-left p-4 rounded-xl border transition ${
                b.id === selectedId
                  ? 'bg-indigo-950/50 border-indigo-500/60'
                  : 'bg-slate-900/70 border-slate-800 hover:border-slate-700'
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <span className="text-2xl">{b.avatar}</span>
                  <div>
                    <div className="font-semibold text-white text-sm">
                      {b.name} <span className="text-xs text-slate-400 font-mono">@{b.id}</span>
                    </div>
                    <div className="text-xs text-slate-400">{b.role}</div>
                  </div>
                </div>
                <span className="text-[11px] px-2 py-0.5 rounded bg-slate-800 text-indigo-300 font-mono">
                  {b.model_policy}
                </span>
              </div>
            </button>
          ))}
        </div>

        {/* Editor */}
        {selected ? (
          <div className="lg:col-span-8 space-y-5">
            <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className="text-3xl">{selected.avatar}</span>
                  <div>
                    <h2 className="text-lg font-bold text-white">{selected.name}</h2>
                    <p className="text-xs font-mono text-slate-400">{selected.path}</p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={handleDuplicate}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 flex items-center gap-1"
                  >
                    <Copy className="w-3.5 h-3.5" /> Duplicate
                  </button>
                  <button
                    onClick={handleDelete}
                    className="px-3 py-1.5 rounded-lg bg-rose-950/70 hover:bg-rose-900 text-xs text-rose-200 border border-rose-500/30 flex items-center gap-1"
                  >
                    <Trash2 className="w-3.5 h-3.5" /> Delete
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="text-xs text-slate-400">Role</label>
                  <input
                    value={selected.role}
                    onChange={(e) =>
                      setBots((prev) =>
                        prev.map((x) => (x.id === selected.id ? { ...x, role: e.target.value } : x)),
                      )
                    }
                    className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-400">Model Routing Policy</label>
                  <select
                    value={selected.model_policy}
                    onChange={(e) => saveMeta({ model_policy: e.target.value })}
                    className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-sm text-white"
                  >
                    <option value="auto">Auto (Hybrid Local + Gemini)</option>
                    <option value="local">Local llama.cpp Only ($0)</option>
                    <option value="gemini">Google Gemini API</option>
                    <option value="fallback">Local First, Gemini Fallback</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs text-slate-400">Gemini Tier / Heartbeat (min)</label>
                  <div className="mt-1 flex gap-2">
                    <select
                      value={selected.gemini_tier}
                      onChange={(e) => saveMeta({ gemini_tier: e.target.value })}
                      className="w-1/2 rounded-lg bg-slate-950 border border-slate-700 px-2 py-1.5 text-sm text-white"
                    >
                      <option value="flash">Flash</option>
                      <option value="pro">Pro</option>
                    </select>
                    <input
                      type="number"
                      min={0}
                      value={selected.heartbeat_minutes}
                      onChange={(e) =>
                        setBots((prev) =>
                          prev.map((x) =>
                            x.id === selected.id
                              ? { ...x, heartbeat_minutes: parseInt(e.target.value || '0', 10) }
                              : x,
                          ),
                        )
                      }
                      title="Heartbeat interval in minutes (0 = off)"
                      className="w-1/2 rounded-lg bg-slate-950 border border-slate-700 px-2 py-1.5 text-sm text-white"
                    />
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between">
                <span className="text-xs text-emerald-400">{notice}</span>
                <button
                  onClick={() =>
                    saveMeta({
                      role: selected.role,
                      heartbeat_minutes: selected.heartbeat_minutes,
                    })
                  }
                  disabled={saving}
                  className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white flex items-center gap-1"
                >
                  <Save className="w-3.5 h-3.5" /> Save Settings
                </button>
              </div>

              {/* Tools & Skills Checkboxes */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-slate-800">
                <div>
                  <div className="text-xs font-semibold text-slate-300 mb-2">Enabled Tools</div>
                  <div className="flex flex-wrap gap-1.5">
                    {tools.map((t) => {
                      const on = selected.enabled_tools.includes(t.name);
                      return (
                        <button
                          key={t.name}
                          onClick={() =>
                            saveMeta({ enabled_tools: toggleArr(selected.enabled_tools, t.name) })
                          }
                          className={`text-xs px-2.5 py-1 rounded-md border transition ${
                            on
                              ? 'bg-indigo-600/30 border-indigo-400 text-indigo-200'
                              : 'bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700'
                          }`}
                        >
                          {t.name}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <div className="text-xs font-semibold text-slate-300 mb-2">Enabled Skills</div>
                  <div className="flex flex-wrap gap-1.5">
                    {skills.map((s) => {
                      const on = selected.enabled_skills.includes(s.slug);
                      return (
                        <button
                          key={s.slug}
                          onClick={() =>
                            saveMeta({ enabled_skills: toggleArr(selected.enabled_skills, s.slug) })
                          }
                          className={`text-xs px-2.5 py-1 rounded-md border transition ${
                            on
                              ? 'bg-emerald-600/30 border-emerald-400 text-emerald-200'
                              : 'bg-slate-950 border-slate-800 text-slate-400 hover:border-slate-700'
                          }`}
                        >
                          {s.name}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>

            {/* Markdown Workspace Editor */}
            <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap gap-1.5">
                  {MD_TABS.map((tab) => (
                    <button
                      key={tab}
                      onClick={() => switchTab(tab)}
                      className={`px-3 py-1.5 rounded-lg text-xs font-mono flex items-center gap-1.5 ${
                        activeMd === tab
                          ? 'bg-indigo-600 text-white'
                          : 'bg-slate-950 text-slate-400 hover:text-white'
                      }`}
                    >
                      <FileText className="w-3.5 h-3.5" /> {tab}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-2">
                  {mdDraft !== (selected.files[activeMd] || '') && (
                    <span className="text-[11px] px-2 py-0.5 rounded bg-amber-500/20 text-amber-300">
                      Unsaved changes
                    </span>
                  )}
                  <button
                    onClick={saveMarkdown}
                    disabled={saving}
                    className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white flex items-center gap-1"
                  >
                    <Save className="w-3.5 h-3.5" /> Save {activeMd}
                  </button>
                </div>
              </div>
              <textarea
                rows={12}
                value={mdDraft}
                onChange={(e) => setMdDraft(e.target.value)}
                className="w-full rounded-lg bg-slate-950 border border-slate-800 p-3 font-mono text-xs text-slate-200 leading-relaxed"
              />
            </div>
          </div>
        ) : (
          <div className="lg:col-span-8 rounded-xl bg-slate-900/50 border border-slate-800 p-12 text-center text-slate-400">
            <BotIcon className="w-10 h-10 mx-auto mb-3 opacity-50" />
            Select or create an Autobot to edit its workspace.
          </div>
        )}
      </div>

      {/* Create Bot Modal */}
      {showCreate && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center p-4 z-50">
          <div className="bg-slate-900 border border-slate-700 rounded-2xl max-w-lg w-full p-6 space-y-4">
            <h3 className="text-lg font-bold text-white">Create New Autobot</h3>
            <div className="flex flex-wrap gap-2">
              {TEMPLATES.map((tpl) => (
                <button
                  key={tpl.label}
                  onClick={() => {
                    setNewRole(tpl.role);
                    setNewAvatar(tpl.avatar);
                    setNewPolicy(tpl.policy as 'auto');
                    setNewTools(tpl.tools);
                  }}
                  className="text-xs px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200"
                >
                  {tpl.avatar} {tpl.label}
                </button>
              ))}
            </div>
            <div className="grid grid-cols-4 gap-3">
              <div className="col-span-1">
                <label className="text-xs text-slate-400">Avatar</label>
                <input
                  value={newAvatar}
                  onChange={(e) => setNewAvatar(e.target.value)}
                  className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-center text-lg"
                />
              </div>
              <div className="col-span-3">
                <label className="text-xs text-slate-400">Bot Name</label>
                <input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="e.g. Ratchet"
                  className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
                />
              </div>
            </div>
            <div>
              <label className="text-xs text-slate-400">Role</label>
              <input
                value={newRole}
                onChange={(e) => setNewRole(e.target.value)}
                className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <div>
              <label className="text-xs text-slate-400">LLM Routing Policy</label>
              <select
                value={newPolicy}
                onChange={(e) => setNewPolicy(e.target.value as 'auto')}
                className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
              >
                <option value="auto">Auto (Hybrid Local + Gemini)</option>
                <option value="local">Local llama.cpp Only</option>
                <option value="gemini">Google Gemini API</option>
                <option value="fallback">Local First, Gemini Fallback</option>
              </select>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setShowCreate(false)}
                className="px-4 py-2 rounded-lg bg-slate-800 text-xs text-slate-300"
              >
                Cancel
              </button>
              <button
                onClick={handleCreate}
                className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white"
              >
                Create Bot
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
