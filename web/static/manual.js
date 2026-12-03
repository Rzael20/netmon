(() => {
  const root = document.getElementById('mc');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const CSRF = root.dataset.csrf;
  const MAX_WAIT_MS = 120000;
  const el = (t, x, c) => { const e = document.createElement(t); if (x != null) e.textContent = x; if (c) e.className = c; return e; };
  const BADGE = { up: ['UP', 'up'], down: ['DOWN', 'dn'], unknown: ['UNKNOWN', 'un'] };
  const badge = s => { const [t, c] = BADGE[s] || BADGE.unknown; return el('span', t, 'b ' + c); };
  let devices = [], shown = [], selected = new Set(), running = false, runId = 0;

  function msg(t, err) { const m = $('mc-msg'); m.textContent = t; m.style.color = err ? '#B3261E' : ''; }
  function buttons() {
    $('mc-all').disabled = running;
    $('mc-run').disabled = running || selected.size === 0;
    $('mc-run').textContent = 'Check Selected (' + selected.size + ')';
    $('mc-stop').hidden = !running;
  }
  function setRunning(v) { running = v; buttons(); }

  function renderList() {
    const q = $('mc-q').value.toLowerCase(), box = $('mc-list');
    box.replaceChildren();
    shown = devices.filter(d => !q || (d.name + ' ' + (d.ips || [d.ip_address]).join(' ') + ' ' + d.device_type).toLowerCase().includes(q));
    shown.forEach(d => {
      const l = el('label', null, 'mc-row'), cb = el('input');
      cb.type = 'checkbox';
      cb.checked = selected.has(d.id);
      cb.addEventListener('change', () => { cb.checked ? selected.add(d.id) : selected.delete(d.id); buttons(); });
      l.append(cb, el('span', d.name, 'mc-n'), el('span', (d.ips || [d.ip_address]).join(' · '), 'm'), el('span', d.device_type, 'm'), badge(d.status));
      box.appendChild(l);
    });
    if (!shown.length) box.appendChild(el('div', 'Tidak ada perangkat aktif yang cocok.', 'm'));
  }

  async function loadDevices() {
    const r = await fetch('/api/devices');
    if (r.status === 401) { location = '/login'; return; }
    devices = await r.json();
    selected = new Set([...selected].filter(id => devices.some(d => d.id === id)));
    renderList(); buttons();
  }

  $('mc-pick').addEventListener('click', async () => {
    const p = $('mc-panel'), open = p.hidden;
    p.hidden = !open;
    $('mc-pick').setAttribute('aria-expanded', String(open));
    if (open) { try { await loadDevices(); } catch (e) { msg('Gagal memuat daftar perangkat.', true); } }
  });
  $('mc-q').addEventListener('input', renderList);
  $('mc-selall').addEventListener('click', () => { shown.forEach(d => selected.add(d.id)); renderList(); buttons(); });
  $('mc-clear').addEventListener('click', () => { selected.clear(); renderList(); buttons(); });
  $('mc-all').addEventListener('click', () => start('all'));
  $('mc-run').addEventListener('click', () => start([...selected]));
  $('mc-stop').addEventListener('click', () => {
    runId++;                      // hentikan pemantauan; engine tetap menyelesaikan pemeriksaannya
    setRunning(false);
    msg('Berhenti menunggu. Pemeriksaan tetap berjalan di engine, hasilnya muncul di dashboard.');
  });

  async function start(ids) {
    if (running) return;
    const myRun = ++runId;
    setRunning(true);
    msg('Mengirim permintaan…');
    let data;
    try {
      const r = await fetch('/api/check-now', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF },
        body: JSON.stringify({ ids }),
      });
      data = await r.json();
      if (!r.ok) throw new Error(data.message || 'Permintaan gagal.');
    } catch (e) {
      if (myRun === runId) { setRunning(false); msg(e.message || 'Tidak dapat menghubungi server.', true); }
      return;
    }

    const skip = new Map(data.skipped.map(s => [s.id, s.reason]));
    const all = data.requested.concat([...skip.keys()]);
    if (!all.length) { setRunning(false); msg('Tidak ada perangkat yang diperiksa.'); return; }
    const total = data.requested.length;
    $('mc-res-wrap').hidden = false;
    const t0 = Date.now();

    const finish = (text, err) => {
      if (myRun !== runId) return;
      setRunning(false);
      msg(text, err);
      if (typeof load === 'function') load();
    };

    const tick = async () => {
      if (myRun !== runId) return;           // dihentikan atau diganti permintaan baru
      const secs = Math.round((Date.now() - t0) / 1000);
      try {
        const r = await fetch('/api/check-status?ids=' + all.join(',') + '&since=' + encodeURIComponent(data.since));
        if (r.status === 401) { location = '/login'; return; }
        const d = await r.json();
        if (!d.devices) throw new Error('respons tidak lengkap');
        let pending = 0, okc = 0, bad = 0;
        const body = $('mc-res');
        body.replaceChildren();
        d.devices.forEach(x => {
          const skipped = skip.has(x.id);
          if (!skipped) {
            if (!x.done) pending++;
            else if (x.packet_loss === 100) bad++;
            else okc++;
          }
          const rows = (x.interfaces && x.interfaces.length) ? x.interfaces
            : [{ ip_address: x.ip_address, status: x.status, latency_ms: x.latency_ms,
                 packet_loss: x.packet_loss, failures: x.failures, done: x.done }];
          rows.forEach((r, n) => {
            let res;
            if (skipped) res = skip.get(x.id) + ' (hasil terakhir)';
            else if (!r.done) res = 'Checking…';
            else if (r.packet_loss === 100) {
              res = r.status === 'down' ? 'No response' : 'No response (' + r.failures + '/' + d.threshold + ')';
            } else res = 'Responded';
            const tr = el('tr');
            const cell = c => { const td = el('td'); if (c instanceof Node) td.appendChild(c); else td.textContent = c; tr.appendChild(td); };
            cell(n === 0 ? x.name : '');
            cell(r.ip_address + (r.label_text ? ' (' + r.label_text + ')' : ''));
            cell(res); cell(badge(r.status));
            cell(r.latency_ms == null ? '–' : r.latency_ms.toFixed(1) + ' ms');
            cell(r.packet_loss == null ? '–' : r.packet_loss + '%');
            body.appendChild(tr);
          });
        });
        if (!pending) { finish('Selesai dalam ' + secs + ' detik: ' + okc + ' merespons, ' + bad + ' tidak merespons.'); return; }
        if (Date.now() - t0 > MAX_WAIT_MS) {
          finish(pending + ' perangkat belum selesai setelah ' + secs + ' detik. Pemeriksaan masih berjalan; '
                 + 'jika terus macet, cek logs/engine.log.', true);
          return;
        }
        msg('Memeriksa ' + total + ' perangkat… ' + (total - pending) + ' selesai · ' + secs + ' detik');
      } catch (e) {
        if (Date.now() - t0 > MAX_WAIT_MS) { finish('Gagal membaca hasil pemeriksaan.', true); return; }
      }
      setTimeout(tick, 2000);
    };
    msg('Memeriksa ' + total + ' perangkat… 0 selesai');
    setTimeout(tick, 1500);
  }
})();