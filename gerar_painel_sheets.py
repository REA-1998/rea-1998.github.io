# -*- coding: utf-8 -*-
"""Gera o painel do REA lendo os dados do Google Sheets (formato tidy: abas
Atletas, Lancamentos, Pagamentos, Movimentos, Sabados) e calculando as regras
(Craque do ciclo, Artilharia, Atleta Fiel, Estatísticas, Financeiro) no código.

Reaproveita o template HTML e os helpers (logo, Pix) do gerar_painel.py.

Config via arquivo .env na mesma pasta (NUNCA versionado):
    GOOGLE_SA_JSON = caminho do JSON da conta de serviço do Google
    SHEET_ID       = ID da planilha "Racha REA — Dados"
    OUTPUT         = (opcional) pasta onde salvar o index.html; padrão = pasta do script
"""
import os
import io
import json
import base64
import time
import datetime
import collections
from pathlib import Path

import gspread
from google.oauth2.service_account import Credentials

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

import conta as C  # conta-corrente do atleta (fonte unica da matematica)
import gerar_painel as G  # TEMPLATE, logo_html, dados_pix, constantes (só import, sem I/O)

SA_JSON = os.environ.get("GOOGLE_SA_JSON", "")
SHEET_ID = os.environ.get("SHEET_ID", "")
OUTPUT = Path(os.environ.get("OUTPUT") or Path(__file__).parent) / "index.html"
ABAS = ["Atletas", "Lancamentos", "Pagamentos", "Movimentos", "Sabados"]
MESES = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]


def _ler(sh, aba, obrigatoria=True, tentativas=3, espera=20):
    """Lê uma aba, insistindo quando a cota do Google estoura.

    Em 26/10/2026 um 429 passageiro virou lista vazia (o except era genérico) e o painel
    publicou o boteco zerado — inclusive a lista de quem está bloqueado por dívida, que
    ficou vazia. Erro agora sobe e aborta a geração: é melhor o site ficar um ciclo
    desatualizado do que mostrar que ninguém deve nada.
    """
    for i in range(tentativas):
        try:
            return sh.worksheet(aba).get_all_records()
        except gspread.WorksheetNotFound:
            if obrigatoria:
                raise
            return []
        except gspread.exceptions.APIError as e:
            passageiro = "429" in str(e) or "Quota" in str(e)
            if not passageiro or i == tentativas - 1:
                raise
            print(f"cota do Google estourou lendo {aba}; tentando de novo em {espera}s")
            time.sleep(espera)


def carregar():
    """Lê as abas tidy do Google Sheets como listas de dicionários."""
    creds = Credentials.from_service_account_file(
        SA_JSON, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    sh = gspread.authorize(creds).open_by_key(SHEET_ID)
    out = {a: _ler(sh, a) for a in ABAS}
    # Abas opcionais: só existem depois que o recurso foi ligado. Se a aba não existe,
    # lista vazia é a resposta certa. Qualquer OUTRO erro tem que estourar — ver _ler().
    for aba in ("PixCobrancas", "UltimoRacha", "Times", "BarProdutos", "BarConsumo",
                "Fechamentos"):
        out[aba] = _ler(sh, aba, obrigatoria=False)
    if not out.get("Atletas"):
        raise RuntimeError("aba Atletas veio vazia — não vou publicar um painel sem dados")
    return out


POS_ABREV = {"GOLEIRO": "GOL", "ZAGUEIRO": "ZAG", "VOLANTE": "VOL", "MEIA": "MEI", "ATACANTE": "ATA"}


def dados_posicoes(T):
    """{Nome: 'GOL'|'ZAG'|'VOL'|'MEI'|'ATA'} para ordenar/rotular a lista de presença. SEM nível."""
    out = {}
    for r in T.get("Atletas", []):
        nome = str(r.get("nome", "")).strip().title()
        pos = str(r.get("posicao", "")).strip().upper()
        if nome and pos:
            out[nome] = POS_ABREV.get(pos, pos[:3])
    return out


def dados_times(T):
    """Times do sábado gravados pelo bot (aba Times). SEM nível — só nome/pos/fiel."""
    recs = T.get("Times") or []
    if not recs:
        return {"sabado": "", "times": []}
    ordem_cor = ["AZUL", "AMARELO", "ROSA", "VERDE"]
    por_cor = {}
    sabado = ""
    for r in sorted(recs, key=lambda x: (str(x.get("cor", "")), int(x.get("ordem") or 0))):
        cor = str(r.get("cor", "")).strip().upper()
        sabado = sabado or str(r.get("sabado", "")).strip()
        por_cor.setdefault(cor, []).append({
            "nome": str(r.get("atleta", "")).strip().title(),
            "pos": str(r.get("posicao", "")).strip().upper(),
            "goleiro": str(r.get("goleiro", "")).strip().lower() == "sim",
            "titular": str(r.get("titular", "")).strip().lower() == "sim",
            "fiel_pts": int(r.get("fiel_pts") or 0),
            "fiel": str(r.get("fiel", "")).strip().lower() == "sim"})
    # Quem começa jogando é decidido AQUI (não pelo que ficou gravado): dentro de cada time,
    # os 6 de linha com MAIS pontos de Atleta Fiel jogam; os de menos pontos ficam reserva.
    ord_pos = {"GOL": 0, "ZAG": 1, "VOL": 2, "MEI": 3, "ATA": 4}
    for cor, ats in por_cor.items():
        linha = [a for a in ats if not a["goleiro"]]
        linha.sort(key=lambda a: (-a["fiel_pts"], a["nome"]))
        for i, a in enumerate(linha):
            a["titular"] = i < 6
        for a in ats:
            if a["goleiro"]:
                a["titular"] = True
        ats.sort(key=lambda a: (0 if a["goleiro"] else 1, 0 if a["titular"] else 1,
                                ord_pos.get(a["pos"], 9), -a["fiel_pts"], a["nome"]))
    times = [{"cor": c.title(), "atletas": por_cor[c]} for c in ordem_cor if c in por_cor]
    return {"sabado": sabado, "times": times}


def dados_ultimo(T):
    """Último racha vindo da aba UltimoRacha (gravada pelo bot); fallback: constante fixa."""
    recs = T.get("UltimoRacha") or []
    if not recs or not str(recs[0].get("data", "")).strip():
        return G.ULTIMO_RACHA
    r = recs[0]
    try:
        partidas = json.loads(str(r.get("partidas_json") or "[]"))
        quadro = json.loads(str(r.get("quadro_json") or "[]"))
    except json.JSONDecodeError:
        return G.ULTIMO_RACHA
    quadro_fmt = [{"time": str(q.get("time", "")).strip().title(),
                   "v": int(q.get("v") or 0), "e": int(q.get("e") or 0),
                   "d": int(q.get("d") or 0), "gols": int(q.get("gols") or 0)}
                  for q in quadro]
    return {"data": str(r.get("data", "")).strip(),
            "partidas": [str(p).title() for p in partidas],
            "quadro": quadro_fmt,
            "bola_cheia": str(r.get("bola_cheia", "")).strip().title(),
            "bola_murcha": str(r.get("bola_murcha", "")).strip().title()}


def _mes_key(m):
    try:
        mm, yy = str(m).split()
        return (int(yy), MESES.index(mm.upper()))
    except Exception:
        return (0, 0)


def dados_cobrancas(T):
    """Cobranças Pix ATIVAS do mês mais recente, com QR em data-URI, para o atleta
    pagar direto no site (achando o nome dele). Vazio se o Pix ainda não foi ativado."""
    recs = T.get("PixCobrancas", []) or []
    if not recs:
        return {"mes": "", "itens": []}
    meses = sorted({str(r.get("mes", "")).strip() for r in recs if r.get("mes")}, key=_mes_key)
    mes = meses[-1] if meses else ""
    # quem já está em dia no mês da cobrança (pagou manual/dinheiro) não deve ver QR
    quitados = set()
    for p in T.get("Pagamentos", []):
        if str(p.get("mes", "")).strip().upper() != mes.upper():
            continue
        devido = nf(p.get("s_a")) + nf(p.get("mensalidade")) + nf(p.get("multa_chu"))
        if devido > 0 and nf(p.get("valor_pago")) >= devido:
            quitados.add(str(p.get("atleta", "")).strip().upper())
    try:
        import qrcode
    except ImportError:
        qrcode = None
    ativos = {str(a.get("nome", "")).strip().upper() for a in T.get("Atletas", [])
              if str(a.get("ativo", "")).strip().lower() == "sim"}
    # pode haver mais de uma cobrança por atleta no mês (saldo após pagamento parcial):
    # mostrar a ATIVA mais recente; se não houver, a última (concluída)
    por_atleta = {}
    for r in recs:
        if str(r.get("mes", "")).strip() != mes:
            continue
        nome_up = str(r.get("atleta", "")).strip().upper()
        ativa = str(r.get("status", "")).strip().upper() == "ATIVA"
        ant = por_atleta.get(nome_up)
        if ant is None or (ativa and str(ant.get("status", "")).strip().upper() != "ATIVA"):
            por_atleta[nome_up] = r
        elif ativa and str(r.get("criado_em", "")) > str(ant.get("criado_em", "")):
            por_atleta[nome_up] = r

    # valor REALMENTE devido por atleta no mês (mensalidade + multa + saldo + boteco − pago)
    devidos = {}
    for p in T.get("Pagamentos", []):
        if str(p.get("mes", "")).strip().upper() != mes.upper():
            continue
        v = (nf(p.get("s_a")) + nf(p.get("mensalidade")) + nf(p.get("multa_chu"))
             + nf(p.get("consumo")) - nf(p.get("valor_pago")))
        devidos[str(p.get("atleta", "")).strip().upper()] = round(max(0.0, v), 2)

    itens = []
    for r in por_atleta.values():
        atleta_up = str(r.get("atleta", "")).strip().upper()
        if atleta_up not in ativos:  # saiu do racha -> não exibe cobrança
            continue
        # "pago" = não deve mais nada. Olhar só o status do QR engana quando o atleta
        # quitou a mensalidade e DEPOIS consumiu no boteco (o QR fica CONCLUIDA mas ele deve).
        devido_at = devidos.get(atleta_up)
        if devido_at is not None:
            pago = devido_at <= 0.009
        else:
            pago = (str(r.get("status", "")).strip().upper() == "CONCLUIDA"
                    or atleta_up in quitados)
        copia = str(r.get("pix_copia_cola", "")).strip()
        qr_uri = ""
        if copia and qrcode and not pago:
            img = qrcode.make(copia)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            qr_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        # o QR é emitido no dia 1º; se depois entrou consumo do boteco (ou houve pagamento
        # parcial), o valor devido mudou — nesse caso o site oferece gerar o Pix correto
        devido = devidos.get(atleta_up)
        try:
            valor_cob = float(str(r.get("valor", "0")).replace(",", "."))
        except (TypeError, ValueError):
            valor_cob = 0.0
        # QR só serve se ainda estiver ATIVA na Efí E com o valor certo
        cob_ativa = str(r.get("status", "")).strip().upper() == "ATIVA"
        desatualizado = (not pago) and (not cob_ativa or
                                        (devido is not None and abs(devido - valor_cob) > 0.01))
        valor_real = devido if devido is not None else valor_cob
        bruto = devidos.get(atleta_up)
        itens.append({"nome": str(r.get("atleta", "")).strip().title(),
                      "valor": f"{max(0.0, valor_real):.2f}".replace(".", ","),
                      "credito": round(-bruto, 2) if bruto is not None and bruto < -0.009 else 0,
                      "copia": "" if desatualizado else copia,
                      "qr": "" if desatualizado else qr_uri,
                      "pago": pago, "sem_cobranca": desatualizado})

    # Quem deve mas NÃO tem cobrança emitida (ex.: isento de mensalidade que consumiu no
    # boteco) também precisa aparecer — o site oferece gerar o Pix na hora.
    ja_listado = {i["nome"].upper() for i in itens}
    for p in T.get("Pagamentos", []):
        if str(p.get("mes", "")).strip().upper() != mes.upper():
            continue
        nome_up = str(p.get("atleta", "")).strip().upper()
        if nome_up in ja_listado or nome_up not in ativos:
            continue
        devido = (nf(p.get("s_a")) + nf(p.get("mensalidade")) + nf(p.get("multa_chu"))
                  + nf(p.get("consumo")) - nf(p.get("valor_pago")))
        # quem esta quitado ou com credito tambem entra na lista: senao o atleta abre a
        # aba Pagar, nao acha o proprio nome e nao tem como saber que esta em dia.
        pago = devido <= 0.009
        itens.append({"nome": nome_up.title(),
                      "valor": f"{max(0.0, devido):.2f}".replace(".", ","),
                      "credito": round(-devido, 2) if devido < -0.009 else 0,
                      "copia": "", "qr": "", "pago": pago, "sem_cobranca": not pago})
    itens.sort(key=lambda x: x["nome"])
    return {"mes": mes, "itens": itens}


def nf(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def ranking(dic):
    """Lista ordenada por pontos (desc) e nome (asc) — determinística."""
    itens = [(n, v) for n, v in dic.items() if v != 0]
    return [{"nome": n.title(), "total": (int(v) if v == int(v) else round(v, 1))}
            for n, v in sorted(itens, key=lambda x: (-x[1], x[0]))]


def data_iso(v):
    """Aceita AAAA-MM-DD ou DD/MM/AAAA; devolve date ou None (nunca quebra o painel)."""
    s = str(v).strip()
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def dados_ranking(T):
    # quem saiu do racha (ativo=nao) nao aparece em ranking nenhum - mesma regra do
    # roster_ativos. Sem isto, o historico deles segue na Artilharia e nas Estatisticas.
    ativos_rk = {str(a.get("nome", "")).strip().upper() for a in T.get("Atletas", [])
                 if str(a.get("ativo", "")).strip().lower() == "sim"}
    craque = collections.defaultdict(float)
    arti = collections.defaultdict(float)
    vit = collections.defaultdict(float)
    presq = collections.defaultdict(int)
    presp = collections.defaultdict(int)
    cart = collections.defaultdict(float)
    cheia = collections.defaultdict(int)
    murcha = collections.defaultdict(int)
    por_data = collections.defaultdict(dict)
    atletas = set()
    for r in T["Lancamentos"]:
        a = str(r["atleta"]).strip().upper()
        d = data_iso(r["data"])
        if not a or d is None:      # linha inválida não derruba o painel
            continue
        if ativos_rk and a not in ativos_rk:   # saiu do racha
            continue
        atletas.add(a)
        pp, g, vp, bp, cp = (nf(r["presenca_pts"]), nf(r["gols"]), nf(r["vitoria_pts"]),
                             nf(r["bola_pts"]), nf(r["cartao_pts"]))
        # o ciclo encerrado tem data de fim: racha depois dela e do ciclo seguinte
        if d >= G.CICLO_INICIO and (G.CICLO_FIM is None or d <= G.CICLO_FIM):
            craque[a] += pp + vp + bp + cp
        arti[a] += g
        vit[a] += vp
        if pp >= 2:
            presq[a] += 1
        if pp == 3:
            presp[a] += 1
        cart[a] += cp
        if bp > 0:
            cheia[a] += 1
        if bp < 0:
            murcha[a] += 1
        if pp:
            por_data[d.isoformat()][a] = pp
    # Atleta Fiel: presente (>=2) nas últimas 8 datas com presença
    datas = sorted(por_data)
    ult8 = datas[-8:]
    fieis, fiel_tab = [], []
    for a in atletas:
        p8 = sum(por_data[d].get(a, 0) for d in ult8)
        ok = bool(ult8) and all(por_data[d].get(a, 0) >= 2 for d in ult8)
        if ok:
            fieis.append(a.title())
        fiel_tab.append({"nome": a.title(), "pontos": int(p8), "fiel": ok})
    fiel_tab.sort(key=lambda x: (not x["fiel"], x["nome"]))
    estat = []
    for a in sorted(atletas):
        if craque.get(a, 0) == 0 and presq.get(a, 0) == 0:
            continue
        pres = int(presq.get(a, 0))
        pts = int(vit.get(a, 0))
        # media por racha: divide pela PRESENCA (quem veio), nao pela pontualidade
        estat.append({"nome": a.title(), "media_vit": round(pts / pres, 1) if pres else 0.0,
                      "vitorias": pts,
                      "presencas": pres, "pontualidade": int(presp.get(a, 0)),
                      "cartoes": int(cart.get(a, 0)), "cheia": int(cheia.get(a, 0)),
                      "murcha": int(murcha.get(a, 0)), "fiel": a.title() in fieis})
    estat.sort(key=lambda x: (-x["media_vit"], -x["presencas"], x["nome"]))
    return {"craque": ranking(craque), "artilharia": ranking(arti), "estatisticas": estat,
            "fieis": sorted(fieis), "fiel_tab": fiel_tab}


def dados_financeiro(T):
    hoje = datetime.date.today()
    mes = f"{MESES[hoje.month - 1]} {hoje.year}"
    ativos, isentos = [], set()
    for r in T["Atletas"]:
        nome = str(r["nome"]).strip().upper()
        if str(r.get("ativo", "")).strip().lower() != "sim" or nome in G.SAIRAM:
            continue
        ativos.append(nome)
        if str(r.get("isento_mensalidade", "")).strip().lower() == "sim":
            isentos.add(nome)
    pag = {str(r["atleta"]).strip().upper(): r
           for r in T["Pagamentos"] if str(r["mes"]).strip().upper() == mes}
    ini_mes = hoje.replace(day=1)
    cons_ts = C.consumos_por_atleta(T.get("BarConsumo", []), ini=ini_mes)
    pgto_ts = C.pagamentos_por_atleta(T.get("PixCobrancas", []), ini=ini_mes)
    linhas = []
    for nome in ativos:
        r = pag.get(nome)
        if not r:
            # Isento costuma ficar sem linha ate consumir algo: segue como isento.
            # Nao-isento sem linha no mes e caso da auditoria da virada, nao desta tela.
            if nome in isentos:
                linhas.append({"nome": nome.title(), "total": 0.0, "pago": 0.0,
                               "saldo": 0.0, "situacao": "Isento"})
            continue
        ext = C.extrato(r, cons_ts.get(nome, []), pgto_ts.get(nome, []), ini_mes)
        saldo = round(ext["total"] - ext["pago"], 2)
        # Isento e isento de MENSALIDADE, nao de boteco nem de resenha. Ate 07/12/2026
        # esta funcao devolvia saldo 0 e "Isento" para todo isento, sem nem ler a linha
        # dele: a divida de consumo ficava invisivel na aba Pagar e, pior, na trava de
        # presenca (devedores_acima le daqui). A cobranca Pix saia certa - so a tela
        # mentia. Agora quem nao deve nada continua com o rotulo Isento e quem deve
        # aparece com o valor, como qualquer um.
        sit = C.situacao(r, ext)
        if nome in isentos and saldo <= 0.009:
            sit = "Isento"
        linhas.append({"nome": nome.title(), "total": ext["total"], "pago": ext["pago"],
                       "saldo": saldo, "situacao": sit})
    ordem = {"Atrasado": 0, "Mês em aberto": 1, "Em dia": 2, "Isento": 3}
    linhas.sort(key=lambda x: (ordem[x["situacao"]], x["nome"]))
    return linhas


def inicio_janela_racha(agora=None):
    """Comeco da semana do racha: o sabado mais recente, a partir da meia-noite.

    A janela vai de sabado 00h ate o sabado seguinte 23h59. Comecou em 15h, mas quem
    marcava o consumo na manha do sabado (resenha paga antes do jogo) caia na semana
    anterior e sumia do resumo do proprio racha.
    """
    agora = agora or datetime.datetime.now()
    dias = (agora.weekday() - 5) % 7          # 5 = sabado; 0 quando hoje e sabado
    return (agora - datetime.timedelta(days=dias)).replace(
        hour=0, minute=0, second=0, microsecond=0)


def dados_boteco(T):
    """Boteco no site: quanto cada um consumiu NA SEMANA DO RACHA, quanto ainda deve e
    QUAIS ITENS estão em aberto. Fica visível para todo mundo conferir.

    Dois períodos convivem de propósito:
      - `total` (o que apareceu no consumo) é a janela sábado 00h → sábado 23h59, que é o
        que o atleta quer ver quando abre a aba depois do racha;
      - `aberto` e `itens` continuam do MÊS, porque é o mês que vira cobrança.

    A lista de itens mostra só o que falta pagar, não o histórico: quem já acertou parte da
    conta via o QR não precisa ver de novo o que já pagou."""
    hoje = datetime.date.today()
    ini = inicio_janela_racha()
    por = {}
    for c in T.get("BarConsumo", []):
        q = C._quando_consumo(c)
        if q is None or q < ini:
            continue
        if nf(c.get("total")) <= 0:
            # Linha negativa e estorno: desfaz cobranca de outro mes. Nao entra aqui, senao
            # o atleta aparece tendo "consumido" um valor negativo numa semana em que nao
            # marcou nada (Mateus, 04/12/2026). O credito ja esta no saldo dele.
            continue
        nome = str(c.get("atleta", "")).strip().title()
        por[nome] = por.get(nome, 0.0) + nf(c.get("total"))
    # a dívida vem da conta CORRIDA: quem virou o mês devendo bebida continua devendo
    # bebida, e o virar_mes joga isso para s_a onde a origem se perderia
    dev = extratos_corridos(T)
    nomes = set(por) | {n.title() for n, e in dev.items() if e.get("boteco_aberto", 0) > 0}
    lista = []
    for nome in nomes:
        e = dev.get(nome.upper())
        lista.append({"nome": nome, "total": round(por.get(nome, 0.0), 2),
                      "aberto": round(e["boteco_aberto"], 2) if e else 0.0,
                      "itens": (e or {}).get("boteco_itens", [])})
    lista.sort(key=lambda a: (-a["aberto"], -a["total"]))   # quem deve mais primeiro
    return {"mes": f"{MESES[hoje.month - 1]} {hoje.year}",
            "janela": ini.strftime("%d/%m"),
            "total": round(sum(por.values()), 2), "atletas": lista,
            "servicos": servicos_da_semana(T, ini)}


def extratos_corridos(T):
    """{ATLETA: conta do boteco sem prazo} — atravessa a virada do mês.

    A conta começa no mês do primeiro consumo registrado: antes disso o boteco não existia
    e o saldo daquele mês entra como dívida fixa, não como bebida."""
    cons_rows = T.get("BarConsumo", [])
    quando = [C._quando_consumo(c) for c in cons_rows]
    quando = [q for q in quando if q is not None]
    if not quando:
        return {}
    d0 = min(quando)
    desde = (d0.year, d0.month)
    cons = C.consumos_por_atleta(cons_rows)
    pags = C.pagamentos_com_mes(T.get("PixCobrancas", []))
    regs = {}
    for r in T.get("Pagamentos", []):
        regs.setdefault(str(r.get("atleta", "")).strip().upper(), []).append(r)
    return {a: C.extrato_corrido(rs, cons.get(a, []), pags.get(a, []), desde=desde)
            for a, rs in regs.items()}


def servicos_da_semana(T, ini):
    """Itens sem prateleira (resenha, água de coco...): quantos marcaram e quem, na semana
    do racha. Não tem estoque para mostrar — o que interessa é a contagem de quem lançou."""
    nomes = {str(p.get("produto", "")).strip(): str(p.get("categoria", "")).strip()
             for p in T.get("BarProdutos", [])
             if str(p.get("controla_estoque", "sim")).strip().lower() in ("nao", "não", "n")}
    if not nomes:
        return []
    qtd, valor, quem = {}, {}, {}
    for c in T.get("BarConsumo", []):
        nome = str(c.get("produto", "")).strip()
        q = C._quando_consumo(c)
        if nome not in nomes or q is None or q < ini:
            continue
        if nf(c.get("total")) <= 0:
            continue        # estorno nao e marcacao — ver nota no topo de dados_boteco
        qtd[nome] = qtd.get(nome, 0) + int(nf(c.get("qtd")))
        valor[nome] = round(valor.get(nome, 0.0) + nf(c.get("total")), 2)
        quem.setdefault(nome, set()).add(str(c.get("atleta", "")).strip().title())
    return [{"produto": n, "categoria": nomes[n], "qtd": qtd[n], "total": valor[n],
             "quem": sorted(quem.get(n, []))}
            for n in sorted(nomes, key=lambda x: (nomes[x], x)) if qtd.get(n)]


def extratos_do_mes(T):
    """{ATLETA: extrato} de quem consumiu no boteco neste mês — uma conta só para o site
    inteiro (lista de itens, valor em aberto e trava de presença)."""
    hoje = datetime.date.today()
    ini_mes = hoje.replace(day=1)
    cons_ts = C.consumos_por_atleta(T.get("BarConsumo", []), ini=ini_mes)
    pgto_ts = C.pagamentos_por_atleta(T.get("PixCobrancas", []), ini=ini_mes)
    mes = f"{MESES[hoje.month - 1]} {hoje.year}"
    out = {}
    for r in T.get("Pagamentos", []):
        if str(r.get("mes", "")).strip().upper() != mes:
            continue
        nome = str(r.get("atleta", "")).strip().upper()
        if not cons_ts.get(nome):
            continue
        out[nome] = C.extrato(r, cons_ts[nome], pgto_ts.get(nome, []), ini_mes)
    return out


def consumo_em_aberto(T):
    """{Nome: valor} de QUALQUER consumo do boteco ainda não pago — inclusive o do próprio
    dia (ninguém confirma presença durante o racha, então travar no dia é o certo).

    Usa o extrato CORRIDO, o mesmo da aba Boteco: dívida de bebida não vence na virada do
    mês. Antes isso lia só o mês corrente e quem devia há mais tempo era justamente quem
    escapava — o débito virava s_a e sumia da conta do boteco."""
    return {nome.title(): e["boteco_aberto"]
            for nome, e in extratos_corridos(T).items() if e["boteco_aberto"] > 0}


def devedores_acima(T, limite=None):
    """{Nome: valor} de quem deve ACIMA do limite — a trava de presenca do site.

    Mesmo numero da aba Financeiro (saldo em aberto do mes) e mesmo critério do
    trava_presenca.py, que desfaz no servidor o que passar pela trava do navegador: a do
    site e so JavaScript com dados da hora em que a pagina foi gerada, entao uma aba
    antiga passa por cima dela.

    Isento de mensalidade ENTRA quando deve boteco: a isencao e da mensalidade, nao do
    consumo. Ate 07/12/2026 dados_financeiro devolvia saldo 0 para todo isento e eles
    passavam pela trava devendo (b732568).
    """
    if limite is None:
        limite = float(os.environ.get("TRAVA_PRESENCA", "90"))
    return {x["nome"]: x["saldo"] for x in dados_financeiro(T) if x["saldo"] > limite}


def roster_ativos(T):
    """Lista de presença derivada do cadastro: ativo=sim e joga≠não.
    Sair do racha = marcar ativo=não na aba Atletas (some de tudo)."""
    nomes = []
    for r in T["Atletas"]:
        ativo = str(r.get("ativo", "")).strip().lower() == "sim"
        joga = str(r.get("joga", "")).strip().lower() != "não"
        if ativo and joga:
            nomes.append(str(r["nome"]).strip().title())
    return sorted(nomes)


def montar(T):
    return {
        "gerado_em": datetime.datetime.now().strftime("%d/%m/%Y %H:%M"),
        "aviso_topo": G.AVISO_TOPO,
        "hall": G.HALL,
        "ciclo": {"numero": G.CICLO_NUMERO,
                  "encerrado": G.CICLO_FIM is not None,
                  "periodo": "%s a %s" % (
                      G.CICLO_INICIO.strftime("%d/%m/%Y"),
                      G.CICLO_FIM.strftime("%d/%m/%Y") if G.CICLO_FIM else "hoje")},
        "ultimo_racha": dados_ultimo(T),
        "ranking": dados_ranking(T),
        "financeiro": dados_financeiro(T),
        "cobrancas": dados_cobrancas(T),
        "rsvp_url": G.RSVP_URL,
        "roster": roster_ativos(T),
        "posicoes": dados_posicoes(T),
        "consumo_aberto": consumo_em_aberto(T),
        # trava de presenca por divida: valor vem do .env para o Mateus
        # mudar o limite sem mexer em codigo
        "trava_presenca": float(os.environ.get("TRAVA_PRESENCA", "90")),
        "devedores_trava": devedores_acima(T),
        # teto de consumo em aberto; o texto do site le daqui pra nao ficar
        # um numero escrito na mao no HTML divergindo do que o webhook aplica
        "bar_teto": float(os.environ.get("BAR_TETO", "100")),
        "boteco": dados_boteco(T),
        "times": dados_times(T),
    }


def gerar():
    if not SA_JSON or not SHEET_ID:
        raise SystemExit("ERRO: defina GOOGLE_SA_JSON e SHEET_ID (no .env ou variáveis de ambiente).")
    T = carregar()
    dados = montar(T)
    html = G.TEMPLATE.replace("__DADOS__", json.dumps(dados, ensure_ascii=False))
    html = html.replace("__LOGO__", G.logo_html())
    # grava o teto direto no HTML: o JS tambem ajusta, mas se ele falhar o atleta nao
    # pode ficar lendo um limite que nao e o que o webhook aplica
    teto = dados.get("bar_teto") or 100
    html = html.replace('<span id="bt-teto">100</span>',
                        f'<span id="bt-teto">{teto:.0f}</span>')
    # grava num temporário e troca de uma vez: se cair no meio, o site continua no ar
    # com a versão anterior em vez de meio arquivo
    tmp = OUTPUT.with_suffix(".html.tmp")
    tmp.write_text(html, encoding="utf-8")
    os.replace(tmp, OUTPUT)

    # versao.json: a pagina aberta no celular compara com o que ela carregou e se recarrega
    # sozinha quando muda. Sem isso, quem tem o atalho na tela de inicio podia ficar meses
    # com um painel velho (aconteceu em 07/11/2026: viam a pagina de agosto).
    ver = OUTPUT.parent / "versao.json"
    vtmp = ver.with_suffix(".json.tmp")
    vtmp.write_text(json.dumps({"gerado_em": dados["gerado_em"]}, ensure_ascii=False),
                    encoding="utf-8")
    os.replace(vtmp, ver)
    print("Painel gerado (Sheets):", OUTPUT)


if __name__ == "__main__":
    gerar()
