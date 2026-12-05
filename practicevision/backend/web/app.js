(() => {
  "use strict";

  const API_BASE = "/api/v1";
  const AUTH_STORE_KEY = "pv_saas_auth_session";
  const ACT_STORE_KEY = "pv_saas_activation_session";
  const DEVICE_ID_KEY = "pv_browser_device_id";

  const state = {
    accessToken: null,
    refreshToken: null,
    user: null,
    activationSession: null,
    activeTab: "dashboard",
    parsedQuestion: null,
    lastExplanation: null,
    lastExplanationId: null,
  };

  const el = (id) => document.getElementById(id);

  function showBanner(msg, kind = "info") {
    const box = el("global-alert");
    box.textContent = msg;
    box.className = `banner banner-${kind}`;
  }

  function clearBanner() {
    const box = el("global-alert");
    box.textContent = "";
    box.className = "banner hidden";
  }

  function getBrowserDeviceId() {
    let id = window.localStorage.getItem(DEVICE_ID_KEY);
    if (!id || id.length < 32) {
      const bytes = new Uint8Array(32);
      if (window.crypto && window.crypto.getRandomValues) {
        window.crypto.getRandomValues(bytes);
      } else {
        for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
      }
      id = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      window.localStorage.setItem(DEVICE_ID_KEY, id);
    }
    return id;
  }

  function loadStoredSessions() {
    for (const store of [window.sessionStorage, window.localStorage]) {
      try {
        const raw = store.getItem(AUTH_STORE_KEY);
        if (!raw) continue;
        const parsed = JSON.parse(raw);
        if (parsed && parsed.accessToken) {
          state.accessToken = parsed.accessToken;
          state.refreshToken = parsed.refreshToken || null;
          state.user = parsed.user || null;
          if (store === window.localStorage) el("remember-browser").checked = true;
          break;
        }
      } catch (_err) {
        // ignore invalid storage
      }
    }
    try {
      const rawAct = window.sessionStorage.getItem(ACT_STORE_KEY);
      if (rawAct) state.activationSession = JSON.parse(rawAct);
    } catch (_err) {
      state.activationSession = null;
    }
  }

  function saveAuthSession() {
    window.sessionStorage.removeItem(AUTH_STORE_KEY);
    window.localStorage.removeItem(AUTH_STORE_KEY);
    if (!state.accessToken) return;
    const payload = JSON.stringify({
      accessToken: state.accessToken,
      refreshToken: state.refreshToken,
      user: state.user,
    });
    const target = el("remember-browser").checked ? window.localStorage : window.sessionStorage;
    target.setItem(AUTH_STORE_KEY, payload);
  }

  function saveActivationSession(session) {
    state.activationSession = session;
    if (!session) {
      window.sessionStorage.removeItem(ACT_STORE_KEY);
    } else {
      window.sessionStorage.setItem(ACT_STORE_KEY, JSON.stringify(session));
    }
    renderActivationStatus();
  }

  async function extractError(resp) {
    try {
      const body = await resp.json();
      if (body && body.error && body.error.message) return body.error.message;
      if (body && body.detail) {
        return typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch (_err) {
      // ignore
    }
    return `HTTP ${resp.status}`;
  }

  async function refreshAccessToken() {
    if (!state.refreshToken) return false;
    const resp = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: state.refreshToken }),
    });
    if (!resp.ok) return false;
    const data = await resp.json();
    state.accessToken = data.access_token;
    state.refreshToken = data.refresh_token || state.refreshToken;
    state.user = data.user || state.user;
    saveAuthSession();
    return true;
  }

  async function apiFetch(path, options = {}, retryAuth = true) {
    const headers = new Headers(options.headers || {});
    if (state.accessToken) headers.set("Authorization", `Bearer ${state.accessToken}`);
    const resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
    if (resp.status === 401 && retryAuth && state.refreshToken) {
      if (await refreshAccessToken()) return apiFetch(path, options, false);
      clearAuthState();
    }
    if (!resp.ok) throw new Error(await extractError(resp));
    return resp.json();
  }

  function clearAuthState() {
    state.accessToken = null;
    state.refreshToken = null;
    state.user = null;
    saveAuthSession();
    renderAuthUI();
    if (state.activeTab === "admin") switchTab("dashboard");
  }

  function switchTab(tabName) {
    if (!state.accessToken || !state.user) {
      for (const view of document.querySelectorAll(".tab-view")) {
        view.classList.add("hidden");
        view.classList.remove("active");
      }
      return;
    }
    const isAdmin = state.user.role === "admin";
    if (!isAdmin && tabName !== "licenses") {
      tabName = "licenses";
    }
    state.activeTab = tabName;
    for (const btn of document.querySelectorAll(".nav-tab")) {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    }
    for (const view of document.querySelectorAll(".tab-view")) {
      view.classList.toggle("hidden", view.id !== `view-${tabName}`);
      view.classList.toggle("active", view.id === `view-${tabName}`);
    }
    if (tabName === "admin" && isAdmin) {
      refreshAdminConsole();
    } else if (tabName === "analytics" && isAdmin) {
      refreshUserAnalytics();
    }
  }

  function renderAuthUI() {
    const signedIn = Boolean(state.accessToken && state.user);
    const isAdmin = Boolean(signedIn && state.user.role === "admin");
    const navTabs = el("nav-tabs");
    const authGate = el("auth-gate");
    const userBadge = el("nav-user-badge");
    const logoutBtn = el("btn-nav-logout");

    if (signedIn) {
      const roleTag = (state.user.role || "user").toUpperCase();
      userBadge.textContent = `${state.user.username} (${roleTag})`;
      logoutBtn.classList.remove("hidden");
      authGate.classList.add("hidden");
      navTabs.classList.remove("hidden");
      el("tab-btn-dashboard").classList.toggle("hidden", !isAdmin);
      el("tab-btn-workspace").classList.toggle("hidden", !isAdmin);
      el("tab-btn-analytics").classList.toggle("hidden", !isAdmin);
      el("tab-btn-licenses").classList.remove("hidden");
      el("tab-btn-admin").classList.toggle("hidden", !isAdmin);
      el("u-det-account").textContent = `${state.user.username} (${state.user.email})`;
      el("u-det-role").textContent = roleTag;
      const targetTab = isAdmin ? state.activeTab || "dashboard" : "licenses";
      if (el(`view-${targetTab}`).classList.contains("hidden")) {
        switchTab(targetTab);
      }
    } else {
      userBadge.textContent = "Guest";
      logoutBtn.classList.add("hidden");
      authGate.classList.remove("hidden");
      navTabs.classList.add("hidden");
      for (const view of document.querySelectorAll(".tab-view")) {
        view.classList.add("hidden");
        view.classList.remove("active");
      }
      el("u-det-account").textContent = "Not signed in";
      el("u-det-role").textContent = "—";
    }
  }

  function renderActivationStatus() {
    const act = state.activationSession;
    const box = el("redeem-status-box");
    box.replaceChildren();
    if (!act) {
      el("u-kpi-act").textContent = "Unbound";
      el("u-kpi-act-sub").textContent = "Redeem license in License Management";
      const msg = document.createElement("span");
      msg.className = "muted";
      msg.textContent = "No browser activation session bound yet.";
      box.appendChild(msg);
      return;
    }
    el("u-kpi-act").textContent = (act.status || "active").toUpperCase();
    el("u-kpi-act-sub").textContent = `${act.key_prefix} • ${act.active_device_count}/${act.max_devices} devices`;
    const p = document.createElement("div");
    p.textContent = `License: ${act.label} (${act.key_prefix}) • Status: ${act.status} • Devices: ${act.active_device_count}/${act.max_devices}`;
    box.appendChild(p);
  }

  async function refreshStatus() {
    try {
      const h = await apiFetch("/health", {}, false);
      el("dot-api").className = "dot dot-ok";
      el("status-api").textContent = `API v${h.version}`;
      const provs = h.configured_providers || [];
      el("dot-prov").className = provs.length ? "dot dot-ok" : "dot dot-warn";
      el("status-prov").textContent = provs.length ? provs.join(", ") : "No AI key";
      el("u-kpi-prov-sub").textContent = `Providers: ${provs.join(", ") || "none"}`;
    } catch (_err) {
      el("dot-api").className = "dot dot-err";
      el("status-api").textContent = "API Offline";
    }
    try {
      const r = await apiFetch("/ready", {}, false);
      el("dot-db").className = r.database === "ok" ? "dot dot-ok" : "dot dot-err";
      el("status-db").textContent = `DB: ${r.database}`;
    } catch (_err) {
      el("dot-db").className = "dot dot-err";
      el("status-db").textContent = "DB Error";
    }
  }

  function renderSvgBarChart(containerId, series, valueKey, colorHex) {
    const host = el(containerId);
    host.replaceChildren();
    if (!Array.isArray(series) || series.length === 0) {
      const p = document.createElement("span");
      p.className = "muted";
      p.textContent = "No activity recorded yet.";
      host.appendChild(p);
      return;
    }

    const ns = "http://www.w3.org/2000/svg";
    const width = 560;
    const height = 180;
    const padBottom = 26;
    const padTop = 14;
    const plotH = height - padBottom - padTop;
    const maxVal = Math.max(1, ...series.map((d) => Number(d[valueKey] || 0)));
    const barSlot = width / series.length;
    const barW = Math.max(8, barSlot * 0.62);

    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("class", "chart-svg");

    series.forEach((pt, idx) => {
      const val = Number(pt[valueKey] || 0);
      const barH = Math.max(2, Math.round((val / maxVal) * plotH));
      const x = Math.round(idx * barSlot + (barSlot - barW) / 2);
      const y = padTop + (plotH - barH);

      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", String(x));
      rect.setAttribute("y", String(y));
      rect.setAttribute("width", String(Math.round(barW)));
      rect.setAttribute("height", String(barH));
      rect.setAttribute("rx", "3");
      rect.setAttribute("fill", colorHex);
      const title = document.createElementNS(ns, "title");
      title.textContent = `${pt.date}: ${val}`;
      rect.appendChild(title);
      svg.appendChild(rect);

      if (idx === 0 || idx === series.length - 1 || idx % 3 === 0) {
        const lbl = document.createElementNS(ns, "text");
        lbl.setAttribute("x", String(x + barW / 2));
        lbl.setAttribute("y", String(height - 6));
        lbl.setAttribute("text-anchor", "middle");
        lbl.setAttribute("fill", "#8b949e");
        lbl.setAttribute("font-size", "10");
        lbl.textContent = String(pt.date || "").slice(5);
        svg.appendChild(lbl);
      }
    });

    host.appendChild(svg);
  }

  function renderProviderBars(containerId, providers) {
    const host = el(containerId);
    host.replaceChildren();
    if (!Array.isArray(providers) || providers.length === 0) {
      const p = document.createElement("span");
      p.className = "muted";
      p.textContent = "No AI provider calls recorded yet.";
      host.appendChild(p);
      return;
    }
    const maxTok = Math.max(1, ...providers.map((p) => Number(p.total_tokens || 0)));
    for (const p of providers) {
      const wrap = document.createElement("div");
      wrap.className = "bar-item";
      const head = document.createElement("div");
      head.className = "bar-item-head";
      const left = document.createElement("span");
      left.textContent = `${p.provider_name} (${p.request_count} reqs)`;
      const right = document.createElement("span");
      right.textContent = `${Number(p.total_tokens || 0).toLocaleString()} tokens • $${Number(p.estimated_cost_usd || 0).toFixed(6)}`;
      head.append(left, right);

      const track = document.createElement("div");
      track.className = "bar-track";
      const fill = document.createElement("div");
      fill.className = "bar-fill";
      fill.style.width = `${Math.max(4, Math.round((Number(p.total_tokens || 0) / maxTok) * 100))}%`;
      track.appendChild(fill);
      wrap.append(head, track);
      host.appendChild(wrap);
    }
  }

  async function refreshUserAnalytics() {
    if (!state.accessToken) return;
    try {
      const isAdmin = Boolean(state.user && state.user.role === "admin");
      if (!isAdmin) {
        const [me, myLics] = await Promise.all([
          apiFetch("/auth/me"),
          apiFetch("/activation/my-licenses"),
        ]);
        state.user = me;
        saveAuthSession();
        renderAuthUI();
        renderMyLicenses(myLics);
        return;
      }

      const [me, analytics, sessions, myLics] = await Promise.all([
        apiFetch("/auth/me"),
        apiFetch("/usage/analytics?days=14"),
        apiFetch("/sessions"),
        apiFetch("/activation/my-licenses"),
      ]);
      state.user = me;
      saveAuthSession();
      renderAuthUI();

      el("u-kpi-ocr").textContent = Number(analytics.total_ocr_requests || 0).toLocaleString();
      el("u-kpi-ai").textContent = Number(analytics.total_ai_requests || 0).toLocaleString();
      el("u-kpi-tokens-sub").textContent = `${Number(analytics.total_tokens || 0).toLocaleString()} total tokens`;
      el("u-kpi-cost").textContent = `$${Number(analytics.estimated_cost_usd || 0).toFixed(6)}`;

      el("an-ocr").textContent = Number(analytics.total_ocr_requests || 0).toLocaleString();
      el("an-ai").textContent = Number(analytics.total_ai_requests || 0).toLocaleString();
      el("an-ai-split").textContent = `${analytics.explain_requests} explain • ${analytics.verify_requests} verify`;
      el("an-tokens").textContent = Number(analytics.total_tokens || 0).toLocaleString();
      el("an-tokens-split").textContent = `In: ${analytics.input_tokens} • Out: ${analytics.output_tokens}`;
      el("an-cost").textContent = `$${Number(analytics.estimated_cost_usd || 0).toFixed(6)}`;

      renderModelTable("u-model-body", analytics.by_model);
      renderSvgBarChart("chart-user-daily", analytics.daily_activity, "total_requests", "#3b82f6");
      renderSvgBarChart("chart-user-tokens", analytics.daily_activity, "total_tokens", "#10b981");
      renderProviderBars("chart-user-providers", analytics.by_provider);
      renderSessions(sessions);
      renderMyLicenses(myLics);
    } catch (err) {
      showBanner(`Could not refresh user data: ${err.message}`, "warn");
    }
  }

  function renderModelTable(bodyId, rows) {
    const body = el(bodyId);
    body.replaceChildren();
    if (!Array.isArray(rows) || rows.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "empty-cell";
      td.textContent = "No model usage recorded yet.";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    for (const r of rows) {
      const tr = document.createElement("tr");
      tr.append(
        cell(r.provider_name),
        cell(r.model_name),
        cell(Number(r.request_count || 0).toLocaleString()),
        cell(Number(r.total_tokens || 0).toLocaleString()),
        cell(`$${Number(r.estimated_cost_usd || 0).toFixed(6)}`),
      );
      body.appendChild(tr);
    }
  }

  function renderMyLicenses(licenses) {
    const body = el("my-licenses-body");
    body.replaceChildren();
    if (!Array.isArray(licenses) || licenses.length === 0) {
      el("u-det-lic").textContent = state.activationSession ? state.activationSession.key_prefix : "None";
      el("u-det-devices").textContent = state.activationSession ? `${state.activationSession.active_device_count}/${state.activationSession.max_devices}` : "—";
      el("u-det-expiry").textContent = state.activationSession ? formatTs(state.activationSession.expires_at) : "—";
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "empty-cell";
      td.textContent = "No licenses explicitly assigned to your username.";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    const primary = licenses[0];
    el("u-det-lic").textContent = `${primary.key_prefix} (${primary.status})`;
    el("u-det-devices").textContent = `${primary.active_device_count} / ${primary.max_devices}`;
    el("u-det-expiry").textContent = formatTs(primary.expires_at);
    for (const lic of licenses) {
      const tr = document.createElement("tr");
      tr.append(
        cell(lic.key_prefix),
        cell(lic.label),
        badgeCell(lic.status),
        cell(`${lic.active_device_count} / ${lic.max_devices}`),
        cell(formatTs(lic.expires_at)),
      );
      body.appendChild(tr);
    }
  }

  function renderSessions(sessions) {
    const body = el("sessions-body");
    body.replaceChildren();
    if (!Array.isArray(sessions) || sessions.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "No saved practice sessions yet.";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    for (const s of sessions) {
      const tr = document.createElement("tr");
      const actTd = document.createElement("td");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-danger btn-sm";
      btn.textContent = "Delete";
      btn.addEventListener("click", async () => {
        await apiFetch(`/sessions/${encodeURIComponent(s.id)}`, { method: "DELETE" });
        await refreshUserAnalytics();
      });
      actTd.appendChild(btn);
      tr.append(
        cell(s.title),
        cell(s.adapter_name),
        cell(s.screenshot_stored ? "Yes" : "No"),
        cell(formatTs(s.created_at)),
        cell(formatTs(s.expires_at)),
        actTd,
      );
      body.appendChild(tr);
    }
  }

  async function refreshAdminConsole() {
    if (!state.accessToken || !state.user || state.user.role !== "admin") return;
    try {
      const licSearch = encodeURIComponent(el("adm-lic-search").value.trim());
      const licStatus = encodeURIComponent(el("adm-lic-filter").value);
      const userSearch = encodeURIComponent(el("adm-user-search").value.trim());
      const userRole = encodeURIComponent(el("adm-user-role").value);
      const auditEvt = encodeURIComponent(el("adm-audit-filter").value);

      const [overview, licensesPage, usersPage, auditPage] = await Promise.all([
        apiFetch("/admin/overview?days=14"),
        apiFetch(`/admin/licenses?search=${licSearch}&status=${licStatus}&page=1&page_size=25`),
        apiFetch(`/admin/users?search=${userSearch}&role=${userRole}&page=1&page_size=25`),
        apiFetch(`/admin/audit-logs?event_type=${auditEvt}&page=1&page_size=30`),
      ]);

      el("adm-total-users").textContent = overview.total_users;
      el("adm-active-users").textContent = overview.active_users;
      el("adm-devices").textContent = overview.activated_devices;
      el("adm-licenses").textContent = `${overview.active_licenses} / ${overview.total_licenses}`;
      el("adm-ocr").textContent = overview.total_ocr_requests;
      el("adm-ai").textContent = overview.total_ai_requests;
      el("adm-tokens").textContent = Number(overview.total_tokens || 0).toLocaleString();
      el("adm-cost").textContent = `$${Number(overview.estimated_cost_usd || 0).toFixed(6)}`;

      renderSvgBarChart("chart-admin-daily", overview.daily_activity, "total_requests", "#3b82f6");
      renderProviderBars("chart-admin-providers", overview.by_provider);
      renderAdminLicenses(licensesPage.items);
      renderAdminUsers(usersPage.items);
      renderAdminAudits(auditPage.items);
    } catch (err) {
      showBanner(`Admin console refresh failed: ${err.message}`, "err");
    }
  }

  function renderAdminLicenses(items) {
    const body = el("admin-licenses-body");
    body.replaceChildren();
    if (!Array.isArray(items) || items.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 7;
      td.className = "empty-cell";
      td.textContent = "No activation licenses match filter.";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (const lic of items) {
      const tr = document.createElement("tr");
      const actions = document.createElement("td");
      actions.className = "row-gap wrap";

      const inspectBtn = actionBtn("Details", "btn-secondary", async () => {
        const detail = await apiFetch(`/admin/licenses/${encodeURIComponent(lic.id)}`);
        const box = el("admin-lic-detail-box");
        box.classList.remove("hidden");
        box.textContent =
          `License ${detail.license.key_prefix} (${detail.license.id}) — ` +
          `Bound Devices: ${detail.devices.length} | Audit Events: ${detail.audit_events.length} | Notes: ${detail.license.notes || "—"}`;
      });

      const renewBtn = actionBtn("Renew +90d", "btn-secondary", async () => {
        await apiFetch(`/admin/licenses/${encodeURIComponent(lic.id)}/renew`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ expires_in_days: 90 }),
        });
        await refreshAdminConsole();
      });

      const susBtn =
        lic.status === "suspended" || lic.status === "revoked"
          ? actionBtn("Restore", "btn-secondary", async () => {
              await apiFetch(`/admin/licenses/${encodeURIComponent(lic.id)}/restore`, { method: "POST" });
              await refreshAdminConsole();
            })
          : actionBtn("Suspend", "btn-secondary", async () => {
              await apiFetch(`/admin/licenses/${encodeURIComponent(lic.id)}/suspend`, { method: "POST" });
              await refreshAdminConsole();
            });

      const resetBtn = actionBtn("Reset Devices", "btn-secondary", async () => {
        if (!window.confirm(`Reset all active device bindings for ${lic.key_prefix}?`)) return;
        await apiFetch(`/admin/licenses/${encodeURIComponent(lic.id)}/reset-devices`, { method: "POST" });
        await refreshAdminConsole();
      });

      const revokeBtn = actionBtn("Revoke", "btn-danger", async () => {
        if (!window.confirm(`Revoke license ${lic.key_prefix}? Bound executables will be blocked.`)) return;
        await apiFetch(`/admin/licenses/${encodeURIComponent(lic.id)}/revoke`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason: "Admin revocation" }),
        });
        await refreshAdminConsole();
      });
      revokeBtn.disabled = lic.status === "revoked";

      actions.append(inspectBtn, renewBtn, susBtn, resetBtn, revokeBtn);
      tr.append(
        cell(`${lic.key_prefix} (${lic.id.slice(0, 8)})`),
        cell(`${lic.label}${lic.assigned_username ? ` • @${lic.assigned_username}` : ""}`),
        badgeCell(lic.status),
        cell(`${lic.active_device_count} / ${lic.max_devices}`),
        cell(formatTs(lic.last_validated_at)),
        cell(formatTs(lic.expires_at)),
        actions,
      );
      body.appendChild(tr);
    }
  }

  function renderAdminUsers(items) {
    const body = el("admin-users-body");
    body.replaceChildren();
    if (!Array.isArray(items) || items.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 7;
      td.className = "empty-cell";
      td.textContent = "No users match filter.";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (const u of items) {
      const tr = document.createElement("tr");
      const actions = document.createElement("td");
      actions.className = "row-gap wrap";

      const grantBtn = actionBtn("Grant License", "btn-primary", async () => {
        const res = await apiFetch("/admin/licenses", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            label: `User License: ${u.username}`,
            max_devices: 2,
            expires_in_days: 90,
            assigned_username: u.username,
          }),
        });
        const banner = el("admin-issued-banner");
        banner.textContent = `Issued key for ${u.username} (shown once): ${res.activation_key}`;
        banner.classList.remove("hidden");
        await refreshAdminConsole();
      });

      const toggleBtn = u.is_active
        ? actionBtn("Suspend", "btn-danger", async () => {
            if (!window.confirm(`Suspend user '${u.username}'?`)) return;
            await apiFetch(`/admin/users/${encodeURIComponent(u.id)}/suspend`, { method: "POST" });
            await refreshAdminConsole();
          })
        : actionBtn("Restore", "btn-secondary", async () => {
            await apiFetch(`/admin/users/${encodeURIComponent(u.id)}/restore`, { method: "POST" });
            await refreshAdminConsole();
          });

      const resetDevBtn = actionBtn("Reset Devices", "btn-secondary", async () => {
        if (!window.confirm(`Reset bound devices for '${u.username}'?`)) return;
        await apiFetch(`/admin/users/${encodeURIComponent(u.id)}/reset-devices`, { method: "POST" });
        await refreshAdminConsole();
      });

      actions.append(grantBtn, toggleBtn, resetDevBtn);
      tr.append(
        cell(`${u.username} (${u.email})`),
        badgeCell(u.role.toUpperCase(), u.role === "admin" ? "info" : "muted"),
        badgeCell(u.is_active ? "active" : "suspended", u.is_active ? "ok" : "err"),
        cell(`${u.license_status} (${u.active_device_count} devices)`),
        cell(`${u.total_requests} reqs / ${Number(u.total_tokens || 0).toLocaleString()} tok`),
        cell(`${formatTs(u.last_active_at)} / ${formatTs(u.created_at)}`),
        actions,
      );
      body.appendChild(tr);
    }
  }

  function renderAdminAudits(items) {
    const body = el("admin-audit-body");
    body.replaceChildren();
    if (!Array.isArray(items) || items.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "No audit events recorded.";
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (const evt of items) {
      const tr = document.createElement("tr");
      const actorStr = [
        evt.actor_user_id ? `user:${evt.actor_user_id.slice(0, 8)}` : "",
        evt.device_id ? `dev:${evt.device_id.slice(0, 8)}` : "",
      ]
        .filter(Boolean)
        .join(" ") || "system";

      tr.append(
        cell(formatTs(evt.created_at)),
        cell(evt.event_type),
        badgeCell(evt.result || "success", evt.result === "success" ? "ok" : "err"),
        cell(actorStr),
        cell((evt.target_id || evt.license_id || "—").slice(0, 18)),
        cell(JSON.stringify(evt.detail || {})),
      );
      body.appendChild(tr);
    }
  }

  function cell(text) {
    const td = document.createElement("td");
    td.textContent = text == null ? "—" : String(text);
    return td;
  }

  function badgeCell(text, explicitKind = null) {
    const td = document.createElement("td");
    const span = document.createElement("span");
    const val = String(text || "—");
    const lower = val.toLowerCase();
    const kind =
      explicitKind ||
      (lower === "active" || lower === "ok" || lower === "success"
        ? "ok"
        : lower === "suspended" || lower === "expired"
          ? "warn"
          : lower === "revoked" || lower === "denied" || lower === "failed"
            ? "err"
            : "muted");
    span.className = `badge badge-${kind}`;
    span.textContent = val;
    td.appendChild(span);
    return td;
  }

  function actionBtn(label, cls, onClick) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `btn btn-sm ${cls}`;
    btn.textContent = label;
    btn.addEventListener("click", async () => {
      try {
        await onClick();
      } catch (err) {
        showBanner(err.message, "err");
      }
    });
    return btn;
  }

  function formatTs(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString();
  }

  async function handleLogin(evt) {
    evt.preventDefault();
    clearBanner();
    try {
      const data = await apiFetch(
        "/auth/login",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            username_or_email: el("login-identifier").value.trim(),
            password: el("login-password").value,
          }),
        },
        false,
      );
      state.accessToken = data.access_token;
      state.refreshToken = data.refresh_token || null;
      state.user = data.user;
      saveAuthSession();
      renderAuthUI();
      el("login-password").value = "";
      showBanner(`Signed in as ${data.user.username}.`, "ok");
      await refreshUserAnalytics();
      if (data.user.role === "admin") await refreshAdminConsole();
    } catch (err) {
      showBanner(`Sign-in failed: ${err.message}`, "err");
    }
  }

  async function handleRegister(evt) {
    evt.preventDefault();
    clearBanner();
    try {
      const data = await apiFetch(
        "/auth/register",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: el("reg-email").value.trim(),
            username: el("reg-username").value.trim(),
            password: el("reg-password").value,
          }),
        },
        false,
      );
      state.accessToken = data.access_token;
      state.refreshToken = data.refresh_token || null;
      state.user = data.user;
      saveAuthSession();
      renderAuthUI();
      el("reg-password").value = "";
      showBanner(`Registered and signed in as ${data.user.username}.`, "ok");
      await refreshUserAnalytics();
    } catch (err) {
      showBanner(`Registration failed: ${err.message}`, "err");
    }
  }

  function renderParsedQuestion(parsed) {
    state.parsedQuestion = parsed;
    el("parsed-preview").classList.remove("hidden");
    el("parsed-stem").textContent = parsed.stem || "(No stem detected)";
    const pill = el("parsed-confidence-pill");
    pill.textContent = `${parsed.question_type.toUpperCase()} • ${Math.round(Number(parsed.ocr_confidence || 0) * 100)}%`;
    pill.className = parsed.needs_human_review ? "badge badge-warn" : "badge badge-ok";

    const reviewBadge = el("parsed-review-badge");
    reviewBadge.classList.remove("hidden");
    reviewBadge.textContent = parsed.needs_human_review ? "Human Review Recommended" : "Validated";
    reviewBadge.className = parsed.needs_human_review ? "badge badge-warn" : "badge badge-ok";

    const list = el("parsed-options");
    list.replaceChildren();
    for (const opt of parsed.options || []) {
      const li = document.createElement("li");
      li.textContent = `${opt.label}) ${opt.text}`;
      list.appendChild(li);
    }
    el("parse-status").textContent = "Parsed";
    el("parse-status").className = "badge badge-ok";
    el("btn-explain").disabled = false;
  }

  async function handleOCR(evt) {
    evt.preventDefault();
    clearBanner();
    if (!state.accessToken) {
      showBanner("Please sign in first.", "warn");
      return;
    }
    const f = el("ocr-file");
    if (!f.files || f.files.length === 0) {
      showBanner("Select a screenshot file first.", "warn");
      return;
    }
    const form = new FormData();
    form.append("file", f.files[0]);
    form.append("adapter_name", el("adapter-select").value);
    form.append("engine", el("ocr-engine-select").value);
    form.append("lang", "en");

    try {
      const data = await apiFetch("/ocr", { method: "POST", body: form });
      el("question-text").value = data.ocr_result.full_text || "";
      renderParsedQuestion(data.parsed_question);
      showBanner(`OCR completed via ${data.ocr_result.engine_name}.`, "ok");
      await refreshUserAnalytics();
    } catch (err) {
      showBanner(`OCR failed: ${err.message}`, "err");
    }
  }

  async function handleParse() {
    clearBanner();
    if (!state.accessToken) {
      showBanner("Please sign in first.", "warn");
      return;
    }
    const text = el("question-text").value.trim();
    if (!text) return showBanner("Enter question text first.", "warn");
    try {
      const adapter = el("adapter-select").value;
      const parsed = await apiFetch("/questions/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          ocr_confidence: 1.0,
          adapter_name: adapter === "auto" ? "generic_practice" : adapter,
        }),
      });
      renderParsedQuestion(parsed);
    } catch (err) {
      showBanner(`Parse failed: ${err.message}`, "err");
    }
  }

  async function handleExplain() {
    clearBanner();
    if (!state.accessToken || !state.parsedQuestion) return;
    const btn = el("btn-explain");
    btn.disabled = true;
    try {
      const resp = await apiFetch("/practice/explain", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: state.parsedQuestion,
          provider: el("ai-provider-select").value || null,
          model: el("ai-model-input").value.trim() || null,
          session_title: "Web Workspace Practice",
          force: el("ai-force-check").checked,
        }),
      });
      const exp = resp.explanation;
      state.lastExplanation = exp;
      state.lastExplanationId = resp.explanation_id;
      el("explanation-panel").classList.remove("hidden");
      el("explain-provider-meta").textContent = `${exp.provider_name} • ${exp.model_name}`;
      el("explain-answer-pill").textContent = exp.abstained
        ? "Abstained"
        : `Answer: ${exp.final_answer || "N/A"} (${Math.round(Number(exp.confidence || 0) * 100)}%)`;
      el("explain-abstention").classList.toggle("hidden", !exp.abstained);
      el("explain-abstention").textContent = exp.abstention_reason || "";
      const cRow = el("explain-concepts");
      cRow.replaceChildren();
      for (const c of exp.relevant_concepts || []) {
        const s = document.createElement("span");
        s.className = "chip";
        s.textContent = c;
        cRow.appendChild(s);
      }
      el("explain-text").textContent = exp.explanation || "—";
      const sList = el("explain-steps");
      sList.replaceChildren();
      for (const step of exp.solution_steps || []) {
        const li = document.createElement("li");
        li.textContent = step;
        sList.appendChild(li);
      }
      el("explain-usage-line").textContent = exp.usage
        ? `Tokens: ${exp.usage.total_tokens} | Cost: $${Number(exp.usage.estimated_cost_usd || 0).toFixed(6)}`
        : "";
      el("btn-verify").disabled = false;
      await refreshUserAnalytics();
    } catch (err) {
      showBanner(`Explanation failed: ${err.message}`, "err");
    } finally {
      btn.disabled = false;
    }
  }

  async function handleVerify() {
    if (!state.accessToken || !state.parsedQuestion || !state.lastExplanation) return;
    try {
      const resp = await apiFetch("/practice/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: state.parsedQuestion,
          proposed_answer: state.lastExplanation.final_answer,
          explanation_text: state.lastExplanation.explanation,
          solution_steps: state.lastExplanation.solution_steps || [],
          explanation_id: state.lastExplanationId,
          provider: el("ai-provider-select").value || null,
          model: el("ai-model-input").value.trim() || null,
        }),
      });
      const v = resp.verification;
      el("verification-panel").classList.remove("hidden");
      el("verify-status-pill").textContent = v.is_verified ? "Verified" : "Issues Found";
      el("verify-status-pill").className = v.is_verified ? "badge badge-ok" : "badge badge-warn";
      el("verify-notes").textContent = [...(v.verification_notes || []), ...(v.detected_errors || [])].join(" • ") || "Done.";
      el("verify-answer-line").textContent = v.suggested_correction ? `Suggested: ${v.suggested_correction}` : "";
      await refreshUserAnalytics();
    } catch (err) {
      showBanner(`Verification failed: ${err.message}`, "err");
    }
  }

  async function handleRedeemLicense(evt) {
    evt.preventDefault();
    clearBanner();
    try {
      const sess = await apiFetch(
        "/activation/redeem",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            activation_key: el("redeem-key-input").value.trim(),
            device_id: getBrowserDeviceId(),
            device_label: el("redeem-label-input").value.trim() || "Browser Workstation",
          }),
        },
        false,
      );
      saveActivationSession(sess);
      el("redeem-key-input").value = "";
      showBanner(`Workstation activated (${sess.key_prefix}).`, "ok");
    } catch (err) {
      showBanner(`Activation failed: ${err.message}`, "err");
    }
  }

  async function handleValidateBrowserActivation() {
    if (!state.activationSession) return showBanner("No active browser activation to validate.", "warn");
    try {
      const sess = await apiFetch(
        "/activation/validate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            activation_token: state.activationSession.activation_token,
            device_id: getBrowserDeviceId(),
          }),
        },
        false,
      );
      saveActivationSession({ ...state.activationSession, ...sess });
      showBanner("Workstation license validated.", "ok");
    } catch (err) {
      saveActivationSession(null);
      showBanner(`Validation failed: ${err.message}`, "err");
    }
  }

  async function handleDeactivateBrowserActivation() {
    if (!state.activationSession) return;
    try {
      await apiFetch(
        "/activation/deactivate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            activation_token: state.activationSession.activation_token,
            device_id: getBrowserDeviceId(),
          }),
        },
        false,
      );
    } finally {
      saveActivationSession(null);
      showBanner("Browser device deactivated.", "info");
    }
  }

  async function handleAdminIssue(evt) {
    evt.preventDefault();
    clearBanner();
    try {
      const res = await apiFetch("/admin/licenses", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          label: el("admin-lic-label").value.trim(),
          expires_in_days: Number(el("admin-lic-days").value || 90),
          max_devices: Number(el("admin-lic-devices").value || 2),
          status: el("admin-lic-status").value,
          assigned_username: el("admin-lic-user").value.trim() || null,
          notes: el("admin-lic-notes").value.trim() || null,
        }),
      });
      const b = el("admin-issued-banner");
      b.textContent = `Issued Key (shown once, copy now): ${res.activation_key} (Prefix: ${res.license.key_prefix})`;
      b.classList.remove("hidden");
      await refreshAdminConsole();
    } catch (err) {
      showBanner(`Issue license failed: ${err.message}`, "err");
    }
  }

  function init() {
    loadStoredSessions();
    renderAuthUI();
    renderActivationStatus();

    for (const btn of document.querySelectorAll(".nav-tab")) {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    }
    el("login-form").addEventListener("submit", handleLogin);
    el("register-form").addEventListener("submit", handleRegister);
    el("btn-nav-logout").addEventListener("click", () => {
      clearAuthState();
      showBanner("Signed out.", "info");
    });
    el("btn-refresh-dashboard").addEventListener("click", () => {
      refreshStatus();
      refreshUserAnalytics();
    });
    el("btn-refresh-analytics").addEventListener("click", refreshUserAnalytics);
    el("btn-refresh-my-lic").addEventListener("click", refreshUserAnalytics);
    el("btn-clear-sessions").addEventListener("click", async () => {
      if (!state.accessToken) return;
      if (!window.confirm("Clear all your practice sessions and usage records?")) return;
      await apiFetch("/sessions", { method: "DELETE" });
      await refreshUserAnalytics();
    });
    el("btn-load-sample").addEventListener("click", () => {
      el("question-text").value =
        "Q1. A train running at 72 km/h crosses a pole in 15 seconds. What is the length of the train?\n" +
        "A) 250 m\nB) 300 m\nC) 350 m\nD) 400 m";
      switchTab("workspace");
    });
    el("ocr-form").addEventListener("submit", handleOCR);
    el("btn-parse-text").addEventListener("click", handleParse);
    el("btn-explain").addEventListener("click", handleExplain);
    el("btn-verify").addEventListener("click", handleVerify);
    el("redeem-license-form").addEventListener("submit", handleRedeemLicense);
    el("btn-validate-session").addEventListener("click", handleValidateBrowserActivation);
    el("btn-deactivate-browser").addEventListener("click", handleDeactivateBrowserActivation);
    el("admin-issue-form").addEventListener("submit", handleAdminIssue);
    el("btn-admin-refresh-all").addEventListener("click", refreshAdminConsole);
    el("btn-adm-lic-search").addEventListener("click", refreshAdminConsole);
    el("btn-adm-user-search").addEventListener("click", refreshAdminConsole);
    el("adm-audit-filter").addEventListener("change", refreshAdminConsole);

    refreshStatus();
    if (state.accessToken) {
      refreshUserAnalytics();
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
