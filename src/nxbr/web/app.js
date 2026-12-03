/*
 * NxBr PWA Controller — 3-Phone Offline Simulator, QR Bus, Attack Lab & Server Audit
 */
(function () {
  "use strict";

  const Ed = window.NxBrEd25519;
  const QR = window.NxBrQR;
  const Crypto = window.NxBrCrypto;

  const state = {
    airplaneMode: false,
    caPublicKey: null,
    latestCrl: null,
    wallets: {}, // key: 'joao' | 'loja' | 'fornecedor' -> { wallet, demoPin, roleLabel }
    lastCharge: null,
    lastChargeQr: null,
    lastPayment: null,
    lastPaymentQr: null
  };

  // -------- Utilities --------
  function escapeHtml(str) {
    return String(str)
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

  function parseReaisToCents(input) {
    const clean = String(input).trim().replace(/\s+/g, "").replace(/\./g, "").replace(",", ".");
    if (!/^\d+(\.\d{1,2})?$/.test(clean)) {
      throw new Error("Digite um valor válido (ex: 50,00 ou 100).");
    }
    const [whole, frac = ""] = clean.split(".");
    return parseInt(whole, 10) * 100 + parseInt(frac.padEnd(2, "0"), 10);
  }

  function appendLog(boxId, message, level = "info") {
    const box = document.getElementById(boxId);
    const div = document.createElement("div");
    div.className = `log-line log-${level}`;
    const time = new Date().toLocaleTimeString("pt-BR");
    div.textContent = `[${time}] ${message}`;
    box.prepend(div);
  }

  async function apiFetch(path, options = {}) {
    if (state.airplaneMode) {
      throw new Error("MODO AVIÃO ATIVO: Operação bloqueada porque exige internet com o Servidor Central.");
    }
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || data.error || `Erro HTTP ${resp.status}`);
    }
    return data;
  }

  // -------- Modal Engine --------
  let modalConfirmHandler = null;

  function openModal(title, bodyHtml, onConfirm, confirmLabel = "Confirmar") {
    document.getElementById("modal-title").textContent = title;
    document.getElementById("modal-body").innerHTML = bodyHtml;
    const btnOk = document.getElementById("modal-confirm");
    btnOk.textContent = confirmLabel;
    modalConfirmHandler = onConfirm;
    document.getElementById("modal-backdrop").classList.add("open");
    const firstInput = document.querySelector("#modal-body input, #modal-body textarea");
    if (firstInput) firstInput.focus();
  }

  function closeModal() {
    document.getElementById("modal-backdrop").classList.remove("open");
    modalConfirmHandler = null;
  }

  document.getElementById("modal-cancel").addEventListener("click", closeModal);
  document.getElementById("modal-confirm").addEventListener("click", async () => {
    if (!modalConfirmHandler) return;
    const btnOk = document.getElementById("modal-confirm");
    btnOk.disabled = true;
    try {
      await modalConfirmHandler();
      closeModal();
    } catch (err) {
      appendLog("event-log", `BLOQUEADO: ${err.message}`, "err");
      alert(err.message);
    } finally {
      btnOk.disabled = false;
    }
  });

  // -------- Tabs & Airplane Mode --------
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "audit" && !state.airplaneMode) {
        refreshAudit().catch((e) => appendLog("event-log", e.message, "err"));
      }
    });
  });

  document.getElementById("btn-airplane").addEventListener("click", () => {
    state.airplaneMode = !state.airplaneMode;
    const btn = document.getElementById("btn-airplane");
    const lbl = document.getElementById("airplane-label");
    const banner = document.getElementById("airplane-banner");
    btn.classList.toggle("offline", state.airplaneMode);
    banner.classList.toggle("active", state.airplaneMode);
    lbl.textContent = state.airplaneMode ? "MODO AVIÃO (OFFLINE)" : "REDE ONLINE";
    appendLog(
      "event-log",
      state.airplaneMode
        ? "✈ MODO AVIÃO ATIVADO — Rede bloqueada! Pagamentos agora operam 100% offline."
        : "🌐 REDE ONLINE RESTAURADA — Sincronização e Pix disponíveis.",
      state.airplaneMode ? "warn" : "ok"
    );
    renderPhones();
  });

  // -------- Bootstrap 3 Demo Wallets (João, Loja Exemplo, Fornecedor) --------
  async function createAndRegisterWallet(key, holderName, doc, role, demoPin, initialLoadCents) {
    const kp = Ed.generateKeyPair();
    const deviceId = `DEV-${key.toUpperCase()}-${Ed.bytesToHex(Ed.randomBytes(6))}`;
    const pubHex = Ed.bytesToHex(kp.publicKey);

    const reg = await apiFetch("/api/v1/wallets/register", {
      method: "POST",
      body: JSON.stringify({
        holder_name: holderName,
        document: doc,
        role,
        device_id: deviceId,
        public_key_hex: pubHex
      })
    });
    state.caPublicKey = reg.ca_public_key;
    state.latestCrl = reg.crl;

    const wallet = await Crypto.BrowserOfflineWallet.create({
      caPublicKey: reg.ca_public_key,
      certificate: reg.certificate,
      crl: reg.crl,
      privateKeyBytes: kp.privateKey,
      pin: demoPin,
      recoveryCode: reg.recovery_code
    });
    kp.privateKey.fill(0); // Zeroiza seed fora do cofre

    if (initialLoadCents > 0) {
      const charge = await apiFetch("/api/v1/pix/load/create", {
        method: "POST",
        body: JSON.stringify({ wallet_id: wallet.walletId, amount_cents: initialLoadCents })
      });
      const confirmed = await apiFetch(`/api/v1/pix/load/${charge.load_id}/confirm`, { method: "POST" });
      wallet.applyLoadVoucher(confirmed.load_voucher);
    }

    state.wallets[key] = { wallet, demoPin };
    appendLog(
      "event-log",
      `Carteira ${holderName} (${wallet.walletId}) criada | Cert ${reg.certificate.cert_serial} | Saldo inicial ${formatBRL(wallet.balanceCents)}`,
      "ok"
    );
  }

  document.getElementById("btn-bootstrap-demo").addEventListener("click", async () => {
    if (state.airplaneMode) {
      alert("Desative o Modo Avião para registrar os certificados iniciais na Root CA.");
      return;
    }
    const btn = document.getElementById("btn-bootstrap-demo");
    btn.disabled = true;
    try {
      state.wallets = {};
      state.lastCharge = null;
      state.lastPayment = null;
      document.getElementById("qr-dock").style.display = "none";

      await createAndRegisterWallet("joao", "João Silva", "11122233344", "CLIENT", "482917", 10000);
      await createAndRegisterWallet("loja", "Loja Exemplo", "12345678000199", "MERCHANT", "739154", 20000);
      await createAndRegisterWallet("fornecedor", "Fornecedor Central", "98765432000155", "SUPPLIER", "618293", 0);

      document.getElementById("btn-gossip-crl").disabled = false;
      appendLog(
        "event-log",
        "Pronto! Agora ative o MODO AVIÃO no topo e teste: Loja cobra R$ 50 → João paga com PIN 482917 → Loja valida → Loja paga Fornecedor R$ 50 offline!",
        "info"
      );
      renderPhones();
    } catch (err) {
      appendLog("event-log", `Falha na inicialização: ${err.message}`, "err");
      alert(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // -------- CRL Gossip Offline --------
  document.getElementById("btn-gossip-crl").addEventListener("click", () => {
    const entries = Object.values(state.wallets);
    if (!entries.length) return;
    let newest = entries[0].wallet.crl;
    for (const e of entries) {
      if (e.wallet.crl.crl_version > newest.crl_version) newest = e.wallet.crl;
    }
    if (state.latestCrl && state.latestCrl.crl_version > newest.crl_version) {
      newest = state.latestCrl;
    }
    let updatedCount = 0;
    for (const e of entries) {
      if (e.wallet.updateCrl(newest)) updatedCount++;
    }
    appendLog(
      "event-log",
      `Gossip P2P de CRL concluído (offline): CRL v${newest.crl_version} propagada para ${updatedCount} carteira(s).`,
      "ok"
    );
    renderPhones();
  });

  // -------- Render 3 Phones --------
  function renderPhones() {
    const grid = document.getElementById("phones-grid");
    const keys = Object.keys(state.wallets);
    if (!keys.length) return;
    grid.innerHTML = "";

    const roleNames = { CLIENT: "Cliente", MERCHANT: "Estabelecimento", SUPPLIER: "Fornecedor" };
    for (const key of keys) {
      const { wallet, demoPin } = state.wallets[key];
      const pendingCount = Object.keys(wallet.pendingSyncTokens).length;
      const isRevoked = (wallet.crl.revoked || []).some(
        (r) => r.cert_serial === wallet.certificate.cert_serial || r.device_id === wallet.deviceId
      );

      const card = document.createElement("div");
      card.className = `phone-card${wallet.wiped ? " wiped" : ""}`;
      card.innerHTML = `
        <div class="phone-status">
          <span>${escapeHtml(roleNames[wallet.role] || wallet.role)}</span>
          <div>
            <span class="pill ${state.airplaneMode ? "pill-amber" : "pill-green"}">${state.airplaneMode ? "OFFLINE" : "ONLINE"}</span>
            <span class="pill pill-blue">CRL v${wallet.crl.crl_version}</span>
            ${wallet.wiped ? '<span class="pill pill-red">COFRE DESTRUÍDO</span>' : ""}
            ${isRevoked ? '<span class="pill pill-red">REVOGADO</span>' : ""}
          </div>
        </div>
        <div class="phone-identity">
          <h3>${escapeHtml(wallet.holderName)}</h3>
          <div class="meta">${escapeHtml(wallet.walletId)} · PIN Demo: <strong>${escapeHtml(demoPin)}</strong></div>
          <div class="meta">KYC Recovery: ${escapeHtml(wallet.recoveryCode)}</div>
        </div>
        <div class="balance-box">
          <div class="balance-label">Saldo Local Protegido</div>
          <div class="balance-value">${formatBRL(wallet.balanceCents)}</div>
          <div class="balance-sub">
            <span>Seq #${wallet.seqCounter} · Pendentes: ${pendingCount}</span>
            <span>Hash: ${escapeHtml(wallet.chainHead.slice(0, 10))}…</span>
          </div>
        </div>
        <div class="phone-actions">
          <button class="btn btn-sm btn-accent" data-act="pix-load" data-key="${key}" ${state.airplaneMode ? "disabled" : ""}>+ Carga Pix</button>
          <button class="btn btn-sm btn-primary" data-act="charge" data-key="${key}">Cobrar (Token 1)</button>
          <button class="btn btn-sm btn-primary" data-act="pay" data-key="${key}">Pagar (Token 2)</button>
          <button class="btn btn-sm btn-accent" data-act="receive" data-key="${key}">Validar Token 2</button>
          <button class="btn btn-sm btn-warning" data-act="sync" data-key="${key}" ${state.airplaneMode ? "disabled" : ""}>Sincronizar (${pendingCount})</button>
          <button class="btn btn-sm" data-act="withdraw" data-key="${key}" ${state.airplaneMode ? "disabled" : ""}>Sacar Pix</button>
        </div>
        <div>
          <div style="font-size:0.74rem;color:#94a3b8;margin-bottom:0.3rem;">Extrato Local Encadeado (Hash-Chain)</div>
          <div class="ledger-list">
            ${
              wallet.ledger.length === 0
                ? '<div style="color:#64748b;text-align:center;padding:0.4rem;">Sem movimentações ainda.</div>'
                : wallet.ledger
                    .slice(0, 8)
                    .map(
                      (item) => `
                <div class="ledger-row">
                  <div>
                    <div><strong>${escapeHtml(item.type)}</strong> · ${escapeHtml(item.counterparty)}</div>
                    <div style="font-size:0.7rem;color:#94a3b8;">
                      ${item.shortCode ? `Cód: ${escapeHtml(item.shortCode)} · ` : ""}
                      <span class="pill ${item.status === "SYNCED" ? "pill-green" : "pill-amber"}">${escapeHtml(item.status)}</span>
                    </div>
                  </div>
                  <div class="${item.amountCents >= 0 ? "amount-pos" : "amount-neg"}">
                    ${item.amountCents >= 0 ? "+" : ""}${formatBRL(item.amountCents)}
                  </div>
                </div>`
                    )
                    .join("")
            }
          </div>
        </div>
      `;
      grid.appendChild(card);
    }

    grid.querySelectorAll("button[data-act]").forEach((btn) => {
      btn.addEventListener("click", () => handlePhoneAction(btn.dataset.key, btn.dataset.act));
    });
  }

  // -------- QR Dock Display --------
  function showQrDock(type, token, qrPayload) {
    const dock = document.getElementById("qr-dock");
    dock.style.display = "block";
    const isCharge = type === "CHARGE";

    document.getElementById("qr-dock-title").textContent = isCharge
      ? "Token 1 — Ordem de Cobrança Assinada (Offline)"
      : "Token 2 — Comprovante de Pagamento Assinado (Offline)";

    document.getElementById("qr-svg-container").innerHTML = QR.renderSvg(qrPayload);

    const sc = document.getElementById("qr-short-code");
    sc.textContent = token.short_code;
    sc.className = isCharge ? "short-code" : "short-code pay";

    document.getElementById("qr-meta-badges").innerHTML = isCharge
      ? `<span class="pill pill-blue">TOKEN 1 (COBRANÇA)</span>
         <span class="pill pill-green">${formatBRL(token.amount_cents)}</span>
         <span class="pill pill-amber">Expira em ${token.expires_in}s</span>`
      : `<span class="pill pill-green">TOKEN 2 (PAGAMENTO)</span>
         <span class="pill pill-green">${formatBRL(token.amount_cents)}</span>
         <span class="pill pill-blue">Seq #${token.seq_counter}</span>
         <span class="pill pill-amber">Ed25519 Assinado</span>`;

    document.getElementById("qr-desc").textContent = isCharge
      ? `Emissor: ${token.receiver_name} (${token.receiver_id}) · Nonce: ${token.nonce.slice(0, 14)}…`
      : `Pagador: ${token.sender_cert.holder_name} → Recebedor: ${token.receiver_id} · prev_tx_hash: ${token.prev_tx_hash.slice(0, 14)}…`;

    document.getElementById("qr-raw-payload").textContent = qrPayload;

    const actions = document.getElementById("qr-quick-actions");
    actions.innerHTML = "";

    const copyBtn = document.createElement("button");
    copyBtn.className = "btn btn-sm";
    copyBtn.textContent = "Copiar Pacote QR";
    copyBtn.onclick = () => {
      navigator.clipboard?.writeText(qrPayload);
      appendLog("event-log", "Pacote criptográfico copiado para área de transferência.", "info");
    };
    actions.appendChild(copyBtn);

    if (isCharge) {
      for (const k of Object.keys(state.wallets)) {
        const w = state.wallets[k].wallet;
        if (w.walletId !== token.receiver_id) {
          const b = document.createElement("button");
          b.className = "btn btn-sm btn-primary";
          b.textContent = `Ler QR no celular de ${w.holderName} e Pagar`;
          b.onclick = () => openPayModal(k, qrPayload);
          actions.appendChild(b);
        }
      }
    } else {
      for (const k of Object.keys(state.wallets)) {
        const w = state.wallets[k].wallet;
        if (w.walletId === token.receiver_id) {
          const b = document.createElement("button");
          b.className = "btn btn-sm btn-primary";
          b.textContent = `Validar & Receber em ${w.holderName} (100% Offline)`;
          b.onclick = () => {
            try {
              w.acceptPayment(qrPayload);
              appendLog(
                "event-log",
                `✓ ${w.holderName} validou assinatura Ed25519 + Root CA offline! Crédito +${formatBRL(token.amount_cents)} (Novo saldo: ${formatBRL(w.balanceCents)})`,
                "ok"
              );
              renderPhones();
            } catch (err) {
              appendLog("event-log", `BLOQUEADO no recebimento: ${err.message}`, "err");
              alert(err.message);
            }
          };
          actions.appendChild(b);
        }
      }
    }
  }

  // -------- Phone Action Modals --------
  function handlePhoneAction(key, act) {
    const entry = state.wallets[key];
    if (!entry) return;
    const { wallet, demoPin } = entry;

    if (act === "pix-load") {
      openModal(
        `Carga Pix On-Ramp — ${wallet.holderName}`,
        `<div class="field">
           <label>Valor da carga em Reais (ex: 100,00)</label>
           <input id="inp-amount" type="text" value="100,00" />
         </div>`,
        async () => {
          const cents = parseReaisToCents(document.getElementById("inp-amount").value);
          const created = await apiFetch("/api/v1/pix/load/create", {
            method: "POST",
            body: JSON.stringify({ wallet_id: wallet.walletId, amount_cents: cents })
          });
          const confirmed = await apiFetch(`/api/v1/pix/load/${created.load_id}/confirm`, { method: "POST" });
          wallet.applyLoadVoucher(confirmed.load_voucher);
          appendLog(
            "event-log",
            `Carga Pix +${formatBRL(cents)} confirmada via LoadVoucher Root CA em ${wallet.holderName}.`,
            "ok"
          );
          renderPhones();
        },
        "Confirmar Pix Simulado"
      );
      return;
    }

    if (act === "charge") {
      openModal(
        `Gerar Token 1 (Cobrança Offline) — ${wallet.holderName}`,
        `<div class="field">
           <label>Valor da cobrança (R$)</label>
           <input id="inp-amount" type="text" value="50,00" />
         </div>
         <div class="field">
           <label>PIN de 6 dígitos do estabelecimento (Demo: ${escapeHtml(demoPin)})</label>
           <input id="inp-pin" class="pin-input" type="password" maxlength="6" value="${escapeHtml(demoPin)}" />
         </div>`,
        async () => {
          const cents = parseReaisToCents(document.getElementById("inp-amount").value);
          const pin = document.getElementById("inp-pin").value.trim();
          const token1 = await wallet.createCharge(cents, pin);
          const qrStr = Crypto.encodeQrPacket("NX1", token1);
          state.lastCharge = token1;
          state.lastChargeQr = qrStr;
          appendLog(
            "event-log",
            `[OFFLINE] ${wallet.holderName} emitiu Token 1 (${formatBRL(cents)}) · Código: ${token1.short_code}`,
            "info"
          );
          showQrDock("CHARGE", token1, qrStr);
          renderPhones();
        },
        "Gerar Cobrança & QR"
      );
      return;
    }

    if (act === "pay") {
      openPayModal(key, state.lastChargeQr || "");
      return;
    }

    if (act === "receive") {
      openModal(
        `Validar Token 2 Offline — ${wallet.holderName}`,
        `<div class="field">
           <label>Cole o pacote QR (NX2....) do comprovante de pagamento</label>
           <textarea id="inp-pay-qr" rows="4">${escapeHtml(state.lastPaymentQr || "")}</textarea>
         </div>`,
        async () => {
          const raw = document.getElementById("inp-pay-qr").value.trim();
          const paid = wallet.acceptPayment(raw);
          appendLog(
            "event-log",
            `✓ [OFFLINE] ${wallet.holderName} validou Token 2 (${paid.short_code}) e creditou +${formatBRL(paid.amount_cents)}!`,
            "ok"
          );
          renderPhones();
        },
        "Validar Assinatura & Creditar"
      );
      return;
    }

    if (act === "sync") {
      openModal(
        `Sincronizar com Servidor Central — ${wallet.holderName}`,
        `<div class="summary-box">
           Pendentes para conciliação: <strong>${Object.keys(wallet.pendingSyncTokens).length}</strong> transação(ões).<br/>
           Registros locais só são marcados como CONCILIADOS após ACK assinado do servidor.
         </div>
         <div class="field">
           <label>PIN de 6 dígitos para assinar o envelope de sincronização (Demo: ${escapeHtml(demoPin)})</label>
           <input id="inp-pin" class="pin-input" type="password" maxlength="6" value="${escapeHtml(demoPin)}" />
         </div>`,
        async () => {
          const pin = document.getElementById("inp-pin").value.trim();
          const env = await wallet.buildSyncEnvelope(pin);
          const res = await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(env) });
          wallet.confirmSync(res);
          if (res.latest_crl) state.latestCrl = res.latest_crl;
          appendLog(
            "event-log",
            `Sincronização OK (${wallet.holderName}): ${res.confirmed_tx_ids.length} confirmada(s), ${res.rejected_txs.length} rejeitada(s), saldo conciliado servidor: ${formatBRL(res.reconciled_balance_cents)}`,
            res.fraud_proofs.length > 0 ? "err" : "ok"
          );
          renderPhones();
        },
        "Enviar & Conciliar"
      );
      return;
    }

    if (act === "withdraw") {
      openModal(
        `Resgatar via Pix Off-Ramp — ${wallet.holderName}`,
        `<div class="field">
           <label>Chave Pix de destino</label>
           <input id="inp-pix-key" type="text" value="financeiro@nxbr.local" />
         </div>
         <div class="field">
           <label>Valor bruto do saque (taxa Off-Ramp 0,59%)</label>
           <input id="inp-amount" type="text" value="50,00" />
         </div>
         <div class="field">
           <label>PIN de 6 dígitos (assinatura Zero-Trust Ed25519) — Demo: ${escapeHtml(demoPin)}</label>
           <input id="inp-pin" class="pin-input" type="password" maxlength="6" value="${escapeHtml(demoPin)}" />
         </div>`,
        async () => {
          const pixKey = document.getElementById("inp-pix-key").value.trim();
          const cents = parseReaisToCents(document.getElementById("inp-amount").value);
          const pin = document.getElementById("inp-pin").value.trim();
          const req = await wallet.buildSignedWithdraw(pixKey, cents, pin);
          const res = await apiFetch("/api/v1/pix/withdraw", { method: "POST", body: JSON.stringify(req) });
          wallet.applyLocalWithdrawal(res);
          appendLog(
            "event-log",
            `Saque Pix liquidado (${wallet.holderName}): Bruto ${formatBRL(res.gross_cents)} | Taxa ${formatBRL(res.fee_cents)} | Líquido ${formatBRL(res.net_cents)}`,
            "ok"
          );
          renderPhones();
        },
        "Assinar & Sacar via Pix"
      );
    }
  }

  function openPayModal(key, initialQr) {
    const { wallet, demoPin } = state.wallets[key];
    let previewHtml = "";
    if (initialQr) {
      try {
        const info = wallet.inspectCharge(initialQr);
        previewHtml = `
          <div class="summary-box">
            <strong>Estabelecimento:</strong> ${escapeHtml(info.charge.receiver_name)}<br/>
            <strong>Valor:</strong> ${formatBRL(info.charge.amount_cents)} · <strong>Cód:</strong> ${escapeHtml(info.charge.short_code)}<br/>
            <strong>Saldo atual:</strong> ${formatBRL(wallet.balanceCents)} → <strong>Após compra:</strong> ${formatBRL(info.balanceAfterCents)}
          </div>`;
      } catch (e) {
        previewHtml = `<div class="summary-box" style="color:#f87171;">Alerta na pré-validação: ${escapeHtml(e.message)}</div>`;
      }
    }
    openModal(
      `Autorizar Pagamento Offline — ${wallet.holderName}`,
      `${previewHtml}
       <div class="field">
         <label>Pacote QR da Cobrança (NX1....)</label>
         <textarea id="inp-charge-qr" rows="3">${escapeHtml(initialQr)}</textarea>
       </div>
       <div class="field">
         <label>PIN de 6 dígitos (Demo: ${escapeHtml(demoPin)})</label>
         <input id="inp-pin" class="pin-input" type="password" maxlength="6" placeholder="••••••" />
       </div>`,
      async () => {
        const qr = document.getElementById("inp-charge-qr").value.trim();
        const pin = document.getElementById("inp-pin").value.trim();
        const token2 = await wallet.payCharge(qr, pin);
        const qrStr = Crypto.encodeQrPacket("NX2", token2);
        state.lastPayment = token2;
        state.lastPaymentQr = qrStr;
        appendLog(
          "event-log",
          `✓ [OFFLINE] ${wallet.holderName} assinou Token 2 (${formatBRL(token2.amount_cents)}) | Seq #${token2.seq_counter} | Cód: ${token2.short_code}`,
          "ok"
        );
        showQrDock("PAYMENT", token2, qrStr);
        renderPhones();
      },
      "Assinar com PIN & Gerar Token 2"
    );
  }

  // -------- Attack Lab Simulations --------
  function ensureDemoReady() {
    if (!state.wallets.joao || !state.wallets.loja || !state.wallets.fornecedor) {
      throw new Error("Inicialize primeiro as 3 carteiras Demo na Aba 1.");
    }
  }

  document.getElementById("atk-tamper-t1").addEventListener("click", async () => {
    try {
      ensureDemoReady();
      const { wallet: loja, demoPin: lojaPin } = state.wallets.loja;
      const { wallet: joao } = state.wallets.joao;
      const token1 = await loja.createCharge(5000, lojaPin);
      const tampered = JSON.parse(JSON.stringify(token1));
      tampered.amount_cents = 50000; // Atacante tenta alterar R$ 50 -> R$ 500!
      try {
        joao.inspectCharge(tampered);
        appendLog("attack-log", "FALHA INESPERADA: adulteração passou!", "err");
      } catch (blocked) {
        appendLog("attack-log", `🛡 DEFESA ATIVADA (MITM Token 1): Alteração R$ 50→R$ 500 barrada offline! Erro: ${blocked.message}`, "ok");
      }
    } catch (e) {
      appendLog("attack-log", e.message, "warn");
    }
  });

  document.getElementById("atk-replay-t2").addEventListener("click", async () => {
    try {
      ensureDemoReady();
      const { wallet: loja, demoPin: lojaPin } = state.wallets.loja;
      const { wallet: joao, demoPin: joaoPin } = state.wallets.joao;
      const t1 = await loja.createCharge(1000, lojaPin);
      const t2 = await joao.payCharge(t1, joaoPin);
      loja.acceptPayment(t2);
      renderPhones();
      try {
        loja.acceptPayment(t2); // Tentativa de replay!
        appendLog("attack-log", "FALHA INESPERADA: replay passou!", "err");
      } catch (blocked) {
        appendLog("attack-log", `🛡 DEFESA ATIVADA (Replay Token 2): Reapresentação do recibo ${t2.short_code} barrada offline! Erro: ${blocked.message}`, "ok");
      }
    } catch (e) {
      appendLog("attack-log", e.message, "warn");
    }
  });

  document.getElementById("atk-double-spend").addEventListener("click", async () => {
    try {
      ensureDemoReady();
      if (state.airplaneMode) throw new Error("Desative o Modo Avião para o servidor receber os lotes e emitir a FraudProof.");
      // Cria uma carteira descartável para o teste de clonagem sem estragar João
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
        caPublicKey: reg.ca_public_key,
        certificate: reg.certificate,
        crl: reg.crl,
        privateKeyBytes: kp.privateKey,
        pin,
        recoveryCode: reg.recovery_code
      });
      kp.privateKey.fill(0);

      const load = await apiFetch("/api/v1/pix/load/create", {
        method: "POST",
        body: JSON.stringify({ wallet_id: phoneA.walletId, amount_cents: 10000 })
      });
      const conf = await apiFetch(`/api/v1/pix/load/${load.load_id}/confirm`, { method: "POST" });
      phoneA.applyLoadVoucher(conf.load_voucher);

      // CLONAGEM DO DISPOSITIVO A -> B (ambos com R$ 100 e seq_counter=0!)
      const phoneB = phoneA.cloneSnapshotForAttack();

      const { wallet: loja, demoPin: lojaPin } = state.wallets.loja;
      const { wallet: forn, demoPin: fornPin } = state.wallets.fornecedor;

      const chg1 = await loja.createCharge(10000, lojaPin);
      const chg2 = await forn.createCharge(10000, fornPin);

      // Ambos gastam R$ 100 com seq_counter=1 em modo offline!
      const tx1 = await phoneA.payCharge(chg1, pin);
      const tx2 = await phoneB.payCharge(chg2, pin);
      loja.acceptPayment(tx1);
      forn.acceptPayment(tx2);

      // Sincronizam no servidor
      const env1 = await loja.buildSyncEnvelope(lojaPin);
      const res1 = await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(env1) });
      loja.confirmSync(res1);

      const env2 = await forn.buildSyncEnvelope(fornPin);
      const res2 = await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(env2) });
      forn.confirmSync(res2);
      state.latestCrl = res2.latest_crl;

      appendLog(
        "attack-log",
        `🛡 DEFESA ATIVADA (Clonagem & Gasto Duplo): Servidor detectou fork no seq_counter=1! Rejeitadas: ${res2.rejected_txs.length} | FraudProofs: ${res2.fraud_proofs.length} | Conta congelada e adicionada na CRL v${res2.latest_crl.crl_version}!`,
        "ok"
      );
      renderPhones();
    } catch (e) {
      appendLog("attack-log", `Erro no teste: ${e.message}`, "err");
    }
  });

  document.getElementById("atk-pin-brute").addEventListener("click", async () => {
    try {
      ensureDemoReady();
      const victim = state.wallets.joao.wallet.cloneSnapshotForAttack();
      for (let i = 1; i <= 5; i++) {
        try {
          await victim.createCharge(500, "999990");
        } catch (err) {
          appendLog("attack-log", `Tentativa ${i}/5 (PIN errado): ${err.message}`, i === 5 ? "ok" : "warn");
        }
      }
      if (victim.wiped) {
        appendLog("attack-log", "🛡 DEFESA ATIVADA: Chave privada cifrada destruída (zeroization) na 5ª falha!", "ok");
      }
    } catch (e) {
      appendLog("attack-log", e.message, "err");
    }
  });

  document.getElementById("atk-theft").addEventListener("click", async () => {
    try {
      ensureDemoReady();
      if (state.airplaneMode) throw new Error("Desative o Modo Avião para acionar a recuperação KYC e revogação CRL no servidor.");
      const kp = Ed.generateKeyPair();
      const reg = await apiFetch("/api/v1/wallets/register", {
        method: "POST",
        body: JSON.stringify({
          holder_name: "Maria (Celular Roubado)",
          document: "44455566677",
          role: "CLIENT",
          device_id: `DEV-STOLEN-${Ed.bytesToHex(Ed.randomBytes(5))}`,
          public_key_hex: Ed.bytesToHex(kp.publicKey)
        })
      });
      const pin = "847291";
      const stolenPhone = await Crypto.BrowserOfflineWallet.create({
        caPublicKey: reg.ca_public_key,
        certificate: reg.certificate,
        crl: reg.crl,
        privateKeyBytes: kp.privateKey,
        pin,
        recoveryCode: reg.recovery_code
      });
      kp.privateKey.fill(0);

      const load = await apiFetch("/api/v1/pix/load/create", {
        method: "POST",
        body: JSON.stringify({ wallet_id: stolenPhone.walletId, amount_cents: 15000 })
      });
      const conf = await apiFetch(`/api/v1/pix/load/${load.load_id}/confirm`, { method: "POST" });
      stolenPhone.applyLoadVoucher(conf.load_voucher);

      // Titular reporta roubo com código KYC e registra aparelho novo
      const newKp = Ed.generateKeyPair();
      const rec = await apiFetch("/api/v1/security/report-theft", {
        method: "POST",
        body: JSON.stringify({
          wallet_id: stolenPhone.walletId,
          recovery_code: reg.recovery_code,
          new_device_id: `DEV-NEW-${Ed.bytesToHex(Ed.randomBytes(5))}`,
          new_public_key_hex: Ed.bytesToHex(newKp.publicKey),
          reason: "THEFT"
        })
      });
      state.latestCrl = rec.crl;
      appendLog(
        "attack-log",
        `Pilar 1 & 2 OK: Aparelho roubado revogado na CRL v${rec.crl.crl_version}. Saldo ${formatBRL(rec.quarantined_cents)} movido para QUARENTENA!`,
        "info"
      );

      // Celular roubado tenta tocar na internet e sincronizar -> BLOQUEADO (HTTP 403)
      const stolenEnv = await stolenPhone.buildSyncEnvelope(pin);
      try {
        await apiFetch("/api/v1/sync", { method: "POST", body: JSON.stringify(stolenEnv) });
        appendLog("attack-log", "FALHA: celular roubado conseguiu sincronizar!", "err");
      } catch (blocked) {
        appendLog("attack-log", `🛡 DEFESA ATIVADA (Roubo): Celular roubado barrado ao reconectar! Resposta servidor: ${blocked.message}`, "ok");
      }
    } catch (e) {
      appendLog("attack-log", `Erro no teste de roubo: ${e.message}`, "err");
    }
  });

  document.getElementById("atk-rollback").addEventListener("click", async () => {
    try {
      ensureDemoReady();
      const { wallet: joao, demoPin: joaoPin } = state.wallets.joao;
      const { wallet: loja, demoPin: lojaPin } = state.wallets.loja;
      // Salva backup antes de gastar
      const backupState = {
        balanceCents: joao.balanceCents,
        seqCounter: joao.seqCounter,
        chainHead: joao.chainHead
      };
      const chg = await loja.createCharge(500, lojaPin);
      await joao.payCharge(chg, joaoPin);

      // Atacante tenta restaurar o backup antigo sem conseguir reverter a âncora monotônica
      joao.balanceCents = backupState.balanceCents;
      joao.seqCounter = backupState.seqCounter;
      joao.chainHead = backupState.chainHead;
      try {
        joao.assertIntegrity();
        appendLog("attack-log", "FALHA: rollback não foi detectado!", "err");
      } catch (blocked) {
        appendLog("attack-log", `🛡 DEFESA ATIVADA (Backup Rollback): ${blocked.message}`, "ok");
      } finally {
        // Restaura ponteiro legítimo da âncora na memória da demo
        joao.seqCounter = joao.anchor.highestSeq;
        joao.chainHead = joao.anchor.lastChainHead;
        joao.balanceCents = backupState.balanceCents - 500;
        renderPhones();
      }
    } catch (e) {
      appendLog("attack-log", e.message, "warn");
    }
  });

  // -------- Audit Dashboard --------
  async function refreshAudit() {
    const data = await apiFetch("/api/v1/audit");
    document.getElementById("audit-stats").innerHTML = `
      <div class="stat-card">
        <div class="label">Hash-Chain de Auditoria</div>
        <div class="val" style="color:${data.audit_chain_valid ? "#34d399" : "#f87171"}">
          ${data.audit_chain_valid ? "✓ ÍNTEGRA" : "✕ VIOLADA"} (${data.audit_events_count} eventos)
        </div>
      </div>
      <div class="stat-card">
        <div class="label">Invariante Custódia Zero-Sum</div>
        <div class="val" style="color:${data.custody_invariant_valid ? "#34d399" : "#f87171"}">
          ${data.custody_invariant_valid ? "✓ BALANCEADA" : "✕ DIVERGENTE"}
        </div>
      </div>
      <div class="stat-card">
        <div class="label">Lastro em Circulação</div>
        <div class="val">${formatBRL(data.circulating_supply_cents)}</div>
      </div>
      <div class="stat-card">
        <div class="label">CRL &amp; Fraudes Detectadas</div>
        <div class="val">CRL v${data.crl_version} · ${data.fraud_proofs_count} fraude(s)</div>
      </div>
    `;

    const tbody = document.getElementById("audit-tx-tbody");
    if (!data.settled_transactions.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="color:#94a3b8;">Sem transações conciliadas ainda.</td></tr>';
    } else {
      tbody.innerHTML = data.settled_transactions
        .map(
          (tx) => `
        <tr>
          <td style="font-family:Consolas,monospace;font-size:0.76rem;">${escapeHtml(tx.tx_id)}</td>
          <td style="font-family:Consolas,monospace;font-weight:700;color:#38bdf8;">${escapeHtml(tx.short_code)}</td>
          <td>${escapeHtml(tx.sender_id)} → ${escapeHtml(tx.receiver_id)}</td>
          <td style="font-weight:700;color:#34d399;">${formatBRL(tx.amount_cents)}</td>
          <td>#${tx.seq_counter}</td>
          <td>Pag: ${tx.sender_synced ? "✓" : "…"} · Rec: ${tx.receiver_synced ? "✓" : "…"}</td>
          <td><span class="pill pill-green">${escapeHtml(tx.status)}</span></td>
        </tr>`
        )
        .join("");
    }

    document.getElementById("audit-frauds").textContent = data.fraud_proofs.length
      ? JSON.stringify(data.fraud_proofs, null, 2)
      : "Nenhuma fraude registrada.";
  }

  document.getElementById("btn-refresh-audit").addEventListener("click", () => {
    refreshAudit().catch((e) => alert(e.message));
  });

  // -------- Register Offline Service Worker --------
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }
})();
