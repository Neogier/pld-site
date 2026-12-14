"""Confere o PLD de um dia contra os limites da ANEEL (limites_pld.json).

Fora do mínimo ou do máximo horário, ou com hora faltando, o valor não pode ser
real (ex.: 18/10/2026 publicado com 1, 2 e 3). O enviar_email.py não manda o
e-mail nesse caso e espera a correção.

Os limites mudam todo ano (despacho da ANEEL de dezembro): acrescente o ano novo
em limites_pld.json. Sem ele, vale o último ano cadastrado, com um aviso.
"""

import json
import math
from datetime import date
from pathlib import Path

ARQUIVO_LIMITES = Path(__file__).with_name("limites_pld.json")
SUBMERCADOS = ["NORDESTE", "SUDESTE", "SUL"]
TOLERANCIA = 0.01  # arredondamento (o piso vem como 57,31 exato)


def reais(valor):
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def limites_do_ano(ano):
    limites = json.loads(ARQUIVO_LIMITES.read_text(encoding="utf-8"))
    if str(ano) in limites:
        return limites[str(ano)]
    anos = sorted(int(a) for a in limites)
    anterior = max((a for a in anos if a <= ano), default=anos[0])
    print(f"Aviso: sem limites do PLD de {ano} em limites_pld.json; usando os de {anterior}.")
    return limites[str(anterior)]


def problemas_do_dia(bloco):
    """Confere o bloco produzido: 24 horas (0..23), três valores por hora."""
    if not isinstance(bloco, dict):
        return ["bloco do dia inválido"]
    try:
        data = date.fromisoformat(bloco.get("data_iso"))
    except (TypeError, ValueError):
        return ["data_iso inválida ou ausente"]

    problemas = []
    if bloco["data_iso"] != data.isoformat() or bloco.get("data_br") != data.strftime("%d/%m/%Y"):
        problemas.append("datas do dia inconsistentes")
    # O produtor conta registros brutos; repetições na origem podem elevar esse
    # contador. A integridade dos 72 slots é conferida na matriz, abaixo.
    total = bloco.get("total_registros")
    if type(total) is not int or total < 24 * len(SUBMERCADOS):
        problemas.append("total_registros incompleto ou inválido")

    linhas = bloco.get("linhas")
    if not isinstance(linhas, list) or not linhas:
        return problemas + ["linhas do dia vazias ou inválidas"]
    if any(not isinstance(linha, dict) for linha in linhas):
        return problemas + ["estrutura de linha inválida"]
    horas = [linha.get("Hora") for linha in linhas]
    if (len(horas) != 24 or any(type(hora) is not int for hora in horas)
            or set(horas) != set(range(24))):
        problemas.append("horas inválidas, repetidas ou ausentes (esperado 0 a 23)")

    limites = limites_do_ano(data.year)
    valores = [linha.get(s) for linha in linhas for s in SUBMERCADOS]
    numeros = [v for v in valores if type(v) in (int, float)
               and (not isinstance(v, float) or math.isfinite(v))]
    abaixo = [v for v in numeros if v < limites["minimo"] - TOLERANCIA]
    acima = [v for v in numeros if v > limites["maximo_horario"] + TOLERANCIA]
    faltando = len(valores) - len(numeros)

    if abaixo:
        problemas.append(f"valores abaixo do mínimo da ANEEL ({reais(min(abaixo))}; mínimo {reais(limites['minimo'])})")
    if acima:
        problemas.append(f"valores acima do máximo da ANEEL ({reais(max(acima))}; máximo "
                         f"{reais(limites['maximo_horario'])})")
    if faltando:
        problemas.append(f"{faltando} valor(es) faltando, inválido(s) ou não finito(s)")
    return problemas
