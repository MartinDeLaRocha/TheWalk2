const byId = (id) => document.getElementById(id);
const timezoneName = "America/Argentina/Buenos_Aires";
const defaultOrigin = [-34.6084453, -58.3721787];

const routeForm = byId("route-form");
const settingsForm = byId("settings-form");
const destinationInput = byId("destination");
const paceInput = byId("pace");
const restHoursInput = byId("rest-hours");
const restStartInput = byId("rest-start");
const notice = byId("notice");
const mapElement = byId("map");

let appState = null;
let settingsLoaded = false;
let pollTimer = null;
let renderedRouteKey = null;
let routeLayer = null;
let originMarker = null;
let destinationMarker = null;
let walkerMarker = null;
let map = null;

if (window.L) {
  map = L.map(mapElement, { scrollWheelZoom: true }).setView(defaultOrigin, 14);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
  }).addTo(map);
} else {
  mapElement.textContent = "The map library could not load. The text dashboard still works; check your network and reload to show the map.";
  mapElement.classList.add("map-unavailable");
}

function showNotice(message, isError = false) {
  notice.textContent = message;
  notice.classList.toggle("error", isError);
  notice.hidden = !message;
}

async function api(path, payload) {
  const options = payload === undefined ? { cache: "no-store" } : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status})`);
  return result;
}

function formatDistance(meters) {
  if (meters === null || meters === undefined || !Number.isFinite(Number(meters))) return "—";
  const value = Number(meters);
  return value >= 1000 ? `${(value / 1000).toFixed(2)} km` : `${Math.round(value)} m`;
}

function formatDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  if (hours) return `${hours} h ${minutes} m`;
  if (minutes) return `${minutes} m ${remainder} s`;
  return `${remainder} s`;
}

function formatArrival(isoValue) {
  if (!isoValue) return "Start walk";
  const date = new Date(isoValue);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: timezoneName,
  }).format(date);
}

function removeMapLayers() {
  if (!map) return;
  [routeLayer, originMarker, destinationMarker, walkerMarker].forEach((layer) => {
    if (layer) map.removeLayer(layer);
  });
  routeLayer = originMarker = destinationMarker = walkerMarker = null;
  renderedRouteKey = null;
}

function drawMap(data) {
  if (!map) return;
  const origin = data.origin || { lat: defaultOrigin[0], lon: defaultOrigin[1], label: "Plaza de Mayo" };
  if (!data.trip) {
    removeMapLayers();
    map.setView([origin.lat, origin.lon], 14);
    originMarker = L.circleMarker([origin.lat, origin.lon], {
      radius: 7, color: "#ffffff", weight: 2, fillColor: "#259578", fillOpacity: 1,
    }).addTo(map).bindTooltip("Start · Plaza de Mayo");
    byId("position-text").textContent = "Position: Plaza de Mayo";
    return;
  }

  const trip = data.trip;
  const route = trip.route;
  const destination = trip.destination;
  const routeKey = `${destination.label}|${route.distance_m}|${route.geometry.length}|${route.geometry[0].join(",")}|${route.geometry.at(-1).join(",")}`;
  if (routeKey !== renderedRouteKey) {
    removeMapLayers();
    const latLngs = route.geometry.map(([lon, lat]) => [lat, lon]);
    routeLayer = L.polyline(latLngs, { color: "#168d70", weight: 5, opacity: 0.88, lineJoin: "round" }).addTo(map);
    originMarker = L.circleMarker([origin.lat, origin.lon], {
      radius: 7, color: "#ffffff", weight: 2, fillColor: "#259578", fillOpacity: 1,
    }).addTo(map).bindTooltip("Start · Plaza de Mayo");
    destinationMarker = L.circleMarker([destination.lat, destination.lon], {
      radius: 7, color: "#ffffff", weight: 2, fillColor: "#e17f61", fillOpacity: 1,
    }).addTo(map).bindTooltip("Destination");
    walkerMarker = L.marker([origin.lat, origin.lon], {
      icon: L.divIcon({ className: "walker-icon", html: "<span></span>", iconSize: [22, 22], iconAnchor: [11, 11] }),
      keyboard: false,
    }).addTo(map).bindTooltip("Simulated walker");
    map.fitBounds(routeLayer.getBounds().pad(0.12), { maxZoom: 16 });
    renderedRouteKey = routeKey;
  }

  const position = data.status && data.status.current_position;
  if (position && walkerMarker) walkerMarker.setLatLng([position[1], position[0]]);
  if (position) byId("position-text").textContent = `Position: ${position[1].toFixed(5)}, ${position[0].toFixed(5)}`;
}

function renderDirections(trip, status) {
  const list = byId("directions-list");
  list.replaceChildren();
  if (!trip || !trip.route.steps.length) {
    const item = document.createElement("li");
    item.className = "empty-directions";
    item.textContent = "Directions will appear here after you build a route.";
    list.append(item);
    byId("next-direction-text").textContent = "Build a route to see walking directions.";
    byId("next-direction-distance").textContent = "";
    return;
  }

  trip.route.steps.forEach((step, index) => {
    const item = document.createElement("li");
    if (status && index === status.current_step_index && !status.completed) item.classList.add("active");
    const instruction = document.createElement("span");
    instruction.textContent = step.instruction;
    const distance = document.createElement("span");
    distance.className = "step-distance";
    distance.textContent = formatDistance(step.distance_m);
    item.append(instruction, distance);
    list.append(item);
  });

  const steps = trip.route.steps;
  const index = status && Number.isInteger(status.current_step_index) ? status.current_step_index : 0;
  if (status && status.completed) {
    byId("next-direction-text").textContent = "Arrived at destination.";
    byId("next-direction-distance").textContent = "";
  } else {
    const current = steps[index] || steps[0];
    byId("next-direction-text").textContent = current.instruction;
    byId("next-direction-distance").textContent = formatDistance(current.distance_m);
  }
}

function renderState(data) {
  appState = data;
  const trip = data.trip;
  const status = data.status;
  const started = Boolean(trip && trip.started_at);
  if (data.settings && (!settingsLoaded || !started)) {
    paceInput.value = data.settings.pace_seconds_per_100m;
    restHoursInput.value = data.settings.rest_hours_per_night;
    restStartInput.value = data.settings.rest_start_time;
    settingsLoaded = true;
  }

  const complete = Boolean(status && status.completed);
  const inProgress = started && !complete;

  byId("journey-status").textContent = !trip ? "Waiting for route" : complete ? "Arrived" : status.resting_now ? "Night rest" : started ? "Walking" : "Route ready";
  byId("map-title").textContent = trip ? trip.destination.label : "Route map";
  byId("reset-button").disabled = !trip;
  byId("route-button").disabled = inProgress;
  destinationInput.disabled = inProgress;
  [paceInput, restHoursInput, restStartInput, byId("save-settings")].forEach((control) => { control.disabled = started; });
  byId("start-button").disabled = !trip || started;
  byId("start-button").textContent = !trip ? "Start virtual walk" : complete ? "Walk complete" : started ? "Walk in progress" : "Start virtual walk";

  if (!trip) {
    byId("progress-value").textContent = "0%";
    byId("progress-bar").style.width = "0%";
    byId("distance-walked").textContent = "0 m";
    byId("distance-remaining").textContent = "—";
    byId("walking-time").textContent = "0 m";
    byId("rest-time").textContent = "0 m";
    byId("elapsed-time").textContent = "0 m";
    byId("arrival-time").textContent = "—";
    byId("route-summary").textContent = "No route loaded";
  } else {
    const progress = Math.max(0, Math.min(100, Number(status.progress_percent) || 0));
    byId("progress-value").textContent = `${progress.toFixed(1)}%`;
    byId("progress-bar").style.width = `${progress}%`;
    byId("distance-walked").textContent = formatDistance(status.distance_m);
    byId("distance-remaining").textContent = formatDistance(status.remaining_distance_m);
    byId("walking-time").textContent = formatDuration(status.walking_seconds);
    byId("rest-time").textContent = formatDuration(status.rest_seconds);
    byId("elapsed-time").textContent = formatDuration(status.elapsed_seconds);
    byId("arrival-time").textContent = formatArrival(status.estimated_arrival_at);
    byId("route-summary").textContent = `${formatDistance(trip.route.distance_m)} · ${trip.route.steps.length} steps`;
  }

  drawMap(data);
  renderDirections(trip, status);
  if (started) showNotice(complete ? "Walk complete. The final stats are saved locally." : status.resting_now ? "Nightly rest is in progress; the map position will resume at the configured end of rest." : "Virtual walk is running locally.");
  else showNotice("");
  syncPolling(data);
}

function syncPolling(data) {
  const shouldPoll = Boolean(data.trip && data.trip.started_at && data.status && !data.status.completed);
  if (shouldPoll && !pollTimer) pollTimer = window.setInterval(refreshState, 1000);
  if (!shouldPoll && pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function refreshState() {
  try {
    renderState(await api("/api/state"));
  } catch (error) {
    showNotice(error.message, true);
  }
}

routeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = byId("route-button");
  button.disabled = true;
  button.textContent = "Finding route…";
  showNotice("Geocoding destination and requesting pedestrian directions…");
  try {
    const data = await api("/api/route", { destination: destinationInput.value });
    renderState(data);
    showNotice(`Route ready: ${formatDistance(data.trip.route.distance_m)} to ${data.trip.destination.label}.`);
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    button.textContent = "Get walking route";
    const locked = Boolean(appState && appState.trip && appState.trip.started_at && !appState.status?.completed);
    button.disabled = locked;
    destinationInput.disabled = locked;
  }
});

settingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const data = await api("/api/settings", {
      pace_seconds_per_100m: Number(paceInput.value),
      rest_hours_per_night: Number(restHoursInput.value),
      rest_start_time: restStartInput.value,
      timezone: timezoneName,
    });
    renderState(data);
    showNotice("Pace and nightly rest settings saved locally.");
  } catch (error) {
    showNotice(error.message, true);
  }
});

byId("start-button").addEventListener("click", async () => {
  try {
    renderState(await api("/api/start", {}));
  } catch (error) {
    showNotice(error.message, true);
  }
});

byId("reset-button").addEventListener("click", async () => {
  if (!window.confirm("Reset this virtual walk and clear its route?")) return;
  try {
    renderState(await api("/api/reset", {}));
    showNotice("Walk reset. Your pace and rest settings were kept.");
  } catch (error) {
    showNotice(error.message, true);
  }
});

refreshState();
