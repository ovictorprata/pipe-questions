from datetime import datetime
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import List, Optional
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# Carrega a GEMINI_API_KEY do arquivo .env
load_dotenv()

# Captura o ano passado via linha de comando (ex: python 02_processar_questoes.py 2026)
ANO_ALVO = (
    int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
)

ARQUIVO_HISTORICO = Path("historico.json")
BASE_DIR = Path("./provas_vunesp")
CONSOLIDADO_FILE = Path("./questoes_consolidado.json")


# ---------------------------------------------------------------------------
# 1. Schemas de Dados (Pydantic)
# ---------------------------------------------------------------------------
class ProvaInfo(BaseModel):
    codigo_prova: Optional[str] = Field(default=None)
    banca: Optional[str] = Field(default="VUNESP")
    orgao: Optional[str] = Field(default=None)
    cargo: Optional[str] = Field(default=None)
    ano: Optional[int] = Field(default=None)
    aplicacao: str = Field(default="REG")
    numero_questao_original: int


class TaxonomiaInfo(BaseModel):
    disciplina: str
    bloco: str
    topico: str


class SuporteMidiaInfo(BaseModel):
    imagem_inicio: Optional[str] = Field(default=None)
    imagem_meio: Optional[str] = Field(default=None)
    imagem_fim: Optional[str] = Field(default=None)
    layout_imagem: Optional[str] = Field(default=None)


class AlternativaInfo(BaseModel):
    chave: str
    texto: str
    imagem: Optional[str] = Field(default=None)


class Questao(BaseModel):
    id: Optional[str] = Field(default=None)
    prova: ProvaInfo
    taxonomia: TaxonomiaInfo
    texto_associado: Optional[str] = Field(default=None)
    suporte_midia: SuporteMidiaInfo
    enunciado_inicio: Optional[str] = Field(default=None)
    enunciado_fim: Optional[str] = Field(default=None)
    alternativas: List[AlternativaInfo]


class ResultadoProvas(BaseModel):
    questoes: List[Questao]


# ---------------------------------------------------------------------------
# 2. Gerenciamento do Historico.json e Auxiliares
# ---------------------------------------------------------------------------
def carregar_json_seguro(caminho_json: Path, valor_padrao):
    if caminho_json.exists():
        try:
            with open(caminho_json, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return valor_padrao
    return valor_padrao


def salvar_json_seguro(caminho_json: Path, dados):
    with open(caminho_json, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)


def obter_ou_cadastrar_prova(caminho_relativo: str, historico: list) -> dict:
    """Busca no historico.json pelo caminho relativo ou cadastra se não existir."""
    for registro in historico:
        if registro.get("nome") == caminho_relativo:
            return registro

    novo_registro = {
        "nome": caminho_relativo,
        "gemini": False,
        "questoes": False,
    }
    historico.append(novo_registro)
    salvar_json_seguro(ARQUIVO_HISTORICO, historico)
    return novo_registro


def extrair_ano_caminho(caminho_str: str) -> int:
    """Extrai ano de 4 dígitos do caminho."""
    anos = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_str)
    return int(anos[-1]) if anos else 0


# 🚀 ALTERAÇÃO 1: Adicionado parâmetro ano_filtro para buscar apenas o ano desejado
def buscar_todos_os_pdfs(
    pasta_raiz: Path, ano_filtro: Optional[int] = None
) -> list[Path]:
    """Varre todas as pastas e ordena do ano mais recente ao mais antigo."""
    pdfs_encontrados = []
    for raiz, _, arquivos in os.walk(pasta_raiz):
        for arq in arquivos:
            if arq.lower().endswith(".pdf") and "prova" in arq.lower():
                caminho_pdf = Path(raiz) / arq
                ano_pdf = extrair_ano_caminho(str(caminho_pdf))

                # Se um ano específico foi passado, ignora arquivos de outros anos
                if ano_filtro and ano_pdf != 0 and ano_pdf != ano_filtro:
                    continue

                pdfs_encontrados.append(caminho_pdf)

    pdfs_encontrados.sort(
        key=lambda p: extrair_ano_caminho(str(p)), reverse=True
    )
    return pdfs_encontrados


def extrair_metadados_do_caminho(caminho_pdf: Path, pasta_raiz: Path) -> dict:
    """Metadados baseados no caminho da pasta e nome do arquivo."""
    caminho_rel = caminho_pdf.relative_to(pasta_raiz)
    partes = caminho_rel.parts

    ano = extrair_ano_caminho(str(caminho_pdf)) or 2026
    banca = "VUNESP"

    # Caso a pasta pai seja o nome do concurso/órgão/cargo
    nome_pasta_pai = caminho_pdf.parent.name

    if " - " in nome_pasta_pai:
        sub_partes = nome_pasta_pai.split(" - ")
        orgao = sub_partes[0].strip()
        cargo = " - ".join(sub_partes[1:]).strip()
    else:
        orgao = nome_pasta_pai
        cargo = "Geral"

    return {"banca": banca, "ano": ano, "orgao": orgao, "cargo": cargo}


def gerar_id_unico(metadados: dict, num_questao: int) -> str:
    def limpar(txt: str) -> str:
        if not txt:
            return ""
        txt_limpo = re.sub(r"[^\w\s]", "", txt.upper())
        return re.sub(r"\s+", "_", txt_limpo.strip())

    banca_str = limpar(metadados.get("banca", "VUNESP"))
    ano_str = str(metadados.get("ano", "2026"))
    orgao_str = limpar(metadados.get("orgao", "ORGAO"))
    cargo_str = limpar(metadados.get("cargo", "CARGO"))

    return f"{banca_str}_{ano_str}_{orgao_str}_{cargo_str}_Q{num_questao:02d}"


# ---------------------------------------------------------------------------
# 3. Lógica do Lote com Historico.json
# ---------------------------------------------------------------------------
def processar_lote_provas():
    if not BASE_DIR.exists():
        print(f"Erro: O diretório '{BASE_DIR}' não existe!")
        return

    # 🚀 ALTERAÇÃO 2: Passa o ANO_ALVO na busca dos PDFs
    arquivos_pdf = buscar_todos_os_pdfs(BASE_DIR, ano_filtro=ANO_ALVO)

    filtro_info = f" (Ano filtrado: {ANO_ALVO})" if ANO_ALVO else ""

    if not arquivos_pdf:
        print(
            f"Nenhum arquivo PDF de prova encontrado em '{BASE_DIR}'{filtro_info}."
        )
        return

    historico = carregar_json_seguro(ARQUIVO_HISTORICO, [])
    questoes_consolidadas = carregar_json_seguro(CONSOLIDADO_FILE, [])

    print(f"Total de PDFs encontrados{filtro_info}: {len(arquivos_pdf)}")

    api_key_raw = os.getenv("GEMINI_API_KEY", "")
    if not api_key_raw:
        raise ValueError("GEMINI_API_KEY não configurada no arquivo .env!")

    api_key_clean = api_key_raw.strip().strip('"').strip("'")
    client = genai.Client(api_key=api_key_clean)

    prompt_instrucoes = """
    You are an expert in OCR, transcription, and data structuring for public examination test papers (concursos públicos).
    Your main task is to extract ALL questions from the attached PDF document, preserving the text, formatting, and mathematical expressions with ABSOLUTE ACCURACY.

    ========================================================================
    CRITICAL RULE 1 - MATHEMATICAL EXPRESSIONS & FORMULAS (LATEX)
    ========================================================================
    1. EXTREMELY IMPORTANT: All mathematical expressions, equations, fractions, powers, roots, variables, and math symbols MUST be transcribed using standard LaTeX syntax wrapped in single dollar signs ($) for inline math or double dollar signs ($$) for display math.

    Examples of mandatory application:
    - Fractions & Exponents: Transcribe x^2/3 or complex fractions as `$x^{2/3}$` or `$\\frac{x^2}{3}$`.
    - Radicals/Roots: Transcribe square or cube roots as `$\\sqrt{x}$` or `$\\sqrt[3]{x}$`.
    - Operators: Use `$\\cdot$` or `$\\times$` for multiplication, and `$\\div$` for division.
    - Inline Equations: "Given that $f(x) = 2x^2 + 3x - 5$, calculate..."
    - Math inside Alternatives: (A) `$1/2$`, (B) `$\\sqrt{2}$`, (C) `$x^2 - 4 = 0$`.

    ========================================================================
    CRITICAL RULE 2 - HIGHLIGHTED AND BOLD WORDS (MARKDOWN)
    ========================================================================
    2. Whenever you encounter any word, expression, pronoun, or phrase that is in BOLD or VISUALLY HIGHLIGHTED in the original PDF (whether in supporting text, question stems, or options), YOU MUST WRAP IT WITH DOUBLE ASTERISKS `**`.

    Examples:
    - If the PDF shows: "...está empregado o termo só..." (where "só" is bold), transcribe as: "...está empregado o termo **só**..."
    - If alternatives contain bold words, wrap them individually: "(A) **às** ... **a**".

    ========================================================================
    ADDITIONAL STRUCTURAL RULES:
    ========================================================================
    3. QUESTION STEM (ENUNCIADO): If there are no images before or after the question stem, place the entire question text inside `enunciado_fim` and set `enunciado_inicio` as null.
    4. ASSOCIATED TEXT: Transcribe full reading passages/texts that precede question blocks into `texto_associado`. Preserve paragraphs and bold words.
    5. TAXONOMY: Accurately categorize the discipline (e.g., Mathematics, Logical Reasoning, Portuguese), block, and specific topic for each question.
    6. METADATA: Always set `aplicacao` as "REG".
    """

    for idx, pdf_path in enumerate(arquivos_pdf, start=1):
        caminho_relativo = pdf_path.relative_to(BASE_DIR).as_posix()
        registro = obter_ou_cadastrar_prova(caminho_relativo, historico)

        # CHECAGEM DO HISTÓRICO: Se a chave 'questoes' for True, PULA!
        if registro.get("questoes") is True:
            print(
                f"[{idx}/{len(arquivos_pdf)}] ⏩ Pulando '{caminho_relativo}' (questoes já é true)."
            )
            continue

        ano_det = extrair_ano_caminho(str(pdf_path))
        info_ano = f" [Ano: {ano_det}]" if ano_det > 0 else ""
        print(f"\n==================================================")
        print(
            f"[{idx}/{len(arquivos_pdf)}] Processando{info_ano}: {caminho_relativo}"
        )

        metadados = extrair_metadados_do_caminho(pdf_path, BASE_DIR)
        print(
            f"   -> Banca: {metadados['banca']} | Ano: {metadados['ano']} | Órgão: {metadados['orgao']} | Cargo: {metadados['cargo']}"
        )
        print(f"==================================================")

        try:
            with open(pdf_path, "rb") as f:
                conteudo_pdf = f.read()

            buffer_pdf = io.BytesIO(conteudo_pdf)

            arquivo_pdf = client.files.upload(
                file=buffer_pdf,
                config=types.UploadFileConfig(
                    mime_type="application/pdf",
                    display_name="prova_vunesp_temp.pdf",
                ),
            )

            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=[arquivo_pdf, prompt_instrucoes],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ResultadoProvas,
                    temperature=0.1,
                ),
            )

            client.files.delete(name=arquivo_pdf.name)

            dados_dict = json.loads(response.text)
            questoes_prova = dados_dict.get("questoes", [])

            for q in questoes_prova:
                num_q = q["prova"]["numero_questao_original"]
                q["prova"]["banca"] = metadados["banca"]
                q["prova"]["ano"] = metadados["ano"]
                q["prova"]["orgao"] = metadados["orgao"]
                q["prova"]["cargo"] = metadados["cargo"]
                q["prova"]["aplicacao"] = "REG"

                q["id"] = gerar_id_unico(metadados, num_q)

            # Gravação e atualização do estado
            questoes_consolidadas.extend(questoes_prova)

            # ✅ ATUALIZA APENAS 'questoes' PARA TRUE NO HISTÓRICO
            registro["questoes"] = True

            # Salva os dois JSONs imediatamente (Checkpoint)
            salvar_json_seguro(CONSOLIDADO_FILE, questoes_consolidadas)
            salvar_json_seguro(ARQUIVO_HISTORICO, historico)

            print(
                f"[+] Sucesso: {len(questoes_prova)} questões salvas no checkpoint."
            )

        except Exception as e:
            print(f"[!] Erro ao processar '{caminho_relativo}': {e}")
            if "429" in str(e):
                print("⏳ Cota do Gemini excedida. Aguardando 30 segundos...")
                time.sleep(30)

        if idx < len(arquivos_pdf):
            time.sleep(6)  # Pausa de segurança para respeitar a cota de RPM

    print(f"\n==================================================")
    print(f"[OK] PROCESSO FINALIZADO PARA O ANO: {ANO_ALVO or 'TODOS'}")
    print(
        f"Total de questões gravadas no arquivo final: {len(questoes_consolidadas)}"
    )


if __name__ == "__main__":
    processar_lote_provas()