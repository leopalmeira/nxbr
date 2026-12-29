/*
 * NxBr Browser Cryptographic Protocol & Offline Wallet Engine
 * 100% wire-compatible with Python src/nxbr/core/ (Ed25519 + SHA-256 + AES-256-GCM + PBKDF2)
 */
(function (global) {
  "use strict";

  const Ed = global.NxBrEd25519;
  const enc = new TextEncoder();
  const dec = new TextDecoder();

  const DOMAINS = {
    CERT: enc.encode("NXBR:v1:CERT:"),
    CRL: enc.encode("NXBR:v1:CRL:"),
    LOAD: enc.encode("NXBR:v1:LOAD:"),
    CHARGE: enc.encode("NXBR:v1:CHARGE:"),
    PAY: enc.encode("NXBR:v1:PAY:"),
    SYNC: enc.encode("NXBR:v1:SYNC:"),
    API: enc.encode("NXBR:v1:API:"),
    GENESIS: enc.encode("NXBR:v1:GENESIS:"),
    CHAIN: enc.encode("NXBR:v1:CHAIN:"),
    SHORT_CHARGE: enc.encode("NXBR:v1:SHORT:CHARGE:"),
    SHORT_PAY: enc.encode("NXBR:v1:SHORT:PAY:")
  };

  const SHORT_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ";
  const WEAK_PINS = new Set([
    "000000", "111111", "222222", "333333", "444444", "555555",
    "666666", "777777", "888888", "999999", "123456", "654321",
    "012345", "543210", "121212", "123123", "112233", "001122"
  ]);

  function canonicalize(value) {
    if (value === null || typeof value === "boolean" || typeof value === "string") return value;
    if (typeof value === "number") {
      if (!Number.isInteger(value)) {
        throw new Error("Valores float são proibidos no protocolo NxBr; use centavos inteiros.");
      }
      return value;
    }
    if (Array.isArray(value)) return value.map(canonicalize);
    if (typeof value === "object") {
      const sorted = {};
      for (const key of Object.keys(value).sort()) sorted[key] = canonicalize(value[key]);
      return sorted;
    }
    throw new Error("Tipo inválido em payload canônico.");
  }

  function canonicalJsonBytes(obj) {
    return enc.encode(JSON.stringify(canonicalize(obj)));
  }

  function sha256Hex(bytes) {
    return Ed.bytesToHex(Ed.sha256Sync(bytes));
  }

  function payloadHashHex(domain, payload) {
    return sha256Hex(Ed.concatBytes(domain, canonicalJsonBytes(payload)));
  }

  function genesisHash(walletId) {
    return sha256Hex(Ed.concatBytes(DOMAINS.GENESIS, enc.encode(walletId)));
  }

  function advanceChainHash(prevHash, eventType, eventHash) {
    const material = enc.encode(`${prevHash}|${eventType}|${eventHash}`);
    return sha256Hex(Ed.concatBytes(DOMAINS.CHAIN, material));
  }

  function deriveShortCode(domain, payload) {
    const digest = Ed.sha256Sync(Ed.concatBytes(domain, canonicalJsonBytes(payload)));
    let val = 0n;
    for (let i = 0; i < 5; i++) val = (val << 8n) | BigInt(digest[i]);
    let code = "";
    for (let shift = 35n; shift >= 0n; shift -= 5n) {
      code += SHORT_ALPHABET[Number((val >> shift) & 31n)];
    }
    return `${code.slice(0, 4)}-${code.slice(4)}`;
  }

  function normalizeShortCode(input) {
    const clean = String(input || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (clean.length !== 8) return null;
    return `${clean.slice(0, 4)}-${clean.slice(4)}`;
  }

  function signPayload(privBytes, domain, payload) {
    const msg = Ed.concatBytes(domain, canonicalJsonBytes(payload));
    return Ed.bytesToHex(Ed.sign(privBytes, msg));
  }

  function verifyPayload(pubHex, domain, payload, sigHex) {
    const pub = Ed.hexToBytes(pubHex);
    const sig = Ed.hexToBytes(sigHex);
    const msg = Ed.concatBytes(domain, canonicalJsonBytes(payload));
    if (!Ed.verify(pub, msg, sig)) {
      throw new Error("Assinatura digital Ed25519 inválida!");
    }
  }

  function base64UrlEncode(bytes) {
    let bin = "";
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function base64UrlDecode(str) {
    const b64 = str.replace(/-/g, "+").replace(/_/g, "/");
    const pad = "=".repeat((4 - (b64.length % 4)) % 4);
    const bin = atob(b64 + pad);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  function encodeQrPacket(prefix, payload) {
    return `${prefix}.${base64UrlEncode(canonicalJsonBytes(payload))}`;
  }

  function decodeQrPacket(text, expectedPrefix) {
    const trimmed = text.trim();
    if (trimmed.startsWith("{")) return JSON.parse(trimmed);
    const dot = trimmed.indexOf(".");
    if (dot < 0 || trimmed.slice(0, dot) !== expectedPrefix) {
      throw new Error(`Formato inválido; esperado pacote '${expectedPrefix}.'`);
    }
    return JSON.parse(dec.decode(base64UrlDecode(trimmed.slice(dot + 1))));
  }

  function validatePin(pin, enforceStrong = true) {
    if (!/^\d{6}$/.test(pin)) {
      throw new Error("O PIN deve conter exatamente 6 dígitos numéricos.");
    }
    if (enforceStrong && WEAK_PINS.has(pin)) {
      throw new Error("PIN muito fraco: evite sequências óbvias ou dígitos repetidos.");
    }
  }

  // -------- Local Offline Proximity Bus (somente abas/contextos do mesmo navegador; não é transporte entre celulares) --------
  const BUS_STORAGE_KEY = "nxbr_offline_proximity_bus_v1";
  const busMemory = { charges: {}, payments: {} };
  let bc = null;
  try {
    if (typeof BroadcastChannel !== "undefined") {
      bc = new BroadcastChannel("nxbr-offline-proximity");
      bc.onmessage = (ev) => {
        if (!ev.data) return;
        if (ev.data.kind === "CHARGE" && ev.data.shortCode && ev.data.qr) {
          busMemory.charges[ev.data.shortCode] = ev.data.qr;
        } else if (ev.data.kind === "PAYMENT" && ev.data.shortCode && ev.data.qr) {
          busMemory.payments[ev.data.shortCode] = ev.data.qr;
        }
      };
    }
  } catch (_e) {}

  function _readBusStore() {
    try {
      const raw = global.localStorage.getItem(BUS_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        return {
          charges: { ...(parsed.charges || {}), ...busMemory.charges },
          payments: { ...(parsed.payments || {}), ...busMemory.payments }
        };
      }
    } catch (_e) {}
    return { charges: { ...busMemory.charges }, payments: { ...busMemory.payments } };
  }

  function _writeBusStore(data) {
    try {
      // Cache local de demonstração/mesmo navegador; não substitui BLE/NFC nativo entre aparelhos.
      const trim = (obj) => {
        const keys = Object.keys(obj);
        if (keys.length <= 40) return obj;
        const out = {};
        for (const k of keys.slice(-40)) out[k] = obj[k];
        return out;
      };
      global.localStorage.setItem(
        BUS_STORAGE_KEY,
        JSON.stringify({ charges: trim(data.charges), payments: trim(data.payments) })
      );
    } catch (_e) {}
  }

  const ProximityBus = {
    publishCharge(token) {
      const qr = encodeQrPacket("NX1", token);
      const code = token.short_code;
      busMemory.charges[code] = qr;
      const store = _readBusStore();
      store.charges[code] = qr;
      _writeBusStore(store);
      if (bc) bc.postMessage({ kind: "CHARGE", shortCode: code, qr });
      return qr;
    },
    publishPayment(token) {
      const qr = encodeQrPacket("NX2", token);
      const code = token.short_code;
      busMemory.payments[code] = qr;
      const store = _readBusStore();
      store.payments[code] = qr;
      _writeBusStore(store);
      if (bc) bc.postMessage({ kind: "PAYMENT", shortCode: code, qr });
      return qr;
    },
    resolveChargeInput(input) {
      const trimmed = String(input || "").trim();
      if (!trimmed) throw new Error("Digite o código de 8 caracteres ou escaneie o QR Code.");
      if (trimmed.startsWith("NX1.") || trimmed.startsWith("{")) {
        return decodeQrPacket(trimmed, "NX1");
      }
      const norm = normalizeShortCode(trimmed);
      if (!norm) {
        throw new Error("Código inválido. Informe os 8 caracteres (ex: A8X2-9K4L) ou escaneie o QR Code.");
      }
      const store = _readBusStore();
      const qr = store.charges[norm];
      if (!qr) {
        throw new Error(`Cobrança com código ${norm} não encontrada por proximidade offline.`);
      }
      const token = decodeQrPacket(qr, "NX1");
      if (token.short_code !== norm) {
        throw new Error("Inconsistência criptográfica no código da cobrança.");
      }
      return token;
    },
    resolvePaymentInput(input) {
      const trimmed = String(input || "").trim();
      if (!trimmed) throw new Error("Digite o código de confirmação de 8 caracteres ou escaneie o QR Code.");
      if (trimmed.startsWith("NX2.") || trimmed.startsWith("{")) {
        return decodeQrPacket(trimmed, "NX2");
      }
      const norm = normalizeShortCode(trimmed);
      if (!norm) {
        throw new Error("Código inválido. Informe os 8 caracteres (ex: P9M4-7Z1Q) ou escaneie o QR Code.");
      }
      const store = _readBusStore();
      const qr = store.payments[norm];
      if (!qr) {
        throw new Error(`Comprovante com código ${norm} não encontrado por proximidade offline.`);
      }
      const token = decodeQrPacket(qr, "NX2");
      if (token.short_code !== norm) {
        throw new Error("Inconsistência criptográfica no código do comprovante.");
      }
      return token;
    }
  };

  // -------- Encrypted Vault (WebCrypto AES-256-GCM + PBKDF2 150k) --------
  async function deriveAesKey(pin, saltBytes) {
    const keyMat = await global.crypto.subtle.importKey(
      "raw",
      enc.encode(pin),
      { name: "PBKDF2" },
      false,
      ["deriveKey"]
    );
    return global.crypto.subtle.deriveKey(
      { name: "PBKDF2", salt: saltBytes, iterations: 310000, hash: "SHA-256" },
      keyMat,
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt", "decrypt"]
    );
  }

  async function encryptPrivateKey(pin, privBytes, walletId, deviceId) {
    const salt = Ed.randomBytes(32);
    const nonce = Ed.randomBytes(12);
    const aad = enc.encode(`NXBR:VAULT:v1|${walletId}|${deviceId}`);
    if (global.crypto && global.crypto.subtle) {
      const aesKey = await deriveAesKey(pin, salt);
      const ct = new Uint8Array(
        await global.crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce, additionalData: aad }, aesKey, privBytes)
      );
      return {
        mode: "AES-256-GCM",
        saltHex: Ed.bytesToHex(salt),
        nonceHex: Ed.bytesToHex(nonce),
        ctHex: Ed.bytesToHex(ct)
      };
    }
    throw new Error("WebCrypto indisponível. Criação de carteira bloqueada por segurança.");
  }

  async function decryptPrivateKey(pin, vaultBlob, walletId, deviceId) {
    const salt = Ed.hexToBytes(vaultBlob.saltHex);
    const nonce = Ed.hexToBytes(vaultBlob.nonceHex);
    const ct = Ed.hexToBytes(vaultBlob.ctHex);
    const aad = enc.encode(`NXBR:VAULT:v1|${walletId}|${deviceId}`);
    if (vaultBlob.mode === "AES-256-GCM") {
      try {
        const aesKey = await deriveAesKey(pin, salt);
        const plain = await global.crypto.subtle.decrypt(
          { name: "AES-GCM", iv: nonce, additionalData: aad },
          aesKey,
          ct
        );
        return new Uint8Array(plain);
      } catch (_e) {
        throw new Error("PIN incorreto ou cofre adulterado.");
      }
    }
    throw new Error("Formato de cofre legado não suportado. Migre o cofre em um ambiente seguro.");
  }

  // -------- Protocol Verifiers (100% Offline) --------
  function verifyCrl(crl, caPubHex) {
    const body = { ...crl };
    const sig = body.ca_signature;
    delete body.ca_signature;
    verifyPayload(caPubHex, DOMAINS.CRL, body, sig);
  }

  function isRevokedInCrl(crl, certSerial, deviceId) {
    return (crl.revoked || []).some(
      (r) => r.cert_serial === certSerial || (deviceId && r.device_id === deviceId)
    );
  }

  function verifyCertificate(cert, caPubHex, crl = null, nowSec = Math.floor(Date.now() / 1000)) {
    const body = { ...cert };
    const sig = body.ca_signature;
    delete body.ca_signature;
    verifyPayload(caPubHex, DOMAINS.CERT, body, sig);
    if (nowSec > cert.expires_at) {
      throw new Error("Certificado da carteira expirado; conecte para renovar.");
    }
    if (crl) {
      verifyCrl(crl, caPubHex);
      if (isRevokedInCrl(crl, cert.cert_serial, cert.device_id)) {
        throw new Error(`DEVICE_REVOKED: Dispositivo/certificado ${cert.cert_serial} revogado na CRL v${crl.crl_version}.`);
      }
    }
  }

  function verifyLoadVoucher(voucher, caPubHex) {
    const body = { ...voucher };
    const sig = body.ca_signature;
    delete body.ca_signature;
    verifyPayload(caPubHex, DOMAINS.LOAD, body, sig);
  }

  function verifyChargeToken(token, caPubHex, crl = null, nowSec = Math.floor(Date.now() / 1000)) {
    verifyCertificate(token.receiver_cert, caPubHex, crl, nowSec);
    if (token.receiver_id !== token.receiver_cert.wallet_id) {
      throw new Error("receiver_id do Token 1 não bate com o certificado.");
    }
    if (nowSec >= token.issued_at + token.expires_in) {
      throw new Error("TOKEN_EXPIRED: Cobrança expirada. Solicite uma nova cobrança.");
    }
    const core = {
      nxbr_ver: token.nxbr_ver,
      charge_id: token.charge_id,
      receiver_id: token.receiver_id,
      receiver_name: token.receiver_name,
      amount_cents: token.amount_cents,
      issued_at: token.issued_at,
      expires_in: token.expires_in,
      nonce: token.nonce,
      state_hash: token.state_hash
    };
    const expectedShort = deriveShortCode(DOMAINS.SHORT_CHARGE, core);
    if (expectedShort !== token.short_code) {
      throw new Error("INVALID_SHORT_CODE: Código de 8 caracteres adulterado na cobrança.");
    }
    const signable = { ...core, short_code: token.short_code, receiver_cert_serial: token.receiver_cert.cert_serial };
    verifyPayload(token.receiver_cert.public_key, DOMAINS.CHARGE, signable, token.signature);
  }

  function verifyPaymentToken(token, caPubHex, crl = null, expectedCharge = null, nowSec = Math.floor(Date.now() / 1000)) {
    verifyCertificate(token.sender_cert, caPubHex, crl, nowSec);
    if (token.sender_id !== token.sender_cert.wallet_id) {
      throw new Error("sender_id do Token 2 diverge do certificado.");
    }
    if (token.sender_id === token.receiver_id) {
      throw new Error("Auto-transferência não permitida.");
    }
    if (token.amount_cents > token.sender_cert.limits.max_tx_cents) {
      throw new Error("OFFLINE_LIMIT_EXCEEDED: Valor excede o limite do certificado do pagador.");
    }
    const core = {
      nxbr_ver: token.nxbr_ver,
      tx_id: token.tx_id,
      charge_id: token.charge_id,
      nonce: token.nonce,
      sender_id: token.sender_id,
      receiver_id: token.receiver_id,
      amount_cents: token.amount_cents,
      seq_counter: token.seq_counter,
      prev_tx_hash: token.prev_tx_hash,
      tx_timestamp: token.tx_timestamp,
      crl_version: token.crl_version
    };
    const expectedShort = deriveShortCode(DOMAINS.SHORT_PAY, core);
    if (expectedShort !== token.short_code) {
      throw new Error("INVALID_SHORT_CODE: Código de 8 caracteres do comprovante adulterado.");
    }
    const signable = { ...core, short_code: token.short_code, sender_cert_serial: token.sender_cert.cert_serial };
    verifyPayload(token.sender_cert.public_key, DOMAINS.PAY, signable, token.signature);

    if (expectedCharge) {
      if (token.charge_id !== expectedCharge.charge_id) throw new Error("Este comprovante pertence a outra cobrança.");
      if (token.nonce !== expectedCharge.nonce) throw new Error("Nonce de desafio não confere.");
      if (token.receiver_id !== expectedCharge.receiver_id) throw new Error("Destinatário não confere.");
      if (token.amount_cents !== expectedCharge.amount_cents) throw new Error("Valor pago diverge da cobrança.");
    }
  }

  // Mapa volátil em RAM (não serializável) para assinatura sem atrito APENAS de cobranças de entrada (Token 1).
  // Pagamentos de saída (Token 2), sincronização e saques SEMPRE exigem o PIN de 6 dígitos e decifragem do cofre!
  const volatileChargeSigners = new WeakMap();

  class BrowserOfflineWallet {
    constructor(state, chargeSignerKey = null) {
      Object.assign(this, state);
      this.receiptTokens = state.receiptTokens || { ...(state.pendingSyncTokens || {}) };
      this.anchor = state.anchor || {
        highestSeq: this.seqCounter,
        lastChainHead: this.chainHead,
        wiped: this.wiped
      };
      if (chargeSignerKey) {
        volatileChargeSigners.set(this, new Uint8Array(chargeSignerKey));
      }
    }

    static async create({ caPublicKey, certificate, crl, privateKeyBytes, pin, recoveryCode }) {
      validatePin(pin, true);
      const vaultBlob = await encryptPrivateKey(pin, privateKeyBytes, certificate.wallet_id, certificate.device_id);
      const initHead = genesisHash(certificate.wallet_id);
      return new BrowserOfflineWallet(
        {
          caPublicKey,
          certificate,
          crl,
          vaultBlob,
          recoveryCode,
          walletId: certificate.wallet_id,
          holderName: certificate.holder_name,
          role: certificate.role,
          deviceId: certificate.device_id,
          balanceCents: 0,
          seqCounter: 0,
          chainHead: initHead,
          lastSyncAt: Math.floor(Date.now() / 1000),
          offlineSpentCents: 0,
          offlineTxCount: 0,
          failedPinAttempts: 0,
          wiped: false,
          appliedLoadIds: [],
          seenPaidChargeIds: [],
          openCharges: {},
          consumedChargeIds: [],
          consumedTxIds: [],
          seenSenderSeqs: {},
          ledger: [],
          pendingSyncTokens: {},
          receiptTokens: {},
          anchor: { highestSeq: 0, lastChainHead: initHead, wiped: false }
        },
        privateKeyBytes
      );
    }

    assertIntegrity() {
      const now = Math.floor(Date.now() / 1000);
      if (this.wiped || this.anchor.wiped) {
        throw new Error("VAULT_WIPED: Cofre local destruído após 5 erros de PIN. Use recuperação KYC online.");
      }
      if (this.seqCounter < this.anchor.highestSeq) {
        throw new Error("ROLLBACK_DETECTED: Tentativa de restaurar backup antigo bloqueada pela âncora!");
      }
      if (this.seqCounter === this.anchor.highestSeq && this.chainHead !== this.anchor.lastChainHead) {
        throw new Error("ROLLBACK_DETECTED: Histórico local diverge da âncora monotônica!");
      }
      verifyCertificate(this.certificate, this.caPublicKey, this.crl, now);
      return now;
    }

    async _signWithPin(pin, domain, payload) {
      if (this.wiped || !this.vaultBlob) {
        throw new Error("VAULT_WIPED: Cofre destruído; operação bloqueada.");
      }
      let priv = null;
      try {
        priv = await decryptPrivateKey(pin, this.vaultBlob, this.walletId, this.deviceId);
        this.failedPinAttempts = 0;
        return signPayload(priv, domain, payload);
      } catch (_err) {
        this.failedPinAttempts += 1;
        const left = 5 - this.failedPinAttempts;
        if (left <= 0) {
          this.vaultBlob = null;
          this.wiped = true;
          this.anchor.wiped = true;
          const memKey = volatileChargeSigners.get(this);
          if (memKey) memKey.fill(0);
          volatileChargeSigners.delete(this);
          throw new Error("VAULT_WIPED: 5 tentativas incorretas de PIN! Chave privada destruída (zeroization).");
        }
        throw new Error(`AUTH_FAILED: PIN incorreto. Restam ${left} tentativa(s) antes da autodestruição.`);
      } finally {
        if (priv) priv.fill(0);
      }
    }

    lockSession() {
      const memKey = volatileChargeSigners.get(this);
      if (memKey) memKey.fill(0);
      volatileChargeSigners.delete(this);
      return true;
    }

    async unlockSession(pin) {
      const privateBytes = await decryptPrivateKey(pin, this.vaultBlob, this.walletId, this.deviceId);
      volatileChargeSigners.set(this, new Uint8Array(privateBytes));
      privateBytes.fill(0);
      return true;
    }

    async signApiRequestUnlocked(payload) {
      const privateBytes = volatileChargeSigners.get(this);
      if (!privateBytes || !privateBytes.length) {
        throw new Error("Carteira bloqueada. Desbloqueie a carteira antes de cobrar.");
      }
      return signPayload(privateBytes, DOMAINS.API, payload);
    }

    async verifyPinAttempt(pin) {
      return this._signWithPin(pin, DOMAINS.API, { check: "PIN_VERIFY" });
    }

    updateCrl(newCrl) {
      verifyCrl(newCrl, this.caPublicKey);
      if (newCrl.crl_version > this.crl.crl_version) {
        this.crl = newCrl;
        return true;
      }
      return false;
    }

    async signApiRequest(pin, payload) {
      return this._signWithPin(pin, DOMAINS.API, payload);
    }

    applyVisualReceipt(receipt) {
      this.assertIntegrity();
      if (!receipt || typeof receipt !== "object" || !receipt.signature_hex) throw new Error("Comprovante da moeda visual inválido.");
      const body = { ...receipt }; const signature = body.signature_hex; delete body.signature_hex;
      verifyPayload(this.caPublicKey, DOMAINS.API, body, signature);
      if (body.wallet_id !== this.walletId) throw new Error("Comprovante pertence a outra carteira.");
      const receiptId = String(body.receipt_id || body.transaction_id || "");
      if (!receiptId) throw new Error("Comprovante visual sem identificador.");
      this.appliedVisualReceiptIds = this.appliedVisualReceiptIds || [];
      if (this.appliedVisualReceiptIds.includes(receiptId)) throw new Error("REPLAY_DETECTED: comprovante visual já aplicado.");
      const amount = Number(body.amount_cents); const now = Number(body.issued_at) || Math.floor(Date.now() / 1000);
      if (body.kind === "WALLET_BALANCE_SYNC") {
        if (!Number.isSafeInteger(amount) || amount < 0) throw new Error("Saldo de conciliação inválido.");
        this.balanceCents = amount;
        this.appliedVisualReceiptIds.push(receiptId);
        this.chainHead = advanceChainHash(this.chainHead, body.kind, payloadHashHex(DOMAINS.API, body));
        this.anchor.lastChainHead = this.chainHead;
        return this.balanceCents;
      }
      if (!Number.isSafeInteger(amount) || amount <= 0) throw new Error("Valor do comprovante visual inválido.");
      if (body.kind === "VISUAL_RESERVE") {
        const reserved = Number(body.reserved_cents);
        if (!Number.isSafeInteger(reserved) || reserved <= 0 || this.balanceCents < reserved) throw new Error("Saldo local insuficiente para aplicar a reserva visual.");
        this.balanceCents -= reserved;
        this.ledger.unshift({ id: receiptId, type: "VISUAL_RESERVE", amountCents: -reserved, counterparty: "Reserva em moeda visual", shortCode: null, seq: this.seqCounter, ts: now, status: "SYNCED" });
      } else if (body.kind === "VISUAL_CREDIT") {
        this.balanceCents += amount;
        this.ledger.unshift({ id: receiptId, type: "VISUAL_CREDIT", amountCents: amount, counterparty: "Recebimento por moeda visual", shortCode: null, seq: this.seqCounter, ts: now, status: "SYNCED", objectId: body.object_id, feeCents: body.fee_cents || 0, grossCents: body.gross_purchase_cents || body.total_debit_cents || amount, customerWalletId: body.customer_wallet_id || null, transactionId: body.receipt_id || null });
      } else if (body.kind === "VISUAL_PAYMENT") {
        // O saldo já foi reservado quando a moeda visual foi criada. Aprovar
        // a compra reduz somente o saldo do objeto, não debita a carteira outra vez.
        this.ledger.unshift({ id: receiptId, type: "VISUAL_PAYMENT", amountCents: 0, counterparty: "Pagamento autorizado em moeda visual", shortCode: null, seq: this.seqCounter, ts: now, status: "SYNCED", objectId: body.object_id, objectBalanceChangeCents: -amount, transactionId: body.transaction_id || null, sellerWalletId: body.seller_wallet_id || null });
      } else if (body.kind === "VISUAL_REDEEM") {
        this.balanceCents += amount;
        this.ledger.unshift({ id: receiptId, type: "VISUAL_REDEEM", amountCents: amount, counterparty: "Resgate de saldo da imagem", shortCode: null, seq: this.seqCounter, ts: now, status: "SYNCED", objectId: body.object_id });
      } else if (body.kind === "VISUAL_REFUND_DEBIT" || body.kind === "WALLET_TRANSFER_DEBIT") {
        if (this.balanceCents < amount) throw new Error("Saldo local insuficiente para aplicar o débito confirmado.");
        this.balanceCents -= amount;
        this.ledger.unshift({ id: receiptId, type: body.kind, amountCents: -amount, counterparty: body.kind === "VISUAL_REFUND_DEBIT" ? "Devolução de compra visual" : "Transferência NXBR enviada", shortCode: null, seq: this.seqCounter, ts: now, status: "SYNCED", transactionId: body.transaction_id || null, receiverWalletId: body.receiver_wallet_id || null });
      } else throw new Error("Tipo de comprovante visual desconhecido.");
      this.appliedVisualReceiptIds.push(receiptId);
      this.chainHead = advanceChainHash(this.chainHead, body.kind, payloadHashHex(DOMAINS.API, body));
      this.anchor.lastChainHead = this.chainHead;
      return this.balanceCents;
    }

    applyLoadVoucher(voucher) {
      const now = this.assertIntegrity();
      verifyLoadVoucher(voucher, this.caPublicKey);
      if (voucher.wallet_id !== this.walletId) throw new Error("LoadVoucher pertence a outra carteira.");
      if (this.appliedLoadIds.includes(voucher.load_id)) throw new Error("REPLAY_DETECTED: Carga Pix já aplicada.");

      const evHash = payloadHashHex(DOMAINS.LOAD, voucher);
      const prev = this.chainHead;
      const next = advanceChainHash(prev, "LOAD", evHash);
      this.balanceCents += voucher.amount_cents;
      this.chainHead = next;
      this.lastSyncAt = now;
      this.appliedLoadIds.push(voucher.load_id);
      this.anchor.lastChainHead = next;
      this.ledger.unshift({
        id: voucher.load_id,
        type: "LOAD",
        amountCents: voucher.amount_cents,
        counterparty: "Carga Pix",
        shortCode: null,
        seq: this.seqCounter,
        ts: now,
        status: "SYNCED"
      });
      return this.balanceCents;
    }

    /**
     * Gera Token 1 (Cobrança) com apenas o valor — sem pedir PIN, igual a apps bancários reais.
     * Continua assinado em Ed25519 para impedir adulteração de valor ou destinatário!
     */
    async createCharge(amountCents, pin = null, expiresIn = 300) {
      const now = this.assertIntegrity();
      expiresIn = Math.min(300, Math.max(1, Number(expiresIn) || 300));
      if (!Number.isInteger(amountCents) || amountCents <= 0) throw new Error("Informe um valor maior que zero.");
      if (amountCents > this.certificate.limits.max_tx_cents) {
        throw new Error("OFFLINE_LIMIT_EXCEEDED: Valor acima do limite por transação offline (R$ 500,00).");
      }
      const chargeId = `chg_${Ed.bytesToHex(Ed.randomBytes(8))}`;
      const nonce = Ed.bytesToHex(Ed.randomBytes(16));
      const core = {
        nxbr_ver: 1,
        charge_id: chargeId,
        receiver_id: this.walletId,
        receiver_name: this.holderName,
        amount_cents: amountCents,
        issued_at: now,
        expires_in: expiresIn,
        nonce,
        state_hash: this.chainHead
      };
      const shortCode = deriveShortCode(DOMAINS.SHORT_CHARGE, core);
      const signable = { ...core, short_code: shortCode, receiver_cert_serial: this.certificate.cert_serial };

      let signature;
      if (pin !== null) {
        signature = await this._signWithPin(pin, DOMAINS.CHARGE, signable);
      } else {
        const memKey = volatileChargeSigners.get(this);
        if (!memKey) throw new Error("Sessão bloqueada; informe o PIN.");
        signature = signPayload(memKey, DOMAINS.CHARGE, signable);
      }

      const token = { ...core, short_code: shortCode, receiver_cert: this.certificate, signature };
      this.openCharges[chargeId] = token;
      ProximityBus.publishCharge(token);
      return token;
    }

    inspectCharge(chargeOrCodeOrQr) {
      const now = this.assertIntegrity();
      const charge =
        typeof chargeOrCodeOrQr === "string"
          ? ProximityBus.resolveChargeInput(chargeOrCodeOrQr)
          : chargeOrCodeOrQr;
      verifyChargeToken(charge, this.caPublicKey, this.crl, now);
      if (charge.receiver_id === this.walletId) {
        throw new Error("Você não pode pagar uma cobrança gerada por você mesmo.");
      }
      if (this.seenPaidChargeIds.includes(charge.charge_id)) {
        throw new Error("REPLAY_DETECTED: Esta cobrança já foi paga por esta carteira.");
      }
      return {
        charge,
        balanceAfterCents: this.balanceCents - charge.amount_cents,
        sufficientFunds: this.balanceCents >= charge.amount_cents
      };
    }

    async payCharge(chargeOrCodeOrQr, pin) {
      const now = this.assertIntegrity();
      const charge =
        typeof chargeOrCodeOrQr === "string"
          ? ProximityBus.resolveChargeInput(chargeOrCodeOrQr)
          : chargeOrCodeOrQr;
      verifyChargeToken(charge, this.caPublicKey, this.crl, now);
      if (charge.receiver_id === this.walletId) throw new Error("Auto-pagamento proibido.");
      if (this.seenPaidChargeIds.includes(charge.charge_id)) {
        throw new Error("REPLAY_DETECTED: Cobrança já paga anteriormente.");
      }
      const limits = this.certificate.limits;
      if (now - this.lastSyncAt > limits.max_offline_ttl_seconds) {
        throw new Error("OFFLINE_LIMIT_EXCEEDED: Prazo máximo sem sincronização expirado.");
      }
      if (charge.amount_cents > limits.max_tx_cents) {
        throw new Error("OFFLINE_LIMIT_EXCEEDED: Valor acima do limite por transação offline.");
      }
      if (this.offlineSpentCents + charge.amount_cents > limits.max_offline_spend_cents) {
        throw new Error("OFFLINE_LIMIT_EXCEEDED: Teto acumulado offline atingido; sincronize.");
      }
      if (this.offlineTxCount + 1 > limits.max_offline_tx_count) {
        throw new Error("OFFLINE_LIMIT_EXCEEDED: Limite de transações offline seguidas atingido.");
      }
      if (this.balanceCents < charge.amount_cents) {
        throw new Error("INSUFFICIENT_FUNDS: Saldo insuficiente para este pagamento.");
      }

      const nextSeq = this.seqCounter + 1;
      const txId = `tx_${Ed.bytesToHex(Ed.randomBytes(8))}`;
      const prevHash = this.chainHead;
      const core = {
        nxbr_ver: 1,
        tx_id: txId,
        charge_id: charge.charge_id,
        nonce: charge.nonce,
        sender_id: this.walletId,
        receiver_id: charge.receiver_id,
        amount_cents: charge.amount_cents,
        seq_counter: nextSeq,
        prev_tx_hash: prevHash,
        tx_timestamp: now,
        crl_version: this.crl.crl_version
      };
      const shortCode = deriveShortCode(DOMAINS.SHORT_PAY, core);
      const signable = { ...core, short_code: shortCode, sender_cert_serial: this.certificate.cert_serial };
      const signature = await this._signWithPin(pin, DOMAINS.PAY, signable);

      const token = { ...core, short_code: shortCode, sender_cert: this.certificate, signature };
      const evHash = payloadHashHex(DOMAINS.PAY, token);
      const nextHead = advanceChainHash(prevHash, "DEBIT", evHash);

      this.seqCounter = nextSeq;
      this.balanceCents -= charge.amount_cents;
      this.offlineSpentCents += charge.amount_cents;
      this.offlineTxCount += 1;
      this.chainHead = nextHead;
      this.seenPaidChargeIds.push(charge.charge_id);
      this.anchor.highestSeq = nextSeq;
      this.anchor.lastChainHead = nextHead;
      this.pendingSyncTokens[txId] = token;
      this.receiptTokens[txId] = token;
      this.ledger.unshift({
        id: txId,
        type: "DEBIT",
        amountCents: -charge.amount_cents,
        counterparty: charge.receiver_name,
        shortCode,
        seq: nextSeq,
        ts: now,
        status: "PENDING_SYNC"
      });
      ProximityBus.publishPayment(token);
      return token;
    }

    inspectPayment(paymentOrCodeOrQr) {
      const now = this.assertIntegrity();
      const payment =
        typeof paymentOrCodeOrQr === "string"
          ? ProximityBus.resolvePaymentInput(paymentOrCodeOrQr)
          : paymentOrCodeOrQr;
      const expected = this.openCharges[payment.charge_id];
      if (!expected) {
        if (this.consumedChargeIds.includes(payment.charge_id)) {
          throw new Error("REPLAY_DETECTED: Esta cobrança já foi paga anteriormente!");
        }
        throw new Error("Comprovante não corresponde a nenhuma cobrança aberta nesta carteira.");
      }
      verifyPaymentToken(payment, this.caPublicKey, this.crl, expected, now);
      return payment;
    }

    acceptPayment(paymentOrCodeOrQr) {
      const now = this.assertIntegrity();
      const payment =
        typeof paymentOrCodeOrQr === "string"
          ? ProximityBus.resolvePaymentInput(paymentOrCodeOrQr)
          : paymentOrCodeOrQr;
      if (this.consumedChargeIds.includes(payment.charge_id)) {
        throw new Error("REPLAY_DETECTED: Esta cobrança já foi liquidada anteriormente!");
      }
      if (this.consumedTxIds.includes(payment.tx_id)) {
        throw new Error("REPLAY_DETECTED: Comprovante tx_id já recebido!");
      }
      const expected = this.openCharges[payment.charge_id];
      if (!expected) {
        throw new Error("Cobrança não encontrada ou não emitida por esta carteira.");
      }
      // Defesa em profundidade: Token 2 só pode creditar a carteira destinatária.
      // O receiver_id é coberto pela assinatura do pagador e comparado com a cobrança local.
      if (payment.receiver_id !== this.walletId || expected.receiver_id !== this.walletId) {
        throw new Error("RECIPIENT_MISMATCH: Comprovante destinado a outra carteira; crédito bloqueado.");
      }
      const seenSeqs = this.seenSenderSeqs[payment.sender_id] || [];
      if (seenSeqs.includes(payment.seq_counter)) {
        throw new Error(`DOUBLE_SPEND_DETECTED: Pagador reutilizou seq_counter=${payment.seq_counter} offline!`);
      }
      verifyPaymentToken(payment, this.caPublicKey, this.crl, expected, now);

      const evHash = payloadHashHex(DOMAINS.PAY, payment);
      const prev = this.chainHead;
      const next = advanceChainHash(prev, "CREDIT", evHash);
      this.balanceCents += payment.amount_cents;
      this.chainHead = next;
      delete this.openCharges[payment.charge_id];
      this.consumedChargeIds.push(payment.charge_id);
      this.consumedTxIds.push(payment.tx_id);
      seenSeqs.push(payment.seq_counter);
      this.seenSenderSeqs[payment.sender_id] = seenSeqs;
      this.anchor.lastChainHead = next;
      this.pendingSyncTokens[payment.tx_id] = payment;
      this.receiptTokens[payment.tx_id] = payment;
      this.ledger.unshift({
        id: payment.tx_id,
        type: "CREDIT",
        amountCents: payment.amount_cents,
        counterparty: payment.sender_cert.holder_name,
        shortCode: payment.short_code,
        seq: this.seqCounter,
        ts: now,
        status: "PENDING_SYNC"
      });
      return payment;
    }

    async buildSyncEnvelope(pin) {
      const now = Math.floor(Date.now() / 1000);
      if (this.wiped) throw new Error("VAULT_WIPED: Cofre destruído.");
      const txs = Object.values(this.pendingSyncTokens);
      const syncNonce = Ed.bytesToHex(Ed.randomBytes(16));
      const signable = {
        nxbr_ver: 1,
        wallet_id: this.walletId,
        device_id: this.deviceId,
        sync_nonce: syncNonce,
        synced_at: now,
        reported_seq_counter: this.seqCounter,
        reported_chain_head: this.chainHead,
        tx_ids: txs.map((t) => t.tx_id),
        wallet_cert_serial: this.certificate.cert_serial
      };
      const signature = await this._signWithPin(pin, DOMAINS.SYNC, signable);
      return {
        nxbr_ver: 1,
        wallet_id: this.walletId,
        device_id: this.deviceId,
        sync_nonce: syncNonce,
        synced_at: now,
        reported_seq_counter: this.seqCounter,
        reported_chain_head: this.chainHead,
        transactions: txs,
        wallet_cert: this.certificate,
        signature
      };
    }

    confirmSync(serverResponse) {
      if (serverResponse.latest_crl) this.updateCrl(serverResponse.latest_crl);
      const okSet = new Set(serverResponse.confirmed_tx_ids || []);
      for (const id of okSet) delete this.pendingSyncTokens[id];
      for (const item of this.ledger) {
        if (okSet.has(item.id)) item.status = "SYNCED";
      }
      this.lastSyncAt = serverResponse.server_timestamp || Math.floor(Date.now() / 1000);
      this.offlineSpentCents = 0;
      this.offlineTxCount = 0;
    }

    async buildSignedWithdraw(pixKey, amountCents, pin) {
      const now = Math.floor(Date.now() / 1000);
      const requestNonce = Ed.bytesToHex(Ed.randomBytes(16));
      const signable = {
        action: "PIX_WITHDRAW",
        wallet_id: this.walletId,
        pix_key: pixKey,
        amount_cents: amountCents,
        request_nonce: requestNonce,
        timestamp: now
      };
      const signatureHex = await this._signWithPin(pin, DOMAINS.API, signable);
      return {
        wallet_id: this.walletId,
        pix_key: pixKey,
        amount_cents: amountCents,
        request_nonce: requestNonce,
        timestamp: now,
        signature_hex: signatureHex
      };
    }

    applyLocalWithdrawal(withdrawRes) {
      const now = Math.floor(Date.now() / 1000);
      const prev = this.chainHead;
      const evHash = advanceChainHash(prev, "WITHDRAW_ID", withdrawRes.withdraw_id);
      const next = advanceChainHash(prev, "WITHDRAW", evHash);
      this.balanceCents -= withdrawRes.gross_cents;
      this.chainHead = next;
      this.anchor.lastChainHead = next;
      this.ledger.unshift({
        id: withdrawRes.withdraw_id,
        type: "WITHDRAW",
        amountCents: -withdrawRes.gross_cents,
        counterparty: `Saque Pix (${withdrawRes.pix_key})`,
        shortCode: null,
        seq: this.seqCounter,
        ts: now,
        status: "SYNCED"
      });
    }

    cloneSnapshotForAttack() {
      const raw = JSON.parse(JSON.stringify(this));
      raw.anchor = { highestSeq: raw.seqCounter, lastChainHead: raw.chainHead, wiped: false };
      return new BrowserOfflineWallet(raw, null);
    }
  }

  global.NxBrCrypto = {
    DOMAINS,
    ProximityBus,
    BrowserOfflineWallet,
    canonicalJsonBytes,
    deriveShortCode,
    normalizeShortCode,
    encodeQrPacket,
    decodeQrPacket,
    verifyChargeToken,
    verifyPaymentToken,
    verifyCertificate,
    verifyCrl,
    validatePin
  };
})(window);
