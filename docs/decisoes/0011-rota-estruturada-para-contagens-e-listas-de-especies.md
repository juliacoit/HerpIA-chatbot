# 0011. Rota estruturada para contagens e listas de espécies

- **Status:** Proposta
- **Data:** 2026-12-04
- **Responsável(eis):** Julia Coite

## Contexto

A equipe quer que o HerpIA responda perguntas de agregação sobre a base, por
exemplo:

- "Quantos anfíbios tem na base?"
- "Liste todas as espécies de répteis da Caatinga."
- "Quantas espécies criticamente em perigo existem em Minas Gerais?"
- "Quantas espécies ameaçadas há por família de serpentes?"

O pipeline RAG não consegue responder isso. A busca vetorial
(`backend/services/retrieval.py`) devolve só os `top_k` trechos mais parecidos
com a pergunta (até 20 em `/perguntar`). O LLM nunca vê a base inteira e por
isso não consegue contar nem listar tudo. Hoje uma pergunta como "Quais
espécies de anuros existem no Pantanal?" recebe, no melhor caso, as espécies
que couberam nos 5 a 8 trechos recuperados. O relatório
`diagnosticos/agregacao-biomas-fichas-salve.md` registra esse problema: mesmo
com o filtro de bioma, o LLM de 3B ainda omite espécies dos trechos que
recebeu.

### O que já existe no repositório

Levantamento feito em 2026-12-04 só com o código e a documentação versionados.
Os dados (`01_*` a `07_*`) não estão no git e não foram abertos.

**Coleta do SALVE** (`scripts/coleta/coleta_salve.py`,
`docs/processos/coleta_salve_detalhado.md`). Cada
`01_fontes_web/salve/fichas/<slug>/metadados.json` guarda, vindos do `/search`
da API pública: `id_ficha`, `nome_cientifico`, `nome_cientifico_atual`,
`nome_comum`, `grupo`, `categoria_risco`, `categoria_risco_completa`, `bioma`,
`periodo_avaliacao`, `situacao_ficha`, `excluida`, `doi`, `url_origem`,
`data_coleta`. Guarda também o conteúdo bruto das seções da ficha, incluindo:

- `taxonomicClassification.tree`: a árvore taxonômica completa (Reino até
  Espécie), com ordem, família e gênero;
- `distribution`: `states`, `biomes`, `endemicOfBrazil`, `watersheds`;
- `conservation`: `historyTable` (histórico de categorias por ano),
  `UCPresenceTable` (UCs com registro) e `conservationActionsTable` (ações de
  conservação, onde os PANs devem aparecer).

**Extração** (`scripts/processamento/extrair_texto_salve.py`). O JSON extraído
mantém como campo estruturado só `nome_cientifico`, `nome_cientifico_atual`,
`nome_comum`, `grupo`, `categoria_risco`, `categoria_risco_completa`, `bioma`,
`estados`, `doi`, `url_origem` e `data_coleta`. A taxonomia, as UCs, as ações
de conservação e o endemismo viram texto corrido dentro de `secoes`.
`periodo_avaliacao`, `situacao_ficha` e `excluida` não passam para o JSON
extraído.

**Payload no Qdrant** (`scripts/processamento/gerar_chunks.py`,
`chunkar_ficha_salve`). Cada chunk do SALVE leva `documento` (nome
científico), `nome_comum`, `grupo`, `categoria_risco`, `bioma` (lista),
`estados` (lista), `doi`, `url_origem`, `data_coleta` e
`nivel_sensibilidade`. Os quatro campos categóricos já são usados como filtro
de busca (`roteamento.py`, `detectar_filtros_salve`). Não há ordem, família,
PAN nem ciclo de avaliação no payload.

**PostgreSQL** (`backend/db.py`). Só tem as tabelas `interacoes` e `feedback`.
Não há nenhuma tabela de espécies. O pool é opcional: se o banco não responder
no startup, o backend sobe sem ele.

**Contagens conhecidas.** A coleta trouxe 2.086 fichas (Répteis + Anfíbios). O
ADR 0008 contou 1.816 fichas no índice (979 de anfíbios, 837 de répteis). A
diferença de 270 fichas ainda não foi explicada. Pode vir de fichas
excluídas, sinonímias, mais de um ciclo de avaliação ou fichas sem texto. Isso
precisa ser esclarecido antes de qualquer contagem ser mostrada a um usuário
(ver "Pendências").

### Alternativas consideradas

1. **Aumentar o `top_k`.** Não resolve: 979 anfíbios não cabem no contexto do
   LLM, e o modelo de 3B já omite itens com 5 a 8 trechos.
2. **Contar direto no Qdrant** (`count`/`scroll` com filtro de payload). Não
   precisa de banco novo, mas conta chunks, não espécies. Para contar espécies
   seria preciso percorrer os cerca de 20 mil pontos e deduplicar em Python a
   cada pergunta. Também não tem ordem, família nem PAN, e agrupar por campo
   fica trabalhoso.
3. **Consultar a API pública do SALVE em tempo real** (`/search`,
   `/totalNumbers`). Responderia sobre o SALVE inteiro, não sobre a base do
   HerpIA, e criaria dependência de rede externa no caminho da resposta.
4. **Text-to-SQL** (o LLM escreve a consulta). Descartado: o LLM local tem 3B
   de parâmetros (ADR 0006) e erra até instruções compostas simples. Um SQL
   gerado livremente pode estar errado sem que ninguém perceba, e abre risco
   de consulta indevida ao banco.
5. **Tabela de espécies no PostgreSQL com consultas SQL fixas e
   parametrizadas.** É a opção escolhida. O PostgreSQL já faz parte da stack
   para dados estruturados (`CLAUDE.md`, ADR 0001) e já roda no Docker Compose
   restrito a `127.0.0.1`.

## Decisão

### 1. Tabela `especies` no PostgreSQL

Uma linha por ficha do SALVE que esteja na base do HerpIA. Proposta de schema:

```sql
CREATE TABLE IF NOT EXISTS especies (
    id_ficha                 TEXT PRIMARY KEY,   -- token opaco do SALVE
    slug                     TEXT NOT NULL UNIQUE,
    nome_cientifico          TEXT NOT NULL,
    nome_cientifico_atual    TEXT,
    nome_comum               TEXT,
    grupo                    TEXT NOT NULL CHECK (grupo IN ('Anfíbios', 'Répteis')),
    ordem                    TEXT,
    familia                  TEXT,
    genero                   TEXT,
    categoria_risco          TEXT,               -- sigla: CR, EN, VU, NT, LC, DD, EX, NA...
    categoria_risco_completa TEXT,
    biomas                   TEXT[] NOT NULL DEFAULT '{}',
    estados                  TEXT[] NOT NULL DEFAULT '{}',
    endemica_brasil          BOOLEAN,
    pans                     TEXT[] NOT NULL DEFAULT '{}',
    periodo_avaliacao        TEXT,               -- ciclo de avaliação
    doi                      TEXT,
    url_origem               TEXT,
    data_coleta              DATE,
    carregado_em             TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS especies_biomas_idx  ON especies USING GIN (biomas);
CREATE INDEX IF NOT EXISTS especies_estados_idx ON especies USING GIN (estados);
CREATE INDEX IF NOT EXISTS especies_pans_idx    ON especies USING GIN (pans);
```

- Os nomes de valores seguem os do payload do Qdrant (`grupo`, sigla da
  categoria, biomas e estados como já aparecem em `roteamento.py`). Assim os
  detectores atuais servem para as duas rotas sem tradução.
- O schema fica num módulo próprio (ex.: `backend/especies_schema.py`) e é
  criado pelo script de carga, não pelo startup do backend. O backend só lê.
- Fichas excluídas ou sinônimas e espécies fora do escopo (tartarugas
  marinhas, ADR 0008) não entram na tabela. Assim a tabela é a resposta para
  "o que tem na base", sem filtro extra em cada consulta.

### 2. Carga da tabela

Um script novo, `scripts/indexacao/carregar_tabela_especies.py`:

- Lê só de `03_documentos_autorizados/salve/`, como o `gerar_chunks.py`
  (ADR 0002). Não lê `04_*` nem `05_*`. Não altera nenhum arquivo de origem e
  só grava no PostgreSQL.
- Antes disso, `extrair_texto_salve.py` passa a gravar no JSON extraído os
  campos que hoje se perdem: `ordem`, `familia`, `genero` (da árvore
  taxonômica), `endemica_brasil`, `pans` (das ações de conservação),
  `periodo_avaliacao`, `situacao_ficha` e `excluida`. A outra opção seria
  recuperar ordem e família do texto serializado da seção de taxonomia
  (`"Ordem: X | Família: Y"`), o que é mais frágil. Isso exige rodar a
  extração do SALVE de novo. As seções de texto não mudam, então os chunks e
  os embeddings não precisam ser refeitos.
- Faz upsert por `id_ficha` e remove as linhas que sumiram da base. É
  idempotente e roda a cada atualização semestral, logo depois da indexação
  (`scripts/indexacao/indexar_chunks.py`).
- Tem `--dry-run`, que mostra as contagens por grupo, categoria e bioma antes
  de gravar, e confere que o número de linhas bate com o número de fichas
  distintas no Qdrant. Se não bater, para sem gravar.

### 3. Rota de agregação em `roteamento.py`

Um detector novo, `detectar_intencao_agregacao(pergunta)`, com o mesmo estilo
de heurística por regex dos detectores atuais. Ele devolve `"contar"`,
`"listar"`, `"distribuir"` ou `None`:

- **contar:** "quantos/quantas", "número de", "total de", "qual a quantidade";
- **listar:** "liste todas", "todas as espécies", "lista completa", "quais são
  todas";
- **distribuir:** contagem com "por" + dimensão ("quantas espécies por
  bioma/categoria/família/estado").

O detector só dispara se a pergunta também tiver um termo de táxon
(`_PADRAO_TAXON_HERPETOFAUNA`) ou "espécies". Os filtros vêm de
`detectar_filtros_salve` (bioma, categoria, grupo, estados), mais três
detectores novos com vocabulário fechado: família e ordem (vocabulário lido
da própria tabela no startup), "ameaçadas" (CR + EN + VU) e "endêmicas".

`/perguntar` consulta o detector antes de `buscar_chunks_priorizados`. Se
houver intenção de agregação, a pergunta vai para a rota de agregação e não
passa pelo Qdrant.

**Escopo da primeira versão:** só perguntas com pedido explícito de contagem
ou de lista completa. Perguntas como "Quais espécies de anuros existem no
Pantanal?" continuam no RAG com filtro de SALVE, como hoje. Passá-las para a
tabela é uma decisão separada, a tomar depois de medir as duas rotas na
bateria (ver "Pendências").

### 4. Consultas SQL fixas e parametrizadas

Um serviço novo, `backend/services/agregacao.py`, com um conjunto fechado de
consultas. Os filtros entram só como parâmetros do psycopg, nunca
concatenados no texto do SQL. A dimensão de agrupamento vem de uma lista
fixa de colunas permitidas (`grupo`, `categoria_risco`, `familia`, `ordem`,
`bioma`, `estado`):

| Consulta | Exemplo de pergunta | SQL (resumo) |
|---|---|---|
| `contar_especies(filtros)` | "Quantos anfíbios tem na base?" | `SELECT count(*) FROM especies WHERE ...` |
| `listar_especies(filtros, limite)` | "Liste todas as serpentes da Caatinga" | `SELECT nome_cientifico, nome_comum, categoria_risco ... ORDER BY nome_cientifico` |
| `distribuir_especies(dimensao, filtros)` | "Quantas espécies ameaçadas por bioma?" | `SELECT <coluna permitida>, count(*) ... GROUP BY 1` (com `unnest` para biomas e estados) |

Os filtros usam a forma `($1::text[] IS NULL OR biomas && $1)`, então um
filtro vazio quer dizer "sem filtro" e o SQL é sempre o mesmo texto.

### 5. Resposta

- **A resposta é montada a partir do resultado do SQL por um template, sem
  passar pelo LLM.** Isso muda um pouco a proposta inicial, em que o LLM
  redigia a resposta. O motivo é o que já foi registrado em
  `agregacao-biomas-fichas-salve.md`: o modelo de 3B omite e troca itens de
  listas mesmo quando recebe todos. Um número ou uma lista que vem do banco
  não pode ser reescrito por um modelo que pode errar. O LLM só poderá entrar
  depois, para uma frase de abertura, e não para os números ou nomes.
- A resposta sempre diz quais filtros foram aplicados ("Considerando: grupo =
  Anfíbios, bioma = Pantanal") e deixa claro que a contagem é da base do
  HerpIA, não o total oficial do SALVE.
- Listas longas mostram até um limite (ex.: 50 nomes), informam o total e
  sugerem refinar a pergunta. Uma tabela completa na interface Streamlit fica
  para uma etapa seguinte.
- **Citação:** uma `Citacao` com `fonte="salve"`, `documento="Tabela de
  espécies do HerpIA (fichas do SALVE, coleta de <data_coleta mais recente>)"`
  e `url_origem="https://salve.icmbio.gov.br/"`. Nas listas, cada espécie
  pode levar o link da própria ficha.
- **Quando não houver resposta segura:**
  - Se a pergunta tem intenção de agregação mas um critério que a tabela não
    conhece (ex.: "quantas espécies vivem em cavernas"), o HerpIA não chuta
    pelo RAG. Ele responde que não consegue contar por esse critério e lista
    os critérios disponíveis.
  - Se o PostgreSQL estiver fora do ar, a resposta diz que a contagem está
    indisponível no momento. Não cai no RAG, que daria um número errado com
    aparência de certo.

### 6. Integração com o que já existe

- `backend/schemas.py`: `TipoSaida` ganha `"agregacao"`. O
  `PerguntarResponse` não muda de formato. Um campo opcional para a tabela
  completa fica para quando a interface precisar.
- `backend/services/groundedness.py`: não se aplica à rota de agregação,
  porque a resposta é determinística. Se o LLM vier a redigir a abertura, a
  verificação passa a ser conferir que todo número e todo nome da resposta
  está no resultado do SQL.
- `interacoes`: uma coluna nova, `rota TEXT` (`'rag'` ou `'agregacao'`),
  criada com `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`, para separar as duas
  rotas no feedback e nas baterias.

### 7. Segurança e sensibilidade

- A tabela só tem campos de fichas públicas do SALVE, já classificadas como
  autorizadas (roadmap, Fase 3). Não tem coordenadas, dados pessoais nem
  nada do SEI.
- Nada da rota de agregação é enviado a API externa.
- O banco continua com a porta só em `127.0.0.1` (`docker-compose.yml`), e o
  acesso do PC de desenvolvimento continua pelo túnel SSH. Credenciais só no
  `.env`, que não é versionado.
- O backend acessa a tabela só para leitura. Um usuário PostgreSQL só de
  leitura para essa tabela é desejável, mas não bloqueia o protótipo.

## Consequências

- O HerpIA passa a responder contagens e listas completas de forma exata e
  verificável, e a resposta mostra os filtros e a origem dos dados.
- Os números ficam iguais aos da tabela. Isso pode ser conferido com uma
  consulta SQL e permite casos de teste com gabarito exato na bateria e no
  RAGAS.
- A rota de agregação passa a depender do PostgreSQL. Hoje o banco é
  opcional (`backend/db.py`), e continua sendo para o RAG.
- O detector de intenção é heurístico e vai errar em alguns casos, como os
  detectores atuais. Uma pergunta de agregação não detectada cai no RAG, como
  hoje. Uma pergunta comum detectada como agregação recebe uma contagem quando
  não pediu. Os dois casos precisam de casos de teste próprios.
- A tabela precisa ser recarregada a cada atualização semestral da base.
  Esquecer a carga deixa as contagens desatualizadas em relação ao Qdrant. A
  verificação do `--dry-run` serve para pegar isso.
- O desenho vale primeiro para o SALVE. Monitora e PANs não têm hoje uma
  lista estruturada de espécies. Perguntas como "quais espécies são alvo do
  PAN Herpetofauna do Nordeste" dependem da coluna `pans`, que sai das fichas
  do SALVE e não dos documentos dos PANs.

### Plano de implementação (depois da aprovação deste ADR)

1. Conferir nos dados locais as pendências abaixo (só leitura).
2. Ampliar `extrair_texto_salve.py` com os campos estruturados novos, rodar a
   extração do SALVE de novo e comparar a saída com a anterior.
3. Criar o schema e o script `carregar_tabela_especies.py`. Rodar com
   `--dry-run` e conferir as contagens com a Júlia antes de gravar.
4. Criar `backend/services/agregacao.py` (consultas e templates) e o detector
   em `roteamento.py`, com testes unitários (pytest), sem banco real.
5. Integrar ao `/perguntar` e à coluna `rota` de `interacoes`.
6. Acrescentar casos de agregação à bateria (`scripts/teste_perguntas_dominio.py`)
   com gabarito tirado da própria tabela, e casos de falso positivo do
   detector.

Cada passo vira um PR separado.

### Pendências

1. **O que conta como "espécie da base"?** Explicar a diferença entre as
   2.086 fichas coletadas e as 1.816 do índice. Decidir se fichas de ciclos
   de avaliação diferentes da mesma espécie contam uma vez e se a contagem usa
   `nome_cientifico` ou `nome_cientifico_atual`.
2. **PANs nas fichas:** confirmar que `conservationActionsTable` traz o nome
   do PAN de forma que dê para normalizar (ex.: "PAN Herpetofauna do
   Nordeste"). Se não trouxer, a coluna `pans` fica fora da primeira versão.
3. **Escopo (ADR 0008):** confirmar como as fichas de tartarugas marinhas são
   identificadas (família Cheloniidae e Dermochelyidae?) e usar a mesma regra
   na carga da tabela e no filtro do índice.
4. **Perguntas "Quais espécies de X em Y?":** decidir, depois da bateria, se
   passam do RAG para a tabela.
5. **Limite de itens numa lista** e se a interface deve mostrar a lista
   completa numa tabela que dá para baixar.
