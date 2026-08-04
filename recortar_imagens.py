import io
import json
import os
import time
from pathlib import Path

from dotenv import load_dotenv
import fitz  # PyMuPDF
from google import genai
from google.genai import types
from PIL import Image
import pydantic

load_dotenv()

ARQUIVO_HISTORICO = Path("historico.json")
PASTA_RAIZ_PROVAS = Path("./provas_vunesp")


# ---------------------------------------------------------------------------
# Schemas Pydantic
# ---------------------------------------------------------------------------
class FiguraDetectada(pydantic.BaseModel):
    tipo: str
    numero_questao: str
    ymin: int
    xmin: int
    ymax: int
    xmax: int


class AnalisePagina(pydantic.BaseModel):
    figuras: list[FiguraDetectada]


# ---------------------------------------------------------------------------
# Gerenciador de Chaves para Imagens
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
            f"   🚫 Cota atingida para {chave_atual['nome']} na Etapa de Imagens. Alternando..."
        )

        self.indice_atual = (self.indice_atual + 1) % len(self.chaves)
        chaves_ativas = [c for c in self.chaves if not c["esgotada"]]

        if chaves_ativas:
            return True
        return False


gerenciador_gemini_imagens = GerenciadorDeChavesGemini()


# ---------------------------------------------------------------------------
# Helpers de Histórico
# ---------------------------------------------------------------------------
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


def obter_ou_cadastrar_prova(identificador_pdf, historico):
    for registro in historico:
        if registro.get("nome") == identificador_pdf:
            if "gemini" in registro:
                del registro["gemini"]
            return registro

    novo_registro = {
        "nome": identificador_pdf,
        "questoes": False,
        "imagens": False,
        "imagens_vinculadas": False,
        "gabarito_vinculado": False,
    }
    historico.append(novo_registro)
    salvar_historico(historico)
    return novo_registro


# ---------------------------------------------------------------------------
# Função Principal do Recorte
# ---------------------------------------------------------------------------
def recortar_imagens_prova_individual(caminho_pdf: Path):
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
    if registro.get("imagens") is True:
        print(
            f"   ⏩ [Etapa 2/4] Pulando recorte para '{caminho_relativo}' (já processado)."
        )
        return

    pasta_destino_imagens = caminho_pdf.parent / "imagens"
    pasta_destino_imagens.mkdir(parents=True, exist_ok=True)

    print(f"   ✂️ [Etapa 2/4] Recortando imagens com Visão do Gemini...")

    doc = fitz.open(caminho_pdf)
    PAGINA_INICIAL = 1

    if len(doc) <= PAGINA_INICIAL:
        registro["imagens"] = True
        salvar_historico(historico)
        return

    qtd_total_figuras = 0

    prompt = """
    Analyze this exam page and identify all significant visual figures such as charts, tables, comic strips (charges), diagrams, or geometric schemas.
    
    CRITICAL INSTRUCTIONS FOR BOUNDING BOXES:
    1. TIGHT FIT: The bounding box MUST perfectly enclose the visual element and nothing else.
    2. EXCLUDE QUESTION TEXT: Strictly EXCLUDE all question text, instructions, and choices.
    3. INCLUDE CAPTIONS: Include source, caption, or legend if present.
    
    For each figure, identify the corresponding question number (e.g., '10', '21'). If none, output '00'.
    Return coordinates using 0 to 1000 scale.
    """

    for idx_pagina in range(PAGINA_INICIAL, len(doc)):
        num_pagina = idx_pagina + 1
        page = doc[idx_pagina]

        tem_imagens = len(page.get_images()) > 0
        tem_desenhos = len(page.get_drawings()) > 30

        if not (tem_imagens or tem_desenhos):
            continue

        pix_full = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5))
        img_bytes = pix_full.tobytes("png")
        imagem_pil = Image.open(io.BytesIO(img_bytes))

        max_tentativas_pagina = 5

        for tentativa in range(1, max_tentativas_pagina + 1):
            client, nome_chave = gerenciador_gemini_imagens.obter_cliente()
            if not client:
                print(
                    "      💥 Todas as chaves do Gemini esgotaram para o recorte de imagens hoje."
                )
                break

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

                if resposta.parsed and resposta.parsed.figuras:
                    largura_pdf, altura_pdf = page.rect.width, page.rect.height

                    for idx, fig in enumerate(resposta.parsed.figuras):
                        x0 = (fig.xmin / 1000.0) * largura_pdf
                        y0 = (fig.ymin / 1000.0) * altura_pdf
                        x1 = (fig.xmax / 1000.0) * largura_pdf
                        y1 = (fig.ymax / 1000.0) * altura_pdf

                        caixa_corte = fitz.Rect(x0, y0, x1, y1).intersect(
                            page.rect
                        )

                        if caixa_corte.width < 10 or caixa_corte.height < 10:
                            continue

                        pix_recorte = page.get_pixmap(
                            matrix=fitz.Matrix(300 / 72, 300 / 72),
                            clip=caixa_corte,
                        )

                        num_q = (
                            str(fig.numero_questao)
                            .strip()
                            .replace("Questão", "")
                            .replace("questao", "")
                            .replace(".", "")
                            .strip()
                        ) or "00"

                        tipo_fmt = (
                            fig.tipo.lower().strip().replace(" ", "_")
                        )
                        nome_arquivo = f"q{num_q}_{tipo_fmt}_{idx + 1}.png"

                        pix_recorte.save(
                            str(pasta_destino_imagens / nome_arquivo)
                        )
                        qtd_total_figuras += 1

                time.sleep(2.5)  # Pausa entre requisições visuais
                break

            except Exception as e:
                erro_str = str(e)
                if "429" in erro_str or "RESOURCE_EXHAUSTED" in erro_str:
                    gerenciador_gemini_imagens.marcar_como_esgotada()
                    continue
                elif "503" in erro_str or "UNAVAILABLE" in erro_str:
                    tempo_espera = 5 * (2 ** (tentativa - 1))
                    print(
                        f"      ⚠️ Servidor Ocupado (503) na página {num_pagina}. Aguardando {tempo_espera}s..."
                    )
                    time.sleep(tempo_espera)
                else:
                    print(
                        f"      └─ ❌ Erro na página {num_pagina}: {e}"
                    )
                    break

    registro["imagens"] = True
    salvar_historico(historico)
    print(
        f"   └─ ✅ Concluído: {qtd_total_figuras} imagem(ns) recortada(s) com sucesso."
    )