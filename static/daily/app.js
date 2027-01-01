const byId = (id) => document.getElementById(id);
const api = async (path, payload) => {
  const options = payload === undefined ? { cache: "no-store" } : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
};

function distance(meters) {
  const value = Number(meters) || 0;
  return value >= 1000 ? `${(value / 1000).toFixed(2)} km` : `${Math.round(value)} m`;
}

function duration(seconds) {
  const value = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const remainder = value % 60;
  if (hours) return `${hours} h ${minutes} min`;
  if (minutes) return `${minutes} min ${remainder} s`;
  return `${remainder} s`;
}

function localTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("es-AR", {
    timeZone: "America/Argentina/Buenos_Aires",
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

function renderJournal(entries) {
  const target = byId("journal");
  target.replaceChildren();
  if (!entries || !entries.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "Aún no hay paradas registradas. El diario se crea cuando la caminata llega a un descanso.";
    target.append(empty);
    return;
  }
  [...entries].reverse().forEach((entry) => {
    const block = document.createElement("article");
    block.className = "entry";
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = `${entry.date} · parada ${entry.stop_number} · ${localTime(entry.timestamp)} · ${entry.source}`;
    block.append(meta);
    if (entry.image) {
      const image = document.createElement("img");
      image.className = "journal-map";
      image.src = entry.image;
      image.alt = `Vista en la parada ${entry.stop_number}`;
      image.loading = "lazy";
      block.append(image);
    }
    const text = document.createElement("p");
    text.textContent = entry.text;
    block.append(text);
    if (entry.street_view_url) {
      const link = document.createElement("a");
      link.href = entry.street_view_url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "Abrir Street View";
      block.append(link);
    }
    target.append(block);
  });
}

function renderHistory(state) {
  const lines = [];
  for (const leg of state.route_history || []) {
    const prefix = leg.completed ? "HECHA" : "PARCIAL";
    lines.push(`${prefix} ${leg.date}  ${distance(leg.distance_walked_m)} caminados  rumbo ${Number(leg.bearing_degrees).toFixed(1)}°  → ${leg.destination.label}`);
  }
  const current = state.current_leg;
  if (current) {
    lines.push(`HOY ${current.date}  ${distance(current.route.distance_m)} previstos  rumbo ${Number(current.bearing_degrees).toFixed(1)}°  → ${current.destination.label}`);
  }
  const routeHistoryEl = byId("route-history");
  if (routeHistoryEl) routeHistoryEl.textContent = lines.length ? lines.join("\n") : "Aún no hay historial de rutas.";
}

function renderSettings(state) {
  const el = byId("settings");
  if (!el) return;
  const s = state.settings || {};
  const pace = Number(s.pace_seconds_per_100m) || 90;
  const blockMin = Number(s.walk_block_minutes) || 45;
  const km = (blockMin * 60 / pace * 100 / 1000).toFixed(0);
  const rest = Number(s.rest_delay_minutes) || 30;
  const night = `${String(s.nightly_rest_start_hour).padStart(2, "0")}:00–${String(s.nightly_rest_end_hour).padStart(2, "0")}:00`;
  el.textContent = `Paradas cada ${km} km · Descanso ${rest} min · Descanso nocturno ${night} · Ritmo ${pace} s/100 m · `;
}

const WALK_FRAMES = [
  [
    "      ##",
    "     ####",
    "     ####",
    "      ##",
    "  ##########",
    "  ##       ##",
    "  ##       ##",
    "  ##########",
    "     ##  ##",
    "    ##   ##",
  ].join("\n"),
  [
    "      ##",
    "     ####",
    "     ####",
    "      ##",
    "  ##########",
    "  ##       ##",
    "  ##       ##",
    "  ##########",
    "   ##    ##",
    "  ##     ##",
  ].join("\n"),
];
const REST_FRAMES = [
  [
    "      ##",
    "     ####",
    "     ####",
    "      ##",
    "  ##########",
    "  ##  ##   ##",
    "  ##  ##   ##",
    "  ##########",
    "     ######",
    "    ##    ##",
  ].join("\n"),
];
const SLEEP_FRAMES = [
  [
    "        zZ",
    "  ##",
    " ####",
    " ####",
    "  ##",
    "  ##########",
    "  ##       ##",
    "  ##########",
    "     ## ##",
  ].join("\n"),
];
let walkerFrames = [""];
let walkerFrame = 0;
function drawWalkerFrame() {
  const el = byId("walker-anim");
  if (el) el.textContent = walkerFrames[walkerFrame % walkerFrames.length];
}
function renderWalker(status) {
  if (!status) { walkerFrames = [""]; walkerFrame = 0; drawWalkerFrame(); return; }
  if (status.completed) { walkerFrames = ["   🏁 LLEGADA"]; }
  else if (status.resting_reason === "nightly") { walkerFrames = SLEEP_FRAMES; }
  else if (status.resting_now) { walkerFrames = REST_FRAMES; }
  else { walkerFrames = WALK_FRAMES; }
  walkerFrame = 0;
  drawWalkerFrame();
}

function renderState(state) {
  const notice = byId("notice");
  if (notice) notice.textContent = state.generation_error || "";
  byId("retry-route").hidden = !state.generation_error;
  const leg = state.current_leg;
  const status = state.status;
  const position = state.current_position || [state.origin.lon, state.origin.lat];
  const lines = [
    `Fecha: ${state.today} (Buenos Aires)`,
    `Coordenadas: ${Number(position[1]).toFixed(5)}, ${Number(position[0]).toFixed(5)}`,
  ];
  if (leg && status) {
    let mode;
    if (status.completed) mode = "Llegada";
    else if (status.resting_reason === "nightly") mode = "Descanso nocturno";
    else if (status.resting_now) mode = "Descanso diario";
    else mode = "Caminando";
    lines.push(`Estado: ${mode}`);
    lines.push(`Yendo a: ${leg.destination.label}`);
    lines.push(`Ruta de hoy: ${distance(leg.route.distance_m)} · desvío de red ${Math.round(leg.snap_distance_m)} m`);
    const percent = Number(status.progress_percent || 0);
    const pct = Math.max(0, Math.min(100, percent));
    const width = 20;
    const filled = Math.round(pct / 100 * width);
    const bar = "[" + "█".repeat(filled) + "░".repeat(width - filled) + "]";
    lines.push(`Progreso: ${bar} ${pct.toFixed(0)}% · ${distance(status.distance_m)} caminados / ${distance(status.remaining_distance_m)} restantes`);
    lines.push(`Próximo descanso: ${status.next_rest_distance_m ? distance(status.next_rest_distance_m) : "—"}`);
    lines.push(`ETA: ${localTime(status.estimated_arrival_at)}`);
    const step = Number.isInteger(status.current_step_index) ? leg.route.steps[status.current_step_index] : null;
    if (step && !status.completed) lines.push(`Siguiente: ${step.instruction} (${distance(step.distance_m)})`);
  } else if (state.generation_error) {
    lines.push("El destino de hoy está esperando una ruta peatonal válida.");
  }
  byId("current-position").textContent = lines.join("\n");
  renderWalker(status);
  const mapEl = byId("location-map");
  if (mapEl && position && Number.isFinite(position[0]) && Number.isFinite(position[1])) {
    const lat = Number(position[1]), lon = Number(position[0]);
    const d = 0.012;
    const bbox = `${(lon - d).toFixed(5)},${(lat - d * 0.8).toFixed(5)},${(lon + d).toFixed(5)},${(lat + d * 0.8).toFixed(5)}`;
    mapEl.src = `https://www.openstreetmap.org/export/embed.html?bbox=${bbox}&layer=mapnik&marker=${lat.toFixed(5)},${lon.toFixed(5)}`;
  }
  renderHistory(state);
  const stats = state.stats || {};
  byId("stats").textContent = [
    `Distancia recorrida: ${distance(stats.distance_m)}`,
    `Tiempo caminando: ${duration(stats.walking_seconds)}`,
    `Tiempo de descanso: ${duration(stats.rest_seconds)}`,
    `Tiempo total simulado: ${duration(stats.elapsed_seconds)}`,
    `Rutas diarias: ${stats.route_count || 0}`,
  ].join("\n");
  renderSettings(state);
  renderJournal(state.journal || []);
}

async function refresh() {
  try {
    renderState(await api("/api/state"));
  } catch (error) {
    const notice = byId("notice");
    if (notice) notice.textContent = error.message;
  }
}

byId("retry-route").addEventListener("click", async () => {
  const button = byId("retry-route");
  button.disabled = true;
  try {
    renderState(await api("/api/retry-route", {}));
  } catch (error) {
    const notice = byId("notice");
    if (notice) notice.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

refresh();
window.setInterval(refresh, 300_000);
window.setInterval(() => { walkerFrame += 1; drawWalkerFrame(); }, 600);
