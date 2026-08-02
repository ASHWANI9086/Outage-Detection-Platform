'use client';

import { MapContainer, TileLayer, Marker, Popup, CircleMarker, useMap } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';
import L from 'leaflet';
import { useEffect, useMemo } from 'react';

// Create a custom CSS marker for incidents to avoid missing image assets
const createIncidentIcon = (state: string) => {
  let color = '#ef4444'; // Red default (DETECTED)
  if (state === 'ACKNOWLEDGED') color = '#3b82f6'; // Blue
  else if (state === 'CREW_ASSIGNED') color = '#a855f7'; // Purple
  else if (state === 'RESOLVED') color = '#10b981'; // Green
  else if (state === 'VERIFIED' || state === 'CLOSED') color = '#64748b'; // Gray

  return L.divIcon({
    className: 'custom-icon',
    html: `<div style="background-color: ${color}; width: 16px; height: 16px; border-radius: 50%; border: 2px solid white; box-shadow: 0 0 10px ${color};"></div>`,
    iconSize: [16, 16],
    iconAnchor: [8, 8]
  });
};

function MapRecenter({ center }: { center: [number, number] }) {
  const map = useMap();
  useEffect(() => {
    if (center && center[0] !== 0 && center[1] !== 0) {
      map.setView(center, map.getZoom());
    }
  }, [center, map]);
  return null;
}

export default function MapComponent({ tickets = [], topology, onSelectTicket }: any) {
  // Center map on average of all poles, or default Bangalore grid location
  const center: [number, number] = useMemo(() => {
    if (topology?.poles?.length > 0) {
      return [topology.poles[0].lat, topology.poles[0].lng];
    }
    return [13.0001, 77.6125];
  }, [topology]);

  // Compute incident locations based on topology
  const incidentMarkers = useMemo(() => {
    if (!topology?.poles) return [];
    
    return (tickets || []).filter((t: any) => t.state !== 'VERIFIED' && t.state !== 'CLOSED').map((t: any) => {
      // Find coordinates for the parent or child node of the fault
      let lat = 0, lng = 0;
      
      if (t.type === 'FEEDER') {
        const dt = topology.transformers?.find((d: any) => d.feeder_id === t.target);
        if (dt) { lat = dt.lat; lng = dt.lng; }
      } else if (t.type === 'DT') {
        const dt = topology.transformers?.find((d: any) => d.id === t.target);
        if (dt) { lat = dt.lat; lng = dt.lng; }
      } else {
        // SPAN
        const pole = topology.poles?.find((p: any) => p.id === t.parent);
        if (pole) { lat = pole.lat; lng = pole.lng; }
      }
      
      if (lat === 0) return null; // Couldn't find coords
      
      return (
        <Marker 
          key={t.id} 
          position={[lat, lng]} 
          icon={createIncidentIcon(t.state)}
          eventHandlers={{
            click: () => onSelectTicket(t)
          }}
        >
          <Popup>
            <div className="text-slate-800">
              <strong className="block text-sm">{t.type} Fault: {t.target}</strong>
              <span className="text-xs text-slate-500">Status: {t.state}</span>
            </div>
          </Popup>
        </Marker>
      );
    }).filter(Boolean);
  }, [tickets, topology, onSelectTicket]);

  return (
    <div className="w-full h-full bg-surface border-l border-slate-700 relative z-0">
      <MapContainer 
        center={center} 
        zoom={14} 
        style={{ height: '100%', width: '100%', background: '#0f172a' }}
        zoomControl={false}
      >
        <MapRecenter center={center} />
        <TileLayer
          url="https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png"
          attribution='&copy; <a href="https://carto.com/">CartoDB</a>'
        />
        
        {/* Plot actual grid nodes faintly */}
        {topology?.poles?.map((p: any) => (
          <CircleMarker 
            key={`p-${p.id}`} 
            center={[p.lat, p.lng]} 
            radius={2} 
            color="#334155" 
            fillOpacity={0.8}
            interactive={false}
          />
        ))}

        {incidentMarkers}
      </MapContainer>
    </div>
  );
}
