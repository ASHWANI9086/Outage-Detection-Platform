'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import dynamic from 'next/dynamic';
import {
  Users, Wrench, ShieldCheck, Activity, X, Zap,
  AlertTriangle, CheckCircle, Clock, Wifi, WifiOff,
  BarChart3, RefreshCw, ChevronRight, MapPin
} from 'lucide-react';

const MapComponent = dynamic(() => import('./MapComponent'), { ssr: false });

const API_BASE = 'http://localhost:8000/api';

const STATE_CONFIG: Record<string, { label: string; color: string; bg: string; border: string; icon: any }> = {
  DETECTED:     { label: 'Detected',     color: '#dc2626', bg: '#fef2f2',   border: '#fecaca',   icon: AlertTriangle },
  ACKNOWLEDGED: { label: 'Acknowledged', color: '#2563eb', bg: '#eff6ff',   border: '#bfdbfe',   icon: Clock },
  CREW_ASSIGNED:{ label: 'Crew Assigned',color: '#7c3aed', bg: '#f5f3ff',   border: '#ddd6fe',   icon: Wrench },
  RESOLVED:     { label: 'Resolved',     color: '#059669', bg: '#f0fdf4',   border: '#bbf7d0',   icon: CheckCircle },
  VERIFIED:     { label: 'Verified',     color: '#475569', bg: '#f8fafc',   border: '#e2e8f0',   icon: CheckCircle },
  CLOSED:       { label: 'Closed',       color: '#94a3b8', bg: '#f8fafc',   border: '#e2e8f0',   icon: CheckCircle },
};

export default function Dashboard() {
  const [tickets, setTickets] = useState<any[]>([]);
  const [topology, setTopology] = useState<any>(null);
  const [stats, setStats] = useState<any>(null);
  const [selectedTicket, setSelectedTicket] = useState<any>(null);
  const [simRunning, setSimRunning] = useState(false);
  const [connectionOk, setConnectionOk] = useState(true);
  const [showClosed, setShowClosed] = useState(false);
  const [lastUpdate, setLastUpdate] = useState<Date | null>(null);
  const selectedTicketRef = useRef<any>(null);

  selectedTicketRef.current = selectedTicket;

  const fetchData = useCallback(async () => {
    try {
      const [tRes, sRes] = await Promise.all([
        fetch(`${API_BASE}/tickets`),
        fetch(`${API_BASE}/stats`)
      ]);
      if (!tRes.ok || !sRes.ok) throw new Error('API error');
      const tData = await tRes.json();
      const sData = await sRes.json();
      setTickets(tData);
      setStats(sData);
      setConnectionOk(true);
      setLastUpdate(new Date());

      const current = selectedTicketRef.current;
      if (current) {
        const updated = tData.find((t: any) => t.id === current.id);
        if (updated) setSelectedTicket(updated);
      }
    } catch (err) {
      setConnectionOk(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    const interval = setInterval(fetchData, 2000);
    return () => clearInterval(interval);
  }, [fetchData]);

  useEffect(() => {
    fetch(`${API_BASE}/topology`)
      .then(res => res.json())
      .then(data => setTopology(data))
      .catch(console.error);
  }, []);

  const handleAction = async (id: string, action: string, forceResolve = false) => {
    try {
      const opts: RequestInit = { method: 'POST' };
      if (action === 'assign') {
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify({ crew_id: 'Crew-Alpha' });
      }
      if (action === 'resolve') {
        opts.headers = { 'Content-Type': 'application/json' };
        opts.body = JSON.stringify({ force: forceResolve });
      }
      const res = await fetch(`${API_BASE}/tickets/${id}/${action}`, opts);
      if (!res.ok) {
        const err = await res.json();
        if (action === 'resolve' && !forceResolve && err.detail?.includes('poles are still dark')) {
          const confirmed = window.confirm(
            '⚠️ Telemetry sensors still show poles as dark.\n\n' +
            'If your crew has physically confirmed the repair, click OK to force-close this ticket.\n\n' +
            'The system will continue monitoring for sensor clearance.'
          );
          if (confirmed) await handleAction(id, 'resolve', true);
          return;
        }
        alert(`Error: ${err.detail}`);
        return;
      }
      await fetchData();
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
      setTimeout(() => setSimRunning(false), 5000);
    } catch (err) {
      setSimRunning(false);
    }
  };

  const displayTickets = showClosed
    ? tickets
    : tickets.filter(t => !['VERIFIED', 'CLOSED'].includes(t.state));

  const activeCount = tickets.filter(t => !['VERIFIED', 'CLOSED'].includes(t.state)).length;

  return (
    <div style={{ display: 'flex', height: '100vh', background: '#f1f5f9', color: '#0f172a', fontFamily: "'Inter', system-ui, sans-serif", overflow: 'hidden' }}>

      {/* ═══════════════════════ SIDEBAR ═══════════════════════ */}
      <div style={{ width: 380, display: 'flex', flexDirection: 'column', background: '#ffffff', borderRight: '1px solid #e2e8f0', boxShadow: '2px 0 12px rgba(0,0,0,0.06)' }}>

        {/* Header */}
        <div style={{ padding: '16px 20px', borderBottom: '1px solid #e2e8f0', background: '#ffffff' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <div style={{ width: 38, height: 38, borderRadius: 10, background: 'linear-gradient(135deg, #1d4ed8, #4f46e5)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 2px 8px rgba(29,78,216,0.3)' }}>
                <Zap size={18} color="white" />
              </div>
              <div>
                <div style={{ fontSize: 15, fontWeight: 700, letterSpacing: -0.3, color: '#0f172a', lineHeight: 1.2 }}>Propel Grid</div>
                <div style={{ fontSize: 11, color: '#94a3b8', lineHeight: 1 }}>Live Operator Console</div>
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              {/* Connection pill */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 5, padding: '4px 10px', borderRadius: 20, background: connectionOk ? '#f0fdf4' : '#fef2f2', border: `1px solid ${connectionOk ? '#bbf7d0' : '#fecaca'}` }}>
                {connectionOk ? <Wifi size={11} color="#059669" /> : <WifiOff size={11} color="#dc2626" />}
                <span style={{ fontSize: 10, color: connectionOk ? '#059669' : '#dc2626', fontWeight: 700 }}>
                  {connectionOk ? 'LIVE' : 'OFFLINE'}
                </span>
              </div>
              {/* Simulate button */}
              <button
                onClick={triggerSimulator}
                disabled={simRunning}
                style={{ padding: '6px 12px', borderRadius: 8, border: '1px solid #e2e8f0', background: simRunning ? '#f0fdf4' : '#f8fafc', color: simRunning ? '#059669' : '#475569', cursor: simRunning ? 'not-allowed' : 'pointer', display: 'flex', alignItems: 'center', gap: 5, fontSize: 11, fontWeight: 600, transition: 'all 0.2s', boxShadow: '0 1px 2px rgba(0,0,0,0.05)' }}
              >
                <Activity size={12} style={{ animation: simRunning ? 'pulse 1s ease-in-out infinite' : 'none' }} />
                {simRunning ? 'Simulating…' : 'Simulate'}
              </button>
            </div>
          </div>
          {lastUpdate && (
            <div style={{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 4, fontSize: 10, color: '#94a3b8' }}>
              <RefreshCw size={9} />
              Last updated {lastUpdate.toLocaleTimeString()}
            </div>
          )}
        </div>

        {/* Stats Row */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', borderBottom: '1px solid #e2e8f0' }}>
          {[
            { label: 'Active', value: stats?.active_tickets ?? '—', color: activeCount > 0 ? '#dc2626' : '#059669' },
            { label: 'Devices', value: stats?.devices_tracked ?? '—', color: '#2563eb' },
            { label: 'Records', value: stats?.telemetry_records ?? '—', color: '#7c3aed' },
          ].map((s, i) => (
            <div key={s.label} style={{ padding: '12px 0', textAlign: 'center', borderRight: i < 2 ? '1px solid #e2e8f0' : 'none' }}>
              <div style={{ fontSize: 20, fontWeight: 700, color: s.color, lineHeight: 1 }}>{s.value}</div>
              <div style={{ fontSize: 10, color: '#94a3b8', marginTop: 3, fontWeight: 500 }}>{s.label}</div>
            </div>
          ))}
        </div>

        {/* Tabs */}
        <div style={{ display: 'flex', borderBottom: '1px solid #e2e8f0' }}>
          {[
            { key: false, label: `Active (${activeCount})` },
            { key: true, label: `All (${tickets.length})` },
          ].map(tab => (
            <button
              key={String(tab.key)}
              onClick={() => setShowClosed(tab.key)}
              style={{ flex: 1, padding: '10px 12px', border: 'none', background: 'none', cursor: 'pointer', fontSize: 12, fontWeight: 600, color: showClosed === tab.key ? '#1d4ed8' : '#94a3b8', borderBottom: showClosed === tab.key ? '2px solid #1d4ed8' : '2px solid transparent', transition: 'all 0.15s' }}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {/* Ticket list */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '12px', display: 'flex', flexDirection: 'column', gap: 8, background: '#f8fafc' }}>
          {displayTickets.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '48px 20px', color: '#cbd5e1' }}>
              <Zap size={36} style={{ margin: '0 auto 12px', display: 'block', opacity: 0.3 }} />
              <div style={{ fontSize: 13, fontWeight: 600, color: '#94a3b8' }}>Grid operating normally</div>
              <div style={{ fontSize: 11, marginTop: 4, color: '#cbd5e1' }}>No active incidents detected</div>
            </div>
          ) : (
            displayTickets.map(t => {
              const cfg = STATE_CONFIG[t.state] || STATE_CONFIG.DETECTED;
              const isSelected = selectedTicket?.id === t.id;
              return (
                <div
                  key={t.id}
                  onClick={() => setSelectedTicket(isSelected ? null : t)}
                  style={{
                    padding: '13px 14px',
                    borderRadius: 10,
                    border: `1.5px solid ${isSelected ? cfg.color : '#e2e8f0'}`,
                    background: isSelected ? cfg.bg : '#ffffff',
                    cursor: 'pointer',
                    transition: 'all 0.15s ease',
                    boxShadow: isSelected ? `0 0 0 3px ${cfg.border}` : '0 1px 3px rgba(0,0,0,0.05)',
                    opacity: ['VERIFIED', 'CLOSED'].includes(t.state) ? 0.6 : 1,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 6 }}>
                    <span style={{ fontSize: 12, fontWeight: 700, flex: 1, paddingRight: 8, color: '#0f172a', lineHeight: 1.3 }}>
                      {t.type} Fault: {t.target}
                    </span>
                    <span style={{
                      fontSize: 9, padding: '2px 8px', borderRadius: 20, whiteSpace: 'nowrap',
                      background: cfg.bg, color: cfg.color, border: `1px solid ${cfg.border}`,
                      fontWeight: 700, letterSpacing: 0.5,
                    }}>
                      {cfg.label.toUpperCase()}
                    </span>
                  </div>
                  <div style={{ fontSize: 11, color: '#64748b', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden', lineHeight: 1.5, marginBottom: 8 }}>
                    {t.summary}
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 12, fontSize: 10, color: '#94a3b8' }}>
                    <span style={{ display: 'flex', alignItems: 'center', gap: 3 }}>
                      <Users size={9} />{(t.affected_poles * 4).toLocaleString()} HHs
                    </span>
                    <span style={{ display: 'flex', alignItems: 'center', gap: 3 }}>
                      <BarChart3 size={9} />{(t.confidence * 100).toFixed(0)}% conf.
                    </span>
                    {t.crew_id && (
                      <span style={{ display: 'flex', alignItems: 'center', gap: 3, color: '#7c3aed' }}>
                        <Wrench size={9} />{t.crew_id}
                      </span>
                    )}
                    <ChevronRight size={10} style={{ marginLeft: 'auto', opacity: 0.3 }} />
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* ═══════════════════════ MAP + DETAIL ═══════════════════════ */}
      <div style={{ flex: 1, position: 'relative' }}>
        <MapComponent tickets={tickets} topology={topology} onSelectTicket={setSelectedTicket} selectedTicket={selectedTicket} />

        {/* ═══ DETAIL PANEL ═══ */}
        {selectedTicket && (() => {
          const cfg = STATE_CONFIG[selectedTicket.state] || STATE_CONFIG.DETECTED;
          return (
            <div style={{
              position: 'absolute', top: 16, right: 16, bottom: 16, width: 370,
              background: '#ffffff',
              border: '1px solid #e2e8f0',
              borderRadius: 16,
              boxShadow: '0 8px 40px rgba(0,0,0,0.12)',
              display: 'flex', flexDirection: 'column', overflow: 'hidden', zIndex: 1000,
              animation: 'slideIn 0.2s ease',
            }}>
              {/* Panel header */}
              <div style={{ padding: '16px 18px', borderBottom: '1px solid #e2e8f0', background: cfg.bg }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
                  <div style={{ flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                      <span style={{
                        fontSize: 9, padding: '3px 10px', borderRadius: 20,
                        background: '#ffffff', color: cfg.color, border: `1px solid ${cfg.border}`,
                        fontWeight: 700, letterSpacing: 0.8, boxShadow: '0 1px 3px rgba(0,0,0,0.06)',
                      }}>
                        {cfg.label.toUpperCase()}
                      </span>
                      <span style={{ fontSize: 9, color: '#64748b', display: 'flex', alignItems: 'center', gap: 3 }}>
                        {selectedTicket.confidence === 1 ? (
                          <><ShieldCheck size={10} color="#059669" /><span style={{ color: '#059669' }}>High Confidence</span></>
                        ) : (
                          <><ShieldCheck size={10} color="#d97706" /><span style={{ color: '#d97706' }}>Medium (Inferred)</span></>
                        )}
                      </span>
                    </div>
                    <h2 style={{ margin: 0, fontSize: 16, fontWeight: 700, color: '#0f172a', lineHeight: 1.3 }}>
                      {selectedTicket.type} Fault
                    </h2>
                    <div style={{ fontSize: 12, color: '#64748b', marginTop: 2, display: 'flex', alignItems: 'center', gap: 4 }}>
                      <MapPin size={11} />{selectedTicket.target}
                    </div>
                  </div>
                  <button
                    onClick={() => setSelectedTicket(null)}
                    style={{ padding: 6, borderRadius: 8, border: '1px solid #e2e8f0', background: '#ffffff', cursor: 'pointer', color: '#94a3b8', display: 'flex', marginLeft: 8, boxShadow: '0 1px 2px rgba(0,0,0,0.05)' }}
                  >
                    <X size={14} />
                  </button>
                </div>

                {/* Metrics */}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, marginTop: 14 }}>
                  {[
                    { label: 'Affected HHs', value: (selectedTicket.affected_poles * 4).toLocaleString() },
                    { label: 'Poles Down', value: selectedTicket.affected_poles },
                    { label: 'Confidence', value: `${(selectedTicket.confidence * 100).toFixed(0)}%` },
                  ].map(m => (
                    <div key={m.label} style={{ padding: '8px 10px', background: '#ffffff', borderRadius: 8, border: '1px solid #e2e8f0', textAlign: 'center', boxShadow: '0 1px 2px rgba(0,0,0,0.04)' }}>
                      <div style={{ fontSize: 15, fontWeight: 700, color: '#0f172a' }}>{m.value}</div>
                      <div style={{ fontSize: 9, color: '#94a3b8', marginTop: 2 }}>{m.label}</div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Body */}
              <div style={{ flex: 1, overflowY: 'auto', padding: '16px 18px', background: '#f8fafc' }}>
                {/* Summary */}
                <div style={{ padding: '12px 14px', background: '#ffffff', borderRadius: 10, border: '1px solid #e2e8f0', fontSize: 12, color: '#475569', lineHeight: 1.7, marginBottom: 20, boxShadow: '0 1px 3px rgba(0,0,0,0.04)' }}>
                  {selectedTicket.summary}
                </div>

                {/* Location */}
                <div style={{ marginBottom: 20 }}>
                  <div style={{ fontSize: 9, fontWeight: 700, color: '#94a3b8', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 10 }}>Fault Location</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {[
                      { label: 'Live Side (Parent)', value: selectedTicket.parent, ok: true },
                      { label: 'Dark Side (Child)', value: selectedTicket.child || selectedTicket.target, ok: false },
                    ].map(l => (
                      <div key={l.label} style={{ display: 'flex', justifyContent: 'space-between', padding: '8px 12px', background: '#ffffff', borderRadius: 8, border: '1px solid #e2e8f0', boxShadow: '0 1px 2px rgba(0,0,0,0.04)' }}>
                        <span style={{ fontSize: 11, color: '#64748b' }}>{l.label}</span>
                        <span style={{ fontSize: 11, fontWeight: 700, color: l.ok ? '#059669' : '#dc2626', fontFamily: 'monospace' }}>{l.value}</span>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Timeline */}
                <div>
                  <div style={{ fontSize: 9, fontWeight: 700, color: '#94a3b8', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 12 }}>Ticket Timeline</div>
                  <div style={{ position: 'relative', paddingLeft: 20 }}>
                    <div style={{ position: 'absolute', left: 5, top: 0, bottom: 0, width: 1.5, background: '#e2e8f0' }} />
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                      {selectedTicket.history?.map((h: any, i: number) => {
                        const hcfg = STATE_CONFIG[h.state];
                        return (
                          <div key={i} style={{ position: 'relative' }}>
                            <div style={{
                              position: 'absolute', left: -19, top: 3, width: 10, height: 10, borderRadius: '50%',
                              background: hcfg?.color || '#94a3b8',
                              border: '2px solid #ffffff',
                              boxShadow: `0 0 0 2px ${hcfg?.border || '#e2e8f0'}`,
                            }} />
                            <div style={{ fontSize: 9, color: '#94a3b8', marginBottom: 2 }}>
                              {new Date(h.timestamp * 1000).toLocaleTimeString()} • {h.actor}
                            </div>
                            <div style={{ fontSize: 12, fontWeight: 700, color: hcfg?.color || '#475569' }}>{h.state}</div>
                            <div style={{ fontSize: 11, color: '#64748b', marginTop: 1, lineHeight: 1.5 }}>{h.message}</div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>
              </div>

              {/* Action bar */}
              <div style={{ padding: '14px 18px', borderTop: '1px solid #e2e8f0', background: '#ffffff', display: 'flex', gap: 8 }}>
                {selectedTicket.state === 'DETECTED' && (
                  <button
                    onClick={() => handleAction(selectedTicket.id, 'acknowledge')}
                    style={{ flex: 1, padding: '10px 0', background: 'linear-gradient(135deg, #1d4ed8, #2563eb)', border: 'none', borderRadius: 10, color: 'white', fontSize: 12, fontWeight: 700, cursor: 'pointer', boxShadow: '0 2px 8px rgba(37,99,235,0.35)', transition: 'opacity 0.15s' }}
                    onMouseEnter={e => (e.currentTarget.style.opacity = '0.88')}
                    onMouseLeave={e => (e.currentTarget.style.opacity = '1')}
                  >
                    Acknowledge
                  </button>
                )}
                {['DETECTED', 'ACKNOWLEDGED'].includes(selectedTicket.state) && (
                  <button
                    onClick={() => handleAction(selectedTicket.id, 'assign')}
                    style={{ flex: 1, padding: '10px 0', background: 'linear-gradient(135deg, #6d28d9, #7c3aed)', border: 'none', borderRadius: 10, color: 'white', fontSize: 12, fontWeight: 700, cursor: 'pointer', boxShadow: '0 2px 8px rgba(124,58,237,0.35)', transition: 'opacity 0.15s' }}
                    onMouseEnter={e => (e.currentTarget.style.opacity = '0.88')}
                    onMouseLeave={e => (e.currentTarget.style.opacity = '1')}
                  >
                    Dispatch Crew
                  </button>
                )}
                {selectedTicket.state === 'CREW_ASSIGNED' && (
                  <button
                    onClick={() => handleAction(selectedTicket.id, 'resolve')}
                    style={{ flex: 1, padding: '10px 0', background: 'linear-gradient(135deg, #047857, #059669)', border: 'none', borderRadius: 10, color: 'white', fontSize: 12, fontWeight: 700, cursor: 'pointer', boxShadow: '0 2px 8px rgba(5,150,105,0.35)', transition: 'opacity 0.15s' }}
                    onMouseEnter={e => (e.currentTarget.style.opacity = '0.88')}
                    onMouseLeave={e => (e.currentTarget.style.opacity = '1')}
                  >
                    Mark Resolved
                  </button>
                )}
                {['RESOLVED', 'VERIFIED', 'CLOSED'].includes(selectedTicket.state) && (
                  <div style={{ flex: 1, padding: '10px 0', background: '#f0fdf4', border: '1px solid #bbf7d0', borderRadius: 10, color: '#059669', fontSize: 12, fontWeight: 700, textAlign: 'center' }}>
                    ✓ Ticket Resolved
                  </div>
                )}
              </div>
            </div>
          );
        })()}
      </div>

      <style jsx global>{`
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
        * { box-sizing: border-box; }
        body { margin: 0; background: #f1f5f9; }
        @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.4; } }
        @keyframes slideIn { from { opacity: 0; transform: translateX(16px); } to { opacity: 1; transform: translateX(0); } }
        ::-webkit-scrollbar { width: 5px; }
        ::-webkit-scrollbar-track { background: #f1f5f9; }
        ::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 3px; }
        ::-webkit-scrollbar-thumb:hover { background: #94a3b8; }
      `}</style>
    </div>
  );
}
