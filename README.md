# NXBR — rede descentralizada de valor digital

> **Status: projeto em especificação e desenvolvimento experimental.** A paridade pretendida é **1 NXBR = R$ 1,00**, mas ainda não representa uma garantia de conversibilidade. A operação financeira com dinheiro real depende de parceiro financeiro formalmente aprovado, estrutura de reserva, análise jurídica/regulatória, conciliação e auditorias. **Não deposite dinheiro real nem utilize este repositório como serviço financeiro.**

[![Projeto experimental](https://img.shields.io/badge/status-experimental-orange?style=for-the-badge)](https://github.com/leopalmeira/nxbr)
[![Rede](https://img.shields.io/badge/arquitetura-P2P%20%2B%20blockchain-285c9f?style=for-the-badge)](https://github.com/leopalmeira/nxbr)
[![Taxa proposta](https://img.shields.io/badge/taxa-0%2C01%20NXBR-168c83?style=for-the-badge)](https://github.com/leopalmeira/nxbr)

## 1. Visão do projeto

O NXBR está sendo concebido como uma rede P2P de unidades digitais transferíveis. A proposta é que pessoas e estabelecimentos possam manter carteiras NXBR, assinar operações digitalmente e realizar transferências e pagamentos dentro de uma rede validada por nós e validadores independentes.

A regra econômica pretendida é manter **1 NXBR equivalente a R$ 1,00**, com emissão correspondente a reais efetivamente recebidos e conciliados e resgate mediante pagamento em reais. Essa paridade depende de uma reserva elegível, disponível e auditável. **A blockchain, sozinha, não cria nem comprova o lastro em reais.**

O projeto está temporariamente aguardando a definição de um banco ou instituição de pagamento que aceite formalmente a estrutura financeira proposta. Enquanto isso, o trabalho deve permanecer em especificação, desenvolvimento local e testes sem dinheiro real.

## 2. Arquitetura geral

<div align="center">

![Arquitetura geral da rede NXBR](docs/images/nxbr-arquitetura-geral.svg)

</div>

A arquitetura possui duas camadas com responsabilidades diferentes:

| Camada | Responsabilidade |
|---|---|
| **Rede descentralizada NXBR** | Carteiras, chaves, assinaturas, nós P2P, consenso, blockchain, saldos, taxas e regras de emissão/queima. |
| **Ponte financeira** | Recebimento de Pix, reserva em reais, resgates, conciliação e evidências financeiras, executados com instituição parceira aprovada. |

A rede pode validar transferências internas sem consultar o banco a cada operação. Já a entrada e a saída de reais continuam dependendo do parceiro financeiro e dos sistemas de pagamento correspondentes.

## 3. Como o NXBR se inspira no Bitcoin

O Bitcoin utiliza carteiras e chaves criptográficas, transações assinadas, nós que verificam as regras, propagação P2P e uma blockchain replicada. Mineradores propõem blocos por prova de trabalho, e os nós verificam se os blocos obedecem ao protocolo.

O NXBR pode aproveitar:
- Assinaturas digitais para autorizar operações.
- Nós completos para verificar regras e histórico.
- Comunicação P2P para propagar transações e blocos.
- Consenso para determinar a ordem das operações.
- Blockchain para registrar transferências, emissões, taxas e queimas.
- Regras públicas e verificáveis para distribuir taxas.

O NXBR **não precisa copiar obrigatoriamente a mineração do Bitcoin**. O mecanismo de consenso ainda precisa ser escolhido, implementado, testado e auditado. Alternativas em avaliação incluem Proof of Work, Proof of Stake e protocolos BFT.

**Diferença importante:** Bitcoin não promete paridade fixa com o real. O NXBR pretende ter conversibilidade 1:1; por isso, exige reserva em reais e uma estrutura financeira que honre os resgates.

## 4. Transferências internas e taxa de 0,01 NXBR

A regra proposta é descontar **0,01 NXBR uma única vez por operação tarifável**. No exemplo de transferência, a taxa é paga pelo remetente além do valor que deseja enviar. O destinatário recebe integralmente o valor informado.

### Exemplo

Maria envia 100,00 NXBR para João:

| Item | Valor |
|---|---:|
| Saldo inicial de Maria | 150,00 NXBR |
| Valor enviado a João | 100,00 NXBR |
| Taxa única da rede | 0,01 NXBR |
| Débito total de Maria | 100,01 NXBR |
| Crédito de João | 100,00 NXBR |
| Saldo final de Maria | 49,99 NXBR |

### Fluxo da transferência

```mermaid
flowchart TD
  A[Carteira cria a operação] --> B[Assina a transação]
  B --> C[Propagação entre nós P2P]
  C --> D[Verificação de assinatura, saldo e gasto duplo]
  D --> E[Consenso dos validadores]
  E --> F[Débito do valor + 0,01 NXBR]
  F --> G[Crédito integral ao destinatário]
  G --> H[Registro e distribuição da taxa]
```

A política final ainda precisa definir quais eventos são tarifáveis: transferência, pagamento, compra/emissão, resgate, estorno e operação offline. A mesma operação não pode gerar cobrança duplicada. A taxa do protocolo não substitui eventuais tarifas bancárias de Pix, conta, KYC ou outros serviços.

### Distribuição ilustrativa da taxa

| Destino | Percentual ilustrativo | Por operação |
|---|---:|---:|
| Tesouraria / desenvolvimento | 60% | 0,006 NXBR |
| Pool de validadores | 30% | 0,003 NXBR |
| Manutenção / segurança | 10% | 0,001 NXBR |
| **Total** | **100%** | **0,010 NXBR** |

Os percentuais são apenas uma simulação. Não constituem distribuição aprovada, rendimento garantido ou lucro líquido. A governança precisa definir controle da tesouraria, critérios de remuneração, auditoria e processo de alteração.

### Simulação de arrecadação bruta

| Operações por dia | Taxas por dia | Taxas em 30 dias |
|---:|---:|---:|
| 10.000 | 100 NXBR | 3.000 NXBR |
| 100.000 | 1.000 NXBR | 30.000 NXBR |
| 300.000 | 3.000 NXBR | 90.000 NXBR |
| 1.000.000 | 10.000 NXBR | 300.000 NXBR |

São cenários matemáticos, não previsões. Devem ser descontados infraestrutura, segurança, auditoria, suporte, tributos e demais custos.

## 5. Validadores e consenso

Validadores executam o protocolo, verificam transações e participam do consenso. Para haver descentralização real, os operadores precisam ser independentes em controle, infraestrutura, chaves e governança. Sete servidores sob controle de uma única organização não equivalem a sete validadores independentes.

Um conjunto de sete participantes pode ser avaliado em uma família de protocolos BFT com regra 3f + 1, que sob hipóteses específicas tolera até dois participantes bizantinos. Isso não torna automaticamente seguro qualquer conjunto de sete servidores: é necessário adotar protocolo conhecido, implementação correta, auditoria e testes de falhas.

Celulares podem funcionar como carteiras e, eventualmente, nós leves. Não devem ser considerados automaticamente validadores críticos, devido a disponibilidade, bateria, conectividade, adulteração e risco de identidades falsas (Sybil).

## 6. Compra e emissão de NXBR

A emissão pretendida deve ocorrer somente depois de o parceiro financeiro confirmar e conciliar o recebimento efetivo dos reais.

<div align="center">

![Fluxo de compra e emissão de NXBR](docs/images/nxbr-fluxo-emissao.svg)

</div>

Fluxo conceitual:
1. Usuário solicita a compra.
2. Parceiro financeiro recebe o Pix.
3. Parceiro confirma a liquidação por canal autenticado.
4. Sistema concilia o pagamento e verifica que o evento ainda não foi utilizado.
5. Protocolo emite a quantidade correspondente de NXBR.
6. Carteira apresenta o saldo após a confirmação da rede.

Um webhook repetido não pode gerar duas emissões. Comprovante em imagem enviado pelo usuário não substitui a confirmação autenticada do parceiro.

## 7. Reserva e paridade pretendida

A proposta exige cobertura integral do NXBR resgatável em circulação:

```
Cobertura = reserva elegível e disponível em reais
            ---------------------------------------
              quantidade de NXBR resgatável
```

Para a paridade pretendida de 1:1, a cobertura deve ser de pelo menos R$ 1,00 para cada 1 NXBR resgatável. Depósitos não liquidados, promessas de pagamento e valores indisponíveis não podem ser contabilizados como lastro.

A estrutura deve esclarecer titularidade dos recursos, segregação patrimonial, direito aos rendimentos, liquidez, conciliação, auditoria, bloqueios, insolvência e encerramento do contrato. Não se deve presumir que uma conta PJ comum, uma API Pix ou um produto escrow de marketplace seja automaticamente adequado para manter uma reserva contínua de tokens resgatáveis.

## 8. Resgate e queima

A queima definitiva deve ocorrer somente depois de o parceiro confirmar o pagamento Pix ao usuário.

<div align="center">

![Fluxo de resgate e queima de NXBR](docs/images/nxbr-fluxo-resgate.svg)

</div>

Estados sugeridos:
- `REQUESTED`: solicitação recebida.
- `LOCKED`: saldo bloqueado para impedir gasto durante o resgate.
- `PAYOUT_PENDING`: parceiro processando o Pix.
- `PAID_CONFIRMED`: pagamento confirmado.
- `BURNED`: tokens queimados após a confirmação.
- `FAILED` / `EXPIRED`: falha ou expiração; saldo deve ser liberado conforme regra auditável.

Nunca queimar irreversivelmente antes da confirmação do pagamento. Em caso de falha, o saldo deve ser desbloqueado ou o processo revertido de forma auditável.

## 9. Banco ou instituição financeira parceira

O projeto precisa de uma instituição que aprove formalmente o fluxo completo, e não apenas de uma API genérica. A negociação deverá confirmar:

- Estrutura da reserva e sua adequação a uma reserva permanente.
- Titularidade e segregação dos recursos.
- Direito econômico aos rendimentos, se houver.
- Pix de entrada, notificações autenticadas, limites, tarifas e conciliação.
- Pix de saída para resgates e confirmação da liquidação.
- Extratos, relatórios e evidências para auditoria.
- KYC/KYB, monitoramento e responsabilidades de cada parte.
- Tratamento de bloqueios, indisponibilidade e encerramento contratual.
- Aceitação expressa do modelo de emissão, circulação e resgate do NXBR.

**O projeto fica em espera para a camada financeira de produção até encontrar e contratar um parceiro que aceite o desenho.** A aprovação comercial e jurídica do parceiro é uma condição para avançar com dinheiro real.

## 10. O que é descentralizado e o que depende do parceiro

| Função | Natureza |
|---|---|
| Criação e assinatura de transferências | Descentralizável nas carteiras |
| Propagação de transações | P2P entre nós |
| Validação e consenso | Descentralizável com operadores independentes |
| Histórico da rede | Replicado pelos nós completos |
| Cálculo e distribuição da taxa | Automatizável pelo protocolo |
| Entrada de reais | Depende do parceiro e da infraestrutura Pix |
| Reserva e resgate em reais | Dependem de recursos reais, contrato e instituição |
| Auditoria da reserva | Exige evidência externa e auditoria |

Descentralizar a validação não elimina obrigações legais, fiscais, de identificação, registro ou prevenção a ilícitos. Privacidade deve ser construída com segurança e minimização de dados, não com ocultação de operações ou tentativa de contornar regras.

## 11. Segurança e pagamentos offline

Pagamentos offline são um recurso complementar da carteira, não substituem a arquitetura de consenso da rede. Dois aparelhos desconectados podem tentar gastar o mesmo saldo antes de sincronizar. Um QR assinado, isoladamente, não elimina esse risco.

Controles a avaliar incluem:
- Assinaturas digitais e proteção de chaves.
- Identificadores únicos e prevenção a repetição.
- Saldo previamente reservado para uso offline.
- Limites de valor e exposição offline.
- Recibos assinados e sequência de transações.
- Sincronização e reconciliação posterior.
- Indicação clara de quando uma operação é provisória e quando é final.

Até que haja mecanismo robusto de prevenção a gasto duplo e sincronização validado, não se deve prometer liquidação offline definitiva ou prevenção absoluta contra clonagem de carteira.

A documentação técnica preexistente sobre QR, recibos e cadeia offline pode ser consultada como material de desenvolvimento, mas não representa prova de que o consenso distribuído ou a paridade com o real estejam implementados.

## NXBR Visual — implementação experimental

A carteira inclui um fluxo experimental de objeto portador com saldo reservado:

1. O criador fotografa o papel/objeto.
2. Marca cinco pontos em sequência: primeiro próximo do centro e os quatro seguintes em ordem crescente de distância.
3. O backend extrai descritores ORB dos cinco recortes da imagem e cria uma identidade `NVO-...`.
4. O servidor reserva o valor informado mais a taxa única de 0,01 NXBR no saldo confirmado da carteira.
5. O objeto pode ser apresentado a outro participante; o vendedor fotografa o objeto, informa quanto deseja receber e assina a solicitação com sua chave Ed25519.
6. O backend compara descritores ORB, verifica consistência geométrica por homografia/RANSAC e rejeita identidades duplicadas; depois bloqueia o registro em transação SQLite e debita do objeto o valor do pagamento mais 0,01 NXBR e credita o vendedor pelo valor integral.
7. O objeto continua ativo com o saldo remanescente. Quando chega a zero, muda para `EMPTY`.

### Endpoints do protótipo

- `POST /api/v1/visual/objects` — cria a identidade e reserva o saldo.
- `POST /api/v1/visual/pay` — reconhece o objeto e liquida o pagamento.
- `GET /api/v1/visual/objects/{object_id}` — consulta status e saldo remanescente.
- `GET /api/v1/visual/fees` — consulta o total acumulado no pool de taxas do NXBR Visual.

As solicitações de criação e pagamento são assinadas com Ed25519, incluem nonce anti-replay e timestamp de curta validade. O backend emite recibos assinados pela Root CA, que a carteira verifica antes de alterar seu saldo local. A reserva e o pagamento atualizam o ledger central e a trilha de auditoria na mesma transação de banco de dados.

**Taxa do NXBR Visual:** 0,01 NXBR na criação/reserva e 0,01 NXBR em cada pagamento. Na compra, o valor informado é o crédito do vendedor; a taxa é adicional e reduz o saldo do objeto. A taxa fica contabilizada em `network_fee_pool`; sua distribuição entre tesouraria, validadores e manutenção ainda depende da governança do protocolo.

**Limitações de segurança:** o reconhecimento usa ORB/OpenCV como mecanismo de localização visual, não como autenticação inviolável. Uma fotografia ou impressão de alta qualidade pode ser copiada; objetos lisos, pouco texturizados ou com iluminação ruim podem não ser reconhecidos. O sistema exige conexão com o servidor para liquidar, não opera offline, não substitui um elemento físico antifalsificação e não deve ser usado com dinheiro real. O ledger atual é SQLite centralizado; isso não é uma blockchain descentralizada nem uma reserva bancária de reais. Antes de qualquer piloto financeiro, são necessários testes de campo, auditoria independente, proteção contra cópias e aprovação do parceiro financeiro e do enquadramento regulatório.

## 12. Segurança, governança e continuidade

O protocolo deverá definir gestão de chaves, atualizações assinadas, backups, monitoramento, recuperação, auditorias, tratamento de falhas, entrada e saída de validadores, controle de tesouraria e procedimento de emergência.

A governança ainda precisa deliberar:
- Mecanismo de consenso e regras de participação.
- Número e critérios de entrada de validadores.
- Eventos sujeitos à taxa de 0,01 NXBR.
- Distribuição definitiva da taxa.
- Controle e auditoria da tesouraria.
- Processo de atualização do protocolo.
- Limites e finalização de pagamentos offline.
- Estrutura jurídica e operacional da reserva.

## 13. Plano de desenvolvimento

1. Fechar especificação de transações, saldos, taxas, emissão e queima.
2. Implementar protótipo local de carteiras, assinaturas, nós e ledger.
3. Montar testnet com validadores independentes e consenso escolhido.
4. Testar gasto duplo, falhas, partições, reinícios e recuperação.
5. Realizar revisão de segurança e auditoria independente.
6. Obter aprovação formal de parceiro financeiro.
7. Integrar Pix, reserva, emissão, resgate e conciliação em sandbox.
8. Obter análise jurídica, regulatória, contábil e tributária.
9. Executar piloto controlado somente após as aprovações necessárias.
10. Avaliar abertura da rede e operação em produção.

## 14. Enquadramento jurídico e financeiro

O enquadramento depende da atividade efetiva: quem emite, promete resgate, mantém a reserva, presta serviços de pagamento, controla contas e oferece serviços relacionados a ativos virtuais. Descentralização técnica não elimina deveres legais.

Antes de receber recursos do público, é necessário obter análise especializada sobre emissor, serviços de pagamento/moeda eletrônica, ativos virtuais, papel do parceiro, adequação da forma empresarial, contabilidade, tributos, proteção de dados e prevenção a ilícitos.

Este README é documentação de arquitetura e planejamento. Não é parecer jurídico, autorização regulatória, auditoria de segurança ou oferta de investimento.

## 15. Status real do projeto

### Definido como proposta
- [x] Paridade pretendida de 1 NXBR = R$ 1,00.
- [x] Taxa proposta de 0,01 NXBR uma única vez por operação tarifável.
- [x] Separação entre rede descentralizada e ponte financeira.
- [x] Fluxos conceituais de compra/emissão e resgate/queima.
- [x] Necessidade de reserva integral e parceiro financeiro aprovado.
- [x] Pagamentos offline tratados como recurso complementar sujeito a limites e reconciliação.

### Ainda depende de implementação, validação ou aprovação
- [ ] Consenso distribuído escolhido, implementado e auditado.
- [ ] Validadores independentes em testnet.
- [ ] Política definitiva de taxas e governança aprovada.
- [ ] Parceiro financeiro aprovado e contrato assinado.
- [ ] Estrutura de reserva, custódia e resgate validada.
- [ ] Integração Pix real testada e autorizada.
- [ ] Auditoria de segurança e testes de recuperação concluídos.
- [ ] Análise jurídica, regulatória, contábil e tributária concluída.
- [ ] Piloto com dinheiro real formalmente autorizado.

**Até que essas condições sejam atendidas, o NXBR permanece um projeto experimental/documental. Não há garantia operacional de paridade, disponibilidade ou resgate em reais.**

## 16. Documentação complementar do repositório

- [Especificação do comprovante QR v2](docs/ESPECIFICACAO_COMPROVANTE_QR_V2.md) — detalhes técnicos do comprovante e dos dados de conciliação, sujeitos aos limites descritos nesta visão geral.
- [Fluxo QR offline](docs/images/nxbr-fluxo-qr-offline.svg) — diagrama do fluxo complementar offline.
- [Validação do comprovante offline](docs/images/nxbr-validacao-comprovante.svg) — diagrama complementar de validação local.

A documentação complementar descreve componentes e experimentos específicos. Em caso de divergência de interpretação, este README define o posicionamento geral do projeto: rede descentralizada proposta, paridade condicionada à reserva e parceiro, e nenhuma operação financeira real antes das aprovações necessárias.
