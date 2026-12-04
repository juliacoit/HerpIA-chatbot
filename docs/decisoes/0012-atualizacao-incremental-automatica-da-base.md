# 0012. Atualização incremental e agendada da base de conhecimento

- **Status:** Proposta
- **Data:** 2026-12-04
- **Responsável(eis):** Julia Coite (desenho e aprovação); equipe do RAN/ICMBio (autorização de documentos, ADR 0002)

## Contexto

Hoje a base é atualizada à mão, rodando uma cadeia de cerca de dez scripts:
`coleta_*.py` → `download_documentos_*.py` → `extrair_texto_*.py` → triagem e
cópia para `03_documentos_autorizados/` → `gerar_chunks.py` → `indexar_chunks.py`
(ou `reindexar_alterados.py`). Nada confere, no fim, se o que está no site
oficial chegou ao Qdrant.

Em 2026-12-04 descobrimos que a matriz de planejamento mais recente do PAN
Herpetofauna do Sul não estava na base. O diagnóstico local (thread "Revisar
gabarito com observações da reunião") mostrou duas causas, que atingem os seis
PANs do RAN:

1. **A extração ignora planilhas.** `coleta_pans.py` aceita `.xlsx`, `.docx` e
   `.zip`, e `download_documentos_pans.py` baixa esses arquivos, mas
   `extrair_texto_pdfs.py` só processa `*.pdf`. Todas as matrizes recentes
   (planejamento, monitoria e avaliação) são `.xlsx`: foram baixadas e paradas
   ali, sem aviso.
2. **O site mudou depois da coleta de 17/06/2026.** No PAN Sul, as matrizes de
   2023 foram trocadas pelas de 21/07/2026; no Nordeste, o arquivo mudou de
   nome (`_` virou `-`). A coleta não roda de novo sozinha, e o download pula
   todo arquivo cujo nome já existe no disco, então uma versão nova publicada
   com o mesmo nome também nunca seria baixada.

O diagnóstico achou ainda dois problemas de metadados que um pipeline
automático tornaria mais frequentes: o `ciclo` não é copiado para o payload
dos chunks, e `carregar_mapa_urls` (em `extrair_texto_pdfs.py`) casa a URL só
pelo nome do arquivo, o que dá a URL do ciclo errado a 573 trechos de 30
documentos quando o nome se repete entre ciclos.

Pontos fracos da cadeia atual, em ordem:

| Etapa | Script | O que falha em silêncio |
|---|---|---|
| Listagem | `coleta_pans.py`, `coleta_monitora.py`, `coleta_salve.py` | Sobrescreve `metadados.json` sem registrar o que entrou ou saiu do site |
| Download | `download_documentos_*.py` | Pula por nome de arquivo: não percebe versão nova com o mesmo nome |
| Extração | `extrair_texto_pdfs.py` | Ignora formatos que não são PDF; não marca PDF ilegível (ex.: portaria do CERPAM com 34% de letras) |
| Autorização | manual (ADR 0002) | Nada lista os documentos que pararam antes de `03_documentos_autorizados/` |
| Chunking | `gerar_chunks.py` | Regera a fonte inteira (é rápido; não é problema) |
| Indexação | `indexar_chunks.py` | Reencoda tudo; `reindexar_alterados.py` (PR 6) já resolve isso |

Alternativas consideradas:

- **Só agendar os scripts atuais em sequência (cron).** Barato, mas repete as
  duas causas do PAN Sul: continuaria pulando arquivos pelo nome e ignorando
  planilhas, e sem relatório o erro seguiria invisível.
- **Reindexar tudo a cada execução.** Simples de raciocinar, mas o BGE-M3 em
  CPU leva horas para ~59 mil chunks, e a cada vez a base inteira fica em
  risco por um documento novo.
- **Pipeline incremental com manifesto e relatório (escolhida).** Detecta o
  que mudou, processa só isso e termina com uma checagem de cobertura que
  compara o site com o Qdrant.

## Decisão

Criar um orquestrador, `scripts/atualizacao/atualizar_base.py`, que reaproveita
os scripts existentes e roda no **PC servidor**, onde estão os dados e o
Qdrant, agendado por um **systemd timer** que dispara um serviço de uma
execução do Docker Compose. Nada roda em nuvem.

### 1. Manifesto de documentos (estado entre execuções)

Arquivo novo `07_processados/metadados/manifesto_documentos.jsonl`, uma linha
por documento, **chaveada pela URL** (não pelo nome do arquivo, para não repetir
o erro do `carregar_mapa_urls`). Campos:

- `fonte`, `categoria` (slug do PAN ou categoria do Monitora), `ciclo`, `url`,
  `nome_arquivo`, `extensao`, `caminho_local`;
- `etag`, `last_modified`, `tamanho`, `sha256` do arquivo baixado;
- `visto_pela_primeira_vez`, `visto_pela_ultima_vez`, `removido_do_site_em`;
- `etapa`: a última etapa concluída (`listado`, `baixado`, `extraido`,
  `pendente_autorizacao`, `autorizado`, `chunkado`, `indexado`);
- `escopo` (de `config/escopo.yaml`), `ultimo_erro`.

O manifesto só guarda metadados, nunca texto de documento. Na primeira
execução ele é montado a partir do que já está no disco e no Qdrant, sem
baixar nada.

### 2. Etapas de cada execução

1. **Listagem.** Roda a coleta de metadados de cada fonte num diretório
   temporário e compara com o manifesto: documentos **novos**, **removidos do
   site** e **possíveis substituições** (mesmo PAN, mesmo ciclo e mesmo tipo,
   como "matriz de planejamento", com URL nova). Só então grava o
   `metadados.json` novo, preservando as entradas antigas com
   `removido_do_site_em`.
2. **Escopo.** Cada documento recebe a situação de `config/escopo.yaml`
   (ADR 0008). Só `entra` segue para download. PAN ou categoria sem regra no
   arquivo não é baixado e vai para o relatório como "sem regra de escopo",
   para a Júlia decidir.
3. **Download.** Para cada documento em escopo, um `HEAD` compara `ETag`,
   `Last-Modified` e `Content-Length` com o manifesto. Se mudou, ou se o
   arquivo não existe, baixa para um arquivo temporário e compara o `sha256`.
   Arquivo novo vai para o lugar previsto pela coleta. Se for **versão nova de
   um arquivo que já existe**, a anterior é preservada em
   `documentos/_versoes_anteriores/AAAA-MM-DD/` (ver decisão pendente 1); nada
   é apagado.
4. **Extração.** Só dos arquivos novos ou alterados, escolhendo o extrator pela
   extensão: `extrair_texto_pdfs.py` para PDF (com OCR quando a página tiver
   pouco texto) e o extrator de planilhas que a correção do PAN Sul vai criar
   (`extrair_texto_planilhas.py`, branch `fix/indexar-matrizes-pans`) para
   `.xlsx`. Formato sem extrator (`.docx`, `.zip`) e texto com baixa proporção
   de letras viram **falha explícita** no relatório, em vez de sumir.
5. **Autorização (porta humana, ADR 0002).** O orquestrador nunca grava em
   `03_documentos_autorizados/` documento de PANs ou Monitora que não foi
   avaliado. O texto extraído vai para `04_documentos_pendentes_avaliacao/` e
   para a planilha de triagem (`triagem_sensibilidade.py`). Um script novo,
   `scripts/atualizacao/aprovar_pendentes.py`, move para `03_*` os documentos
   que a Júlia ou o RAN marcarem como aprovados, e a próxima execução (ou uma
   chamada manual) segue daí. Fichas do SALVE, já autorizadas pelo critério da
   fonte (roadmap, Fase 3), seguem direto. Ver decisão pendente 2.
6. **Documentos substituídos.** Quando a etapa 1 detecta que um documento foi
   retirado do site ou substituído (caso da matriz de 2023 do PAN Sul), ele
   **não é apagado**: os chunks dele recebem `vigente: false` no payload, e a
   busca passa a filtrar `vigente != false`, do mesmo jeito que o filtro de
   escopo do ADR 0008. O relatório lista esses casos.
7. **Chunking.** `gerar_chunks.py --fonte X` só para as fontes que tiveram
   mudança. O `chunk_id` (`fonte:caminho:indice`) é determinístico, então os
   chunks dos documentos que não mudaram saem iguais. O payload passa a levar
   o campo `ciclo` (hoje só aparece dentro de `caminho_local`).
8. **Indexação.** `reindexar_alterados.py --fonte X` (PR 6): reencoda só texto
   novo ou alterado, regrava payload e apaga órfãos. Antes de gravar, faz
   cópia do Qdrant (snapshot da coleção, ou cópia do diretório no modo
   embutido). Depois, `reindexar_alterados.py --conferir`; se divergir,
   restaura a cópia e marca a execução como falha.
9. **Checagem de cobertura e relatório** (ver seção 3).

Cada etapa só recebe o que a anterior concluiu, e uma falha num documento não
para os outros: fica registrada no manifesto (`ultimo_erro`) e é tentada de
novo na próxima execução.

### 3. Relatório de mudanças e falhas

A cada execução, `07_processados/relatorios_atualizacao/AAAA-MM-DD_HHMM.md`
(para ler) e `.json` (para comparar execuções). Só nomes de arquivo, URLs e
contagens, nunca trechos de texto. Seções:

- **Alertas** (no topo): qualquer item abaixo que exige ação.
- **Cobertura:** todo documento com escopo `entra`, presente no site e
  `vigente`, deveria ter pelo menos um chunk no Qdrant. Os que não têm
  aparecem com a etapa em que pararam (ex.: "PAN Sul, 2º ciclo,
  20260721-…-matriz-planejamento-site.xlsx: baixado, não extraído —
  formato sem extrator"). **É esta checagem que teria mostrado o erro do PAN
  Sul.**
- **Mudanças no site:** novos, removidos, substituídos e renomeados, por fonte.
- **Falhas:** HTTP (com código), extração (formato sem extrator, PDF ilegível,
  OCR vazio), indexação.
- **Esperando autorização:** documentos em `04_*`, com quantos dias estão lá.
- **Escopo:** PANs ou categorias novas sem regra em `config/escopo.yaml`
  (`escopo.py --verificar`).
- **Indexação:** chunks novos, reencodados, só payload, órfãos apagados, e o
  resultado do `--conferir`.

O processo termina com código de saída diferente de zero quando houver alerta,
para o systemd marcar a execução como falha (`systemctl --failed`,
`journalctl`). Aviso por e-mail ou outro canal fica para depois, se a Júlia
quiser.

### 4. Modos de execução

- `--modo relatorio` (padrão nas primeiras semanas): faz listagem, `HEAD` e a
  checagem de cobertura, **sem baixar, extrair nem gravar no Qdrant**. Serve
  para conferir o relatório antes de ligar o resto.
- `--modo completo`: todas as etapas.
- `--fonte pans|monitora|salve` e `--dry-run` em qualquer modo.

### 5. Agendamento no servidor local

- **systemd timer** no PC servidor (em vez de cron): `Persistent=true` roda a
  execução perdida se o PC estava desligado, os logs ficam no `journald`, e
  `flock` impede duas execuções ao mesmo tempo. Arquivos versionados em
  `scripts/infra/systemd/herpia-atualizacao.{service,timer}`, instalados à mão.
- O timer chama `docker compose --profile atualizacao run --rm atualizador`.
  O serviço `atualizador` entra no `docker-compose.yml` no perfil
  `atualizacao`, então `docker compose up -d` não o sobe. Ele **não publica
  porta nenhuma**, fala com o Qdrant pela rede interna do Compose, lê o `.env`
  por `env_file` (o `.env` continua fora do Git) e monta só as pastas de dados
  de que precisa. As portas existentes continuam em `127.0.0.1`.
- Frequência sugerida: PANs e Monitora **semanal** (domingo, 3h), SALVE
  **mensal** (a coleta completa faz ~23 mil requisições e leva horas). A
  revisão semestral continua existindo, agora com o relatório como ponto de
  partida.

### 6. Qdrant embutido e a trava do backend

Hoje o backend usa o Qdrant embutido (`07_processados/qdrant_local`) e segura a
trava dele; a coleção em `localhost:6333` está vazia. Um processo agendado não
pode gravar ali com o backend no ar. Ver decisão pendente 4.

### Ordem de implementação (cada passo num PR, com aprovação antes)

1. Manifesto montado do que já existe e relatório de cobertura em
   `--modo relatorio`, só leitura. Já mostraria as matrizes paradas.
2. Detecção de mudanças no site (listagem com diff, `HEAD` + `sha256`,
   substituições e renomeações), ainda sem gravar nada além do manifesto e do
   relatório.
3. Encadeamento download → extração → `04_*` → aprovação → chunks →
   `reindexar_alterados.py`, com cópia e `--conferir`; campo `ciclo` e
   `vigente` no payload e filtro `vigente` no retrieval.
4. Serviço `atualizador` no Docker Compose e o systemd timer.

Depende da correção do PAN Sul (extrator de planilhas) e do PR 6
(`config/escopo.yaml`, `reindexar_alterados.py`), que ainda não estão na main.

### Decisões pendentes (Júlia)

1. **Versão anterior de um arquivo alterado:** preservar em
   `documentos/_versoes_anteriores/AAAA-MM-DD/` (recomendado: é a única forma
   de nada se perder) ou sobrescrever?
2. **Porta de autorização para PANs e Monitora:** manter manual, documento a
   documento (recomendado, segue o ADR 0002), ou autorizar automaticamente
   documentos públicos de PAN ou categoria já autorizada quando a triagem não
   achar nada de prioridade alta? A segunda opção pede decisão do RAN.
3. **Frequência:** semanal para PANs e Monitora e mensal para o SALVE está bom?
4. **Qdrant:** (a) migrar o backend para o Qdrant do Docker Compose, já
   previsto e recomendado na escala atual, e então o atualizador grava sem
   parar o site (recomendado); ou (b) manter o modo embutido: o atualizador
   indexa numa cópia de `qdrant_local` e, no fim, para o backend, troca o
   diretório e sobe de novo (o site fica fora do ar por alguns segundos).

## Consequências

- Um documento novo, trocado ou travado em qualquer etapa passa a aparecer no
  relatório, com a etapa e o motivo, em vez de sumir em silêncio.
- A base continua dependendo de decisão humana para entrar em `03_*`: a
  automação reduz o trabalho a revisar a lista de pendentes, não o elimina.
- Indexação incremental: uma semana com poucos documentos novos reencoda
  poucos chunks, o que cabe em CPU no servidor de 8 GB, à noite, sem disputar
  memória com o Ollama durante o expediente.
- Novos arquivos versionados: o orquestrador, o `aprovar_pendentes.py`, o
  serviço no `docker-compose.yml` e as unidades do systemd. Novos arquivos de
  dados (fora do Git): o manifesto, os relatórios e `_versoes_anteriores/`.
- Riscos: mudança de HTML no gov.br quebra a listagem (vira alerta de "0
  documentos listados", não apaga nada); `ETag` ausente no servidor obriga a
  baixar para comparar o `sha256`; documentos marcados `vigente: false` por
  engano saem da busca até a correção (por isso o relatório lista todos).
- Não substitui o diagnóstico pontual nem a revisão semestral; dá a eles um
  ponto de partida.
