# Dinheiro Visual NXBR — especificação funcional

**Status deste documento: regra de produto aprovada; implementação técnica ainda não concluída.** Esta especificação não significa que reconhecimento por câmera, reserva de saldo ou liquidação financeira já estejam ativos no aplicativo.

## Objetivo

Permitir que um objeto físico cadastrado pelo titular represente um saldo NXBR. O objeto pode ser, por exemplo, um chaveiro, tênis, papel com rabisco ou outro item aceito pelo cadastro. Não deve ser necessário colar ou exibir QR Code, etiqueta ou código impresso no objeto.

O objeto é uma referência visual para localizar um vínculo financeiro mantido pelo servidor. A fotografia não é, por si só, dinheiro nem prova criptográfica de autenticidade.

## Fluxo obrigatório no ponto de venda

1. O vendedor informa o valor exato da compra em NXBR.
2. Seleciona **Dinheiro Visual** como forma de pagamento.
3. O aplicativo abre a câmera para fotografar o objeto que o cliente apresenta.
4. O serviço de reconhecimento compara a captura com os registros visuais cadastrados e identifica o vínculo correspondente.
5. O servidor verifica se o vínculo está ativo, se não foi bloqueado/resgatado e se há saldo suficiente.
6. O servidor executa uma única operação atômica: debita o valor do saldo associado ao objeto e credita exatamente o mesmo valor na carteira NXBR do vendedor.
7. Somente depois do commit bem-sucedido, o aplicativo mostra **PAGAMENTO ACEITO** ao vendedor e confirma a operação ao cliente.
8. O saldo restante continua associado ao mesmo objeto visual e poderá ser usado em outra compra.

Se a identificação for inconclusiva, o saldo for insuficiente, a conexão falhar ou a operação não puder ser confirmada, o pagamento não pode ser apresentado como aceito.

## Exemplo obrigatório

- Saldo vinculado ao objeto antes da compra: **100 NXBR**.
- Valor digitado pelo vendedor: **85 NXBR**.
- Débito do saldo visual: **85 NXBR**.
- Crédito imediato na carteira do vendedor: **85 NXBR**.
- Saldo restante associado ao mesmo objeto: **15 NXBR**.

Na próxima compra, uma nova fotografia do mesmo objeto deve localizar o saldo atualizado de 15 NXBR, nunca o saldo original de 100 NXBR. A imagem física não precisa ser modificada; o que muda é o saldo registrado no servidor.

## Regras financeiras e de consistência

- Valores devem ser armazenados como inteiros em centavos/unidades mínimas, nunca como ponto flutuante.
- Débito do saldo visual e crédito da carteira do vendedor pertencem à mesma transação de banco de dados.
- Usar transação serializável/lock apropriado (por exemplo, SQLite `BEGIN IMMEDIATE` no protótipo ou transação equivalente no banco de produção), validar o saldo dentro da transação e fazer commit somente após os dois lançamentos.
- Qualquer erro deve provocar rollback integral: não pode haver débito sem crédito nem crédito sem débito.
- Cada tentativa deve possuir `transaction_id`/chave de idempotência única. Repetir a mesma requisição não pode debitar ou creditar novamente.
- Registrar ledger imutável com identificador da operação, referência do objeto visual, carteira do vendedor, valor, data/hora, resultado e saldos anterior/posterior. Não armazenar dados desnecessários da compra.
- A confirmação **PAGAMENTO ACEITO** só pode ser exibida após confirmação do commit no servidor. Resposta pendente, timeout ou erro não equivale a aprovação.
- Se duas lojas tentarem usar o mesmo objeto simultaneamente, o servidor deve serializar as operações: a primeira operação válida atualiza o saldo; a seguinte revalida o saldo atualizado e pode ser recusada por insuficiência.
- O saldo restante continua vinculado ao objeto até zerar, ser resgatado ou ser bloqueado conforme regras de segurança.

## Cadastro e reconhecimento do objeto

- O titular cadastra o objeto e captura fotografias de referência de vários ângulos, com boa iluminação e detalhes suficientes.
- O cadastro vincula o conjunto de referências a um identificador interno aleatório e não público, ao titular e ao saldo reservado.
- As imagens de referência devem ficar em armazenamento privado, com controle de acesso e proteção de dados.
- A captura do vendedor é usada para procurar correspondência; não deve revelar ao vendedor dados pessoais do titular.
- O reconhecimento deve combinar características visuais e verificações de autenticidade/liveness. Uma simples comparação de imagem, hash ou embedding não impede fotografia de uma fotografia, impressão ou reprodução do objeto.
- Correspondência ambígua, baixa confiança, indício de reprodução ou objeto danificado deve resultar em recusa ou fluxo de verificação adicional, nunca em débito automático.
- O aplicativo não deve imprimir, exigir ou colar QR Code, etiqueta ou código visível no objeto como requisito deste modo de pagamento.

## Confirmação e comprovantes

Após a liquidação, ambas as carteiras recebem o mesmo identificador de transação e um comprovante com valor, data/hora, identificação pública do recebedor, status **ACEITO** e saldo restante do objeto. O comprovante não deve expor fotografias de referência nem dados privados do titular.

## Dependência de conectividade

Este modo de Dinheiro Visual depende de consulta e liquidação online no momento da compra. O servidor central é a autoridade que impede que o mesmo saldo seja gasto simultaneamente em vendedores diferentes. Se o vendedor estiver sem internet, o aplicativo deve informar que não foi possível confirmar e não pode mostrar pagamento aceito. Não prometer liquidação offline segura para este fluxo centralizado.

## Separação entre especificação e implementação

Antes de habilitar em produção, implementar e testar:
- modelo persistente de objetos visuais, referências de imagem, saldo reservado e status;
- cadastro seguro e cancelamento/resgate do objeto;
- captura pela câmera e serviço de reconhecimento visual com proteção contra spoofing;
- endpoint autenticado de pagamento com chave de idempotência;
- débito/crédito atômicos e ledger auditável;
- comprovantes e atualização do saldo residual;
- testes de concorrência, saldo insuficiente, falha entre lançamentos, repetição, baixa confiança e indisponibilidade de rede;
- política de privacidade, retenção de imagens, consentimento e controles antifraude.

**Não ativar com saldo real antes de revisão de segurança, testes de concorrência e definição da infraestrutura persistente.** A infraestrutura experimental atual e o reconhecimento visual ainda não comprovam prontidão para uso financeiro real.

## Estado de implementação e limitações de segurança

No ramo de endurecimento, o endpoint antigo de liquidação direta foi bloqueado porque recebia a senha do titular no aparelho do vendedor. A prévia pública também foi bloqueada para evitar revelar o titular por consulta anônima. Essas medidas são contenção de risco; **não significam que o novo fluxo de aprovação no aparelho do titular esteja pronto**.

O fluxo pretendido é: vendedor informa o valor e fotografa o objeto; o servidor cria um pedido pendente e de curta duração sem alterar saldos; o titular recebe o pedido no próprio aparelho, confere objeto, valor e vendedor, desbloqueia sua carteira com credencial transacional independente e assina a aprovação; o servidor verifica assinatura, titularidade, validade, uso único e saldo e só então liquida atomicamente. O pedido deve ser invalidado após aprovação, expiração ou limite de tentativas.

Até que essa sequência esteja implementada e testada, pagamentos visuais devem permanecer indisponíveis. O reconhecimento atual baseado em amostras de cor, grade e histogramas não autentica o suporte físico. Não há detecção confiável de fotografia de tela ou de impressão; esses ataques devem ser tratados como risco aberto, e casos ambíguos devem ser recusados.


## Atualização do fluxo de pagamento visual (ramo de segurança)

O fluxo novo usa pedido pendente e aprovação no aparelho do titular. O vendedor autentica sua carteira, informa o valor e fotografa o objeto. O servidor cria um pedido vinculado ao objeto, valor, vendedor e carteira titular, com validade de 120 segundos e sem debitar saldo. O titular consulta os pedidos em seu próprio PWA, confere vendedor, valor e objeto, informa uma senha de pagamento independente e assina a aprovação com a chave Ed25519 da carteira. O servidor verifica a titularidade, assinatura, PIN, expiração, estado de uso e saldo, e liquida objeto e crédito do vendedor dentro de uma transação SQLite `BEGIN IMMEDIATE`. Pedidos aprovados, expirados ou repetidos não podem ser aprovados novamente.

A senha de pagamento é armazenada separadamente da senha de login, como Argon2id com salt aleatório (time_cost 3, memória de 64 MiB e paralelismo 1). Cinco erros consecutivos provocam bloqueio temporário de 15 minutos. O PIN não é gravado em texto claro.

O reconhecimento foi atualizado para versão 2: descritores locais de pontos de interesse, teste de razão entre correspondências, verificação geométrica por transformação de similaridade e validação complementar de âncoras, luminância e histogramas. Os cinco pontos enviados no cadastro são persistidos e reutilizados na verificação. Imagens com poucos detalhes ou correspondências ambíguas são recusadas.

**Limitação essencial:** o reconhecimento de imagem não prova que o suporte físico está presente. O sistema não detecta de forma confiável fotos de tela, impressões ou cópias. Uma reprodução visual ainda pode ser aceita. Não usar esse recurso como autenticação antifalsificação nem como garantia de segurança de dinheiro físico. A funcionalidade permanece experimental e deve ser validada com testes reais, revisão independente e limites baixos antes de qualquer uso financeiro.
