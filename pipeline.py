import ctypes
import json
import sys
from pathlib import Path

from prefect import flow, task

import adicionar_gabarito_json as script_04
import adicionar_path_imagens_json as script_03
import extrai_questoes_json as script_01
from extrai_questoes_json import CotaEsgotadaException
import recortar_imagens as script_02

# ---------------------------------------------------------------------------
# Prevenção de Hibernação no Windows
# ---------------------------------------------------------------------------
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def prevenir_hibernacao():
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        )
        print("🔒 Modo de alta performance ativado: Hibernação bloqueada.")


def permitir_hibernacao():
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        print("🔓 Configurações de energia restauradas.")


# ---------------------------------------------------------------------------
# Funções Auxiliares de Consulta ao Histórico
# ---------------------------------------------------------------------------
def carregar_historico():
    arq = Path("historico.json")
    if arq.exists():
        try:
            with open(arq, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def prova_totalmente_concluida(pdf_path: Path, historico: list) -> bool:
    try:
        caminho_rel = pdf_path.relative_to(Path("./provas_vunesp")).as_posix()
    except ValueError:
        caminho_rel = pdf_path.as_posix()

    for reg in historico:
        if reg.get("nome") == caminho_rel:
            return (
                reg.get("questoes") is True
                and reg.get("imagens") is True
                and reg.get("imagens_vinculadas") is True
                and reg.get("gabarito_vinculado") is True
            )
    return False


# ---------------------------------------------------------------------------
# Tasks Prefect
# ---------------------------------------------------------------------------
@task(name="1. Extração de Questões")
def task_extrair_questoes(pdf_path: Path):
    return script_01.processar_prova_individual(pdf_path)


@task(name="2. Recorte de Imagens (Visão)")
def task_recortar_imagens(pdf_path: Path):
    return script_02.recortar_imagens_prova_individual(pdf_path)


@task(name="3. Vincular Paths das Imagens")
def task_vincular_imagens(pdf_path: Path):
    return script_03.vincular_imagens_prova_individual(pdf_path)


@task(name="4. Vincular Gabarito no JSON")
def task_vincular_gabarito(pdf_path: Path):
    return script_04.vincular_gabarito_prova_individual(pdf_path)


# ---------------------------------------------------------------------------
# Flow Individual
# ---------------------------------------------------------------------------
@flow(name="Pipeline Prova Individual")
def processar_prova_completa(pdf_path: Path):
    task_extrair_questoes(pdf_path)
    task_recortar_imagens(pdf_path)
    task_vincular_imagens(pdf_path)
    task_vincular_gabarito(pdf_path)


# ---------------------------------------------------------------------------
# Flow Orquestrador Geral
# ---------------------------------------------------------------------------
@flow(name="Orquestrador Geral de Provas")
def pipeline_geral():
    base_dir = Path("./provas_vunesp")

    ano_filtro = (
        int(sys.argv[1])
        if len(sys.argv) > 1 and sys.argv[1].isdigit()
        else None
    )

    # Coleta todas as provas no disco
    lista_pdfs = [
        p for p in base_dir.rglob("*.pdf") if "prova" in p.name.lower()
    ]

    if ano_filtro:
        lista_pdfs = [p for p in lista_pdfs if str(ano_filtro) in str(p)]
        print(f"🎯 Filtro ativo para o ano: {ano_filtro}")

    # Chave personalizada de ordenação por Prioridade de Nível e Ano Decrescente
    def chave_ordenacao(pdf_path: Path):
        caminho_str = pdf_path.as_posix().lower()

        # Definição de prioridade do nível (menor número = processado primeiro)
        if "nivel_medio" in caminho_str:
            prioridade_nivel = 1
        elif "nivel_fundamental" in caminho_str:
            prioridade_nivel = 2
        elif "nivel_superior" in caminho_str:
            prioridade_nivel = 3
        else:
            prioridade_nivel = 4  # Para eventuais pastas fora do padrão

        # Extração do ano para ordenação decrescente (ex: 2026 -> -2026)
        ano = extrair_ano_caminho(str(pdf_path))

        return (prioridade_nivel, -ano, caminho_str)

    # Ordena a lista de PDFs conforme os critérios estipulados
    lista_pdfs = sorted(lista_pdfs, key=chave_ordenacao)

    print(f"🚀 Total de provas encontradas no disco: {len(lista_pdfs)}\n")

    historico = carregar_historico()

    for idx, pdf_path in enumerate(lista_pdfs, start=1):
        # ⚡ TRAVA ULTRA-RÁPIDA: Se a prova já concluiu as 4 etapas no historico.json, pula!
        if prova_totalmente_concluida(pdf_path, historico):
            continue

        print(f"==================================================")
        print(f"📄 Prova [{idx}/{len(lista_pdfs)}]: {pdf_path.name}")
        print(f"==================================================")

        try:
            processar_prova_completa(pdf_path)
            historico = (
                carregar_historico()
            )  # Atualiza a memória para a próxima iteração

        except CotaEsgotadaException as e:
            print("\n==================================================")
            print("🛑 PIPELINE PAUSADO COM SEGURANÇA!")
            print(f"💬 Motivo: {e}")
            print(
                "💡 Todas as chaves do Gemini atingiram o limite diário do Free Tier."
            )
            print("==================================================\n")
            break

        except Exception as e:
            print(f"❌ Erro na prova '{pdf_path.name}': {e}")
            print("⏩ Pulando para a próxima prova...")
            continue


if __name__ == "__main__":
    prevenir_hibernacao()
    try:
        pipeline_geral()
    finally:
        permitir_hibernacao()