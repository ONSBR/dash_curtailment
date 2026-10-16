"""
Modulo: probabilistic.py
Descricao: Pipeline de calculos probabilisticos sobre os dados de curtailment.

Consome os Parquets por subsistema gerados pelo main.py (curtailment_*.parquet)
e produz saidas estatisticas organizadas em estrutura hierarquica:

  output/
  ├── {SUBSISTEMA}/
  │   ├── diagnosticos_balanco.parquet
  │   ├── diagnosticos_balanco_hora.parquet
  │   ├── {ANO}/
  │   │   ├── cortes_mensais.parquet
  │   │   ├── curva_permanencia_anual.parquet
  │   │   ├── {MES:02d}/
   │   │   │   ├── curtailment.parquet
   │   │   │   ├── balanco.parquet
   │   │   │   ├── cortes_por_hora.parquet
   │   │   │   ├── cortes_por_hora_perfil.parquet
   │   │   │   └── curva_permanencia_mensal.parquet

Subsistemas processados: SIN, SUDESTE, SUL, NORDESTE, NORTE
(ignora NE_N e SE_S que sao agregacoes)

Variaveis de permanencia: CORTE TOTAL, CORTE ENERGETICO, CORTE CONFIABILIDADE
(ignora CORTE EOL e CORTE UFV nas curvas de permanencia)

Uso standalone:
  python probabilistic.py

Uso via import (ex: pelo app Streamlit):
  import probabilistic
  probabilistic.executar_pipeline_completo()
"""

from pathlib import Path
import gc
import shutil
import warnings

import pandas as pd
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


# =============================================================================
# CONFIGURACOES
# =============================================================================

SCRIPT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPT_DIR.parent / "output"

# Subsistemas a processar (ignora NE_N e SE_S)
SUBSISTEMAS: list[str] = ["SIN", "SUDESTE", "SUL", "NORDESTE", "NORTE"]

# Variaveis para cortes mensais e por hora
VARIAVEIS_CORTE: list[str] = [
    "CORTE ENERGETICO",
    "CORTE CONFIABILIDADE",
    "CORTE EOL",
    "CORTE UFV",
    "CORTE DIST",
]

# Variaveis para curvas de permanencia
VARIAVEIS_PERMANENCIA: list[str] = [
    "CORTE TOTAL",
    "CORTE ENERGETICO",
    "CORTE CONFIABILIDADE",
    "CORTE DIST",
]

# Diagnósticos físicos que devem acompanhar o detalhamento mensal. Eles não
# entram nas estatísticas de corte nem nas curvas de permanência.
VARIAVEIS_DIAGNOSTICO: list[str] = [
    "DEFICIT",
    "CORTE DIST",
    "VIOLACAO_LIMITE_NE",
    "VIOLACAO_LIMITE_NNE",
    "CORTE_CONF_POR_NE",
    "CORTE_CONF_POR_NNE",
]

# Variaveis mantidas no balanco mensal, em formato largo. As colunas MINIMO e
# MAXIMO definem a faixa operativa de cada fonte para o cenario-hora.
FONTES_GERACAO: list[str] = [
    "EOL", "MMGD", "PCH", "PCT", "UFV", "UHE", "UTE",
]
VARIAVEIS_LIMITE_GERACAO: list[str] = [
    f"{fonte} {limite}"
    for fonte in FONTES_GERACAO
    for limite in ["MINIMO", "MAXIMO"]
]
VARIAVEIS_BALANCO: list[str] = [
    "CARGA",
    *FONTES_GERACAO,
    *VARIAVEIS_LIMITE_GERACAO,
    "CORTE EOL",
    "CORTE UFV",
    "CORTE ENERGETICO",
    "CORTE CONFIABILIDADE",
    "CORTE_CONF_POR_NE",
    "CORTE_CONF_POR_NNE",
    "DEFICIT",
    "CORTE DIST",
    "VIOLACAO_LIMITE_NE",
    "VIOLACAO_LIMITE_NNE",
    "BALANCO_ENERGETICO_SIN",
    "BALANCO_ELETRICO_NNE",
    "BALANCO_ELETRICO_NE",
]
VARIAVEIS_CURTAILMENT: list[str] = list(dict.fromkeys(
    VARIAVEIS_CORTE + VARIAVEIS_PERMANENCIA + VARIAVEIS_DIAGNOSTICO
))

BALANCO_ID_COLUMNS: list[str] = [
    "CASO", "DATA", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS",
    "CENARIO", "OCORRENCIA_CENARIO", "PERFIL_CARGA",
    "OCORRENCIA_PERFIL_CARGA", "LIMITE_NNE", "LIMITE_NE",
    "LIMITE_DETERMINANTE", "PATAMAR",
]

# Colunas necessarias para leitura do parquet raiz. Os limites pertencem a
# identificacao do cenario-hora e nao sao variaveis no formato longo.
_COLUNAS_LEITURA: list[str] = [
    *BALANCO_ID_COLUMNS,
    "VARIAVEL", "VALOR",
]

# Agregados pequenos gravados no nivel do subsistema para a aba global de
# diagnosticos. As ocorrencias sao contadas por linha de balanco (cenario,
# perfil de carga e hora), sem precisar reler todos os balancos mensais.
EVENT_EPSILON_MW = 0.005
CORTE_DIST_TOLERANCE_MW = 0.01
EVENTOS_DIAGNOSTICO_BALANCO: list[str] = [
    "CORTE CONFIABILIDADE",
    "CORTE_CONF_POR_NE",
    "CORTE_CONF_POR_NNE",
    "CORTE ENERGETICO",
    "ENERGETICO_MAIOR",
    "DEFICIT",
    "CORTE DIST",
]
EVENTOS_DIAGNOSTICO_HORA: list[str] = [
    "CORTE ENERGETICO",
    "CORTE CONFIABILIDADE",
    "DEFICIT",
    "CORTE DIST",
]


# =============================================================================
# FUNCOES UTILITARIAS
# =============================================================================

def _garantir_numerico(df: pd.DataFrame, colunas: list[str]) -> None:
    """Converte colunas para float64 in-place, preenchendo NaN com 0."""
    for col in colunas:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)


def _calcular_cortes_mensais(df_ano: pd.DataFrame) -> pd.DataFrame:
    """Calcula o corte esperado mensal em MWmed.

    As probabilidades de perfil representam a fração de dias do mês em cada
    perfil. Assim, a soma ponderada por cenário, perfil e hora é a energia
    diária esperada (MWh/dia); dividi-la pelas 24 horas produz MWmed.
    """
    subset_corte = (
        df_ano[df_ano["VARIAVEL"].isin(VARIAVEIS_CORTE)].copy()
        if "VARIAVEL" in df_ano.columns
        else _wide_to_long(df_ano, VARIAVEIS_CORTE)
    )
    if subset_corte.empty:
        return pd.DataFrame()

    _garantir_numerico(
        subset_corte,
        ["VALOR", "OCORRENCIA_CENARIO", "OCORRENCIA_PERFIL_CARGA"],
    )
    subset_corte["_pond"] = (
        subset_corte["OCORRENCIA_CENARIO"]
        * subset_corte["OCORRENCIA_PERFIL_CARGA"]
        * subset_corte["VALOR"]
    )
    group = ["CASO", "ANO", "MES", "SUBSISTEMA", "CODSUBS", "VARIAVEL"]
    cortes_mensais = subset_corte.groupby(
        group, as_index=False, observed=True
    )["_pond"].sum()
    cortes_mensais["Corte_MWmed"] = (
        cortes_mensais["_pond"] / 24.0
    ).round(2)
    cortes_mensais["DATA"] = pd.to_datetime(
        cortes_mensais[["ANO", "MES"]].assign(DAY=1).rename(
            columns={"ANO": "year", "MES": "month", "DAY": "day"}
        )
    )
    columns = [
        "CASO", "DATA", "ANO", "MES", "SUBSISTEMA", "CODSUBS",
        "VARIAVEL", "Corte_MWmed",
    ]
    return cortes_mensais[columns].sort_values(
        ["CASO", "MES", "VARIAVEL"], ignore_index=True
    )


def _write_parquet(df: pd.DataFrame, path: Path) -> Path:
    """Salva DataFrame em Parquet gzip."""
    path.parent.mkdir(parents=True, exist_ok=True)
    
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(
        table,
        where=str(path),
        compression="gzip",
        write_statistics=False,
        flavor="spark",
        coerce_timestamps="ms",
        allow_truncated_timestamps=True,
    )
    return path


def _load_curtailment_subsistema(
    subsistema: str,
    ano: int | None = None,
    mes: int | None = None,
    variaveis: list[str] | None = None,
    colunas: list[str] | None = None,
) -> pd.DataFrame | None:
    """
    Lê o Parquet de curtailment de um subsistema com filtros.
    
    Permite leitura particionada por ANO e/ou MES, e seleção de variáveis/colunas,
    evitando carregar dezenas de gigabytes na memória de uma só vez.
    """
    path = OUTPUT_DIR / f"curtailment_{subsistema}.parquet"
    if not path.exists():
        print(f"  [SKIP] Arquivo nao encontrado: {path.name}")
        return None

    if variaveis is None:
        variaveis = list(dict.fromkeys(
            VARIAVEIS_CURTAILMENT + VARIAVEIS_PERMANENCIA + VARIAVEIS_BALANCO
        ))

    # Detecta o formato do parquet pelo schema (presenca da coluna VARIAVEL = long).
    schema_names = set(pq.ParquetFile(str(path)).schema_arrow.names)
    formato_long = "VARIAVEL" in schema_names

    if formato_long:
        # ---- Formato LONG (legado): filtra por VARIAVEL direto no parquet ----
        filters = [("VARIAVEL", "in", variaveis)]
        if ano is not None:
            filters.append(("ANO", "==", ano))
        if mes is not None:
            filters.append(("MES", "==", mes))
        cols = colunas if colunas is not None else _COLUNAS_LEITURA
        return pd.read_parquet(path, columns=cols, filters=filters)

    # ---- Formato WIDE (refatorado): le colunas e melta por demanda ----
    # As colunas de variavel no parquet wide usam UNDERSCORE (ex: 'CORTE_TOTAL',
    # 'EOL_MINIMO'), pois nomes de coluna Parquet nao preservam espacos. O resto
    # do probabilistic espera os nomes com ESPACO (ex: 'CORTE TOTAL'). Por isso
    # mapeamos: coluna_wide = variavel_esperada.replace(' ', '_'), e ao meltar
    # renomeamos o VALOR de VARIAVEL de volta para o nome esperado (com espaco).
    wide_filters = []
    if ano is not None:
        wide_filters.append(("ANO", "==", ano))
    if mes is not None:
        wide_filters.append(("MES", "==", mes))

    # mapa variavel_esperada -> coluna_no_parquet (underscore)
    col_por_var = {}
    for v in variaveis:
        col_us = v.replace(" ", "_")
        if col_us in schema_names:
            col_por_var[v] = col_us
        elif v in schema_names:  # fallback: ja esta com o nome exato
            col_por_var[v] = v

    cols_id = [c for c in _COLUNAS_LEITURA if c not in ("VARIAVEL", "VALOR") and c in schema_names]
    cols_ler = cols_id + list(col_por_var.values())

    wide = pd.read_parquet(path, columns=cols_ler,
                           filters=wide_filters if wide_filters else None)
    if wide.empty:
        return pd.DataFrame(columns=cols_id + ["VARIAVEL", "VALOR"])

    long = wide.melt(id_vars=cols_id, value_vars=list(col_por_var.values()),
                     var_name="VARIAVEL", value_name="VALOR")
    del wide
    # renomeia os valores de VARIAVEL de underscore -> nome esperado (espaco)
    inverso = {col_us: var for var, col_us in col_por_var.items()}
    long["VARIAVEL"] = long["VARIAVEL"].map(inverso).astype("category")
    long["VALOR"] = pd.to_numeric(long["VALOR"], errors="coerce").astype("float32")
    return long


def _wide_to_long(df_wide: pd.DataFrame, variaveis: list[str]) -> pd.DataFrame:
    """
    Melta SELETIVAMENTE apenas as colunas 'variaveis' pedidas de um DataFrame wide,
    produzindo long (VARIAVEL/VALOR). Usado por cada saida do probabilistic para
    meltar so o subconjunto que precisa (ex: 5 colunas de corte), em vez das 36.
    As colunas ja vem com o nome esperado (espaco) de _load_wide_subsistema.
    """
    presentes = [v for v in variaveis if v in df_wide.columns]
    if not presentes:
        return pd.DataFrame(columns=list(df_wide.columns) + ["VARIAVEL", "VALOR"])
    id_cols = [c for c in df_wide.columns if c not in set(
        list(dict.fromkeys(VARIAVEIS_CURTAILMENT + VARIAVEIS_PERMANENCIA + VARIAVEIS_BALANCO))
    )]
    long = df_wide.melt(id_vars=id_cols, value_vars=presentes,
                        var_name="VARIAVEL", value_name="VALOR")
    long["VALOR"] = pd.to_numeric(long["VALOR"], errors="coerce").astype("float32")
    long["VARIAVEL"] = long["VARIAVEL"].astype("category")
    return long


def _parquet_e_wide(subsistema: str) -> bool:
    """True se o parquet do subsistema esta no formato wide (sem coluna VARIAVEL)."""
    path = OUTPUT_DIR / f"curtailment_{subsistema}.parquet"
    if not path.exists():
        return False
    return "VARIAVEL" not in set(pq.ParquetFile(str(path)).schema_arrow.names)


def _load_wide_subsistema(
    subsistema: str,
    ano: int | None = None,
    mes: int | None = None,
    variaveis: list[str] | None = None,
) -> pd.DataFrame | None:
    """
    Le o parquet WIDE de um subsistema SEM meltar: retorna o formato largo com
    as colunas de variavel renomeadas de underscore para o nome esperado (espaco).
    Permite que as funcoes de calculo operem direto em colunas, sem reconverter
    para long (elimina o custo do melt no probabilistic).
    """
    path = OUTPUT_DIR / f"curtailment_{subsistema}.parquet"
    if not path.exists():
        return None
    schema_names = set(pq.ParquetFile(str(path)).schema_arrow.names)

    if variaveis is None:
        variaveis = list(dict.fromkeys(
            VARIAVEIS_CURTAILMENT + VARIAVEIS_PERMANENCIA + VARIAVEIS_BALANCO
        ))
    col_por_var = {}
    for v in variaveis:
        col_us = v.replace(" ", "_")
        if col_us in schema_names:
            col_por_var[v] = col_us
        elif v in schema_names:
            col_por_var[v] = v

    cols_id = [c for c in _COLUNAS_LEITURA if c not in ("VARIAVEL", "VALOR") and c in schema_names]
    cols_ler = cols_id + list(col_por_var.values())

    filtros = []
    if ano is not None:
        filtros.append(("ANO", "==", ano))
    if mes is not None:
        filtros.append(("MES", "==", mes))

    wide = pd.read_parquet(path, columns=cols_ler, filters=filtros if filtros else None)
    # renomeia colunas de variavel underscore -> espaco (nome esperado pelo codigo)
    rename = {col_us: var for var, col_us in col_por_var.items() if col_us != var}
    if rename:
        wide = wide.rename(columns=rename)
    return wide


def _criar_balanco_mensal(df_mes: pd.DataFrame) -> pd.DataFrame:
    """Converte as variaveis fisicas do mes em uma linha por cenario-hora."""
    # Se df_mes JA e wide (sem coluna VARIAVEL): o balanco e so selecionar colunas.
    # Elimina o pivot (long->wide) que era o maior custo desta funcao.
    if "VARIAVEL" not in df_mes.columns:
        cols_id = [c for c in BALANCO_ID_COLUMNS if c in df_mes.columns]
        balanco = df_mes[cols_id + [v for v in VARIAVEIS_BALANCO if v in df_mes.columns]].copy()
        for variavel in VARIAVEIS_BALANCO:
            if variavel not in balanco.columns:
                balanco[variavel] = 0.0
            balanco[variavel] = pd.to_numeric(balanco[variavel], errors="coerce").fillna(0.0)
        return balanco[BALANCO_ID_COLUMNS + VARIAVEIS_BALANCO].sort_values(
            ["CASO", "HORA", "CENARIO", "PERFIL_CARGA"],
            kind="mergesort", ignore_index=True,
        )

    # Caminho LONG (legado): pivota de volta para wide.
    subset = df_mes[df_mes["VARIAVEL"].isin(VARIAVEIS_BALANCO)].copy()
    if subset.empty:
        return pd.DataFrame(columns=BALANCO_ID_COLUMNS + VARIAVEIS_BALANCO)

    subset = subset[BALANCO_ID_COLUMNS + ["VARIAVEL", "VALOR"]]
    subset = subset.drop_duplicates(BALANCO_ID_COLUMNS + ["VARIAVEL"])
    balanco = (
        subset.pivot_table(
            index=BALANCO_ID_COLUMNS,
            columns="VARIAVEL",
            values="VALOR",
            aggfunc="first",
            observed=True,
            sort=False,
        )
        .reset_index()
    )
    balanco.columns.name = None

    for variavel in VARIAVEIS_BALANCO:
        if variavel not in balanco.columns:
            balanco[variavel] = 0.0
        balanco[variavel] = pd.to_numeric(balanco[variavel], errors="coerce").fillna(0.0)

    return balanco[BALANCO_ID_COLUMNS + VARIAVEIS_BALANCO].sort_values(
        ["CASO", "HORA", "CENARIO", "PERFIL_CARGA"],
        kind="mergesort",
        ignore_index=True,
    )


def _resumir_diagnosticos_balanco(
    balanco: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Cria os agregados globais de diagnostico a partir de um balanco mensal."""
    summary_columns = [
        "EVENTO", "TOTAL_CENARIOS_HORA", "CENARIOS_HORA",
        "SOMA_MW_OCORRENCIAS", "MAXIMO_MW",
    ]
    hourly_columns = [
        "HORA", "EVENTO", "TOTAL_CENARIOS_HORA", "CENARIOS_HORA",
        "SOMA_MW_OCORRENCIAS",
    ]
    if balanco.empty:
        return pd.DataFrame(columns=summary_columns), pd.DataFrame(columns=hourly_columns)

    df = balanco.copy()
    numeric_columns = [
        "CORTE CONFIABILIDADE", "CORTE_CONF_POR_NE", "CORTE_CONF_POR_NNE",
        "CORTE ENERGETICO", "DEFICIT", "CORTE DIST",
    ]
    for column in numeric_columns:
        if column not in df.columns:
            df[column] = 0.0
    _garantir_numerico(df, numeric_columns)

    event_values = {
        "CORTE CONFIABILIDADE": df["CORTE CONFIABILIDADE"],
        "CORTE_CONF_POR_NE": df["CORTE_CONF_POR_NE"],
        "CORTE_CONF_POR_NNE": df["CORTE_CONF_POR_NNE"],
        "CORTE ENERGETICO": df["CORTE ENERGETICO"],
        "ENERGETICO_MAIOR": (
            df["CORTE ENERGETICO"] - df["CORTE CONFIABILIDADE"]
        ).clip(lower=0.0),
        "DEFICIT": df["DEFICIT"],
        "CORTE DIST": df["CORTE DIST"],
    }
    total_cenarios_hora = len(df)
    summary_records = []
    for event in EVENTOS_DIAGNOSTICO_BALANCO:
        values = event_values[event]
        tolerance = (
            CORTE_DIST_TOLERANCE_MW
            if event == "CORTE DIST"
            else EVENT_EPSILON_MW
        )
        occurred = values > tolerance
        occurred_values = values.loc[occurred]
        summary_records.append({
            "EVENTO": event,
            "TOTAL_CENARIOS_HORA": total_cenarios_hora,
            "CENARIOS_HORA": int(occurred.sum()),
            "SOMA_MW_OCORRENCIAS": float(occurred_values.sum()),
            "MAXIMO_MW": float(occurred_values.max()) if not occurred_values.empty else 0.0,
        })

    hourly_records = []
    for event in EVENTOS_DIAGNOSTICO_HORA:
        values = event_values[event]
        tolerance = (
            CORTE_DIST_TOLERANCE_MW
            if event == "CORTE DIST"
            else EVENT_EPSILON_MW
        )
        temporary = pd.DataFrame({"HORA": df["HORA"], "VALOR": values})
        temporary["OCORREU"] = temporary["VALOR"] > tolerance
        temporary["VALOR_OCORRIDO"] = temporary["VALOR"].where(
            temporary["OCORREU"], 0.0
        )
        grouped = temporary.groupby("HORA", as_index=False, observed=True).agg(
            TOTAL_CENARIOS_HORA=("VALOR", "size"),
            CENARIOS_HORA=("OCORREU", "sum"),
            SOMA_MW_OCORRENCIAS=("VALOR_OCORRIDO", "sum"),
        )
        grouped["EVENTO"] = event
        hourly_records.append(grouped[hourly_columns])

    hourly = pd.concat(hourly_records, ignore_index=True)
    return pd.DataFrame(summary_records, columns=summary_columns), hourly


def _calcula_permanencia(df_var: pd.DataFrame, grupo: list[str]) -> pd.DataFrame:
    """
    Calcula a curva de permanencia ponderada para um subset de dados.
    IMPORTANTE: O calculo e feito SEPARADAMENTE para cada VARIAVEL.
    
    Parametros:
      df_var - DataFrame filtrado
      grupo  - chaves de agrupamento (sem VARIAVEL)
    
    Retorna:
      DataFrame com colunas do grupo + VARIAVEL + VALOR + PercAcumFinalPond_tdsHoras
    """
    _garantir_numerico(df_var, ["VALOR", "OCORRENCIA_PERFIL_CARGA"])
    
    resultados = []
    
    # Processar cada variavel SEPARADAMENTE
    for variavel in df_var["VARIAVEL"].unique():
        df_v = df_var[df_var["VARIAVEL"] == variavel].copy()
        
        # Ordena por grupo + VALOR decrescente
        df_v = df_v.sort_values(
            grupo + ["VALOR"],
            ascending=[True] * len(grupo) + [False],
            ignore_index=True,
        )

        # Peso acumulado e total por grupo (para esta variavel)
        if "OCORRENCIA_CENARIO" in df_v.columns:
            _garantir_numerico(df_v, ["OCORRENCIA_CENARIO"])
            df_v["_peso_ponto"] = df_v["OCORRENCIA_PERFIL_CARGA"] * df_v["OCORRENCIA_CENARIO"]
        else:
            df_v["_peso_ponto"] = df_v["OCORRENCIA_PERFIL_CARGA"]

        grp = df_v.groupby(grupo, observed=True)["_peso_ponto"]
        df_v["_acum"] = grp.cumsum()
        df_v["_total"] = grp.transform("sum")

        df_v["PercAcumFinalPond_tdsHoras"] = (df_v["_acum"] / df_v["_total"]).fillna(0.0).round(6)
        
        resultados.append(df_v)
    
    # Concatenar resultados
    if not resultados:
        return pd.DataFrame()
    
    resultado = pd.concat(resultados, ignore_index=True)

    # Saida
    cols_saida = grupo + ["VARIAVEL", "VALOR", "PercAcumFinalPond_tdsHoras"]
    resultado = resultado[cols_saida].copy()
    resultado["VALOR"] = resultado["VALOR"].round(2)

    return resultado.sort_values(grupo + ["VARIAVEL", "PercAcumFinalPond_tdsHoras"], ignore_index=True)


# =============================================================================
# PROCESSAMENTO POR MES
# =============================================================================

def _processar_mes(df_mes: pd.DataFrame, subsistema: str, ano: int, mes: int) -> dict:
    """
    Processa todos os arquivos de um mes especifico.
    
    Gera:
      - curtailment.parquet (cortes e diagnosticos detalhados do mes)
      - balanco.parquet (uma linha por cenario-hora e perfil)
      - cortes_por_hora.parquet
      - cortes_por_hora_perfil.parquet
      - curva_permanencia_mensal.parquet
    """
    mes_dir = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}"
    mes_dir.mkdir(parents=True, exist_ok=True)

    resultados = {}

    # Detecta formato de df_mes: WIDE (variaveis em colunas) ou LONG (coluna VARIAVEL).
    _is_long = "VARIAVEL" in df_mes.columns

    def _subset(variaveis):
        """Retorna o subconjunto long das variaveis pedidas, tanto de wide quanto de long."""
        if _is_long:
            return df_mes[df_mes["VARIAVEL"].isin(variaveis)].copy()
        return _wide_to_long(df_mes, variaveis)

    # 1. Curtailment detalhado do mes, restrito a cortes e diagnosticos.
    curtailment_detalhado = _subset(VARIAVEIS_CURTAILMENT)
    path_curtailment = mes_dir / "curtailment.parquet"
    _write_parquet(curtailment_detalhado, path_curtailment)
    resultados["curtailment"] = path_curtailment
    del curtailment_detalhado

    # 2. Balanco por cenario, perfil de carga e hora.
    balanco = _criar_balanco_mensal(df_mes)
    if not balanco.empty:
        diagnosticos_resumo, diagnosticos_hora = _resumir_diagnosticos_balanco(balanco)
        resultados["diagnosticos_resumo"] = diagnosticos_resumo
        resultados["diagnosticos_hora"] = diagnosticos_hora
        path_balanco = mes_dir / "balanco.parquet"
        _write_parquet(balanco, path_balanco)
        resultados["balanco"] = path_balanco
    del balanco
    gc.collect()

    # 3. Cortes por hora (ponderado por cenario + carga)
    subset_hora = _subset(VARIAVEIS_CORTE)
    if not subset_hora.empty:
        _garantir_numerico(subset_hora, ["VALOR", "OCORRENCIA_CENARIO", "OCORRENCIA_PERFIL_CARGA"])
        subset_hora["_pond"] = subset_hora["OCORRENCIA_CENARIO"] * subset_hora["OCORRENCIA_PERFIL_CARGA"] * subset_hora["VALOR"]

        grupo = ["CASO", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS", "VARIAVEL"]
        cortes_hora = subset_hora.groupby(grupo, as_index=False, observed=True)["_pond"].sum()
        cortes_hora = cortes_hora.rename(columns={"_pond": "Corte_Ponderado"})
        cortes_hora["Corte_Ponderado"] = cortes_hora["Corte_Ponderado"].round(2)

        path_cortes_hora = mes_dir / "cortes_por_hora.parquet"
        _write_parquet(cortes_hora, path_cortes_hora)
        resultados["cortes_por_hora"] = path_cortes_hora
        del cortes_hora
    
    # 4. Cortes por hora por perfil (ponderado so por cenario)
    if not subset_hora.empty:
        subset_hora["_pond_perfil"] = subset_hora["OCORRENCIA_CENARIO"] * subset_hora["VALOR"]
        
        grupo_perfil = ["CASO", "ANO", "MES", "HORA", "SUBSISTEMA", "CODSUBS", "PERFIL_CARGA", "VARIAVEL"]
        cortes_hora_perfil = subset_hora.groupby(grupo_perfil, as_index=False, observed=True)["_pond_perfil"].sum()
        cortes_hora_perfil = cortes_hora_perfil.rename(columns={"_pond_perfil": "Corte_Ponderado"})
        cortes_hora_perfil["Corte_Ponderado"] = cortes_hora_perfil["Corte_Ponderado"].round(2)
        
        path_cortes_hora_perfil = mes_dir / "cortes_por_hora_perfil.parquet"
        _write_parquet(cortes_hora_perfil, path_cortes_hora_perfil)
        resultados["cortes_por_hora_perfil"] = path_cortes_hora_perfil
        del cortes_hora_perfil
    
    del subset_hora
    gc.collect()
    
    # 5. Curva de permanencia mensal (so variaveis de permanencia)
    subset_perm = _subset(VARIAVEIS_PERMANENCIA)
    if not subset_perm.empty:
        grupo_perm = ["CASO", "ANO", "MES", "SUBSISTEMA", "CODSUBS"]
        curva_mensal = _calcula_permanencia(subset_perm, grupo_perm)
        
        path_curva_mensal = mes_dir / "curva_permanencia_mensal.parquet"
        _write_parquet(curva_mensal, path_curva_mensal)
        resultados["curva_permanencia_mensal"] = path_curva_mensal
        del curva_mensal
    
    del subset_perm
    gc.collect()
    
    return resultados


# =============================================================================
# PROCESSAMENTO POR ANO
# =============================================================================

def _processar_ano(df_ano: pd.DataFrame, subsistema: str, ano: int) -> dict:
    """
    Processa todos os arquivos de um ano especifico.
    
    Gera no nivel do ano:
      - cortes_mensais.parquet (agregado do ano inteiro)
      - curva_permanencia_anual.parquet
    
    E chama _processar_mes para cada mes.
    """
    ano_dir = OUTPUT_DIR / subsistema / str(ano)
    ano_dir.mkdir(parents=True, exist_ok=True)
    
    resultados = {"ano": ano, "meses": {}}
    
    # 1. Cortes mensais MWmed (agregado do ano)
    cortes_mensais = _calcular_cortes_mensais(df_ano)
    if not cortes_mensais.empty:
        path_cortes_mensais = ano_dir / "cortes_mensais.parquet"
        _write_parquet(cortes_mensais, path_cortes_mensais)
        resultados["cortes_mensais"] = path_cortes_mensais
        del cortes_mensais
    gc.collect()
    
    # 2. Curva de permanencia anual
    subset_perm = df_ano[df_ano["VARIAVEL"].isin(VARIAVEIS_PERMANENCIA)].copy()
    if not subset_perm.empty:
        grupo_perm = ["CASO", "ANO", "SUBSISTEMA", "CODSUBS"]
        curva_anual = _calcula_permanencia(subset_perm, grupo_perm)
        
        path_curva_anual = ano_dir / "curva_permanencia_anual.parquet"
        _write_parquet(curva_anual, path_curva_anual)
        resultados["curva_permanencia_anual"] = path_curva_anual
        del curva_anual
    
    del subset_perm
    gc.collect()
    
    # 3. Processar cada mes e acumular os diagnosticos globais do ano.
    diagnosticos_resumo = []
    diagnosticos_hora = []
    meses = sorted(df_ano["MES"].unique())
    for mes in meses:
        df_mes = df_ano[df_ano["MES"] == mes].copy()
        resultado_mes = _processar_mes(df_mes, subsistema, ano, int(mes))
        resumo_mes = resultado_mes.pop("diagnosticos_resumo", pd.DataFrame())
        hora_mes = resultado_mes.pop("diagnosticos_hora", pd.DataFrame())
        if not resumo_mes.empty:
            diagnosticos_resumo.append(resumo_mes)
        if not hora_mes.empty:
            diagnosticos_hora.append(hora_mes)
        resultados["meses"][mes] = resultado_mes
        del df_mes
        gc.collect()

    if diagnosticos_resumo:
        resultados["diagnosticos_resumo"] = pd.concat(
            diagnosticos_resumo, ignore_index=True
        )
    if diagnosticos_hora:
        resultados["diagnosticos_hora"] = pd.concat(
            diagnosticos_hora, ignore_index=True
        )
    
    return resultados


# =============================================================================
# PROCESSAMENTO POR SUBSISTEMA
# =============================================================================

def _processar_ano_particionado(
    path: Path,
    subsistema: str,
    ano: int,
    meses_ano: list[int],
    mes_cb=None,
) -> dict:
    """
    Processa todos os arquivos de um ano específico de forma particionada por mês.
    
    Gera no nível do ano:
      - cortes_mensais.parquet (agregado do ano inteiro)
      - curva_permanencia_anual.parquet
    
    E chama _processar_mes para cada mês, lendo sob demanda apenas o mês correspondente do Parquet.
    """
    ano_dir = OUTPUT_DIR / subsistema / str(ano)
    ano_dir.mkdir(parents=True, exist_ok=True)
    
    resultados = {"ano": ano, "meses": {}}
    cortes_mensais_lista = []
    diagnosticos_resumo = []
    diagnosticos_hora = []

    # Detecta uma vez o formato do parquet (wide nativo elimina o melt no probabilistic)
    usar_wide = _parquet_e_wide(subsistema)

    # 1. Processar cada mês individualmente (leitura sob demanda de apenas 1 mês)
    for mes in meses_ano:
        if usar_wide:
            df_mes = _load_wide_subsistema(subsistema, ano=ano, mes=int(mes))
        else:
            df_mes = _load_curtailment_subsistema(subsistema, ano=ano, mes=int(mes))
        if df_mes is None or df_mes.empty:
            continue

        # So garante numerico das colunas de peso quando em LONG (wide trata por saida)
        if "VARIAVEL" in df_mes.columns:
            _garantir_numerico(df_mes, ["VALOR", "OCORRENCIA_CENARIO", "OCORRENCIA_PERFIL_CARGA"])

        # Acumula cortes mensais deste mês para o consolidado do ano
        c_mes = _calcular_cortes_mensais(df_mes)
        if not c_mes.empty:
            cortes_mensais_lista.append(c_mes)

        # Processa as saídas do mês (curtailment, balanco, cortes_por_hora, etc.)
        resultado_mes = _processar_mes(df_mes, subsistema, ano, int(mes))
        resumo_mes = resultado_mes.pop("diagnosticos_resumo", pd.DataFrame())
        hora_mes = resultado_mes.pop("diagnosticos_hora", pd.DataFrame())
        if not resumo_mes.empty:
            diagnosticos_resumo.append(resumo_mes)
        if not hora_mes.empty:
            diagnosticos_hora.append(hora_mes)
        resultados["meses"][mes] = resultado_mes

        del df_mes
        gc.collect()
        if mes_cb:
            mes_cb(subsistema, int(ano), int(mes))

    # 2. Salva cortes_mensais.parquet consolidado do ano
    if cortes_mensais_lista:
        cortes_mensais = pd.concat(cortes_mensais_lista, ignore_index=True).sort_values(
            ["CASO", "MES", "VARIAVEL"], ignore_index=True
        )
        path_cortes_mensais = ano_dir / "cortes_mensais.parquet"
        _write_parquet(cortes_mensais, path_cortes_mensais)
        resultados["cortes_mensais"] = path_cortes_mensais
        del cortes_mensais, cortes_mensais_lista
        gc.collect()

    # 3. Curva de permanência anual: so variaveis de permanencia do ano inteiro.
    if usar_wide:
        wide_perm = _load_wide_subsistema(subsistema, ano=ano, variaveis=VARIAVEIS_PERMANENCIA)
        subset_perm = _wide_to_long(wide_perm, VARIAVEIS_PERMANENCIA) if wide_perm is not None else None
        del wide_perm
    else:
        subset_perm = _load_curtailment_subsistema(
            subsistema, ano=ano, variaveis=VARIAVEIS_PERMANENCIA
        )
    if subset_perm is not None and not subset_perm.empty:
        _garantir_numerico(subset_perm, ["VALOR", "OCORRENCIA_PERFIL_CARGA"])
        grupo_perm = ["CASO", "ANO", "SUBSISTEMA", "CODSUBS"]
        curva_anual = _calcula_permanencia(subset_perm, grupo_perm)
        path_curva_anual = ano_dir / "curva_permanencia_anual.parquet"
        _write_parquet(curva_anual, path_curva_anual)
        resultados["curva_permanencia_anual"] = path_curva_anual
        del curva_anual
    del subset_perm
    gc.collect()

    if diagnosticos_resumo:
        resultados["diagnosticos_resumo"] = pd.concat(diagnosticos_resumo, ignore_index=True)
    if diagnosticos_hora:
        resultados["diagnosticos_hora"] = pd.concat(diagnosticos_hora, ignore_index=True)

    return resultados


def _processar_subsistema(subsistema: str, mes_cb=None) -> dict:
    """
    Processa todos os dados de um subsistema de forma particionada.
    
    Em vez de carregar todos os anos e variáveis do subsistema simultaneamente na memória,
    a rotina descobre os períodos existentes via metadados e processa ano a ano e mês a mês,
    liberando a memória imediatamente após cada etapa.
    """
    print(f"\n{'=' * 60}")
    print(f"  SUBSISTEMA: {subsistema}")
    print(f"{'=' * 60}")
    
    path = OUTPUT_DIR / f"curtailment_{subsistema}.parquet"
    if not path.exists():
        print(f"  [SKIP] Arquivo nao encontrado: {path.name}")
        return {}

    # Descoberta leve dos períodos gravados (lê apenas 2 colunas inteiras sem carregar dados pesados)
    df_periodos = pd.read_parquet(path, columns=["ANO", "MES"]).drop_duplicates()
    if df_periodos.empty:
        print(f"  [SKIP] Sem dados para {subsistema}")
        return {}
    
    anos = sorted(df_periodos["ANO"].unique())
    print(f"  Anos identificados: {[int(a) for a in anos]}")

    # Criar diretorio do subsistema
    sub_dir = OUTPUT_DIR / subsistema
    if sub_dir.exists():
        shutil.rmtree(sub_dir)
    sub_dir.mkdir(parents=True, exist_ok=True)
    
    resultados = {"subsistema": subsistema, "anos": {}}
    diagnosticos_resumo = []
    diagnosticos_hora = []
    
    # Processar cada ano separadamente de forma particionada
    for ano in anos:
        print(f"\n  Ano {ano}...")
        meses_ano = sorted(df_periodos.loc[df_periodos["ANO"] == ano, "MES"].unique())
        resultado_ano = _processar_ano_particionado(path, subsistema, int(ano), [int(m) for m in meses_ano], mes_cb=mes_cb)
        resumo_ano = resultado_ano.pop("diagnosticos_resumo", pd.DataFrame())
        hora_ano = resultado_ano.pop("diagnosticos_hora", pd.DataFrame())
        if not resumo_ano.empty:
            diagnosticos_resumo.append(resumo_ano)
        if not hora_ano.empty:
            diagnosticos_hora.append(hora_ano)
        resultados["anos"][ano] = resultado_ano
        gc.collect()

    if diagnosticos_resumo:
        resumo_global = pd.concat(diagnosticos_resumo, ignore_index=True)
        resumo_global = (
            resumo_global.groupby("EVENTO", as_index=False, observed=True)
            .agg(
                TOTAL_CENARIOS_HORA=("TOTAL_CENARIOS_HORA", "sum"),
                CENARIOS_HORA=("CENARIOS_HORA", "sum"),
                SOMA_MW_OCORRENCIAS=("SOMA_MW_OCORRENCIAS", "sum"),
                MAXIMO_MW=("MAXIMO_MW", "max"),
            )
        )
        path_resumo = sub_dir / "diagnosticos_balanco.parquet"
        _write_parquet(resumo_global, path_resumo)
        resultados["diagnosticos_balanco"] = path_resumo

    if diagnosticos_hora:
        hora_global = pd.concat(diagnosticos_hora, ignore_index=True)
        hora_global = (
            hora_global.groupby(["HORA", "EVENTO"], as_index=False, observed=True)
            .agg(
                TOTAL_CENARIOS_HORA=("TOTAL_CENARIOS_HORA", "sum"),
                CENARIOS_HORA=("CENARIOS_HORA", "sum"),
                SOMA_MW_OCORRENCIAS=("SOMA_MW_OCORRENCIAS", "sum"),
            )
            .sort_values(["HORA", "EVENTO"], ignore_index=True)
        )
        path_hora = sub_dir / "diagnosticos_balanco_hora.parquet"
        _write_parquet(hora_global, path_hora)
        resultados["diagnosticos_balanco_hora"] = path_hora
    
    return resultados


# =============================================================================
# ORQUESTRADOR PRINCIPAL
# =============================================================================

def executar_pipeline_completo(progress_cb=None) -> dict:
    """
    Pipeline completo: processa todos os subsistemas e organiza em estrutura hierarquica.
    
    Estrutura de saida:
      output/
      ├── {SUBSISTEMA}/
      │   ├── diagnosticos_balanco.parquet
      │   ├── diagnosticos_balanco_hora.parquet
      │   ├── {ANO}/
      │   │   ├── cortes_mensais.parquet
      │   │   ├── curva_permanencia_anual.parquet
      │   │   ├── {MES:02d}/
      │   │   │   ├── curtailment.parquet
      │   │   │   ├── balanco.parquet
      │   │   │   ├── cortes_por_hora.parquet
      │   │   │   ├── cortes_por_hora_perfil.parquet
      │   │   │   └── curva_permanencia_mensal.parquet
    
    Retorna dicionario com caminhos dos arquivos gerados.
    """
    print("=" * 60)
    print("PIPELINE PROBABILISTICO - Estrutura Hierarquica")
    print("=" * 60)
    print(f"Subsistemas: {', '.join(SUBSISTEMAS)}")
    print(f"Variaveis corte: {', '.join(VARIAVEIS_CORTE)}")
    print(f"Variaveis permanencia: {', '.join(VARIAVEIS_PERMANENCIA)}")
    
    resultados = {}

    # Descobre o total de meses (subsistema x ano x mes) para progresso granular.
    _plano = {}      # subsistema -> lista de (ano, mes)
    _total_meses = 0
    for sub in SUBSISTEMAS:
        _p = OUTPUT_DIR / f"curtailment_{sub}.parquet"
        if not _p.exists():
            _plano[sub] = []
            continue
        try:
            _per = pd.read_parquet(_p, columns=["ANO", "MES"]).drop_duplicates()
            _lst = sorted((int(a), int(m)) for a, m in _per.itertuples(index=False))
        except Exception:
            _lst = []
        _plano[sub] = _lst
        _total_meses += len(_lst)
    _total_meses = max(_total_meses, 1)

    _contador = {"feitos": 0}

    def _mes_cb(subsistema, ano, mes):
        # chamado a cada mes concluido dentro do subsistema
        _contador["feitos"] += 1
        if progress_cb:
            progress_cb(_contador["feitos"], _total_meses, subsistema, f"{mes:02d}/{ano}")

    for subsistema in SUBSISTEMAS:
        resultados[subsistema] = _processar_subsistema(subsistema, mes_cb=_mes_cb)
    
    print(f"\n{'=' * 60}")
    print("PIPELINE PROBABILISTICO - Concluido")
    print(f"{'=' * 60}")
    
    return resultados


# Alias para manter compatibilidade
def executar_todas_etapas(progress_cb=None) -> dict:
    """Alias para executar_pipeline_completo (compatibilidade)."""
    return executar_pipeline_completo(progress_cb=progress_cb)


# =============================================================================
# FUNCOES DE LISTAGEM (para o Streamlit)
# =============================================================================

def listar_subsistemas() -> list[str]:
    """Retorna lista de subsistemas com dados disponiveis."""
    disponiveis = []
    for sub in SUBSISTEMAS:
        if (OUTPUT_DIR / sub).is_dir():
            disponiveis.append(sub)
    return disponiveis


def listar_anos(subsistema: str) -> list[int]:
    """Retorna lista de anos disponiveis para um subsistema."""
    sub_dir = OUTPUT_DIR / subsistema
    if not sub_dir.is_dir():
        return []
    
    anos = []
    for item in sub_dir.iterdir():
        if item.is_dir() and item.name.isdigit():
            anos.append(int(item.name))
    return sorted(anos)


def listar_meses(subsistema: str, ano: int) -> list[int]:
    """Retorna lista de meses disponiveis para um subsistema e ano."""
    ano_dir = OUTPUT_DIR / subsistema / str(ano)
    if not ano_dir.is_dir():
        return []
    
    meses = []
    for item in ano_dir.iterdir():
        if item.is_dir() and item.name.isdigit():
            meses.append(int(item.name))
    return sorted(meses)


def get_path_cortes_mensais(subsistema: str, ano: int) -> Path | None:
    """Retorna caminho do arquivo de cortes mensais."""
    path = OUTPUT_DIR / subsistema / str(ano) / "cortes_mensais.parquet"
    return path if path.exists() else None


def get_path_curva_permanencia_anual(subsistema: str, ano: int) -> Path | None:
    """Retorna caminho do arquivo de curva de permanencia anual."""
    path = OUTPUT_DIR / subsistema / str(ano) / "curva_permanencia_anual.parquet"
    return path if path.exists() else None


def get_path_curtailment_mes(subsistema: str, ano: int, mes: int) -> Path | None:
    """Retorna caminho do arquivo de curtailment de um mes."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "curtailment.parquet"
    return path if path.exists() else None


def get_path_balanco_mes(subsistema: str, ano: int, mes: int) -> Path | None:
    """Retorna caminho do balanco por cenario-hora de um mes."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "balanco.parquet"
    return path if path.exists() else None


def get_path_cortes_por_hora(subsistema: str, ano: int, mes: int) -> Path | None:
    """Retorna caminho do arquivo de cortes por hora."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "cortes_por_hora.parquet"
    return path if path.exists() else None


def get_path_curva_permanencia_mensal(subsistema: str, ano: int, mes: int) -> Path | None:
    """Retorna caminho do arquivo de curva de permanencia mensal."""
    path = OUTPUT_DIR / subsistema / str(ano) / f"{mes:02d}" / "curva_permanencia_mensal.parquet"
    return path if path.exists() else None


# =============================================================================
# EXECUCAO STANDALONE
# =============================================================================

if __name__ == "__main__":
    executar_pipeline_completo()
