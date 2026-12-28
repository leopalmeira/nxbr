# NXBR — recuperação de carteira por e-mail

A recuperação por e-mail substitui o certificado do aparelho perdido, sem criar uma segunda carteira. Ela **não reconstrói a chave privada antiga**: o novo aparelho gera um novo par Ed25519 localmente e envia apenas a chave pública.

## Fluxo

1. O app solicita `POST /api/v1/security/email-recovery/start` com o e-mail cadastrado.
2. O servidor envia um código aleatório de seis dígitos, válido por 10 minutos.
3. O app gera uma nova chave privada no aparelho e mantém essa chave localmente, protegida pela senha escolhida.
4. O app envia `POST /api/v1/security/email-recovery/complete` com e-mail, código, ID do novo aparelho e chave pública.
5. O servidor valida o código, revoga o certificado anterior, emite outro para a mesma carteira e registra auditoria.
6. O saldo sincronizado confirmado é movido para quarentena de conciliação; não é recriado nem duplicado. A chave privada anterior não é recuperável.

## Configuração obrigatória no Render

A rota permanece desabilitada por padrão. Antes de habilitá-la, configure um banco de dados realmente persistente e faça backup/migração dos dados existentes. **Não habilite sobre o SQLite efêmero do plano Free**, pois um restart ou deploy pode apagar carteira, certificados e desafios.

Configure as variáveis abaixo no serviço web:

- `NXBR_RECOVERY_ENABLED=true`
- `NXBR_RECOVERY_DB_ACK=true` somente após confirmar banco persistente, backup e migração
- `NXBR_SMTP_HOST`
- `NXBR_SMTP_PORT` (587 com STARTTLS ou 465 com TLS)
- `NXBR_SMTP_USER`
- `NXBR_SMTP_PASSWORD`
- `NXBR_SMTP_FROM`

Os valores SMTP são segredos e devem ser adicionados diretamente no painel do Render, nunca no GitHub. O remetente precisa estar autorizado pelo provedor de e-mail.

## Limites

- Até três solicitações por e-mail por hora.
- Código de uso único, validade de 10 minutos e até cinco tentativas.
- Resposta genérica na solicitação inicial para não revelar se um e-mail possui carteira.
- O certificado antigo é revogado apenas depois da validação do código.
- O saldo confirmado fica em quarentena pelo período configurado no servidor (72 horas por padrão).
- O saldo local que nunca foi sincronizado ao servidor não pode ser comprovado nem migrado por este fluxo.

## Endpoints

- `POST /api/v1/security/email-recovery/start`
- `POST /api/v1/security/email-recovery/complete`

A interface de recuperação da carteira usa esses endpoints. Se o envio SMTP ou a persistência não estiverem configurados, o servidor responde com indisponibilidade e não revoga nenhum aparelho.
