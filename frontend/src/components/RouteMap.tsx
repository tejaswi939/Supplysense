import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { useEffect, useRef, useState } from "react";

const TILES: string = import.meta.env.VITE_TILE_URL ?? "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const KEEP = "supplysense.streets";
export interface Place {
  lat: number;
  lon: number;
  label: string; // in the marker
  name: string;
}

/** The stops in driving order. Streets come from OpenStreetMap, which then sees the area looked at: only on request. */
export default function RouteMap({ start, stops }: { start: Place; stops: Place[] }) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const [streets, setStreets] = useState(() => localStorage.getItem(KEEP) === "yes");
  const key = JSON.stringify([start, stops]);
  useEffect(() => {
    const [from, to] = JSON.parse(key) as [Place, Place[]];
    const m = L.map(box.current!, { scrollWheelZoom: false, attributionControl: true });
    m.attributionControl.setPrefix(false);
    const at = (p: Place): L.LatLngTuple => [p.lat, p.lon];
    L.polyline([from, ...to, from].map(at), { color: "#12594c", weight: 3, dashArray: "6 6" }).addTo(m);
    for (const p of [...to].reverse().concat(from)) {
      const icon = document.createElement("span"); // names are data: set as text, never as HTML
      icon.className = `flex size-7 items-center justify-center rounded-full border-2 border-white text-xs font-semibold text-white ${p === from ? "bg-ink" : "bg-brand"}`;
      icon.textContent = p.label;
      const tip = document.createElement("span");
      tip.textContent = p.name;
      L.marker(at(p), { icon: L.divIcon({ html: icon, className: "", iconSize: [28, 28] }), alt: p.name, title: p.name }).bindPopup(tip).addTo(m);
    }
    m.fitBounds(L.latLngBounds([from, ...to].map(at)), { padding: [32, 32], maxZoom: 15, animate: false });
    map.current = m;
    return () => {
      m.remove();
      map.current = null;
    };
  }, [key]);
  useEffect(() => {
    if (!streets || !map.current) return;
    const layer = L.tileLayer(TILES, { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map.current);
    return () => void layer.remove();
  }, [streets, key]);
  const toggle = () => {
    localStorage.setItem(KEEP, streets ? "no" : "yes");
    setStreets(!streets);
  };
  return (
    <section aria-label="Map" className="card mb-6 overflow-hidden">
      <div ref={box} className="isolate h-80 bg-canvas!" />
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-3 text-sm">
        <p className="text-muted">The lines show the order of the stops, not the streets.</p>
        <button type="button" className="btn-plain" onClick={toggle}>{streets ? "Hide streets" : "Show streets"}</button>
        {!streets && <p className="w-full text-xs text-muted">Streets are loaded from OpenStreetMap over the internet, which then learns the area you look at.</p>}
      </div>
    </section>
  );
}
