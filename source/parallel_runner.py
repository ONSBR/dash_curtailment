"""
Processamento PARALELO dos periodos do Curtailment (formato WIDE).

Viabilizado pela refatoracao WIDE: cada periodo usa ~1,5 GB de pico (nao ~12 GB),
entao cabem varios workers em paralelo. Os periodos sao independentes.

Cada worker le os CSVs UMA vez e processa um BLOCO de periodos em modo wide,
gravando parciais por subsistema. Depois consolida em curtailment_<SUB>.parquet.

IMPORTANTE (Windows/PyInstaller): quem chama deve estar sob
'if __name__ == "__main__":' e, no exe congelado, usar multiprocessing.freeze_support().
"""
from __future__ import annotations
import os, gc, glob
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed


def _worker_periodo(args: tuple) -> tuple:
    """Processa UM periodo (modo wide). Le os inputs (parquet ou csv). 
    Retorna (ano, mes) para o progresso granular."""
    (ano, mes, paths, parcial_dir) = args
    import pandas as pd
    import main as c

    def _ler(p):
        return pd.read_parquet(p) if str(p).endswith(".parquet") else pd.read_csv(p, low_memory=False)

    carga = c.downcast_float64_cols(_ler(paths["carga"]))
    gerns = c.downcast_float64_cols(_ler(paths["gerns"]))
    gersim = c.downcast_float64_cols(_ler(paths["gersim"]))
    limites = _ler(paths["limites"])
    mmgd = c.downcast_float64_cols(_ler(paths["mmgd"]))

    pdir = Path(parcial_dir) / f"{ano}_{mes:02d}"
    pdir.mkdir(parents=True, exist_ok=True)
    writers = c.IncrementalParquetWriters(pdir)
    c.process_single_period(carga, gerns, gersim, limites, mmgd, ano, mes,
                            writers=writers, formato_wide=True)
    writers.close_all()
    del carga, gerns, gersim, limites, mmgd
    gc.collect()
    return (ano, mes)


def process_all_periods_from_dataframes(carga, gerns, gersim, limites, mmgd,
                                        output_dir, periodos, max_workers: int = 4,
                                        progress_cb=None, prep_cb=None, tmp_dir=None) -> None:
    """
    Versao para o app: salva os inputs em parquet temporario UMA vez (rapido) e
    paraleliza por periodo. Cada worker le os parquets (leitura colunar rapida) e
    filtra o seu periodo. prep_cb(etapa) e chamado durante a preparacao para dar
    feedback (ex: salvando gersim).
    """
    import tempfile, shutil
    tmp = Path(tmp_dir) if tmp_dir else Path(tempfile.mkdtemp(prefix="curtail_inp_"))
    tmp.mkdir(parents=True, exist_ok=True)
    paths = {}
    for nome, df in [("carga", carga), ("gerns", gerns), ("gersim", gersim),
                     ("limites", limites), ("mmgd", mmgd)]:
        if prep_cb:
            prep_cb(f"salvando {nome} ({len(df):,} linhas)")
        fp = tmp / f"{nome}.parquet"
        df.to_parquet(fp, index=False)
        paths[nome] = str(fp)
    try:
        process_all_periods_parallel(paths, output_dir, periodos,
                                     max_workers=max_workers, progress_cb=progress_cb)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def process_all_periods_parallel(paths: dict, output_dir, periodos, max_workers: int = 4,
                                 progress_cb=None) -> None:
    """
    Processa periodos em paralelo (modo wide) e consolida por subsistema.
    max_workers default 4: melhor equilibrio medido (~1,72x; 6 workers so ~1,82x,
    pois o gargalo e banda de memoria, nao CPU). Cada worker usa ~1,5 GB.
    """
    import shutil
    import pyarrow.parquet as pq

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    parcial_dir = output_dir / "_parciais"
    if parcial_dir.exists():
        shutil.rmtree(parcial_dir)
    parcial_dir.mkdir(parents=True, exist_ok=True)

    # 1 tarefa por periodo => progresso granular (as_completed dispara a cada periodo).
    # Os workers leem os inputs em parquet (leitura rapida), entao a releitura por
    # periodo e barata. O pool reaproveita os processos entre tarefas.
    tarefas = [(ano, mes, paths, str(parcial_dir)) for (ano, mes) in periodos]
    total = len(periodos)

    concluidos = 0
    with ProcessPoolExecutor(max_workers=max_workers) as ex:
        futuros = [ex.submit(_worker_periodo, t) for t in tarefas]
        for fut in as_completed(futuros):
            fut.result()
            concluidos += 1
            if progress_cb:
                progress_cb(concluidos, total)

    # Consolidacao por subsistema
    parciais = glob.glob(str(parcial_dir / "*" / "curtailment_*.parquet"))
    por_sub: dict[str, list[str]] = {}
    for fp in parciais:
        sufixo = os.path.basename(fp).replace("curtailment_", "").replace(".parquet", "")
        por_sub.setdefault(sufixo, []).append(fp)

    for sufixo, arquivos in por_sub.items():
        destino = output_dir / f"curtailment_{sufixo}.parquet"
        writer = None
        for fp in sorted(arquivos):
            tabela = pq.read_table(fp)
            if writer is None:
                writer = pq.ParquetWriter(
                    str(destino), schema=tabela.schema, compression="gzip",
                    flavor="spark", coerce_timestamps="ms", allow_truncated_timestamps=True,
                )
            writer.write_table(tabela)
            del tabela
        if writer is not None:
            writer.close()

    shutil.rmtree(parcial_dir, ignore_errors=True)
