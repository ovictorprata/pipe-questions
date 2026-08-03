import glob
import io
import json
import os
import re  # Módulo para extrair o ano via expressão regular
import sys
import time
from dotenv import load_dotenv
import fitz  # PyMuPDF
from google import genai
from google.genai import types
from PIL import Image
import pydantic

load_dotenv()

# Captura o ano passado via linha de comando (ex: python 03_recortar_imagens_json.py 2026)
ANO_ALVO = (
    int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None
)

ARQUIVO_HISTORICO = "historico.json"


class FiguraDetectada(pydantic.BaseModel):
    tipo: str
    numero_questao: str
    ymin: int
    xmin: int
    ymax: int
    xmax: int


class AnalisePagina(pydantic.BaseModel):
    figuras: list[FiguraDetectada]


# --- GERENCIAMENTO DO HISTÓRICO JSON ---


def carregar_historico():
    if os.path.exists(ARQUIVO_HISTORICO):
        try:
            with open(ARQUIVO_HISTORICO, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"⚠️ Erro ao carregar {ARQUIVO_HISTORICO}: {e}")
            return []
    return []


def salvar_historico(historico):
    with open(ARQUIVO_HISTORICO, "w", encoding="utf-8") as f:
        json.dump(historico, f, ensure_ascii=False, indent=2)


def obter_ou_cadastrar_prova(identificador_pdf, historico):
    for registro in historico:
        if registro.get("nome") == identificador_pdf:
            return registro

    novo_registro = {
        "nome": identificador_pdf,
        "imagens": False,
        "questoes": False,
    }
    historico.append(novo_registro)
    salvar_historico(historico)
    return novo_registro


def extrair_ano(caminho_completo):
    """Procura por uma sequência de 4 dígitos que represente um ano no caminho.

    Retorna o ano como inteiro. Caso não encontre, retorna 0.
    """
    anos_encontrados = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_completo)
    if anos_encontrados:
        return int(anos_encontrados[-1])
    return 0


# 🚀 Adicionado filtro por ano
def buscar_todos_os_pdfs(pasta_raiz, ano_filtro=None):
    """Navega recursivamente por todas as pastas e subpastas encontrando
    arquivos PDF e ordena dos anos mais recentes para os mais antigos."""
    pdfs_encontrados = []
    for raiz, _, arquivos in os.walk(pasta_raiz):
        for arq in arquivos:
            if arq.lower().endswith(".pdf") and "prova" in arq.lower():
                caminho_completo = os.path.join(raiz, arq)
                ano_pdf = extrair_ano(caminho_completo)

                # Se o filtro de ano estiver ativo, pula outros anos
                if ano_filtro and ano_pdf != 0 and ano_pdf != ano_filtro:
                    continue

                pdfs_encontrados.append(caminho_completo)

    pdfs_encontrados.sort(key=extrair_ano, reverse=True)
    return pdfs_encontrados


# --- EXTRAÇÃO RECURSIVA COM GEMINI 3.5 FLASH LITE ---


def extrair_figuras_recursivo(pasta_raiz_provas):
    client = genai.Client()

    # 🔍 Busca e filtra os PDFs conforme o ANO_ALVO
    arquivos_pdf = buscar_todos_os_pdfs(
        pasta_raiz_provas, ano_filtro=ANO_ALVO
    )

    filtro_info = f" (Ano filtrado: {ANO_ALVO})" if ANO_ALVO else ""

    if not arquivos_pdf:
        print(
            f"❌ Nenhum arquivo PDF de prova encontrado em: {pasta_raiz_provas}{filtro_info}"
        )
        return

    historico = carregar_historico()
    print(
        f"🔎 Encontrados {len(arquivos_pdf)} arquivo(s) de prova em subpastas{filtro_info}.\n"
    )

    for caminho_pdf in arquivos_pdf:
        caminho_relativo = os.path.relpath(
            caminho_pdf, pasta_raiz_provas
        ).replace("\\", "/")

        registro = obter_ou_cadastrar_prova(caminho_relativo, historico)

        if registro.get("imagens") is True:
            print(f"⏩ Pulando '{caminho_relativo}' (imagens já são true).")
            continue

        # 📁 Define a pasta /imagens DENTRO do diretório de onde o PDF está
        pasta_diretorio_pdf = os.path.dirname(caminho_pdf)
        pasta_destino_imagens = os.path.join(pasta_diretorio_pdf, "imagens")

        if not os.path.exists(pasta_destino_imagens):
            os.makedirs(pasta_destino_imagens)

        ano_detectado = extrair_ano(caminho_pdf)
        info_ano = f" [Ano: {ano_detectado}]" if ano_detectado > 0 else ""
        print(f"📂 Processando{info_ano}: {caminho_relativo}")

        doc = fitz.open(caminho_pdf)
        PAGINA_INICIAL = 2

        if len(doc) <= PAGINA_INICIAL:
            print(f"   ⚠️ PDF possui apenas {len(doc)} páginas. Ignorando...\n")
            continue

        qtd_total_figuras = 0

        for idx_pagina in range(PAGINA_INICIAL, len(doc)):
            num_pagina = idx_pagina + 1
            page = doc[idx_pagina]

            tem_imagens = len(page.get_images()) > 0
            tem_desenhos = len(page.get_drawings()) > 30

            if not (tem_imagens or tem_desenhos):
                print(
                    f"   ⏩ Página {num_pagina} pulada localmente (apenas texto)."
                )
                continue

            print(
                f"   🤖 Analisando página {num_pagina}/{len(doc)} com Gemini..."
            )

            pix_full = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0))
            img_bytes = pix_full.tobytes("png")
            imagem_pil = Image.open(io.BytesIO(img_bytes))

            prompt = """
            Analyze this exam page and identify all significant visual figures such as charts, tables, comic strips (charges), diagrams, or geometric schemas.
            
            CRITICAL INSTRUCTIONS FOR BOUNDING BOXES:
            1. TIGHT FIT: The bounding box MUST perfectly enclose the visual element and nothing else.
            2. EXCLUDE QUESTION TEXT: Strictly EXCLUDE all question text, instructions (e.g., "Leia a charge a seguir", "Assinale a alternativa", "Qual é o volume..."), question numbers (e.g., "10.", "21."), and multiple-choice options. Do NOT include the paragraphs surrounding the figure.
            3. INCLUDE CAPTIONS: You MUST INCLUDE the source, caption, or legend if it appears immediately below or above the figure in small text (e.g., "(Machado, M.G...)", "(Nani. Disponível em...)").
            
            For each figure, identify the corresponding question number (e.g., '10', '21', '27'). If no question number is associated, output '00'.
            Return the bounding box coordinates using the 0 to 1000 normalized scale.
            """

            try:
                resposta = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=[prompt, imagem_pil],
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=AnalisePagina,
                        temperature=0.1,
                    ),
                )

                time.sleep(6)

                if not resposta.parsed or not resposta.parsed.figuras:
                    print(f"      └─ Nenhuma figura detectada.")
                    continue

                dados_pagina = resposta.parsed
                largura_pdf = page.rect.width
                altura_pdf = page.rect.height

                for idx, fig in enumerate(dados_pagina.figuras):
                    x0 = (fig.xmin / 1000.0) * largura_pdf
                    y0 = (fig.ymin / 1000.0) * altura_pdf
                    x1 = (fig.xmax / 1000.0) * largura_pdf
                    y1 = (fig.ymax / 1000.0) * altura_pdf

                    caixa_corte = fitz.Rect(x0, y0, x1, y1).intersect(page.rect)

                    if caixa_corte.width < 10 or caixa_corte.height < 10:
                        continue

                    zoom = 300 / 72
                    mat = fitz.Matrix(zoom, zoom)
                    pix_recorte = page.get_pixmap(matrix=mat, clip=caixa_corte)

                    num_q = (
                        str(fig.numero_questao)
                        .strip()
                        .replace("Questão", "")
                        .replace("questao", "")
                        .replace(".", "")
                        .strip()
                    )
                    if not num_q:
                        num_q = "00"

                    tipo_formatado = fig.tipo.lower().strip().replace(" ", "_")

                    nome_arquivo = f"q{num_q}_{tipo_formatado}_{idx + 1}.png"
                    caminho_salvar = os.path.join(
                        pasta_destino_imagens, nome_arquivo
                    )

                    pix_recorte.save(caminho_salvar)
                    qtd_total_figuras += 1
                    print(
                        f"      └─ ✂️ {tipo_formatado.capitalize()} da Questão {num_q} salva em: {caminho_salvar}"
                    )

            except Exception as e:
                print(f"      ❌ Erro na página {num_pagina}: {e}")
                if "429" in str(e):
                    print(
                        "      ⏳ Cota temporária excedida. Aguardando 30 segundos..."
                    )
                    time.sleep(30)

        registro["imagens"] = True
        salvar_historico(historico)
        print(
            f"   └─ ✅ Concluído! {qtd_total_figuras} figuras salvas na pasta 'imagens'.\n"
        )


if __name__ == "__main__":
    PASTA_RAIZ_PROVAS = "./provas_vunesp"

    extrair_figuras_recursivo(PASTA_RAIZ_PROVAS)