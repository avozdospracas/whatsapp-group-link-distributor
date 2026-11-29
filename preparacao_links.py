import time
import logging
from html.parser import HTMLParser
from urllib.request import Request, urlopen
from urllib.parse import urljoin

ESPERA_INICIAL = 30
ESPERA_PRIMEIRO = 15
ESPERA_DEMAIS = 1


class Metadados(HTMLParser):
    def __init__(self):
        super().__init__()
        self.imagem = None

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            dados = dict(attrs)
            if dados.get("property") == "og:image":
                self.imagem = dados.get("content")


def preparar_link(link):
    try:
        req = Request(link, headers={
            "User-Agent": "Mozilla/5.0"
        })

        with urlopen(req, timeout=15) as resposta:
            html = resposta.read(2097152).decode(
                "utf-8", errors="replace"
            )

        meta = Metadados()
        meta.feed(html)

        if meta.imagem:
            imagem = urljoin(link, meta.imagem)
            req = Request(imagem, headers={
                "User-Agent": "Mozilla/5.0"
            })

            with urlopen(req, timeout=15) as resposta:
                resposta.read(5242880)

            logging.info("Imagem da reportagem consultada.")
        else:
            logging.warning("Imagem da prévia não localizada.")

    except Exception as erro:
        logging.warning("Preparação do link: %s", erro)


def esperar(segundos, interromper=lambda: False):
    limite = time.monotonic() + segundos

    while time.monotonic() < limite:
        if interromper():
            return False

        time.sleep(min(1, max(0, limite - time.monotonic())))

    return not interromper()
