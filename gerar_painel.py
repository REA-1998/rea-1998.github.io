# -*- coding: utf-8 -*-
"""Gera o painel web do REA a partir das planilhas do Mateus.

Uso: python gerar_painel.py
Saída: index.html (autocontido, abre em qualquer navegador/celular)
"""
import json
import datetime
import base64
from pathlib import Path

import openpyxl

PASTA_RACHA = Path(r"Z:\DIRETORIA\Mateus\Particular\Racha")
ARQ_RANKING = PASTA_RACHA / "Ranking REA Cópia.xlsx"
ARQ_PAGTO = PASTA_RACHA / "CONTROLE DE PAGTO.xlsx"
ARQ_BALANCETE = PASTA_RACHA / "BALANCETE REA.xlsx"
SAIDA = Path(__file__).parent / "index.html"

MES_PAGTO = "JUL 2026"  # usado só se a aba do mês atual não existir
MES_BALANCETE = "Jul 2026"
# Início do ciclo atual do Craque — o ranking do Craque conta a partir desta data.
CICLO_INICIO = datetime.date(2026, 8, 1)
# Fim do ciclo. None = ciclo aberto (soma ate hoje). Com data, o ranking do Craque
# para nela: e o que deixa a tabela do ciclo encerrado congelada na tela enquanto o
# racha esta parado, sem o primeiro racha da volta entrar no ciclo que ja fechou.
# Ao voltar: CICLO_INICIO = data do 1o racha novo, CICLO_FIM = None, e o ciclo que
# fechou entra no HALL abaixo.
CICLO_FIM = datetime.date(2026, 12, 19)
CICLO_NUMERO = 2
# Aviso da faixa preta do topo (editar conforme a fase do campeonato)
AVISO_TOPO = ("👑 2º ciclo encerrado: ALEXANDRE campeão! · "
              "⚽ Artilheiro 2026: KATITO, 119 gols · "
              "🌱 Racha em recesso para a reforma do gramado — voltamos em fevereiro")

# Hall dos Campeoes: o que sobra de cada ciclo depois que o ranking zera.
# Numeros apurados da aba Lancamentos no dia em que o ciclo fechou.
HALL = [
    {"ciclo": u"1º ciclo", "periodo": u"31/01 a 25/07/2026", "rachas": 25,
     "campeao": u"Pagode", "pontos": 239, "vice": u"Katito", "pontos_vice": 237},
    {"ciclo": u"2º ciclo", "periodo": u"01/08 a 19/12/2026", "rachas": 21,
     "campeao": u"Alexandre", "pontos": 241, "vice": u"Pagode", "pontos_vice": 229},
]

# Pix do racha (chave aleatória dedicada — não expõe dados pessoais)
PIX_CHAVE = "1716f630-fb4e-45a5-ba26-7629786fcad2"
PIX_NOME = "RACHA ENTRE AMIGOS"
PIX_CIDADE = "SAO JOSE"

# Backend de presença (Google Apps Script). /exec
RSVP_URL = "https://script.google.com/macros/s/AKfycbzqhPslN6qj8MIkwQ18EnvIGNAP3wk9CgUkGwqy203fAjJ11UfO6Ec2-pfn_n9J2FKUXw/exec"

# Elenco para o seletor de presença (atualizar quando entrar/sair atleta)
ROSTER = ["Alexandre", "Armando", "Arnaldo", "Balu", "Bruno", "Cabeça", "Charles",
          "Chiclete", "Douglas", "Egnaldo", "Enzo", "Fabio", "Fernandinho",
          "Filipe", "Francês", "Gabriel", "Hugo", "Iroshi", "Isack", "Katito",
          "Luizinho", "Marcio", "Marlon", "Mateus", "Mauricio", "Pagode", "Pato",
          "Paulinho", "Pena", "Vinicius", "Walter", "Wesley", "Yuri", "Zé"]
MESES_PT = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN",
            "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]


def _emv(tid, valor):
    return f"{tid}{len(valor):02d}{valor}"


def _crc16(payload):
    crc = 0xFFFF
    for b in payload.encode("utf-8"):
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)
            crc &= 0xFFFF
    return f"{crc:04X}"


def pix_copia_cola(chave, nome, cidade, valor=None, txid="***"):
    """Monta o BR Code (Pix copia-e-cola) estático. Valor None = aberto."""
    mai = _emv("00", "br.gov.bcb.pix") + _emv("01", chave)
    p = (
        _emv("00", "01")
        + _emv("26", mai)
        + _emv("52", "0000")
        + _emv("53", "986")
        + (_emv("54", f"{valor:.2f}") if valor else "")
        + _emv("58", "BR")
        + _emv("59", nome[:25])
        + _emv("60", cidade[:15])
        + _emv("62", _emv("05", txid))
    )
    p += "6304"
    return p + _crc16(p)


def pix_qr_base64(payload):
    import io
    import qrcode
    img = qrcode.make(payload)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def dados_pix():
    payload = pix_copia_cola(PIX_CHAVE, PIX_NOME, PIX_CIDADE)
    return {"chave": PIX_CHAVE, "copia_cola": payload, "qr": pix_qr_base64(payload)}


def aba_pagto(wb):
    """Aba do mês corrente; se ainda não existir, cai na constante MES_PAGTO."""
    hoje = datetime.date.today()
    nome = f"{MESES_PT[hoje.month - 1]} {hoje.year}"
    return wb[nome] if nome in wb.sheetnames else wb[MES_PAGTO]

# Último racha lançado (atualizar a cada súmula)
ULTIMO_RACHA = {
    "data": "08/08/2026",
    "partidas": [
        "Azul 0 x 0 Amarelo", "Azul 1 x 1 Amarelo", "Azul 0 x 2 Amarelo",
        "Azul 1 x 2 Amarelo", "Azul 1 x 1 Amarelo", "Azul 1 x 4 Amarelo",
        "Azul 3 x 3 Amarelo", "Azul 2 x 2 Amarelo",
    ],
    "quadro": [
        {"time": "Amarelo", "v": 3, "e": 5, "d": 0, "gols": 15},
        {"time": "Azul", "v": 0, "e": 5, "d": 3, "gols": 9},
    ],
    "bola_cheia": "Wesley",
    "bola_murcha": "Cabeça",
}

APELIDOS = {
    "WESLEY IRMÃO": "WESLEY", "WESLEI IRMÃO": "WESLEY", "WESLEI  IRMÃO": "WESLEY",
    "ALEXANDRE GOL": "ALEXANDRE", "EGNALDO GOL": "EGNALDO",
    "IROSHI GOLEIRO": "IROSHI", "FABIO PRESID.": "FABIO",
    "MATEUS TESOUR.": "MATEUS",
}
IGNORAR = {"TOTAL", "TOTAIS", "TOTAIS.......", ""}
SAIRAM = {"EDUARDO"}  # atletas que saíram do racha — não aparecem no site


def nome_norm(v):
    n = " ".join(str(v).split()).upper().strip()
    return APELIDOS.get(n, n)


def somar_aba(ws, apenas_2026=False, desde=None):
    """Soma valores das colunas com data no cabeçalho (linha 2). Retorna {nome: total} e nº de datas presentes.
    desde: se informado (date), soma só os sábados a partir dessa data (usado p/ o ciclo do Craque)."""
    datas = {}
    for c in ws[2]:
        if isinstance(c.value, datetime.datetime):
            if apenas_2026 and c.value.year != 2026:
                continue
            if desde and c.value.date() < desde:
                continue
            datas[c.column] = c.value
    totais, presencas, pontuais = {}, {}, {}
    detalhe = {}
    for r in range(3, ws.max_row + 1):
        raw = ws.cell(r, 2).value
        if raw is None:
            continue
        nome = nome_norm(raw)
        if nome in IGNORAR or nome.startswith("TOTAL"):
            continue
        soma, pres, pont = 0, 0, 0
        det = {}
        for col in datas:
            v = ws.cell(r, col).value
            if isinstance(v, (int, float)):
                soma += v
                pres += 1
                if v == 3:
                    pont += 1
                det[datas[col].strftime("%Y-%m-%d")] = v
        totais[nome] = totais.get(nome, 0) + soma
        presencas[nome] = presencas.get(nome, 0) + pres
        pontuais[nome] = pontuais.get(nome, 0) + pont
        detalhe[nome] = det
    return totais, presencas, pontuais, detalhe, sorted(datas.values())


def ranking(dic, exclui_zero=True):
    itens = [(n, v) for n, v in dic.items() if not (exclui_zero and v == 0)]
    return [
        {"nome": n.title(), "total": (int(v) if v == int(v) else round(v, 1))}
        for n, v in sorted(itens, key=lambda x: -x[1])
    ]


def dados_ranking():
    wb = openpyxl.load_workbook(ARQ_RANKING, data_only=True)
    craque, _, _, _, _ = somar_aba(wb["Craque 2026"], desde=CICLO_INICIO)
    artilharia, _, _, _, _ = somar_aba(wb["Artilharia 2026"])
    vitorias, _, _, _, _ = somar_aba(wb["Vitórias 2026"])
    cartoes, _, _, _, _ = somar_aba(wb["Cartões 2026"])
    bolas, _, _, det_bolas, _ = somar_aba(wb["Bola Cheia 2026"])
    pres_tot, pres_qtd, pres_pont, det_pres, datas_pres = somar_aba(wb["Presença"], apenas_2026=True)

    # bolas: contar troféus (valores 2 = cheia, -1 = murcha)
    cheia, murcha = {}, {}
    for nome, det in det_bolas.items():
        cheia[nome] = sum(1 for v in det.values() if v > 0)
        murcha[nome] = sum(1 for v in det.values() if v < 0)

    # atleta fiel: presente (>=2) nas últimas 8 datas com jogo
    ws = wb["Presença"]
    datas_jogo = []
    for c in ws[2]:
        if isinstance(c.value, datetime.datetime):
            tem_dado = any(
                isinstance(ws.cell(r, c.column).value, (int, float))
                for r in range(3, ws.max_row + 1)
            )
            if tem_dado:
                datas_jogo.append((c.value, c.column))
    datas_jogo.sort()
    ult8 = datas_jogo[-8:]
    fieis, fiel_tab = [], []
    for r in range(3, ws.max_row + 1):
        raw = ws.cell(r, 2).value
        if raw is None:
            continue
        nome = nome_norm(raw)
        if nome in IGNORAR:
            continue
        pontos8 = sum(
            ws.cell(r, col).value
            for _, col in ult8
            if isinstance(ws.cell(r, col).value, (int, float))
        )
        ok = all(
            isinstance(ws.cell(r, col).value, (int, float)) and ws.cell(r, col).value >= 2
            for _, col in ult8
        )
        if ok:
            fieis.append(nome.title())
        fiel_tab.append({"nome": nome.title(), "pontos": int(pontos8), "fiel": ok})
    # fiéis primeiro (agrupados), depois quem não é — cada grupo em ordem alfabética
    fiel_tab.sort(key=lambda x: (not x["fiel"], x["nome"]))

    estat = []
    todos = sorted(set(craque) | set(pres_qtd))
    for n in todos:
        if craque.get(n, 0) == 0 and pres_qtd.get(n, 0) == 0:
            continue
        estat.append({
            "nome": n.title(),
            "vitorias": int(vitorias.get(n, 0)),
            "presencas": int(pres_qtd.get(n, 0)),
            "pontualidade": int(pres_pont.get(n, 0)),
            "cartoes": int(cartoes.get(n, 0)),
            "cheia": int(cheia.get(n, 0)),
            "murcha": int(murcha.get(n, 0)),
            "fiel": n.title() in fieis,
        })
    estat.sort(key=lambda x: -x["presencas"])
    return {
        "craque": ranking(craque),
        "artilharia": ranking(artilharia),
        "estatisticas": estat,
        "fieis": sorted(fieis),
        "fiel_tab": fiel_tab,
    }


def num(v):
    return float(v) if isinstance(v, (int, float)) else 0.0


def dados_financeiro():
    wb = openpyxl.load_workbook(ARQ_PAGTO, data_only=True)
    ws = aba_pagto(wb)
    linhas = []
    for r in range(3, 45):
        raw = ws.cell(r, 2).value
        if raw is None:
            continue
        nome = nome_norm(raw)
        if nome in IGNORAR or nome in SAIRAM or nome.startswith("TOTAIS"):
            continue
        sa = num(ws.cell(r, 3).value)  # dívida de meses anteriores
        total = num(ws.cell(r, 6).value)
        pago = num(ws.cell(r, 8).value)
        saldo = num(ws.cell(r, 10).value)
        # dívida antiga que sobrou depois dos pagamentos (pagamento abate o antigo primeiro);
        # só é "Atrasado" quem ainda deve mensalidade de mês anterior (>= 90);
        # multa pequena antiga não rebaixa para atrasado
        restante_antigo = max(0.0, sa - pago)
        if total == 0 and saldo == 0:
            situacao = "Isento"
        elif saldo <= 0:
            situacao = "Em dia"
        elif restante_antigo >= 90:
            situacao = "Atrasado"
        else:
            situacao = "Mês em aberto"
        # obs NÃO vai para o site (nota interna, evita expor no código-fonte público)
        linhas.append({
            "nome": nome.title(), "total": round(total, 2),
            "pago": round(pago, 2), "saldo": round(saldo, 2),
            "situacao": situacao,
        })
    ordem = {"Atrasado": 0, "Mês em aberto": 1, "Em dia": 2, "Isento": 3}
    linhas.sort(key=lambda x: (ordem[x["situacao"]], x["nome"]))
    return linhas


def saldo_caixa():
    wb = openpyxl.load_workbook(ARQ_BALANCETE, data_only=True)
    ws = wb[MES_BALANCETE]
    for r in range(1, ws.max_row + 1):
        a = ws.cell(r, 1).value
        if a and "SALDO ATUAL" in str(a).upper():
            for c in range(ws.max_column, 1, -1):
                v = ws.cell(r, c).value
                if isinstance(v, (int, float)):
                    return round(v, 2)
    return None


def logo_html():
    for nome in ["logo.png", "logo REA.png", "logo.jpg", "logo REA.jpg", "logo.jpeg"]:
        p = Path(__file__).parent / nome
        if not p.exists():
            p = PASTA_RACHA / nome
        if p.exists():
            try:  # reduz a imagem para manter o HTML leve
                import io
                from PIL import Image
                img = Image.open(p)
                img.thumbnail((280, 280))
                buf = io.BytesIO()
                img.save(buf, "PNG", optimize=True)
                dados_img = buf.getvalue()
            except ImportError:
                dados_img = p.read_bytes()
            b64 = base64.b64encode(dados_img).decode()
            return f'<img class="logo" src="data:image/png;base64,{b64}" alt="REA">'
    # fallback: escudo SVG inspirado no logo oficial
    return """<svg class="logo" viewBox="0 0 120 130" xmlns="http://www.w3.org/2000/svg">
      <path d="M60 4 L74 14 L98 10 L96 34 L112 50 L94 66 L96 96 L74 100 L60 122 L46 100 L24 96 L26 66 L8 50 L24 34 L22 10 L46 14 Z"
            fill="#1AA3DD" stroke="#111" stroke-width="6"/>
      <path d="M26 52 Q60 66 94 50 L94 58 Q60 74 26 60 Z" fill="#111"/>
      <path d="M26 66 Q60 80 94 64 L94 72 Q60 88 26 74 Z" fill="#111"/>
      <text x="60" y="40" text-anchor="middle" font-family="Arial Black,Arial" font-size="26" font-weight="900" fill="#fff">REA</text>
      <text x="60" y="102" text-anchor="middle" font-family="Georgia" font-style="italic" font-size="11" font-weight="bold" fill="#F5E100">Desde 1998</text>
      <circle cx="92" cy="82" r="20" fill="#fff" stroke="#111" stroke-width="3"/>
      <polygon points="92,74 99,79 96,88 88,88 85,79" fill="#111"/>
    </svg>"""


def gerar():
    dados = {
        "gerado_em": datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
        "aviso_topo": AVISO_TOPO,
        "ultimo_racha": ULTIMO_RACHA,
        "ranking": dados_ranking(),
        "financeiro": dados_financeiro(),
        "pix": dados_pix(),
        "rsvp_url": RSVP_URL,
        "roster": ROSTER,
        # caixa do REA fica fora do painel por enquanto (só administrativo vê,
        # direto no BALANCETE); para voltar, reincluir "caixa": saldo_caixa()
    }
    html = TEMPLATE.replace("__DADOS__", json.dumps(dados, ensure_ascii=False))
    html = html.replace("__LOGO__", logo_html())
    SAIDA.write_text(html, encoding="utf-8")
    print("Painel gerado:", SAIDA)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>REA — Racha Entre Amigos</title>
<meta name="description" content="Ranking do Craque do REA, artilharia, atleta fiel, financeiro e confirmação de presença do racha. Desde 1998.">
<meta name="theme-color" content="#1AA3DD">
<meta property="og:type" content="website">
<meta property="og:title" content="REA — Racha Entre Amigos">
<meta property="og:description" content="Confirme sua presença, veja o ranking, a artilharia e pague a mensalidade por Pix. ⚽">
<meta property="og:image" content="https://rea-1998.github.io/og-image.png">
<meta property="og:url" content="https://rea-1998.github.io/">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="favicon.png" type="image/png">
<link rel="apple-touch-icon" href="icon-180.png">
<link rel="manifest" href="manifest.json">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="REA">
<style>
  :root{
    --azul:#1AA3DD; --azul-escuro:#0E7CAD; --preto:#141414;
    --amarelo:#F5E100; --branco:#fff; --cinza:#f2f5f7;
    --verde:#1e9e50; --vermelho:#d43c3c;
  }
  *{margin:0;padding:0;box-sizing:border-box;font-family:'Segoe UI',Arial,sans-serif}
  body{background:var(--cinza);color:var(--preto);padding-bottom:40px}
  header{background:linear-gradient(160deg,var(--azul) 0%,var(--azul-escuro) 100%);
    color:#fff;padding:18px 16px 14px;display:flex;align-items:center;gap:14px;
    border-bottom:5px solid var(--preto)}
  .logo{width:74px;height:80px;flex-shrink:0;filter:drop-shadow(0 2px 4px rgba(0,0,0,.35))}
  header h1{font-size:1.35rem;line-height:1.15}
  header .sub{font-size:.8rem;opacity:.92}
  header .desde{color:var(--amarelo);font-weight:700;font-style:italic}
  .ciclo{background:var(--preto);color:var(--amarelo);text-align:center;
    font-size:.78rem;padding:5px;font-weight:600;letter-spacing:.3px}
  main{max-width:760px;margin:0 auto;padding:14px}
  .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:14px}
  .card{background:#fff;border-radius:12px;padding:12px 14px;box-shadow:0 1px 4px rgba(0,0,0,.08);
    border-top:4px solid var(--azul)}
  .card .rotulo{font-size:.68rem;text-transform:uppercase;letter-spacing:.6px;color:#777;font-weight:700}
  .card .valor{font-size:1.15rem;font-weight:800;margin-top:3px}
  .card .extra{font-size:.72rem;color:#999}
  .card.ouro{border-top-color:var(--amarelo)}
  nav{display:flex;gap:6px;margin-bottom:12px;flex-wrap:wrap}
  nav button{flex:1;min-width:100px;padding:10px 6px;border:none;border-radius:10px;background:#fff;
    font-weight:700;font-size:.82rem;cursor:pointer;color:#555;box-shadow:0 1px 3px rgba(0,0,0,.08)}
  nav button.ativo{background:var(--azul);color:#fff}
  section{display:none;background:#fff;border-radius:12px;padding:14px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
  section.ativa{display:block}
  h2{font-size:1rem;margin-bottom:10px;color:var(--azul-escuro)}
  table{width:100%;border-collapse:collapse;font-size:.85rem}
  th{text-align:left;font-size:.68rem;text-transform:uppercase;letter-spacing:.5px;color:#888;
    padding:6px 8px;border-bottom:2px solid var(--cinza)}
  td{padding:7px 8px;border-bottom:1px solid var(--cinza)}
  td.num,th.num{text-align:center}
  tr.top1{background:#fff9d6}
  tr.top2{background:#f4f6f8}
  tr.top3{background:#fdf1e3}
  .pos{font-weight:800;color:#999;width:34px}
  .medalha{font-size:1rem}
  .chip{display:inline-block;padding:2px 9px;border-radius:20px;font-size:.7rem;font-weight:700;color:#fff;white-space:nowrap}
  .chip.emdia{background:var(--verde)}
  .chip.atrasado{background:var(--vermelho)}
  .chip.aberto{background:#e08e0b}
  .chip.isento{background:#9aa4ab}
  .fiel{color:var(--verde);font-weight:800}
  .placar{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
  .placar span{background:var(--cinza);border-radius:8px;padding:4px 9px;font-size:.75rem;font-weight:600}
  .quadro{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}
  .qtime{flex:1;min-width:110px;border-radius:10px;padding:8px;text-align:center;font-size:.75rem;font-weight:700}
  .qtime .ved{font-size:.95rem}
  .t-amarelo{background:#fff3a1}.t-azul{background:#c3e5f5}.t-rosa{background:#f8d3dd}
  .destaques{display:flex;gap:10px;margin-top:10px;flex-wrap:wrap}
  .destaques div{flex:1;min-width:130px;border-radius:10px;padding:8px;text-align:center;font-size:.78rem}
  .cheia-box{background:#fff9d6;border:1px solid var(--amarelo)}
  .murcha-box{background:#f6e8e8;border:1px solid #d9b5b5}
  footer{text-align:center;font-size:.7rem;color:#999;margin-top:16px}
  .caixa-pos{color:var(--verde)}.caixa-neg{color:var(--vermelho)}
  .pixbox{display:flex;gap:12px;align-items:center;background:linear-gradient(135deg,#eaf7ef,#f2f5f7);
    border:1px solid #cfe6d8;border-radius:12px;padding:12px;margin-bottom:14px;flex-wrap:wrap}
  .pixtxt{flex:1;min-width:180px}
  .pixtxt b{font-size:.95rem}
  .pixsub{font-size:.72rem;color:#777;margin:2px 0 8px}
  .pixkey{font-family:monospace;font-size:.72rem;background:#fff;border:1px solid #ddd;
    border-radius:6px;padding:6px 8px;word-break:break-all;color:#444}
  .pixbtns{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}
  .pixbtns button{border:none;background:var(--azul);color:#fff;font-weight:700;font-size:.75rem;
    padding:8px 10px;border-radius:8px;cursor:pointer}
  .pixok{font-size:.72rem;color:var(--verde);font-weight:700;margin-top:6px;min-height:14px}
  .pixqr{width:130px;height:130px;background:#fff;border-radius:8px;padding:4px;flex-shrink:0}
  .rsvp-form{background:var(--cinza);border-radius:12px;padding:14px;margin-bottom:14px}
  #rsvp-nome{width:100%;padding:11px;border-radius:9px;border:1px solid #ccc;font-size:.95rem;background:#fff}
  .rsvp-btns{display:flex;gap:8px;margin-top:10px}
  .rsvp-btns button{flex:1;border:none;border-radius:10px;padding:13px;font-weight:800;font-size:.95rem;cursor:pointer;color:#fff}
  .bt-vou{background:var(--verde)}.bt-nao{background:#9aa4ab}
  .rsvp-msg{margin-top:9px;font-size:.82rem;font-weight:700;min-height:18px;text-align:center}
  .rsvp-msg.ok{color:var(--verde)}.rsvp-msg.erro{color:var(--vermelho)}
  .rsvp-trava{background:#fdecea;border:1px solid #f0b8b1;color:#9b2c20;border-radius:10px;padding:10px 12px;margin-top:10px;font-size:.82rem;font-weight:800;text-align:center;line-height:1.35}
  .rsvp-btns button:disabled{opacity:.42;cursor:not-allowed;box-shadow:none}
  .rsvp-listas{display:flex;gap:10px;flex-wrap:wrap}
  .rsvp-col{flex:1;min-width:140px;background:#fff;border-radius:12px;padding:10px 12px;box-shadow:0 1px 4px rgba(0,0,0,.06)}
  .rsvp-col h3{font-size:.85rem;margin-bottom:6px}
  .cab-vou{color:var(--verde)}.cab-nao{color:#888}.cab-pend{color:#e08e0b}
  .rsvp-col ul{list-style:none}
  .rsvp-col li{padding:5px 0;border-bottom:1px solid var(--cinza);font-size:.88rem}
  .rsvp-col li.vazio{color:#bbb;font-style:italic;border:none}
</style>
</head>
<body>
<header>
  __LOGO__
  <div>
    <h1>REA — Racha Entre Amigos</h1>
    <div class="sub"><span class="desde">Desde 1998</span> · Sábados às 16h30</div>
  </div>
</header>
<div class="ciclo" id="ciclo"></div>
<main>
  <div class="cards" id="cards"></div>

  <nav>
    <button data-aba="presenca" class="ativo">✅ Presença</button>
    <button data-aba="times">👥 Times</button>
    <button data-aba="craque">🏆 Craque</button>
    <button data-aba="hall">👑 Campeões</button>
    <button data-aba="artilharia">⚽ Artilharia</button>
    <button data-aba="fiel">⭐ Atleta Fiel</button>
    <button data-aba="estat">📊 Estatísticas</button>
    <button data-aba="fin">💰 Financeiro</button>
    <button data-aba="pagar">💳 Pagar</button>
    <button data-aba="boteco">🍺 Boteco</button>
    <button data-aba="ultimo">📋 Último racha</button>
  </nav>

  <section id="presenca" class="ativa">
    <h2 id="presenca-tit">✅ Confirmar presença</h2>
    <div class="rsvp-form">
      <select id="rsvp-nome"></select>
      <div class="rsvp-btns">
        <button id="rsvp-vou" class="bt-vou">✅ Vou jogar</button>
        <button id="rsvp-nao" class="bt-nao">❌ Não vou</button>
      </div>
      <div class="rsvp-msg" id="rsvp-msg"></div>
      <div class="rsvp-trava" id="rsvp-trava" style="display:none"></div>
    </div>
    <div class="rsvp-listas">
      <div class="rsvp-col">
        <h3 class="cab-vou">✅ Confirmados (<span id="n-vou">0</span>)</h3>
        <ul id="lst-vou"></ul>
      </div>
      <div class="rsvp-col">
        <h3 class="cab-nao">❌ Não vão (<span id="n-nao">0</span>)</h3>
        <ul id="lst-nao"></ul>
      </div>
      <div class="rsvp-col">
        <h3 class="cab-pend">⏳ Ainda não confirmaram (<span id="n-pend">0</span>)</h3>
        <ul id="lst-pend"></ul>
      </div>
    </div>
    <p style="font-size:.72rem;color:#888;margin-top:10px">
      Confirme até as <b>13h de sábado</b>. Às 13h a lista fecha: quem não respondeu entra
      como “não vou” e <b>ninguém mais mexe até o fim do sábado</b> — é com essa lista que
      os times são sorteados. No domingo abre de novo, já para o sábado seguinte.
      Quem confirma e falta paga multa de R$ 20.
      Quem está devendo o mês anterior não confirma a partir do 2º sábado do mês.</p>
  </section>

  <section id="times">
    <style>
      .times-grid{display:flex;flex-wrap:wrap;gap:12px}
      .time-card{flex:1 1 240px;background:#fff;border-radius:12px;padding:12px 14px;
                 box-shadow:0 1px 4px rgba(0,0,0,.08);border-top:6px solid #999}
      .tc-azul{border-top-color:#1e88e5}.tc-amarelo{border-top-color:#fdd835}
      .tc-rosa{border-top-color:#ec407a}.tc-vasco{border-top-color:#111}
      .time-card h3{margin:0 0 8px;font-size:1rem}
      .time-card ul{list-style:none;margin:0;padding:0}
      .time-card li{padding:4px 0;border-bottom:1px dashed #eee;display:flex;gap:8px;align-items:center}
      .time-card li:last-child{border-bottom:0}
      .fpts{min-width:26px;text-align:right;font-weight:bold;color:#1a5fb4}
      .fstar{color:#e6a700}
      .pos{font-size:.7rem;color:#888;border:1px solid #ddd;border-radius:6px;padding:0 5px}
      .res-tag{font-size:.65rem;color:#a06000;background:#fff3d6;border-radius:6px;
               padding:1px 6px;margin-left:auto;white-space:nowrap}
      .fiel-li{background:#fff8e1}
    </style>
    <h2 id="times-tit">👥 Times de sábado</h2>
    <div class="times-grid" id="times-grid"></div>
    <p style="font-size:.72rem;color:#888;margin-top:10px">
      Número na frente = <b>pontos de Atleta Fiel</b> (últimos 8 sábados). ⭐ = Atleta Fiel.
      🧤 = goleiro. Quem tem <b>menos pontos</b> no time começa como
      <b>⏳ Reserva (Atleta Fiel)</b> e entra na sequência.</p>
  </section>

  <section id="craque">
    <h2 id="h2-craque">🏆 Craque do REA</h2>
    <p id="craque-sub" style="font-size:.72rem;color:#888;margin:-6px 0 10px"></p>
    <table><thead><tr><th></th><th>Atleta</th><th class="num">Pontos</th></tr></thead><tbody id="tb-craque"></tbody></table>
  </section>

  <section id="hall">
    <h2>👑 Hall dos Campeões</h2>
    <div id="hall-lista"></div>
    <p style="font-size:.72rem;color:#888;margin-top:10px">
      Cada ciclo do Craque do REA fecha com um campeão. Quando o ciclo novo começa o
      ranking zera — aqui fica o registro de quem levou.</p>
  </section>

  <section id="artilharia">
    <h2>⚽ Artilharia 2026</h2>
    <table><thead><tr><th></th><th>Atleta</th><th class="num">Gols</th></tr></thead><tbody id="tb-artilharia"></tbody></table>
  </section>

  <section id="fiel">
    <h2>⭐ Atleta Fiel — pontos dos últimos 8 sábados</h2>
    <table><thead><tr><th>Atleta</th><th class="num">Pontos</th><th class="num">Atleta Fiel</th></tr></thead>
      <tbody id="tb-fiel"></tbody></table>
    <p style="font-size:.72rem;color:#888;margin-top:8px">
      Presença vale 2 pontos + 1 de pontualidade (chegar antes das 16h). Quem tem mais pontos tem preferência
      para começar jogando. ⭐ Atleta Fiel = presente nos últimos 8 sábados (mesmo sem jogar) — só é substituído se quiser.</p>
  </section>

  <section id="estat">
    <h2>📊 Estatísticas 2026</h2>
    <table><thead><tr><th>Atleta</th><th class="num">Pts Vit/racha</th>
      <th class="num">Pts Vit.</th><th class="num">Pres.</th>
      <th class="num">Pontual</th><th class="num">Cartões</th><th class="num">🏅Cheia</th>
      <th class="num">🎈Murcha</th><th class="num">Fiel</th></tr></thead>
      <tbody id="tb-estat"></tbody></table>
    <p style="font-size:.72rem;color:#888;margin-top:8px">
      <b>Pts Vit/racha</b> = pontos de vitória divididos pelas presenças — quanto o atleta
      rende por sábado que vem, independente de ter chegado no horário.
      <b>Pts Vit.</b> = total no ano (vitória vale 2, empate 1).
      Atleta Fiel = presente nos últimos 8 sábados (só é substituído se quiser).</p>
  </section>

  <section id="fin">
    <div class="pixbox">
      <div class="pixtxt">
        <b>💳 Quer pagar sua mensalidade?</b>
        <div class="pixsub">Use a aba <b>Pagar</b> — cada atleta tem seu Pix próprio
          e a baixa é <b>automática</b> no painel.</div>
        <div class="pixbtns">
          <button id="btn-ir-pagar">💳 Ir para Pagar</button>
        </div>
      </div>
    </div>
    <h2>💰 Financeiro — mês atual</h2>
    <table><thead><tr><th>Atleta</th><th class="num">Situação</th><th class="num">Saldo (R$)</th></tr></thead>
      <tbody id="tb-fin"></tbody></table>
    <p style="font-size:.72rem;color:#888;margin-top:8px">
      🟢 Em dia · 🟠 Mês em aberto (mensalidade atual, prazo até o fim do mês) · 🔴 Atrasado (deve mês anterior).<br>
      Mensalidade R$ 90 até o fim do mês (R$ 120 em atraso). Quem está devendo não joga a partir do 2º sábado do mês.</p>
  </section>

  <section id="pagar">
    <h2>💳 Pagar minha mensalidade</h2>
    <div class="rsvp-form">
      <select id="pagar-nome"></select>
      <div class="rsvp-msg" id="pagar-msg">Escolha seu nome para ver seu Pix.</div>
    </div>
    <div class="pixbox" id="pagar-card" style="display:none">
      <div class="pixtxt">
        <b>Mensalidade <span id="pagar-mes"></span></b>
        <div class="pixsub">Valor: <b id="pagar-valor"></b></div>
        <div class="pixsub" id="pagar-extrato" style="margin:6px 0"></div>
        <div class="pixkey" id="pagar-copia"></div>
        <div class="pixbtns">
          <button id="btn-copia-pix">📋 Copiar código Pix</button>
          <button id="btn-outro-valor">💭 Pagar outro valor</button>
        </div>
        <div class="pixok" id="pagar-ok"></div>
      </div>
      <img class="pixqr" id="pagar-qr" alt="QR Pix da sua mensalidade">
    </div>
    <p style="font-size:.72rem;color:#888;margin-top:8px">
      Cada atleta tem um <b>Pix próprio</b> — ao pagar, sua mensalidade recebe baixa
      <b>automática</b> no painel. Mensalidade R$ 90 (R$ 120 em atraso).<br>
      💡 <b>Quer pagar outro valor?</b> Toque em <b>"Pagar outro valor"</b> e digite quanto quer
      pagar agora (uma parte da dívida ou um adiantamento). Se sobrar saldo, um novo QR aparece aqui
      automaticamente.</p>
  </section>

  <section id="boteco">
    <style>
      .bt-cat{margin:14px 0 6px;font-weight:bold;color:#1a5fb4;font-size:.9rem}
      .bt-item{display:flex;align-items:center;gap:10px;padding:7px 0;border-bottom:1px dashed #eee}
      .bt-nome{flex:1}
      .bt-preco{color:#1a5fb4;font-weight:bold;min-width:62px;text-align:right}
      .bt-est{font-size:.68rem;color:#999;min-width:54px;text-align:right}
      .bt-qtd{min-width:22px;text-align:center;font-weight:bold}
      .bt-b{width:30px;height:30px;border-radius:50%;border:1px solid #cfd8e3;background:#fff;
            font-size:1rem;font-weight:bold;cursor:pointer;line-height:1}
      .bt-b:disabled{opacity:.3}
      .bt-bar{position:sticky;bottom:0;background:#fff;border-top:2px solid #1a5fb4;padding:10px 0;margin-top:10px}
      .bt-total{font-size:1.1rem;font-weight:bold}
      #bt-enviar{background:#1a5fb4;color:#fff;border:0;border-radius:8px;padding:10px 16px;
                 font-weight:bold;cursor:pointer}
      #bt-enviar:disabled{opacity:.4}
      .bt-esgotado{opacity:.45}
    </style>
    <h2>🍺 Boteco do REA</h2>
    <div class="rsvp-form">
      <select id="bt-nome"></select>
      <div class="rsvp-msg" id="bt-msg">Escolha seu nome e marque o que pegou.</div>
    </div>
    <div id="bt-lista"></div>
    <div id="bt-resenha" style="font-size:.82rem;color:#555;margin-top:16px;line-height:1.5"></div>
    <h3 style="margin-top:22px;font-size:1rem">🧾 Quem ainda deve o boteco</h3>
    <table><thead><tr><th>Atleta</th><th>O que falta pagar</th><th class="num">Em aberto</th></tr></thead>
      <tbody id="bt-extrato"></tbody></table>
    <div id="bt-pagos" style="font-size:.75rem;color:#777;margin-top:8px"></div>
    <div class="bt-bar">
      <div style="display:flex;align-items:center;gap:12px">
        <span class="bt-total">Total: <span id="bt-total">R$ 0,00</span></span>
        <button id="bt-enviar" disabled>✅ Lançar na minha conta</button>
      </div>
      <div class="rsvp-msg" id="bt-ok"></div>
    </div>
    <p style="font-size:.72rem;color:#888;margin-top:10px">
      O que você consumir entra na sua conta e é cobrado junto com a mensalidade (aba 💳 Pagar).
      <b>Pague até o sábado seguinte</b> — consumo em aberto bloqueia a confirmação de presença.
      Limite de R$ <span id="bt-teto">100</span> em aberto.</p>
  </section>

  <section id="ultimo">
    <h2 id="ultimo-titulo">📋 Último racha</h2>
    <div class="quadro" id="quadro"></div>
    <div class="placar" id="placar"></div>
    <div class="destaques">
      <div class="cheia-box">🏅 <b>Bola Cheia</b><br><span id="cheia"></span></div>
      <div class="murcha-box">🎈 <b>Bola Murcha</b><br><span id="murcha"></span></div>
    </div>
  </section>

  <footer id="rodape"></footer>
</main>
<script>
const D = __DADOS__;
const fmt = n => n.toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:2});
document.getElementById('ciclo').textContent = D.aviso_topo;

// cards
const lider = D.ranking.craque[0], art = D.ranking.artilharia[0];
const CIC = D.ciclo || {};
document.getElementById('cards').innerHTML = `
  <div class="card ouro"><div class="rotulo">${CIC.encerrado?'👑 Campeão do '+CIC.numero+'º ciclo':'🏆 Craque do REA'}</div>
    <div class="valor">${lider.nome}</div><div class="extra">${lider.total} pontos</div></div>
  <div class="card"><div class="rotulo">⚽ Artilheiro</div>
    <div class="valor">${art.nome}</div><div class="extra">${art.total} gols</div></div>
  <div class="card"><div class="rotulo">✅ Atletas fiéis</div>
    <div class="valor">${D.ranking.fieis.length}</div><div class="extra">${D.ranking.fieis.join(', ')||'—'}</div></div>`;

// tabelas de ranking
function tabelaRank(id, itens, unidade){
  const medals = ['🥇','🥈','🥉'];
  document.getElementById(id).innerHTML = itens.map((x,i)=>`
    <tr class="${i<3?'top'+(i+1):''}">
      <td class="pos">${i<3?'<span class=medalha>'+medals[i]+'</span>':(i+1)+'º'}</td>
      <td>${x.nome}</td><td class="num"><b>${x.total}</b></td></tr>`).join('');
}
tabelaRank('tb-craque', D.ranking.craque);
tabelaRank('tb-artilharia', D.ranking.artilharia);

// Craque: o titulo diz de que ciclo e a tabela, e se ele ja fechou. Sai daqui e nao
// do HTML para ninguem precisar lembrar de editar o texto na virada do ciclo.
if (CIC.numero) {
  document.getElementById('h2-craque').textContent =
    (CIC.encerrado?'👑':'🏆') + ' Craque do REA — ' + CIC.numero + 'º ciclo'
    + (CIC.encerrado?' (encerrado)':'');
  document.getElementById('craque-sub').textContent =
    CIC.periodo + (CIC.encerrado?' · classificação final':' · em disputa');
}

// Hall dos Campeoes: o mais recente em cima
document.getElementById('hall-lista').innerHTML = (D.hall||[]).slice().reverse().map(h=>`
  <div class="card ouro" style="margin-bottom:10px">
    <div class="rotulo">👑 ${h.ciclo} · ${h.periodo} · ${h.rachas} rachas</div>
    <div class="valor">${h.campeao}</div>
    <div class="extra">${h.pontos} pontos · 2º ${h.vice} (${h.pontos_vice})</div>
  </div>`).join('') || '<p class="vazio">—</p>';

// atleta fiel
document.getElementById('tb-fiel').innerHTML = D.ranking.fiel_tab.map(x=>`
  <tr${x.fiel?' style="background:#e8f6ee"':''}><td>${x.nome}</td>
  <td class="num"><b>${x.pontos}</b></td>
  <td class="num">${x.fiel?'<span class="fiel">⭐ Fiel</span>':''}</td></tr>`).join('');

// estatísticas
document.getElementById('tb-estat').innerHTML = D.ranking.estatisticas.map(x=>`
  <tr><td>${x.nome}</td>
  <td class="num"><b>${(x.media_vit||0).toFixed(1).replace('.',',')}</b></td>
  <td class="num">${x.vitorias}</td><td class="num">${x.presencas}</td>
  <td class="num">${x.pontualidade}</td><td class="num">${x.cartoes||''}</td>
  <td class="num">${x.cheia||''}</td><td class="num">${x.murcha||''}</td>
  <td class="num">${x.fiel?'<span class=fiel>✔</span>':''}</td></tr>`).join('');

// presença ao vivo
const RSVP_URL = D.rsvp_url, ROSTER = D.roster;
const ATRASADOS = new Set(D.financeiro.filter(x=>x.situacao==='Atrasado').map(x=>x.nome));
let sabadoAtual = '';
const selNome = document.getElementById('rsvp-nome');
selNome.innerHTML = '<option value="">— escolha seu nome —</option>' +
  ROSTER.map(n=>`<option>${n}</option>`).join('');
const nomeSalvo = localStorage.getItem('rea_nome');
if (nomeSalvo && ROSTER.includes(nomeSalvo)) selNome.value = nomeSalvo;

function ordinalSab(txt){ return Math.floor((parseInt(txt.split('/')[0],10)-1)/7)+1; }
function rsvpMsg(t,cls){ const e=document.getElementById('rsvp-msg'); e.textContent=t; e.className='rsvp-msg '+(cls||''); }
function pintarLista(d){
  sabadoAtual = d.sabado;
  document.getElementById('presenca-tit').textContent = '✅ Confirmar presença — sábado ' + d.sabado;
  // ordem por posição (goleiro, zagueiro, volante, meia, atacante) e rótulo da posição
  const POSI = D.posicoes || {};
  const POS_ORD = {GOL:0, ZAG:1, VOL:2, MEI:3, ATA:4};
  const porPos = (a,b)=> (POS_ORD[POSI[a]]??9)-(POS_ORD[POSI[b]]??9) || a.localeCompare(b,'pt');
  const li = n => `<li>${n}${POSI[n]?` <span class="pos">${POSI[n]}</span>`:''}</li>`;
  const vou = (d.vou||[]).filter(n=>ROSTER.includes(n)).sort(porPos);
  const nao = (d.naovou||[]).filter(n=>ROSTER.includes(n)).sort(porPos);
  document.getElementById('n-vou').textContent = vou.length;
  document.getElementById('n-nao').textContent = nao.length;
  document.getElementById('lst-vou').innerHTML = vou.length? vou.map(li).join('') : '<li class="vazio">ninguém ainda</li>';
  document.getElementById('lst-nao').innerHTML = nao.length? nao.map(li).join('') : '<li class="vazio">—</li>';
  // quem ainda não respondeu (nem Vou nem Não vou)
  const respondeu = new Set([...vou, ...nao]);
  const pend = ROSTER.filter(n=>!respondeu.has(n)).sort(porPos);
  document.getElementById('n-pend').textContent = pend.length;
  document.getElementById('lst-pend').innerHTML = pend.length? pend.map(li).join('') : '<li class="vazio">todos responderam! 🎉</li>';
}
function carregarPresenca(){
  fetch(RSVP_URL+'?action=list').then(r=>r.json()).then(pintarLista).catch(()=>rsvpMsg('',''));
}
// trava de horario: das 13h as 19h de sabado a lista esta fechada.
// Por que existe: as 13h o presenca_auto marca "Nao vou" para quem nao respondeu e os times
// sao sorteados em cima disso. Em 14/11/2026 varios confirmaram DEPOIS do sorteio e os times
// ficaram errados. A hora e sempre a de Brasilia, nao a do celular - celular com fuso trocado
// nao fura a trava. A janela vai das 13h a meia-noite: reabre junto com a virada da lista
// no Apps Script, entao quando libera ja e para o sabado seguinte.
// TRAVA_FIM = 24: vai ate a meia-noite, porque e so na virada do domingo que o Apps
// Script passa a apontar o sabado seguinte. Soltar as 19h gravava na lista do sabado
// que ja tinha acontecido, e a resposta sumia na virada.
const TRAVA_INI = 13, TRAVA_FIM = 24;
function agoraSP(){
  try{
    const p = new Intl.DateTimeFormat('en-GB', {timeZone:'America/Sao_Paulo',
      weekday:'short', hour:'2-digit', minute:'2-digit', hour12:false}).formatToParts(new Date());
    const g = t => (p.find(x=>x.type===t)||{}).value;
    return {sabado: g('weekday')==='Sat', h: parseInt(g('hour'),10)};
  }catch(e){                       // navegador sem suporte a timeZone: cai no relogio local
    const d = new Date();
    return {sabado: d.getDay()===6, h: d.getHours()};
  }
}
function motivoTrava(){
  const a = agoraSP();
  if(!a.sabado || a.h < TRAVA_INI || a.h >= TRAVA_FIM) return '';
  return 'Lista fechada. Às ' + TRAVA_INI + 'h a presença trava e os times são sorteados '
       + 'com quem estava confirmado. Volta a abrir no domingo, já para o próximo sábado.';
}
function pintarTrava(){
  const m = motivoTrava(), av = document.getElementById('rsvp-trava');
  document.getElementById('rsvp-vou').disabled = !!m;
  document.getElementById('rsvp-nao').disabled = !!m;
  av.textContent = m ? '🔒 ' + m : '';
  av.style.display = m ? 'block' : 'none';
}
function enviarRSVP(resp){
  const nome = selNome.value;
  const trava = motivoTrava();
  if(trava){ pintarTrava(); rsvpMsg('🔒 ' + trava, 'erro'); return; }
  if(!nome){ rsvpMsg('Escolha seu nome primeiro 😉','erro'); return; }
  localStorage.setItem('rea_nome', nome);
  // boteco: consumo de sábados anteriores em aberto trava a confirmação (vence em 1 semana)
  const cons = (D.consumo_aberto||{})[nome] || 0;
  if(resp==='Vou' && cons > 0){
    rsvpMsg('🍺 Você tem R$ '+fmt(cons)+' de consumo do boteco em aberto. '
            +'Pague na aba 💳 Pagar para liberar sua presença.','erro');
    return;
  }
  // divida acima do limite trava a confirmacao. A conta e o saldo em aberto do mes, o
  // mesmo da aba Financeiro. Quem passar por aqui (aba antiga, chamada direta na URL) e
  // desfeito no servidor pelo trava_presenca.py, que avisa o Mateus no Telegram.
  const dev = (D.devedores_trava||{})[nome] || 0;
  if(resp==='Vou' && dev > 0){
    rsvpMsg('💳 Você está devendo R$ '+fmt(dev)+'. Acima de R$ '+fmt(D.trava_presenca||90)
            +' a presença fica travada — acerte na aba 💳 Pagar que libera na hora.','erro');
    return;
  }
  if(resp==='Vou' && ATRASADOS.has(nome) && ordinalSab(sabadoAtual)>=2){
    rsvpMsg('⚠️ Você está devendo o mês anterior — acerte o Pix pra poder jogar.','erro'); return;
  }
  rsvpMsg('enviando…','');
  fetch(RSVP_URL+'?action=rsvp&atleta='+encodeURIComponent(nome)+'&resposta='+encodeURIComponent(resp))
    .then(r=>r.json()).then(d=>{ pintarLista(d); rsvpMsg(resp==='Vou'?'✅ Presença confirmada!':'Ok, anotado que não vai.','ok'); })
    .catch(()=>rsvpMsg('Falhou, tenta de novo.','erro'));
}
document.getElementById('rsvp-vou').onclick=()=>enviarRSVP('Vou');
document.getElementById('rsvp-nao').onclick=()=>enviarRSVP('Não vou');
carregarPresenca();
pintarTrava();
setInterval(pintarTrava, 30000);   // pega a virada das 13h e das 19h com a aba aberta
document.addEventListener('visibilitychange', ()=>{ if(!document.hidden) pintarTrava(); });

// atalho Financeiro -> aba Pagar
document.getElementById('btn-ir-pagar').onclick = ()=>{
  document.querySelector('nav button[data-aba="pagar"]').click();
  window.scrollTo({top:0, behavior:'smooth'});
};

// financeiro
const CLS_SITUACAO = {'Em dia':'emdia','Atrasado':'atrasado','Mês em aberto':'aberto','Isento':'isento'};
document.getElementById('tb-fin').innerHTML = D.financeiro.map(x=>`
  <tr><td>${x.nome}</td>
    <td class="num"><span class="chip ${CLS_SITUACAO[x.situacao]}">${x.situacao}</span></td>
    <td class="num">${x.situacao==='Isento'?'—':'R$ '+fmt(x.saldo)}</td></tr>`).join('');

// pagar mensalidade (cobrança individual via Pix)
const COB = D.cobrancas || {mes:'', itens:[]};
const cobMap = {}; COB.itens.forEach(i=>cobMap[i.nome]=i);
const selPag = document.getElementById('pagar-nome');
const pagCard = document.getElementById('pagar-card');
const pagMsg = document.getElementById('pagar-msg');
if(!COB.itens.length){
  pagMsg.textContent = 'As cobranças do mês aparecem aqui assim que forem geradas. 😉';
  selPag.style.display = 'none';
} else {
  selPag.innerHTML = '<option value="">— escolha seu nome —</option>' +
    COB.itens.map(i=>`<option>${i.nome}</option>`).join('');
  const salvo = localStorage.getItem('rea_nome');
  if(salvo && cobMap[salvo]) selPag.value = salvo;
}
function mostrarCobranca(){
  const it = cobMap[selPag.value];
  if(!it){ pagCard.style.display='none'; if(COB.itens.length) pagMsg.textContent='Escolha seu nome para ver seu Pix.'; return; }
  localStorage.setItem('rea_nome', selPag.value);
  pagMsg.textContent = '';
  pagCard.style.display = '';
  document.getElementById('pagar-mes').textContent = COB.mes;
  document.getElementById('pagar-valor').textContent = 'R$ ' + it.valor;
  document.getElementById('pagar-copia').textContent = it.copia;
  // extrato: quanto do valor é boteco
  const bt = ((D.boteco||{}).atletas||[]).find(a=>a.nome===selPag.value);
  const ext = document.getElementById('pagar-extrato');
  if(bt && bt.total>0){
    ext.innerHTML = '🍺 <b>Boteco:</b> R$ '+fmt(bt.total)+' ('
      + bt.itens.map(x=>x.qtd+'x '+x.produto).join(', ') + ')'
      + (bt.aberto>0 ? ' — <b>em aberto: R$ '+fmt(bt.aberto)+'</b>' : ' — ✅ pago');
  } else { ext.innerHTML=''; }
  const qr = document.getElementById('pagar-qr');
  const ok = document.getElementById('pagar-ok');
  const btn = document.getElementById('btn-copia-pix');
  if(it.pago){
    qr.style.display='none'; btn.style.display='none';
    ok.innerHTML = it.credito > 0
      ? '✅ <b>Tudo em dia!</b> E você ainda tem <b>R$ ' + fmt(it.credito)
        + '</b> de crédito — já abatido das próximas mensalidades e do boteco.'
      : '✅ <b>Pago!</b> Tudo em dia.';
  } else if(it.sem_cobranca){
    // sem QR emitido (ex.: isento que consumiu) -> gera na hora
    qr.style.display='none'; btn.style.display='none';
    ok.innerHTML = '<button id="btn-gerar-pix" style="background:#1a5fb4;color:#fff;border:0;'
      + 'border-radius:8px;padding:8px 14px;font-weight:bold;cursor:pointer">'
      + '💳 Gerar meu Pix de R$ '+it.valor+'</button>';
    document.getElementById('btn-gerar-pix').onclick = ()=>{
      const v = parseFloat(String(it.valor).replace(',','.'));
      ok.textContent='⏳ Gerando...';
      fetch('/pix-racha/cobranca',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({atleta:selPag.value.toUpperCase(), valor:v})})
        .then(r=>r.json()).then(d=>{
          if(!d.ok){ ok.textContent='❌ '+(d.erro||'falhou'); return; }
          it.copia = d.copia;
          document.getElementById('pagar-copia').textContent = d.copia;
          btn.style.display='';
          ok.innerHTML='✅ Pix gerado! Toque em <b>Copiar código Pix</b>.';
        }).catch(()=>{ ok.textContent='❌ Falhou. Tente de novo.'; });
    };
  } else {
    qr.style.display=''; qr.src = it.qr; btn.style.display=''; ok.textContent='';
  }
}
if(COB.itens.length){
  selPag.addEventListener('change', mostrarCobranca);
  if(selPag.value) mostrarCobranca();
}
document.getElementById('btn-copia-pix').onclick = ()=>{
  const it = cobMap[selPag.value]; if(!it) return;
  navigator.clipboard.writeText(it.copia).then(()=>{
    const el=document.getElementById('pagar-ok');
    el.textContent='✅ Código Pix copiado! Cole no seu banco.';
    setTimeout(()=>{el.textContent='';},2500);
  });
};

// pagar um valor diferente (parcial ou adiantado) -> gera um QR sob medida
document.getElementById('btn-outro-valor').onclick = ()=>{
  const nome = selPag.value; if(!nome) return;
  const ok = document.getElementById('pagar-ok');
  const txt = prompt('Quanto você quer pagar agora? (ex.: 50 ou 120)');
  if(txt===null) return;
  const v = parseFloat(String(txt).replace(',','.'));
  if(!(v>=1)){ ok.textContent='❌ Valor inválido.'; return; }
  ok.textContent='⏳ Gerando seu Pix de R$ '+v.toFixed(2).replace('.',',')+'...';
  fetch('/pix-racha/cobranca',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({atleta:nome.toUpperCase(), valor:v})})
    .then(r=>r.json()).then(d=>{
      if(!d.ok){ ok.textContent='❌ '+(d.erro||'não consegui gerar'); return; }
      document.getElementById('pagar-copia').textContent = d.copia;
      document.getElementById('pagar-valor').textContent = 'R$ '+v.toFixed(2).replace('.',',')+' (valor escolhido)';
      document.getElementById('pagar-qr').style.display='none';
      ok.innerHTML = '✅ Pix de R$ '+v.toFixed(2).replace('.',',')+' gerado! Toque em <b>Copiar código Pix</b> e cole no banco.';
      cobMap[nome] = Object.assign({}, cobMap[nome]||{}, {copia:d.copia});
    }).catch(()=>{ ok.textContent='❌ Falhou. Tente de novo.'; });
};

// último racha
const U = D.ultimo_racha;
document.getElementById('ultimo-titulo').textContent = '📋 Último racha — ' + U.data;
document.getElementById('quadro').innerHTML = U.quadro.map(q=>`
  <div class="qtime t-${q.time.toLowerCase()}">${q.time}<br>
  <span class="ved">${q.v}V ${q.e}E ${q.d}D</span><br>${q.gols} gols</div>`).join('');
document.getElementById('placar').innerHTML = U.partidas.map((p,i)=>`<span>${i+1}· ${p}</span>`).join('');
document.getElementById('cheia').textContent = U.bola_cheia;
document.getElementById('murcha').textContent = U.bola_murcha;

// times de sábado (montados pelo bot)
const TM = D.times || {sabado:'', times:[]};
if(TM.times.length){
  document.getElementById('times-tit').textContent = '👥 Times — sábado ' + TM.sabado;
  document.getElementById('times-grid').innerHTML = TM.times.map(t=>{
    const row = a => `<li class="${a.fiel?'fiel-li':''}"><span class="fpts">${a.fiel_pts}</span>`+
      `<span class="fstar">${a.fiel?'⭐':''}</span>`+
      `<span>${a.goleiro?'🧤 ':''}${a.nome}</span><span class="pos">${a.pos}</span>`+
      `${a.titular?'':'<span class="res-tag">⏳ Reserva (Atleta Fiel)</span>'}</li>`;
    return `<div class="time-card tc-${t.cor.toLowerCase()}"><h3>${t.cor.toUpperCase()}</h3>`+
      `<ul>${t.atletas.map(row).join('')}</ul></div>`;
  }).join('');
} else {
  document.getElementById('times-grid').innerHTML =
    '<p style="color:#888">Os times aparecem aqui assim que forem montados (normalmente no sábado, após as confirmações). 😉</p>';
}

// boteco
const btSel = document.getElementById('bt-nome');
btSel.innerHTML = '<option value="">— escolha seu nome —</option>' +
  ROSTER.map(n=>`<option>${n}</option>`).join('');
const btNomeSalvo = localStorage.getItem('rea_nome');
if(btNomeSalvo && ROSTER.includes(btNomeSalvo)) btSel.value = btNomeSalvo;
let BT_PROD = [], BT_CART = {};
function btTotal(){
  let t = 0;
  BT_PROD.forEach(p=>{ t += (BT_CART[p.produto]||0) * p.preco; });
  document.getElementById('bt-total').textContent = 'R$ ' + fmt(t);
  document.getElementById('bt-enviar').disabled = !(t>0 && btSel.value);
  return t;
}
function btTetoTexto(){
  const t = D.bar_teto;                    // vem do .env, nao fica escrito na mao no HTML
  const el = document.getElementById('bt-teto');
  if(el && t) el.textContent = fmt(t).replace(',00','');
}
btTetoTexto();
function btRender(){
  const cats = [...new Set(BT_PROD.map(p=>p.categoria))];
  document.getElementById('bt-lista').innerHTML = cats.map(c=>{
    const itens = BT_PROD.filter(p=>p.categoria===c).map(p=>{
      const q = BT_CART[p.produto]||0;
      const semEst = p.controla===false;           // resenha: servico, nao tem prateleira
      const fora = !semEst && p.estoque<=0;
      return `<div class="bt-item ${fora?'bt-esgotado':''}">
        <span class="bt-nome">${p.produto}</span>
        <span class="bt-est">${semEst?'':(fora?'esgotado':p.estoque+' un')}</span>
        <span class="bt-preco">R$ ${fmt(p.preco)}</span>
        <button class="bt-b" data-m="${p.produto}" ${q<1?'disabled':''}>−</button>
        <span class="bt-qtd" id="q-${btId(p.produto)}">${q}</span>
        <button class="bt-b" data-p="${p.produto}" ${fora||(!semEst&&q>=p.estoque)?'disabled':''}>+</button></div>`;
    }).join('');
    return `<div class="bt-cat">${c}</div>${itens}`;
  }).join('');
  document.querySelectorAll('#bt-lista .bt-b').forEach(b=>b.onclick=()=>{
    const add = b.dataset.p, rem = b.dataset.m, nome = add||rem;
    BT_CART[nome] = Math.max(0, (BT_CART[nome]||0) + (add?1:-1));
    btRender(); btTotal();
  });
}
function btId(s){ return s.replace(/[^a-z0-9]/gi,''); }
function btExtrato(){
  const B = D.boteco||{atletas:[],total:0};
  const tb = document.getElementById('bt-extrato');
  const devem = B.atletas.filter(a=>a.aberto>0);
  const pagos = B.atletas.filter(a=>!(a.aberto>0));
  if(!B.atletas.length){ tb.innerHTML='<tr><td colspan="3" class="vazio">ninguém consumiu nesta semana</td></tr>'; }
  else if(!devem.length){ tb.innerHTML='<tr><td colspan="3" class="vazio">✅ todo mundo em dia com o boteco!</td></tr>'; }
  else {
    const aberto = devem.reduce((s,a)=>s+a.aberto,0);
    tb.innerHTML = devem.map(a=>`<tr>
      <td><b>${a.nome}</b></td>
      <td style="font-size:.8rem;color:#555">${a.itens.map(x=>x.qtd+'x '+x.produto).join(', ')}</td>
      <td class="num"><span class="chip atrasado">R$ ${fmt(a.aberto)}</span></td>
    </tr>`).join('')
    + `<tr><td colspan="2"><b>TOTAL A RECEBER</b></td><td class="num"><b>R$ ${fmt(aberto)}</b></td></tr>`;
  }
  const srv = (B.servicos||[]);
  const dr = document.getElementById('bt-resenha');
  const EMOJI_SRV = {'Resenha':'🍖','Água de coco':'🥥'};
  let hs = '', catAtual = null;
  srv.forEach(s=>{
    if(s.categoria !== catAtual){
      catAtual = s.categoria;
      hs += (hs?'<br>':'') + (EMOJI_SRV[catAtual]||'•') + ' <b>Quem marcou — '
            + catAtual + ' (semana do racha)</b><br>';
    }
    hs += '&nbsp;&nbsp;' + s.produto + ': <b>' + s.qtd + '</b> (R$ ' + fmt(s.total)
          + ') — ' + s.quem.join(', ') + '<br>';
  });
  dr.innerHTML = hs;
  const pg = document.getElementById('bt-pagos');
  if(pagos.length){
    pg.innerHTML = '✅ <b>Já pagaram:</b> ' + pagos.map(a=>a.nome+' (R$ '+fmt(a.total)+')').join(' · ')
      + ' — total consumido na semana: R$ ' + fmt(B.total);
  } else { pg.innerHTML = ''; }
}
btExtrato();
fetch('/pix-racha/bar/produtos').then(r=>r.json()).then(d=>{
  if(d.ok){ BT_PROD = d.itens; btRender(); btTotal(); }
  else document.getElementById('bt-lista').innerHTML = '<p style="color:#888">Boteco indisponível no momento.</p>';
}).catch(()=>{ document.getElementById('bt-lista').innerHTML =
  '<p style="color:#888">Boteco indisponível no momento.</p>'; });
btSel.addEventListener('change', ()=>{ localStorage.setItem('rea_nome', btSel.value); btTotal(); });
document.getElementById('bt-enviar').onclick = ()=>{
  const nome = btSel.value; if(!nome) return;
  const itens = Object.entries(BT_CART).filter(([,q])=>q>0).map(([produto,qtd])=>({produto,qtd}));
  if(!itens.length) return;
  const ok = document.getElementById('bt-ok');
  document.getElementById('bt-enviar').disabled = true;
  ok.textContent = '⏳ Lançando...'; ok.className = 'rsvp-msg';
  fetch('/pix-racha/bar/consumo',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({atleta:nome.toUpperCase(), itens})})
    .then(r=>r.json()).then(d=>{
      if(!d.ok){ ok.textContent='❌ '+(d.erro||'falhou'); ok.className='rsvp-msg erro';
                 document.getElementById('bt-enviar').disabled=false; return; }
      ok.innerHTML = '✅ Lançado R$ '+fmt(parseFloat(d.total))+' na sua conta. '
                   + 'Em aberto: <b>R$ '+fmt(parseFloat(d.em_aberto))+'</b>'
                   + '<br><span style="font-size:.75rem">Aparece na tabela abaixo (atualiza em até 15 min) e na aba 💳 Pagar.</span>';
      ok.className = 'rsvp-msg ok';
      BT_CART = {};
      fetch('/pix-racha/bar/produtos').then(r=>r.json()).then(p=>{ if(p.ok){BT_PROD=p.itens; btRender(); btTotal();} });
    }).catch(()=>{ ok.textContent='❌ Falhou. Tente de novo.'; ok.className='rsvp-msg erro';
                   document.getElementById('bt-enviar').disabled=false; });
};

// abas
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('nav button').forEach(x=>x.classList.remove('ativo'));
  document.querySelectorAll('section').forEach(x=>x.classList.remove('ativa'));
  b.classList.add('ativo');
  document.getElementById(b.dataset.aba).classList.add('ativa');
});

document.getElementById('rodape').textContent =
  'Atualizado em ' + D.gerado_em + ' · Tesouraria: Mateus';

// --- auto-atualizacao -------------------------------------------------------------
// O painel e regerado a cada 15 min. Se o navegador servir uma copia velha do HTML, o
// atleta fica vendo numeros de outro dia sem perceber (em 07/11/2026 varios estavam com
// a pagina de agosto, sem a aba Boteco). Aqui a propria pagina confere a versao e se
// recarrega. cache:'no-store' para a checagem nunca sair do cache tambem.
(function(){
  var MIN = 5 * 60 * 1000, checando = false;
  function conferir(){
    if (checando || !D.gerado_em) return;
    checando = true;
    fetch('versao.json?t=' + Date.now(), {cache: 'no-store'})
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(v){
        if (v && v.gerado_em && v.gerado_em !== D.gerado_em) location.reload();
      })
      .catch(function(){})
      .then(function(){ checando = false; });
  }
  setInterval(conferir, MIN);
  // o momento que importa no celular: reabrir o atalho depois de horas fechado
  document.addEventListener('visibilitychange', function(){
    if (!document.hidden) conferir();
  });
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    gerar()
