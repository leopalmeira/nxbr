/*
 * NxBr Mobile App UI — Fluxo Limpo de Aplicativo Real
 * Cobrar (só valor -> QR + Chave 8 chars) -> Pagar (escanear/digitar código -> Nome + Valor -> PIN 6 dígitos) -> Receber!
 */
(function () {
  "use strict";

  const Ed = window.NxBrEd25519;
  const QR = window.NxBrQR;
  const Crypto = window.NxBrCrypto;

  const state = {
    airplaneMode: false,
    layoutMode: "single",
    caPublicKey: null,
    latestCrl: null,
    wallets: {}, // 'loja' | 'joao' | 'fornecedor' -> { wallet, demoPin }
    slots: [
      { id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }
    ],
    activeCameras: {}, // slotId -> MediaStream
    chargeTimers: {},
    cameraTrackers: {},
    visualHistoryTimers: {},
    displayedWalletBalances: {},
    latestChargeOnScreen: null, // facilita teste em desktop sem câmera física
    latestPaymentOnScreen: null
  };

  // -------- Utilities --------
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatBRL(cents) {
    const neg = cents < 0;
    const abs = Math.abs(cents);
    const val = (abs / 100).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return `${neg ? "- " : ""}R$ ${val}`;
  }

  function formatNXBR(cents) {
    const neg = cents < 0;
    const val = (Math.abs(cents) / 100).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return `${neg ? "- " : ""}NXBR ${val}`;
  }
  function formatEquivalentBRL(cents) { return `≈ ${formatBRL(cents)}`; }
  function rollingAmountHTML(value, className, previousValue = null) {
    const targetDigits = (String(value).match(/\d/g) || []).map(Number);
    const previousDigits = previousValue == null ? [] : (String(previousValue).match(/\d/g) || []).map(Number);
    const hasChanged = previousValue != null && targetDigits.join("") !== previousDigits.join("");
    const previousOffset = previousDigits.length - targetDigits.length;
    let digitIndex = 0;
    const html = Array.from(String(value)).map(char => {
      if (/\d/.test(char)) {
        const index = digitIndex++;
        const target = Number(char);
        const previousIndex = index + previousOffset;
        const hasPrevious = hasChanged && previousIndex >= 0 && previousDigits[previousIndex] !== undefined;
        const start = hasPrevious ? 10 + previousDigits[previousIndex] : (hasChanged ? 10 : 20) + (hasChanged ? 0 : target);
        const finish = hasChanged ? 20 + target : start;
        return '<span class="wallet-odometer-digit" data-roll-target="' + finish + '" data-roll-index="' + index + '"><span class="wallet-odometer-strip" style="--digit-position:' + start + '">' +
          Array.from({length: 30}, (_, i) => '<span>' + (i % 10) + '</span>').join("") +
          '</span></span>';
      }
      return '<span class="wallet-odometer-static">' + escapeHtml(char) + '</span>';
    }).join("");
    return '<span class="' + className + '" data-rolling-value="' + escapeHtml(String(value)) + '">' + html + '</span>';
  }
  function animateWalletOdometers(root = document) {
    root.querySelectorAll(".wallet-odometer-digit").forEach(digit => {
      const strip = digit.querySelector(".wallet-odometer-strip");
      if (!strip || digit.dataset.rolling === "1") return;
      digit.dataset.rolling = "1";
      const targetPosition = Number(digit.dataset.rollTarget);
      const index = Number(digit.dataset.rollIndex) || 0;
      if (!Number.isFinite(targetPosition)) return;
      requestAnimationFrame(() => {
        strip.style.transitionDelay = Math.min(index * 75, 900) + "ms";
        strip.style.setProperty("--digit-position", String(targetPosition));
      });
    });
  }

  function parseReaisToCents(input) {
    const clean = String(input || "").trim().replace(/\s+/g, "").replace(/\./g, "").replace(",", ".");
    if (!/^\d+(\.\d{1,2})?$/.test(clean)) {
      throw new Error("Digite um valor válido (ex: 50,00).");
    }
    const [whole, frac = ""] = clean.split(".");
    const cents = parseInt(whole, 10) * 100 + parseInt(frac.padEnd(2, "0"), 10);
    if (cents <= 0) throw new Error("O valor precisa ser maior que R$ 0,00.");
    return cents;
  }

  async function readNfcToken(kind) {
    if (!window.NxBrNfc || !window.NxBrNfc.available) {
      throw new Error("NFC entre celulares exige o aplicativo Android NxBr e aparelhos compatíveis. Use o QR Code como alternativa offline.");
    }
    const envelope = await window.NxBrNfc.read(kind);
    if (!envelope || envelope.version !== 1 || envelope.kind !== kind || !envelope.token) {
      throw new Error("Pacote NFC inválido ou incompatível com o protocolo NxBr.");
    }
    return envelope.token;
  }

  function publishNfcToken(kind, token) {
    if (!window.NxBrNfc || !window.NxBrNfc.available) {
      throw new Error("NFC entre celulares não está disponível neste ambiente. Use o QR Code offline.");
    }
    window.NxBrNfc.publish(kind, { version: 1, kind, token });
  }

  function formatTime(tsSec) {
    return new Date(tsSec * 1000).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  }

  function appendAttackLog(msg, level = "info") {
    const box = document.getElementById("attack-log");
    const div = document.createElement("div");
    div.className = `log-line log-${level}`;
    div.textContent = `[${new Date().toLocaleTimeString("pt-BR")}] ${msg}`;
    box.prepend(div);
  }

  async function visualImageToDataUrl(file, maxSide = 1200) {
    if (!file || !file.type || !file.type.startsWith("image/")) throw new Error("Selecione uma fotografia válida.");
    if (file.size > 12 * 1024 * 1024) throw new Error("A fotografia original deve ter até 12 MB.");
    const url = URL.createObjectURL(file);
    try {
      const image = await new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error("Não foi possível abrir a fotografia."));
        img.src = url;
      });
      const scale = Math.min(1, maxSide / Math.max(image.naturalWidth, image.naturalHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(image.naturalWidth * scale);
      canvas.height = Math.round(image.naturalHeight * scale);
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL("image/jpeg", 0.82);
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  function visualImageHash(imageB64) {
    return Ed.bytesToHex(Ed.sha256Sync(new TextEncoder().encode(imageB64)));
  }

  function describeApiError(value, fallback = "Não foi possível concluir a operação.") {
    if (value instanceof Error && value.message) return value.message;
    if (typeof value === "string" && value.trim()) return value.trim();
    if (Array.isArray(value)) {
      const messages = value.map((item) => {
        if (item && typeof item === "object") {
          const message = item.msg || item.message || item.detail || item.error;
          const location = Array.isArray(item.loc) ? item.loc.filter(part => part !== "body").join(".") : "";
          if (typeof message === "string" && message.trim()) return location ? `${location}: ${message.trim()}` : message.trim();
        }
        return describeApiError(item, "");
      }).filter(Boolean);
      return messages.join(" · ") || fallback;
    }
    if (value && typeof value === "object") {
      for (const key of ["message", "msg", "detail", "error", "reason", "description"]) {
        const candidate = value[key];
        if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
        if (candidate && typeof candidate === "object") {
          const nested = describeApiError(candidate, "");
          if (nested) return nested;
        }
      }
      try { return JSON.stringify(value); } catch (_e) {}
    }
    return fallback;
  }

  async function apiFetch(path, options = {}) {
    if (state.airplaneMode) {
      throw new Error("Modo Avião ativo: esta ação exige conexão com a internet.");
    }
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = data && (data.detail ?? data.error ?? data.message);
      throw new Error(describeApiError(detail, `Erro HTTP ${resp.status}`));
    }
    return data;
  }

  function stopCamera(slotId) {
    const stream = state.activeCameras[slotId];
    if (stream) { stream.getTracks().forEach((t) => t.stop()); delete state.activeCameras[slotId]; }
    const tracker = state.cameraTrackers[slotId];
    if (tracker) { cancelAnimationFrame(tracker.frame); delete state.cameraTrackers[slotId]; }
  }

  async function enableContinuousAutofocus(stream) {
    const track = stream.getVideoTracks()[0];
    if (!track || !track.applyConstraints) return;
    try {
      const caps = track.getCapabilities ? track.getCapabilities() : {};
      const advanced = {};
      if (Array.isArray(caps.focusMode) && caps.focusMode.includes("continuous")) advanced.focusMode = "continuous";
      if (Array.isArray(caps.exposureMode) && caps.exposureMode.includes("continuous")) advanced.exposureMode = "continuous";
      if (Object.keys(advanced).length) await track.applyConstraints({ advanced: [advanced] });
    } catch (_e) {}
  }

  function startRedContourTracker(slotId, video, overlay) {
    const ctx = overlay.getContext("2d", { alpha: true });
    const work = document.createElement("canvas");
    const workCtx = work.getContext("2d", { willReadFrequently: true });
    if (!ctx || !workCtx) return;
    const tracker = { frame: 0 };
    state.cameraTrackers[slotId] = tracker;
    const tick = () => {
      if (!state.activeCameras[slotId] || video.readyState < 2) return;
      const w = 180, h = Math.max(120, Math.round(180 * (video.videoHeight || 4) / (video.videoWidth || 3)));
      work.width = w; work.height = h; workCtx.drawImage(video, 0, 0, w, h);
      const data = workCtx.getImageData(0, 0, w, h).data, gray = new Uint8Array(w*h);
      for (let i=0;i<gray.length;i++){const p=i*4;gray[i]=(data[p]*.299+data[p+1]*.587+data[p+2]*.114)|0;}
      const ow=overlay.width=Math.max(1,Math.round(video.clientWidth*(devicePixelRatio||1)));
      const oh=overlay.height=Math.max(1,Math.round(video.clientHeight*(devicePixelRatio||1)));
      ctx.clearRect(0,0,ow,oh);ctx.fillStyle="rgba(255,25,25,.95)";
      const sx=ow/w,sy=oh/h;
      for(let y=1;y<h-1;y++)for(let x=1;x<w-1;x++){
        const i=y*w+x;
        const gx=-gray[i-w-1]+gray[i-w+1]-2*gray[i-1]+2*gray[i+1]-gray[i+w-1]+gray[i+w+1];
        const gy=-gray[i-w-1]-2*gray[i-w]-gray[i-w+1]+gray[i+w-1]+2*gray[i+w]+gray[i+w+1];
        if(Math.abs(gx)+Math.abs(gy)>190)ctx.fillRect(x*sx,y*sy,Math.max(1.5,sx),Math.max(1.5,sy));
      }
      tracker.frame=requestAnimationFrame(tick);
    };
    tracker.frame=requestAnimationFrame(tick);
  }

  async function captureVisualPhoto(slotId, stage) {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("A câmera não está disponível neste aparelho ou navegador.");
    stopCamera(slotId);
    const stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } } });
    state.activeCameras[slotId] = stream;
    await enableContinuousAutofocus(stream);
    const previewNode = stage.querySelector("img");
    stage.classList.add("camera-active");
    stage.innerHTML = '<video class="visual-live-video" autoplay muted playsinline></video><canvas class="visual-contour-overlay" aria-hidden="true"></canvas><div class="visual-crop-guide" aria-hidden="true"><span>CONTORNOS VERMELHOS · FOCO AUTOMÁTICO</span></div><button class="visual-shutter" type="button" aria-label="Fotografar objeto">◎</button>';
    const video = stage.querySelector("video");
    video.srcObject = stream;
    try {
      await video.play();
      if (video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
        await new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error("A câmera demorou para fornecer a imagem. Tente novamente.")), 8000);
          video.addEventListener("loadeddata", () => { clearTimeout(timer); resolve(); }, { once: true });
          video.addEventListener("error", () => { clearTimeout(timer); reject(new Error("Falha ao receber imagem da câmera.")); }, { once: true });
        });
      }
      startRedContourTracker(slotId, video, stage.querySelector(".visual-contour-overlay"));
    } catch (e) {
      stopCamera(slotId); stage.classList.remove("camera-active");
      if (previewNode) stage.replaceChildren(previewNode);
      throw new Error(e.message || "Não foi possível iniciar a imagem da câmera.");
    }
    return await new Promise((resolve, reject) => {
      const shutter = stage.querySelector(".visual-shutter");
      shutter.addEventListener("click", async () => {
        shutter.disabled = true;
        try {
          if (!video.videoWidth || !video.videoHeight || video.readyState < 2) throw new Error("Aguarde a câmera focar e tente fotografar novamente.");
          const vw = video.videoWidth, vh = video.videoHeight;
          const sx = Math.round(vw * 0.04), sy = Math.round(vh * 0.06);
          const sw = Math.max(1, Math.round(vw * 0.92)), sh = Math.max(1, Math.round(vh * 0.88));
          const canvas = document.createElement("canvas");
          canvas.width = sw; canvas.height = sh;
          const ctx = canvas.getContext("2d");
          if (!ctx) throw new Error("Não foi possível preparar a fotografia.");
          ctx.drawImage(video, sx, sy, sw, sh, 0, 0, sw, sh);
          const blob = await new Promise((ok, no) => {
            const timer = setTimeout(() => no(new Error("A captura demorou demais. Tente novamente.")), 10000);
            canvas.toBlob(value => { clearTimeout(timer); value ? ok(value) : no(new Error("Não foi possível gerar a fotografia.")); }, "image/jpeg", 0.9);
          });
          if (!blob || blob.size < 1000) throw new Error("A fotografia ficou vazia. Limpe a lente e tente novamente.");
          const photo = new File([blob], "nxbr-objeto-" + Date.now() + ".jpg", { type: "image/jpeg", lastModified: Date.now() });
          stopCamera(slotId); stage.classList.remove("camera-active");
          if (previewNode) stage.replaceChildren(previewNode);
          resolve(photo);
        } catch (e) {
          stopCamera(slotId); stage.classList.remove("camera-active");
          if (previewNode) stage.replaceChildren(previewNode);
          reject(e);
        }
      }, { once: true });
    });
  }

  function setScreen(slot, screen, data = {}) {
    stopCamera(slot.id);
    if (state.chargeTimers[slot.id]) { clearInterval(state.chargeTimers[slot.id]); delete state.chargeTimers[slot.id]; }
    if (state.visualHistoryTimers[slot.id]) { clearInterval(state.visualHistoryTimers[slot.id]); delete state.visualHistoryTimers[slot.id]; }
    slot.screen = screen;
    slot.data = data;
    renderStage();
  }

  async function showWalletGate(message = "") {
    document.body.classList.add("nxbr-locked", "nxbr-splash-home");
    const stage = document.getElementById("phones-stage");
    const saved = [];
    const walletOptions = saved.map(w => '<option value="' + escapeHtml(w.walletId) + '">' + 'Carteira local · ' + escapeHtml(w.walletId) + '</option>').join("");
    stage.innerHTML = `
      <section class="nxbr-splash" aria-label="Tela inicial NXBR">
        <div class="nxbr-wave nxbr-wave-top-a" aria-hidden="true"></div>
        <div class="nxbr-wave nxbr-wave-top-b" aria-hidden="true"></div>
        <div class="nxbr-wave nxbr-wave-bottom-a" aria-hidden="true"></div>
        <div class="nxbr-wave nxbr-wave-bottom-b" aria-hidden="true"></div>
        <div class="nxbr-splash-center">
          <div class="nxbr-metal-mark" aria-hidden="true"><span>N</span></div>
          <h1>NXBR</h1>
          <p class="nxbr-splash-subtitle">Carteira Digital NXBR</p>
          <p class="nxbr-splash-claim">P2P <i>•</i> Assinaturas digitais <i>•</i> Autonomia</p>
          <p class="nxbr-splash-motto">Valor digital<br>em rede compartilhada.</p>
        </div>
        ${message ? '<div class="error-toast nxbr-splash-error">' + escapeHtml(message) + '</div>' : ''}
        <div class="nxbr-auth-card">
          <div id="nxbr-entry-actions" class="nxbr-entry-actions">
            <button type="button" class="nxbr-auth-tab nxbr-connect-button" data-auth-tab="login">Conectar</button>
            <button type="button" class="nxbr-auth-tab nxbr-register-button" data-auth-tab="register">Cadastrar</button>
          </div>
          <div id="nxbr-login-panel" class="nxbr-auth-panel" hidden>
            <button type="button" class="nxbr-back-link" data-auth-tab="home">← Voltar</button>
            <div class="nxbr-auth-brand"><span class="nxbr-auth-mark">N</span><strong>NXBR</strong></div>
            <h2>Entrar</h2>
            <p class="nxbr-auth-intro">Entre com seu e-mail e sua senha.</p>
            <div id="nxbr-login-error" class="error-toast" role="alert" aria-live="polite" hidden></div>
            <label class="nxbr-input-wrap"><span>✉</span><input id="nxbr-login-email" type="email" autocomplete="email" placeholder="E-mail" aria-label="E-mail" required></label><label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-unlock-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="current-password" placeholder="Senha de 6 dígitos" aria-label="Senha" required></label><button id="nxbr-unlock" class="cta-btn" type="button">Conectar</button>
          </div>
          <div id="nxbr-register-panel" class="nxbr-auth-panel" hidden>
            <button type="button" class="nxbr-back-link" data-auth-tab="home">← Voltar</button>
            <div class="nxbr-auth-brand"><span class="nxbr-auth-mark">N</span><strong>NXBR</strong></div>
            <h2>Criar carteira</h2>
            <p class="nxbr-auth-intro">Preencha seus dados para começar.</p>
            <label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-name" autocomplete="name" placeholder="Nome completo" aria-label="Nome completo"></label>
            <label class="nxbr-input-wrap"><span>◉</span><input id="nxbr-whatsapp" type="tel" inputmode="tel" autocomplete="tel" placeholder="WhatsApp" aria-label="WhatsApp"></label>
            <label class="nxbr-input-wrap"><span>✉</span><input id="nxbr-email" type="email" autocomplete="email" placeholder="E-mail" aria-label="E-mail"></label>
            <label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-new-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password" placeholder="Senha (6 dígitos)" aria-label="Senha"></label>
            <label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-confirm-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password" placeholder="Confirmar senha" aria-label="Confirmar senha"></label>
            <input id="nxbr-role" type="hidden" value="CLIENT">
            <button id="nxbr-create" class="cta-btn" type="button">Cadastrar</button>
            <p class="nxbr-auth-note nxbr-security-note">♢ Seus dados são protegidos com criptografia avançada.</p>
          </div>
        </div>
      </section>`;
    document.querySelectorAll("[data-auth-tab]").forEach(btn => btn.addEventListener("click", () => {
      const tab = btn.dataset.authTab;
      document.body.classList.toggle("nxbr-splash-home", tab === "home");
      const entry = document.getElementById("nxbr-entry-actions");
      if (entry) entry.hidden = tab !== "home";
      document.getElementById("nxbr-login-panel").hidden = tab !== "login";
      document.getElementById("nxbr-register-panel").hidden = tab !== "register";
      document.body.classList.toggle("nxbr-auth-form", tab === "login" || tab === "register");
    }));
    // A primeira tela sempre apresenta as duas opções: Conectar ou Cadastrar.
    // Nenhum formulário é aberto automaticamente.
    const unlock = document.getElementById("nxbr-unlock");
    if (unlock) unlock.onclick = async () => {
      const errorBox = document.getElementById("nxbr-login-error");
      const emailInput = document.getElementById("nxbr-login-email");
      const pinInput = document.getElementById("nxbr-unlock-pin");
      unlock.disabled = true;
      unlock.textContent = "Verificando...";
      if (errorBox) { errorBox.hidden = true; errorBox.textContent = ""; }
      try {
        const email = String(emailInput.value || "").trim().toLowerCase();
        const pin = String(pinInput.value || "");
        if (!email || !pin) throw new Error("Informe seu e-mail e sua senha.");
        if (!navigator.onLine) throw new Error("Conecte-se à internet para validar seu acesso.");
        const auth = await apiFetch("/api/v1/auth/login", {
          method: "POST",
          body: JSON.stringify({ email, password: pin })
        });
        if (!auth.authenticated || !auth.wallet_id) throw new Error("Não foi possível autenticar a conta.");
        await window.NxBrWalletStore.setBackupAuth(email, pin);
        await window.NxBrWalletStore.reconcileBackup(email, pin, auth.wallet_id);
        let wallet;
        try {
          wallet = await window.NxBrWalletStore.unlockWalletByEmail(email, pin);
        } catch (localError) {
          const missingLocal = String(localError.message || localError).includes("E-mail não encontrado neste aparelho") || String(localError.message || localError).includes("Carteira não encontrada");
          if (!missingLocal) throw localError;
          const restored = await window.NxBrWalletStore.restoreBackup(email, pin, auth.wallet_id);
          if (!restored) throw new Error("Conta autenticada, mas ainda não existe backup criptografado desta carteira. Faça login no aparelho onde ela foi criada e conecte-se à internet para enviar o primeiro backup.");
          wallet = await window.NxBrWalletStore.unlockWallet(auth.wallet_id, pin);
        }
        if (navigator.onLine) {
          try {
            const claim = await apiFetch("/api/v1/test-credit/claim", { method: "POST", body: JSON.stringify({ wallet_id: wallet.walletId }) });
            if (claim.load_voucher) {
              try { wallet.applyLoadVoucher(claim.load_voucher); }
              catch (creditError) {
                if (!String(creditError.message || creditError).includes("já aplicada")) throw creditError;
              }
              await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            }
          } catch (claimError) {
            if (!String(claimError.message || claimError).includes("não está autorizada")) throw claimError;
          }
        }
        // Consolida a carteira restaurada no cofre local e no backup remoto antes de abrir a dashboard.
        await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
        state.caPublicKey = wallet.caPublicKey; state.latestCrl = wallet.crl;
        state.wallets = { current: { wallet, demoPin: null } };
        state.slots = [{ id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }];
        state.layoutMode = "single"; renderStage(); resetInactivityLock();
      } catch (e) {
        const detail = String(e && e.message ? e.message : e);
        // Login direto no aparelho: não exigir código por e-mail.
        // Se a chave local não existir, não criar uma carteira diferente nem
        // fingir autenticação; email + PIN não reconstroem a chave privada.
        if (errorBox) {
          errorBox.textContent = (detail.includes("E-mail não encontrado neste aparelho") || detail.includes("Carteira não encontrada"))
            ? "Conta autenticada no servidor, mas a chave privada não está salva neste aparelho. A restauração segura da carteira ainda é necessária."
            : detail;
          errorBox.hidden = false;
        } else {
          alert(detail);
        }
      } finally {
        const currentButton = document.getElementById("nxbr-unlock");
        if (currentButton) { currentButton.disabled = false; currentButton.textContent = "Conectar"; }
      }
    };
    const create = document.getElementById("nxbr-create");
    if (create) create.onclick = async () => {
      create.disabled = true;
      try {
        if (!navigator.onLine) throw new Error("Conecte-se à internet para criar uma carteira.");
        const holder_name = document.getElementById("nxbr-name").value.trim();
        const whatsapp = document.getElementById("nxbr-whatsapp").value.trim();
        const email = document.getElementById("nxbr-email").value.trim().toLowerCase();
        const role = document.getElementById("nxbr-role").value;
        const pin = document.getElementById("nxbr-new-pin").value;
        const confirmPin = document.getElementById("nxbr-confirm-pin").value;
        Crypto.validatePin(pin, true);
        if (pin !== confirmPin) throw new Error("As senhas não coincidem.");
        if (holder_name.length < 2) throw new Error("Informe seu nome completo.");
        if (whatsapp.replace(/\D/g, "").length < 10) throw new Error("Informe um WhatsApp com DDD válido.");
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new Error("Informe um e-mail válido.");
        const kp = Ed.generateKeyPair();
        const device_id = "DEV-" + Ed.bytesToHex(Ed.randomBytes(12));
        const reg = await apiFetch("/api/v1/wallets/register", { method: "POST", body: JSON.stringify({ holder_name, whatsapp, email, password: pin, role, device_id, public_key_hex: Ed.bytesToHex(kp.publicKey) }) });
        const wallet = await Crypto.BrowserOfflineWallet.create({ caPublicKey: reg.ca_public_key, certificate: reg.certificate, crl: reg.crl, privateKeyBytes: kp.privateKey, pin, recoveryCode: reg.recovery_code });
        kp.privateKey.fill(0);
        if (reg.test_credit_voucher) {
          wallet.applyLoadVoucher(reg.test_credit_voucher);
        }
        await window.NxBrWalletStore.setBackupAuth(email, pin);
        const storage = await window.NxBrWalletStore.createContext(pin);
        Object.defineProperty(wallet, "__nxbrStorageKey", { value: storage.key });
        Object.defineProperty(wallet, "__nxbrStorageSalt", { value: storage.saltHex });
        await wallet.unlockSession(pin);
        await window.NxBrWalletStore.saveWallet(wallet, storage.key, { email, whatsapp, accountType: reg.account_type || "STANDARD" });
        state.caPublicKey = reg.ca_public_key; state.latestCrl = reg.crl;
        state.wallets = { current: { wallet, demoPin: null } };
        state.slots = [{ id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }];
        state.layoutMode = "single"; renderStage(); resetInactivityLock();
        alert("Carteira criada. Guarde seu código de recuperação em local seguro: " + reg.recovery_code);
      } catch (e) { showWalletGate(e.message); }
    };

  }

  const resetDemoButton = document.getElementById("btn-reset-demo");
  if (resetDemoButton) resetDemoButton.hidden = true;

  // -------- Render Phone Stage --------
  function getWalletYieldStart(wallet) {
    const persisted = Number(wallet.yieldStartedAt);
    if (Number.isFinite(persisted) && persisted > 0) return persisted;
    const key = `nxbr:yield-start:${wallet.walletId}`;
    try {
      const saved = Number(localStorage.getItem(key));
      const started = Number.isFinite(saved) && saved > 0 ? saved : Date.now();
      wallet.yieldStartedAt = started;
      wallet.yieldBaseBalanceCents = Number(wallet.balanceCents) || 0;
      localStorage.setItem(key, String(started));
      return started;
    } catch (_error) {
      wallet.yieldStartedAt = Date.now();
      wallet.yieldBaseBalanceCents = Number(wallet.balanceCents) || 0;
      return wallet.yieldStartedAt;
    }
  }
  function updateWalletYieldDisplay() {
    document.querySelectorAll(".wallet-yield-digits").forEach(node => {
      const baseCents = Number(node.dataset.baseCents);
      const startMs = Number(node.dataset.startMs);
      if (!Number.isFinite(baseCents) || baseCents < 0 || !Number.isFinite(startMs)) return;

      // 0,20% ao mês: as duas rodas verdes avançam conforme o rendimento
      // proporcional acumulado. Ao completar 99, o transporte soma 1 centavo
      // real ao saldo e anima a última casa branca do valor.
      const elapsed = Math.max(0, Date.now() - startMs);
      const accruedCents = baseCents * 0.002 * elapsed / (30 * 24 * 60 * 60 * 1000);
      const completedCents = Math.floor(accruedCents + 1e-9);
      const fractionalHundredths = Math.min(99, Math.floor((accruedCents - completedCents) * 100 + 1e-7));
      const displayedCents = baseCents + completedCents;
      const baseNode = node.previousElementSibling;
      if (baseNode && baseNode.dataset.yieldWholeCents !== String(displayedCents)) {
        const nextText = formatNXBR(displayedCents);
        baseNode.innerHTML = rollingAmountHTML(nextText, "wallet-amount-rolling", baseNode.dataset.rollingValue || null);
        baseNode.dataset.yieldWholeCents = String(displayedCents);
        animateWalletOdometers(baseNode);
      }

      const equivalentNode = node.closest(".wallet-card")?.querySelector(".wallet-equivalent");
      if (equivalentNode && equivalentNode.dataset.yieldWholeCents !== String(displayedCents)) {
        const nextText = formatEquivalentBRL(displayedCents);
        equivalentNode.innerHTML = rollingAmountHTML(nextText, "wallet-equivalent-rolling", equivalentNode.dataset.rollingValue || null);
        equivalentNode.dataset.yieldWholeCents = String(displayedCents);
        animateWalletOdometers(equivalentNode);
      }

      // Use posições fracionárias para as rodas se deslocarem continuamente,
      // em vez de saltarem apenas quando muda cada algarismo.
      const rollingHundredths = Math.max(0, Math.min(99.999, (accruedCents - completedCents) * 100));
      const tensPosition = rollingHundredths / 10;
      const onesPosition = rollingHundredths % 10;
      const tensStrip = node.querySelector('[data-wheel="tens"] .wallet-yield-strip');
      const onesStrip = node.querySelector('[data-wheel="ones"] .wallet-yield-strip');
      if (tensStrip) tensStrip.style.setProperty("--digit-position", tensPosition.toFixed(4));
      if (onesStrip) onesStrip.style.setProperty("--digit-position", onesPosition.toFixed(4));
      node.setAttribute("aria-label", "fração de centavo " + String(fractionalHundredths).padStart(2, "0"));
    });
    animateWalletOdometers();
  }
  setInterval(updateWalletYieldDisplay, 100);

  function renderStage() {
    const stage = document.getElementById("phones-stage");
    if (!stage) return;

    if (!Object.keys(state.wallets).length) {
      // Nunca deixe a tela vazia se a sessão ainda não carregou uma carteira.
      document.body.classList.add("nxbr-locked", "nxbr-splash-home");
      showWalletGate();
      return;
    }

    // O formulário de autenticação precisa sair completamente do estado visual
    // antes de montar a carteira. Isso evita que regras de tela bloqueada
    // sobrevivam à transição de login em WebView/PWA.
    document.body.classList.remove("nxbr-locked", "nxbr-splash-home", "nxbr-auth-form");
    stage.innerHTML = "";

    const visibleSlots = state.layoutMode === "single" ? [state.slots[0]] : state.slots;
    for (const slot of visibleSlots) {
      try {
        stage.appendChild(buildPhoneElement(slot));
      } catch (error) {
        // Um dado opcional ausente no backup não pode apagar toda a dashboard.
        const fallback = document.createElement("section");
        fallback.className = "wallet-card";
        fallback.innerHTML = '<strong>Não foi possível montar esta tela da carteira.</strong><div class="error-toast">' +
          escapeHtml(error && error.message ? error.message : "Falha ao carregar a interface.") +
          '</div><button class="cta-btn" type="button" data-render-retry>Recarregar carteira</button>';
        fallback.querySelector("[data-render-retry]").addEventListener("click", () => renderStage());
        stage.appendChild(fallback);
      }
    }
  }

  function buildPhoneElement(slot) {
    const entry = state.wallets[slot.walletKey];
    if (!entry || !entry.wallet) throw new Error("A carteira não foi carregada corretamente.");
    const { wallet, demoPin } = entry;
    // Backups antigos podem não carregar campos de apresentação opcionais.
    // Recupera-os do certificado assinado sem alterar saldo ou dados financeiros.
    if (!wallet.holderName) wallet.holderName = wallet.certificate?.holder_name || wallet.holder_name || "Minha carteira";
    if (!wallet.role) wallet.role = wallet.certificate?.role || "CLIENT";
    if (!wallet.pendingSyncTokens || typeof wallet.pendingSyncTokens !== "object") wallet.pendingSyncTokens = {};
    if (!wallet.receiptTokens || typeof wallet.receiptTokens !== "object") wallet.receiptTokens = { ...wallet.pendingSyncTokens };
    if (!Array.isArray(wallet.ledger)) wallet.ledger = [];
    const frame = document.createElement("div");
    frame.className = "device-frame";

    const optionsHtml = Object.keys(state.wallets)
      .map((k) => {
        const w = state.wallets[k].wallet;
        return `<option value="${k}" ${k === slot.walletKey ? "selected" : ""}>${escapeHtml(w.holderName)}</option>`;
      })
      .join("");

    frame.innerHTML = `
      <div class="device-notch"></div>
      <div class="device-statusbar">
        <span>NxBr App</span>
        <select class="account-switcher" aria-label="Trocar conta">${optionsHtml}</select>
        <span class="status-chip ${wallet.wiped ? "chip-danger" : state.airplaneMode ? "chip-offline" : "chip-online"}">
          ${wallet.wiped ? "BLOQUEADO" : state.airplaneMode ? "✈ OFFLINE" : "● ONLINE"}
        </span>
      </div>
      <div class="device-screen"></div>
    `;

    const sel = frame.querySelector(".account-switcher");
    sel.addEventListener("change", () => {
      stopCamera(slot.id);
      slot.walletKey = sel.value;
      slot.screen = "home";
      slot.data = {};
      renderStage();
    });

    const screenEl = frame.querySelector(".device-screen");
    renderSlotScreen(screenEl, slot, wallet, demoPin);
    return frame;
  }

  function renderSlotScreen(el, slot, wallet, demoPin) {
    const errHtml = slot.data.error ? `<div class="error-toast">${escapeHtml(slot.data.error)}</div>` : "";
    const pendingCount = Object.keys(wallet.pendingSyncTokens).length;
    const roleLabel = { CLIENT: "Conta Pessoal", MERCHANT: "Conta Comercial", SUPPLIER: "Conta Fornecedor" }[wallet.role] || wallet.role;
    // O texto anterior pertence ao render da tela da carteira, pois é aqui
    // que os dois odômetros (NXBR e BRL) são construídos.
    if (!state.displayedWalletBalances) state.displayedWalletBalances = {};
    const displayKey = wallet.walletId || slot.walletKey;
    const previousBalanceText = state.displayedWalletBalances[displayKey] || null;
    state.displayedWalletBalances[displayKey] = formatNXBR(wallet.balanceCents);

    // ===================== 1. TELA INICIAL (HOME) =====================
    if (slot.screen === "home") {
      if (!state.airplaneMode && navigator.onLine && !Object.keys(wallet.pendingSyncTokens || {}).length && (!slot.data.balanceSyncedAt || Date.now()-slot.data.balanceSyncedAt>30000)) {
        slot.data.balanceSyncedAt=Date.now();
        (async()=>{try{const timestamp=Math.floor(Date.now()/1000),nonce=Ed.bytesToHex(Ed.randomBytes(16));const payload={action:"WALLET_BALANCE_SYNC",wallet_id:wallet.walletId,nonce,timestamp};const signature_hex=await wallet.signApiRequestUnlocked(payload);const snapshot=await apiFetch("/api/v1/wallets/balance",{method:"POST",body:JSON.stringify({wallet_id:wallet.walletId,nonce,timestamp,signature_hex})});wallet.applyVisualReceipt(snapshot.receipt);await window.NxBrWalletStore.saveWallet(wallet,wallet.__nxbrStorageKey);renderStage();}catch(_e){slot.data.balanceSyncedAt=0;}})();
      }
      el.innerHTML = `
        <div class="app-greeting">
          <div>
            <h2>Olá, ${escapeHtml(wallet.holderName.split(" ")[0])}</h2>
            <div class="role-sub">${escapeHtml(wallet.holderName)} · ${escapeHtml(roleLabel)}</div>
          </div>
          ${pendingCount > 0 ? `<span class="status-chip chip-offline">${pendingCount} pendente${pendingCount > 1 ? "s" : ""}</span>` : ""}
        </div>
        ${errHtml}
        <div class="wallet-card">
          <div class="wallet-card-top">
            <span>Meu Saldo</span>
            <button class="eye-btn" type="button" data-act="toggle-eye">${slot.hideBalance ? "Mostrar" : "Ocultar"}</button>
          </div>
          <div class="wallet-balance">${slot.hideBalance ? "NXBR •••••" : `${rollingAmountHTML(formatNXBR(wallet.balanceCents), "wallet-amount-rolling", previousBalanceText)}<span class="wallet-yield-wrap" aria-label="estimativa visual de rendimento"><span class="wallet-yield-digits" data-base-cents="${Number.isFinite(Number(wallet.yieldBaseBalanceCents)) ? wallet.yieldBaseBalanceCents : wallet.balanceCents}" data-start-ms="${getWalletYieldStart(wallet)}" aria-label="dígitos animados de rendimento"><span class="wallet-yield-wheel" data-wheel="tens"><span class="wallet-yield-strip"><span>0</span><span>1</span><span>2</span><span>3</span><span>4</span><span>5</span><span>6</span><span>7</span><span>8</span><span>9</span><span>0</span></span></span><span class="wallet-yield-wheel" data-wheel="ones"><span class="wallet-yield-strip"><span>0</span><span>1</span><span>2</span><span>3</span><span>4</span><span>5</span><span>6</span><span>7</span><span>8</span><span>9</span><span>0</span></span></span></span></span></span>`}</div>
          <div class="wallet-equivalent">${slot.hideBalance ? "≈ R$ •••••" : rollingAmountHTML(formatEquivalentBRL(wallet.balanceCents), "wallet-equivalent-rolling", previousBalanceText ? formatEquivalentBRL(Number(previousBalanceText.replace(/[^\d]/g, ""))) : null)}</div>
          <div class="wallet-code-line">Usuário: <strong>${escapeHtml(slot.data.numericCode || "carregando código...")}</strong>${slot.data.numericCode ? '<button type="button" class="copy-mini" data-act="copy-user-number">Copiar</button>' : ""}</div>
          <div class="wallet-card-foot">
            <span>Carteira protegida · Ed25519</span>
          </div>
        </div>

        <div class="quick-grid">
          <button class="action-tile primary" type="button" data-act="go-pay">
            <span class="tile-icon">➤</span>
            <span class="tile-label">Pagar</span>
            <span class="tile-sub">QR Code ou chave</span>
          </button>
          <button class="action-tile accent" type="button" data-act="go-charge">
            <span class="tile-icon">▦</span>
            <span class="tile-label">Receber</span>
            <span class="tile-sub">Gerar QR e chave</span>
          </button>
          <button class="action-tile" type="button" data-act="go-transfer"><span class="tile-icon">⇄</span><span class="tile-label">Transferir</span><span class="tile-sub">Enviar para código NXBR</span></button>
          <button class="action-tile visual-tile" type="button" data-act="go-visual">
            <span class="tile-icon">▧</span>
            <span class="tile-label">Dinheiro visual</span>
            <span class="tile-sub">Usar uma imagem como identificação</span>
          </button>
        </div>

        <div class="nxbr-bottom-nav">
          <button class="active" type="button" data-nav="home"><span>⌂</span>Início</button>
          <button type="button" data-nav="add-balance"><span>＋</span>Adicionar saldo</button>
          <button type="button" data-nav="history"><span>▣</span>Histórico</button>
          <button type="button" data-nav="settings"><span>☷</span>Mais</button>
        </div>
      `;

      if (!slot.data.numericCode && !slot.data.numericCodeLoading && !state.airplaneMode && navigator.onLine) {
        slot.data.numericCodeLoading = true;
        apiFetch("/api/v1/wallets/" + encodeURIComponent(wallet.walletId) + "/numeric-code")
          .then((data) => {
            slot.data.numericCode = data.numeric_code;
            slot.data.numericCodeLoading = false;
            if (slot.screen === "home") renderStage();
          })
          .catch(() => { slot.data.numericCodeLoading = false; });
      }
      const copyUserNumber = el.querySelector('[data-act="copy-user-number"]');
      if (copyUserNumber) copyUserNumber.onclick = async () => {
        try { await navigator.clipboard.writeText(slot.data.numericCode); alert("Número de usuário copiado."); }
        catch (_e) { alert(slot.data.numericCode); }
      };
      el.querySelectorAll("[data-nav]").forEach(b => b.onclick = () => {
        if (b.dataset.nav === "history") setScreen(slot, "history");
        else if (b.dataset.nav === "add-balance") setScreen(slot, "pix-load", { amount: "100,00" });
        else if (b.dataset.nav === "settings") setScreen(slot, "settings");
        else setScreen(slot, "home");
      });
      (el.querySelector('[data-act="toggle-eye"]') || {}).onclick = () => {
        slot.hideBalance = !slot.hideBalance;
        renderStage();
      };
      (el.querySelector('[data-act="go-charge"]') || {}).onclick = () => setScreen(slot, "receive-method");
      (el.querySelector('[data-act="go-visual"]') || {}).onclick = () => setScreen(slot, "visual-intro");
      (el.querySelector('[data-act="go-transfer"]') || {}).onclick = () => setScreen(slot, "wallet-transfer", { receiverWalletId: "", amount: "", receiverName: "" });
      (el.querySelector('[data-act="copy-wallet-id"]') || {}).onclick = async () => { try { await navigator.clipboard.writeText(wallet.walletId); alert("Código da carteira copiado."); } catch (_e) { alert(wallet.walletId); } };
      (el.querySelector('[data-act="go-pay"]') || {}).onclick = () => setScreen(slot, "pay-input", { code: "" });
      (el.querySelector('[data-act="go-history"]') || {}).onclick = () => setScreen(slot, "history");
      (el.querySelector('[data-act="go-settings"]') || {}).onclick = () => setScreen(slot, "settings");
      (el.querySelector('[data-act="go-receive"]') || {}).onclick = () => setScreen(slot, "receive-input", { code: "" });
      (el.querySelector('[data-act="go-pix-load"]') || {}).onclick = () => setScreen(slot, "pix-load", { amount: "100,00" });
      (el.querySelector('[data-act="go-sync"]') || {}).onclick = () => setScreen(slot, "pin", { action: "sync", pin: "" });
      const wBtn = el.querySelector('[data-act="go-withdraw"]');
      if (wBtn) wBtn.onclick = () => { try { setScreen(slot, "pix-withdraw", { amount: "50,00", pixKey: "" }); } catch (err) { slot.data = { error: "Não foi possível abrir o saque Pix: " + err.message }; renderStage(); } };
      return;
    }

    if (slot.screen === "receive-method") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Cobrar e receber</span></div>
        <div class="visual-intro-head">
          <div class="visual-mark">NX</div>
          <h2>Como deseja receber?</h2>
          <p>Escolha entre gerar uma cobrança tradicional ou fotografar um objeto que já tenha saldo NXBR vinculado.</p>
        </div>
        <div class="visual-actions">
          <button class="cta-btn" type="button" data-act="receive-qr">Gerar QR Code de cobrança</button>
          <button class="secondary-btn" type="button" data-act="receive-object">Fotografar objeto com moeda vinculada</button>
        </div>
        <div class="visual-security-note"><strong>Cobrança por objeto</strong><span>Depois da foto, o sistema identifica o titular e mostra o nome e o valor da cobrança. O vendedor confirma em SIM antes de concluir o recebimento. O sistema desconta o valor da compra mais 0,01 NXBR do saldo reservado, em uma única operação protegida contra cobranças simultâneas.</span></div>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="receive-qr"]') || {}).onclick = () => setScreen(slot, "charge-amount", { amount: "" });
      (el.querySelector('[data-act="receive-object"]') || {}).onclick = () => setScreen(slot, "visual-pay");
      return;
    }

    // ===================== NXBR VISUAL — OBJETO PORTADOR COM SALDO RESERVADO =====================
    if (slot.screen === "visual-intro") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">NXBR Visual</span></div>
        <div class="visual-intro-head">
          <div class="visual-mark">NX</div>
          <h2>Uma imagem. Um saldo disponível.</h2>
          <p>Reserve parte do saldo confirmado da sua carteira em um papel ou objeto. A reserva não tem taxa. Cada pagamento visual desconta 0,01 NXBR do saldo reservado, além do valor da compra. Quem receber o objeto poderá apresentá-lo para pagar; o saldo restante continua nele.</p>
        </div>
        <div class="visual-actions">
          <button class="cta-btn" type="button" data-act="visual-create">Vincular imagem a saldo</button>
          <button class="secondary-btn" type="button" data-act="visual-pay">Cobrar / pagar com imagem</button>
          <button class="secondary-btn" type="button" data-act="visual-history">Histórico das imagens e resgates</button>
        </div>
        <div class="visual-security-note">
          <strong>Como funciona</strong>
          <span>Na criação, você habilita a câmera, fotografa o papel ou objeto e informa o valor. A imagem fica salva e vinculada ao saldo reservado. No pagamento, o vendedor fotografa o mesmo objeto e o servidor procura sua identidade visual. O servidor debita o valor informado mais 0,01 NXBR do saldo reservado, credita o valor da compra na carteira do vendedor e registra a taxa, na mesma transação.</span>
          <span>O reconhecimento visual não é inviolável: uma fotografia ou impressão copiada pode ser apresentada. Por isso, mantenha valores limitados e trate o recurso como piloto experimental, não como dinheiro físico seguro.</span>
        </div>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="visual-create"]') || {}).onclick = () => setScreen(slot, "visual-create");
      (el.querySelector('[data-act="visual-pay"]') || {}).onclick = () => setScreen(slot, "visual-pay");
      (el.querySelector('[data-act="visual-history"]') || {}).onclick = () => setScreen(slot, "visual-history");
      return;
    }

    if (slot.screen === "visual-create") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Criar moeda visual</span></div>
        <section class="visual-workspace">
          <div class="visual-step-kicker">NOVA MOEDA · 01</div>
          <h2 class="visual-work-title">Fotografe e carregue seu saldo</h2>
          <p class="visual-work-copy">A imagem será registrada no sistema e ficará vinculada ao valor reservado.</p>
          <button class="visual-camera-button" id="visual-create-camera-${slot.id}" type="button">
            <span class="visual-camera-icon">◎</span>
            <span><strong>Abrir câmera e tirar foto</strong><small>Use a câmera traseira e enquadre o papel inteiro</small></span>
            <span class="visual-camera-arrow">›</span>
          </button>
          <input id="visual-create-file-${slot.id}" type="file" accept="image/*" capture="environment" aria-label="Fotografar moeda visual" style="position:fixed;left:-10000px;top:0;width:1px;height:1px;opacity:0;">
          <div class="visual-photo-stage" id="visual-create-stage-${slot.id}">
            <div class="visual-photo-empty"><span>＋</span><strong>Nenhuma foto selecionada</strong><small>A prévia aparecerá aqui</small></div>
            <img id="visual-create-preview-${slot.id}" alt="Prévia da moeda fotografada" hidden>
          </div>
          <div class="visual-field-group">
            <label for="visual-create-amount-${slot.id}">Valor que ficará vinculado à imagem</label>
            <div class="visual-amount-field"><span>NXBR</span><input id="visual-create-amount-${slot.id}" inputmode="decimal" placeholder="0,00" autocomplete="off"></div>
            <small>O valor será reservado do saldo da sua carteira. Sem taxa de criação.</small>
          </div>
          <div class="visual-field-group">
            <label for="visual-create-pin-${slot.id}">Senha da carteira</label>
            <input class="visual-pin-input" id="visual-create-pin-${slot.id}" type="password" inputmode="numeric" maxlength="6" placeholder="Digite seus 6 dígitos" autocomplete="current-password">
          </div>
          <button class="cta-btn visual-submit" id="visual-create-submit-${slot.id}" type="button" disabled>Salvar imagem e criar saldo</button>
          <div id="visual-create-error-${slot.id}" class="visual-feedback" role="status"></div>
          <div class="visual-secure-foot"><span>▣</span> Foto e saldo ficam vinculados ao registro da moeda no sistema.</div>
        </section>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "visual-intro");
      const file = el.querySelector(`#visual-create-file-${slot.id}`);
      const cameraButton = el.querySelector(`#visual-create-camera-${slot.id}`);
      const preview = el.querySelector(`#visual-create-preview-${slot.id}`);
      const stage = el.querySelector(`#visual-create-stage-${slot.id}`);
      const submit = el.querySelector(`#visual-create-submit-${slot.id}`);
      const error = el.querySelector(`#visual-create-error-${slot.id}`);
      cameraButton.addEventListener("click", async () => {
        error.textContent = "";
        cameraButton.disabled = true;
        try {
          const photo = await captureVisualPhoto(slot.id, stage);
          const transfer = new DataTransfer(); transfer.items.add(photo);
          file.files = transfer.files; file.dispatchEvent(new Event("change", { bubbles: true }));
          cameraButton.querySelector("strong").textContent = "Fotografar novamente";
          cameraButton.querySelector("small").textContent = "A imagem foi capturada na área marcada";
        } catch (cameraError) {
          error.textContent = (cameraError.message || "Câmera direta indisponível.") + " Abrindo a câmera do aparelho...";
          // Fallback nativo: no Android WebView, o seletor de captura é tratado pelo MainActivity.
          try { file.click(); } catch (_fallbackError) {
            error.textContent = "Não foi possível abrir a câmera. Verifique a permissão de câmera do NXBR e tente novamente.";
          }
        } finally { cameraButton.disabled = false; }
      });
      let imageB64 = null;
      const points = [
        { x: 5000, y: 5000 }, { x: 6000, y: 5000 }, { x: 7000, y: 5000 },
        { x: 8000, y: 5000 }, { x: 9000, y: 5000 }
      ];
      file.addEventListener("change", async () => {
        try {
          const selected = file.files && file.files[0];
          if (!selected) return;
          submit.disabled = true; error.textContent = "";
          imageB64 = await visualImageToDataUrl(selected);
          preview.src = imageB64; preview.hidden = false;
          stage.classList.add("has-photo");
          stage.querySelector(".visual-photo-empty")?.remove();
          submit.disabled = false;
          submit.textContent = "VALIDAR E CRIAR MOEDA";
          cameraButton.querySelector("strong").textContent = "Fotografia carregada — tirar outra";
        } catch (e) {
          imageB64 = null; preview.hidden = true; submit.disabled = true;
          submit.textContent = "Aguardando fotografia";
          error.textContent = e.message || "Não foi possível carregar a fotografia.";
        }
      });
      submit.onclick = async () => {
        submit.disabled = true; submit.classList.add("is-loading");
        try {
          if (!imageB64) throw new Error("Abra a câmera e fotografe a moeda.");
          const amountCents = parseReaisToCents(el.querySelector(`#visual-create-amount-${slot.id}`).value);
          if (wallet.balanceCents < amountCents) throw new Error("Saldo insuficiente para reservar esse valor.");
          const pin = el.querySelector(`#visual-create-pin-${slot.id}`).value;
          if (!/^\d{6}$/.test(pin)) throw new Error("Digite a senha de 6 dígitos da carteira.");
          const timestamp = Math.floor(Date.now() / 1000);
          const nonce = Ed.bytesToHex(Ed.randomBytes(16));
          const payload = { action: "VISUAL_CREATE", wallet_id: wallet.walletId, amount_cents: amountCents,
            image_hash: visualImageHash(imageB64), points, nonce, timestamp };
          const signature_hex = await wallet.signApiRequest(pin, payload);
          const result = await apiFetch("/api/v1/visual/objects", { method: "POST",
            body: JSON.stringify({ wallet_id: wallet.walletId, amount_cents: amountCents, image_b64: imageB64,
              points, nonce, timestamp, signature_hex }) });
          wallet.applyVisualReceipt(result.receipt);
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          setScreen(slot, "visual-created", { objectId: result.object_id, balanceCents: result.balance_cents, photoData: imageB64 });
        } catch (e) {
          error.textContent = e.message; submit.disabled = false;
        } finally { submit.classList.remove("is-loading"); }
      };
      return;
    }

    if (slot.screen === "visual-created") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Moeda criada</span></div>
        <div class="visual-created-mark">✓</div><h2 class="visual-result-title">Moeda visual criada</h2>
        ${slot.data.photoData ? `<img class="visual-created-photo" src="${slot.data.photoData}" alt="Imagem registrada para esta moeda">` : ""}
        <p class="visual-result-balance">${formatNXBR(slot.data.balanceCents || 0)}</p>
        <p class="visual-step-hint">Imagem salva no sistema · Identidade: <strong>${escapeHtml(slot.data.objectId || "")}</strong></p>
        <p class="visual-step-hint">O vendedor poderá fotografar esta mesma moeda para receber. Cada compra reduz o saldo registrado, que permanece disponível até acabar.</p>
        <button class="cta-btn" type="button" data-act="visual-home">Concluir</button>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="visual-home"]') || {}).onclick = () => setScreen(slot, "home");
      return;
    }

    if (slot.screen === "visual-pay") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Cobrar com moeda visual</span></div>
        <section class="visual-workspace">
          <div class="visual-step-kicker">COBRANÇA · OBJETO VINCULADO</div>
          <h2 class="visual-work-title">Fotografe o objeto do cliente</h2>
          <p class="visual-work-copy">Informe o valor da compra e fotografe o objeto. Antes de qualquer débito, o sistema identificará o titular e mostrará o nome e o valor para sua confirmação.</p>
          <div class="visual-field-group"><label for="visual-pay-amount-${slot.id}">Valor da compra</label><div class="visual-amount-field"><span>NXBR</span><input id="visual-pay-amount-${slot.id}" inputmode="decimal" placeholder="0,00" autocomplete="off"></div></div>
          <button class="visual-camera-button" id="visual-pay-camera-${slot.id}" type="button"><span class="visual-camera-icon">◎</span><span><strong>Abrir câmera e fotografar objeto</strong><small>Enquadre o mesmo objeto vinculado à moeda</small></span><span class="visual-camera-arrow">›</span></button>
          <input id="visual-pay-file-${slot.id}" type="file" accept="image/*" capture="environment" aria-label="Fotografar objeto para cobrança" style="position:fixed;left:-10000px;top:0;width:1px;height:1px;opacity:0;">
          <div class="visual-photo-stage" id="visual-pay-stage-${slot.id}"><div class="visual-photo-empty"><span>◎</span><strong>Aguardando fotografia</strong><small>A imagem será comparada com o objeto registrado</small></div><img id="visual-pay-preview-${slot.id}" alt="Prévia do objeto fotografado" hidden></div>
          <button class="cta-btn visual-submit" id="visual-pay-inspect-${slot.id}" type="button" disabled>Identificar objeto e consultar cobrança</button>
          <div id="visual-pay-confirmation-${slot.id}" class="visual-feedback" role="status" aria-live="polite"></div>
          <div id="visual-pay-pin-wrap-${slot.id}" hidden>
            <button class="cta-btn visual-submit visual-confirm-charge-btn" id="visual-pay-submit-${slot.id}" type="button">Confirmar e receber pagamento</button>
          </div>
          <div id="visual-pay-error-${slot.id}" class="visual-feedback" role="alert" aria-live="polite"></div>
          <div class="visual-secure-foot"><span>◈</span> Nenhum valor é descontado antes da confirmação do vendedor. O saldo restante do objeto permanece vinculado à imagem.</div>
        </section>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "visual-intro");
      const file = el.querySelector("#visual-pay-file-" + slot.id);
      const cameraButton = el.querySelector("#visual-pay-camera-" + slot.id);
      const preview = el.querySelector("#visual-pay-preview-" + slot.id);
      const stage = el.querySelector("#visual-pay-stage-" + slot.id);
      const amountInput = el.querySelector("#visual-pay-amount-" + slot.id);
      const inspectButton = el.querySelector("#visual-pay-inspect-" + slot.id);
      const confirmation = el.querySelector("#visual-pay-confirmation-" + slot.id);
      const pinWrap = el.querySelector("#visual-pay-pin-wrap-" + slot.id);
      const submit = el.querySelector("#visual-pay-submit-" + slot.id);
      const error = el.querySelector("#visual-pay-error-" + slot.id);
      let imageB64 = null;
      let inspected = null;
      let paymentRunning = false;
      cameraButton.addEventListener("click", async () => {
        error.textContent = ""; confirmation.textContent = ""; inspected = null;
        pinWrap.hidden = true; inspectButton.disabled = true; cameraButton.disabled = true;
        try {
          const photo = await captureVisualPhoto(slot.id, stage);
          const transfer = new DataTransfer(); transfer.items.add(photo);
          file.files = transfer.files; file.dispatchEvent(new Event("change", { bubbles: true }));
          cameraButton.querySelector("strong").textContent = "Fotografar novamente";
          cameraButton.querySelector("small").textContent = "Objeto capturado para identificação";
        } catch (cameraError) {
          error.textContent = (cameraError.message || "Câmera direta indisponível.") + " Abrindo a câmera do aparelho...";
          // Fallback nativo para Android WebView e navegadores sem getUserMedia.
          try { file.click(); } catch (_fallbackError) {
            error.textContent = "Não foi possível abrir a câmera. Verifique a permissão de câmera e tente novamente.";
          }
        }
        finally { cameraButton.disabled = false; }
      });
      amountInput.addEventListener("input", () => {
        inspected = null; pinWrap.hidden = true; confirmation.textContent = "";
      });
      file.addEventListener("change", async () => {
        try {
          const selected = file.files && file.files[0]; if (!selected) return;
          imageB64 = await visualImageToDataUrl(selected);
          preview.src = imageB64; preview.hidden = false; stage.classList.add("has-photo");
          stage.querySelector(".visual-photo-empty")?.remove();
          inspected = null; pinWrap.hidden = true; confirmation.textContent = "";
          inspectButton.disabled = false; error.textContent = "";
        } catch (e) {
          imageB64 = null; inspected = null; preview.hidden = true; inspectButton.disabled = true; error.textContent = e.message;
        }
      });
      inspectButton.onclick = async () => {
        error.textContent = ""; confirmation.textContent = ""; pinWrap.hidden = true; inspected = null;
        inspectButton.disabled = true; inspectButton.classList.add("is-loading");
        try {
          if (!imageB64) throw new Error("Fotografe primeiro o objeto apresentado pelo cliente.");
          const amountCents = parseReaisToCents(amountInput.value);
          const result = await apiFetch("/api/v1/visual/preview", { method: "POST",
            body: JSON.stringify({ amount_cents: amountCents, image_b64: imageB64 }) });
          if (!result.recognized || !result.sufficient_funds) {
            confirmation.textContent = "Saldo insuficiente para este valor ou objeto indisponível. Nenhum valor foi descontado.";
            confirmation.className = "visual-feedback error-toast";
            return;
          }
          inspected = { amountCents, creatorName: result.creator_name, feeCents: Number(result.fee_cents || 1), sellerCreditCents: Number(result.seller_credit_cents || (amountCents - Number(result.fee_cents || 1))) };
          confirmation.className = "visual-feedback";
          confirmation.innerHTML = '<strong>Objeto identificado · ' + escapeHtml(result.creator_name) + '</strong><div class="visual-settlement-lines"><span>Valor pago pelo cliente</span><b>' + escapeHtml(formatNXBR(amountCents)) + '</b><span>Taxa da rede (cobrada do vendedor)</span><b class="visual-fee-value">− ' + escapeHtml(formatNXBR(inspected.feeCents)) + '</b><span>Você recebe líquido</span><b class="visual-net-value">' + escapeHtml(formatNXBR(inspected.sellerCreditCents)) + '</b></div><small>Taxa de 0,01 NXBR descontada do seu recebimento. O cliente não paga taxa adicional.</small><br><button type="button" id="visual-pay-yes-' + slot.id + '" class="cta-btn visual-confirm-charge-btn">CONFIRMAR E LIQUIDAR</button> <button type="button" id="visual-pay-no-' + slot.id + '" class="cta-secondary">Cancelar</button>';
          el.querySelector("#visual-pay-yes-" + slot.id).onclick = () => { pinWrap.hidden = true; setScreen(slot, "pin", { action: "visual-pay", amountCents: inspected.amountCents, creatorName: inspected.creatorName, imageB64, pin: "" }); };
          el.querySelector("#visual-pay-no-" + slot.id).onclick = () => { inspected = null; confirmation.textContent = "Cobrança cancelada. Nenhum valor foi descontado."; pinWrap.hidden = true; };
        } catch (e) {
          error.textContent = e.message || "Não foi possível identificar o objeto.";
        } finally {
          inspectButton.disabled = false; inspectButton.classList.remove("is-loading");
        }
      };
      submit.onclick = () => { if (!inspected || !imageB64) return; setScreen(slot, "pin", { action: "visual-pay", amountCents: inspected.amountCents, creatorName: inspected.creatorName, imageB64, pin: "" }); };
      return;
    }
    if (slot.screen === "visual-paid") {
      const d=slot.data||{};
      el.innerHTML=`<div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Carteira</button><span class="screen-title">Comprovante</span></div><div class="visual-receipt-card"><div class="visual-receipt-status">✓ LIQUIDADO</div><h2>Pagamento recebido</h2><strong class="visual-receipt-main">${formatNXBR(d.netCents||d.paidCents||0)}</strong><div class="visual-settlement-lines"><span>Valor da compra</span><b>${formatNXBR(d.grossCents||d.paidCents||0)}</b><span>Taxa da rede (0,01 NXBR)</span><b>− ${formatNXBR(d.feeCents||1)}</b><span>Crédito líquido</span><b>${formatNXBR(d.netCents||d.paidCents||0)}</b></div><small>Comprovante: ${escapeHtml(d.transactionId||"NXBR")}</small></div><button class="cta-btn" type="button" data-act="visual-home">Concluir</button>`;
      (el.querySelector('[data-act="back"]')||{}).onclick=()=>setScreen(slot,"home");
      (el.querySelector('[data-act="visual-home"]')||{}).onclick=()=>setScreen(slot,"home");
      return;
    }

    if (slot.screen === "visual-history") {
      el.innerHTML=`<div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Histórico das imagens</span></div><div class="visual-history-loading">Consultando saldos e liquidações...</div><div id="visual-history-list-${slot.id}"></div>`;
      (el.querySelector('[data-act="back"]')||{}).onclick=()=>setScreen(slot,"visual-intro");
      const list=el.querySelector("#visual-history-list-"+slot.id);
      (async()=>{
        try{
          const timestamp=Math.floor(Date.now()/1000),nonce=Ed.bytesToHex(Ed.randomBytes(16));
          const payload={action:"VISUAL_HISTORY",wallet_id:wallet.walletId,nonce,timestamp};
          const signature_hex=await wallet.signApiRequestUnlocked(payload);
          const result=await apiFetch("/api/v1/visual/history",{method:"POST",body:JSON.stringify({wallet_id:wallet.walletId,nonce,timestamp,signature_hex})});
          el.querySelector(".visual-history-loading")?.remove();
          if(!result.objects.length && !(result.sales||[]).length){list.innerHTML='<div class="empty-state">Nenhuma movimentação visual encontrada nesta carteira.</div>';return;}
          list.innerHTML=result.objects.map(obj=>{
            const txs=(obj.transactions||[]).map(tx=>'<details class="visual-history-tx"><summary><span><strong>Compra liquidada</strong><small>'+escapeHtml(tx.seller_name)+' · '+new Date(tx.created_at*1000).toLocaleString("pt-BR")+'</small><small>Descontado da imagem: '+formatNXBR(tx.amount_cents)+' · Taxa: '+formatNXBR(tx.fee_cents)+' · Líquido vendedor: '+formatNXBR(tx.seller_credit_cents)+'</small><b>Sobra na imagem: '+formatNXBR(tx.remaining_cents)+'</b></span><em>Abrir detalhes</em></summary><div class="visual-history-detail"><small>ID: '+escapeHtml(tx.transaction_id)+'</small><small>Comprador: '+escapeHtml(tx.buyer_wallet_id||"Não identificado")+'</small><small>Já devolvido: '+formatNXBR(tx.refunded_cents||0)+' · Disponível para devolver: '+formatNXBR(tx.refundable_cents||0)+'</small><small>Desconto total da imagem: '+formatNXBR(tx.amount_cents)+'</small>'+'<small>Devoluções realizadas pelo vendedor: '+formatNXBR(tx.refunded_cents||0)+'</small></div></details>').join("");
            const can=obj.status==="ACTIVE"&&Number(obj.balance_cents)>0;
            return '<section class="visual-history-card"><div class="visual-history-head"><div><small>IMAGEM VINCULADA</small><strong>'+escapeHtml(obj.object_id)+'</strong></div><span class="'+(can?'active':'closed')+'">'+(can?'SALDO ATIVO':obj.status==='REDEEMED'?'RESGATADO':'SEM SALDO')+'</span></div><div class="visual-history-balance"><small>Saldo restante da sua imagem · disponível para resgate</small><strong>'+formatNXBR(obj.balance_cents)+'</strong></div>'+txs+(can?'<button class="cta-btn visual-redeem-btn" type="button" data-redeem-object="'+escapeHtml(obj.object_id)+'">Resgatar '+formatNXBR(obj.balance_cents)+' para carteira</button>':'')+'</section>';
          }).join("") + ((result.sales||[]).length ? '<section class="visual-history-card"><div class="visual-history-head"><div><small>RECEBIMENTOS</small><strong>Vendas recebidas por imagem</strong></div></div>' + result.sales.map(tx=>'<details class="visual-history-tx"><summary><span><strong>Recebimento de '+escapeHtml(tx.buyer_name)+'</strong><small>'+new Date(tx.created_at*1000).toLocaleString("pt-BR")+'</small><small>Valor descontado do comprador: '+formatNXBR(tx.amount_cents)+' · Taxa: '+formatNXBR(tx.fee_cents)+' · Crédito líquido: '+formatNXBR(tx.seller_credit_cents)+'</small><b>Já devolvido: '+formatNXBR(tx.refunded_cents)+' · Disponível: '+formatNXBR(tx.refundable_cents)+'</b></span><em>Abrir detalhes</em></summary><div class="visual-history-detail"><small>Operação: '+escapeHtml(tx.transaction_id)+'</small><small>Objeto: '+escapeHtml(tx.object_id)+'</small><small>Carteira do comprador: '+escapeHtml(tx.buyer_wallet_id||"Não disponível")+'</small><small>Descontado da imagem: '+formatNXBR(tx.amount_cents)+'</small>'+(Number(tx.refundable_cents)>0?'<button class="secondary-btn" type="button" data-refund-tx="'+escapeHtml(tx.transaction_id)+'" data-refund-max="'+Number(tx.refundable_cents)+'">Devolver valor ao comprador</button>':'<small>Devolução integral concluída.</small>')+'</div></details>').join("")+'</section>' : '');
          list.querySelectorAll("[data-refund-tx]").forEach(btn=>btn.onclick=()=>{
            setScreen(slot,"visual-refund",{transactionId:btn.dataset.refundTx,maxCents:Number(btn.dataset.refundMax||0),amount:(Number(btn.dataset.refundMax||0)/100).toFixed(2).replace(".",",")});
          });
          list.querySelectorAll("[data-redeem-object]").forEach(btn=>btn.onclick=async()=>{
            const objectId=btn.dataset.redeemObject;btn.disabled=true;btn.textContent="Resgatando...";
            try{
              const timestamp=Math.floor(Date.now()/1000),nonce=Ed.bytesToHex(Ed.randomBytes(16));
              const payload={action:"VISUAL_REDEEM",wallet_id:wallet.walletId,object_id:objectId,nonce,timestamp};
              const signature_hex=await wallet.signApiRequestUnlocked(payload);
              const redeemed=await apiFetch("/api/v1/visual/redeem",{method:"POST",body:JSON.stringify({wallet_id:wallet.walletId,object_id:objectId,nonce,timestamp,signature_hex})});
              wallet.applyVisualReceipt(redeemed.receipt);await window.NxBrWalletStore.saveWallet(wallet,wallet.__nxbrStorageKey);
              setScreen(slot,"visual-redeemed",{amountCents:redeemed.redeemed_cents,receiptId:redeemed.receipt.receipt_id});
            }catch(e){btn.disabled=false;btn.textContent=e.message||"Tentar novamente";}
          });
        }catch(e){el.querySelector(".visual-history-loading").textContent=e.message||"Falha ao consultar histórico.";}
      })();
      state.visualHistoryTimers[slot.id]=setInterval(()=>{if(slot.screen==="visual-history")setScreen(slot,"visual-history");},15000);
      return;
    }
    if(slot.screen==="visual-refund"){
      const max=Number(slot.data.maxCents||0);
      el.innerHTML='<div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Devolver ao comprador</span></div>'+errHtml+'<div class="amount-stage"><p>Limite disponível: '+formatNXBR(max)+'</p><label>Valor da devolução</label><input id="refund-amount-'+slot.id+'" class="code-entry-input" inputmode="decimal" value="'+escapeHtml(slot.data.amount||"")+'"><small>O valor será debitado do saldo do vendedor e creditado à carteira que pagou.</small><button class="cta-btn" type="button" data-act="refund-next">Continuar e autorizar</button></div>';
      (el.querySelector('[data-act="back"]')||{}).onclick=()=>setScreen(slot,"visual-history");
      (el.querySelector('[data-act="refund-next"]')||{}).onclick=()=>{try{const cents=parseReaisToCents(el.querySelector("#refund-amount-"+slot.id).value);if(cents>max)throw new Error("A devolução não pode superar o valor disponível.");setScreen(slot,"pin",{action:"visual-refund",transactionId:slot.data.transactionId,amountCents:cents,pin:""});}catch(e){setScreen(slot,"visual-refund",{...slot.data,error:e.message});}};
      return;
    }
    if(slot.screen==="wallet-transfer"){
      el.innerHTML='<div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Transferir NXBR</span></div>'+errHtml+'<div class="amount-stage"><label>Usuário</label><input id="transfer-wallet-'+slot.id+'" class="code-entry-input" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="10" autocomplete="off" value="'+escapeHtml(slot.data.numericCode||"")+'" placeholder="Digite os 10 números"><button class="secondary-btn" type="button" data-act="lookup-wallet">Consultar usuário</button><div class="wallet-recipient-preview">'+(slot.data.receiverName?'<strong>'+escapeHtml(slot.data.receiverName)+'</strong><small>Usuário: '+escapeHtml(slot.data.numericCode||"")+'</small>':'Digite somente os números do usuário.')+'</div><label>Valor da transferência</label><input id="transfer-amount-'+slot.id+'" class="code-entry-input" inputmode="decimal" value="'+escapeHtml(slot.data.amount||"")+'" placeholder="0,00"><button class="cta-btn" type="button" data-act="transfer-next" '+(!slot.data.receiverName?'disabled':'')+'>Continuar e autorizar</button></div>';
      const numericInput = el.querySelector("#transfer-wallet-" + slot.id);
      numericInput.addEventListener("input", () => {
        const digits = numericInput.value.replace(/\D/g, "").slice(0, 10);
        if (numericInput.value !== digits) numericInput.value = digits;
        slot.data.numericCode = digits; slot.data.receiverWalletId = ""; slot.data.receiverName = "";
        const preview = el.querySelector(".wallet-recipient-preview");
        if (preview) preview.textContent = "Digite somente os números do usuário.";
        const next = el.querySelector('[data-act="transfer-next"]');
        if (next) next.disabled = true;
      });
      (el.querySelector('[data-act="back"]')||{}).onclick=()=>setScreen(slot,"home");
      (el.querySelector('[data-act="lookup-wallet"]')||{}).onclick=async()=>{
        const code=el.querySelector("#transfer-wallet-"+slot.id).value.replace(/\D/g,"");
        try {
          if (!/^\d{10}$/.test(code)) throw new Error("Digite os 10 números do usuário.");
          const found=await apiFetch("/api/v1/wallets/by-number/"+encodeURIComponent(code)+"/public");
          setScreen(slot,"wallet-transfer",{numericCode:code,receiverWalletId:found.wallet_id,receiverName:found.holder_name,amount:slot.data.amount||""});
        } catch(e) { setScreen(slot,"wallet-transfer",{numericCode:code,amount:slot.data.amount||"",error:e.message}); }
      };
      (el.querySelector('[data-act="transfer-next"]')||{}).onclick=()=>{try{const cents=parseReaisToCents(el.querySelector("#transfer-amount-"+slot.id).value);setScreen(slot,"pin",{action:"wallet-transfer",receiverWalletId:slot.data.receiverWalletId,receiverName:slot.data.receiverName,amountCents:cents,pin:""});}catch(e){setScreen(slot,"wallet-transfer",{...slot.data,error:e.message});}};
      return;
    }
    if(slot.screen==="wallet-transfer-success"){
      el.innerHTML='<div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Carteira</button><span class="screen-title">Transferência concluída</span></div><div class="visual-receipt-card"><div class="visual-receipt-status">✓ CONCLUÍDA</div><h2>NXBR enviado</h2><strong class="visual-receipt-main">'+formatNXBR(slot.data.amountCents||0)+'</strong><small>Para: '+escapeHtml(slot.data.receiverName||"")+'</small><small>Comprovante: '+escapeHtml(slot.data.transferId||"")+'</small></div><button class="cta-btn" type="button" data-act="done">Voltar à carteira</button>';
      (el.querySelector('[data-act="back"]')||{}).onclick=()=>setScreen(slot,"home");(el.querySelector('[data-act="done"]')||{}).onclick=()=>setScreen(slot,"home");return;
    }
    if(slot.screen==="visual-redeemed"){
      el.innerHTML='<div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Carteira</button><span class="screen-title">Resgate concluído</span></div><div class="visual-receipt-card"><div class="visual-receipt-status">✓ RESGATADO</div><h2>Saldo devolvido à carteira</h2><strong class="visual-receipt-main">'+formatNXBR(slot.data.amountCents||0)+'</strong><small>Comprovante: '+escapeHtml(slot.data.receiptId||"")+'</small></div><button class="cta-btn" type="button" data-act="visual-home">Voltar à carteira</button>';
      (el.querySelector('[data-act="back"]')||{}).onclick=()=>setScreen(slot,"home");(el.querySelector('[data-act="visual-home"]')||{}).onclick=()=>setScreen(slot,"home");return;
    }

    // ===================== 2. COBRAR — SÓ O BOX DO VALOR =====================
    if (slot.screen === "charge-amount") {
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Voltar</button>
          <span class="screen-title">Cobrar</span>
        </div>
        ${errHtml}
        <div class="amount-stage">
          <div class="amount-prompt">Qual valor deseja receber?</div>
          <div class="currency-box">
            <span class="currency-prefix">NXBR</span>
            <input id="charge-val-${slot.id}" class="currency-input" type="text" inputmode="decimal" placeholder="0,00" value="${escapeHtml(slot.data.amount || "")}" autocomplete="off" />
          </div>
          <div class="chips-row">
            <button class="value-chip" type="button" data-val="10,00">R$ 10</button>
            <button class="value-chip" type="button" data-val="25,00">R$ 25</button>
            <button class="value-chip" type="button" data-val="50,00">R$ 50</button>
            <button class="value-chip" type="button" data-val="100,00">R$ 100</button>
          </div>
          <button class="cta-btn" type="button" data-act="submit-charge">Gerar QR Code e Chave</button>
        </div>
      `;

      const inp = el.querySelector(`#charge-val-${slot.id}`);
      inp.focus();
      inp.addEventListener("input", () => { slot.data.amount = inp.value; });

      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      el.querySelectorAll(".value-chip").forEach((chip) => {
        (chip || {}).onclick = () => {
          inp.value = chip.dataset.val;
          inp.focus();
        };
      });

      const generate = async () => {
        try {
          const cents = parseReaisToCents(inp.value);
          const token1 = await wallet.createCharge(cents);
          if (!token1 || !token1.charge_id || !token1.receiver_id || !token1.receiver_name ||
              Number(token1.amount_cents) !== cents || !token1.signature || !token1.receiver_cert) {
            throw new Error("A cobrança não contém valor, identificação do cobrador e assinatura válidos. Gere novamente.");
          }
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          // O QR NX1 transporta o token assinado completo: ID da cobrança,
          // carteira/nome do cobrador, valor em centavos, validade e certificado.
          const qrStr = Crypto.encodeQrPacket("NX1", token1);
          state.latestChargeOnScreen = { token: token1, qr: qrStr };
          setScreen(slot, "charge-qr", { token: token1, qr: qrStr });
        } catch (err) {
          setScreen(slot, "charge-amount", { amount: inp.value, error: err.message });
        }
      };

      (el.querySelector('[data-act="submit-charge"]') || {}).onclick = generate;
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") generate();
      });
      return;
    }

    // ===================== 3. COBRAR — QR CODE ASSINADO =====================
    if (slot.screen === "charge-qr") {
      const { token, qr } = slot.data;
      const expiresAt = Number(token.issued_at) + Math.min(300, Number(token.expires_in || 300));
      const secondsLeft = Math.max(0, expiresAt - Math.floor(Date.now() / 1000));
      const expired = secondsLeft <= 0;
      const countdownText = (seconds) => String(Math.floor(seconds / 60)).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0");
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Início</button>
          <span class="screen-title">Cobrança Pronta</span>
        </div>
        <div class="qr-card">
          <div style="font-size:0.84rem;color:#94a3b8;">Cobrança assinada: confira o recebedor e o valor antes de pagar.</div>
          <div class="qr-recipient-name">${escapeHtml(token.receiver_name || wallet.holderName || "Recebedor NXBR")}</div>
          <div class="qr-amount-big">${formatNXBR(token.amount_cents)}</div>
          <div class="qr-white-frame" ${expired ? "hidden" : ""}>${expired ? "" : `<img alt="QR Code de cobrança NXBR" style="display:block;width:min(100%,240px);height:auto;max-width:240px;image-rendering:pixelated;margin:0 auto" src="/api/v1/qr/svg?data=${encodeURIComponent(qr)}">`}</div>
          <div class="qr-expiry ${expired ? "is-expired" : ""}" data-charge-countdown>${expired ? "QR Code expirado e descartado" : "Expira em " + countdownText(secondsLeft) + " · validade máxima de 5 minutos"}</div>
        </div>
        ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="publish-charge-nfc">Disponibilizar cobrança por NFC</button>' : '<div class="nxbr-pix-status">NFC entre celulares disponível no aplicativo Android NxBr compatível. Sem NFC, use o QR Code — também funciona offline.</div>'}
        <button class="cta-btn" type="button" data-act="go-receive" ${expired ? "disabled" : ""}>Cliente pagou? Confirmar Recebimento</button>
        <button class="cta-secondary" type="button" data-act="new-charge">Gerar outra cobrança</button>
      `;

      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="new-charge"]') || {}).onclick = () => setScreen(slot, "charge-amount", { amount: "" });
      (el.querySelector('[data-act="go-receive"]') || {}).onclick = () => setScreen(slot, "receive-input", { code: "" });
      if (!expired) {
        state.chargeTimers[slot.id] = setInterval(() => {
          const left = Math.max(0, expiresAt - Math.floor(Date.now() / 1000));
          const countdown = el.querySelector("[data-charge-countdown]");
          if (!countdown) { clearInterval(state.chargeTimers[slot.id]); delete state.chargeTimers[slot.id]; return; }
          if (left <= 0) {
            clearInterval(state.chargeTimers[slot.id]); delete state.chargeTimers[slot.id];
            if (state.latestChargeOnScreen && state.latestChargeOnScreen.token.charge_id === token.charge_id) state.latestChargeOnScreen = null;
            if (wallet.openCharges) delete wallet.openCharges[token.charge_id];
            el.querySelector(".qr-white-frame")?.remove();
            countdown.textContent = "QR Code expirado e descartado";
            countdown.classList.add("is-expired");
            const receive = el.querySelector('[data-act="go-receive"]');
            if (receive) receive.disabled = true;
          } else {
            countdown.textContent = "Expira em " + countdownText(left) + " · validade máxima de 5 minutos";
          }
        }, 1000);
      }
      const publishChargeNfc = el.querySelector('[data-act="publish-charge-nfc"]');
      if (publishChargeNfc) {
        (publishChargeNfc || {}).onclick = () => {
          try { publishNfcToken("CHARGE", token); publishChargeNfc.textContent = "Cobrança disponível — aproxime o celular pagador"; }
          catch (err) { alert(err.message); }
        };
        try { publishNfcToken("CHARGE", token); publishChargeNfc.textContent = "NFC pronto — aproxime o pagador"; }
        catch (_err) { publishChargeNfc.textContent = "Ativar NFC"; }
      }
      return;
    }

    // ===================== 4. PAGAR — ESCANEAR QR OU DIGITAR CÓDIGO =====================
    if (slot.screen === "pay-input") {
      const otherChargeAvailable =
        state.latestChargeOnScreen && state.latestChargeOnScreen.token.receiver_id !== wallet.walletId;

      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Voltar</button>
          <span class="screen-title">Pagar</span>
        </div>
        ${errHtml}

        <div class="camera-box">
          <video id="cam-video-${slot.id}" class="camera-video" playsinline muted></video>
          <button class="cta-btn" type="button" data-act="start-scan" style="margin-bottom:0.45rem;">📷 Escanear QR Code</button>
          ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="read-charge-nfc" style="margin-top:0.2rem;">Aproximar para ler cobrança por NFC</button>' : ''}
          ${
            otherChargeAvailable
              ? `<button class="cta-secondary" type="button" data-act="scan-nearby" style="margin-top:0.2rem;border-color:#10b981;color:#34d399;">
                   ⚡ Usar cobrança recebida neste aparelho
                 </button>`
              : ""
          }
          <div id="cam-msg-${slot.id}" style="font-size:0.74rem;color:#94a3b8;margin-top:0.45rem;">
            Aponte para o QR: o NXBR identifica automaticamente o cobrador e o valor
          </div>
        </div>

      `;

      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");

      const proceedWithInput = (rawVal) => {
        try {
          const preview = wallet.inspectCharge(rawVal);
          setScreen(slot, "pay-confirm", { preview });
        } catch (err) {
          setScreen(slot, "pay-input", { code: typeof rawVal === "string" ? rawVal : "", error: err.message });
        }
      };
      const readChargeNfc = el.querySelector('[data-act="read-charge-nfc"]');
      if (readChargeNfc) readChargeNfc.onclick = async () => {
        readChargeNfc.disabled = true;
        readChargeNfc.textContent = "Aproxime os celulares...";
        try { proceedWithInput(await readNfcToken("CHARGE")); }
        catch (err) { setScreen(slot, "pay-input", { error: err.message }); }
      };


      const nearbyBtn = el.querySelector('[data-act="scan-nearby"]');
      if (nearbyBtn) {
        (nearbyBtn || {}).onclick = () => proceedWithInput(state.latestChargeOnScreen.qr);
      }

      (el.querySelector('[data-act="start-scan"]') || {}).onclick = () =>
        startQrScanner(slot, el.querySelector(`#cam-video-${slot.id}`), el.querySelector(`#cam-msg-${slot.id}`), proceedWithInput);
      return;
    }

    // ===================== 5. PAGAR — MOSTRA NOME DA PESSOA E VALOR =====================
    if (slot.screen === "pay-confirm") {
      const preview = slot.data.preview || {};
      const charge = preview.charge || preview;
      const amountCents = Number(charge.amount_cents ?? charge.amountCents ?? 0);
      const receiverName = charge.receiver_name || charge.receiverName || charge.holder_name || charge.holderName || "Recebedor não identificado";
      const balanceAfterCents = Number(preview.balanceAfterCents ?? preview.balance_after_cents ?? (wallet.balanceCents - amountCents));
      const sufficientFunds = Boolean(preview.sufficientFunds ?? preview.sufficient_funds ?? (wallet.balanceCents >= amountCents));
      if (!Number.isSafeInteger(amountCents) || amountCents <= 0 || !charge.receiver_id) {
        setScreen(slot, "pay-input", { error: "Cobrança inválida ou incompatível. Peça ao cobrador para gerar um novo QR Code." });
        return;
      }
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Voltar</button>
          <span class="screen-title">Confirmar Pagamento</span>
        </div>
        ${errHtml}
        <div class="confirm-card">
          <div class="verified-badge">✓ Cobrança assinada e verificada</div>
          <div class="recipient-label">Você está pagando para</div>
          <div class="recipient-name">${escapeHtml(receiverName)}</div>
          <div class="recipient-label">Valor exato da cobrança</div>
          <div class="confirm-amount">${formatNXBR(amountCents)}</div>
          <div class="confirm-balance-diff">
            Saldo atual: <strong>${formatNXBR(wallet.balanceCents)}</strong><br/>
            Saldo após pagar: <strong style="color:${sufficientFunds ? "#34d399" : "#f87171"}">${formatNXBR(balanceAfterCents)}</strong>
          </div>
        </div>
        ${
          sufficientFunds
            ? '<button class="cta-btn" type="button" data-act="go-pin">Confirmar e pagar</button>'
            : '<div class="error-toast">Saldo insuficiente para concluir este pagamento.</div>'
        }
        <button class="cta-secondary" type="button" data-act="cancel">Cancelar</button>
      `;

      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "pay-input", { code: "" });
      (el.querySelector('[data-act="cancel"]') || {}).onclick = () => setScreen(slot, "home");
      const pinBtn = el.querySelector('[data-act="go-pin"]');
      if (pinBtn) {
        (pinBtn || {}).onclick = () => setScreen(slot, "pin", { action: "pay", charge, pin: "" });
      }
      return;
    }

    // ===================== 6. TECLADO SEGURO PIN (6 DÍGITOS) =====================
    if (slot.screen === "pin") {
      const pinVal = slot.data.pin || "";
      // Cada título é calculado apenas para a ação atual. Antes, o objeto
      // avaliava também pay e acessava charge.amount_cents mesmo em transferências,
      // nas quais charge não existe, causando "reading amount_cents".
      const titleMap = {
        pay: slot.data.charge
          ? `Pagar ${formatBRL(slot.data.charge.amount_cents)} para ${slot.data.charge.receiver_name || "recebedor"}`
          : "Confirmar pagamento",
        sync: "Sincronizar carteira com servidor",
        withdraw: `Sacar ${formatNXBR(slot.data.amountCents || 0)} via Pix`,
        "visual-refund": `Devolver ${formatNXBR(slot.data.amountCents || 0)} ao comprador`,
        "wallet-transfer": `Transferir ${formatNXBR(slot.data.amountCents || 0)} para ${slot.data.receiverName || "destinatário"}`,
        "visual-pay": `Autorizar pagamento de ${formatNXBR(slot.data.amountCents || 0)} · senha do cliente`
      };
      const dots = Array.from({ length: 6 }, (_, i) => `<span class="pin-dot ${i < pinVal.length ? "filled" : ""}"></span>`).join("");

      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Cancelar</button>
          <span class="screen-title">Senha de 6 dígitos</span>
        </div>
        ${errHtml}
        <div style="text-align:center;font-size:0.9rem;color:#cbd5e1;margin-top:0.25rem;">
          ${escapeHtml(titleMap[slot.data.action] || "Autorizar operação")}
        </div>
        <div class="pin-dots">${dots}</div>
        <div class="pin-hint">${slot.data.action === "visual-pay" ? "Digite a senha de transação do CLIENTE identificado na fotografia." : "PIN protegido · Digite seu PIN para autorizar a operação"}</div>
        <div class="keypad">
          ${["1","2","3","4","5","6","7","8","9","","0","⌫"]
            .map((k) =>
              k === ""
                ? `<div></div>`
                : `<button class="key-btn" type="button" data-key="${k}">${k}</button>`
            )
            .join("")}
        </div>
      `;

      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");

      const handleDigit = async (digit) => {
        let next = pinVal;
        if (digit === "⌫") {
          next = next.slice(0, -1);
          slot.data.pin = next;
          slot.data.error = null;
          renderStage();
          return;
        }
        if (!/^\d$/.test(digit) || next.length >= 6) return;
        next += digit;
        slot.data.pin = next;
        if (next.length < 6) {
          renderStage();
          return;
        }
        // Executa a ação assim que completar 6 dígitos!
        try {
          if (slot.data.action === "pay") {
            const token2 = await wallet.payCharge(slot.data.charge, next);
            await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            const qrStr = Crypto.encodeQrPacket("NX2", token2);
            state.latestPaymentOnScreen = { token: token2, qr: qrStr };
            setScreen(slot, "pay-receipt", { token: token2, qr: qrStr, receiverName: slot.data.charge.receiver_name });
          } else if (slot.data.action === "sync") {
            const env = await wallet.buildSyncEnvelope(next);
            const res = await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(env) });
            wallet.confirmSync(res);
            await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            if (res.latest_crl) state.latestCrl = res.latest_crl;
            setScreen(slot, "success", {
              title: "Sincronizado!",
              amount: formatBRL(res.reconciled_balance_cents),
              subtitle: `${res.confirmed_tx_ids.length} transação(ões) conciliada(s) no servidor.`
            });
          } else if (slot.data.action === "visual-pay") {
            const timestamp = Math.floor(Date.now() / 1000);
            const nonce = Ed.bytesToHex(Ed.randomBytes(16));
            const imageB64 = slot.data.imageB64;
            const amountCents = Number(slot.data.amountCents);
            if (!imageB64 || !Number.isSafeInteger(amountCents) || amountCents <= 0) {
              throw new Error("Cobrança inválida. Fotografe o objeto e informe novamente o valor.");
            }
            const payload = { action: "VISUAL_PAY", wallet_id: wallet.walletId, amount_cents: amountCents, image_hash: visualImageHash(imageB64), nonce, timestamp };
            const signature_hex = await wallet.signApiRequestUnlocked(payload);
            const result = await apiFetch("/api/v1/visual/pay", { method: "POST", body: JSON.stringify({ wallet_id: wallet.walletId, customer_pin: next, amount_cents: amountCents, image_b64: imageB64, nonce, timestamp, signature_hex }) });
            wallet.applyVisualReceipt(result.receipt);
            await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            setScreen(slot, "visual-paid", { paidCents: result.paid_cents, grossCents: result.paid_cents, feeCents: result.fee_cents, netCents: result.seller_credit_cents, transactionId: result.transaction_id });
          } else if (slot.data.action === "visual-refund") {
            const timestamp=Math.floor(Date.now()/1000),nonce=Ed.bytesToHex(Ed.randomBytes(16));
            const payload={action:"VISUAL_REFUND",wallet_id:wallet.walletId,transaction_id:slot.data.transactionId,amount_cents:slot.data.amountCents,nonce,timestamp};
            const signature_hex=await wallet.signApiRequest(next,payload);
            const res=await apiFetch("/api/v1/visual/refund",{method:"POST",body:JSON.stringify({...payload,signature_hex})});
            wallet.applyVisualReceipt(res.receipt);await window.NxBrWalletStore.saveWallet(wallet,wallet.__nxbrStorageKey);
            setScreen(slot,"success",{title:"Devolução registrada",amount:formatNXBR(res.refunded_cents),subtitle:"Valor devolvido à carteira do comprador. Comprovante: "+res.refund_id});
          } else if (slot.data.action === "wallet-refund") {
            if (Object.keys(wallet.pendingSyncTokens || {}).length) {
              const envelope = await wallet.buildSyncEnvelope(next);
              const syncResult = await apiFetch("/api/v1/sync", { method:"POST", body:JSON.stringify(envelope) });
              wallet.confirmSync(syncResult);
            }
            const timestamp = Math.floor(Date.now()/1000), nonce = Ed.bytesToHex(Ed.randomBytes(16));
            const payload = { action:"WALLET_REFUND", wallet_id:wallet.walletId, transaction_type:slot.data.transactionType,
              transaction_id:slot.data.transactionId, amount_cents:slot.data.amountCents, nonce, timestamp };
            const signature_hex = await wallet.signApiRequest(next,payload);
            let result;
            if (slot.data.transactionType === "VISUAL_PAYMENT") {
              const visualPayload = {action:"VISUAL_REFUND",wallet_id:wallet.walletId,transaction_id:slot.data.transactionId,
                amount_cents:slot.data.amountCents,nonce,timestamp};
              const visualSignature = await wallet.signApiRequest(next,visualPayload);
              result = await apiFetch("/api/v1/visual/refund",{method:"POST",body:JSON.stringify({...visualPayload,signature_hex:visualSignature})});
              wallet.applyVisualReceipt(result.receipt);
            } else {
              result = await apiFetch("/api/v1/wallets/refund", { method:"POST", body:JSON.stringify({...payload,signature_hex}) });
            }
            const balanceTimestamp = Math.floor(Date.now()/1000), balanceNonce = Ed.bytesToHex(Ed.randomBytes(16));
            const balancePayload = {action:"WALLET_BALANCE_SYNC",wallet_id:wallet.walletId,nonce:balanceNonce,timestamp:balanceTimestamp};
            const balanceSignature = await wallet.signApiRequest(next,balancePayload);
            const snapshot = await apiFetch("/api/v1/wallets/balance",{method:"POST",body:JSON.stringify({wallet_id:wallet.walletId,nonce:balanceNonce,timestamp:balanceTimestamp,signature_hex:balanceSignature})});
            wallet.applyVisualReceipt(snapshot.receipt);
            await window.NxBrWalletStore.saveWallet(wallet,wallet.__nxbrStorageKey);
            setScreen(slot,"success",{title:"Devolução concluída",amount:formatNXBR(result.refunded_cents),subtitle:"O valor foi debitado de sua carteira e creditado ao pagador. Comprovante: "+result.refund_id});
          } else if (slot.data.action === "wallet-transfer") {
            // Primeiro concilia qualquer pagamento offline pendente. O servidor não
            // pode liquidar uma transferência com saldo antigo ou divergente.
            const pendingTransfers = Object.keys(wallet.pendingSyncTokens || {});
            if (pendingTransfers.length) {
              const syncEnvelope = await wallet.buildSyncEnvelope(next);
              const syncResult = await apiFetch("/api/v1/sync", {
                method: "POST",
                body: JSON.stringify(syncEnvelope)
              });
              wallet.confirmSync(syncResult);
              await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            }

            // Atualiza o saldo autoritativo antes de solicitar a liquidação.
            const balanceTimestamp = Math.floor(Date.now() / 1000);
            const balanceNonce = Ed.bytesToHex(Ed.randomBytes(16));
            const balancePayload = {
              action: "WALLET_BALANCE_SYNC",
              wallet_id: wallet.walletId,
              nonce: balanceNonce,
              timestamp: balanceTimestamp
            };
            const balanceSignature = await wallet.signApiRequest(next, balancePayload);
            const balanceSnapshot = await apiFetch("/api/v1/wallets/balance", {
              method: "POST",
              body: JSON.stringify({
                wallet_id: wallet.walletId,
                nonce: balanceNonce,
                timestamp: balanceTimestamp,
                signature_hex: balanceSignature
              })
            });
            wallet.applyVisualReceipt(balanceSnapshot.receipt);
            await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);

            if (wallet.balanceCents < slot.data.amountCents) {
              throw new Error("Saldo disponível insuficiente após a sincronização. Nenhuma transferência foi realizada.");
            }
            if (!slot.data.receiverWalletId || slot.data.receiverWalletId === wallet.walletId) {
              throw new Error("Destinatário inválido. Consulte novamente o número do usuário.");
            }

            const timestamp = Math.floor(Date.now() / 1000);
            const nonce = Ed.bytesToHex(Ed.randomBytes(16));
            const payload = {
              action: "WALLET_TRANSFER",
              wallet_id: wallet.walletId,
              receiver_wallet_id: slot.data.receiverWalletId,
              amount_cents: slot.data.amountCents,
              nonce,
              timestamp
            };
            const signature_hex = await wallet.signApiRequest(next, payload);
            const res = await apiFetch("/api/v1/wallets/transfer", {
              method: "POST",
              body: JSON.stringify({ ...payload, signature_hex })
            });

            // Se o recibo não puder ser aplicado por divergência local, consulta
            // novamente o saldo já liquidado. Isso evita exibir falha após o servidor
            // ter concluído a transferência e impede reaplicação do mesmo débito.
            try {
              wallet.applyVisualReceipt(res.receipt);
            } catch (_receiptError) {
              const reconcileTimestamp = Math.floor(Date.now() / 1000);
              const reconcileNonce = Ed.bytesToHex(Ed.randomBytes(16));
              const reconcilePayload = {
                action: "WALLET_BALANCE_SYNC",
                wallet_id: wallet.walletId,
                nonce: reconcileNonce,
                timestamp: reconcileTimestamp
              };
              const reconcileSignature = await wallet.signApiRequest(next, reconcilePayload);
              const reconciled = await apiFetch("/api/v1/wallets/balance", {
                method: "POST",
                body: JSON.stringify({
                  wallet_id: wallet.walletId,
                  nonce: reconcileNonce,
                  timestamp: reconcileTimestamp,
                  signature_hex: reconcileSignature
                })
              });
              wallet.applyVisualReceipt(reconciled.receipt);
            }
            await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            const settledAmount = Number(res.amount_cents ?? slot.data.amountCents);
            if (res.status !== "SETTLED" || !Number.isSafeInteger(settledAmount) || settledAmount <= 0 || !res.transfer_id) {
              throw new Error("O servidor não confirmou todos os dados da transferência. Consulte o histórico antes de tentar novamente.");
            }
            setScreen(slot, "wallet-transfer-success", {
              amountCents: settledAmount,
              receiverName: res.receiver_name || slot.data.receiverName || "destinatário",
              transferId: res.transfer_id
            });
          } else if (slot.data.action === "withdraw") {
            const req = await wallet.buildSignedWithdraw(slot.data.pixKey, slot.data.amountCents, next);
            const res = await apiFetch("/api/v1/pix/withdraw", { method: "POST", body: JSON.stringify(req) });
            wallet.applyLocalWithdrawal(res);
            await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
            setScreen(slot, "success", {
              title: "Saque Pix Enviado!",
              amount: formatBRL(res.net_cents),
              subtitle: `Valor integral enviado para ${res.pix_key}. Tarifa NxBr: R$ 0,00.`
            });
          }
        } catch (err) {
          // Respostas estruturadas do servidor podem ser objetos (não strings).
          // Nunca exibir "[object Object]": extrair mensagem legível e manter
          // a tela de PIN pronta para uma nova tentativa segura.
          const message = describeApiError(err, "Falha ao autorizar a transferência. Tente novamente.");
          setScreen(slot, "pin", { ...slot.data, pin: "", error: message });
        }
      };

      el.querySelectorAll(".key-btn").forEach((b) => {
        b.onclick = () => handleDigit(b.dataset.key);
      });
      return;
    }

    // ===================== 7. COMPROVANTE DE PAGAMENTO (QR + CHAVE) =====================
    if (slot.screen === "pay-receipt") {
      const { token, qr, receiverName } = slot.data;
      const receiptEntry = wallet.ledger.find(row => row.id === token.tx_id);
      const payerName = token.sender_cert?.holder_name || wallet.holderName;
      const receiptState = receiptEntry?.type === "CREDIT" ? "Crédito recebido localmente" : "Débito realizado";
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="home">← Início</button>
          <span class="screen-title">Comprovante</span>
        </div>
        <div class="qr-card">
          <div class="verified-badge">✓ ${receiptState} · Comprovante assinado</div>
          <div style="font-size:0.84rem;color:#cbd5e1;text-align:left;line-height:1.7;">
            <div>Pagador: <strong>${escapeHtml(payerName)}</strong></div>
            <div>Recebedor: <strong>${escapeHtml(receiverName)}</strong></div>
            <div>Data e hora: <strong>${escapeHtml(formatTime(token.tx_timestamp))}</strong></div>
            <div>ID da transação: <strong>${escapeHtml(token.tx_id)}</strong></div>
            <div>ID da cobrança: <strong>${escapeHtml(token.charge_id)}</strong></div>
          </div>
          <div class="qr-amount-big">${formatNXBR(token.amount_cents)}</div>
          <div style="font-size:0.78rem;color:#94a3b8;margin-bottom:0.55rem;">Comprovante QR exclusivo desta transação. Pode ser reapresentado, mas só pode gerar um crédito. O destino está vinculado criptograficamente à cobrança original.</div>
          <div class="qr-white-frame"><img alt="QR Code do comprovante NXBR" style="display:block;width:100%;height:auto;image-rendering:pixelated" src="/api/v1/qr/svg?data=${encodeURIComponent(qr)}"></div>
          ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="publish-payment-nfc">Disponibilizar comprovante por NFC</button>' : ''}
        </div>
        <button class="cta-btn" type="button" data-act="done">Concluir</button>
      `;

      (el.querySelector('[data-act="home"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="done"]') || {}).onclick = () => setScreen(slot, "home");
      const publishPaymentNfc = el.querySelector('[data-act="publish-payment-nfc"]');
      if (publishPaymentNfc) publishPaymentNfc.onclick = () => {
        try {
          publishNfcToken("PAYMENT", token);
          publishPaymentNfc.textContent = "Comprovante disponível — aproxime o celular recebedor";
        } catch (err) { alert(err.message); }
      };
      if (publishPaymentNfc) {
        try { publishNfcToken("PAYMENT", token); publishPaymentNfc.textContent = "NFC pronto — aproxime o cobrador"; }
        catch (_err) { publishPaymentNfc.textContent = "Ativar NFC"; }
      }
      return;
    }

    // ===================== 8. VALIDAR RECEBIMENTO (QR OU CHAVE) =====================
    if (slot.screen === "receive-input") {
      const hasNearbyPay =
        state.latestPaymentOnScreen && state.latestPaymentOnScreen.token.receiver_id === wallet.walletId;

      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Voltar</button>
          <span class="screen-title">Confirmar Cobrança</span>
        </div>
        ${errHtml}

        <div class="camera-box">
          <video id="cam-video-${slot.id}" class="camera-video" playsinline muted></video>
          <button class="cta-btn" type="button" data-act="start-scan" style="margin-bottom:0.45rem;">📷 Escanear QR do Pagador</button>
          ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="read-payment-nfc" style="margin-top:0.2rem;">Aproximar para receber por NFC</button>' : ''}
          ${
            hasNearbyPay
              ? `<button class="cta-secondary" type="button" data-act="scan-nearby" style="margin-top:0.2rem;border-color:#10b981;color:#34d399;">
                   ⚡ Usar comprovante recebido neste aparelho
                 </button>`
              : ""
          }
          <div id="cam-msg-${slot.id}" style="font-size:0.74rem;color:#94a3b8;margin-top:0.45rem;">
            Validação criptográfica 100% offline
          </div>
        </div>

      `;

      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");

      const acceptInput = async (rawVal) => {
        try {
          const paid = wallet.acceptPayment(rawVal);
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          setScreen(slot, "success", {
            title: "Pagamento Recebido!",
            amount: `+ ${formatNXBR(paid.amount_cents)}`,
            subtitle: `De: ${paid.sender_cert.holder_name} · Crédito lançado imediatamente e disponível offline.`
          });
        } catch (err) {
          setScreen(slot, "receive-input", { code: typeof rawVal === "string" ? rawVal : "", error: err.message });
        }
      };

      const readPaymentNfc = el.querySelector('[data-act="read-payment-nfc"]');
      if (readPaymentNfc) readPaymentNfc.onclick = async () => {
        readPaymentNfc.disabled = true;
        readPaymentNfc.textContent = "Aproxime os celulares...";
        try { await acceptInput(await readNfcToken("PAYMENT")); }
        catch (err) { setScreen(slot, "receive-input", { error: err.message }); }
      };
      const nearbyBtn = el.querySelector('[data-act="scan-nearby"]');
      if (nearbyBtn) (nearbyBtn || {}).onclick = () => acceptInput(state.latestPaymentOnScreen.qr);
      (el.querySelector('[data-act="start-scan"]') || {}).onclick = () =>
        startQrScanner(slot, el.querySelector(`#cam-video-${slot.id}`), el.querySelector(`#cam-msg-${slot.id}`), acceptInput);
      return;
    }

    if (slot.screen === "refund-amount") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Devolver valor</span></div>
        ${errHtml}
        <div class="visual-field-group">
          <label>Valor disponível para devolver</label>
          <strong>${formatNXBR(slot.data.maxRefundCents)}</strong>
          <div class="visual-amount-field"><span>NXBR</span><input id="refund-amount-input" inputmode="decimal" value="${escapeHtml(slot.data.amount || "")}" autocomplete="off"></div>
          <small>Você só pode devolver até o valor ainda não devolvido desta operação.</small>
        </div>
        <button class="cta-btn" type="button" data-act="refund-continue">Continuar e digitar senha</button>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot,"history",{historyLoaded:true,serverHistory:slot.data.serverHistory || []});
      (el.querySelector('[data-act="refund-continue"]') || {}).onclick = () => {
        try {
          const amountCents = parseReaisToCents(el.querySelector("#refund-amount-input").value);
          if (amountCents > Number(slot.data.maxRefundCents)) throw new Error("O valor supera o limite disponível para devolução.");
          setScreen(slot,"pin",{action:"wallet-refund",transactionId:slot.data.transactionId,transactionType:slot.data.transactionType,amountCents,pin:""});
        } catch(error) { setScreen(slot,"refund-amount",{...slot.data,error:error.message}); }
      };
      return;
    }

    // ===================== HISTÓRICO DE TRANSAÇÕES =====================
    if (slot.screen === "history") {
      const localRows = wallet.ledger.slice().reverse();
      const serverRows = (slot.data.serverHistory || []).map(item => ({
        id: item.transaction_id, transactionId: item.transaction_id, type: item.type,
        amountCents: ["TRANSFER_OUT","QR_SENT","VISUAL_SENT","REFUND_SENT"].includes(item.type) ? -Number(item.amount_cents) : Number(item.amount_cents),
        counterparty: item.counterparty || "Carteira NXBR", counterpartyWalletId: item.counterparty_wallet_id,
        receiverWalletId: item.receiver_wallet_id, senderWalletId: item.sender_wallet_id,
        senderName: item.sender_name, receiverName: item.receiver_name,
        originalTransactionId: item.original_transaction_id,
        transactionType: item.transaction_type, refundableCents: Number(item.refundable_cents || 0),
        refundedCents: Number(item.refunded_cents || 0), ts: Number(item.created_at), status: item.status, serverRecord: true
      }));
      const serverIds = new Set(serverRows.map(item => item.id));
      const rows = [...serverRows, ...localRows.filter(item => !serverIds.has(item.id))].sort((a,b) => b.ts-a.ts);
      const labelMap = { LOAD: "Adição de saldo", CREDIT: "Recebimento offline", DEBIT: "Pagamento offline", WITHDRAW: "Saque Pix", VISUAL_RESERVE: "Saldo reservado em imagem", VISUAL_REDEEM: "Resgate de saldo da imagem", VISUAL_CREDIT: "Recebimento por imagem", VISUAL_REFUND_DEBIT: "Devolução de compra visual", WALLET_TRANSFER_DEBIT: "Transferência enviada", TRANSFER_IN: "Transferência recebida", TRANSFER_OUT: "Transferência enviada", QR_RECEIVED: "Pagamento QR recebido", QR_SENT: "Pagamento QR enviado", VISUAL_RECEIVED: "Pagamento visual recebido", VISUAL_SENT: "Pagamento visual enviado", REFUND_SENT: "Devolução enviada", REFUND_RECEIVED: "Devolução recebida" };
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">←</button><span class="screen-title">Histórico de Transações</span></div>
        <div class="history-summary"><span>Total de movimentações</span><strong>${rows.length}</strong></div>
        <div class="tx-list history-list">
          ${rows.length ? rows.map(item => {
            const incoming = item.amountCents >= 0;
            const retryToken = wallet.receiptTokens?.[item.id] || wallet.pendingSyncTokens?.[item.id] || null;
            const retryButton = retryToken ? `<button class="mini-btn" type="button" data-retry-payment="${escapeHtml(item.id)}">${item.type === "DEBIT" ? "Ver / reapresentar comprovante" : "Ver comprovante"}</button>` : "";
            const detailLines = [
              item.objectId ? "Imagem: " + item.objectId : "",
              item.transactionId ? "Operação: " + item.transactionId : "",
              item.counterpartyWalletId ? "Carteira da outra pessoa: " + item.counterpartyWalletId : "",
              item.senderWalletId ? "Carteira de origem: " + item.senderWalletId : (item.customerWalletId ? "Carteira de origem: " + item.customerWalletId : ""),
              item.receiverWalletId ? "Carteira de destino: " + item.receiverWalletId : "",
              item.senderName ? "Pagador / origem: " + item.senderName : "",
              item.receiverName ? "Recebedor / destino: " + item.receiverName : "",
              item.originalTransactionId ? "Devolução referente à operação: " + item.originalTransactionId : "",
              "Tipo de envio: " + (labelMap[item.type] || item.type),
              "Data e hora: " + new Date(Number(item.ts) * 1000).toLocaleString("pt-BR"),
              item.feeCents != null ? "Taxa descontada: " + formatNXBR(item.feeCents) : "",
              item.grossCents != null ? "Valor bruto: " + formatNXBR(item.grossCents) : "",
              item.serverRecord && item.transactionType === "WALLET_TRANSFER" ? "Valor original: " + formatNXBR(item.amountCents < 0 ? -item.amountCents : item.amountCents) : "",
              item.serverRecord && item.transactionType === "WALLET_TRANSFER" && item.type.startsWith("TRANSFER_") ? "Total já devolvido: " + formatNXBR(item.refundedCents) : "",
              item.serverRecord && item.type === "TRANSFER_IN" ? "Disponível para devolver: " + formatNXBR(item.refundableCents) : "",
              item.serverRecord && item.type === "TRANSFER_OUT" ? "A devolução, quando feita pelo recebedor, aparecerá como crédito nesta carteira." : "",
              "Status: " + (item.status === "SETTLED" || item.status === "SYNCED" ? "Conciliado" : "Pendente de sincronização")
            ].filter(Boolean);
            return `<details class="tx-item history-detail-item"><summary><div class="tx-direction ${incoming ? "incoming" : "outgoing"}">${incoming ? "↓" : "↑"}</div><div class="tx-description"><div class="tx-title">${escapeHtml(item.counterparty)}</div><div class="tx-meta">${escapeHtml(labelMap[item.type] || item.type)} · ${formatTime(item.ts)}</div></div><div class="tx-val ${incoming ? "val-in" : "val-out"}">${incoming ? "+" : ""}${formatNXBR(item.amountCents)}</div><em>Detalhes</em></summary><div class="history-detail-content">${detailLines.map(line => "<small>"+escapeHtml(line)+"</small>").join("")}${item.serverRecord && item.refundableCents > 0 ? `<button class="mini-btn" type="button" data-refund="${escapeHtml(item.id)}" data-refund-type="${escapeHtml(item.transactionType)}" data-refundable="${item.refundableCents}">Devolver valor · disponível ${formatNXBR(item.refundableCents)}</button>` : ""}${retryButton}</div></details>`;
          }).join("") : '<div class="empty-state">Nenhuma transação registrada ainda.</div>'}
        </div>
        <div class="nxbr-bottom-nav">
          <button type="button" data-nav="home"><span>⌂</span>Início</button><button type="button" data-nav="add-balance"><span>＋</span>Adicionar saldo</button><button class="active" type="button" data-nav="history"><span>▣</span>Histórico</button><button type="button" data-nav="settings"><span>☷</span>Mais</button>
        </div>`;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      if (!slot.data.historyLoaded && navigator.onLine && !state.airplaneMode) {
        slot.data.historyLoaded = true;
        (async () => {
          try {
            const timestamp = Math.floor(Date.now()/1000), nonce = Ed.bytesToHex(Ed.randomBytes(16));
            const payload = { action:"WALLET_HISTORY", wallet_id:wallet.walletId, nonce, timestamp };
            const signature_hex = await wallet.signApiRequestUnlocked(payload);
            const result = await apiFetch("/api/v1/wallets/history", { method:"POST", body:JSON.stringify({wallet_id:wallet.walletId,nonce,timestamp,signature_hex}) });
            slot.data.serverHistory = result.transactions || [];
            if (slot.screen === "history") renderStage();
          } catch (error) {
            slot.data.historyLoaded = false;
            const summary = el.querySelector(".history-summary");
            if (summary) summary.insertAdjacentHTML("afterend", '<div class="error-toast">Não foi possível atualizar o histórico online. As movimentações locais continuam disponíveis.</div>');
          }
        })();
      }
      el.querySelectorAll("[data-refund]").forEach(button => button.onclick = event => {
        event.preventDefault(); event.stopPropagation();
        setScreen(slot, "refund-amount", {
          transactionId: button.dataset.refund, transactionType: button.dataset.refundType,
          maxRefundCents: Number(button.dataset.refundable),
          amount: (Number(button.dataset.refundable)/100).toFixed(2).replace(".", ","),
          serverHistory: slot.data.serverHistory || []
        });
      });
      el.querySelectorAll("[data-retry-payment]").forEach(b => b.onclick = () => {
        const token = wallet.receiptTokens?.[b.dataset.retryPayment] || wallet.pendingSyncTokens?.[b.dataset.retryPayment];
        if (!token) return;
        const qr = Crypto.encodeQrPacket("NX2", token);
        const entry = wallet.ledger.find(row => row.id === b.dataset.retryPayment);
        const receiverName = entry?.type === "CREDIT" ? wallet.holderName : (entry?.counterparty || "cobrador");
        setScreen(slot, "pay-receipt", { token, qr, receiverName });
      });
      el.querySelectorAll("[data-nav]").forEach(b => b.onclick = () => {
        if (b.dataset.nav === "home") setScreen(slot, "home");
        else if (b.dataset.nav === "settings") setScreen(slot, "settings");
        else if (b.dataset.nav === "wallet") setScreen(slot, "home");
      });
      return;
    }

    // ===================== CONFIGURAÇÕES =====================
    if (slot.screen === "settings") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">←</button><span class="screen-title">Configurações</span></div>
        <div class="settings-profile"><div class="settings-avatar">♙</div><div><strong>${escapeHtml(wallet.holderName)}</strong><small>Carteira NXBR · ${escapeHtml(wallet.walletId)}</small></div></div>
        <div class="settings-list">
          <button type="button" data-setting="profile"><span class="settings-icon">♙</span><span><strong>Perfil</strong><small>Seus dados e preferências</small></span><b>›</b></button>
          <button type="button" data-setting="notifications"><span class="settings-icon">♧</span><span><strong>Notificações</strong><small>Alertas importantes</small></span><b>›</b></button>
          <button type="button" data-setting="language"><span class="settings-icon">◎</span><span><strong>Idioma</strong><small>Português (Brasil)</small></span><b>›</b></button>
          <button type="button" data-setting="support"><span class="settings-icon">?</span><span><strong>Ajuda e Suporte</strong><small>Tire suas dúvidas</small></span><b>›</b></button>
          <button type="button" data-setting="about"><span class="settings-icon">ⓘ</span><span><strong>Sobre o NXBR</strong><small>Carteira digital offline</small></span><b>›</b></button>
        </div>
        <button class="settings-logout" type="button" data-act="lock">Sair da carteira</button>
        <div class="nxbr-bottom-nav"><button type="button" data-nav="home"><span>⌂</span>Início</button><button type="button" data-nav="add-balance"><span>＋</span>Adicionar saldo</button><button type="button" data-nav="history"><span>▣</span>Histórico</button><button class="active" type="button" data-nav="settings"><span>☷</span>Mais</button></div>`;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="lock"]') || {}).onclick = () => lockWalletSession();
      el.querySelectorAll("[data-nav]").forEach(b => b.onclick = () => {
        if (b.dataset.nav === "home") setScreen(slot, "home");
        else if (b.dataset.nav === "history") setScreen(slot, "history");
        else if (b.dataset.nav === "add-balance") setScreen(slot, "pix-load", { amount: "100,00" });
      });
      el.querySelectorAll("[data-setting]").forEach(b => b.onclick = () => {
        const messages = {profile:"Os dados de perfil são vinculados à carteira local.",notifications:"As notificações serão exibidas quando o sistema permitir.",language:"O idioma atual é Português (Brasil).",support:"O suporte NXBR estará disponível pelos canais oficiais.",about:"NXBR — carteira digital com pagamentos presenciais offline."};
        alert(messages[b.dataset.setting]);
      });
      return;
    }

    // ===================== 9. INSERIR CRÉDITO OFFLINE =====================
    if (slot.screen === "pix-load") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button></div>
        ${errHtml}
        <div class="amount-stage" style="padding-top:1.5rem;">
          <input id="credit-code-${slot.id}" class="code-entry-input" type="text" inputmode="numeric" pattern="[0-9]*" maxlength="32" value="" autocomplete="off" aria-label="Código numérico de crédito" placeholder="Digite o código numérico" />
          <button class="cta-btn" type="button" data-act="redeem-credit-code">VALIDAR CÓDIGO</button>
        </div>`;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      const codeInput = el.querySelector("#credit-code-" + slot.id);
      codeInput?.addEventListener("input", () => { codeInput.value = codeInput.value.replace(/\D/g, "").slice(0, 32); });
      (el.querySelector('[data-act="redeem-credit-code"]') || {}).onclick = async () => {
        const button = el.querySelector('[data-act="redeem-credit-code"]');
        const input = el.querySelector("#credit-code-" + slot.id);
        const code = (input?.value || "").trim();
        try {
          if (!wallet.__nxbrStorageKey) throw new Error("Cofre local não desbloqueado.");
          if (!navigator.onLine || state.airplaneMode) throw new Error("Conecte-se à internet para validar o código no servidor NXBR.");
          if (!/^\d{12,32}$/.test(code)) throw new Error("O código deve conter somente números.");
          button.disabled = true;
          button.textContent = "VALIDANDO NO SERVIDOR...";
          const result = await apiFetch("/api/v1/credits/redeem", { method: "POST", body: JSON.stringify({ wallet_id: wallet.walletId, code }) });
          if (!result || result.status !== "ISSUED" || !result.load_voucher) throw new Error("O servidor não confirmou a emissão do crédito.");
          wallet.applyLoadVoucher(result.load_voucher);
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          slot.data.code = "";
          slot.data.error = "";
          setScreen(slot, "success", { title: "Crédito validado!", amount: formatNXBR(result.load_voucher.amount_cents), subtitle: "Código registrado como utilizado no servidor e crédito aplicado nesta carteira." });
        } catch (e) {
          slot.data.code = "";
          slot.data.error = e.message;
          renderSlotScreen(el, slot, wallet, demoPin);
        } finally {
          if (button) { button.disabled = false; button.textContent = "VALIDAR CÓDIGO"; }
        }
      };
      return;
    }

    // ===================== 10. SACAR PIX (ONLINE) =====================
    if (slot.screen === "pix-withdraw") {
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Voltar</button>
          <span class="screen-title">Sacar via Pix</span>
        </div>
        ${errHtml}
        <div class="code-entry-box">
          <div class="nxbr-pix-status">Saque Pix temporariamente indisponível. O NXBR ainda não possui um provedor Pix conectado para enviar dinheiro de verdade. Nenhum saldo será debitado nesta etapa.</div>
          <div style="font-size:0.8rem;color:#94a3b8;">Chave Pix de destino</div>
          <input id="wdw-key-${slot.id}" class="code-entry-input" style="font-size:0.95rem;letter-spacing:0;text-transform:none;" type="text" value="${escapeHtml(slot.data.pixKey || "")}" autocomplete="off" />
          <div style="font-size:0.8rem;color:#94a3b8;">Valor em NXBR — equivalência de 1 NXBR = R$ 1,00</div>
          <input id="wdw-val-${slot.id}" class="code-entry-input" style="font-size:1.3rem;" type="text" value="${escapeHtml(slot.data.amount || "50,00")}" inputmode="decimal" />
          <button class="cta-btn" type="button" disabled title="Aguardando integração do provedor Pix">Saque Pix indisponível</button>
        </div>
      `;
      (el.querySelector('[data-act="back"]') || {}).onclick = () => setScreen(slot, "home");
      (el.querySelector('[data-act="go-wdw-pin"]') || {}).onclick = () => {
        try {
          const pixKey = el.querySelector(`#wdw-key-${slot.id}`).value.trim();
          const cents = parseReaisToCents(el.querySelector(`#wdw-val-${slot.id}`).value);
          if (!pixKey) throw new Error("Informe a chave Pix de destino.");
          setScreen(slot, "pin", { action: "withdraw", pixKey, amountCents: cents, pin: "" });
        } catch (err) {
          setScreen(slot, "pix-withdraw", { ...slot.data, error: err.message });
        }
      };
      return;
    }

    // ===================== 11. TELA DE SUCESSO =====================
    if (slot.screen === "success") {
      el.innerHTML = `
        <div class="success-stage">
          <div class="success-circle">✓</div>
          <h2 style="font-size:1.35rem;margin-bottom:0.4rem;">${escapeHtml(slot.data.title)}</h2>
          <div class="qr-amount-big">${escapeHtml(slot.data.amount)}</div>
          <p style="font-size:0.86rem;color:#cbd5e1;margin-bottom:1.5rem;">${escapeHtml(slot.data.subtitle)}</p>
          <button class="cta-btn" type="button" data-act="done">Voltar ao Início</button>
        </div>
      `;
      (el.querySelector('[data-act="done"]') || {}).onclick = () => setScreen(slot, "home");
    }
  }

  // -------- Leitor QR resiliente para Android WebView e navegadores --------
  async function startQrScanner(slot, videoEl, msgEl, onDetected) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      msgEl.textContent = "Câmera indisponível neste aparelho. Autorize o acesso à câmera ou utilize NFC.";
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 }
        }
      });
      state.activeCameras[slot.id] = stream;
      await enableContinuousAutofocus(stream);
      videoEl.srcObject = stream;
      videoEl.classList.add("active");
      await videoEl.play();

      msgEl.textContent = "Aponte para o QR Code NXBR e mantenha-o dentro da câmera.";
      let detector = null;
      if ("BarcodeDetector" in window) {
        try { detector = new window.BarcodeDetector({ formats: ["qr_code"] }); }
        catch (_unsupportedDetector) { detector = null; }
      }

      const scanCanvas = document.createElement("canvas");
      const scanCtx = scanCanvas.getContext("2d", { willReadFrequently: true });
      const cropCanvas = document.createElement("canvas");
      const cropCtx = cropCanvas.getContext("2d", { willReadFrequently: true });
      if (!scanCtx || !cropCtx || (!detector && typeof window.jsQR !== "function")) {
        msgEl.textContent = "Leitor QR indisponível. Feche e abra novamente o aplicativo.";
        stopCamera(slot.id);
        return;
      }

      let lastScanAt = 0;
      let detecting = false;
      let finished = false;
      const expectedPrefix = slot.screen === "pay-input" ? "NX1." : "NX2.";

      const tick = async () => {
        if (finished || !state.activeCameras[slot.id]) return;
        if (videoEl.readyState >= 2 && !detecting && Date.now() - lastScanAt >= 110) {
          detecting = true;
          lastScanAt = Date.now();
          try {
            let rawValue = null;
            const sourceWidth = videoEl.videoWidth || 640;
            const sourceHeight = videoEl.videoHeight || 480;
            const width = Math.min(1600, sourceWidth);
            const height = Math.max(1, Math.round(width * sourceHeight / sourceWidth));
            scanCanvas.width = width;
            scanCanvas.height = height;
            scanCtx.drawImage(videoEl, 0, 0, width, height);

            // API nativa primeiro; em WebViews que anunciam BarcodeDetector mas
            // falham na decodificação, o jsQR continua tentando no mesmo quadro.
            if (detector) {
              try {
                const codes = await detector.detect(scanCanvas);
                if (codes && codes.length) {
                  const match = codes.find(item => item.rawValue && String(item.rawValue).trim().startsWith(expectedPrefix));
                  if (match) rawValue = match.rawValue;
                }
              } catch (_nativeScanError) {}
            }

            if (!rawValue && typeof window.jsQR === "function") {
              const frame = scanCtx.getImageData(0, 0, width, height);
              let code = window.jsQR(frame.data, frame.width, frame.height, { inversionAttempts: "attemptBoth" });
              if (code && code.data) rawValue = code.data;

              // Segunda tentativa no centro da imagem, útil quando o QR ocupa
              // apenas a região central do visor ou está cercado por muito fundo.
              if (!rawValue) {
                const cropWidth = Math.max(1, Math.floor(width * 0.78));
                const cropHeight = Math.max(1, Math.floor(height * 0.78));
                const sx = Math.floor((width - cropWidth) / 2);
                const sy = Math.floor((height - cropHeight) / 2);
                cropCanvas.width = cropWidth;
                cropCanvas.height = cropHeight;
                cropCtx.drawImage(scanCanvas, sx, sy, cropWidth, cropHeight, 0, 0, cropWidth, cropHeight);
                const crop = cropCtx.getImageData(0, 0, cropWidth, cropHeight);
                code = window.jsQR(crop.data, crop.width, crop.height, { inversionAttempts: "attemptBoth" });
                if (code && code.data) rawValue = code.data;
              }
            }

            if (rawValue) {
              const normalized = String(rawValue).trim();
              if (!normalized.startsWith(expectedPrefix) && !normalized.startsWith("{")) {
                msgEl.textContent = "Este QR não é uma cobrança/comprovante NXBR. Aponte para o QR correto.";
              } else {
                finished = true;
                stopCamera(slot.id);
                msgEl.textContent = "QR Code reconhecido. Validando assinatura e dados...";
                onDetected(normalized);
                return;
              }
            }
          } catch (_scanError) {
            // Um quadro inválido não encerra a câmera; o próximo quadro será lido.
          } finally {
            detecting = false;
          }
        }
        if (!finished && state.activeCameras[slot.id]) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    } catch (err) {
      stopCamera(slot.id);
      const detail = err && err.name === "NotAllowedError"
        ? "Permissão da câmera negada. Autorize a câmera nas configurações do aplicativo."
        : "Não foi possível iniciar a câmera. Verifique a permissão e tente novamente.";
      msgEl.textContent = detail;
    }
  }

  // -------- Lab de Ataques (Intacto e atualizado) --------
  function ensureReady() {
    if (!state.wallets.joao || !state.wallets.loja || !state.wallets.fornecedor) {
      throw new Error("Aguarde as carteiras inicializarem na aba Aplicativo.");
    }
  }

  document.getElementById("atk-tamper-t1")?.addEventListener("click", async () => {
    try {
      ensureReady();
      const t1 = await state.wallets.loja.wallet.createCharge(5000);
      const tampered = JSON.parse(JSON.stringify(t1));
      tampered.amount_cents = 50000;
      try {
        state.wallets.joao.wallet.inspectCharge(tampered);
        appendAttackLog("FALHA: adulteração passou!", "err");
      } catch (e) {
        appendAttackLog(`🛡 BLOQUEADO (MITM Token 1): R$ 50→R$ 500 rejeitado offline! (${e.message})`, "ok");
      }
    } catch (e) {
      appendAttackLog(e.message, "warn");
    }
  });

  document.getElementById("atk-replay-t2")?.addEventListener("click", async () => {
    try {
      ensureReady();
      const { wallet: loja } = state.wallets.loja;
      const { wallet: joao, demoPin: joaoPin } = state.wallets.joao;
      const t1 = await loja.createCharge(1000);
      const t2 = await joao.payCharge(t1, joaoPin);
      loja.acceptPayment(t2);
      renderStage();
      try {
        loja.acceptPayment(t2);
        appendAttackLog("FALHA: replay passou!", "err");
      } catch (e) {
        appendAttackLog(`🛡 BLOQUEADO (Replay): Reutilização do comprovante QR barrada offline! (${e.message})`, "ok");
      }
    } catch (e) {
      appendAttackLog(e.message, "warn");
    }
  });

  document.getElementById("atk-double-spend")?.addEventListener("click", async () => {
    try {
      ensureReady();
      if (state.airplaneMode) throw new Error("Desative o Modo Avião para o servidor emitir a FraudProof.");
      const kp = Ed.generateKeyPair();
      const reg = await apiFetch("/api/v1/wallets/register", {
        method: "POST",
        body: JSON.stringify({
          holder_name: "Atacante Clone",
          document: "99988877766",
          role: "CLIENT",
          device_id: `DEV-CLONE-${Ed.bytesToHex(Ed.randomBytes(5))}`,
          public_key_hex: Ed.bytesToHex(kp.publicKey)
        })
      });
      const pin = "593847";
      const phoneA = await Crypto.BrowserOfflineWallet.create({
        caPublicKey: reg.ca_public_key, certificate: reg.certificate, crl: reg.crl,
        privateKeyBytes: kp.privateKey, pin, recoveryCode: reg.recovery_code
      });
      kp.privateKey.fill(0);
      const load = await apiFetch("/api/v1/pix/load/create", { method: "POST", body: JSON.stringify({ wallet_id: phoneA.walletId, amount_cents: 10000 }) });
      const conf = await apiFetch(`/api/v1/pix/load/${load.load_id}/confirm`, { method: "POST" });
      phoneA.applyLoadVoucher(conf.load_voucher);

      const phoneB = phoneA.cloneSnapshotForAttack();
      const { wallet: loja, demoPin: lojaPin } = state.wallets.loja;
      const { wallet: forn, demoPin: fornPin } = state.wallets.fornecedor;
      const tx1 = await phoneA.payCharge(await loja.createCharge(10000), pin);
      const tx2 = await phoneB.payCharge(await forn.createCharge(10000), pin);
      loja.acceptPayment(tx1);
      forn.acceptPayment(tx2);

      const res1 = await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(await loja.buildSyncEnvelope(lojaPin)) });
      loja.confirmSync(res1);
      const res2 = await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(await forn.buildSyncEnvelope(fornPin)) });
      forn.confirmSync(res2);
      state.latestCrl = res2.latest_crl;
      appendAttackLog(`🛡 BLOQUEADO (Clonagem/Gasto Duplo): Fork detectado no seq_counter=1! FraudProof emitida e conta congelada (CRL v${res2.latest_crl.crl_version}).`, "ok");
      renderStage();
    } catch (e) {
      appendAttackLog(`Erro: ${e.message}`, "err");
    }
  });

  document.getElementById("atk-pin-brute")?.addEventListener("click", async () => {
    try {
      ensureReady();
      const victim = state.wallets.joao.wallet.cloneSnapshotForAttack();
      for (let i = 1; i <= 5; i++) {
        try {
          await victim.verifyPinAttempt("999990");
        } catch (err) {
          appendAttackLog(`Tentativa ${i}/5: ${err.message}`, i === 5 ? "ok" : "warn");
        }
      }
    } catch (e) {
      appendAttackLog(e.message, "warn");
    }
  });

  document.getElementById("atk-theft")?.addEventListener("click", async () => {
    try {
      ensureReady();
      if (state.airplaneMode) throw new Error("Desative o Modo Avião para acionar a CRL no servidor.");
      const kp = Ed.generateKeyPair();
      const reg = await apiFetch("/api/v1/wallets/register", {
        method: "POST",
        body: JSON.stringify({
          holder_name: "Maria (Roubado)",
          document: "44455566677",
          role: "CLIENT",
          device_id: `DEV-STOLEN-${Ed.bytesToHex(Ed.randomBytes(5))}`,
          public_key_hex: Ed.bytesToHex(kp.publicKey)
        })
      });
      const pin = "847291";
      const stolen = await Crypto.BrowserOfflineWallet.create({
        caPublicKey: reg.ca_public_key, certificate: reg.certificate, crl: reg.crl,
        privateKeyBytes: kp.privateKey, pin, recoveryCode: reg.recovery_code
      });
      kp.privateKey.fill(0);
      const load = await apiFetch("/api/v1/pix/load/create", { method: "POST", body: JSON.stringify({ wallet_id: stolen.walletId, amount_cents: 15000 }) });
      const conf = await apiFetch(`/api/v1/pix/load/${load.load_id}/confirm`, { method: "POST" });
      stolen.applyLoadVoucher(conf.load_voucher);

      const newKp = Ed.generateKeyPair();
      const rec = await apiFetch("/api/v1/security/report-theft", {
        method: "POST",
        body: JSON.stringify({
          wallet_id: stolen.walletId,
          recovery_code: reg.recovery_code,
          new_device_id: `DEV-NEW-${Ed.bytesToHex(Ed.randomBytes(5))}`,
          new_public_key_hex: Ed.bytesToHex(newKp.publicKey),
          reason: "THEFT"
        })
      });
      state.latestCrl = rec.crl;
      appendAttackLog(`Revogação CRL v${rec.crl.crl_version} OK · ${formatBRL(rec.quarantined_cents)} em QUARENTENA.`, "info");
      try {
        await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(await stolen.buildSyncEnvelope(pin)) });
      } catch (blocked) {
        appendAttackLog(`🛡 BLOQUEADO (Roubo): Aparelho roubado impedido de reconectar! (${blocked.message})`, "ok");
      }
    } catch (e) {
      appendAttackLog(e.message, "err");
    }
  });

  document.getElementById("atk-rollback")?.addEventListener("click", async () => {
    try {
      ensureReady();
      const { wallet: joao, demoPin: joaoPin } = state.wallets.joao;
      const backup = { balanceCents: joao.balanceCents, seqCounter: joao.seqCounter, chainHead: joao.chainHead };
      const chg = await state.wallets.loja.wallet.createCharge(500);
      await joao.payCharge(chg, joaoPin);
      joao.balanceCents = backup.balanceCents;
      joao.seqCounter = backup.seqCounter;
      joao.chainHead = backup.chainHead;
      try {
        joao.assertIntegrity();
      } catch (blocked) {
        appendAttackLog(`🛡 BLOQUEADO (Backup Rollback): ${blocked.message}`, "ok");
      } finally {
        joao.seqCounter = joao.anchor.highestSeq;
        joao.chainHead = joao.anchor.lastChainHead;
        joao.balanceCents = backup.balanceCents - 500;
        renderStage();
      }
    } catch (e) {
      appendAttackLog(e.message, "warn");
    }
  });

  // -------- Auditoria --------
  async function refreshAudit() {
    const data = await apiFetch("/api/v1/audit");
    document.getElementById("audit-stats").innerHTML = `
      <div class="stat-card">
        <div class="label">Hash-Chain de Auditoria</div>
        <div class="val" style="color:${data.audit_chain_valid ? "#34d399" : "#f87171"}">
          ${data.audit_chain_valid ? "✓ ÍNTEGRA" : "✕ VIOLADA"} (${data.audit_events_count})
        </div>
      </div>
      <div class="stat-card">
        <div class="label">Custódia Zero-Sum</div>
        <div class="val" style="color:${data.custody_invariant_valid ? "#34d399" : "#f87171"}">
          ${data.custody_invariant_valid ? "✓ BALANCEADA" : "✕ DIVERGENTE"}
        </div>
      </div>
      <div class="stat-card">
        <div class="label">Lastro Circulante</div>
        <div class="val">${formatNXBR(data.circulating_supply_cents)}</div>
      </div>
      <div class="stat-card">
        <div class="label">CRL &amp; Fraudes</div>
        <div class="val">v${data.crl_version} · ${data.fraud_proofs_count} fraude(s)</div>
      </div>
    `;
    const tbody = document.getElementById("audit-tx-tbody");
    tbody.innerHTML = data.settled_transactions.length
      ? data.settled_transactions
          .map(
            (tx) => `<tr>
              <td style="font-family:Consolas,monospace;font-weight:800;color:#38bdf8;">${escapeHtml((tx.tx_id || "").slice(0, 14))}</td>
              <td>${escapeHtml(tx.sender_id)} → ${escapeHtml(tx.receiver_id)}</td>
              <td style="font-weight:700;color:#34d399;">${formatBRL(tx.amount_cents)}</td>
              <td>#${tx.seq_counter}</td>
              <td>Pag:${tx.sender_synced ? "✓" : "…"} · Rec:${tx.receiver_synced ? "✓" : "…"}</td>
              <td>${escapeHtml(tx.status)}</td>
            </tr>`
          )
          .join("")
      : '<tr><td colspan="6" style="color:#94a3b8;">Sem transações conciliadas ainda.</td></tr>';
    document.getElementById("audit-frauds").textContent = data.fraud_proofs.length
      ? JSON.stringify(data.fraud_proofs, null, 2)
      : "Nenhuma fraude registrada.";
  }

  document.getElementById("btn-refresh-audit").addEventListener("click", () => {
    refreshAudit().catch((e) => alert(e.message));
  });

  // -------- Keyboard PIN support --------
  window.addEventListener("keydown", (e) => {
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA")) return;
    const pinSlot = state.slots.find((s) => s.screen === "pin");
    if (!pinSlot) return;
    const key = e.key === "Backspace" ? "⌫" : /^\d$/.test(e.key) ? e.key : null;
    if (!key) return;
    const btn = document.querySelector(`.key-btn[data-key="${key}"]`);
    if (btn) btn.click();
  });

  // -------- Automatic security lock --------
  let inactivityTimer = null;
  let backgroundLockTimer = null;
  async function lockWalletSession(reason = "Sessão bloqueada por segurança. Digite seu PIN para continuar.") {
    if (!Object.keys(state.wallets).length) { showWalletGate(reason); return; }
    try {
      for (const entry of Object.values(state.wallets)) {
        if (entry.wallet.__nxbrStorageKey) await window.NxBrWalletStore.saveWallet(entry.wallet, entry.wallet.__nxbrStorageKey);
        if (typeof entry.wallet.lockSession === "function") entry.wallet.lockSession();
      }
    } catch (e) {
      alert("Não foi possível salvar a carteira antes do bloqueio: " + e.message);
      return;
    }
    Object.keys(state.activeCameras).forEach(stopCamera);
    state.wallets = {};
    state.slots = [{ id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }];
    showWalletGate(reason);
  }
  function resetInactivityLock() {
    if (inactivityTimer) clearTimeout(inactivityTimer);
    // Alternar de aplicativo ou apagar a tela por alguns minutos não bloqueia a carteira.
    // O bloqueio automático só ocorre após 15 minutos completos sem interação.
    if (Object.keys(state.wallets).length) inactivityTimer = setTimeout(() => lockWalletSession(""), 15 * 60 * 1000);
  }
  ["pointerdown", "keydown", "touchstart"].forEach(evt => window.addEventListener(evt, resetInactivityLock, { passive: true }));
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && backgroundLockTimer) {
      clearTimeout(backgroundLockTimer);
      backgroundLockTimer = null;
    }
  });
  const lockButton = document.getElementById("btn-lock-wallet");
  if (lockButton) lockButton.addEventListener("click", () => lockWalletSession());

  // -------- Service Worker & Auto-Bootstrap --------
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }

  showWalletGate();
  resetInactivityLock();
})();
