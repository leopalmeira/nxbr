# NxBr Android — NFC offline

Este módulo adiciona transporte NFC entre dois aparelhos Android usando **Host Card Emulation (HCE) + ISO-DEP**. Não usa Bluetooth e não depende da internet para transferir a cobrança ou o comprovante.

## Fluxo
1. O cobrador publica a cobrança assinada no modo HCE.
2. O pagador aproxima o telefone e lê o pacote completo, valida a assinatura e confere nome/valor.
3. O pagador autoriza com o PIN. A carteira debita localmente e gera o comprovante assinado.
4. O pagador publica o comprovante em HCE.
5. O cobrador aproxima o telefone, lê o pacote e valida/credita localmente.
6. Ambos guardam as operações para sincronização e conciliação posteriores.

A chave de oito caracteres identifica a operação, mas não substitui o token. O NFC transfere o envelope JSON completo, sujeito às verificações Ed25519, nonce, cobrança, destinatário, valor e replay do protocolo web.

## Requisitos
- Android 8.0+ (API 26+).
- NFC habilitado nos dois aparelhos.
- Para aproximação direta telefone-a-telefone, o aparelho que apresenta o pacote precisa suportar HCE/ISO-DEP; o leitor precisa suportar ISO-DEP.
- Aplicação NxBr hospedada em HTTPS. O primeiro acesso carrega o shell web; o cache PWA permite abrir a interface posteriormente sem rede, desde que ela tenha sido carregada antes.
- Se NFC/HCE não estiver disponível, o QR Code continua sendo a alternativa offline. Não há Bluetooth como fallback.

## Compilar
Com Android SDK e Gradle instalados:
```bash
gradle -PnxbrWebUrl=https://SEU-DOMINIO-HTTPS/ :app:assembleDebug
```
O APK fica em `app/build/outputs/apk/debug/app-debug.apk`.

## Limites
- O transporte NFC usa sessões curtas de leitura e apresentação HCE. A interface faz duas aproximações: uma para a cobrança e outra para o comprovante.
- O wrapper carrega a aplicação web hospedada. Configure a URL HTTPS real antes de compilar.
- O CI compila o APK de depuração e publica o artefato para testes. Ainda é necessário instalá-lo e testar fisicamente em pares de aparelhos com NFC/HCE. Não declarar homologado sem esses testes.
- NFC não cria lastro nem elimina gasto duplo por si só. A segurança financeira continua dependendo das assinaturas, dos limites offline, da proteção contra replay/rollback e da conciliação.
- O fluxo só considera o pagamento recebido depois que o recebedor lê e valida o comprovante.
