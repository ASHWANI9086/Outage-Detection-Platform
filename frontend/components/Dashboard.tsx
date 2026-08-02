'use client';

import { useState, useEffect } from 'react';
import dynamic from 'next/dynamic';
import { Users, Wrench, ShieldCheck, Activity, X, Zap } from 'lucide-react';

// Dynamic import for Map to avoid SSR leaflet issues
const MapComponent = dynamic(() => import('./MapComponent'), { ssr: false });

const API_BASE = 'http://localhost:8000/api';

export default function Dashboard() {
  const [tickets, setTickets] = useState<any[]>([]);
  const [topology, setTopology] = useState<any>(null);
  const [stats, setStats] = useState<any>(null);
  const [selectedTicket, setSelectedTicket] = useState<any>(null);
  const [simRunning, setSimRunning] = useState(false);

  // Poll data every 2s
  useEffect(() => {
    const fetchData = async () => {
      try {
        const [tRes, sRes] = await Promise.all([
          fetch(`${API_BASE}/tickets`),
          fetch(`${API_BASE}/stats`)
        ]);
        const tData = await tRes.json();
        const sData = await sRes.json();
        setTickets(tData);
        setStats(sData);

        // Update selected ticket if it changed
        if (selectedTicket) {
          const updated = tData.find((t: any) => t.id === selectedTicket.id);
          if (updated) setSelectedTicket(updated);
        }
      } catch (err) {
        console.error("Polling error", err);
      }
    };

    fetchData();
    const interval = setInterval(fetchData, 2000);
    return () => clearInterval(interval);
  }, [selectedTicket]);

  // Fetch topology once
  useEffect(() => {
    fetch(`${API_BASE}/topology`)
      .then(res => res.json())
      .then(data => setTopology(data))
      .catch(console.error);
  }, []);

  const handleAction = async (id: string, action: string) => {
    try {
      const opts: any = { method: 'POST' };
      if (action === 'assign') {
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify({ crew_id: "Crew-Alpha" });
      }

      const res = await fetch(`${API_BASE}/tickets/${id}/${action}`, opts);
      if (!res.ok) {
        const err = await res.json();
        alert(`Error: ${err.detail}`);
      }
    } catch (err) {
      alert(`Action failed: ${err}`);
    }
  };

  const triggerSimulator = async () => {
    try {
      setSimRunning(true);
      await fetch(`${API_BASE}/simulator`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'start' })
      });
      setTimeout(() => setSimRunning(false), 3000); // Visual feedback
    } catch (err) {
      console.error(err);
      setSimRunning(false);
    }
  };

  const getStatusColor = (state: string) => {
    switch (state) {
      case 'DETECTED': return 'text-red-500 border-red-500/30 bg-red-500/10';
      case 'ACKNOWLEDGED': return 'text-blue-500 border-blue-500/30 bg-blue-500/10';
      case 'CREW_ASSIGNED': return 'text-purple-500 border-purple-500/30 bg-purple-500/10';
      case 'RESOLVED': return 'text-green-500 border-green-500/30 bg-green-500/10';
      case 'VERIFIED':
      case 'CLOSED': return 'text-slate-400 border-slate-700 bg-slate-800';
      default: return 'text-slate-200';
    }
  };

  const activeTickets = tickets.filter(t => !['VERIFIED', 'CLOSED'].includes(t.state));

  return (
    <div className="flex h-screen bg-background text-slate-200 font-sans overflow-hidden">

      {/* Sidebar - Incident List */}
      <div className="w-[400px] flex flex-col border-r border-slate-700 bg-surface/50">
        <div className="p-4 border-b border-slate-700 bg-surface flex justify-between items-center">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <Zap className="text-primary w-5 h-5" /> Propel Grid
            </h1>
            <p className="text-xs text-slate-400 mt-1">Live Operator Console</p>
          </div>
          <button
            onClick={triggerSimulator}
            disabled={simRunning}
            className={`p-2 rounded-md transition-colors ${simRunning ? 'bg-accent/20 text-accent' : 'bg-slate-700 hover:bg-slate-600 text-slate-200'}`}
            title="Start Synthetic Storm"
          >
            <Activity className="w-4 h-4" />
          </button>
        </div>

        {/* Stats Row */}
        <div className="flex px-4 py-3 bg-slate-800/50 text-xs text-slate-400 justify-between border-b border-slate-700">
          <span>Active: <strong className="text-white">{stats?.active_tickets || 0}</strong></span>
          <span>Devices: <strong className="text-white">{stats?.devices_tracked || 0}</strong></span>
          <span>Buffer: <strong className="text-white">{stats?.buffer_pending || 0}</strong></span>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {activeTickets.length === 0 ? (
            <div className="text-center py-10 text-slate-500 text-sm">Grid operates normally. No active outages.</div>
          ) : (
            activeTickets.map(t => (
              <div
                key={t.id}
                onClick={() => setSelectedTicket(t)}
                className={`p-3 rounded-lg border cursor-pointer transition-colors ${selectedTicket?.id === t.id ? 'border-primary bg-primary/10' : 'border-slate-700 bg-surface hover:border-slate-500'}`}
              >
                <div className="flex justify-between items-start mb-2">
                  <h3 className="font-semibold text-sm truncate pr-2">{t.type} Fault: {t.target}</h3>
                  <span className={`text-[10px] px-2 py-0.5 rounded-full border ${getStatusColor(t.state)}`}>
                    {t.state}
                  </span>
                </div>
                <p className="text-xs text-slate-400 line-clamp-2">{t.summary}</p>
                <div className="mt-3 flex items-center gap-4 text-[11px] text-slate-500">
                  <span className="flex items-center gap-1"><Users className="w-3 h-3" /> {(t.affected_poles * 4).toLocaleString()} HHs</span>
                  {t.crew_id && <span className="flex items-center gap-1 text-purple-400"><Wrench className="w-3 h-3" /> {t.crew_id}</span>}
                </div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* Main Map Area */}
      <div className="flex-1 relative">
        <MapComponent tickets={tickets} topology={topology} onSelectTicket={setSelectedTicket} />

        {/* Slide-over Detail Panel */}
        {selectedTicket && (
          <div className="absolute top-4 right-4 bottom-4 w-96 bg-surface border border-slate-700 rounded-xl shadow-2xl flex flex-col overflow-hidden z-[1000] animate-in slide-in-from-right-8 duration-200">
            <div className="p-4 border-b border-slate-700 flex justify-between items-start bg-slate-800">
              <div>
                <span className={`text-[10px] px-2 py-0.5 rounded-full border mb-2 inline-block ${getStatusColor(selectedTicket.state)}`}>
                  {selectedTicket.state}
                </span>
                <h2 className="font-bold text-lg">{selectedTicket.type} Fault: {selectedTicket.target}</h2>
                <div className="flex gap-2 mt-1">
                  <span className={`text-xs flex items-center gap-1 ${selectedTicket.confidence === 1 ? 'text-green-400' : 'text-yellow-400'}`}>
                    <ShieldCheck className="w-3 h-3" />
                    {selectedTicket.confidence === 1 ? 'High Confidence' : 'Medium (Inferred)'}
                  </span>
                </div>
              </div>
              <button onClick={() => setSelectedTicket(null)} className="p-1 hover:bg-slate-700 rounded text-slate-400">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-4">
              <div className="bg-slate-800/50 p-3 rounded-lg border border-slate-700 text-sm mb-6 text-slate-300">
                {selectedTicket.summary}
              </div>

              <h3 className="text-xs font-bold text-slate-500 uppercase tracking-wider mb-4">Ticket Timeline</h3>
              <div className="relative border-l border-slate-700 ml-3 space-y-6">
                {selectedTicket.history?.map((h: any, i: number) => (
                  <div key={i} className="pl-6 relative">
                    <div className="absolute w-3 h-3 rounded-full bg-slate-600 border-2 border-surface -left-[6.5px] top-1"></div>
                    <div className="text-[10px] text-slate-500 mb-1">
                      {new Date(h.timestamp * 1000).toLocaleTimeString()} • {h.actor}
                    </div>
                    <div className="text-sm font-medium">{h.state}</div>
                    <div className="text-xs text-slate-400 mt-0.5">{h.message}</div>
                  </div>
                ))}
              </div>
            </div>

            {/* Action Bar */}
            <div className="p-4 border-t border-slate-700 bg-slate-800 flex gap-2">
              {selectedTicket.state === 'DETECTED' && (
                <button onClick={() => handleAction(selectedTicket.id, 'acknowledge')} className="flex-1 py-2 bg-blue-600 hover:bg-blue-500 text-white text-sm font-medium rounded-lg transition-colors">
                  Acknowledge
                </button>
              )}
              {['DETECTED', 'ACKNOWLEDGED'].includes(selectedTicket.state) && (
                <button onClick={() => handleAction(selectedTicket.id, 'assign')} className="flex-1 py-2 bg-purple-600 hover:bg-purple-500 text-white text-sm font-medium rounded-lg transition-colors">
                  Dispatch Crew
                </button>
              )}
              {['CREW_ASSIGNED'].includes(selectedTicket.state) && (
                <button onClick={() => handleAction(selectedTicket.id, 'resolve')} className="flex-1 py-2 bg-green-600 hover:bg-green-500 text-white text-sm font-medium rounded-lg transition-colors">
                  Mark Resolved
                </button>
              )}
              {['RESOLVED', 'VERIFIED', 'CLOSED'].includes(selectedTicket.state) && (
                <div className="flex-1 py-2 text-center text-slate-500 text-sm font-medium bg-slate-900 rounded-lg">
                  No actions available
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
