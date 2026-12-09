# -*- coding: utf-8 -*-
"""Quanto o racha tem em caixa — fonte única da conta.

POR QUE ESTE ARQUIVO EXISTE
Até 09/12/2026 ninguém conseguia dizer o saldo do racha. A aba Movimentos era livro-caixa
completo até Jul/2026 (saldo_anterior + receita + despesa, e a corrente fechava ao centavo
mês a mês); de Ago/2026 em diante ela virou SÓ registro de despesa, e a receita passou a
morar na coluna valor_pago da aba Pagamentos. Com a receita em dois lugares e nenhum deles
sabendo do outro, o caixa deixou de ser calculável.

Pior: a corrente de saldos nunca encostou no banco. Cada `saldo_anterior` era copiado do
fechamento do mês anterior — laço fechado, coerente consigo mesmo e cego por construção.
Em 09/12/2026 o Mateus informou o saldo real do Itaú (1.574,99, já com todo o dinheiro
sacado da Efí) e os livros diziram 6.065,93: R$ 4.490,94 de diferença que nenhuma peça de
dentro explicava (aluguel lançado nos 12 meses, receita conferindo com o Pagamentos, só
~R$280 de abatimento sem dinheiro, nada parado na Efí).

A DIFERENÇA NÃO FOI APAGADA. Ela entrou como uma linha explícita de tipo
`ajuste_conciliacao` no Movimentos, com a razão escrita na descrição. Quando o extrato do
Itaú explicar o furo, essa linha é substituída pelas despesas de verdade — é por isso que
ela tem tipo próprio em vez de virar `despesa`: assim não contamina o resultado de
dezembro e continua visível para quem olhar.

A CONTA
    caixa = abertura                     (o saldo_anterior MAIS ANTIGO, e só ele:
                                          os demais são cópia do fechamento anterior
                                          e somá-los conta o mesmo dinheiro 7 vezes)
          + receitas do Movimentos       (livro-caixa de Jan a Jul + rateios de resenha
                                          e festa que entraram fora do Pagamentos)
          + recebido no Pagamentos       (SÓ de AGO/2026 em diante: antes disso a mesma
                                          receita já está no Movimentos)
          - despesas do Movimentos
          - ajustes de conciliação

Uso:
    python caixa.py                 # o saldo de hoje, com a memória de cálculo
    python caixa.py --conferir      # compara com o último saldo informado do banco
    python caixa.py --banco 1574.99 # registra o saldo do banco e confere
"""
import os
import sys
import argparse
import datetime

from dotenv import load_dotenv

BASE = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE, ".env"))

import gspread
from google.oauth2.service_account import Credentials

import conta as C

# De AGO/2026 em diante a receita mora no Pagamentos, não no Movimentos. Antes disso,
# somar os dois conta a mesma mensalidade duas vezes.
PRIMEIRO_MES_PAGAMENTOS = "AGO 2026"

ABA_CONC = "Conciliacao"
HDR_CONC = ["data", "saldo_banco", "saldo_livros", "diferenca", "obs", "registrado_em"]

CENTAVO = 0.011
TIPO_AJUSTE = "ajuste_conciliacao"


MES_RUIM = (9999, 99)   # o que conta.ordem_mes devolve para mes que nao sabe ler


def nf(x):
    # igual ao resto do app: a planilha ja devolve numero, o replace e so para o caso
    # de alguem ter digitado com virgula. NAO tirar o ponto: destruiria 3170.41.
    try:
        return float(str(x).replace(",", ".") or 0)
    except (TypeError, ValueError):
        return 0.0


def sheets():
    creds = Credentials.from_service_account_file(
        os.environ["GOOGLE_SA_JSON"], scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds).open_by_key(os.environ["SHEET_ID"])


def _mes_mov(m):
    """'Dez 2026' (Movimentos) -> 'DEZ 2026' (a forma que conta.ordem_mes entende)."""
    return str(m or "").strip().upper()


def calcular(sh):
    """Devolve (caixa, partes) — partes é a memória de cálculo, para poder auditar."""
    mov = sh.worksheet("Movimentos").get_all_records()
    pag = sh.worksheet("Pagamentos").get_all_records()

    # a abertura é o saldo_anterior mais antigo; os outros são cópia e não entram
    anteriores = [(C.ordem_mes(_mes_mov(r.get("mes"))), nf(r.get("valor")), r)
                  for r in mov
                  if str(r.get("tipo", "")).strip().lower() == "saldo_anterior"]
    anteriores.sort(key=lambda t: t[0])
    abertura = anteriores[0][1] if anteriores else 0.0
    mes_abertura = str(anteriores[0][2].get("mes", "")).strip() if anteriores else "?"

    receitas = despesas = ajustes = 0.0
    for r in mov:
        t = str(r.get("tipo", "")).strip().lower()
        v = nf(r.get("valor"))
        if t == "receita":
            receitas += v
        elif t == "despesa":
            despesas += v
        elif t == TIPO_AJUSTE:
            ajustes += v

    corte = C.ordem_mes(PRIMEIRO_MES_PAGAMENTOS)
    recebido = 0.0
    ignoradas = []
    for r in pag:
        o = C.ordem_mes(str(r.get("mes", "")).strip().upper())
        # mes ilegivel viraria (9999,99) e passaria no corte: dinheiro entrando no caixa
        # por causa de um erro de digitacao. Fica de fora e e relatado.
        if o == MES_RUIM:
            if nf(r.get("valor_pago")):
                ignoradas.append("%s / %s" % (r.get("mes"), r.get("atleta")))
            continue
        if o >= corte:
            recebido += nf(r.get("valor_pago"))

    caixa = abertura + receitas + recebido - despesas - ajustes
    partes = [
        ("abertura (saldo_anterior de %s)" % mes_abertura, abertura),
        ("receitas lançadas no Movimentos", receitas),
        ("recebido no Pagamentos (de %s em diante)" % PRIMEIRO_MES_PAGAMENTOS, recebido),
        ("despesas lançadas no Movimentos", -despesas),
        ("ajustes de conciliação", -ajustes),
    ]
    return round(caixa, 2), partes, ignoradas


def ultimo_informado(sh):
    """A última linha da aba Conciliacao, ou None se a aba não existe / está vazia."""
    try:
        linhas = sh.worksheet(ABA_CONC).get_all_records()
    except gspread.WorksheetNotFound:
        return None
    linhas = [r for r in linhas if str(r.get("data", "")).strip()]
    if not linhas:
        return None
    linhas.sort(key=lambda r: str(r.get("data", "")))
    return linhas[-1]


def aba_conc(sh):
    try:
        return sh.worksheet(ABA_CONC)
    except gspread.WorksheetNotFound:
        w = sh.add_worksheet(title=ABA_CONC, rows=200, cols=len(HDR_CONC))
        w.update(values=[HDR_CONC], range_name="A1", value_input_option="RAW")
        return w


def registrar(sh, saldo_banco, caixa, obs=""):
    """Grava uma conferência na aba Conciliacao. Não mexe em dinheiro nenhum."""
    w = aba_conc(sh)
    dif = round(saldo_banco - caixa, 2)
    agora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    w.append_row([datetime.date.today().isoformat(), "%.2f" % saldo_banco,
                  "%.2f" % caixa, "%.2f" % dif, obs, agora],
                 value_input_option="RAW")
    return dif


def brl(v):
    s = "%0.2f" % abs(v)
    i, d = s.split(".")
    g = ""
    while len(i) > 3:
        g = "." + i[-3:] + g
        i = i[:-3]
    return ("-" if v < 0 else "") + "R$ " + i + g + "," + d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--banco", type=float, default=None,
                    help="saldo real do banco hoje; registra na aba Conciliacao e confere")
    ap.add_argument("--conferir", action="store_true",
                    help="compara o caixa com o último saldo informado")
    ap.add_argument("--obs", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    sh = sheets()
    caixa, partes, ignoradas = calcular(sh)
    print("CAIXA DO RACHA — %s" % datetime.date.today().strftime("%d/%m/%Y"))
    print()
    for rotulo, v in partes:
        print("  %-52s %14s" % (rotulo, brl(v)))
    print("  %-52s %14s" % ("=" * 52, brl(caixa)))
    if ignoradas:
        print()
        print("  ATENÇÃO: %d linha(s) do Pagamentos com mês ilegível ficaram fora da"
              " conta:" % len(ignoradas))
        for x in ignoradas[:10]:
            print("    - %s" % x)

    if a.banco is not None:
        dif = round(a.banco - caixa, 2)
        print()
        print("  banco informado: %s" % brl(a.banco))
        print("  diferença:       %s" % brl(dif))
        if a.dry:
            print("\n(--dry: nada gravado)")
            return 0
        registrar(sh, a.banco, caixa, a.obs)
        print("\nregistrado na aba %s." % ABA_CONC)
        return 0 if abs(dif) <= CENTAVO else 1

    if a.conferir:
        ult = ultimo_informado(sh)
        print()
        if not ult:
            print("  nenhum saldo de banco informado ainda — rode com --banco <valor>")
            return 1
        banco = nf(ult.get("saldo_banco"))
        dif = round(banco - caixa, 2)
        print("  último saldo informado: %s em %s" % (brl(banco), ult.get("data")))
        print("  caixa pelos livros:     %s" % brl(caixa))
        if abs(dif) <= CENTAVO:
            print("  BATE ✅")
            return 0
        print("  DIFERENÇA: %s 🚨" % brl(dif))
        print("  (o saldo informado é de %s; movimento posterior a essa data explica"
              " parte da diferença)" % ult.get("data"))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
