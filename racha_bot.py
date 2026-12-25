# -*- coding: utf-8 -*-
"""Bot do Telegram do Racha REA (v1).

Fluxo: Mateus manda a FOTO da súmula -> a IA (Claude) lê e extrai os fatos ->
o bot manda um RESUMO com o que entendeu e o que NÃO entendeu, com botões
[Confirmar]/[Cancelar] -> no Confirmar, grava os lançamentos na aba Lancamentos
do Google Sheets e republica o painel.

Trava: só responde ao TELEGRAM_ALLOWED_ID (o Mateus).

Config via .env (mesma pasta):
    TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_ID, ANTHROPIC_API_KEY,
    GOOGLE_SA_JSON, SHEET_ID
"""
import os
import io
import sys
import json
import base64
import asyncio
import difflib
import unicodedata
import subprocess
import datetime
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env")

import anthropic
import gspread
from gspread.utils import rowcol_to_a1
import requests
import montar_times as M
import resumo_boteco as RB   # mesmo relatorio da terca, para nao existirem duas contas
from google.oauth2.service_account import Credentials
from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup,
                      BotCommand)
from telegram.ext import (Application, CommandHandler, MessageHandler,
                          CallbackQueryHandler, filters, ContextTypes)

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
# aceita 1 ou vários IDs separados por vírgula (ex.: "8849494717,123456789")
ALLOWED_IDS = {int(x) for x in str(os.environ["TELEGRAM_ALLOWED_ID"]).replace(";", ",").split(",") if x.strip()}
ALLOWED_ID = min(ALLOWED_IDS)  # compatibilidade
SHEET_ID = os.environ["SHEET_ID"]
SA_JSON = os.environ["GOOGLE_SA_JSON"]
APP_DIR = Path(__file__).parent

anthropic_client = anthropic.Anthropic()  # lê ANTHROPIC_API_KEY do ambiente

# letra do time -> pontos de vitória (o gerador usa AMARELO/AZUL/ROSA)
LETRA = {"AMARELO": "Y", "AZUL": "B", "ROSA": "P"}

PROMPT = """Você é o auxiliar de súmula do racha REA. Recebe a FOTO de uma súmula e extrai os
FATOS em JSON. NÃO invente: o que não tiver certeza, coloque em "incertezas".

A súmula tem uma TABELA DE ATLETAS (uma linha por atleta, nome já impresso à esquerda),
com estas colunas NESTA ORDEM: TIME | ATRASO | GOL | G/C | C.AM | C.AZ | C.V
- TIME: AZ=Azul, AM=Amarelo, RO=Rosa. SÓ jogou quem tem o TIME preenchido; linha com TIME
  em branco = NÃO jogou (ignore o atleta).
- ATRASO: apenas um "X" indica atrasado (chegou depois das 16h). Vazio OU qualquer número
  = PONTUAL. Número NUNCA é atraso.
- GOL: número de gols do atleta (ex.: 1, 2, 3, "01", "02"). É AQUI que fica o gol.
- G/C = gol contra. C.AM = cartão amarelo. C.AZ = cartão azul. C.V = cartão vermelho.
⚠️ NÃO CONFUNDA AS COLUNAS: um número ao lado do nome quase sempre é GOL (coluna 3), não ATRASO.
A coluna GOL pode ter número OU marcas de tally (|=1, "Γ/⌐"=2, "⊓"=3, "□"=4) — conte com atenção.
- Goleiro: o atleta cujo nome traz "(GOL)" E que está com o TIME preenchido.

À DIREITA há:
- PARTIDAS: placares jogo a jogo (ex.: "AZUL 1 x 2 AMARELO"). Leia todos.
- Tabela VIT / EMP / DERR por time (AMARELO, AZUL, ROSA).
- BOLA CHEIA (votos) / BOLA MURCHA (votos): listas de votação (pode ignorar os votos).
- TROFÉU CHEIA: vencedor da bola cheia. TROFÉU MURCHA: vencedor da bola murcha.
- "R$ PAGOU EM DINHEIRO HOJE": pagamentos (ignore por enquanto).

Responda SÓ com JSON neste formato:
{
  "data": "AAAA-MM-DD",
  "times": {"AZUL": ["NOME",...], "AMARELO": [...], "ROSA": [...]},
  "goleiros": {"AZUL": "NOME ou vazio", "AMARELO": "...", "ROSA": "..."},
  "resultado_por_time": {"AZUL": pontos, "AMARELO": pontos, "ROSA": pontos},
  "partidas": ["AZUL 1 x 2 AMARELO", "..."],
  "quadro": [{"time": "AZUL", "v": N, "e": N, "d": N, "gols": N}],
  "gols": [{"atleta": "NOME", "gols": N}],
  "cartoes": [{"atleta": "NOME", "tipo": "amarelo|azul|vermelho"}],
  "bola_cheia": "NOME do TROFÉU CHEIA",
  "bola_murcha": "NOME do TROFÉU MURCHA",
  "todos_pontuais": true/false,
  "atrasados": ["só quem tem X no ATRASO"],
  "incertezas": ["..."]
}
- resultado_por_time = da tabela VIT/EMP/DERR: pontos = VIT×2 + EMP×1 (derrota vale 0). Some por time.
- partidas = TODOS os placares jogo a jogo, na ordem, no formato "TIME1 G1 x G2 TIME2".
- quadro = 1 item por time que jogou, com v/e/d da tabela VIT/EMP/DERR e gols = total de gols
  do time somando as partidas.
- CONFERÊNCIA OBRIGATÓRIA: a soma dos gols dos jogadores de cada time DEVE bater com o total
  de gols do time nas PARTIDAS. Se não bater, revise a coluna GOL (provavelmente perdeu um gol);
  se mesmo assim não fechar, anote em "incertezas"."""

pendentes = {}  # chat_id -> dict extraído (súmula)
pendentes_times = {}  # chat_id -> {"res": resultado, "sabado": "DD/MM/AAAA"}
pendentes_desfazer = {}  # chat_id -> (linha, registro do BarConsumo)
pendentes_campo = {}  # chat_id -> {atleta, campo, rotulo, de, para}


def sheet():
    creds = Credentials.from_service_account_file(
        SA_JSON, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    return gspread.authorize(creds).open_by_key(SHEET_ID)


def so_eu(update: Update) -> bool:
    """Autorizado? Se não, avisa a pessoa e registra o ID dela no log (para liberar depois)."""
    u = update.effective_user
    if u and u.id in ALLOWED_IDS:
        return True
    if u:
        print(f"ACESSO NEGADO: id={u.id} nome={u.full_name!r} username=@{u.username}", flush=True)
    return False


async def negar_acesso(update: Update):
    """Responde a quem não tem acesso, informando o ID (para o Mateus liberar)."""
    u = update.effective_user
    if u and update.message:
        await update.message.reply_text(
            "🔒 Você ainda não tem acesso a este bot.\n"
            f"Seu ID do Telegram é: {u.id}\n"
            "Passe esse número ao Mateus (ou ao Claude) para liberar o acesso.")


_alias_cache = None


def _chave(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return "".join(ch for ch in s.upper() if ch.isalnum())


def carregar_alias() -> dict:
    """{chave_normalizada: NOME_CANONICO} a partir da aba Atletas (nome + apelidos)."""
    global _alias_cache
    if _alias_cache is not None:
        return _alias_cache
    ws = sheet().worksheet("Atletas")
    m = {}
    for r in ws.get_all_records():
        nome = str(r.get("nome", "")).strip()
        if not nome:
            continue
        m[_chave(nome)] = nome.upper()
        for a in str(r.get("apelidos", "")).replace(",", ";").split(";"):
            a = a.strip()
            if a:
                m.setdefault(_chave(a), nome.upper())
    _alias_cache = m
    return m


def _resolver(raw: str, m: dict):
    """Retorna (NOME_CANONICO, reconhecido?). Usa match exato e depois aproximado."""
    if not raw or not str(raw).strip():
        return raw, True
    k = _chave(raw)
    if k in m:
        return m[k], True
    ap = difflib.get_close_matches(k, list(m.keys()), n=1, cutoff=0.72)
    if ap:
        return m[ap[0]], True
    return str(raw).strip().upper(), False


PTS_VITORIA, PTS_EMPATE = 2, 1
# goleiros que tambem jogam na linha e por isso tem comando proprio no /times
GOLEIROS_DE_LINHA = ("egnaldo", "lucas")


def _pontos_do_quadro(d: dict) -> dict:
    """Recalcula resultado_por_time a partir do quadro V/E/D, ignorando a conta da IA.

    Em 21/11/2026 a IA devolveu AZUL=8 e AMARELO=11 -- os gols de cada time, nao os
    pontos (o certo era 2V+3E=7 e 3V+3E=9). O quadro ela le certo; a multiplicacao, nao.
    Quando os dois discordam, a divergencia vai para 'incertezas' e aparece no resumo que
    o Mateus confere antes de gravar."""
    quadro = d.get("quadro") or []
    if not quadro:
        return d
    antes = dict(d.get("resultado_por_time") or {})
    novo = {}
    for q in quadro:
        t = str(q.get("time", "")).strip().upper()
        if t:
            novo[t] = int(_nfb(q.get("v")) * PTS_VITORIA + _nfb(q.get("e")) * PTS_EMPATE)
    if not novo:
        return d
    d["resultado_por_time"] = novo
    difs = ["%s: a IA disse %s, o quadro da %d" % (t, antes[t], novo[t])
            for t in sorted(novo) if t in antes and int(_nfb(antes[t])) != novo[t]]
    if difs:
        d.setdefault("incertezas", []).append(
            "✔️ pontos recalculados do quadro V/E/D — " + "; ".join(difs))
    return d


def normalizar_dados(d: dict) -> dict:
    """Converte todos os nomes lidos para os nomes do cadastro; flag os não reconhecidos."""
    m = carregar_alias()
    nao = []

    def fix(nome):
        c, ok = _resolver(nome, m)
        if not ok and nome:
            nao.append(str(nome).strip())
        return c

    for t, nomes in (d.get("times") or {}).items():
        d["times"][t] = [fix(n) for n in (nomes or [])]
    for t in list((d.get("goleiros") or {}).keys()):
        if d["goleiros"][t]:
            d["goleiros"][t] = fix(d["goleiros"][t])
    for g in (d.get("gols") or []):
        g["atleta"] = fix(g.get("atleta"))
    for c in (d.get("cartoes") or []):
        c["atleta"] = fix(c.get("atleta"))
    if d.get("bola_cheia"):
        d["bola_cheia"] = fix(d["bola_cheia"])
    if d.get("bola_murcha"):
        d["bola_murcha"] = fix(d["bola_murcha"])
    d["atrasados"] = [fix(n) for n in (d.get("atrasados") or [])]
    if nao:
        d.setdefault("incertezas", []).insert(
            0, "⚠️ NÃO reconheci no cadastro (confira): " + ", ".join(sorted(set(nao))))
    return _pontos_do_quadro(d)


def extrair_sumula(img_bytes: bytes, media_type: str) -> dict:
    b64 = base64.standard_b64encode(img_bytes).decode()
    msg = anthropic_client.messages.create(
        model="claude-opus-5",
        max_tokens=16000,
        output_config={"effort": "medium"},
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64",
             "media_type": media_type, "data": b64}},
            {"type": "text", "text": PROMPT},
        ]}],
    )
    return _parse_json(next((b.text for b in msg.content if b.type == "text"), ""))


def _parse_json(txt: str) -> dict:
    txt = txt.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    if not txt.startswith("{"):  # pega só o objeto JSON, se vier com texto em volta
        i, j = txt.find("{"), txt.rfind("}")
        if i >= 0 and j > i:
            txt = txt[i:j + 1]
    return json.loads(txt)


def aplicar_correcao(d: dict, texto: str) -> dict:
    """Aplica uma correção em linguagem natural aos dados já extraídos."""
    prompt = (
        "Estes são os dados extraídos de uma súmula de racha (JSON):\n"
        + json.dumps(d, ensure_ascii=False)
        + f'\n\nO usuário pediu esta correção: "{texto}"\n\n'
        "Aplique a correção e responda SÓ com o JSON completo atualizado, no MESMO formato "
        "(mesmas chaves). Não invente outros campos. Se a correção mexer em gols/vitórias, "
        "atualize também 'incertezas' removendo o que já foi resolvido.")
    msg = anthropic_client.messages.create(
        model="claude-opus-5", max_tokens=8000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}])
    return _parse_json(next((b.text for b in msg.content if b.type == "text"), ""))


def formata_resumo(d: dict) -> str:
    L = []
    L.append(f"📋 Súmula {d.get('data') or '(data ilegível)'}")
    for t in ("AZUL", "AMARELO", "ROSA"):
        nomes = d.get("times", {}).get(t) or []
        gk = d.get("goleiros", {}).get(t)
        if nomes or gk:
            extra = f" (GK {gk})" if gk else ""
            L.append(f"🔹 {t}: {', '.join(nomes)}{extra}")
    if d.get("resultado_por_time"):
        L.append("🏆 Vitórias (pts): " + ", ".join(
            f"{t} {p}" for t, p in d["resultado_por_time"].items() if p))
    if d.get("quadro"):
        L.append("📊 Quadro: " + " | ".join(
            f"{q.get('time')} {q.get('v',0)}V {q.get('e',0)}E {q.get('d',0)}D ({q.get('gols',0)} gols)"
            for q in d["quadro"]))
    if d.get("partidas"):
        L.append("🎯 Partidas: " + "; ".join(d["partidas"]))
    gols = d.get("gols") or []
    if gols:
        L.append("⚽ Gols: " + ", ".join(f"{g['atleta']} {g['gols']}" for g in gols))
    cart = d.get("cartoes") or []
    L.append("🟨 Cartões: " + (", ".join(f"{c['atleta']} ({c['tipo']})" for c in cart) or "nenhum"))
    L.append(f"⭐ Bola cheia: {d.get('bola_cheia') or '—'} | Murcha: {d.get('bola_murcha') or '—'}")
    L.append("⏱️ Pontualidade: " + ("todos" if d.get("todos_pontuais")
             else "atrasados: " + (", ".join(d.get("atrasados") or []) or "—")))
    inc = d.get("incertezas") or []
    if inc:
        L.append("\n⚠️ Não tenho certeza de:\n- " + "\n- ".join(inc))
    L.append("\nConfere? Se estiver certo, toque em Confirmar.")
    return "\n".join(L)


def _data_iso(v):
    """Normaliza a data para AAAA-MM-DD (a IA às vezes devolve DD/MM/AAAA)."""
    s = str(v or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return datetime.date.today().isoformat()


def gravar_lancamentos(d: dict):
    """Acrescenta uma linha por atleta presente na aba Lancamentos + a data em Sabados."""
    sh = sheet()
    data = _data_iso(d.get("data"))
    # proteção contra duplo-lançamento (ex.: Confirmar clicado 2x após um erro)
    ja = [r for r in sh.worksheet("Lancamentos").get_all_values()[1:] if r and r[0] == data]
    if ja:
        raise RuntimeError(
            f"o racha de {data} já tem {len(ja)} lançamentos na planilha — não gravei de novo. "
            "Se precisar relançar, apague as linhas dessa data primeiro.")
    gols = {g["atleta"].strip().upper(): g["gols"] for g in (d.get("gols") or [])}
    cart_map = {"amarelo": -1, "azul": -2, "vermelho": -5}
    cart = {}
    for c in (d.get("cartoes") or []):
        cart[c["atleta"].strip().upper()] = cart.get(c["atleta"].strip().upper(), 0) + cart_map.get(c["tipo"], 0)
    bola = {}
    if d.get("bola_cheia"):
        bola[d["bola_cheia"].strip().upper()] = 2
    if d.get("bola_murcha"):
        bola[d["bola_murcha"].strip().upper()] = bola.get(d["bola_murcha"].strip().upper(), 0) - 1
    atrasados = {a.strip().upper() for a in (d.get("atrasados") or [])}
    vit = d.get("resultado_por_time") or {}

    linhas = []
    for time, nomes in (d.get("times") or {}).items():
        # goleiro do time entra também, se ainda não estiver na lista (evita duplicar)
        gk = (d.get("goleiros", {}).get(time) or "").strip()
        todos = list(nomes or [])
        if gk and gk.upper() not in [str(n).strip().upper() for n in todos]:
            todos.append(gk)
        for nome in todos:
            n = nome.strip().upper()
            presenca_pts = 2 if (d.get("todos_pontuais") is False and n in atrasados) else 3
            linhas.append([data, n, time,
                           presenca_pts,
                           gols.get(n, ""),
                           vit.get(time, "") or "",
                           bola.get(n, ""),
                           cart.get(n, "")])
    ws = sh.worksheet("Lancamentos")
    ws.append_rows(linhas, value_input_option="RAW")

    # Sabados: acrescenta a data se ainda não existir
    wss = sh.worksheet("Sabados")
    datas = [r[0] for r in wss.get_all_values()[1:]]
    if data not in datas:
        tipo = "racha"
        wss.append_row([data, tipo, "sim", "sim", ""], value_input_option="RAW")
    return len(linhas)


def gravar_ultimo_racha(d: dict):
    """Grava data/partidas/quadro/bolas na aba UltimoRacha (o site lê de lá)."""
    sh = sheet()
    try:
        ws = sh.worksheet("UltimoRacha")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="UltimoRacha", rows=5, cols=6)
    data = _data_iso(d.get("data"))
    if "-" in data:  # AAAA-MM-DD -> DD/MM/AAAA
        a, m, dd = data.split("-")
        data = f"{dd}/{m}/{a}"
    ws.clear()
    ws.update(values=[
        ["data", "partidas_json", "quadro_json", "bola_cheia", "bola_murcha"],
        [data,
         json.dumps(d.get("partidas") or [], ensure_ascii=False),
         json.dumps(d.get("quadro") or [], ensure_ascii=False),
         str(d.get("bola_cheia") or ""),
         str(d.get("bola_murcha") or "")],
    ], range_name="A1", value_input_option="RAW")


def republicar():
    """Regenera o site. No servidor usa o script oficial (publica em /opt/racha/site,
    a pasta servida pelo Caddy); no Windows roda o gerador direto (OUTPUT do .env)."""
    script = APP_DIR / "deploy" / "gerar-panel.sh"
    if os.name == "posix" and script.exists():
        subprocess.run(["bash", str(script)], check=True)
    else:
        subprocess.run([sys.executable, "gerar_painel_sheets.py"], cwd=APP_DIR, check=True)


# ---------------- montagem de times ----------------
def buscar_confirmados():
    """(sabado, [nomes]) do sistema de presença do site."""
    import gerar_painel as G
    r = requests.get(G.RSVP_URL, params={"action": "list"}, timeout=30)
    r.raise_for_status()
    d = r.json()
    return d.get("sabado", ""), list(d.get("vou") or [])


def montar_times_do_dia(n_times=None, lista=None, gk_escolha=None):
    import gerar_painel_sheets as S
    T = S.carregar()
    if lista:
        sabado, nomes = "", lista
        try:
            sabado, _ = buscar_confirmados()
        except Exception:
            pass
    else:
        sabado, nomes = buscar_confirmados()
    res = M.montar(nomes, T, n_times, gk_escolha=gk_escolha)
    return sabado, res


def ajustar_times(res: dict, texto: str) -> dict:
    """Ajuste em linguagem natural ('troca X com Y', 'põe Z no azul') -> nova atribuição."""
    atual = {t["cor"]: [a["nome"].title() for a in t["atletas"]] for t in res["times"]}
    prompt = (
        "Estes são os times atuais de um racha (JSON {COR: [nomes]}):\n"
        + json.dumps(atual, ensure_ascii=False)
        + f'\n\nO usuário pediu este ajuste: "{texto}"\n\n'
        "Aplique o ajuste e responda SÓ com o JSON completo atualizado no MESMO formato "
        "{COR: [nomes]}, mantendo todos os nomes (não invente nem remova ninguém, a não ser "
        "que o pedido seja explicitamente tirar alguém). Use EXATAMENTE as mesmas chaves/cores "
        "do JSON de entrada — não renomeie nenhuma cor.")
    msg = anthropic_client.messages.create(
        model="claude-opus-5", max_tokens=4000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}])
    novo = _parse_json(next((b.text for b in msg.content if b.type == "text"), ""))
    import gerar_painel_sheets as S
    T = S.carregar()
    return M.montar_manual(novo, T)


def gravar_times(res: dict, sabado: str):
    """Grava os times na aba 'Times' (o site lê de lá). Sem níveis."""
    sh = sheet()
    try:
        ws = sh.worksheet("Times")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="Times", rows=60, cols=9)
    ws.clear()
    ws.update(values=[["sabado", "cor", "atleta", "posicao", "goleiro", "titular", "fiel_pts", "fiel", "ordem"]]
              + M.para_linhas(res, sabado), range_name="A1", value_input_option="RAW")


def _nfb(x):
    try:
        return float(str(x).replace(",", ".") or 0)
    except (TypeError, ValueError):
        return 0.0


def ultimo_consumo(nome):
    """Último lançamento do boteco daquele atleta: (linha, dict) ou (None, None)."""
    sh = sheet()
    cv = sh.worksheet("BarConsumo").get_all_values()
    ch = cv[0]
    alvo = _chave(nome)
    achado = None
    for i, r in enumerate(cv[1:], start=2):
        if _chave(r[ch.index("atleta")]) == alvo:
            achado = (i, dict(zip(ch, r)))
    return achado if achado else (None, None)


def desfazer_consumo(linha, reg):
    """Apaga o lançamento, devolve ao estoque e tira da conta do atleta."""
    sh = sheet()
    atleta = str(reg["atleta"]).strip().upper()
    produto = str(reg["produto"]).strip()
    qtd = int(_nfb(reg["qtd"]))
    valor = _nfb(reg["total"])
    # devolve estoque (item de serviço, tipo resenha, não tem prateleira para devolver)
    pw = sh.worksheet("BarProdutos")
    pv = pw.get_all_values()
    ph = pv[0]
    ic = ph.index("controla_estoque") if "controla_estoque" in ph else None
    for i, r in enumerate(pv[1:], start=2):
        if r[ph.index("produto")].strip().lower() == produto.lower():
            if ic is not None and str(r[ic]).strip().lower() in ("nao", "não", "n"):
                break
            novo = int(_nfb(r[ph.index("estoque")])) + qtd
            pw.update(values=[[novo]], range_name=rowcol_to_a1(i, ph.index("estoque") + 1),
                      value_input_option="RAW")
            break
    # tira da conta
    gw = sh.worksheet("Pagamentos")
    gv = gw.get_all_values()
    gh = gv[0]
    mes = str(reg["data"])[:7]
    M = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
    mes_lbl = f"{M[int(mes[5:7]) - 1]} {mes[:4]}"
    for i, r in enumerate(gv[1:], start=2):
        if (r[gh.index("mes")].strip().upper() == mes_lbl
                and r[gh.index("atleta")].strip().upper() == atleta):
            novo = max(0.0, _nfb(r[gh.index("consumo")]) - valor)
            gw.update(values=[[f"{novo:.2f}"]], range_name=rowcol_to_a1(i, gh.index("consumo") + 1),
                      value_input_option="RAW")
            break
    sh.worksheet("BarConsumo").delete_rows(linha)
    return f"{qtd}x {produto} (R$ {valor:.2f})"


async def cmd_desfazer(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'desfazer NOME' — remove o último lançamento do boteco daquele atleta."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    txt = (update.message.text or "").strip()
    nome = _re.sub(r"^/?desfazer\s*", "", txt, flags=_re.I).strip()
    if not nome:
        await update.message.reply_text("Use: *desfazer NOME* (ex.: desfazer Charles)")
        return
    linha, reg = await asyncio.to_thread(ultimo_consumo, nome)
    if not linha:
        await update.message.reply_text(f"Não achei nenhum lançamento do boteco para '{nome}'.")
        return
    pendentes_desfazer[update.effective_chat.id] = (linha, reg)
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Desfazer", callback_data="und_ok"),
        InlineKeyboardButton("❌ Cancelar", callback_data="und_no")]])
    await update.message.reply_text(
        f"🍺 Último lançamento de {str(reg['atleta']).title()}:\n"
        f"   {int(_nfb(reg['qtd']))}x {reg['produto']} — R$ {_nfb(reg['total']):.2f}\n"
        f"   (registrado em {reg.get('registrado_em', '')})\n\n"
        "Desfazer? O item volta ao estoque e sai da conta dele.", reply_markup=kb)


def _partes_telegram(txt, limite=3500):
    """O Telegram recusa mensagem acima de 4096 caracteres. Quebra em pedacos, sempre em
    fim de linha, para nao cortar uma tag <b> no meio e estragar o HTML."""
    partes, atual = [], ""
    for linha in txt.split("\n"):
        if atual and len(atual) + len(linha) + 1 > limite:
            partes.append(atual)
            atual = linha
        else:
            atual = linha if not atual else atual + "\n" + linha
    if atual:
        partes.append(atual)
    return partes


async def cmd_boteco(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'boteco' - consumo da semana, quem esta devendo, resenha e estoque.

    E o mesmo relatorio que cai sozinho na terca as 9h; a diferenca e que aqui a lista
    por atleta vem so da semana. 'boteco mes' traz o mes inteiro."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    txt = (update.message.text or "").strip().lower()
    detalhe = "mes" if _re.search(r"m[eê]s", txt) else "semana"
    await update.message.reply_text("🍺 Levantando o boteco...")
    try:
        rel = await asyncio.to_thread(RB.montar, sheet(), detalhe, True)
    except Exception as e:
        await update.message.reply_text(f"❌ Nao consegui montar o resumo: {e}")
        return
    for parte in _partes_telegram(rel):
        await update.message.reply_text(parte, parse_mode="HTML",
                                        disable_web_page_preview=True)


# ---------------- trava de presenca por divida ----------------
# A trava vive em tres lugares e eles tem de concordar: o botao do site (JavaScript),
# o trava_presenca.py (desfaz no servidor o que passou) e aqui. O limite e um so, do .env.
ARQ_LIBERADOS = os.path.join(str(APP_DIR), ".liberados_presenca.json")
# Uma liberacao vale por UM racha: do dia em que foi dada ate o sabado que ela cobre.
# A regra esta em conta.liberacao_vale() -- antes eram 7 dias corridos aqui, e como a
# trava roda sabado 12h45 isso perdoava dois rachas (caso do CHICLETE em 12/12/2026).


def _limite_trava():
    return float(os.environ.get("TRAVA_PRESENCA", "90"))


def _devedores_trava():
    """{Nome: saldo} de quem deve acima do limite, pelo mesmo calculo do site."""
    import gerar_painel_sheets as S
    return S.devedores_acima(S.carregar())


def _liberados_ler():
    """{NOME: ISO} das liberacoes ainda validas. Arquivo corrompido nao pode travar o
    comando: nesse caso vale como lista vazia."""
    try:
        with io.open(ARQ_LIBERADOS, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {}
    import conta as C   # a regra de validade e uma so, em conta.py
    return {str(n).upper(): str(q) for n, q in (d or {}).items() if C.liberacao_vale(q)}


def _liberados_gravar(d):
    with io.open(ARQ_LIBERADOS, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def _liberar(nomes):
    """Deixa estes nomes passarem pela trava do servidor por LIBERADO_DIAS dias.

    Existe porque o tesoureiro pode receber em dinheiro antes de lancar: sem isto o
    trava_presenca.py desfazia em duas horas o que ele acabou de incluir na mao."""
    d = _liberados_ler()
    agora = datetime.datetime.now().isoformat(timespec="seconds")
    for n in nomes:
        d[str(n).upper()] = agora
    _liberados_gravar(d)


def _revogar(nomes):
    d = _liberados_ler()
    mudou = False
    for n in nomes:
        if d.pop(str(n).upper(), None) is not None:
            mudou = True
    if mudou:
        _liberados_gravar(d)
    return mudou


# ---------------- presenca (porta de servico da trava do site) ----------------
def _sp_agora():
    """Agora em Brasilia. A trava do painel usa esse mesmo fuso, nao o do celular."""
    import datetime
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("America/Sao_Paulo"))
    except Exception:
        return datetime.datetime.now()


def _na_trava():
    """Sabado das 13h a meia-noite: a janela em que o site esta fechado."""
    a = _sp_agora()
    return a.weekday() == 5 and 13 <= a.hour < 24


_roster_cache = (0.0, None)


def _roster():
    """Elenco do site (ativo=sim, joga!=nao), em cache de 10 min.

    Sem o cache, um 'presenca add NOME' fazia tres leituras da aba Atletas e estourava a
    cota de leitura por minuto do Sheets."""
    global _roster_cache
    import time
    import presenca_auto as PA
    ts, lista = _roster_cache
    if lista is None or time.time() - ts > 600:
        lista = PA.roster()
        _roster_cache = (time.time(), lista)
    return lista


def _presenca_estado():
    """(sabado, vou, naovou, sem_resposta) direto do Apps Script."""
    import presenca_auto as PA
    d = PA._chamar({"action": "list"})   # o Apps Script nao entra na cota do Sheets
    if not d.get("ok"):
        raise RuntimeError("o Apps Script respondeu sem ok: %r" % d)
    vou = sorted({str(n).strip().title() for n in (d.get("vou") or [])})
    nao = sorted({str(n).strip().title() for n in (d.get("naovou") or [])})
    elenco = _roster()
    respondeu = set(vou) | set(nao)
    return d.get("sabado", ""), vou, nao, [n for n in elenco if n not in respondeu]


def _presenca_gravar(nomes, resposta):
    """Grava a resposta de cada nome. Devolve [(nome, ok, erro)]."""
    import time
    import presenca_auto as PA
    saida = []
    for n in nomes:
        try:
            r = PA._chamar({"action": "rsvp", "atleta": n, "resposta": resposta})
            saida.append((n, bool(r.get("ok")), "" if r.get("ok") else repr(r)))
        except Exception as e:
            saida.append((n, False, str(e)))
        time.sleep(0.4)      # o Apps Script serializa; nao adianta martelar
    return saida


def _presenca_nomes(texto):
    """'wesley, jacare e isack' -> ['Wesley', 'Vinicius', 'Isack'] pelo cadastro/apelidos.

    Devolve (reconhecidos, nao_reconhecidos). Fora do elenco tambem cai em nao_reconhecidos:
    melhor recusar do que gravar presenca de um nome que o site nao mostra."""
    m = carregar_alias()
    elenco = {n.upper(): n for n in _roster()}
    brutos = [p.strip() for p in _re.split(r"[,;/]| e ", texto, flags=_re.I) if p.strip()]
    bons, ruins = [], []
    for b in brutos:
        nome, achou = _resolver(b, m)
        if achou and nome.upper() in elenco:
            if elenco[nome.upper()] not in bons:
                bons.append(elenco[nome.upper()])
        else:
            ruins.append(b)
    return bons, ruins


def _presenca_texto(sabado, vou, nao, pend):
    t = ["<b>Presenca - sabado %s</b>" % sabado]
    if _na_trava():
        t.append("🔒 <i>o site esta travado agora (sabado, 13h a meia-noite)."
                 " Aqui no bot voce mexe mesmo assim.</i>")
    t.append("")
    t.append("✅ <b>Vao (%d)</b>: %s" % (len(vou), ", ".join(vou) if vou else "ninguem"))
    t.append("❌ <b>Nao vao (%d)</b>: %s" % (len(nao), ", ".join(nao) if nao else "-"))
    t.append("⏳ <b>Sem resposta (%d)</b>: %s"
             % (len(pend), ", ".join(pend) if pend else "todos responderam"))
    t.append("")
    t.append("<i>presenca add NOME</i> - inclui | <i>presenca tira NOME</i> - tira")
    return "\n".join(t)


async def cmd_presenca(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'presenca' lista; 'presenca add NOME' inclui; 'presenca tira NOME' tira.

    Aceita apelido ('pastor', 'jacare') e varios nomes de uma vez separados por virgula."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    txt = (update.message.text or "").strip()
    resto = _re.sub(r"^/?presen[\u00e7c]a(_add)?\b", "", txt, flags=_re.I).strip(" :=")

    if resto and _re.match(r"^/?presen[\u00e7c]a_add\b", txt, _re.I) \
            and not _re.match(r"^(\+|[-\u2212]|add|inclui|tira|exclui|remove|fora|furou|n)",
                              resto, _re.I):
        resto = "add " + resto        # /presenca_add NOME ja diz a acao no proprio comando

    if not resto:
        try:
            s, v, n, p = await asyncio.to_thread(_presenca_estado)
        except Exception as e:
            await update.message.reply_text("❌ Nao consegui ler a lista: %s" % e)
            return
        await update.message.reply_text(_presenca_texto(s, v, n, p), parse_mode="HTML")
        return

    # duas formas: simbolo ('+joao', '- joao') ou palavra ('add joao', 'tira joao').
    # a palavra exige espaco depois, senao 'Vou' engoliria um nome comecando por 'vou'.
    ADD = r"^(?:\+\s*|(?:add|inclui|incluir|poe|p[\u00f5o]e|vou|volta)\s+)(.+)$"
    TIRA = (r"^(?:[-\u2212]\s*|(?:tira|tirar|exclui|excluir|remove|remover|fora|furou|"
            r"n[\u00e3a]o\s*vou|n[\u00e3a]o\s*vai)\s+)(.+)$")
    m = _re.match(ADD, resto, _re.I)
    if m:
        resposta, alvo = "Vou", m.group(1)
    else:
        m = _re.match(TIRA, resto, _re.I)
        if not m:
            await update.message.reply_text(
                "Use:\n  • <b>presenca</b> - ver a lista\n"
                "  • <b>presenca add NOME</b> - incluir\n"
                "  • <b>presenca tira NOME</b> - tirar\n\n"
                "Aceita apelido e varios de uma vez: <i>presenca add pastor, jacare</i>",
                parse_mode="HTML")
            return
        resposta, alvo = "Nao vou", m.group(1)
    if resposta == "Nao vou":
        resposta = "N\u00e3o vou"        # o Apps Script guarda com acento

    bons, ruins = await asyncio.to_thread(_presenca_nomes, alvo)
    if not bons:
        await update.message.reply_text(
            "Nao reconheci nenhum nome do elenco em %r.\n"
            "Confere a grafia - eu aceito apelido (pastor, jacare, P10...)." % alvo.strip())
        return

    if resposta == "Vou":
        # Aviso, nao bloqueio: no site a trava e dura, mas aqui quem manda e o tesoureiro
        # - ele pode ter recebido em dinheiro e ainda nao lancado. Ao incluir, LIBERA o
        # nome, senao o trava_presenca.py desfaria isto na proxima rodada.
        try:
            deve = await asyncio.to_thread(_devedores_trava)
        except Exception as e:
            deve = {}
            print("nao consegui conferir divida antes da presenca: %s" % e)
        acima = [(n, deve[n]) for n in bons if n in deve]
        if acima:
            await asyncio.to_thread(_liberar, [n for n, _ in acima])
            import conta as _C   # mesma regra de validade do trava_presenca.py
            _sab = _C.sabado_de(datetime.date.today()).strftime("%d/%m")
            await update.message.reply_text(
                u"\U0001F4B3 <b>%s</b> est%s acima do limite de R$ %.0f em aberto \u2014 pelo "
                u"site n\u00e3o conseguiria confirmar.\n\nVou incluir porque o pedido foi seu, "
                u"e liberei da trava autom\u00e1tica <b>s\u00f3 para o racha de %s</b>. "
                u"Depois dele a d\u00edvida trava de novo. Se n\u00e3o era isso, mande "
                u"<i>presenca tira NOME</i>."
                % (", ".join(u"%s (R$ %.2f)" % (n, v) for n, v in acima),
                   u"\u00e1" if len(acima) == 1 else u"\u00e3o",
                   _limite_trava(), _sab),
                parse_mode="HTML")
    else:
        await asyncio.to_thread(_revogar, bons)

    await update.message.reply_text(
        "%s %s..." % ("✅ Incluindo" if resposta == "Vou" else "❌ Tirando", ", ".join(bons)))
    res = await asyncio.to_thread(_presenca_gravar, bons, resposta)
    falhou = [(n, e) for n, ok, e in res if not ok]

    try:
        s, v, n, p = await asyncio.to_thread(_presenca_estado)
        corpo = _presenca_texto(s, v, n, p)
    except Exception as e:
        corpo = "(gravei, mas nao consegui reler a lista: %s)" % e

    cab = []
    ok = [n for n, k, _ in res if k]
    if ok:
        cab.append("✅ <b>%s</b> entrou na lista de quem vai." % ", ".join(ok)
                   if resposta == "Vou"
                   else "❌ <b>%s</b> saiu da lista (marcado como nao vou)." % ", ".join(ok))
        if _na_trava():
            cab.append("<i>(feito com o site travado - so pelo bot da para isso)</i>")
    if falhou:
        cab.append("❌ Nao gravei: %s" % "; ".join("%s (%s)" % (n, e[:60]) for n, e in falhou))
    if ruins:
        cab.append("⚠️ Nao reconheci: %s" % ", ".join(ruins))
    await update.message.reply_text("\n".join(cab) + "\n\n" + corpo, parse_mode="HTML")


def _kb_times():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📣 Publicar no site", callback_data="times_ok"),
        InlineKeyboardButton("❌ Cancelar", callback_data="times_no")]])


import re as _re


async def cmd_times(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'2times' / '3times' / '4times' [: nome, nome, ...] -> monta os times dos confirmados.
    O número de times é decisão do Mateus (obrigatório)."""
    if not so_eu(update):
        return
    texto = (update.message.text or "").strip()
    lista = None
    if ":" in texto:
        cab, nomes = texto.split(":", 1)
        lista = [n.strip() for n in nomes.replace("\n", ",").split(",") if n.strip()]
        texto = cab
    tl = texto.lower()
    m = _re.search(r"([234])\s*times|times\s*([234])", tl)
    n_times = int(m.group(1) or m.group(2)) if m else None
    # "egnaldo linha", "lucas no gol", "2times egnaldo linha lucas linha" — cada nome
    # pega a palavra que vem DEPOIS dele, entao os dois podem ir no mesmo comando.
    escolha = {}
    for g in GOLEIROS_DE_LINHA:
        mg = _re.search(g + r"\s*(?:no|na|=|:)?\s*(gol|linha)", tl)
        if mg:
            escolha[g.upper()] = mg.group(1)
    if not n_times:
        await update.message.reply_text(
            "Quantos times? Me manda: *2times*, *3times* ou *4times*.\n"
            "Opções: `2times egnaldo linha`, `2times lucas gol`, ou os dois juntos "
            "(`2times egnaldo linha lucas linha`) — sem isso eu decido pela regra; "
            "lista manual: `3times: Pagode, Walter, ...`")
        return
    extra = (" (" + ", ".join(f"{n.title()}: {v}" for n, v in sorted(escolha.items())) + ")"
             if escolha else "")
    await update.message.reply_text(f"🧮 Buscando confirmados e montando {n_times} times{extra}...")
    try:
        sabado, res = await asyncio.to_thread(montar_times_do_dia, n_times, lista, escolha)
    except Exception as e:
        await update.message.reply_text(f"❌ Não consegui montar: {e}")
        return
    if res["n_confirmados"] < 2:
        await update.message.reply_text(
            f"Só {res['n_confirmados']} confirmado(s) para {sabado or 'sábado'} — ainda não dá pra montar. "
            "Pode mandar a lista manual: `2times: Nome, Nome, ...`")
        return
    pendentes_times[update.effective_chat.id] = {"res": res, "sabado": sabado}
    await update.message.reply_text(M.formatar_telegram(res, sabado), reply_markup=_kb_times())
    await update.message.reply_text(
        "Pra ajustar, me escreve (ex.: \"troca o Wesley com o Zé\", \"põe o Enzo no amarelo\", "
        "ou \"3times\" pra remontar). Depois toque em Publicar — aí te mando a versão limpa pro grupo.")


# ---------------- nivel do plantel ----------------
ABA_CAD_HIST = "CadastroHistorico"
CAB_CAD_HIST = ["quando", "atleta", "campo", "de", "para", "quem", "origem"]
NIVEL_MIN, NIVEL_MAX = 0, 100
NIVEL_SALTO = 20        # troca maior que isso ganha aviso antes de confirmar
# posicao: aceita o nome inteiro ou a abreviacao que o bot usa na exibicao
POSICOES = {"GOLEIRO": "GOLEIRO", "GOL": "GOLEIRO", "GOLEIRA": "GOLEIRO",
            "ZAGUEIRO": "ZAGUEIRO", "ZAG": "ZAGUEIRO", "ZAGA": "ZAGUEIRO",
            "VOLANTE": "VOLANTE", "VOL": "VOLANTE",
            "MEIA": "MEIA", "MEI": "MEIA", "MEIO": "MEIA", "MEIOCAMPO": "MEIA",
            "ATACANTE": "ATACANTE", "ATA": "ATACANTE", "ATAQUE": "ATACANTE"}


def _registrar_cadastro(sh, nome, campo, antigo, novo, quem):
    """Uma linha por troca no CadastroHistorico. Vale para qualquer campo do cadastro,
    nao so o nivel: sem isso a nota fica na planilha sem ninguem saber de quando e nem
    quem deu (Mateus, 06/12/2026)."""
    try:
        ws = sh.worksheet(ABA_CAD_HIST)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=ABA_CAD_HIST, rows=500, cols=len(CAB_CAD_HIST))
        ws.append_row(CAB_CAD_HIST, value_input_option="USER_ENTERED")
    ws.append_row([_sp_agora().strftime("%Y-%m-%d %H:%M"), str(nome).upper(), str(campo),
                   str(antigo), str(novo), str(quem), "telegram"],
                  value_input_option="USER_ENTERED")


def _gravar_campo(nome, campo, valor, quem):
    """Escreve um campo do atleta na aba Atletas e registra a troca. Devolve o antigo.

    Procura a linha pela coluna nome com _chave (sem acento, sem caixa), nunca por
    indice: a ordem da aba muda quando alguem entra ou sai do racha."""
    sh = sheet()
    ws = sh.worksheet("Atletas")
    cab = [str(c).strip().lower() for c in ws.row_values(1)]
    if "nome" not in cab or campo not in cab:
        raise RuntimeError("a aba Atletas nao tem as colunas nome e %s" % campo)
    c_nome, c_alvo = cab.index("nome") + 1, cab.index(campo) + 1
    linha = None
    for i, n in enumerate(ws.col_values(c_nome)[1:], start=2):
        if _chave(n) == _chave(nome):
            linha = i
            break
    if linha is None:
        raise RuntimeError("nao achei %s na aba Atletas" % nome)
    antigo = str(ws.cell(linha, c_alvo).value or "").strip()
    ws.update_cell(linha, c_alvo, valor)
    _registrar_cadastro(sh, nome, campo, antigo or "vazio", valor, quem)
    return antigo


def _nivel_plantel():
    """Plantel com nivel, posicao e pontos de fiel, do jeito que o montador de times le.

    Usa M._cadastro/M._fiel_pontos de proposito: o que o bot MOSTRA e o que o montador
    USA saem da mesma funcao, entao nao podem divergir se a regra de nivel mudar.
    Devolve (plantel, nao_jogam) - nao_jogam sao os ativos com joga="nao", que o montador
    ignora e por isso ficam fora da lista principal."""
    import gerar_painel_sheets as S
    T = S.carregar()
    cad = M._cadastro(T)
    fiel = M._fiel_pontos(T)
    plantel = []
    for c in cad.values():
        pts, f = fiel.get(c["nome"], (0, False))
        a = dict(c)
        a["fiel_pts"], a["fiel"] = pts, f
        plantel.append(a)
    nao_jogam = sorted(str(r.get("nome", "")).strip().upper()
                       for r in T.get("Atletas", [])
                       if str(r.get("ativo", "")).strip().lower() == "sim"
                       and str(r.get("joga", "")).strip().lower() in ("nao", u"n\u00e3o"))
    return plantel, nao_jogam


def _nivel_na_linha(a):
    """Quanto o goleiro vale NA LINHA, pela mesma regra do _para_linha do montador.
    None quando nao e goleiro."""
    if not a["goleiro"]:
        return None
    nl = a.get("nivel_linha")
    return M.NIVEL_GK_NA_LINHA if nl is None else nl


def _linha_nivel(a, com_pos=True):
    est = u" \u2605" if a["fiel"] else ""
    pos = ""
    if com_pos:
        pos = " <i>%s</i>" % M.POS_ABREV.get(a["pos"], a["pos"][:3])
    return u"<code>%3d</code>%s %s \u00b7 fiel %d%s" % (
        a["nivel"], pos, a["nome"].title(), a["fiel_pts"], est)


def _fmt_nivel(plantel, nao_jogam, modo="nivel"):
    L = [u"\U0001F4CA <b>N\u00edvel do plantel</b> \u2014 %d atletas, escala 0 a 100"
         % len(plantel)]

    def bloco(titulo, gente, com_pos):
        if not gente:
            return
        med = sum(x["nivel"] for x in gente) / float(len(gente))
        L.append("")
        L.append(u"<b>%s</b> (%d, m\u00e9dia %.0f)" % (titulo, len(gente), med))
        for a in sorted(gente, key=lambda x: (-x["nivel"], x["nome"])):
            extra = ""
            nl = _nivel_na_linha(a)
            if nl is not None:
                extra = u" \u00b7 na linha %d%s" % (
                    nl, u" (padr\u00e3o)" if a.get("nivel_linha") is None else "")
            L.append("  " + _linha_nivel(a, com_pos) + extra)

    if modo == "pos":
        for pos in M.POS_ORDEM:
            bloco(pos, [a for a in plantel if a["pos"] == pos], False)
    else:
        bloco(u"\U0001F9E4 Goleiros", [a for a in plantel if a["goleiro"]], False)
        bloco(u"\u26BD Linha", [a for a in plantel if not a["goleiro"]], True)

    if nao_jogam:
        L.append("")
        L.append(u"<i>Ativos que n\u00e3o jogam (fora do montador): %s</i>"
                 % ", ".join(n.title() for n in nao_jogam))
    L.append("")
    L.append(u"<i>\u2605 = atleta fiel. S\u00e3o os mesmos n\u00fameros que o montador usa: "
             u"ele equilibra pela soma dos 6 titulares de linha de cada time.</i>")
    return "\n".join(L)


def _fmt_nivel_um(a, plantel):
    grupo = sorted([x for x in plantel if x["goleiro"] == a["goleiro"]],
                   key=lambda x: (-x["nivel"], x["nome"]))
    lugar = next(i for i, x in enumerate(grupo, 1) if x["nome"] == a["nome"])
    rotulo = "goleiros" if a["goleiro"] else "jogadores de linha"
    med = sum(x["nivel"] for x in grupo) / float(len(grupo))
    L = [u"\U0001F4CA <b>%s</b>" % a["nome"].title(),
         u"  n\u00edvel <b>%d</b> de 100 \u00b7 %s" % (a["nivel"], a["pos"].title()),
         u"  %d\u00ba de %d %s (m\u00e9dia do grupo %.0f)" % (lugar, len(grupo), rotulo, med),
         u"  atleta fiel: %d pontos%s" % (a["fiel_pts"],
                                          u" \u2605" if a["fiel"] else "")]
    nl = _nivel_na_linha(a)
    if nl is not None:
        if a.get("nivel_linha") is None:
            extra = (u" \u2014 padr\u00e3o de goleiro, muda com <code>nivel %s linha 35</code>"
                     % a["nome"].split()[0].lower())
        elif nl == a["nivel"]:
            extra = u" (o mesmo do gol)"
        else:
            extra = ""
        L.append(u"  na linha entra como zagueiro valendo <b>%d</b>%s" % (nl, extra))
    return "\n".join(L)


async def cmd_nivel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'nivel' - o nivel de cada atleta, do mesmo cadastro que monta os times.

    'nivel pos' agrupa por posicao; 'nivel NOME' traz um atleta so (aceita apelido).
    'nivel NOME 70' altera o nivel; 'nivel NOME linha 35' altera quanto o goleiro vale
    quando joga fora do gol (coluna nivel_linha). Os dois pedem confirmacao."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    txt = (update.message.text or "").strip()
    resto = _re.sub(r"^/?n[i\u00ed]ve(l|is)\b", "", txt, flags=_re.I).strip(" :,-")
    await update.message.reply_text(u"\U0001F4CA Buscando o cadastro...")
    try:
        plantel, nao_jogam = await asyncio.to_thread(_nivel_plantel)
    except Exception as e:
        await update.message.reply_text(u"\u274C N\u00e3o consegui ler o cadastro: %s" % e)
        return
    if not plantel:
        await update.message.reply_text(u"Cadastro vazio - nenhum atleta ativo que joga.")
        return
    # 'nivel NOME linha 35' -> altera o nivel que o GOLEIRO vale quando joga na linha
    # (coluna nivel_linha da aba Atletas). Tem de ser testado ANTES do 'nivel NOME 70',
    # senao "egnaldo linha" iria inteiro para o resolvedor de nomes e nao acharia ninguem.
    m_lin = (_re.match(r"^(.+?)\s+(?:na\s+)?linha\s+(-?\d{1,4})$", resto, _re.I)
             if resto else None)
    if m_lin:
        bruto, valor = m_lin.group(1).strip(), int(m_lin.group(2))
        alias = await asyncio.to_thread(carregar_alias)
        nome, ok = _resolver(bruto, alias)
        alvo = next((a for a in plantel if a["nome"] == nome), None) if ok else None
        if not alvo:
            await update.message.reply_text(
                u"Não achei <b>%s</b> no cadastro de quem joga, então não alterei "
                u"nada. Eu aceito apelido." % bruto, parse_mode="HTML")
            return
        if not alvo["goleiro"]:
            await update.message.reply_text(
                u"<b>%s</b> não é goleiro, então ele já joga na linha com o "
                u"nível dele (%d) — não alterei nada. O <i>nível na linha</i> "
                u"serve só para goleiro que às vezes joga fora do gol.\n\n"
                u"Se era o nível normal, manda <code>nivel %s %d</code>."
                % (alvo["nome"].title(), alvo["nivel"], bruto, valor), parse_mode="HTML")
            return
        if not (NIVEL_MIN <= valor <= NIVEL_MAX):
            await update.message.reply_text(
                u"O nível vai de %d a %d e você mandou %d — não gravei."
                % (NIVEL_MIN, NIVEL_MAX, valor))
            return
        if alvo.get("nivel_linha") == valor:
            await update.message.reply_text(
                u"%s já vale %d na linha. Nada a mudar." % (alvo["nome"].title(), valor))
            return
        atual = _nivel_na_linha(alvo)
        pendentes_campo[update.effective_chat.id] = {
            "atleta": alvo["nome"], "campo": "nivel_linha",
            "rotulo": u"nível na linha", "de": atual, "para": valor}
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton(u"✅ Confirmar", callback_data="cad_ok"),
            InlineKeyboardButton(u"❌ Cancelar", callback_data="cad_no")]])
        await update.message.reply_text(
            u"\U0001F9E4 <b>%s</b> · nível %d no gol\nna linha <b>%d</b>%s → "
            u"<b>%d</b>\n\n<i>Só vale quando ele joga fora do gol — aí entra como "
            u"zagueiro valendo isso. No gol, continua %d.</i>"
            % (alvo["nome"].title(), alvo["nivel"], atual,
               u" (padrão)" if alvo.get("nivel_linha") is None else "",
               valor, alvo["nivel"]),
            parse_mode="HTML", reply_markup=kb)
        return
    # 'nivel NOME 70' -> altera. O numero no fim e o que separa alterar de consultar;
    # 'nivel pos' e 'nivel NOME' nao terminam em numero, entao nao caem aqui.
    m_set = _re.match(r"^(.+?)\s+(-?\d{1,4})$", resto) if resto else None
    if m_set:
        bruto, valor = m_set.group(1).strip(), int(m_set.group(2))
        alias = await asyncio.to_thread(carregar_alias)
        nome, ok = _resolver(bruto, alias)
        alvo = next((a for a in plantel if a["nome"] == nome), None) if ok else None
        if not alvo:
            await update.message.reply_text(
                u"N\u00e3o achei <b>%s</b> no cadastro de quem joga, ent\u00e3o n\u00e3o alterei "
                u"nada. Eu aceito apelido." % bruto, parse_mode="HTML")
            return
        if not (NIVEL_MIN <= valor <= NIVEL_MAX):
            await update.message.reply_text(
                u"O n\u00edvel vai de %d a %d e voc\u00ea mandou %d \u2014 n\u00e3o gravei. "
                u"A escala \u00e9 0 a 100 (o 7 antigo virou 70)."
                % (NIVEL_MIN, NIVEL_MAX, valor))
            return
        if valor == alvo["nivel"]:
            await update.message.reply_text(
                u"%s j\u00e1 est\u00e1 com n\u00edvel %d. Nada a mudar."
                % (alvo["nome"].title(), valor))
            return
        pendentes_campo[update.effective_chat.id] = {
            "atleta": alvo["nome"], "campo": "nivel", "rotulo": u"nível",
            "de": alvo["nivel"], "para": valor}
        salto = abs(valor - alvo["nivel"])
        aviso = ""
        if salto >= NIVEL_SALTO:
            aviso = (u"\n\u26A0\uFE0F Salto de %d pontos \u2014 confere se n\u00e3o faltou "
                     u"ou sobrou um d\u00edgito." % salto)
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton(u"\u2705 Confirmar", callback_data="cad_ok"),
            InlineKeyboardButton(u"\u274C Cancelar", callback_data="cad_no")]])
        await update.message.reply_text(
            u"\U0001F4CA <b>%s</b> \u00b7 %s\nn\u00edvel <b>%d</b> \u2192 <b>%d</b>%s\n\n"
            u"<i>Muda o equil\u00edbrio dos pr\u00f3ximos times e fica registrado com data e "
            u"quem pediu.</i>"
            % (alvo["nome"].title(), alvo["pos"].title(), alvo["nivel"], valor, aviso),
            parse_mode="HTML", reply_markup=kb)
        return
    if resto and _re.match(r"^(pos|posi[c\u00e7][a\u00e3]o|posicoes|posi\u00e7\u00f5es)$",
                           resto.lower()):
        corpo = _fmt_nivel(plantel, nao_jogam, modo="pos")
    elif resto:
        alias = await asyncio.to_thread(carregar_alias)
        nome, ok = _resolver(resto, alias)
        alvo = next((a for a in plantel if a["nome"] == nome), None) if ok else None
        if not alvo:
            await update.message.reply_text(
                u"N\u00e3o achei <b>%s</b> no cadastro de quem joga. Eu aceito apelido "
                u"(pastor, jacar\u00e9...). Manda <i>nivel</i> sem nome para a lista inteira."
                % resto, parse_mode="HTML")
            return
        corpo = _fmt_nivel_um(alvo, plantel)
    else:
        corpo = _fmt_nivel(plantel, nao_jogam)
    for parte in _partes_telegram(corpo):
        await update.message.reply_text(parte, parse_mode="HTML",
                                        disable_web_page_preview=True)


async def cmd_posicao(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'posicao NOME ZAGUEIRO' altera a posicao; 'posicao' sozinho lista o plantel
    agrupado por posicao (o mesmo que 'nivel pos')."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    txt = (update.message.text or "").strip()
    resto = _re.sub(r"^/?posi[c\u00e7][a\u00e3]o\b", "", txt, flags=_re.I).strip(" :,-")
    await update.message.reply_text(u"\U0001F4CA Buscando o cadastro...")
    try:
        plantel, nao_jogam = await asyncio.to_thread(_nivel_plantel)
    except Exception as e:
        await update.message.reply_text(u"\u274C N\u00e3o consegui ler o cadastro: %s" % e)
        return
    if not resto:
        for parte in _partes_telegram(_fmt_nivel(plantel, nao_jogam, modo="pos")):
            await update.message.reply_text(parte, parse_mode="HTML",
                                            disable_web_page_preview=True)
        return
    # a posicao e sempre a ULTIMA palavra: o nome pode ter mais de uma ("ze da padaria")
    partes = resto.split()
    if len(partes) < 2:
        await update.message.reply_text(
            u"Faltou a posi\u00e7\u00e3o. Use <i>posicao NOME ZAGUEIRO</i>. Valem: "
            u"GOLEIRO, ZAGUEIRO, VOLANTE, MEIA, ATACANTE (ou gol, zag, vol, mei, ata).",
            parse_mode="HTML")
        return
    bruto, pos_raw = " ".join(partes[:-1]), partes[-1]
    pos = POSICOES.get(_chave(pos_raw))
    if not pos:
        await update.message.reply_text(
            u"N\u00e3o conhe\u00e7o a posi\u00e7\u00e3o <b>%s</b>, ent\u00e3o n\u00e3o alterei nada. "
            u"Valem: GOLEIRO, ZAGUEIRO, VOLANTE, MEIA, ATACANTE (ou gol, zag, vol, mei, ata)."
            % pos_raw, parse_mode="HTML")
        return
    alias = await asyncio.to_thread(carregar_alias)
    nome, ok = _resolver(bruto, alias)
    alvo = next((a for a in plantel if a["nome"] == nome), None) if ok else None
    if not alvo:
        await update.message.reply_text(
            u"N\u00e3o achei <b>%s</b> no cadastro de quem joga, ent\u00e3o n\u00e3o alterei nada. "
            u"Eu aceito apelido." % bruto, parse_mode="HTML")
        return
    if alvo["pos"] == pos:
        await update.message.reply_text(
            u"%s j\u00e1 est\u00e1 como %s. Nada a mudar." % (alvo["nome"].title(), pos.title()))
        return
    aviso = ""
    if pos == "GOLEIRO" and not alvo["goleiro"]:
        aviso = (u"\n\u26A0\uFE0F A coluna <b>goleiro</b> dele continua fora do 'sim', ent\u00e3o o "
                 u"montador vai seguir escalando ele na linha. Posso ajustar isso se voc\u00ea pedir.")
    elif pos != "GOLEIRO" and alvo["goleiro"]:
        aviso = (u"\n\u26A0\uFE0F Ele est\u00e1 marcado como goleiro na coluna <b>goleiro</b>, e isso "
                 u"n\u00e3o muda aqui \u2014 o montador continua podendo escalar ele no gol.")
    pendentes_campo[update.effective_chat.id] = {
        "atleta": alvo["nome"], "campo": "posicao", "rotulo": u"posi\u00e7\u00e3o",
        "de": alvo["pos"], "para": pos}
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(u"\u2705 Confirmar", callback_data="cad_ok"),
        InlineKeyboardButton(u"\u274C Cancelar", callback_data="cad_no")]])
    await update.message.reply_text(
        u"\U0001F4CA <b>%s</b> \u00b7 n\u00edvel %d\nposi\u00e7\u00e3o <b>%s</b> \u2192 <b>%s</b>%s\n\n"
        u"<i>Muda a forma\u00e7\u00e3o dos pr\u00f3ximos times e fica registrado com data e quem pediu.</i>"
        % (alvo["nome"].title(), alvo["nivel"], alvo["pos"].title(), pos.title(), aviso),
        parse_mode="HTML", reply_markup=kb)


MESES_FECH = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET",
               "OUT", "NOV", "DEZ"]


def _brl(v):
    """-1234.5 -> '-R$ 1.234,50'. Numero de dinheiro se le com ponto de milhar."""
    s = "%0.2f" % abs(v)
    inteiro, dec = s.split(".")
    grupos = ""
    while len(inteiro) > 3:
        grupos = "." + inteiro[-3:] + grupos
        inteiro = inteiro[:-3]
    return "%sR$ %s%s,%s" % ("-" if v < -0.0001 else "", inteiro, grupos, dec)


def _mes_seguinte_fech(mes):
    """'NOV 2026' -> 'DEZ 2026'."""
    p = str(mes or "").strip().upper().split()
    if len(p) != 2 or p[0] not in MESES_FECH:
        return ""
    i = MESES_FECH.index(p[0])
    try:
        ano = int(p[1])
    except ValueError:
        return ""
    return "JAN %d" % (ano + 1) if i == 11 else "%s %d" % (MESES_FECH[i + 1], ano)


def _explica_carry(f, prox):
    """Por que o saldo que passou e diferente do que fechou, quando ha explicacao.

    Mesma regra do fechamento_mes.py e do auditoria_cobranca.py: ajuste marcado com
    [ajuste] na obs do mes novo, multa de virada embutida no s_a em vez da coluna
    multa_chu (convencao de ate outubro/2026) e credito que a virada antiga nao levava
    adiante. Devolve o texto da explicacao, ou None quando e erro de verdade."""
    dif = round(_nfb(f.get("passou_s_a")) - _nfb(f.get("saldo_final")), 2)
    saldo = _nfb(f.get("saldo_final"))
    if prox and "[ajuste]" in str(prox.get("obs", "")).lower():
        return u"ajuste à mão, com a razão na obs"
    multa = _nfb(prox.get("multa_chu")) if prox else 0.0
    if abs(dif - 30.0) <= 0.011 and multa <= 0.011:
        return u"multa de virada embutida no s_a (cobrança certa)"
    if abs(dif - 30.0) <= 0.011 and multa >= 29.989:
        return None          # multa cobrada duas vezes: isso é erro, e dos caros
    if saldo < -0.011 and abs(_nfb(f.get("passou_s_a"))) <= 0.011:
        return u"crédito que a virada antiga não levava adiante"
    return None


def _texto_fechamento():
    """Como cada mes fechou e quanto passou para o seguinte.

    Le a aba Fechamentos, que e o retrato congelado de cada mes (fechamento_mes.py, todo
    dia 1o). Sem ela nao ha como saber se o saldo do dia 31 foi o mesmo que entrou no dia
    1o: a linha do mes anterior pode ter sido editada depois, e o recalculo na hora muda
    as duas pontas juntas."""
    import datetime
    import conta as C
    sh = sheet()
    try:
        fech = sh.worksheet("Fechamentos").get_all_records()
    except Exception:
        fech = []
    pg = sh.worksheet("Pagamentos").get_all_records()
    idx = {(str(r.get("mes", "")).strip().upper(),
            str(r.get("atleta", "")).strip().upper()): r for r in pg}

    def tem(r, campo):
        return str(r.get(campo, "")).strip() != ""

    L = [u"📘 <b>Fechamento mês a mês</b>"]
    meses = sorted({str(r.get("mes", "")).strip().upper() for r in fech if r.get("mes")},
                   key=C.ordem_mes)
    if not meses:
        L.append(u"\nNenhum mês congelado ainda. O fechamento roda sozinho todo dia 1º; "
                 u"para congelar um mês na mão, no servidor: "
                 u"<code>fechamento_mes.py \"NOV 2026\"</code>")
    for mes in meses[-4:]:
        prox_mes = _mes_seguinte_fech(mes)
        rs = [r for r in fech if str(r.get("mes", "")).strip().upper() == mes]
        aberto = sum(_nfb(r.get("saldo_final")) for r in rs if _nfb(r.get("saldo_final")) > 0)
        credito = -sum(_nfb(r.get("saldo_final")) for r in rs if _nfb(r.get("saldo_final")) < 0)
        devendo = sum(1 for r in rs if _nfb(r.get("saldo_final")) > 0.011)
        com = [r for r in rs if tem(r, "passou_s_a")]
        passou = sum(_nfb(r.get("passou_s_a")) for r in com)
        base = sum(_nfb(r.get("saldo_final")) for r in com)
        erros, explicadas = [], []
        for r in com:
            d = round(_nfb(r.get("passou_s_a")) - _nfb(r.get("saldo_final")), 2)
            if abs(d) <= 0.011:
                continue
            por = _explica_carry(r, idx.get((prox_mes, str(r.get("atleta", "")).strip().upper())))
            (explicadas if por else erros).append((r, d, por))
        sobra = round(passou - base - sum(d for _, d, _ in explicadas), 2)

        L.append(u"\n<b>%s</b> — no último dia: <b>%s</b> em aberto (%d de %d devendo)"
                 % (mes, _brl(aberto), devendo, len(rs)))
        if credito > 0.011:
            L.append(u"  crédito de quem pagou adiantado: %s" % _brl(credito))
        if not com:
            L.append(u"  o mês seguinte ainda não existe na planilha")
        elif not erros and abs(sobra) <= 0.011:
            L.append(u"  passou para %s: <b>%s</b> ✅%s"
                     % (prox_mes or u"o mês seguinte", _brl(passou),
                        u" (com %d diferença(s) explicada(s))" % len(explicadas)
                        if explicadas else u""))
        else:
            L.append(u"  passou <b>%s</b> para %s, e falta explicar %s 🚨"
                     % (_brl(passou), prox_mes or u"o mês seguinte", _brl(sobra)))
        for r, d, _por in erros:
            L.append(u"  • %s: fechou %s, passou %s"
                     % (str(r.get("atleta", "")).title(),
                        _brl(_nfb(r.get("saldo_final"))), _brl(_nfb(r.get("passou_s_a")))))
        for r, d, por in explicadas:
            L.append(u"  <i>• %s: %s (%s)</i>"
                     % (str(r.get("atleta", "")).title(), _brl(d), por))

    hoje = datetime.date.today()
    mes_at = "%s %d" % (MESES_FECH[hoje.month - 1], hoje.year)
    rs = [r for r in pg if str(r.get("mes", "")).strip().upper() == mes_at]
    if rs:
        dev = sum(_nfb(r.get("s_a")) + _nfb(r.get("mensalidade")) + _nfb(r.get("multa_chu"))
                  + _nfb(r.get("consumo")) for r in rs)
        pago = sum(_nfb(r.get("valor_pago")) for r in rs)
        L.append(u"\n<b>%s</b> (em andamento, dia %d)" % (mes_at, hoje.day))
        L.append(u"  cobrado %s · recebido %s · em aberto <b>%s</b>"
                 % (_brl(dev), _brl(pago), _brl(dev - pago)))
    L.append(u"\n<i>O retrato de cada mês fica congelado na aba Fechamentos da planilha: "
             u"é ele que prova que o saldo do dia 31 é o mesmo que entrou no dia 1º.</i>")
    return "\n".join(L)


def _texto_caixa():
    """Quanto o racha tem em caixa, com a memoria de calculo.

    Usa o caixa.py, que e a fonte unica da conta: a receita mora em DOIS lugares (a aba
    Movimentos ate Jul/2026 e a coluna valor_pago do Pagamentos de Ago/2026 em diante) e
    somar os dois sem o corte conta a mesma mensalidade duas vezes."""
    import caixa as K
    cx, partes, ignoradas = K.calcular(sheet())
    L = [u"\U0001F4B0 <b>Caixa do racha</b>", ""]
    for rotulo, v in partes:
        if abs(v) < 0.005:
            continue
        L.append(u"  %s: <b>%s</b>" % (rotulo, K.brl(v)))
    L.append("")
    L.append(u"<b>Caixa hoje: %s</b>" % K.brl(cx))
    for x in ignoradas:
        L.append(u"\U0001F6A8 linha do Pagamentos com mes ilegivel fora da conta: %s" % x)

    ult = K.ultimo_informado(sheet())
    L.append("")
    if not ult:
        L.append(u"<i>Nenhum saldo de banco informado ainda. Me manda "
                 u"<code>caixa 1234,56</code> com o saldo do Itau que eu passo a "
                 u"conferir todo dia.</i>")
    else:
        banco = K.nf(ult.get("saldo_banco"))
        dif = round(cx - banco, 2)
        L.append(u"<i>Última conferência: %s em %s.</i>"
                 % (K.brl(banco), ult.get("data")))
        if abs(dif) <= K.CENTAVO:
            L.append(u"<i>Bate com o banco \u2705</i>")
        else:
            L.append(u"<i>Desde então os livros andaram %s%s.</i>"
                     % ("+" if dif >= 0 else "", K.brl(dif)))
        L.append(u"<i>Para conferir de novo: <code>caixa &lt;saldo do Itaú&gt;</code></i>")
    return "\n".join(L)


def _gravar_caixa(valor):
    """Registra o saldo do banco e devolve (caixa, diferenca)."""
    import caixa as K
    sh = sheet()
    cx, _, _ = K.calcular(sh)
    dif = K.registrar(sh, valor, cx, "informado no Telegram")
    return cx, dif


async def cmd_caixa(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'caixa' - quanto tem em caixa. 'caixa 1234,56' registra o saldo do Itau."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    txt = (update.message.text or "").strip()
    m = _re.match(r"^/?caixa\s+(.+)$", txt, _re.I)
    if m:
        bruto = m.group(1).strip().replace("R$", "").replace(" ", "")
        # 1.574,99 e 1574.99 valem o mesmo; o ponto de milhar sai, a virgula vira ponto
        if "," in bruto:
            bruto = bruto.replace(".", "").replace(",", ".")
        try:
            valor = float(bruto)
        except ValueError:
            await update.message.reply_text(
                u"\u274c N\u00e3o entendi o valor %r. Use <code>caixa 1574,99</code>."
                % m.group(1).strip(), parse_mode="HTML")
            return
        await update.message.reply_text(u"\U0001F4B0 Conferindo com os livros...")
        try:
            cx, dif = await asyncio.to_thread(_gravar_caixa, valor)
        except Exception as e:
            await update.message.reply_text(u"\u274c N\u00e3o consegui: %s" % e)
            return
        if abs(dif) <= 0.011:
            await update.message.reply_text(
                u"\u2705 <b>Bate.</b> Banco %s, livros %s. Conferência registrada."
                % (_brl(valor), _brl(cx)), parse_mode="HTML")
        else:
            await update.message.reply_text(
                u"\U0001F6A8 <b>N\u00e3o bate.</b> Banco %s, livros %s \u2014 %s de "
                u"diferen\u00e7a.\nRegistrei na aba Conciliacao. A compara\u00e7\u00e3o "
                u"de hoje \u00e9 exata: nada aconteceu entre a leitura do banco e a conta."
                % (_brl(valor), _brl(cx), _brl(dif)), parse_mode="HTML")
        return
    await update.message.reply_text(u"\U0001F4B0 Somando o caixa...")
    try:
        corpo = await asyncio.to_thread(_texto_caixa)
    except Exception as e:
        await update.message.reply_text(u"\u274c N\u00e3o consegui montar: %s" % e)
        return
    for parte in _partes_telegram(corpo):
        await update.message.reply_text(parte, parse_mode="HTML",
                                        disable_web_page_preview=True)


async def cmd_fechamento(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'fechamento' - como cada mes fechou e quanto passou para o mes seguinte."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    await update.message.reply_text(u"\U0001F4D8 Levantando os fechamentos...")
    try:
        txt = await asyncio.to_thread(_texto_fechamento)
    except Exception as e:
        await update.message.reply_text(u"\u274c N\u00e3o consegui montar: %s" % e)
        return
    for parte in _partes_telegram(txt):
        await update.message.reply_text(parte, parse_mode="HTML",
                                        disable_web_page_preview=True)


def _texto_comandos():
    """Fonte UNICA da ajuda: /start, /help e 'comandos' mostram esta mesma lista, para
    nao existir uma lista certa e outra desatualizada."""
    return u"""⚽ <b>Bot do Racha REA</b>

Manda a <b>foto da súmula</b> que eu leio, te mando o resumo pra conferir e, no seu OK,
lanço no painel.

📊 <b>Nível</b>
  • <code>nivel</code> — nível de cada atleta, goleiros e linha, com média
  • <code>nivel pos</code> — agrupado por posição
  • <code>nivel NOME</code> — um atleta só
  • <code>nivel NOME 70</code> — <b>altera</b> o nível (pede confirmação e registra quem mudou)
  • <code>nivel NOME linha 35</code> — <b>altera</b> quanto o goleiro vale quando joga na linha

🎯 <b>Posição</b>
  • <code>posicao</code> — o plantel agrupado por posição
  • <code>posicao NOME ZAGUEIRO</code> — <b>altera</b> a posição (gol, zag, vol, mei, ata também valem)

🍺 <b>Boteco</b>
  • <code>boteco</code> — consumo da semana, quem deve, quem marcou resenha e estoque
  • <code>boteco mes</code> — o mês inteiro
  • <code>desfazer NOME</code> — apaga o último lançamento do boteco dele

💰 <b>Dinheiro</b>
  • <code>fechamento</code> — como cada mês fechou e quanto passou para o seguinte
  • <code>caixa</code> — quanto o racha tem em caixa
  • <code>caixa 1574,99</code> — informa o saldo do Itaú e confere

👥 <b>Times</b>
  • <code>2times</code> / <code>3times</code> / <code>4times</code> — monta os times dos confirmados
  • <code>2times egnaldo linha lucas gol</code> — onde os goleiros de linha jogam
  • <code>3times: Nome, Nome, ...</code> — lista manual

✅ <b>Presença</b>
  • <code>presenca</code> — lista do sábado
  • <code>presenca add NOME</code> / <code>presenca tira NOME</code> — inclui / tira
    (funciona mesmo com o site travado das 13h à meia-noite)

❓ <b>Ajuda</b>
  • <code>comandos</code> — esta lista

<i>Funciona com ou sem barra. Depois do resumo da súmula ou dos times, escreve a
correção em português: "Walter 1 gol", "troca o Wesley com o Zé".</i>
🌐 https://racharea.com.br"""


async def cmd_comandos(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """'comandos' - a lista de tudo que o bot faz."""
    if not so_eu(update):
        await negar_acesso(update)
        return
    for parte in _partes_telegram(_texto_comandos()):
        await update.message.reply_text(parte, parse_mode="HTML",
                                        disable_web_page_preview=True)


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    return await cmd_comandos(update, ctx)


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not so_eu(update):
        return
    await update.message.reply_text("👀 Lendo a súmula...")
    photo = update.message.photo[-1]  # maior resolução
    f = await ctx.bot.get_file(photo.file_id)
    img = bytes(await f.download_as_bytearray())
    try:
        d = await asyncio.to_thread(extrair_sumula, img, "image/jpeg")
        d = await asyncio.to_thread(normalizar_dados, d)
    except Exception as e:
        await update.message.reply_text(f"❌ Não consegui ler: {e}")
        return
    pendentes[update.effective_chat.id] = d
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirmar", callback_data="ok"),
        InlineKeyboardButton("❌ Cancelar", callback_data="no")]])
    await update.message.reply_text(formata_resumo(d), reply_markup=kb)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not so_eu(update):
        await negar_acesso(update)
        return
    cid = update.effective_chat.id
    txt = (update.message.text or "").strip()
    if _re.match(r"^/?([234]\s*)?times", txt.lower()):
        return await cmd_times(update, ctx)
    if _re.match(r"^/?desfazer\b", txt.lower()):
        return await cmd_desfazer(update, ctx)
    if _re.match(r"^/?(boteco|bar)\b", txt.lower()):
        return await cmd_boteco(update, ctx)
    if _re.match(r"^/?fechamento", txt.lower()):
        return await cmd_fechamento(update, ctx)
    if _re.match(r"^/?caixa\b", txt.lower()):
        return await cmd_caixa(update, ctx)
    if _re.match(r"^/?presen[çc]a\b", txt.lower()):
        return await cmd_presenca(update, ctx)
    if _re.match(r"^/?(comandos|ajuda)\b", txt.lower()):
        return await cmd_comandos(update, ctx)
    if _re.match(r"^/?posi[c\u00e7][a\u00e3]o\b", txt.lower()):
        return await cmd_posicao(update, ctx)
    if _re.match(r"^/?n[ií]ve(l|is)\b", txt.lower()):
        return await cmd_nivel(update, ctx)
    d = pendentes.get(cid)
    if not d and cid in pendentes_times:
        # ajuste dos times por chat
        await update.message.reply_text("✏️ Ajustando os times...")
        try:
            res = await asyncio.to_thread(ajustar_times, pendentes_times[cid]["res"], txt)
        except Exception as e:
            await update.message.reply_text(f"❌ Não consegui ajustar: {e}")
            return
        pendentes_times[cid]["res"] = res
        await update.message.reply_text(M.formatar_telegram(res, pendentes_times[cid]["sabado"]),
                                        reply_markup=_kb_times())
        return
    if not d:
        await update.message.reply_text(
            "Manda a foto da súmula que eu leio (ou escreve *times* pra eu montar os times dos "
            "confirmados). Depois do resumo, se algo estiver errado, é só me escrever a correção "
            "(ex.: \"Walter 1 gol\", \"troca o Zé com o Enzo\").")
        return
    await update.message.reply_text("✏️ Aplicando sua correção...")
    try:
        d = await asyncio.to_thread(aplicar_correcao, d, update.message.text)
        d = await asyncio.to_thread(normalizar_dados, d)
    except Exception as e:
        await update.message.reply_text(f"❌ Não consegui aplicar a correção: {e}")
        return
    pendentes[cid] = d
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirmar", callback_data="ok"),
        InlineKeyboardButton("❌ Cancelar", callback_data="no")]])
    await update.message.reply_text(formata_resumo(d), reply_markup=kb)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id not in ALLOWED_IDS:
        return
    cid = q.message.chat.id
    if q.data in ("und_ok", "und_no"):
        pend = pendentes_desfazer.pop(cid, None)
        if q.data == "und_no" or not pend:
            await q.edit_message_text("❌ Cancelado — nada foi alterado.")
            return
        await q.edit_message_text("⏳ Desfazendo...")
        try:
            desc = await asyncio.to_thread(desfazer_consumo, pend[0], pend[1])
            await asyncio.to_thread(republicar)
            await q.message.reply_text(
                f"✅ Desfeito: {desc} de {str(pend[1]['atleta']).title()}.\n"
                "Voltou ao estoque e saiu da conta dele. Site já atualizado.")
        except Exception as e:
            await q.message.reply_text(f"❌ Erro ao desfazer: {e}")
        return
    if q.data in ("cad_ok", "cad_no"):
        pend = pendentes_campo.pop(cid, None)
        if q.data == "cad_no" or not pend:
            await q.edit_message_text(u"\u274C Cancelado \u2014 o cadastro n\u00e3o mudou.")
            return
        await q.edit_message_text(u"\u23F3 Gravando...")
        _u = q.from_user
        quem = _u.username or _u.full_name or str(_u.id)
        try:
            antigo = await asyncio.to_thread(_gravar_campo, pend["atleta"], pend["campo"],
                                             pend["para"], quem)
        except Exception as e:
            await q.message.reply_text(u"\u274C Erro ao gravar: %s" % e)
            return
        await q.message.reply_text(
            u"\u2705 <b>%s</b>: %s %s \u2192 <b>%s</b>, gravado na aba Atletas e registrado em "
            u"CadastroHistorico.\n\n<i>Vale do pr\u00f3ximo <code>times</code> em diante \u2014 "
            u"time j\u00e1 montado n\u00e3o se remonta sozinho.</i>"
            % (pend["atleta"].title(), pend["rotulo"], antigo or "vazio", pend["para"]),
            parse_mode="HTML")
        return
    if q.data in ("times_ok", "times_no"):
        pt = pendentes_times.pop(cid, None)
        if q.data == "times_no" or not pt:
            await q.edit_message_text("❌ Times descartados. Escreve *times* quando quiser montar de novo.")
            return
        await q.edit_message_text("⏳ Publicando os times no site...")
        try:
            await asyncio.to_thread(gravar_times, pt["res"], pt["sabado"])
            await asyncio.to_thread(republicar)
            await q.message.reply_text(
                "✅ Times publicados no site!\n\n📋 Versão limpa pro grupo (SEM níveis) — pode encaminhar:")
            await q.message.reply_text(
                M.formatar_publico(pt["res"], pt["sabado"]) + "\n\n🌐 https://racharea.com.br (aba 👥 Times)")
        except Exception as e:
            await q.message.reply_text(f"❌ Erro ao publicar: {e}")
        return
    d = pendentes.pop(cid, None)
    if q.data == "no" or d is None:
        await q.edit_message_text("❌ Cancelado. Manda a foto de novo quando quiser.")
        return
    await q.edit_message_text("⏳ Lançando no painel...")
    duplicado = False
    n = 0
    try:
        n = await asyncio.to_thread(gravar_lancamentos, d)
    except RuntimeError as e:  # data já lançada — segue só com o quadro do último racha
        duplicado = True
        await q.message.reply_text(f"ℹ️ {e}")
    except Exception as e:
        await q.message.reply_text(f"❌ Erro ao lançar: {e}")
        return
    try:
        await asyncio.to_thread(gravar_ultimo_racha, d)
    except Exception as e:
        await q.message.reply_text(f"⚠️ Não consegui atualizar o quadro 'Último racha': {e}")
    try:
        await asyncio.to_thread(republicar)
        ok = ("✅ Quadro 'Último racha' atualizado e painel republicado.\n" if duplicado else
              f"✅ Lançado! {n} atletas gravados, último racha atualizado e painel republicado.\n")
        await q.message.reply_text(ok + "https://racharea.com.br")
    except Exception as e:
        await q.message.reply_text(
            f"⚠️ Dados GRAVADOS — mas falhou regenerar o painel: {e}\n"
            "Sem pânico: o site atualiza sozinho em até 15 min. NÃO reenvie a súmula.")


# Menu do '/' no Telegram: o app mostra esta lista enquanto o Mateus digita. E so o
# atalho - a lista completa, com as variacoes de cada comando, esta em _texto_comandos().
COMANDOS_MENU = [
    ("comandos", u"lista de tudo que eu fa\u00e7o"),
    ("nivel", u"n\u00edvel dos atletas (nivel NOME 70 altera)"),
    ("posicao", u"posi\u00e7\u00e3o dos atletas (posicao NOME ZAGUEIRO altera)"),
    ("boteco", u"consumo da semana, quem deve e estoque"),
    ("times", u"monta os times dos confirmados"),
    ("presenca", u"lista do s\u00e1bado (add/tira NOME)"),
    ("desfazer", u"apaga o \u00faltimo lan\u00e7amento do boteco"),
    ("fechamento", u"como o m\u00eas fechou e o que passou para o seguinte"),
    ("caixa", u"quanto tem em caixa (caixa 1574,99 confere com o banco)"),
]


async def _registrar_menu(app):
    """Publica COMANDOS_MENU no Telegram. Falhar aqui nao pode derrubar o bot: sem o
    menu ele continua respondendo tudo, so perde o autocomplete."""
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMANDOS_MENU])
        print("menu de comandos registrado (%d)" % len(COMANDOS_MENU))
    except Exception as e:
        print("nao consegui registrar o menu de comandos: %s" % e)


def main():
    app = Application.builder().token(TOKEN).post_init(_registrar_menu).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", start))
    app.add_handler(CommandHandler("times", cmd_times))
    app.add_handler(CommandHandler("desfazer", cmd_desfazer))
    app.add_handler(CommandHandler("boteco", cmd_boteco))
    app.add_handler(CommandHandler("bar", cmd_boteco))
    app.add_handler(CommandHandler("fechamento", cmd_fechamento))
    app.add_handler(CommandHandler("caixa", cmd_caixa))
    app.add_handler(CommandHandler("presenca", cmd_presenca))
    app.add_handler(CommandHandler("presenca_add", cmd_presenca))
    app.add_handler(CommandHandler("nivel", cmd_nivel))
    app.add_handler(CommandHandler("niveis", cmd_nivel))
    app.add_handler(CommandHandler("posicao", cmd_posicao))
    app.add_handler(CommandHandler("comandos", cmd_comandos))
    app.add_handler(CommandHandler("ajuda", cmd_comandos))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))
    print("Bot do Racha REA rodando...")
    app.run_polling()


if __name__ == "__main__":
    main()
