import io
import json
import os
import re
import time
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
import fitz  # PyMuPDF
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

ARQUIVO_HISTORICO = Path("historico.json")
BASE_DIR = Path("./provas_vunesp")
CONSOLIDADO_FILE = Path("./questoes_consolidado.json")


# ---------------------------------------------------------------------------
# Exceção Personalizada para o Gerenciador de Cotas
# ---------------------------------------------------------------------------
class CotaEsgotadaException(Exception):
    """Exceção lançada quando todas as chaves do Gemini no .env atingem o limite diário."""
    pass


# ---------------------------------------------------------------------------
# Schemas Pydantic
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
    questoes_compartilhadas: List[int] = Field(default_factory=list)  # ⚡ Otimização de Tokens
    suporte_midia: SuporteMidiaInfo
    enunciado_inicio: Optional[str] = Field(default=None)
    enunciado_fim: Optional[str] = Field(default=None)
    alternativas: List[AlternativaInfo]


class ResultadoProvas(BaseModel):
    questoes: List[Questao]


# ---------------------------------------------------------------------------
# Gerenciador de Chaves Gemini
# ---------------------------------------------------------------------------
class GerenciadorDeChavesGemini:

    def __init__(self):
        self.chaves = []
        for key in sorted(os.environ.keys()):
            if key.startswith("GEMINI_API_KEY"):
                val = os.getenv(key, "").strip().strip('"\'')
                if val:
                    self.chaves.append(
                        {"nome": key, "key": val, "esgotada": False}
                    )

        if not self.chaves:
            raise ValueError(
                "Nenhuma GEMINI_API_KEY encontrada no arquivo .env!"
            )

        self.indice_atual = 0

    def obter_cliente(self):
        tentativas = 0
        while tentativas < len(self.chaves):
            chave_info = self.chaves[self.indice_atual]
            if not chave_info["esgotada"]:
                return genai.Client(
                    api_key=chave_info["key"]
                ), chave_info["nome"]

            self.indice_atual = (self.indice_atual + 1) % len(self.chaves)
            tentativas += 1

        return None, None

    def marcar_como_esgotada(self):
        chave_atual = self.chaves[self.indice_atual]
        chave_atual["esgotada"] = True
        print(
            f"   🚫 Cota atingida para {chave_atual['nome']}. Desativando por hoje..."
        )

        self.indice_atual = (self.indice_atual + 1) % len(self.chaves)
        chaves_ativas = [c for c in self.chaves if not c["esgotada"]]

        if chaves_ativas:
            print(
                f"   🔄 Alternando para a próxima chave ativa no .env ({len(chaves_ativas)} restante(s))..."
            )
            return True
        return False


gerenciador_gemini = GerenciadorDeChavesGemini()


# ---------------------------------------------------------------------------
# Helpers de Arquivo e Histórico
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
    for registro in historico:
        if registro.get("nome") == caminho_relativo:
            if "gemini" in registro:
                del registro["gemini"]
            return registro

    novo_registro = {
        "nome": caminho_relativo,
        "questoes": False,
        "imagens": False,
        "imagens_vinculadas": False,
        "gabarito_vinculado": False,
    }
    historico.append(novo_registro)
    salvar_json_seguro(ARQUIVO_HISTORICO, historico)
    return novo_registro


def extrair_ano_caminho(caminho_str: str) -> int:
    anos = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_str)
    return int(anos[-1]) if anos else 2026


def extrair_metadados_do_caminho(caminho_pdf: Path, pasta_raiz: Path) -> dict:
    ano = extrair_ano_caminho(str(caminho_pdf)) or 2026
    banca = "VUNESP"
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


def chamar_gemini_com_retry(
    pdf_bytes: bytes, prompt_instrucoes: str, max_retries: int = 5
):
    arquivo_pdf = None
    client, nome_chave = gerenciador_gemini.obter_cliente()

    if not client:
        raise CotaEsgotadaException(
            "💥 Todas as chaves do Gemini estouraram a cota hoje!"
        )

    try:
        buffer_pdf = io.BytesIO(pdf_bytes)

        arquivo_pdf = client.files.upload(
            file=buffer_pdf,
            config=types.UploadFileConfig(
                mime_type="application/pdf",
                display_name="bloco_prova_vunesp.pdf",
            ),
        )

        for tentativa in range(1, max_retries + 1):
            try:
                response = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=[arquivo_pdf, prompt_instrucoes],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=ResultadoProvas,
                        temperature=0.1,
                    ),
                )
                return response

            except Exception as e:
                erro_str = str(e)

                if (
                    "401" in erro_str
                    or "UNAUTHENTICATED" in erro_str
                    or "403" in erro_str
                    or "ACCOUNT_STATE_INVALID" in erro_str
                ):
                    print(f"   [❌] A chave {nome_chave} está inválida ou foi desativada (401/403).")
                    if gerenciador_gemini.marcar_como_esgotada():
                        client, nome_chave = gerenciador_gemini.obter_cliente()
                        continue
                    else:
                        raise CotaEsgotadaException("💥 Nenhuma chave válida disponível no momento!")

                elif "429" in erro_str or "RESOURCE_EXHAUSTED" in erro_str:
                    print(f"   [⚠️] Cota da chave {nome_chave} atingida (429).")
                    if gerenciador_gemini.marcar_como_esgotada():
                        client, nome_chave = gerenciador_gemini.obter_cliente()
                        buffer_pdf.seek(0)
                        arquivo_pdf = client.files.upload(
                            file=buffer_pdf,
                            config=types.UploadFileConfig(
                                mime_type="application/pdf",
                                display_name="bloco_prova_vunesp.pdf",
                            ),
                        )
                        continue
                    else:
                        raise CotaEsgotadaException("💥 Todas as chaves do Gemini estouraram a cota hoje!")

                elif "503" in erro_str or "UNAVAILABLE" in erro_str:
                    tempo_espera = 5 * (2 ** (tentativa - 1))
                    print(f"   [⚠️] Servidor 503 Ocupado. Tentativa {tentativa}/{max_retries}. Aguardando {tempo_espera}s...")
                    time.sleep(tempo_espera)
                else:
                    raise e
    finally:
        if arquivo_pdf and client:
            try:
                client.files.delete(name=arquivo_pdf.name)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Função Principal (Processa 1 Prova Fatiada)
# ---------------------------------------------------------------------------
def processar_prova_individual(pdf_path: Path) -> list:
    pdf_path = Path(pdf_path)

    try:
        caminho_relativo = pdf_path.relative_to(BASE_DIR).as_posix()
    except ValueError:
        caminho_relativo = pdf_path.as_posix()

    historico = carregar_json_seguro(ARQUIVO_HISTORICO, [])
    registro = obter_ou_cadastrar_prova(caminho_relativo, historico)

    if registro.get("questoes") is True:
        print(f"   ⏩ [Etapa 1/4] Pulando extração para '{caminho_relativo}' (já processado).")
        return []

    try:
        doc = fitz.open(pdf_path)
        total_paginas = len(doc)
        if total_paginas == 0:
            print(f"   ⚠️ PDF sem páginas: '{caminho_relativo}'. Ignorando...")
            registro["questoes"] = True
            salvar_json_seguro(ARQUIVO_HISTORICO, historico)
            return []
    except Exception as e:
        print(f"   ❌ Arquivo PDF ilegível '{caminho_relativo}': {e}. Ignorando...")
        registro["questoes"] = True
        salvar_json_seguro(ARQUIVO_HISTORICO, historico)
        return []

    metadados = extrair_metadados_do_caminho(pdf_path, BASE_DIR)
    print(f"   🤖 [Etapa 1/4] Extraindo questões com Gemini: {pdf_path.name}")
    print(f"      └─ {metadados['banca']} | {metadados['ano']} | {metadados['orgao']} | {metadados['cargo']}")

    prompt_instrucoes = """
    You are an expert in OCR, transcription, and data structuring for public examination test papers (concursos públicos).
    Your main task is to extract ALL questions from the attached PDF document, preserving the text, formatting, and mathematical expressions with ABSOLUTE ACCURACY.

    ========================================================================
    CRITICAL RULE 1 - MATHEMATICAL EXPRESSIONS & FORMULAS (LATEX)
    ========================================================================
    1. EXTREMELY IMPORTANT: All mathematical expressions, equations, fractions, powers, roots, variables, and math symbols MUST be transcribed using standard LaTeX syntax wrapped in single dollar signs ($) for inline math or double dollar signs ($$) for display math.

    ========================================================================
    CRITICAL RULE 2 - HIGHLIGHTED AND BOLD WORDS (MARKDOWN)
    ========================================================================
    2. Whenever you encounter any word, expression, pronoun, or phrase that is in BOLD or VISUALLY HIGHLIGHTED in the original PDF, YOU MUST WRAP IT WITH DOUBLE ASTERISKS `**`.

    ========================================================================
    ADDITIONAL STRUCTURAL RULES:
    ========================================================================
    3. QUESTION STEM (ENUNCIADO): If there are no images before or after the question stem, place the entire question text inside `enunciado_fim` and set `enunciado_inicio` as null.
    4. ASSOCIATED TEXT: Transcribe full reading passages/texts that precede question blocks into `texto_associado`. Preserve paragraphs and bold words.
    5. TAXONOMY: Accurately categorize the discipline, block, and specific topic.
    6. METADATA: Always set `aplicacao` as "REG".

    ========================================================================
    CRITICAL RULE 3 - SHARED CONTEXTS (TEXTS/COMICS)
    ========================================================================
    7. When encountering instructions like "Leia o texto/tira para responder às questões 03 a 09" or "questões 01 e 02":
       - Transcribe the passage/text into `texto_associado` ONLY for the FIRST question in that range (e.g., Q03).
       - For ALL questions in that range (e.g., Q03, Q04, Q05, Q06, Q07, Q08, Q09), YOU MUST populate the array `questoes_compartilhadas` with the exact list of integers representing those questions (e.g., [3, 4, 5, 6, 7, 8, 9]).
       - For subsequent questions in the range, leave `texto_associado` as null, but KEEP `questoes_compartilhadas` populated with the same array.
    """

    todas_questoes = []
    
    # Inicia da página 1 (pula a capa) se houver mais de 1 página
    inicio_paginas = 1 if total_paginas > 1 else 0
    tamanho_bloco = 3

    for i in range(inicio_paginas, total_paginas, tamanho_bloco):
        fim_paginas = min(i + tamanho_bloco - 1, total_paginas - 1)
        print(f"      🔄 Processando bloco de páginas {i+1} a {fim_paginas+1} de {total_paginas}...")

        novo_pdf = fitz.open()
        novo_pdf.insert_pdf(doc, from_page=i, to_page=fim_paginas)
        pdf_bytes = novo_pdf.write()
        novo_pdf.close()

        response = chamar_gemini_com_retry(pdf_bytes, prompt_instrucoes)

        if response and response.text:
            try:
                dados_dict = json.loads(response.text)
                questoes_bloco = dados_dict.get("questoes", [])
                todas_questoes.extend(questoes_bloco)
                print(f"         └─ Encontradas {len(questoes_bloco)} questões no bloco.")
            except Exception as e:
                print(f"         ❌ Erro ao decodificar JSON do bloco: {e}")

        time.sleep(3.5)

    doc.close()

    # ---------------------------------------------------------------------------
    # 🤖 AUTO-REPLICAÇÃO LOCAL DE TEXTOS COMPARTILHADOS (Python)
    # ---------------------------------------------------------------------------
    mapa_textos_compartilhados = {}

    # Passo 1: Mapeia o texto associado extraído para cada número de questão declarado na lista
    for q in todas_questoes:
        texto = q.get("texto_associado")
        vinculos = q.get("questoes_compartilhadas") or []
        
        if texto and vinculos:
            for num_q in vinculos:
                mapa_textos_compartilhados[num_q] = texto

    # Passo 2: Copia o texto para as questões do grupo que vieram com texto_associado nulo
    for q in todas_questoes:
        num_orig = q.get("prova", {}).get("numero_questao_original")
        if num_orig in mapa_textos_compartilhados and not q.get("texto_associado"):
            q["texto_associado"] = mapa_textos_compartilhados[num_orig]
            
        # Remove a chave temporária para manter a estrutura limpa
        if "questoes_compartilhadas" in q:
            del q["questoes_compartilhadas"]

    # ---------------------------------------------------------------------------
    # 🔗 CONSOLIDAÇÃO E ATUALIZAÇÃO DE IDs
    # ---------------------------------------------------------------------------
    questoes_consolidadas = carregar_json_seguro(CONSOLIDADO_FILE, [])
    mapa_questoes = {q["id"]: q for q in questoes_consolidadas if "id" in q}

    for q in todas_questoes:
        num_q = q["prova"]["numero_questao_original"]
        q["prova"]["banca"] = metadados["banca"]
        q["prova"]["ano"] = metadados["ano"]
        q["prova"]["orgao"] = metadados["orgao"]
        q["prova"]["cargo"] = metadados["cargo"]
        q["prova"]["aplicacao"] = "REG"

        q_id = gerar_id_unico(metadados, num_q)
        q["id"] = q_id

        if q_id in mapa_questoes:
            q_existente = mapa_questoes[q_id]
            if "suporte_midia" in q_existente:
                q["suporte_midia"] = q_existente["suporte_midia"]
            if "gabarito" in q_existente:
                q["gabarito"] = q_existente["gabarito"]

        mapa_questoes[q_id] = q

    novas_questoes_consolidadas = list(mapa_questoes.values())
    
    registro["questoes"] = True

    salvar_json_seguro(CONSOLIDADO_FILE, novas_questoes_consolidadas)
    salvar_json_seguro(ARQUIVO_HISTORICO, historico)

    print(f"   └─ ✅ Sucesso: {len(todas_questoes)} questões processadas (Total único no arquivo: {len(novas_questoes_consolidadas)}).")

    return todas_questoes