"""
Curtailment Desktop Launcher
Roda o Streamlit in-process (mesma instancia Python) e abre o Edge em modo app.
"""
import sys
import os
import time
import socket
import threading
import winreg
import subprocess
import logging

APP_TITLE = "Ferramenta de Prospecção de Curtailment - Viés Probabilístico"
STREAMLIT_PORT = 8501
STREAMLIT_HOST = "127.0.0.1"

# Log para diagnostico
log_dir = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Curtailment")
os.makedirs(log_dir, exist_ok=True)
logging.basicConfig(
    filename=os.path.join(log_dir, "launcher.log"),
    level=logging.DEBUG,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("launcher")


def get_base_dir() -> str:
    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
        log.info(f"Modo frozen. _MEIPASS = {base}")
        return base
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        log.info(f"Modo dev. base = {base}")
        return base


def get_app_path(base_dir: str) -> str:
    return os.path.join(base_dir, "source", "app.py")


def find_free_port(start: int = 8501) -> int:
    for port in range(start, start + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((STREAMLIT_HOST, port))
                return port
            except OSError:
                continue
    return start


def wait_for_server(host: str, port: int, timeout: float = 120.0) -> bool:
    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except (ConnectionRefusedError, OSError, socket.timeout):
            time.sleep(0.5)
    return False


def find_edge() -> str:
    candidates = [
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe")
        path, _ = winreg.QueryValueEx(key, "")
        winreg.CloseKey(key)
        if os.path.isfile(path):
            return path
    except (OSError, FileNotFoundError):
        pass
    return ""


def run_streamlit_inprocess(app_path: str, port: int):
    """Roda o Streamlit dentro do mesmo processo Python (sem subprocess)."""
    log.info(f"Iniciando Streamlit in-process: {app_path} na porta {port}")

    # Muda o cwd para o diretorio do app (para que 'import main' funcione)
    app_dir = os.path.dirname(app_path)
    os.chdir(app_dir)

    # Adiciona o diretorio do app ao sys.path para que 'import main' funcione
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)

    # Configura argumentos como se fosse linha de comando
    sys.argv = [
        "streamlit",
        "run", app_path,
        "--server.port", str(port),
        "--server.address", STREAMLIT_HOST,
        "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
        "--global.developmentMode", "false",
        "--theme.base", "light",
        "--browser.serverAddress", STREAMLIT_HOST,
    ]

    try:
        from streamlit.web import cli as stcli
        stcli.main()
    except SystemExit:
        pass
    except Exception as e:
        log.error(f"Erro no Streamlit: {e}", exc_info=True)


def open_app_window(url: str) -> subprocess.Popen:
    browser = find_edge()
    log.info(f"Browser: {browser}")

    if not browser:
        import webbrowser
        webbrowser.open(url)
        return None

    app_data = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                            "Curtailment", "browser-data")
    os.makedirs(app_data, exist_ok=True)

    cmd = [
        browser,
        f"--app={url}",
        f"--user-data-dir={app_data}",
        "--window-size=1400,900",
        "--disable-extensions",
        "--no-first-run",
        "--no-default-browser-check",
        # Desabilita apenas a UI/sugestao de traducao automatica (sem alterar o idioma da UI)
        "--disable-features=Translate,TranslateUI,TranslateSubFrames",
    ]

    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc


def show_error(msg: str):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "Curtailment - Erro", 0x10)
    except Exception:
        print(msg, file=sys.stderr)


def _selftest_paralelo():
    """Teste do multiprocessing no ambiente frozen: roda parallel_runner e sai.
    Ativado por CURTAIL_SELFTEST=1. Grava resultado no selftest.log."""
    import time, glob
    stlog = os.path.join(log_dir, "selftest.log")
    def w(msg):
        with open(stlog, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    try:
        base = get_base_dir()
        sys.path.insert(0, os.path.join(base, "source"))
        import pandas as pd
        import main as c
        import parallel_runner as pr
        inp = os.environ.get("CURTAIL_SELFTEST_INP", r"C:\Users\ewerton.araujo\Downloads")
        gersim_file = os.environ.get("CURTAIL_SELFTEST_GERSIM", "gersim_100series.csv")
        carga = pd.read_csv(os.path.join(inp, "carga.csv"))
        gerns = pd.read_csv(os.path.join(inp, "gerns.csv"))
        gersim = pd.read_csv(os.path.join(inp, gersim_file))
        limites = pd.read_csv(os.path.join(inp, "limites.csv"))
        mmgd = pd.read_csv(os.path.join(inp, "mmgd.csv"))
        periodos = c.get_unique_periods(carga, gerns, gersim, mmgd)[:4]
        out = c.OUTPUT_DIR
        w(f"[selftest] inicio frozen={getattr(sys,'frozen',False)} pid={os.getpid()} periodos={len(periodos)} gersim={gersim_file}")
        t0 = time.time()
        pr.process_all_periods_from_dataframes(carga, gerns, gersim, limites, mmgd, out, periodos,
                                               max_workers=3,
                                               progress_cb=lambda i, t: w(f"[selftest] progresso {i}/{t} ({time.time()-t0:.0f}s)"))
        n = len(glob.glob(str(out / "curtailment_*.parquet")))
        w(f"[selftest] OK tempo={time.time()-t0:.1f}s parquets={n}")
    except Exception as e:
        import traceback
        w("[selftest] ERRO: " + repr(e) + "\n" + traceback.format_exc())


def main():
    if os.environ.get("CURTAIL_SELFTEST") == "1":
        _selftest_paralelo()
        return
    log.info("=" * 60)
    log.info("Iniciando Curtailment Launcher")
    log.info(f"frozen: {getattr(sys, 'frozen', False)}")
    log.info(f"sys.executable: {sys.executable}")
    log.info(f"Python version: {sys.version}")

    base_dir = get_base_dir()
    app_path = get_app_path(base_dir)
    log.info(f"app_path: {app_path} (exists: {os.path.exists(app_path)})")

    if not os.path.exists(app_path):
        show_error(f"Arquivo app.py nao encontrado em:\n{app_path}")
        sys.exit(1)

    port = find_free_port(STREAMLIT_PORT)
    url = f"http://{STREAMLIT_HOST}:{port}"
    log.info(f"Porta: {port}, URL: {url}")

    # Abre o browser em thread secundaria (espera o servidor ficar pronto primeiro)
    def open_browser_when_ready():
        log.info("Aguardando Streamlit ficar pronto para abrir browser...")
        if wait_for_server(STREAMLIT_HOST, port, timeout=120):
            log.info("Streamlit pronto! Abrindo janela...")
            open_app_window(url)
        else:
            log.error("Timeout esperando Streamlit para abrir browser")
            show_error(
                f"O servidor Streamlit nao iniciou a tempo.\n"
                f"Verifique o log em:\n{os.path.join(log_dir, 'launcher.log')}"
            )

    browser_thread = threading.Thread(target=open_browser_when_ready, daemon=True)
    browser_thread.start()

    # Roda o Streamlit na thread principal (necessario para signal handlers)
    run_streamlit_inprocess(app_path, port)


if __name__ == "__main__":
    # freeze_support() e OBRIGATORIO para o ProcessPoolExecutor funcionar no exe
    # PyInstaller: intercepta a reexecucao dos processos filhos (workers), evitando
    # que cada worker reabra o launcher inteiro (fork-bomb). NAO usar set_executable
    # (o bundle onedir nao tem python.exe separado; o padrao usa o proprio exe).
    import multiprocessing
    multiprocessing.freeze_support()
    main()
