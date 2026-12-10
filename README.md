# NXBR — moeda digital com pagamentos presenciais offline

A NXBR é uma carteira digital pré-paga concebida para permitir transferências presenciais entre carteiras mesmo quando os aparelhos estão sem internet. O repositório reúne o aplicativo web/PWA, API de cadastro e conciliação, motor criptográfico e integração Android para NFC quando suportada.

> **AMBIENTE DE TESTES — NÃO É DINHEIRO REAL.** O projeto ainda usa Pix sandbox e não está homologado para movimentar recursos reais. Não deposite dinheiro real nem utilize este ambiente como serviço financeiro.

## Visão ilustrada do serviço

As imagens abaixo mostram o percurso completo: cobrança assinada, confirmação pelo pagador, emissão de comprovante QR exclusivo e validação pelo cobrador.

![Fluxo de pagamento offline NXBR](docs/images/nxbr-fluxo-qr-offline.svg)

![Validação do comprovante e bloqueio de repetição](docs/images/nxbr-validacao-comprovante.svg)

## Fluxo QR-first: da cobrança ao crédito

1. **Cobrador cria a cobrança.** Informa o valor e o aplicativo gera um Token 1 assinado. O QR contém o identificador aleatório da carteira recebedora, o identificador único da cobrança, nonce, valor e prazo de validade.
2. **Pagador lê o QR da cobrança.** O aplicativo valida assinatura, certificado, validade e identidade do cobrador. A tela mostra o nome verificado e o valor; não existe campo para escolher ou alterar o destinatário.
3. **Pagador confirma com PIN.** Após validar saldo e limites, o aplicativo assina um Token 2 com identificador de transação aleatório, referência da cobrança, nonce, pagador, destinatário, valor, contador sequencial e hash anterior.
4. **Débito local imediato.** O saldo do pagador é debitado uma única vez. O Token 2 completo é guardado no histórico para reapresentação. Reabrir o comprovante mostra o mesmo QR e não cria novo débito nem novo identificador.
5. **Cobrador lê o QR do pagador.** A carteira recebedora verifica assinatura, certificado, destinatário, cobrança aberta, nonce, valor, tx_id e charge_id.
6. **Crédito único.** Se o Token 2 for válido e ainda não tiver sido consumido, a carteira credita o saldo e grava os identificadores consumidos junto ao lançamento. Se o mesmo QR for lido novamente, o replay é rejeitado sem novo crédito.
7. **Sincronização posterior.** Quando a conexão voltar, as carteiras enviam os registros pendentes para conciliação e auditoria. A sincronização não autoriza nem condiciona a liquidação presencial.

### Interface: somente QR para iniciar e comprovar

As telas do aplicativo não exibem chave de metadado legado, não oferecem campo para digitar código e não permitem usar um metadado legado como comprovante. O QR é o meio visual de transferência do pacote assinado. NFC pode ser usado como transporte alternativo em aparelhos compatíveis; não existe fallback de pagamento por código digitado.

**Importante sobre o formato atual do protocolo:** a estrutura interna ainda mantém um campo legado `short_code` em alguns tokens e registros para compatibilidade com versões anteriores e auditoria. Esse campo não é apresentado na interface, não é uma credencial e não autoriza pagamento ou crédito. A segurança depende da assinatura digital, do destinatário fixado, da cobrança original, do nonce e dos controles anti-replay. A remoção desse campo do formato criptográfico exige migração coordenada de modelos, assinaturas, banco de dados, sincronização e versões já emitidas; não deve ser feita apenas ocultando-o na tela.

## Identidade aleatória do cobrador e QR exclusivo

O identificador `receiver_id` é o identificador aleatório da carteira recebedora emitido no cadastro e associado ao certificado. Ele é copiado da cobrança assinada para o comprovante e fica coberto pela assinatura do pagador. O pagador não escolhe o destino após ler a cobrança. Alterar o identificador invalida a assinatura ou faz a carteira recebedora rejeitar o comprovante.

Cada operação recebe um `tx_id` aleatório e um nonce associado à cobrança. O QR do Token 2 representa aquela operação específica. A carteira do cobrador aceita apenas quando o destinatário é a própria carteira, a cobrança original está aberta e os identificadores ainda não foram consumidos. Depois do crédito, o mesmo QR é rejeitado.

O identificador técnico pode ser inspecionado por alguém que leia o conteúdo do QR; ocultá-lo na tela não é uma fronteira de segurança. A proteção real é criptográfica: assinatura, correspondência com a cobrança original e validação no recebedor.

## Limites de segurança que precisam permanecer explícitos

A prevenção local de replay garante que a mesma carteira não credite duas vezes o mesmo comprovante. Isso não equivale a consenso global entre aparelhos completamente desconectados. Um estado de pagador clonado ou restaurado em outro aparelho pode exigir proteção adicional por chaves não exportáveis, hardware seguro com contador monotônico, limites de exposição offline e reconciliação posterior. Não se deve prometer prevenção absoluta de todo gasto duplo em dispositivos isolados.

O protocolo atualmente usa Ed25519 e SHA-256. Isso **não é criptografia pós-quântica**. ML-DSA (FIPS 204) e ML-KEM (FIPS 203) podem integrar uma migração futura, preferencialmente híbrida e auditada, mas não devem ser anunciados como já ativos neste código.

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
- **Código curto não substitui o comprovante:** os metadado legado são apenas um identificador. O cobrador precisa receber o Token 2 completo por QR/NFC ou localizar localmente o pacote completo correspondente. Não é seguro creditar usando apenas um metadado legado isolado.
- **Falha de entrega não desfaz o débito:** se o cobrador ainda não recebeu o Token 2, o pagamento permanece aguardando a entrega do comprovante. O pagador deve reapresentar o QR salvo no histórico. Não se deve creditar o cobrador sem o Token 2 válido nem devolver automaticamente o valor ao pagador.
- **Limite importante do contador:** a detecção local de uma sequência já vista impede repetição naquela carteira recebedora. Como duas lojas desconectadas não compartilham estado em tempo real, o contador sozinho não prova que outro recebedor não aceitou uma cópia conflitante. Proteções anti-rollback com hardware seguro, limites de exposição offline e conciliação posterior reduzem esse risco; não se deve prometer prevenção global absoluta sem uma raiz de confiança compartilhada.

### Correspondência com o código

- Pagador: `OfflineWallet.pay_charge()` em `src/nxbr/core/wallet.py` e `payCharge()` em `src/nxbr/web/crypto-bridge.js`.
- Comprovante/QR: `encode_payment_qr()` / `encode_payment_qr` e o pacote NX2 completo.
- Cobrador: `OfflineWallet.accept_payment()` em `src/nxbr/core/wallet.py` e `acceptPayment()` em `src/nxbr/web/crypto-bridge.js`.
- Histórico e sincronização: `ledger` e `pending_sync_tokens` no núcleo Python; `ledger` e `pendingSyncTokens` na carteira web.

## Formas de comunicação entre aparelhos

- **NFC:** transporte alternativo em aparelhos Android compatíveis, usando Host Card Emulation (HCE) e ISO-DEP. Não existe digitação de chave. O fluxo principal da interface é por QR Code.
- **QR Code:** alternativa offline para aparelhos sem NFC/HCE compatível. O QR contém o pacote assinado completo.
- **Bluetooth:** não utilizado.

O NFC telefone-a-telefone depende do suporte de hardware e firmware do fabricante. O wrapper requer Android 8.0+ e HCE/ISO-DEP no aparelho que apresenta o pacote; os dois aparelhos precisam suportar NFC adequado. O NFC exige uma aproximação para receber a cobrança e outra para transmitir o comprovante.

## Site público e carteira PWA\n\nA página institucional fica na raiz (`/`) e apresenta a proposta NXBR. A carteira web/PWA é acessada em `/carteira`. O manifesto instala diretamente a carteira. O site informa que o projeto está em desenvolvimento, que a referência 1 NXBR = R$ 1,00 não é promessa de resgate e que a integração Pix real ainda não está disponível.\n\n## Testar no Render

O serviço hospedado não oferece modo de demonstração, créditos fictícios ou confirmação Pix simulada. A integração com um provedor Pix real ainda não foi concluída; por isso, entrada e saída por Pix permanecem indisponíveis.

1. Aguarde o deploy do branch `main` no Render.
2. Abra o endereço do serviço e atualize o aplicativo. Se a tela antiga persistir, feche e reabra o navegador/PWA para renovar o Service Worker.
3. Em cada aparelho, crie uma carteira separada com nome, documento e PIN. O primeiro cadastro exige internet.
4. Na carteira, use **Adicionar saldo** para criar uma cobrança Pix sandbox e confirmar o crédito de teste.
5. No aparelho do cobrador, gere a cobrança e mostre o QR Code.
6. No aparelho do pagador, escaneie o QR, confira o nome e o valor e autorize com o PIN.
7. No aparelho do cobrador, escaneie o QR do comprovante para validar e receber uma única vez.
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


## Especificação detalhada: identidade do cobrador, QR único e anti-replay

### Etapa 1 — A cobrança fixa quem receberá

A carteira do cobrador cria uma cobrança com um identificador aleatório de operação (`charge_id`), um nonce criptograficamente aleatório, o valor em centavos, um prazo de validade e o identificador da carteira recebedora (`receiver_id`). Esse identificador de carteira é gerado no cadastro e está associado ao certificado digital do estabelecimento. O cobrador assina o conteúdo com sua chave privada, que é protegida pelo cofre local e liberada mediante PIN.

O QR de cobrança transporta o Token 1 completo. O aplicativo pagador lê o QR e verifica a cadeia de certificados, a assinatura, a validade, o valor e a coerência entre o `receiver_id` e o certificado do cobrador. A tela apresenta o nome que consta no certificado e o valor assinado. O usuário não recebe um campo para digitar outro destinatário, trocar o ID ou substituir o valor por um valor fornecido pela interface. Se a assinatura não conferir, a cobrança estiver expirada ou o certificado não for válido, o fluxo deve parar antes de solicitar o PIN.

Copiar o QR da cobrança para outro aparelho não muda o destino. O QR continua sendo uma representação da mesma cobrança assinada, com o mesmo `charge_id`, nonce, valor e recebedor. Uma cobrança não se transforma em uma cobrança de outro estabelecimento apenas porque foi copiada ou exibida em outro telefone. A carteira que recebe o pagamento exige que a cobrança esteja aberta em seu próprio estado local.

### Etapa 2 — O PIN cria um comprovante de uma única operação

Depois que o pagador confere o nome e o valor, ele autoriza a operação com seu PIN. A carteira valida saldo disponível, limite por transação, limite acumulado offline, prazo máximo sem sincronização e demais políticas presentes no certificado. O PIN autoriza a assinatura; ele não concede permissão para alterar os dados da cobrança. Os campos `charge_id`, `nonce`, `receiver_id` e `amount_cents` são derivados do Token 1 que acabou de ser validado.

O Token 2 recebe um `tx_id` aleatório, identifica o pagador e o recebedor, registra o valor, o contador sequencial, o hash anterior, o instante da operação e a versão local da lista de revogação. A assinatura do pagador cobre o conteúdo relevante. Assim, o comprovante fica vinculado ao pagador, à carteira recebedora e à cobrança que originou o pagamento. Se alguém tentar substituir o destinatário, o valor, o nonce ou a referência da cobrança, a verificação da assinatura e a conferência com o Token 1 falharão.

Após a assinatura válida, a carteira debita o saldo local imediatamente, incrementa o contador, avança a cadeia de hashes e guarda o Token 2 completo no histórico e na fila de sincronização. Esse é o momento do débito. A leitura posterior pelo cobrador não cria um segundo débito: ela apenas entrega a prova criptográfica de uma operação já autorizada. Se a câmera falhar ou o cobrador não conseguir ler o QR na primeira tentativa, o pagador deve abrir o comprovante salvo e apresentar novamente exatamente o mesmo QR. O aplicativo não deve gerar outro `tx_id`, assinar outro Token 2 ou debitar novamente por causa de uma falha de leitura.

### Etapa 3 — O cobrador confere destino e consumo antes do crédito

O cobrador lê o QR do Token 2 e executa as verificações localmente, sem depender de uma consulta ao servidor. Primeiro, verifica o certificado do pagador, a assinatura e a identidade do remetente. Depois, compara o `receiver_id` do comprovante com o identificador da própria carteira e com o `receiver_id` da cobrança original que permanece aberta localmente. Também compara `charge_id`, nonce e valor. Uma prova destinada ao Cobrador A não deve creditar a carteira do Cobrador B, mesmo que B receba uma cópia do QR.

Antes de alterar o saldo, a carteira verifica se o `charge_id` ou o `tx_id` já foi consumido e se o contador do remetente já foi observado. Se qualquer identificador já estiver marcado, o aplicativo rejeita o QR como repetição. Se todas as verificações forem aprovadas, a carteira credita o valor, atualiza sua cadeia local, fecha a cobrança, registra `charge_id` e `tx_id` como consumidos, grava o lançamento CREDIT e guarda o comprovante na fila de sincronização.

O registro de crédito e a marcação de consumo precisam ser persistidos como uma única alteração lógica. Uma falha de armazenamento não pode deixar o saldo aumentado sem que a transação esteja marcada como consumida, nem marcar como consumida uma operação que não foi creditada. A proteção deve sobreviver ao fechamento e à reabertura do aplicativo, à troca de tela e à sincronização posterior. O mesmo QR pode ser apresentado várias vezes para resolver falhas de leitura, mas só a primeira aceitação válida pode alterar o saldo do cobrador.

### Etapa 4 — Histórico, reapresentação e sincronização

O histórico do pagador conserva o pacote original assinado, e não apenas uma imagem ou um resumo visual. Ao abrir “Mostrar comprovante”, o aplicativo renderiza novamente o mesmo conteúdo NX2, com o mesmo `tx_id`, nonce, destinatário, valor e assinatura. Não deve existir botão para “gerar outro comprovante” da mesma compra. A interface pode indicar que o débito foi concluído e que o QR está disponível para reapresentação; não deve afirmar que o cobrador recebeu antes que a carteira recebedora confirme a validação.

A carteira do cobrador mantém seu próprio registro local de crédito e consumo. Os dois lados podem sincronizar quando a internet retornar. A sincronização transmite registros para conciliação, auditoria e tratamento de conflitos; não deve executar novamente o débito ou o crédito. O servidor usa o identificador da transação para reconhecer registros repetidos e relacionar as provas apresentadas por pagador e recebedor. Se houver conflito de sequência, assinatura ou estado, ele deve ser tratado como ocorrência de segurança, e não corrigido silenciosamente pela interface.

### Invariantes que os testes devem preservar

1. O nome e o valor apresentados ao pagador vêm da cobrança assinada e validada.
2. O pagador não pode editar ou escolher o `receiver_id` após ler a cobrança.
3. O Token 2 conserva o destinatário, valor, `charge_id` e nonce do Token 1.
4. Cada pagamento confirmado gera um `tx_id` aleatório e um comprovante assinado.
5. O pagador sofre um único débito; reapresentar o QR não cria novo débito.
6. Apenas a carteira cujo ID corresponde ao destinatário pode aceitar o comprovante.
7. O mesmo `tx_id` ou `charge_id` não pode gerar um segundo crédito na mesma carteira recebedora.
8. A marcação de consumo e o lançamento CREDIT devem ser persistidos juntos.
9. A sincronização posterior não autoriza nem duplica a liquidação offline.
10. A interface não oferece entrada manual de código curto como forma de pagar ou receber.

### Limites e requisitos para produção

A comparação do destinatário e a lista local de comprovantes consumidos impedem redirecionamento do mesmo comprovante e repetição na mesma carteira. Isso não cria consenso global entre aparelhos isolados. Duas lojas sem comunicação não conhecem instantaneamente o estado uma da outra. Um atacante que clone ou restaure o estado do pagador em outro aparelho pode tentar apresentar operações conflitantes. Reduzir esse risco exige chaves não exportáveis, armazenamento seguro, contador monotônico confiável quando disponível, limites de exposição offline, detecção de forks e reconciliação posterior. Não é correto prometer prevenção absoluta de todo gasto duplo em qualquer aparelho desconectado.

O campo legado `short_code` ainda existe em parte dos modelos e dos registros para compatibilidade com o protocolo atual. A interface não o apresenta, não oferece entrada manual e não o aceita como prova de pagamento. Sua remoção definitiva do pacote assinado exige migração versionada de modelos, funções de assinatura/verificação, banco de dados, API, sincronização e testes de compatibilidade. O projeto não deve simplesmente apagar esse campo de um lado e manter os demais componentes em versões incompatíveis.

O núcleo atual usa Ed25519 e SHA-256, que não são algoritmos pós-quânticos. ML-DSA e ML-KEM são alternativas padronizadas para uma evolução futura, mas precisam ser integradas, testadas e auditadas antes de qualquer alegação de segurança pós-quântica. A documentação e a interface não devem anunciar uma proteção que o código ainda não implementa.

Esta implementação não equivale a auditoria independente, certificação bancária, consenso distribuído ou homologação regulatória. Antes de qualquer uso com valor real, são necessários testes automatizados completos, testes em aparelhos físicos, revisão criptográfica independente, persistência confiável, proteção de chaves em hardware e controles operacionais. O ambiente atual permanece de testes e não deve ser usado para movimentar dinheiro real.
