# -*- coding: utf-8 -*-
"""Fechamento do mês: congela quanto cada um devia no último dia e confere se foi
exatamente isso que passou para o dia 1º.

Por que existe: o saldo que vira o mês (`s_a` na aba Pagamentos) é escrito uma única vez
pela virada e depois nunca é comparado com nada. Se a virada errar, ou se alguém editar
um mês já fechado, a dívida muda de tamanho sem deixar rastro — o único lugar onde o
número de novembro ainda existia era a própria linha de novembro, que acabou de mudar.
Em 01/12/2026 a virada pulou os 8 isentos: três deles entraram em dezembro sem linha,
devendo boteco, e a cobrança sumiu. Ninguém descobriria sem conferir na mão.

Isto grava um retrato imutável do mês na aba `Fechamentos`: o que cada um devia no último
dia, o que tinha pago, o que ficou em aberto e o `s_a` que entrou no mês seguinte. Com o
retrato guardado, duas coisas passam a ser verificáveis para sempre:

  1. o que ficou no dia 31 é igual ao que passou para o dia 1º (coluna `diferenca`);
  2. mês fechado não muda mais — se o `devido` de novembro ficar diferente do congelado,
     alguém editou mês fechado, e o aviso sai no Telegram.

O `consumo` do retrato é recalculado do BarConsumo, não copiado da coluna `consumo` da
aba Pagamentos: o BarConsumo é a fonte da verdade (é o que o reconciliador usa). Quando
os dois discordam, o fechamento congela o valor real E aponta a diferença, porque essa
diferença é exatamente consumo que ninguém cobrou.

Pagamento que entra DEPOIS do fechamento não é erro: a cobrança de novembro paga em
dezembro conta como pagamento de dezembro (quem manda é a data do dinheiro), então sai
como informação. Só é problema se o pago DIMINUIR.

Nunca reescreve um retrato já gravado. Duas exceções, as duas seguras: preencher
`passou_s_a`/`diferenca` que ficaram em branco porque o mês seguinte ainda não existia, e
o `--refazer`, que é manual e mostra o que muda antes de gravar.

Ajuste deliberado na virada: ponha `[ajuste]` na obs da linha do mês NOVO, junto com a
razão. A conferência do carry passa a listar aquele atleta nos números em vez de apontá-lo
como erro — mesma convenção do auditoria_mes.py.

Uso:
  python fechamento_mes.py                   # fecha/confere o mês passado
  python fechamento_mes.py "NOV 2026"        # um mês específico
  python fechamento_mes.py --dry             # não grava e não avisa
  python fechamento_mes.py --quieto          # grava, mas não manda Telegram
  python fechamento_mes.py "NOV 2026" --refazer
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
import gspread
from gspread.utils import rowcol_to_a1

import pix_cobranca as PC

ABA = "Fechamentos"
HEADER = ["mes", "atleta", "s_a", "mensalidade", "multa_chu", "consumo", "devido",
          "pago", "saldo_final", "passou_s_a", "diferenca", "fechado_em", "obs"]
MESES3 = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
CENTAVO = 0.011             # tolerância de arredondamento
MARCA_AJUSTE = "[ajuste]"   # na obs do mês novo: correção deliberada, não erro
MULTA_VIRADA = 30.0         # igual ao virar_mes do pix_cobranca.py
ARQ_LOG = os.path.join(BASE, ".ultimo_fechamento.json")

FEITO = []      # o que este script gravou
PROBLEMA = []   # o que precisa de um humano
INFO = []       # números do fechamento


def nf(x):
    return PC._nf(x)


def chave(s):
    return str(s or "").strip().upper()


def brl(v):
    """-1234.5 -> '-R$ 1.234,50'. Número de dinheiro se lê com ponto de milhar."""
    s = "%0.2f" % abs(v)
    inteiro, dec = s.split(".")
    grupos = ""
    while len(inteiro) > 3:
        grupos = "." + inteiro[-3:] + grupos
        inteiro = inteiro[:-3]
    return "%sR$ %s%s,%s" % ("-" if v < -0.0001 else "", inteiro, grupos, dec)


def mes_de(d):
    return "%s %d" % (MESES3[d.month - 1], d.year)


def mes_passado(d):
    ano, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
    return "%s %d" % (MESES3[m - 1], ano)


def seguinte(mes3, ano):
    i = MESES3.index(mes3)
    return ("JAN", str(int(ano) + 1)) if i == 11 else (MESES3[i + 1], str(ano))


# ------------------------------------------------------------------ cálculo
def calcular(sh, mes, mes3, ano):
    """O retrato do mês, recalculado da planilha. Devolve (linhas, mes_seguinte)."""
    pg = sh.worksheet("Pagamentos").get_all_records()
    bc = sh.worksheet("BarConsumo").get_all_records()
    atl = sh.worksheet("Atletas").get_all_records()

    m3p, anop = seguinte(mes3, ano)
    mes_prox = "%s %s" % (m3p, anop)

    pref = "%s-%02d" % (ano, MESES3.index(mes3) + 1)
    cons = collections.defaultdict(float)
    for r in bc:
        if str(r.get("data", "")).startswith(pref):
            cons[chave(r.get("atleta"))] += nf(r.get("total"))

    prox = {chave(r.get("atleta")): r for r in pg if chave(r.get("mes")) == mes_prox}
    ativo = {chave(a.get("nome")): chave(a.get("ativo")) == "SIM" for a in atl}

    linhas = []
    for r in pg:
        if chave(r.get("mes")) != mes:
            continue
        nome = chave(r.get("atleta"))
        real = round(cons.get(nome, 0.0), 2)
        lanc = round(nf(r.get("consumo")), 2)
        if abs(real - lanc) > CENTAVO:
            PROBLEMA.append("%s: o boteco de %s soma %s e a linha dele cobra %s — "
                            "sobraram %s de consumo sem cobrança"
                            % (nome.title(), mes, brl(real), brl(lanc), brl(real - lanc)))
        devido = round(nf(r.get("s_a")) + nf(r.get("mensalidade"))
                       + nf(r.get("multa_chu")) + real, 2)
        pago = round(nf(r.get("valor_pago")), 2)
        pr = prox.get(nome)
        l = {"atleta": nome,
             "s_a": round(nf(r.get("s_a")), 2),
             "mensalidade": round(nf(r.get("mensalidade")), 2),
             "multa_chu": round(nf(r.get("multa_chu")), 2),
             "consumo": real,
             "devido": devido,
             "pago": pago,
             "saldo_final": round(devido - pago, 2),
             "passou_s_a": round(nf(pr.get("s_a")), 2) if pr else None,
             "diferenca": None,
             "ajustado": None,
             "obs": str(r.get("obs", "")).strip(),
             "obs_prox": str(pr.get("obs", "")).strip() if pr else "",
             "multa_prox": round(nf(pr.get("multa_chu")), 2) if pr else 0.0}
        linhas.append(l)
        if pr is None and ativo.get(nome) and l["saldo_final"] > CENTAVO:
            PROBLEMA.append("%s ficou devendo %s em %s e não tem linha em %s — essa "
                            "dívida não passou para o mês novo"
                            % (nome.title(), brl(l["saldo_final"]), mes, mes_prox))
    linhas.sort(key=lambda x: x["atleta"])
    return linhas, mes_prox


def conferir_carry(linhas, mes, mes_prox):
    """O que ficou no último dia tem de ser o que entrou como s_a no dia 1º."""
    for l in linhas:
        if l["passou_s_a"] is None:
            continue
        dif = round(l["passou_s_a"] - l["saldo_final"], 2)
        l["diferenca"] = dif
        if abs(dif) <= CENTAVO:
            continue
        # Correção deliberada do tesoureiro não é erro. Sem esta saída, todo acerto de
        # saldo na virada viraria alarme para sempre — e alarme falso recorrente mata a
        # confiança no aviso.
        if MARCA_AJUSTE in l["obs_prox"].lower():
            l["ajustado"] = dif
            INFO.append("%s: saldo ajustado à mão em %s na virada, com a razão na obs"
                        % (l["atleta"].title(), brl(dif)))
            continue
        # A multa de virada tem duas escritas possíveis, e a diferença entre elas é um
        # erro de R$ 30,00 por atleta: ou ela entra EMBUTIDA no s_a (convenção de até
        # outubro/2026), ou vai na coluna multa_chu (o que o virar_mes faz hoje). Fazer
        # as duas é cobrar a mesma multa duas vezes.
        if abs(dif - MULTA_VIRADA) <= CENTAVO and l["multa_prox"] <= CENTAVO:
            l["ajustado"] = dif
            INFO.append("%s: a multa de virada de %s entrou embutida no s_a de %s, em vez "
                        "da coluna multa_chu — convenção antiga, a cobrança está certa"
                        % (l["atleta"].title(), brl(MULTA_VIRADA), mes_prox))
            continue
        if abs(dif - MULTA_VIRADA) <= CENTAVO and l["multa_prox"] >= MULTA_VIRADA - CENTAVO:
            PROBLEMA.append("%s: a multa de virada de %s foi cobrada DUAS VEZES em %s — "
                            "embutida no s_a (%s em vez de %s) e outra vez na coluna "
                            "multa_chu" % (l["atleta"].title(), brl(MULTA_VIRADA), mes_prox,
                                           brl(l["passou_s_a"]), brl(l["saldo_final"])))
            continue
        if l["saldo_final"] < -CENTAVO and abs(l["passou_s_a"]) <= CENTAVO:
            l["ajustado"] = dif
            INFO.append("%s tinha %s de crédito em %s e entrou em %s com zero — a virada "
                        "antiga não levava crédito adiante (hoje leva)"
                        % (l["atleta"].title(), brl(-l["saldo_final"]), mes, mes_prox))
            continue
        PROBLEMA.append("%s fechou %s devendo %s e entrou em %s com %s — %s de diferença"
                        % (l["atleta"].title(), mes, brl(l["saldo_final"]), mes_prox,
                           brl(l["passou_s_a"]), brl(dif)))


# ------------------------------------------------------------------ gravação
def abrir_aba(sh, dry):
    try:
        return sh.worksheet(ABA)
    except gspread.WorksheetNotFound:
        if dry:
            print("  (--dry: a aba %s nao existe e eu nao vou criar)" % ABA)
            return None
        ws = sh.add_worksheet(title=ABA, rows=600, cols=len(HEADER))
        ws.append_row(HEADER, value_input_option="RAW")
        FEITO.append("criei a aba %s na planilha" % ABA)
        return ws


def _como_linha(mes, l, agora):
    d = {"mes": mes, "atleta": l["atleta"], "consumo": "%.2f" % l["consumo"],
         "s_a": "%.2f" % l["s_a"], "mensalidade": "%.2f" % l["mensalidade"],
         "multa_chu": "%.2f" % l["multa_chu"], "devido": "%.2f" % l["devido"],
         "pago": "%.2f" % l["pago"], "saldo_final": "%.2f" % l["saldo_final"],
         "passou_s_a": "" if l["passou_s_a"] is None else "%.2f" % l["passou_s_a"],
         "diferenca": "" if l["diferenca"] is None else "%.2f" % l["diferenca"],
         "fechado_em": agora, "obs": l["obs"][:150]}
    return [d.get(c, "") for c in HEADER]


def gravar(ws, mes, linhas, refazer, dry):
    """Congela o mês, ou confere o retrato já congelado contra a planilha de hoje."""
    vals = ws.get_all_values() if ws else []
    if not vals:
        hdr, ci = HEADER, {c: i for i, c in enumerate(HEADER)}
    else:
        hdr = [c.strip().lower() for c in vals[0]]
        ci = {c: i for i, c in enumerate(hdr)}
        faltam = [c for c in HEADER if c not in ci]
        if faltam:
            raise SystemExit("a aba %s está sem as colunas %s — conserte o cabeçalho "
                             "antes de rodar" % (ABA, ", ".join(faltam)))
    antigas = {}
    for i, r in enumerate(vals[1:], start=2):
        if len(r) > ci["mes"] and chave(r[ci["mes"]]) == mes:
            antigas[chave(r[ci["atleta"]])] = (i, r)
    agora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ---- primeira vez: congela
    if not antigas:
        FEITO.append("congelei o fechamento de %s: %d atletas, %s em aberto"
                     % (mes, len(linhas),
                        brl(sum(l["saldo_final"] for l in linhas if l["saldo_final"] > 0))))
        if not dry and ws:
            ws.append_rows([_como_linha(mes, l, agora) for l in linhas],
                           value_input_option="RAW")
        return

    # ---- já congelado: refaz sob pedido, ou confere
    if refazer:
        ups = []
        for l in linhas:
            if l["atleta"] not in antigas:
                continue
            i, r = antigas[l["atleta"]]
            FEITO.append("refiz %s em %s: devido %s -> %s, pago %s -> %s"
                         % (l["atleta"].title(), mes, brl(nf(r[ci["devido"]])),
                            brl(l["devido"]), brl(nf(r[ci["pago"]])), brl(l["pago"])))
            ups.append({"range": "%s:%s" % (rowcol_to_a1(i, 1),
                                            rowcol_to_a1(i, len(HEADER))),
                        "values": [_como_linha(mes, l, agora)]})
        novas = [_como_linha(mes, l, agora) for l in linhas if l["atleta"] not in antigas]
        if not dry and ws:
            if ups:
                ws.batch_update(ups, value_input_option="RAW")
            if novas:
                ws.append_rows(novas, value_input_option="RAW")
        return

    vistos, ups = set(), []
    for l in linhas:
        nome = l["atleta"]
        vistos.add(nome)
        if nome not in antigas:
            PROBLEMA.append("%s apareceu em %s DEPOIS do fechamento — o mês foi fechado "
                            "sem ele" % (nome.title(), mes))
            continue
        i, r = antigas[nome]
        dev0 = nf(r[ci["devido"]])
        pago0 = nf(r[ci["pago"]])
        if abs(dev0 - l["devido"]) > CENTAVO:
            PROBLEMA.append("%s: %s foi fechado com %s de dívida e a planilha hoje diz %s "
                            "— alguém editou mês fechado"
                            % (nome.title(), mes, brl(dev0), brl(l["devido"])))
        if l["pago"] - pago0 > CENTAVO:
            INFO.append("%s pagou %s de %s depois do fechamento"
                        % (nome.title(), brl(l["pago"] - pago0), mes))
        elif pago0 - l["pago"] > CENTAVO:
            PROBLEMA.append("%s: o pago de %s caiu de %s para %s depois do fechamento"
                            % (nome.title(), mes, brl(pago0), brl(l["pago"])))
        # o carry só existe depois que o mês seguinte nasce: preencher branco não é
        # reescrever retrato, é completá-lo.
        if not str(r[ci["passou_s_a"]]).strip() and l["passou_s_a"] is not None:
            ups.append({"range": "%s:%s" % (rowcol_to_a1(i, ci["passou_s_a"] + 1),
                                            rowcol_to_a1(i, ci["diferenca"] + 1)),
                        "values": [["%.2f" % l["passou_s_a"],
                                    "" if l["diferenca"] is None
                                    else "%.2f" % l["diferenca"]]]})
    for nome, (i, r) in sorted(antigas.items()):
        if nome not in vistos:
            PROBLEMA.append("%s estava no fechamento de %s (%s) e a linha dele desapareceu "
                            "da aba Pagamentos" % (nome.title(), mes,
                                                   brl(nf(r[ci["saldo_final"]]))))
    if ups:
        FEITO.append("completei o carry de %d atleta(s) no fechamento de %s" % (len(ups), mes))
        if not dry and ws:
            ws.batch_update(ups, value_input_option="RAW")


# ------------------------------------------------------------------ relatório
def numeros(mes, mes_prox, linhas):
    devido = sum(l["devido"] for l in linhas)
    pago = sum(l["pago"] for l in linhas)
    aberto = sum(l["saldo_final"] for l in linhas if l["saldo_final"] > CENTAVO)
    credito = -sum(l["saldo_final"] for l in linhas if l["saldo_final"] < -CENTAVO)
    devendo = sum(1 for l in linhas if l["saldo_final"] > CENTAVO)
    com = [l for l in linhas if l["passou_s_a"] is not None]
    passou = sum(l["passou_s_a"] for l in com)
    base = sum(l["saldo_final"] for l in com)
    # diferença de carry com explicação (ajuste marcado com [ajuste] na obs, multa de
    # virada embutida no s_a, crédito que a virada antiga não levava) entra na conta como
    # parcela conhecida, senão o total nunca mais bateria e o 🚨 ficaria aceso para sempre
    # por causa de coisa já entendida.
    ajuste = sum(l["ajustado"] for l in com if l["ajustado"])
    nomes_aj = [l["atleta"].title() for l in com if l["ajustado"]]

    L = ["no último dia: <b>%s</b> em aberto (%d de %d atletas devendo)"
         % (brl(aberto), devendo, len(linhas)),
         "o mês cobrou %s e recebeu %s" % (brl(devido), brl(pago))]
    if credito > CENTAVO:
        L.append("crédito de quem pagou adiantado: %s" % brl(credito))
    if nomes_aj:
        L.append("diferenças de carry já explicadas: %s (%s)"
                 % (brl(ajuste), ", ".join(nomes_aj)))
    if not com:
        L.append("%s ainda não existe na planilha — o carry eu confiro quando ele nascer"
                 % mes_prox)
    elif abs(passou - base - ajuste) <= CENTAVO:
        L.append("passou para %s: <b>%s</b> — bate com o que ficou%s ✅"
                 % (mes_prox, brl(passou), " (com as explicadas)" if nomes_aj else ""))
    else:
        L.append("passou para %s: <b>%s</b>, mas o mês fechou em %s — <b>%s de diferença</b> 🚨"
                 % (mes_prox, brl(passou), brl(base + ajuste),
                    brl(passou - base - ajuste)))
    if len(com) != len(linhas):
        L.append("%d atleta(s) de %s não têm linha em %s"
                 % (len(linhas) - len(com), mes, mes_prox))
    return L


def avisar(mes, mes_prox, linhas, dry, quieto=False):
    L = [u"📘 <b>Fechamento de %s</b>" % mes, "", u"📊 <b>Como fechou</b>"]
    L += ["• " + x for x in numeros(mes, mes_prox, linhas)]
    if FEITO:
        L += ["", u"🧊 <b>Gravei</b>"] + ["• " + x for x in FEITO]
    if PROBLEMA:
        L += ["", u"🚨 <b>Precisa de você</b>"] + ["• " + x for x in PROBLEMA]
    else:
        L += ["", u"✅ Nada fora do lugar."]
    if INFO:
        L += ["", u"ℹ️ <b>Também aconteceu</b>"] + ["• " + x for x in INFO]
    corpo = "\n".join(L)
    print("\n" + corpo.replace("<b>", "").replace("</b>", ""))
    if dry:
        print("\n(--dry: nao gravei e nao mandei Telegram)")
        return
    try:
        with io.open(ARQ_LOG, "w", encoding="utf-8") as f:
            json.dump({"mes": mes, "quando": datetime.datetime.now().isoformat(),
                       "feito": FEITO, "problema": PROBLEMA, "info": INFO,
                       "linhas": [{k: v for k, v in l.items() if k != "obs_prox"}
                                  for l in linhas]}, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print("  (nao gravei o log: %s)" % e)
    if quieto:
        # backfill de mês antigo grava o retrato mas não enche o Telegram de relatório
        # de um mês que já passou.
        print("\n(--quieto: gravei, mas nao mandei Telegram)")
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


def main():
    dry = "--dry" in sys.argv
    quieto = "--quieto" in sys.argv
    refazer = "--refazer" in sys.argv
    livres = [a for a in sys.argv[1:] if not a.startswith("--")]
    hoje = datetime.date.today()
    mes = (livres[0] if livres else mes_passado(hoje)).strip().upper()
    partes = mes.split()
    if len(partes) != 2 or partes[0] not in MESES3:
        raise SystemExit("mes invalido: %r (use por exemplo \"NOV 2026\")" % mes)
    mes3, ano = partes
    if mes == mes_de(hoje):
        print("  (%s e o mes corrente: o retrato ainda vai mudar ate o dia 1o)" % mes)

    sh = PC.sheets()
    print("Fechamento de %s%s%s" % (mes, "  (--dry)" if dry else "",
                                    "  (--refazer)" if refazer else ""))
    ws = abrir_aba(sh, dry)
    linhas, mes_prox = calcular(sh, mes, mes3, ano)
    if not linhas:
        raise SystemExit("nao achei nenhuma linha de %s na aba Pagamentos" % mes)
    conferir_carry(linhas, mes, mes_prox)
    gravar(ws, mes, linhas, refazer, dry)
    avisar(mes, mes_prox, linhas, dry, quieto)
    return 1 if PROBLEMA else 0


if __name__ == "__main__":
    sys.exit(main())
