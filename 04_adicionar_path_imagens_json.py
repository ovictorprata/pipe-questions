import csv
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path

# Captura o ano passado via linha de comando (ex: python 04_adicionar_path_imagens.py 2026)
ANO_ALVO = (
    int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
)

# CONFIGURAÇÕES
BASE_DIR = Path("./provas_vunesp")
CONSOLIDADO_FILE = Path("./questoes_consolidado.json")
PASTA_IMAGENS_RAIZ = Path("./imagens")
CSV_MAPEAMENTO = Path("./mapeamento_imagens.csv")


def gerar_uuid_curto() -> str:
    """Gera um identificador único curto de 8 caracteres hexadecimais."""
    return uuid.uuid4().hex[:8]


def extrair_ano_caminho(caminho_str: str) -> int:
    anos = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_str)
    return int(anos[-1]) if anos else 2026


def vincular_e_centralizar_imagens():
    if not CONSOLIDADO_FILE.exists():
        print(f"❌ Arquivo '{CONSOLIDADO_FILE}' não encontrado!")
        return

    # 1. Carrega as questões consolidadas
    with open(CONSOLIDADO_FILE, "r", encoding="utf-8") as f:
        questoes = json.load(f)

    PASTA_IMAGENS_RAIZ.mkdir(parents=True, exist_ok=True)

    # Carrega registros existentes no CSV (para não apagar registros de outros anos se for rodado em partes)
    mapeamento_csv = []
    if CSV_MAPEAMENTO.exists():
        with open(CSV_MAPEAMENTO, "r", encoding="utf-8") as f_csv_in:
            reader = csv.DictReader(f_csv_in)
            mapeamento_csv = list(reader)

    imagens_processadas = 0
    filtro_info = f" (Ano filtrado: {ANO_ALVO})" if ANO_ALVO else ""

    print(f"🔍 Mapeando e centralizando imagens das provas{filtro_info}...")

    # 2. Varre recursivamente buscando subpastas "imagens" nas provas
    for dirpath, _, filenames in os.walk(BASE_DIR):
        if os.path.basename(dirpath) == "imagens":
            pasta_prova = Path(dirpath).parent

            for file in filenames:
                if not file.lower().endswith((".png", ".jpg", ".jpeg")):
                    continue

                caminho_origem = Path(dirpath) / file
                ano = extrair_ano_caminho(str(caminho_origem))

                # 🚀 FILTRO DE ANO: Pula arquivos de outros anos se ANO_ALVO estiver definido
                if ANO_ALVO and ano != 0 and ano != ANO_ALVO:
                    continue

                # Identifica o número da questão pelo nome do arquivo (ex: q06_tirinha_1.png -> 6)
                match_q = re.search(r"q(\d+)", file, re.IGNORECASE)
                num_q = int(match_q.group(1)) if match_q else None

                # Localiza a questão correspondente no JSON
                questao_encontrada = None
                nome_pasta_concurso = pasta_prova.name.upper()

                if num_q:
                    for q in questoes:
                        prova_info = q.get("prova", {})
                        if (
                            prova_info.get("numero_questao_original") == num_q
                            and str(prova_info.get("ano")) == str(ano)
                        ):
                            orgao = (prova_info.get("orgao") or "").upper()
                            if (
                                orgao in nome_pasta_concurso
                                or nome_pasta_concurso in orgao
                            ):
                                questao_encontrada = q
                                break

                # Se a questão for identificada, efetua a cópia centralizada e a associação
                if questao_encontrada:
                    q_id = questao_encontrada["id"]
                    ext = caminho_origem.suffix
                    uuid_curto = gerar_uuid_curto()

                    # Nome no formato: img_a1b2c3d4.png
                    novo_nome_arquivo = f"img_{uuid_curto}{ext}"

                    # Cria pasta raiz por ano: ./imagens/2026/
                    pasta_ano = PASTA_IMAGENS_RAIZ / str(ano)
                    pasta_ano.mkdir(parents=True, exist_ok=True)
                    caminho_destino = pasta_ano / novo_nome_arquivo

                    # Copia mantendo a imagem original intacta no diretório do concurso
                    shutil.copy2(caminho_origem, caminho_destino)

                    # Caminho relativo amigável para a API / Frontend
                    caminho_relativo_novo = (
                        f"./imagens/{ano}/{novo_nome_arquivo}"
                    )

                    # Garante a estrutura do suporte de mídia e fixa em imagem_meio
                    if "suporte_midia" not in questao_encontrada:
                        questao_encontrada["suporte_midia"] = {}

                    questao_encontrada["suporte_midia"][
                        "imagem_meio"
                    ] = caminho_relativo_novo

                    # Registra no mapa do CSV
                    mapeamento_csv.append(
                        {
                            "uuid_curto": uuid_curto,
                            "id_questao": q_id,
                            "ano": ano,
                            "caminho_original": str(caminho_origem),
                            "caminho_novo": caminho_relativo_novo,
                        }
                    )

                    imagens_processadas += 1
                    print(
                        f"  ✓ [{uuid_curto}] Questão {num_q} -> {caminho_relativo_novo}"
                    )

    # 3. Escreve/Atualiza o arquivo CSV de Mapeamento
    with open(
        CSV_MAPEAMENTO, "w", newline="", encoding="utf-8"
    ) as f_csv:
        fieldnames = [
            "uuid_curto",
            "id_questao",
            "ano",
            "caminho_original",
            "caminho_novo",
        ]
        writer = csv.DictWriter(f_csv, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(mapeamento_csv)

    # 4. Atualiza o JSON consolidado
    with open(CONSOLIDADO_FILE, "w", encoding="utf-8") as f:
        json.dump(questoes, f, ensure_ascii=False, indent=2)

    print("\n==================================================")
    print(f"✅ PROCESSO FINALIZADO PARA O ANO: {ANO_ALVO or 'TODOS'}")
    print(f"Imagens vinculadas e copiadas nesta rodada: {imagens_processadas}")
    print(f"CSV de Mapeamento: {CSV_MAPEAMENTO.resolve()}")
    print(f"JSON Consolidado atualizado: {CONSOLIDADO_FILE.resolve()}")


if __name__ == "__main__":
    vincular_e_centralizar_imagens()