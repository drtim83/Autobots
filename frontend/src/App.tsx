import { useEffect, useState } from 'react';
import {
  Wrench,
  Bot,
  Network,
  MessageSquare,
  BookOpen,
  Cpu,
  Database,
  Settings,
  CheckSquare,
  ShieldAlert,
  Layers,
} from 'lucide-react';
import { api } from './api';
import type { ApprovalItem, DownloadState } from './types';
import { WorkspacesPage } from './components/WorkspacesPage';
import { SetupWizardPage } from './components/SetupWizardPage';
import { BotsPage } from './components/BotsPage';
import { SwarmPage } from './components/SwarmPage';
import { ChatPage } from './components/ChatPage';
import { LibraryStudioPage } from './components/LibraryStudioPage';
import { ModelsPage } from './components/ModelsPage';
import { MemoryCronPage } from './components/MemoryCronPage';
import { GuidePage } from './components/GuidePage';
import { SettingsPage } from './components/SettingsPage';

type NavKey = 'workspaces' | 'setup' | 'bots' | 'swarm' | 'chat' | 'studio' | 'models' | 'memory' | 'guide' | 'settings';

export function App() {
  const [nav, setNav] = useState<NavKey>('workspaces');
  const [health, setHealth] = useState<Record<string, unknown> | null>(null);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [downloads, setDownloads] = useState<Record<string, DownloadState>>({});
  const [wsTick, setWsTick] = useState(0);

  const refreshGlobal = async () => {
    try {
      const [h, a] = await Promise.all([api.health(), api.listApprovals('pending')]);
      setHealth(h);
      setApprovals(a.approvals);
    } catch {
      /* ignore while starting */
    }
  };

  useEffect(() => {
    refreshGlobal();
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    let ws: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    const connectWs = () => {
      if (stopped) return;
      ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'download_progress' && msg.data?.id) {
            setDownloads((prev) => ({ ...prev, [msg.data.id]: msg.data }));
          } else if (msg.type?.startsWith('approval')) {
            api.listApprovals('pending').then((a) => setApprovals(a.approvals));
          } else if (
            msg.type?.startsWith('swarm') ||
            msg.type === 'workspace_message' ||
            msg.type === 'cron_updated'
          ) {
            setWsTick((t) => t + 1);
          }
        } catch {
          /* ignore */
        }
      };
      ws.onclose = () => {
        if (!stopped) {
          reconnectTimer = setTimeout(connectWs, 3000);
        }
      };
    };

    connectWs();
    const timer = setInterval(refreshGlobal, 15000);
    return () => {
      stopped = true;
      clearInterval(timer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      ws?.close();
    };
  }, []);

  const llama = (health?.llama || {}) as {
    healthy?: boolean;
    binary_found?: boolean;
    system_ram_available_gb?: number;
  };
  const tg = (health?.telegram || {}) as { running?: boolean; username?: string };
  const macRelayConnected = health?.mac_relay_connected === true;

  const navItems: Array<{ id: NavKey; label: string; icon: typeof Bot; badge?: number }> = [
    { id: 'workspaces', label: 'Workspaces (Mates)', icon: Layers, badge: approvals.length || undefined },
    { id: 'setup', label: 'Setup & Prerequisites', icon: CheckSquare },
    { id: 'bots', label: 'Bot Fleet', icon: Bot },
    { id: 'swarm', label: 'Swarm (/swarm)', icon: Network },
    { id: 'chat', label: 'Live Console', icon: MessageSquare },
    { id: 'studio', label: 'Tools & Skills Studio', icon: Wrench },
    { id: 'models', label: 'Local LLM (llama.cpp)', icon: Cpu },
    { id: 'memory', label: 'Memory & Cron', icon: Database },
    { id: 'guide', label: 'Guides & Credits', icon: BookOpen },
    { id: 'settings', label: 'Settings', icon: Settings },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex">
      {/* Sidebar */}
      <aside className="w-64 shrink-0 border-r border-slate-800/80 bg-slate-900/50 flex flex-col justify-between p-4">
        <div className="space-y-6">
          <div className="px-2">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-indigo-500 to-cyan-500 flex items-center justify-center font-bold text-white shadow">
                A
              </div>
              <div>
                <div className="font-bold text-base tracking-tight text-white">Autobots</div>
                <div className="text-[10px] text-slate-400">by Dr. Timothy Tok</div>
              </div>
            </div>
          </div>

          <nav className="space-y-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = nav === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setNav(item.id)}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium transition ${
                    active
                      ? 'bg-indigo-600 text-white shadow-sm'
                      : 'text-slate-400 hover:text-white hover:bg-slate-800/60'
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="w-4 h-4" />
                    {item.label}
                  </span>
                  {item.badge ? (
                    <span className="px-1.5 py-0.5 rounded-full bg-amber-500 text-slate-950 text-[10px] font-bold">
                      {item.badge}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Live Telemetry Footer */}
        <div className="rounded-xl bg-slate-950/80 border border-slate-800 p-3 space-y-1.5 text-[11px]">
          <div className="flex items-center justify-between">
            <span className="text-slate-400">llama-server</span>
            <span
              className={
                llama.healthy
                  ? 'text-emerald-400 font-semibold'
                  : llama.binary_found === false
                    ? 'text-slate-400'
                    : 'text-slate-500'
              }
            >
              {llama.healthy ? 'ONLINE' : llama.binary_found === false ? 'CLOUD ONLY' : 'STOPPED'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-slate-400">Telegram</span>
            <span className={tg.running ? 'text-sky-400 font-semibold' : 'text-slate-500'}>
              {tg.running ? `@${tg.username}` : 'OFFLINE'}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-slate-400">Mac Relay</span>
            <span className={macRelayConnected ? 'text-emerald-400 font-semibold' : 'text-slate-500'}>
              {macRelayConnected ? 'ONLINE' : 'OFFLINE'}
            </span>
          </div>
          {llama.system_ram_available_gb !== undefined && (
            <div className="flex items-center justify-between">
              <span className="text-slate-400">Free RAM</span>
              <span className="text-slate-300 font-mono">{llama.system_ram_available_gb} GB</span>
            </div>
          )}
          {approvals.length > 0 && (
            <button
              onClick={() => {
                if (nav !== 'chat' && nav !== 'workspaces') setNav('workspaces');
              }}
              className="w-full mt-1 py-1 rounded bg-amber-500/20 border border-amber-500/40 text-amber-300 flex items-center justify-center gap-1 font-semibold"
            >
              <ShieldAlert className="w-3 h-3" /> {approvals.length} Approval Pending
            </button>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-y-auto p-6 md:p-8">
        {nav === 'workspaces' && (
          <WorkspacesPage
            approvals={approvals}
            wsTick={wsTick}
            onRefreshApprovals={refreshGlobal}
          />
        )}
        {nav === 'setup' && <SetupWizardPage downloads={downloads} onRefreshGlobal={refreshGlobal} />}
        {nav === 'bots' && <BotsPage onChanged={refreshGlobal} />}
        {nav === 'swarm' && <SwarmPage wsTick={wsTick} />}
        {nav === 'chat' && <ChatPage approvals={approvals} onRefreshApprovals={refreshGlobal} />}
        {nav === 'studio' && <LibraryStudioPage />}
        {nav === 'models' && <ModelsPage downloads={downloads} onRefreshGlobal={refreshGlobal} />}
        {nav === 'memory' && <MemoryCronPage wsTick={wsTick} />}
        {nav === 'guide' && <GuidePage />}
        {nav === 'settings' && <SettingsPage onRefreshGlobal={refreshGlobal} />}
      </main>
    </div>
  );
}

export default App;
