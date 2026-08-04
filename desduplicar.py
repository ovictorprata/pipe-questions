import json
from pathlib import Path

CONSOLIDADO_FILE = Path("./questoes_consolidado.json")

if CONSOLIDADO_FILE.exists():
    with open(CONSOLIDADO_FILE, "r", encoding="utf-8") as f:
        questoes = json.load(f)

    print(f"Total de questões ANTES da limpeza: {len(questoes)}")

    # Remove duplicatas baseando-se no ID da questão
    questoes_unicas = {}
    for q in questoes:
        q_id = q.get("id")
        if q_id:
            questoes_unicas[q_id] = q

    resultado_limpo = list(questoes_unicas.values())
    print(f"Total de questões DEPOIS da limpeza: {len(resultado_limpo)}")

    with open(CONSOLIDADO_FILE, "w", encoding="utf-8") as f:
        json.dump(resultado_limpo, f, ensure_ascii=False, indent=2)

    print("✨ Limpeza concluída com sucesso!")