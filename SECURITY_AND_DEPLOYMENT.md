# NxBr — segurança e configuração de implantação

## Estado desta implementação

- A carteira do navegador é persistida em IndexedDB; o conteúdo da carteira é cifrado com AES-256-GCM e chave derivada do PIN por PBKDF2-HMAC-SHA256.
- O índice local mantém apenas o identificador da carteira. Nome, perfil, saldo, ledger, tokens pendentes, certificados e estado do cofre ficam dentro do payload cifrado.
- O primeiro cadastro exige internet. O desbloqueio de uma carteira já cadastrada no mesmo aparelho funciona localmente.
- A interface apresenta login, cadastro e tela de adição de saldo.
- O crédito Pix está **desativado por padrão**. O projeto ainda não tem um PSP/provedor Pix real integrado; não é seguro creditar saldo apenas porque o cliente chamou uma rota HTTP.
- A confirmação manual do Pix só pode ser habilitada explicitamente em ambiente de desenvolvimento com `NXBR_ENABLE_SANDBOX_PIX=true`. Nunca configure essa variável em produção.

## Segredo da Root CA

A chave privada da Root CA não deve ficar em texto puro no banco. Para inicializar o serviço com banco persistente, configure:

- `NXBR_CA_ENCRYPTION_KEY`: exatamente 32 bytes codificados como 64 caracteres hexadecimais.

Gere uma chave com:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Guarde o valor em um gerenciador de segredos do provedor de hospedagem. Não coloque em Git, frontend, arquivo público, imagem Docker ou logs. Perder essa chave impede a abertura da Root CA persistida; trocá-la exige um procedimento de rotação/recriptografia antes de alterar a variável.

O código migra uma chave Root CA legada em texto puro para o formato cifrado quando a variável é configurada. A inicialização com banco persistente falha de forma segura se a chave não estiver configurada.

## Persistência no servidor

A aplicação ainda usa SQLite. O caminho pode ser configurado por `NXBR_DB_PATH`. Em hospedagem com disco efêmero, esse banco pode ser perdido em reinicializações, novos deploys ou substituição da instância. Para produção, configure armazenamento persistente gerenciado e conclua a migração para PostgreSQL antes de movimentar fundos reais. Não use o plano de hospedagem gratuito com filesystem efêmero como banco financeiro.

## Pix real

Antes de ativar depósitos:
1. Escolher um PSP/adquirente com API Pix e webhook autenticado.
2. Implementar criação da cobrança com identificador idempotente e dados do recebedor real.
3. Validar assinatura/autenticidade do webhook, timestamp, valor, txid e status diretamente com o provedor.
4. Emitir o LoadVoucher somente após confirmação autêntica e idempotente.
5. Adicionar testes de replay, webhook adulterado, duplicidade e divergência de valor.

Até isso estar concluído, o aplicativo não credita saldo por simulação.

## Proteção do aparelho e recuperação

- A sessão bloqueia automaticamente após 3 minutos sem atividade e após 30 segundos em segundo plano; também há bloqueio manual. Ao bloquear, o app tenta persistir o cofre cifrado e zera a chave de assinatura mantida em memória.
- O desbloqueio local aplica atraso progressivo após 5 PINs incorretos (15 minutos, dobrando até 24 horas). O contador é armazenado no IndexedDB; não substitui proteção por hardware e pode ser contornado por alguém que apague ou restaure os dados locais.
- A aba **Celular roubado** permite, em outro aparelho conectado, revogar o certificado anterior, emitir um novo e colocar o saldo sincronizado em quarentena. O código de recuperação é de uso único e rotacionado após cada recuperação.
- A revogação remota não alcança instantaneamente um aparelho que permaneça isolado da internet. Ao voltar a conectar, a CRL atualizada impede que o certificado revogado volte a sincronizar. Lojas totalmente desconectadas podem não conhecer a revogação ainda.
- O saldo offline só pode ser aumentado pela validação de um voucher assinado pela Root CA e previamente emitido após confirmação autêntica de pagamento. A tela aceita o voucher em JSON mesmo sem internet; valida assinatura, carteira de destino e replay. O app não gera crédito offline.
- Não salve o código de recuperação no mesmo aparelho. Guarde-o fora do telefone, em local privado e seguro.

## Pós-quântico e offline

O protocolo atual ainda usa Ed25519; ele **não é pós-quântico**. A migração requer desenho e versionamento de protocolo híbrido (por exemplo, ML-KEM-768 para estabelecimento de segredo e ML-DSA-65 para assinaturas), bibliotecas auditadas, vetores oficiais de teste, compatibilidade entre clientes e estratégia de rotação/recuperação. Não substitua algoritmos isoladamente nem declare proteção quântica antes dessa validação.

IndexedDB não oferece âncora monotônica de hardware. A detecção forte de rollback precisa de Secure Enclave/TEE ou serviço confiável. Entre aparelhos desconectados, não existe prevenção matemática absoluta de gasto duplo sem uma fonte comum de confiança; o sistema precisa de limites de exposição e conciliação posterior.


## Política de tarifas NxBr

- A tarifa própria da NxBr para saques Pix foi removida: `fee_cents=0` e o valor líquido da resposta é igual ao valor solicitado.
- Transferências entre carteiras NxBr (P2P/P2B), inclusive offline, não cobram tarifa da plataforma.
- Eventuais custos do provedor externo no recebimento ou envio de Pix tradicional são custos contratuais do PSP, não tarifas NxBr. A promessa de custo zero no Pix de entrada/saída depende de um contrato que efetivamente ofereça essa condição.

## Transporte offline entre aparelhos: NFC e QR Code

- O Android usa NFC ponto a ponto por **Host Card Emulation (HCE) + ISO-DEP**, sem Bluetooth e sem depender da internet para transportar os pacotes.
- A cobrança assinada é publicada pelo aparelho cobrador; o pagador aproxima o aparelho, lê o token completo, valida a assinatura e confere nome/valor antes do PIN.
- Depois do débito local, o pagador publica o comprovante assinado; o cobrador aproxima novamente, lê e valida o token antes de creditar o saldo local.
- O código de oito caracteres identifica a cobrança ou o comprovante, mas não contém os dados criptográficos completos. A comunicação NFC transfere o envelope assinado integral.
- O QR Code permanece como alternativa offline para aparelhos sem NFC/HCE compatível. A PWA no navegador, isoladamente, não faz NFC direto entre dois telefones; esse recurso requer o wrapper Android nativo.
- O transporte não transforma uma operação em liquidada antes da validação do recebedor. Os dois lados mantêm registros pendentes para sincronização e conciliação posteriores.
- NFC/HCE depende de suporte do fabricante e precisa de testes físicos em aparelhos reais. Não declarar a função homologada antes desses testes.
