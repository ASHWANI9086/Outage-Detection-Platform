'use client';

import { MapContainer, TileLayer, Marker, Popup, CircleMarker, useMap } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import { useEffect, useMemo } from 'react';

// Fix leaflet default icon paths (broken by webpack)
delete (L.Icon.Default.prototype as any)._getIconUrl;
L.Icon.Default.mergeOptions({
  iconRetinaUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon-2x.png',
  iconUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-icon.png',
  shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-shadow.png',
});

const STATE_COLORS: Record<string, string> = {
  DETECTED:     '#ef4444',
  ACKNOWLEDGED: '#3b82f6',
  CREW_ASSIGNED:'#a855f7',
  RESOLVED:     '#10b981',
  VERIFIED:     '#64748b',
  CLOSED:       '#475569',
};

/**
 * Creates a pulsing SVG-based incident icon.
 * Uses a glowing dot with a ring for active states.
 */
const createIncidentIcon = (state: string, isSelected: boolean) => {
  const color = STATE_COLORS[state] || '#ef4444';
  const isActive = !['VERIFIED', 'CLOSED'].includes(state);
  const size = isSelected ? 22 : 18;
  const pulse = isActive ? `
    <circle cx="9" cy="9" r="9" fill="${color}" opacity="0.15">
      <animate attributeName="r" values="9;14;9" dur="2s" repeatCount="indefinite"/>
      <animate attributeName="opacity" values="0.15;0;0.15" dur="2s" repeatCount="indefinite"/>
    </circle>
  ` : '';

  return L.divIcon({
    className: '',
    html: `
      <svg width="${size}" height="${size}" viewBox="0 0 18 18" xmlns="http://www.w3.org/2000/svg" style="overflow:visible">
        ${pulse}
        <circle cx="9" cy="9" r="6" fill="${color}" opacity="0.25"/>
        <circle cx="9" cy="9" r="4" fill="${color}"/>
        <circle cx="9" cy="9" r="${isSelected ? 4 : 3}" fill="${color}" stroke="white" stroke-width="${isSelected ? 2.5 : 2}"/>
      </svg>
    `,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
    popupAnchor: [0, -size / 2],
  });
};

/** Creates a small DT icon */
const createDtIcon = () => L.divIcon({
  className: '',
  html: `<div style="width:8px;height:8px;background:#f59e0b;border:1.5px solid #ffffff;border-radius:2px;box-shadow:0 1px 4px rgba(245,158,11,0.5)"></div>`,
  iconSize: [8, 8],
  iconAnchor: [4, 4],
});

function MapRecenter({ center }: { center: [number, number] }) {
  const map = useMap();
  useEffect(() => {
    if (center && center[0] !== 0 && center[1] !== 0) {
      map.setView(center, map.getZoom());
    }
  }, [center, map]);
  return null;
}

export default function MapComponent({ tickets = [], topology, onSelectTicket, selectedTicket }: any) {
  // Center map on first pole or default Bangalore
  const center: [number, number] = useMemo(() => {
    if (topology?.poles?.length > 0) {
      return [topology.poles[0].lat, topology.poles[0].lng];
    }
    return [12.971, 77.594];
  }, [topology]);

  // Build incident markers with proper coordinates
  const incidentMarkers = useMemo(() => {
    if (!topology) return [];

    return (tickets || [])
      .filter((t: any) => t.state !== 'VERIFIED' && t.state !== 'CLOSED')
      .map((t: any) => {
        let lat = 0, lng = 0;

        if (t.type === 'FEEDER') {
          // Use first DT of this feeder
          const dt = topology.transformers?.find((d: any) => d.feeder_id === t.target);
          if (dt) { lat = dt.lat; lng = dt.lng; }
        } else if (t.type === 'DT') {
          const dt = topology.transformers?.find((d: any) => d.id === t.target);
          if (dt) { lat = dt.lat; lng = dt.lng; }
        } else {
          // SPAN: use parent pole (the live side of the span)
          const parentId = t.parent;
          const pole = topology.poles?.find((p: any) => p.id === parentId);
          if (pole) { lat = pole.lat; lng = pole.lng; }
          else {
            // Fallback: find by target field
            const childPole = topology.poles?.find((p: any) => p.id === t.target?.split('-')[0]);
            if (childPole) { lat = childPole.lat; lng = childPole.lng; }
          }
        }

        if (lat === 0 && lng === 0) return null;

        const isSelected = selectedTicket?.id === t.id;

        return (
          <Marker
            key={t.id}
            position={[lat, lng]}
            icon={createIncidentIcon(t.state, isSelected)}
            zIndexOffset={isSelected ? 1000 : 0}
            eventHandlers={{
              click: () => onSelectTicket(isSelected ? null : t)
            }}
          >
            <Popup>
              <div style={{ fontFamily: 'Inter, system-ui, sans-serif', minWidth: 180 }}>
                <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 4 }}>{t.type} Fault</div>
                <div style={{ fontSize: 11, color: '#64748b', marginBottom: 8 }}>{t.target}</div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <span style={{
                    fontSize: 9, padding: '2px 8px', borderRadius: 20, fontWeight: 700,
                    background: `${STATE_COLORS[t.state]}20`, color: STATE_COLORS[t.state],
                    border: `1px solid ${STATE_COLORS[t.state]}50`,
                  }}>
                    {t.state}
                  </span>
                  <span style={{ fontSize: 10, color: '#64748b', alignSelf: 'center' }}>
                    {(t.affected_poles * 4).toLocaleString()} households
                  </span>
                </div>
              </div>
            </Popup>
          </Marker>
        );
      })
      .filter(Boolean);
  }, [tickets, topology, onSelectTicket, selectedTicket]);

  // Build DT markers
  const dtMarkers = useMemo(() => {
    if (!topology?.transformers) return [];
    return topology.transformers.map((dt: any) => (
      <Marker
        key={`dt-${dt.id}`}
        position={[dt.lat, dt.lng]}
        icon={createDtIcon()}
        interactive={false}
      />
    ));
  }, [topology]);

  return (
    <div style={{ width: '100%', height: '100%', position: 'relative' }}>
      <MapContainer
        center={center}
        zoom={14}
        style={{ height: '100%', width: '100%', background: '#f1f5f9' }}
        zoomControl={true}
      >
        <MapRecenter center={center} />

        {/* Light tile layer — CartoDB Positron */}
        <TileLayer
          url="https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png"
          attribution='&copy; <a href="https://carto.com/">CartoDB</a>'
          maxZoom={20}
        />

        {/* Grid poles — subtle blue dots */}
        {topology?.poles?.map((p: any) => (
          <CircleMarker
            key={`p-${p.id}`}
            center={[p.lat, p.lng]}
            radius={1.5}
            pathOptions={{ color: '#93c5fd', fillColor: '#3b82f6', fillOpacity: 0.5, weight: 0 }}
            interactive={false}
          />
        ))}

        {/* DT markers */}
        {dtMarkers}

        {/* Incident markers (on top) */}
        {incidentMarkers}
      </MapContainer>

      {/* Map legend */}
      <div style={{
        position: 'absolute', bottom: 24, left: 16, zIndex: 999,
        background: '#ffffff',
        border: '1px solid #e2e8f0',
        borderRadius: 10,
        boxShadow: '0 4px 16px rgba(0,0,0,0.1)',
        padding: '10px 14px', color: '#0f172a',
        fontFamily: 'Inter, system-ui, sans-serif',
      }}>
        <div style={{ fontSize: 9, fontWeight: 700, color: '#94a3b8', letterSpacing: 1, textTransform: 'uppercase', marginBottom: 8 }}>
          Legend
        </div>
        {[
          { color: '#3b82f6', label: 'Grid Poles', shape: 'circle' },
          { color: '#f59e0b', label: 'Transformers', shape: 'square' },
          { color: '#dc2626', label: 'Detected Fault', shape: 'dot' },
          { color: '#2563eb', label: 'Acknowledged', shape: 'dot' },
          { color: '#7c3aed', label: 'Crew Assigned', shape: 'dot' },
          { color: '#059669', label: 'Resolved', shape: 'dot' },
        ].map(item => (
          <div key={item.label} style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 5 }}>
            {item.shape === 'circle'
              ? <div style={{ width: 6, height: 6, borderRadius: '50%', background: item.color, opacity: 0.7 }} />
              : item.shape === 'square'
              ? <div style={{ width: 6, height: 6, borderRadius: 1, background: item.color }} />
              : <div style={{ width: 8, height: 8, borderRadius: '50%', background: item.color, boxShadow: `0 0 5px ${item.color}60` }} />
            }
            <span style={{ fontSize: 10, color: '#475569' }}>{item.label}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
