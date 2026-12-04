"""config/escopo.yaml (ADR 0008, passo 1): formato e regras decididas."""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "indexacao"))
from escopo import ErroEscopo, carregar, classificar, em_escopo, pans_do_ran, validar  # noqa: E402


@pytest.fixture(scope="module")
def config():
    return carregar()


def test_arquivo_versionado_e_valido(config):
    assert config["versao"] == 1


def test_pans_do_ran_sao_os_seis_da_decisao_16(config):
    assert set(pans_do_ran(config)) == {
        "pan-herpetofauna-do-sul", "pan-herpetofauna-do-sudeste", "pan-herpetofauna-do-nordeste",
        "pan-herpetofauna-do-espinhaco", "pan-cerpam", "pan-herpetofauna-insular",
    }


@pytest.mark.parametrize("categoria", [
    "pan-herpetofauna-do-sul", "pan-cerpam", "pan-paraiba-do-sul", "pan-quelonios", "pan-iguacu",
])
def test_pans_que_ficam_na_base(config, categoria):
    situacao, regra = classificar(config, "pans", categoria, "qualquer.pdf")
    assert em_escopo(situacao) and regra == "pans_categoria"


@pytest.mark.parametrize("categoria", [
    "pan-tartarugas-marinhas", "pan-lagoas-do-sul", "pan-aves-dos-campos-sulinos", "pan-onca-pintada",
])
def test_pans_que_saem(config, categoria):
    situacao, _ = classificar(config, "pans", categoria, "qualquer.pdf")
    assert not em_escopo(situacao)


def test_excecao_por_documento_vale_mais_que_a_categoria(config):
    doc = "2024-pan-herpetofauna-do-nordeste-acao-1-2-criacao-corredores-ecologicos.pdf"
    assert classificar(config, "pans", "pan-peixes-e-eglas-da-ma", doc) == ("entra", "pans_documento")


def test_fichas_de_tartarugas_marinhas_saem_e_o_resto_do_salve_entra(config):
    assert classificar(config, "salve", None, "Chelonia mydas (Linnaeus, 1758)")[0] == "fora"
    assert classificar(config, "salve", None, "Podocnemis expansa (Schweigger, 1812)")[0] == "entra"


def test_monitora_sem_regra_fica_a_definir_e_conta_como_fora(config):
    situacao, regra = classificar(config, "monitora", "artigos", "desconhecido.pdf")
    assert (situacao, regra) == ("a_definir", "monitora_padrao")
    assert not em_escopo(situacao)
    assert em_escopo(classificar(config, "monitora", "livros", "Bernanrdesetal2023RoteiroMetodologicoQuelonios.pdf")[0])


@pytest.mark.parametrize("mexer, mensagem", [
    (lambda c: c["pans"].__setitem__("padrao", "talvez"), "pans.padrao"),
    (lambda c: c["pans"]["categorias"]["pan-cerpam"].__setitem__("situacao", "sim"), "situacao"),
    (lambda c: c["pans"]["categorias"]["pan-cerpam"].__setitem__("coordenacao", "icmbio"), "coordenacao"),
    (lambda c: c["pans"]["categorias"]["pan-cerpam"].__setitem__("cor", "azul"), "campos desconhecidos"),
    (lambda c: c.pop("monitora"), "monitora"),
    (lambda c: c["salve"].__setitem__("fora", ["Chelonia"]), "binômios"),
])
def test_arquivo_invalido_e_rejeitado(mexer, mensagem):
    with open(Path(__file__).resolve().parents[1] / "config" / "escopo.yaml", encoding="utf-8") as f:
        c = yaml.safe_load(f)
    mexer(c)
    with pytest.raises(ErroEscopo, match=mensagem):
        validar(c)
