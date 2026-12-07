# -*- coding: utf-8 -*-
"""
Montagem de times do Racha REA — pelas regras do Mateus (rev. 26/10/2026).

REGRAS (rev. 26/10/2026 v4):
 1) Time = 6 titulares de linha + 1 goleiro + reservas. Time com 6 na linha e SEM goleiro
    é válido (linha reveza no gol).
 2) QUEM DECIDE o nº de times é o Mateus, no comando: "2times", "3times" ou "4times".
    Sem número o bot pergunta (não monta sozinho).
 3) "Titular" tem DOIS sentidos, e não são a mesma lista:
    - para EQUILIBRAR os times: os 6 de linha de MAIOR NÍVEL;
    - para decidir QUEM COMEÇA JOGANDO: os 6 de linha com MAIS pontos de Atleta Fiel.
    O nível divide os times; o fiel decide quem senta no banco.
 4) EQUILÍBRIO: soma dos níveis dos TITULARES DE LINHA o mais igual possível (prioridade
    máxima) E soma dos níveis dos RESERVAS também equilibrada (2º critério).
 5) GOLEIROS entram DEPOIS, como compensação: o melhor goleiro (Alexandre) vai pro time
    com MENOR soma de linha titular; empates são SORTEADOS.
 6) Goleiros que tambem jogam na linha (Egnaldo, Lucas): o Mateus decide no comando
    ("egnaldo linha", "lucas gol", ou os dois juntos). Sem escolha,
    automático: ordem de gol por nível (Alexandre > Iroshi > Egnaldo); goleiro que sobrar
    joga na linha como ZAGUEIRO; goleiro que faltar, o próximo assume. O nível que ele
    vale na linha vem da coluna `nivel_linha` da aba Atletas (Egnaldo 35, Lucas 40);
    quem não tem nada nessa coluna cai para NIVEL_GK_NA_LINHA (40).
 7) POSIÇÕES por cota: cada posição repartida o mais igual possível (dif. máx. 1 por
    posição entre times), de trás pra frente (ZAG→VOL→MEI→ATA); time com menos defensores
    tem preferência pelo próximo volante etc. Total de linha: dif. máx. 1.
 8) NÃO determinístico: empates e escolhas equivalentes são SORTEADOS — cada rodada do
    comando pode variar os times (mantendo o equilíbrio).
 9) NÍVEIS: escala 0-100 (a antiga 1-10 x10, para caber meio ponto: 5,5 vira 55).
    Aparecem SÓ na mensagem do Telegram pro Mateus (formatar_telegram, com as somatórias
    de titulares e reservas). A versão pública NUNCA mostra nível.
10) Depois da distribuição por cotas, roda um refinamento de até 300 passadas trocando
    jogadores 1x1 de MESMA posição entre times, aceitando a troca só quando o equilíbrio
    melhora — assim as cotas de posição e o total de cada time ficam preservados.
"""
import random
import unicodedata
import itertools

CORES = ["AZUL", "AMARELO", "ROSA", "VASCO"]
POS_ORDEM = ["GOLEIRO", "ZAGUEIRO", "VOLANTE", "MEIA", "ATACANTE"]
POS_ABREV = {"GOLEIRO": "GOL", "ZAGUEIRO": "ZAG", "VOLANTE": "VOL", "MEIA": "MEI", "ATACANTE": "ATA"}
EMOJI = {"AZUL": "🔵", "AMARELO": "🟡", "ROSA": "🩷", "VASCO": "⚫"}
TITULARES_LINHA = 6
POS_GK_NA_LINHA = "ZAGUEIRO"        # goleiro que vai pra linha entra como zagueiro
NIVEL_GK_NA_LINHA = 40              # ... e cai pra este nivel, por nao ser jogador de linha


def _para_linha(j, avisos, motivo):
    """Tira o goleiro do gol e manda pra zaga, com o nivel que ele vale NA LINHA.

    O nivel de linha mora na coluna `nivel_linha` da aba Atletas (um numero de 0 a 100,
    editavel pelo bot com 'nivel NOME linha 35'). So quando a coluna esta vazia cai para
    NIVEL_GK_NA_LINHA. Era uma lista no codigo ate 06/12/2026 - virou coluna para o Mateus
    mexer sem me chamar."""
    j["pos"] = POS_GK_NA_LINHA
    nl = j.get("nivel_linha")
    j["nivel"] = NIVEL_GK_NA_LINHA if nl is None else nl
    avisos.append(motivo)


def _chave(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return "".join(c for c in s.upper() if c.isalnum())


def _cadastro(T):
    out = {}
    for r in T.get("Atletas", []):
        nome = str(r.get("nome", "")).strip()
        if not nome:
            continue
        if str(r.get("ativo", "")).strip().lower() != "sim":
            continue
        if str(r.get("joga", "")).strip().lower() == "não":
            continue
        pos = str(r.get("posicao", "")).strip().upper() or "MEIA"
        try:
            # escala 0-100 (nivel 5 do antigo = 50). round e nao int: se alguem digitar
            # 6,5 por engano vira 7 em vez de 6 - truncar escondia meio ponto.
            nivel = int(round(float(str(r.get("nivel", "")).replace(",", ".") or 0)))
        except ValueError:
            nivel = 0
        # nivel_linha: quanto o goleiro vale quando joga na linha. Vazio = None (nao e 0:
        # zero seria um nivel valido, e celula vazia significa "usa o padrao").
        bruto_nl = str(r.get("nivel_linha", "")).replace(",", ".").strip()
        try:
            nivel_linha = int(round(float(bruto_nl))) if bruto_nl else None
        except ValueError:
            nivel_linha = None
        out[_chave(nome)] = {"nome": nome.upper(), "pos": pos, "nivel": nivel,
                             "nivel_linha": nivel_linha,
                             "goleiro": str(r.get("goleiro", "")).strip().lower() == "sim"}
    return out


def _fiel_pontos(T):
    try:
        import gerar_painel_sheets as S
        rk = S.dados_ranking(T)
        return {str(x["nome"]).upper(): (int(x["pontos"]), bool(x["fiel"])) for x in rk["fiel_tab"]}
    except Exception:
        return {}


def decidir_n_times(n_conf, forcar=None):
    if forcar:
        return max(2, min(4, int(forcar)))
    return 3 if n_conf >= 24 else 2


def _titulares(t):
    """Dois cálculos distintos:
    (1) FORMAÇÃO/EQUILÍBRIO — usa os 6 de linha de MAIOR NÍVEL (não mudar: é o que
        divide os times de forma equilibrada);
    (2) EXIBIÇÃO — quem começa jogando são os 6 de linha com MAIS PONTOS DE ATLETA FIEL;
        os de menos pontos ficam como reserva (regra do REA)."""
    linha = [a for a in t["atletas"] if not a["em_gol"]]
    # (1) equilíbrio por nível
    por_nivel = sorted(linha, key=lambda a: (-a["nivel"], -a["fiel_pts"], a["nome"]))
    t["soma_linha_titular"] = sum(a["nivel"] for a in por_nivel[:TITULARES_LINHA])
    t["soma_reservas"] = sum(a["nivel"] for a in por_nivel[TITULARES_LINHA:])
    t["soma_linha_total"] = sum(a["nivel"] for a in linha)
    t["n_linha"] = len(linha)
    # (2) quem joga / quem é reserva, pelos pontos de Atleta Fiel
    por_fiel = sorted(linha, key=lambda a: (-a["fiel_pts"], -a["nivel"], a["nome"]))
    for i, a in enumerate(por_fiel):
        a["titular"] = i < TITULARES_LINHA
    for a in t["atletas"]:
        if a["em_gol"]:
            a["titular"] = True


def _objetivo(times):
    lt = [t["soma_linha_titular"] for t in times]
    rs = [t["soma_reservas"] for t in times]
    return (max(lt) - min(lt)) * 100 + (max(rs) - min(rs)) * 10


def _ordenar_exibicao(t):
    t["atletas"].sort(key=lambda a: (0 if a["em_gol"] else 1, 0 if a["titular"] else 1,
                                     POS_ORDEM.index(a["pos"]) if a["pos"] in POS_ORDEM else 9,
                                     -a["nivel"], a["nome"]))


def montar(confirmados, T, n_times=None, egnaldo=None, gk_escolha=None):
    """gk_escolha: {"EGNALDO": "linha", "LUCAS": "gol", ...} — decisão do Mateus no
    comando, para os goleiros que também jogam na linha. Sem escolha, vale a regra
    automática (os de maior nível ficam no gol).

    egnaldo: forma antiga, equivale a gk_escolha={"EGNALDO": valor}."""
    rnd = random.Random()  # sem semente fixa: cada rodada pode variar (regra 8)
    cad = _cadastro(T)
    fiel = _fiel_pontos(T)
    avisos, nao_reconhecidos, jogadores = [], [], []
    # avisos_grupo: o subconjunto que interessa a quem le os times publicados.
    # Onde cada goleiro foi parar e por que e decisao de montagem - serve ao
    # Mateus na conferencia, nao ao grupo depois (Mateus, 06/12/2026).
    avisos_grupo = []
    vistos = set()
    for nome in confirmados:
        k_ = _chave(nome)
        if k_ in vistos:
            continue
        vistos.add(k_)
        c = cad.get(k_)
        if not c:
            nao_reconhecidos.append(str(nome))
            continue
        fp, ef = fiel.get(c["nome"], (0, False))
        jogadores.append({"nome": c["nome"], "pos": c["pos"], "nivel": c["nivel"],
                          "nivel_linha": c["nivel_linha"],
                          "goleiro": c["goleiro"], "fiel_pts": fp, "fiel": ef,
                          "em_gol": False, "titular": False})

    n = len(jogadores)
    k = decidir_n_times(n, n_times)

    # ---- goleiros ----
    gks_all = sorted([j for j in jogadores if j["goleiro"]], key=lambda j: (-j["nivel"], j["nome"]))
    escolha = {_chave(n): str(v).strip().lower()
               for n, v in (gk_escolha or {}).items() if v}
    if egnaldo:                       # forma antiga da chamada
        escolha.setdefault("EGNALDO", str(egnaldo).strip().lower())
    # quem o Mateus mandou pra linha sai do rodizio de goleiros
    for j in list(gks_all):
        if escolha.get(_chave(j["nome"])) == "linha":
            gks_all.remove(j)
            _para_linha(j, avisos,
                        f"{j['nome'].title()} na LINHA (zagueiro) — sua escolha.")
    # quem ele mandou pro gol entra primeiro, mesmo sendo de nivel menor
    forcados = [j for j in gks_all if escolha.get(_chave(j["nome"])) == "gol"]
    if forcados:
        sel = (forcados + [g for g in gks_all if g not in forcados])[:k]
        avisos.append(", ".join(j["nome"].title() for j in forcados) + " no GOL — sua escolha.")
    else:
        sel = gks_all[:k]
    for j in gks_all:
        if j not in sel:
            _para_linha(j, avisos,
                        f"{j['nome'].title()} joga na linha (zagueiro) — sobrou goleiro.")
    gks = sel
    for j in gks:
        j["em_gol"] = True
    linha = [j for j in jogadores if not j["em_gol"]]

    times = [{"cor": CORES[i], "atletas": [], "goleiro": None} for i in range(k)]

    # ---- linha: cotas por posição (dif. máx. 1) e de trás pra frente ----
    def cont_pos(t, pos):
        return sum(1 for a in t["atletas"] if not a["em_gol"] and a["pos"] == pos)
    def cont_acum(t, poss):
        return sum(1 for a in t["atletas"] if not a["em_gol"] and a["pos"] in poss)
    def n_linha(t):
        return sum(1 for a in t["atletas"] if not a["em_gol"])
    def soma_linha(t):
        return sum(a["nivel"] for a in t["atletas"] if not a["em_gol"])

    acumulado = []
    conhecidos = {"ZAGUEIRO", "VOLANTE", "MEIA", "ATACANTE"}
    for pos in ["ZAGUEIRO", "VOLANTE", "MEIA", "ATACANTE"]:
        acumulado.append(pos)
        grupo = [j for j in linha if j["pos"] == pos]
        if pos == "MEIA":
            grupo += [j for j in linha if j["pos"] not in conhecidos]
        rnd.shuffle(grupo)                      # variação entre jogadores de mesmo nível
        grupo.sort(key=lambda j: -j["nivel"])   # sort estável mantém o embaralhado nos empates
        for j in grupo:
            chaves = [(cont_pos(times[i], pos),         # cota da posição
                       cont_acum(times[i], acumulado),  # menos defensores primeiro
                       n_linha(times[i]),               # total linha (dif. máx. 1)
                       soma_linha(times[i])) for i in range(k)]
            menor = min(chaves)
            alvo = rnd.choice([i for i in range(k) if chaves[i] == menor])  # empate: sorteia
            times[alvo]["atletas"].append(j)

    for t in times:
        _titulares(t)

    # ---- refinamento: trocas 1x1 de MESMA posição (preserva cotas e totais) ----
    melhor = _objetivo(times)
    melhorou, passos = True, 0
    while melhorou and passos < 300:
        melhorou = False
        passos += 1
        for i, j in itertools.combinations(range(k), 2):
            cand_i = [x for x in times[i]["atletas"] if not x["em_gol"]]
            cand_j = [x for x in times[j]["atletas"] if not x["em_gol"]]
            rnd.shuffle(cand_i); rnd.shuffle(cand_j)
            for a in cand_i:
                for b in cand_j:
                    if a["pos"] != b["pos"]:
                        continue
                    times[i]["atletas"].remove(a); times[j]["atletas"].remove(b)
                    times[i]["atletas"].append(b); times[j]["atletas"].append(a)
                    _titulares(times[i]); _titulares(times[j])
                    obj = _objetivo(times)
                    if obj < melhor:
                        melhor, melhorou = obj, True
                        break
                    times[i]["atletas"].remove(b); times[j]["atletas"].remove(a)
                    times[i]["atletas"].append(a); times[j]["atletas"].append(b)
                    _titulares(times[i]); _titulares(times[j])
                if melhorou:
                    break
            if melhorou:
                break

    # ---- goleiros como compensação: melhor goleiro no time de MENOR linha titular ----
    # (empate de somas: sorteia)
    ordem_fraco = sorted(range(k), key=lambda i: (times[i]["soma_linha_titular"], rnd.random()))
    gks_por_nivel = sorted(gks, key=lambda g: -g["nivel"])
    for idx, gk in enumerate(gks_por_nivel):
        t = times[ordem_fraco[idx]]
        t["atletas"].append(gk)
        t["goleiro"] = gk["nome"]
    for i in range(len(gks), k):
        _av = (f"Time {times[ordem_fraco[i]]['cor'].title()} sem goleiro — linha reveza no gol.")
        avisos.append(_av)
        # 'linha reveza no gol' NAO vai para o grupo: o Mateus tirou em
        # 06/12/2026. A versao publicada nao leva nenhum aviso de goleiro.

    for t in times:
        _titulares(t)
        _ordenar_exibicao(t)

    return {"n_confirmados": n, "n_times": k, "times": times,
            "nao_reconhecidos": nao_reconhecidos, "avisos": avisos,
            "avisos_grupo": avisos_grupo, "objetivo": melhor}


# ---------------- formatação ----------------
def formatar_telegram(res, sabado=""):
    """SO PRO MATEUS: nivel de cada jogador, ordenado por NIVEL de cima para baixo.

    Nao usa o Atleta Fiel para ordenar nem marca reserva aqui, de proposito: nesta tela
    o que esta em jogo e o EQUILIBRIO dos times, e os dois criterios na mesma lista
    deixavam a conferencia confusa. Quem comeca jogando e quem fica reserva e decidido
    so na publicacao, em formatar_publico, pelos pontos de fiel (Mateus, 06/12/2026).

    Ordena uma COPIA da lista de linha: t["atletas"] guarda a ordem que a publicacao e a
    aba Times usam, e reordenar ali mudaria o que sai publicado depois.
    """
    L = [f"👥 Times — sábado {sabado}".strip() if sabado else "👥 Times",
         f"{res['n_confirmados']} confirmados -> {res['n_times']} times",
         "🔒 versão com níveis, ordenada por nível — NÃO encaminhar "
         "(depois de publicar te mando a limpa, já com os reservas pelo Atleta Fiel)"]
    for t in res["times"]:
        L.append("")
        L.append(f"{EMOJI.get(t['cor'],'')} {t['cor']} — Σ titulares: {t['soma_linha_titular']}"
                 f" · Σ reservas: {t['soma_reservas']}")
        gks = [a for a in t["atletas"] if a["em_gol"]]
        linha = sorted([a for a in t["atletas"] if not a["em_gol"]],
                       key=lambda a: (-a["nivel"], a["nome"]))
        for a in gks:
            star = " ⭐" if a["fiel"] else ""
            L.append(f"  {a['nivel']} · 🧤 {a['nome'].title()} (fiel {a['fiel_pts']}{star})")
        for idx, a in enumerate(linha):
            if idx == TITULARES_LINHA:
                L.append("  ·········· abaixo não entra na Σ titulares ··········")
            tag = POS_ABREV.get(a["pos"], a["pos"][:3])
            star = " ⭐" if a["fiel"] else ""
            L.append(f"  {a['nivel']} · {tag} {a['nome'].title()} (fiel {a['fiel_pts']}{star})")
    if res["nao_reconhecidos"]:
        L.append("\n ⚠️ Não reconheci no cadastro: " + ", ".join(res["nao_reconhecidos"]))
    for av in res["avisos"]:
        L.append(f"ℹ️ {av}")
    return "\n".join(L)


def formatar_publico(res, sabado=""):
    """Versão SEM NÍVEIS (grupo/WhatsApp). Nome, posição, pontos de fiel e ⭐."""
    L = [f"👥 Times — sábado {sabado}".strip() if sabado else "👥 Times",
         f"{res['n_confirmados']} confirmados → {res['n_times']} times"]
    for t in res["times"]:
        L.append("")
        L.append(f"{EMOJI.get(t['cor'],'')} {t['cor']}")
        for a in t["atletas"]:
            tag = "🧤" if a["em_gol"] else POS_ABREV.get(a["pos"], a["pos"][:3])
            star = " ⭐" if a["fiel"] else ""
            marca = "  ⏳ Reserva (Atleta Fiel)" if not a["titular"] else ""
            L.append(f"  {a['fiel_pts']:>2}{star} {tag} {a['nome'].title()}{marca}")
    if res["nao_reconhecidos"]:
        L.append("\n⚠️ Não reconheci no cadastro: " + ", ".join(res["nao_reconhecidos"]))
    for av in res.get("avisos_grupo", []):
        L.append(f"ℹ️ {av}")
    L.append("\n(número na frente = pontos de Atleta Fiel nos últimos 8 sábados; ⭐ = Atleta Fiel."
             "\nQuem tem menos pontos começa como reserva — critério do Atleta Fiel.)")
    return "\n".join(L)


formatar = formatar_publico  # compatibilidade


def para_linhas(res, sabado):
    """Linhas para a aba 'Times' do Sheets (SEM nível)."""
    rows = []
    for t in res["times"]:
        for i, a in enumerate(t["atletas"], start=1):
            rows.append([sabado, t["cor"], a["nome"], POS_ABREV.get(a["pos"], a["pos"]),
                         "sim" if a["em_gol"] else "não", "sim" if a["titular"] else "não",
                         a["fiel_pts"], "sim" if a["fiel"] else "não", i])
    return rows


def montar_manual(por_cor, T):
    """Recalcula titulares/somas a partir de uma atribuição manual {COR: [nomes]} (ajuste por chat)."""
    cad = _cadastro(T)
    fiel = _fiel_pontos(T)
    times, nao = [], []
    normalizado = {str(k).strip().upper(): v for k, v in (por_cor or {}).items() if v}
    ordem = [c for c in CORES if c in normalizado] + [c for c in normalizado if c not in CORES]
    # se o nº de times bate com o padrão, força as cores oficiais na ordem (evita "VERDE" indevido)
    if len(ordem) <= len(CORES):
        mapa = dict(zip(ordem, CORES))
    else:
        mapa = {c: c for c in ordem}
    for cor_orig in ordem:
        nomes = normalizado[cor_orig]
        t = {"cor": mapa[cor_orig], "atletas": [], "goleiro": None}
        for nome in nomes:
            c = cad.get(_chave(nome))
            if not c:
                nao.append(str(nome)); continue
            fp, ef = fiel.get(c["nome"], (0, False))
            t["atletas"].append({"nome": c["nome"], "pos": c["pos"], "nivel": c["nivel"],
                                 "nivel_linha": c["nivel_linha"],
                                 "goleiro": c["goleiro"], "fiel_pts": fp, "fiel": ef,
                                 "em_gol": False, "titular": False})
        times.append(t)
    for t in times:
        gks = sorted([a for a in t["atletas"] if a["goleiro"]], key=lambda a: (-a["nivel"], a["nome"]))
        if gks:
            gks[0]["em_gol"] = True
            t["goleiro"] = gks[0]["nome"]
            for g in gks[1:]:
                _para_linha(g, [], "")   # goleiro sobrando vai pra zaga
        _titulares(t)
        _ordenar_exibicao(t)
    n = sum(len(t["atletas"]) for t in times)
    return {"n_confirmados": n, "n_times": len(times), "times": times,
            "nao_reconhecidos": nao, "avisos": [], "avisos_grupo": [],
            "objetivo": _objetivo(times) if times else 0}


if __name__ == "__main__":
    import sys
    sys.path.insert(0, ".")
    import gerar_painel_sheets as S
    T = S.carregar()
    nomes = sys.argv[1:] or ["Alexandre", "Egnaldo", "Francês", "Marlon", "Mateus", "Pagode", "Wesley", "Zé"]
    r = montar(nomes, T)
    print(formatar_telegram(r))
