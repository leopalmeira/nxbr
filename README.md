# Projeto NxBr — Carteira Digital Offline com Criptografia Ed25519

Implementação das **Fases 1 e 2 (Etapas 1 a 8)** da especificação do ecossistema **NxBr**: carteira digital em circuito fechado lastreada 1:1 em Real (BRL) com carga/resgate via Pix (Sandbox) e transferências presenciais **100% offline** (P2P e P2B), recirculação multi-salto e defesa em profundidade contra fraudes.

> **Aviso:** Ambiente Sandbox com créditos fictícios para validação criptográfica e testes de ataque. Operação com dinheiro real exige HSM, atestação de hardware mobile (StrongBox/Secure Enclave), auditoria externa e adequação regulatória junto ao Banco Central do Brasil (Lei nº 12.865/2013).

## Arquitetura do Projeto

```text
nxbr/
├── docs/
│   └── SECURITY_ARCHITECTURE.md   # Modelo de Ameaças (STRIDE + 7 Camadas) e protocolo formal
├── src/nxbr/
│   ├── core/
│   │   ├── crypto.py              # Ed25519, AES-256-GCM, Argon2id, JSON canônico, códigos 8 chars
│   │   ├── models.py              # Schemas estritos (Token 1, Token 2, Cert, CRL, LoadVoucher, Sync)
│   │   ├── protocol.py            # Verificação criptográfica 100% offline compartilhada
│   │   ├── vault.py               # Cofre AES-256-GCM + 5 erros=wipe + Âncora Anti-Rollback
│   │   └── wallet.py              # Motor da Carteira Offline + recirculação + hash-chain
│   ├── server/
│   │   ├── security.py            # Root CA Ed25519, Rate Limiter e Security Headers (CSP)
│   │   ├── database.py            # SQLite WAL + Ledger Mestre Append-Only encadeado por hash
│   │   ├── service.py             # PKI, Pix On/Off-Ramp, Conciliação Forense, CRL e Quarentena
│   │   └── app.py                 # API REST FastAPI + PWA Offline auto-hospedado
│   └── web/                       # WebApp PWA 100% offline (zero CDNs externos)
│       ├── index.html             # Simulador 3 Celulares + Lab de Ataques + Auditoria
│       ├── ed25519.js             # RFC 8032 Ed25519 + SHA-256/512 puro em JS
│       ├── qr.js                  # Gerador ISO/IEC 18004 QR Code SVG puro em JS
│       ├── crypto-bridge.js       # Motor de carteira offline e cofre AES-256-GCM no navegador
│       ├── app.js                 # Interface interativa e modo avião
│       └── sw.js                  # Service Worker Cache-First
├── tests/
│   ├── test_core_crypto_and_vault.py
│   ├── test_offline_protocol_and_recirculation.py
│   ├── test_fraud_and_attack_simulations.py
│   └── test_api_e2e_and_security.py
└── run_server.py
```

## Como Executar

### 1. Rodar a Suíte de Testes (Funcionais + Ataques Adversariais)
```powershell
.\.venv\Scripts\python.exe -m pytest
```

### 2. Iniciar o Servidor + PWA Offline
```powershell
.\.venv\Scripts\python.exe run_server.py
```
Acesse no navegador: `http://127.0.0.1:8000` (Documentação interativa da API em `http://127.0.0.1:8000/api/docs`).

## Roteiro de Demonstração no Navegador
1. Clique em **"Inicializar 3 Carteiras Demo"** (gera chaves Ed25519 locais, cifra cofres com PIN de 6 dígitos e carrega R$ 100 em João e R$ 200 na Loja Exemplo via Pix simulado).
2. Ative o botão **"MODO AVIÃO (OFFLINE)"** no topo (bloqueia todas as requisições de rede ao servidor).
3. Na **Loja Exemplo**, clique em **"Cobrar (Token 1)"** (R$ 50,00) → gera QR Code SVG + código curto de 8 caracteres.
4. No celular de **João**, leia a cobrança e autorize com o PIN `482917` → gera **Token 2** assinado em Ed25519.
5. Na **Loja Exemplo**, valide o Token 2 offline → saldo sobe para R$ 250,00 na hora.
6. Ainda em **Modo Avião**, gere uma cobrança de R$ 50,00 no **Fornecedor Central** e pague diretamente pela **Loja Exemplo** (recirculação multi-salto).
7. Desative o Modo Avião, sincronize as carteiras e consulte a aba **"3. Auditoria & Ledger Central"**.
8. Explore a aba **"2. Laboratório de Ataques"** para disparar simulações reais de MITM, Replay, Clonagem/Gasto Duplo, Força Bruta de PIN, Rollback e Roubo + Quarentena + CRL.
