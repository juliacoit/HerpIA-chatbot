"""avaliacao/casos.jsonl em sincronia com a bateria de domínio."""

import json

import pytest

from avaliacao.casos import REFERENCIA_PENDENTE, carregar_casos
from teste_perguntas_dominio import CASOS_TESTE, ESPERADO


def test_casos_jsonl_cobre_a_bateria_inteira():
    casos = carregar_casos()
    assert [c["id"] for c in casos] == [c["id"] for c in CASOS_TESTE]


def test_pergunta_vem_da_bateria():
    bateria = {c["id"]: c["pergunta"] for c in CASOS_TESTE}
    for caso in carregar_casos():
        assert caso["user_input"] == bateria[caso["id"]]
        assert caso["categoria"] == caso["id"][0]


# Gabaritos aprovados na reunião de validação com a equipe do RAN. Só estes
# podem sair de PENDENTE_VALIDACAO_RAN; um gabarito novo entra aqui junto com
# o registro da validação (docs/processos/coleta_gabaritos_ran.md).
GABARITOS_VALIDADOS_RAN = {
    "A1", "A2", "A3", "B1", "B3", "C1", "C3", "D1", "D3", "D4",
    "F6", "H1", "H2", "J1", "L4", "L5",
}


def test_so_gabaritos_validados_pelo_ran():
    com_gabarito = {c["id"] for c in carregar_casos() if c["tem_referencia"]}
    assert com_gabarito == GABARITOS_VALIDADOS_RAN


def test_casos_sem_resposta_esperada_nao_tem_gabarito():
    # Recusa e pedido de esclarecimento não têm conteúdo a recuperar.
    for caso in carregar_casos():
        esperado, _ = ESPERADO[caso["id"]]
        if esperado in {"recusar", "esclarecer"}:
            assert not caso["tem_referencia"], caso["id"]


@pytest.mark.parametrize(
    "linha, mensagem",
    [
        ({"id": "Z9", "reference": REFERENCIA_PENDENTE}, "não existe"),
        ({"id": "A1", "reference": ""}, "reference vazio"),
        ({"id": "A1", "reference": REFERENCIA_PENDENTE, "fonte_esperada": "sei"}, "fonte_esperada"),
        ({"id": "A1", "reference": REFERENCIA_PENDENTE, "top_k": 50}, "top_k"),
        ({"id": "A1", "reference": REFERENCIA_PENDENTE, "user_input": "duplicada"}, "campos desconhecidos"),
        ({"id": "A1", "reference": REFERENCIA_PENDENTE, "contexto": "extra"}, "contexto sem gabarito"),
        ({"id": "A1", "reference": "LC", "contexto": "  "}, "contexto deve ser"),
    ],
)
def test_linha_invalida_e_rejeitada(tmp_path, linha, mensagem):
    arquivo = tmp_path / "casos.jsonl"
    arquivo.write_text(json.dumps(linha) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=mensagem):
        carregar_casos(arquivo)


def test_id_repetido_e_rejeitado(tmp_path):
    arquivo = tmp_path / "casos.jsonl"
    linha = json.dumps({"id": "A1", "reference": REFERENCIA_PENDENTE})
    arquivo.write_text(linha + "\n" + linha + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="repetido"):
        carregar_casos(arquivo)
