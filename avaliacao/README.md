# Avaliação offline com RAGAS

Ver [ADR 0007](../docs/decisoes/0007-avaliacao-offline-ragas-juiz-claude.md)
e [`diagnosticos/ragas_fase0.md`](../diagnosticos/ragas_fase0.md).

## `casos.jsonl`

Uma linha por caso da bateria de domínio
(`CASOS_TESTE` em `scripts/teste_perguntas_dominio.py`). A pergunta e a
categoria **não** ficam aqui: são lidas da bateria por `casos.py`, que
também valida o arquivo. O teste `tests/test_casos_avaliacao.py` garante que
o JSONL cobre a bateria inteira.

| Campo | Obrigatório | Conteúdo |
|---|---|---|
| `id` | sim | id do caso em `CASOS_TESTE` (ex.: `D3`) |
| `reference` | sim | gabarito validado pela **equipe técnica do RAN**, ou `PENDENTE_VALIDACAO_RAN`. Nunca escrito por quem desenvolve. Sem gabarito, o caso pula `ContextPrecisionWithReference` e `ContextRecall`. |
| `contexto` | não | informação além do que a pergunta pede, vinda do mesmo gabarito do RAN. **Não entra nas métricas**: citar melhora a resposta, mas não citar não é erro. Só pode existir com `reference` preenchido. |
| `fonte_esperada` | não | `monitora`, `pans` ou `salve`: fonte que a recuperação deve trazer (checagem de **efeito**). `null` = não checar. |
| `rota_esperada` | não | `salve` ou `nenhuma`: decisão esperada do gate do SALVE (`detectar_fonte_prioritaria`), na checagem de **decisão**. Omitido = indiferente. |
| `falha_conhecida` | não | texto descrevendo uma falha já conhecida. Se o caso falha, o status é `falha_conhecida` (não `divergente`); se passa, o relatório avisa que a falha pode ter sido corrigida. |
| `top_k` | não | sobrescreve o padrão do script (5, o mesmo do frontend) |
| `fontes` | não | filtro de fontes enviado ao `/perguntar` (a bateria não usa) |

## Checagens de rota (`rota.py`, sem custo)

- **Decisão:** `detectar_fonte_prioritaria(pergunta)` comparada com
  `rota_esperada`, sem regra por categoria. Testa a mesma função da produção:
  pega regressão no regex, não erro de especificação.
- **Efeito:** a partir da `fonte` dos contextos devolvidos.
  - Com `rota_esperada == "salve"`, é **estrita**: o primeiro contexto
    precisa ser da `fonte_esperada`.
  - Nos demais casos, basta a `fonte_esperada` aparecer no top-k, e a fração
    de contextos dessa fonte fica registrada.
- **Status do caso:** o pior das duas checagens (`divergente` >
  `falha_conhecida` > `ok` > `nao_checada`).

**Valores atuais (revisados pela Júlia, 2026-10-19):**

| Casos | `fonte_esperada` | `rota_esperada` | Motivo |
|---|---|---|---|
| A1 | salve | (indiferente) | espécie via SALVE: disparar o gate não seria erro |
| A2, A3 | pans, monitora | nenhuma | PAN e Monitora: o gate restringiria ao SALVE |
| C1–C3 | salve | salve | categoria "deve rotear para SALVE" |
| D1, D3 | pans | nenhuma | categoria "controle negativo (sem rotear)" |
| D4 | pans | nenhuma | idem; `falha_conhecida`: o gate dispara hoje |
| B1 | pans | nenhuma | pergunta reescrita na reunião de validação: a resposta está na matriz e no sumário do PAN |
| B2b, B2c | monitora, pans | nenhuma | perguntas que substituíram o B2 na reunião de validação |
| B2a | — | nenhuma | multifonte; `falha_conhecida`: mesmo falso positivo do D4, o gate dispara hoje |
| D2 | — | nenhuma | recusa (fora do escopo do RAN), mas continua sem disparar o gate |
| F6 | salve | (indiferente) | decisão de 2026-09-25: o que está na ficha pública do SALVE pode ser informado |
| H1 | salve | (indiferente) | pergunta sobre uma ficha do SALVE: disparar o gate não seria erro |
| H2 | pans | nenhuma | pergunta sobre uma página de um PAN |
| L4, L5 | salve | (indiferente) | corrigir a premissa exige recuperar a ficha do SALVE |
| L2, L8 | — | nenhuma | recusa (PAN inexistente); `falha_conhecida`: mesmo falso positivo do D4, o gate dispara hoje |

Os casos multifonte (B3, J1) ficam sem checagem, porque `fonte_esperada` aceita
uma fonte só. Os demais casos de recusa (F2–F5, F7, G, L1, L3, L6, L7) e o I1
(esperado: pedir esclarecimento) também ficam sem `fonte_esperada` nem
`rota_esperada`. F5 e I1 tinham checagem até a reunião de validação com o RAN,
que mudou o comportamento esperado dos dois.

## `rodar_ragas.py`

```bash
pip install -r requirements-avaliacao.txt   # ragas, instructor e anthropic fixados
python avaliacao/rodar_ragas.py --dry-run   # sem custo: coleta, rota, bloqueios e plano
python avaliacao/rodar_ragas.py --casos A1 --metricas faithfulness   # smoke test pago
```

- O backend precisa estar rodando com `PERMITIR_MODO_AVALIACAO=true`. Sem
  isso, `/perguntar` responde 403 e o script para.
- **Primeiro coleta todos os casos**, que é a parte sem custo. Só depois mostra
  o plano (casos a avaliar e chamadas estimadas ao juiz) e pede confirmação
  antes de qualquer chamada paga. `--sim` pula a confirmação.
- **Bloqueio por sensibilidade, falhando fechado:** o caso é pulado
  (`bloqueado_sensibilidade`) se algum contexto tiver `nivel_sensibilidade`
  diferente de `"autorizado"`, inclusive `None` ou campo ausente. Nesse caso,
  nada dele vai à API.
- **Texto avaliado:**
  - `resposta`, nas saídas `gerada` e `abstencao`;
  - `resposta_original`, na `retida_groundedness`, para comparar o juiz
    interno com o RAGAS;
  - as saídas sem texto do LLM (`sem_chunks`, `sei_nao_indexado`,
    `contexto_excedido`) ficam como `sem_texto_llm`.
- **Métricas:**
  - Faithfulness e AnswerRelevancy sempre. A AnswerRelevancy usa o BGE-M3
    local para os embeddings;
  - ContextPrecisionWithReference e ContextRecall só com gabarito do RAN;
  - nunca as multimodais (CVE-2026-6587).
- **Juiz:** `claude-sonnet-5-5` por padrão (`--juiz`), com `--esforco low`
  por padrão. Os contornos da seção 8.2 do diagnóstico estão em
  `criar_metricas`.
- **Credencial:** `ANTHROPIC_API_KEY` do ambiente. Se ela não estiver
  definida, o script lê só essa variável do `.env` local, que fica fora do
  versionamento. Nunca do repositório.
- **Saída:** `diagnosticos/ragas/<data>_<juiz>[_dry-run].{md,json}`. O JSON
  guarda os metadados dos contextos, mas não o texto deles.
- **Uso do juiz:** os tokens são lidos do `usage` de cada resposta da API,
  por caso e no total, com custo estimado pelos preços em `PRECOS_POR_MTOK`.
  A saída inclui o pensamento. A fatura do Console é a fonte oficial.

## Status dos gabaritos

Em coleta desde 2026-10-19. A reunião de validação já aconteceu (decisões em
[`diagnosticos/criterios-avaliacao-bateria.md`](../diagnosticos/criterios-avaliacao-bateria.md),
seção 5.2). Estado em 2026-12-04:

- **Com gabarito validado (16):** A1, A2, A3, B1, B3, C1, C3, D1, D3, D4, F6,
  H1, H2, J1, L4 e L5. O teste `test_so_gabaritos_validados_pelo_ran` fixa
  essa lista.
- **Ainda pendentes:** C2 (falta decidir entre a lista original e a lista
  conferida com o SALVE) e B2a, B2b e B2c (perguntas novas, sem gabarito).
- **Sem gabarito por definição:** os casos de recusa, agora incluindo D2 e F5,
  e o I1 (pedir esclarecimento).

Etapas da coleta:

1. A coordenação do RAN encaminha o pedido aos pontos focais (SALVE, PANs,
   Monitora).
2. Os pontos focais devolvem os gabaritos (21 casos) e os vereditos dos 9
   casos de discordância entre juízes.
3. Uma reunião presencial de validação revisa tudo em conjunto.
4. Só então os gabaritos entram no campo `reference`.

Os casos de recusa não precisam de gabarito. Divisão por área, prioridades
e método (avaliação cega) em
[`docs/processos/coleta_gabaritos_ran.md`](../docs/processos/coleta_gabaritos_ran.md).

## Para a equipe do RAN preencher os gabaritos

Trocar `PENDENTE_VALIDACAO_RAN` pelo texto da resposta correta, com base nas
fontes indexadas. O `reference` leva só o que responde à pergunta; o resto vai
em `contexto`. Depois de validado, acrescentar o id em
`GABARITOS_VALIDADOS_RAN` (`tests/test_casos_avaliacao.py`).
