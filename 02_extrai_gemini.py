from datetime import datetime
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

# Carrega a GEMINI_API_KEY do arquivo .env
load_dotenv()

ARQUIVO_HISTORICO = Path("historico.json")
BASE_DIR = Path("./provas_vunesp")
CONSOLIDADO_FILE = Path("./questoes_consolidado.json")
PASTA_IMAGENS = Path("./imagens")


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
        "questoes": False
    }
    historico.append(novo_registro)
    salvar_json_seguro(ARQUIVO_HISTORICO, historico)
    return novo_registro


def extrair_ano_caminho(caminho_str: str) -> int:
    """Extrai ano de 4 dígitos do caminho."""
    anos = re.findall(r'\b(19\d{2}|20\d{2})\b', caminho_str)
    return int(anos[-1]) if anos else 0


def buscar_todos_os_pdfs(pasta_raiz: Path) -> list[Path]:
    """Varre todas as pastas e ordena do ano mais recente ao mais antigo."""
    pdfs_encontrados = []
    for raiz, _, arquivos in os.walk(pasta_raiz):
        for arq in arquivos:
            if arq.lower().endswith(".pdf") and "prova" in arq.lower():
                pdfs_encontrados.append(Path(raiz) / arq)

    pdfs_encontrados.sort(key=lambda p: extrair_ano_caminho(str(p)), reverse=True)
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

    return {
        "banca": banca,
        "ano": ano,
        "orgao": orgao,
        "cargo": cargo
    }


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


def recortar_e_salvar_imagem(pagina: fitz.Page, rect: fitz.Rect, caminho_saida: Path, zoom: float = 3.0):
    mat = fitz.Matrix(zoom, zoom)
    pix = pagina.get_pixmap(matrix=mat, clip=rect)
    pix.save(str(caminho_saida))


def processar_recortes_pdf(caminho_pdf: Path, questoes: List[dict], pasta_imagens: Path):
    doc = fitz.open(caminho_pdf)

    for q in questoes:
        num_q = q["prova"]["numero_questao_original"]
        id_unico = q["id"]
        midia = q.get("suporte_midia", {})

        pag_encontrada = None
        str_num_q = f"{num_q:02d}."

        for num_pag in range(2, len(doc)):
            page = doc[num_pag]
            if page.search_for(str_num_q) or page.search_for(f"{num_q}."):
                pag_encontrada = page
                break

        if not pag_encontrada and num_q == 1 and len(doc) >= 3:
            pag_encontrada = doc[2]

        if not pag_encontrada:
            continue

        for campo in ["imagem_inicio", "imagem_meio", "imagem_fim"]:
            val = midia.get(campo)
            if val and ("tem_imagem.png" in val or "imagens/" in val):
                nome_img = f"{id_unico}_{campo}.png"
                caminho_img_saida = pasta_imagens / nome_img

                if num_q == 1 and campo == "imagem_inicio":
                    rects_imagens = []
                    for img in pag_encontrada.get_images():
                        xref = img[0]
                        for bbox in pag_encontrada.get_image_rects(xref):
                            if bbox.width > 150 and bbox.height > 150:
                                rects_imagens.append(bbox)

                    if rects_imagens:
                        target_rect = rects_imagens[0]
                        target_rect.x0 = max(0, target_rect.x0 - 8)
                        target_rect.y0 = max(0, target_rect.y0 - 8)
                        target_rect.x1 = min(pag_encontrada.rect.width, target_rect.x1 + 8)
                        target_rect.y1 = min(pag_encontrada.rect.height, target_rect.y1 + 8)
                    else:
                        target_rect = fitz.Rect(30, 40, 300, 320)
                else:
                    target_rect = fitz.Rect(30, 50, pag_encontrada.rect.width / 2, 350)

                recortar_e_salvar_imagem(pag_encontrada, target_rect, caminho_img_saida)
                midia[campo] = f"imagens/{nome_img}"

    doc.close()


# ---------------------------------------------------------------------------
# 3. Lógica do Lote com Historico.json
# ---------------------------------------------------------------------------
def processar_lote_provas():
    PASTA_IMAGENS.mkdir(parents=True, exist_ok=True)

    if not BASE_DIR.exists():
        print(f"Erro: O diretório '{BASE_DIR}' não existe!")
        return

    arquivos_pdf = buscar_todos_os_pdfs(BASE_DIR)

    if not arquivos_pdf:
        print(f"Nenhum arquivo PDF de prova encontrado em '{BASE_DIR}'.")
        return

    historico = carregar_json_seguro(ARQUIVO_HISTORICO, [])
    questoes_consolidadas = carregar_json_seguro(CONSOLIDADO_FILE, [])

    print(f"Total de PDFs encontrados: {len(arquivos_pdf)}")

    api_key_raw = os.getenv("GEMINI_API_KEY", "")
    if not api_key_raw:
        raise ValueError("GEMINI_API_KEY não configurada no arquivo .env!")

    api_key_clean = api_key_raw.strip().strip('"').strip("'")
    client = genai.Client(api_key=api_key_clean)

    prompt_instrucoes = """
    Você é um especialista em OCR, transcrição e estruturação de provas de concursos públicos.
    Sua tarefa principal é extrair TODAS as questões do documento PDF anexado, preservando COM PRECISÃO ABSOLUTA as palavras em destaque.

    ========================================================================
    REGRA CRÍTICA - PALAVRAS EM DESTAQUE E NEGRITO (MARKDOWN)
    ========================================================================
    1. EXTREMAMENTE IMPORTANTE: Sempre que encontrar qualquer palavra, expressão, pronome, sílaba ou frase que esteja em NEGRITO ou DESTAQUE visual no PDF original (seja no texto associado, no enunciado principal ou nas opções de alternativas), VOCÊ DEVE OBRIGATORIAMENTE ENVOLVÊ-LA COM ASTERISCOS DUPLOS `**`.
    
    Exemplos de aplicação obrigatória:
    - Se no PDF estiver: "Léré, uma vila francesa... cujas ruas sinuosas..." (onde "cujas" está em negrito), transcrição: "Léré, uma vila francesa... **cujas** ruas sinuosas..."
    - Se no PDF estiver: "...está empregado o termo só..." (onde "só" está em negrito), transcrição: "...está empregado o termo **só**..."
    - Se nas alternativas de resposta houver pronomes ou termos em negrito, como em "às", "a", "à", envolva cada uma: "(A) **às** ... **a** ... **a** ... **às**".

    SE VOCÊ NÃO COLOCAR OS ASTERISCOS `**` NAS PALAVRAS EM NEGRITO, A QUESTÃO FICARÁ INCOMPREENSÍVEL. REVISE CADA QUESTÃO CUIDADOSAMENTE!

    ========================================================================
    DEMAIS REGRAS DE ESTRUTURA:
    ========================================================================
    2. ENUNCIADO: Se não houver imagens antes ou depois do enunciado, coloque o texto completo da pergunta em `enunciado_fim` e deixe `enunciado_inicio` como null.
    3. SUPORTE DE MÍDIA: Para questões com quadrinhos/tirinhas, gráficos, ilustrações ou esquemas visuais, marque o campo correspondente (ex: `imagem_inicio`) com o texto "tem_imagem.png". Se a própria alternativa for uma imagem, preencha o campo `imagem` da alternativa com "tem_imagem.png".
    4. TEXTO ASSOCIADO: Transcreva integralmente os textos de apoio/leitura que antecedem blocos de questões em `texto_associado`.
    5. TAXONOMIA: Classifique a disciplina, bloco e tópico gramatical/temático de cada questão com precisão.
    6. DADOS DA PROVA: Preencha `aplicacao` como "REG".
    """

    for idx, pdf_path in enumerate(arquivos_pdf, start=1):
        caminho_relativo = pdf_path.relative_to(BASE_DIR).as_posix()
        registro = obter_ou_cadastrar_prova(caminho_relativo, historico)

        # CHECAGEM DO HISTÓRICO: Se a chave 'questoes' for True, PULA!
        if registro.get("questoes") is True:
            print(f"[{idx}/{len(arquivos_pdf)}] ⏩ Pulando '{caminho_relativo}' (questoes já é true).")
            continue

        ano_det = extrair_ano_caminho(str(pdf_path))
        info_ano = f" [Ano: {ano_det}]" if ano_det > 0 else ""
        print(f"\n==================================================")
        print(f"[{idx}/{len(arquivos_pdf)}] Processando{info_ano}: {caminho_relativo}")
        
        metadados = extrair_metadados_do_caminho(pdf_path, BASE_DIR)
        print(f"   -> Banca: {metadados['banca']} | Ano: {metadados['ano']} | Órgão: {metadados['orgao']} | Cargo: {metadados['cargo']}")
        print(f"==================================================")

        try:
            with open(pdf_path, "rb") as f:
                conteudo_pdf = f.read()

            buffer_pdf = io.BytesIO(conteudo_pdf)

            arquivo_pdf = client.files.upload(
                file=buffer_pdf,
                config=types.UploadFileConfig(
                    mime_type="application/pdf",
                    display_name="prova_vunesp_temp.pdf"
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

            processar_recortes_pdf(pdf_path, questoes_prova, PASTA_IMAGENS)

            # Gravação e atualização do estado
            questoes_consolidadas.extend(questoes_prova)
            
            # ✅ ATUALIZA APENAS 'questoes' PARA TRUE NO HISTÓRICO
            registro["questoes"] = True

            # Salva os dois JSONs imediatamente (Checkpoint)
            salvar_json_seguro(CONSOLIDADO_FILE, questoes_consolidadas)
            salvar_json_seguro(ARQUIVO_HISTORICO, historico)

            print(f"[+] Sucesso: {len(questoes_prova)} questões salvas no checkpoint.")

        except Exception as e:
            print(f"[!] Erro ao processar '{caminho_relativo}': {e}")
            if "429" in str(e):
                print("⏳ Cota do Gemini excedida. Aguardando 30 segundos...")
                time.sleep(30)

        if idx < len(arquivos_pdf):
            time.sleep(6)  # Pausa de segurança para respeitar a cota de RPM

    print(f"\n==================================================")
    print(f"[OK] PROCESSO FINALIZADO!")
    print(f"Total de questões gravadas no arquivo final: {len(questoes_consolidadas)}")


if __name__ == "__main__":
    processar_lote_provas()