<!-- NXBR README — experiência documental em formato de site -->
<div align="center">

# NXBR

### Rede P2P, blockchain e pagamentos com paridade pretendida de 1:1.

**Projeto experimental de moeda digital com validadores independentes, taxa de 0,01 NXBR por operação tarifável e integração financeira condicionada à aprovação de parceiro.**

<br/>

[![Status](https://img.shields.io/badge/status-em%20desenvolvimento-orange?style=for-the-badge)](https://github.com/leopalmeira/nxbr)
[![Plataforma](https://img.shields.io/badge/plataforma-Web%20%2F%20PWA%20%2F%20Android-2563eb?style=for-the-badge)](https://github.com/leopalmeira/nxbr)
[![Rede](https://img.shields.io/badge/rede-P2P%20%2F%20validadores-0f766e?style=for-the-badge)](https://github.com/leopalmeira/nxbr)
[![Taxa](https://img.shields.io/badge/taxa-0%2C01%20NXBR-285c9f?style=for-the-badge)](https://github.com/leopalmeira/nxbr)
[![Licença](https://img.shields.io/badge/uso-projeto%20experimental-64748b?style=for-the-badge)](https://github.com/leopalmeira/nxbr)

<br/>

> [!CAUTION]
> **AMBIENTE EXPERIMENTAL — NÃO É DINHEIRO REAL.** A NXBR ainda não está homologada para movimentar recursos reais. Não deposite dinheiro real, não prometa resgate e não utilize este projeto como serviço financeiro. Pix real/PSP, auditoria independente, controles de produção e homologações ainda não foram concluídos.

<br/>

**[Visão geral](#-visão-geral) · [Como funciona](#-como-funciona) · [Segurança](#-segurança-e-validação) · [Tecnologia](#-tecnologia) · [Instalação](#-instalação-e-execução) · [Limitações](#-o-que-falta-para-produção)**

</div>

---

## 🧩 Arquitetura NXBR — visão do projeto

> **Estado atual:** especificação e preparação técnica. A camada financeira de produção permanece condicionada à aprovação formal de um banco ou instituição de pagamento que aceite a estrutura de recebimento, reserva, emissão e resgate. Até lá, não receber Pix do público, não emitir NXBR resgatável e não anunciar paridade como garantia operacional.

<div align="center">

![Arquitetura geral da rede NXBR](docs/images/nxbr-arquitetura-geral.svg)

<sub>Rede P2P e blockchain independentes para operações internas; parceiro financeiro separado para entrada, reserva e resgate de reais.</sub>

</div>

### Compra e emissão de NXBR

<div align="center">

![Fluxo de compra e emissão de NXBR](docs/images/nxbr-fluxo-emissao.svg)

</div>

A emissão pretendida ocorre somente após o parceiro confirmar e conciliar o Pix liquidado. O evento deve ser autenticado e idempotente: notificações repetidas não podem emitir unidades em duplicidade. A reserva elegível deve cobrir integralmente o NXBR resgatável em circulação.

### Validadores e taxa da rede

<div align="center">

![Validadores independentes e distribuição da taxa NXBR](docs/images/nxbr-validadores-taxas.svg)

</div>

A regra proposta é descontar **0,01 NXBR uma única vez por operação tarifável**. No exemplo de transferência, o remetente paga o valor enviado mais 0,01 NXBR, e o destinatário recebe o valor integral. A divisão 60% / 30% / 10% mostrada no diagrama é apenas ilustrativa e depende de decisão de governança.

### Resgate e queima

<div align="center">

![Fluxo de resgate e queima de NXBR](docs/images/nxbr-fluxo-resgate.svg)

</div>

O saldo é bloqueado durante o pedido. A queima definitiva só acontece depois que o parceiro confirmar o pagamento Pix. Se o pagamento falhar ou expirar, o saldo deve ser desbloqueado ou o processo revertido de forma auditável.

**O que é descentralizável:** carteiras, assinatura de transações, propagação P2P, validação, consenso, histórico e cálculo/distribuição de taxas. **O que continua dependente do parceiro:** entrada de reais, manutenção da reserva e resgates em Pix. A blockchain não comprova sozinha que os reais existem.

---

## ✦ Visão geral

A NXBR é uma carteira pré-paga experimental que pesquisa como duas pessoas podem transferir valor presencialmente mesmo quando os celulares estão sem internet. A operação é preparada e validada localmente: o pagador lê uma cobrança, confere quem vai receber, autoriza com seu PIN e apresenta um comprovante QR assinado. O recebedor verifica esse comprovante no próprio aparelho e registra o crédito uma única vez.

A conexão com a internet é usada em momentos como cadastro inicial, carregamento de saldo de teste e sincronização posterior. **A internet não deve ser necessária para autorizar a leitura e validação presencial de uma transferência já preparada nas carteiras.**

<div align="center">

| O que a NXBR pesquisa | Como aparece no projeto |
|:--|:--|
| Pagamento sem internet | Validação local entre carteiras |
| Identidade do recebedor | Destinatário fixado na cobrança assinada |
| Comprovante reapresentável | Mesmo QR guardado no histórico |
| Proteção contra repetição | Identificadores consumidos e verificação anti-replay |
| Comunicação entre celulares | QR Code; NFC quando compatível |
| Conciliação | Envio posterior dos registros locais |

</div>

## ◈ Como funciona — visão em 30 segundos

<div align="center">

![Fluxo de pagamento offline NXBR](docs/images/nxbr-fluxo-qr-offline.svg)

<sub>Fluxo visual da cobrança até a validação do comprovante.</sub>

</div>

```mermaid
flowchart LR
    A["🏪 Recebedor<br/>cria cobrança"] -->|"Token 1 / QR"| B["📱 Pagador<br/>confere nome e valor"]
    B --> C["🔐 PIN e validações"]
    C --> D["🧾 Token 2 assinado<br/>débito local"]
    D -->|"QR do comprovante"| E["🏪 Recebedor<br/>valida offline"]
    E --> F{"Já foi utilizado?"}
    F -->|"Sim"| G["⛔ Rejeita repetição"]
    F -->|"Não"| H["✓ Crédito local único"]
    H --> I["☁ Sincronização posterior"]
```

### Os dois QR Codes têm funções diferentes

<div align="center">

| 1 · Cobrança | 2 · Comprovante |
|:--:|:--:|
| <img src="docs/images/nxbr-fluxo-qr-offline.svg" alt="Diagrama da cobrança" width="320"/> | <img src="docs/images/nxbr-validacao-comprovante.svg" alt="Diagrama da validação" width="320"/> |
| **Token 1** — informa quem cobra e quanto será pago. | **Token 2** — prova que o pagador autorizou aquela operação. |

</div>

- **Token 1:** nasce no aparelho do recebedor e fixa o valor, a cobrança e a carteira de destino.
- **Token 2:** nasce no aparelho do pagador após as verificações e a confirmação com PIN. É o comprovante assinado que o recebedor precisa validar.
- **Não são intercambiáveis:** o QR de cobrança não é comprovante de pagamento, e o comprovante não pode ser redirecionado para outra carteira.

## ⇄ Jornada completa do pagamento

### Etapa 1 — O recebedor cria a cobrança

<div align="center">

```mermaid
flowchart TD
    A["Recebedor abre a carteira"] --> B["Informa o valor"]
    B --> C["Aplicativo cria charge_id e nonce"]
    C --> D["Vincula receiver_id da própria carteira"]
    D --> E["Assina o Token 1"]
    E --> F["Mostra QR da cobrança"]
```

</div>

O recebedor informa o valor e a carteira gera uma cobrança com identificador aleatório `charge_id`, nonce criptograficamente aleatório, valor em centavos, prazo de validade e identificador da carteira recebedora (`receiver_id`). O conteúdo é assinado pelo recebedor. A assinatura permite que o pagador confira se os dados apresentados vieram de uma carteira reconhecida e não foram alterados no caminho.

O QR de cobrança representa o Token 1 completo. Copiar ou fotografar esse QR não muda o destino, o valor nem a identidade do recebedor. A cobrança continua apontando para a mesma carteira. O aplicativo pagador não deve permitir que o usuário substitua o destinatário por um nome ou identificador digitado manualmente.

**O que precisa ser validado antes de avançar:**

| Verificação | Por que existe |
|:--|:--|
| Assinatura e certificado | Confirmar a origem e integridade da cobrança |
| `receiver_id` | Fixar a carteira que poderá receber |
| `charge_id` e nonce | Identificar aquela cobrança específica |
| Valor em centavos | Evitar alteração do valor na interface |
| Validade | Impedir uso de uma cobrança expirada |

Se qualquer verificação falhar, a operação deve parar antes de solicitar o PIN do pagador. O QR não deve ser tratado como válido apenas porque a câmera conseguiu decodificá-lo.

### Etapa 2 — O pagador confere e autoriza

<div align="center">

```mermaid
flowchart TD
    A["Pagador escaneia Token 1"] --> B["Valida assinatura e certificado"]
    B --> C["Confere nome, valor e recebedor"]
    C --> D["Informa PIN"]
    D --> E{"PIN, saldo e limites válidos?"}
    E -->|"Não"| F["Interrompe sem débito"]
    E -->|"Sim"| G["Assina Token 2"]
```

</div>

A carteira pagadora lê o QR e verifica a assinatura, o certificado, a validade, o valor e a identidade da carteira recebedora. A tela apresenta o nome verificado e o valor assinado. O usuário não recebe um campo para escolher outro destinatário, alterar o `receiver_id` ou substituir o valor por um dado digitado na tela.

Depois da conferência, o PIN autoriza a operação. O aplicativo valida saldo disponível, limites locais e políticas de uso offline. O PIN não é uma autorização para editar os dados da cobrança: `charge_id`, nonce, `receiver_id` e `amount_cents` são derivados do Token 1 que acabou de ser validado.

Se o PIN estiver incorreto, o saldo for insuficiente, a cobrança estiver expirada ou a assinatura não conferir, o processo é interrompido. Nenhum Token 2 deve ser criado e nenhum débito deve ocorrer.

### Etapa 3 — O pagador gera o comprovante e sofre o débito

<div align="center">

```mermaid
flowchart TD
    A["Autorização aprovada"] --> B["Gera tx_id aleatório"]
    B --> C["Monta Token 2 com destino e cobrança"]
    C --> D["Assina o pacote"]
    D --> E["Debita saldo disponível uma única vez"]
    E --> F["Avança contador e hash local"]
    F --> G["Salva Token 2 no histórico"]
    G --> H["Exibe QR para apresentar ao recebedor"]
```

</div>

O Token 2 recebe um identificador aleatório `tx_id`, identifica pagador e recebedor, registra valor, contador sequencial, hash anterior e referência da cobrança. A assinatura do pagador cobre os campos relevantes. O comprovante fica vinculado à pessoa que pagou, à carteira que deve receber e à cobrança que originou a operação.

**O débito acontece no aparelho do pagador assim que a autorização e as validações são concluídas.** O valor deixa o saldo disponível e o Token 2 completo é guardado no histórico e na fila local de sincronização. A leitura posterior pelo recebedor não cria um segundo débito: ela apenas entrega a prova criptográfica de uma operação já autorizada.

Se a câmera falhar ou o recebedor não conseguir ler o QR na primeira tentativa, o pagador abre o comprovante salvo e apresenta novamente exatamente o mesmo QR. O aplicativo não deve gerar outro `tx_id`, assinar outro Token 2 nem debitar novamente por causa de uma falha de leitura.

> **Regra essencial:** reapresentar o comprovante é permitido; criar um segundo pagamento para resolver uma falha de leitura não é.

### Etapa 4 — O recebedor valida e credita uma única vez

<div align="center">

![Validação do comprovante e bloqueio de repetição](docs/images/nxbr-validacao-comprovante.svg)

</div>

Ao ler o Token 2, a carteira recebedora executa as verificações localmente, sem depender de consulta ao servidor. Primeiro verifica certificado e assinatura do pagador. Depois compara o `receiver_id` do comprovante com o identificador da própria carteira e com o destino da cobrança original. Também compara `charge_id`, nonce e valor.

Antes de alterar o saldo, a carteira verifica se `charge_id` ou `tx_id` já foi consumido e se a sequência do remetente apresenta repetição. Uma prova destinada ao Recebedor A não deve creditar a carteira do Recebedor B, mesmo que B receba uma cópia do QR.

| Resultado | Comportamento esperado |
|:--|:--|
| Assinatura inválida | Rejeitar; não creditar |
| Destinatário diferente | Rejeitar; não creditar |
| Cobrança/nonce/valor divergente | Rejeitar; não creditar |
| `tx_id` ou `charge_id` já consumido | Rejeitar repetição |
| Todas as verificações aprovadas | Creditar e marcar como consumido |

Se tudo estiver válido, a carteira credita o valor, fecha a cobrança, registra `charge_id` e `tx_id` como consumidos, grava o lançamento CREDIT e guarda o comprovante na fila de sincronização. O crédito e a marcação de consumo precisam ser persistidos como uma única alteração lógica: não pode haver saldo aumentado sem registro de consumo, nem comprovante marcado como consumido sem o crédito correspondente.

### Etapa 5 — Sincronização posterior

<div align="center">

```mermaid
flowchart LR
    A["📱 Histórico do pagador<br/>DEBIT"] --> C["☁ Servidor de conciliação<br/>quando houver internet"]
    B["📱 Histórico do recebedor<br/>CREDIT"] --> C
    C --> D["Relaciona tx_id e provas"]
    D --> E["Auditoria e tratamento de divergências"]
```

</div>

As duas carteiras conservam seus registros locais. Quando a internet retornar, enviam os registros pendentes para conciliação, auditoria e tratamento de conflitos. A sincronização não deve executar novamente o débito ou o crédito. O servidor usa o identificador da transação para reconhecer registros repetidos e relacionar as provas do pagador e do recebedor.

Se houver conflito de sequência, assinatura ou estado, a ocorrência deve ser tratada como evento de segurança e não corrigida silenciosamente pela interface. A sincronização é posterior: não autoriza nem condiciona a validação presencial que já ocorreu nas carteiras.

## ⛨ Segurança e validação

### Identidade do recebedor: o destino não pode ser trocado

O `receiver_id` é o identificador aleatório da carteira recebedora, associado ao certificado. Ele é copiado da cobrança assinada para o comprovante e fica coberto pela assinatura do pagador. O pagador não escolhe o destino depois de ler a cobrança. Alterar o identificador invalida a assinatura ou faz a carteira recebedora rejeitar o comprovante.

O identificador técnico pode ser inspecionado por alguém que leia o conteúdo do QR. **Ocultar o identificador na tela não é uma fronteira de segurança.** A proteção real vem da assinatura, da correspondência com a cobrança original e da validação no recebedor.

### Proteção contra repetição (anti-replay)

Cada operação recebe `tx_id` aleatório e nonce associado à cobrança. O recebedor mantém os identificadores consumidos. O mesmo QR pode ser reapresentado para resolver falhas de leitura, mas a primeira aceitação válida é a única que pode alterar o saldo.

```text
QR válido e ainda não utilizado  ──► valida ──► credita ──► marca como consumido
QR apresentado novamente         ──► detecta repetição ──► rejeita ──► sem novo crédito
QR com destino diferente         ──► falha de identidade ──► rejeita ──► sem crédito
QR adulterado                    ──► falha de assinatura ──► rejeita ──► sem crédito
```

### Débito, comprovante e crédito: estados diferentes

| Estado | Pagador | Recebedor |
|:--|:--|:--|
| Antes da autorização | Saldo disponível | Cobrança aberta |
| Após PIN e assinatura | Débito local realizado | Ainda não recebeu |
| Após leitura válida | Débito permanece registrado | Crédito local realizado |
| Após sincronização | Registro conciliado | Registro conciliado |

**Falha de entrega não desfaz o débito automaticamente.** Se o recebedor ainda não recebeu o Token 2, o pagamento permanece aguardando a entrega do comprovante. O pagador reapresenta o QR salvo no histórico. Não se credita o recebedor sem Token 2 válido nem se devolve automaticamente o valor ao pagador.

### Limite importante: gasto duplo em aparelhos isolados

A prevenção local de replay impede que a mesma carteira recebedora credite duas vezes o mesmo comprovante. Isso não equivale a consenso global entre aparelhos completamente desconectados. Duas lojas sem comunicação não conhecem instantaneamente o estado uma da outra. Um estado de pagador clonado ou restaurado em outro aparelho pode permitir tentativas conflitantes.

Reduzir esse risco exige chaves não exportáveis, armazenamento seguro, contador monotônico confiável quando disponível, limites de exposição offline, detecção de forks e reconciliação posterior. O contador sequencial e o hash anterior ajudam a identificar repetição, quebra de sequência e divergências, mas não provam sozinhos que outro recebedor isolado não aceitou uma cópia conflitante.

> **Não existe promessa de prevenção absoluta de todo gasto duplo entre dispositivos sem comunicação.** Essa limitação deve permanecer explícita na interface e na documentação.

### Criptografia atual e pós-quântica

<div align="center">

| Camada | Situação documentada |
|:--|:--|
| Proteção local da carteira | AES-256-GCM |
| Assinatura de tokens | Ed25519 |
| Hash e encadeamento | SHA-256 |
| Criptografia pós-quântica | **Ainda não implementada** |

</div>

O protocolo atualmente usa Ed25519 e SHA-256. Ed25519 **não é assinatura pós-quântica**. ML-DSA (FIPS 204) e ML-KEM (FIPS 203) são padrões que podem fazer parte de uma migração futura, preferencialmente híbrida e auditada. Não se deve anunciar proteção pós-quântica como ativa neste código antes da implementação, dos testes e da revisão independente.

### Invariantes que o código e os testes devem preservar

1. O nome e o valor apresentados ao pagador vêm da cobrança assinada e validada.
2. O pagador não pode editar ou escolher o `receiver_id` depois de ler a cobrança.
3. O Token 2 conserva destinatário, valor, `charge_id` e nonce do Token 1.
4. Cada pagamento confirmado gera `tx_id` aleatório e comprovante assinado.
5. O pagador sofre um único débito; reapresentar o QR não cria outro débito.
6. Apenas a carteira cujo ID corresponde ao destinatário pode aceitar o comprovante.
7. O mesmo `tx_id` ou `charge_id` não pode gerar segundo crédito na mesma carteira.
8. A marcação de consumo e o lançamento CREDIT devem ser persistidos juntos.
9. A sincronização posterior não autoriza nem duplica a liquidação offline.
10. A interface não oferece entrada manual de código curto como forma de pagar ou receber.

### Sobre o campo legado `short_code`

As telas do aplicativo não exibem chave de metadado legado, não oferecem campo para digitar código e não permitem usar um metadado legado como comprovante. **A estrutura interna ainda mantém um campo legado `short_code` em alguns tokens e registros para compatibilidade com versões anteriores e auditoria.** Esse campo não é apresentado na interface, não é uma credencial e não autoriza pagamento ou crédito.

Sua remoção definitiva do formato criptográfico exige migração coordenada e versionada de modelos, funções de assinatura e verificação, banco de dados, API, sincronização e testes de compatibilidade. Não é seguro apagar o campo de apenas um componente e deixar os demais em versões incompatíveis.

## ⇄ Comunicação entre aparelhos

<div align="center">

| <div align="center">▦ QR Code</div> | <div align="center">⌁ NFC</div> | <div align="center">× Bluetooth</div> |
|:--|:--|:--|
| **Fluxo principal** | **Alternativa opcional** | **Não utilizado** |
| Funciona pela câmera e tela. Transporta o pacote assinado completo. | Disponível em aparelhos Android compatíveis, usando HCE/ISO-DEP. | O projeto não depende de Bluetooth para transferir pagamentos. |

</div>

O QR Code é a alternativa de maior alcance, pois não exige hardware especial além da câmera e da tela. O NFC pode ser usado como transporte alternativo em aparelhos compatíveis. O wrapper Android requer Android 8.0+ e suporte HCE/ISO-DEP no aparelho que apresenta o pacote; os dois aparelhos precisam ter suporte NFC adequado. O fluxo NFC exige aproximação para receber a cobrança e outra para transmitir o comprovante.

A presença de NFC no aparelho, por si só, não garante que a comunicação telefone-a-telefone funcione em todos os fabricantes e versões de firmware. É necessário testar fisicamente o conjunto de aparelhos.

## ◉ Aplicativo, site e arquitetura

| Parte | Local no projeto | Responsabilidade |
|:--|:--|:--|
| Site institucional | Rota raiz `/` | Explica a proposta e o estado experimental |
| Carteira PWA | Rota `/carteira` | Interface web instalável |
| Núcleo de carteira | `src/nxbr/core/wallet.py` | Regras locais de pagamento e recebimento |
| Modelos e tokens | `src/nxbr/core/models.py` | Estrutura dos dados e comprovantes |
| Ponte criptográfica web | `src/nxbr/web/crypto-bridge.js` | Operações criptográficas no navegador |
| Aplicativo Android | `android/` | Integração NFC |
| Testes | `tests/` | Verificações automatizadas de regras e protocolo |
| Diagramas | `docs/images/` | Ilustrações da jornada e validação |

### Caminho dos dados no código

```mermaid
flowchart TB
    UI["Interface PWA"] --> BRIDGE["crypto-bridge.js"]
    UI --> API["API / servidor"]
    BRIDGE --> WEBWALLET["Carteira local web"]
    API --> CORE["Núcleo Python"]
    CORE --> MODELS["Modelos e tokens"]
    CORE --> LEDGER["Ledger e pending_sync_tokens"]
    ANDROID["Wrapper Android NFC"] --> BRIDGE
    TESTS["Testes automatizados"] -. verificam .-> CORE
    TESTS -. verificam .-> BRIDGE
```

### Correspondência entre fluxo e funções

| Operação | Implementação |
|:--|:--|
| Pagamento no núcleo Python | `OfflineWallet.pay_charge()` em `src/nxbr/core/wallet.py` |
| Recebimento no núcleo Python | `OfflineWallet.accept_payment()` em `src/nxbr/core/wallet.py` |
| Pagamento no navegador | `payCharge()` em `src/nxbr/web/crypto-bridge.js` |
| Recebimento no navegador | `acceptPayment()` em `src/nxbr/web/crypto-bridge.js` |
| Codificação QR | `encode_payment_qr()` / `encode_payment_qr` |
| Histórico e fila de sincronização | `ledger` e `pending_sync_tokens` (Python); `ledger` e `pendingSyncTokens` (web) |

## ◉ Site público, saldo e Pix

A página institucional fica na raiz (`/`) e apresenta a proposta NXBR. A carteira web/PWA é acessada em `/carteira`. O manifesto permite instalar a carteira como PWA. O site deve deixar claro que o projeto está em desenvolvimento, que a referência 1 NXBR = R$ 1,00 não é promessa de resgate e que a integração Pix real ainda não está disponível.

O serviço hospedado não deve oferecer modo de demonstração, créditos fictícios ou confirmação Pix simulada ao público. A integração com um provedor Pix real ainda não foi concluída; por isso, entrada e saída por Pix permanecem indisponíveis neste ambiente. Não confunda um fluxo de teste local com dinheiro ou saldo resgatável.

## ◈ Resgate de crédito NXBR por voucher offline

### Objetivo do fluxo

O resgate de crédito deve ser simples: a tela apresenta **um único campo para inserir o código e um botão “VALIDAR CÓDIGO”**. A validação e a aplicação do crédito acontecem localmente, sem chamada de API e sem necessidade de internet no momento do resgate.

O crédito de referência deste fluxo é de **1.000 NXBR (100.000 centavos)**. A interface não deve pedir chave Pix, valor, nome ou outros dados para validar esse voucher.

### Como o voucher funciona

Um código digitável simples compartilhado não é suficiente para validar um crédito com segurança offline: sem conexão, o aplicativo não consegue consultar o servidor para saber se o código é legítimo, se já foi usado ou se foi revogado. Por isso, o formato previsto é um voucher criptograficamente assinado pela autoridade certificadora (CA) da NXBR.

1. **Emissão com conexão:** um serviço autorizado emite o voucher e o vincula ao identificador (`wallet_id`) da carteira de destino.
2. **Entrega e armazenamento:** o titular recebe e guarda o código/voucher para resgatá-lo posteriormente.
3. **Validação offline:** o aplicativo decodifica o voucher e verifica localmente a assinatura da CA, o formato, o valor, o identificador da carteira e o identificador único (`load_id`).
4. **Aplicação única:** se todas as verificações forem aprovadas, a carteira adiciona o crédito e registra `load_id` como utilizado no armazenamento local.
5. **Repetição rejeitada:** uma segunda tentativa na mesma carteira é recusada, sem novo crédito.

### Regras de segurança

| Campo/regra | Finalidade |
|:--|:--|
| Assinatura da CA | Provar que o voucher foi emitido por autoridade confiável e não foi adulterado |
| `wallet_id` | Impedir que o voucher seja aplicado em outra carteira |
| `load_id` | Identificar unicamente a carga e bloquear repetição |
| `amount_cents` | Fixar o valor autorizado no próprio voucher |
| Verificação local | Permitir resgate sem internet depois da emissão |
| Persistência do estado | Manter o histórico de cargas aplicadas após fechar e reabrir o aplicativo |

A chave privada da CA permanece exclusivamente no servidor ou em infraestrutura segura de assinatura. **Ela nunca deve ser incluída no aplicativo, no navegador ou no repositório.** O aplicativo contém somente a chave pública necessária para verificar assinaturas.

### Limite importante do uso offline

O vínculo ao `wallet_id` impede que um voucher destinado a uma carteira seja aceito por outra. O controle local de `load_id` impede reaplicação na mesma carteira. Porém, dois dispositivos totalmente desconectados não compartilham instantaneamente o estado de consumo: a garantia global contra cópias, restaurações ou clonagem de uma mesma carteira exige proteção adicional de chaves/armazenamento e conciliação posterior no servidor.

Portanto, o projeto não deve prometer prevenção absoluta de duplicidade entre cópias independentes de uma carteira enquanto estiver offline.

### Estado da implementação

**Status: implementado, testado e publicado em produção.**

- A tela usa um único campo de código e o botão **VALIDAR CÓDIGO**.
- O código promocional inicial é convertido online, uma única vez, em um voucher compacto com prefixo `NXBR1.`, assinado pela CA e vinculado à carteira.
- O voucher pode ser guardado e validado depois sem internet. O aplicativo decodifica o conteúdo localmente e chama `BrowserOfflineWallet.applyLoadVoucher`, que verifica assinatura, carteira de destino e repetição.
- O estado da carteira é salvo no cofre local após o crédito.
- Se a resposta da emissão se perder, repetir a solicitação na mesma carteira devolve o voucher já emitido, sem gerar uma nova carga. Outra carteira não pode reutilizar o código promocional consumido.

**Limites:** a emissão/conversão do código promocional inicial ainda exige internet. A validação do voucher `NXBR1.` é offline. O vínculo à carteira e o controle local de `load_id` impedem uso em outra carteira e reaplicação no mesmo estado local; não garantem prevenção absoluta contra clonagem/restauração de cópias independentes de uma carteira totalmente desconectada.

---
## ◈ Comprovante QR e dados de conciliação (especificação v2)

A especificação detalhada do comprovante está em [docs/ESPECIFICACAO_COMPROVANTE_QR_V2.md](docs/ESPECIFICACAO_COMPROVANTE_QR_V2.md). Ela separa os dados visíveis ao pagador/recebedor, os campos assinados do Token 2 e os dados privados destinados à conciliação.

**Atualização de interface:** o histórico agora mantém uma cópia local do Token 2 separada da fila de sincronização, permitindo reabrir o QR mesmo depois do ACK do servidor. A tela do comprovante exibe pagador, recebedor, valor, data/hora, identificador da transação e identificador da cobrança.

**Já existentes no protocolo:** nome do pagador pelo certificado `sender_cert.holder_name`, valor, data/hora, `tx_id`, `charge_id`, destinatário, contador, hash anterior, assinatura, débito local, histórico, validação offline e bloqueio de repetição.

**Ainda não ativado:** saldo anterior/posterior criptografado dentro do QR para leitura exclusiva pelo servidor. Esse recurso depende de uma chave pública de conciliação distribuída de forma autenticada e gestão segura da chave privada no servidor. Não será inserido saldo em texto puro nem uma chave secreta fixa no aplicativo. A documentação marca esse recurso como pendente para não afirmar uma proteção que o código ainda não oferece.

## ⌘ Instalação e execução

### Requisitos

- Python compatível com as dependências declaradas no projeto.
- Git para obter o código.
- Navegador moderno para executar a carteira PWA.
- Android SDK e Gradle apenas para compilar o wrapper Android.
- Dois aparelhos NFC compatíveis para validar a comunicação NFC real.

### Executar localmente

```bash
git clone https://github.com/leopalmeira/nxbr.git
cd nxbr

python -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt
python run_server.py
```

Abra `http://127.0.0.1:8000`. Para desenvolvimento e testes automatizados, utilize exclusivamente dados descartáveis e os testes isolados do projeto. Não habilite emissão de créditos fictícios em ambientes públicos.

### Testar o fluxo entre duas carteiras

1. Aguarde o deploy do branch `main` no Render.
2. Abra o endereço do serviço e atualize o aplicativo. Se a tela antiga persistir, feche e reabra o navegador/PWA para renovar o Service Worker.
3. Em cada aparelho, crie uma carteira separada com nome, documento e PIN. O primeiro cadastro exige internet.
4. No aparelho do recebedor, gere uma cobrança e mostre o QR Code.
5. No aparelho do pagador, escaneie o QR, confira nome e valor e autorize com o PIN.
6. No aparelho do recebedor, escaneie o QR do comprovante para validar e receber uma única vez.
7. Apresente novamente o mesmo QR para confirmar que a repetição é rejeitada sem novo crédito.
8. Ative o modo offline e repita os testes presenciais com carteiras previamente preparadas.
9. Reconecte depois para verificar o envio dos registros pendentes.

Cada aparelho deve ter sua própria carteira. A carteira local existente pode ser desbloqueada sem internet no mesmo aparelho depois do cadastro inicial. **Esses passos são testes técnicos; não representam movimentação de dinheiro real.**

### Configuração do Render

- Configure `NXBR_CA_ENCRYPTION_KEY` no painel do Render como secret de 64 caracteres hexadecimais (32 bytes). Gere localmente com `python -c "import secrets; print(secrets.token_hex(32))"`. Nunca coloque a chave no Git.
- O plano gratuito do Render usa armazenamento efêmero: banco SQLite e dados do servidor podem ser perdidos em reinícios ou deploys. Este serviço é apenas para teste; use PostgreSQL e armazenamento persistente antes de qualquer operação financeira.
- `NXBR_ENABLE_SANDBOX_PIX=true` habilita confirmações manuais fictícias. Não habilite isso em ambiente público ou de produção.

### Aplicativo Android NFC

O projeto Android está em `android/`. O CI compila o APK de depuração e publica o artefato `nxbr-android-debug` na execução do GitHub Actions.

Para gerar um APK local, com Android SDK e Gradle instalados:

```bash
gradle -p android -PnxbrWebUrl=https://SEU-DOMINIO-HTTPS/ :app:assembleDebug
```

O APK precisa ser instalado e testado fisicamente em dois aparelhos NFC compatíveis. O build de CI não substitui o teste real de aproximação.

## ◉ O que falta para produção

<div align="center">

| Área | Situação |
|:--|:--|
| Fluxo QR offline e validação local | Em desenvolvimento/testes |
| Identidade do recebedor e anti-replay local | Implementação parcial e testes |
| Remoção integral do campo legado `short_code` | Pendente de migração versionada |
| Proteção anti-rollback por hardware | Pendente |
| Criptografia pós-quântica | Não implementada |
| Testes físicos em dois aparelhos | Pendente de validação documentada |
| PostgreSQL e persistência de produção | Pendente |
| KMS/HSM e gestão de chaves operacional | Pendente |
| Integração Pix real / PSP | Não concluída |
| Auditoria criptográfica independente | Pendente |
| Homologação regulatória e operacional | Pendente |

</div>

### Checklist técnico antes de qualquer uso financeiro

- [ ] Revisão independente do desenho criptográfico e do código.
- [ ] Implementação e auditoria de proteção de chaves em hardware.
- [ ] Estratégia de limites e reconciliação para exposição offline.
- [ ] Migração versionada para remover o campo legado do protocolo.
- [ ] Testes físicos de QR e NFC em diferentes aparelhos.
- [ ] Persistência, backup, recuperação e monitoramento de produção.
- [ ] Integração com PSP/Pix real, com controles operacionais e contratuais.
- [ ] Análise jurídica, regulatória e de prevenção a fraude.
- [ ] Plano de resposta a incidentes e auditoria contínua.

A prevenção de gasto duplo entre dispositivos totalmente desconectados tem limites. Há controles locais de identidade, assinatura, anti-replay e conciliação, mas ainda não existe uma âncora anti-rollback baseada em hardware nem consenso global em tempo real. A tarifa própria NXBR para transferências internas e saques está zerada no código; eventuais custos de PSP externo dependem do contrato.

> [!WARNING]
> **Não utilizar para movimentar dinheiro real.** O ambiente hospedado permanece experimental, sem integração Pix real e sem homologação financeira. A documentação não substitui auditoria de segurança, análise jurídica ou testes em aparelhos físicos.

## ⌁ Glossário rápido

| Termo | Significado |
|:--|:--|
| Token 1 | Cobrança assinada criada pelo recebedor |
| Token 2 | Comprovante assinado criado pelo pagador |
| `receiver_id` | Identificador da carteira que deve receber |
| `charge_id` | Identificador único da cobrança |
| `tx_id` | Identificador único da transação |
| Nonce | Valor aleatório usado uma vez para vincular a operação |
| Anti-replay | Regra que rejeita a reutilização de uma operação já aceita |
| Ledger | Histórico de lançamentos da carteira |
| `pending_sync_tokens` | Registros aguardando sincronização posterior |
| PWA | Aplicativo web que pode ser instalado pelo navegador |
| HCE / ISO-DEP | Tecnologias usadas na comunicação NFC compatível |

---

<div align="center">

### NXBR · Projeto experimental de pagamentos offline

Documentação técnica e visual do fluxo, das regras de segurança e das limitações conhecidas.

**Transparência primeiro: o que está implementado, o que está em teste e o que ainda falta.**

[Repositório no GitHub](https://github.com/leopalmeira/nxbr) · [Abrir o projeto no Render](https://nxbr.onrender.com/)

</div>


## ◈ Carteira offline com cadeia progressiva de saldo e recuperação

### Objetivo

O NXBR pesquisa pagamentos presenciais entre duas carteiras sem exigir internet no momento da compra. O pagamento é autorizado no aparelho do pagador e validado no aparelho do recebedor. A conexão é usada posteriormente para sincronizar provas e reconciliar estados, não para intermediar cada transferência.

Isso significa que a transferência entre carteiras pode ocorrer localmente, sem passar por Pix ou por uma autorização online de um banco a cada compra. **Não significa que emissão, venda inicial, custódia, conversão ou resgate de NXBR estejam automaticamente fora do sistema financeiro ou das regras legais aplicáveis.** O projeto não deve ser usado para ocultar vendas, patrimônio ou obrigações fiscais. A classificação jurídica depende do funcionamento efetivo do produto e precisa ser avaliada antes de qualquer operação com valor real.

### Fluxo de pagamento entre dois aparelhos

1. **Cobrança:** o lojista informa o valor. Sua carteira gera o QR de cobrança com valor, identificador da cobrança, nonce e identidade da carteira recebedora, protegidos por assinatura.
2. **Conferência:** o pagador escaneia o QR e confere o nome/identidade verificada do recebedor e o valor.
3. **Autorização:** o pagador informa o PIN. A carteira verifica assinatura, validade, saldo disponível e limites offline.
4. **Débito local:** aprovada a operação, a carteira do pagador reduz o saldo uma única vez, registra a transação e gera um comprovante QR exclusivo.
5. **Recebimento:** o lojista escaneia o comprovante. Sua carteira valida assinatura, destinatário, valor, cobrança, sequência e identificador de transação. Se válido e ainda não consumido, credita o saldo local uma única vez.
6. **Histórico nos dois aparelhos:** pagador e recebedor guardam seus próprios lançamentos e comprovantes. A operação não depende de conexão com servidor para acontecer localmente.
7. **Sincronização posterior:** quando algum aparelho voltar à internet, poderá enviar provas pendentes para validação e reconciliação.

### Conteúdo do comprovante e privacidade do saldo

O comprovante QR pode transportar dois conjuntos lógicos de dados:

- **Dados necessários ao recebedor:** valor, identificador da transação, referência da cobrança, carteira destinatária e assinatura que permite validar o pagamento.
- **Dados destinados à conciliação do protocolo:** contador sequencial, hash anterior, hash atual e estado/saldo resultante da carteira, quando necessário ao desenho final.

O saldo do pagador não deve aparecer na tela do lojista. Se o protocolo precisar transportar saldo ou estado de carteira para o servidor, esses campos devem ser criptografados para a chave pública de conciliação do serviço e autenticados pela assinatura da carteira. Esconder um campo na interface não o torna secreto: sem criptografia, qualquer leitor do QR poderia inspecioná-lo.

**Minimização de dados:** a implementação deve enviar ao servidor apenas os dados necessários para verificar integridade, sequência, prevenção de duplicidade, recuperação e conciliação. O servidor não precisa receber descrições de produtos, notas de compra ou outros detalhes comerciais que não sejam necessários ao protocolo. A privacidade técnica não elimina obrigações legais de registro, contabilidade ou atendimento a ordens válidas.

### Cadeia progressiva de operações

Cada pagamento autorizado deve acrescentar um elo à sequência local da carteira:

- `wallet_id`: identificador da carteira;
- `sequence`: contador monotônico/sequencial da operação;
- `tx_id`: identificador aleatório único da transação;
- `previous_hash`: hash do estado/operação anterior;
- `current_hash`: hash calculado sobre os campos canônicos da operação atual;
- `balance_after`: saldo resultante, protegido para conciliação quando transportado;
- `signature`: assinatura digital sobre os campos relevantes.

Exemplo ilustrativo de saldo:

| Momento | Operação | Saldo local |
|:--|:--|--:|
| Inicial | Saldo preparado | 1.000 NXBR |
| 1 | Compra na loja A: 200 NXBR | 800 NXBR |
| 2 | Compra na loja B: 300 NXBR | 500 NXBR |
| 3 | Compra na loja C: 200 NXBR | 300 NXBR |

O próximo elo referencia o hash anterior. Assim, alterações, lacunas e divergências na cadeia podem ser detectadas durante a sincronização. Hash progressivo, contador e assinatura **não provam isoladamente** que não existe uma cópia clonada da carteira ou uma operação conflitante aceita por outro aparelho offline.

### Atualização do servidor por meio do recebedor

Se o pagador estiver offline e o lojista tiver internet, o lojista pode encaminhar o comprovante recebido e o pacote criptografado de conciliação. O servidor verifica assinatura, sequência, hash, identificadores já recebidos e consistência com o último estado conhecido.

Exemplo: a carteira começa com 1.000 NXBR e realiza três pagamentos offline, terminando localmente com 300 NXBR. Se o terceiro lojista sincronizar a cadeia completa ou provas suficientes e verificáveis das operações anteriores, o servidor poderá atualizar o último estado comprovado para 300 NXBR sem que o pagador tenha se conectado.

**Atenção:** receber apenas o último QR com `balance_after=300` não basta. O servidor precisa verificar a cadeia desde um estado confiável, ou receber uma prova criptográfica equivalente que não possa ser forjada ou reutilizada. Se faltarem operações, houver bifurcação de sequência ou a carteira apresentar um estado incompatível, o servidor deve marcar a atualização como pendente/conflitante, não aceitar o saldo cegamente.

### Recuperação após perda ou roubo do aparelho

A recuperação em um novo telefone deve usar autenticação do titular e um mecanismo de recuperação de chaves previamente configurado. O servidor pode restaurar o último estado comprovado e os registros sincronizados. Operações feitas offline depois da última sincronização só poderão ser recuperadas se houver cópias/provas disponíveis — por exemplo, nos comprovantes guardados pelos recebedores — e depois de uma reconciliação.

O sistema deve permitir revogar a carteira/aparelho perdido e impedir que uma cópia antiga volte a operar como se fosse o estado atual. A senha da conta, sozinha, não deve recriar chaves privadas perdidas nem provar que um saldo offline não sincronizado ainda existe.

### Limites de segurança que permanecem explícitos

- O débito local reduz o saldo disponível daquela instalação da carteira, mas não impede sozinho clonagem, restauração de backup antigo ou uso de uma segunda cópia isolada.
- Dois lojistas totalmente desconectados não compartilham instantaneamente o estado global do pagador.
- O hash progressivo detecta alteração/quebra de sequência; não é consenso distribuído nem proteção anti-rollback por si só.
- A carteira precisa de armazenamento protegido, chaves não exportáveis quando disponíveis, contadores confiáveis, limites de exposição offline, detecção de bifurcações e conciliação.
- O recebedor só deve creditar após validar o comprovante e persistir atomicamente o crédito com o consumo do identificador.
- O mesmo comprovante pode ser reapresentado para concluir a entrega, mas jamais pode gerar um segundo crédito.
- Até a reconciliação, a interface deve distinguir estado confirmado localmente de estado conciliado pela rede.

### Privacidade e funcionamento fora de linha

O objetivo arquitetural é que o conteúdo comercial detalhado permaneça nas carteiras dos participantes, enquanto a rede recebe apenas provas e metadados estritamente necessários à segurança e à conciliação. O protocolo não precisa consultar um banco ou um servidor central a cada pagamento presencial. Internet pode ser necessária para aquisição inicial de créditos, resgate em reais, sincronização, recuperação e outros serviços externos.

O projeto não promete anonimato absoluto, ausência de registros legalmente exigíveis, imunidade a fiscalização ou dispensa de obrigações fiscais dos comerciantes. A operação offline é uma característica técnica do meio de pagamento, não uma autorização para deixar de cumprir a legislação aplicável.


---

# 🧭 Arquitetura do protocolo NXBR — projeto em espera de parceiro financeiro

> **Status do projeto: especificação e preparação técnica.** O desenvolvimento da camada financeira de produção permanece condicionado à aprovação formal de um banco ou instituição de pagamento parceira que aceite, por contrato, a estrutura de entrada em reais, reserva, emissão e resgate descrita abaixo. Até essa aprovação, **não receber Pix do público, não emitir NXBR resgatável e não anunciar paridade como garantia operacional**.

## 1. Objetivo e princípios

O NXBR está sendo planejado como uma rede P2P para movimentação de unidades digitais, com paridade pretendida de **1 NXBR = R$ 1,00**. A rede deve permitir que carteiras assinem operações, nós independentes propaguem e verifiquem transações e validadores participem do consenso sem exigir autorização bancária a cada transferência interna.

A paridade com o real, porém, não nasce da blockchain: depende de reais efetivamente recebidos, reserva disponível, reconciliação, direito de resgate e uma estrutura financeira aceita pelo parceiro e compatível com as regras aplicáveis.

Princípios do projeto:

- Emissão somente depois de confirmação e conciliação de reais efetivamente liquidados.
- Cobertura integral pretendida: reserva elegível de pelo menos R$ 1,00 para cada 1 NXBR resgatável em circulação.
- Transferências internas validadas pelo protocolo, sem chamada bancária por operação.
- Nós e validadores operados por entidades realmente independentes.
- Regras públicas, auditáveis e previsíveis para emissão, queima, taxas e governança.
- Privacidade e segurança sem ocultar operações nem contornar obrigações legais.

## 2. Camadas da arquitetura

| Camada | Responsabilidade |
|---|---|
| Carteiras | Gestão de chaves, assinatura, saldo, histórico e autorização das operações. |
| Rede P2P | Propagação de transações e blocos entre nós. |
| Validadores e consenso | Verificação das regras e acordo sobre a ordem das transações. |
| Blockchain | Registro replicado de emissões, transferências, taxas e queimas. |
| Módulo de taxas | Desconto de 0,01 NXBR por operação tarifável e distribuição segundo regra pública. |
| Ponte financeira | Integração com parceiro para Pix, reserva, resgates, conciliação e evidências financeiras. |

## 3. Referência do Bitcoin e adaptação ao NXBR

O Bitcoin utiliza carteiras com chaves criptográficas, transações assinadas, nós que verificam as regras e uma blockchain replicada. Mineradores propõem blocos por prova de trabalho; os nós verificam se esses blocos obedecem ao protocolo.

O NXBR pode aproveitar assinaturas digitais, nós completos, propagação P2P, histórico encadeado, validação determinística e incentivos por taxas. Não é obrigatório copiar a mineração do Bitcoin: o consenso deve ser escolhido conforme abertura da rede, quantidade de validadores, disponibilidade, custo, segurança e governança.

**Diferença essencial:** Bitcoin não promete conversibilidade fixa em reais. O NXBR pretende manter paridade 1:1 e, por isso, precisa comprovar a existência e disponibilidade da reserva. Uma blockchain não prova, por si só, que há reais depositados.

## 4. Transferência interna e taxa de 0,01 NXBR

A regra econômica proposta é descontar **0,01 NXBR uma única vez por operação tarifável**. No exemplo de transferência, o remetente paga o valor enviado mais a taxa; o destinatário recebe integralmente o valor informado.

Exemplo: Maria envia 100,00 NXBR para João.

| Item | Valor |
|---|---:|
| Saldo inicial de Maria | 150,00 NXBR |
| Valor enviado a João | 100,00 NXBR |
| Taxa única da rede | 0,01 NXBR |
| Débito total de Maria | 100,01 NXBR |
| Crédito de João | 100,00 NXBR |
| Saldo final de Maria | 49,99 NXBR |

Fluxo:

```mermaid
flowchart TD
  A[Carteira do remetente cria a operação] --> B[Assina a transação]
  B --> C[Propaga aos nós P2P]
  C --> D[Verificação de assinatura, saldo e anti-gasto-duplo]
  D --> E[Consenso dos validadores]
  E --> F[Débito do valor + 0,01 NXBR]
  F --> G[Crédito integral ao destinatário]
  G --> H[Registro e distribuição da taxa]
```

A governança ainda precisa definir quais eventos serão tarifáveis: transferência, pagamento, compra/emissão, resgate, estorno, operação offline e contratos. A política deve impedir cobrança duplicada para o mesmo evento. A taxa do protocolo não substitui nem elimina eventuais tarifas cobradas pelo banco por Pix, conta, KYC ou outros serviços.

### Distribuição ilustrativa da taxa

| Destino | Percentual ilustrativo | Por operação |
|---|---:|---:|
| Tesouraria / desenvolvimento | 60% | 0,006 NXBR |
| Pool de validadores | 30% | 0,003 NXBR |
| Manutenção / segurança | 10% | 0,001 NXBR |
| **Total** | **100%** | **0,010 NXBR** |

Os percentuais são apenas uma hipótese de trabalho, não uma decisão definitiva. A governança deverá definir custódia da tesouraria, auditoria, critérios de remuneração e alterações de parâmetros.

### Simulação de arrecadação bruta

| Operações por dia | Taxas por dia | Taxas em 30 dias |
|---:|---:|---:|
| 10.000 | 100 NXBR | 3.000 NXBR |
| 100.000 | 1.000 NXBR | 30.000 NXBR |
| 300.000 | 3.000 NXBR | 90.000 NXBR |
| 1.000.000 | 10.000 NXBR | 300.000 NXBR |

São cenários matemáticos, não previsão de volume ou lucro. Devem ser descontados infraestrutura, segurança, auditoria, suporte, tributos e demais despesas.

## 5. Validadores e consenso

Validadores executam o protocolo, verificam transações e participam do consenso. Descentralização exige operadores diferentes, controle independente das chaves, diversidade de infraestrutura e governança que impeça uma única organização de controlar a maioria.

Um exemplo didático com sete participantes pode ser analisado em protocolos BFT. Em uma família clássica com regra 3f + 1, sete validadores permitem tolerar até dois participantes bizantinos sob hipóteses específicas. Isso não torna automaticamente seguro qualquer conjunto de sete servidores. O protocolo precisa ser conhecido, implementado corretamente, auditado e testado.

Alternativas a avaliar:

- **Proof of Work:** segurança por competição computacional; maior consumo de energia e necessidade de mineração.
- **Proof of Stake:** validadores comprometem participação; exige desenho contra concentração e regras de penalidade.
- **BFT:** consenso entre validadores; pode oferecer finalização rápida, mas requer política de entrada, saída e independência dos operadores.

Celulares podem atuar como carteiras e nós leves. Não devem ser tratados automaticamente como validadores críticos: disponibilidade, bateria, conectividade, adulteração e identidade Sybil são desafios importantes.

## 6. Compra, emissão e lastro

Fluxo pretendido:

```mermaid
flowchart TD
  A[Usuário solicita compra] --> B[Parceiro recebe o Pix]
  B --> C[Parceiro confirma liquidação por canal autenticado]
  C --> D[Conciliação e verificação de evento único]
  D --> E[Protocolo emite a quantidade correspondente]
  E --> F[Carteira recebe o NXBR]
```

A emissão deve ocorrer somente após a confirmação autenticada e conciliada do pagamento. Comprovante em imagem enviado pelo usuário não é evidência suficiente. Webhooks repetidos precisam ser idempotentes: o mesmo Pix não pode gerar duas emissões.

A reserva elegível deve cobrir integralmente o passivo de NXBR resgatável. Depósitos não liquidados, promessas de pagamento ou valores indisponíveis não podem ser contados como lastro.

## 7. Resgate e queima

A queima definitiva deve ocorrer apenas depois de confirmação do pagamento em reais. O fluxo evita que o usuário perca tokens sem receber o Pix.

```mermaid
flowchart TD
  A[1. Usuário solicita resgate] --> B[2. Saldo é bloqueado]
  B --> C[3. Rede verifica saldo e regras]
  C --> D[4. Parceiro processa o Pix]
  D --> E{Pagamento confirmado?}
  E -->|Sim| F[5. Protocolo queima os NXBR]
  E -->|Não| G[Desbloqueio ou tratamento de falha]
  F --> H[6. Conciliação da reserva e da queima]
```

Estados recomendados: REQUESTED, LOCKED, PAYOUT_PENDING, PAID_CONFIRMED, BURNED, FAILED e EXPIRED. Se o Pix falhar ou expirar, o saldo deve ser desbloqueado ou o processo revertido de forma auditável. Nunca queimar irreversivelmente antes da confirmação do pagamento.

## 8. Banco ou instituição parceira — condição para avançar

O parceiro precisa aceitar formalmente o caso de uso completo, não apenas oferecer uma conta PJ ou uma API Pix genérica. A negociação deve esclarecer:

- Estrutura jurídica e operacional da reserva (segregada, vinculada, escrow ou outra) e sua adequação a uma reserva contínua.
- Titularidade dos recursos e direito econômico aos rendimentos.
- Recebimentos Pix, identificação, webhooks, limites, tarifas e conciliação.
- Pagamentos Pix de resgate, confirmação de liquidação e tratamento de falhas.
- Extratos, relatórios e evidências para auditoria independente.
- KYC/KYB, monitoramento, prevenção a ilícitos e responsabilidades de cada parte.
- Bloqueio, indisponibilidade, encerramento contratual e plano de continuidade.
- Aprovação expressa do modelo de emissão, circulação e resgate do NXBR.

**O projeto fica em espera para a camada financeira de produção até encontrar e contratar um parceiro que aprove esse desenho.** Não presumir que uma API pública, uma conta escrow de marketplace ou uma conta comum autorizam manter reserva permanente para tokens resgatáveis.

## 9. O que é e o que não é descentralizado

| Função | Natureza |
|---|---|
| Criação e assinatura de transferências | Descentralizável nas carteiras dos usuários |
| Propagação P2P | Descentralizável entre nós |
| Validação e consenso | Descentralizável se os operadores forem independentes |
| Histórico da blockchain | Replicado pelos nós |
| Cálculo e distribuição da taxa | Automatizável pelo protocolo |
| Entrada de reais | Depende de parceiro e infraestrutura Pix |
| Reserva e resgate em reais | Dependem de recursos reais, contratos e instituição |
| Auditoria da reserva | Exige evidência externa e auditoria |

A rede pode reduzir a dependência de um operador central nas transferências internas. A conversibilidade em reais, entretanto, continuará dependendo da reserva e de uma ponte financeira verificável.

## 10. Segurança e pagamentos offline

Controles essenciais: assinaturas digitais, proteção de chaves, prevenção a gasto duplo, identificadores únicos, idempotência, monitoramento, backups, releases assinados, testes de falha e auditoria independente.

Pagamentos offline têm risco adicional: dois aparelhos desconectados podem tentar gastar o mesmo saldo antes de sincronizar. Um QR assinado, sozinho, não elimina esse risco. Opções incluem limites baixos, saldo previamente reservado para uso offline, sequência de transações, recibos assinados, hardware seguro quando disponível e sincronização posterior. A rede deve indicar claramente quando uma operação é provisória e quando se torna final.

## 11. Governança e decisões pendentes

Ainda precisam ser deliberados: mecanismo de consenso, número e critérios de entrada de validadores, política de taxa e eventos tarifáveis, percentuais de distribuição, controle da tesouraria, atualizações do protocolo, gestão de emergência, regras offline e estrutura jurídica da reserva.

A empresa pode iniciar o desenvolvimento e, ao longo do tempo, compartilhar poder de governança. Essa descentralização só é real se forem verificáveis os poderes de alterar código, parâmetros, validadores, tesouraria e regras de emissão.

## 12. Etapas para retomada

1. Fechar a especificação do protocolo e o modelo de transações.
2. Implementar protótipo local com carteiras, assinaturas, nós e taxa.
3. Montar testnet com validadores independentes e consenso.
4. Executar testes de gasto duplo, falhas, partições e recuperação.
5. Fazer revisão de segurança e auditoria independente.
6. Negociar e obter aprovação formal de parceiro financeiro.
7. Integrar Pix, reserva, emissão, resgate e conciliação em sandbox.
8. Obter análise jurídica, regulatória, contábil e tributária antes de qualquer piloto com recursos reais.
9. Realizar piloto controlado com limites, suporte e auditoria.
10. Somente então avaliar produção e abertura mais ampla da rede.

## 13. Questões jurídicas e regulatórias

O enquadramento depende da atividade efetiva: quem emite, promete resgate, mantém a reserva, presta serviços de pagamento, controla contas e oferece serviços relacionados a ativos virtuais. Descentralização técnica não elimina deveres de identificação, registros, tributação, prevenção a ilícitos ou cooperação com autoridades.

Antes de receber recursos do público, obter parecer especializado sobre emissor, moeda eletrônica/serviços de pagamento, ativos virtuais, papel do parceiro, adequação da Inova Simples, contabilidade, tributos, proteção de dados e deveres de prevenção a ilícitos. Este README é uma especificação de projeto, não um parecer jurídico nem autorização para operar.

## 14. Status atual

- [x] Conceito de rede P2P e paridade pretendida documentados.
- [x] Regra proposta de taxa única de 0,01 NXBR por operação tarifável documentada.
- [x] Fluxos conceituais de compra/emissão e resgate/queima documentados.
- [x] Dependência de parceiro financeiro e reserva integral explicitadas.
- [ ] Parceiro financeiro aprovado e contrato assinado.
- [ ] Modelo jurídico-regulatório validado.
- [ ] Consenso e governança implementados e auditados.
- [ ] Testnet com validadores independentes aprovada.
- [ ] Integração financeira e conciliação testadas ponta a ponta.
- [ ] Auditoria de segurança e autorização para piloto concluídas.

**Até que as condições acima sejam atendidas, o NXBR permanece um projeto experimental/documental. Não há promessa de disponibilidade, paridade efetiva ou resgate em reais.**
