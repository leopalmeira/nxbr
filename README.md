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


## Identidade do cobrador, destinatário fixo e proteção contra reutilização

Esta seção estabelece a regra: o identificador interno da carteira recebedora não é um dado de interface para o pagador. A tela de confirmação apresenta o nome verificado do estabelecimento e o valor, sem exibir o identificador técnico como campo de escolha ou edição. O identificador, entretanto, continua fazendo parte dos dados criptográficos do protocolo para que a carteira recebedora possa verificar o destino. Ocultar um campo na interface não é, por si só, uma barreira criptográfica: uma pessoa tecnicamente experiente pode inspecionar os dados de um QR. A segurança real vem da assinatura digital, do vínculo com a cobrança original e da validação do destinatário na carteira que recebe.

### Etapa 1 — Emissão da cobrança e fixação do destino

A carteira do cobrador cria o Token 1 e define um receiver_id correspondente à sua própria carteira. Esse valor é associado ao identificador da cobrança, ao nonce aleatório, ao valor, ao prazo de validade e ao certificado do estabelecimento. A carteira assina os campos relevantes com a chave privada protegida pelo PIN do cobrador. A partir desse momento, o destino não é uma preferência que o pagador possa editar: é uma condição da cobrança assinada.

O nome do estabelecimento é apresentado ao pagador para que ele reconheça com quem está negociando. O identificador interno não deve ser exibido como campo de formulário, não deve possuir botão de edição e não deve ser aceito como texto livre digitado pelo usuário. A interface deve evitar expor detalhes técnicos desnecessários e manter a confirmação simples: nome reconhecido, valor, saldo atual e saldo após o pagamento. O aplicativo pode conservar o identificador dentro do objeto de protocolo para as verificações internas, mas não deve tratá-lo como informação que o pagador escolhe.

O Token 1 precisa ser verificado antes de a tela de confirmação ser mostrada. A carteira pagadora confere a assinatura do cobrador, a cadeia de certificados, a validade do certificado, a validade temporal da cobrança, o valor e a consistência do código curto. Se qualquer dado coberto pela assinatura for alterado, a assinatura deixa de conferir. Se uma cobrança for copiada para outra tela ou outro aparelho, a cópia continua representando a mesma cobrança e o mesmo destino; ela não cria uma nova identidade de recebedor.

O código de oito caracteres serve para localizar ou conferir a cobrança, não para substituir o Token 1 assinado. Quando o usuário digita o código, a carteira precisa obter o pacote completo por um canal disponível e conferir se o código digitado corresponde ao pacote recebido. Em ambiente totalmente offline, isso exige que o pacote esteja presente no contexto local ou seja transferido pelo QR Code ou NFC. Um código curto isolado não permite reconstruir assinatura, certificado, nonce ou identidade de destino.

A regra de interface é deliberada: o pagador vê o nome validado, mas não recebe um controle para escolher ou trocar o identificador da carteira destinatária. A regra criptográfica é ainda mais importante: mesmo que o pagador inspecione o pacote, ele não consegue mudar o destino sem invalidar a assinatura do cobrador ou criar um Token 2 que não corresponda à cobrança original. O aplicativo não deve confiar em nomes digitados, rótulos visuais, cores, mensagens ou valores apresentados por uma tela anterior; a decisão final deve sempre utilizar o objeto de cobrança assinado e seus campos validados.

### Etapa 2 — Confirmação do pagador, débito único e Token 2 vinculado

Depois de validar o Token 1, a carteira mostra ao pagador o nome do cobrador e o valor. O pagador decide se confirma e informa seu PIN. O PIN autoriza a chave privada do pagador a assinar o Token 2; ele não permite alterar os dados da cobrança. A carteira constrói o comprovante usando a referência da cobrança original: charge_id, nonce, receiver_id e amount_cents vêm da cobrança já verificada. O pagador não fornece um novo destinatário em uma etapa posterior, e a interface não deve permitir editar esse campo.

O Token 2 inclui também tx_id, sender_id, contador sequencial, hash anterior, instante da transação, versão da CRL, certificado do pagador, código curto e assinatura. Esses campos compõem o conteúdo assinado. Assim, o comprovante representa uma operação específica, emitida por um pagador específico, para um recebedor específico, por um valor específico e em resposta a uma cobrança específica. Copiar o QR ou compartilhar os oito caracteres não transforma esse comprovante em uma autorização genérica para qualquer carteira.

Quando a assinatura é concluída com sucesso e as regras locais são aprovadas, o débito ocorre imediatamente na carteira do pagador. O contador avança, a cadeia local é atualizada, a cobrança é marcada como paga e o Token 2 é guardado no histórico e na fila de sincronização. O valor deixa de fazer parte do saldo disponível para novas compras. A entrega posterior do comprovante ao cobrador não é uma segunda autorização para debitar: é apenas a apresentação da prova que já foi emitida.

A tela de recibo deve apresentar o QR Code e o código curto de confirmação, além de identificar o estabelecimento pelo nome que foi confirmado antes do PIN. O histórico deve conservar o pacote original, e não apenas uma string de oito caracteres ou uma reconstrução baseada em dados da interface. Se a câmera do cobrador falhar, o pagador pode abrir novamente o mesmo recibo e reapresentar o QR. O aplicativo não deve criar outro tx_id, assinar outro Token 2 ou debitar novamente o mesmo valor por causa de uma falha de leitura. Reapresentar o comprovante original é diferente de repetir o pagamento.

O código curto pode ser usado como localizador ou conferência adicional, mas não como segredo de autenticação. Não se deve assumir que ele é impossível de adivinhar ou que sua ocultação seja a barreira principal. A autenticação decorre da assinatura Ed25519, da referência à cobrança, do nonce, da identidade do destinatário e das regras anti-replay. O código curto precisa corresponder ao conteúdo do Token 2; se qualquer campo for modificado, o código derivado ou a assinatura não corresponderá. O pagador não pode escolher outro cobrador apenas alterando um número ou copiando um código para outra tela.

### Etapa 3 — Recebimento pelo cobrador e validação local do destinatário

O cobrador recebe o Token 2 completo por QR Code ou NFC. Ao digitar os oito caracteres, o aplicativo deve localizar um pacote completo que já esteja disponível no contexto local ou recebê-lo pelo canal de proximidade; não deve creditar com base apenas em oito caracteres sem prova criptográfica. Antes de alterar o saldo, a carteira compara o destinatário do comprovante com o identificador da própria carteira e com a cobrança aberta que ela emitiu. A cobrança deve existir localmente, permanecer válida e ainda não ter sido consumida.

Essa verificação impede que um comprovante destinado ao Cobrador A seja aceito pelo Cobrador B. A carteira B não deve aceitar a transação simplesmente porque recebeu o QR, conhece o código curto, reconhece o nome do pagador ou vê o mesmo valor. Ela precisa ter emitido a cobrança correspondente e o receiver_id assinado no Token 2 precisa ser exatamente o identificador da carteira B. Se o token estiver vinculado à carteira A, a carteira B rejeita antes de creditar. A implementação também compara o destinatário com a cobrança aberta local; uma divergência é motivo suficiente para bloquear o crédito.

A verificação criptográfica confere o certificado do pagador, a assinatura do Token 2, o código curto, o charge_id, o nonce, o destinatário, o valor e a validade temporal. O aplicativo verifica ainda se charge_id e tx_id já foram consumidos e se a sequência do pagador já foi observada naquela carteira. Somente depois de todas as verificações o cobrador aumenta o saldo, atualiza sua cadeia local, marca a cobrança e a transação como consumidas e grava um registro CREDIT. A operação é local e não depende de consulta ao servidor no momento da compra.

A marcação de consumo precisa ser persistida junto com o estado da carteira. A mesma carteira recebedora não pode aceitar duas vezes o mesmo charge_id ou tx_id, mesmo que o pagador reapresente o mesmo QR várias vezes. A primeira aceitação válida credita; a segunda deve retornar uma rejeição de replay sem alterar o saldo, o contador ou a cadeia. A carteira não deve apagar o registro de consumo ao fechar a tela, reiniciar o aplicativo ou sincronizar. A integridade da persistência e as proteções anti-rollback são parte da segurança, e não apenas detalhes de interface.

A regra de destinatário é uma barreira contra reutilização em outro estabelecimento, mas não deve ser descrita como consenso global entre aparelhos desconectados. Duas carteiras independentes não compartilham estado instantâneo quando estão offline. A assinatura e o vínculo de destino impedem a troca do recebedor no mesmo comprovante; a proteção contra clonagem de um estado antigo do pagador exige também chaves não exportáveis, hardware seguro com contador monotônico quando disponível, limites de exposição offline e reconciliação posterior. Não se deve prometer prevenção absoluta de todo gasto duplo entre dispositivos isolados.

### Etapa 4 — Histórico, reapresentação e sincronização posterior

O histórico do pagador é a fonte para reapresentar o comprovante original. Ele deve guardar o Token 2 completo de forma persistente e protegida, com estado que indique se o recibo está aguardando entrega, se foi apresentado ou se há confirmação local de recebimento. A interface pode mostrar o nome do cobrador, o valor, a data, o código curto e a ação “Mostrar comprovante”. Ela não deve exibir o identificador técnico do destinatário como dado editável. Abrir “Mostrar comprovante” deve renderizar novamente o mesmo pacote assinado, sem gerar nova assinatura, novo nonce ou novo débito.

A falha de entrega não devolve automaticamente o dinheiro ao pagador. Após a confirmação com PIN, o saldo já foi debitado. Se o cobrador ainda não recebeu o comprovante, o pagador deve reapresentar o QR salvo. O cobrador só recebe crédito depois de validar o Token 2 original. Isso evita que uma falha de câmera seja confundida com uma autorização para desfazer e refazer a transação. Qualquer mecanismo futuro de cancelamento ou estorno precisa ser um protocolo separado, com prova, autorização e regras explícitas; nunca deve ser implementado como reversão silenciosa do débito.

As duas carteiras mantêm registros locais vinculados pelo mesmo tx_id: DEBIT no pagador e CREDIT no cobrador. Ambos podem permanecer em suas filas de sincronização até que o servidor confirme o recebimento. Quando a internet voltar, a sincronização propaga os registros para auditoria e conciliação. Ela não decide quem é o destinatário, não substitui a verificação offline e não deve criar um segundo crédito. O servidor pode detectar conflitos entre registros ou sequências divergentes, mas a compra presencial não fica aguardando uma resposta online.

A interface deve comunicar claramente a diferença entre “comprovante emitido”, “comprovante apresentado” e “crédito validado pelo cobrador”, sem confundir esses estados. O pagador pode ver que o saldo foi debitado e que o recibo está disponível para reapresentação. O cobrador vê o resultado da validação e o crédito local somente depois da aceitação. Uma mensagem visual não substitui o estado criptográfico; o saldo só muda após as funções de liquidação local concluírem as verificações.

### Invariantes que os testes devem preservar

1. O identificador interno do recebedor não é exibido como campo de escolha ou edição na tela do pagador.
2. O nome e o valor mostrados ao pagador vêm do Token 1 assinado e validado.
3. O Token 2 reutiliza o destinatário, o valor, o charge_id e o nonce da cobrança original.
4. Alterar receiver_id, valor, nonce, cobrança ou qualquer campo assinado invalida a prova ou causa rejeição.
5. Uma carteira diferente não pode aceitar um Token 2 destinado a outra carteira.
6. O pagador sofre um único débito quando confirma com PIN e o comprovante fica disponível no histórico.
7. O mesmo Token 2 pode ser reapresentado, mas só pode gerar um crédito na carteira recebedora original.
8. A sincronização posterior não cria nem autoriza novamente o débito ou o crédito.
9. Código curto isolado não autoriza crédito; é necessário o pacote criptográfico completo.
10. A documentação e a interface não prometem proteção global absoluta contra clonagem ou rollback em dispositivos totalmente desconectados.

### Implementação e limite de confidencialidade

O núcleo Python e a carteira web comparam o destinatário do Token 2 com a carteira recebedora antes de creditar. O campo receiver_id permanece coberto pela assinatura do Token 2 e é comparado com a cobrança aberta. A interface do pagador apresenta o nome verificado, não o identificador técnico como opção de edição. O identificador não é um segredo criptográfico: ele pode estar presente no pacote transmitido para permitir validação offline. Portanto, a proteção não depende de escondê-lo de alguém que inspecione o QR; depende de não permitir que o usuário o altere e de rejeitar qualquer comprovante cuja assinatura, cobrança ou destinatário não corresponda à carteira que está recebendo.

Esta implementação não equivale a auditoria independente, certificação bancária, consenso distribuído ou homologação regulatória. Antes de qualquer uso com valor real, são necessários testes automatizados completos, testes em dois aparelhos físicos, revisão criptográfica independente, proteção de chaves em hardware, persistência confiável e controles operacionais. O ambiente atual permanece de testes e não deve ser usado para movimentar dinheiro real.
