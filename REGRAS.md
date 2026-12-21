# Regras do Racha REA

Escrito em 19/12/2026, revisado em 20/12/2026. Tudo aqui foi lido do código que está
no ar, não de memória. Onde o código não responde, está no fim como **⚠️ decidir**.

Este arquivo é a regra escrita; o código é a regra que roda. Mudou um, muda o outro no
mesmo commit — senão volta a valer só o que está no código, e ninguém lê o código.

---

## 1. O sábado

- O racha é **sábado**. A lista de presença fica em `racharea.com.br`.
- **13h de sábado a lista fecha.** Quem não respondeu vira automaticamente "Não vou"
  e os times são montados.
- **Depois das 13h aquele sábado é história.** Nenhuma rotina pode mudar quem estava
  nele — nem a trava de dívida, nem nada. Quem estourar o limite durante o dia é
  bloqueado no **próximo** racha.
  *(Regra criada em 19/12/2026: a trava tinha tirado o Charles da lista às 22h05,
  depois de ele ter jogado.)*

## 2. Presença e a trava por dívida

- **Trava acima de R$ 90,00** em aberto: quem deve mais que isso não confirma presença.
- A trava da tela é só JavaScript — uma aba velha ou a URL direta passam por cima dela.
  Por isso existe a rotina no servidor, que é a rede embaixo. Ela roda **de 2 em 2 horas
  (08h, 10h, … 22h, aos :05) todo dia**, mais uma rodada extra **sábado 12h45**, pouco
  antes do corte.
- A rotina **só desfaz** presença. Nunca confirma ninguém, nunca cobra, nunca mexe no
  financeiro.
- **Liberação manual do tesoureiro** (`presença add` no bot): vale por **UM racha** — do
  dia em que foi dada até o sábado que ela cobre, inclusive. Serve para quem esqueceu de
  confirmar ou acertou em dinheiro; não é perdão permanente.

## 3. Pontos do sábado

| O quê | Pontos |
|---|---|
| Presente e pontual | 3 |
| Presente e atrasado | 2 |
| Vitória (por time) | 2 |
| Empate (por time) | 1 |
| Derrota | 0 |
| Bola cheia | +2 |
| Bola murcha | −1 |
| Cartão amarelo | −1 |
| Cartão azul | −2 |
| Cartão vermelho | −5 |

- **Craque do Rei** = presença + vitória + bola + cartão, somados **desde 01/08/2026**.
- **Artilharia** = gols.
- Quem sai do racha (`ativo = não`) **some de todos os rankings**, inclusive do histórico.

## 4. Atleta Fiel

- Janela: as **últimas 8 datas** em que houve racha lançado.
- **Pontos de Fiel** = soma dos pontos de presença nessas 8 datas (máximo 24).
- **É Atleta Fiel** quem esteve presente (2 ou 3 pontos) em **todas as 8** — faltou uma,
  perdeu o título.
- O Fiel decide **quem começa jogando**: os 6 de linha com mais pontos são titulares, os
  de menos começam como reserva.
- **Os times são equilibrados por NÍVEL, não por Fiel.** São duas contas separadas de
  propósito: o nível divide a força, o Fiel decide quem entra primeiro.
- **3 times** a partir de 24 confirmados; abaixo disso, 2.

## 4b. Os ciclos do Craque do REA

- O Craque do REA corre em **ciclos**, não no ano. Cada ciclo tem data de início e de
  fim, e o ranking zera na virada.
- **Fechar um ciclo tem uma ordem obrigatória:** primeiro o campeão entra no **Hall dos
  Campeões**, depois a data vira. O ranking é calculado ao vivo a partir da data de
  início — virar a data sem registrar **apaga o campeão do site**. Foi o que aconteceu
  com o Pagode, campeão do 1º ciclo, que ficou meses sem aparecer em lugar nenhum.
- Enquanto o ciclo está fechado, `CICLO_FIM` segura a tabela na **classificação final**.
  Sem ela, o primeiro racha do ciclo seguinte entraria no ciclo já encerrado.
- Para abrir um ciclo novo (em `gerar_painel.py`): `CICLO_INICIO` = data do primeiro
  racha novo, `CICLO_FIM` = `None`, `CICLO_NUMERO` + 1, e o ciclo que fechou entra na
  lista `HALL`. O título na tela e o card de ouro se ajustam sozinhos — saem do dicionário
  `ciclo`, não de texto escrito no HTML.

**Ciclos fechados**

| Ciclo | Período | Rachas | Campeão | Vice |
|---|---|---|---|---|
| 1º | 31/01 a 25/07/2026 | 25 | Pagode (239) | Katito (237) |
| 2º | 01/08 a 19/12/2026 | 21 | Alexandre (241) | Pagode (229) |

## 4c. Recesso — o racha parado

**Desde 20/12/2026 o racha está parado para a reforma do gramado**, com volta prevista
para **fevereiro de 2027**.

O que foi feito para o sistema não inventar sábado que não existe:

- **Pausadas** as rotinas `racha-presenca` (fechava a lista todo sábado) e `racha-resenha`
  (criava um item de resenha no boteco para o sábado seguinte — já tinha criado a
  "Resenha 26/12" a R$ 25,00, encerrada em 20/12).
- As outras rotinas seguem rodando: caixa, ronda, cobranças, painel e deploy. A trava de
  presença também, e sem efeito — ninguém confirma presença em recesso.

**A mensalidade corre normalmente no recesso, e quem atrasar leva multa normalmente**
(decisão do Mateus, 20/12/2026). O racha parar não para o custo: o campo continua sendo
pago. Então a cobrança do dia 1º roda como em qualquer mês, e quem virar o mês devendo
R$ 90,00 ou mais leva os R$ 30,00 da seção 5.

Vale lembrar o que muda na prática: fora do recesso quem deve fica travado para jogar, e
isso cobra sozinho. Em recesso não há presença para travar, então **a multa é o único
lever que sobra** — é de se esperar que a inadimplência suba em janeiro, e vale olhar a
cobrança do dia 1º com mais atenção que o normal.

**Para voltar:** reativar as duas rotinas (`systemctl enable --now racha-presenca.timer
racha-resenha.timer`) e abrir o 3º ciclo como manda a seção 4b.

## 5. Mensalidade

- **R$ 90,00 por mês.**
- **Isento** entra com mensalidade 0 e sem multa — mas **paga boteco**. A isenção é da
  mensalidade, não do consumo.
- **Virada do mês:** o saldo do mês anterior vira dívida (`s_a`) do mês novo. Quem virou
  o mês devendo **R$ 90,00 ou mais** leva **multa de R$ 30,00**.
- Só atleta **ativo** ganha linha no mês.
- **Mês fechado não se reescreve.** Correção vai no mês aberto, com `[ajuste]` na
  observação explicando.

## 6. Como o pagamento abate

Ordem, sempre: **1º boteco → 2º dívida antiga → 3º mensalidade e multa.**

- O pagamento só abate o que **já existia quando o dinheiro entrou**. Cerveja lançada
  depois do Pix não é coberta por aquele Pix.
- Consumo sem hora registrada conta como **fim do dia** — Pix de manhã não paga cerveja
  da noite.
- Sobra vira **crédito** e passa para o mês seguinte.
- A fila do boteco **não zera na virada do mês**: boteco não tem prazo.

## 7. Boteco

- **Teto de consumo: R$ 200,00 em aberto.** Passou disso, o site recusa o lançamento até
  acertar. Crédito conta a favor.
- `BarConsumo` é a fonte da verdade. Uma rotina a cada 15 minutos joga o consumo na conta
  do mês.
- **Lançar consumo na mão não baixa o estoque** — só o lançamento pela tela baixa. Quem
  lançar direto na planilha tem de corrigir o estoque também.
- **A resenha nunca pode ficar sem item ativo** no boteco: some do site se ficar. Uma
  rotina diária (9h) recria o item do próximo sábado copiando o valor do anterior.

## 8. Caixa

- `caixa.py` é a **fonte única** do saldo. Fórmula: abertura + receitas + recebido −
  despesas − ajustes de conciliação.
- O caixa é **conferido com o extrato do banco a cada 7 dias**. A ronda das 10h05 pede o
  número quando passa do prazo.
- Conciliação que não toca o banco é exatamente o erro que abriu o buraco de R$ 4.490,94
  — por isso a rotina pergunta para uma pessoa em vez de se auto-confirmar.

## 9. As rotinas que rodam sozinhas

| Quando | O quê |
|---|---|
| a cada 5 min | publica o que foi para o GitHub |
| a cada 15 min | atualiza o painel e concilia as cobranças |
| 08h–22h, de 2 em 2h | trava de presença por dívida |
| sábado 12h45 | trava, última rodada antes do corte |
| **sábado 13h** | **fecha a lista e monta os times** — *pausada no recesso* |
| diário 9h | garante o item de resenha do próximo sábado — *pausada no recesso* |
| diário 10h | ronda geral |
| diário 10h05 | confere o caixa |
| terça 9h | resumo da semana |
| dia 1º, 8h / 8h10 / 8h20 | cobrança do mês, auditoria, fechamento |

## 10. Regras de quem mexe no código

- `conta.py` é a **fonte única da matemática**. Quatro arquivos importam dele justamente
  para não existirem quatro contas diferentes.
- Regra de data ou de validade vai para o `conta.py`, não copiada no script que usa.
- **Todo comando novo do bot** entra em `_texto_comandos()` e `COMANDOS_MENU` **no mesmo
  commit**.
- `.gitignore` é **lista de permissão**: script novo sem a linha `!nome.py` nunca chega ao
  GitHub.
- **Nada de crase em mensagem de commit** escrita de fora por ssh: o shell de quem envia
  expande o trecho entre crases e ele **some do commit sem erro nenhum**. Já comeu um
  pedaço de duas mensagens (`123300f` e `fad0186`). Usar aspas ou negrito.

---

## ⚠️ Decidir — o código não responde

1. **Duas réguas diferentes para a mesma dívida.** A trava de presença olha o **saldo
   total** (mensalidade + boteco), mas a multa de virada olha só a **dívida antiga**.
   São bases diferentes para o mesmo R$ 90,00. É proposital?

2. **Quem deve R$ 150 não joga, mas bebe.** A trava de presença é R$ 90 e o teto do
   boteco é R$ 200. Então o atleta travado continua podendo consumir até R$ 200. Mantém
   assim ou o teto do boteco deve cair junto?

3. **Quem lança o consumo não fica registrado.** `BarConsumo` não guarda autor — foi o
   que impediu de responder o Paulinho sobre a coca e a sprite. Criar a coluna?

4. **Craque do Rei** conta desde 01/08/2026. Quando vira o próximo ciclo — no ano, no
   semestre?

5. **Resenha kids**: qual o valor e quando é cobrada?
