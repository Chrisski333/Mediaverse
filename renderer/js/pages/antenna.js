// Reception via antenna: DAB+ (via welle-cli) and DVB-T2 (USB tuner on Linux, HDHomeRun, Tvheadend).
//
// The page has two tabs. All data (tools found, scan state, stations, network
// tuners) comes from /api/antenna and is re-rendered as a whole after each change.
import * as api from '../api.js';
import { pageHeader, toast } from '../components.js';
import { icon } from '../icons.js';
import { esc, h } from '../util.js';

// Countries offered for the DVB-T2 scan (w_scan2 country codes → German names)
const DVB_COUNTRIES = { DE: 'Deutschland', AT: 'Österreich', CH: 'Schweiz', NL: 'Niederlande', BE: 'Belgien',
  LU: 'Luxemburg', FR: 'Frankreich', IT: 'Italien', DK: 'Dänemark', PL: 'Polen', CZ: 'Tschechien',
  GB: 'Vereinigtes Königreich', IE: 'Irland' };

// Installation hint for welle-cli per platform (process.platform values)
const WELLE_HINT = {
  linux: 'Installation z. B. mit <code>sudo apt install welle.io</code> (enthält welle-cli).',
  darwin: 'welle.io von <b>welle.io</b> herunterladen und in den Ordner „Programme“ legen – oder welle-cli selbst übersetzen.',
  win32: 'welle.io von <b>welle.io</b> herunterladen und installieren (enthält welle-cli.exe).',
};

export class AntennaPage {
  constructor(ctx) {
    this.ctx = ctx;
    this.tab = 'dab';         // dab | dvb
    this.data = null;         // last answer of /api/antenna
    this.el = h('<section class="page antenna-page"></section>');
    this.header = pageHeader('DAB+ & DVB-T2', 'Digitalradio und Fernsehen über Antenne mit USB-Stick oder Netzwerk-Tuner');
    this.tabsRow = h(`<div class="tabs"><button class="tab active" data-t="dab">DAB+ Radio</button>
      <button class="tab" data-t="dvb">DVB-T2 Fernsehen</button></div>`);
    this.body = h('<div class="antenna-body"></div>');
    this.el.append(this.header.el, this.tabsRow, this.body);
    this.tabsRow.addEventListener('click', (e) => {
      const t = e.target.closest('[data-t]');
      if (!t) return;
      this.tab = t.dataset.t;
      this.tabsRow.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b === t));
      this.render();
    });
    this.body.addEventListener('click', (e) => this.onClick(e));
    this.body.addEventListener('dblclick', (e) => {
      const row = e.target.closest('.station-row');
      if (row && !e.target.closest('button')) this.playRow(row);
    });
    // Stop welle-cli when something other than DAB+ is played; refresh the accompanying text (DLS)
    ctx.player.addEventListener('current', (e) => {
      const item = e.detail;
      clearInterval(this.dlsTimer);
      if (item?.dab) {
        this.dlsTimer = setInterval(() => this.updateDls(item), 8000);
      } else if (this.data?.dab.running) {
        api.post('/api/dab/stop').catch(() => {});
        this.data.dab.running = false;
      }
    });
  }

  async onShow() { await this.refresh(); }

  // Loads the antenna state; polls every second while a scan is running.
  async refresh() {
    try {
      this.data = await api.get('/api/antenna');
    } catch (err) { toast(err.message, true); return; }
    this.render();
    clearTimeout(this.pollTimer);
    if (this.data.dab.scan.running || this.data.dvb.scan.running) {
      this.pollTimer = setTimeout(() => { if (!this.el.hidden) this.refresh(); }, 1000);
    }
  }

  // Renders the active tab (keeping the scroll position).
  render() {
    if (!this.data) return;
    const scroll = this.body.scrollTop;
    this.body.innerHTML = this.tab === 'dab' ? this.renderDab() : this.renderDvb();
    this.body.scrollTop = scroll;
  }

  // ------------------------------------------------------------------ DAB+
  // Setup (welle-cli path, input, scan) and the list of DAB+ stations.
  renderDab() {
    const d = this.data.dab;
    const st = this.ctx.state.settings;
    const platform = this.ctx.state.platform;
    const scan = d.scan;
    const status = scan.running
      ? `<div class="scan-progress"><progress max="1" value="${scan.progress}"></progress>
          Suchlauf: Kanal ${esc(scan.channel)} – ${scan.found} Sender gefunden
          <button class="btn" data-a="dab-scan-stop">Abbrechen</button></div>`
      : (scan.error ? `<p class="hint error-text">Suchlauf fehlgeschlagen: ${esc(scan.error)}</p>` : '');
    return `
      <div class="antenna-setup">
        <p>${d.tool ? `${icon('radio')} welle-cli gefunden: <code>${esc(d.tool)}</code>`
          : `<b>welle-cli wurde nicht gefunden.</b> Für DAB+ wird ein RTL-SDR-Stick (Chip RTL2832U, z. B. ein älterer
             DVB-T-Stick) und das freie Programm welle.io benötigt. ${WELLE_HINT[platform] || WELLE_HINT.linux}`}</p>
        <div class="form-row">
          <label>Pfad zu welle-cli <input type="text" data-setting="welle_cli_path" value="${esc(st.welle_cli_path || '')}"
            placeholder="automatisch suchen" spellcheck="false"></label>
          <label>Eingang (optional) <input type="text" data-setting="dab_input" value="${esc(st.dab_input || '')}"
            placeholder="z. B. rtl_tcp,192.168.1.10:1234" spellcheck="false"></label>
          <button class="btn" data-a="save-settings">Übernehmen</button>
          <button class="btn primary" data-a="dab-scan" ${scan.running || !d.tool ? 'disabled' : ''}>${icon('refresh')}Sendersuchlauf</button>
        </div>
        ${status}
      </div>
      ${d.stations.length ? this.rows(d.stations.map((s, i) => ({
        i, name: s.name, meta: [s.ensemble, `Kanal ${s.channel}`, s.mode, s.text].filter(Boolean).join(' · '), kind: 'radio',
      })), 'dab') : `<p class="hint antenna-empty">Noch keine DAB+-Sender. Stick anschließen und den Sendersuchlauf starten
        (dauert etwa vier Minuten).</p>`}`;
  }

  // ------------------------------------------------------------------ DVB-T2
  // USB tuner (Linux only), network tuners and the list of DVB-T2 stations.
  // Encrypted stations (e.g. freenet TV) are hidden unless the user asks for them.
  renderDvb() {
    const d = this.data.dvb;
    const st = this.ctx.state.settings;
    const showEnc = !!this.showEncrypted;
    const stations = d.stations.map((s, i) => ({ ...s, i })).filter((s) => showEnc || !s.encrypted);
    const hidden = d.stations.length - stations.length;
    const local = d.supported ? `
        <div class="form-row">
          <label>Land <select data-setting="dvb_country">${Object.entries(DVB_COUNTRIES).map(([k, v]) =>
            `<option value="${k}" ${k === (st.dvb_country || 'DE') ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
          <button class="btn primary" data-a="dvb-scan" ${d.scan.running || !d.scanner ? 'disabled' : ''}>${icon('refresh')}Sendersuchlauf</button>
          <button class="btn" data-a="dvb-import">${icon('folder')}Kanalliste importieren …</button>
        </div>
        ${d.scanner ? '' : '<p class="hint">Für den Suchlauf wird <code>w_scan2</code> benötigt (z. B. <code>sudo apt install w-scan2</code>). Alternativ eine Kanalliste (channels.conf im VDR- oder zap-Format) importieren.</p>'}
        ${d.scan.running ? '<div class="scan-progress"><progress></progress> Suchlauf läuft – das dauert einige Minuten …</div>' : ''}
        ${d.scan.error ? `<p class="hint error-text">Suchlauf fehlgeschlagen: ${esc(d.scan.error)}</p>` : ''}`
      : `<p class="hint">Auf diesem System kann Mediaverse USB-Tuner nicht direkt ansprechen (das gelingt nur unter
         Linux). Den Stick an einen Rechner mit Linux (z. B. einen Raspberry Pi) mit <b>Tvheadend</b> anschließen oder
         einen <b>HDHomeRun</b>-Netzwerktuner verwenden und hier unten hinzufügen.</p>`;
    return `
      <div class="antenna-setup">
        <h2>USB-Tuner</h2>${local}
        <h2>Netzwerk-Tuner</h2>
        <div class="form-row">
          <select class="net-kind"><option value="tvheadend">Tvheadend</option><option value="hdhomerun">HDHomeRun</option></select>
          <input type="text" class="net-address" placeholder="Adresse, z. B. raspberrypi.local oder 192.168.1.20" spellcheck="false">
          <button class="btn" data-a="dvb-network">${icon('add')}Hinzufügen</button>
        </div>
        ${d.sources.map((s) => `<div class="source-row">${esc(s.kind === 'hdhomerun' ? 'HDHomeRun' : 'Tvheadend')}:
          <code>${esc(s.address)}</code> <button class="btn" data-a="dvb-remove" data-key="${esc(s.key)}">Entfernen</button></div>`).join('')}
        ${d.stations.some((s) => s.encrypted) ? `<label class="check-inline"><input type="checkbox" data-a="toggle-enc" ${showEnc ? 'checked' : ''}>
          Verschlüsselte Sender anzeigen (${hidden || d.stations.filter((s) => s.encrypted).length}; z. B. freenet TV – nur mit Entschlüsselung)</label>` : ''}
      </div>
      ${stations.length ? this.rows(stations.map((s) => ({
        i: s.i, name: s.name, kind: s.kind,
        meta: [s.kind === 'radio' ? 'Radio' : 'TV', s.group, s.encrypted ? 'verschlüsselt' : ''].filter(Boolean).join(' · '),
      })), 'dvb') : '<p class="hint antenna-empty">Noch keine DVB-T2-Sender.</p>'}`;
  }

  // Station list; `kind` (dab|dvb) tells playRow() which list `data-i` refers to.
  rows(list, kind) {
    return `<div class="station-list">${list.map((s) => `
      <div class="station-row result-row" data-kind="${kind}" data-i="${s.i}">
        <div class="station-icon">${icon(s.kind === 'radio' ? 'radio' : 'tv')}</div>
        <div class="result-text"><div class="result-title">${esc(s.name)}</div><div class="result-meta">${esc(s.meta)}</div></div>
        <button class="icon-btn" data-a="play" title="Abspielen">${icon('play')}</button>
      </div>`).join('')}</div>`;
  }

  // ------------------------------------------------------------------ actions
  // Click handler for all buttons of the page (event delegation via data-a).
  async onClick(e) {
    const btn = e.target.closest('[data-a]');
    if (!btn) return;
    const a = btn.dataset.a;
    try {
      if (a === 'play') await this.playRow(btn.closest('.station-row'));
      else if (a === 'save-settings') await this.saveSettings();
      else if (a === 'dab-scan') { await this.saveSettings(); await api.post('/api/dab/scan', {}); await this.refresh(); }
      else if (a === 'dab-scan-stop') { await api.post('/api/dab/scan/stop'); }
      else if (a === 'dvb-scan') {
        const country = this.body.querySelector('[data-setting="dvb_country"]').value;
        await this.saveSettings();
        await api.post('/api/dvb/scan', { country });
        await this.refresh();
      } else if (a === 'dvb-import') {
        const paths = await window.native.openDialog({ title: 'Kanalliste importieren (channels.conf)' });
        if (paths.length) { this.data = await api.post('/api/dvb/import', { path: paths[0] }); this.render(); toast('Kanalliste importiert.'); }
      } else if (a === 'dvb-network') {
        const kind = this.body.querySelector('.net-kind').value;
        const address = this.body.querySelector('.net-address').value.trim();
        btn.disabled = true;
        this.data = await api.post('/api/dvb/network', { kind, address });
        this.render();
        toast('Netzwerk-Tuner hinzugefügt.');
      } else if (a === 'dvb-remove') {
        this.data = await api.post('/api/dvb/remove', { key: btn.dataset.key });
        this.render();
      } else if (a === 'toggle-enc') {
        this.showEncrypted = btn.checked;
        this.render();
      }
    } catch (err) {
      toast(err.message, true);
      if (btn.isConnected) btn.disabled = false;
    }
  }

  // Saves all inputs marked with data-setting and reloads the antenna state.
  async saveSettings() {
    const values = {};
    this.body.querySelectorAll('[data-setting]').forEach((i) => { values[i.dataset.setting] = i.value.trim(); });
    if (!Object.keys(values).length) return;
    const state = await api.post('/api/settings', { values });
    this.ctx.state.settings = state.settings;
    this.data = await api.get('/api/antenna');
    this.render();
  }

  // Plays a station: DAB+ starts welle-cli in the backend first, which then serves
  // the station as an HTTP stream; DVB-T2 stations have a stream URL of their own.
  async playRow(row) {
    if (!row) return;
    const i = +row.dataset.i;
    if (row.dataset.kind === 'dab') {
      const s = this.data.dab.stations[i];
      const res = await api.post('/api/dab/play', { channel: s.channel, sid: s.sid });
      this.data.dab.running = true;
      this.ctx.player.playItems([{ url: res.url, title: s.name, artist: s.text || s.ensemble, album: `DAB+ · Kanal ${s.channel}`,
        duration: null, cover: null, kind: 'radio', media_id: null, options: {}, dab: { channel: s.channel, sid: s.sid } }], 0);
    } else {
      const s = this.data.dvb.stations[i];
      this.ctx.player.playItems([{ url: s.url, title: s.name, artist: s.group || '', album: 'DVB-T2', duration: null,
        cover: s.logo || null, kind: s.kind === 'radio' ? 'radio' : 'tv', media_id: null, options: s.options || {},
        epg_id: s.epg_id || '' }], 0);
    }
  }

  // Polls the DAB+ accompanying text (song title etc.) and shows it as artist.
  async updateDls(item) {
    if (this.ctx.player.current !== item) return;
    try {
      const { text } = await api.get('/api/dab/now', { sid: item.dab.sid });
      if (text && text !== item.artist && this.ctx.player.current === item) {
        item.artist = text;
        this.ctx.player.emit('current', item);
      }
    } catch (_) { /* not important: try again with the next poll */ }
  }
}
