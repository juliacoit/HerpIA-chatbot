"""Regras de escopo da base consultada (ADR 0008), lidas de config/escopo.yaml.

Este módulo só lê e valida o arquivo de configuração e responde, para um
chunk, se ele entra na busca e por qual regra. Não grava nada no Qdrant: a
gravação do payload é o passo 3 do plano do ADR 0008.

Uso (a partir da raiz do repositório):
    python scripts/indexacao/escopo.py             # valida o arquivo
    python scripts/indexacao/escopo.py --verificar # confere contra 07_processados/chunks

`--verificar` lê os `chunks.jsonl` (só leitura) e lista, com a contagem de
chunks, cada PAN e cada documento do Monitora que cai na regra padrão por não
ter linha própria no arquivo. Imprime só nomes de categoria e de arquivo.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
ARQUIVO_ESCOPO = RAIZ / "config" / "escopo.yaml"
CHUNKS = RAIZ / "07_processados" / "chunks"

SITUACOES = {"entra", "fora", "fora_por_enquanto", "a_definir"}
COORDENACOES = {"ran", "compartilhada", "outro_orgao"}
FONTES = ("salve", "pans", "monitora")


class ErroEscopo(ValueError):
    pass


def _checar_regra(regra, local: str) -> None:
    if not isinstance(regra, dict):
        raise ErroEscopo(f"{local}: a regra deve ser um mapa com 'situacao'")
    situacao = regra.get("situacao")
    if situacao not in SITUACOES:
        raise ErroEscopo(f"{local}: situacao {situacao!r} fora de {sorted(SITUACOES)}")
    extras = set(regra) - {"situacao", "motivo", "coordenacao"}
    if extras:
        raise ErroEscopo(f"{local}: campos desconhecidos {sorted(extras)}")
    coordenacao = regra.get("coordenacao")
    if coordenacao is not None and coordenacao not in COORDENACOES:
        raise ErroEscopo(f"{local}: coordenacao {coordenacao!r} fora de {sorted(COORDENACOES)}")


def validar(config: dict) -> dict:
    """Levanta ErroEscopo se o arquivo não seguir o formato esperado."""
    if not isinstance(config, dict):
        raise ErroEscopo("o arquivo deve ser um mapa")
    for fonte in FONTES:
        bloco = config.get(fonte)
        if not isinstance(bloco, dict):
            raise ErroEscopo(f"falta a seção {fonte!r}")
        if bloco.get("padrao") not in SITUACOES:
            raise ErroEscopo(f"{fonte}.padrao deve estar em {sorted(SITUACOES)}")
    fora_salve = config["salve"].get("fora") or []
    if not all(isinstance(b, str) and len(b.split()) == 2 for b in fora_salve):
        raise ErroEscopo("salve.fora deve ser uma lista de binômios")
    for fonte in ("pans", "monitora"):
        for chave in ("categorias", "documentos"):
            for nome, regra in (config[fonte].get(chave) or {}).items():
                _checar_regra(regra, f"{fonte}.{chave}.{nome}")
    return config


def carregar(caminho: Path = ARQUIVO_ESCOPO) -> dict:
    with open(caminho, encoding="utf-8") as f:
        return validar(yaml.safe_load(f))


def classificar(config: dict, fonte: str, categoria: str | None, documento: str) -> tuple[str, str]:
    """Devolve (situacao, regra) para um chunk. `regra` diz o que decidiu:
    `<fonte>_documento`, `<fonte>_categoria` ou `<fonte>_padrao`."""
    if fonte == "salve":
        binomio = " ".join((documento or "").split()[:2])
        if binomio in (config["salve"].get("fora") or []):
            return "fora", "salve_tartaruga_marinha"
        return config["salve"]["padrao"], "salve_padrao"
    if fonte not in ("pans", "monitora"):
        raise ErroEscopo(f"fonte {fonte!r} sem regra de escopo")
    bloco = config[fonte]
    regra = (bloco.get("documentos") or {}).get(documento)
    if regra:
        return regra["situacao"], f"{fonte}_documento"
    regra = (bloco.get("categorias") or {}).get(categoria)
    if regra:
        return regra["situacao"], f"{fonte}_categoria"
    return bloco["padrao"], f"{fonte}_padrao"


def em_escopo(situacao: str) -> bool:
    return situacao == "entra"


def pans_do_ran(config: dict) -> list[str]:
    """Categorias dos PANs coordenados pelo RAN (referência da bateria)."""
    return [c for c, r in (config["pans"].get("categorias") or {}).items() if r.get("coordenacao") == "ran"]


def verificar(config: dict) -> int:
    total = Counter()
    pelo_padrao = {"pans": Counter(), "monitora": Counter()}
    for fonte in FONTES:
        caminho = CHUNKS / fonte / "chunks.jsonl"
        if not caminho.exists():
            print(f"[aviso] {caminho.relative_to(RAIZ)} não encontrado; fonte {fonte} não conferida")
            continue
        with open(caminho, encoding="utf-8") as f:
            for linha in f:
                chunk = json.loads(linha)
                situacao, regra = classificar(config, fonte, chunk.get("categoria"), chunk.get("documento", ""))
                total[(fonte, "entra" if em_escopo(situacao) else "fora")] += 1
                if regra.endswith("_padrao") and fonte in pelo_padrao:
                    chave = chunk.get("categoria") if fonte == "pans" else (chunk.get("categoria"), chunk.get("documento"))
                    pelo_padrao[fonte][chave] += 1
    for fonte in FONTES:
        print(f"{fonte:9s} entra={total[(fonte, 'entra')]:6d}  fora={total[(fonte, 'fora')]:6d}")
    print(f"\nPANs sem linha própria (padrão: {config['pans']['padrao']}): {len(pelo_padrao['pans'])}")
    for categoria, n in sorted(pelo_padrao["pans"].items()):
        print(f"  {n:6d}  {categoria}")
    print(f"\nDocumentos do Monitora sem linha própria (padrão: {config['monitora']['padrao']}): "
          f"{len(pelo_padrao['monitora'])}")
    for (categoria, documento), n in sorted(pelo_padrao["monitora"].items()):
        print(f"  {n:6d}  {categoria} | {documento}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verificar", action="store_true", help="confere o arquivo contra 07_processados/chunks")
    args = parser.parse_args()
    try:
        config = carregar()
    except ErroEscopo as erro:
        print(f"config/escopo.yaml inválido: {erro}", file=sys.stderr)
        return 1
    print(f"config/escopo.yaml válido. PANs do RAN: {', '.join(pans_do_ran(config))}")
    return verificar(config) if args.verificar else 0


if __name__ == "__main__":
    sys.exit(main())
