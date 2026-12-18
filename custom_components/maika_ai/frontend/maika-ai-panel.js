/* LOA MAIKA — sidebar panel for Maika AI (0.7.1-alpha).
 * Dependency-free web component. Reads ONLY real maika_ai entities
 * from hass.states / hass.entities and calls real HA services.
 * No simulated speaker data: no entity -> honest empty state.
 */
const NAME_TO_KEY = {
  "Trực tuyến": "online", "Wi-Fi đã kết nối": "wifi_connected",
  "Sẵn sàng cuộc gọi": "available_to_call", "Yêu thích": "favorite",
  "Thiết bị đang hoạt động": "device_active", "Bảo hành còn hạn": "warranty_active",
  "Âm lượng": "volume", "Trạng thái phát": "playback_status",
  "Bài đang phát": "media_title", "Nghệ sĩ": "media_artist",
  "Nguồn phát": "media_source", "Phiên bản firmware": "firmware_version",
  "Trạng thái cập nhật firmware": "firmware_update_status",
  "Wi-Fi SSID": "wifi_ssid", "Cường độ Wi-Fi": "wifi_signal",
  "Model": "model", "Phòng": "room", "Ngôn ngữ": "default_language",
  "Ngày kích hoạt": "activated_at", "Hết hạn bảo hành": "warranty_expire_date",
  "Câu lệnh gần nhất": "last_voice_command", "Kết quả lệnh gần nhất": "last_voice_result",
  "Tắt microphone": "microphone_mute", "Giọng đọc": "tts_voice",
  "Độ nhạy đánh thức": "wakeword_sensitivity", "Phản hồi khi gọi": "wakeword_response",
  "Mức âm lượng": "volume_level", "Tên loa": "speaker_name",
  "Tên khi gọi": "calling_name", "Địa chỉ": "address",
  "Làm mới": "refresh", "Khởi động lại loa": "restart",
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const BAD = new Set(["unknown", "unavailable", "none", "None", ""]);
const val = (st) => (st && !BAD.has(String(st.state)) ? String(st.state) : null);

class MaikaAiPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null; this._selected = null; this._sig = "";
    this._drafts = {}; this._busy = false; this._notice = "";
  }
  set hass(h) { this._hass = h; this._maybeRender(); }
  get hass() { return this._hass; }
  connectedCallback() { this._maybeRender(true); }

  _speakers() {
    const h = this._hass; if (!h) return [];
    const byDevice = new Map();
    for (const [eid, reg] of Object.entries(h.entities || {})) {
      if (!reg || reg.platform !== "maika_ai") continue;
      const dev = reg.device_id || eid;
      if (!byDevice.has(dev)) byDevice.set(dev, { device: dev, byKey: {}, player: null });
      const sp = byDevice.get(dev);
      const domain = eid.split(".")[0];
      const key = reg.translation_key ||
        NAME_TO_KEY[(reg.original_name || "").trim()] ||
        NAME_TO_KEY[((h.states[eid]?.attributes?.friendly_name || "").split(" ").slice(2).join(" ")).trim()];
      if (domain === "media_player") sp.player = eid;
      else if (key) sp.byKey[`${domain}:${key}`] = eid;
    }
    return [...byDevice.values()].filter((s) => s.player);
  }
  _st(sp, domainKey) {
    const eid = sp.byKey[domainKey];
    return eid ? this._hass.states[eid] : null;
  }
  _signature(speakers) {
    const h = this._hass;
    return speakers.map((sp) => [sp.player, ...Object.values(sp.byKey)]
      .map((eid) => `${eid}=${h.states[eid]?.state ?? ""}`).join("|")).join(";");
  }
  _maybeRender(force = false) {
    if (!this._hass) return;
    const speakers = this._speakers();
    const sig = this._signature(speakers) + this._notice + this._selected;
    const active = this.shadowRoot.activeElement;
    const editing = active && ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName);
    if (!force && (sig === this._sig || editing)) return;
    this._sig = sig;
    this._render(speakers);
  }
  async _call(domain, service, data) {
    this._busy = true;
    try {
      await this._hass.callService(domain, service, data);
      this._notice = "";
    } catch (e) {
      this._notice = `Lỗi: ${e?.message || e}`;
    } finally {
      this._busy = false; this._sig = ""; this._maybeRender(true);
    }
  }
  _render(speakers) {
    const h = this._hass;
    if (!speakers.length) {
      this.shadowRoot.innerHTML = `${this._style()}<div class="wrap">
        <h1>LOA MAIKA</h1>
        <div class="card empty"><div class="big">🔈</div>
        <p><b>Chưa thấy loa MAIKA nào.</b></p>
        <p class="muted">Kiểm tra tích hợp <b>Maika AI</b> trong Cài đặt →
        Thiết bị &amp; dịch vụ: tài khoản đã đăng nhập chưa, loa có online
        trong app MAIKA không. Panel này chỉ hiển thị loa thật, không tạo
        dữ liệu giả.</p></div></div>`;
      return;
    }
    if (!speakers.some((s) => s.player === this._selected))
      this._selected = speakers[0].player;
    const sp = speakers.find((s) => s.player === this._selected);
    const p = h.states[sp.player] || { state: "unavailable", attributes: {} };
    const a = p.attributes || {};
    const online = val(this._st(sp, "binary_sensor:online"));
    const isOnline = online === "on" || !["off", "unavailable"].includes(p.state);
    const name = a.friendly_name || sp.player;
    const title = a.media_title || val(this._st(sp, "sensor:media_title"));
    const artist = a.media_artist || val(this._st(sp, "sensor:media_artist"));
    const volume = typeof a.volume_level === "number" ? Math.round(a.volume_level * 100) : null;
    const stateLabel = { playing: "Đang phát", paused: "Tạm dừng", idle: "Đang chờ",
      off: "Ngoại tuyến", unavailable: "Không khả dụng" }[p.state] || p.state;
    const row = (label, v) => v == null ? "" :
      `<div class="row"><span>${esc(label)}</span><b>${esc(v)}</b></div>`;
    const yn = (st) => { const v = val(st); return v == null ? null : (v === "on" ? "Có" : "Không"); };
    const mic = this._st(sp, "switch:microphone_mute");
    const selects = [["select:tts_voice", "Giọng đọc"],
      ["select:wakeword_sensitivity", "Độ nhạy đánh thức"],
      ["select:wakeword_response", "Phản hồi khi gọi"]]
      .map(([k, label]) => {
        const eid = sp.byKey[k]; const st = eid && h.states[eid];
        if (!st || !Array.isArray(st.attributes?.options)) return "";
        const opts = st.attributes.options.map((o) =>
          `<option value="${esc(o)}" ${o === st.state ? "selected" : ""}>${esc(o)}</option>`).join("");
        return `<label class="field">${esc(label)}
          <select data-select="${esc(eid)}">${opts}</select></label>`;
      }).join("");
    const texts = [["text:speaker_name", "Tên loa"], ["text:calling_name", "Tên khi gọi"],
      ["text:address", "Địa chỉ"]]
      .map(([k, label]) => {
        const eid = sp.byKey[k]; const st = eid && h.states[eid];
        if (!st) return "";
        const draft = this._drafts[eid] ?? (val(st) || "");
        return `<label class="field">${esc(label)}
          <span class="inline"><input data-text="${esc(eid)}" value="${esc(draft)}">
          <button data-save-text="${esc(eid)}">Lưu</button></span></label>`;
      }).join("");
    const refresh = sp.byKey["button:refresh"], restart = sp.byKey["button:restart"];
    this.shadowRoot.innerHTML = `${this._style()}<div class="wrap">
      <header><h1>LOA MAIKA</h1>
      ${speakers.length > 1 ? `<select id="picker">${speakers.map((s) =>
        `<option value="${esc(s.player)}" ${s.player === sp.player ? "selected" : ""}>
         ${esc(h.states[s.player]?.attributes?.friendly_name || s.player)}</option>`).join("")}</select>` : ""}
      </header>
      ${this._notice ? `<div class="notice">${esc(this._notice)}</div>` : ""}
      <div class="grid">
        <section class="card hero">
          <div class="speaker ${p.state === "playing" ? "playing" : ""}">🔊</div>
          <h2>${esc(name)}</h2>
          <div class="muted">${esc(stateLabel)}${isOnline ? "" : " · ngoại tuyến"}</div>
          ${title ? `<div class="title">${esc(title)}</div>` : ""}
          ${artist ? `<div class="muted">${esc(artist)}</div>` : ""}
          <div class="controls">
            <button data-svc="media_previous_track" title="Bài trước">⏮</button>
            <button class="main" data-svc="${p.state === "playing" ? "media_pause" : "media_play"}"
              title="${p.state === "playing" ? "Tạm dừng" : "Phát"}">${p.state === "playing" ? "⏸" : "▶"}</button>
            <button data-svc="media_next_track" title="Bài tiếp">⏭</button>
            <button data-svc="volume_mute" data-mute="${a.is_volume_muted ? "false" : "true"}"
              title="Tắt/bật tiếng">${a.is_volume_muted ? "🔇" : "🔈"}</button>
          </div>
          ${volume != null ? `<label class="field">Âm lượng ${volume}%
            <input id="volume" type="range" min="0" max="100" value="${volume}"></label>` : ""}
          ${mic ? `<button class="wide" id="mic">${mic.state === "on" ? "🎙 Bật lại microphone" : "🔇 Tắt microphone"}</button>` : ""}
        </section>
        <section class="card"><h3>Trạng thái nhanh</h3>
          ${row("Trực tuyến", isOnline ? "Có" : "Không")}
          ${row("Wi-Fi", val(this._st(sp, "sensor:wifi_ssid")) ||
            (yn(this._st(sp, "binary_sensor:wifi_connected")) === "Có"
              ? "Đã kết nối (cloud chưa cấp tên mạng)"
              : "Chưa có dữ liệu từ MAIKA"))}
          ${row("Cường độ Wi-Fi", val(this._st(sp, "sensor:wifi_signal")))}
          ${row("Phát nhạc", stateLabel)}
          ${row("Sẵn sàng cuộc gọi", yn(this._st(sp, "binary_sensor:available_to_call")))}
          ${row("Yêu thích", yn(this._st(sp, "binary_sensor:favorite")))}
          ${row("Câu lệnh gần nhất", val(this._st(sp, "sensor:last_voice_command")))}
          ${row("Kết quả lệnh gần nhất", val(this._st(sp, "sensor:last_voice_result")))}
        </section>
        <section class="card"><h3>Trợ lý MAIKA</h3>${selects || '<p class="muted">Chưa có entity cài đặt.</p>'}
          <label class="field">Thử câu lệnh (text, không phát tiếng)
            <span class="inline"><input id="voiceText" placeholder="Ví dụ: Bật đèn phòng khách"
              value="${esc(this._drafts.voiceText || "")}">
            <button id="voiceBtn">Gửi</button></span></label>
        </section>
        <section class="card"><h3>Phát âm thanh</h3>
          <label class="field">Đọc thông báo (TTS)
            <textarea id="ttsText" rows="2" placeholder="Nội dung cần đọc">${esc(this._drafts.ttsText || "")}</textarea></label>
          <button class="wide" id="ttsBtn">Đọc trên loa</button>
          <label class="field">Phát URL MP3/AAC
            <input id="castUrl" placeholder="https://…/bai-hat.mp3" value="${esc(this._drafts.castUrl || "")}"></label>
          <button class="wide" id="castBtn">Phát URL</button>
        </section>
        <section class="card"><h3>Thông tin thiết bị</h3>
          ${row("Model", val(this._st(sp, "sensor:model")))}
          ${row("Phòng", val(this._st(sp, "sensor:room")))}
          ${row("Ngôn ngữ", val(this._st(sp, "sensor:default_language")))}
          ${row("Ngày kích hoạt", val(this._st(sp, "sensor:activated_at")))}
          ${row("Firmware", val(this._st(sp, "sensor:firmware_version")))}
          ${row("Cập nhật firmware", val(this._st(sp, "sensor:firmware_update_status")))}
          ${row("Hết hạn bảo hành", val(this._st(sp, "sensor:warranty_expire_date")))}
          ${texts}
        </section>
        <section class="card"><h3>Công cụ</h3>
          ${refresh ? `<button class="wide" id="refreshBtn">Làm mới trạng thái</button>` : ""}
          ${restart ? `<button class="wide danger" id="restartBtn">Khởi động lại loa</button>` : ""}
          <p class="muted small">Maika AI · panel tự đăng ký, dữ liệu thật từ entity của loa.</p>
        </section>
      </div></div>`;
    this._bind(sp);
  }
  _bind(sp) {
    const root = this.shadowRoot, q = (s) => root.querySelector(s);
    q("#picker")?.addEventListener("change", (e) => {
      this._selected = e.target.value; this._sig = ""; this._maybeRender(true);
    });
    root.querySelectorAll("[data-svc]").forEach((b) =>
      b.addEventListener("click", () => {
        const data = { entity_id: sp.player };
        if (b.dataset.mute) data.is_volume_muted = b.dataset.mute === "true";
        this._call("media_player", b.dataset.svc, data);
      }));
    q("#volume")?.addEventListener("change", (e) =>
      this._call("media_player", "volume_set",
        { entity_id: sp.player, volume_level: Number(e.target.value) / 100 }));
    const micEid = sp.byKey["switch:microphone_mute"];
    q("#mic")?.addEventListener("click", () =>
      this._call("switch", "toggle", { entity_id: micEid }));
    root.querySelectorAll("[data-select]").forEach((s) =>
      s.addEventListener("change", () =>
        this._call("select", "select_option", { entity_id: s.dataset.select, option: s.value })));
    root.querySelectorAll("[data-text]").forEach((i) =>
      i.addEventListener("input", () => { this._drafts[i.dataset.text] = i.value; }));
    root.querySelectorAll("[data-save-text]").forEach((b) =>
      b.addEventListener("click", () => {
        const eid = b.dataset.saveText;
        this._call("text", "set_value", { entity_id: eid, value: this._drafts[eid] ?? "" });
      }));
    for (const id of ["voiceText", "ttsText", "castUrl"])
      q(`#${id}`)?.addEventListener("input", (e) => { this._drafts[id] = e.target.value; });
    q("#voiceBtn")?.addEventListener("click", () => {
      const message = (this._drafts.voiceText || "").trim();
      if (message) this._call("maika_ai", "process_voice_text",
        { entity_id: sp.player, message, feedback: false });
    });
    q("#ttsBtn")?.addEventListener("click", () => {
      const message = (this._drafts.ttsText || "").trim();
      if (message) this._call("maika_ai", "speak", { entity_id: sp.player, message });
    });
    q("#castBtn")?.addEventListener("click", () => {
      const url = (this._drafts.castUrl || "").trim();
      if (url) this._call("media_player", "play_media",
        { entity_id: sp.player, media_content_id: url, media_content_type: "music" });
    });
    const refresh = sp.byKey["button:refresh"], restart = sp.byKey["button:restart"];
    q("#refreshBtn")?.addEventListener("click", () =>
      this._call("button", "press", { entity_id: refresh }));
    q("#restartBtn")?.addEventListener("click", () => {
      if (confirm("Khởi động lại loa MAIKA?")) this._call("button", "press", { entity_id: restart });
    });
  }
  _style() {
    return `<style>
      :host{display:block;background:var(--primary-background-color);color:var(--primary-text-color);
        font-family:var(--paper-font-body1_-_font-family,Roboto,system-ui,sans-serif)}
      .wrap{max-width:1100px;margin:0 auto;padding:16px}
      header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
      h1{font-size:24px;margin:8px 0;letter-spacing:.04em} h2{margin:6px 0} h3{margin:0 0 12px}
      .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:16px}
      .card{background:var(--card-background-color);border-radius:16px;padding:20px;
        box-shadow:var(--ha-card-box-shadow,0 2px 8px rgba(0,0,0,.12))}
      .hero{text-align:center} .speaker{font-size:84px;line-height:1.2}
      .speaker.playing{animation:pulse 1.6s ease-in-out infinite}
      @keyframes pulse{50%{transform:scale(1.06)}}
      .title{font-size:18px;font-weight:600;margin-top:10px}
      .muted{color:var(--secondary-text-color)} .small{font-size:13px}
      .controls{display:flex;justify-content:center;gap:10px;margin:18px 0}
      button{min-height:48px;min-width:52px;border:0;border-radius:12px;cursor:pointer;
        background:var(--secondary-background-color);color:var(--primary-text-color);font-size:16px;padding:0 16px}
      button.main{background:var(--primary-color);color:var(--text-primary-color,#fff);font-size:22px}
      button.wide{width:100%;margin:6px 0} button.danger{color:var(--error-color,#db4437)}
      .row{display:flex;justify-content:space-between;gap:16px;padding:8px 0;
        border-bottom:1px solid var(--divider-color)}
      .field{display:block;margin:12px 0;text-align:left}
      input,select,textarea{width:100%;box-sizing:border-box;min-height:44px;margin-top:6px;
        border:1px solid var(--divider-color);border-radius:10px;padding:8px 12px;
        background:var(--card-background-color);color:var(--primary-text-color);font-size:16px}
      input[type=range]{padding:0} .inline{display:flex;gap:8px}.inline input{flex:1}
      .notice{background:var(--error-color,#db4437);color:#fff;border-radius:12px;padding:12px 16px;margin:12px 0}
      .empty{text-align:center;padding:40px 20px}.empty .big{font-size:64px}
      @media(max-width:600px){.wrap{padding:10px}.speaker{font-size:64px}}
    </style>`;
  }
}
customElements.define("maika-ai-panel", MaikaAiPanel);
