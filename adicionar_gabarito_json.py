import json
import re
from pathlib import Path

CONSOLIDADO_FILE = Path("./questoes_consolidado.json")
BASE_DIR = Path("./provas_vunesp")
ARQUIVO_HISTORICO = Path("historico.json")
PASTA_RAIZ_PROVAS = Path("./provas_vunesp")


def carregar_historico():
    if ARQUIVO_HISTORICO.exists():
        try:
            with open(ARQUIVO_HISTORICO, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def salvar_historico(historico):
    with open(ARQUIVO_HISTORICO, "w", encoding="utf-8") as f:
        json.dump(historico, f, ensure_ascii=False, indent=2)


def obter_ou_cadastrar_prova(caminho_relativo: str, historico: list) -> dict:
    for registro in historico:
        if registro.get("nome") == caminho_relativo:
            return registro

    novo_registro = {
        "nome": caminho_relativo,
        "questoes": False,
        "imagens": False,
        "imagens_vinculadas": False,
        "gabarito_vinculado": False,
    }
    historico.append(novo_registro)
    salvar_historico(historico)
    return novo_registro


def extrair_ano_caminho(caminho_str: str) -> int:
    anos = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_str)
    return int(anos[-1]) if anos else 2026


def vincular_gabarito_prova_individual(caminho_pdf: Path):
    caminho_pdf = Path(caminho_pdf)

    try:
        caminho_relativo = caminho_pdf.relative_to(
            PASTA_RAIZ_PROVAS
        ).as_posix()
    except ValueError:
        caminho_relativo = caminho_pdf.as_posix()

    historico = carregar_historico()
    registro = obter_ou_cadastrar_prova(caminho_relativo, historico)

    # 🛡️ CHECAGEM NO HISTÓRICO
    if registro.get("gabarito_vinculado") is True:
        print(
            f"   ⏩ [Etapa 4/4] Pulando gabarito para '{caminho_relativo}' (já processado)."
        )
        return

    pasta_prova = caminho_pdf.parent
    arquivo_gabarito = pasta_prova / "gabarito.json"

    if not arquivo_gabarito.exists():
        print(
            "   ⏩ [Etapa 4/4] Nenhum 'gabarito.json' encontrado na pasta da prova."
        )
        registro["gabarito_vinculado"] = True
        salvar_historico(historico)
        return

    if not CONSOLIDADO_FILE.exists():
        print(f"   ⚠️ Arquivo consolidado '{CONSOLIDADO_FILE}' não existe.")
        return

    try:
        with open(arquivo_gabarito, "r", encoding="utf-8") as f:
            dados_gabarito = json.load(f)
    except Exception as e:
        print(f"   ❌ Erro ao ler '{arquivo_gabarito}': {e}")
        return

    respostas = dados_gabarito.get("respostas", {})
    if not respostas:
        print("   ⚠️ Gabarito encontrado, mas a chave 'respostas' está vazia.")
        registro["gabarito_vinculado"] = True
        salvar_historico(historico)
        return

    with open(CONSOLIDADO_FILE, "r", encoding="utf-8") as f:
        questoes = json.load(f)

    ano_prova = extrair_ano_caminho(str(caminho_pdf))
    nome_pasta_concurso = pasta_prova.name.upper()

    questoes_atualizadas = 0

    for num_q_str, alternativa in respostas.items():
        try:
            num_q = int(num_q_str)
        except ValueError:
            continue

        for q in questoes:
            prova_info = q.get("prova", {})
            num_q_orig = prova_info.get("numero_questao_original")
            ano_q = prova_info.get("ano")
            orgao = (prova_info.get("orgao") or "").upper()

            if num_q_orig == num_q and str(ano_q) == str(ano_prova):
                if orgao in nome_pasta_concurso or nome_pasta_concurso in orgao:
                    q["gabarito"] = alternativa
                    questoes_atualizadas += 1
                    break

    with open(CONSOLIDADO_FILE, "w", encoding="utf-8") as f:
        json.dump(questoes, f, ensure_ascii=False, indent=2)

    # Grava no histórico
    registro["gabarito_vinculado"] = True
    salvar_historico(historico)

    print(
        f"   └─ ✅ [Etapa 4/4] {questoes_atualizadas} questão(ões) vinculada(s) ao gabarito com sucesso!"
    )