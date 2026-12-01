# -*- coding: utf-8 -*-
"""Auditoria da virada do mês: recalcula, corrige o que dá para corrigir sozinho e conta
no Telegram o que fez e o que achou de errado.

Existe porque a virada falhava em silêncio. Em 01/12/2026 `virar_mes()` pulou os 8 isentos
e três deles (Fábio, Mateus, Alexandre) viraram o mês devendo boteco sem linha nenhuma:
sumiram da aba Pagar, o consumo novo não teria onde entrar e a cobrança de novembro ficou
de pé. Ninguém descobriria sem olhar a planilha na mão. Agora, todo dia 1º, isto roda, cria
o que falta e manda o relatório.

Conserta sozinho só o que é seguro e tem uma resposta certa: criar linha de atleta ativo que
ficou sem ela. Todo o resto é relatado, nunca mexido — valor errado em mês fechado pode ser
decisão do tesoureiro, e sobrescrever seria pior que avisar.

Ajuste deliberado: ponha `[ajuste]` na obs da linha em Pagamentos junto com a razão. A
conferência de s_a passa a listar aquela linha nos números, em vez de apontá-la como erro.

Uso:
  python auditoria_mes.py                 # mês atual
  python auditoria_mes.py "DEZ 2026"      # um mês específico
  python auditoria_mes.py --dry           # não grava nada e não manda Telegram
"""
import os
import io
import sys
import json
import datetime
import collections

from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))

import requests

import pix_cobranca as PC

MESES3 = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
CENTAVO = 0.011          # tolerância de arredondamento ao comparar saldos
MARCA_AJUSTE = "[ajuste]"  # na obs da linha: correção deliberada, não erro a apontar
ARQ_LOG = os.path.join(BASE, ".ultima_auditoria.json")

FEITO = []               # o que o script mudou
PROBLEMA = []            # o que precisa de um humano
INFO = []                # números do fechamento


def nf(x):
    return PC._nf(x)


def mes_de(d):
    return "%s %d" % (MESES3[d.month - 1], d.year)


def chave(s):
    return str(s or "").strip().upper()


def ordem(mes):
    """"NOV 2026" -> 24314, para comparar meses sem depender da string."""
    try:
        m3, ano = chave(mes).split()
        return int(ano) * 12 + MESES3.index(m3)
    except (ValueError, IndexError):
        return None


# ----------------------------------------------------------------- conferências
def conferir(sh, mes, mes3, ano):
    pg = sh.worksheet("Pagamentos").get_all_records()
    atl = sh.worksheet("Atletas").get_all_records()

    m3_ant, ano_ant = PC._mes_anterior(mes3, ano)
    mes_ant = "%s %s" % (m3_ant, ano_ant)

    do_mes = [r for r in pg if chave(r.get("mes")) == mes.upper()]
    do_ant = [r for r in pg if chave(r.get("mes")) == mes_ant.upper()]

    def devido(r):
        return (nf(r.get("s_a")) + nf(r.get("mensalidade")) + nf(r.get("multa_chu"))
                + nf(r.get("consumo")))

    # --- 1. duplicata no mês
    cont = collections.Counter(chave(r.get("atleta")) for r in do_mes)
    for nome, n in sorted(cont.items()):
        if n > 1:
            PROBLEMA.append("%s tem %d linhas em %s — cobrança dobrada" % (nome.title(), n, mes))

    # --- 2. s_a tem de bater com o que sobrou do mês anterior
    saldo_ant = {chave(r.get("atleta")): round(devido(r) - nf(r.get("valor_pago")), 2)
                 for r in do_ant}
    for r in do_mes:
        nome = chave(r.get("atleta"))
        if nome not in saldo_ant:
            continue
        esperado, veio = saldo_ant[nome], round(nf(r.get("s_a")), 2)
        if abs(esperado - veio) <= CENTAVO:
            continue
        # Correção deliberada do tesoureiro não é erro. Sem esta saída, todo ajuste de saldo
        # vira alarme permanente — e alarme falso recorrente mata a confiança no aviso.
        if MARCA_AJUSTE in str(r.get("obs", "")).lower():
            INFO.append("%s: s_a de %s ajustado à mão em %+.2f, com a razão na obs"
                        % (nome.title(), mes, veio - esperado))
            continue
        PROBLEMA.append("%s: s_a de %s está %.2f, mas %s fechou em %.2f (diferença %+.2f)"
                        % (nome.title(), mes, veio, mes_ant, esperado, veio - esperado))

    # --- 3. mensalidade e multa coerentes com a isenção
    isento = {chave(a.get("nome")): chave(a.get("isento_mensalidade")) == "SIM" for a in atl}
    ativo = {chave(a.get("nome")): chave(a.get("ativo")) == "SIM" for a in atl}
    for r in do_mes:
        nome = chave(r.get("atleta"))
        m, mu = nf(r.get("mensalidade")), nf(r.get("multa_chu"))
        if isento.get(nome) and m > CENTAVO:
            PROBLEMA.append("%s é isento mas está com mensalidade de %.2f em %s"
                            % (nome.title(), m, mes))
        if isento.get(nome) and mu > CENTAVO:
            PROBLEMA.append("%s é isento mas levou multa de virada de %.2f em %s"
                            % (nome.title(), mu, mes))
        if nome in isento and not isento[nome] and abs(m - float(PC.MENSALIDADE)) > CENTAVO:
            PROBLEMA.append("%s está com mensalidade de %.2f em %s (o padrão é %.2f)"
                            % (nome.title(), m, mes, float(PC.MENSALIDADE)))
        if nome in ativo and not ativo[nome] and devido(r) - nf(r.get("valor_pago")) > CENTAVO:
            PROBLEMA.append("%s saiu do racha mas tem %.2f em aberto em %s"
                            % (nome.title(), devido(r) - nf(r.get("valor_pago")), mes))

    # --- 4. consumo no boteco sem linha no mês
    tem_linha = {chave(r.get("atleta")) for r in do_mes}
    pref = "%d-%02d" % (int(ano), MESES3.index(mes3) + 1)
    consumo = collections.defaultdict(float)
    for r in sh.worksheet("BarConsumo").get_all_records():
        if str(r.get("data", "")).startswith(pref):
            consumo[chave(r.get("atleta"))] += nf(r.get("total"))
    for nome, v in sorted(consumo.items()):
        if v > CENTAVO and nome not in tem_linha:
            PROBLEMA.append("%s consumiu %.2f no boteco em %s e não tem linha no mês — "
                            "não consigo cobrar" % (nome.title(), v, mes))

    # --- 5. cobrança Pix ativa de mês anterior
    velhas = collections.defaultdict(float)
    for r in sh.worksheet("PixCobrancas").get_all_records():
        if chave(r.get("status")) != "ATIVA":
            continue
        m = chave(r.get("mes"))
        o_m, o_mes = ordem(m), ordem(mes)
        if o_m is not None and o_mes is not None and o_m < o_mes:
            velhas[(chave(r.get("atleta")), m)] += nf(r.get("valor"))
    for (nome, m), v in sorted(velhas.items()):
        PROBLEMA.append("%s tem cobrança Pix ATIVA de %s (R$ %.2f) — o reconciliador cancela "
                        "sozinho se ele já tiver linha em %s" % (nome.title(), m, v, mes))

    # --- 6. números do fechamento
    dev_a = sum(devido(r) for r in do_ant)
    pag_a = sum(nf(r.get("valor_pago")) for r in do_ant)
    INFO.append("%s fechou: devido R$ %.2f, pago R$ %.2f, em aberto R$ %.2f"
                % (mes_ant, dev_a, pag_a, dev_a - pag_a))
    INFO.append("%s abre com %d linhas e R$ %.2f a receber (saldo anterior + mensalidade)"
                % (mes, len(do_mes), sum(devido(r) for r in do_mes)))
    ativos = sum(1 for n, v in ativo.items() if v)
    if len(do_mes) != ativos:
        PROBLEMA.append("%s tem %d linhas para %d atletas ativos" % (mes, len(do_mes), ativos))


# ----------------------------------------------------------------- Telegram
def avisar(mes, dry):
    linhas = ["📋 <b>Auditoria da virada — %s</b>" % mes]
    if FEITO:
        linhas += ["", "🔧 <b>Corrigi</b>"] + ["• " + x for x in FEITO]
    if PROBLEMA:
        linhas += ["", "🚨 <b>Precisa de você</b>"] + ["• " + x for x in PROBLEMA]
    else:
        linhas += ["", "✅ Nenhum erro encontrado."]
    if INFO:
        linhas += ["", "📊 <b>Números</b>"] + ["• " + x for x in INFO]
    corpo = "\n".join(linhas)
    print("\n" + corpo.replace("<b>", "").replace("</b>", ""))
    if dry:
        print("\n(--dry: nao mandei no Telegram)")
        return
    try:
        with io.open(ARQ_LOG, "w", encoding="utf-8") as f:
            json.dump({"mes": mes, "quando": datetime.datetime.now().isoformat(),
                       "feito": FEITO, "problema": PROBLEMA, "info": INFO}, f,
                      ensure_ascii=False, indent=1)
    except Exception as e:
        print("  (nao gravei o log: %s)" % e)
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


def main():
    dry = "--dry" in sys.argv
    livres = [a for a in sys.argv[1:] if not a.startswith("--")]
    hoje = datetime.date.today()
    mes = livres[0].strip().upper() if livres else mes_de(hoje)
    mes3, ano = mes.split()
    if mes3 not in MESES3:
        raise SystemExit("mes invalido: %r (use por exemplo \"DEZ 2026\")" % mes)

    sh = PC.sheets()
    print("Auditoria de %s%s" % (mes, "  (--dry)" if dry else ""))

    # a única correção automática: criar linha de atleta ativo que ficou sem ela
    if dry:
        pg = sh.worksheet("Pagamentos").get_all_records()
        ja = {chave(r.get("atleta")) for r in pg if chave(r.get("mes")) == mes}
        faltam = [chave(a.get("nome")) for a in sh.worksheet("Atletas").get_all_records()
                  if chave(a.get("ativo")) == "SIM" and chave(a.get("nome")) not in ja]
        if faltam:
            FEITO.append("criaria linha em %s para: %s"
                         % (mes, ", ".join(n.title() for n in sorted(faltam))))
    elif mes != mes_de(hoje):
        print("  (%s nao e o mes corrente — nao vou criar linha nele, so conferir)" % mes)
    else:
        novas = PC.virar_mes(sh, mes, mes3, ano)
        if novas:
            nomes = sorted(str(n[1]).title() for n in novas)
            FEITO.append("criei %d linha(s) em %s que faltavam: %s"
                         % (len(novas), mes, ", ".join(nomes)))

    conferir(sh, mes, mes3, ano)
    avisar(mes, dry)
    return 1 if PROBLEMA else 0


if __name__ == "__main__":
    sys.exit(main())
