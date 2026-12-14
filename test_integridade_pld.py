"""Regressões offline: produtor real, arquivos temporários e SMTP falso."""

import copy
import io
import json
import os
import socket
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import atualizar_dados
import enviar_email
from validacao import problemas_do_dia


class RelogioFixo(datetime):
    @classmethod
    def now(cls, tz=None):
        instante = datetime(2026, 12, 14, 15, tzinfo=timezone.utc)
        return instante.astimezone(tz) if tz else instante.replace(tzinfo=None)


def dia_completo():
    registros = [
        {"HORA": str(hora), "SUBMERCADO_PADRAO": mercado, "PLD_HORA_NUM": 100.0}
        for hora in range(24)
        for mercado in atualizar_dados.SUBMERCADOS_DESEJADOS
    ]
    return {
        "data_iso": "2026-12-15",
        "data_br": "15/12/2026",
        "total_registros": len(registros),
        "linhas": atualizar_dados.montar_matriz_horaria(registros),
    }


def casos_invalidos():
    casos = {}
    for nome, linhas in (("vazio", []), ("linhas_nulas", None), ("linhas_objeto", {})):
        bloco = dia_completo()
        bloco["linhas"] = linhas
        casos[nome] = bloco
    bloco = dia_completo()
    del bloco["linhas"]
    casos["sem_linhas"] = bloco
    for nome, valor in (("nan", float("nan")), ("infinito", float("inf")),
                        ("menos_infinito", -float("inf")), ("nulo", None),
                        ("texto", "100"), ("booleano", True), ("abaixo", 1), ("acima", 2000)):
        bloco = dia_completo()
        bloco["linhas"][0]["SUL"] = valor
        casos[nome] = bloco
    for nome, hora in (("duplicada", 1), ("fora", 24), ("negativa", -1),
                       ("hora_texto", "0"), ("hora_float", 0.0), ("hora_bool", False)):
        bloco = dia_completo()
        bloco["linhas"][0]["Hora"] = hora
        casos[nome] = bloco
    bloco = dia_completo()
    del bloco["linhas"][0]["Hora"]
    casos["sem_hora"] = bloco
    bloco = dia_completo()
    bloco["linhas"].pop()
    casos["23_horas"] = bloco
    bloco = dia_completo()
    bloco["linhas"].append(copy.deepcopy(bloco["linhas"][0]))
    casos["25_horas"] = bloco
    bloco = dia_completo()
    del bloco["linhas"][0]["SUL"]
    casos["sem_submercado"] = bloco
    bloco = dia_completo()
    bloco["linhas"][0] = None
    casos["linha_nula"] = bloco
    for campo in ("data_iso", "data_br", "total_registros"):
        bloco = dia_completo()
        del bloco[campo]
        casos["sem_" + campo] = bloco
    for campo, valor in (("data_iso", "2026-02-30"), ("data_br", "14/12/2026"),
                          ("total_registros", 71), ("total_registros", "72")):
        bloco = dia_completo()
        bloco[campo] = valor
        casos[f"{campo}_{valor}"] = bloco
    return casos


class IntegridadePLD(unittest.TestCase):
    def executar_gate(self, bloco, modo="normal", estado=None):
        with tempfile.TemporaryDirectory() as pasta, ExitStack() as stack:
            raiz = Path(pasta)
            dados = raiz / "dados.json"
            controle = raiz / "notificacao.json"
            info = raiz / "pld-imagens.json"
            imagens = {chave: (raiz / f"{chave}.png", rotulo)
                       for chave, (_, rotulo) in enviar_email.IMAGENS.items()}
            # Todos os dias passam pelo caminho real de publicação de imagens.
            dias = {}
            for chave, deslocamento in (("ontem", -1), ("hoje", 0), ("amanha", 1)):
                dia = copy.deepcopy(bloco)
                if dia.get("data_iso") == "2026-12-15" and dia.get("data_br") == "15/12/2026":
                    data = datetime(2026, 12, 14) + timedelta(days=deslocamento)
                    dia.update(data_iso=data.strftime("%Y-%m-%d"), data_br=data.strftime("%d/%m/%Y"))
                dias[chave] = dia
            dados.write_text(json.dumps(dias), encoding="utf-8")
            controle.write_text(json.dumps(estado or {}), encoding="utf-8")
            antes = controle.read_bytes()
            stack.enter_context(patch.dict(os.environ, {
                "EMAIL_REMETENTE": "origem@example.invalid",
                "EMAIL_SENHA_APP": "senha-sintetica",
                "EMAIL_DESTINATARIOS": "destino@example.invalid",
                "FORCAR_ENVIO": str(modo == "forcar").lower(),
                "EMAIL_TESTE": str(modo == "teste").lower(),
            }, clear=True))
            for atributo, valor in (("ARQUIVO_DADOS", dados), ("ARQUIVO_ESTADO", controle),
                                    ("ARQUIVO_IMAGENS_INFO", info), ("IMAGENS", imagens),
                                    ("ARQUIVO_IMAGEM_TESTE", raiz / "teste.png")):
                stack.enter_context(patch.object(enviar_email, atributo, valor))
            stack.enter_context(patch("sys.argv", ["enviar_email.py"] +
                                      (["--so-imagem"] if modo == "imagem" else [])))
            stack.enter_context(patch.object(socket, "create_connection", side_effect=AssertionError("rede proibida")))
            stack.enter_context(patch.object(socket.socket, "connect", side_effect=AssertionError("rede proibida")))
            stack.enter_context(patch.object(socket.socket, "connect_ex", side_effect=AssertionError("rede proibida")))
            stack.enter_context(patch.object(atualizar_dados.requests, "Session",
                                             side_effect=AssertionError("coleta proibida")))
            stack.enter_context(patch.object(enviar_email, "datetime", RelogioFixo))
            transporte = MagicMock()
            smtp = stack.enter_context(patch.object(enviar_email.smtplib, "SMTP_SSL", return_value=transporte))
            with redirect_stdout(io.StringIO()) as saida:
                enviar_email.main()
            chamadas = transporte.__enter__.return_value.send_message.call_args_list
            return {
                "smtp": smtp.call_count,
                "mensagens": [chamada.args[0] for chamada in chamadas],
                "estado": json.loads(controle.read_text(encoding="utf-8")),
                "estado_inalterado": antes == controle.read_bytes(),
                "imagens": list(raiz.glob("*.png")),
                "saida": saida.getvalue(),
            }

    def test_contrato_produtor(self):
        bloco = dia_completo()
        self.assertEqual([linha["Hora"] for linha in bloco["linhas"]], list(range(24)))
        self.assertEqual(set(bloco["linhas"][0]), {"Hora", "NORDESTE", "SUDESTE", "SUL"})
        self.assertEqual(problemas_do_dia(bloco), [])
        # O contador é dos registros brutos, não dos slots únicos da matriz.
        bloco["total_registros"] = 73
        self.assertEqual(problemas_do_dia(bloco), [])
        bloco["linhas"].reverse()
        self.assertEqual(problemas_do_dia(bloco), [])

    def test_validacao_rejeita_invalidos(self):
        for nome, bloco in casos_invalidos().items():
            with self.subTest(caso=nome):
                self.assertTrue(problemas_do_dia(bloco))

    def test_gate_integral_rejeita_invalidos(self):
        for nome, bloco in casos_invalidos().items():
            with self.subTest(caso=nome):
                resultado = self.executar_gate(bloco)
                self.assertEqual(resultado["smtp"], 0)
                self.assertTrue(resultado["estado_inalterado"])
                self.assertFalse(resultado["imagens"])

    def test_forcar_teste_e_imagem_nao_contornam_validacao(self):
        for modo in ("forcar", "teste", "imagem"):
            for nome in ("vazio", "nan", "duplicada", "sem_submercado"):
                with self.subTest(modo=modo, caso=nome):
                    resultado = self.executar_gate(casos_invalidos()[nome], modo)
                    self.assertEqual(resultado["smtp"], 0)
                    self.assertTrue(resultado["estado_inalterado"])
                    self.assertFalse(resultado["imagens"])

    def test_gate_positivo_e_estado(self):
        resultado = self.executar_gate(dia_completo())
        self.assertEqual(resultado["smtp"], 1)
        self.assertEqual(len(resultado["mensagens"]), 1)
        mensagem = resultado["mensagens"][0]
        self.assertIn("15/12/2026", mensagem["Subject"])
        self.assertEqual(mensagem["To"], "destino@example.invalid")
        self.assertEqual(len(list(mensagem.iter_attachments())), 1)
        self.assertEqual(resultado["estado"]["ultimo_envio_data"], "2026-12-15")
        self.assertEqual(len(resultado["imagens"]), 3)

    def test_duplicidade_forcar_teste_e_imagem_positivos(self):
        estado = {"ultimo_envio_data": "2026-12-15"}
        for modo, envios in (("normal", 0), ("forcar", 1), ("teste", 1), ("imagem", 0)):
            with self.subTest(modo=modo):
                resultado = self.executar_gate(dia_completo(), modo, estado)
                self.assertEqual(resultado["smtp"], envios)
                if modo in ("normal", "teste", "imagem"):
                    self.assertTrue(resultado["estado_inalterado"])

    def test_limites_tolerancia(self):
        from validacao import limites_do_ano

        limites = limites_do_ano(datetime(2026, 12, 15).year)
        for valor in (limites["minimo"], limites["minimo"] - 0.005,
                      limites["maximo_horario"], limites["maximo_horario"] + 0.005):
            bloco = dia_completo()
            bloco["linhas"][0]["SUL"] = valor
            self.assertEqual(problemas_do_dia(bloco), [])


if __name__ == "__main__":
    unittest.main()
