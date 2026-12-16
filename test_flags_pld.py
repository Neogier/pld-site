"""--so-imagem tem prioridade sobre EMAIL_TESTE, sem transporte real."""

import unittest

import test_contexto_pld as contexto


class FlagsPLD(unittest.TestCase):
    def test_so_imagem_com_email_teste_zero_smtp(self):
        for teste in (False, True):
            with self.subTest(teste=teste):
                resultado = contexto.ContextoPLD().gate(
                    contexto.dias_do_instante(contexto.INSTANTE), teste=teste, imagem=True)
                self.assertEqual(resultado["smtp"], 0)
                self.assertEqual(resultado["envios"], 0)
                self.assertFalse(resultado["estado"])
                self.assertEqual(len(resultado["imagens"]), 3)

    def test_flags_com_data_invalida_nao_enviam(self):
        dados = contexto.dias_do_instante(contexto.INSTANTE)
        dados["hoje"] = dados["amanha"]
        resultado = contexto.ContextoPLD().gate(dados, teste=True, imagem=True)
        self.assertEqual(resultado["smtp"], 0)
        self.assertNotIn("pld-hoje.png", resultado["imagens"])


if __name__ == "__main__":
    unittest.main()
