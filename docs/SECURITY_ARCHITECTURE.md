# Arquitetura de Segurança e Modelo de Ameaças — Projeto NxBr

> **Status:** Fase 1 & 2 (Ambiente Sandbox / Créditos Simulados — Sem Dinheiro Real)  
> **Padrão Criptográfico:** Ed25519 (RFC 8032) · AES-256-GCM (NIST SP 800-38D) · Argon2id (RFC 9106) · SHA-256 (FIPS 180-4)

---

## 1. Princípio de Defesa em Profundidade (e Honestidade Técnica)

Em pagamentos **100% offline**, não existe "mágica" apenas em software que torne um dispositivo fisicamente comprometido (com root/jailbreak e acesso à memória RAM) absolutamente impossível de ser inspecionado. Por isso, o **NxBr** é projetado com **Defesa em Profundidade em 7 Camadas**, separando:

1. **Segurança Criptográfica Provável (Protocolo & Servidor):** Impossível forjar assinaturas, alterar valores, reutilizar recibos ou esconder gasto duplo durante a conciliação.
2. **Isolamento de Chave e Anti-Rollback (Abstração de Hardware):** O código separa a custódia da chave privada e o contador monotônico nas interfaces `KeyProvider` e `MonotonicAnchor`. No protótipo atual, utilizam cofre criptografado AES-256-GCM + selo externo anti-rollback; nos apps nativos de produção, essas mesmas interfaces conectam-se diretamente ao **Android StrongBox/TEE** e **iOS Secure Enclave** sem alterar uma única linha do protocolo.
3. **Limitação Econômica de Dano (Gestão de Risco):** Tetos por transação, teto acumulado offline, número máximo de saltos/operações sem sincronia e prazo máximo sem conexão (TTL), combinados com revogação (CRL) e quarentena em caso de roubo.

---

## 2. Infraestrutura de Chaves Públicas (PKI NxBr)

Para que **dois celulares que nunca se viram antes** consigam validar um pagamento **sem internet**, o NxBr implementa uma PKI dedicada:

```text
[Root CA NxBr (Ed25519 - Servidor / HSM em produção)]
        │
        ├── Assina WalletCertificate (identidade + chave pública + dispositivo + limites + validade)
        ├── Assina LoadVoucher (lastro criptográfico de carga Pix On-Ramp)
        └── Assina CRL (Certificate Revocation List com versão monotônica)
```

### Validação 100% Offline no Recebimento
A chave pública da **Root CA NxBr** vem fixada (*pinned*) dentro do aplicativo. Quando o Cliente envia o **Token 2** ao Lojista offline, o pacote carrega o `WalletCertificate` do Cliente. O Lojista verifica localmente:
1. A assinatura da Root CA no `WalletCertificate` do pagador;
2. Se o certificado não está expirado (`expires_at`) nem revogado na **CRL local**;
3. Se `sender_id` coincide com o `wallet_id` do certificado;
4. Se o valor respeita os limites offline do certificado (`max_tx_cents`);
5. Se a assinatura Ed25519 do **Token 2** é válida para a chave pública contida no certificado;
6. Se `charge_id` e `nonce` batem exatamente com a cobrança (**Token 1**) gerada pelo Lojista;
7. Se o comprovante (`tx_id` e par `(sender_id, seq_counter)`) nunca foi aceito anteriormente.

---

## 3. Protocolo de Tokens e Separação de Domínio

### Regras Invioláveis de Serialização
- **Zero ponto flutuante (`float`):** Todo valor monetário é representado exclusivamente como inteiro em centavos (`amount_cents: int`, ex.: `5000` = R$ 50,00).
- **JSON Canônico Determinístico:** Chaves ordenadas lexicograficamente, sem espaços extras, UTF-8 estrito (`separators=(",", ":")`, `ensure_ascii=False`).
- **Separação de Domínio (Domain Separation Tags):** Toda mensagem assinada ou hasheada recebe um prefixo fixo de contexto para impedir ataques *cross-protocol* ou confusão de assinatura:
  - `NXBR:v1:CERT:` — Certificado de Carteira
  - `NXBR:v1:CRL:` — Lista de Revogação Assinada
  - `NXBR:v1:LOAD:` — Comprovante de Carga Pix (On-Ramp)
  - `NXBR:v1:CHARGE:` — Token 1 (Ordem de Cobrança do Lojista)
  - `NXBR:v1:PAY:` — Token 2 (Comprovante de Pagamento do Cliente)
  - `NXBR:v1:SYNC:` — Envelope de Sincronização Dispositivo → Servidor
  - `NXBR:v1:API:` — Assinatura Zero-Trust de Requisições de API

### Token 1 — Ordem de Cobrança (Assinada pelo Lojista)
Inclui `nxbr_ver`, `charge_id`, `receiver_id`, `receiver_name`, `amount_cents`, `issued_at`, `expires_in`, `nonce` (128 bits CSPRNG), `short_code`, `state_hash`, `receiver_cert` e `signature` Ed25519.  
*Por que assinar o Token 1?* Para impedir que um atacante intercepte ou altere um QR Code no balcão trocando o `receiver_id` ou inflando o valor sem o pagador detectar.

### Token 2 — Comprovante de Pagamento (Assinado pelo Cliente)
Inclui `nxbr_ver`, `tx_id`, `charge_id`, `nonce` (eco do desafio do Token 1), `sender_id`, `receiver_id`, `amount_cents`, `seq_counter` (estritamente monotônico), `prev_tx_hash` (encadeamento SHA-256 da carteira), `tx_timestamp`, `short_code`, `crl_version`, `sender_cert` e `signature` Ed25519.

### Regra de Segurança do Código Curto de 8 Caracteres (`XXXX-XXXX`)
O `short_code` usa alfabeto Crockford Base32 sem ambiguidade (`23456789ABCDEFGHJKMNPQRSTVWXYZ`, removendo `0, O, 1, I, L`) e é derivado deterministicamente do SHA-256 do payload canônico.  
**Regra absoluta:** Um código de 8 caracteres **nunca** autoriza ou valida dinheiro sozinho. Ele serve exclusivamente para conferência visual rápida e indexação do payload criptográfico completo em canais locais (QR/NFC/BLE).

---

## 4. Cofre Local Blindado e Proteção do PIN de 6 Dígitos

Como um PIN numérico de 6 dígitos possui apenas $10^6$ combinações, a proteção contra força bruta offline exige quatro defesas combinadas:
1. **Derivação de Chave com Argon2id:** Parâmetros fortes (`time_cost=3`, `memory_cost=65536 KiB`, `parallelism=2`, `hash_len=32`) com *salt* aleatório de 256 bits por carteira, tornando ataques em GPU/ASIC drasticamente lentos.
2. **Cifragem Autenticada AES-256-GCM:** Chave privada Ed25519 e estado sensível são cifrados com nonce aleatório de 96 bits a cada gravação e **AAD (Additional Authenticated Data)** amarrado a `wallet_id|device_id|vault_version`.
3. **Bloqueio e Autodestruição (Zeroization):** Após **5 erros consecutivos de PIN**, o cofre local bloqueia permanentemente e apaga/zera o material cifrado da chave privada em disco e memória, exigindo recuperação via KYC online.
4. **Comparação em Tempo Constante:** Toda verificação de hash/MAC usa `hmac.compare_digest` para mitigar ataques de temporização (*timing side-channels*).

---

## 5. Matriz de Ameaças e Contramedidas (7 Camadas)

| Ameaça / Vetor de Ataque | Como o Atacante Tenta | Contramedida no NxBr |
|---|---|---|
| **1. Clonagem de Carteira** | Copia arquivos do app para outro aparelho e tenta gastar o mesmo saldo em 2 locais offline. | Vínculo `device_id` no `WalletCertificate` + chave ligada ao dispositivo/TEE + detecção forense de fork de `seq_counter` na conciliação com prova criptográfica irrefutável + bloqueio imediato e CRL. |
| **2. Backup Rollback** | Faz backup do saldo R$ 500, gasta R$ 500 offline e restaura o backup antigo para gastar de novo. | **Âncora Monotônica Anti-Rollback (`MonotonicAnchor`)** armazenada fora do snapshot do cofre: impede carregar estado com `seq_counter` ou `chain_head` inferior ao selado. Mesmo que o atacante burle o storage local, o servidor detecta o fork de `seq_counter` na sincronização. |
| **3. Gasto Duplo (Double-Spend)** | Gera dois pagamentos distintos com o mesmo `seq_counter` ou acima do saldo real. | Validação local de saldo + contador monotônico + **Detecção Forense no Servidor**: ao detectar duas assinaturas válidas com mesmo `(sender_id, seq_counter)` ou saldo negativo, o servidor gera uma `FraudProof` assinada, congela a conta KYC e publica o dispositivo na CRL. |
| **4. Replay de Comprovante (Token 2)** | Reapresenta um Token 2 já pago para a mesma loja ou para outra loja. | Cada Token 1 exige um `nonce` único de 128 bits e `charge_id` único; o Token 2 ecoa ambos dentro da assinatura Ed25519. O recebedor rejeita qualquer `tx_id`, `charge_id`, `nonce` ou `(sender_id, seq_counter)` já consumido. |
| **5. Adulteração de Cobrança (Token 1)** | Altera o valor de R$ 50 para R$ 500 ou troca o destinatário no QR Code. | Token 1 é assinado em Ed25519 pelo Lojista; qualquer bit alterado invalida a assinatura e o `short_code` determinístico. |
| **6. Falsificação de Saldo ou Histórico** | Edita o banco local para inflar saldo de R$ 10 para R$ 10.000. | O cofre local é autenticado por AES-256-GCM + cadeia de hashes (`prev_tx_hash`) enraizada em `LoadVoucher` assinado pela Root CA e em `Token 2` assinados por terceiros. O servidor **jamais confia em um saldo declarado** — ele reconstrói o saldo exclusivamente somando cargas Pix confirmadas e comprovantes assinados válidos. |
| **7. Roubo de Celular em Modo Avião** | Ladrão rouba aparelho sem internet e tenta gastar antes do bloqueio remoto. | 1) PIN obrigatório em toda compra (wipe em 5 erros); 2) Limites offline (teto por compra, teto acumulado e TTL máximo); 3) Revogação imediata na CRL (bloqueia sincronização e propaga por gossip entre carteiras); 4) **Quarentena de Saldo** no servidor durante a janela de conciliação antes de liberar o remanescente para o novo dispositivo do titular. |
| **8. Perda / Quebra do Aparelho antes de Sincronizar** | Celular do pagador quebra antes de voltar à internet. | **Prova Mútua (Backup Cruzado):** O Token 2 assinado fica também na carteira do recebedor; assim que o recebedor sincronizar, o servidor concilia débito e crédito de forma idempotente. |
| **9. Ataques na API HTTP (CSRF, XSS, Replay, SQLi)** | Injeção de SQL, captura de sessão, replay de requisição de sincronização ou XSS no PWA. | Queries 100% parametrizadas (SQLite WAL), CSP estrito (zero scripts externos/CDN), Headers de segurança (`X-Frame-Options: DENY`, `nosniff`), Rate Limiting por IP/carteira, validação Pydantic rigorosa e requisições autenticadas com assinatura Ed25519 + timestamp + nonce. |

---

## 6. Recirculação Offline Multi-Salto (João → Loja → Fornecedor)

Quando a **Loja** recebe R$ 50,00 de **João** (offline), o `Token 2` de João entra no ledger local da Loja, atualizando `chain_head` e `balance_cents`. A Loja pode imediatamente gastar esses mesmos R$ 50,00 com um **Fornecedor** (também 100% offline).

Na sincronização posterior, o servidor:
1. Recebe os lotes assinados (em qualquer ordem — mesmo que o Fornecedor sincronize antes da Loja ou de João!);
2. Verifica cada certificado, assinatura Ed25519 e integridade do pacote;
3. Constrói o grafo causal de transações (`load` → `tx1` → `tx2`) e aplica a conciliação idempotente no **Ledger Mestre Append-Only Encadeado por Hash**;
4. Retorna recibo de conciliação assinado para que os aparelhos marquem seus registros como `SYNCED` (registros locais **nunca são descartados** antes dessa confirmação!).

---

## 7. Checklist Obrigatório Antes de Operar com Dinheiro Real (Fase 3)

- [ ] **HSM / KMS:** Migrar a chave privada da Root CA para HSM FIPS 140-3 Level 3 (ex.: AWS CloudHSM / GCP Cloud HSM).
- [ ] **Apps Nativos com Hardware Security:** Implementar `KeyProvider` em Android StrongBox/Keystore e iOS Secure Enclave com atestação de dispositivo (Play Integrity / Apple App Attest).
- [ ] **Integração Pix Oficial + Custódia Segregada:** Integrar PSP homologado pelo Banco Central com conta de pagamento segregada conforme Lei nº 12.865/2013 e resoluções BCB.
- [ ] **Auditoria Independente & Pentest:** Revisão formal do protocolo criptográfico, testes de penetração mobile/API e adequação à LGPD.
