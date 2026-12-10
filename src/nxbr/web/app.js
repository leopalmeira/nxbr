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

  async function apiFetch(path, options = {}) {
    if (state.airplaneMode) {
      throw new Error("Modo Avião ativo: esta ação exige conexão com a internet.");
    }
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || data.error || `Erro HTTP ${resp.status}`);
    return data;
  }

  function stopCamera(slotId) {
    const stream = state.activeCameras[slotId];
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      delete state.activeCameras[slotId];
    }
  }

  function setScreen(slot, screen, data = {}) {
    stopCamera(slot.id);
    slot.screen = screen;
    slot.data = data;
    renderStage();
  }

  async function showWalletGate(message = "") {
    document.body.classList.add("nxbr-locked", "nxbr-splash-home");
    const stage = document.getElementById("phones-stage");
    let saved = [];
    try { saved = await window.NxBrWalletStore.listWallets(); } catch (e) { message = e.message; }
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
          <p class="nxbr-splash-subtitle">Moeda Digital Offline</p>
          <p class="nxbr-splash-claim">Segura <i>•</i> Descentralizada <i>•</i> Sem Internet</p>
          <p class="nxbr-splash-motto">Sua liberdade financeira<br>em suas mãos!</p>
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
            <p class="nxbr-auth-intro">Acesse sua carteira NXBR.</p>
            ${saved.length ? '<label class="nxbr-input-wrap"><span>✉</span><input id="nxbr-login-email" type="email" autocomplete="email" placeholder="E-mail" aria-label="E-mail" required></label><label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-unlock-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="current-password" placeholder="Senha de 6 dígitos" aria-label="Senha"></label><button id="nxbr-unlock" class="cta-btn" type="button">Entrar</button><button id="nxbr-biometric" class="cta-secondary" type="button" hidden>◉ Entrar com Biometria</button>' : '<p class="nxbr-empty">Ainda não existe uma carteira salva neste aparelho.</p><button type="button" class="cta-btn" data-auth-tab="register">Criar minha carteira</button>'}
            <button type="button" class="nxbr-recover-link" data-auth-tab="recover">Esqueci minha senha / Recuperar carteira</button>
            <button type="button" class="nxbr-recover-link" data-auth-tab="recover">Recuperar carteira em outro aparelho</button>
          </div>
          <div id="nxbr-register-panel" class="nxbr-auth-panel" hidden>
            <button type="button" class="nxbr-back-link" data-auth-tab="home">← Voltar</button>
            <div class="nxbr-auth-brand"><span class="nxbr-auth-mark">N</span><strong>NXBR</strong></div>
            <p class="nxbr-auth-intro">Crie sua conta de forma simples e segura.</p>
            <label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-name" autocomplete="name" placeholder="Nome completo" aria-label="Nome completo"></label>
            <label class="nxbr-input-wrap"><span>◉</span><input id="nxbr-whatsapp" type="tel" inputmode="tel" autocomplete="tel" placeholder="WhatsApp" aria-label="WhatsApp"></label>
            <label class="nxbr-input-wrap"><span>✉</span><input id="nxbr-email" type="email" autocomplete="email" placeholder="E-mail" aria-label="E-mail"></label>
            <label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-new-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password" placeholder="Senha (6 dígitos)" aria-label="Senha"></label>
            <label class="nxbr-input-wrap"><span>♙</span><input id="nxbr-confirm-pin" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password" placeholder="Confirmar senha" aria-label="Confirmar senha"></label>
            <input id="nxbr-role" type="hidden" value="CLIENT">
            <button id="nxbr-create" class="cta-btn" type="button">Cadastrar</button>
            <p class="nxbr-auth-note nxbr-security-note">♢ Seus dados são protegidos com criptografia avançada.</p>
          </div>
          <div id="nxbr-recover-panel" class="nxbr-auth-panel" hidden>
            <button type="button" class="nxbr-back-link" data-auth-tab="login">← Voltar ao acesso</button>
            <h2>Recuperar carteira</h2>
            <p class="nxbr-auth-note">Use esta opção em um novo aparelho, com internet.</p>
            <label for="nxbr-recover-wallet">Identificador da carteira</label><input id="nxbr-recover-wallet" class="code-entry-input" autocomplete="off" placeholder="NXBR-USER-...">
            <label for="nxbr-recover-code">Código de recuperação</label><input id="nxbr-recover-code" class="code-entry-input" type="password" autocomplete="off" placeholder="Seu código de recuperação">
            <label for="nxbr-recover-pin">Nova senha de 6 dígitos</label><input id="nxbr-recover-pin" class="code-entry-input" type="password" inputmode="numeric" maxlength="6" autocomplete="new-password" placeholder="Crie uma nova senha">
            <button id="nxbr-recover" class="cta-btn" type="button">Recuperar carteira</button>
            <p class="nxbr-auth-note">O aparelho anterior será revogado no servidor quando a recuperação for concluída online. Limites de segurança offline continuam necessários.</p>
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
      document.getElementById("nxbr-recover-panel").hidden = tab !== "recover";
    }));
    // Direct entry: new devices start at registration; existing local wallets go to login.
    const requestedSignup = new URLSearchParams(window.location.search).get("cadastro") === "1";
    const initialAuthTab = requestedSignup || !saved.length ? "register" : "login";
    const initialAuthButton = document.querySelector('[data-auth-tab="' + initialAuthTab + '"]');
    if (initialAuthButton) initialAuthButton.click();
    const unlock = document.getElementById("nxbr-unlock");
    if (unlock) unlock.onclick = async () => {
      unlock.disabled = true;
      try {
        const wallet = await window.NxBrWalletStore.unlockWalletByEmail(document.getElementById("nxbr-login-email").value, document.getElementById("nxbr-unlock-pin").value);
        state.caPublicKey = wallet.caPublicKey; state.latestCrl = wallet.crl;
        state.wallets = { current: { wallet, demoPin: null } };
        state.slots = [{ id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }];
        state.layoutMode = "single"; renderStage(); resetInactivityLock();
      } catch (e) { showWalletGate(e.message); }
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
        const reg = await apiFetch("/api/v1/wallets/register", { method: "POST", body: JSON.stringify({ holder_name, whatsapp, email, role, device_id, public_key_hex: Ed.bytesToHex(kp.publicKey) }) });
        const wallet = await Crypto.BrowserOfflineWallet.create({ caPublicKey: reg.ca_public_key, certificate: reg.certificate, crl: reg.crl, privateKeyBytes: kp.privateKey, pin, recoveryCode: reg.recovery_code });
        kp.privateKey.fill(0);
        const storage = await window.NxBrWalletStore.createContext(pin);
        Object.defineProperty(wallet, "__nxbrStorageKey", { value: storage.key });
        Object.defineProperty(wallet, "__nxbrStorageSalt", { value: storage.saltHex });
        await wallet.unlockSession(pin);
        await window.NxBrWalletStore.saveWallet(wallet, storage.key, { email, whatsapp });
        state.caPublicKey = reg.ca_public_key; state.latestCrl = reg.crl;
        state.wallets = { current: { wallet, demoPin: null } };
        state.slots = [{ id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }];
        state.layoutMode = "single"; renderStage(); resetInactivityLock();
        alert("Carteira criada. Guarde seu código de recuperação em local seguro: " + reg.recovery_code);
      } catch (e) { showWalletGate(e.message); }
    };

    const recover = document.getElementById("nxbr-recover");
    if (recover) recover.onclick = async () => {
      recover.disabled = true;
      let kp = null;
      try {
        if (!navigator.onLine) throw new Error("A recuperação contra roubo exige internet.");
        const walletId = document.getElementById("nxbr-recover-wallet").value.trim();
        const recoveryCode = document.getElementById("nxbr-recover-code").value.trim();
        const pin = document.getElementById("nxbr-recover-pin").value;
        Crypto.validatePin(pin, true);
        if (!/^NXBR-[A-Z0-9_-]{4,40}$/.test(walletId) || recoveryCode.length < 8) throw new Error("Informe o ID da carteira e o código de recuperação válidos.");
        kp = Ed.generateKeyPair();
        const deviceId = "DEV-" + Ed.bytesToHex(Ed.randomBytes(12));
        const result = await apiFetch("/api/v1/security/report-theft", { method: "POST", body: JSON.stringify({ wallet_id: walletId, recovery_code: recoveryCode, new_device_id: deviceId, new_public_key_hex: Ed.bytesToHex(kp.publicKey), reason: "THEFT" }) });
        const ca = await apiFetch("/api/v1/ca");
        const wallet = await Crypto.BrowserOfflineWallet.create({ caPublicKey: ca.ca_public_key, certificate: result.new_certificate, crl: result.crl, privateKeyBytes: kp.privateKey, pin, recoveryCode: result.new_recovery_code });
        kp.privateKey.fill(0); kp = null;
        const storage = await window.NxBrWalletStore.createContext(pin);
        Object.defineProperty(wallet, "__nxbrStorageKey", { value: storage.key });
        Object.defineProperty(wallet, "__nxbrStorageSalt", { value: storage.saltHex });
        await wallet.unlockSession(pin);
        await window.NxBrWalletStore.saveWallet(wallet, storage.key);
        state.caPublicKey = ca.ca_public_key; state.latestCrl = result.crl;
        state.wallets = { current: { wallet, demoPin: null } };
        state.slots = [{ id: "slotA", walletKey: "current", screen: "home", data: {}, hideBalance: false }];
        state.layoutMode = "single"; renderStage(); resetInactivityLock();
        alert("Aparelho antigo revogado no servidor. O saldo sincronizado está em quarentena por segurança. Seu NOVO código de recuperação é: " + result.new_recovery_code + "\nGuarde-o fora do celular. O código anterior foi invalidado.");
      } catch (e) { if (kp?.privateKey) kp.privateKey.fill(0); showWalletGate(e.message); }
      finally { const btn = document.getElementById("nxbr-recover"); if (btn) btn.disabled = false; }
    };
  }

  // -------- Navigation & Mode Controls --------
  document.querySelectorAll(".nav-pill[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-pill[data-view]").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".view-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(`view-${btn.dataset.view}`).classList.add("active");
      if (btn.dataset.view === "audit" && !state.airplaneMode) {
        refreshAudit().catch(() => {});
      }
    });
  });

  document.getElementById("btn-airplane").addEventListener("click", () => {
    state.airplaneMode = !state.airplaneMode;
    document.getElementById("btn-airplane").classList.toggle("offline", state.airplaneMode);
    document.getElementById("offline-strip").classList.toggle("show", state.airplaneMode);
    document.getElementById("airplane-text").textContent = state.airplaneMode ? "✈ MODO AVIÃO" : "● ONLINE";
    renderStage();
  });

  // Os controles de layout sao opcionais na interface mobile.
  // Um botao ausente nao pode interromper o bootstrap da carteira.
  const modeSingleButton = document.getElementById("mode-single");
  if (modeSingleButton) {
    modeSingleButton.addEventListener("click", () => {
      state.layoutMode = "single";
      modeSingleButton.classList.add("active");
      const modeDualButton = document.getElementById("mode-dual");
      if (modeDualButton) modeDualButton.classList.remove("active");
      renderStage();
    });
  }

  const resetDemoButton = document.getElementById("btn-reset-demo");
  if (resetDemoButton) resetDemoButton.hidden = true;

  // -------- Render Phone Stage --------
  function renderStage() {
    document.body.classList.remove("nxbr-locked");
    const stage = document.getElementById("phones-stage");
    if (!Object.keys(state.wallets).length) return;
    stage.innerHTML = "";

    const visibleSlots = state.layoutMode === "single" ? [state.slots[0]] : state.slots;
    for (const slot of visibleSlots) {
      stage.appendChild(buildPhoneElement(slot));
    }
  }

  function buildPhoneElement(slot) {
    const entry = state.wallets[slot.walletKey];
    const { wallet, demoPin } = entry;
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

    // ===================== 1. TELA INICIAL (HOME) =====================
    if (slot.screen === "home") {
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
          <div class="wallet-balance">${slot.hideBalance ? "NXBR •••••" : formatNXBR(wallet.balanceCents)}</div>
          <div class="wallet-equivalent">${slot.hideBalance ? "≈ R$ •••••" : formatEquivalentBRL(wallet.balanceCents)}</div>
          <div class="wallet-card-foot">
            <span>Carteira protegida · Ed25519</span>
            <span>${state.airplaneMode ? "Pronta offline" : "Sincronizável"}</span>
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
        </div>

        <div class="secondary-row">
          <button class="mini-btn" type="button" data-act="go-history">Histórico</button>
          <button class="mini-btn" type="button" data-act="go-settings">Configurações</button>
          <button class="mini-btn" type="button" data-act="go-sync" ${state.airplaneMode ? "disabled" : ""}>Sincronizar (${pendingCount})</button>
        </div>

        <div class="section-head">
          <span>Últimas movimentações</span>
          ${!state.airplaneMode ? '<button class="copy-mini" type="button" data-act="go-withdraw" style="font-size:0.68rem;">Sacar Pix</button>' : ""}
        </div>
        <div class="tx-list">
          ${
            wallet.ledger.length === 0
              ? '<div style="text-align:center;color:#64748b;font-size:0.84rem;padding:1.2rem 0;">Nenhuma movimentação ainda.</div>'
              : wallet.ledger
                  .slice(0, 6)
                  .map((item) => {
                    const isPos = item.amountCents >= 0;
                    const labelMap = { LOAD: "Carga Pix", CREDIT: "Recebido", DEBIT: "Pago", WITHDRAW: "Saque Pix" };
                    return `
                      <div class="tx-item">
                        <div>
                          <div class="tx-title">${escapeHtml(item.counterparty)}</div>
                          <div class="tx-meta">
                            ${escapeHtml(labelMap[item.type] || item.type)} · ${formatTime(item.ts)} ·
                            <span style="color:${item.status === "SYNCED" ? "#34d399" : "#fbbf24"}">${item.status === "SYNCED" ? "Conciliado" : "Offline"}</span>
                          </div>
                        </div>
                        <div class="tx-val ${isPos ? "val-in" : "val-out"}">
                          ${isPos ? "+" : ""}${formatBRL(item.amountCents)}
                        </div>
                      </div>`;
                  })
                  .join("")
          }
        </div>
        <div class="nxbr-bottom-nav">
          <button class="active" type="button" data-nav="home"><span>⌂</span>Início</button>
          <button type="button" data-nav="history"><span>⇄</span>Transações</button>
          <button type="button" data-nav="wallet"><span>▣</span>Carteira</button>
          <button type="button" data-nav="settings"><span>☷</span>Mais</button>
        </div>
      `;

      el.querySelectorAll("[data-nav]").forEach(b => b.onclick = () => {
        if (b.dataset.nav === "history") setScreen(slot, "history");
        else if (b.dataset.nav === "settings") setScreen(slot, "settings");
        else if (b.dataset.nav === "wallet") setScreen(slot, "home");
        else setScreen(slot, "home");
      });
      el.querySelector('[data-act="toggle-eye"]').onclick = () => {
        slot.hideBalance = !slot.hideBalance;
        renderStage();
      };
      el.querySelector('[data-act="go-charge"]').onclick = () => setScreen(slot, "charge-amount", { amount: "" });
      el.querySelector('[data-act="go-pay"]').onclick = () => setScreen(slot, "pay-input", { code: "" });
      el.querySelector('[data-act="go-history"]').onclick = () => setScreen(slot, "history");
      el.querySelector('[data-act="go-settings"]').onclick = () => setScreen(slot, "settings");
      el.querySelector('[data-act="go-receive"]').onclick = () => setScreen(slot, "receive-input", { code: "" });
      el.querySelector('[data-act="go-pix-load"]').onclick = () => setScreen(slot, "pix-load", { amount: "100,00" });
      el.querySelector('[data-act="go-sync"]').onclick = () => setScreen(slot, "pin", { action: "sync", pin: "" });
      const wBtn = el.querySelector('[data-act="go-withdraw"]');
      if (wBtn) wBtn.onclick = () => setScreen(slot, "pix-withdraw", { amount: "50,00", pixKey: "meu-pix@banco.br" });
      return;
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

      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");
      el.querySelectorAll(".value-chip").forEach((chip) => {
        chip.onclick = () => {
          inp.value = chip.dataset.val;
          inp.focus();
        };
      });

      const generate = async () => {
        try {
          const cents = parseReaisToCents(inp.value);
          const token1 = await wallet.createCharge(cents);
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          const qrStr = Crypto.encodeQrPacket("NX1", token1);
          state.latestChargeOnScreen = { token: token1, qr: qrStr };
          setScreen(slot, "charge-qr", { token: token1, qr: qrStr });
        } catch (err) {
          setScreen(slot, "charge-amount", { amount: inp.value, error: err.message });
        }
      };

      el.querySelector('[data-act="submit-charge"]').onclick = generate;
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") generate();
      });
      return;
    }

    // ===================== 3. COBRAR — QR CODE + CHAVE ALEATÓRIA =====================
    if (slot.screen === "charge-qr") {
      const { token, qr } = slot.data;
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Início</button>
          <span class="screen-title">Cobrança Pronta</span>
        </div>
        <div class="qr-card">
          <div style="font-size:0.84rem;color:#94a3b8;">Compartilhe seu QR Code para receber NXBR. A chave curta identifica a cobrança quando há canal local entre os aparelhos.</div>
          <div class="qr-amount-big">${formatNXBR(token.amount_cents)}</div>
          <div class="qr-white-frame">${QR.renderSvg(qr)}</div>
          <div class="key-label">Chave Aleatória</div>
          <div class="random-key-box">
            <span class="random-key-text">${escapeHtml(token.short_code)}</span>
            <button class="copy-mini" type="button" data-act="copy-key">Copiar</button>
          </div>
          <div style="font-size:0.74rem;color:#64748b;margin-top:0.35rem;">Assinatura Ed25519 ativa · Válido por 5 min</div>
        </div>
        ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="publish-charge-nfc">Disponibilizar cobrança por NFC</button>' : '<div class="nxbr-pix-status">NFC entre celulares disponível no aplicativo Android NxBr compatível. Sem NFC, use o QR Code — também funciona offline.</div>'}
        <button class="cta-btn" type="button" data-act="go-receive">Cliente pagou? Confirmar Recebimento</button>
        <button class="cta-secondary" type="button" data-act="new-charge">Gerar outra cobrança</button>
      `;

      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");
      el.querySelector('[data-act="new-charge"]').onclick = () => setScreen(slot, "charge-amount", { amount: "" });
      el.querySelector('[data-act="go-receive"]').onclick = () => setScreen(slot, "receive-input", { code: "" });
      const publishChargeNfc = el.querySelector('[data-act="publish-charge-nfc"]');
      if (publishChargeNfc) {
        publishChargeNfc.onclick = () => {
          try { publishNfcToken("CHARGE", token); publishChargeNfc.textContent = "Cobrança disponível — aproxime o celular pagador"; }
          catch (err) { alert(err.message); }
        };
        try { publishNfcToken("CHARGE", token); publishChargeNfc.textContent = "NFC pronto — aproxime o pagador"; }
        catch (_err) { publishChargeNfc.textContent = "Ativar NFC"; }
      }
      const copyBtn = el.querySelector('[data-act="copy-key"]');
      copyBtn.onclick = () => {
        navigator.clipboard?.writeText(token.short_code);
        copyBtn.textContent = "Copiado ✓";
        setTimeout(() => (copyBtn.textContent = "Copiar"), 1500);
      };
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
                   ⚡ Ler cobrança disponível neste aparelho (${escapeHtml(state.latestChargeOnScreen.token.short_code)})
                 </button>`
              : ""
          }
          <div id="cam-msg-${slot.id}" style="font-size:0.74rem;color:#94a3b8;margin-top:0.45rem;">
            Aponte a câmera para o QR Code da cobrança
          </div>
        </div>

        <div class="code-entry-box">
          <div style="font-size:0.84rem;font-weight:700;text-align:center;">Ou digite a chave de 8 caracteres</div>
          <div class="nxbr-pix-status">Para dois celulares offline, digite a chave e confirme aproximando os aparelhos por NFC no Android compatível, ou leia o QR Code completo.</div>
          <input id="pay-code-${slot.id}" class="code-entry-input" type="text" placeholder="XXXX-XXXX" value="${escapeHtml(slot.data.code || "")}" autocomplete="off" />
          <button class="cta-btn" type="button" data-act="continue-code">Usar código já disponível nesta carteira</button>
          ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="continue-nfc-code">Confirmar chave aproximando por NFC</button>' : ''}
        </div>
      `;

      const inp = el.querySelector(`#pay-code-${slot.id}`);
      inp.addEventListener("input", () => { slot.data.code = inp.value; });
      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");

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
        catch (err) { setScreen(slot, "pay-input", { code: inp.value, error: err.message }); }
      };

      el.querySelector('[data-act="continue-code"]').onclick = () => proceedWithInput(inp.value);
      const keyedChargeNfc = el.querySelector('[data-act="continue-nfc-code"]');
      if (keyedChargeNfc) keyedChargeNfc.onclick = async () => {
        const enteredCode = Crypto.normalizeShortCode(inp.value);
        if (!enteredCode) { setScreen(slot, "pay-input", { code: inp.value, error: "Digite os 8 caracteres da chave de cobrança antes de aproximar." }); return; }
        keyedChargeNfc.disabled = true;
        try {
          const token = await readNfcToken("CHARGE");
          if (Crypto.normalizeShortCode(token.short_code) !== enteredCode) throw new Error("A chave digitada não corresponde à cobrança transmitida por NFC.");
          proceedWithInput(token);
        } catch (err) { setScreen(slot, "pay-input", { code: inp.value, error: err.message }); }
      };
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") proceedWithInput(inp.value);
      });

      const nearbyBtn = el.querySelector('[data-act="scan-nearby"]');
      if (nearbyBtn) {
        nearbyBtn.onclick = () => proceedWithInput(state.latestChargeOnScreen.qr);
      }

      el.querySelector('[data-act="start-scan"]').onclick = () =>
        startQrScanner(slot, el.querySelector(`#cam-video-${slot.id}`), el.querySelector(`#cam-msg-${slot.id}`), proceedWithInput);
      return;
    }

    // ===================== 5. PAGAR — MOSTRA NOME DA PESSOA E VALOR =====================
    if (slot.screen === "pay-confirm") {
      const { preview } = slot.data;
      const { charge, balanceAfterCents, sufficientFunds } = preview;
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="back">← Voltar</button>
          <span class="screen-title">Confirmar Pagamento</span>
        </div>
        ${errHtml}
        <div class="confirm-card">
          <div class="verified-badge">✓ Identidade Verificada Offline</div>
          <div class="recipient-label">Você está pagando para</div>
          <div class="recipient-name">${escapeHtml(charge.receiver_name)}</div>
          <div class="recipient-label">Valor</div>
          <div class="confirm-amount">${formatNXBR(charge.amount_cents)}</div>
          <div class="confirm-balance-diff">
            Saldo atual: <strong>${formatNXBR(wallet.balanceCents)}</strong><br/>
            Saldo após pagar: <strong style="color:${sufficientFunds ? "#34d399" : "#f87171"}">${formatNXBR(balanceAfterCents)}</strong>
          </div>
        </div>
        ${
          sufficientFunds
            ? '<button class="cta-btn" type="button" data-act="go-pin">Pagar Agora (Digitar PIN)</button>'
            : '<div class="error-toast">Saldo insuficiente para concluir este pagamento.</div>'
        }
        <button class="cta-secondary" type="button" data-act="cancel">Cancelar</button>
      `;

      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "pay-input", { code: "" });
      el.querySelector('[data-act="cancel"]').onclick = () => setScreen(slot, "home");
      const pinBtn = el.querySelector('[data-act="go-pin"]');
      if (pinBtn) {
        pinBtn.onclick = () => setScreen(slot, "pin", { action: "pay", charge, pin: "" });
      }
      return;
    }

    // ===================== 6. TECLADO SEGURO PIN (6 DÍGITOS) =====================
    if (slot.screen === "pin") {
      const pinVal = slot.data.pin || "";
      const titleMap = {
        pay: `Pagar ${formatBRL(slot.data.charge.amount_cents)} para ${slot.data.charge.receiver_name}`,
        sync: "Sincronizar carteira com servidor",
        withdraw: `Sacar ${formatNXBR(slot.data.amountCents)} via Pix`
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
        <div class="pin-hint">PIN protegido · Digite seu PIN para autorizar a operação</div>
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

      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");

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
          setScreen(slot, "pin", { ...slot.data, pin: "", error: err.message });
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
      el.innerHTML = `
        <div class="screen-nav">
          <button class="back-btn" type="button" data-act="home">← Início</button>
          <span class="screen-title">Comprovante</span>
        </div>
        <div class="qr-card">
          <div class="verified-badge">✓ Pagamento Autorizado Offline</div>
          <div style="font-size:0.86rem;color:#cbd5e1;">Para <strong>${escapeHtml(receiverName)}</strong></div>
          <div class="qr-amount-big">${formatNXBR(token.amount_cents)}</div>
          <div style="font-size:0.78rem;color:#94a3b8;margin-bottom:0.55rem;">Mostre este QR Code ao recebedor para validar offline:</div>
          <div class="qr-white-frame">${QR.renderSvg(qr)}</div>
          ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="publish-payment-nfc">Disponibilizar comprovante por NFC</button>' : ''}
          <div class="key-label">Chave de Confirmação</div>
          <div class="random-key-box pay">
            <span class="random-key-text">${escapeHtml(token.short_code)}</span>
            <button class="copy-mini" type="button" data-act="copy-key">Copiar</button>
          </div>
        </div>
        <button class="cta-btn" type="button" data-act="done">Concluir</button>
      `;

      el.querySelector('[data-act="home"]').onclick = () => setScreen(slot, "home");
      el.querySelector('[data-act="done"]').onclick = () => setScreen(slot, "home");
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
      const copyBtn = el.querySelector('[data-act="copy-key"]');
      copyBtn.onclick = () => {
        navigator.clipboard?.writeText(token.short_code);
        copyBtn.textContent = "Copiado ✓";
        setTimeout(() => (copyBtn.textContent = "Copiar"), 1500);
      };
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
                   ⚡ Ler comprovante disponível neste aparelho (${escapeHtml(state.latestPaymentOnScreen.token.short_code)})
                 </button>`
              : ""
          }
          <div id="cam-msg-${slot.id}" style="font-size:0.74rem;color:#94a3b8;margin-top:0.45rem;">
            Validação criptográfica 100% offline
          </div>
        </div>

        <div class="code-entry-box">
          <div style="font-size:0.84rem;font-weight:700;text-align:center;">Ou digite a chave de confirmação de 8 caracteres</div>
          <div class="nxbr-pix-status">A chave de 8 caracteres identifica o pagamento. A validação exige o comprovante assinado completo, recebido por NFC no Android compatível ou pelo QR Code offline.</div>
          <input id="rec-code-${slot.id}" class="code-entry-input" type="text" placeholder="XXXX-XXXX" value="${escapeHtml(slot.data.code || "")}" autocomplete="off" />
          <button class="cta-btn" type="button" data-act="validate-pay">Usar comprovante já disponível nesta carteira</button>
          ${window.NxBrNfc && window.NxBrNfc.available ? '<button class="cta-secondary" type="button" data-act="validate-nfc-code">Confirmar chave aproximando por NFC</button>' : ''}
        </div>
      `;

      const inp = el.querySelector(`#rec-code-${slot.id}`);
      inp.addEventListener("input", () => { slot.data.code = inp.value; });
      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");

      const acceptInput = async (rawVal) => {
        try {
          const paid = wallet.acceptPayment(rawVal);
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          setScreen(slot, "success", {
            title: "Pagamento Realizado!",
            amount: `+ ${formatNXBR(paid.amount_cents)}`,
            subtitle: `De: ${paid.sender_cert.holder_name} · Saldo já disponível para usar offline!`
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
        catch (err) { setScreen(slot, "receive-input", { code: inp.value, error: err.message }); }
      };
      const keyedPaymentNfc = el.querySelector('[data-act="validate-nfc-code"]');
      if (keyedPaymentNfc) keyedPaymentNfc.onclick = async () => {
        const enteredCode = Crypto.normalizeShortCode(inp.value);
        if (!enteredCode) { setScreen(slot, "receive-input", { code: inp.value, error: "Digite os 8 caracteres da chave de confirmação antes de aproximar." }); return; }
        keyedPaymentNfc.disabled = true;
        try {
          const token = await readNfcToken("PAYMENT");
          if (Crypto.normalizeShortCode(token.short_code) !== enteredCode) throw new Error("A chave digitada não corresponde ao comprovante transmitido por NFC.");
          await acceptInput(token);
        } catch (err) { setScreen(slot, "receive-input", { code: inp.value, error: err.message }); }
      };
      el.querySelector('[data-act="validate-pay"]').onclick = () => acceptInput(inp.value);
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") acceptInput(inp.value);
      });
      const nearbyBtn = el.querySelector('[data-act="scan-nearby"]');
      if (nearbyBtn) nearbyBtn.onclick = () => acceptInput(state.latestPaymentOnScreen.qr);
      el.querySelector('[data-act="start-scan"]').onclick = () =>
        startQrScanner(slot, el.querySelector(`#cam-video-${slot.id}`), el.querySelector(`#cam-msg-${slot.id}`), acceptInput);
      return;
    }

    // ===================== HISTÓRICO DE TRANSAÇÕES =====================
    if (slot.screen === "history") {
      const rows = wallet.ledger.slice().reverse();
      const labelMap = { LOAD: "Adição de saldo", CREDIT: "Recebimento", DEBIT: "Pagamento", WITHDRAW: "Saque Pix" };
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">←</button><span class="screen-title">Histórico de Transações</span></div>
        <div class="history-summary"><span>Total de movimentações</span><strong>${rows.length}</strong></div>
        <div class="tx-list history-list">
          ${rows.length ? rows.map(item => {
            const incoming = item.amountCents >= 0;
            return `<div class="tx-item"><div class="tx-direction ${incoming ? "incoming" : "outgoing"}">${incoming ? "↓" : "↑"}</div><div class="tx-description"><div class="tx-title">${escapeHtml(item.counterparty)}</div><div class="tx-meta">${escapeHtml(labelMap[item.type] || item.type)} · ${formatTime(item.ts)}</div></div><div class="tx-val ${incoming ? "val-in" : "val-out"}">${incoming ? "+" : ""}${formatNXBR(item.amountCents)}</div></div>`;
          }).join("") : '<div class="empty-state">Nenhuma transação registrada ainda.</div>'}
        </div>
        <div class="nxbr-bottom-nav">
          <button type="button" data-nav="home"><span>⌂</span>Início</button><button class="active" type="button" data-nav="history"><span>⇄</span>Transações</button><button type="button" data-nav="wallet"><span>▣</span>Carteira</button><button type="button" data-nav="settings"><span>☷</span>Mais</button>
        </div>`;
      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");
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
        <div class="nxbr-bottom-nav"><button type="button" data-nav="home"><span>⌂</span>Início</button><button type="button" data-nav="history"><span>⇄</span>Transações</button><button type="button" data-nav="wallet"><span>▣</span>Carteira</button><button class="active" type="button" data-nav="settings"><span>☷</span>Mais</button></div>`;
      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");
      el.querySelector('[data-act="lock"]').onclick = () => lockWalletSession();
      el.querySelectorAll("[data-nav]").forEach(b => b.onclick = () => {
        if (b.dataset.nav === "home") setScreen(slot, "home");
        else if (b.dataset.nav === "history") setScreen(slot, "history");
        else if (b.dataset.nav === "wallet") setScreen(slot, "home");
      });
      el.querySelectorAll("[data-setting]").forEach(b => b.onclick = () => {
        const messages = {profile:"Os dados de perfil são vinculados à carteira local.",notifications:"As notificações serão exibidas quando o sistema permitir.",language:"O idioma atual é Português (Brasil).",support:"O suporte NXBR estará disponível pelos canais oficiais.",about:"NXBR — carteira digital com pagamentos presenciais offline."};
        alert(messages[b.dataset.setting]);
      });
      return;
    }

    // ===================== 9. DEPOSITAR PIX (ONLINE) =====================
    if (slot.screen === "pix-load") {
      el.innerHTML = `
        <div class="screen-nav"><button class="back-btn" type="button" data-act="back">← Voltar</button><span class="screen-title">Adicionar saldo</span></div>
        ${errHtml}
        <div class="amount-stage">
          <div class="amount-prompt">Adicione saldo à sua carteira NXBR</div>
          <div class="currency-box"><span class="currency-prefix">NXBR</span><input id="pix-val-${slot.id}" class="currency-input" type="text" inputmode="decimal" value="${escapeHtml(slot.data.amount || "50,00")}" /></div>
          <div class="nxbr-pix-status">A carteira já está pronta para receber saldo. O crédito só será liberado depois que um provedor Pix real confirmar o pagamento e emitir a confirmação assinada.</div>
          <div class="nxbr-pix-status">A integração com o provedor Pix ainda não foi configurada neste ambiente. Nenhum valor será creditado por simulação.</div>
          <button class="cta-btn" type="button" disabled title="Aguardando integração do provedor Pix">Adicionar saldo via Pix — indisponível</button>
          <div class="nxbr-pix-status">Já tem um voucher NxBr assinado, emitido após um pagamento confirmado? Você pode validá-lo e aplicar o crédito mesmo sem internet. O app não cria saldo offline.</div>
          <textarea id="load-voucher-${slot.id}" class="nxbr-pix-code" placeholder="Cole aqui o voucher assinado em JSON"></textarea>
          <button class="cta-btn" type="button" data-act="redeem-offline-voucher">Validar voucher e adicionar saldo</button>
          <button class="mini-btn" style="width:100%;margin-top:.8rem;" type="button" data-act="continue-empty">Continuar sem saldo</button>
        </div>`;
      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");
      el.querySelector('[data-act="continue-empty"]').onclick = () => setScreen(slot, "home");
      el.querySelector('[data-act="redeem-offline-voucher"]').onclick = async () => {
        try {
          if (!wallet.__nxbrStorageKey) throw new Error("Cofre local não desbloqueado.");
          const raw = el.querySelector("#load-voucher-" + slot.id).value.trim();
          if (!raw) throw new Error("Cole o voucher assinado para validar.");
          const voucher = JSON.parse(raw);
          wallet.applyLoadVoucher(voucher);
          await window.NxBrWalletStore.saveWallet(wallet, wallet.__nxbrStorageKey);
          alert("Voucher válido. O crédito assinado foi aplicado e salvo nesta carteira.");
          setScreen(slot, "home");
        } catch (e) {
          slot.data.error = e.message;
          renderSlotScreen(el, slot, wallet, demoPin);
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
          <div style="font-size:0.8rem;color:#94a3b8;">Chave Pix de destino</div>
          <input id="wdw-key-${slot.id}" class="code-entry-input" style="font-size:0.95rem;letter-spacing:0;text-transform:none;" type="text" value="${escapeHtml(slot.data.pixKey || "")}" />
          <div style="font-size:0.8rem;color:#94a3b8;">Valor em NXBR — equivalência de 1 NXBR = R$ 1,00</div>
          <input id="wdw-val-${slot.id}" class="code-entry-input" style="font-size:1.3rem;" type="text" value="${escapeHtml(slot.data.amount || "50,00")}" />
          <button class="cta-btn" type="button" data-act="go-wdw-pin">Continuar (Digitar PIN)</button>
        </div>
      `;
      el.querySelector('[data-act="back"]').onclick = () => setScreen(slot, "home");
      el.querySelector('[data-act="go-wdw-pin"]').onclick = () => {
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
      el.querySelector('[data-act="done"]').onclick = () => setScreen(slot, "home");
    }
  }

  // -------- Camera QR Scanner (BarcodeDetector nativo quando disponível) --------
  async function startQrScanner(slot, videoEl, msgEl, onDetected) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      msgEl.textContent = "Câmera indisponível neste navegador. Digite a chave de 8 caracteres abaixo.";
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
      state.activeCameras[slot.id] = stream;
      videoEl.srcObject = stream;
      videoEl.classList.add("active");
      await videoEl.play();

      if (!("BarcodeDetector" in window)) {
        msgEl.textContent = "Câmera ativa, mas leitor QR nativo não suportado neste navegador. Digite a chave abaixo.";
        return;
      }
      const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
      msgEl.textContent = "Aponte para o QR Code NxBr...";
      const tick = async () => {
        if (!state.activeCameras[slot.id]) return;
        try {
          const codes = await detector.detect(videoEl);
          if (codes && codes.length > 0 && codes[0].rawValue) {
            stopCamera(slot.id);
            onDetected(codes[0].rawValue);
            return;
          }
        } catch (_e) {}
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    } catch (_err) {
      msgEl.textContent = "Sem permissão de câmera ou dispositivo sem câmera. Digite a chave de 8 caracteres abaixo.";
    }
  }

  // -------- Lab de Ataques (Intacto e atualizado) --------
  function ensureReady() {
    if (!state.wallets.joao || !state.wallets.loja || !state.wallets.fornecedor) {
      throw new Error("Aguarde as carteiras inicializarem na aba Aplicativo.");
    }
  }

  document.getElementById("atk-tamper-t1").addEventListener("click", async () => {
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

  document.getElementById("atk-replay-t2").addEventListener("click", async () => {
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
        appendAttackLog(`🛡 BLOQUEADO (Replay): Reuso do código ${t2.short_code} barrado offline! (${e.message})`, "ok");
      }
    } catch (e) {
      appendAttackLog(e.message, "warn");
    }
  });

  document.getElementById("atk-double-spend").addEventListener("click", async () => {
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

  document.getElementById("atk-pin-brute").addEventListener("click", async () => {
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

  document.getElementById("atk-theft").addEventListener("click", async () => {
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

  document.getElementById("atk-rollback").addEventListener("click", async () => {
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
              <td style="font-family:Consolas,monospace;font-weight:800;color:#38bdf8;">${escapeHtml(tx.short_code)}</td>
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
    if (Object.keys(state.wallets).length) inactivityTimer = setTimeout(() => lockWalletSession(), 3 * 60 * 1000);
  }
  ["pointerdown", "keydown", "touchstart"].forEach(evt => window.addEventListener(evt, resetInactivityLock, { passive: true }));
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && Object.keys(state.wallets).length) {
      backgroundLockTimer = setTimeout(() => lockWalletSession("Sessão bloqueada ao sair do aplicativo. Digite seu PIN para continuar."), 30 * 1000);
    } else if (backgroundLockTimer) {
      clearTimeout(backgroundLockTimer); backgroundLockTimer = null;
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
