/**

 * AQUATRACE Operational Dashboard - Main Application Script

 * S2-S5 adalah stasiun SIMULASI (turunan S1). Data sintetis/prototipe.

 */

(function () {

  "use strict";

  // --- Global Constants & State ---

  const REFRESH_INTERVAL_SEC = 60;

  let refreshTimer = null;

  let countdownSeconds = REFRESH_INTERVAL_SEC;

  let map = null;

  let baseLayers = {};

  let currentBasemap = "satellite"; // Default: Tampilan Satelit

  // Layer groups

  let layerRiver = null;

  let layerRiverUpstream = null;

  let layerStations = null;

  let layerReach = null;

  let layerSource = null;

  let layerDownstream = null;

  let chartInstance = null;

  let cachedLatest = null;

  let cachedForecast = null;

  let coordMap = {}; // station_id -> {lat, lon, chainage_km, type}

  // Status Color Mappings

  const STATUS_COLORS = {

    NORMAL: "#10b981",

    WARNING: "#eab308",

    WASPADA: "#eab308",

    SIAGA: "#f97316",

    ANOMALI: "#dc2626",

    AWAS: "#dc2626",

    NO_DATA: "#64748b",

  };

  // --- Utility Functions ---

  function fmt(val, digits = 2) {

    if (val === null || val === undefined || isNaN(val)) return "-";

    return Number(val).toLocaleString("id-ID", {

      minimumFractionDigits: digits,

      maximumFractionDigits: digits,

    });

  }

  function sanitize(str) {

    if (!str) return "-";

    return String(str).replace(/[&<>"']/g, "");

  }

  function formatWibDateTime(isoStr) {
    if (!isoStr) return "-";
    try {
      const d = new Date(isoStr);
      if (isNaN(d.getTime())) {
        return String(isoStr).replace("T", " ").substring(0, 19);
      }
      const opt = { timeZone: "Asia/Jakarta", hour12: false };
      const dateParts = new Intl.DateTimeFormat("en-CA", { ...opt, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
      const timeParts = new Intl.DateTimeFormat("id-ID", { ...opt, hour: "2-digit", minute: "2-digit", second: "2-digit" }).format(d).replace(/\./g, ":");
      return `${dateParts} ${timeParts} WIB`;
    } catch (_) {
      return String(isoStr).replace("T", " ").substring(0, 19);
    }
  }

  async function fetchJson(url) {

    const res = await fetch(url);

    if (!res.ok) throw new Error(`HTTP ${res.status} from ${url}`);

    return await res.json();

  }

  // --- Real-time WIB Clock (UTC+7) ---

  function startWibClock() {

    const clockEl = document.getElementById("clockWib");

    const dateEl = document.getElementById("clockDate");

    function tick() {

      const now = new Date();

      const optionsTime = { timeZone: "Asia/Jakarta", hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" };

      const optionsDate = { timeZone: "Asia/Jakarta", year: "numeric", month: "short", day: "numeric" };

      if (clockEl) clockEl.textContent = now.toLocaleTimeString("id-ID", optionsTime) + " WIB";

      if (dateEl) dateEl.textContent = now.toLocaleDateString("id-ID", optionsDate);

    }

    tick();

    setInterval(tick, 1000);

  }

  // --- Map & Basemap Initialization ---

  function initMap() {

    // Default center near Cisadane monitoring area (-6.235, 106.638)

    map = L.map("map", {

      center: [-6.153, 106.622], // Kota Tangerang S1-S5

      zoom: 13,

      zoomControl: true,

    });

    // 1. Basemap: Google Hybrid Satellite (Satelit Resolusi Tinggi + Label Jalan/Tempat)

    baseLayers.satellite = L.tileLayer(

      "https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}",

      {

        maxZoom: 20,

        attribution: '&copy; Google Maps',

      }

    );

    // 2. Basemap: OpenStreetMap Standard

    baseLayers.osm = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {

      maxZoom: 19,

      attribution: '&copy; <a href="https://www.openstreetmap.org/">OpenStreetMap</a> contributors',

    });

    // 3. Basemap: CartoDB Positron (Peta Abu-abu / Light Gray)

    baseLayers.gray = L.tileLayer("https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png", {

      maxZoom: 19,

      attribution: '&copy; CartoDB',

    });

    // Tambahkan satelit sebagai default

    baseLayers.satellite.addTo(map);

    // Layer groups for features

    layerRiver = L.layerGroup().addTo(map);

    layerRiverUpstream = L.layerGroup().addTo(map);

    layerReach = L.layerGroup().addTo(map);

    layerDownstream = L.layerGroup().addTo(map);

    layerStations = L.layerGroup().addTo(map);

    layerSource = L.layerGroup().addTo(map);

    // Basemap selector buttons

    document.querySelectorAll(".btn-basemap").forEach((btn) => {

      btn.addEventListener("click", () => {

        const type = btn.dataset.basemap;

        if (baseLayers[type] && currentBasemap !== type) {

          map.removeLayer(baseLayers[currentBasemap]);

          baseLayers[type].addTo(map);

          currentBasemap = type;

          document.querySelectorAll(".btn-basemap").forEach((b) => b.classList.remove("active"));

          btn.classList.add("active");

        }

      });

    });

    // Layer toggle checkboxes

    const toggles = [

      { id: "toggleRiver", layer: layerRiver },

      { id: "toggleRiverUpstream", layer: layerRiverUpstream },

      { id: "toggleStations", layer: layerStations },

      { id: "toggleReach", layer: layerReach },

      { id: "toggleSource", layer: layerSource },

      { id: "toggleDownstream", layer: layerDownstream },

    ];

    toggles.forEach(({ id, layer }) => {

      const el = document.getElementById(id);

      if (el) {

        el.addEventListener("change", (e) => {

          if (e.target.checked) {

            map.addLayer(layer);

          } else {

            map.removeLayer(layer);

          }

        });

      }

    });

  }

  // --- GIS Data Loading (River & Stations) ---

  async function loadGisLayers() {

    try {

      const [riverGeo, upstreamGeo, stationsGeo] = await Promise.all([

        fetchJson("/gis/river.geojson"),

        fetchJson("/gis/river_upstream_s1.geojson"),

        fetchJson("/gis/stations.geojson"),

      ]);

      // 1. Sungai S1-S5 (Diberi outline terang agar kontras di atas satelit)

      layerRiver.clearLayers();

      const riverLayer = L.geoJSON(riverGeo, {

        style: () => ({

          color: "#00b4d8",

          weight: 4.5,

          opacity: 0.95,

        }),

      }).addTo(layerRiver);

      // Otomatis fokuskan viewport peta ke segmen alur sungai S1-S5

      try {

        if (riverLayer.getBounds && riverLayer.getBounds().isValid()) {

          map.fitBounds(riverLayer.getBounds(), { padding: [40, 40] });

        }

      } catch (e) {

        console.warn("fitBounds sungai dilewati:", e);

      }

      // 2. Sungai Hulu S1 (Garis putus-putus biru/cyan)

      layerRiverUpstream.clearLayers();

      if (upstreamGeo && upstreamGeo.features && upstreamGeo.features.length) {

        L.geoJSON(upstreamGeo, {

          style: () => ({

            color: "#90e0ef",

            weight: 3.5,

            opacity: 0.9,

            dashArray: "6, 6",

          }),

        }).addTo(layerRiverUpstream);

      }

      // 3. Stasiun coordinates template

      coordMap = {};

      if (stationsGeo && stationsGeo.features) {

        stationsGeo.features.forEach((feat) => {

          const sid = String(feat.properties.station_id || "").toUpperCase();

          const co = feat.geometry.coordinates;

          coordMap[sid] = {

            lon: co[0],

            lat: co[1],

            chainage_km: feat.properties.chainage_km,

            elevation_m: feat.properties.elevation_m,

          };

        });

      }

    } catch (err) {

      console.warn("Gagal memuat GIS layers:", err);

    }

  }

  // --- BMKG Alert Status Ribbon & Summary ---

  function updateStatusRibbon(latest) {

    const ribbon = document.getElementById("statusRibbon");

    const statusTextEl = document.getElementById("statusAlertText");

    const stationFirstEl = document.getElementById("statusFirstStation");

    const reachEl = document.getElementById("statusCandidateReach");

    const consistencyEl = document.getElementById("statusConsistency");

    const rawStatus = String(latest.system_status || "NORMAL").toUpperCase();

    const hasAnomaly = Boolean(latest.active_anomaly);

    let alertClass = "status-normal";

    let alertLabel = "NORMAL";

    if (!hasAnomaly && rawStatus === "NORMAL") {

      alertClass = "status-normal";

      alertLabel = "NORMAL";

    } else if (rawStatus === "WARNING") {

      alertClass = "status-waspada";

      alertLabel = "WASPADA";

    } else if (hasAnomaly || rawStatus === "ANOMALI") {

      alertClass = "status-awas";

      alertLabel = "AWAS (ANOMALI)";

    } else {

      alertClass = "status-nodata";

      alertLabel = "NO DATA";

    }

    if (ribbon) {

      ribbon.className = `status-ribbon ${alertClass}`;

    }

    if (statusTextEl) statusTextEl.textContent = `STATUS SISTEM: ${alertLabel}`;

    if (stationFirstEl) stationFirstEl.textContent = latest.first_detected_station || "-";

    if (reachEl) reachEl.textContent = latest.candidate_reach || "tidak ada anomali";

    const consistencyScore = latest.consistency_score_percent ?? latest.confidence_percent;

    if (consistencyEl) {

      consistencyEl.textContent = consistencyScore !== null && consistencyScore !== undefined ? `${consistencyScore}%` : "-";

      if (latest.consistency_score_note) {

        consistencyEl.title = latest.consistency_score_note;

      }

    }

    const pipelineTsEl = document.getElementById("pipelineTimestamp");

    if (pipelineTsEl) {

      pipelineTsEl.textContent = formatWibDateTime(latest.generated_at);

    }

  }

  // --- Render Station Markers on Map ---

  function renderStationMarkers(stationStatusList, forecastData) {

    layerStations.clearLayers();

    const forecastMap = (forecastData && forecastData.latest_by_station) || {};

    stationStatusList.forEach((st) => {

      const sid = String(st.station_id || "").toUpperCase();

      const geom = coordMap[sid] || {};

      const lat = st.lat ?? geom.lat;

      const lon = st.lon ?? geom.lon;

      if (lat === undefined || lon === undefined) return;

      const status = String(st.status || st.overall_status || "NORMAL").toUpperCase();

      const isAnomaly = status === "ANOMALI" || status === "AWAS";

      const isPhysical = sid === "S1";

      const color = STATUS_COLORS[status] || STATUS_COLORS.NORMAL;

      const fc10 = forecastMap[sid] || {};

      const popupHtml = `

        <div class="station-popup-card">

          <div class="station-popup-header">

            <div class="station-popup-title">Stasiun ${sid}</div>

            <span class="badge ${isPhysical ? "badge-physical" : "badge-simulasi"}">${isPhysical ? "FISIK" : "SIMULASI"}</span>

          </div>

          <div class="station-popup-body">

            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">

              <span style="font-weight:700; color:#475569;">Status Operasional:</span>

              <span class="badge badge-${status.toLowerCase()}">${status}</span>

            </div>

            <div class="station-param-grid">

              <div class="station-param-box">

                <div class="station-param-label">TDS</div>

                <div class="station-param-val">${fmt(st.tds, 1)} <span style="font-size:0.6rem;">ppm</span></div>

              </div>

              <div class="station-param-box">

                <div class="station-param-label">Turbidity</div>

                <div class="station-param-val">${fmt(st.turbidity, 1)} <span style="font-size:0.6rem;">NTU</span></div>

              </div>

              <div class="station-param-box">

                <div class="station-param-label">Suhu</div>

                <div class="station-param-val">${fmt(st.temperature, 1)} <span style="font-size:0.6rem;">°C</span></div>

              </div>

            </div>

            <div style="font-size:0.7rem; color:#64748b; margin-top:4px;">

              <div>• Max Absolute Z: <strong>${fmt(st.max_abs_z, 2)}</strong></div>

              <div>• Chainage: <strong>${fmt(st.chainage_km ?? geom.chainage_km, 2)} km</strong></div>

            </div>

            <div class="forecast-mini-box">

              <div style="font-weight:700; color:#1e293b; margin-bottom:2px;">Nowcasting (+20 mnt):</div>

              <div style="display:flex; justify-content:space-between;">

                <span>TDS: ${fmt(fc10.predicted_tds, 1)} ppm</span>

                <span>Turb: ${fmt(fc10.predicted_turbidity, 1)} NTU</span>

              </div>

              <div style="margin-top:2px;">Dampak: <span class="badge badge-${(fc10.impact_level || 'rendah').toLowerCase()}">${String(fc10.impact_level || 'RENDAH').toUpperCase()}</span></div>

            </div>

          </div>

        </div>

      `;

      if (isAnomaly) {

        const customIcon = L.divIcon({

          className: "station-pulsing-marker",

          html: `<div class="station-pulse-ring"></div><div style="width:14px; height:14px; border-radius:50%; background:${color}; border:2px solid #ffffff; box-shadow:0 0 8px rgba(0,0,0,0.8);"></div>`,

          iconSize: [14, 14],

          iconAnchor: [7, 7],

        });

        L.marker([lat, lon], { icon: customIcon }).bindPopup(popupHtml).addTo(layerStations);

      } else {

        L.circleMarker([lat, lon], {

          radius: 8,

          fillColor: color,

          color: "#ffffff",

          weight: 2,

          opacity: 1,

          fillOpacity: 0.95,

        })

          .bindPopup(popupHtml)

          .addTo(layerStations);

      }

    });

  }

  // --- Source Reach & Point Loading ---

  async function loadSourcePointAndReach() {

    try {

      const data = await fetchJson("/api/source-point");

      const events = Array.isArray(data.events) ? data.events : [];

      layerReach.clearLayers();

      layerSource.clearLayers();

      const tbody = document.getElementById("sourcePointTableBody");

      if (!events.length) {

        if (tbody) tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:#64748b;">Belum ada estimasi titik sumber aktif.</td></tr>`;

        return;

      }

      const rowsHtml = [];

      events.forEach((ev) => {

        // Gambar polyline oranye langsung dari reach_polyline (menempel pada alur sungai nyata)

        if (ev.reach_polyline && Array.isArray(ev.reach_polyline) && ev.reach_polyline.length >= 2) {

          L.polyline(ev.reach_polyline, {

            color: "#f97316",

            weight: 7,

            opacity: 0.85,

            lineCap: "round",

            lineJoin: "round",

          }).addTo(layerReach);

        } else if (ev.reach_start_lat != null && ev.reach_end_lat != null) {

          L.polyline(

            [

              [ev.reach_start_lat, ev.reach_start_lon],

              [ev.reach_end_lat, ev.reach_end_lon],

            ],

            {

              color: "#f97316",

              weight: 7,

              opacity: 0.85,

            }

          ).addTo(layerReach);

        }

        // Diamond marker titik sumber

        if (ev.estimated_source_lat != null && ev.estimated_source_lon != null) {

          const diamondIcon = L.divIcon({

            className: "source-diamond-icon",

            iconSize: [16, 16],

            iconAnchor: [8, 8],

          });

          L.marker([ev.estimated_source_lat, ev.estimated_source_lon], { icon: diamondIcon })

            .bindPopup(`

              <div style="padding:10px 12px; font-size:12px; line-height:1.4;">

                <div style="font-weight:800; color:#dc2626; margin-bottom:4px; font-size:13px;">Titik Estimasi Sumber Limbah</div>

                <div>Event ID: <strong>${ev.event_id || "-"}</strong></div>

                <div>Ruas Kandidat: <strong>${ev.candidate_reach || "-"}</strong></div>

                <div>Stasiun Deteksi: <strong>${ev.first_detected_station || "-"}</strong></div>

                <div>Posisi Chainage: <strong>${fmt(ev.estimated_source_chainage_km)} km</strong></div>

                <div>Koordinat: <strong>${fmt(ev.estimated_source_lat, 5)}, ${fmt(ev.estimated_source_lon, 5)}</strong></div>

                <div>Kecepatan Rambat: <strong>${fmt(ev.velocity_m_per_s)} m/s</strong></div>

                <div>Confidence: <strong>${fmt(ev.confidence_percent, 0)}%</strong></div>

                <div style="margin-top:4px; font-size:11px; color:#64748b; font-style:italic;">${ev.notes || ""}</div>

              </div>

            `)

            .addTo(layerSource);

        }

        rowsHtml.push(`

          <tr>

            <td><strong>${sanitize(ev.event_id)}</strong></td>

            <td><span class="badge badge-warning">${sanitize(ev.candidate_reach)}</span></td>

            <td>${sanitize(ev.first_detected_station)}</td>

            <td>${fmt(ev.estimated_source_chainage_km)} km</td>

            <td>${fmt(ev.estimated_source_lat, 5)}, ${fmt(ev.estimated_source_lon, 5)}</td>

            <td>${fmt(ev.velocity_m_per_s)} m/s</td>

            <td>${fmt(ev.confidence_percent, 0)}%</td>

          </tr>

        `);

      });

      if (tbody) tbody.innerHTML = rowsHtml.join("");

    } catch (err) {

      console.warn("Gagal memuat source-point:", err);

    }

  }

  // --- Downstream Impact & Map Route Loading ---

  async function loadDownstreamImpact() {

    try {

      const data = await fetchJson("/api/downstream");

      const preds = Array.isArray(data.predictions) ? data.predictions : [];

      layerDownstream.clearLayers();

      const tbody = document.getElementById("downstreamTableBody");

      if (!preds.length) {

        if (tbody) tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:#64748b;">Belum ada prediksi dampak hilir.</td></tr>`;

        return;

      }

      const rowsHtml = [];

      preds.forEach((pred) => {

        const fromSid = pred.from_station || "S1";

        const toSid = pred.to_station || "-";

        const impact = String(pred.predicted_impact_level || "sedang").toLowerCase();

        const fromCoord = coordMap[fromSid];

        const toCoord = coordMap[toSid];

        if (fromCoord && toCoord) {

          const impactColor = impact === "tinggi" ? "#dc2626" : impact === "sedang" ? "#f97316" : "#38bdf8";

          L.polyline(

            [

              [fromCoord.lat, fromCoord.lon],

              [toCoord.lat, toCoord.lon],

            ],

            {

              color: impactColor,

              weight: 3.5,

              dashArray: "5, 8",

              opacity: 0.9,

            }

          )

            .bindPopup(`

              <div style="padding:8px 10px; font-size:12px;">

                <div style="font-weight:700; color:${impactColor};">Aliran Dampak Hilir: ${fromSid} &rarr; ${toSid}</div>

                <div>Perkiraan Tiba: <strong>${pred.predicted_arrival_time || "-"}</strong></div>

                <div>Puncak TDS: <strong>${fmt(pred.predicted_peak_tds)} ppm</strong></div>

                <div>Puncak Turbidity: <strong>${fmt(pred.predicted_peak_turbidity)} NTU</strong></div>

                <div>Level Dampak: <span class="badge badge-${impact}">${impact.toUpperCase()}</span></div>

              </div>

            `)

            .addTo(layerDownstream);

        }

        rowsHtml.push(`

          <tr>

            <td><strong>${sanitize(pred.event_id)}</strong></td>

            <td>${fromSid} &rarr; ${toSid}</td>

            <td>${sanitize(pred.predicted_arrival_time)}</td>

            <td>${fmt(pred.predicted_peak_tds)}</td>

            <td>${fmt(pred.predicted_peak_turbidity)}</td>

            <td><span class="badge badge-${impact}">${impact.toUpperCase()}</span></td>

            <td>${fmt(pred.actual_arrival_difference_minutes, 1)} mnt</td>

          </tr>

        `);

      });

      if (tbody) tbody.innerHTML = rowsHtml.join("");

    } catch (err) {

      console.warn("Gagal memuat downstream impact:", err);

    }

  }

  // --- Latest Status & Operational Summary ---

  async function loadLatestData() {

    try {

      const latest = await fetchJson("/api/latest");

      cachedLatest = latest;

      updateStatusRibbon(latest);

      const stations = Array.isArray(latest.station_status) ? latest.station_status : [];

      renderStationMarkers(stations, cachedForecast);

      const cardStationsOnline = document.getElementById("summaryStationsCount");

      const cardAnomalies = document.getElementById("summaryAnomalyCount");

      const cardMaxZ = document.getElementById("summaryMaxZ");

      const cardVelocity = document.getElementById("summaryVelocity");

      if (cardStationsOnline) cardStationsOnline.textContent = `${stations.length} / 5`;

      const anomCount = stations.filter((s) => (s.status || s.overall_status) === "ANOMALI").length;

      if (cardAnomalies) cardAnomalies.textContent = anomCount;

      let maxZ = 0;

      stations.forEach((s) => {

        if (s.max_abs_z && s.max_abs_z > maxZ) maxZ = s.max_abs_z;

      });

      if (cardMaxZ) cardMaxZ.textContent = fmt(maxZ, 2);

      if (cardVelocity) {

        cardVelocity.textContent = latest.propagation_velocity_m_per_s ? `${fmt(latest.propagation_velocity_m_per_s)} m/s` : "-";

      }

      const tbody = document.getElementById("stationTableBody");

      if (tbody) {

        tbody.innerHTML = stations

          .map((st) => {

            const sid = st.station_id || "-";

            const isPhys = sid === "S1";

            const stType = isPhys ? "Fisik" : "Simulasi";

            const status = String(st.status || st.overall_status || "NORMAL").toUpperCase();

            return `

              <tr>

                <td><strong>${sid}</strong></td>

                <td><span class="badge ${isPhys ? "badge-physical" : "badge-simulasi"}">${stType}</span></td>

                <td><span class="badge badge-${status.toLowerCase()}">${status}</span></td>

                <td>${fmt(st.tds, 1)}</td>

                <td>${fmt(st.turbidity, 1)}</td>

                <td>${fmt(st.temperature, 1)}</td>

                <td>${fmt(st.max_abs_z, 2)}</td>

              </tr>

            `;

          })

          .join("");

      }

    } catch (err) {

      console.warn("Gagal memuat /api/latest:", err);

    }

  }

  // --- Forecast Data Loading ---

  async function loadForecastData() {

    try {

      const forecast = await fetchJson("/api/forecast");

      cachedForecast = forecast;

      const latestByStation = forecast.latest_by_station || {};

      const rows = Object.values(latestByStation);

      const tbody = document.getElementById("forecastTableBody");

      if (tbody) {

        tbody.innerHTML = rows

          .map((r) => {

            const impact = String(r.impact_level || "rendah").toLowerCase();

            return `

              <tr>

                <td><strong>${r.station_id || "-"}</strong></td>

                <td>${fmt(r.horizon_minutes, 0)} menit</td>

                <td>${fmt(r.predicted_tds, 1)} ppm</td>

                <td>${fmt(r.predicted_turbidity, 1)} NTU</td>

                <td>${fmt(r.predicted_temperature, 1)} °C</td>

                <td><span class="badge badge-${impact}">${impact.toUpperCase()}</span></td>

              </tr>

            `;

          })

          .join("");

      }

    } catch (err) {

      console.warn("Gagal memuat forecast:", err);

    }

  }

  // --- Events Data Loading ---

  async function loadEventsData() {

    try {

      const eventsData = await fetchJson("/api/events");

      const events = Array.isArray(eventsData.events) ? eventsData.events : [];

      const tbody = document.getElementById("eventsTableBody");

      if (tbody) {

        if (!events.length) {

          tbody.innerHTML = `<tr><td colspan="8" style="text-align:center; color:#64748b;">Tidak ada event anomali tercatat.</td></tr>`;

          return;

        }

        tbody.innerHTML = events

          .map((ev) => {

            const sev = String(ev.severity || "rendah").toLowerCase();

            return `

              <tr>

                <td><strong>${sanitize(ev.event_id)}</strong></td>

                <td>${sanitize(ev.station_id)}</td>

                <td>${sanitize(ev.start_time)}</td>

                <td>${fmt(ev.duration_minutes, 1)} mnt</td>

                <td>${fmt(ev.n_samples, 0)}</td>

                <td>${fmt(ev.max_abs_z, 2)}</td>

                <td>${sanitize(ev.dominant_parameter)}</td>

                <td><span class="badge badge-${sev}">${sev.toUpperCase()}</span></td>

              </tr>

            `;

          })

          .join("");

      }

    } catch (err) {

      console.warn("Gagal memuat events:", err);

    }

  }

  // --- Timeseries Chart in Dock (Perbaikan: Membaca data.labels & data.values) ---

  async function loadTimeseriesChart() {

    const station = document.getElementById("chartStationSelect")?.value || "S1";

    const parameter = document.getElementById("chartParamSelect")?.value || "turbidity";

    const limit = document.getElementById("chartLimitSelect")?.value || 120;

    const url = `/api/timeseries?station=${encodeURIComponent(station)}&parameter=${encodeURIComponent(parameter)}&limit=${encodeURIComponent(limit)}`;

    try {

      const data = await fetchJson(url);

      const labels = data.labels || [];

      const values = data.values || [];

      // Format label waktu agar ringkas (ambil "HH:MM")

      const formattedLabels = labels.map((lbl) => {

        if (lbl && lbl.length >= 16) {

          return lbl.substring(11, 16);

        }

        return lbl;

      });

      const ctx = document.getElementById("timeseriesCanvas")?.getContext("2d");

      if (!ctx) return;

      const paramUnits = {

        turbidity: "NTU",

        tds: "ppm",

        temperature: "°C",

      };

      const lineColors = {

        turbidity: "#2563eb",

        tds: "#0d9488",

        temperature: "#f97316",

      };

      const currentColor = lineColors[parameter] || "#2563eb";

      if (chartInstance) {

        chartInstance.destroy();

      }

      chartInstance = new Chart(ctx, {

        type: "line",

        data: {

          labels: formattedLabels,

          datasets: [

            {

              label: `${station} - ${parameter.toUpperCase()} (${paramUnits[parameter] || ""})`,

              data: values,

              borderColor: currentColor,

              backgroundColor: currentColor + "20",

              borderWidth: 2,

              pointRadius: 2,

              pointHoverRadius: 5,

              tension: 0.18,

              fill: true,

              spanGaps: true,

            },

          ],

        },

        options: {

          responsive: true,

          maintainAspectRatio: false,

          animation: false,

          plugins: {

            legend: {

              display: true,

              position: "top",

              labels: {

                boxWidth: 12,

                font: { size: 11, family: "-apple-system, BlinkMacSystemFont, Segoe UI, Roboto" },

              },

            },

            tooltip: {

              mode: "index",

              intersect: false,

            },

          },

          scales: {

            x: {

              grid: { display: false },

              ticks: { maxTicksLimit: 12, font: { size: 10 } },

            },

            y: {

              grid: { color: "#f1f5f9" },

              ticks: { font: { size: 10 } },

            },

          },

        },

      });

    } catch (err) {

      console.warn("Gagal memuat time series chart:", err);

    }

  }

  // --- Right Panel Tabs Switcher ---

  function initTabs() {

    const tabButtons = document.querySelectorAll(".tab-btn");

    tabButtons.forEach((btn) => {

      btn.addEventListener("click", () => {

        const tabTarget = btn.dataset.tab;

        tabButtons.forEach((b) => b.classList.remove("active"));

        document.querySelectorAll(".tab-content").forEach((c) => c.classList.remove("active"));

        btn.classList.add("active");

        const targetEl = document.getElementById(tabTarget);

        if (targetEl) targetEl.classList.add("active");

      });

    });

  }

  // --- Collapsible Chart Dock ---

  function initChartDock() {

    const dock = document.getElementById("chartDock");

    const toggleBtn = document.getElementById("btnToggleDock");

    const dockHeader = document.getElementById("chartDockHeader");

    function toggle() {

      if (!dock) return;

      dock.classList.toggle("collapsed");

      if (toggleBtn) {

        toggleBtn.textContent = dock.classList.contains("collapsed") ? "Buka ▲" : "Tutup ▼";

      }

    }

    if (toggleBtn) toggleBtn.addEventListener("click", (e) => { e.stopPropagation(); toggle(); });

    if (dockHeader) dockHeader.addEventListener("click", toggle);

    ["chartStationSelect", "chartParamSelect", "chartLimitSelect"].forEach((id) => {

      const el = document.getElementById(id);

      if (el) el.addEventListener("change", loadTimeseriesChart);

    });

    const refreshBtn = document.getElementById("btnRefreshChart");

    if (refreshBtn) refreshBtn.addEventListener("click", loadTimeseriesChart);

  }

  // --- Load Validation Status (/api/validation) ---

  async function loadValidationStatus() {

    try {

      const data = await fetchJson("/api/validation");

      if (!data) return;

      const layers = data.layers || {};

      // 1. Synthetic Layer

      const syn = layers.synthetic || {};

      const synBadge = document.getElementById("layerSyntheticBadge");

      const synSource = document.getElementById("layerSyntheticSource");

      if (synBadge) {

        synBadge.textContent = syn.status || "UNKNOWN";

        synBadge.className = syn.status === "ACTIVE" ? "badge badge-normal" : "badge badge-anomali";

      }

      if (synSource) synSource.textContent = syn.source || "-";

      // 2. Paper Layer

      const paper = layers.paper_reference || {};

      const paperBadge = document.getElementById("layerPaperBadge");

      const paperMissing = document.getElementById("layerPaperMissing");

      if (paperBadge) {

        paperBadge.textContent = paper.status || "UNKNOWN";

        if (paper.status === "COMPLETE") {

          paperBadge.className = "badge badge-normal";

        } else if (paper.status === "PARTIAL") {

          paperBadge.className = "badge badge-warning";

        } else {

          paperBadge.className = "badge badge-anomali";

        }

      }

      if (paperMissing) {

        if (paper.missing_fields && paper.missing_fields.length > 0) {

          paperMissing.innerHTML = paper.missing_fields.map((f) => `<div>&bull; ${sanitize(f)}</div>`).join("");

        } else {

          paperMissing.textContent = "Semua parameter utama tersedia.";

        }

      }

      // 3. Sensor Physical Layer

      const sensor = layers.sensor_physical || {};

      const sensorBadge = document.getElementById("layerSensorBadge");

      const sensorNote = document.getElementById("layerSensorNote");

      if (sensorBadge) {

        sensorBadge.textContent = sensor.status || "UNKNOWN";

        if (sensor.status === "ACTIVE") {

          sensorBadge.className = "badge badge-normal";

        } else if (sensor.status === "COMMISSIONING") {

          sensorBadge.className = "badge badge-waspada";

        } else {

          sensorBadge.className = "badge badge-anomali";

        }

      }

      if (sensorNote) sensorNote.textContent = sensor.note || "-";

      // 4. Virtual Calibration

      const vcal = data.virtual_calibration || {};

      const vcalBadge = document.getElementById("virtualCalibStatusBadge");

      const vcalVel = document.getElementById("virtualVelocityText");

      const vcalScen = document.getElementById("virtualScenarioText");

      const vcalList = document.getElementById("virtualInferenceList");

      if (vcalBadge) {

        vcalBadge.textContent = vcal.status || "FALLBACK";

        vcalBadge.className = vcal.status === "CALIBRATED" ? "badge badge-simulasi" : "badge badge-warning";

      }

      if (vcalVel && vcal.flow_velocity_assumption) {

        const dVel = vcal.flow_velocity_assumption.dry !== undefined ? vcal.flow_velocity_assumption.dry : 0.5;

        const wVel = vcal.flow_velocity_assumption.wet !== undefined ? vcal.flow_velocity_assumption.wet : 1.5;

        vcalVel.textContent = `${dVel} m/s (dry) | ${wVel} m/s (wet)`;

      }

      if (vcalScen) {

        vcalScen.textContent = vcal.default_scenario || "dry_season";

      }

      if (vcalList) {

        const tags = vcal.inference_tags || [];

        if (tags.length > 0) {

          vcalList.innerHTML = tags.map((t) => `<li><strong>INFERENCE:</strong> ${sanitize(t.replace(/^INFERENCE:?\s*/i, ""))}</li>`).join("");

        } else {

          vcalList.innerHTML = "<li>Tidak ada tag inference.</li>";

        }

      }

      // 5. Comparison Table

      const tbody = document.getElementById("validationTableBody");

      if (tbody) {

        const rows = data.comparison_table || [];

        if (rows.length === 0) {

          tbody.innerHTML = '<tr><td colspan="4" style="text-align:center;">Laporan validasi belum tersedia. Jalankan src/validate_baseline.py</td></tr>';

        } else {

          tbody.innerHTML = rows.map((r) => {

            let statusBadge = `<span class="badge badge-normal">${sanitize(r.status)}</span>`;

            if (r.status === "MELESET") {

              statusBadge = `<span class="badge badge-warning">${sanitize(r.status)}</span>`;

            } else if (r.status === "REVISI") {

              statusBadge = `<span class="badge badge-anomali">${sanitize(r.status)}</span>`;

            } else if (r.status === "N/A") {

              statusBadge = `<span class="badge badge-rendah">${sanitize(r.status)}</span>`;

            }

            const refRange = r.reference_range_st2

              ? `[${fmt(r.reference_range_st2[0])} &ndash; ${fmt(r.reference_range_st2[1])}]`

              : "-";

            return `<tr>

              <td><strong>${sanitize(r.parameter).toUpperCase()}</strong></td>

              <td>${fmt(r.synthetic_median)}</td>

              <td>${refRange}</td>

              <td>${statusBadge}</td>

            </tr>`;

          }).join("");

        }

      }

    } catch (err) {

      console.warn("Gagal memuat status validasi:", err);

    }

  }

  // --- Auto-Ingest Real-time Status (/api/ingest_status) ---

  let nextIngestSeconds = 0;

  async function loadIngestStatus() {

    try {

      const data = await fetchJson("/api/ingest_status");

      if (!data) return;

      let metaEl = document.getElementById("autoIngestMeta");

      if (!metaEl) {

        const container = document.querySelector(".pipeline-meta");

        if (container) {

          metaEl = document.createElement("div");

          metaEl.id = "autoIngestMeta";

          metaEl.style.fontSize = "11px";

          metaEl.style.marginTop = "2px";

          container.appendChild(metaEl);

        }

      }

      nextIngestSeconds = typeof data.next_ingest_in_sec === "number" ? data.next_ingest_in_sec : 0;

      let lastTimeStr = "-";

      if (data.last_ingest_at) {

        try {

          const d = new Date(data.last_ingest_at);

          lastTimeStr = d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });

        } catch (_) {

          lastTimeStr = String(data.last_ingest_at).substring(11, 16);

        }

      }

      if (metaEl) {

        if (data.last_ingest_status === "RUNNING") {

          metaEl.innerHTML = `<span style="color:#38bdf8;font-weight:600;">&#9679; Auto-ingest: sinkronisasi...</span>`;

        } else if (data.last_ingest_status === "ERROR") {

          metaEl.innerHTML = `<span style="color:#f87171;font-weight:600;" title="${sanitize(data.last_ingest_error || '')}">&#9679; Auto-ingest: ERROR (lihat log)</span>`;

        } else if (data.last_ingest_status === "COMMISSIONING") {

          metaEl.innerHTML = `<span style="color:#fbbf24;" title="Sensor belum di air">&#9679; Auto-ingest: commissioning (${lastTimeStr}) | Next: <span id="autoIngestCountdown">${nextIngestSeconds}s</span></span>`;

        } else {

          metaEl.innerHTML = `<span style="color:#86efac;">&#9679; Auto-ingest: aktif (tiap 10 mnt)</span> | Terakhir: ${lastTimeStr} | Next: <span id="autoIngestCountdown">${nextIngestSeconds}s</span>`;

        }

      }

    } catch (err) {

      console.warn("Gagal memuat status auto-ingest:", err);

    }

  }

  function startIngestCountdown() {

    setInterval(() => {

      if (nextIngestSeconds > 0) {

        nextIngestSeconds--;

        const countdownEl = document.getElementById("autoIngestCountdown");

        if (countdownEl) {

          countdownEl.textContent = `${nextIngestSeconds}s`;

        }

      }

    }, 1000);

    // Polling status ingest tiap 30 detik

    setInterval(loadIngestStatus, 30000);

  }

  // --- Master Refresh Sequence ---

  async function refreshAll() {

    const refreshBtn = document.getElementById("btnGlobalRefresh");

    if (refreshBtn) refreshBtn.disabled = true;

    try {

      await Promise.all([

        loadLatestData(),

        loadForecastData(),

        loadEventsData(),

        loadSourcePointAndReach(),

        loadDownstreamImpact(),

        loadTimeseriesChart(),

        loadValidationStatus(),

        loadIngestStatus(),

      ]);

    } catch (e) {

      console.error("Error refreshing data:", e);

    } finally {

      if (refreshBtn) refreshBtn.disabled = false;

      countdownSeconds = REFRESH_INTERVAL_SEC;

    }

  }

  // --- Countdown Timer Setup ---

  function startRefreshTimer() {

    const countdownEl = document.getElementById("refreshCountdown");

    setInterval(() => {

      countdownSeconds--;

      if (countdownEl) countdownEl.textContent = `${countdownSeconds}s`;

      if (countdownSeconds <= 0) {

        countdownSeconds = REFRESH_INTERVAL_SEC;

        refreshAll();

      }

    }, 1000);

  }

  // --- DOM Content Loaded Entrypoint ---

  document.addEventListener("DOMContentLoaded", async () => {

    startWibClock();

    initMap();

    initTabs();

    initChartDock();

    await loadGisLayers();

    await refreshAll();

    startRefreshTimer();

    startIngestCountdown();

    const syncBtn = document.getElementById("btnSyncSheet");

    if (syncBtn) {

      syncBtn.addEventListener("click", async () => {

        const origHtml = syncBtn.innerHTML;

        syncBtn.disabled = true;

        syncBtn.innerHTML = `<span>Menarik...</span>`;

        try {

          const resp = await fetch("/api/sync_sheet", { method: "POST" });

          const res = await resp.json();

          if (res.status === "ok") {

            alert(`Sinkronisasi Google Sheets Berhasil!\n\nTotal pembacaan: ${res.stats.valid_readings} baris\nBaris agregasi 10m: ${res.stats.aggregated_rows} baris\nPipeline: 100% Terbarui.`);

            await refreshAll();

          } else {

            alert(`Sinkronisasi: ${res.message || res.status}`);

            await refreshAll();

          }

        } catch (err) {

          alert(`Gagal menghubungi server untuk sinkronisasi Google Sheets: ${err}`);

        } finally {

          syncBtn.disabled = false;

          syncBtn.innerHTML = origHtml;

        }

      });

    }

    const refreshBtn = document.getElementById("btnGlobalRefresh");

    if (refreshBtn) {

      refreshBtn.addEventListener("click", () => {

        countdownSeconds = REFRESH_INTERVAL_SEC;

        refreshAll();

      });

    }

  });

})();

