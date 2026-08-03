from datetime import datetime
import json
import os
import re
import sys
from pypdf import PdfReader

BASE_DIR = "./provas_vunesp"
LOG_FILE = "erros_gabaritos.log"

# Captura o ano passado via linha de comando (ex: python 01_gerar_gabarito.py 2026)
ANO_ALVO = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else None


def extrair_ano_caminho(caminho_str: str) -> int:
    """Extrai ano de 4 dígitos do caminho da pasta ou arquivo."""
    anos = re.findall(r"\b(19\d{2}|20\d{2})\b", caminho_str)
    return int(anos[-1]) if anos else 0


def registrar_log(mensagem):
    """Escreve erros e alertas no arquivo de log com timestamp."""
    data_hora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linha_log = f"[{data_hora}] {mensagem}\n"

    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(linha_log)


def extrair_dados_gabarito(caminho_pdf):
    try:
        reader = PdfReader(caminho_pdf)
        texto_completo = ""

        for page in reader.pages:
            texto_pagina = page.extract_text()
            if texto_pagina:
                texto_completo += "\n" + texto_pagina

        if not texto_completo.strip():
            return None, "PDF vazio ou ilegível (pode ser imagem/OCR necessário)"

        # 1. Versão da Prova
        versao_match = re.search(
            r"vers[ãa]o\s*(\d+|[A-Z])", texto_completo, re.IGNORECASE
        )
        versao = (
            f"Versão {versao_match.group(1)}" if versao_match else "Única/Padrão"
        )

        # 2. Regex Tolerante
        padrao_questao = re.compile(
            r"\b(\d{1,3})\s*[-–—]?\s*([A-E]|N|ANULADA|ANULADO|X)\b",
            re.IGNORECASE,
        )

        matches = padrao_questao.findall(texto_completo)

        if not matches:
            return None, "Nenhum padrão de questão encontrado no texto"

        respostas = {}
        for num, resp in matches:
            num_int = str(int(num))
            resp_clean = resp.upper()

            if int(num_int) > 120:
                continue

            if resp_clean in ["N", "ANULADA", "ANULADO", "X"]:
                resp_clean = "N"

            respostas[num_int] = resp_clean

        respostas_ordenadas = dict(
            sorted(respostas.items(), key=lambda x: int(x[0]))
        )

        dados = {
            "versao": versao,
            "total_questoes": len(respostas_ordenadas),
            "respostas": respostas_ordenadas,
        }

        return dados, None

    except Exception as e:
        return None, f"Exceção ao ler PDF: {str(e)}"


def varrer_gabaritos_com_log():
    convertidos = 0
    ignorados = 0
    com_problema = 0

    filtro_info = f" (Filtrando apenas o ano: {ANO_ALVO})" if ANO_ALVO else ""
    print(f"Iniciando varredura de gabaritos{filtro_info}...\n")

    for raiz, _, arquivos in os.walk(BASE_DIR):
        # FILTRO DE ANO: Se ANO_ALVO foi passado, pula se o caminho não for do ano correspondente
        if ANO_ALVO:
            ano_caminho = extrair_ano_caminho(raiz)
            if ano_caminho != 0 and ano_caminho != ANO_ALVO:
                continue

        for arquivo in arquivos:
            if arquivo.lower().endswith("gabarito.pdf"):
                caminho_pdf = os.path.join(raiz, arquivo)
                caminho_json = os.path.join(raiz, "gabarito.json")

                # FILTRO: Pula arquivos já processados
                if os.path.exists(caminho_json):
                    ignorados += 1
                    continue

                dados, erro_msg = extrair_dados_gabarito(caminho_pdf)

                if dados and dados["respostas"]:
                    total = dados["total_questoes"]

                    # VALIDAÇÃO: Verifica se o total de questões termina em 0 (% 10 == 0)
                    if total % 10 != 0:
                        msg = f"ALERTA (Total Suspeito): '{caminho_pdf}' gerou {total} questões (não é múltiplo de 10)."
                        print(f"  [!] {msg}")
                        registrar_log(msg)
                        com_problema += 1

                    # Salva o arquivo JSON
                    with open(caminho_json, "w", encoding="utf-8") as f:
                        json.dump(dados, f, indent=4, ensure_ascii=False)

                    print(
                        f"  [OK] {os.path.basename(raiz)} -> {total} questões."
                    )
                    convertidos += 1
                else:
                    msg = f"ERRO (Falha de Extração): '{caminho_pdf}' - Razão: {erro_msg}"
                    print(f"  [X] {msg}")
                    registrar_log(msg)
                    com_problema += 1

    print("\n--- Resumo da Operação ---")
    print(f"Ano processado: {ANO_ALVO if ANO_ALVO else 'Todos'}")
    print(f"Novos gabaritos convertidos: {convertidos}")
    print(f"Gabaritos ignorados (já existiam): {ignorados}")
    print(f"Gabaritos com alertas/erros salvos no log: {com_problema}")
    print(f"Arquivo de Log: {os.path.abspath(LOG_FILE)}")


if __name__ == "__main__":
    varrer_gabaritos_com_log()