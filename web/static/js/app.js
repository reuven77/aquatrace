/**
 * AQUATRACE Operational Dashboard - Main Application Script
 * Arsitektur 5 Stasiun Fisik (S1-S5) & 4 Parameter (TDS, EC, Turbidity, Suhu).
 * Baseline 30 Menit Pertama per Stasiun & Danger Line:
 *   Normal: |Z| <= 2 | Waspada: 2 < |Z| < 3 | Awas: |Z| >= 3
 */

(function () {
  "use strict";

  const REFRESH_INTERVAL_SEC = 60;
  let countdownSeconds = REFRESH_INTERVAL_SEC;
  let map = null;
  let baseLayers = {};
  let currentBasemap = "satellite";

  let layerRiver = null;
  let layerRiverUpstream = null;
  let layerStations = null;
  let layerReach = null;
  let layerSource = null;
  let layerDownstream = null;

  let chartInstance = null;
  let cachedLatest = null;
  let cachedForecast = null;
  let coordMap = {};

  const STATUS_COLORS = {
    NORMAL: "#10b981",
    WARNING: "#eab308",
    WASPADA: "#eab308",
    ANOMALI: "#dc2626",
    AWAS: "#dc2626",
    NO_DATA: "#64748b",
    EXCLUDED: "#64748b",
  };

  function toDangerLabel(status) {
    const s = String(status || "NORMAL").toUpperCase();
    if (s === "ANOMALI" || s === "AWAS") return "AWAS";
    if (s === "WARNING" || s === "WASPADA") return "WASPADA";
    if (s === "NORMAL") return "NORMAL";
    if (s === "NO_DATA") return "NO_DATA";
    return s;
  }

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
      const dateParts = new Intl.DateTimeFormat("en-CA", {
        ...opt,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(d);
      const timeParts = new Intl.DateTimeFormat("id-ID", {
        ...opt,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
        .format(d)
        .replace(/\./g, ":");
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

  function startWibClock() {
    const clockEl = document.getElementById("clockWib");
    const dateEl = document.getElementById("clockDate");

    function tick() {
      const now = new Date();
      const optionsTime = {
        timeZone: "Asia/Jakarta",
        hour12: false,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      };
      const optionsDate = {
        timeZone: "Asia/Jakarta",
        year: "numeric",
        month: "short",
        day: "numeric",
      };
      if (clockEl) clockEl.textContent = now.toLocaleTimeString("id-ID", optionsTime) + " WIB";
      if (dateEl) dateEl.textContent = now.toLocaleDateString("id-ID", optionsDate);
    }

    tick();
    setInterval(tick, 1000);
  }

  function initMap() {
    map = L.map("map", {
      center: [-6.153, 106.622],
      zoom: 13,
      zoomControl: true,
    });

    baseLayers.satellite = L.tileLayer("https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}", {
      maxZoom: 20,
      attribution: "&copy; Google Maps",
    });

    baseLayers.osm = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/">OpenStreetMap</a> contributors',
    });

    baseLayers.gray = L.tileLayer("https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png", {
      maxZoom: 19,
      attribution: "&copy; CartoDB",
    });

    baseLayers.satellite.addTo(map);

    layerRiver = L.layerGroup().addTo(map);
    layerRiverUpstream = L.layerGroup().addTo(map);
    layerReach = L.layerGroup().addTo(map);
    layerDownstream = L.layerGroup(); // default off agar garis lurus tidak menutupi peta
    layerStations = L.layerGroup().addTo(map);
    layerSource = L.layerGroup().addTo(map);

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

  async function loadGisLayers() {
    try {
      const [riverGeo, upstreamGeo, stationsGeo] = await Promise.all([
        fetchJson("/gis/river.geojson"),
        fetchJson("/gis/river_upstream_s1.geojson"),
        fetchJson("/gis/stations.geojson"),
      ]);

      layerRiver.clearLayers();
      const riverLayer = L.geoJSON(riverGeo, {
        style: () => ({
          color: "#00b4d8",
          weight: 4.5,
          opacity: 0.95,
        }),
      }).addTo(layerRiver);

      try {
        if (riverLayer.getBounds && riverLayer.getBounds().isValid()) {
          map.fitBounds(riverLayer.getBounds(), { padding: [40, 40] });
        }
      } catch (e) {
        console.warn("fitBounds sungai dilewati:", e);
      }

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

  function updateStatusRibbon(latest) {
    const ribbon = document.getElementById("statusRibbon");
    const statusTextEl = document.getElementById("statusAlertText");
    const stationFirstEl = document.getElementById("statusFirstStation");
    const reachEl = document.getElementById("statusCandidateReach");
    const consistencyEl = document.getElementById("statusConsistency");

    const rawStatus = String(latest.system_status || "NORMAL").toUpperCase();
    const hasAnomaly = Boolean(latest.active_anomaly);

    let alertClass = "status-normal";
    let alertLabel = "NORMAL (|Z| <= 2)";

    if (hasAnomaly || rawStatus === "ANOMALI" || rawStatus === "AWAS") {
      alertClass = "status-awas";
      alertLabel = "AWAS (|Z| >= 3)";
    } else if (rawStatus === "WARNING" || rawStatus === "WASPADA") {
      alertClass = "status-waspada";
      alertLabel = "WASPADA (2 < |Z| < 3)";
    } else if (rawStatus === "NORMAL") {
      alertClass = "status-normal";
      alertLabel = "NORMAL (|Z| <= 2)";
    } else {
      alertClass = "status-nodata";
      alertLabel = "NO DATA";
    }

    if (ribbon) ribbon.className = `status-ribbon ${alertClass}`;
    if (statusTextEl) statusTextEl.textContent = `DANGER LINE: ${alertLabel}`;
    if (stationFirstEl) stationFirstEl.textContent = latest.first_detected_station || "-";
    if (reachEl) reachEl.textContent = latest.candidate_reach || "tidak ada anomali";

    const consistencyScore = latest.consistency_score_percent ?? latest.confidence_percent;
    if (consistencyEl) {
      consistencyEl.textContent =
        consistencyScore !== null && consistencyScore !== undefined ? `${consistencyScore}%` : "-";
      if (latest.consistency_score_note) {
        consistencyEl.title = latest.consistency_score_note;
      }
    }

    const pipelineTsEl = document.getElementById("pipelineTimestamp");
    if (pipelineTsEl) {
      pipelineTsEl.textContent = formatWibDateTime(latest.generated_at);
    }
  }

  function renderStationMarkers(stationStatusList, forecastData) {
    layerStations.clearLayers();
    const forecastMap = (forecastData && forecastData.latest_by_station) || {};

    stationStatusList.forEach((st) => {
      const sid = String(st.station_id || "").toUpperCase();
      const geom = coordMap[sid] || {};
      const lat = st.lat ?? geom.lat;
      const lon = st.lon ?? geom.lon;

      if (lat === undefined || lon === undefined || lat === null || lon === null) return;

      const rawStatus = String(st.status || st.overall_status || "NORMAL").toUpperCase();
      const dangerLabel = toDangerLabel(st.danger_level || rawStatus);
      const isAnomaly = dangerLabel === "AWAS";
      const color = STATUS_COLORS[dangerLabel] || STATUS_COLORS[rawStatus] || STATUS_COLORS.NORMAL;
      const fc = forecastMap[sid] || {};
      const sheetBadge =
        rawStatus === "NO_DATA" && st.sheet_configured === false
          ? "MENUNGGU LINK SHEET"
          : "STASIUN FISIK";

      const popupHtml = `
        <div class="station-popup-card">
          <div class="station-popup-header">
            <div class="station-popup-title">Stasiun ${sid}</div>
            <span class="badge badge-physical">${sheetBadge}</span>
          </div>
          <div class="station-popup-body">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
              <span style="font-weight:700; color:#475569;">Danger Line:</span>
              <span class="badge badge-${rawStatus.toLowerCase()}">${dangerLabel}</span>
            </div>
            <div class="station-param-grid" style="grid-template-columns: repeat(2, 1fr);">
              <div class="station-param-box">
                <div class="station-param-label">TDS</div>
                <div class="station-param-val">${fmt(st.tds, 1)} <span style="font-size:0.6rem;">ppm</span></div>
              </div>
              <div class="station-param-box">
                <div class="station-param-label">EC</div>
                <div class="station-param-val">${fmt(st.ec, 1)} <span style="font-size:0.6rem;">µS/cm</span></div>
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
              <div>• Max |Z|: <strong>${fmt(st.max_abs_z, 2)}</strong> (${sanitize(st.dominant_parameter)})</div>
              <div>• Chainage: <strong>${fmt(st.chainage_km ?? geom.chainage_km, 2)} km</strong></div>
            </div>
            <div class="forecast-mini-box">
              <div style="font-weight:700; color:#1e293b; margin-bottom:2px;">Nowcasting (+20 mnt):</div>
              <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:4px;">
                <span>TDS: ${fmt(fc.predicted_tds, 1)}</span>
                <span>EC: ${fmt(fc.predicted_ec, 1)}</span>
                <span>Turb: ${fmt(fc.predicted_turbidity, 1)}</span>
              </div>
              <div style="margin-top:2px;">Dampak: <span class="badge badge-${(fc.impact_level || "rendah").toLowerCase()}">${String(fc.impact_level || "RENDAH").toUpperCase()}</span></div>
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

  async function loadSourcePointAndReach() {
    try {
      const data = await fetchJson("/api/source-point");
      const events = Array.isArray(data.events) ? data.events : [];

      layerReach.clearLayers();
      layerSource.clearLayers();

      const tbody = document.getElementById("sourcePointTableBody");
      if (!events.length) {
        if (tbody)
          tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:#64748b;">Belum ada estimasi titik sumber aktif.</td></tr>`;
        return;
      }

      const rowsHtml = [];
      events.forEach((ev) => {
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
            { color: "#f97316", weight: 7, opacity: 0.85 }
          ).addTo(layerReach);
        }

        if (ev.estimated_source_lat != null && ev.estimated_source_lon != null) {
          const diamondIcon = L.divIcon({
            className: "source-diamond-icon",
            iconSize: [16, 16],
            iconAnchor: [8, 8],
          });

          L.marker([ev.estimated_source_lat, ev.estimated_source_lon], { icon: diamondIcon })
            .bindPopup(`
              <div style="padding:10px 12px; font-size:12px; line-height:1.4;">
                <div style="font-weight:800; color:#dc2626; margin-bottom:4px; font-size:13px;">Kandidat Sumber Bermasalah</div>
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

  async function loadDownstreamImpact() {
    try {
      const data = await fetchJson("/api/downstream");
      const preds = Array.isArray(data.predictions) ? data.predictions : [];

      layerDownstream.clearLayers();
      const tbody = document.getElementById("downstreamTableBody");

      if (!preds.length) {
        if (tbody)
          tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:#64748b;">Belum ada prediksi dampak hilir.</td></tr>`;
        return;
      }

      const rowsHtml = [];
      preds.forEach((pred) => {
        const fromSid = pred.origin_station || pred.from_station || "S1";
        const toSid = pred.station_id || pred.to_station || "-";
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
                <div>Puncak EC: <strong>${fmt(pred.predicted_peak_ec)} µS/cm</strong></div>
                <div>Puncak Turbidity: <strong>${fmt(pred.predicted_peak_turbidity)} NTU</strong></div>
                <div>Level Dampak: <span class="badge badge-${impact}">${impact.toUpperCase()}</span></div>
              </div>
            `)
            .addTo(layerDownstream);
        }

        const errMin = pred.arrival_error_minutes ?? pred.actual_arrival_difference_minutes;
        rowsHtml.push(`
          <tr>
            <td><strong>${sanitize(pred.event_id)}</strong></td>
            <td>${fromSid} &rarr; ${toSid}</td>
            <td>${sanitize(pred.predicted_arrival_time)}</td>
            <td>${fmt(pred.predicted_peak_tds)}</td>
            <td>${fmt(pred.predicted_peak_turbidity)}</td>
            <td><span class="badge badge-${impact}">${impact.toUpperCase()}</span></td>
            <td>${fmt(errMin, 1)} mnt</td>
          </tr>
        `);
      });

      if (tbody) tbody.innerHTML = rowsHtml.join("");
    } catch (err) {
      console.warn("Gagal memuat downstream impact:", err);
    }
  }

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

      const onlineCount = stations.filter((s) => String(s.status || s.overall_status).toUpperCase() !== "NO_DATA").length;
      if (cardStationsOnline) cardStationsOnline.textContent = `${onlineCount} / ${stations.length || 5}`;

      const anomCount = stations.filter((s) => {
        const st = String(s.status || s.overall_status).toUpperCase();
        return st === "ANOMALI" || st === "AWAS";
      }).length;
      if (cardAnomalies) cardAnomalies.textContent = anomCount;

      let maxZ = null;
      stations.forEach((s) => {
        if (s.max_abs_z !== null && s.max_abs_z !== undefined && !isNaN(s.max_abs_z)) {
          if (maxZ === null || s.max_abs_z > maxZ) maxZ = s.max_abs_z;
        }
      });
      if (cardMaxZ) cardMaxZ.textContent = maxZ !== null ? fmt(maxZ, 2) : "-";

      if (cardVelocity) {
        cardVelocity.textContent = latest.propagation_velocity_m_per_s
          ? `${fmt(latest.propagation_velocity_m_per_s)} m/s`
          : "-";
      }

      const tbody = document.getElementById("stationTableBody");
      if (tbody) {
        tbody.innerHTML = stations
          .map((st) => {
            const sid = st.station_id || "-";
            const rawStatus = String(st.status || st.overall_status || "NORMAL").toUpperCase();
            const dangerLabel = toDangerLabel(st.danger_level || rawStatus);
            const titleAttr = st.status_note ? `title="${sanitize(st.status_note)}"` : "";
            return `
              <tr ${titleAttr}>
                <td><strong>${sid}</strong></td>
                <td><span class="badge badge-${rawStatus.toLowerCase()}">${dangerLabel}</span></td>
                <td>${fmt(st.tds, 1)}</td>
                <td>${fmt(st.ec, 1)}</td>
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

  async function loadForecastData() {
    try {
      const forecast = await fetchJson("/api/forecast");
      cachedForecast = forecast;
      if (cachedLatest && Array.isArray(cachedLatest.station_status)) {
        renderStationMarkers(cachedLatest.station_status, cachedForecast);
      }

      let rows = [];
      const horizonsMap = forecast.latest_horizons_by_station || {};
      if (Object.keys(horizonsMap).length > 0) {
        ["S1", "S2", "S3", "S4", "S5"].forEach((st) => {
          if (Array.isArray(horizonsMap[st])) {
            rows.push(...horizonsMap[st]);
          }
        });
      }
      if (rows.length === 0) {
        rows = Object.values(forecast.latest_by_station || {});
      }

      const tbody = document.getElementById("forecastTableBody");
      if (tbody) {
        if (!rows.length) {
          tbody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:#64748b;">Belum ada data nowcasting.</td></tr>`;
          return;
        }
        tbody.innerHTML = rows
          .map((r) => {
            const impact = String(r.impact_level || "rendah").toLowerCase();
            return `
              <tr>
                <td><strong>${r.station_id || "-"}</strong></td>
                <td>+${fmt(r.horizon_minutes, 0)}m</td>
                <td>${fmt(r.predicted_tds, 1)}</td>
                <td>${fmt(r.predicted_ec, 1)}</td>
                <td>${fmt(r.predicted_turbidity, 1)}</td>
                <td>${fmt(r.predicted_temperature, 1)}</td>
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

  async function loadTimeseriesChart() {
    const station = document.getElementById("chartStationSelect")?.value || "S1";
    const parameter = document.getElementById("chartParamSelect")?.value || "turbidity";
    const limit = document.getElementById("chartLimitSelect")?.value || 120;

    const url = `/api/timeseries?station=${encodeURIComponent(station)}&parameter=${encodeURIComponent(parameter)}&limit=${encodeURIComponent(limit)}`;

    try {
      const data = await fetchJson(url);
      const labels = data.labels || [];
      const values = data.values || [];
      const dl = data.danger_lines || {};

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
        ec: "µS/cm",
        temperature: "°C",
      };

      const lineColors = {
        turbidity: "#2563eb",
        tds: "#0d9488",
        ec: "#7c3aed",
        temperature: "#f97316",
      };

      const currentColor = lineColors[parameter] || "#2563eb";
      const datasets = [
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
      ];

      // Tambahkan garis Baseline 30m & Danger Line (Waspada |Z|=2, Awas |Z|=3) bila ada data
      if (formattedLabels.length > 0 && dl.baseline_median !== undefined) {
        datasets.push({
          label: `Baseline 30m (${fmt(dl.baseline_median, 1)})`,
          data: Array(formattedLabels.length).fill(dl.baseline_median),
          borderColor: "#10b981",
          borderWidth: 1.4,
          borderDash: [3, 4],
          pointRadius: 0,
          fill: false,
        });
      }
      if (formattedLabels.length > 0 && dl.waspada_upper !== undefined) {
        datasets.push({
          label: `Danger Line Waspada |Z|=2 (${fmt(dl.waspada_upper, 1)})`,
          data: Array(formattedLabels.length).fill(dl.waspada_upper),
          borderColor: "#eab308",
          borderWidth: 1.5,
          borderDash: [6, 4],
          pointRadius: 0,
          fill: false,
        });
      }
      if (formattedLabels.length > 0 && dl.awas_upper !== undefined) {
        datasets.push({
          label: `Danger Line Awas |Z|=3 (${fmt(dl.awas_upper, 1)})`,
          data: Array(formattedLabels.length).fill(dl.awas_upper),
          borderColor: "#dc2626",
          borderWidth: 1.8,
          borderDash: [5, 3],
          pointRadius: 0,
          fill: false,
        });
      }

      if (chartInstance) {
        chartInstance.destroy();
      }

      chartInstance = new Chart(ctx, {
        type: "line",
        data: {
          labels: formattedLabels,
          datasets: datasets,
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
      if (!dock.classList.contains("collapsed") && chartInstance) {
        setTimeout(() => chartInstance.resize(), 60);
      }
      if (map) {
        setTimeout(() => map.invalidateSize(), 60);
      }
    }

    let resizeTimer = null;
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        if (map) map.invalidateSize();
        if (chartInstance && dock && !dock.classList.contains("collapsed")) {
          chartInstance.resize();
        }
      }, 120);
    });

    if (toggleBtn)
      toggleBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggle();
      });
    if (dockHeader) dockHeader.addEventListener("click", toggle);

    ["chartStationSelect", "chartParamSelect", "chartLimitSelect"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener("change", loadTimeseriesChart);
    });

    const refreshBtn = document.getElementById("btnRefreshChart");
    if (refreshBtn) refreshBtn.addEventListener("click", loadTimeseriesChart);
  }

  async function loadValidationStatus() {
    try {
      const data = await fetchJson("/api/validation");
      if (!data) return;
      const layers = data.layers || {};

      const syn = layers.synthetic || {};
      const synBadge = document.getElementById("layerSyntheticBadge");
      const synSource = document.getElementById("layerSyntheticSource");
      if (synBadge) {
        synBadge.textContent = syn.status || "UNKNOWN";
        synBadge.className = syn.status === "ACTIVE" ? "badge badge-normal" : "badge badge-anomali";
      }
      if (synSource) synSource.textContent = syn.source || "-";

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

      const vcal = data.virtual_calibration || {};
      const vcalBadge = document.getElementById("virtualCalibStatusBadge");
      const vcalVel = document.getElementById("virtualVelocityText");
      const vcalScen = document.getElementById("virtualScenarioText");
      const vcalList = document.getElementById("virtualInferenceList");
      if (vcalBadge) {
        vcalBadge.textContent = vcal.status || "FALLBACK";
        vcalBadge.className = vcal.status === "CALIBRATED" ? "badge badge-normal" : "badge badge-warning";
      }
      if (vcalVel && vcal.flow_velocity_assumption) {
        const dVel = vcal.flow_velocity_assumption.dry !== undefined ? vcal.flow_velocity_assumption.dry : 0.5;
        const wVel = vcal.flow_velocity_assumption.wet !== undefined ? vcal.flow_velocity_assumption.wet : 1.5;
        vcalVel.textContent = `${dVel} m/s (dry) | ${wVel} m/s (wet)`;
      }
      if (vcalScen) vcalScen.textContent = vcal.default_scenario || "dry_season";
      if (vcalList) {
        const tags = vcal.inference_tags || [];
        if (tags.length > 0) {
          vcalList.innerHTML = tags
            .map((t) => `<li><strong>INFERENCE:</strong> ${sanitize(t.replace(/^INFERENCE:?\s*/i, ""))}</li>`)
            .join("");
        } else {
          vcalList.innerHTML = "<li>Tidak ada tag inference.</li>";
        }
      }

      const tbody = document.getElementById("validationTableBody");
      if (tbody) {
        const rows = data.comparison_table || [];
        if (rows.length === 0) {
          tbody.innerHTML =
            '<tr><td colspan="4" style="text-align:center;">Laporan validasi belum tersedia. Jalankan src/validate_baseline.py</td></tr>';
        } else {
          tbody.innerHTML = rows
            .map((r) => {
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
            })
            .join("");
        }
      }
    } catch (err) {
      console.warn("Gagal memuat status validasi:", err);
    }
  }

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
          metaEl.innerHTML = `<span style="color:#f87171;font-weight:600;" title="${sanitize(data.last_ingest_error || "")}">&#9679; Auto-ingest: ERROR (lihat log)</span>`;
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
        if (countdownEl) countdownEl.textContent = `${nextIngestSeconds}s`;
      }
    }, 1000);
    setInterval(loadIngestStatus, 30000);
  }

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
            const cfgSt = (res.stats.configured_stations || ["S1"]).join(", ");
            const waitSt = (res.stats.missing_url_stations || []).join(", ") || "-";
            alert(
              `Sinkronisasi Google Sheets Berhasil!\n\nStasiun Aktif: ${cfgSt}\nMenunggu Link: ${waitSt}\nPembacaan Valid: ${res.stats.valid_readings} baris\nBaris Agregasi 10m: ${res.stats.aggregated_rows} baris`
            );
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
