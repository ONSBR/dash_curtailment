# verificar_interface.py - Abre o app (ja em execucao) num navegador sem tela e
# confere que a interface carregou sem erro, mostrando a versao esperada.
#
# Usado pelo workflow do GitHub Actions apos instalar o setup_curtailment.exe.
# Por padrao usa o Microsoft Edge instalado na maquina; para rodar localmente
# com o Chromium do Playwright: NAVEGADOR=chromium python verificar_interface.py ...
#
# Uso: python tests/smoke/verificar_interface.py <url> <versao> <screenshot.png>

import os
import sys

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright


def main():
    if len(sys.argv) != 4:
        print("Uso: python verificar_interface.py <url> <versao> <screenshot.png>", file=sys.stderr)
        return 2
    url, versao, screenshot = sys.argv[1:]
    texto_versao = f"Curtailment · v{versao}"
    navegador = os.environ.get("NAVEGADOR", "msedge")

    with sync_playwright() as p:
        kwargs = {"headless": True}
        if navegador != "chromium":
            kwargs["channel"] = navegador
        browser = p.chromium.launch(**kwargs)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)

        try:
            page.get_by_text(texto_versao).first.wait_for(timeout=120_000)
            versao_ok = True
        except PlaywrightTimeout:
            versao_ok = False

        # Da tempo para o script do Streamlit terminar de desenhar a pagina
        page.wait_for_timeout(5_000)
        page.screenshot(path=screenshot, full_page=True)

        erros = page.locator('[data-testid="stException"]')
        n_erros = erros.count()
        detalhe_erro = erros.first.inner_text()[:3000] if n_erros else ""
        browser.close()

    if n_erros:
        print(f"ERRO: a pagina exibiu {n_erros} excecao(oes) do app:\n{detalhe_erro}")
        return 1
    if not versao_ok:
        print(f"ERRO: o texto '{texto_versao}' nao apareceu na tela em 2 minutos.")
        return 1
    print(f"OK: interface carregada, sem erros, exibindo '{texto_versao}'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
