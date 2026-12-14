# deploy/ — instalar o Racha REA no servidor (guia rápido para o TI)

O servidor **gera** o painel a partir do Google Sheets e o **serve** pelo Caddy. Isolado da
Riovare (usuário/pastas/serviços próprios). Detalhe completo em `_SETUP_SERVIDOR_RACHA.md`.

## Instalação (uma vez)
```bash
# 1) usuário e código (repo público → HTTPS, sem chave)
sudo useradd -r -m -d /opt/racha racha
sudo mkdir -p /opt/racha/app /opt/racha/site && sudo chown -R racha:racha /opt/racha
sudo -u racha git clone https://github.com/REA-1998/rea-1998.github.io.git /opt/racha/app

# 2) ambiente Python
sudo -u racha python3.12 -m venv /opt/racha/venv
sudo -u racha /opt/racha/venv/bin/pip install -r /opt/racha/app/requirements.txt

# 3) segredos: .env + chave da conta de serviço do Google (NÃO vão no git)
sudo -u racha cp /opt/racha/app/deploy/.env.example /opt/racha/app/.env
#   -> copiar o google-sa.json (chave da conta de serviço) para /opt/racha/app/google-sa.json
sudo chmod 600 /opt/racha/app/.env /opt/racha/app/google-sa.json

# 4) serviços (gerar painel + auto-deploy)
chmod +x /opt/racha/app/deploy/*.sh
sudo cp /opt/racha/app/deploy/racha-*.service /etc/systemd/system/
sudo cp /opt/racha/app/deploy/racha-*.timer   /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now racha-panel.timer racha-deploy.timer

# gerar agora e conferir
sudo systemctl start racha-panel.service
journalctl -u racha-panel.service -n 30 --no-pager
ls -la /opt/racha/site   # deve ter index.html + assets

# 5) Caddy: acrescentar o bloco (racharea.com.br) e recarregar
sudo nano /etc/caddy/Caddyfile   # cole o conteúdo de deploy/Caddyfile.racha
sudo systemctl reload caddy
```

Pronto: `https://racharea.com.br` serve o painel, regenerado a cada 15 min (e o código se
atualiza sozinho do GitHub a cada 5 min).

## Bot do Telegram (foto da súmula → IA → Sheets → painel)
O bot roda **só num lugar por vez** (o token do Telegram não aceita dois pollers ao mesmo
tempo). A partir de agora ele mora **no servidor** — a versão da máquina de trabalho fica
desligada. Passos (uma vez):
```bash
# preencher as 3 variáveis do bot no .env (descomente as linhas Fase 2)
sudo nano /opt/racha/app/.env
#   TELEGRAM_BOT_TOKEN=...   TELEGRAM_ALLOWED_ID=...   ANTHROPIC_API_KEY=...

sudo systemctl enable --now racha-bot.service
journalctl -u racha-bot.service -n 30 --no-pager   # deve mostrar "Application started"
```
Os valores das 3 variáveis o Mateus passa em separado (não vão no git). Depois de subir,
mandar uma foto de súmula no Telegram para validar.

## Pix automático (Efí) — cobrança por atleta + "pago" automático
Fluxo: todo dia 1º o servidor gera 1 cobrança Pix por atleta ativo (aba `PixCobrancas`);
o atleta paga pelo QR no site; a Efí chama o **webhook** e o pagamento cai sozinho na aba
`Pagamentos`, e o painel se atualiza. Passos (uma vez):

```bash
# 1) dependências novas (já estão no requirements.txt: efipay, flask)
sudo -u racha /opt/racha/venv/bin/pip install -r /opt/racha/app/requirements.txt

# 2) certificado da Efí: converter o .p12 (sem senha) para .pem
#    (o Mateus envia o arquivo producao-XXXXX.p12; copie para o servidor)
openssl pkcs12 -in producao-945611.p12 -out /opt/racha/app/efi-racha.pem -nodes -passin pass:
sudo chown racha:racha /opt/racha/app/efi-racha.pem && sudo chmod 600 /opt/racha/app/efi-racha.pem

# 3) .env: preencher as variáveis da "Fase 3" (EFI_*, PIX_WEBHOOK_TOKEN aleatório, etc.)
sudo nano /opt/racha/app/.env

# 4) serviço do webhook + timer mensal das cobranças
sudo cp /opt/racha/app/deploy/pix-webhook.service /etc/systemd/system/
sudo cp /opt/racha/app/deploy/racha-cobranca.service /etc/systemd/system/
sudo cp /opt/racha/app/deploy/racha-cobranca.timer   /etc/systemd/system/
chmod +x /opt/racha/app/deploy/gerar-cobrancas.sh
sudo systemctl daemon-reload
sudo systemctl enable --now pix-webhook.service racha-cobranca.timer
curl -s localhost:8090/pix-racha/health    # deve responder {"ok": true}

# 5) Caddy: acrescentar a rota do webhook (já incluída no deploy/Caddyfile.racha atualizado)
sudo nano /etc/caddy/Caddyfile      # garanta o bloco @pix -> reverse_proxy 127.0.0.1:8090
sudo systemctl reload caddy

# 6) registrar a URL do webhook na Efí (troque <TOKEN> pelo PIX_WEBHOOK_TOKEN do .env)
sudo -u racha /opt/racha/venv/bin/python /opt/racha/app/pix_webhook.py \
     registrar https://racharea.com.br/pix-racha/webhook/<TOKEN>

# gerar as cobranças do mês agora (teste): 
sudo systemctl start racha-cobranca.service
journalctl -u racha-cobranca.service -n 30 --no-pager
```

Para validar: pagar 1 centavo numa cobrança de teste e ver o pagamento aparecer na aba
Pagamentos + no painel. O `PANEL_REFRESH_CMD` no `.env` faz o site atualizar na hora.

## Arquivos
- `gerar-panel.sh` — gera o index.html do Sheets para `/opt/racha/site`
- `deploy.sh` — `git pull` + `pip install` (auto-deploy)
- `racha-panel.{service,timer}` — regenera o painel (15 min)
- `racha-deploy.{service,timer}` — puxa atualizações do GitHub (5 min)
- `racha-cobrancas.{service,timer}` — mantém o QR igual à dívida de hoje (15 min)
- `racha-trava.{service,timer}` — desfaz a presença de quem deve acima do limite
- `racha-presenca.{service,timer}` — fecha a lista do sábado (13h)
- `racha-resumo.{service,timer}` — resumo do boteco no Telegram (terça, 9h)
- `racha-cobranca.{service,timer}` — vira o mês e gera as cobranças (dia 1º, 08h00)
- `racha-auditoria.{service,timer}` — auditoria da virada (dia 1º, 08h10)
- `racha-fechamento.{service,timer}` — congela o fechamento do mês (dia 1º, 08h20)
- `racha-ronda.{service,timer}` — ronda diária contra dívida sem cobrança (10h)
- `racha-caixa.{service,timer}` — confere o caixa contra o banco (10h05)
- `racha-resenha.{service,timer}` — garante item de resenha no boteco (todo dia, 9h)

## A resenha nunca pode ficar sem item

Em 12/12/2026 o churrasco aconteceu com o boteco **sem nenhum item de resenha**: o evento
de 05/12 tinha sido encerrado e ninguém criou o da semana. Ninguém conseguiu lançar, só 7
de 13 presentes marcaram qualquer coisa no boteco, a contagem do dia acusou 28 unidades
faltando e o rateio teve que ser passado na mão pelo WhatsApp.

`resenha_rolar.py` roda **todo dia** às 9h e cria o item do sábado que vem quando ele não
existe, copiando o valor do evento anterior, e avisa no Telegram. Como só cria quando
falta, o aviso sai uma vez por semana (domingo) — e, se alguém encerrar a resenha por
engano, o item volta sozinho em menos de 24h. Errar o valor é visível e se conserta num
comando; ficar sem item é o que deixa o consumo sem lançar.

Por isso `resenha_evento.py --encerrar` agora exige `--forcar`.

`resenha_rateio.py` lança o rateio na lista de quem comeu e **confere junto**: quem está
na lista e não marcou nada no boteco, e quem marcou e não está na lista. Essa conferência
era feita na mão e só quando alguém lembrava.


## O caixa, e por que ele precisa de uma pessoa

`caixa.py` é a fonte única da conta. A receita mora em DOIS lugares: a aba Movimentos era
livro-caixa completo até Jul/2026 e, de Ago/2026 em diante, virou só registro de despesa,
com a receita na coluna `valor_pago` do Pagamentos. Somar as duas abas sem o corte de
`PRIMEIRO_MES_PAGAMENTOS` conta a mesma mensalidade duas vezes.

A abertura é o `saldo_anterior` MAIS ANTIGO, e só ele: os outros são cópia do fechamento
do mês anterior, e somá-los conta o mesmo dinheiro sete vezes.

Em 09/12/2026 o caixa dos livros (6.065,93) foi conciliado contra o Itaú (1.574,99). A
diferença de 4.490,94 virou uma linha de tipo `ajuste_conciliacao` no Movimentos, com a
razão escrita na descrição — tipo próprio, e não `despesa`, para não contaminar o
resultado de dezembro e para continuar visível até o extrato explicar. Quando explicar,
essa linha é substituída pelas despesas de verdade.

O furo existiu porque a corrente de saldos nunca encostou no banco: fechava ao centavo de
janeiro a julho porque cada `saldo_anterior` era copiado do fechamento anterior. Coerente
consigo mesma e cega por construção. É por isso que `racha-caixa` pede um número no
Telegram a cada 7 dias em vez de só recalcular: a conciliação que não encosta no banco é
o próprio erro que se quer evitar. O Mateus responde `caixa 1574,99` e a conferência do
mesmo dia é exata.

## O dia 1º, em ordem

A ordem dos três timers do dia 1º é load-bearing:

1. **08h00** `racha-cobranca` — `virar_mes()` cria a linha de cada atleta ativo no mês
   novo, trazendo o saldo do mês anterior como `s_a`, e gera as cobranças Pix.
2. **08h10** `racha-auditoria` — confere a virada e cria a linha que faltou (é a única
   correção automática dela); o resto vai relatado no Telegram.
3. **08h20** `racha-fechamento` — congela o retrato do mês que acabou na aba
   `Fechamentos` e confere se o saldo do último dia é o mesmo `s_a` que entrou no dia 1º.

Invertendo 1 e 3 o fechamento congela o carry antes das linhas do mês novo existirem: a
coluna `passou_s_a` fica em branco e a conferência só acontece na rodada seguinte.

## A aba Fechamentos

Uma linha por atleta por mês, gravada uma vez e nunca reescrita: `devido`, `pago`,
`saldo_final` (o que ficou no último dia) e `passou_s_a` (o que entrou no dia 1º). É o que
torna duas perguntas respondíveis para sempre — se o carry bateu, e se alguém editou mês
fechado depois. Sem ela, o saldo do mês anterior é recalculado na hora, e uma edição no
mês fechado muda as duas pontas juntas, apagando o próprio rastro.

Marcar um ajuste deliberado: `[ajuste]` na obs da linha do mês NOVO, com a razão. A
conferência passa a listar aquele atleta nos números em vez de apontá-lo como erro.
- `Caddyfile.racha` — bloco do Caddy (subdomínio → /opt/racha/site)
- `.env.example` — modelo de configuração (copiar para `/opt/racha/app/.env`)
