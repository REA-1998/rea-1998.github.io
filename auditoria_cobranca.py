# -*- coding: utf-8 -*-
"""Ronda diária contra dívida que ninguém está cobrando.

Por que existe: já apareceram cinco maneiras diferentes de uma dívida ficar sem cobrança,
e nenhuma delas dava erro em lugar nenhum — todas foram descobertas por acaso, olhando a
planilha na mão:

  1. a virada do mês pulou os isentos e três deles entraram no mês sem linha; o consumo
     novo não tinha onde entrar (01/12/2026);
  2. o lançamento no boteco escreve em três lugares e não é atômico: a cota do Google
     estourou no meio e ficou consumo registrado sem cobrança (21/10/2026);
  3. a tela do site e a trava de presença mostravam R$ 0,00 para todo isento de
     mensalidade, porque a função do painel nem lia a linha dele: Fábio, Lucas, Alexandre
     e o próprio Mateus carregavam boteco invisível (07/12/2026);
  4. o QR de Pix continuou válido com o valor velho depois da dívida mudar (19/10/2026);
  5. o churrasco foi pago e o rateio não foi lançado: em 05/12/2026 a resenha custou
     R$ 186,33 e, três dias depois, 1 dos 11 tinha lançado.

Cada um desses furos tem agora uma pergunta objetiva aqui dentro, e a ronda roda todo dia.
Não conserta nada — só olha e avisa no Telegram. O que conserta sozinho é o
reconciliar_cobrancas.py, de 15 em 15 minutos; se um problema dele ainda estiver de pé na
hora desta ronda, é porque ele não está dando conta e alguém precisa olhar.

Dedup de 6h no Telegram: problema que persiste não repete aviso a cada dia... repete, sim,
mas uma vez por dia, que é a frequência desta ronda.

Uso:
  python auditoria_cobranca.py            # confere e avisa
  python auditoria_cobranca.py --quieto   # só imprime, não manda Telegram
"""
import os
import io
import re
import sys
import json
import time
import hashlib
import datetime
import collections

from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))
sys.path.insert(0, BASE)

import requests

import conta as C
import gerar_painel_sheets as S

MESES3 = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
CENTAVO = 0.011
FOLGA_TELA = 0.05        # diferença de centavos entre tela e planilha não é notícia
MIN_PIX = 1.00           # abaixo disso não vale um Pix (igual ao reconciliador)
FRESCO = 40 * 60         # segundos: consumo novíssimo ainda não passou pelo reconciliador
MARCA_AJUSTE = "[ajuste]"
MULTA_VIRADA = 30.0      # igual ao virar_mes do pix_cobranca.py
RATEIO_MIN = 0.5         # o racha pode absorver parte da resenha; metade já é suspeito
EVENTO_DIAS = 2          # evento aberto no boteco por mais de 2 dias pede conferência
ARQ_ALERTA = os.path.join(BASE, ".ultima_ronda_cobranca.json")
REPETIR_APOS = 6 * 3600

PROBLEMA = []
INFO = []


def nf(x):
    return C.nf(x)


def chave(s):
    return str(s or "").strip().upper()


def brl(v):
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


# ------------------------------------------------------------------ conferências
def conferir(T, hoje):
    mes = mes_de(hoje)
    mes_ant = mes_passado(hoje)
    ini_mes = hoje.replace(day=1)
    agora = datetime.datetime.now()
    limite = float(os.environ.get("TRAVA_PRESENCA", "90"))

    pg = [r for r in T["Pagamentos"] if chave(r.get("mes")) == mes]
    linha = {chave(r.get("atleta")): r for r in pg}
    atl = T["Atletas"]
    ativo = {chave(a.get("nome")): chave(a.get("ativo")) == "SIM" for a in atl}
    isento = {chave(a.get("nome")): chave(a.get("isento_mensalidade")) == "SIM" for a in atl}

    # consumo do mês pelo BarConsumo, que é a fonte da verdade
    cons, ultimo = collections.defaultdict(float), {}
    for r in T.get("BarConsumo") or []:
        d = C.ts(r.get("data"))
        if d is None or d.date() < ini_mes:
            continue
        n = chave(r.get("atleta"))
        cons[n] += nf(r.get("total"))
        q = C.ts(r.get("registrado_em")) or d
        if n not in ultimo or q > ultimo[n]:
            ultimo[n] = q

    # --- 1. consumo lançado no boteco que a linha do mês não está cobrando
    for nome, v in sorted(cons.items()):
        r = linha.get(nome)
        if r is None:
            if v > CENTAVO:
                PROBLEMA.append("%s consumiu %s no boteco em %s e NÃO TEM LINHA no mês — "
                                "não há como cobrar dele" % (nome.title(), brl(v), mes))
            continue
        dif = round(v - nf(r.get("consumo")), 2)
        if abs(dif) > CENTAVO:
            PROBLEMA.append("%s: o boteco soma %s e a linha de %s cobra %s — %s fora da "
                            "cobrança (o reconciliador devia ter acertado isso em 15 min)"
                            % (nome.title(), brl(v), mes, brl(nf(r.get("consumo"))), brl(dif)))

    # --- 2. atleta ativo sem linha no mês
    faltam = [n for n, a in ativo.items() if a and n not in linha]
    if faltam:
        PROBLEMA.append("sem linha em %s: %s — mensalidade e consumo deles não têm onde "
                        "entrar" % (mes, ", ".join(sorted(n.title() for n in faltam))))

    # --- 3. a tela não pode esconder dívida
    # Compara o saldo que o site/trava mostra com o bruto da planilha
    # (s_a + mensalidade + multa + consumo - pago), que é a mesma conta da virada e da
    # cobrança. A conferência é de propósito de UM LADO SÓ: tela menor que o bruto é
    # dívida escondida, e foi o bug de 07/12/2026. Tela MAIOR é normal e legítimo —
    # consumo lançado depois do Pix fica em aberto mesmo com a conta do mês paga.
    fin = {chave(x["nome"]): x for x in S.dados_financeiro(T)}
    trava = {chave(k): v for k, v in S.devedores_acima(T).items()}
    for nome, r in sorted(linha.items()):
        bruto = round(nf(r.get("s_a")) + nf(r.get("mensalidade")) + nf(r.get("multa_chu"))
                      + cons.get(nome, 0.0) - nf(r.get("valor_pago")), 2)
        tela = fin.get(nome)
        if tela is None:
            if bruto > CENTAVO and ativo.get(nome):
                PROBLEMA.append("%s deve %s e não aparece na aba Pagar do site"
                                % (nome.title(), brl(bruto)))
            continue
        if bruto - nf(tela["saldo"]) > FOLGA_TELA:
            PROBLEMA.append("%s: a planilha diz que ele deve %s e o site mostra %s (%s) — "
                            "a tela está escondendo dívida"
                            % (nome.title(), brl(bruto), brl(nf(tela["saldo"])),
                               tela["situacao"]))
        if bruto > limite + CENTAVO and nome not in trava:
            PROBLEMA.append("%s deve %s, acima do limite de %s, e NÃO está na trava de "
                            "presença" % (nome.title(), brl(bruto), brl(limite)))
        if isento.get(nome) and bruto > CENTAVO:
            INFO.append("%s é isento de mensalidade e deve %s de boteco"
                        % (nome.title(), brl(bruto)))

    # --- 4. dívida sem cobrança Pix no valor certo
    pix = T.get("PixCobrancas") or []
    ativas = collections.defaultdict(list)
    for p in pix:
        if chave(p.get("status")) != "ATIVA":
            continue
        ativas[(chave(p.get("atleta")), chave(p.get("mes")))].append(p)
    for nome, r in sorted(linha.items()):
        tela = fin.get(nome)
        if tela is None:
            continue
        devido = round(nf(tela["saldo"]), 2)
        if devido < MIN_PIX:
            continue
        minhas = ativas.get((nome, mes), [])
        if any(abs(nf(p.get("valor")) - devido) < 0.01 for p in minhas):
            continue
        # consumo de agorinha: o reconciliador roda de 15 em 15 min e ainda vai pegar
        u = ultimo.get(nome)
        if u is not None and (agora - u).total_seconds() < FRESCO:
            continue
        if minhas:
            PROBLEMA.append("%s deve %s e a cobrança ativa dele é de %s — QR com valor "
                            "errado" % (nome.title(), brl(devido),
                                        ", ".join(brl(nf(p.get("valor"))) for p in minhas)))
        else:
            PROBLEMA.append("%s deve %s em %s e NÃO TEM cobrança Pix nenhuma"
                            % (nome.title(), brl(devido), mes))
    for (nome, m), ps in sorted(ativas.items()):
        if m and m != mes:
            PROBLEMA.append("%s tem cobrança Pix ATIVA de %s (%s) — mês anterior, o valor "
                            "está errado por construção"
                            % (nome.title(), m, brl(sum(nf(p.get("valor")) for p in ps))))

    # --- 5. evento (resenha/churrasco) pago e não rateado
    conferir_evento(T, hoje, mes)

    # --- 6. o que o mês passado congelou é o que este mês está cobrando
    conferir_fechamento(T, mes, mes_ant, linha)


def conferir_evento(T, hoje, mes):
    """O churrasco é a despesa mais fácil de ficar sem rateio: o dinheiro sai de uma vez e
    o lançamento é um por pessoa, na mão. Aqui a pergunta é a mais simples possível —
    quanto saiu de despesa de resenha no mês e quanto voltou de rateio no boteco."""
    pref = "%d-%02d" % (hoje.year, hoje.month)
    gasto = 0.0
    for r in T.get("Movimentos") or []:
        if chave(r.get("mes")) != mes or chave(r.get("tipo")) != "DESPESA":
            continue
        d = str(r.get("descricao", "")).lower()
        # a linha de crédito de quem cozinhou não é gasto a ratear: ela JÁ é o rateio
        # devolvido em consumo. Somá-la inflaria o gasto e geraria alarme falso.
        if "credito" in d or "crédito" in d:
            continue
        if "resenha" in d or "churrasco" in d:
            gasto += nf(r.get("valor"))
    rateado = sum(nf(r.get("total")) for r in (T.get("BarConsumo") or [])
                  if str(r.get("data", "")).startswith(pref)
                  and str(r.get("produto", "")).strip().lower().startswith("resenha"))
    if gasto > CENTAVO and rateado < gasto * RATEIO_MIN:
        PROBLEMA.append("resenha de %s: saíram %s de despesa e só %s voltaram de rateio no "
                        "boteco — confira quem não lançou" % (mes, brl(gasto), brl(rateado)))

    # evento ainda aberto no boteco: o nome do item carrega a data (Resenha DD/MM)
    for r in T.get("BarProdutos") or []:
        nome = str(r.get("produto", "")).strip()
        if chave(r.get("ativo")) != "SIM" or not nome.lower().startswith("resenha"):
            continue
        m = re.search(r"(\d{1,2})/(\d{1,2})", nome)
        if not m:
            INFO.append("o item '%s' está ativo no boteco sem data no nome — se o evento "
                        "acabou, encerre com resenha_evento.py --encerrar" % nome)
            continue
        try:
            d = datetime.date(hoje.year, int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
        dias = (hoje - d).days
        if dias > EVENTO_DIAS:
            quantos = sum(1 for c in (T.get("BarConsumo") or [])
                          if str(c.get("produto", "")).strip() == nome)
            PROBLEMA.append("'%s' está aberto no boteco há %d dias com %d lançamento(s) — "
                            "lance quem falta e encerre com resenha_evento.py --encerrar"
                            % (nome, dias, quantos))


def conferir_fechamento(T, mes, mes_ant, linha):
    """O retrato congelado do mês passado contra o s_a que este mês está cobrando.

    É o mesmo teste do auditoria_mes.py, com uma diferença que importa: lá o saldo do mês
    anterior é RECALCULADO na hora, então uma edição no mês fechado muda as duas pontas
    juntas e o erro desaparece. Aqui a ponta de trás é imutável."""
    fech = {chave(r.get("atleta")): r for r in (T.get("Fechamentos") or [])
            if chave(r.get("mes")) == mes_ant}
    if not fech:
        INFO.append("%s não tem fechamento congelado — rode fechamento_mes.py \"%s\" para "
                    "o carry passar a ser verificável" % (mes_ant, mes_ant))
        return
    for nome, f in sorted(fech.items()):
        r = linha.get(nome)
        if r is None:
            if nf(f.get("saldo_final")) > CENTAVO:
                PROBLEMA.append("%s fechou %s devendo %s e não tem linha em %s — a dívida "
                                "não passou" % (nome.title(), mes_ant,
                                                brl(nf(f.get("saldo_final"))), mes))
            continue
        dif = round(nf(r.get("s_a")) - nf(f.get("saldo_final")), 2)
        if abs(dif) <= CENTAVO:
            continue
        if MARCA_AJUSTE in str(r.get("obs", "")).lower():
            INFO.append("%s: saldo da virada ajustado à mão em %s, com a razão na obs"
                        % (nome.title(), brl(dif)))
            continue
        # A multa de virada tem duas escritas possíveis e a diferença entre elas custa
        # R$ 30,00 por atleta: embutida no s_a (convenção de até outubro/2026) ou na
        # coluna multa_chu (o que o virar_mes faz hoje). Fazer as duas cobra duas vezes.
        multa = nf(r.get("multa_chu"))
        if abs(dif - MULTA_VIRADA) <= CENTAVO and multa <= CENTAVO:
            INFO.append("%s: a multa de virada de %s está embutida no s_a de %s em vez da "
                        "coluna multa_chu — a cobrança está certa"
                        % (nome.title(), brl(MULTA_VIRADA), mes))
            continue
        if abs(dif - MULTA_VIRADA) <= CENTAVO and multa >= MULTA_VIRADA - CENTAVO:
            PROBLEMA.append("%s: a multa de virada de %s está cobrada DUAS VEZES em %s — "
                            "embutida no s_a (%s em vez de %s) e de novo na coluna "
                            "multa_chu" % (nome.title(), brl(MULTA_VIRADA), mes,
                                           brl(nf(r.get("s_a"))),
                                           brl(nf(f.get("saldo_final")))))
            continue
        PROBLEMA.append("%s: %s foi fechado em %s e %s está cobrando %s de saldo anterior "
                        "— %s de diferença" % (nome.title(), mes_ant,
                                               brl(nf(f.get("saldo_final"))), mes,
                                               brl(nf(r.get("s_a"))), brl(dif)))


# ------------------------------------------------------------------ Telegram
def _ja_avisei(corpo):
    """True se este mesmo aviso já foi mandado há menos de REPETIR_APOS."""
    k = hashlib.sha256(corpo.encode("utf-8")).hexdigest()
    try:
        with io.open(ARQ_ALERTA, encoding="utf-8") as f:
            ant = json.load(f)
        if ant.get("hash") == k and time.time() - float(ant.get("ts", 0)) < REPETIR_APOS:
            return True
    except Exception:
        pass
    try:
        with io.open(ARQ_ALERTA, "w", encoding="utf-8") as f:
            json.dump({"hash": k, "ts": time.time()}, f)
    except Exception as e:
        print("  (nao gravei o controle de repeticao: %s)" % e)
    return False


def avisar(quieto):
    if not PROBLEMA and not INFO:
        print("\nNada a relatar: toda divida do mes tem linha, valor e cobranca.")
        return
    L = []
    if PROBLEMA:
        L += [u"🚨 <b>Ronda de cobrança — preciso de você</b>"] + ["• " + x for x in PROBLEMA]
    if INFO:
        if L:
            L.append("")
        L += [u"ℹ️ <b>Ronda de cobrança — para você saber</b>"] + ["• " + x for x in INFO]
    corpo = "\n".join(L)
    print("\n" + corpo.replace("<b>", "").replace("</b>", ""))
    if quieto:
        print("\n(--quieto: nao mandei Telegram)")
        return
    if not PROBLEMA:
        print("\n(so informacao, sem problema: nao mandei Telegram)")
        return
    if _ja_avisei(corpo):
        print("  (mesmo aviso ja mandado ha menos de 6h — nao repeti)")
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
    quieto = "--quieto" in sys.argv or "--dry" in sys.argv
    hoje = datetime.date.today()
    print("Ronda de cobranca — %s" % hoje.strftime("%d/%m/%Y"))
    T = S.carregar()
    conferir(T, hoje)
    avisar(quieto)
    return 1 if PROBLEMA else 0


if __name__ == "__main__":
    sys.exit(main())
