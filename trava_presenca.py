# -*- coding: utf-8 -*-
"""Desfaz a presença de quem está devendo acima do limite, e avisa no Telegram.

Por que existe: a trava do site é só JavaScript, com os dados embutidos na hora em que a
página foi gerada. Uma aba aberta desde ontem, ou uma chamada direta na URL do Apps
Script, passa por cima dela sem esforço. Foi assim que o Pagode confirmou presença
devendo R$33,20 de boteco, que a trava do site já pegava (Mateus, 06/12/2026).

Isto roda no servidor, lê a dívida da planilha e o RSVP do Apps Script, e devolve para
"Não vou" quem passou. Só desfaz: nunca confirma presença de ninguém, nunca cobra, nunca
mexe na planilha financeira. Quem pagar volta a poder confirmar na hora.

Só age com a lista ABERTA. Depois das 13h do sábado (presenca_auto.py fecha a lista e
os times são montados) aquele sábado é história: quem estourar o limite durante o dia
é bloqueado no próximo racha, não no que já jogou (Mateus, 19/12/2026).

Limite em TRAVA_PRESENCA no .env (padrão 90). A conta é o saldo em aberto do mês, o mesmo
número da aba 💰 Financeiro do site.

Uso:
    python trava_presenca.py           # desfaz e avisa
    python trava_presenca.py --dry     # só mostra quem cairia
"""
import os
import sys
import time
import json
import datetime

from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))

import requests

import presenca_auto as PA
import gerar_painel_sheets as S

LIMITE = float(os.environ.get("TRAVA_PRESENCA", "90"))


def _liberados():
    """{NOME} com liberacao manual ainda valida, gravada pelo bot no presenca add."""
    ARQ = os.path.join(BASE, ".liberados_presenca.json")
    try:
        with open(ARQ, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return set()
    # a regra de validade mora em conta.py, para o bot e esta rotina nao discordarem
    import conta as C
    return {str(n).upper() for n, q in (d or {}).items() if C.liberacao_vale(q)}


def devedores():
    """{Nome: saldo} de quem deve ACIMA do limite.

    Isento de mensalidade entra quando deve boteco - a isencao e da mensalidade, nao do
    consumo. Ate 07/12/2026 todo isento vinha com saldo 0 daqui (b732568)."""
    T = S.carregar()
    return {x["nome"]: x["saldo"] for x in S.dados_financeiro(T) if x["saldo"] > LIMITE}


def avisar(texto):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    destinos = [x.strip() for x in str(os.environ.get("TELEGRAM_ALLOWED_ID", ""))
                .replace(";", ",").split(",") if x.strip()]
    if not token or not destinos:
        print("  (sem TELEGRAM_BOT_TOKEN/TELEGRAM_ALLOWED_ID - nao avisei)")
        return
    for chat in destinos:
        try:
            r = requests.post("https://api.telegram.org/bot%s/sendMessage" % token,
                              json={"chat_id": chat, "text": texto, "parse_mode": "HTML",
                                    "disable_web_page_preview": True}, timeout=30)
            print("  telegram %s: %s" % (chat, r.status_code))
        except Exception as e:
            print("  ERRO ao avisar: %s" % str(e)[:140])


def main():
    dry = "--dry" in sys.argv
    lista = PA._chamar({"action": "list"})
    if not lista.get("ok"):
        print("Apps Script respondeu sem ok:", lista)
        return 1
    # Depois das 13h do sabado a lista esta fechada e os times montados: aquele
    # sabado virou historia e nao se mexe mais nele. Quem estourou o limite durante
    # o dia (tipicamente o boteco da noite) e' bloqueado no PROXIMO, que e o que a
    # trava faz sozinha quando o Apps Script virar para o sabado seguinte.
    import conta as C
    fechada = C.lista_fechada(lista.get("sabado"))
    if fechada is None:
        avisar(u"\u26A0\uFE0F <b>Trava de presen\u00e7a parada</b>\nN\u00e3o consegui "
               u"ler a data do s\u00e1bado (%s), ent\u00e3o n\u00e3o mexi em "
               u"ningu\u00e9m. Me avise." % (lista.get("sabado"),))
        print("sabado ilegivel (%r) - nao mexo" % (lista.get("sabado"),))
        return 1
    if fechada:
        print("Sabado %s - lista FECHADA (13h). Nao mexo: divida bloqueia o proximo."
              % lista.get("sabado"))
        return 0

    vou = [str(n).strip().title() for n in (lista.get("vou") or [])]
    deve = devedores()
    # quem o tesoureiro incluiu na mao fica de fora: ele pode ter recebido em
    # dinheiro antes de lancar. A liberacao vale por UM racha (conta.liberacao_vale)
    # e e gravada pelo bot no "presenca add".
    livres = _liberados()
    alvos = [(n, deve[n]) for n in vou
             if n in deve and n.upper() not in livres]
    poupados = [n for n in vou if n in deve and n.upper() in livres]

    print("Sabado %s - %d confirmados, limite R$ %.2f" % (lista.get("sabado"), len(vou), LIMITE))
    if poupados:
        print("  liberados pelo tesoureiro (nao mexo): %s" % ", ".join(poupados))
    if not alvos:
        print("Ninguem confirmado acima do limite. Nada a fazer.")
        return 0
    for n, v in sorted(alvos, key=lambda x: -x[1]):
        print("  %-13s R$ %8.2f" % (n, v))
    if dry:
        print("(--dry: nada gravado)")
        return 0

    ok, erro = [], []
    for n, v in sorted(alvos, key=lambda x: -x[1]):
        try:
            r = PA._chamar({"action": "rsvp", "atleta": n, "resposta": "Não vou"})
            (ok if r.get("ok") else erro).append((n, v))
        except RuntimeError as e:
            erro.append((n, v))
            print("  falhou em %s: %s" % (n, e))
        time.sleep(PA.PAUSA)

    L = [u"\U0001F512 <b>Presen\u00e7a travada por d\u00edvida</b>",
         u"Limite: acima de R$ %.2f em aberto." % LIMITE]
    if ok:
        L.append("")
        L.append(u"Voltaram para <b>N\u00e3o vou</b>:")
        for n, v in ok:
            L.append(u"  \u2022 %s \u2014 R$ %.2f" % (n, v))
        L.append("")
        L.append(u"<i>Eles voltam a poder confirmar assim que o Pix cair. Se algum pagou em "
                 u"dinheiro, lance o pagamento e me chame que eu libero.</i>")
    if erro:
        L.append("")
        L.append(u"\u26A0\uFE0F <b>N\u00e3o consegui desfazer</b> (continuam confirmados):")
        for n, v in erro:
            L.append(u"  \u2022 %s \u2014 R$ %.2f" % (n, v))
    avisar("\n".join(L))
    print("\ndesfeitas: %d | falhas: %d" % (len(ok), len(erro)))
    return 1 if erro else 0


if __name__ == "__main__":
    sys.exit(main())
