/* Home Control Center — Native Home Assistant Sidebar Panel (zero external dependencies) */

const RING_PALETTE = ["#38BDF8", "#F43F5E", "#34D399", "#F59E0B", "#FB923C", "#A855F7", "#E2E8F0"];

const LAYOUTS = [
  {
    id: "hw_left",
    title: "HomeWizard Klassiek",
    desc: "Grote energie-cirkel links, neven-cirkels & balken rechts",
    icon: `<svg viewBox="0 0 80 50"><circle cx="23" cy="25" r="15" fill="none" stroke="currentColor" stroke-width="3.5"/><circle cx="52" cy="16" r="7" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.8"/><circle cx="52" cy="34" r="7" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.8"/><line x1="65" y1="14" x2="76" y2="14" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" opacity="0.6"/><line x1="65" y1="25" x2="76" y2="25" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" opacity="0.6"/><line x1="65" y1="36" x2="76" y2="36" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" opacity="0.6"/></svg>`,
  },
  {
    id: "hero_center",
    title: "Midden-focus",
    desc: "Grote energie-cirkel in het midden met cirkels eromheen",
    icon: `<svg viewBox="0 0 80 50"><circle cx="40" cy="26" r="13" fill="none" stroke="currentColor" stroke-width="3.5"/><circle cx="15" cy="16" r="6.5" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/><circle cx="15" cy="36" r="6.5" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/><circle cx="65" cy="16" r="6.5" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/><circle cx="65" cy="36" r="6.5" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/></svg>`,
  },
  {
    id: "hero_top",
    title: "Boven-focus",
    desc: "Grote energie-cirkel boven, neven-cirkels eronder (top in portret)",
    icon: `<svg viewBox="0 0 80 50"><circle cx="40" cy="17" r="11" fill="none" stroke="currentColor" stroke-width="3.2"/><circle cx="18" cy="40" r="6" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/><circle cx="40" cy="40" r="6" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/><circle cx="62" cy="40" r="6" fill="none" stroke="currentColor" stroke-width="2.2" opacity="0.8"/></svg>`,
  },
  {
    id: "grid_even",
    title: "Gelijk raster",
    desc: "Alle energie-cirkels even groot in een strak raster",
    icon: `<svg viewBox="0 0 80 50"><circle cx="20" cy="16" r="8" fill="none" stroke="currentColor" stroke-width="2.5"/><circle cx="40" cy="16" r="8" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.8"/><circle cx="60" cy="16" r="8" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.8"/><circle cx="20" cy="36" r="8" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.8"/><circle cx="40" cy="36" r="8" fill="none" stroke="currentColor" stroke-width="2.5" opacity="0.8"/></svg>`,
  },
];

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function defaultGoalForUnit(unit) {
  const u = (unit || "").trim();
  if (u === "W") return 3000;
  if (u === "kW") return 5;
  if (u === "kWh") return 25;
  if (u === "Wh") return 25000;
  if (u === "m³" || u === "m3") return 10;
  if (u === "L" || u === "l") return 500;
  if (u === "°C" || u === "C") return 30;
  if (u === "%") return 100;
  if (u === "€" || u === "EUR") return 20;
  return 100;
}

function hexToRgba(hex, alpha) {
  const clean = (hex || "#A855F7").replace("#", "");
  if (clean.length !== 6) return `rgba(168,85,247,${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

function formatVal(val, unit) {
  if (val === null || val === undefined || Number.isNaN(val)) return "--";
  const n = Number(val);
  if (unit === "W") return `${Math.round(Math.abs(n))}`;
  if (unit === "m³" || unit === "m3" || unit === "€" || unit === "EUR") return n.toFixed(2);
  if (Math.abs(n) >= 100) return `${Math.round(n)}`;
  if (Math.abs(n) >= 10) return n.toFixed(1);
  return n.toFixed(2).replace(/\.00$/, "");
}

class HomeControlCenterPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._narrow = false;
    this._config = null;
    this._loading = false;
    this._saving = false;
    this._selectedId = null;
    this._draft = null;
    this._dirty = false;
    this._tab = "energy"; // "energy" | "general"
    this._previewSimulateExport = false;
    this._previewOrientation = "auto"; // "auto" | "landscape" | "portrait"
    this._pairingCode = null;
    this._toast = null;
    this._toastTimer = null;
    this._sensorSearch = "";
    this._sensorEnergyOnly = false;
    this._widgetSearch = "";
    this._ota = null;
    this._otaLoading = false;
    this._otaBusy = false;
    this._otaPollTimer = null;
    this._alarmUsers = null;
    this._alarmBusy = false;
    this._alarmNewKind = "permanent";
  }

  disconnectedCallback() {
    if (this._otaPollTimer) {
      clearInterval(this._otaPollTimer);
      this._otaPollTimer = null;
    }
    if (this._toastTimer) {
      clearTimeout(this._toastTimer);
      this._toastTimer = null;
    }
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first && hass) {
      this._loadConfig();
    }
  }

  set narrow(val) {
    const changed = this._narrow !== Boolean(val);
    this._narrow = Boolean(val);
    if (changed && this._config) this._render();
  }

  connectedCallback() {
    this._render();
    if (this._hass && !this._config && !this._loading) {
      this._loadConfig();
    }
  }

  _showToast(message, isError = false) {
    this._toast = { message, isError };
    if (this._toastTimer) clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      this._toast = null;
      this._render();
    }, 3500);
    this._render();
  }

  async _loadConfig(preferId = null) {
    if (!this._hass) return;
    this._loading = true;
    this._render();
    try {
      const data = await this._hass.callApi("GET", "home_control_center/admin/config");
      this._config = data;
      const targetId = preferId || this._selectedId;
      const found = (data.profiles || []).find((p) => p.id === targetId);
      if (found) {
        this._selectProfile(found);
      } else if (data.profiles && data.profiles.length > 0) {
        this._selectProfile(data.profiles[0]);
      } else {
        this._startNewProfile();
      }
    } catch (err) {
      this._showToast(`Laden mislukt: ${err?.message || err}`, true);
    } finally {
      this._loading = false;
      this._render();
    }
  }

  async _loadAlarmUsers() {
    if (!this._hass) return;
    try {
      const res = await this._hass.callApi("GET", "home_control_center/admin/alarm_users");
      this._alarmUsers = res.users || [];
      this._render();
    } catch (_) {
      this._alarmUsers = [];
    }
  }

  async _alarmUserAction(payload) {
    if (!this._hass) return;
    this._alarmBusy = true;
    this._render();
    try {
      const res = await this._hass.callApi("POST", "home_control_center/admin/alarm_users", payload);
      this._alarmUsers = res.users || [];
      this._showToast(payload.action === "delete" ? "Alarmgebruiker verwijderd." : "Alarmgebruiker toegevoegd.");
    } catch (err) {
      this._showToast(err?.body?.message || err?.message || "Actie mislukt", true);
    } finally {
      this._alarmBusy = false;
      this._render();
    }
  }

  async _loadScreenshot(pid = "") {
    if (!this._hass) return;
    const q = pid ? `?meta=1&profile_id=${encodeURIComponent(pid)}` : "?meta=1";
    try {
      const info = await this._hass.callApi("GET", `home_control_center/admin/screenshot${q}`);
      this._shotMeta = info.meta || null;
      this._shotPending = !!info.pending;
      if (info.has_image && info.meta?.ts !== this._shotLoadedTs) {
        const imgQ = pid ? `?profile_id=${encodeURIComponent(pid)}&t=${Date.now()}` : `?t=${Date.now()}`;
        const resp = await this._hass.fetchWithAuth(`/api/home_control_center/admin/screenshot${imgQ}`);
        if (resp.ok) {
          const blob = await resp.blob();
          if (this._shotUrl && !this._burstBusy) URL.revokeObjectURL(this._shotUrl);
          this._shotUrl = URL.createObjectURL(blob);
          this._shotLoadedTs = info.meta?.ts;
        }
      }
      this._render();
    } catch (_) {
      // ignore if not yet available
    }
  }

  async _requestScreenshot() {
    if (!this._hass) return;
    const pid = this._selectedId || "";
    this._shotBusy = true;
    this._shotPending = true;
    const prevTs = this._shotMeta?.ts || 0;
    this._render();
    try {
      await this._hass.callApi("POST", "home_control_center/admin/screenshot/request", { profile_id: pid });
      for (let i = 0; i < 14; i++) {
        await new Promise((r) => setTimeout(r, 1200));
        await this._loadScreenshot(pid);
        if (this._shotMeta?.ts && this._shotMeta.ts !== prevTs) {
          this._showToast("Nieuwe schermafbeelding ontvangen!");
          break;
        }
      }
    } catch (err) {
      this._showToast(`Screenshot mislukt: ${err?.message || err}`, true);
    } finally {
      this._shotBusy = false;
      this._render();
    }
  }

  async _requestDeviceLogs() {
    if (!this._hass) return;
    const pid = this._selectedId || "";
    this._logsBusy = true;
    const prevTs = this._logsMeta?.ts || 0;
    this._render();
    try {
      await this._hass.callApi("POST", "home_control_center/admin/logs/request", { profile_id: pid });
      for (let i = 0; i < 14; i++) {
        await new Promise((r) => setTimeout(r, 1200));
        const q = pid ? `?profile_id=${encodeURIComponent(pid)}` : "";
        const info = await this._hass.callApi("GET", `home_control_center/admin/logs${q}`);
        if (info.has_logs) {
          this._logsText = info.logs || "";
          this._logsMeta = info.meta || null;
          if (info.meta?.ts && info.meta.ts !== prevTs) {
            this._showToast("Scherm-logs ontvangen!");
            break;
          }
        }
      }
    } catch (err) {
      this._showToast(`Logs ophalen mislukt: ${err?.message || err}`, true);
    } finally {
      this._logsBusy = false;
      this._render();
    }
  }

  async _recordVideoBurst() {
    if (!this._hass || this._burstBusy) return;
    const pid = this._selectedId || "";
    const total = 6;
    this._burstBusy = true;
    this._burstFrames = [];
    this._burstProgress = `0/${total}`;
    if (this._burstVideoUrl) {
      URL.revokeObjectURL(this._burstVideoUrl);
      this._burstVideoUrl = null;
    }
    this._render();
    try {
      for (let f = 0; f < total; f++) {
        this._burstProgress = `${f + 1}/${total}`;
        const prevTs = this._shotMeta?.ts || 0;
        await this._hass.callApi("POST", "home_control_center/admin/screenshot/request", { profile_id: pid });
        for (let i = 0; i < 10; i++) {
          await new Promise((r) => setTimeout(r, 1000));
          await this._loadScreenshot(pid);
          if (this._shotMeta?.ts && this._shotMeta.ts !== prevTs && this._shotUrl) {
            this._burstFrames.push({ url: this._shotUrl, page: this._shotMeta?.page || "?", ts: this._shotMeta.ts });
            break;
          }
        }
        this._render();
      }
      if (this._burstFrames.length >= 2) {
        // Build a downloadable WebM video from the captured frames using Canvas + MediaRecorder.
        try {
          const imgs = await Promise.all(
            this._burstFrames.map(
              (fr) =>
                new Promise((res, rej) => {
                  const im = new Image();
                  im.onload = () => res(im);
                  im.onerror = rej;
                  im.src = fr.url;
                })
            )
          );
          const canvas = document.createElement("canvas");
          canvas.width = imgs[0].naturalWidth || 800;
          canvas.height = imgs[0].naturalHeight || 1280;
          const ctx = canvas.getContext("2d");
          if (typeof MediaRecorder !== "undefined" && canvas.captureStream) {
            const stream = canvas.captureStream(1);
            const rec = new MediaRecorder(stream, { mimeType: "video/webm" });
            const chunks = [];
            rec.ondataavailable = (ev) => {
              if (ev.data && ev.data.size > 0) chunks.push(ev.data);
            };
            const done = new Promise((res) => (rec.onstop = res));
            rec.start();
            for (const im of imgs) {
              ctx.drawImage(im, 0, 0, canvas.width, canvas.height);
              await new Promise((r) => setTimeout(r, 900));
            }
            rec.stop();
            await done;
            this._burstVideoUrl = URL.createObjectURL(new Blob(chunks, { type: "video/webm" }));
          }
        } catch (_) {
          // Fallback: user still has the full thumbnail strip of frames.
        }
        this._showToast(`Opname klaar (${this._burstFrames.length} frames)!`);
      } else {
        this._showToast("Te weinig frames ontvangen voor opname.", true);
      }
    } catch (err) {
      this._showToast(`Opname mislukt: ${err?.message || err}`, true);
    } finally {
      this._burstBusy = false;
      this._burstProgress = "";
      this._render();
    }
  }

  async _loadOta(force = false) {
    if (!this._hass) return;
    this._otaLoading = true;
    this._render();
    try {
      const url = force ? "home_control_center/admin/ota?force=1" : "home_control_center/admin/ota";
      this._ota = await this._hass.callApi("GET", url);
      this._ensureOtaPolling();
    } catch (err) {
      this._showToast(`OTA-status laden mislukt: ${err?.message || err}`, true);
    } finally {
      this._otaLoading = false;
      this._render();
    }
  }

  _ensureOtaPolling() {
    const jobs = this._ota?.jobs || {};
    const anyActive = Object.values(jobs).some((j) => ["queued", "downloading", "verifying", "rebooting"].includes(j.status));
    if (anyActive && !this._otaPollTimer) {
      this._otaPollTimer = setInterval(async () => {
        if (!this._hass || this._tab !== "ota") return;
        try {
          this._ota = await this._hass.callApi("GET", "home_control_center/admin/ota");
          const cfg = await this._hass.callApi("GET", "home_control_center/admin/config");
          this._config = cfg;
          this._render();
          const stillActive = Object.values(this._ota?.jobs || {}).some((j) =>
            ["queued", "downloading", "verifying", "rebooting"].includes(j.status)
          );
          if (!stillActive && this._otaPollTimer) {
            clearInterval(this._otaPollTimer);
            this._otaPollTimer = null;
          }
        } catch (_) {}
      }, 3000);
    } else if (!anyActive && this._otaPollTimer) {
      clearInterval(this._otaPollTimer);
      this._otaPollTimer = null;
    }
  }

  async _otaAction(payload) {
    if (!this._hass) return;
    this._otaBusy = true;
    this._render();
    try {
      const res = await this._hass.callApi("POST", "home_control_center/admin/ota", payload);
      if (payload.action === "save_settings") {
        this._showToast("OTA-instellingen opgeslagen.");
      } else if (payload.action === "trigger" || payload.action === "trigger_all") {
        this._showToast(`Firmware ${res.version || ""} klaargezet — scherm start update binnen enkele seconden.`);
      } else if (payload.action === "cancel") {
        this._showToast("Update geannuleerd.");
      }
      await this._loadOta(false);
    } catch (err) {
      this._showToast(err?.body?.message || err?.message || "OTA-actie mislukt", true);
    } finally {
      this._otaBusy = false;
      this._render();
    }
  }

  async _uploadOtaBinary(profileId, file) {
    if (!this._hass || !file) return;
    this._otaBusy = true;
    this._render();
    try {
      const token = this._hass.auth?.data?.access_token;
      const ver = encodeURIComponent(file.name.replace(/\.bin$/i, "").slice(0, 20) || "custom");
      const resp = await fetch(
        `/api/home_control_center/admin/ota/upload?profile_id=${encodeURIComponent(profileId)}&version=${ver}`,
        {
          method: "POST",
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          body: file,
        }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.message || `HTTP ${resp.status}`);
      this._showToast("Lokale firmware geverifieerd en klaargezet voor het scherm!");
      await this._loadOta(false);
    } catch (err) {
      this._showToast(err?.message || "Uploaden mislukt", true);
    } finally {
      this._otaBusy = false;
      this._render();
    }
  }

  _selectProfile(prof) {
    this._selectedId = prof.id;
    this._draft = JSON.parse(JSON.stringify(prof));
    this._dirty = false;
  }

  _startNewProfile() {
    const firstArea = this._config?.areas?.[0]?.id || "";
    const defSolar = this._config?.ha_energy_defaults?.solar_power || "";
    this._selectedId = "__new__";
    this._draft = {
      id: "",
      name: "",
      area: firstArea,
      area_name: "",
      media_player: "",
      widgets: [],
      paired: false,
      online: false,
      last_seen_s: null,
      firmware: null,
      display: { rotation: 90, brightness: 100, idle_timeout_s: 60 },
      energy: {
        layout: "hw_left",
        hero: {
          entity_id: "",
          goal: 5000,
          import_color: "#A855F7",
          export_color: "#22C55E",
        },
        solar: {
          enabled: false,
          entity_id: defSolar,
          goal: 3000,
          color: "#F59E0B",
        },
        rings: [],
        bars: [],
        devices: [],
        favorites: [],
      },
      energy_live: null,
      ambient: { weather_entity: "", calendars: [], max_events: 3, lookahead_hours: 12 },
      security: { alarm_entity: "" },
      cameras: [],
      assist: { tts_player: "", quick_prompts: [] },
      radio_favorites: [],
    };
    this._dirty = true;
    this._tab = "general";
  }

  _sensorById(eid) {
    return (this._config?.sensors || []).find((s) => s.id === eid) || null;
  }

  _liveValueForEntity(eid) {
    if (!eid) return { numeric: null, unit: "", name: "" };
    // Prefer today-delta from energy_live if matching ring/bar/hero!
    const live = this._draft?.energy_live;
    if (live) {
      for (const list of [live.rings || [], live.bars || [], live.devices || []]) {
        const hit = list.find((item) => item.id === eid);
        if (hit) {
          const num = hit.numeric !== undefined && hit.numeric !== null
            ? Number(hit.numeric)
            : (hit.state !== null && hit.state !== undefined ? Number(hit.state) : null);
          return { numeric: Number.isNaN(num) ? null : num, unit: hit.unit || "", name: hit.name || eid };
        }
      }
    }
    const s = this._sensorById(eid);
    if (!s) return { numeric: null, unit: "", name: eid };
    const num = s.state !== null && s.state !== undefined ? Number(s.state) : null;
    return { numeric: Number.isNaN(num) ? null : num, unit: s.unit || "", name: s.name || eid };
  }

  async _saveProfile() {
    if (!this._draft || !this._hass) return;
    this._saving = true;
    this._render();
    try {
      const payload = {
        id: this._draft.id || undefined,
        name: this._draft.name,
        area: this._draft.area,
        media_player: this._draft.media_player || null,
        widgets: this._draft.widgets || [],
        display: this._draft.display,
        energy: this._draft.energy,
        ambient: this._draft.ambient,
        security: this._draft.security,
        cameras: this._draft.cameras,
        assist: this._draft.assist,
      };
      const res = await this._hass.callApi("POST", "home_control_center/admin/profile", payload);
      this._dirty = false;
      this._showToast("Instellingen opgeslagen — scherm haalt wijzigingen automatisch op.");
      await this._loadConfig(res.profile_id);
    } catch (err) {
      const msg = err?.body?.message || err?.message || "Opslaan mislukt";
      this._showToast(msg, true);
      this._saving = false;
      this._render();
    }
  }

  async _issuePairCode() {
    if (!this._hass) return;
    try {
      const res = await this._hass.callApi("POST", "home_control_center/admin/profile/action", {
        action: "pair",
      });
      this._pairingCode = res.code;
      this._render();
    } catch (err) {
      this._showToast(err?.body?.message || "Koppelcode aanmaken mislukt", true);
    }
  }

  async _profileAction(action, extra = {}) {
    if (!this._hass || !this._draft?.id) return;
    if (action === "delete" && !window.confirm(`Scherm "${this._draft.name}" definitief verwijderen?`)) {
      return;
    }
    if (action === "revoke" && !window.confirm(`Koppeling van "${this._draft.name}" verbreken?`)) {
      return;
    }
    try {
      await this._hass.callApi("POST", "home_control_center/admin/profile/action", {
        action,
        profile_id: this._draft.id,
        ...extra,
      });
      const label =
        action === "delete"
          ? "Scherm verwijderd."
          : action === "revoke"
            ? "Scherm ontkoppeld — maak een nieuwe koppelcode aan."
            : "Bijgewerkt.";
      this._showToast(label);
      if (action === "delete") this._selectedId = null;
      await this._loadConfig();
    } catch (err) {
      this._showToast(err?.body?.message || "Actie mislukt", true);
    }
  }

  _buildArcSvg(cx, cy, r, strokeW, pct, color, valueText, unitText, labelText, isHero = false, isMini = false) {
    const clamped = Math.max(0, Math.min(100, pct || 0));
    const circ = 2 * Math.PI * r;
    const dashLen = clamped > 0 ? Math.max(circ * 0.02, (circ * clamped) / 100) : 0;
    const trackColor = hexToRgba(color, 0.22);
    const valSize = isHero ? 38 : isMini ? 16 : 22;
    const unitSize = isHero ? 15 : isMini ? 10 : 12;
    const lblSize = isMini ? 9 : 10;

    return `
      <g>
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${trackColor}" stroke-width="${strokeW}" />
        ${
          dashLen > 0
            ? `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${esc(color)}" stroke-width="${strokeW}"
                stroke-linecap="round"
                stroke-dasharray="${dashLen.toFixed(1)} ${circ.toFixed(1)}"
                transform="rotate(-90 ${cx} ${cy})" />`
            : ""
        }
        <text x="${cx}" y="${cy + (isMini ? 2 : 4)}" text-anchor="middle" fill="#F8FAFC"
              font-size="${valSize}" font-weight="700" font-family="system-ui, -apple-system, sans-serif">${esc(valueText)}</text>
        <text x="${cx}" y="${cy + (isHero ? 26 : isMini ? 14 : 20)}" text-anchor="middle" fill="${esc(color)}"
              font-size="${unitSize}" font-weight="700" font-family="system-ui, -apple-system, sans-serif">${esc(unitText)}</text>
        ${
          labelText && !isHero
            ? `<text x="${cx}" y="${cy - (isMini ? 12 : 20)}" text-anchor="middle" fill="#94A3B8"
                font-size="${lblSize}" font-weight="600" font-family="system-ui, -apple-system, sans-serif">${esc(labelText.slice(0, 14))}</text>`
            : ""
        }
      </g>
    `;
  }

  _renderPreviewSvg() {
    const d = this._draft;
    if (!d) return "";
    const energy = d.energy || {};
    const layout = energy.layout || "hw_left";
    const rot = d.display?.rotation ?? 90;
    const isPortrait =
      this._previewOrientation === "portrait" ||
      (this._previewOrientation === "auto" && (rot === 0 || rot === 180));

    const W = isPortrait ? 380 : 640;
    const H = isPortrait ? 520 : 340;

    // Resolve Hero values
    const heroCfg = energy.hero || {};
    const heroGoal = Math.max(1, Number(heroCfg.goal) || 5000);
    const importCol = heroCfg.import_color || "#A855F7";
    const exportCol = heroCfg.export_color || "#22C55E";
    let heroW = null;
    if (heroCfg.entity_id) {
      const lv = this._liveValueForEntity(heroCfg.entity_id);
      if (lv.numeric !== null) heroW = lv.unit === "kW" ? lv.numeric * 1000 : lv.numeric;
    } else if (d.energy_live?.hero?.numeric !== null && d.energy_live?.hero?.numeric !== undefined) {
      heroW = Number(d.energy_live.hero.numeric);
    } else {
      heroW = 480;
    }
    if (this._previewSimulateExport) {
      heroW = -Math.max(350, Math.abs(heroW || 1250));
    }
    const exporting = heroW !== null && heroW < 0;
    const heroColor = exporting ? exportCol : importCol;
    const heroPct = heroW !== null ? Math.min(100, (Math.abs(heroW) / heroGoal) * 100) : 0;
    const heroValTxt = heroW !== null ? `${Math.round(Math.abs(heroW))}` : "--";
    const todayIn = d.energy_live?.hero?.today_import_kwh ?? 11.6;
    const todayOut = d.energy_live?.hero?.today_export_kwh ?? 2.4;

    // Resolve Solar mini-ring
    const solarCfg = energy.solar || {};
    const solarEnabled = Boolean(solarCfg.enabled);
    const solarGoal = Math.max(1, Number(solarCfg.goal) || 3000);
    const solarCol = solarCfg.color || "#F59E0B";
    let solarW = 1420;
    if (solarCfg.entity_id) {
      const lv = this._liveValueForEntity(solarCfg.entity_id);
      if (lv.numeric !== null) solarW = lv.unit === "kW" ? lv.numeric * 1000 : Math.max(0, lv.numeric);
    } else if (d.energy_live?.solar_ring?.numeric !== null && d.energy_live?.solar_ring?.numeric !== undefined) {
      solarW = Math.max(0, Number(d.energy_live.solar_ring.numeric));
    }
    const solarPct = Math.min(100, (solarW / solarGoal) * 100);

    // Resolve Secondary rings (0..5)
    const rings = (energy.rings || []).slice(0, 5).map((r, i) => {
      const lv = this._liveValueForEntity(r.entity_id);
      const goal = Math.max(0.01, Number(r.goal) || defaultGoalForUnit(lv.unit));
      const num = lv.numeric;
      const pct = num !== null ? Math.min(100, (Math.abs(num) / goal) * 100) : 35;
      return {
        label: r.label || lv.name || `Cirkel ${i + 1}`,
        val: num !== null ? formatVal(num, lv.unit) : "--",
        unit: lv.unit || "",
        pct,
        color: r.color || RING_PALETTE[i % RING_PALETTE.length],
      };
    });

    // Resolve Bars (0..3)
    const bars = (energy.bars || []).slice(0, 3).map((b, i) => {
      const lv = this._liveValueForEntity(b.entity_id);
      const goal = Math.max(0.01, Number(b.goal) || defaultGoalForUnit(lv.unit));
      const num = lv.numeric;
      const pct = num !== null ? Math.min(100, (Math.abs(num) / goal) * 100) : 45;
      return {
        label: b.label || lv.name || `Meter ${i + 1}`,
        val: num !== null ? formatVal(num, lv.unit) : "--",
        unit: lv.unit || "",
        pct,
        color: b.color || "#E2E8F0",
      };
    });

    let bodySvg = "";
    const drawHeroWithSolar = (hx, hy, hr, solarDx, solarDy) => {
      let s = "";
      if (solarEnabled) {
        const sx = hx + solarDx;
        const sy = hy + solarDy;
        const sr = Math.max(24, Math.round(hr * 0.4));
        const dx = sx - hx;
        const dy = sy - hy;
        const dist = Math.hypot(dx, dy) || 1;
        const x1 = hx + (dx / dist) * (hr + 6);
        const y1 = hy + (dy / dist) * (hr + 6);
        const x2 = sx - (dx / dist) * (sr + 5);
        const y2 = sy - (dy / dist) * (sr + 5);
        s += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}"
                    stroke="${esc(solarCol)}" stroke-width="2.5" stroke-dasharray="4 4" stroke-linecap="round" opacity="0.9"/>`;
        s += this._buildArcSvg(sx, sy, sr, 5, solarPct, solarCol, `${Math.round(solarW)}`, "W", "Zon", false, true);
      }
      s += this._buildArcSvg(hx, hy, hr, Math.round(hr * 0.14), heroPct, heroColor, heroValTxt, "W", "", true, false);
      s += `
        <text x="${hx}" y="${hy + hr + 24}" text-anchor="middle" font-size="13" font-weight="600" font-family="system-ui, sans-serif">
          <tspan fill="${esc(exportCol)}">↑${Number(todayOut).toFixed(1)}</tspan>
          <tspan fill="#64748B">  </tspan>
          <tspan fill="${esc(importCol)}">↓${Number(todayIn).toFixed(1)}</tspan>
          <tspan fill="#94A3B8" font-size="11"> kWh</tspan>
        </text>
      `;
      return s;
    };

    const drawBarsBlock = (bx, by, bw) => {
      let s = "";
      bars.forEach((b, idx) => {
        const y = by + idx * 62;
        const fillW = Math.max(4, Math.round((bw * b.pct) / 100));
        s += `
          <text x="${bx}" y="${y}" fill="#94A3B8" font-size="11" font-weight="600" font-family="system-ui, sans-serif">${esc(b.label.slice(0, 18))}</text>
          <text x="${bx}" y="${y + 24}" fill="#F8FAFC" font-size="22" font-weight="700" font-family="system-ui, sans-serif">${esc(b.val)} <tspan fill="${esc(b.color)}" font-size="13">${esc(b.unit)}</tspan></text>
          <rect x="${bx}" y="${y + 33}" width="${bw}" height="6" rx="3" fill="${hexToRgba(b.color, 0.2)}"/>
          <rect x="${bx}" y="${y + 33}" width="${fillW}" height="6" rx="3" fill="${esc(b.color)}"/>
        `;
      });
      return s;
    };

    if (layout === "hero_center") {
      const hx = W / 2;
      const hy = isPortrait ? 215 : 178;
      const hr = isPortrait ? 74 : 78;
      bodySvg += drawHeroWithSolar(hx, hy, hr, Math.round(hr * 1.05), -Math.round(hr * 0.95));
      const n = rings.length;
      const rr = n <= 4 ? (isPortrait ? 44 : 46) : 39;
      const slots = isPortrait
        ? [
            [72, 108],
            [W - 72, 108],
            [72, 350],
            [W - 72, 350],
            [W / 2, 425],
          ]
        : [
            [110, 105],
            [110, 245],
            [W - 110, 105],
            [W - 110, 245],
            [W / 2 - 140, 275],
          ];
      rings.forEach((r, i) => {
        const [rx, ry] = slots[i] || [W / 2, H - 60];
        bodySvg += this._buildArcSvg(rx, ry, rr, 7, r.pct, r.color, r.val, r.unit, r.label);
      });
    } else if (layout === "hero_top") {
      const hx = W / 2;
      const hy = isPortrait ? 145 : 118;
      const hr = isPortrait ? 76 : 66;
      bodySvg += drawHeroWithSolar(hx, hy, hr, Math.round(hr * 1.15), -Math.round(hr * 0.65));
      const n = rings.length;
      if (n > 0) {
        const cols = isPortrait ? (n <= 2 ? n : n <= 4 ? 2 : 3) : Math.min(n, 5);
        const rows = Math.ceil(n / cols);
        const startY = isPortrait ? 310 : 258;
        const rr = isPortrait ? (cols >= 3 ? 42 : 48) : (n >= 5 ? 38 : 44);
        rings.forEach((r, i) => {
          const row = Math.floor(i / cols);
          const col = i % cols;
          const itemsInRow = row === rows - 1 ? n - row * cols : cols;
          const spacingX = (W - 40) / itemsInRow;
          const rx = 20 + spacingX * (col + 0.5);
          const ry = startY + row * (rr * 2 + 24);
          bodySvg += this._buildArcSvg(rx, ry, rr, 7, r.pct, r.color, r.val, r.unit, r.label);
        });
      }
    } else if (layout === "grid_even") {
      const all = [
        { label: exporting ? "Teruglevering" : "Energie", val: heroValTxt, unit: "W", pct: heroPct, color: heroColor },
        ...rings,
      ];
      const n = all.length;
      const cols = isPortrait ? (n <= 2 ? 2 : 2) : (n <= 3 ? n : 3);
      const rows = Math.ceil(n / cols);
      const cellW = (W - 40) / cols;
      const cellH = (H - 70) / Math.max(1, rows);
      const rr = Math.min(58, Math.floor(Math.min(cellW, cellH) * 0.36));
      all.forEach((r, i) => {
        const row = Math.floor(i / cols);
        const col = i % cols;
        const rx = 20 + cellW * (col + 0.5);
        const ry = 48 + cellH * (row + 0.5);
        bodySvg += this._buildArcSvg(rx, ry, rr, 8, r.pct, r.color, r.val, r.unit, r.label);
      });
    } else {
      // hw_left (HomeWizard classic!)
      if (isPortrait) {
        const hx = W / 2;
        const hy = 148;
        const hr = 78;
        bodySvg += drawHeroWithSolar(hx, hy, hr, 96, -58);
        const n = rings.length;
        const cols = n <= 2 ? Math.max(1, n) : n <= 4 ? 2 : 3;
        const rr = cols >= 3 ? 42 : 48;
        rings.forEach((r, i) => {
          const row = Math.floor(i / cols);
          const col = i % cols;
          const itemsInRow = row === Math.ceil(n / cols) - 1 ? n - row * cols : cols;
          const sp = (W - 36) / itemsInRow;
          const rx = 18 + sp * (col + 0.5);
          const ry = 315 + row * 112;
          bodySvg += this._buildArcSvg(rx, ry, rr, 7, r.pct, r.color, r.val, r.unit, r.label);
        });
      } else {
        const hasBars = bars.length > 0;
        const hx = hasBars ? 140 : 165;
        const hy = 172;
        const hr = 82;
        bodySvg += drawHeroWithSolar(hx, hy, hr, 92, -74);

        const n = rings.length;
        const midX = hasBars ? 345 : 430;
        const midW = hasBars ? 155 : 275;
        if (n === 1) {
          bodySvg += this._buildArcSvg(midX, 172, 54, 8, rings[0].pct, rings[0].color, rings[0].val, rings[0].unit, rings[0].label);
        } else if (n === 2) {
          bodySvg += this._buildArcSvg(midX, 108, 48, 8, rings[0].pct, rings[0].color, rings[0].val, rings[0].unit, rings[0].label);
          bodySvg += this._buildArcSvg(midX, 236, 48, 8, rings[1].pct, rings[1].color, rings[1].val, rings[1].unit, rings[1].label);
        } else if (n > 2) {
          const cols = hasBars ? 2 : n <= 4 ? 2 : 3;
          const rows = Math.ceil(n / cols);
          const rr = n >= 4 ? 38 : 42;
          const startX = midX - midW / 2;
          rings.forEach((r, i) => {
            const row = Math.floor(i / cols);
            const col = i % cols;
            const inRow = row === rows - 1 ? n - row * cols : cols;
            const spX = midW / inRow;
            const rx = startX + spX * (col + 0.5);
            const ry = rows === 1 ? 172 : 106 + row * 124;
            bodySvg += this._buildArcSvg(rx, ry, rr, 7, r.pct, r.color, r.val, r.unit, r.label);
          });
        }

        if (hasBars) {
          bodySvg += drawBarsBlock(460, 82, 150);
        }
      }
    }

    return `
      <svg viewBox="0 0 ${W} ${H}" class="preview-svg ${isPortrait ? "portrait" : "landscape"}">
        <rect x="0" y="0" width="${W}" height="${H}" rx="20" fill="#0E1013" stroke="#242933" stroke-width="2"/>
        <text x="20" y="28" fill="#94A3B8" font-size="11" font-weight="600" font-family="system-ui, sans-serif">
          ${esc(d.name || "Nieuw scherm")} · 14:32
        </text>
        <text x="${W - 20}" y="28" text-anchor="end" fill="${exporting ? esc(exportCol) : "#64748B"}" font-size="11" font-weight="600" font-family="system-ui, sans-serif">
          ${exporting ? "● Teruglevering" : `Doel ${Math.round(heroGoal)} W`}
        </text>
        ${bodySvg}
      </svg>
    `;
  }

  _isEnergySensor(s) {
    const dc = (s.device_class || "").toLowerCase();
    const u = (s.unit || "").trim();
    if (["power", "energy", "gas", "water", "monetary", "battery", "temperature", "humidity"].includes(dc)) {
      return true;
    }
    return ["W", "kW", "kWh", "Wh", "m³", "m3", "L", "l", "€", "EUR", "°C", "%"].includes(u);
  }

  _sensorOptionsHtml(selectedId, allowEmptyLabel = null, filterText = "", energyOnly = false, includeVirtual = false) {
    const q = (filterText || "").trim().toLowerCase();
    const allSensors = this._config?.sensors || [];
    const sensors = allSensors.filter((s) => {
      if (s.id === selectedId) return true;
      if (energyOnly && !this._isEnergySensor(s)) return false;
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.id.toLowerCase().includes(q) ||
        (s.unit || "").toLowerCase().includes(q)
      );
    });
    let html = allowEmptyLabel !== null ? `<option value="">${esc(allowEmptyLabel)}</option>` : "";
    if (includeVirtual) {
      const virtualItems = [
        { id: "energy.cost_grid_eur", label: "Stroom kosten vandaag (€)" },
        { id: "energy.cost_gas_eur", label: "Gas kosten vandaag (€)" },
        { id: "energy.cost_total_eur", label: "Totale kosten vandaag (€)" },
        { id: "energy.grid_kwh", label: "Stroom verbruik vandaag (kWh)" },
        { id: "energy.return_kwh", label: "Teruglevering vandaag (kWh)" },
        { id: "energy.solar_kwh", label: "Omvormer / Zon vandaag (kWh)" },
        { id: "energy.gas_m3", label: "Gas verbruik vandaag (m³)" },
        { id: "energy.water_m3", label: "Water verbruik vandaag (m³)" },
        { id: "energy.low_carbon_kwh", label: "Koolstofarm vandaag (kWh)" },
      ];
      html += `<optgroup label="HA Energiedashboard (aanbevolen)">`;
      for (const v of virtualItems) {
        html += `<option value="${esc(v.id)}" ${v.id === selectedId ? "selected" : ""}>⚡ ${esc(v.label)}</option>`;
      }
      html += `</optgroup><optgroup label="Geavanceerd: andere entiteit">`;
    }
    for (const s of sensors) {
      const valHint = s.state !== null ? ` (${s.state}${s.unit ? " " + s.unit : ""})` : "";
      html += `<option value="${esc(s.id)}" ${s.id === selectedId ? "selected" : ""}>${esc(s.name)}${esc(valHint)} — ${esc(s.id)}</option>`;
    }
    if (includeVirtual) html += `</optgroup>`;
    return html;
  }

  _render() {
    const profiles = this._config?.profiles || [];
    const d = this._draft;
    const areas = this._config?.areas || [];
    const mediaPlayers = this._config?.media_players || [];
    const widgetEntities = this._config?.widget_entities || [];
    const haDefaults = this._config?.ha_energy_defaults || {};

    this.shadowRoot.innerHTML = `
      <style>
        :host {
          display: block;
          min-height: 100vh;
          background: var(--primary-background-color, #111318);
          color: var(--primary-text-color, #e5e7eb);
          font-family: var(--paper-font-body1_-_font-family, Roboto, system-ui, -apple-system, sans-serif);
          box-sizing: border-box;
        }
        * { box-sizing: border-box; }
        .topbar {
          position: sticky;
          top: 0;
          z-index: 20;
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 12px;
          padding: 12px 20px;
          background: var(--app-header-background-color, var(--card-background-color, #181b22));
          border-bottom: 1px solid var(--divider-color, rgba(255,255,255,0.08));
          flex-wrap: wrap;
        }
        .topbar-left { display: flex; align-items: center; gap: 12px; }
        .menu-btn {
          background: transparent;
          border: 1px solid var(--divider-color, rgba(255,255,255,0.16));
          color: inherit;
          border-radius: 8px;
          width: 38px;
          height: 38px;
          cursor: pointer;
          font-size: 20px;
          display: inline-flex;
          align-items: center;
          justify-content: center;
        }
        .brand { font-size: 19px; font-weight: 600; letter-spacing: -0.01em; }
        .topbar-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
        .btn {
          border: 1px solid var(--divider-color, rgba(255,255,255,0.16));
          background: var(--secondary-background-color, rgba(255,255,255,0.06));
          color: var(--primary-text-color, #fff);
          border-radius: 10px;
          padding: 8px 14px;
          font-size: 13px;
          font-weight: 600;
          cursor: pointer;
          transition: opacity 0.15s, background 0.15s;
        }
        .btn:hover { opacity: 0.9; }
        .btn:disabled { opacity: 0.45; cursor: not-allowed; }
        .btn-primary {
          background: var(--primary-color, #03a9f4);
          border-color: transparent;
          color: #fff;
        }
        .btn-danger {
          background: rgba(239, 68, 68, 0.16);
          border-color: rgba(239, 68, 68, 0.4);
          color: #f87171;
        }
        .btn-sm { padding: 5px 10px; font-size: 12px; border-radius: 8px; }
        .container {
          max-width: 1280px;
          margin: 0 auto;
          padding: 20px;
        }
        .banner {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 14px;
          padding: 14px 18px;
          border-radius: 14px;
          margin-bottom: 16px;
          background: rgba(3, 169, 244, 0.14);
          border: 1px solid rgba(3, 169, 244, 0.35);
          flex-wrap: wrap;
        }
        .pair-code {
          font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
          font-size: 24px;
          font-weight: 800;
          letter-spacing: 0.14em;
          color: var(--primary-color, #38bdf8);
        }
        .toast {
          position: fixed;
          bottom: 20px;
          right: 20px;
          z-index: 99;
          padding: 12px 18px;
          border-radius: 12px;
          font-size: 13px;
          font-weight: 600;
          background: #16a34a;
          color: #fff;
          box-shadow: 0 10px 30px rgba(0,0,0,0.35);
        }
        .toast.error { background: #dc2626; }
        .display-bar {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-bottom: 16px;
          flex-wrap: wrap;
        }
        .display-pill {
          display: inline-flex;
          align-items: center;
          gap: 8px;
          padding: 9px 14px;
          border-radius: 12px;
          border: 1px solid var(--divider-color, rgba(255,255,255,0.12));
          background: var(--card-background-color, #1b1f27);
          color: inherit;
          cursor: pointer;
          font-size: 13px;
          font-weight: 600;
        }
        .display-pill.active {
          border-color: var(--primary-color, #03a9f4);
          background: rgba(3, 169, 244, 0.16);
        }
        .dot {
          width: 8px;
          height: 8px;
          border-radius: 50%;
          background: #64748b;
        }
        .dot.online { background: #22c55e; }
        .dot.paired { background: #f59e0b; }
        .status-strip {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 12px;
          padding: 12px 16px;
          border-radius: 14px;
          background: var(--card-background-color, #1b1f27);
          border: 1px solid var(--divider-color, rgba(255,255,255,0.08));
          margin-bottom: 16px;
          flex-wrap: wrap;
        }
        .status-meta { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; font-size: 13px; }
        .badge {
          display: inline-flex;
          align-items: center;
          gap: 6px;
          padding: 4px 10px;
          border-radius: 999px;
          font-size: 12px;
          font-weight: 600;
          background: rgba(148,163,184,0.15);
        }
        .badge.ok { background: rgba(34,197,94,0.18); color: #4ade80; }
        .badge.warn { background: rgba(245,158,11,0.18); color: #fbbf24; }
        .tabs {
          display: flex;
          gap: 8px;
          margin-bottom: 18px;
          border-bottom: 1px solid var(--divider-color, rgba(255,255,255,0.1));
          padding-bottom: 8px;
        }
        .tab {
          background: transparent;
          border: none;
          color: var(--secondary-text-color, #94a3b8);
          font-size: 14px;
          font-weight: 600;
          padding: 8px 14px;
          border-radius: 10px;
          cursor: pointer;
        }
        .tab.active {
          color: var(--primary-text-color, #fff);
          background: rgba(3, 169, 244, 0.16);
        }
        .grid-2 {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
          gap: 16px;
        }
        .card {
          background: var(--card-background-color, #1b1f27);
          border: 1px solid var(--divider-color, rgba(255,255,255,0.08));
          border-radius: 16px;
          padding: 18px;
          margin-bottom: 16px;
        }
        .card-header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          margin-bottom: 14px;
          flex-wrap: wrap;
        }
        .card-title { font-size: 16px; font-weight: 700; margin: 0; }
        .card-sub { font-size: 12px; color: var(--secondary-text-color, #94a3b8); margin-top: 2px; }
        .field { margin-bottom: 14px; }
        .field label {
          display: block;
          font-size: 12px;
          font-weight: 600;
          color: var(--secondary-text-color, #94a3b8);
          margin-bottom: 6px;
        }
        input[type="text"], input[type="number"], select {
          width: 100%;
          padding: 9px 12px;
          border-radius: 10px;
          border: 1px solid var(--divider-color, rgba(255,255,255,0.16));
          background: var(--primary-background-color, #111318);
          color: var(--primary-text-color, #fff);
          font-size: 14px;
        }
        input[type="color"] {
          width: 36px;
          height: 32px;
          border: none;
          border-radius: 8px;
          background: transparent;
          cursor: pointer;
          padding: 0;
        }
        .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
        .row > .grow { flex: 1; min-width: 140px; }
        .rot-grid {
          display: grid;
          grid-template-columns: repeat(4, minmax(0, 1fr));
          gap: 8px;
        }
        .rot-btn {
          padding: 10px 6px;
          border-radius: 10px;
          border: 1px solid var(--divider-color, rgba(255,255,255,0.14));
          background: var(--primary-background-color, #111318);
          color: inherit;
          cursor: pointer;
          font-size: 12px;
          font-weight: 600;
          text-align: center;
        }
        .rot-btn.active {
          border-color: var(--primary-color, #03a9f4);
          background: rgba(3, 169, 244, 0.18);
        }
        .layout-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
          gap: 10px;
        }
        .layout-card {
          padding: 12px;
          border-radius: 12px;
          border: 1px solid var(--divider-color, rgba(255,255,255,0.12));
          background: var(--primary-background-color, #111318);
          color: inherit;
          cursor: pointer;
          text-align: left;
        }
        .layout-card.active {
          border-color: var(--primary-color, #03a9f4);
          background: rgba(3, 169, 244, 0.14);
        }
        .layout-card svg {
          width: 100%;
          max-width: 100px;
          height: 46px;
          color: var(--primary-color, #38bdf8);
          margin-bottom: 6px;
        }
        .layout-card .lt { font-size: 13px; font-weight: 700; }
        .layout-card .ld { font-size: 11px; color: var(--secondary-text-color, #94a3b8); margin-top: 2px; }
        .preview-wrap {
          display: flex;
          justify-content: center;
          align-items: center;
          background: #07080a;
          border-radius: 16px;
          padding: 18px;
          border: 1px solid rgba(255,255,255,0.08);
        }
        .preview-svg.landscape { width: 100%; max-width: 680px; height: auto; }
        .preview-svg.portrait { width: 100%; max-width: 340px; height: auto; }
        .ring-item {
          border: 1px solid var(--divider-color, rgba(255,255,255,0.12));
          border-radius: 12px;
          padding: 12px;
          margin-bottom: 10px;
          background: var(--primary-background-color, #111318);
        }
        .swatch-row { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
        .swatch {
          width: 22px;
          height: 22px;
          border-radius: 50%;
          border: 2px solid transparent;
          cursor: pointer;
        }
        .swatch.active { border-color: #fff; transform: scale(1.1); }
        .chip-list { display: flex; flex-wrap: wrap; gap: 8px; }
        .chip {
          display: inline-flex;
          align-items: center;
          gap: 6px;
          padding: 6px 12px;
          border-radius: 999px;
          font-size: 12px;
          font-weight: 600;
          border: 1px solid var(--divider-color, rgba(255,255,255,0.14));
          background: var(--primary-background-color, #111318);
          color: inherit;
          cursor: pointer;
        }
        .chip.fav {
          border-color: #f59e0b;
          background: rgba(245,158,11,0.16);
          color: #fbbf24;
        }
        .switch-row {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 10px;
          padding: 10px 12px;
          border-radius: 10px;
          background: var(--primary-background-color, #111318);
          border: 1px solid var(--divider-color, rgba(255,255,255,0.1));
          margin-bottom: 12px;
        }
        .empty {
          text-align: center;
          padding: 40px 20px;
          color: var(--secondary-text-color, #94a3b8);
        }
      </style>

      <div class="topbar">
        <div class="topbar-left">
          ${this._narrow ? `<button class="menu-btn" id="btn-menu" title="Menu">☰</button>` : ""}
          <div class="brand">Home Control Center</div>
        </div>
        <div class="topbar-actions">
          <button class="btn" id="btn-new">+ Nieuw scherm</button>
          <button class="btn" id="btn-pair" ${profiles.length === 0 ? "disabled" : ""}>Koppelcode</button>
          <button class="btn btn-primary" id="btn-save" ${!d || this._saving ? "disabled" : ""}>
            ${this._saving ? "Opslaan…" : this._dirty ? "● Opslaan" : "Opslaan"}
          </button>
        </div>
      </div>

      <div class="container">
        ${
          this._pairingCode
            ? `<div class="banner">
                <div>
                  <div style="font-size:12px;opacity:0.8;">Eenmalige koppelcode (5 minuten geldig op het scherm):</div>
                  <div class="pair-code">${esc(this._pairingCode)}</div>
                </div>
                <div class="row">
                  <button class="btn btn-sm" id="btn-copy-code">Kopieer</button>
                  <button class="btn btn-sm" id="btn-close-code">Sluiten</button>
                </div>
              </div>`
            : ""
        }

        ${
          this._loading && !this._config
            ? `<div class="empty">Configuratie laden…</div>`
            : `
          <div class="display-bar">
            ${profiles
              .map(
                (p) => `
              <button class="display-pill ${p.id === this._selectedId ? "active" : ""}" data-select-id="${esc(p.id)}">
                <span class="dot ${p.online ? "online" : p.paired ? "paired" : ""}"></span>
                <span>${esc(p.name)}</span>
                <span style="opacity:0.6;font-weight:400;">(${esc(p.area_name || p.area)})</span>
              </button>`
              )
              .join("")}
            ${
              this._selectedId === "__new__"
                ? `<button class="display-pill active"><span class="dot"></span><span>Nieuw scherm…</span></button>`
                : ""
            }
          </div>

          ${
            !d
              ? `<div class="empty">Klik op "+ Nieuw scherm" om je eerste wandpaneel toe te voegen.</div>`
              : `
            <div class="status-strip">
              <div class="status-meta">
                <strong>${esc(d.name || "Nieuw scherm")}</strong>
                ${
                  d.id
                    ? d.online
                      ? `<span class="badge ok">● Online${d.firmware ? " · " + esc(d.firmware) : ""}</span>`
                      : d.paired
                        ? `<span class="badge warn">● Gekoppeld (offline)</span>`
                        : `<span class="badge">Niet gekoppeld</span>`
                    : `<span class="badge">Nog niet opgeslagen</span>`
                }
                <span class="badge">Stand: ${esc(d.display?.rotation ?? 0)}°</span>
                <span class="badge">Helderheid: ${esc(d.display?.brightness ?? 100)}%</span>
                <span class="badge">Rustscherm: ${esc(d.display?.idle_timeout_s ?? 60)}s</span>
              </div>
              ${
                d.id
                  ? `<div class="row">
                      ${d.paired ? `<button class="btn btn-sm" id="btn-revoke">Ontkoppelen</button>` : ""}
                      <button class="btn btn-sm btn-danger" id="btn-delete">Verwijderen</button>
                    </div>`
                  : ""
              }
            </div>

            <div class="tabs">
              <button class="tab ${this._tab === "energy" ? "active" : ""}" data-tab="energy">⚡ Rustscherm &amp; Energie</button>
              <button class="tab ${this._tab === "general" ? "active" : ""}" data-tab="general">🖥 Algemeen &amp; Scherm</button>
              <button class="tab ${this._tab === "modules" ? "active" : ""}" data-tab="modules">🧩 Weer, Agenda, Alarm, Camera &amp; Assist</button>
              <button class="tab ${this._tab === "ota" ? "active" : ""}" data-tab="ota">⬆️ Firmware &amp; OTA</button>
            </div>

            ${
              this._tab === "energy"
                ? this._renderEnergyTab(d, haDefaults)
                : this._tab === "modules"
                  ? this._renderModulesTab(d, mediaPlayers)
                  : this._tab === "ota"
                    ? this._renderOtaTab(profiles)
                    : this._renderGeneralTab(d, areas, mediaPlayers, widgetEntities)
            }
          `
          }
        `
        }
      </div>

      ${this._toast ? `<div class="toast ${this._toast.isError ? "error" : ""}">${esc(this._toast.message)}</div>` : ""}
    `;

    this._bindEvents();
  }

  _renderGeneralTab(d, areas, mediaPlayers, widgetEntities) {
    const rot = d.display?.rotation ?? 0;
    const bright = d.display?.brightness ?? 100;
    const timeout = d.display?.idle_timeout_s ?? 60;
    const q = this._widgetSearch.trim().toLowerCase();
    const availWidgets = widgetEntities.filter(
      (w) =>
        !(d.widgets || []).includes(w.id) &&
        (!q || w.name.toLowerCase().includes(q) || w.id.toLowerCase().includes(q))
    );

    return `
      <div class="card" style="margin-bottom:16px;">
        <div class="card-header">
          <div>
            <h3 class="card-title">📸 Scherm meekijken (Screenshot)</h3>
            <div class="card-sub">Maak op verzoek een live JPEG-screenshot van het scherm (inclusief rustscherm) om visuele bugs te bekijken.</div>
          </div>
          <div class="row">
            <button class="btn btn-primary btn-sm" id="btn-take-screenshot" ${this._shotBusy || this._burstBusy ? "disabled" : ""}>${this._shotBusy ? "Bezig…" : "Maak screenshot"}</button>
            <button class="btn btn-sm" id="btn-record-burst" ${this._burstBusy ? "disabled" : ""}>${this._burstBusy ? `🎥 Opnemen (${esc(this._burstProgress)})…` : "🎥 Video-opname"}</button>
            <button class="btn btn-sm" id="btn-fetch-logs" ${this._logsBusy ? "disabled" : ""}>${this._logsBusy ? "Logs laden…" : "📋 Logs ophalen"}</button>
            ${this._shotUrl ? `<a class="btn btn-sm" href="${this._shotUrl}" download="home-control-screenshot.jpg" style="text-decoration:none;">Download .jpg</a>` : ""}
            ${this._burstVideoUrl ? `<a class="btn btn-sm" href="${this._burstVideoUrl}" download="home-control-opname.webm" style="text-decoration:none;">Download .webm</a>` : ""}
          </div>
        </div>
        ${
          this._shotUrl
            ? `<div style="margin-top:8px;">
                <img src="${this._shotUrl}" alt="Scherm screenshot" style="max-width:100%;max-height:420px;border-radius:10px;border:1px solid var(--divider-color,rgba(255,255,255,0.12));display:block;"/>
                <div style="font-size:12px;opacity:0.75;margin-top:6px;">
                  Pagina: <strong>${esc(this._shotMeta?.page || "?")}</strong> · ${this._shotMeta?.w || 0}×${this._shotMeta?.h || 0} · ${this._shotMeta?.size ? (this._shotMeta.size / 1024).toFixed(0) + " KB" : ""} · ${this._shotMeta?.ts ? new Date(this._shotMeta.ts * 1000).toLocaleTimeString("nl-NL") : ""}
                </div>
              </div>`
            : `<div style="font-size:12px;opacity:0.7;">${this._shotPending ? "Wachten tot het scherm de screenshot uploadt (meestal 2–5 sec)…" : "Nog geen screenshot opgehaald."}</div>`
        }
        ${
          this._burstFrames?.length
            ? `<div style="margin-top:12px;">
                <div style="font-size:12px;opacity:0.75;margin-bottom:6px;">Video-opname (${this._burstFrames.length} frames)</div>
                <div style="display:flex;gap:8px;overflow-x:auto;padding-bottom:4px;">
                  ${this._burstFrames.map((fr, i) => `<div style="flex:0 0 auto;text-align:center;"><img src="${fr.url}" style="height:120px;border-radius:8px;border:1px solid var(--divider-color,rgba(255,255,255,0.12));display:block;"/><span style="font-size:10px;opacity:0.7;">#${i + 1} ${esc(fr.page)}</span></div>`).join("")}
                </div>
              </div>`
            : ""
        }
        ${
          this._logsText
            ? `<div style="margin-top:12px;">
                <div style="font-size:12px;opacity:0.75;margin-bottom:4px;">
                  Logs · fw <strong>${esc(this._logsMeta?.fw || "?")}</strong> · reset: <strong>${esc(this._logsMeta?.reset || "?")}</strong> · ${this._logsMeta?.ts ? new Date(this._logsMeta.ts * 1000).toLocaleTimeString("nl-NL") : ""}
                </div>
                <pre style="max-height:220px;overflow:auto;background:#0b0d11;border:1px solid var(--divider-color,rgba(255,255,255,0.12));border-radius:10px;padding:10px;font-size:11px;line-height:1.4;margin:0;white-space:pre-wrap;word-break:break-word;">${esc(this._logsText)}</pre>
              </div>`
            : ""
        }
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Scherm &amp; Kamer</h3>
              <div class="card-sub">Bepaalt welke lampen, schakelaars, scènes en apparaten op het startscherm verschijnen.</div>
            </div>
          </div>

          <div class="field">
            <label>Schermnaam</label>
            <input type="text" id="in-name" value="${esc(d.name)}" placeholder="Bijv. Woonkamer paneel" maxlength="80"/>
          </div>

          <div class="field">
            <label>Kamer / Ruimte</label>
            <select id="in-area">
              <option value="">Kies een kamer…</option>
              ${areas.map((a) => `<option value="${esc(a.id)}" ${a.id === d.area ? "selected" : ""}>${esc(a.name)}</option>`).join("")}
            </select>
          </div>

          <div class="field">
            <label>Standaard mediaspeler</label>
            <select id="in-mp">
              <option value="">Geen standaard mediaspeler</option>
              ${mediaPlayers.map((m) => `<option value="${esc(m.id)}" ${m.id === d.media_player ? "selected" : ""}>${esc(m.name)} (${esc(m.id)})</option>`).join("")}
            </select>
          </div>

          <div class="field">
            <label>Top widgets (${(d.widgets || []).length}/8)</label>
            <div class="chip-list" style="margin-bottom:10px;">
              ${(d.widgets || [])
                .map((wid, idx) => {
                  const ent = widgetEntities.find((e) => e.id === wid);
                  return `<span class="chip">${esc(ent?.name || wid)} <button class="btn btn-sm" style="padding:1px 6px;" data-remove-widget="${idx}">×</button></span>`;
                })
                .join("") || `<span style="font-size:12px;opacity:0.6;">Nog geen top widgets gekozen.</span>`}
            </div>
            ${
              (d.widgets || []).length < 8
                ? `<div class="row">
                    <input type="text" id="in-widget-search" class="grow" placeholder="Zoek sensor/widget…" value="${esc(this._widgetSearch)}"/>
                    <select id="in-widget-add" class="grow">
                      <option value="">+ Widget toevoegen (${availWidgets.length})…</option>
                      ${availWidgets.map((w) => `<option value="${esc(w.id)}">${esc(w.name)} (${esc(w.id)})</option>`).join("")}
                    </select>
                  </div>`
                : ""
            }
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Scherminstellingen (synct met scherm)</h3>
              <div class="card-sub">Alle instellingen die ook op het wandpaneel zelf staan — wijzigingen worden direct doorgevoerd.</div>
            </div>
          </div>

          <div class="field">
            <label>Schermstand (rotatie)</label>
            <div class="rot-grid">
              ${[
                [0, "0° · Staand"],
                [90, "90° · Liggend"],
                [180, "180° · Staand ↻"],
                [270, "270° · Liggend ↻"],
              ]
                .map(
                  ([deg, lbl]) =>
                    `<button class="rot-btn ${rot === deg ? "active" : ""}" data-rot="${deg}">${esc(lbl)}</button>`
                )
                .join("")}
            </div>
          </div>

          <div class="field">
            <label>Schermhelderheid: <strong>${bright}%</strong></label>
            <input type="range" id="in-brightness" min="10" max="100" step="5" value="${bright}" style="width:100%;margin-bottom:8px;"/>
            <div class="row">
              ${[25, 50, 75, 100]
                .map((b) => `<button class="btn btn-sm ${bright === b ? "btn-primary" : ""}" data-bright="${b}">${b}%</button>`)
                .join("")}
            </div>
          </div>

          <div class="field">
            <label>Terug naar rustscherm na inactiviteit (seconden)</label>
            <div class="row">
              ${[30, 60, 120, 300]
                .map((t) => `<button class="btn btn-sm ${timeout === t ? "btn-primary" : ""}" data-timeout="${t}">${t}s</button>`)
                .join("")}
              <input type="number" id="in-timeout" min="15" max="600" value="${timeout}" style="width:96px;"/>
            </div>
          </div>

          <div class="field">
            <label>Tijdzone (synct met scherm)</label>
            <select id="in-timezone">
              ${["Europe/Amsterdam", "Europe/Brussels", "Europe/Berlin", "Europe/Paris", "Europe/London", "UTC"]
                .map(
                  (tz) =>
                    `<option value="${tz}" ${(d.display?.timezone || "Europe/Amsterdam") === tz ? "selected" : ""}>${tz}</option>`
                )
                .join("")}
            </select>
          </div>

          <div class="field" style="margin-top:20px;">
            <label>Favoriete radiozenders (op scherm opgeslagen)</label>
            <div class="chip-list">
              ${(d.radio_favorites || [])
                .map(
                  (rf) =>
                    `<span class="chip">📻 ${esc(rf.name)} <button class="btn btn-sm" style="padding:1px 6px;" data-del-radio="${esc(rf.id)}">×</button></span>`
                )
                .join("") || `<span style="font-size:12px;opacity:0.6;">Geen favoriete radiozenders ingesteld.</span>`}
            </div>
          </div>
        </div>
      </div>
    `;
  }

  _renderEnergyTab(d, haDefaults) {
    const e = d.energy || {};
    const hero = e.hero || { entity_id: "", goal: 5000, import_color: "#A855F7", export_color: "#22C55E" };
    const solar = e.solar || { enabled: false, entity_id: "", goal: 3000, color: "#F59E0B" };
    const rings = e.rings || [];
    const bars = e.bars || [];
    const liveDevices = d.energy_live?.devices || [];
    const favs = new Set(e.favorites || []);

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Live HomeWizard Rustscherm Preview</h3>
            <div class="card-sub">Past zich direct aan bij elke keuze van layout, cirkel, doel of kleur.</div>
          </div>
          <div class="row">
            <button class="btn btn-sm ${this._previewOrientation === "auto" ? "btn-primary" : ""}" data-porient="auto">Auto</button>
            <button class="btn btn-sm ${this._previewOrientation === "landscape" ? "btn-primary" : ""}" data-porient="landscape">Liggend</button>
            <button class="btn btn-sm ${this._previewOrientation === "portrait" ? "btn-primary" : ""}" data-porient="portrait">Staand</button>
            <button class="btn btn-sm ${this._previewSimulateExport ? "btn-primary" : ""}" id="btn-sim-export">
              ${this._previewSimulateExport ? "● Teruglevering actief" : "Test teruglevering (-W)"}
            </button>
          </div>
        </div>
        <div class="preview-wrap">
          ${this._renderPreviewSvg()}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">1. Kies layout voor het rustscherm</h3>
            <div class="card-sub">De grote cirkel is altijd huidig energieverbruik (en kleurt groen bij teruglevering).</div>
          </div>
        </div>
        <div class="layout-grid">
          ${LAYOUTS.map(
            (l) => `
            <button class="layout-card ${e.layout === l.id ? "active" : ""}" data-layout="${l.id}">
              ${l.icon}
              <div class="lt">${esc(l.title)}</div>
              <div class="ld">${esc(l.desc)}</div>
            </button>`
          ).join("")}
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">2. Grote Energie-cirkel (altijd actief)</h3>
              <div class="card-sub">Toont huidig vermogen (W), wordt automatisch groen bij teruglevering (&lt; 0 W) en toont vandaag ↑/↓ kWh.</div>
            </div>
          </div>

          <div class="field">
            <label>Vermogenssensor (leeg = automatisch uit HA Energy${haDefaults.grid_power ? ": " + haDefaults.grid_power : ""})</label>
            <select id="in-hero-entity">
              ${this._sensorOptionsHtml(hero.entity_id || "", "Automatisch (HA Energy / P1 meter)", this._sensorSearch, this._sensorEnergyOnly)}
            </select>
          </div>

          <div class="row">
            <div class="field grow">
              <label>Doel — cirkel 100% vol bij (W)</label>
              <input type="number" id="in-hero-goal" min="100" max="100000" step="100" value="${esc(hero.goal ?? 5000)}"/>
            </div>
            <div class="field">
              <label>Verbruik</label>
              <input type="color" id="in-hero-import-col" value="${esc(hero.import_color || "#A855F7")}"/>
            </div>
            <div class="field">
              <label>Teruglevering</label>
              <input type="color" id="in-hero-export-col" value="${esc(hero.export_color || "#22C55E")}"/>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">3. Zonne-productie sub-cirkel (optioneel)</h3>
              <div class="card-sub">Verschijnt kleiner schuin boven de grote cirkel met een stippellijn van de huidige opwek.</div>
            </div>
          </div>

          <div class="switch-row">
            <span>Zonne-productie cirkel tonen</span>
            <input type="checkbox" id="in-solar-enabled" ${solar.enabled ? "checked" : ""} style="width:20px;height:20px;cursor:pointer;"/>
          </div>

          ${
            solar.enabled
              ? `
            <div class="field">
              <label>Omvormer / zonne-vermogen sensor (W)${haDefaults.solar_power ? " · HA standaard: " + haDefaults.solar_power : ""}</label>
              <select id="in-solar-entity">
                ${this._sensorOptionsHtml(solar.entity_id || "", "Automatisch (HA Energy zon)", this._sensorSearch, this._sensorEnergyOnly)}
              </select>
            </div>
            <div class="row">
              <div class="field grow">
                <label>Doel — zon-cirkel 100% vol bij (W)</label>
                <input type="number" id="in-solar-goal" min="100" max="100000" step="100" value="${esc(solar.goal ?? 3000)}"/>
              </div>
              <div class="field">
                <label>Kleur</label>
                <input type="color" id="in-solar-col" value="${esc(solar.color || "#F59E0B")}"/>
              </div>
            </div>`
              : `<div style="font-size:12px;opacity:0.65;">Schakel in en kies je omvormer-sensor om de kleine zon-cirkel met stippellijn weer te geven.</div>`
          }
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">4. Extra cirkels naast/rondom energie (${rings.length}/5)</h3>
            <div class="card-sub">Kies tot 5 extra sensoren (bijv. Water vandaag, Gas vandaag, Warmtepomp nu, Batterij %). Stel per cirkel het doel (100% vol) en de kleur in.</div>
          </div>
          <div class="row">
            <button class="btn btn-sm ${this._sensorEnergyOnly ? "btn-primary" : ""}" id="btn-energy-only" title="Toon alleen vermogen/energie/gas/water/klimaat sensoren">
              ${this._sensorEnergyOnly ? "⚡ Alleen energie/klimaat" : `Alle sensoren (${(this._config?.sensors || []).length})`}
            </button>
            <input type="text" id="in-sensor-search" placeholder="Zoek sensor op naam of id…" value="${esc(this._sensorSearch)}" style="width:210px;"/>
            <button class="btn btn-primary btn-sm" id="btn-add-ring" ${rings.length >= 5 ? "disabled" : ""}>+ Cirkel toevoegen</button>
          </div>
        </div>

        ${
          rings.length === 0
            ? `<div style="font-size:13px;opacity:0.7;padding:8px 0;">Geen eigen neven-cirkels gekozen (dan toont het scherm automatisch Gas/Water/Kosten uit HA Energy, of voeg hierboven je eigen cirkels toe).</div>`
            : rings
                .map((r, idx) => {
                  const s = this._sensorById(r.entity_id);
                  const unit = s?.unit || "";
                  return `
                  <div class="ring-item">
                    <div class="row" style="margin-bottom:8px;">
                      <div class="grow" style="min-width:220px;">
                        <label style="font-size:11px;opacity:0.75;display:block;margin-bottom:4px;">Sensor #${idx + 1}</label>
                        <select data-ring-entity="${idx}">
                          ${this._sensorOptionsHtml(r.entity_id, "Kies metric of sensor…", this._sensorSearch, this._sensorEnergyOnly, true)}
                        </select>
                      </div>
                      <div style="width:150px;">
                        <label style="font-size:11px;opacity:0.75;display:block;margin-bottom:4px;">Korte naam</label>
                        <input type="text" data-ring-label="${idx}" value="${esc(r.label || "")}" placeholder="${esc(s?.name || "Naam")}" maxlength="32"/>
                      </div>
                      <div style="width:130px;">
                        <label style="font-size:11px;opacity:0.75;display:block;margin-bottom:4px;">Doel 100% (${esc(unit || "max")})</label>
                        <input type="number" data-ring-goal="${idx}" min="0.1" max="1000000" step="any" value="${esc(r.goal)}"/>
                      </div>
                    </div>
                    <div class="row" style="justify-content:space-between;">
                      <div class="swatch-row">
                        ${RING_PALETTE.map(
                          (col) =>
                            `<button class="swatch ${(r.color || "").toUpperCase() === col ? "active" : ""}"
                                     style="background:${col};" data-ring-swatch="${idx}" data-col="${col}" title="${col}"></button>`
                        ).join("")}
                        <input type="color" data-ring-color="${idx}" value="${esc(r.color || RING_PALETTE[idx % RING_PALETTE.length])}"/>
                      </div>
                      <div class="row">
                        <button class="btn btn-sm" data-ring-up="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
                        <button class="btn btn-sm" data-ring-down="${idx}" ${idx === rings.length - 1 ? "disabled" : ""}>↓</button>
                        <button class="btn btn-sm btn-danger" data-ring-del="${idx}">Verwijder</button>
                      </div>
                    </div>
                  </div>`;
                })
                .join("")
        }
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">5. Zijbalk-meters (optioneel, ${bars.length}/3)</h3>
              <div class="card-sub">Zoals de rechterkolom op het HomeWizard display (bijv. Kosten €, Opwek kWh, Binnentemperatuur °C).</div>
            </div>
            <button class="btn btn-sm" id="btn-add-bar" ${bars.length >= 3 ? "disabled" : ""}>+ Meter toevoegen</button>
          </div>
          ${
            bars.length === 0
              ? `<div style="font-size:12px;opacity:0.65;">Optioneel — laat leeg voor extra ruimte voor de cirkels.</div>`
              : bars
                  .map((b, idx) => {
                    const s = this._sensorById(b.entity_id);
                    return `
                    <div class="ring-item">
                      <div class="row" style="margin-bottom:6px;">
                        <select class="grow" data-bar-entity="${idx}">
                          ${this._sensorOptionsHtml(b.entity_id, "Kies metric of sensor…", this._sensorSearch, this._sensorEnergyOnly, true)}
                        </select>
                        <input type="color" data-bar-color="${idx}" value="${esc(b.color || "#E2E8F0")}"/>
                        <button class="btn btn-sm btn-danger" data-bar-del="${idx}">×</button>
                      </div>
                      <div class="row">
                        <input type="text" class="grow" data-bar-label="${idx}" value="${esc(b.label || "")}" placeholder="${esc(s?.name || "Naam")}" maxlength="32"/>
                        <input type="number" style="width:120px;" data-bar-goal="${idx}" min="0.1" step="any" value="${esc(b.goal)}" title="Doel (100%)"/>
                      </div>
                    </div>`;
                  })
                  .join("")
          }
          <div class="ring-item" style="margin-top:12px;">
            <div style="font-size:12px;opacity:0.75;margin-bottom:8px;">
              <strong>Kosten-tarief fallback (optioneel):</strong> HomeWizard stuurt zelf geen €-bedragen naar HA. Vul hier je vaste tarief in als je in het HA Energiedashboard nog geen prijs/tariefsensor hebt ingesteld.
            </div>
            <div class="row">
              <div class="field grow" style="margin:0;">
                <label>Stroomprijs (€/kWh)</label>
                <input type="number" id="in-grid-price" min="0" step="0.001" placeholder="bijv. 0.28" value="${esc(e.grid_price_eur ?? "")}"/>
              </div>
              <div class="field grow" style="margin:0;">
                <label>Gasprijs (€/m³)</label>
                <input type="number" id="in-gas-price" min="0" step="0.001" placeholder="bijv. 1.35" value="${esc(e.gas_price_eur ?? "")}"/>
              </div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">6. Favoriete energie-apparaten (max 2)</h3>
              <div class="card-sub">Verschijnen onderaan het rustscherm en synct 1-op-1 met de ★-knop op het scherm.</div>
            </div>
          </div>
          <div class="chip-list">
            ${
              liveDevices.length > 0
                ? liveDevices
                    .map((dev) => {
                      const isFav = favs.has(dev.id);
                      const val = dev.state !== null ? ` (${dev.state}${dev.unit ? " " + dev.unit : ""})` : "";
                      return `<button class="chip ${isFav ? "fav" : ""}" data-toggle-fav="${esc(dev.id)}">${isFav ? "★" : "☆"} ${esc(dev.name)}${esc(val)}</button>`;
                    })
                    .join("")
                : `<span style="font-size:12px;opacity:0.65;">Sla het scherm eerst op om ontdekte energie-apparaten te tonen.</span>`
            }
          </div>
        </div>
      </div>
    `;
  }

  _markDirty(rerender = true) {
    this._dirty = true;
    if (rerender) this._render();
  }

  _bindEvents() {
    const r = this.shadowRoot;
    const on = (sel, evt, fn) => {
      const el = r.querySelector(sel);
      if (el) el.addEventListener(evt, fn);
    };
    const onAll = (sel, evt, fn) => {
      r.querySelectorAll(sel).forEach((el) => el.addEventListener(evt, (e) => fn(e, el)));
    };

    on("#btn-menu", "click", () => {
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
    });
    on("#btn-new", "click", () => {
      this._startNewProfile();
      this._render();
    });
    on("#btn-pair", "click", () => this._issuePairCode());
    on("#btn-save", "click", () => this._saveProfile());
    on("#btn-close-code", "click", () => {
      this._pairingCode = null;
      this._render();
    });
    on("#btn-copy-code", "click", async () => {
      if (this._pairingCode && navigator.clipboard) {
        await navigator.clipboard.writeText(this._pairingCode);
        this._showToast("Koppelcode gekopieerd.");
      }
    });
    on("#btn-revoke", "click", () => this._profileAction("revoke"));
    on("#btn-delete", "click", () => this._profileAction("delete"));

    onAll("[data-select-id]", "click", (_, el) => {
      const id = el.getAttribute("data-select-id");
      const found = (this._config?.profiles || []).find((p) => p.id === id);
      if (found) {
        this._selectProfile(found);
        this._render();
      }
    });

    onAll("[data-tab]", "click", (_, el) => {
      this._tab = el.getAttribute("data-tab");
      if (this._tab === "ota" && !this._ota && !this._otaLoading) {
        this._loadOta(false);
      } else if (this._tab === "modules" && this._alarmUsers === null) {
        this._loadAlarmUsers();
      } else {
        this._render();
      }
    });

    // General tab bindings
    on("#in-name", "input", (e) => {
      this._draft.name = e.target.value;
      this._dirty = true;
    });
    on("#in-area", "change", (e) => {
      this._draft.area = e.target.value;
      this._markDirty(false);
    });
    on("#in-mp", "change", (e) => {
      this._draft.media_player = e.target.value;
      this._markDirty(false);
    });
    on("#in-widget-search", "input", (e) => {
      this._widgetSearch = e.target.value;
      this._render();
      const inp = this.shadowRoot.querySelector("#in-widget-search");
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    });
    on("#in-widget-add", "change", (e) => {
      const val = e.target.value;
      if (val && !(this._draft.widgets || []).includes(val) && (this._draft.widgets || []).length < 8) {
        this._draft.widgets = [...(this._draft.widgets || []), val];
        this._markDirty();
      }
    });
    onAll("[data-remove-widget]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-remove-widget"));
      this._draft.widgets = (this._draft.widgets || []).filter((_, i) => i !== idx);
      this._markDirty();
    });

    onAll("[data-rot]", "click", (_, el) => {
      this._draft.display.rotation = Number(el.getAttribute("data-rot"));
      this._markDirty();
    });
    on("#in-brightness", "input", (e) => {
      this._draft.display.brightness = Number(e.target.value);
      this._markDirty();
    });
    onAll("[data-bright]", "click", (_, el) => {
      this._draft.display.brightness = Number(el.getAttribute("data-bright"));
      this._markDirty();
    });
    onAll("[data-timeout]", "click", (_, el) => {
      this._draft.display.idle_timeout_s = Number(el.getAttribute("data-timeout"));
      this._markDirty();
    });
    on("#in-timeout", "change", (e) => {
      this._draft.display.idle_timeout_s = Math.max(15, Math.min(600, Number(e.target.value) || 60));
      this._markDirty();
    });
    on("#in-timezone", "change", (e) => {
      this._draft.display.timezone = e.target.value;
      this._markDirty(false);
    });
    on("#btn-take-screenshot", "click", () => {
      this._requestScreenshot();
    });
    on("#btn-record-burst", "click", () => {
      this._recordVideoBurst();
    });
    on("#btn-fetch-logs", "click", () => {
      this._requestDeviceLogs();
    });
    onAll("[data-del-radio]", "click", (_, el) => {
      this._profileAction("remove_radio_favorite", { media_id: el.getAttribute("data-del-radio") });
    });

    // Energy tab bindings
    onAll("[data-porient]", "click", (_, el) => {
      this._previewOrientation = el.getAttribute("data-porient");
      this._render();
    });
    on("#btn-sim-export", "click", () => {
      this._previewSimulateExport = !this._previewSimulateExport;
      this._render();
    });
    onAll("[data-layout]", "click", (_, el) => {
      this._draft.energy.layout = el.getAttribute("data-layout");
      this._markDirty();
    });

    on("#in-hero-entity", "change", (e) => {
      this._draft.energy.hero.entity_id = e.target.value;
      this._markDirty();
    });
    on("#in-hero-goal", "input", (e) => {
      const v = Number(e.target.value);
      if (v > 0) {
        this._draft.energy.hero.goal = v;
        this._dirty = true;
        const wrap = this.shadowRoot.querySelector(".preview-wrap");
        if (wrap) wrap.innerHTML = this._renderPreviewSvg();
      }
    });
    on("#in-hero-import-col", "input", (e) => {
      this._draft.energy.hero.import_color = e.target.value.toUpperCase();
      this._markDirty();
    });
    on("#in-hero-export-col", "input", (e) => {
      this._draft.energy.hero.export_color = e.target.value.toUpperCase();
      this._markDirty();
    });

    on("#in-solar-enabled", "change", (e) => {
      this._draft.energy.solar.enabled = e.target.checked;
      if (e.target.checked && !this._draft.energy.solar.entity_id) {
        this._draft.energy.solar.entity_id = this._config?.ha_energy_defaults?.solar_power || "";
      }
      this._markDirty();
    });
    on("#in-solar-entity", "change", (e) => {
      this._draft.energy.solar.entity_id = e.target.value;
      this._markDirty();
    });
    on("#in-solar-goal", "input", (e) => {
      const v = Number(e.target.value);
      if (v > 0) {
        this._draft.energy.solar.goal = v;
        this._dirty = true;
        const wrap = this.shadowRoot.querySelector(".preview-wrap");
        if (wrap) wrap.innerHTML = this._renderPreviewSvg();
      }
    });
    on("#in-solar-col", "input", (e) => {
      this._draft.energy.solar.color = e.target.value.toUpperCase();
      this._markDirty();
    });

    on("#btn-energy-only", "click", () => {
      this._sensorEnergyOnly = !this._sensorEnergyOnly;
      this._render();
    });

    on("#in-sensor-search", "input", (e) => {
      this._sensorSearch = e.target.value;
      this._render();
      const inp = this.shadowRoot.querySelector("#in-sensor-search");
      if (inp) {
        inp.focus();
        inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    });

    on("#btn-add-ring", "click", () => {
      const rings = this._draft.energy.rings || [];
      if (rings.length >= 5) return;
      const firstSensor = this._config?.sensors?.[0];
      rings.push({
        entity_id: firstSensor?.id || "",
        label: "",
        goal: defaultGoalForUnit(firstSensor?.unit),
        color: RING_PALETTE[rings.length % RING_PALETTE.length],
      });
      this._draft.energy.rings = rings;
      this._markDirty();
    });

    onAll("[data-ring-entity]", "change", (e, el) => {
      const idx = Number(el.getAttribute("data-ring-entity"));
      const eid = e.target.value;
      const s = this._sensorById(eid);
      this._draft.energy.rings[idx].entity_id = eid;
      if (s) {
        this._draft.energy.rings[idx].goal = defaultGoalForUnit(s.unit);
      }
      this._markDirty();
    });
    onAll("[data-ring-label]", "input", (e, el) => {
      const idx = Number(el.getAttribute("data-ring-label"));
      this._draft.energy.rings[idx].label = e.target.value;
      this._dirty = true;
      const wrap = this.shadowRoot.querySelector(".preview-wrap");
      if (wrap) wrap.innerHTML = this._renderPreviewSvg();
    });
    onAll("[data-ring-goal]", "input", (e, el) => {
      const idx = Number(el.getAttribute("data-ring-goal"));
      const v = Number(e.target.value);
      if (v > 0) {
        this._draft.energy.rings[idx].goal = v;
        this._dirty = true;
        const wrap = this.shadowRoot.querySelector(".preview-wrap");
        if (wrap) wrap.innerHTML = this._renderPreviewSvg();
      }
    });
    onAll("[data-ring-swatch]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-ring-swatch"));
      this._draft.energy.rings[idx].color = el.getAttribute("data-col");
      this._markDirty();
    });
    onAll("[data-ring-color]", "input", (e, el) => {
      const idx = Number(el.getAttribute("data-ring-color"));
      this._draft.energy.rings[idx].color = e.target.value.toUpperCase();
      this._markDirty();
    });
    onAll("[data-ring-up]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-ring-up"));
      if (idx > 0) {
        const arr = this._draft.energy.rings;
        [arr[idx - 1], arr[idx]] = [arr[idx], arr[idx - 1]];
        this._markDirty();
      }
    });
    onAll("[data-ring-down]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-ring-down"));
      const arr = this._draft.energy.rings;
      if (idx < arr.length - 1) {
        [arr[idx], arr[idx + 1]] = [arr[idx + 1], arr[idx]];
        this._markDirty();
      }
    });
    onAll("[data-ring-del]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-ring-del"));
      this._draft.energy.rings.splice(idx, 1);
      this._markDirty();
    });

    // Bars bindings
    on("#btn-add-bar", "click", () => {
      const bars = this._draft.energy.bars || [];
      if (bars.length >= 3) return;
      const firstSensor = this._config?.sensors?.[0];
      bars.push({
        entity_id: firstSensor?.id || "",
        label: "",
        goal: defaultGoalForUnit(firstSensor?.unit),
        color: ["#E2E8F0", "#22C55E", "#FB923C"][bars.length % 3],
      });
      this._draft.energy.bars = bars;
      this._markDirty();
    });
    onAll("[data-bar-entity]", "change", (e, el) => {
      const idx = Number(el.getAttribute("data-bar-entity"));
      const eid = e.target.value;
      const s = this._sensorById(eid);
      this._draft.energy.bars[idx].entity_id = eid;
      if (s) this._draft.energy.bars[idx].goal = defaultGoalForUnit(s.unit);
      this._markDirty();
    });
    onAll("[data-bar-label]", "input", (e, el) => {
      const idx = Number(el.getAttribute("data-bar-label"));
      this._draft.energy.bars[idx].label = e.target.value;
      this._dirty = true;
      const wrap = this.shadowRoot.querySelector(".preview-wrap");
      if (wrap) wrap.innerHTML = this._renderPreviewSvg();
    });
    onAll("[data-bar-goal]", "input", (e, el) => {
      const idx = Number(el.getAttribute("data-bar-goal"));
      const v = Number(e.target.value);
      if (v > 0) {
        this._draft.energy.bars[idx].goal = v;
        this._dirty = true;
        const wrap = this.shadowRoot.querySelector(".preview-wrap");
        if (wrap) wrap.innerHTML = this._renderPreviewSvg();
      }
    });
    onAll("[data-bar-color]", "input", (e, el) => {
      const idx = Number(el.getAttribute("data-bar-color"));
      this._draft.energy.bars[idx].color = e.target.value.toUpperCase();
      this._markDirty();
    });
    onAll("[data-bar-del]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-bar-del"));
      this._draft.energy.bars.splice(idx, 1);
      this._markDirty();
    });
    on("#in-grid-price", "input", (e) => {
      this._draft.energy.grid_price_eur = e.target.value === "" ? null : Number(e.target.value);
      this._markDirty(false);
    });
    on("#in-gas-price", "input", (e) => {
      this._draft.energy.gas_price_eur = e.target.value === "" ? null : Number(e.target.value);
      this._markDirty(false);
    });

    // Favorites toggle
    onAll("[data-toggle-fav]", "click", (_, el) => {
      const eid = el.getAttribute("data-toggle-fav");
      let favs = [...(this._draft.energy.favorites || [])];
      if (favs.includes(eid)) {
        favs = favs.filter((f) => f !== eid);
      } else if (favs.length < 2) {
        favs.push(eid);
      } else {
        favs = [favs[1], eid];
      }
      this._draft.energy.favorites = favs;
      this._markDirty();
    });

    // Modules tab bindings (Weather, Calendar, Security, Cameras, Assist)
    on("#in-weather", "change", (e) => {
      this._draft.ambient = this._draft.ambient || { weather_entity: "", calendars: [], max_events: 3, lookahead_hours: 12 };
      this._draft.ambient.weather_entity = e.target.value;
      this._markDirty(false);
    });
    on("#in-cal-max", "change", (e) => {
      this._draft.ambient = this._draft.ambient || { weather_entity: "", calendars: [], max_events: 3, lookahead_hours: 12 };
      this._draft.ambient.max_events = Math.max(1, Math.min(5, Number(e.target.value) || 3));
      this._markDirty(false);
    });
    on("#in-cal-hours", "change", (e) => {
      this._draft.ambient = this._draft.ambient || { weather_entity: "", calendars: [], max_events: 3, lookahead_hours: 12 };
      this._draft.ambient.lookahead_hours = Math.max(2, Math.min(72, Number(e.target.value) || 12));
      this._markDirty(false);
    });
    onAll("[data-toggle-cal]", "click", (_, el) => {
      const cid = el.getAttribute("data-toggle-cal");
      this._draft.ambient = this._draft.ambient || { weather_entity: "", calendars: [], max_events: 3, lookahead_hours: 12 };
      const list = [...(this._draft.ambient.calendars || [])];
      this._draft.ambient.calendars = list.includes(cid) ? list.filter((x) => x !== cid) : [...list, cid].slice(0, 8);
      this._markDirty();
    });
    on("#in-alarm", "change", (e) => {
      this._draft.security = { alarm_entity: e.target.value };
      this._markDirty(false);
    });
    onAll("[data-toggle-cam]", "click", (_, el) => {
      const cid = el.getAttribute("data-toggle-cam");
      const list = [...(this._draft.cameras || [])];
      this._draft.cameras = list.includes(cid) ? list.filter((x) => x !== cid) : [...list, cid].slice(0, 8);
      this._markDirty();
    });
    on("#in-assist-tts", "change", (e) => {
      this._draft.assist = this._draft.assist || { tts_player: "", quick_prompts: [] };
      this._draft.assist.tts_player = e.target.value;
      this._markDirty(false);
    });
    on("#btn-add-prompt", "click", () => {
      const inp = this.shadowRoot.querySelector("#in-new-prompt");
      const val = (inp?.value || "").trim().slice(0, 80);
      if (!val) return;
      this._draft.assist = this._draft.assist || { tts_player: "", quick_prompts: [] };
      if ((this._draft.assist.quick_prompts || []).length < 6) {
        this._draft.assist.quick_prompts = [...(this._draft.assist.quick_prompts || []), val];
        this._markDirty();
      }
    });
    onAll("[data-del-prompt]", "click", (_, el) => {
      const idx = Number(el.getAttribute("data-del-prompt"));
      this._draft.assist.quick_prompts = (this._draft.assist?.quick_prompts || []).filter((_, i) => i !== idx);
      this._markDirty();
    });

    // Alarm user PIN management bindings
    on("#in-alarm-kind", "change", (e) => {
      this._alarmNewKind = e.target.value;
      this._render();
    });
    on("#btn-add-alarm-user", "click", () => {
      const name = (this.shadowRoot.querySelector("#in-alarm-name")?.value || "").trim();
      const pin = (this.shadowRoot.querySelector("#in-alarm-pin")?.value || "").trim();
      const kind = this._alarmNewKind || "permanent";
      const valid_from = this.shadowRoot.querySelector("#in-alarm-from")?.value || "";
      const valid_until = this.shadowRoot.querySelector("#in-alarm-until")?.value || "";
      if (!name || !/^\d{6,10}$/.test(pin)) {
        this._showToast("Vul een naam en een pincode van 6 tot 10 cijfers in.", true);
        return;
      }
      this._alarmUserAction({ action: "add", name, pin, kind, valid_from, valid_until });
    });
    onAll("[data-del-alarm-user]", "click", (_, el) => {
      this._alarmUserAction({ action: "delete", id: el.getAttribute("data-del-alarm-user") });
    });

    // OTA tab bindings
    on("#btn-ota-check", "click", () => this._loadOta(true));
    on("#btn-ota-save", "click", () => {
      const repoEl = this.shadowRoot.querySelector("#in-ota-repo");
      const autoEl = this.shadowRoot.querySelector("#in-ota-auto");
      this._otaAction({
        action: "save_settings",
        repo: repoEl ? repoEl.value.trim() : "rhmhendriks/home-control",
        auto_update: autoEl ? autoEl.checked : false,
      });
    });
    on("#btn-ota-all", "click", () => this._otaAction({ action: "trigger_all" }));
    onAll("[data-ota-trigger]", "click", (_, el) => {
      this._otaAction({ action: "trigger", profile_id: el.getAttribute("data-ota-trigger") });
    });
    onAll("[data-ota-cancel]", "click", (_, el) => {
      this._otaAction({ action: "cancel", profile_id: el.getAttribute("data-ota-cancel") });
    });
    onAll("[data-ota-file]", "change", (e, el) => {
      const file = e.target.files?.[0];
      const pid = el.getAttribute("data-ota-file");
      if (file && pid) this._uploadOtaBinary(pid, file);
    });
  }

  _renderModulesTab(d, mediaPlayers) {
    const weathers = this._config?.weathers || [];
    const calendars = this._config?.calendars || [];
    const alarms = this._config?.alarms || [];
    const cameras = this._config?.cameras || [];
    const amb = d.ambient || { weather_entity: "", calendars: [], max_events: 3, lookahead_hours: 12 };
    const sec = d.security || { alarm_entity: "" };
    const selCals = new Set(amb.calendars || []);
    const selCams = new Set(d.cameras || []);
    const assist = d.assist || { tts_player: "", quick_prompts: [] };

    return `
      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">🌦 Buitenweer &amp; Agenda (Rustscherm)</h3>
              <div class="card-sub">Laat leeg om automatisch de eerste weer- en agenda-entiteiten uit Home Assistant te gebruiken.</div>
            </div>
          </div>
          <div class="field">
            <label>Weer-entiteit</label>
            <select id="in-weather">
              <option value="">Automatisch (eerste weather.*)</option>
              ${weathers.map((w) => `<option value="${esc(w.id)}" ${w.id === amb.weather_entity ? "selected" : ""}>${esc(w.name)} (${esc(w.id)})</option>`).join("")}
            </select>
          </div>
          <div class="field">
            <label>Agenda's (leeg = alle agenda's in HA)</label>
            <div class="chip-list">
              ${
                calendars.length > 0
                  ? calendars
                      .map((c) => {
                        const on = selCals.has(c.id);
                        return `<button class="chip ${on ? "fav" : ""}" data-toggle-cal="${esc(c.id)}">${on ? "✓" : "+"} ${esc(c.name)}</button>`;
                      })
                      .join("")
                  : `<span style="font-size:12px;opacity:0.65;">Geen calendar.* entiteiten gevonden in HA.</span>`
              }
            </div>
          </div>
          <div class="row">
            <div class="field grow">
              <label>Max afspraken (1–5)</label>
              <input type="number" id="in-cal-max" min="1" max="5" value="${esc(amb.max_events ?? 3)}"/>
            </div>
            <div class="field grow">
              <label>Vooruitkijken (uren)</label>
              <input type="number" id="in-cal-hours" min="2" max="72" value="${esc(amb.lookahead_hours ?? 12)}"/>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">🛡 Beveiliging (Alarm) &amp; 📷 Camera's</h3>
              <div class="card-sub">Kies je alarmpaneel en welke camera's op de Camera-pagina zichtbaar zijn.</div>
            </div>
          </div>
          <div class="field">
            <label>Alarmpaneel</label>
            <select id="in-alarm">
              <option value="">Automatisch (eerste alarm_control_panel.*)</option>
              ${alarms.map((a) => `<option value="${esc(a.id)}" ${a.id === sec.alarm_entity ? "selected" : ""}>${esc(a.name)} (${esc(a.id)})</option>`).join("")}
            </select>
          </div>
          <div class="field">
            <label>Camera's (leeg = automatisch alle camera's, max 8)</label>
            <div class="chip-list">
              ${
                cameras.length > 0
                  ? cameras
                      .map((c) => {
                        const on = selCams.has(c.id);
                        return `<button class="chip ${on ? "fav" : ""}" data-toggle-cam="${esc(c.id)}">${on ? "✓" : "+"} ${esc(c.name)}</button>`;
                      })
                      .join("")
                  : `<span style="font-size:12px;opacity:0.65;">Geen camera.* entiteiten gevonden in HA.</span>`
              }
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">🎙 Assist (Spraak &amp; Snelle opdrachten)</h3>
            <div class="card-sub">Koppel een optionele speaker voor gesproken antwoorden en stel tot 6 snelle Assist-knoppen in.</div>
          </div>
        </div>
        <div class="field">
          <label>Antwoord-speaker (TTS)</label>
          <select id="in-assist-tts">
            <option value="">Standaard mediaspeler van dit scherm</option>
            ${mediaPlayers.map((m) => `<option value="${esc(m.id)}" ${m.id === assist.tts_player ? "selected" : ""}>${esc(m.name)} (${esc(m.id)})</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>Snelle Assist-opdrachten (${(assist.quick_prompts || []).length}/6)</label>
          <div class="chip-list" style="margin-bottom:10px;">
            ${(assist.quick_prompts || [])
              .map(
                (p, idx) =>
                  `<span class="chip">${esc(p)} <button class="btn btn-sm" style="padding:1px 6px;" data-del-prompt="${idx}">×</button></span>`
              )
              .join("") || `<span style="font-size:12px;opacity:0.65;">Leeg = standaard opdrachten ("Zet alle lampen uit", "Hoe warm is het buiten?", "Agenda vandaag").</span>`}
          </div>
          ${
            (assist.quick_prompts || []).length < 6
              ? `<div class="row">
                  <input type="text" id="in-new-prompt" class="grow" placeholder="Bijv. Zet alle lampen beneden uit" maxlength="80"/>
                  <button class="btn btn-sm btn-primary" id="btn-add-prompt">+ Toevoegen</button>
                </div>`
              : ""
          }
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">🔐 Alarm-gebruikers &amp; Pincodes (verplicht 6–10 cijfers)</h3>
            <div class="card-sub">Beheer vaste codes, eenmalige codes (1× uitzetten + weer aanzetten) en tijdelijke codes met geldigheidsperiode voor Ring &amp; Tuya alarm.</div>
          </div>
        </div>
        <div style="margin-bottom:14px;">
          ${
            (this._alarmUsers || []).length === 0
              ? `<div style="font-size:12px;opacity:0.7;">Nog geen alarmgebruikers ingesteld. Voeg hieronder een gebruiker toe met een 6–10 cijferige code.</div>`
              : (this._alarmUsers || [])
                  .map((u) => {
                    const kindLabel =
                      u.kind === "once"
                        ? u.once_stage === "used"
                          ? "Eenmalig (verbruikt)"
                          : u.once_stage === "disarmed"
                            ? "Eenmalig (uitgeschakeld, 1× aan nog over)"
                            : "Eenmalig (klaar)"
                        : u.kind === "temporary"
                          ? `Tijdelijk (${(u.valid_from || "").slice(0, 16).replace("T", " ")} → ${(u.valid_until || "").slice(0, 16).replace("T", " ")})`
                          : "Vast";
                    return `
                      <div class="row" style="justify-content:space-between;padding:8px 12px;border:1px solid var(--divider-color,rgba(255,255,255,0.1));border-radius:10px;margin-bottom:8px;">
                        <div class="row">
                          <strong>${esc(u.name)}</strong>
                          <span class="badge ${u.kind === "once" && u.once_stage === "used" ? "warn" : "ok"}">${esc(kindLabel)}</span>
                        </div>
                        <button class="btn btn-sm btn-danger" data-del-alarm-user="${esc(u.id)}">Verwijder</button>
                      </div>`;
                  })
                  .join("")
          }
        </div>
        <div class="ring-item">
          <div class="row" style="margin-bottom:8px;">
            <input type="text" id="in-alarm-name" class="grow" placeholder="Naam (bijv. Gast / Schoonmaker / Eigen naam)" maxlength="48"/>
            <input type="text" id="in-alarm-pin" style="width:160px;" placeholder="Code (6–10 cijfers)" maxlength="10" inputmode="numeric"/>
            <select id="in-alarm-kind" style="width:180px;">
              <option value="permanent" ${this._alarmNewKind === "permanent" ? "selected" : ""}>Vast</option>
              <option value="once" ${this._alarmNewKind === "once" ? "selected" : ""}>Eenmalig (uit + aan)</option>
              <option value="temporary" ${this._alarmNewKind === "temporary" ? "selected" : ""}>Tijdelijk (van / tot)</option>
            </select>
          </div>
          ${
            this._alarmNewKind === "temporary"
              ? `<div class="row" style="margin-bottom:8px;">
                  <div class="field grow" style="margin:0;">
                    <label>Geldig vanaf</label>
                    <input type="datetime-local" id="in-alarm-from" style="width:100%;padding:8px;border-radius:10px;border:1px solid var(--divider-color,rgba(255,255,255,0.16));background:var(--primary-background-color,#111318);color:inherit;"/>
                  </div>
                  <div class="field grow" style="margin:0;">
                    <label>Geldig tot</label>
                    <input type="datetime-local" id="in-alarm-until" style="width:100%;padding:8px;border-radius:10px;border:1px solid var(--divider-color,rgba(255,255,255,0.16));background:var(--primary-background-color,#111318);color:inherit;"/>
                  </div>
                </div>`
              : ""
          }
          <button class="btn btn-primary btn-sm" id="btn-add-alarm-user" ${this._alarmBusy ? "disabled" : ""}>+ Gebruiker toevoegen</button>
        </div>
      </div>
    `;
  }

  _renderOtaTab(profiles) {
    const ota = this._ota;
    const rel = ota?.release;
    const settings = ota?.settings || { repo: "rhmhendriks/home-control", auto_update: false };
    const jobs = ota?.jobs || {};

    return `
      <div class="card" style="margin-bottom:16px;border-color:rgba(245,158,11,0.45);background:rgba(245,158,11,0.08);">
        <div style="font-size:13px;line-height:1.45;">
          <strong>⚠️ Let op vóór het updaten:</strong> Tijdens het wissen en schrijven van de flash kan het scherm kort <strong>blauw knipperen</strong> (hetzelfde blauw als bij een herstart). Dat is normaal op het MIPI-DSI-scherm — <strong>haal de stroom niet van het scherm</strong> totdat het automatisch opnieuw is opgestart.
        </div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">Laatste GitHub Firmware Release</h3>
              <div class="card-sub">Home Assistant downloadt en verifieert (SHA-256) de firmware en stuurt deze lokaal naar het scherm.</div>
            </div>
            <button class="btn btn-sm" id="btn-ota-check" ${this._otaLoading ? "disabled" : ""}>
              ${this._otaLoading ? "Controleren…" : "Nu controleren"}
            </button>
          </div>
          ${
            !ota && this._otaLoading
              ? `<div style="opacity:0.7;font-size:13px;">GitHub Releases controleren…</div>`
              : rel?.ok
                ? `
                  <div class="row" style="margin-bottom:10px;">
                    <span class="badge ok">Versie: ${esc(rel.version)}</span>
                    ${rel.has_binary ? `<span class="badge ok">home_control.bin (${(rel.bin_size / 1048576).toFixed(2)} MB)</span>` : `<span class="badge warn">Geen .bin in release</span>`}
                    ${rel.sha256 ? `<span class="badge">SHA-256 ✓</span>` : ""}
                  </div>
                  ${rel.notes ? `<div style="font-size:12px;opacity:0.8;white-space:pre-wrap;margin-bottom:12px;max-height:140px;overflow:auto;">${esc(rel.notes)}</div>` : ""}
                  <div class="row">
                    <button class="btn btn-primary" id="btn-ota-all" ${!rel.has_binary || this._otaBusy ? "disabled" : ""}>
                      ⬆️ Alle gekoppelde schermen updaten naar ${esc(rel.version)}
                    </button>
                    ${rel.html_url ? `<a class="btn btn-sm" href="${esc(rel.html_url)}" target="_blank" rel="noopener" style="text-decoration:none;">Bekijk op GitHub</a>` : ""}
                  </div>
                `
                : `<div style="font-size:13px;color:#fbbf24;">${esc(rel?.error || "Klik op 'Nu controleren' om de nieuwste release op te halen.")}</div>`
          }
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h3 class="card-title">OTA-instellingen</h3>
              <div class="card-sub">Schermen met v0.2.0+ beschikken over dual-OTA + automatische rollback bij fouten.</div>
            </div>
          </div>
          <div class="field">
            <label>GitHub repository (eigenaar/repo)</label>
            <input type="text" id="in-ota-repo" value="${esc(settings.repo)}" placeholder="rhmhendriks/home-control"/>
          </div>
          <div class="switch-row">
            <div>
              <div style="font-size:13px;font-weight:600;">Automatisch updaten</div>
              <div style="font-size:11px;opacity:0.7;">Werk gekoppelde schermen (v0.2.0+) automatisch bij zodra er een nieuwe GitHub Release is.</div>
            </div>
            <input type="checkbox" id="in-ota-auto" ${settings.auto_update ? "checked" : ""} style="width:20px;height:20px;cursor:pointer;"/>
          </div>
          <button class="btn btn-primary btn-sm" id="btn-ota-save" ${this._otaBusy ? "disabled" : ""}>OTA-instellingen opslaan</button>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h3 class="card-title">Schermen &amp; Firmware-status</h3>
            <div class="card-sub">Start een draadloze update per scherm of upload een lokaal gecompileerde home_control.bin.</div>
          </div>
        </div>
        ${
          profiles.length === 0
            ? `<div style="opacity:0.65;font-size:13px;">Nog geen schermen geconfigureerd.</div>`
            : profiles
                .map((p) => {
                  const job = jobs[p.id];
                  const active = job && ["queued", "downloading", "verifying", "rebooting"].includes(job.status);
                  const pct = job?.progress || 0;
                  return `
                    <div class="ring-item">
                      <div class="row" style="justify-content:space-between;margin-bottom:8px;">
                        <div class="row">
                          <strong>${esc(p.name)}</strong>
                          <span class="badge ${p.online ? "ok" : p.paired ? "warn" : ""}">${p.online ? "● Online" : p.paired ? "Offline" : "Niet gekoppeld"}</span>
                          <span class="badge">Huidige firmware: ${esc(p.firmware || "onbekend")}</span>
                        </div>
                        <div class="row">
                          ${
                            active
                              ? `<button class="btn btn-sm btn-danger" data-ota-cancel="${esc(p.id)}">Annuleren</button>`
                              : `<button class="btn btn-primary btn-sm" data-ota-trigger="${esc(p.id)}" ${!p.paired || !rel?.has_binary || this._otaBusy ? "disabled" : ""}>⬆️ Update naar ${esc(rel?.version || "nieuwste")}</button>`
                          }
                          <label class="btn btn-sm" style="cursor:pointer;">
                            📁 Lokale .bin
                            <input type="file" accept=".bin" data-ota-file="${esc(p.id)}" style="display:none;"/>
                          </label>
                        </div>
                      </div>
                      ${
                        job
                          ? `<div style="margin-top:6px;">
                              <div style="font-size:12px;margin-bottom:4px;color:${job.status === "failed" ? "#f87171" : job.status === "done" ? "#4ade80" : "#38bdf8"};">
                                ${esc(job.message || job.status)} (${pct}%)
                              </div>
                              <div style="height:6px;background:rgba(255,255,255,0.1);border-radius:3px;overflow:hidden;">
                                <div style="height:100%;width:${pct}%;background:${job.status === "failed" ? "#ef4444" : job.status === "done" ? "#22c55e" : "#38bdf8"};transition:width 0.3s;"></div>
                              </div>
                            </div>`
                          : ""
                      }
                    </div>`;
                })
                .join("")
        }
      </div>
    `;
  }
}

if (!customElements.get("home-control-center-panel")) {
  customElements.define("home-control-center-panel", HomeControlCenterPanel);
}
