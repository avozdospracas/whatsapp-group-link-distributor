import json
from pathlib import Path

BASE = Path(__file__).resolve().parent / "config"
ARQUIVO = BASE / "grupos.json"
AUTORIZADOS = BASE / "autorizados.json"

grupos = json.loads(ARQUIVO.read_text())

if AUTORIZADOS.exists():
    selecionados = json.loads(AUTORIZADOS.read_text())
else:
    selecionados = []

def salvar():
    AUTORIZADOS.write_text(
        json.dumps(selecionados, ensure_ascii=False, indent=2)
    )
    AUTORIZADOS.chmod(0o600)

while True:
    print("\n================================")
    print(" A VOZ DOS PRAÇAS - WHATSAPP")
    print("================================")
    print("1 - Listar todos os grupos")
    print("2 - Autorizar grupo")
    print("3 - Remover autorização")
    print("4 - Listar grupos autorizados")
    print("0 - Sair")

    opcao = input("\nEscolha: ").strip()

    if opcao == "1":
        for i, grupo in enumerate(grupos, 1):
            ativo = any(
                g["id"] == grupo["id"]
                for g in selecionados
            )
            marca = "[X]" if ativo else "[ ]"
            print(f"{i:3} {marca} {grupo['nome']}")

    elif opcao == "2":
        try:
            numero = int(input("Número do grupo: "))
            if not 1 <= numero <= len(grupos):
                raise ValueError()

            grupo = grupos[numero - 1]
            print(f"Grupo: {grupo['nome']}")

            confirma = input(
                "O grupo autoriza receber notícias? (s/n): "
            ).lower()

            if confirma == "s":
                if grupo["id"] not in [
                    g["id"] for g in selecionados
                ]:
                    selecionados.append(grupo)
                    salvar()
                    print("Grupo autorizado.")
                else:
                    print("Grupo já autorizado.")
        except ValueError:
            print("Número inválido.")

    elif opcao == "3":
        for i, grupo in enumerate(selecionados, 1):
            print(f"{i} - {grupo['nome']}")

        try:
            numero = int(input("Número para remover: "))
            if not 1 <= numero <= len(selecionados):
                raise ValueError()
            selecionados.pop(numero - 1)
            salvar()
            print("Autorização removida.")
        except ValueError:
            print("Número inválido.")

    elif opcao == "4":
        print("\nGRUPOS AUTORIZADOS:")
        for i, grupo in enumerate(selecionados, 1):
            print(f"{i} - {grupo['nome']}")
        print(f"\nTotal: {len(selecionados)}")

    elif opcao == "0":
        break

    else:
        print("Opção inválida.")
