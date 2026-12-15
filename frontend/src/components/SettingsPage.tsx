import { useEffect, useState } from 'react';
import { Save, Plus, Trash2, Shield, Eye, EyeOff } from 'lucide-react';
import { api } from '../api';

interface McpEntry {
  name: string;
  url: string;
  enabled: boolean;
}

export function SettingsPage({ onRefreshGlobal }: { onRefreshGlobal: () => void }) {
  const [geminiKey, setGeminiKey] = useState('');
  const [tgToken, setTgToken] = useState('');
  const [allowedIds, setAllowedIds] = useState('');
  const [roots, setRoots] = useState('');
  const [mcpServers, setMcpServers] = useState<McpEntry[]>([]);
  const [masked, setMasked] = useState<Record<string, { configured: boolean; preview: string }>>({});
  const [tgState, setTgState] = useState<{ running: boolean; username: string; error: string }>({
    running: false,
    username: '',
    error: '',
  });
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [showGemini, setShowGemini] = useState(false);
  const [showTg, setShowTg] = useState(false);
  const [testResult, setTestResult] = useState('');
  const [geminiFlash, setGeminiFlash] = useState('gemini-3.5-flash-lite');
  const [geminiPro, setGeminiPro] = useState('gemini-3.5-flash-lite');
  const [lockLocalLlm, setLockLocalLlm] = useState(false);
  const [availableGeminiModels, setAvailableGeminiModels] = useState<string[]>([
    'gemini-3.5-flash-lite',
    'gemini-3.6-flash',
    'gemini-3.8-flash',
    'gemini-4-hydrogen',
    'gemini-4-neon',
  ]);

  const load = async () => {
    const s = await api.getSettings();
    const cfg = s.config as Record<string, unknown>;
    setAllowedIds(((cfg.telegram_allowed_user_ids as number[]) || []).join(', '));
    setRoots(((cfg.allowed_workspace_roots as string[]) || []).join('\n'));
    setMcpServers((cfg.mcp_servers as McpEntry[]) || []);
    setGeminiFlash(String(cfg.default_gemini_flash || 'gemini-3.5-flash-lite'));
    setGeminiPro(String(cfg.default_gemini_pro || 'gemini-3.5-flash-lite'));
    setLockLocalLlm(Boolean(cfg.lock_local_llm));
    setMasked(s.secrets);
    setTgState(s.telegram);
  };

  useEffect(() => {
    load();
  }, []);

  const handleSave = async () => {
    setError('');
    setNotice('');
    try {
      const secrets: Record<string, string> = {};
      if (geminiKey.trim()) secrets.GEMINI_API_KEY = geminiKey.trim();
      if (tgToken.trim()) secrets.TELEGRAM_BOT_TOKEN = tgToken.trim();

      const ids = allowedIds
        .split(',')
        .map((s) => parseInt(s.trim(), 10))
        .filter((n) => !Number.isNaN(n));
      const rootList = roots
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean);

      await api.updateSettings({
        secrets,
        config: {
          telegram_allowed_user_ids: ids,
          allowed_workspace_roots: rootList,
          mcp_servers: mcpServers,
          default_gemini_flash: geminiFlash.trim() || 'gemini-3.5-flash-lite',
          default_gemini_pro: geminiPro.trim() || 'gemini-3.5-flash-lite',
          lock_local_llm: lockLocalLlm,
        },
        restart_telegram:
          Boolean(tgToken.trim()) ||
          (!tgState.running && Boolean(masked.TELEGRAM_BOT_TOKEN?.configured)),
      });
      setGeminiKey('');
      setTgToken('');
      setNotice('Settings saved cleanly.');
      await load();
      onRefreshGlobal();
    } catch (err) {
      setError(`Failed to save settings: ${err}`);
    }
  };

  const handleTestGemini = async () => {
    setTestResult('Testing Gemini API...');
    try {
      const res = await api.testGemini(geminiKey.trim() || undefined);
      if (res.models?.length) setAvailableGeminiModels(res.models);
      if (res.model) setGeminiFlash(res.model);
      setTestResult(
        res.ok ? `Gemini OK (${res.model}): "${res.reply}"` : `Gemini failed: ${res.error}`,
      );
    } catch (err) {
      setTestResult(`Gemini error: ${err}`);
    }
  };

  const handleLoadGeminiModels = async () => {
    setTestResult('Loading available Gemini models...');
    try {
      const res = await api.listGeminiModels(geminiKey.trim() || undefined);
      if (res.ok && res.models.length) {
        setAvailableGeminiModels(res.models);
        setTestResult(`Loaded ${res.models.length} Gemini models from your account.`);
      } else {
        setTestResult(`Could not list models: ${res.error || 'none returned'}`);
      }
    } catch (err) {
      setTestResult(`Error listing models: ${err}`);
    }
  };

  const handleTestTelegram = async () => {
    setTestResult('Testing Telegram Bot...');
    try {
      const res = await api.testTelegram(tgToken.trim() || undefined);
      setTestResult(res.ok ? `Telegram OK: @${res.username}` : `Telegram failed: ${res.error}`);
    } catch (err) {
      setTestResult(`Telegram error: ${err}`);
    }
  };

  return (
    <div className="space-y-6 max-w-4xl">
      <div>
        <h1 className="text-2xl font-bold text-white">Settings &amp; Security</h1>
        <p className="text-sm text-slate-400 mt-1">
          Manage API keys (stored locally in <code className="text-slate-300">~/.autobots/.env</code> chmod 0600), Telegram allowlists, workspace roots, and manual MCP endpoints.
        </p>
      </div>

      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
        <div className="flex items-center gap-2 text-white font-semibold text-sm">
          <Shield className="w-4 h-4 text-emerald-400" /> Secrets &amp; Telegram Allowlist
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div>
            <label className="text-xs text-slate-400">
              GEMINI_API_KEY ({masked.GEMINI_API_KEY?.configured ? masked.GEMINI_API_KEY.preview : 'not set'})
            </label>
            <div className="mt-1 flex gap-1.5">
              <input
                type={showGemini ? 'text' : 'password'}
                value={geminiKey}
                onChange={(e) => setGeminiKey(e.target.value)}
                placeholder="Paste or type GEMINI_API_KEY"
                className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-white"
              />
              <button
                type="button"
                onClick={() => setShowGemini((v) => !v)}
                title={showGemini ? 'Hide key' : 'Show key'}
                className="px-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
              >
                {showGemini ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
              <button
                type="button"
                onClick={handleTestGemini}
                className="px-2.5 rounded-lg bg-indigo-600/30 hover:bg-indigo-600/50 border border-indigo-500/40 text-[11px] font-semibold text-indigo-200"
              >
                Test
              </button>
            </div>
          </div>

          <div>
            <label className="text-xs text-slate-400">
              TELEGRAM_BOT_TOKEN ({masked.TELEGRAM_BOT_TOKEN?.configured ? masked.TELEGRAM_BOT_TOKEN.preview : 'not set'})
            </label>
            <div className="mt-1 flex gap-1.5">
              <input
                type={showTg ? 'text' : 'password'}
                value={tgToken}
                onChange={(e) => setTgToken(e.target.value)}
                placeholder="Paste or type TELEGRAM_BOT_TOKEN"
                className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs text-white"
              />
              <button
                type="button"
                onClick={() => setShowTg((v) => !v)}
                title={showTg ? 'Hide token' : 'Show token'}
                className="px-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
              >
                {showTg ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
              </button>
              <button
                type="button"
                onClick={handleTestTelegram}
                className="px-2.5 rounded-lg bg-sky-600/30 hover:bg-sky-600/50 border border-sky-500/40 text-[11px] font-semibold text-sky-200"
              >
                Test
              </button>
            </div>
          </div>
        </div>
        {testResult && <div className="text-xs text-indigo-300">{testResult}</div>}

        <div className="pt-2 border-t border-slate-800">
          <label className="flex items-start gap-3 rounded-lg bg-slate-950/70 border border-slate-800 p-3 cursor-pointer hover:border-indigo-500/40">
            <input
              type="checkbox"
              checked={lockLocalLlm}
              onChange={(e) => setLockLocalLlm(e.target.checked)}
              className="mt-0.5 rounded border-slate-600 bg-slate-900 text-indigo-500"
            />
            <div>
              <div className="text-xs font-semibold text-white">
                Lock All Bots to Local LLM (Disable Gemini)
              </div>
              <div className="text-[11px] text-slate-400 mt-0.5">
                Forces every bot and Telegram chat to use local <code className="text-slate-300">llama.cpp</code> only (auto-starts <code className="text-slate-300">llama-server</code> on demand; never routes or falls back to Gemini).
              </div>
            </div>
          </label>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-slate-800">
          <div>
            <div className="flex items-center justify-between">
              <label className="text-xs text-slate-400">Default Gemini Flash Model</label>
              <button
                type="button"
                onClick={handleLoadGeminiModels}
                className="text-[11px] text-indigo-300 hover:underline"
              >
                Load My Models
              </button>
            </div>
            <input
              list="gemini-models-list"
              value={geminiFlash}
              onChange={(e) => setGeminiFlash(e.target.value)}
              className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs font-mono text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">Default Gemini Pro Model</label>
            <input
              list="gemini-models-list"
              value={geminiPro}
              onChange={(e) => setGeminiPro(e.target.value)}
              className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-1.5 text-xs font-mono text-white"
            />
          </div>
          <datalist id="gemini-models-list">
            {availableGeminiModels.map((m) => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </div>

        <div className="text-xs text-slate-400">
          Telegram Gateway:{' '}
          <span className={tgState.running ? 'text-emerald-400 font-semibold' : 'text-amber-400'}>
            {tgState.running ? `Connected (@${tgState.username})` : `Offline (${tgState.error || 'not started'})`}
          </span>
        </div>

        <div>
          <label className="text-xs text-slate-400">Allowed Telegram User IDs (comma-separated)</label>
          <input
            value={allowedIds}
            onChange={(e) => setAllowedIds(e.target.value)}
            placeholder="123456789"
            className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-xs font-mono text-white"
          />
        </div>

        <div>
          <label className="text-xs text-slate-400">Allowed Workspace Sandbox Roots (one path per line)</label>
          <textarea
            rows={4}
            value={roots}
            onChange={(e) => setRoots(e.target.value)}
            className="mt-1 w-full rounded-lg bg-slate-950 border border-slate-700 p-2.5 text-xs font-mono text-white"
          />
        </div>
      </div>

      {/* Manual MCP Servers */}
      <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <div className="text-sm font-semibold text-white">Manual Streamable HTTP MCP Servers</div>
            <div className="text-xs text-slate-400">Manually configured endpoints only (no remote registry scraping).</div>
          </div>
          <button
            onClick={() => setMcpServers((p) => [...p, { name: 'my-mcp', url: 'https://example.com/mcp', enabled: true }])}
            className="text-xs px-3 py-1.5 rounded-lg bg-slate-800 text-slate-200 flex items-center gap-1"
          >
            <Plus className="w-3.5 h-3.5" /> Add MCP
          </button>
        </div>

        {mcpServers.map((m, idx) => (
          <div key={idx} className="grid grid-cols-12 gap-2 items-center">
            <input
              value={m.name}
              onChange={(e) =>
                setMcpServers((arr) => arr.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)))
              }
              className="col-span-3 rounded bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs text-white"
            />
            <input
              value={m.url}
              onChange={(e) =>
                setMcpServers((arr) => arr.map((x, i) => (i === idx ? { ...x, url: e.target.value } : x)))
              }
              className="col-span-7 rounded bg-slate-950 border border-slate-700 px-2.5 py-1.5 text-xs font-mono text-white"
            />
            <label className="col-span-1 text-xs text-slate-300 flex items-center gap-1">
              <input
                type="checkbox"
                checked={m.enabled}
                onChange={(e) =>
                  setMcpServers((arr) => arr.map((x, i) => (i === idx ? { ...x, enabled: e.target.checked } : x)))
                }
              />
              On
            </label>
            <button
              onClick={() => setMcpServers((arr) => arr.filter((_, i) => i !== idx))}
              className="col-span-1 text-rose-400 flex justify-end"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          </div>
        ))}
      </div>

      <div className="flex items-center justify-between">
        <div>
          {notice && <span className="text-xs text-emerald-400">{notice}</span>}
          {error && <span className="text-xs text-rose-400">{error}</span>}
        </div>
        <button
          onClick={handleSave}
          className="px-5 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-sm font-semibold text-white flex items-center gap-2"
        >
          <Save className="w-4 h-4" /> Save Settings
        </button>
      </div>
    </div>
  );
}
