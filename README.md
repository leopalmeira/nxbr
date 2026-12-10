# NxBr — moeda digital com pagamentos offline

A NxBr é uma carteira de moeda digital pré-paga, com transferência presencial entre carteiras, mesmo sem internet. Este repositório contém o aplicativo web/PWA, API central de cadastro e conciliação e um wrapper Android para NFC.

> **AMBIENTE DE TESTES. NÃO É DINHEIRO REAL.** O serviço Render definido neste repositório habilita explicitamente o Pix sandbox para que seja possível testar a emissão de créditos fictícios. Não use este ambiente para depósitos, pagamentos ou saques reais. Pix real, PSP, custódia e homologação financeira ainda não estão integrados.

## Fluxo de pagamento offline

1. O cobrador informa o valor e gera uma cobrança assinada com QR Code e chave aleatória de oito caracteres.
2. O pagador escaneia o QR Code **ou digita a chave**. Com NFC compatível, aproxima os aparelhos e a NxBr transmite a cobrança assinada completa; a chave curta é conferida contra o pacote.
3. A tela do pagador mostra o nome do cobrador e o valor. O pagador confere e autoriza com PIN de seis dígitos.
4. A carteira debita localmente o saldo e gera um comprovante assinado, com QR Code e chave de confirmação de oito caracteres.
5. O pagador mostra o QR Code ao cobrador **ou o cobrador digita a chave de confirmação**. Com NFC compatível, aproxima os aparelhos e recebe o comprovante assinado completo.
6. O cobrador valida assinatura, valor, destino, nonce e replay antes de creditar o saldo local.
7. As carteiras guardam os registros offline e sincronizam/conferem com o servidor quando a internet voltar.

A chave curta de oito caracteres é um identificador conveniente, não uma assinatura nem prova de pagamento. NFC ou QR transportam o pacote criptográfico completo. Uma chave digitada só é aceita quando corresponde ao pacote recebido e validado.

## Regra imutável: liquidação offline após PIN

Esta regra é parte obrigatória do protocolo NXBR e não pode ser alterada por telas, API, servidor ou sincronização:

1. O pagador confere nome do cobrador e valor da cobrança assinada.
2. Ao informar o PIN correto, a carteira verifica saldo, limites offline, validade do certificado, cobrança, nonce e proteção contra repetição.
3. Se todas as verificações forem aprovadas e houver saldo, a carteira **debita imediatamente o pagador**, avança seu contador/hash local e cria o Token 2 assinado digitalmente. Se não houver saldo ou qualquer verificação falhar, não há débito nem comprovante.
4. O Token 2 é o comprovante criptográfico da transferência: contém pagador, cobrador, valor, identificador único, contador sequencial, hash anterior, referência à cobrança, código curto e assinatura digital do pagador. O QR Code transporta o pacote completo.
5. O cobrador recebe o Token 2 por leitura do QR Code ou NFC. **Não existe consulta a servidor nem participação de validador de rede durante a compra.** A própria carteira do cobrador confere localmente a assinatura digital, o certificado, o destinatário, o valor, a cobrança, o nonce e a proteção contra repetição; se os dados forem válidos, credita imediatamente o saldo local.
6. As duas carteiras gravam a mesma operação com o mesmo identificador: o pagador mantém o débito e o cobrador mantém o crédito, cada qual em seu histórico local encadeado e na fila de sincronização. A sincronização posterior apenas transmite esses registros à rede descentralizada para propagação, auditoria e tratamento de conflitos. Ela não autoriza, não cria e não condiciona a liquidação presencial.

O código de oito caracteres é um identificador de conferência, não contém sozinho todos os dados nem a assinatura do Token 2. Portanto, em uma transferência totalmente offline entre dois aparelhos independentes, o comprovante completo deve ser transportado pelo QR Code ou NFC. Digitar somente os oito caracteres só pode localizar um pacote que já esteja disponível no contexto local ou por um serviço online; não é criptograficamente possível reconstruir a assinatura a partir do código curto.

A implementação de referência está em `src/nxbr/core/wallet.py` e `src/nxbr/web/crypto-bridge.js`. O pagador debita em `pay_charge/payCharge`; o cobrador faz a verificação criptográfica local e credita em `accept_payment/acceptPayment`. Isso não é consenso nem validação por terceiros: é a conferência necessária para a carteira aceitar um comprovante assinado. Os testes de protocolo devem preservar essas invariantes.

## Árvore de execução e segurança: débito, comprovante e crédito offline

A transferência é iniciada e debitada na carteira do pagador. O recebimento pelo cobrador é uma etapa posterior e independente. **O pagador não recupera automaticamente o saldo só porque o cobrador ainda não leu o comprovante.** Depois da confirmação com PIN, aquele valor deixa de estar disponível para novas compras e fica representado pelo comprovante assinado, guardado no histórico e na fila local de sincronização.

```text
PAGADOR                                      COBRADOR
  |                                             |
  | 1. Lê QR da cobrança (Token 1)              |
  |<--------------------------------------------|
  |
  | 2. Confere nome, valor e destino
  | 3. Informa PIN
  |
  +-- PIN incorreto? --------------------------> FIM
  |     Nenhum débito; nenhum Token 2.
  |
  +-- Saldo insuficiente / cobrança inválida? -> FIM
  |     Nenhum débito; nenhum Token 2.
  |
  v
  4. PIN correto + todas as regras aprovadas
  |
  +--> Gera Token 2 completo e assinado
  +--> Incrementa seq_counter do pagador
  +--> Debita o valor IMEDIATAMENTE
  +--> Atualiza hash/registro local
  +--> Guarda Token 2 no histórico e
  |    em pending_sync_tokens
  |
  v
  PAGAMENTO PENDENTE DE ENTREGA DO COMPROVANTE
  (o valor já saiu do saldo disponível do pagador)
  |
  +--> Exibe/guarda QR do Token 2 no histórico
  +--> Pode transferir agora ou posteriormente
  |    por QR ou NFC; o pacote completo é necessário
  |
  |       Token 2 completo (QR/NFC)
  +-------------------------------------------->
                                                |
                                                v
                                  5. Cobrador verifica localmente:
                                     - assinatura e certificado
                                     - receiver_id/destinatário
                                     - valor e referência da cobrança
                                     - nonce, tx_id e validade
                                     - replay/duplicidade
                                                |
                                  +-------------+-------------+
                                  |                           |
                             Inválido/repetido             Válido
                                  |                           |
                                  v                           v
                            Rejeita; não credita     6. Credita imediatamente
                            e mantém saldo igual       o saldo local do cobrador
                                                        |
                                                        +--> Marca charge_id
                                                        |    e tx_id como consumidos
                                                        +--> Registra CREDIT
                                                        +--> Guarda Token 2 em
                                                             pending_sync_tokens
                                                        |
                                                        v
                                      7. As duas carteiras mantêm
                                         seus registros locais:
                                         pagador = DEBIT
                                         cobrador = CREDIT
                                         mesmo tx_id
                                                        |
                                                        v
                                      8. Internet volta: sincronização
                                         posterior para propagação,
                                         conciliação e auditoria.
                                         A sincronização NÃO autoriza
                                         nem conclui o pagamento.
```

### Regras de segurança desta árvore

- **Débito não depende do cobrador:** após PIN correto e validações aprovadas, o pagador perde imediatamente o valor do saldo disponível, mesmo que o QR ainda não tenha sido apresentado ou lido pelo cobrador.
- **Comprovante persistente no histórico:** o Token 2 completo deve permanecer acessível no histórico do pagador para que ele possa apresentar o QR novamente se a primeira tentativa de leitura falhar. Não se deve gerar outro pagamento para a mesma cobrança.
- **Uma única aceitação por carteira recebedora:** a carteira do cobrador registra `charge_id` e `tx_id` como consumidos. Uma segunda tentativa de aceitar a mesma cobrança ou comprovante deve ser rejeitada, sem novo crédito.
- **Contador sequencial:** o pagador incrementa `seq_counter` em cada débito confirmado. O valor sequencial e o hash anterior são assinados no Token 2 e ajudam a identificar repetição, quebra de sequência e divergências na conciliação.
- **Código curto não substitui o comprovante:** os oito caracteres são apenas um identificador. O cobrador precisa receber o Token 2 completo por QR/NFC ou localizar localmente o pacote completo correspondente. Não é seguro creditar usando apenas um código curto isolado.
- **Falha de entrega não desfaz o débito:** se o cobrador ainda não recebeu o Token 2, o pagamento permanece aguardando a entrega do comprovante. O pagador deve reapresentar o QR salvo no histórico. Não se deve creditar o cobrador sem o Token 2 válido nem devolver automaticamente o valor ao pagador.
- **Limite importante do contador:** a detecção local de uma sequência já vista impede repetição naquela carteira recebedora. Como duas lojas desconectadas não compartilham estado em tempo real, o contador sozinho não prova que outro recebedor não aceitou uma cópia conflitante. Proteções anti-rollback com hardware seguro, limites de exposição offline e conciliação posterior reduzem esse risco; não se deve prometer prevenção global absoluta sem uma raiz de confiança compartilhada.

### Correspondência com o código

- Pagador: `OfflineWallet.pay_charge()` em `src/nxbr/core/wallet.py` e `payCharge()` em `src/nxbr/web/crypto-bridge.js`.
- Comprovante/QR: `encode_payment_qr()` / `encode_payment_qr` e o pacote NX2 completo.
- Cobrador: `OfflineWallet.accept_payment()` em `src/nxbr/core/wallet.py` e `acceptPayment()` em `src/nxbr/web/crypto-bridge.js`.
- Histórico e sincronização: `ledger` e `pending_sync_tokens` no núcleo Python; `ledger` e `pendingSyncTokens` na carteira web.

## Formas de comunicação entre aparelhos

- **NFC:** aplicativo Android nativo, usando Host Card Emulation (HCE) e ISO-DEP. A cobrança e o comprovante são publicados automaticamente para aproximação quando o recurso está disponível. O pagador/cobrador também pode digitar a chave e confirmar por NFC.
- **QR Code:** alternativa offline para aparelhos sem NFC/HCE compatível. O QR contém o pacote assinado completo.
- **Bluetooth:** não utilizado.

O NFC telefone-a-telefone depende do suporte de hardware e firmware do fabricante. O wrapper requer Android 8.0+ e HCE/ISO-DEP no aparelho que apresenta o pacote; os dois aparelhos precisam suportar NFC adequado. O NFC exige uma aproximação para receber a cobrança e outra para transmitir o comprovante.

## Site público e carteira PWA\n\nA página institucional fica na raiz (`/`) e apresenta a proposta NXBR. A carteira web/PWA é acessada em `/carteira`. O manifesto instala diretamente a carteira. O site informa que o projeto está em desenvolvimento, que a referência 1 NXBR = R$ 1,00 não é promessa de resgate e que a integração Pix real ainda não está disponível.\n\n## Testar no Render

O serviço hospedado não oferece modo de demonstração, créditos fictícios ou confirmação Pix simulada. A integração com um provedor Pix real ainda não foi concluída; por isso, entrada e saída por Pix permanecem indisponíveis.

1. Aguarde o deploy do branch `main` no Render.
2. Abra o endereço do serviço e atualize o aplicativo. Se a tela antiga persistir, feche e reabra o navegador/PWA para renovar o Service Worker.
3. Em cada aparelho, crie uma carteira separada com nome, documento e PIN. O primeiro cadastro exige internet.
4. Na carteira, use **Adicionar saldo** para criar uma cobrança Pix sandbox e confirmar o crédito de teste.
5. No aparelho do cobrador, gere uma cobrança e mostre o QR ou compartilhe a chave de oito caracteres.
6. No aparelho do pagador, escaneie o QR ou digite a chave e confirme por NFC quando disponível.
7. Autorize com o PIN; no aparelho do cobrador, valide o QR do comprovante ou digite a chave e confirme por NFC.
8. Ative o modo offline e repita as transferências presenciais. Reconecte depois para sincronizar.

Cada aparelho deve ter sua própria carteira. A carteira local existente pode ser desbloqueada sem internet no mesmo aparelho, depois do cadastro inicial.

### Configuração obrigatória do Render

- Configure `NXBR_CA_ENCRYPTION_KEY` no painel do Render como secret de 64 caracteres hexadecimais (32 bytes). Gere com `python -c "import secrets; print(secrets.token_hex(32))"`. Não coloque a chave no Git.
- O plano gratuito do Render usa armazenamento efêmero: banco SQLite e dados do servidor podem ser perdidos em reinícios/deploys. Este serviço é apenas para teste; use PostgreSQL e armazenamento persistente antes de qualquer operação financeira.
- `NXBR_ENABLE_SANDBOX_PIX=true` habilita confirmações manuais fictícias. Nunca habilite em ambiente de produção.

## Executar localmente

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run_server.py
```

Abra `http://127.0.0.1:8000`. Para desenvolvimento e testes automatizados, utilize exclusivamente dados descartáveis e os testes isolados do projeto. Não habilite emissão de créditos fictícios em ambientes públicos.

## Aplicativo Android NFC

O projeto Android está em `android/`. O CI compila o APK de depuração e publica o artefato `nxbr-android-debug` na execução do GitHub Actions.

Para gerar um APK local, com Android SDK e Gradle instalados:

```bash
gradle -p android -PnxbrWebUrl=https://SEU-DOMINIO-HTTPS/ :app:assembleDebug
```

O APK precisa ser instalado e testado fisicamente em dois aparelhos NFC compatíveis. O build de CI não substitui o teste real de aproximação.

## Segurança e limites atuais

- Criptografia de carteira AES-256-GCM, PIN local e tokens assinados Ed25519.
- Transferências offline apenas movimentam saldo já carregado por voucher assinado; não criam lastro.
- Recirculação entre carteiras e conciliação posterior estão cobertas pelos testes de protocolo.
- A prevenção de gasto duplo entre dispositivos totalmente desconectados tem limites; há exposição offline, anti-replay e conciliação, mas ainda não há âncora anti-rollback baseada em hardware.
- Pix real/PSP, PostgreSQL persistente, KMS/HSM gerenciado, auditoria independente, testes físicos NFC e homologação regulatória ainda não estão concluídos.
- A tarifa própria NxBr para transferências internas e saques está zerada no código; eventuais custos do PSP externo dependem do contrato.

**Não utilizar para movimentar dinheiro real.** O ambiente hospedado permanece sem emissão Pix sandbox e sem integração Pix real.
