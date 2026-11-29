import json
from pathlib import Path
from urllib.request import Request, urlopen

BASE = Path(__file__).resolve().parent
WAHA = "http://localhost:3001"


def chave_api():
    config = dict(
        linha.strip().split("=", 1)
        for linha in (BASE / "waha/.env").read_text().splitlines()
        if "=" in linha and not linha.strip().startswith("#")
    )
    return config["WAHA_API_KEY"].strip("'\"")


def consultar(rota, timeout=15):
    req = Request(
        WAHA + rota,
        headers={"X-Api-Key": chave_api()}
    )

    with urlopen(req, timeout=timeout) as resposta:
        return json.load(resposta)


def status():
    return consultar("/api/sessions/default", 5)["status"]


def listar_grupos():
    dados = consultar(
        "/api/default/groups?exclude=participants"
    )

    if not isinstance(dados, list):
        raise ValueError("Resposta invalida do WAHA")

    grupos = {}

    for g in dados:
        gid = g.get("JID") or g.get("id")

        if isinstance(gid, dict):
            gid = gid.get("_serialized")

        nome = (
            g.get("Name")
            or g.get("subject")
            or g.get("name")
        )

        if (
            isinstance(gid, str)
            and gid.endswith("@g.us")
            and nome
            and not g.get("Suspended", False)
        ):
            grupos[gid] = {
                "id": gid,
                "nome": nome
            }

    return sorted(
        grupos.values(),
        key=lambda g: g["nome"].casefold()
    )


def grupos_disponiveis():
    return {g["id"] for g in listar_grupos()}


def autorizados_disponiveis():
    autorizados = json.loads(
        (BASE / "config/autorizados.json").read_text()
    )

    disponiveis = grupos_disponiveis()

    return [
        g for g in autorizados
        if g["id"] in disponiveis
    ]


if __name__ == "__main__":
    print("Status:", status())

    grupos = listar_grupos()
    ids = {g["id"] for g in grupos}

    autorizados = json.loads(
        (BASE / "config/autorizados.json").read_text()
    )

    disponiveis = [
        g for g in autorizados
        if g["id"] in ids
    ]

    print("Grupos identificados:", len(grupos))
    print("Grupos autorizados:", len(autorizados))
    print("Autorizados disponiveis:", len(disponiveis))
    print("Autorizados indisponiveis:",
          len(autorizados) - len(disponiveis))


def listar_grupos_publicaveis():
    grupos = consultar(
        "/api/default/groups?exclude=participants",
        timeout=60
    )
    return {
        g["JID"] for g in grupos
        if isinstance(g.get("JID"), str)
        and g.get("IsAnnounce") is False
        and g.get("IsParent") is False
        and not g.get("Suspended")
    }


def classificar_grupos():
    dados = consultar(
        "/api/default/groups?exclude=participants",
        timeout=60
    )

    if not isinstance(dados, list):
        raise ValueError("Resposta invalida do WAHA")

    disponiveis = set()
    publicaveis = set()
    comunidades = set()

    for g in dados:
        gid = g.get("JID")

        if not isinstance(gid, str):
            continue

        if not gid.endswith("@g.us") or g.get("Suspended"):
            continue

        disponiveis.add(gid)

        if g.get("IsParent") is True:
            comunidades.add(gid)

        elif (
            g.get("IsParent") is False
            and g.get("IsAnnounce") is False
        ):
            publicaveis.add(gid)

    return disponiveis, publicaveis, comunidades
