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
  if (minutes) return `${minutes} min ${remainder} sec`;
  return `${remainder} sec`;
}

function localTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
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
    empty.textContent = "No rest stops logged yet. The journal is created when the walker reaches a rest interval.";
    target.append(empty);
    return;
  }
  [...entries].reverse().forEach((entry) => {
    const block = document.createElement("article");
    block.className = "entry";
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = `${entry.date} · stop ${entry.stop_number} · ${localTime(entry.timestamp)} · ${entry.source}`;
    const text = document.createElement("p");
    text.textContent = entry.text;
    block.append(meta, text);
    target.append(block);
  });
}

function renderHistory(state) {
  const lines = [];
  for (const leg of state.route_history || []) {
    const prefix = leg.completed ? "DONE" : "PARTIAL";
    lines.push(`${prefix} ${leg.date}  ${distance(leg.distance_walked_m)} walked  bearing ${Number(leg.bearing_degrees).toFixed(1)}°  → ${leg.destination.label}`);
  }
  const current = state.current_leg;
  if (current) {
    lines.push(`TODAY ${current.date}  ${distance(current.route.distance_m)} planned  bearing ${Number(current.bearing_degrees).toFixed(1)}°  → ${current.destination.label}`);
  }
  byId("route-history").textContent = lines.length ? lines.join("\n") : "No route history yet.";
}

function renderState(state) {
  byId("connection-state").textContent = state.generation_error ? "ROUTE SERVICE UNAVAILABLE" : "CONNECTED · SHARED VIRTUAL WALKER";
  byId("notice").textContent = state.generation_error || "Position and stats update every five minutes; a new daily leg is generated on the first visit of the Buenos Aires day.";
  byId("retry-route").hidden = !state.generation_error;
  const leg = state.current_leg;
  const status = state.status;
  const position = state.current_position || [state.origin.lon, state.origin.lat];
  const lines = [
    `Date: ${state.today} (Buenos Aires)`,
    `Coordinates: ${Number(position[1]).toFixed(5)}, ${Number(position[0]).toFixed(5)}`,
  ];
  if (leg && status) {
    const mode = status.completed ? "ARRIVED" : status.resting_now ? "RESTING" : "WALKING";
    lines.push(`State: ${mode}`);
    lines.push(`Bearing today: ${Number(leg.bearing_degrees).toFixed(1)}°`);
    lines.push(`Destination: ${leg.destination.label}`);
    lines.push(`Today's route: ${distance(leg.route.distance_m)}; snap offset ${Math.round(leg.snap_distance_m)} m`);
    lines.push(`Progress: ${distance(status.distance_m)} walked / ${distance(status.remaining_distance_m)} remaining`);
    lines.push(`ETA: ${localTime(status.estimated_arrival_at)}`);
    const step = Number.isInteger(status.current_step_index) ? leg.route.steps[status.current_step_index] : null;
    if (step && !status.completed) lines.push(`Next: ${step.instruction} (${distance(step.distance_m)})`);
  } else if (state.generation_error) {
    lines.push("Today's destination is waiting for a successful pedestrian-route lookup.");
  }
  byId("current-position").textContent = lines.join("\n");
  byId("ascii-map").textContent = state.ascii_map || "No route map yet.";
  renderHistory(state);
  const stats = state.stats || {};
  byId("stats").textContent = [
    `Distance actually walked: ${distance(stats.distance_m)}`,
    `Active walking time: ${duration(stats.walking_seconds)}`,
    `Rest time: ${duration(stats.rest_seconds)}`,
    `Simulated walk + rest time: ${duration(stats.elapsed_seconds)}`,
    `Daily routes made: ${stats.route_count || 0}`,
  ].join("\n");
  const settings = state.settings || {};
  byId("walk-block").value = settings.walk_block_minutes ?? 120;
  byId("rest-delay").value = settings.rest_delay_minutes ?? 30;
  byId("pace").value = settings.pace_seconds_per_100m ?? 90;
  renderJournal(state.journal || []);
}

async function refresh() {
  try {
    renderState(await api("/api/state"));
  } catch (error) {
    byId("connection-state").textContent = "CONNECTION ERROR";
    byId("notice").textContent = error.message;
  }
}

byId("settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const state = await api("/api/settings", {
      walk_block_minutes: Number(byId("walk-block").value),
      rest_delay_minutes: Number(byId("rest-delay").value),
      pace_seconds_per_100m: Number(byId("pace").value),
    });
    renderState(state);
    byId("notice").textContent = "Shared settings saved. They apply to the next daily route.";
  } catch (error) {
    byId("notice").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

byId("retry-route").addEventListener("click", async () => {
  const button = byId("retry-route");
  button.disabled = true;
  try {
    renderState(await api("/api/retry-route", {}));
  } catch (error) {
    byId("notice").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

refresh();
window.setInterval(refresh, 300_000);
