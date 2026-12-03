
(() => {
  "use strict";

  const config = document.getElementById("nm-config");
  const container = document.getElementById("nm-cy");

  if (!config || !container || typeof cytoscape === "undefined") {
    console.error("Network Map: konfigurasi atau Cytoscape.js tidak tersedia.");
    return;
  }

  const csrf = config.dataset.csrf;
  const editable = config.dataset.editable === "true";

  const $ = (id) => document.getElementById(id);

  const state = {
    cy: null,
    nodes: [],
    links: [],
    devicesById: new Map(),
    savingPosition: false
  };

  function setMessage(message) {
    const el = $("nm-message");
    if (el) el.textContent = message;
  }

  function setFormMessage(message) {
    const el = $("nm-form-message");
    if (el) el.textContent = message;
  }

  async function api(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();

    const headers = {
      Accept: "application/json",
      ...(options.headers || {})
    };

    if (options.body) {
      headers["Content-Type"] = "application/json";
    }

    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      headers["X-CSRF-Token"] = csrf;
    }

    const response = await fetch(url, {
      ...options,
      method,
      headers,
      credentials: "same-origin"
    });

    if (response.status === 401) {
      window.location.href = "/login";
      throw new Error("Sesi login telah berakhir.");
    }

    let data = {};
    try {
      data = await response.json();
    } catch (_) {
      // Respons mungkin tidak memiliki JSON.
    }

    if (!response.ok) {
      throw new Error(data.error || data.message || `HTTP ${response.status}`);
    }

    return data;
  }

  function normalizeStatus(status) {
    const value = String(status || "").toLowerCase();

    if (["up", "online"].includes(value)) return "up";
    if (["down", "offline"].includes(value)) return "down";
    return "unknown";
  }

  function normalizeLinkType(type) {
    const value = String(type || "").toLowerCase().trim();

    if (["wireless", "wifi", "wi-fi", "wlan"].includes(value)) return "wireless";
    if (["fiber", "fibre", "fiber optic", "fiber_optic", "optic"].includes(value)) return "fiber";
    if (["ethernet", "copper", "lan", "utp", "cable", "wired"].includes(value)) return "copper";
    return "unknown";
  }

  function formatValue(value) {
    return value === null || value === undefined || value === ""
      ? "-"
      : String(value);
  }

  function addDetailItem(parent, label, value) {
    const item = document.createElement("div");
    item.className = "nm-detail-item";

    const small = document.createElement("small");
    small.textContent = label;

    const strong = document.createElement("strong");
    strong.textContent = formatValue(value);

    item.append(small, strong);
    parent.appendChild(item);
  }

  function clearDetail() {
    const panel = $("nm-detail");
    if (!panel) return;

    panel.replaceChildren();

    const hint = document.createElement("p");
    hint.textContent = "Klik perangkat atau koneksi pada peta untuk melihat detailnya.";
    panel.appendChild(hint);
  }

  function showDeviceDetail(device) {
    const panel = $("nm-detail");
    if (!panel) return;

    panel.replaceChildren();

    const title = document.createElement("h3");
    title.textContent = device.name || device.hostname || `Perangkat ${device.id}`;

    const grid = document.createElement("div");
    grid.className = "nm-detail-grid";

    addDetailItem(grid, "Hostname", device.hostname);
    if (Array.isArray(device.interfaces) && device.interfaces.length) {
      device.interfaces.forEach((i) => {
        const prefix = i.label || "Alamat";
        addDetailItem(grid, `${prefix} · IP`, i.ip_address);
        addDetailItem(grid, `${prefix} · MAC`, i.mac_address);
      });
    } else {
      addDetailItem(grid, "IP Address", device.ip_address);
      addDetailItem(grid, "MAC Address", device.mac_address);
    }
    addDetailItem(grid, "Jenis Perangkat", device.device_type);
    addDetailItem(grid, "Lokasi", device.location);
    addDetailItem(grid, "Status", String(device.status || "unknown").toUpperCase());
    addDetailItem(grid, "Aktif", device.is_active ? "Ya" : "Tidak");
    addDetailItem(grid, "Pemeriksaan Terakhir", device.last_check_at);

    panel.append(title, grid);

    if (editable) {
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "btn2";
      edit.textContent = "Edit Perangkat";
      edit.style.marginTop = "12px";
      edit.addEventListener("click", () => openDeviceModal(device.id));
      panel.appendChild(edit);
    }
  }

  function showLinkDetail(link) {
    const panel = $("nm-detail");
    if (!panel) return;

    panel.replaceChildren();

    const title = document.createElement("h3");
    title.textContent = "Informasi Koneksi";

    const source = state.devicesById.get(String(link.source_device_id));
    const target = state.devicesById.get(String(link.target_device_id));

    const grid = document.createElement("div");
    grid.className = "nm-detail-grid";

    addDetailItem(grid, "Perangkat Sumber", source?.name || source?.ip_address);
    addDetailItem(grid, "Perangkat Tujuan", target?.name || target?.ip_address);
    addDetailItem(grid, "Jenis Koneksi", link.link_type === "auto"
      ? "Otomatis (" + (link.link_types || []).join(" + ") + ")"
      : link.link_type);
    addDetailItem(grid, "Asal Koneksi", link.link_origin);
    addDetailItem(grid, "Metode Penemuan", link.discovery_method);
    addDetailItem(grid, "Interface Sumber", link.source_interface);
    addDetailItem(grid, "Interface Tujuan", link.target_interface);
    addDetailItem(grid, "Status Verifikasi", link.verification_status);
    addDetailItem(grid, "Catatan", link.notes);

    panel.append(title, grid);

    if (editable && link.link_origin === "manual") {
      const actions = document.createElement("div");
      actions.style.cssText = "display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;";

      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "btn2";
      edit.textContent = "Edit Koneksi";
      edit.addEventListener("click", () => openLinkForm(link));

      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn2";
      del.textContent = "Hapus Koneksi";
      del.style.color = "#B3261E";
      del.style.borderColor = "#B3261E";
      del.addEventListener("click", () => deleteLinkById(link.id, del));

      actions.append(edit, del);
      panel.appendChild(actions);
    } else if (link.link_origin !== "manual") {
      const note = document.createElement("p");
      note.textContent = "Koneksi hasil deteksi otomatis tidak dapat diedit atau dihapus manual.";
      note.style.marginTop = "12px";
      panel.appendChild(note);
    }
  }

  async function deleteLinkById(linkId, button) {
    if (!editable || !linkId) return;

    if (!window.confirm("Yakin ingin menghapus koneksi ini?\n\nPerangkat tidak ikut terhapus.")) {
      return;
    }

    if (button) button.disabled = true;

    try {
      await api(`/api/topology/links/${encodeURIComponent(linkId)}`, {
        method: "DELETE"
      });

      clearDetail();
      await loadTopology();
      setMessage("Koneksi berhasil dihapus.");
    } catch (error) {
      setMessage(`Gagal menghapus koneksi: ${error.message}`);
    } finally {
      if (button) button.disabled = false;
    }
  }

  // ---------- Device edit modal ----------

  function setDeviceMessage(message) {
    const el = $("nm-device-message");
    if (el) el.textContent = message;
  }

  function closeDeviceModal() {
    const modal = $("nm-device-modal");
    if (modal) modal.hidden = true;
  }

  async function openDeviceModal(deviceId) {
    if (!editable) return;

    const modal = $("nm-device-modal");
    if (!modal) return;

    setDeviceMessage("Memuat data perangkat...");

    try {
      const result = await api(
        `/api/devices/${encodeURIComponent(deviceId)}`
      );

      const device = result.device;

      $("nm-device-id").value = device.id;
      $("nm-device-name").value = device.name || "";
      $("nm-device-hostname").value = device.hostname || "";
      $("nm-device-type").value = device.device_type || "Other";
      $("nm-device-location").value = device.location || "";
      $("nm-device-description").value = device.description || "";
      $("nm-device-active").checked = Boolean(Number(device.is_active));

      const list = $("nm-device-ifaces");
      if (list) {
        list.textContent = (result.interfaces || []).map(i =>
          `${i.label_text ? i.label_text + ": " : ""}${i.ip_address}${i.mac_address ? " (" + i.mac_address + ")" : ""}`
        ).join("  |  ") || "–";
      }
      const editLink = $("nm-device-edit-link");
      if (editLink) editLink.href = `/devices/${encodeURIComponent(device.id)}/edit`;

      const interval = $("nm-device-interval");
      if (interval) {
        interval.value = device.interval_seconds ?? "";
      }

      $("nm-device-title").textContent =
        `Edit Perangkat: ${device.name || device.ip_address}`;

      const deleteButton = $("nm-device-delete");
      if (deleteButton) deleteButton.hidden = config.dataset.admin !== "true";

      modal.hidden = false;
      setDeviceMessage("");
    } catch (error) {
      setDeviceMessage(`Gagal memuat perangkat: ${error.message}`);
    }
  }

  async function saveDevice(event) {
    event.preventDefault();

    if (!editable) return;

    const deviceId = $("nm-device-id").value;
    if (!deviceId) return;

    const payload = {
      name: $("nm-device-name").value.trim(),
      hostname: $("nm-device-hostname").value.trim(),
      device_type: $("nm-device-type").value,
      location: $("nm-device-location").value.trim(),
      description: $("nm-device-description").value.trim(),
      is_active: $("nm-device-active").checked ? "1" : "0"
    };

    const interval = $("nm-device-interval");
    if (interval) {
      payload.interval_seconds = interval.value.trim();
    }

    const button = $("nm-device-save");
    button.disabled = true;
    setDeviceMessage("Menyimpan perubahan...");

    try {
      const result = await api(
        `/api/devices/${encodeURIComponent(deviceId)}`,
        {
          method: "PUT",
          body: JSON.stringify(payload)
        }
      );

      closeDeviceModal();
      setMessage(result.message || "Perangkat berhasil diperbarui.");

      try {
        await loadTopology();
      } catch (error) {
        setMessage(
          `Perangkat tersimpan, tetapi peta gagal diperbarui: ${error.message}`
        );
      }
    } catch (error) {
      setDeviceMessage(`Gagal menyimpan: ${error.message}`);
    } finally {
      button.disabled = false;
    }
  }

  async function deleteDevice() {
    if (config.dataset.admin !== "true") return;

    const deviceId = $("nm-device-id").value;
    if (!deviceId) return;

    const deviceName = $("nm-device-name").value.trim();

    const confirmed = window.confirm(
      `Yakin ingin menghapus perangkat "${deviceName}"?\n\n` +
      "Seluruh koneksi dan posisi perangkat pada Network Map juga akan dihapus. " +
      "Riwayat pemeriksaan dan insiden terkait perlu diperiksa sesuai aturan database."
    );

    if (!confirmed) return;

    const button = $("nm-device-delete");
    if (!button) return;

    button.disabled = true;
    setDeviceMessage("Menghapus perangkat...");

    try {
      const result = await api(
        `/api/devices/${encodeURIComponent(deviceId)}`,
        { method: "DELETE" }
      );

      closeDeviceModal();
      await loadTopology();
      setMessage(result.message || "Perangkat berhasil dihapus.");
    } catch (error) {
      setDeviceMessage(`Gagal menghapus: ${error.message}`);
    } finally {
      button.disabled = false;
    }
  }

  function updateStatistics(nodes, links) {
    const up = nodes.filter(n => normalizeStatus(n.status) === "up").length;
    const down = nodes.filter(n => normalizeStatus(n.status) === "down").length;

    $("nm-total").textContent = nodes.length;
    $("nm-up").textContent = up;
    $("nm-down").textContent = down;
    $("nm-links").textContent = links.length;
  }

  function populateDeviceOptions(nodes) {
    const source = $("nm-source");
    const target = $("nm-target");

    if (!source || !target) return;

    source.replaceChildren();
    target.replaceChildren();

    for (const device of nodes) {
      const ips = (device.interfaces || []).map(i => i.ip_address).join(" · ")
        || device.ip_address || device.id;
      const label = `${device.name || device.hostname || "Perangkat"} (${ips})`;

      for (const select of [source, target]) {
        const option = document.createElement("option");
        option.value = device.id;
        option.textContent = label;
        select.appendChild(option);
      }
    }
  }

  function makeElements(nodes, links) {
    const elements = [];

    const columns = Math.max(1, Math.ceil(Math.sqrt(nodes.length)));
    const spacingX = 220;
    const spacingY = 170;

    const icons = {
      router: "/static/network_icons/router.png",
      switch: "/static/network_icons/switch.png",
      "access point": "/static/network_icons/access-point.png",
      access_point: "/static/network_icons/access-point.png",
      server: "/static/network_icons/server.png",
      firewall: "/static/network_icons/firewall.png",
      "client pc": "/static/network_icons/pc.png",
      client: "/static/network_icons/pc.png",
      pc: "/static/network_icons/pc.png",
      other: "/static/network_icons/other.png"
    };

    const statusById = new Map(
      nodes.map(device => [String(device.id), normalizeStatus(device.status)])
    );

    // ===== PERANGKAT (group: "nodes") =====
    nodes.forEach((device, index) => {
      const hasPosition =
        device.position_x !== null && device.position_x !== undefined &&
        device.position_y !== null && device.position_y !== undefined;

      const x = hasPosition ? Number(device.position_x) : (index % columns) * spacingX;
      const y = hasPosition ? Number(device.position_y) : Math.floor(index / columns) * spacingY;

      const status = normalizeStatus(device.status);
      const type = String(device.device_type || "other").toLowerCase();
      const icon = icons[type] || icons.other;
      const deviceName = device.name || device.hostname || `Perangkat ${device.id}`;

      elements.push({
        group: "nodes",
        data: {
          id: String(device.id),
          deviceId: device.id,
          interfaces: device.interfaces || [],
          icon,
          name: deviceName,
          label: `${deviceName}\n${device.display_ip || device.ip_address || ""}`,
          hostname: device.hostname,
          ip_address: device.ip_address,
          mac_address: device.mac_address,
          device_type: device.device_type,
          location: device.location,
          status,
          is_active: device.is_active,
          last_check_at: device.last_check_at
        },
        position: { x, y },
        classes: `${status} device-${type.replace(/[^a-z0-9]+/g, "-")}`
      });
    });

    // ===== KONEKSI (group: "edges") =====
    links.forEach(link => {
      const sourceStatus = statusById.get(String(link.source_device_id)) || "unknown";
      const targetStatus = statusById.get(String(link.target_device_id)) || "unknown";

      let connectionStatus = "unknown";
      if (sourceStatus === "down" || targetStatus === "down") {
        connectionStatus = "down";
      } else if (sourceStatus === "up" && targetStatus === "up") {
        connectionStatus = "up";
      }

      const types = Array.isArray(link.link_types) && link.link_types.length
        ? link.link_types : [link.link_type];

      types.forEach(t => {
        elements.push({
          group: "edges",
          data: {
            id: `link-${link.id}-${t}`,
            linkId: link.id,
            source: String(link.source_device_id),
            target: String(link.target_device_id),
            link_type: t,
            link_origin: link.link_origin,
            discovery_method: link.discovery_method,
            source_device_id: link.source_device_id,
            target_device_id: link.target_device_id,
            source_interface: link.source_interface,
            target_interface: link.target_interface,
            verification_status: link.verification_status,
            notes: link.notes
          },
          classes: `${normalizeLinkType(t)} ${(link.link_status || {})[t] || connectionStatus}`
        });
      });
    });

    return elements;
  }

  function initializeGraph() {
    if (state.cy) return;

    state.cy = cytoscape({
      container,
      elements: [],
      minZoom: 0.2,
      maxZoom: 3,
      wheelSensitivity: 0.2,
      style: [
        {
          selector: "node",
          style: {
            "label": "data(label)",
            "text-wrap": "wrap",
            "text-max-width": 160,
            "text-valign": "bottom",
            "text-halign": "center",
            "text-margin-y": 5,
            "font-size": 11,
            "font-weight": 600,
            "color": "#263445",
            "background-color": "#FFFFFF",
            "background-opacity": 0,
            "background-image": "data(icon)",
            "background-fit": "none",
            "background-width": 60,
            "background-height": 60,
            "background-position-x": "50%",
            "background-position-y": "50%",
            "border-width": 0,
            "width": 120,
            "height": 70,
            "shape": "rectangle",
            "padding": 0
          }
        },
        {
          selector: "node.down",
          style: {
            "background-image-opacity": 0.35,
            "color": "#DC2626"
          }
        },
        {
          selector: "node:selected",
          style: {
            "shape": "round-rectangle",
            "background-color": "#2563EB",
            "background-opacity": 0.12,
            "border-width": 2,
            "border-color": "#2563EB",
            "border-opacity": 1
          }
        },
        {
          selector: "edge",
          style: {
            "width": 3,
            "line-color": "#94A3B8",
            "line-style": "solid",
            "curve-style": "bezier",
            "label": "data(link_type)",
            "font-size": 10,
            "color": "#475569",
            "text-background-color": "#FFFFFF",
            "text-background-opacity": 1,
            "text-background-padding": 3,
            "overlay-padding": 6
          }
        },
        { selector: "edge.up", style: { "line-color": "#16A34A" } },
        { selector: "edge.down", style: { "line-color": "#DC2626", "width": 4 } },
        { selector: "edge.unknown", style: { "line-color": "#94A3B8" } },

        { selector: "edge.copper", style: { "line-style": "solid" } },
        { selector: "edge.wireless", style: { "line-style": "dashed", "line-dash-pattern": [8, 5] } },
        { selector: "edge.fiber", style: { "line-style": "dotted" } },

        { selector: "edge:selected", style: { "width": 5, "line-color": "#2563EB" } }
      ],
      layout: { name: "preset" }
    });

    // Deteksi double-click pada node dan edge
    let lastTapKey = null;
    let lastTapTime = 0;

    function isDoubleTap(key) {
      const now = Date.now();

      const isDouble =
        lastTapKey === key &&
        now - lastTapTime <= 350;

      lastTapKey = isDouble ? null : key;
      lastTapTime = now;

      return isDouble;
    }

    // Klik perangkat
    state.cy.on("tap", "node", event => {
      const id = event.target.id();
      const device = state.devicesById.get(id);

      if (!device) return;

      // Perilaku klik tunggal tetap menampilkan detail
      showDeviceDetail(device);

      // Double-click membuka modal edit
      if (isDoubleTap(`node:${id}`) && editable) {
        openDeviceModal(device.id);
      }
    });

    // Klik koneksi
    state.cy.on("tap", "edge", event => {
      const linkId = event.target.data("linkId");

      const link = state.links.find(
        item => String(item.id) === String(linkId)
      );

      if (!link) return;

      // Perilaku klik tunggal tetap menampilkan detail
      showLinkDetail(link);

      // Double-click hanya mengedit koneksi manual
      if (
        isDoubleTap(`edge:${linkId}`) &&
        editable &&
        link.link_origin === "manual"
      ) {
        openLinkForm(link);
      }
    });

    // Klik area kosong: batalkan pilihan dan kosongkan panel
    state.cy.on("tap", event => {
      if (event.target === state.cy) clearDetail();
    });

    state.cy.on("select unselect", updateToolbar);

    if (editable) {
      state.cy.on("dragfree", "node", async event => {
        const node = event.target;

        try {
          await api("/api/topology/nodes/position", {
            method: "POST",
            body: JSON.stringify({
              device_id: Number(node.data("deviceId")),
              x: node.position("x"),
              y: node.position("y")
            })
          });

          setMessage("Posisi perangkat berhasil disimpan.");
        } catch (error) {
          setMessage(`Gagal menyimpan posisi: ${error.message}`);
        }
      });
    } else {
      state.cy.autoungrabify(true);
    }
  }

  function renderGraph(nodes, links) {
    initializeGraph();

    // Simpan tampilan sekarang, hanya jika peta sudah pernah digambar
    const hadGraph = state.cy.nodes().length > 0;
    const zoom = state.cy.zoom();
    const pan = state.cy.pan();

    state.nodes = nodes;
    state.links = links;
    state.devicesById = new Map(nodes.map(n => [String(n.id), n]));

    state.cy.elements().remove();
    state.cy.add(makeElements(nodes, links));

    state.cy.layout({
      name: "preset",
      fit: !hadGraph,
      padding: 45
    }).run();

    if (hadGraph) state.cy.viewport({ zoom, pan });

    updateStatistics(nodes, links);
    populateDeviceOptions(nodes);
  }

  updateToolbar();

  async function loadTopology() {
    setMessage("Memuat topologi jaringan...");

    try {
      const data = await api("/api/topology");
      const nodes = Array.isArray(data.nodes) ? data.nodes : [];
      const links = Array.isArray(data.links) ? data.links : [];

      renderGraph(nodes, links);

      setMessage(
        nodes.length
          ? `Berhasil memuat ${nodes.length} perangkat dan ${links.length} koneksi.`
          : "Belum ada perangkat yang dapat ditampilkan."
      );
    } catch (error) {
      setMessage(`Gagal memuat topologi: ${error.message}`);
      console.error(error);
    }
  }

  function openLinkForm(link = null) {
    if (!editable) return;

    const panel = $("nm-link-panel");
    const form = $("nm-link-form");

    if (!panel || !form) return;

    form.reset();
    setFormMessage("");

    $("nm-link-id").value = link ? link.id : "";
    $("nm-form-title").textContent = link ? "Edit Koneksi" : "Tambah Koneksi";
    $("nm-save").textContent = link ? "Simpan Perubahan" : "Simpan Koneksi";
    $("nm-delete").hidden = !link;

    if (link) {
      $("nm-source").value = String(link.source_device_id);
      $("nm-target").value = String(link.target_device_id);
      $("nm-type").value = link.link_type || "unknown";
      $("nm-status").value = link.verification_status || "confirmed";
      $("nm-source-if").value = link.source_interface || "";
      $("nm-target-if").value = link.target_interface || "";
      $("nm-notes").value = link.notes || "";
    } else if ($("nm-target").options.length > 1) {
      $("nm-target").selectedIndex = 1;
    }

    panel.hidden = false;
  }

  async function saveLink(event) {
    event.preventDefault();

    const source = Number($("nm-source").value);
    const target = Number($("nm-target").value);

    if (!source || !target) {
      setFormMessage("Pilih perangkat sumber dan tujuan.");
      return;
    }

    if (source === target) {
      setFormMessage("Perangkat sumber dan tujuan tidak boleh sama.");
      return;
    }

    const linkId = $("nm-link-id").value;

    const payload = {
      source_device_id: source,
      target_device_id: target,
      link_type: $("nm-type").value,
      source_interface: $("nm-source-if").value.trim(),
      target_interface: $("nm-target-if").value.trim(),
      notes: $("nm-notes").value.trim()
    };

    if (linkId) {
      payload.verification_status = $("nm-status").value;
    }

    const button = $("nm-save");
    button.disabled = true;
    setFormMessage("Menyimpan koneksi...");

    try {
      await api(
        linkId
          ? `/api/topology/links/${encodeURIComponent(linkId)}`
          : "/api/topology/links",
        {
          method: linkId ? "PUT" : "POST",
          body: JSON.stringify(payload)
        }
      );

      $("nm-link-panel").hidden = true;
      await loadTopology();
      setMessage("Koneksi berhasil disimpan.");
    } catch (error) {
      setFormMessage(`Gagal menyimpan: ${error.message}`);
    } finally {
      button.disabled = false;
    }
  }

  async function deleteLink() {
    const linkId = $("nm-link-id").value;
    if (!linkId) return;

    if (!window.confirm("Yakin ingin menghapus koneksi manual ini?")) {
      return;
    }

    const button = $("nm-delete");
    button.disabled = true;
    setFormMessage("Menghapus koneksi...");

    try {
      await api(`/api/topology/links/${encodeURIComponent(linkId)}`, {
        method: "DELETE"
      });

      $("nm-link-panel").hidden = true;
      await loadTopology();
      setMessage("Koneksi berhasil dihapus.");
    } catch (error) {
      setFormMessage(`Gagal menghapus: ${error.message}`);
    } finally {
      button.disabled = false;
    }
  }

  // ---------- Auto-refresh status ----------

  const REFRESH_INTERVAL_MS = 30000; // 30 detik
  let refreshing = false;

  function connectionStatusOf(sourceStatus, targetStatus) {
    if (sourceStatus === "down" || targetStatus === "down") return "down";
    if (sourceStatus === "up" && targetStatus === "up") return "up";
    return "unknown";
  }

  async function refreshStatus() {
    // Lewati jika tab tidak terlihat, sedang refresh, atau node sedang di-drag
    if (refreshing || !state.cy || document.hidden) return;
    if (state.cy.nodes().some(node => node.grabbed())) return;

    refreshing = true;

    try {
      const data = await api("/api/topology");
      const nodes = Array.isArray(data.nodes) ? data.nodes : [];
      const links = Array.isArray(data.links) ? data.links : [];

      const linkSig = l => `${l.id}:${(l.link_types || [l.link_type]).join(",")}`;
      const oldNodeIds = new Set(state.nodes.map(n => String(n.id)));
      const oldLinkSigs = new Set(state.links.map(linkSig));

      const sameStructure =
        nodes.length === oldNodeIds.size &&
        links.length === oldLinkSigs.size &&
        nodes.every(n => oldNodeIds.has(String(n.id))) &&
        links.every(l => oldLinkSigs.has(linkSig(l)));

      // Ada perangkat/koneksi ditambah atau dihapus: gambar ulang,
      // tetapi pertahankan zoom dan posisi tampilan.
      if (!sameStructure) {
        const zoom = state.cy.zoom();
        const pan = state.cy.pan();
        renderGraph(nodes, links);
        state.cy.viewport({ zoom, pan });
        return;
      }

      // Struktur sama: perbarui status saja
      state.nodes = nodes;
      state.links = links;
      state.devicesById = new Map(nodes.map(n => [String(n.id), n]));

      const statusById = new Map(
        nodes.map(n => [String(n.id), normalizeStatus(n.status)])
      );

      state.cy.batch(() => {
        nodes.forEach(device => {
          const node = state.cy.getElementById(String(device.id));
          if (node.empty()) return;

          const status = normalizeStatus(device.status);

          node.data({
            status,
            is_active: device.is_active,
            last_check_at: device.last_check_at
          });
          node.removeClass("up down unknown").addClass(status);
        });

        links.forEach(link => {
          const connectionStatus = connectionStatusOf(
            statusById.get(String(link.source_device_id)) || "unknown",
            statusById.get(String(link.target_device_id)) || "unknown"
          );

          (link.link_types || [link.link_type]).forEach(t => {
            const edge = state.cy.getElementById(`link-${link.id}-${t}`);
            if (edge.empty()) return;
            edge.removeClass("up down unknown").addClass((link.link_status || {})[t] || connectionStatus);
          });
        });
      });

      updateStatistics(nodes, links);
    } catch (error) {
      console.error("Auto-refresh gagal:", error);
      setMessage(`Gagal memperbarui status otomatis: ${error.message}`);
    } finally {
      refreshing = false;
    }
  }

  // ---------- Toolbar samping (gaya Photoshop) ----------

  const TOOLBAR_KEY = "nm-toolbar-collapsed";

  const TOOL_ICONS = {
    collapse: '<svg viewBox="0 0 24 24"><path d="M6 11l6-6 6 6M6 19l6-6 6 6"/></svg>',
    addDevice: '<svg viewBox="0 0 24 24"><rect x="2" y="6" width="13" height="9" rx="1.5"/><path d="M6 19h5M8.5 15v4M19 3v6M16 6h6"/></svg>',
    remove: '<svg viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 002 2h6a2 2 0 002-2l1-12M9 7V4h6v3"/></svg>',
    fit: '<svg viewBox="0 0 24 24"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>',
    link: '<svg viewBox="0 0 24 24"><path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/></svg>',
    refresh: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 10-2.3 5.7M20 4v7h-7"/></svg>'
  };

  function selectedTarget() {
    if (!state.cy) return null;

    const selected = state.cy.elements(":selected");
    if (selected.length !== 1) return null;

    const item = selected[0];
    if (item.isNode()) {
      return { type: "device", id: item.data("deviceId"), name: item.data("name") };
    }
    return { type: "link", id: item.data("linkId"), origin: item.data("link_origin") };
  }

  function updateToolbar() {
    const button = $("nm-tool-delete");
    if (!button) return;

    const target = selectedTarget();
    let enabled = false;
    let hint = "Hapus: pilih perangkat atau koneksi dulu";

    if (target && target.type === "device") {
      enabled = config.dataset.admin === "true";
      hint = enabled
        ? `Hapus perangkat "${target.name}"`
        : "Hapus perangkat hanya untuk Administrator";
    } else if (target && target.type === "link") {
      enabled = target.origin === "manual";
      hint = enabled
        ? "Hapus koneksi terpilih"
        : "Koneksi otomatis tidak dapat dihapus";
    }

    button.disabled = !enabled;
    button.title = hint;
    button.setAttribute("aria-label", hint);
  }

  async function deleteDeviceById(deviceId, name) {
    if (config.dataset.admin !== "true" || !deviceId) return;

    const confirmed = window.confirm(
      `Yakin ingin menghapus perangkat "${name}"?\n\n` +
      "Koneksi dan posisinya di peta ikut terhapus. Tindakan ini tidak dapat dibatalkan.\n" +
      "Jika riwayatnya masih diperlukan, nonaktifkan saja lewat Edit Perangkat."
    );
    if (!confirmed) return;

    try {
      const result = await api(
        `/api/devices/${encodeURIComponent(deviceId)}`,
        { method: "DELETE" }
      );

      clearDetail();
      await loadTopology();
      setMessage(result.message || "Perangkat berhasil dihapus.");
    } catch (error) {
      setMessage(`Gagal menghapus perangkat: ${error.message}`);
    }
  }

  function deleteSelected() {
    const target = selectedTarget();
    if (!target) return;

    if (target.type === "device") {
      deleteDeviceById(target.id, target.name);
    } else if (target.origin === "manual") {
      deleteLinkById(target.id, null);
    }
  }

  function makeToolButton(id, title, icon, onClick, extraClass) {
    const button = document.createElement("button");
    button.type = "button";
    button.id = id;
    button.className = "nmx-tool" + (extraClass ? " " + extraClass : "");
    button.title = title;
    button.setAttribute("aria-label", title);
    button.innerHTML = icon;
    button.addEventListener("click", onClick);
    return button;
  }

  function makeSeparator() {
    const line = document.createElement("div");
    line.className = "nmx-sep";
    return line;
  }

  function setToolbarCollapsed(collapsed) {
    const toolbar = $("nmx-toolbar");
    const toggle = $("nm-tool-toggle");
    if (!toolbar || !toggle) return;

    toolbar.classList.toggle("is-collapsed", collapsed);

    const label = collapsed ? "Tampilkan toolbar" : "Sembunyikan toolbar";
    toggle.title = label;
    toggle.setAttribute("aria-label", label);
    toggle.setAttribute("aria-expanded", String(!collapsed));

    try {
      localStorage.setItem(TOOLBAR_KEY, collapsed ? "1" : "0");
    } catch (_) {
      // Penyimpanan browser bisa dinonaktifkan; abaikan.
    }
  }

  // Legenda status di bawah peta, memakai badge bawaan aplikasi
  function buildLegend(stage) {
    const legend = document.createElement("div");
    legend.className = "nmx-legend";
    legend.setAttribute("aria-label", "Legenda status");

    [["up", "UP"], ["dn", "DOWN"], ["un", "UNKNOWN"]].forEach(([cls, text]) => {
      const item = document.createElement("span");
      item.className = `b ${cls}`;
      item.textContent = text;
      legend.appendChild(item);
    });

    stage.insertAdjacentElement("afterend", legend);
  }

  function startAddLink() {
    if (state.nodes.length < 2) {
      setMessage("Minimal harus ada dua perangkat untuk membuat koneksi.");
      return;
    }
    openLinkForm();
  }

  function buildToolbar() {
    // Bungkus area peta supaya toolbar bisa diletakkan di atasnya
    const stage = document.createElement("div");
    stage.className = "nmx-stage";
    container.parentNode.insertBefore(stage, container);
    stage.appendChild(container);

    const toolbar = document.createElement("div");
    toolbar.id = "nmx-toolbar";
    toolbar.className = "nmx-toolbar";
    toolbar.setAttribute("role", "toolbar");
    toolbar.setAttribute("aria-label", "Alat Network Map");

    const toggle = makeToolButton(
      "nm-tool-toggle",
      "Sembunyikan toolbar",
      TOOL_ICONS.collapse,
      () => setToolbarCollapsed(!toolbar.classList.contains("is-collapsed")),
      "nmx-tool-toggle"
    );

    const tools = document.createElement("div");
    tools.className = "nmx-tools";

    if (editable) {
      tools.append(
        makeSeparator(),
        makeToolButton("nm-tool-add", "Tambah perangkat", TOOL_ICONS.addDevice,
          () => { window.location.href = "/devices/new"; }),
        makeToolButton("nm-tool-link", "Tambah koneksi", TOOL_ICONS.link, startAddLink),
        makeToolButton("nm-tool-delete", "Hapus: pilih perangkat atau koneksi dulu",
          TOOL_ICONS.remove, deleteSelected, "nmx-tool-danger")
      );
    }

    tools.append(
      makeSeparator(),
      makeToolButton("nm-tool-refresh", "Refresh", TOOL_ICONS.refresh, loadTopology),
      makeToolButton("nm-tool-fit", "Fit View", TOOL_ICONS.fit,
        () => { if (state.cy) state.cy.fit(undefined, 45); })
    );

    toolbar.append(toggle, tools);
    stage.appendChild(toolbar);

    // Tombol Fit View lama di header disembunyikan (sudah pindah ke toolbar)
    const oldFit = $("nm-fit");
    if (oldFit) oldFit.style.display = "none";

    buildLegend(stage);

    let collapsed = false;
    try {
      collapsed = localStorage.getItem(TOOLBAR_KEY) === "1";
    } catch (_) {
      // abaikan
    }
    setToolbarCollapsed(collapsed);
    updateToolbar();
  }

  buildToolbar();

  $("nm-fit")?.addEventListener("click", () => {
    if (state.cy) state.cy.fit(undefined, 45);
  });

  $("nm-cancel")?.addEventListener("click", () => {
    $("nm-link-panel").hidden = true;
  });

  $("nm-link-panel")?.querySelector("[data-close-link-modal]")
    ?.addEventListener("click", () => { $("nm-link-panel").hidden = true; });

  $("nm-link-form")?.addEventListener("submit", saveLink);
  $("nm-delete")?.addEventListener("click", deleteLink);

  // Device modal events
  $("nm-device-form")?.addEventListener("submit", saveDevice);

  $("nm-device-delete")?.addEventListener("click", deleteDevice);

  $("nm-device-close")?.addEventListener("click", closeDeviceModal);

  $("nm-device-modal")?.querySelector("[data-close-device-modal]")
    ?.addEventListener("click", closeDeviceModal);

  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      closeDeviceModal();
      const lp = $("nm-link-panel"); if (lp) lp.hidden = true;
    }
  });

  loadTopology();

  setInterval(refreshStatus, REFRESH_INTERVAL_MS);

  // Saat tab dibuka kembali, langsung segarkan tanpa menunggu timer
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refreshStatus();
  });
})();