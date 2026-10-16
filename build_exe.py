# build_exe.py - Gera o executavel Curtailment.exe usando PyInstaller
# Uso: .venv\Scripts\python.exe build_exe.py
#
# ADAPTADO para a estrutura nova (envio TI 23/09/2026):
#  - Novos modulos: engine.py, probabilistic.py, visualizations.py, input_preview.py
#  - Removidos: pipeline.py, validation.py, constants.py (logica migrou para main.py)
#  - Assets movidos para source/assets/
#  - Novas dependencias de runtime: altair, plotly

import subprocess
import sys
import os
import shutil

# Caminhos derivados do ambiente (nao hardcoded):
#  - PROJECT: diretorio deste arquivo.
#  - VENV: ambiente virtual em uso (assume execucao via .venv\Scripts\python.exe).
# Podem ser sobrescritos por variaveis de ambiente CURTAILMENT_PROJECT / CURTAILMENT_VENV.
PROJECT = os.environ.get("CURTAILMENT_PROJECT", os.path.dirname(os.path.abspath(__file__)))
VENV = os.environ.get("CURTAILMENT_VENV", os.path.dirname(os.path.dirname(sys.executable)))
PYINSTALLER = os.path.join(VENV, "Scripts", "pyinstaller.exe")

# Modulos-fonte que o app carrega em runtime (precisam ir como data files).
# ATUALIZADO para a estrutura nova.
SOURCE_MODULES = [
    "app.py",
    "main.py",
    "engine.py",
    "probabilistic.py",
    "visualizations.py",
    "input_preview.py",
    "parallel_runner.py",
]

# Assets (favicon, logos, icone) agora ficam em source/assets/
ASSET_FILES = [
    "favicon.png",
    "logo_ons.png",
    "logo_ons_small.png",
    "logo_b64.txt",
    "icon_multi.ico",
    "app_icon.png",
    "logo_onstec_white.png",
    "icone_historico.png",
    "icone_home.png",
]


def main():
    for d in ["build", "dist"]:
        p = os.path.join(PROJECT, d)
        if os.path.exists(p):
            shutil.rmtree(p)

    spec_file = os.path.join(PROJECT, "Curtailment.spec")
    if os.path.exists(spec_file):
        os.remove(spec_file)

    launcher = os.path.join(PROJECT, "source", "launcher.py")
    site_packages = os.path.join(VENV, "Lib", "site-packages")
    streamlit_dir = os.path.join(site_packages, "streamlit")

    # -----------------------------------------------------------------------
    # Patch do index.html do Streamlit: define lang="pt-br" e desabilita a
    # sugestao de traducao do navegador (evita a barra "Traduzir para Portugues").
    # Feito aqui para que o pacote (dist) ja saia com o idioma correto.
    # -----------------------------------------------------------------------
    _st_index = os.path.join(streamlit_dir, "static", "index.html")
    if os.path.exists(_st_index):
        import re as _re
        with open(_st_index, "r", encoding="utf-8") as _fh:
            _html = _fh.read()
        _novo = _re.sub(r'(<html[^>]*?)\s*lang="[^"]*"', r'\1 lang="pt-br" translate="no"', _html)
        if _novo == _html:
            _novo = _html.replace("<html", '<html lang="pt-br" translate="no"', 1)
        if 'content="notranslate"' not in _novo:
            _novo = _re.sub(
                r'(<head[^>]*>)',
                r'\1<meta name="google" content="notranslate"><meta http-equiv="Content-Language" content="pt-br">',
                _novo, count=1
            )
        with open(_st_index, "w", encoding="utf-8") as _fh:
            _fh.write(_novo)
        print("[build] index.html do Streamlit ajustado para lang=pt-br (sem traducao).")

    # Encontrar dist-info dirs necessarios para importlib.metadata
    dist_infos = []
    for name in os.listdir(site_packages):
        if name.endswith(".dist-info"):
            dist_infos.append((os.path.join(site_packages, name), name))

    icon_path = os.path.join(PROJECT, "source", "assets", "icon_multi.ico")

    cmd = [
        PYINSTALLER,
        "--name", "Curtailment",
        "--onedir",
        "--windowed",
        "--noconfirm",

        # Fontes do app (modulos carregados em runtime pelo Streamlit) -> destino: source
        *[item for mod in SOURCE_MODULES
          for item in ["--add-data", f"{os.path.join(PROJECT, 'source', mod)};source"]],

        # Assets (favicon, logos) -> destino: source/assets
        *[item for asset in ASSET_FILES
          for item in ["--add-data", f"{os.path.join(PROJECT, 'source', 'assets', asset)};source/assets"]],

        # Planilhas modelo (template/*.csv) -> destino: template
        # (app.py busca em Path(__file__).parent.parent / "template")
        "--add-data", f"{os.path.join(PROJECT, 'template')};template",

        # Release notes (changelog) -> destino: source/assets e raiz (app.py tenta ambos)
        "--add-data", f"{os.path.join(PROJECT, 'release-notes.json')};source/assets",

        # Icone do executavel
        "--icon", icon_path,

        # Streamlit completo (templates, static, etc.)
        "--add-data", f"{streamlit_dir};streamlit",

        # Incluir TODOS os dist-info para importlib.metadata funcionar
        *[item for src, name in dist_infos for item in ["--add-data", f"{src};{name}"]],

        # Hidden imports para o Streamlit rodar in-process
        "--hidden-import", "streamlit",
        "--hidden-import", "streamlit.web.cli",
        "--hidden-import", "streamlit.web.bootstrap",
        "--hidden-import", "streamlit.runtime.scriptrunner",
        "--hidden-import", "streamlit.runtime.scriptrunner.script_runner",
        "--hidden-import", "pyarrow",
        "--hidden-import", "pyarrow.parquet",
        "--hidden-import", "pandas",
        "--hidden-import", "numpy",
        "--hidden-import", "altair",
        "--hidden-import", "plotly",
        "--hidden-import", "plotly.graph_objects",
        "--hidden-import", "jinja2",
        "--hidden-import", "pydeck",
        "--hidden-import", "toml",
        "--hidden-import", "watchdog",
        "--hidden-import", "click",
        "--hidden-import", "blinker",
        "--hidden-import", "cachetools",
        "--hidden-import", "importlib.metadata",

        # Collect-all garante templates, static e metadata dessas libs
        "--collect-all", "streamlit",
        "--collect-all", "altair",
        "--collect-all", "plotly",

        # Excluir modulos problematicos
        "--exclude-module", "webview",
        "--exclude-module", "pythonnet",
        "--exclude-module", "clr",
        "--exclude-module", "clr_loader",

        launcher,
    ]

    result = subprocess.run(cmd, cwd=PROJECT)

    if result.returncode == 0:
        dist_dir = os.path.join(PROJECT, "dist", "Curtailment")
        print(f"Build OK! Executavel em: {dist_dir}")
    else:
        print(f"Build falhou com codigo {result.returncode}")
        sys.exit(1)


if __name__ == "__main__":
    main()
