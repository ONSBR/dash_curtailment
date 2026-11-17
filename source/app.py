"""
Ferramenta de Prospecção de Curtailment — Viés Probabilístico
Interface web para upload dos CSVs, processamento e download do resultado.
"""
import streamlit as st
import pandas as pd
import numpy as np
import gc
import os
import sys
import html as _html
import base64
import time
from pathlib import Path

# Importa o algoritmo
import main as curtailment


# ---------------------------------------------------------------------------
# Ajuste de workers conforme a memoria livre da maquina.
# Cada worker do processamento paralelo (modo wide) consome ~1,5 GB de pico.
# Para evitar thrashing/estouro de RAM (que trava a maquina e derruba a sessao),
# limitamos o numero de workers pela memoria DISPONIVEL, nao so pela CPU.
# Usa a API nativa do Windows (GlobalMemoryStatusEx) via ctypes — sem dependencia
# externa (psutil nao esta no bundle).
# ---------------------------------------------------------------------------
_RAM_POR_WORKER_GB = 1.8  # consumo estimado por worker + folga de seguranca


def _memoria_livre_gb() -> float:
    """Retorna a memoria fisica DISPONIVEL em GB (Windows). 0.0 se nao conseguir medir."""
    try:
        import ctypes

        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return stat.ullAvailPhys / (1024 ** 3)
    except Exception:
        pass
    return 0.0


def _calcular_workers():
    """Decide o numero de workers combinando limite de CPU e de memoria livre.
    Retorna (n_workers, info_dict) para log/diagnostico."""
    teto_cpu = min(4, max(1, (os.cpu_count() or 2) - 1))
    livre_gb = _memoria_livre_gb()
    if livre_gb > 0:
        teto_ram = max(1, int(livre_gb // _RAM_POR_WORKER_GB))
        n = max(1, min(teto_cpu, teto_ram))
        motivo = "memória" if teto_ram < teto_cpu else "CPU"
    else:
        # Nao conseguiu medir: usa o limite de CPU (comportamento anterior).
        teto_ram = None
        n = teto_cpu
        motivo = "CPU (memória indisponível)"
    return n, {
        "livre_gb": livre_gb,
        "teto_cpu": teto_cpu,
        "teto_ram": teto_ram,
        "motivo": motivo,
    }


# Favicon / icone da janela — usa o mesmo icone da Area de Trabalho (icon_multi.ico),
# convertido para PNG (app_icon.png). Carregado como objeto PIL.Image porque o
# Streamlit nao serve caminhos de arquivo como page_icon de forma confiavel quando
# empacotado (PyInstaller) — passar o objeto Image garante que o icone apareca.
# ---------------------------------------------------------------------------
from PIL import Image as _PILImage
import json as _json

_ASSETS = Path(__file__).parent / "assets"
_app_icon_png = _ASSETS / "app_icon.png"
_favicon = _ASSETS / "favicon.png"
_logo_path = _ASSETS / "logo_ons.png"


@st.cache_data(show_spinner=False)
def _asset_b64(path_str: str) -> str:
    """Le um arquivo e retorna base64 (cacheado por caminho, evita reler a cada rerun)."""
    try:
        with open(path_str, "rb") as _f:
            return base64.b64encode(_f.read()).decode()
    except Exception:
        return ""


def _first_existing_b64(paths) -> str:
    """Retorna o base64 do primeiro caminho existente (cacheado)."""
    for _p in paths:
        if _p.exists():
            b = _asset_b64(str(_p))
            if b:
                return b
    return ""


@st.cache_resource(show_spinner=False)
def _load_page_icon():
    """Carrega o icone da pagina como PIL.Image (cacheado como recurso).

    A imagem e decodificada aqui por inteiro (load + copy). O Image.open sozinho
    e preguicoso: le o arquivo so no primeiro uso. Como o cache_resource
    compartilha o mesmo objeto entre sessoes, duas sessoes abrindo ao mesmo
    tempo liam o arquivo juntas e corrompiam a leitura ("broken data stream").
    """
    for _p in (_app_icon_png, _favicon):
        if _p.exists():
            try:
                with _PILImage.open(str(_p)) as _img:
                    _img.load()
                    return _img.copy()
            except Exception:
                continue
    return "⚡"


@st.cache_data(show_spinner=False)
def _load_release_info() -> dict:
    """Carrega release-notes.json (cacheado). Fallback para defaults."""
    info = {
        "app_name": "Ferramenta de Prospecção de Curtailment",
        "subtitle": "Análise de corte com viés probabilístico",
        "version": "1.0.0",
        "platform": "win32",
        "area": "Gerência de Estudos Energéticos",
        "org": "Operador Nacional do Sistema Elétrico — ONS",
        "releases": [],
    }
    for _rn in (
        Path(__file__).parent.parent / "release-notes.json",
        Path(__file__).parent / "release-notes.json",
        _ASSETS / "release-notes.json",
    ):
        if _rn.exists():
            try:
                with open(_rn, "r", encoding="utf-8") as _f:
                    info.update(_json.load(_f))
                break
            except Exception:
                continue
    return info


# Carregamento dos assets (cacheado — lido uma vez, reaproveitado nos reruns)
_icon = _load_page_icon()
_logo_b64 = _asset_b64(str(_logo_path)) if _logo_path.exists() else ""
_app_icon_b64 = _first_existing_b64((_app_icon_png, _favicon))
_onstec_b64 = _first_existing_b64((_ASSETS / "logo_onstec_white.png",))
_hist_b64 = _first_existing_b64((_ASSETS / "icone_historico.png",))
_home_b64 = _first_existing_b64((_ASSETS / "icone_home.png",))
_release_info = _load_release_info()

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Ferramenta de Prospecção de Curtailment — Viés Probabilístico",
    page_icon=_icon,
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Logo ONS no topo da sidebar (stSidebarHeader) via API nativa st.logo
# ---------------------------------------------------------------------------
if _logo_path.exists():
    try:
        st.logo(str(_logo_path), size="large")
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Idioma pt-BR — evita o navegador (Edge/Chrome) oferecer traducao.
# Define lang="pt-BR" no <html> e injeta meta tags de idioma / no-translate.
# ---------------------------------------------------------------------------
st.markdown(
    """
    <script>
      try {
        var _d = window.parent ? window.parent.document : document;
        _d.documentElement.setAttribute('lang', 'pt-BR');
        _d.documentElement.setAttribute('translate', 'no');
        if (!_d.querySelector('meta[http-equiv="Content-Language"]')) {
          var m = _d.createElement('meta');
          m.setAttribute('http-equiv', 'Content-Language');
          m.setAttribute('content', 'pt-BR');
          _d.head.appendChild(m);
        }
        if (!_d.querySelector('meta[name="google"][content="notranslate"]')) {
          var g = _d.createElement('meta');
          g.setAttribute('name', 'google');
          g.setAttribute('content', 'notranslate');
          _d.head.appendChild(g);
        }
      } catch (e) {}
    </script>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# CSS — Tema alinhado ao projetoMapas (paleta quente, dock escuro, accent azul)
# Tokens: app-bg #FBFAF7 | surface #F3F1EA | borda #E8E5DD | dock #171A22
#         accent #3B7CE8 / #2563C4 | texto #1B1B18 / #6B6858 | fonte Manrope
# ---------------------------------------------------------------------------
_header_css = ""
if _logo_b64:
    _header_css = f"""
    header[data-testid="stHeader"] {{
        background-color: #002247 !important;
        height: 56px !important;
    }}
    header[data-testid="stHeader"] [data-testid="stToolbar"] {{
        height: 56px !important;
    }}
    /* Separador vertical antes do titulo */
    header[data-testid="stHeader"]::after {{
        content: "";
        position: absolute;
        left: 8px;
        top: 50%;
        transform: translateY(-50%);
        width: 1px;
        height: 26px;
        background-color: #2A5C94;
        z-index: 999;
    }}
    /* Titulo do header (um pouco maior) */
    header[data-testid="stHeader"]::before {{
        content: "Ferramenta de Prospecção de Curtailment — Viés Probabilístico";
        display: flex;
        align-items: center;
        position: absolute;
        left: 22px;
        top: 50%;
        transform: translateY(-50%);
        height: 32px;
        z-index: 999;
        color: rgba(255,255,255,0.95);
        font-family: 'Manrope', sans-serif;
        font-size: 1.12rem;
        font-weight: 700;
        letter-spacing: -0.2px;
        white-space: nowrap;
    }}
    /* Logo onstec (branco) no canto direito do header */
    header[data-testid="stHeader"] {{
        background-image: url("data:image/png;base64,{_onstec_b64}");
        background-repeat: no-repeat;
        background-position: right 16px center;
        background-size: auto 22px;
    }}
    /* Esconder icones do Streamlit no header (Deploy, menu, status) */
    header[data-testid="stHeader"] [data-testid="stToolbar"],
    header[data-testid="stHeader"] [data-testid="stStatusWidget"],
    header[data-testid="stHeader"] [data-testid="stMainMenu"],
    .stAppDeployButton,
    [data-testid="stToolbarActions"] {{
        display: none !important;
        visibility: hidden !important;
    }}
    """

st.markdown(f"""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap');

    /* Fonte Manrope em todo o app */
    html, body, [class*="css"] {{
        font-family: 'Manrope', system-ui, sans-serif !important;
        color: #1B1B18;
    }}
    h1, h2, h3, h4, h5, h6 {{
        font-family: 'Manrope', system-ui, sans-serif !important;
        font-weight: 800 !important;
        letter-spacing: -0.2px;
        color: #1B1B18 !important;
    }}

    /* Fundo da aplicacao - off-white quente */
    [data-testid="stAppViewContainer"], .main, .stApp {{
        background-color: #FBFAF7 !important;
    }}

    {_header_css}

    /* Sidebar - mesmo dock escuro do header (projetoMapas) */
    section[data-testid="stSidebar"] {{
        background-color: #002247 !important;
        border-right: 1px solid #001A36 !important;
    }}
    /* Subir o conteudo: reduzir padding do topo da sidebar */
    section[data-testid="stSidebar"] > div:first-child {{
        padding-top: 0 !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
        padding-top: 0.25rem !important;
    }}
    /* Reduzir margem/padding do header "Arquivos de Entrada" */
    section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] h2:first-child,
    section[data-testid="stSidebar"] h2 {{
        margin-top: 0 !important;
        padding-top: 0 !important;
    }}
    /* --- PADRONIZACAO DE FONTES (Manrope em toda a hierarquia) --- */
    /* "Arquivos de Entrada" (header da sidebar) harmonizado com o resto */
    section[data-testid="stSidebar"] h1,
    section[data-testid="stSidebar"] h2,
    section[data-testid="stSidebar"] h3 {{
        font-family: 'Manrope', system-ui, sans-serif !important;
        font-size: 1.0rem !important;
        font-weight: 800 !important;
        letter-spacing: -0.2px !important;
        line-height: 1.3 !important;
    }}
    /* Nomes dos arquivos (carga.csv, gerns.csv, ...) — markdown em negrito */
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] strong {{
        font-family: 'Manrope', system-ui, sans-serif !important;
        font-size: 0.92rem !important;
        font-weight: 700 !important;
        letter-spacing: -0.1px !important;
    }}
    /* Textos de botoes em Manrope coerente */
    button, .stDownloadButton button, [data-testid="stFileUploaderDropzone"] button {{
        font-family: 'Manrope', system-ui, sans-serif !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{
        gap: 0.3rem !important;
    }}
    /* --- COMPACTAR componentes da sidebar (upload, botoes, textos) --- */
    /* Dropzone de upload mais baixo */
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {{
        min-height: 0 !important;
        padding: 0.5rem 0.75rem !important;
    }}
    /* Botao Upload menor */
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button {{
        padding: 0.2rem 0.7rem !important;
        font-size: 0.82rem !important;
        min-height: 0 !important;
    }}
    /* Botao Baixar modelo menor */
    section[data-testid="stSidebar"] .stDownloadButton > button,
    section[data-testid="stSidebar"] [data-testid="stDownloadButton"] button {{
        padding: 0.25rem 0.6rem !important;
        font-size: 0.8rem !important;
        min-height: 0 !important;
    }}
    /* Nomes dos arquivos menores */
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] strong {{
        font-size: 0.82rem !important;
    }}
    /* Texto de limite menor e com respiro antes do botao Baixar modelo */
    section[data-testid="stSidebar"] .upload-hint {{
        font-size: 0.66rem !important;
        margin: 4px 0 12px 2px !important;
        line-height: 1.2 !important;
    }}
    /* Reduzir espaco interno dos blocos de elemento da sidebar */
    section[data-testid="stSidebar"] [data-testid="stElementContainer"] {{
        margin-bottom: 0 !important;
    }}
    /* Nao permitir colapsar a sidebar: esconder o botao de collapse */
    [data-testid="stSidebarCollapseButton"],
    button[data-testid="baseButton-headerNoPadding"],
    [data-testid="stSidebarCollapsedControl"],
    section[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button {{
        display: none !important;
    }}
    /* Textos da sidebar em tons claros para contrastar com o fundo escuro */
    section[data-testid="stSidebar"] h1,
    section[data-testid="stSidebar"] h2,
    section[data-testid="stSidebar"] h3,
    section[data-testid="stSidebar"] label,
    section[data-testid="stSidebar"] p,
    section[data-testid="stSidebar"] span,
    section[data-testid="stSidebar"] strong {{
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
    section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] * {{
        color: #8B93A7 !important;
    }}

    /* Alertas na sidebar - compactos */
    section[data-testid="stSidebar"] [data-testid="stAlert"] {{
        padding-top: 0.4rem !important;
        padding-bottom: 0.4rem !important;
        padding-left: 0.6rem !important;
        padding-right: 0.6rem !important;
        margin-bottom: 0.25rem !important;
        border-radius: 10px !important;
    }}

    /* Espaco do conteudo principal */
    .main .block-container {{
        padding-top: 1rem !important;
    }}

    /* Texto secundario / divisores */
    hr {{ border-color: #E8E5DD !important; }}

    /* Botao primario - accent azul do projetoMapas */
    button[data-testid="stBaseButton-primary"] {{
        background-color: #3B7CE8 !important;
        border-color: #3B7CE8 !important;
        color: #FFFFFF !important;
        font-weight: 800 !important;
        border-radius: 11px !important;
        box-shadow: 0 2px 8px rgba(59,124,232,.4) !important;
        transition: all .15s ease !important;
    }}
    button[data-testid="stBaseButton-primary"]:hover {{
        background-color: #2563C4 !important;
        border-color: #2563C4 !important;
    }}

    /* Botao secundario */
    button[data-testid="stBaseButton-secondary"] {{
        background-color: #F3F1EA !important;
        border: 1.5px solid #E8E5DD !important;
        color: #1B1B18 !important;
        font-weight: 700 !important;
        border-radius: 11px !important;
        transition: all .15s ease !important;
    }}
    button[data-testid="stBaseButton-secondary"]:hover {{
        border-color: #B9C9E8 !important;
    }}

    /* Botao de download - accent azul (modelos/resultados) */
    .stDownloadButton > button {{
        background-color: #FFFFFF !important;
        border: 1.5px solid #3B7CE8 !important;
        color: #2563C4 !important;
        font-weight: 700 !important;
        border-radius: 10px !important;
        transition: all .15s ease !important;
    }}
    .stDownloadButton > button:hover {{
        background-color: #E2ECFB !important;
        color: #1D4FA0 !important;
    }}

    /* Upload na sidebar - adaptado ao fundo escuro (dock) */
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] {{
        border: 1.5px dashed #2A5C94 !important;
        border-radius: 11px !important;
        background-color: #013A6B !important;
        transition: all .15s ease !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"]:hover {{
        border-color: #3B7CE8 !important;
    }}
    /* Botao LARANJA somente no botao de BROWSE (o que tem texto "Browse files").
       O item de arquivo carregado (nome/tamanho/X) mantem as cores padrao do
       Streamlit (fundo claro + texto escuro), que ja tem bom contraste. */
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button[kind="secondary"],
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-secondary"] {{
        background-color: #F4511E !important;
        border-color: #F4511E !important;
        color: #FFFFFF !important;
        border-radius: 9px !important;
        font-weight: 700 !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button[kind="secondary"]:hover,
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button[data-testid="stBaseButton-secondary"]:hover {{
        background-color: #c2410c !important;
        border-color: #c2410c !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzone"] button[kind="secondary"] * {{
        color: #FFFFFF !important;
        fill: #FFFFFF !important;
    }}
    /* Botao de icone (lixeira / remover arquivo) - neutro, nao laranja */
    /* Logo ONS nativo (st.logo) no topo da sidebar */
    [data-testid="stSidebarHeader"] img,
    [data-testid="stLogo"] {{
        height: 40px !important;
        width: auto !important;
        margin: 2px 0 !important;
    }}
    /* Cabecalho da sidebar (logo) FIXO no topo enquanto o conteudo rola */
    [data-testid="stSidebarHeader"] {{
        position: sticky !important;
        top: 0 !important;
        z-index: 100 !important;
        background-color: #002247 !important;
        padding-top: 8px !important;
        padding-bottom: 8px !important;
    }}

    /* Esconde TODO o texto de instrucoes do uploader (ingles: "Drag and drop...",
       "200MB per file • CSV"). O texto em PT e inserido via Python (st.caption). */
    section[data-testid="stSidebar"] [data-testid="stFileUploaderDropzoneInstructions"] {{
        display: none !important;
    }}
    /* Logo ONS como cabecalho do box lateral (centralizado, com respiro) */
    section[data-testid="stSidebar"] .sidebar-logo {{
        display: flex;
        align-items: center;
        justify-content: center;
        padding: 10px 2px 14px 2px;
        margin: 0 0 10px 0;
        border-bottom: 1px solid #2A5C94;
    }}
    section[data-testid="stSidebar"] .sidebar-logo img {{
        height: 38px;
        width: auto;
    }}
    /* Texto de limite em portugues (inserido via Python) */
    section[data-testid="stSidebar"] .upload-hint {{
        font-size: 0.72rem;
        color: #8FB4F2 !important;
        margin: 4px 0 10px 2px;
        font-weight: 600;
        line-height: 1.2;
    }}
    /* Botao de download de modelo na sidebar (fundo escuro) - alta especificidade
       para sobrescrever o estilo global de botao secundario */
    section[data-testid="stSidebar"] .stDownloadButton > button,
    section[data-testid="stSidebar"] .stDownloadButton button[data-testid="stBaseButton-secondary"],
    section[data-testid="stSidebar"] [data-testid="stDownloadButton"] button {{
        background-color: #013A6B !important;
        border: 1.5px solid #5B8FE0 !important;
        color: #FFFFFF !important;
        border-radius: 10px !important;
        font-weight: 700 !important;
    }}
    section[data-testid="stSidebar"] .stDownloadButton > button *,
    section[data-testid="stSidebar"] [data-testid="stDownloadButton"] button * {{
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"] .stDownloadButton > button:hover,
    section[data-testid="stSidebar"] [data-testid="stDownloadButton"] button:hover {{
        background-color: #3B7CE8 !important;
        border-color: #3B7CE8 !important;
        color: #FFFFFF !important;
    }}

    /* Metricas - card com superficie suave e realce accent */
    div[data-testid="stMetric"] {{
        background-color: #F3F1EA;
        border: 1px solid #E8E5DD;
        border-left: 4px solid #3B7CE8;
        border-radius: 11px;
        padding: 1rem;
        box-shadow: 0 1px 4px rgba(0,0,0,.08);
    }}
    div[data-testid="stMetric"] [data-testid="stMetricValue"] {{
        color: #1B1B18 !important;
        font-weight: 800 !important;
    }}
    div[data-testid="stMetric"] [data-testid="stMetricLabel"] {{
        color: #6B6858 !important;
    }}

    /* Caixas de info/success alinhadas a paleta */
    [data-testid="stAlert"] {{ border-radius: 10px !important; }}

    /* Rodape do box lateral (sidebar) */
    .sidebar-footer {{
        margin-top: 1.25rem;
        padding-top: 0.9rem;
        border-top: 1px solid #2A5C94;
        text-align: center;
        font-family: 'Manrope', sans-serif;
        line-height: 1.4;
    }}
    .sidebar-footer .sf-area {{
        font-size: 0.72rem;
        font-weight: 700;
        color: #8FB4F2;
        margin-bottom: 2px;
    }}
    .sidebar-footer .sf-ons {{
        font-size: 0.72rem;
        font-weight: 600;
        color: #CFD4E0;
    }}
    .sidebar-footer .sf-ons strong {{ color: #FFFFFF !important; }}
    .sidebar-footer .sf-ver {{
        font-size: 0.68rem;
        font-weight: 600;
        color: #6E86AE;
        margin-top: 2px;
    }}

    /* --- Terminal de processamento (estilo shell/ssh, altura fixa + scroll interno) --- */
    .terminal-log {{
        background-color: #0C1420;
        border: 1px solid #1E2A3A;
        border-radius: 10px;
        padding: 12px 14px;
        height: 320px;
        overflow-y: auto;
        font-family: 'Consolas', 'Courier New', ui-monospace, monospace;
        font-size: 0.82rem;
        line-height: 1.5;
        color: #D6E2D6;
        box-shadow: inset 0 0 0 1px rgba(0,0,0,0.3);
        white-space: pre-wrap;
        word-break: break-word;
    }}
    .terminal-log .term-line {{
        color: #C8E6C9;
    }}
    .terminal-log .term-prompt {{
        color: #4FC3F7;
        font-weight: 700;
        margin-right: 6px;
        user-select: none;
    }}
    .terminal-log .term-cursor {{
        color: #4CAF50;
        animation: termblink 1s steps(1) infinite;
    }}
    @keyframes termblink {{ 50% {{ opacity: 0; }} }}
    /* Scrollbar discreta do terminal */
    .terminal-log::-webkit-scrollbar {{ width: 10px; }}
    .terminal-log::-webkit-scrollbar-track {{ background: #0C1420; }}
    .terminal-log::-webkit-scrollbar-thumb {{ background: #2A3B4F; border-radius: 6px; }}
    .terminal-log::-webkit-scrollbar-thumb:hover {{ background: #3B5068; }}

    /* ---- Abas estilo PROSPEC (botoes tipo pasta) ---- */
    .stTabs [data-baseweb="tab-list"] {{
        gap: 4px;
        border-bottom: 2px solid #F4511E;
        padding: 0;
    }}
    .stTabs [data-baseweb="tab"] {{
        height: auto;
        padding: 10px 22px;
        background: #E2E2E2;
        border: 1px solid #CFCFCF;
        border-bottom: none;
        border-radius: 8px 8px 0 0;
        color: #4A4A4A;
        font-weight: 700;
        font-size: 0.9rem;
        margin: 0;
        transition: background 0.15s ease, color 0.15s ease;
    }}
    .stTabs [data-baseweb="tab"]:hover {{
        background: #D4D4D4;
        color: #222;
    }}
    .stTabs [data-baseweb="tab"] p {{
        font-weight: 700 !important;
        font-size: 0.9rem !important;
        margin: 0 !important;
    }}
    .stTabs [data-baseweb="tab"][aria-selected="true"] {{
        background: #F4511E;
        border-color: #F4511E;
        color: #FFFFFF;
    }}
    .stTabs [data-baseweb="tab"][aria-selected="true"] p {{
        color: #FFFFFF !important;
    }}
    /* Esconder o sublinhado nativo do Streamlit */
    .stTabs [data-baseweb="tab-highlight"] {{
        display: none !important;
        background: transparent !important;
    }}
    .stTabs [data-baseweb="tab-border"] {{
        display: none !important;
    }}

    /* ---- Modal "Sobre" estilo Mapas Eletricos ---- */
    .about-card {{
        font-family: 'Manrope', sans-serif;
    }}
    .about-head {{
        display: flex;
        align-items: center;
        gap: 14px;
        margin-bottom: 18px;
    }}
    .about-head img {{
        width: 56px;
        height: 56px;
        border-radius: 12px;
        object-fit: contain;
        background: #0C1420;
        padding: 4px;
    }}
    .about-title {{
        font-size: 1.25rem;
        font-weight: 800;
        color: #F8FAFC;
        line-height: 1.1;
    }}
    .about-sub {{
        font-size: 0.9rem;
        color: #94A3B8;
        margin-top: 2px;
    }}
    .about-row {{
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 11px 2px;
        border-top: 1px solid rgba(148,163,184,0.18);
        font-size: 0.95rem;
    }}
    .about-row .k {{ color: #94A3B8; }}
    .about-row .v {{ color: #F8FAFC; font-weight: 800; }}
    .about-note {{
        margin-top: 16px;
        font-size: 0.85rem;
        color: #94A3B8;
        line-height: 1.5;
    }}
    .about-org {{
        margin-top: 14px;
        font-size: 0.82rem;
        color: #94A3B8;
        font-weight: 600;
    }}
    .about-notes {{
        margin-top: 14px;
        max-height: 230px;
        overflow-y: auto;
        padding-right: 6px;
    }}
    .about-notes .rel-ver {{
        font-size: 0.95rem;
        font-weight: 800;
        color: #F8FAFC;
        margin: 6px 0 8px;
    }}
    .about-notes .rel-date {{
        font-weight: 600;
        color: #94A3B8;
        font-size: 0.82rem;
    }}
    .about-notes .rel-group {{ margin-bottom: 12px; }}
    .about-notes .rel-title {{
        font-size: 0.78rem;
        font-weight: 800;
        text-transform: uppercase;
        letter-spacing: 0.6px;
        margin-bottom: 6px;
    }}
    .about-notes .rel-feat {{ color: #4FC3F7; }}
    .about-notes .rel-bug {{ color: #F4A261; }}
    .about-notes .rel-list {{
        margin: 0;
        padding-left: 0;
        list-style: none;
    }}
    .about-notes .rel-list li {{
        position: relative;
        padding-left: 18px;
        margin-bottom: 5px;
        font-size: 0.84rem;
        color: #CBD5E1;
        line-height: 1.45;
    }}
    .about-notes .rel-feat ~ .rel-list li::before,
    .about-notes .rel-group .rel-feat + .rel-list li::before {{ content: "+"; }}
    .about-notes .rel-list li::before {{
        content: "•";
        position: absolute;
        left: 2px;
        color: #64748B;
        font-weight: 800;
    }}
    .about-notes::-webkit-scrollbar {{ width: 8px; }}
    .about-notes::-webkit-scrollbar-track {{ background: transparent; }}
    .about-notes::-webkit-scrollbar-thumb {{ background: #334155; border-radius: 6px; }}
    /* Fundo escuro do dialog nativo do Streamlit */
    div[data-testid="stDialog"] div[role="dialog"] {{
        background: #1E242E;
        border: 1px solid rgba(148,163,184,0.18);
        border-radius: 16px;
    }}
    div[data-testid="stDialog"] div[role="dialog"] * {{
        color: #E2E8F0;
    }}
    /* Selectbox dentro do modal: fundo escuro + texto claro legivel */
    div[data-testid="stDialog"] [data-baseweb="select"] > div {{
        background-color: #0F141C !important;
        border-color: rgba(148,163,184,0.35) !important;
        color: #E2E8F0 !important;
    }}
    div[data-testid="stDialog"] [data-baseweb="select"] div {{
        color: #E2E8F0 !important;
    }}
    div[data-testid="stDialog"] [data-baseweb="select"] input {{
        color: #E2E8F0 !important;
    }}
    /* Placeholder e valor selecionado */
    div[data-testid="stDialog"] [data-baseweb="select"] [class*="placeholder"],
    div[data-testid="stDialog"] [data-baseweb="select"] [class*="singleValue"] {{
        color: #E2E8F0 !important;
    }}
    /* Botao Fechar azul estilo Mapas (mira pela key) */
    .st-key-about_close {{
        width: 100% !important;
    }}
    .st-key-about_close .stButton {{
        width: 100% !important;
    }}
    .st-key-about_close .stButton > div {{
        width: 100% !important;
    }}
    .st-key-about_close button {{
        background: #3B7CE8 !important;
        color: #FFFFFF !important;
        border: none !important;
        border-radius: 12px !important;
        font-weight: 800 !important;
        font-size: 1.05rem !important;
        padding: 14px 0 !important;
        width: 100% !important;
        min-height: 52px !important;
        box-shadow: none !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
    }}
    .st-key-about_close button p {{
        color: #FFFFFF !important;
        font-weight: 800 !important;
        font-size: 1.05rem !important;
        text-align: center !important;
        width: 100% !important;
    }}
    .st-key-about_close button:hover {{
        background: #2f66c4 !important;
    }}
    /* Botao da versao na sidebar: chip/pill discreto que abre o modal Sobre */
    .st-key-about_open {{
        text-align: center !important;
        margin-top: 12px !important;
    }}
    .st-key-about_open button {{
        background: rgba(255,255,255,0.06) !important;
        border: 1px solid rgba(159,180,214,0.28) !important;
        color: #B9CBE8 !important;
        font-size: 0.72rem !important;
        font-weight: 700 !important;
        letter-spacing: 0.2px !important;
        padding: 5px 14px !important;
        border-radius: 999px !important;
        box-shadow: none !important;
        cursor: pointer;
        min-height: 0 !important;
        height: auto !important;
        width: auto !important;
        margin: 0 auto !important;
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        transition: background 0.18s ease, border-color 0.18s ease, color 0.18s ease, transform 0.18s ease !important;
    }}
    .st-key-about_open button p {{
        color: #B9CBE8 !important;
        font-size: 0.72rem !important;
        font-weight: 700 !important;
        letter-spacing: 0.2px !important;
        margin: 0 !important;
    }}
    .st-key-about_open button:hover {{
        background: rgba(59,124,232,0.22) !important;
        border-color: rgba(59,124,232,0.6) !important;
        color: #FFFFFF !important;
        transform: translateY(-1px) !important;
    }}
    .st-key-about_open button:hover p {{
        color: #FFFFFF !important;
    }}
    .st-key-about_open button:focus {{
        box-shadow: none !important;
        border-color: rgba(59,124,232,0.6) !important;
    }}
    .st-key-about_open button:active {{
        transform: translateY(0) !important;
    }}

    /* ---- Botao-icone de HISTORICO no cabecalho (relogio branco) ---- */
    .st-key-hist_open {{
        position: fixed !important;
        top: 10px !important;
        right: 230px !important;   /* mais distante do logo onstec */
        z-index: 1000000 !important;
        width: 36px !important;
        min-width: 36px !important;
        margin: 0 !important;
    }}
    .st-key-hist_open button {{
        position: relative !important;
        width: 36px !important;
        height: 36px !important;
        min-height: 36px !important;
        padding: 0 !important;
        border: none !important;
        border-radius: 9px !important;              /* quadrado arredondado */
        background-color: #F4511E !important;       /* laranja padrão do Upload */
        box-shadow: 0 1px 3px rgba(0,0,0,0.25) !important;
        transition: background-color 0.15s ease, transform 0.15s ease !important;
        cursor: pointer;
        overflow: hidden !important;
    }}
    /* O relogio como pseudo-elemento centralizado (independe do conteudo do botao) */
    .st-key-hist_open button::before {{
        content: "" !important;
        position: absolute !important;
        top: 50% !important;
        left: 50% !important;
        transform: translate(-50%, -50%) !important;
        width: 20px !important;
        height: 20px !important;
        background-image: url("data:image/png;base64,{_hist_b64}") !important;
        background-repeat: no-repeat !important;
        background-position: center center !important;
        background-size: contain !important;
    }}
    /* esconde qualquer conteudo interno do botao (label) para nao deslocar */
    .st-key-hist_open button > * {{ display: none !important; }}
    .st-key-hist_open button:hover {{
        background-color: #c2410c !important;        /* hover (igual Upload) */
        transform: translateY(-1px) !important;
    }}
    .st-key-hist_open button p {{ display: none !important; }}
    .st-key-hist_open button:focus {{ box-shadow: none !important; }}

    /* ---- Botao-icone HOME no cabecalho (a esquerda do historico) ---- */
    .st-key-home_open {{
        position: fixed !important;
        top: 10px !important;
        right: 278px !important;   /* ~44px a esquerda do historico (230) */
        z-index: 1000000 !important;
        width: 36px !important;
        min-width: 36px !important;
        margin: 0 !important;
    }}
    .st-key-home_open button {{
        position: relative !important;
        width: 36px !important;
        height: 36px !important;
        min-height: 36px !important;
        padding: 0 !important;
        border: none !important;
        border-radius: 9px !important;
        background-color: #F4511E !important;
        box-shadow: 0 1px 3px rgba(0,0,0,0.25) !important;
        transition: background-color 0.15s ease, transform 0.15s ease !important;
        cursor: pointer;
        overflow: hidden !important;
    }}
    .st-key-home_open button::before {{
        content: "" !important;
        position: absolute !important;
        top: 50% !important;
        left: 50% !important;
        transform: translate(-50%, -50%) !important;
        width: 20px !important;
        height: 20px !important;
        background-image: url("data:image/png;base64,{_home_b64}") !important;
        background-repeat: no-repeat !important;
        background-position: center center !important;
        background-size: contain !important;
    }}
    .st-key-home_open button > * {{ display: none !important; }}
    .st-key-home_open button:hover {{
        background-color: #c2410c !important;
        transform: translateY(-1px) !important;
    }}
    .st-key-home_open button p {{ display: none !important; }}
    .st-key-home_open button:focus {{ box-shadow: none !important; }}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Subtitulo
# ---------------------------------------------------------------------------
st.markdown(
    "<p style='margin: 0; padding: 0;'>Cálculo de Curtailment — Upload dos arquivos, processamento, visualização e download do resultado.</p>",
    unsafe_allow_html=True
)
st.markdown("<hr style='margin-top: 0.5rem; margin-bottom: 0.5rem;'>", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Colunas esperadas por arquivo
# ---------------------------------------------------------------------------
EXPECTED_COLUMNS = {
    "carga": ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS",
              "PERFIL", "OCORRENCIA_CENARIO", "VALOR", "PATAMAR"],
    "gerns": ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS",
              "CENARIO", "FONTE", "Geracao_Min", "Geracao_Max"],
    "gersim": ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS",
               "CENARIO", "FONTE", "Geracao_Min", "Geracao_Max"],
    "limites": [
        "CASO", "DATA", "ANO", "MES", "HORA", "PATAMAR", "VALOR",
        "SUBSISTEMA_DE1", "SUBSISTEMA_PARA1",
        "SUBSISTEMA_DE2", "SUBSISTEMA_PARA2",
    ],
    "mmgd": ["CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS",
             "CENARIO", "FONTE", "Geracao_Min", "Geracao_Max"],
}

REQUIRED_FILES = {
    "carga": "carga.csv",
    "gerns": "gerns.csv",
    "gersim": "gersim.csv",
    "limites": "limites.csv",
    "mmgd": "mmgd.csv",
}


def catalogar_arquivos_saida(output_dir: Path, arquivos: list[Path]) -> list[dict[str, object]]:
    """Organiza apenas os Parquets da estrutura subsistema/ano/mes."""
    registros = []
    subsistemas_validos = {"SIN", "SUDESTE", "SUL", "NORDESTE", "NORTE"}
    for arquivo in arquivos:
        partes = arquivo.relative_to(output_dir).parts
        if len(partes) not in {3, 4}:
            continue
        subsistema, ano = partes[0], partes[1]
        if subsistema not in subsistemas_validos or not ano.isdigit():
            continue
        mes = partes[2] if len(partes) == 4 else None
        if mes is not None and not mes.isdigit():
            continue
        registros.append({
            "path": arquivo,
            "subsistema": subsistema,
            "ano": int(ano),
            "mes": int(mes) if mes is not None else None,
            "nome": arquivo.name,
            "tamanho_mb": arquivo.stat().st_size / 1024 / 1024,
        })
    return sorted(
        registros,
        key=lambda item: (
            str(item["subsistema"]),
            int(item["ano"]),
            -1 if item["mes"] is None else int(item["mes"]),
            str(item["nome"]),
        ),
    )

# ---------------------------------------------------------------------------
# Sidebar — Upload
# ---------------------------------------------------------------------------
st.sidebar.header("Arquivos de Entrada")

uploaded = {}
all_ok = True
errors = []

# Diretorio de templates
_template_dir = Path(__file__).parent.parent / "template"

for key, filename in REQUIRED_FILES.items():
    # Nome do arquivo
    st.sidebar.markdown(f"**{filename}**")

    # Botao de Upload
    file = st.sidebar.file_uploader(f"Upload {filename}", type=["csv"], key=f"up_{key}", label_visibility="collapsed")

    # Texto de limite em portugues (o original do Streamlit em ingles fica escondido via CSS)
    st.sidebar.markdown(
        "<div class='upload-hint'>Limite 200MB por arquivo • CSV</div>",
        unsafe_allow_html=True,
    )

    # Botao de download do template — logo ABAIXO do Upload
    template_path = _template_dir / filename
    if template_path.exists():
        with open(template_path, "rb") as _tf:
            st.sidebar.download_button(
                label=f"⬇ Baixar modelo {filename}",
                data=_tf.read(),
                file_name=filename,
                mime="text/csv",
                key=f"tmpl_{key}",
                help=f"Baixar a planilha modelo de {filename} com as colunas esperadas",
                use_container_width=True,
            )

    if file:
        try:
            header = pd.read_csv(file, nrows=0)
            file.seek(0)
            missing = [c for c in EXPECTED_COLUMNS.get(key, []) if c not in header.columns]
            if missing:
                st.sidebar.error(f"Colunas faltando: {', '.join(missing)}")
                errors.append(f"**{filename}**: faltando {', '.join(missing)}")
                all_ok = False
            else:
                uploaded[key] = file
                st.sidebar.success(f"{filename} OK")
        except Exception as e:
            st.sidebar.error(f"Erro: {e}")
            all_ok = False
    else:
        all_ok = False

# Rodape ao final da sidebar (box lateral)
st.sidebar.markdown(
    """
    <div class="sidebar-footer">
        <div class="sf-area">Gerência de Estudos Energéticos</div>
        <div class="sf-ons"><strong>ONS</strong> — Operador Nacional do Sistema Elétrico</div>
    </div>
    """,
    unsafe_allow_html=True,
)


# --- Modal "Sobre" (estilo Mapas Eletricos) ---
APP_VERSION = _release_info.get("version", "1.0.0")


@st.dialog("Sobre")
def _show_about_dialog():

    _icon_html = (
        f'<img src="data:image/png;base64,{_app_icon_b64}" alt="icone"/>'
        if _app_icon_b64 else ""
    )

    app_name = _html.escape(_release_info.get("app_name", "Ferramenta de Prospecção de Curtailment"))
    subtitle = _html.escape(_release_info.get("subtitle", ""))
    version = _html.escape(str(_release_info.get("version", APP_VERSION)))
    # Plataforma: detecta a arquitetura real em runtime (nao depende de valor fixo)
    import platform as _platform
    _mach = _platform.machine().upper()
    _arch_map = {"AMD64": "Windows x64", "X86_64": "Windows x64",
                 "ARM64": "Windows ARM64", "X86": "Windows x86"}
    _plat_detected = _arch_map.get(_mach, f"Windows ({_mach})")
    platform = _html.escape(str(_release_info.get("platform") or _plat_detected))
    if str(_release_info.get("platform", "")).strip().lower() in ("", "win32", "auto"):
        platform = _html.escape(_plat_detected)
    area = _html.escape(_release_info.get("area", ""))
    org = _html.escape(_release_info.get("org", ""))

    # Monta as secoes de release notes (features / bugs) a partir do arquivo externo
    releases = _release_info.get("releases", [])
    notes_html = ""
    for rel in releases:
        rv = _html.escape(str(rel.get("version", "")))
        rd = _html.escape(str(rel.get("date", "")))
        notes_html += f'<div class="rel-ver">Versão {rv}'
        if rd:
            notes_html += f' <span class="rel-date">· {rd}</span>'
        notes_html += "</div>"

        feats = rel.get("features", [])
        if feats:
            notes_html += '<div class="rel-group"><div class="rel-title rel-feat">Novidades</div><ul class="rel-list">'
            for it in feats:
                notes_html += f"<li>{_html.escape(str(it))}</li>"
            notes_html += "</ul></div>"

        bugs = rel.get("bugs", [])
        if bugs:
            notes_html += '<div class="rel-group"><div class="rel-title rel-bug">Correções</div><ul class="rel-list">'
            for it in bugs:
                notes_html += f"<li>{_html.escape(str(it))}</li>"
            notes_html += "</ul></div>"

    st.markdown(
        f"""
        <div class="about-card">
            <div class="about-head">
                {_icon_html}
                <div>
                    <div class="about-title">{app_name}</div>
                    <div class="about-sub">{subtitle}</div>
                </div>
            </div>
            <div class="about-row"><span class="k">Versão</span><span class="v">{version}</span></div>
            <div class="about-row"><span class="k">Plataforma</span><span class="v">{platform}</span></div>
            <div class="about-row"><span class="k">Área</span><span class="v">{area}</span></div>
            <div class="about-org">{org}</div>
            <div class="about-notes">{notes_html}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
    _bc1, _bc2, _bc3 = st.columns([1, 2, 1])
    with _bc2:
        if st.button("Fechar", key="about_close", width="stretch"):
            st.rerun()


# --- Modal "Histórico de execuções" ---
@st.dialog("Histórico de execuções")
def _show_history_dialog():
    _out = Path(__file__).parent.parent / "output"
    _tem_atual = (_out / "curtailment_SIN.parquet").exists()
    try:
        _hist = curtailment.listar_historico()
    except Exception:
        _hist = []

    _opc = {}  # rotulo -> "__atual__" | nome_backup
    if _tem_atual:
        _opc["Execução atual (última processada)"] = "__atual__"
    for _h in _hist:
        _rot = _h.get("data", _h["pasta"])
        if _h.get("caso"):
            _rot += f" · {_h['caso']}"
        if _h.get("tempo_execucao"):
            _rot += f" · {_h['tempo_execucao']}"
        _rot += f" · {_h.get('n_arquivos', 0)} arq."
        _opc[_rot] = _h["pasta"]

    if not _opc:
        st.info("Nenhuma execução disponível ainda. Processe um caso para gerar resultados.")
        return

    st.caption("Selecione uma execução para visualizar seus resultados:")
    _esc = st.selectbox("Execução", options=["— selecione —"] + list(_opc.keys()),
                        key="hist_select_modal", label_visibility="collapsed")
    if _esc != "— selecione —":
        if st.button("Carregar execução", type="primary", width="stretch", key="hist_load_modal"):
            _alvo = _opc[_esc]
            _ok = True
            _tempo = ""
            if _alvo == "__atual__":
                _tempo = st.session_state.get("execution_time", "")
            else:
                _ok = curtailment.restaurar_historico_para_output(_alvo)
                for _h in _hist:
                    if _h.get("pasta") == _alvo:
                        _tempo = _h.get("tempo_execucao", "")
                        break
            if _ok:
                st.cache_data.clear()
                # Reaproveita a MESMA tela de pós-processamento (Resultado + Downloads
                # + visualizações). Marca que veio do histórico para o botão final
                # ser "Voltar" (sem re-arquivar).
                st.session_state["processing_done"] = True
                st.session_state["viz_from_history"] = True
                st.session_state["execution_time"] = _tempo
                st.rerun()
            else:
                st.error("Não foi possível carregar a execução selecionada.")


# Botao-icone de HISTORICO (posicionado no cabecalho via CSS .st-key-hist_open)
if st.button(" ", key="hist_open", help="Histórico de execuções"):
    _show_history_dialog()

# Botao-icone de HOME (volta a tela inicial). Se estava visualizando um histórico,
# apenas limpa a visualização (não apaga nada). Senão, não faz nada disruptivo.
if st.button(" ", key="home_open", help="Tela inicial"):
    # limpa a visualização de histórico (volta à tela de trabalho), preservando
    # um eventual processamento em memória não é necessário aqui — o Home é para
    # "voltar ao início". Remove o estado de visualização do histórico.
    if st.session_state.get("viz_from_history", False):
        try:
            curtailment.clear_output_directory()
        except Exception:
            pass
    for _k in ("processing_done", "viz_from_history", "show_previous_viz",
               "execution_time", "viz_execution_time", "result_preview", "result_shape"):
        st.session_state.pop(_k, None)
    try:
        st.cache_data.clear()
    except Exception:
        pass
    st.rerun()


# Linha da versao como botao discreto que abre o modal (centralizado via colunas)
_vc1, _vc2, _vc3 = st.sidebar.columns([1, 8, 1])
with _vc2:
    if st.button(f"ⓘ  Curtailment · v{APP_VERSION}", key="about_open",
                 help="Sobre o aplicativo"):
        _show_about_dialog()

# ---------------------------------------------------------------------------
# Area principal
# ---------------------------------------------------------------------------
if errors:
    st.error("Erros de validacao nos arquivos")
    for e in errors:
        st.markdown(f"- {e}")
    st.stop()

# ---------------------------------------------------------------------------
# Verificar se ja existem resultados anteriores
# ---------------------------------------------------------------------------
_output_dir = Path(__file__).parent.parent / "output"
_has_previous_results = (_output_dir / "curtailment_SIN.parquet").exists()

# O acesso ao histórico de execuções foi movido para o ícone de histórico no
# cabeçalho (abre um modal). A tela principal fica limpa.

# Se o usuário está visualizando uma execução carregada do histórico, pula a
# etapa de upload (não precisa dos CSVs de entrada) e vai direto aos resultados.
_viz_hist = st.session_state.get("processing_done", False) and st.session_state.get("viz_from_history", False)

if not all_ok and not _viz_hist:
    st.info("Faca upload dos 5 arquivos CSV na barra lateral para iniciar.")
    missing = [v for k, v in REQUIRED_FILES.items() if k not in uploaded]
    if missing and len(missing) < 5:
        st.warning(f"Faltando: **{', '.join(missing)}**")
    st.stop()

if not _viz_hist:
    st.success("Todos os 5 arquivos carregados e validados!")

    # ---------------------------------------------------------------------------
    # Visualização dos Dados de Entrada
    # ---------------------------------------------------------------------------
    import input_preview
    input_preview.render_input_preview(uploaded)

    st.divider()

# ---------------------------------------------------------------------------
# Processamento
# ---------------------------------------------------------------------------

# Inicializar estado de processamento
if "processing_done" not in st.session_state:
    st.session_state["processing_done"] = False
if "result_preview" not in st.session_state:
    st.session_state["result_preview"] = None
if "result_shape" not in st.session_state:
    st.session_state["result_shape"] = None
if "is_running" not in st.session_state:
    st.session_state["is_running"] = False

# Botao para executar (so mostra se ainda nao processou E nao e visualizacao de historico).
# Fica DESABILITADO enquanto um processamento estiver em execução (is_running),
# evitando cliques repetidos / disparos concorrentes.
# O clique NAO inicia o processamento direto: abre um modal onde o usuario
# confirma/ajusta o numero de processos paralelos (auto-sugerido por CPU + RAM).
def _abrir_config_execucao():
    st.session_state["show_config_modal"] = True

if "show_config_modal" not in st.session_state:
    st.session_state["show_config_modal"] = False
if "n_workers_escolhido" not in st.session_state:
    st.session_state["n_workers_escolhido"] = 0  # 0 = ainda nao escolhido


@st.dialog("Configuração da execução")
def _show_config_execucao_dialog():
    """Modal exibido ao clicar em Executar: mostra CPU/RAM e deixa o usuario
    escolher o numero de processos paralelos (com sugestao automatica)."""
    _sugerido, _info = _calcular_workers()
    _cpu = os.cpu_count() or 2

    # CSS local: garante legibilidade dentro do modal (fundo escuro) — as metricas
    # nativas do Streamlit herdariam o tema claro dos cards e ficariam ilegiveis.
    st.markdown(
        """
        <style>
        .cfg-grid { display:flex; gap:12px; margin:6px 0 10px 0; }
        .cfg-card {
            flex:1; background:#0F141C; border:1px solid #2A3B4F; border-radius:10px;
            padding:12px 14px;
        }
        .cfg-card .lbl { color:#9FB3C8; font-size:0.78rem; margin-bottom:2px; }
        .cfg-card .val { color:#FFFFFF; font-size:1.6rem; font-weight:700; line-height:1.1; }
        .cfg-note { color:#C7D2DE; font-size:0.82rem; margin-bottom:4px; }
        /* Botao secundario (Cancelar) dentro do modal: texto escuro legivel */
        div[data-testid="stDialog"] button[kind="secondary"] {
            background:#E2E8F0 !important;
            color:#0F141C !important;
            border:1px solid #94A3B8 !important;
            font-weight:600 !important;
        }
        div[data-testid="stDialog"] button[kind="secondary"]:hover {
            background:#CBD5E1 !important;
            color:#0F141C !important;
        }
        div[data-testid="stDialog"] button[kind="secondary"] p {
            color:#0F141C !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    _mem_val = f"{_info['livre_gb']:.1f} GB" if _info["livre_gb"] > 0 else "n/d"
    st.markdown(
        f"""
        <div class="cfg-note"><b>Recursos detectados nesta máquina</b></div>
        <div class="cfg-grid">
          <div class="cfg-card"><div class="lbl">CPUs</div><div class="val">{_cpu}</div></div>
          <div class="cfg-card"><div class="lbl">Memória livre</div><div class="val">{_mem_val}</div></div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if _info["livre_gb"] > 0:
        st.markdown(
            f"<div class='cfg-note'>Cada processo consome ~{_RAM_POR_WORKER_GB:.1f} GB. "
            f"Limite por CPU: {_info['teto_cpu']} · limite por memória: {_info['teto_ram']}. "
            f"Sugestão automática: <b>{_sugerido}</b> (limitado por {_info['motivo']}).</div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f"<div class='cfg-note'>Não foi possível medir a memória livre; "
            f"sugestão baseada na CPU: <b>{_sugerido}</b> processo(s).</div>",
            unsafe_allow_html=True,
        )

    _opcoes = list(range(1, _info["teto_cpu"] + 1))
    _default_idx = _opcoes.index(_sugerido) if _sugerido in _opcoes else 0
    _escolha = st.selectbox(
        "Número de processos paralelos",
        _opcoes,
        index=_default_idx,
        help="Mais processos = mais rápido, porém mais memória. "
             "Se a máquina tiver pouca RAM livre, use menos processos para evitar travamentos.",
    )
    if _info["livre_gb"] > 0 and _escolha > _info["teto_ram"]:
        st.warning(
            f"Com {_escolha} processos (~{_escolha * _RAM_POR_WORKER_GB:.1f} GB) e apenas "
            f"{_info['livre_gb']:.1f} GB livres, há risco de lentidão/travamento por falta de memória."
        )

    b1, b2 = st.columns(2)
    with b1:
        if st.button("Iniciar processamento", type="primary", width="stretch"):
            st.session_state["n_workers_escolhido"] = int(_escolha)
            st.session_state["show_config_modal"] = False
            st.session_state["is_running"] = True
            st.rerun()
    with b2:
        if st.button("Cancelar", width="stretch"):
            st.session_state["show_config_modal"] = False
            st.rerun()


if not st.session_state["processing_done"] and not _viz_hist:
    run_button = st.button(
        "Executar Algoritmo de Curtailment",
        type="primary",
        width="stretch",
        disabled=st.session_state["is_running"],
        on_click=_abrir_config_execucao,
    )
else:
    run_button = False

# Abre o modal de configuracao quando solicitado (e ainda nao esta processando)
if st.session_state.get("show_config_modal") and not st.session_state["is_running"]:
    _show_config_execucao_dialog()

# IMPORTANTE: o processamento e disparado por is_running (persistido em
# session_state), NAO pelo retorno do botao. Assim, se o Streamlit fizer um
# rerun no meio do processamento (ex.: reconexao de websocket em execucoes
# longas), o bloco abaixo volta a renderizar o terminal + barra e re-executa,
# em vez de "sumir" e voltar ao botao.
if st.session_state["is_running"]:

    # -------------------------------------------------------------------
    # Terminal de processamento (criado JA no inicio para capturar TODAS
    # as mensagens — leitura, validacao, periodos — dentro do log).
    # -------------------------------------------------------------------
    st.markdown("### Processamento")
    log_area = st.empty()
    progress_bar = st.progress(0, text="Iniciando...")
    log_lines: list[str] = []

    def log(msg: str):
        log_lines.append(msg)
        linhas_html = "".join(
            f"<div class='term-line'><span class='term-prompt'>$</span> {_html.escape(line)}</div>"
            for line in log_lines
        )
        cursor = "<div class='term-line'><span class='term-prompt'>$</span> <span class='term-cursor'>&#9608;</span></div>"
        log_area.markdown(
            f"<div class='terminal-log' id='terminal-log'>{linhas_html}{cursor}</div>",
            unsafe_allow_html=True,
        )

    # -------------------------------------------------------------------
    # Leitura dos CSVs (mensagens no terminal)
    # -------------------------------------------------------------------
    progress_bar.progress(0.02, text="Lendo arquivos CSV...")
    log("Lendo arquivos CSV...")
    carga = pd.read_csv(uploaded["carga"], dtype=curtailment.DTYPES_CARGA)
    gerns = pd.read_csv(uploaded["gerns"], dtype=curtailment.DTYPES_GEN)
    gersim = pd.read_csv(uploaded["gersim"], dtype=curtailment.DTYPES_GEN)
    limites = pd.read_csv(uploaded["limites"], low_memory=False)
    mmgd = pd.read_csv(uploaded["mmgd"], dtype=curtailment.DTYPES_GEN)

    # Converte floats para float32 para otimizar memória e tempo (sem arredondamento)
    carga = curtailment.downcast_float64_cols(carga)
    gerns = curtailment.downcast_float64_cols(gerns)
    gersim = curtailment.downcast_float64_cols(gersim)
    mmgd = curtailment.downcast_float64_cols(mmgd)
    log(f"Arquivos lidos: carga {carga.shape[0]:,} linhas, gerns {gerns.shape[0]:,}, gersim {gersim.shape[0]:,}, mmgd {mmgd.shape[0]:,}, limites {limites.shape[0]:,}")

    # -------------------------------------------------------------------
    # Validacao de dados (mensagens no terminal)
    # -------------------------------------------------------------------
    progress_bar.progress(0.04, text="Validando dados...")
    log("Validando dados (formato, datas, CODSUBS, limites)...")
    validation_errors = curtailment.validate_input_dataframes(
        carga=carga,
        gerns=gerns,
        gersim=gersim,
        limites=limites,
        mmgd=mmgd,
    )

    # Validar fontes esperadas nos arquivos de geração (aviso informativo, não bloqueia)
    fontes_esperadas = {"EOL", "UFV", "UHE", "UTE", "PCH", "PCT", "MMGD"}
    fontes_encontradas = set()
    for df in [gerns, gersim, mmgd]:
        if "FONTE" in df.columns:
            fontes_encontradas.update(df["FONTE"].dropna().astype(str).unique())
    fontes_faltando = fontes_esperadas - fontes_encontradas
    if fontes_faltando:
        log(f"[AVISO] Fontes ausentes: {', '.join(sorted(fontes_faltando))} — processamento continua com valor 0 para elas.")

    if validation_errors:
        log("[ERRO] Erros de validacao nos dados:")
        for ve in validation_errors:
            log(f"   - {ve}")
        log("Corrija os arquivos e faca o upload novamente.")
        st.error("Erros de validação encontrados — veja o log acima.")
        st.stop()

    progress_bar.progress(0.05, text="Validação de dados concluída")
    log("Validação de dados concluída.")

    try:
        t_inicio = time.time()

        # Extrair períodos
        progress_bar.progress(0.06, text="Identificando períodos...")
        periodos = curtailment.get_unique_periods(carga, gerns, gersim, mmgd)
        total_periodos = len(periodos)
        log(f"Identificados {total_periodos} períodos para processar")

        # Limpar output anterior
        curtailment.clear_output_directory()

        # =============================================================
        # FASE 1 — Processamento dos periodos (0% -> 70%)
        # =============================================================
        # Numero de processos definido pelo usuario no modal de configuracao.
        # Fallback para a sugestao automatica caso o estado nao esteja setado.
        _n_workers = st.session_state.get("n_workers_escolhido", 0)
        _sugerido, _wk_info = _calcular_workers()
        if not _n_workers or _n_workers < 1:
            _n_workers = _sugerido
        _usou_paralelo = False
        _FASE1 = 0.70  # processamento ocupa ate 70% da barra

        # Informa no terminal quantos workers e com base em que recursos
        if _wk_info["livre_gb"] > 0:
            log(f"Recursos: {_wk_info['teto_cpu']} CPU úteis · "
                f"{_wk_info['livre_gb']:.1f} GB de memória livre "
                f"(~{_RAM_POR_WORKER_GB:.1f} GB/processo · sugestão automática: {_sugerido}).")
        else:
            log(f"Recursos: {_wk_info['teto_cpu']} CPU úteis · "
                f"memória livre não medida (sugestão automática: {_sugerido}).")
        log(f"Usando {_n_workers} processo(s) paralelo(s) conforme configuração da execução.")

        # Paralelizacao com ProcessPoolExecutor (modo wide). Funciona no exe graças
        # ao multiprocessing.freeze_support() no launcher. Fallback para sequencial
        # se qualquer coisa falhar.
        _permitir_paralelo = True

        try:
            if not _permitir_paralelo:
                raise RuntimeError("paralelização desativada")
            import parallel_runner
            progress_bar.progress(0.08, text=f"Fase 1/2 · Preparando dados para {_n_workers} processos...")
            log(f"Fase 1/2 — Processando {total_periodos} períodos em paralelo ({_n_workers} processos)...")
            _t_fase1 = time.time()

            def _prep(etapa):
                progress_bar.progress(0.09, text=f"Fase 1/2 · Preparando dados ({etapa})...")
                log(f"  preparando: {etapa}")

            _primeiro = {"flag": True}

            def _prog(feitos, total):
                if _primeiro["flag"]:
                    _primeiro["flag"] = False
                frac = feitos / total if total else 0
                progress_bar.progress(min(0.10 + frac * (_FASE1 - 0.10), _FASE1),
                                      text=f"Fase 1/2 · Períodos processados: {feitos}/{total}")
                log(f"  Período {feitos}/{total} concluído "
                    f"({(time.time()-_t_fase1):.0f}s decorridos)")

            # aviso de que o processamento comecou (cada periodo com muitas series demora)
            log(f"  Dados preparados. Processando os {total_periodos} períodos "
                f"(com muitas séries, cada período leva ~1-2 min; aguarde o 1º concluir)...")

            parallel_runner.process_all_periods_from_dataframes(
                carga, gerns, gersim, limites, mmgd,
                curtailment.OUTPUT_DIR, periodos,
                max_workers=_n_workers, progress_cb=_prog, prep_cb=_prep,
            )
            _usou_paralelo = True
            log(f"Fase 1/2 concluída em {(time.time()-_t_fase1):.0f}s "
                f"(processamento paralelo de {total_periodos} períodos)")
        except Exception as _e_par:
            if _permitir_paralelo:
                log(f"[AVISO] Paralelização indisponível ({_e_par}). Usando modo sequencial.")
            else:
                log("Processando em modo sequencial (otimizado)...")

        if not _usou_paralelo:
            # Fallback sequencial (wide)
            log(f"Fase 1/2 — Processando {total_periodos} períodos (sequencial)...")
            _t_fase1 = time.time()
            writers = curtailment.IncrementalParquetWriters(curtailment.OUTPUT_DIR)
            for idx, (ano, mes) in enumerate(periodos, 1):
                progress_bar.progress(min((idx/total_periodos) * _FASE1, _FASE1),
                                      text=f"Fase 1/2 · Processando {mes:02d}/{ano} ({idx}/{total_periodos})")
                log(f"  Período {idx}/{total_periodos}: {mes:02d}/{ano}")
                curtailment.process_single_period(
                    carga, gerns, gersim, limites, mmgd, ano, mes, writers=writers,
                    formato_wide=True
                )
            writers.close_all()
            log(f"Fase 1/2 concluída em {(time.time()-_t_fase1):.0f}s (sequencial)")

        # =============================================================
        # FASE 2 — Agregações / curvas de permanência (70% -> 100%)
        # =============================================================
        log("Fase 2/2 — Gerando agregações e curvas de permanência...")
        progress_bar.progress(_FASE1, text="Fase 2/2 · Iniciando agregações...")
        import probabilistic
        _t_fase2 = time.time()

        def _prog_prob(feitos, total, subsistema, periodo):
            # feitos/total em MESES (granular). periodo = "MM/AAAA".
            frac = feitos / total if total else 0
            # barra: status atual (ultima etapa)
            progress_bar.progress(min(_FASE1 + frac * (1.0 - _FASE1), 1.0),
                                  text=f"Fase 2/2 · Agregações: {subsistema} · {periodo} ({feitos}/{total})")
            # log: registra TODAS as etapas (rastreavel; o terminal tem scroll)
            log(f"  Agregações: {subsistema} · {periodo} "
                f"({feitos}/{total} · {(time.time()-_t_fase2):.0f}s)")

        probabilistic.executar_todas_etapas(progress_cb=_prog_prob)
        log(f"Fase 2/2 concluída em {(time.time()-_t_fase2):.0f}s")

        # Cálculo do tempo total
        duracao = time.time() - t_inicio
        minutos = int(duracao // 60)
        segundos = duracao % 60
        tempo_str = f"{minutos}m {segundos:.1f}s" if minutos > 0 else f"{segundos:.2f}s"

        log(f"Tempo total de execução das rotinas: {tempo_str}")
        progress_bar.progress(1.0, text=f"Processamento concluído em {tempo_str}!")

        # Salvar estado
        st.cache_data.clear()
        st.session_state["execution_time"] = tempo_str
        st.session_state["processing_done"] = True
        st.session_state["is_running"] = False
        st.session_state["n_workers_escolhido"] = 0
        st.session_state["show_config_modal"] = False

    except Exception as e:
        # Garantir fechamento dos writers em caso de erro
        if 'writers' in locals():
            writers.close_all()
        st.session_state["is_running"] = False
        st.session_state["n_workers_escolhido"] = 0
        st.session_state["show_config_modal"] = False
        progress_bar.progress(1.0, text="Erro no processamento!")
        st.error(f"**Erro:**\n\n```\n{e}\n```")
        import traceback
        with st.expander("Detalhes do erro"):
            st.code(traceback.format_exc())

# ---------------------------------------------------------------------------
# Mostrar resultados (se processamento foi concluido)
# ---------------------------------------------------------------------------
if st.session_state.get("processing_done", False):
    st.divider()
    st.markdown("### Resultado")
    
    # Contar arquivos gerados na nova estrutura hierarquica
    output_dir = Path(__file__).parent.parent / "output"
    
    # Contar arquivos totais recursivamente
    todos_parquets = list(output_dir.rglob("*.parquet"))
    total_mb_all = sum(f.stat().st_size / 1024 / 1024 for f in todos_parquets)
    arquivos_saida = catalogar_arquivos_saida(output_dir, todos_parquets)

    if st.session_state.get("execution_time"):
        m_col1, m_col2 = st.columns(2)
        m_col1.metric("Arquivos gerados", f"{len(todos_parquets)} ({total_mb_all:.1f} MB)")
        m_col2.metric("Tempo de Execução", f"⏱️ {st.session_state['execution_time']}")
    else:
        st.metric("Arquivos gerados", f"{len(todos_parquets)} ({total_mb_all:.1f} MB)")

    # -------------------------------------------------------------------
    # Downloads sob demanda. Nao carrega o conteudo de todos os Parquets em
    # memoria a cada rerun: somente o arquivo selecionado e lido.
    # -------------------------------------------------------------------
    st.markdown("### Downloads")
    st.caption("Arquivos organizados por Subsistema / Ano / Mês")
    if arquivos_saida:
        c1, c2, c3 = st.columns(3)
        subsistemas = sorted({str(item["subsistema"]) for item in arquivos_saida})
        subsistema = c1.selectbox("Subsistema", subsistemas, key="download_subsistema")

        arquivos_subsistema = [
            item for item in arquivos_saida if item["subsistema"] == subsistema
        ]
        anos = sorted({int(item["ano"]) for item in arquivos_subsistema})
        ano = c2.selectbox("Ano", anos, key="download_ano")

        arquivos_ano = [item for item in arquivos_subsistema if item["ano"] == ano]
        escopos = ["Arquivos anuais"] + [
            f"Mês {mes:02d}"
            for mes in sorted({int(item["mes"]) for item in arquivos_ano if item["mes"] is not None})
        ]
        escopo = c3.selectbox("Período", escopos, key="download_periodo")

        if escopo == "Arquivos anuais":
            arquivos_periodo = [item for item in arquivos_ano if item["mes"] is None]
        else:
            mes = int(escopo.split()[-1])
            arquivos_periodo = [item for item in arquivos_ano if item["mes"] == mes]

        if arquivos_periodo:
            arquivos_por_nome = {str(item["nome"]): item for item in arquivos_periodo}
            nome_arquivo = st.selectbox("Arquivo", sorted(arquivos_por_nome), key="download_arquivo")
            arquivo = arquivos_por_nome[nome_arquivo]
            path_arquivo = Path(str(arquivo["path"]))
            with open(path_arquivo, "rb") as file_handle:
                st.download_button(
                    label=f"Baixar {nome_arquivo} ({arquivo['tamanho_mb']:.2f} MB)",
                    data=file_handle.read(),
                    file_name=nome_arquivo,
                    mime="application/octet-stream",
                    key=f"download_{path_arquivo.relative_to(output_dir)}",
                    width="stretch",
                )
        else:
            st.info("Nao ha arquivos para o periodo selecionado.")
    else:
        st.info("Nenhum arquivo hierarquico disponivel para download.")
    
    st.success(f"**{len(todos_parquets)} arquivos** gerados em `{output_dir}` ({total_mb_all:.1f} MB total)")

    # -------------------------------------------------------------------
    # Visualizacoes
    # -------------------------------------------------------------------
    st.divider()
    import visualizations
    visualizations.render_visualizations()
    
    # -------------------------------------------------------------------
    # Botao final: "Voltar" (se veio do histórico) ou "Limpar Resultados"
    # (se foi um processamento real). Em ambos, volta à tela principal limpa.
    # -------------------------------------------------------------------
    st.divider()
    _veio_do_historico = st.session_state.get("viz_from_history", False)
    _label_botao = "Voltar à tela inicial" if _veio_do_historico else "Limpar Resultados"

    if st.button(_label_botao, type="secondary", width="stretch"):
        # Se foi um PROCESSAMENTO real (não histórico): arquiva o resultado no
        # histórico antes de apagar. Se veio do histórico, NÃO re-arquiva
        # (já é um backup) — apenas limpa a visualização.
        if not _veio_do_historico:
            try:
                _tempo = st.session_state.get("execution_time", "")
                _bkp = curtailment.arquivar_output(execution_time=_tempo)
                if _bkp:
                    st.toast(f"Resultado salvo no histórico: {_bkp}")
            except Exception:
                pass
        # apaga os arquivos do output (no histórico, remove a cópia restaurada;
        # o backup original permanece intacto em output_history/)
        try:
            curtailment.clear_output_directory()
        except Exception:
            pass
        # 2) limpa TODO o estado de sessão (processamento, resultados, What-If, filtros)
        for _k in list(st.session_state.keys()):
            del st.session_state[_k]
        # 3) limpa os caches de dados do Streamlit (libera memória de resultados anteriores)
        try:
            st.cache_data.clear()
        except Exception:
            pass
        try:
            st.cache_resource.clear()
        except Exception:
            pass
        # 4) força coleta de lixo para liberar a memória do processo anterior
        import gc as _gc
        _gc.collect()
        st.rerun()

# ---------------------------------------------------------------------------
# (Rodape movido para o fim da sidebar — ver secao da sidebar)
# ---------------------------------------------------------------------------
