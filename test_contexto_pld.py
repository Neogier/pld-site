"""Datas contextuais e flags: relógio fixo, renderização real e zero rede."""

import io
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import atualizar_dados
import enviar_email
from test_integridade_pld import dia_completo
from validacao import problemas_do_dia


INSTANTE = datetime(2026, 12, 14, 15, tzinfo=timezone.utc)


def bloco_na_data(data):
    bloco = dia_completo()
    bloco.update(data_iso=data.isoformat(), data_br=data.strftime("%d/%m/%Y"))
    return bloco


def dias_do_instante(instante):
    hoje = instante.astimezone(timezone(timedelta(hours=-3))).date()
    return {chave: bloco_na_data(hoje + timedelta(days=delta))
            for chave, delta in (("ontem", -1), ("hoje", 0), ("amanha", 1))}


class ContextoPLD(unittest.TestCase):
    def gate(self, dados, instante=INSTANTE, *, teste=False, imagem=False, injetar=False):
        class Relogio(datetime):
            @classmethod
            def now(cls, tz=None):
                return instante.astimezone(tz) if tz else instante.replace(tzinfo=None)

        with tempfile.TemporaryDirectory() as pasta, ExitStack() as stack:
            raiz = Path(pasta)
            dados_path = raiz / "dados.json"
            dados_path.write_text(json.dumps(dados), encoding="utf-8")
            imagens = {chave: (raiz / path.name, rotulo)
                       for chave, (path, rotulo) in enviar_email.IMAGENS.items()}
            stack.enter_context(patch.dict(os.environ, {
                "EMAIL_REMETENTE": "origem@example.invalid",
                "EMAIL_SENHA_APP": "sintetica",
                "EMAIL_DESTINATARIOS": "destino@example.invalid",
                "EMAIL_TESTE": str(teste).lower(),
            }, clear=True))
            for atributo, valor in (("ARQUIVO_DADOS", dados_path), ("IMAGENS", imagens),
                                    ("ARQUIVO_ESTADO", raiz / "estado.json"),
                                    ("ARQUIVO_IMAGENS_INFO", raiz / "info.json"),
                                    ("ARQUIVO_IMAGEM_TESTE", raiz / "teste.png")):
                stack.enter_context(patch.object(enviar_email, atributo, valor))
            stack.enter_context(patch("sys.argv", ["enviar_email.py"] + (["--so-imagem"] if imagem else [])))
            stack.enter_context(patch.object(socket.socket, "connect", side_effect=AssertionError("rede proibida")))
            stack.enter_context(patch.object(socket.socket, "connect_ex", side_effect=AssertionError("rede proibida")))
            stack.enter_context(patch.object(socket, "create_connection", side_effect=AssertionError("rede proibida")))
            stack.enter_context(patch.object(atualizar_dados.requests, "Session",
                                             side_effect=AssertionError("coleta proibida")))
            # A mesma regressão executa antes da existência do parâmetro agora.
            stack.enter_context(patch.object(enviar_email, "datetime", Relogio))
            transporte = MagicMock()
            smtp = stack.enter_context(patch.object(enviar_email.smtplib, "SMTP_SSL", return_value=transporte))
            with redirect_stdout(io.StringIO()) as saida:
                enviar_email.main(**({"agora": instante} if injetar else {}))
            return {
                "smtp": smtp.call_count,
                "envios": transporte.__enter__.return_value.send_message.call_count,
                "imagens": {p.name for p in raiz.glob("*.png")},
                "estado": (raiz / "estado.json").exists(),
                "info": json.loads((raiz / "info.json").read_text(encoding="utf-8"))
                if (raiz / "info.json").exists() else {},
                "saida": saida.getvalue(),
            }

    def test_data_coerente_errada_na_chave_bloqueada(self):
        for chave in ("ontem", "hoje", "amanha"):
            for deslocamento in (-2, -1, 1, 2):
                with self.subTest(chave=chave, deslocamento=deslocamento):
                    bloco = dias_do_instante(INSTANTE)[chave]
                    data = datetime.fromisoformat(bloco["data_iso"]).date() + timedelta(days=deslocamento)
                    bloco = bloco_na_data(data)
                    self.assertEqual(problemas_do_dia(bloco), [])
                    resultado = self.gate({chave: bloco})
                    self.assertEqual(resultado["smtp"], 0)
                    self.assertFalse(resultado["imagens"])
                    self.assertFalse(resultado["estado"])
                    self.assertNotIn(chave, resultado["info"])

    def test_teste_exige_hoje_em_brasilia(self):
        for chave in ("ontem", "amanha"):
            with self.subTest(chave=chave):
                resultado = self.gate({"hoje": dias_do_instante(INSTANTE)[chave]}, teste=True)
                self.assertEqual(resultado["smtp"], 0)
                self.assertFalse(resultado["imagens"])
                self.assertFalse(resultado["estado"])

    def test_virada_e_utc_versus_brasilia(self):
        instantes = [datetime(2026, 12, 15, 2, 59, 59, tzinfo=timezone.utc),
                     datetime(2026, 12, 15, 3, 0, 0, tzinfo=timezone.utc),
                     datetime(2027, 1, 1, 2, 59, 59, tzinfo=timezone.utc)]
        for instante in instantes:
            with self.subTest(instante=instante):
                dados = dias_do_instante(instante)
                resultado = self.gate(dados, instante)
                self.assertEqual(resultado["envios"], 1)
                self.assertEqual(len(resultado["imagens"]), 3)
                self.assertEqual({k: v["data_iso"] for k, v in resultado["info"].items()},
                                 {k: v["data_iso"] for k, v in dados.items()})
                teste = self.gate(dados, instante, teste=True)
                self.assertEqual(teste["envios"], 1)
                self.assertFalse(teste["estado"])
        # O conjunto correto um segundo antes vira antigo após a meia-noite local.
        antigos = dias_do_instante(instantes[0])
        resultado = self.gate(antigos, instantes[1])
        self.assertEqual(resultado["smtp"], 0)
        self.assertFalse(resultado["imagens"])
        # Usar o dia UTC às 02:59 adianta indevidamente as três chaves.
        adiantados = dias_do_instante(instantes[0] + timedelta(hours=3))
        resultado = self.gate(adiantados, instantes[0])
        self.assertEqual(resultado["smtp"], 0)
        self.assertFalse(resultado["imagens"])

    def test_relogio_injetado(self):
        resultado = self.gate(dias_do_instante(INSTANTE), injetar=True)
        self.assertEqual(resultado["envios"], 1)
        self.assertEqual(len(resultado["imagens"]), 3)

if __name__ == "__main__":
    unittest.main()
