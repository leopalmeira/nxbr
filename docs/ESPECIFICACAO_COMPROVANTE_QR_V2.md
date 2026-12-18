# Especificação do comprovante de pagamento NXBR — versão 2

**Status:** especificação complementar. Os campos marcados como **ATIVO** já existem no protocolo atual; os marcados como **PENDENTE** não devem ser tratados como implementados nem usados para liberar crédito.

## 1. Princípio do fluxo

O fluxo permanece exatamente como definido pelo produto:

1. O cobrador informa o valor e gera o QR de cobrança (Token 1).
2. O pagador escaneia e confere o nome do cobrador e o valor.
3. O pagador informa o PIN de transação.
4. A carteira valida a cobrança, o saldo e os limites; debita localmente uma única vez e emite o comprovante QR (Token 2).
5. O pagador mantém o mesmo comprovante no histórico. Reapresentá-lo não cria outro débito.
6. O cobrador escaneia o Token 2. Sua carteira valida assinatura, cobrança, destinatário e identificadores ainda não consumidos; então credita localmente uma única vez.
7. Cada carteira mantém o registro pendente e sincroniza quando tiver conexão.

A leitura do comprovante pelo cobrador não é um segundo débito: é a aceitação do crédito correspondente à operação que já foi debitada na carteira pagadora.

## 2. Informações exibidas na tela

### Antes de pagar — QR de cobrança (Token 1)

A tela do pagador deve mostrar, usando exclusivamente os dados validados e assinados da cobrança:

- Nome público do cobrador (`receiver_name`).
- Valor solicitado, em NXBR e centavos inteiros (`amount_cents`).
- Data e hora de emissão (`issued_at`).
- Identificador curto/legível da cobrança, se a interface optar por exibi-lo.
- Estado de validade da cobrança.

O QR de cobrança também contém o identificador da carteira recebedora, `charge_id`, nonce, prazo de validade, hash de estado, certificado do recebedor e assinatura. O usuário não pode editar o valor nem escolher outro destinatário depois de escanear.

### Depois de pagar — comprovante (Token 2)

O histórico do pagador e a tela do cobrador devem apresentar:

- Nome do pagador, obtido de `sender_cert.holder_name`.
- Nome do cobrador, obtido da cobrança original validada/armazenada pelo cobrador.
- Valor transferido (`amount_cents`), em NXBR.
- Data e hora da autorização (`tx_timestamp`).
- Identificador da transação (`tx_id`).
- Identificador da cobrança original (`charge_id`).
- Estado local: **Débito realizado / aguardando recebimento**, **Recebido localmente** ou **Pendente de sincronização / Sincronizado**.
- Indicação de comprovante de uso único.

Não mostrar saldo anterior ou posterior do pagador, PIN, chave privada, CPF, telefone, e-mail, endereço ou dados de recuperação no comprovante público.

## 3. Campos do Token 2

O modelo atual `PaymentToken` já transporta os campos abaixo. São cobertos pela assinatura digital (diretamente ou por referência ao certificado):

| Campo | Finalidade | Estado |
|---|---|---|
| `nxbr_ver` | Versão do protocolo | ATIVO |
| `tx_id` | Identificador aleatório único da transação | ATIVO |
| `charge_id` | Vínculo com a cobrança original | ATIVO |
| `nonce` | Vínculo criptográfico com a cobrança | ATIVO |
| `sender_id` | Carteira pagadora | ATIVO |
| `receiver_id` | Carteira destinatária imutável | ATIVO |
| `amount_cents` | Valor exato em centavos inteiros | ATIVO |
| `seq_counter` | Sequência local do pagador | ATIVO |
| `prev_tx_hash` | Elo anterior da cadeia local | ATIVO |
| `tx_timestamp` | Horário declarado pelo dispositivo pagador | ATIVO |
| `crl_version` | Versão da lista de revogação usada | ATIVO |
| `sender_cert` | Certificado com nome, papel, dispositivo e chave pública do pagador | ATIVO |
| `signature` | Assinatura Ed25519 do pacote | ATIVO |

O certificado do pagador contém o nome público e o identificador do dispositivo. O certificado não deve ser confundido com prova de que o relógio do telefone está correto. O servidor deve registrar também seu próprio horário de recebimento e tratar divergências de relógio como sinal de auditoria, sem substituir silenciosamente o horário original.

## 4. Dados privados de conciliação: saldo do pagador

A proposta de transportar saldo anterior e saldo posterior ocultos do cobrador é válida como requisito de auditoria, mas **não está implementada no Token 2 atual**. O QR atual não deve ser descrito como contendo saldo criptografado.

Antes de ativar esse recurso, implementar criptografia de chave pública autenticada para o servidor:

- O servidor mantém uma chave privada de conciliação fora do repositório, protegida por KMS/HSM ou segredo operacional.
- A chave pública correspondente é distribuída aos aplicativos por canal autenticado e vinculada a uma versão/identificador de chave assinado pela autoridade NXBR.
- O pagador cria um envelope criptografado para o servidor contendo, no mínimo, `wallet_id`, `device_id`, `tx_id`, `seq_counter`, `previous_state_hash`, `balance_before_cents`, `balance_after_cents`, `created_at` e versão do esquema.
- O envelope usa criptografia híbrida autenticada (por exemplo, HPKE conforme RFC 9180, com suites e bibliotecas revisadas), nonce/encapsulated key novos por envelope e AAD vinculando `tx_id`, `sender_id`, `receiver_id`, `amount_cents` e versão do protocolo.
- A assinatura do pagador deve cobrir o hash do envelope e todos os campos públicos do Token 2. O servidor rejeita envelope cuja associação com o pagamento não confira.
- O QR pode transportar o envelope opaco; o cobrador não recebe a chave privada do servidor e não consegue descriptografar o saldo.
- O servidor só processa o envelope na sincronização e verifica a cadeia desde um estado confiável. Um saldo declarado, mesmo criptografado e assinado, não é por si só prova de que não houve clonagem ou gasto duplo em aparelhos isolados.

**Não colocar saldo em texto puro no QR. Não usar uma chave AES fixa embutida no aplicativo. Não reutilizar a chave privada de assinatura Ed25519 como chave de criptografia.** Criptografia sem gestão e distribuição seguras de chaves não oferece confidencialidade real.

Até a conclusão dessa implementação, a sincronização deve continuar usando as provas atualmente suportadas pelo protocolo e não deve confiar em saldo informado pelo cliente.

## 5. Dados que não devem entrar no QR

Nunca incluir:

- PIN ou senha de acesso;
- chave privada Ed25519 ou qualquer segredo de assinatura;
- código de recuperação;
- CPF ou documento completo;
- telefone, e-mail ou endereço residencial;
- lista de contatos ou informações sem relação com a transferência.

O identificador do dispositivo já faz parte do certificado. Dados de cadastro adicionais devem ser minimizados e mantidos no servidor, com controles de acesso e finalidade.

## 6. Validação obrigatória no cobrador

Antes do crédito, a carteira recebedora precisa:

1. Decodificar o Token 2 e validar o esquema.
2. Verificar certificado do pagador, assinatura e CRL local.
3. Conferir se `receiver_id` é exatamente a própria carteira.
4. Conferir `charge_id`, nonce, valor e destinatário com a cobrança original emitida por ela.
5. Rejeitar `tx_id` ou `charge_id` já consumido.
6. Detectar repetição/fork de `seq_counter` para o mesmo pagador.
7. Persistir o crédito e o consumo dos identificadores como uma única operação lógica.
8. Guardar o Token 2 e enfileirar a prova para sincronização.

Uma cópia do mesmo QR não pode produzir um segundo crédito. Uma falha de câmera permite reapresentar o mesmo QR salvo no histórico, sem gerar outro débito.

## 7. Sincronização e auditoria

O pagador e o recebedor podem sincronizar a mesma transação. O servidor deve tratar `tx_id` como chave idempotente, relacionar as provas de débito e crédito e nunca executar um segundo lançamento por causa de reenvio. Deve guardar o horário de recebimento do servidor, a versão do protocolo, o dispositivo/certificado, o estado de conciliação e os resultados de validação.

Estados recomendados:

- `AUTHORIZED_LOCAL`: débito local registrado pelo pagador.
- `RECEIVED_LOCAL`: crédito local registrado pelo cobrador.
- `PENDING_SYNC`: há prova aguardando envio.
- `RECONCILED`: servidor verificou e relacionou as provas.
- `REVIEW_REQUIRED`: cadeia incompleta, conflito, fork ou inconsistência; não resolver automaticamente.

A confirmação do servidor não é requisito para a aceitação presencial offline. A conciliação posterior também não deve creditar novamente.

## 8. Limite de segurança que deve permanecer explícito

O anti-replay local bloqueia o mesmo comprovante na carteira que já o consumiu. Ele não cria consenso global instantâneo entre estabelecimentos totalmente desconectados. Uma carteira clonada/restaurada pode tentar produzir comprovantes conflitantes com o mesmo saldo em dispositivos diferentes. Mitigações incluem chaves não exportáveis, armazenamento seguro, contador monotônico de hardware quando disponível, limites de exposição offline, detecção de forks e reconciliação. Nenhuma dessas proteções deve ser anunciada como garantia absoluta sem implementação e auditoria independentes.

## 9. Matriz de implementação

| Recurso | Estado no código atual |
|---|---|
| QR de cobrança assinado com nome/valor/destinatário | Implementado |
| Conferência do nome e valor antes do PIN | Implementado |
| Débito local após PIN válido | Implementado |
| Token 2 assinado e vinculado à cobrança/destinatário | Implementado |
| Nome do pagador no certificado do Token 2 | Implementado via `sender_cert.holder_name` |
| Data/hora e identificadores no Token 2 | Implementado |
| Histórico, fila de sincronização e arquivo local de comprovantes após sincronização | Implementado após esta atualização |
| Bloqueio local de replay e crédito único | Implementado |
| Saldo anterior/posterior cifrado para o servidor dentro do QR | **Pendente de implementação** |
| Chave pública de conciliação com rotação e gestão segura | **Pendente de implementação** |
| Exibição de pagador, recebedor, valor, data/hora, IDs e reabertura do QR no histórico | Implementado; requer teste de interface |
| Testes em aparelhos físicos, restauração/clonagem e auditoria externa | **Pendente** |

Esta matriz é deliberadamente conservadora: documentar um requisito não significa que o recurso já esteja ativo. A NXBR continua experimental e não deve movimentar dinheiro real antes de revisão criptográfica, testes e avaliação jurídica/regulatória.
