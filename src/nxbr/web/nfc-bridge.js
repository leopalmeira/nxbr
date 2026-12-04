(function (global) {
  "use strict";
  const nativeBridge = global.NxBrNfcNative;
  const pending = new Map();
  let nextId = 1;
  const api = {
    get available() {
      try { return !!nativeBridge && nativeBridge.isAvailable(); } catch (_e) { return false; }
    },
    publish(kind, envelope) {
      if (!this.available) throw new Error("NFC indisponível neste aparelho.");
      if (!["CHARGE", "PAYMENT"].includes(kind) || !envelope || envelope.kind !== kind || envelope.version !== 1) throw new Error("Envelope NFC NxBr inválido.");
      if (!nativeBridge.publish(kind, JSON.stringify(envelope))) throw new Error("Não foi possível disponibilizar o pacote NFC.");
      return true;
    },
    read(kind) {
      if (!this.available) return Promise.reject(new Error("NFC indisponível. Use o QR Code."));
      if (!["CHARGE", "PAYMENT"].includes(kind)) return Promise.reject(new Error("Tipo NFC inválido."));
      const id = String(nextId++);
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject, kind });
        try { nativeBridge.startReader(id, kind); }
        catch (err) { pending.delete(id); reject(err); }
      });
    },
    _complete(id, payloadJson, errorMessage) {
      const item = pending.get(String(id));
      if (!item) return;
      pending.delete(String(id));
      if (errorMessage) { item.reject(new Error(String(errorMessage))); return; }
      try {
        const envelope = JSON.parse(payloadJson);
        if (!envelope || envelope.version !== 1 || envelope.kind !== item.kind || !envelope.token) throw new Error("O aparelho próximo transmitiu um pacote NFC inválido.");
        item.resolve(envelope);
      } catch (err) { item.reject(err); }
    }
  };
  global.NxBrNfc = api;
})(window);
