import importlib
import os
import re
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


class BarbeariaQrEHospedagemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls._old_env = {
            "DATA_DIR": os.environ.get("DATA_DIR"),
            "DATABASE_PATH": os.environ.get("DATABASE_PATH"),
            "SECRET_KEY": os.environ.get("SECRET_KEY"),
            "TRUST_PROXY": os.environ.get("TRUST_PROXY"),
            "SESSION_COOKIE_SECURE": os.environ.get("SESSION_COOKIE_SECURE"),
        }
        os.environ["DATA_DIR"] = cls._tmpdir.name
        os.environ.pop("DATABASE_PATH", None)
        os.environ["SECRET_KEY"] = "test-secret-key-for-unit-tests-only"
        os.environ["TRUST_PROXY"] = "1"
        os.environ.pop("SESSION_COOKIE_SECURE", None)

        if "app" in sys.modules:
            cls.app_module = importlib.reload(sys.modules["app"])
        else:
            import app as app_module
            cls.app_module = app_module

        cls.app = cls.app_module.app
        cls.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        for key, val in cls._old_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        cls._tmpdir.cleanup()

    def setUp(self):
        self.client = self.app.test_client()
        with self.app.app_context():
            db = self.app_module.get_db()
            db.execute("DELETE FROM configuracoes WHERE chave IN ('qrcode_url_base', 'qrcode_destino')")
            db.commit()

    def _extract_csrf(self, html_text):
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
        self.assertIsNotNone(match, "CSRF token não encontrado no HTML")
        return match.group(1)

    def _login(self, login_val, senha):
        page = self.client.get("/login")
        csrf = self._extract_csrf(page.get_data(as_text=True))
        return self.client.post(
            "/login",
            data={"csrf_token": csrf, "login": login_val, "senha": senha},
            follow_redirects=False,
        )

    def test_data_dir_env_configures_database_and_backups(self):
        expected_db = os.path.join(self._tmpdir.name, "barbearia.db")
        expected_backups = os.path.join(self._tmpdir.name, "backups")
        self.assertEqual(self.app.config["DATABASE"], expected_db)
        self.assertEqual(self.app_module.BACKUP_DIR, expected_backups)
        self.assertTrue(os.path.exists(expected_db))

    def test_wsgi_exposes_application(self):
        import wsgi

        self.assertIs(wsgi.application, self.app)

    def test_home_publica_recebe_visitante_sem_erro_de_barbeiro(self):
        resp = self.client.get("/", follow_redirects=False)
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("Barbearia Tripodi", body)
        self.assertIn("Corte social", body)
        self.assertIn("Valmir Tripodi", body)
        self.assertNotIn("Luiz Carlos Ferreira", body)
        self.assertIn("Terça-feira", body)
        self.assertIn("/login", body)
        self.assertIn("/cadastro", body)
        self.assertNotIn("Acesso restrito ao painel do barbeiro", body)
        self.assertNotIn("painel do barbeiro", body)

    def test_home_redireciona_cliente_para_portal_e_barbeiro_para_painel(self):
        login_cli = self._login("joao@email.com", "123456")
        self.assertEqual(login_cli.status_code, 302)
        resp_cli = self.client.get("/", follow_redirects=False)
        self.assertEqual(resp_cli.status_code, 302)
        self.assertTrue(resp_cli.headers["Location"].endswith("/cliente/dashboard"))

        self.client.get("/logout")
        login_barb = self._login("valmir@barbeariatripodi.com.br", "123456")
        self.assertEqual(login_barb.status_code, 302)
        resp_barb = self.client.get("/", follow_redirects=False)
        self.assertEqual(resp_barb.status_code, 302)
        self.assertTrue(resp_barb.headers["Location"].endswith("/painel"))

    def test_painel_continua_restrito_a_barbeiros(self):
        resp_anon = self.client.get("/painel", follow_redirects=False)
        self.assertEqual(resp_anon.status_code, 302)
        self.assertIn("/login", resp_anon.headers["Location"])

        self._login("joao@email.com", "123456")
        resp_cli = self.client.get("/painel", follow_redirects=False)
        self.assertEqual(resp_cli.status_code, 302)
        self.assertTrue(resp_cli.headers["Location"].endswith("/cliente/dashboard"))

    def test_qrcode_exige_barbeiro(self):
        self.assertEqual(self.client.get("/qrcode").status_code, 302)
        self.assertEqual(self.client.get("/qrcode/imagem?formato=png").status_code, 302)

        self._login("joao@email.com", "123456")
        resp_cli = self.client.get("/qrcode", follow_redirects=False)
        self.assertEqual(resp_cli.status_code, 302)
        self.assertTrue(resp_cli.headers["Location"].endswith("/cliente/dashboard"))

    def test_qrcode_detecta_proxy_https_e_gera_png_e_svg(self):
        self._login("valmir@barbeariatripodi.com.br", "123456")
        resp = self.client.get(
            "/qrcode",
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "barbearia-tripodi.onrender.com",
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn("https://barbearia-tripodi.onrender.com", body)

        png_resp = self.client.get("/qrcode/imagem?formato=png&download=1")
        self.assertEqual(png_resp.status_code, 200)
        self.assertEqual(png_resp.mimetype, "image/png")
        self.assertTrue(png_resp.data.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn("attachment", png_resp.headers.get("Content-Disposition", ""))

        svg_resp = self.client.get("/qrcode/imagem?formato=svg&download=1")
        self.assertEqual(svg_resp.status_code, 200)
        self.assertEqual(svg_resp.mimetype, "image/svg+xml")
        self.assertIn(b"<svg", svg_resp.data)
        self.assertIn("attachment", svg_resp.headers.get("Content-Disposition", ""))
        self.assertIn(".split { display: block !important; }", body)

    def test_qrcode_salva_url_valida_e_rejeita_entradas_invalidas(self):
        self._login("valmir@barbeariatripodi.com.br", "123456")
        page = self.client.get("/qrcode")
        csrf = self._extract_csrf(page.get_data(as_text=True))

        # Sem CSRF -> errohandler(400) redireciona sem salvar
        no_csrf = self.client.post(
            "/qrcode",
            data={"url_base": "https://exemplo.com", "destino": "/login"},
            follow_redirects=False,
        )
        self.assertEqual(no_csrf.status_code, 302)
        with self.app.app_context():
            row = self.app_module.fetch_one("SELECT valor FROM configuracoes WHERE chave = 'qrcode_url_base'")
            self.assertIsNone(row)

        # Esquema proibido -> rejeitado e não salvo
        bad_scheme = self.client.post(
            "/qrcode",
            data={"csrf_token": csrf, "url_base": "javascript:alert(1)", "destino": "/"},
            follow_redirects=True,
        )
        self.assertEqual(bad_scheme.status_code, 200)
        self.assertNotIn("javascript:alert(1)", bad_scheme.get_data(as_text=True))

        # Destino fora da allowlist -> rejeitado
        bad_dest = self.client.post(
            "/qrcode",
            data={"csrf_token": csrf, "url_base": "https://barbearia.com.br", "destino": "/admin/backups"},
            follow_redirects=True,
        )
        self.assertEqual(bad_dest.status_code, 200)
        self.assertNotIn("https://barbearia.com.br/admin/backups", bad_dest.get_data(as_text=True))

        # Formato inválido no download -> errohandler(400) redireciona
        bad_fmt = self.client.get("/qrcode/imagem?formato=exe", follow_redirects=False)
        self.assertEqual(bad_fmt.status_code, 302)

        # URL válida -> salva sem barra final duplicada e oculta aviso local mesmo com substring localhost
        ok = self.client.post(
            "/qrcode",
            data={
                "csrf_token": csrf,
                "url_base": "https://localhost.example.com/",
                "destino": "/login",
            },
            follow_redirects=True,
        )
        self.assertEqual(ok.status_code, 200)
        ok_body = ok.get_data(as_text=True)
        self.assertIn("https://localhost.example.com/login", ok_body)
        self.assertNotIn("Endereço local detectado", ok_body)

        # Rejeita query, fragmento, userinfo, espaços e URLs muito longas
        for url_invalida in (
            "https://barbearia.com?a=1",
            "https://barbearia.com#secao",
            "https://user:pass@barbearia.com",
            "https://barbearia .com",
            "https://" + ("a" * 305) + ".com",
        ):
            r_inv = self.client.post(
                "/qrcode",
                data={"csrf_token": csrf, "url_base": url_invalida, "destino": "/"},
                follow_redirects=True,
            )
            self.assertEqual(r_inv.status_code, 200)
            self.assertIn("https://localhost.example.com/login", r_inv.get_data(as_text=True))

        # Limpar url_base volta à detecção automática e exibe aviso em localhost/127.0.0.1
        reset = self.client.post(
            "/qrcode",
            data={"csrf_token": csrf, "url_base": "", "destino": "/"},
            headers={"X-Forwarded-Host": "127.0.0.1:5000", "X-Forwarded-Proto": "http"},
            follow_redirects=True,
        )
        self.assertEqual(reset.status_code, 200)
        reset_body = reset.get_data(as_text=True)
        self.assertIn("http://127.0.0.1:5000/", reset_body)
        self.assertIn("Endereço local detectado", reset_body)


if __name__ == "__main__":
    unittest.main()
