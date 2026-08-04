import ctypes
import json
import sys
from pathlib import Path

from prefect import flow, task

import adicionar_gabarito_json as script_04
import adicionar_path_imagens_json as script_03
import extrai_questoes_json as script_01
from extrai_questoes_json import CotaEsgotadaException, extrair_ano_caminho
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

    # Ordenação por nível e ano
    def chave_ordenacao(pdf_path: Path):
        caminho_str = pdf_path.as_posix().lower()

        if "nivel_medio" in caminho_str:
            prioridade_nivel = 1
        elif "nivel_fundamental" in caminho_str:
            prioridade_nivel = 2
        elif "nivel_superior" in caminho_str:
            prioridade_nivel = 3
        else:
            prioridade_nivel = 4

        ano = script_01.extrair_ano_caminho(str(pdf_path))
        return (prioridade_nivel, -ano, caminho_str)

    lista_pdfs = sorted(lista_pdfs, key=chave_ordenacao)

    # 1. Carrega histórico e cria um SET com todos os caminhos já CONCLUÍDOS
    historico = carregar_historico()
    provas_concluidas = set()

    for reg in historico:
        if (
            reg.get("questoes") is True
            and reg.get("imagens") is True
            and reg.get("imagens_vinculadas") is True
            and reg.get("gabarito_vinculado") is True
        ):
            # Normaliza tirando barras iniciais e convertendo para minúsculas
            nome_normalizado = (
                reg.get("nome", "").replace("\\", "/").lstrip("./").lower()
            )
            provas_concluidas.add(nome_normalizado)

    # Helper para normalizar o caminho do arquivo no disco
    def normalizar_caminho_pdf(pdf_path: Path) -> str:
        try:
            rel = pdf_path.relative_to(base_dir).as_posix()
        except ValueError:
            rel = pdf_path.as_posix()
        return rel.replace("\\", "/").lstrip("./").lower()

    total_no_disco = len(lista_pdfs)

    # 2. FILTRO EXPLICITO: Remove as provas concluídas antes mesmo de iniciar qualquer fluxo Prefect
    lista_pendentes = [
        p for p in lista_pdfs if normalizar_caminho_pdf(p) not in provas_concluidas
    ]

    print(
        f"📊 Total no disco: {total_no_disco} | Já concluídas: {len(provas_concluidas)} | 🚀 Pendentes a processar: {len(lista_pendentes)}\n"
    )

    for idx, pdf_path in enumerate(lista_pendentes, start=1):
        print(f"==================================================")
        print(f"📄 Prova [{idx}/{len(lista_pendentes)}]: {pdf_path.name}")
        print(f"==================================================")

        try:
            processar_prova_completa(pdf_path)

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