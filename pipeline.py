from prefect import task, flow
import subprocess
import sys

# @task
# def gerar_gabarito():
#     subprocess.run([sys.executable, "01_gerar_gabarito.py"], check=True)

@task
def processar_questoes():
    subprocess.run([sys.executable, "02_processar_questoes.py"], check=True)


@task
def recortar_imagens_json():
    subprocess.run([sys.executable, "03_recortar_imagens_json.py"], check=True)

@flow(name="Pipeline de Provas")
def pipeline_provas():
    # gerar_gabarito()
    processar_questoes()
    recortar_imagens_json()

if __name__ == "__main__":
    pipeline_provas()