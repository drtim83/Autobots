import { useEffect, useState } from 'react';
import {
  CheckCircle2,
  AlertTriangle,
  Download,
  RefreshCw,
  Cpu,
  KeyRound,
  Send,
  Terminal,
  XCircle,
  Eye,
  EyeOff,
} from 'lucide-react';
import { api } from '../api';
import type { DownloadState, PrereqReport } from '../types';

interface Props {
  downloads: Record<string, DownloadState>;
  onRefreshGlobal: () => void;
}

export function SetupWizardPage({ downloads, onRefreshGlobal }: Props) {
  const [report, setReport] = useState<PrereqReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [installingLlama, setInstallingLlama] = useState(false);
  const [installOutput, setInstallOutput] = useState('');

  const [geminiKey, setGeminiKey] = useState('');
  const [showGemini, setShowGemini] = useState(false);
  const [geminiStatus, setGeminiStatus] = useState<string | null>(null);

  const [tgToken, setTgToken] = useState('');
  const [showTg, setShowTg] = useState(false);
  const [tgUserId, setTgUserId] = useState('');
  const [tgStatus, setTgStatus] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const r = await api.prerequisites();
      setReport(r);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const completedDownloads = Object.values(downloads)
    .filter((d) => d.status === 'completed')
    .map((d) => d.id)
    .sort()
    .join(',');

  useEffect(() => {
    if (completedDownloads) {
      load();
      onRefreshGlobal();
    }
  }, [completedDownloads]);

  const handleInstallLlama = async () => {
    setInstallingLlama(true);
    setInstallOutput('Running brew install llama.cpp...');
    try {
      const res = await api.installLlama();
      setInstallOutput(res.ok ? `Success! Binary: ${res.output || 'installed'}` : res.error || 'Install failed');
      await load();
      onRefreshGlobal();
    } catch (err) {
      setInstallOutput(String(err));
    } finally {
      setInstallingLlama(false);
    }
  };

  const handleSaveAndTestGemini = async () => {
    setGeminiStatus('Testing Gemini API...');
    try {
      if (geminiKey.trim()) {
        await api.updateSettings({ secrets: { GEMINI_API_KEY: geminiKey.trim() } });
      }
      const res = await api.testGemini(geminiKey.trim() || undefined);
      setGeminiStatus(res.ok ? `Connected! Reply: "${res.reply}"` : `Failed: ${res.error}`);
      await load();
      onRefreshGlobal();
    } catch (err) {
      setGeminiStatus(`Error: ${err}`);
    }
  };

  const handleSaveAndTestTelegram = async () => {
    setTgStatus('Saving & testing Telegram bot...');
    try {
      const secrets: Record<string, string> = {};
      if (tgToken.trim()) secrets.TELEGRAM_BOT_TOKEN = tgToken.trim();
      const ids = tgUserId
        .split(',')
        .map((s) => parseInt(s.trim(), 10))
        .filter((n) => !Number.isNaN(n));
      await api.updateSettings({
        secrets,
        config: ids.length ? { telegram_allowed_user_ids: ids } : undefined,
        restart_telegram: true,
      });
      const res = await api.testTelegram(tgToken.trim() || undefined);
      setTgStatus(
        res.ok ? `Connected to @${res.username}! Gateway is active.` : `Failed: ${res.error}`,
      );
      await load();
      onRefreshGlobal();
    } catch (err) {
      setTgStatus(`Error: ${err}`);
    }
  };

  const mergedDownloads = { ...(report?.downloads || {}), ...downloads };

  return (
    <div className="space-y-6 max-w-6xl">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Pre-Installation Prerequisites & Setup</h1>
          <p className="text-sm text-slate-400 mt-1">
            Verify local tools, download Apple Silicon-sized GGUF models, and connect Gemini + Telegram.
          </p>
        </div>
        <button
          onClick={load}
          disabled={loading}
          className="flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-sm font-medium text-slate-200 border border-slate-700"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          Re-scan System
        </button>
      </div>

      {report && (
        <>
          <div className="rounded-xl bg-indigo-950/40 border border-indigo-500/30 p-4 flex items-start gap-3">
            <Cpu className="w-5 h-5 text-indigo-400 shrink-0 mt-0.5" />
            <div className="text-sm">
              <div className="font-semibold text-indigo-200">
                Azure Cloud VM: {report.system.chip} · {report.system.ram_total_gb} GB RAM ({report.system.ram_available_gb} GB free)
              </div>
              {report.system.mac?.online && (
                <div className="font-semibold text-emerald-300 mt-0.5">
                  MacBook Relay ({report.system.mac.chip}): {report.system.mac.ram_total_gb} GB RAM ({report.system.mac.ram_available_gb} GB free) · Disk {report.system.mac.disk_summary} · Embed :8081 {report.system.mac.embed_healthy ? 'ONLINE' : 'OFFLINE'}
                </div>
              )}
              <p className="text-indigo-300/90 mt-0.5">{report.system.recommendation}</p>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {report.checks.map((chk) => (
              <div
                key={chk.id}
                className={`rounded-xl p-4 border ${
                  chk.ok
                    ? 'bg-slate-900/70 border-emerald-500/30'
                    : 'bg-slate-900/70 border-amber-500/30'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-sm text-white">{chk.name}</span>
                  {chk.ok ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
                  ) : (
                    <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
                  )}
                </div>
                <p className="text-xs text-slate-400 mt-2 break-words">{chk.detail}</p>
                {!chk.ok && (
                  <div className="mt-3 text-[11px] font-mono bg-slate-950 rounded p-2 text-slate-300 border border-slate-800 break-all">
                    {chk.install_hint}
                  </div>
                )}
                {chk.id === 'llama_cpp' && !chk.ok && (
                  <button
                    onClick={handleInstallLlama}
                    disabled={installingLlama}
                    className="mt-3 w-full py-1.5 px-3 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-xs font-semibold text-white flex items-center justify-center gap-1.5"
                  >
                    <Terminal className="w-3.5 h-3.5" />
                    {installingLlama ? 'Installing via Homebrew...' : 'Install llama.cpp via Homebrew'}
                  </button>
                )}
              </div>
            ))}
          </div>

          {installOutput && (
            <pre className="rounded-xl bg-slate-950 border border-slate-800 p-4 text-xs text-slate-300 max-h-48 overflow-auto">
              {installOutput}
            </pre>
          )}

          {/* Curated GGUF Downloader */}
          <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-4">
            <div>
              <h2 className="text-lg font-semibold text-white">Local GGUF Models (Apple Silicon Curated)</h2>
              <p className="text-xs text-slate-400 mt-0.5">
                Downloaded directly into <code className="text-slate-300">~/.autobots/models/</code> from Hugging Face.
              </p>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {report.catalog.map((m) => {
                const dl = mergedDownloads[m.id];
                const isDownloading = dl && (dl.status === 'downloading' || dl.status === 'starting');
                return (
                  <div key={m.id} className="rounded-xl bg-slate-950/70 border border-slate-800 p-4 space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="font-semibold text-sm text-white">{m.name}</div>
                        <div className="text-[11px] text-slate-400">
                          {m.size_gb} GB file · ~{m.ram_required_gb} GB RAM · {m.kind}
                          {m.recommended_for_8gb && (
                            <span className="ml-2 px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300">
                              8 GB M2 Friendly
                            </span>
                          )}
                        </div>
                      </div>
                      {m.installed ? (
                        <span className="text-xs text-emerald-400 font-semibold flex items-center gap-1">
                          <CheckCircle2 className="w-3.5 h-3.5" /> Installed
                        </span>
                      ) : isDownloading ? (
                        <button
                          onClick={() => api.cancelDownload(m.id)}
                          className="text-xs px-2.5 py-1 rounded bg-rose-600/80 hover:bg-rose-500 text-white flex items-center gap-1"
                        >
                          <XCircle className="w-3.5 h-3.5" /> Cancel
                        </button>
                      ) : (
                        <button
                          onClick={() => api.downloadModel(m.id).then(load)}
                          className="text-xs px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold flex items-center gap-1"
                        >
                          <Download className="w-3.5 h-3.5" /> Download
                        </button>
                      )}
                    </div>
                    <p className="text-xs text-slate-400">{m.description}</p>
                    {dl && dl.status !== 'completed' && (
                      <div className="space-y-1">
                        <div className="flex justify-between text-[11px] text-slate-300">
                          <span>{dl.status}</span>
                          <span>{dl.percent}%</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                          <div
                            className="h-full bg-indigo-500 transition-all"
                            style={{ width: `${dl.percent}%` }}
                          />
                        </div>
                        {dl.error && <p className="text-[11px] text-rose-400">{dl.error}</p>}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Cloud Keys & Telegram Setup */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
              <div className="flex items-center gap-2 text-white font-semibold">
                <KeyRound className="w-4 h-4 text-indigo-400" />
                Google Gemini API Configuration
              </div>
              <ol className="text-xs text-slate-400 list-decimal list-inside space-y-1">
                <li>Create an API key in Google AI Studio (aistudio.google.com).</li>
                <li>Paste it below (stored locally in <code className="text-slate-300">~/.autobots/.env</code> with chmod 0600).</li>
              </ol>
              <div className="flex gap-1.5">
                <input
                  type={showGemini ? 'text' : 'password'}
                  value={geminiKey}
                  onChange={(e) => setGeminiKey(e.target.value)}
                  placeholder="Paste GEMINI_API_KEY (leave blank to test saved key)"
                  className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
                />
                <button
                  type="button"
                  onClick={() => setShowGemini((v) => !v)}
                  title={showGemini ? 'Hide key' : 'Show key'}
                  className="px-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
                >
                  {showGemini ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
              <button
                onClick={handleSaveAndTestGemini}
                className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white"
              >
                Save & Test Gemini Connection
              </button>
              {geminiStatus && <p className="text-xs text-slate-300">{geminiStatus}</p>}
            </div>

            <div className="rounded-xl bg-slate-900/70 border border-slate-800 p-5 space-y-3">
              <div className="flex items-center gap-2 text-white font-semibold">
                <Send className="w-4 h-4 text-sky-400" />
                Telegram Gateway Configuration
              </div>
              <ol className="text-xs text-slate-400 list-decimal list-inside space-y-1">
                <li>Message <code className="text-slate-300">@BotFather</code> on Telegram → <code className="text-slate-300">/newbot</code> to get a Bot Token.</li>
                <li>Message <code className="text-slate-300">@userinfobot</code> to get your numeric Telegram User ID (for strict allowlist security).</li>
              </ol>
              <div className="flex gap-1.5">
                <input
                  type={showTg ? 'text' : 'password'}
                  value={tgToken}
                  onChange={(e) => setTgToken(e.target.value)}
                  placeholder="Paste TELEGRAM_BOT_TOKEN"
                  className="flex-1 rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
                />
                <button
                  type="button"
                  onClick={() => setShowTg((v) => !v)}
                  title={showTg ? 'Hide token' : 'Show token'}
                  className="px-3 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
                >
                  {showTg ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
              <input
                type="text"
                value={tgUserId}
                onChange={(e) => setTgUserId(e.target.value)}
                placeholder="Allowed Telegram User ID(s), e.g. 123456789"
                className="w-full rounded-lg bg-slate-950 border border-slate-700 px-3 py-2 text-sm text-white"
              />
              <button
                onClick={handleSaveAndTestTelegram}
                className="px-4 py-2 rounded-lg bg-sky-600 hover:bg-sky-500 text-xs font-semibold text-white"
              >
                Save, Connect & Test Telegram Bot
              </button>
              {tgStatus && <p className="text-xs text-slate-300">{tgStatus}</p>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
