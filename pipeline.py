from prefect import task, flow
import subprocess
import sys

# @task
# def gerar_gabarito():
#     subprocess.run([sys.executable, "01_gerar_gabarito.py"], check=True)

@task
def processar_questoes():
    subprocess.run([sys.executable, "02_extrai_questoes_json.py"], check=True)


@task
def recortar_imagens_json():
    subprocess.run([sys.executable, "03_recortar_imagens.py"], check=True)

@task
def add_path_imagens():
    subprocess.run([sys.executable, "04_adicionar_path_imagens_json.py"], check=True)

@flow(name="Pipeline de Provas")
def pipeline_provas():
    # gerar_gabarito()
    processar_questoes()
    recortar_imagens_json()
    add_path_imagens()

if __name__ == "__main__":
    pipeline_provas()