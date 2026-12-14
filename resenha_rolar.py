# -*- coding: utf-8 -*-
"""Garante que o boteco NUNCA fique sem item de resenha para lançar.

POR QUE EXISTE
Em 12/12/2026 o churrasco aconteceu com o boteco sem nenhum item de resenha: o evento de
05/12 tinha sido encerrado e ninguém criou o da semana. Resultado — ninguém conseguiu
lançar a resenha, só 7 de 13 presentes marcaram qualquer coisa no boteco, a contagem do
dia acusou 28 unidades faltando e o rateio teve que ser passado na mão pelo WhatsApp.

Decisão do Mateus em 14/12/2026: o lançamento tem que estar SEMPRE disponível.

O QUE ELE FAZ
Toda sexta rola o item para o sábado que vem, carregando o valor do evento anterior, e
avisa no Telegram. Se o valor mudou, o Mateus corrige com uma linha; se não responder, o
item do sábado existe de qualquer forma com o valor da semana passada — errar o valor é
visível e se conserta, ficar sem item é o que deixa o consumo sem lançar.

Quem escreve no catálogo continua sendo o resenha_evento.py, chamado aqui como processo.
Duas rotinas escrevendo nas mesmas células é como se perde o controle de qual venceu.

Uso:
    python resenha_rolar.py            # rola para o próximo sábado, se precisar
    python resenha_rolar.py --dry
"""
import os
import re
import sys
import datetime
import subprocess

from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))

import requests
import gspread
from google.oauth2.service_account import Credentials

ABA = "BarProdutos"
CATEGORIA = "Resenha"
EVENTO = os.path.join(BASE, "resenha_evento.py")
PY = sys.executable
VALOR_SOCORRO = 20.00   # só se não houver NENHUM evento anterior de onde copiar


def nf(x):
    try:
        return float(str(x).replace(",", ".") or 0)
    except (TypeError, ValueError):
        return 0.0


def sheets():
    creds = Credentials.from_service_account_file(
        os.environ["GOOGLE_SA_JSON"], scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds).open_by_key(os.environ["SHEET_ID"])


def proximo_sabado(hoje=None):
    """O sábado que vem; se hoje é sábado, é hoje. Igual ao resenha_evento.py."""
    hoje = hoje or datetime.date.today()
    return hoje + datetime.timedelta(days=(5 - hoje.weekday()) % 7)


def data_do_nome(nome, ano):
    """'Resenha 12/12' -> date(ano, 12, 12). None quando o nome não tem data."""
    m = re.search(r"(\d{1,2})/(\d{1,2})", str(nome))
    if not m:
        return None
    try:
        return datetime.date(ano, int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def avisar(texto):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    destinos = [x.strip() for x in str(os.environ.get("TELEGRAM_ALLOWED_ID", ""))
                .replace(";", ",").split(",") if x.strip()]
    if not token or not destinos:
        print("  (sem TELEGRAM_BOT_TOKEN/TELEGRAM_ALLOWED_ID — nao avisei)")
        return
    for chat in destinos:
        try:
            r = requests.post("https://api.telegram.org/bot%s/sendMessage" % token,
                              json={"chat_id": chat, "text": texto, "parse_mode": "HTML",
                                    "disable_web_page_preview": True}, timeout=30)
            print("  telegram %s: %s" % (chat, r.status_code))
        except Exception as e:
            print("  ERRO ao avisar: %s" % str(e)[:120])


def main():
    seco = "--dry" in sys.argv
    hoje = datetime.date.today()
    sab = proximo_sabado(hoje)
    rot = sab.strftime("%d/%m")
    print("Rolagem da resenha — hoje %s, próximo sábado %s"
          % (hoje.strftime("%d/%m/%Y"), sab.strftime("%d/%m/%Y")))

    ws = sheets().worksheet(ABA)
    itens = []
    for r in ws.get_all_records():
        if str(r.get("categoria", "")).strip().lower() != CATEGORIA.lower():
            continue
        nome = str(r.get("produto", "")).strip()
        itens.append({"nome": nome, "preco": nf(r.get("preco")),
                      "ativo": str(r.get("ativo", "")).strip().lower() == "sim",
                      "data": data_do_nome(nome, sab.year),
                      "crianca": "crian" in nome.lower()})

    alvo = "Resenha %s" % rot
    ja = [i for i in itens if i["nome"].lower() == alvo.lower() and i["ativo"]]
    if ja:
        print("já existe %r ativo a R$ %.2f — nada a fazer." % (alvo, ja[0]["preco"]))
        return 0

    # de onde copiar o valor: o evento mais recente que tem data no nome
    com_data = sorted([i for i in itens if i["data"] and not i["crianca"]],
                      key=lambda i: i["data"])
    if com_data:
        base = com_data[-1]
        valor, origem = base["preco"], base["nome"]
    else:
        ativos = [i for i in itens if i["ativo"] and not i["crianca"]]
        if ativos:
            valor, origem = ativos[0]["preco"], ativos[0]["nome"]
        else:
            valor, origem = VALOR_SOCORRO, "nenhum evento anterior"
    if valor <= 0:
        valor, origem = VALOR_SOCORRO, "valor anterior invalido"

    print("cria %r a R$ %.2f (valor copiado de: %s)" % (alvo, valor, origem))
    cmd = [PY, EVENTO, "--valor", "%.2f" % valor, "--data", rot]
    if seco:
        cmd.append("--dry")
    print("  $ %s" % " ".join(cmd[1:]))
    r = subprocess.run(cmd, cwd=BASE, capture_output=True, text=True)
    print(r.stdout.strip())
    if r.stderr.strip():
        print("STDERR: " + r.stderr.strip()[-500:])
    if r.returncode != 0:
        print("resenha_evento.py saiu com %d — NAO avisei no Telegram" % r.returncode)
        return 1
    if seco:
        print("\n(--dry: nada gravado, nao avisei)")
        return 0

    avisar(
        u"\U0001F356 <b>Resenha de %s</b>\n"
        u"O item <b>%s</b> já está no boteco a <b>R$ %s</b>, copiado de %s.\n\n"
        u"Se o rateio desta semana for outro, me manda o valor que eu troco. "
        u"Se tiver criança, me diz o valor dela também.\n\n"
        u"<i>O item fica no ar de qualquer jeito: em 12/12 o churrasco aconteceu sem item "
        u"nenhum e metade do pessoal não conseguiu lançar.</i>"
        % (sab.strftime("%d/%m"), alvo, ("%.2f" % valor).replace(".", ","), origem))
    return 0


if __name__ == "__main__":
    sys.exit(main())
