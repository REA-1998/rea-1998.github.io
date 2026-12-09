# -*- coding: utf-8 -*-
"""Mantem o caixa do racha batendo com o banco — roda todo dia.

POR QUE ELE PRECISA DE VOCE
Nenhum sistema aqui ve o extrato do Itau. O caixa dos livros pode ser recalculado sozinho
todo dia, mas so o Mateus sabe o saldo de verdade. Entao o laco fecha com uma pessoa
dentro: a cada CONFERIR_CADA dias este script pede um numero no Telegram, e o Mateus
responde com `/caixa 1234,56`.

Isso e de proposito, e nao preguica de automatizar: a conciliacao que nao encosta no banco
e exatamente o erro que criou os R$ 4.490,94 de furo descoberto em 09/12/2026 — a corrente
de saldos fechava ao centavo entre janeiro e julho e estava errada o tempo inteiro, porque
cada saldo_anterior era copia do fechamento anterior e nunca de um extrato.

O QUE ELE OLHA
1. Saldo informado HOJE diferente do caixa dos livros -> 🚨, e a diferenca e exata:
   nenhum movimento aconteceu entre a leitura do banco e a conta.
2. Saldo informado velho -> relata quanto os livros andaram desde entao. NAO e alarme:
   mensalidade entrando e despesa saindo fazem o caixa mudar legitimamente. A aba
   Movimentos so guarda o mes da despesa, sem dia, por isso nao da para provar o
   intervalo — e o script nao finge que da.
3. Passou de CONFERIR_CADA dias sem conferencia -> pede o numero.
4. Caixa negativo ou abaixo de PISO -> avisa, porque compra de boteco e aluguel vencem
   todo mes e o racha nao tem limite.
"""
import os
import io
import sys
import json
import datetime

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import caixa as K

CONFERIR_CADA = 7          # dias sem conferencia antes de pedir o numero
PISO = 500.00              # abaixo disso avisa: aluguel de 1.200 vence todo dia 1o
REPETIR_APOS = 20 * 3600   # nao repetir o mesmo aviso no mesmo dia
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ultima_ronda_caixa.json")

PROBLEMA = []
INFO = []


def _ja_avisei(corpo):
    try:
        with io.open(LOG, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return False
    if d.get("corpo") != corpo:
        return False
    try:
        quando = datetime.datetime.fromisoformat(d.get("quando", ""))
    except ValueError:
        return False
    return (datetime.datetime.now() - quando).total_seconds() < REPETIR_APOS


def _marcar(corpo):
    try:
        with io.open(LOG, "w", encoding="utf-8") as f:
            json.dump({"corpo": corpo, "quando": datetime.datetime.now().isoformat()},
                      f, ensure_ascii=False)
    except Exception as e:
        print("  (nao consegui gravar %s: %s)" % (LOG, str(e)[:80]))


def conferir(sh, hoje):
    cx, partes, ignoradas = K.calcular(sh)
    print("caixa pelos livros: %s" % K.brl(cx))
    for x in ignoradas:
        PROBLEMA.append(u"linha do Pagamentos com mês ilegível ficou fora da conta do "
                        u"caixa: %s" % x)

    if cx < -K.CENTAVO:
        PROBLEMA.append(u"o caixa está NEGATIVO em %s" % K.brl(-cx))
    elif cx < PISO:
        INFO.append(u"o caixa está em %s, abaixo do piso de %s — o aluguel de R$ 1.200,00 "
                    u"vence todo dia 1º" % (K.brl(cx), K.brl(PISO)))

    ult = K.ultimo_informado(sh)
    if not ult:
        PROBLEMA.append(u"nunca ninguém informou o saldo do banco — me manda "
                        u"<code>/caixa &lt;saldo do Itaú&gt;</code> que eu começo a conferir")
        return cx

    banco = K.nf(ult.get("saldo_banco"))
    try:
        quando = datetime.date.fromisoformat(str(ult.get("data", "")).strip())
    except ValueError:
        PROBLEMA.append(u"a última linha da aba Conciliacao tem data ilegível (%s)"
                        % ult.get("data"))
        return cx
    dias = (hoje - quando).days
    dif = round(cx - banco, 2)

    if dias == 0:
        if abs(dif) <= K.CENTAVO:
            print("bate com o banco informado hoje.")
        else:
            PROBLEMA.append(
                u"o saldo do Itaú informado HOJE é %s e os livros dizem %s — %s de "
                u"diferença, e hoje a comparação é exata (nada aconteceu entre a leitura "
                u"do banco e esta conta)" % (K.brl(banco), K.brl(cx), K.brl(dif)))
        return cx

    if dias >= CONFERIR_CADA:
        PROBLEMA.append(
            u"faz %d dias que o saldo do banco não é conferido (a última foi %s em %s). "
            u"Os livros dizem %s agora. Me manda <code>/caixa &lt;saldo do Itaú&gt;</code>"
            % (dias, K.brl(banco), quando.strftime("%d/%m"), K.brl(cx)))
    else:
        INFO.append(u"desde a conferência de %s (%s) os livros andaram %s e estão em %s"
                    % (quando.strftime("%d/%m"), K.brl(banco),
                       ("+" if dif >= 0 else "") + K.brl(dif), K.brl(cx)))
    return cx


def avisar(quieto):
    if not PROBLEMA and not INFO:
        print("\nNada a relatar: o caixa bate.")
        return
    L = []
    if PROBLEMA:
        L += [u"🚨 <b>Caixa do racha — preciso de você</b>"] + ["• " + x for x in PROBLEMA]
    if INFO:
        if L:
            L.append("")
        L += [u"ℹ️ <b>Caixa do racha — para você saber</b>"] + ["• " + x for x in INFO]
    corpo = "\n".join(L)
    print("\n" + corpo.replace("<b>", "").replace("</b>", "")
          .replace("<code>", "").replace("</code>", ""))
    if quieto:
        print("\n(--quieto: nao mandei Telegram)")
        return
    if not PROBLEMA:
        print("\n(so informacao, sem problema: nao mandei Telegram)")
        return
    if _ja_avisei(corpo):
        print("  (mesmo aviso ja mandado hoje — nao repeti)")
        return
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    destinos = [x.strip() for x in str(os.environ.get("TELEGRAM_ALLOWED_ID", ""))
                .replace(";", ",").split(",") if x.strip()]
    if not token or not destinos:
        print("  (sem TELEGRAM_BOT_TOKEN/TELEGRAM_ALLOWED_ID — nao avisei)")
        return
    for chat in destinos:
        try:
            r = requests.post("https://api.telegram.org/bot%s/sendMessage" % token,
                              json={"chat_id": chat, "text": corpo, "parse_mode": "HTML",
                                    "disable_web_page_preview": True}, timeout=30)
            print("  telegram %s: %s" % (chat, r.status_code))
        except Exception as e:
            print("  ERRO ao avisar no Telegram: %s" % str(e)[:120])
    _marcar(corpo)


def main():
    quieto = "--quieto" in sys.argv or "--dry" in sys.argv
    hoje = datetime.date.today()
    print("Ronda do caixa — %s" % hoje.strftime("%d/%m/%Y"))
    sh = K.sheets()
    conferir(sh, hoje)
    avisar(quieto)
    return 1 if PROBLEMA else 0


if __name__ == "__main__":
    sys.exit(main())
