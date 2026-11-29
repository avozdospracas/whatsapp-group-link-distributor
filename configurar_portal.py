from pathlib import Path
from urllib.parse import urlsplit
import re

BASE = Path(__file__).resolve().parent


def solicitar_url(mensagem):
    while True:
        valor = input(mensagem).strip().rstrip("/")
        url = urlsplit(valor)

        if url.scheme == "https" and url.hostname:
            return valor

        print("Informe um endereco HTTPS valido.")


def configurar():
    print("WhatsApp Group Link Distributor")
    print("Configuracao do portal de origem\n")

    site = solicitar_url("Endereco do portal: ")
    api = solicitar_url("Endereco da API Sanity: ")
    dominio = urlsplit(site).netloc

    arquivos = {
        "automacao.py": [
            (r'^API = ".*"$', f"API = {api!r}"),
            (r'^SITE = ".*"$', f"SITE = {site!r}")
        ],
        "manual.py": [
            (
                r"u\.netloc != '[^']+'",
                f"u.netloc != {dominio!r}"
            )
        ],
        "painel.py": [
            (
                r"materia\.link\.startsWith\('[^']+'\)",
                f"materia.link.startsWith('{site}/')"
            )
        ]
    }

    atualizados = {}

    for nome, regras in arquivos.items():
        caminho = BASE / nome
        codigo = caminho.read_text()

        for padrao, substituto in regras:
            codigo, quantidade = re.subn(
                padrao, lambda _: substituto,
                codigo, flags=re.MULTILINE
            )

            if quantidade != 1:
                raise RuntimeError(
                    f"Configuracao nao localizada: {nome}"
                )

        compile(codigo, nome, "exec")
        atualizados[caminho] = codigo

    for caminho, codigo in atualizados.items():
        caminho.write_text(codigo)
        print("Configurado:", caminho.name)

    print("\nConfiguracao concluida.")


if __name__ == "__main__":
    configurar()
