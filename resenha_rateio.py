# -*- coding: utf-8 -*-
"""Lança o rateio da resenha para a lista de quem comeu, e confere a lista contra o boteco.

POR QUE EXISTE
O rateio vinha sendo lançado na mão a cada evento (14/11, 05/12, 12/12). Fora o trabalho,
o que se perdia era a CONFERÊNCIA: todo sábado alguém come e não marca, e alguém marca
consumo sem estar na lista da resenha. Em 05/12 cinco atletas da lista não tinham lançado
nada e um consumiu sem estar na lista — isso só apareceu porque foi conferido na mão.
Agora sai junto com o lançamento, sempre.

O item da resenha vem do catálogo (resenha_evento.py cria um por evento, com a data e o
valor no nome). Este script NÃO cria item e NÃO inventa preço: se o item não existe, ele
manda criar primeiro, porque o nome do item é o que torna o histórico legível depois.

Grava só no BarConsumo, que é a fonte da verdade do consumo. A coluna `consumo` da aba
Pagamentos é materializada pelo reconciliar_cobrancas.py (racha-cobrancas.timer, de 15 em
15 min) — escrever nos dois lugares aqui seria a terceira cópia da mesma informação, que é
exatamente o que gerou o bug de outubro.

Uso:
    python resenha_rateio.py --item "Resenha 12/12" BRUNO LUCAS MATEUS ...
    python resenha_rateio.py --item "Resenha 12/12" --data 12/12 PAGODE=2 BRUNO ...
    ... --dry
"""
import os
import sys
import argparse
import datetime
import collections
import unicodedata

from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))

import gspread
from google.oauth2.service_account import Credentials

HDR = ["data", "atleta", "produto", "qtd", "preco_un", "total", "registrado_em"]


def nf(x):
    try:
        return float(str(x).replace(",", ".") or 0)
    except (TypeError, ValueError):
        return 0.0


def chave(s):
    """Sem acento, sem caixa, sem espaço sobrando — para casar nome e apelido."""
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return " ".join(s.split()).upper()


def sheets():
    creds = Credentials.from_service_account_file(
        os.environ["GOOGLE_SA_JSON"], scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds).open_by_key(os.environ["SHEET_ID"])


def parse_data(txt):
    p = [int(x) for x in str(txt).strip().split("/")]
    ano = p[2] if len(p) > 2 else datetime.date.today().year
    if ano < 100:
        ano += 2000
    return datetime.date(ano, p[1], p[0])


def resolver(sh):
    """{chave do nome ou apelido: NOME OFICIAL} dos atletas ativos."""
    mapa, ativos = {}, []
    for a in sh.worksheet("Atletas").get_all_records():
        nome = str(a.get("nome", "")).strip()
        if not nome:
            continue
        if str(a.get("ativo", "")).strip().lower() == "sim":
            ativos.append(nome.upper())
        mapa[chave(nome)] = nome.upper()
        for ap in str(a.get("apelidos", "")).replace(",", ";").split(";"):
            if ap.strip():
                mapa.setdefault(chave(ap), nome.upper())
    return mapa, ativos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("atletas", nargs="+", help="NOME ou NOME=QTD (ex: PAGODE=2)")
    ap.add_argument("--item", required=True, help="nome exato do item no catálogo")
    ap.add_argument("--data", help="data da resenha, ex: 12/12 (padrão: hoje)")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    sh = sheets()
    dia = parse_data(a.data) if a.data else datetime.date.today()

    # o item tem que existir no catálogo, com preço
    prod = None
    for p in sh.worksheet("BarProdutos").get_all_records():
        if str(p.get("produto", "")).strip().lower() == a.item.strip().lower():
            prod = p
            break
    if not prod:
        raise SystemExit(
            "o item %r não existe no catálogo.\n"
            "Crie primeiro:  resenha_evento.py --valor 25,00 --data %s"
            % (a.item, dia.strftime("%d/%m")))
    nome_item = str(prod.get("produto", "")).strip()
    preco = nf(prod.get("preco"))
    if preco <= 0:
        raise SystemExit("o item %r está com preço %s — não lanço" % (nome_item, preco))

    mapa, ativos = resolver(sh)
    pedidos, desconhecidos = collections.OrderedDict(), []
    for txt in a.atletas:
        nome, _, q = txt.partition("=")
        qtd = int(nf(q)) if q else 1
        k = chave(nome)
        if k not in mapa:
            desconhecidos.append(nome.strip())
            continue
        oficial = mapa[k]
        pedidos[oficial] = pedidos.get(oficial, 0) + qtd
    if desconhecidos:
        raise SystemExit("não achei no cadastro: %s\n(confira o nome ou cadastre o apelido)"
                         % ", ".join(desconhecidos))

    # O que já existe desse item, EM QUALQUER DATA. De propósito sem filtrar por dia: o
    # atleta pode lançar a própria resenha pelo site, e aí o webhook carimba a data de
    # HOJE, não a do evento — foi assim que o Arnaldo pagou 2x a resenha de 12/12 em
    # 14/12/2026. O nome do item já identifica o evento, então ele é a chave certa.
    bc = sh.worksheet("BarConsumo").get_all_records()
    ja = collections.Counter()
    consumiu_no_dia = set()
    for r in bc:
        atleta = str(r.get("atleta", "")).strip().upper()
        if str(r.get("produto", "")).strip().lower() == nome_item.lower():
            ja[atleta] += int(nf(r.get("qtd")))
        # A conferência cruzada é outra pergunta: quem estava no churrasco e não marcou
        # nada NO BOTECO. Presa na data do evento e SEM contar o item da resenha — senão,
        # depois do rateio lançado, todo mundo "marcou consumo" e a conferência passa a
        # responder "ninguém" a partir da segunda rodada.
        if (str(r.get("data", "")).strip() == dia.isoformat()
                and str(r.get("produto", "")).strip().lower() != nome_item.lower()):
            consumiu_no_dia.add(atleta)

    agora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    novas, pulados, total = [], [], 0.0
    print("RESENHA %s — item %r a R$ %.2f" % (dia.strftime("%d/%m/%Y"), nome_item, preco))
    print()
    for atleta, qtd in pedidos.items():
        falta = qtd - ja.get(atleta, 0)
        if falta <= 0:
            pulados.append("%s (já tem %d)" % (atleta, ja[atleta]))
            continue
        sub = round(preco * falta, 2)
        total += sub
        novas.append([dia.isoformat(), atleta, nome_item, falta, "%.2f" % preco,
                      "%.2f" % sub, agora])
        marca = "" if atleta in consumiu_no_dia else "   <- nao marcou consumo no dia"
        print("  %-12s %dx  R$ %7.2f%s" % (atleta, falta, sub, marca))
    for x in pulados:
        print("  (pulado) %s" % x)
    print()
    print("  %d lançamento(s), R$ %.2f" % (len(novas), total))

    # ---------------------------------------------- a conferência cruzada
    na_lista = set(pedidos)
    print()
    print("CONFERENCIA DO DIA %s" % dia.strftime("%d/%m"))
    sem_consumo = sorted(na_lista - consumiu_no_dia)
    print("  na resenha e NAO marcou nada no boteco (%d): %s"
          % (len(sem_consumo), ", ".join(sem_consumo) or "ninguem"))
    fora = sorted(consumiu_no_dia - na_lista)
    print("  marcou consumo e NAO esta na resenha (%d): %s"
          % (len(fora), ", ".join(fora) or "ninguem"))
    inativos = sorted(x for x in na_lista if x not in ativos)
    if inativos:
        print("  ATENCAO, na lista mas INATIVO no cadastro: %s" % ", ".join(inativos))

    if a.dry:
        print("\n(--dry: nada gravado)")
        return 0
    if not novas:
        print("\nnada a lançar.")
        return 0
    sh.worksheet("BarConsumo").append_rows(novas, value_input_option="RAW")
    print("\ngravado no BarConsumo. A coluna `consumo` do Pagamentos entra na próxima"
          " passada do reconciliar_cobrancas (de 15 em 15 min).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
