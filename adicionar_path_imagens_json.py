import csv
import json
import os
import re
import shutil
import uuid
from pathlib import Path

CONSOLIDADO_FILE = Path("./questoes_consolidado.json")
PASTA_IMAGENS_RAIZ = Path("./imagens")
CSV_MAPEAMENTO = Path("./mapeamento_imagens.csv")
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


def gerar_uuid_curto() -> str:
    return uuid.uuid4().hex[:8]


def extrair_ano_caminho(caminho_str: str) -> int:
    anos = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_str)
    return int(anos[-1]) if anos else 2026


def vincular_imagens_prova_individual(caminho_pdf: Path):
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
    if registro.get("imagens_vinculadas") is True:
        print(
            f"   ⏩ [Etapa 3/4] Pulando vinculação de imagens para '{caminho_relativo}' (já processado)."
        )
        return

    pasta_prova = caminho_pdf.parent
    pasta_imagens_local = pasta_prova / "imagens"

    if not pasta_imagens_local.exists():
        print(
            "   ⏩ [Etapa 3/4] Nenhuma pasta 'imagens' local encontrada. Registrando e pulando..."
        )
        registro["imagens_vinculadas"] = True
        salvar_historico(historico)
        return

    print(
        "   🔗 [Etapa 3/4] Centralizando e vinculando caminhos das imagens..."
    )

    if not CONSOLIDADO_FILE.exists():
        return

    with open(CONSOLIDADO_FILE, "r", encoding="utf-8") as f:
        questoes = json.load(f)

    mapeamento_csv = []
    if CSV_MAPEAMENTO.exists():
        with open(CSV_MAPEAMENTO, "r", encoding="utf-8") as f_csv_in:
            reader = csv.DictReader(f_csv_in)
            mapeamento_csv = list(reader)

    imagens_vinculadas = 0

    for arq in os.listdir(pasta_imagens_local):
        if not arq.lower().endswith((".png", ".jpg", ".jpeg")):
            continue

        caminho_origem = pasta_imagens_local / arq
        ano = extrair_ano_caminho(str(caminho_origem))

        match_q = re.search(r"q(\d+)", arq, re.IGNORECASE)
        num_q = int(match_q.group(1)) if match_q else None

        if not num_q:
            continue

        questao_encontrada = None
        nome_pasta_concurso = pasta_prova.name.upper()

        for q in questoes:
            prova_info = q.get("prova", {})
            if (
                prova_info.get("numero_questao_original") == num_q
                and str(prova_info.get("ano")) == str(ano)
            ):
                orgao = (prova_info.get("orgao") or "").upper()
                if orgao in nome_pasta_concurso or nome_pasta_concurso in orgao:
                    questao_encontrada = q
                    break

        if questao_encontrada:
            q_id = questao_encontrada["id"]
            ext = caminho_origem.suffix
            uuid_curto = gerar_uuid_curto()

            novo_nome_arquivo = f"img_{uuid_curto}{ext}"
            pasta_ano = PASTA_IMAGENS_RAIZ / str(ano)
            pasta_ano.mkdir(parents=True, exist_ok=True)
            caminho_destino = pasta_ano / novo_nome_arquivo

            shutil.copy2(caminho_origem, caminho_destino)

            caminho_relativo_novo = f"./imagens/{ano}/{novo_nome_arquivo}"

            if "suporte_midia" not in questao_encontrada:
                questao_encontrada["suporte_midia"] = {}

            questao_encontrada["suporte_midia"][
                "imagem_meio"
            ] = caminho_relativo_novo

            mapeamento_csv.append(
                {
                    "uuid_curto": uuid_curto,
                    "id_questao": q_id,
                    "ano": ano,
                    "caminho_original": str(caminho_origem),
                    "caminho_novo": caminho_relativo_novo,
                }
            )
            imagens_vinculadas += 1

    with open(CSV_MAPEAMENTO, "w", newline="", encoding="utf-8") as f_csv:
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

    with open(CONSOLIDADO_FILE, "w", encoding="utf-8") as f:
        json.dump(questoes, f, ensure_ascii=False, indent=2)

    # Grava no histórico
    registro["imagens_vinculadas"] = True
    salvar_historico(historico)

    print(
        f"   └─ ✅ {imagens_vinculadas} imagem(ns) vinculada(s) e registradas no histórico!"
    )